"""Explicit filesystem/unknown-outcome boundaries; all storage calls are synthetic."""

import json
import os
import stat
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import SecretStr
from vka_core import privacy_cli as cli


@pytest.fixture
def repository(monkeypatch):
    repo = Mock()
    factory = Mock(return_value=repo)
    monkeypatch.setattr(cli, "PrivacyRepository", factory)
    monkeypatch.setattr(
        cli,
        "load_settings",
        lambda: SimpleNamespace(database_url=SecretStr("synthetic-private-dsn")),
    )
    return repo, factory


def test_privacy_cli_migrate_explicit_new_private_output(repository, tmp_path, capsys):
    repo, _ = repository
    out = tmp_path / "migrated.json"
    assert cli.main(["migrate", "--output", str(out)]) == 0
    repo.migrate.assert_called_once_with()
    assert json.loads(out.read_text()) == {"migrated": True}
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert not capsys.readouterr().out


@pytest.mark.parametrize("kind", ["existing", "symlink", "relative", "dotdot"])
def test_privacy_cli_bad_output_never_calls_database(repository, tmp_path, kind):
    _, factory = repository
    out = tmp_path / "out.json"
    target = tmp_path / "target"
    target.write_text("original")
    if kind == "existing":
        out.write_text("original")
    elif kind == "symlink":
        out.symlink_to(target)
    elif kind == "relative":
        out = type(out)("relative.json")
    else:
        out = tmp_path / ".." / "out.json"
    assert cli.main(["migrate", "--output", str(out)]) == 2
    factory.assert_not_called()
    assert target.read_text() == "original"


def test_privacy_cli_get_has_no_implicit_purge_or_migration(repository, tmp_path):
    repo, _ = repository
    repo.get_purge.return_value = {"state": "purged"}
    out = tmp_path / "receipt.json"
    assert (
        cli.main(
            [
                "get",
                "--owner-id",
                "owner",
                "--topic-id",
                "topic",
                "--key",
                "original",
                "--output",
                str(out),
            ]
        )
        == 0
    )
    assert repo.mock_calls == [("get_purge", ("owner", "topic", "original"), {})]


@pytest.mark.parametrize("kind", ["duplicate", "oversized", "fifo", "symlink"])
def test_privacy_cli_invalid_manifest_never_replays(repository, tmp_path, kind):
    repo, _ = repository
    source = tmp_path / "manifest.json"
    if kind == "duplicate":
        source.write_text('{"key":1,"key":2}')
    elif kind == "oversized":
        source.write_bytes(b"x" * 16385)
    elif kind == "fifo":
        os.mkfifo(source)
    else:
        target = tmp_path / "target"
        target.write_text("{}")
        source.symlink_to(target)
    assert (
        cli.main(
            [
                "replay",
                "--owner-id",
                "owner",
                "--manifest",
                str(source),
                "--confirm-instance-id",
                "instance",
                "--confirm-topic-id",
                "topic",
                "--acknowledge-stopped-restore",
                "--output",
                str(tmp_path / "out"),
            ]
        )
        == 2
    )
    assert not repo.mock_calls


def test_privacy_cli_requires_restore_ack_before_storage(repository, tmp_path):
    _, factory = repository
    with pytest.raises(SystemExit) as exc:
        cli.main(
            [
                "replay",
                "--owner-id",
                "owner",
                "--manifest",
                str(tmp_path / "input"),
                "--confirm-instance-id",
                "instance",
                "--confirm-topic-id",
                "topic",
                "--output",
                str(tmp_path / "out"),
            ]
        )
    assert exc.value.code == 2
    factory.assert_not_called()


def test_privacy_cli_unknown_outcome_does_not_retry_or_leak(repository, tmp_path, capsys):
    repo, _ = repository
    repo.purge.side_effect = RuntimeError("synthetic-private-dsn")
    out = tmp_path / "out"
    assert (
        cli.main(
            [
                "purge",
                "--owner-id",
                "owner",
                "--topic-id",
                "topic",
                "--key",
                "key",
                "--expected-sha256",
                "a" * 64,
                "--confirm-topic-id",
                "topic",
                "--acknowledge-backups",
                "--output",
                str(out),
            ]
        )
        == 2
    )
    repo.purge.assert_called_once()
    assert not out.exists()
    message = capsys.readouterr().err
    assert "outcome may be unknown" in message and "synthetic-private" not in message


def test_privacy_cli_committed_write_failure_distinct(repository, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_write", Mock(side_effect=OSError("private-path")))
    assert cli.main(["migrate", "--output", str(tmp_path / "out")]) == 3
    message = capsys.readouterr().err
    assert "committed but output failed" in message and "private-path" not in message


def test_privacy_cli_pins_output_directory_across_database_call(repository, tmp_path):
    repo, _ = repository
    parent, moved = tmp_path / "output", tmp_path / "moved"
    parent.mkdir()

    def change_directory():
        parent.rename(moved)
        parent.mkdir()

    repo.migrate.side_effect = change_directory
    assert cli.main(["migrate", "--output", str(parent / "receipt.json")]) == 0
    assert not (parent / "receipt.json").exists()
    assert json.loads((moved / "receipt.json").read_text()) == {"migrated": True}


def test_privacy_cli_rejects_parent_link_before_database(repository, tmp_path):
    _, factory = repository
    actual, alias = tmp_path / "actual", tmp_path / "alias"
    actual.mkdir()
    alias.symlink_to(actual, target_is_directory=True)
    assert cli.main(["migrate", "--output", str(alias / "receipt.json")]) == 2
    factory.assert_not_called()
    assert not (actual / "receipt.json").exists()


def test_privacy_cli_manifest_hardlink_is_rejected(tmp_path):
    source, alias = tmp_path / "source", tmp_path / "alias"
    source.write_text("{}")
    os.link(source, alias)
    with pytest.raises(ValueError):
        cli._manifest(alias)
