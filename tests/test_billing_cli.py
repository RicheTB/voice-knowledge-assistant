import json
import os
import stat
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import ANY, Mock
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
    argv, source, output = resume_command
    repo.resume_account.return_value = _RESUME_RECEIPT
    old_umask = os.umask(0o777)
    try:
        assert billing_cli.main(argv) == 0
    finally:
        os.umask(old_umask)
    assert repo.mock_calls == [
        ("resume_account", ("owner",), _RESUME_INPUT | {"commit_outcome": ANY}),
    ]
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert json.loads(output.read_text()) == _RESUME_RECEIPT
    assert set(output.parent.iterdir()) == {source, output}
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
def test_account_resume_cli_requires_exact_json_keys(repository, resume_command, document, capsys):
    _, factory = repository
    argv, source, output = resume_command
    source.write_text(document)
    assert billing_cli.main(argv) == 2
    factory.assert_not_called()
    assert not output.exists()
    assert "no change was committed" in capsys.readouterr().err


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
    repository, resume_command, monkeypatch, capsys
):
    repo, _ = repository
    argv, source, output = resume_command
    repo.resume_account.return_value = _RESUME_RECEIPT
    original_link = os.link

    def racing_link(temporary, target, **kwargs):
        assert target == output
        temp_receipt = output.with_name(os.path.basename(temporary))
        assert json.loads(temp_receipt.read_text()) == _RESUME_RECEIPT
        output.write_text("concurrent writer")
        return original_link(temporary, target, **kwargs)

    monkeypatch.setattr(billing_cli.os, "link", racing_link)
    assert billing_cli.main(argv) == 3
    repo.resume_account.assert_called_once_with("owner", commit_outcome=ANY, **_RESUME_INPUT)
    assert output.read_text() == "concurrent writer"
    assert set(output.parent.iterdir()) == {source, output}
    stdout, stderr = capsys.readouterr()
    assert stdout == ""
    assert "committed; receipt unavailable" in stderr
    assert "Read billing state" in stderr and "Do not retry" in stderr
    assert str(output) not in stderr


@pytest.mark.parametrize(
    "error,commit_status,exit_code,message",
    [
        (RuntimeError("private-synthetic-dsn"), "not_committed", 2, "no change was committed"),
        (billing.BillingError("version_conflict"), "not_committed", 2, "no change was committed"),
        (billing.BillingError("commit_unknown"), "not_committed", 4, "commit may be unknown"),
        (KeyboardInterrupt(), "not_committed", 2, "no change was committed"),
        (KeyboardInterrupt(), "unknown", 4, "commit may be unknown"),
        (KeyboardInterrupt(), "committed", 3, "committed; receipt unavailable"),
    ],
)
def test_account_resume_cli_classifies_failed_commit(
    repository, resume_command, capsys, error, commit_status, exit_code, message
):
    repo, _ = repository
    argv, _, output = resume_command

    def fail(owner, *, commit_outcome, **data):
        commit_outcome.status = commit_status
        raise error

    repo.resume_account.side_effect = fail
    assert billing_cli.main(argv) == exit_code
    repo.resume_account.assert_called_once_with("owner", commit_outcome=ANY, **_RESUME_INPUT)
    assert not output.exists()
    stdout, stderr = capsys.readouterr()
    assert stdout == ""
    assert message in stderr
    if exit_code in (3, 4):
        assert "Read billing state" in stderr and "Do not retry" in stderr
    assert "private-synthetic" not in stderr


@pytest.mark.parametrize("stage", ["partial_write", "fsync", "interrupted"])
def test_account_resume_cli_receipt_failure_cleans_only_its_tempfile(
    repository, resume_command, monkeypatch, capsys, stage
):
    repo, _ = repository
    argv, source, output = resume_command
    repo.resume_account.return_value = _RESUME_RECEIPT
    unrelated = output.with_name(".vka-billing-resume-other")
    unrelated.write_text("other call")
    original_fdopen = os.fdopen
    observed = []

    def check_unpublished():
        assert not output.exists()
        (created,) = set(output.parent.iterdir()) - {source, unrelated}
        assert stat.S_IMODE(created.stat().st_mode) == 0o600
        return created

    @contextmanager
    def fault_fdopen(fd, mode):
        with original_fdopen(fd, mode) as stream:

            def short_write(payload):
                written = stream.write(payload[:5])
                stream.flush()
                assert check_unpublished().read_bytes() == payload[:5]
                observed.append("partial_write")
                return written

            wrapped = Mock(wraps=stream)
            wrapped.write.side_effect = short_write
            yield wrapped

    def fault_fsync(fd):
        assert json.loads(check_unpublished().read_text()) == _RESUME_RECEIPT
        observed.append(stage)
        if stage == "interrupted":
            raise KeyboardInterrupt
        raise OSError("private-synthetic-path")

    if stage == "partial_write":
        monkeypatch.setattr(billing_cli.os, "fdopen", fault_fdopen)
    else:
        monkeypatch.setattr(billing_cli.os, "fsync", fault_fsync)
    assert billing_cli.main(argv) == 3
    assert observed == [stage]
    repo.resume_account.assert_called_once_with("owner", commit_outcome=ANY, **_RESUME_INPUT)
    assert set(output.parent.iterdir()) == {source, unrelated}
    assert unrelated.read_text() == "other call"
    log = capsys.readouterr().err
    assert "committed; receipt unavailable" in log and "private-synthetic" not in log
