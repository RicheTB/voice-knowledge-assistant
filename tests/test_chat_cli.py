import json
import stat
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import SecretStr
from vka_core import chat_cli, chat_store


class Repo:
    calls = []

    def __init__(self, dsn):
        self.calls.append(("init", dsn))

    def migrate(self):
        self.calls.append(("migrate",))

    def history(self, *args):
        self.calls.append(("history", *args))
        return {"messages": [{"role": "user", "text": "private-synthetic"}]}

    def create_conversation(self, *args):
        self.calls.append(("create", *args))
        return {"conversation_id": args[2]}

    def put_memory(self, *args):
        self.calls.append(("put", *args))
        return {"version": 1}

    def delete_memory(self, *args):
        self.calls.append(("delete", *args))
        return True


@pytest.fixture
def repo(monkeypatch):
    Repo.calls = []
    monkeypatch.setattr(chat_store, "ChatRepository", Repo)
    monkeypatch.setattr(
        chat_cli, "load_settings", lambda: SimpleNamespace(database_url=SecretStr("synthetic-dsn"))
    )
    return Repo


def test_explicit_migrate_and_private_receipt(repo, tmp_path, capsys):
    output = tmp_path / "result.json"
    assert chat_cli.main(["migrate", "--output", str(output)]) == 0
    assert json.loads(output.read_text()) == {"migrated": True}
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert capsys.readouterr().out == ""


def test_existing_output_prevents_database_touch(repo, tmp_path):
    output = tmp_path / "existing"
    output.write_text("do not replace")
    assert chat_cli.main(["migrate", "--output", str(output)]) == 2
    assert repo.calls == [] and output.read_text() == "do not replace"


def test_history_requires_explicit_scope_and_writes_no_stdout(repo, tmp_path, capsys):
    output = tmp_path / "history.json"
    cid = str(uuid4())
    assert (
        chat_cli.main(
            [
                "history",
                "--owner-id",
                "o",
                "--topic-id",
                "t",
                "--conversation-id",
                cid,
                "--after",
                "2",
                "--output",
                str(output),
            ]
        )
        == 0
    )
    assert repo.calls[-1] == ("history", "o", "t", cid, 2)
    assert "private-synthetic" in output.read_text()
    assert "private-synthetic" not in str(capsys.readouterr())


def test_profile_memory_is_an_explicit_command(repo, tmp_path):
    source = tmp_path / "input.json"
    source.write_text(json.dumps({"key": "style", "value": "brief", "expected_version": 0}))
    output = tmp_path / "result.json"
    assert (
        chat_cli.main(
            ["memory-put", "--owner-id", "o", "--input", str(source), "--output", str(output)]
        )
        == 0
    )
    assert repo.calls[-1] == ("put", "o", None, "style", "brief", 0)


def test_invalid_input_fields_do_not_call_database(repo, tmp_path, capsys):
    source = tmp_path / "input.json"
    source.write_text(json.dumps({"title": "secret", "surprise": 1}))
    assert (
        chat_cli.main(
            [
                "create",
                "--owner-id",
                "o",
                "--topic-id",
                "t",
                "--conversation-id",
                str(uuid4()),
                "--input",
                str(source),
                "--output",
                str(tmp_path / "result"),
            ]
        )
        == 2
    )
    assert repo.calls == [] and "secret" not in str(capsys.readouterr())


def test_committed_write_receipt_failure_is_distinct(repo, tmp_path, monkeypatch, capsys):
    def fail(*args):
        raise OSError("secret")

    monkeypatch.setattr(chat_cli, "write_new", fail)
    assert chat_cli.main(["migrate", "--output", str(tmp_path / "r")]) == 3
    output = capsys.readouterr().err
    assert "committed" in output and "secret" not in output


def test_argument_error_does_not_echo_sensitive_input(tmp_path, capsys):
    with pytest.raises(SystemExit) as e:
        chat_cli.main(["unknown-secret-command", "--output", str(tmp_path / "r")])
    assert e.value.code == 2
    assert "unknown-secret-command" not in str(capsys.readouterr())
