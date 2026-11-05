import json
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
