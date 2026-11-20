import json
import os
import stat
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic import SecretStr
from vka_core import billing, billing_cli


@pytest.fixture
def repository(monkeypatch):
    repo = Mock()
    factory = Mock(return_value=repo)
    monkeypatch.setattr(billing, "BillingRepository", factory)
    monkeypatch.setattr(
        billing_cli,
        "load_settings",
        lambda: SimpleNamespace(
            database_url=SecretStr("private-synthetic-dsn"),
            text_model_id="deepseek-flash",
            text_max_output_tokens=1024,
        ),
    )
    return repo, factory


def test_migration_is_explicit_and_receipt_private(repository, tmp_path, capsys):
    repo, _ = repository
    output = tmp_path / "migrated.json"
    assert billing_cli.main(["migrate", "--output", str(output)]) == 0
    repo.migrate.assert_called_once_with()
    assert json.loads(output.read_text()) == {"migrated": True}
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert capsys.readouterr().out == ""


def test_existing_output_stops_before_touching_ledger(repository, tmp_path):
    _, factory = repository
    output = tmp_path / "existing.json"
    output.write_text("original")
    assert billing_cli.main(["migrate", "--output", str(output)]) == 2
    factory.assert_not_called()
    assert output.read_text() == "original"


def test_unknown_recovery_does_not_dispatch_or_implicitly_reconcile(repository, tmp_path):
    repo, _ = repository
    repo.recover.return_value = 3
    output = tmp_path / "recover.json"
    assert billing_cli.main(["recover", "--owner-id", "owner", "--output", str(output)]) == 0
    assert repo.mock_calls == [("recover", ("owner",), {})]
    assert json.loads(output.read_text()) == {"recovered": 3}


def test_reconcile_requires_exact_audit_input_and_keeps_unknown_commit_private(
    repository, tmp_path, capsys
):
    repo, _ = repository
    source, output = tmp_path / "audit.json", tmp_path / "receipt.json"
    source.write_text(
        json.dumps(
            {
                "receipt_key": "receipt",
                "action": "release_proven_unbilled",
                "input_tokens": None,
                "output_tokens": None,
                "reason": "synthetic-audit",
                "actor": "synthetic-operator",
            }
        )
    )
    repo.reconcile.side_effect = RuntimeError("private-synthetic-provider-detail")
    code = billing_cli.main(
        [
            "reconcile",
            "--owner-id",
            "owner",
            "--operation-id",
            str(uuid4()),
            "--input",
            str(source),
            "--output",
            str(output),
        ]
    )
    assert code == 2 and not output.exists()
    log = capsys.readouterr().err
    assert "commit may be unknown" in log and "private-synthetic" not in log


def test_committed_write_receipt_failure_is_distinct(repository, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(billing_cli, "write_new", Mock(side_effect=OSError("private-path")))
    assert billing_cli.main(["migrate", "--output", str(tmp_path / "out.json")]) == 3
    assert "write committed" in capsys.readouterr().err


_RESUME_INPUT = {
    "expected_owner_version": 4,
    "monthly_limit_microusd": 250,
    "confirmation": "RESUME_BILLING:owner:4:250",
}
_RESUME_RECEIPT = {
    "owner_id": "owner",
    "previous_owner_version": 4,
    "owner_version": 5,
    "monthly_limit_microusd": 250,
    "resumed": True,
}


@pytest.fixture
def resume_command(tmp_path):
    source, output = tmp_path / "resume.json", tmp_path / "receipt.json"
    source.write_text(json.dumps(_RESUME_INPUT))
    argv = [
        "account-resume",
        "--owner-id",
        "owner",
        "--input",
        str(source),
        "--output",
        str(output),
    ]
    return argv, source, output


def test_account_resume_cli_success_only_writes_private_receipt(repository, resume_command, capsys):
    repo, _ = repository
    argv, _, output = resume_command
    repo.resume_account.return_value = _RESUME_RECEIPT
    old_umask = os.umask(0o777)
    try:
        assert billing_cli.main(argv) == 0
    finally:
        os.umask(old_umask)
    assert repo.mock_calls == [("resume_account", ("owner",), _RESUME_INPUT)]
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert json.loads(output.read_text()) == _RESUME_RECEIPT
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize(
    "document",
    [
        json.dumps({"expected_owner_version": 4, "monthly_limit_microusd": 250}),
        json.dumps(_RESUME_INPUT | {"provider": "synthetic"}),
        json.dumps(_RESUME_INPUT).replace(
            '"expected_owner_version":', '"confirmation":"x", "expected_owner_version":'
        ),
        "[]",
    ],
    ids=["missing", "extra", "duplicate", "array"],
)
def test_account_resume_cli_requires_exact_json_keys(repository, resume_command, document):
    _, factory = repository
    argv, source, output = resume_command
    source.write_text(document)
    assert billing_cli.main(argv) == 2
    factory.assert_not_called()
    assert not output.exists()


@pytest.mark.parametrize("symlink", [False, True])
def test_account_resume_cli_refuses_existing_output(repository, resume_command, symlink):
    _, factory = repository
    argv, _, output = resume_command
    if symlink:
        output.symlink_to(output.with_name("missing"))
    else:
        output.write_text("original")
    assert billing_cli.main(argv) == 2
    factory.assert_not_called()
    if symlink:
        assert output.readlink() == output.with_name("missing")
        assert not output.exists()
    else:
        assert output.read_text() == "original"


def test_account_resume_cli_output_race_reports_commit_without_overwrite(
    repository, resume_command, capsys
):
    repo, _ = repository
    argv, _, output = resume_command

    def committed_resume(*args, **kwargs):
        output.write_text("concurrent writer")
        return _RESUME_RECEIPT

    repo.resume_account.side_effect = committed_resume
    assert billing_cli.main(argv) == 3
    repo.resume_account.assert_called_once_with("owner", **_RESUME_INPUT)
    assert output.read_text() == "concurrent writer"
    stdout, stderr = capsys.readouterr()
    assert stdout == ""
    assert "committed; receipt unavailable" in stderr
    assert "Read billing state" in stderr and "Do not retry" in stderr
    assert str(output) not in stderr


def test_account_resume_cli_unknown_commit_is_sanitized(repository, resume_command, capsys):
    repo, _ = repository
    argv, _, output = resume_command
    repo.resume_account.side_effect = RuntimeError("private-synthetic-dsn")
    assert billing_cli.main(argv) == 2
    repo.resume_account.assert_called_once_with("owner", **_RESUME_INPUT)
    assert not output.exists()
    stdout, stderr = capsys.readouterr()
    assert stdout == ""
    assert "commit may be unknown" in stderr
    assert "Read billing state" in stderr and "Do not retry" in stderr
    assert "private-synthetic" not in stderr
