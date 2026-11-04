"""Offline snapshot invariants and CLI receipt/side-effect boundaries."""

import copy
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from vka_core import import_cli
from vka_core.import_jobs import load_documents, validate_documents


def loaded(tmp_path, raw=b"a\nb"):
    path = tmp_path / "a.txt"
    path.write_bytes(raw)
    return load_documents([{"source_id": "a", "path": str(path)}])


def test_raw_provenance_does_not_change_normalized_chunk_identity(tmp_path):
    a = loaded(tmp_path, b"\xef\xbb\xbfa\r\nb")
    b = loaded(tmp_path)
    assert a[0]["raw_sha256"] != b[0]["raw_sha256"]
    assert a[0]["version_sha256"] == b[0]["version_sha256"]
    assert a[0]["chunks"] == b[0]["chunks"]
    assert loaded(tmp_path, "e\u0301".encode())[0]["normalized_text"] == "é"


def test_chunks_cover_text_with_bounded_overlap_and_no_gaps(tmp_path):
    d = loaded(tmp_path, ("中文资料" * 200).encode())[0]
    chunks = d["chunks"]
    assert chunks[0]["start"] == 0 and chunks[-1]["end"] == 800
    assert len(chunks) == 4 and len({c["key"] for c in chunks}) == 4
    for previous, current in zip(chunks, chunks[1:]):
        assert previous["end"] - current["start"] == 32
    altered = copy.deepcopy(d)
    altered["chunks"].pop()
    with pytest.raises(ValueError, match="chunks"):
        validate_documents([altered])


@pytest.mark.parametrize("raw", [b"", b" \n", b"\xff", b"a\0b", b"a" * 65537])
def test_invalid_files_fail_before_queue(tmp_path, raw):
    with pytest.raises(ValueError):
        loaded(tmp_path, raw)


def test_batch_limits_and_final_symlink_rejected(tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("x" * (224 * 63 + 256))
    d = load_documents([{"source_id": "a", "path": str(path)}])
    assert len(d[0]["chunks"]) == 64
    path.write_text(path.read_text() + "x")
    with pytest.raises(ValueError):
        load_documents([{"source_id": "a", "path": str(path)}])
    alias = tmp_path / "alias.txt"
    alias.symlink_to(path)
    with pytest.raises(ValueError):
        load_documents([{"source_id": "a", "path": str(alias)}])
    with pytest.raises(ValueError):
        validate_documents([d[0], d[0]])


def cli_setup(tmp_path, monkeypatch, command="submit"):
    loaded(tmp_path)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps({"documents": [{"source_id": "a", "path": str(tmp_path / "a.txt")}]})
    )
    repo, factory = Mock(), Mock()
    factory.return_value = repo
    repo.submit.return_value = {"task_id": "saved"}
    repo.get_import.return_value = None
    repo.cancel_import.return_value = False
    settings = Mock(
        return_value=SimpleNamespace(
            database_url=SimpleNamespace(get_secret_value=lambda: "secret")
        )
    )
    monkeypatch.setattr(import_cli, "ImportRepository", factory)
    monkeypatch.setattr(import_cli, "load_settings", settings)
    args = [command, "--output", str(tmp_path / "receipt.json")]
    if command != "migrate":
        args += ["--owner-id", "o", "--scope-id", "s"]
    if command == "submit":
        args += ["--manifest", str(manifest), "--key", "one"]
    elif command in ("get", "cancel"):
        args += ["--task-id", "11111111-1111-4111-8111-111111111111"]
    return args, repo, factory, settings


@pytest.mark.parametrize("command", ["migrate", "submit", "get", "cancel"])
def test_cli_saves_receipt_without_success_stdout(tmp_path, monkeypatch, capsys, command):
    args, repo, factory, _ = cli_setup(tmp_path, monkeypatch, command)
    assert import_cli.main(args) == 0
    assert len(repo.mock_calls) == 1 and factory.call_count == 1
    assert json.loads((tmp_path / "receipt.json").read_text()) is not None
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("command", ["migrate", "submit", "get", "cancel"])
def test_receipt_failure_reports_committed_only_after_return(
    tmp_path, monkeypatch, capsys, command
):
    args, repo, _, _ = cli_setup(tmp_path, monkeypatch, command)
    monkeypatch.setattr(import_cli, "write_new", Mock(side_effect=OSError("private")))
    assert import_cli.main(args) == (2 if command == "get" else 3)
    assert len(repo.mock_calls) == 1
    error = capsys.readouterr().err
    assert ("write committed" in error) == (command != "get")
    assert "private" not in error


def test_existing_receipt_and_invalid_input_never_access_db(tmp_path, monkeypatch):
    args, _, factory, settings = cli_setup(tmp_path, monkeypatch)
    receipt = tmp_path / "receipt.json"
    receipt.write_text("keep")
    assert import_cli.main(args) == 2
    factory.assert_not_called()
    settings.assert_not_called()
    assert receipt.read_text() == "keep"
    receipt.unlink()
    (tmp_path / "a.txt").write_bytes(b"\xff")
    assert import_cli.main(args) == 2
    factory.assert_not_called()
    settings.assert_not_called()


def test_no_ambient_database_or_raw_exception(tmp_path, monkeypatch, capsys):
    args, repo, factory, settings = cli_setup(tmp_path, monkeypatch)
    settings.return_value = SimpleNamespace(database_url=None)
    assert import_cli.main(args) == 2
    factory.assert_not_called()
    settings.return_value = SimpleNamespace(
        database_url=SimpleNamespace(get_secret_value=lambda: "secret")
    )
    repo.submit.side_effect = RuntimeError("secret original text")
    assert import_cli.main(args) == 2
    assert repo.submit.call_count == 1
    assert "secret" not in capsys.readouterr().err


def test_scoped_key_lookup_needs_no_manifest_or_source(tmp_path, monkeypatch):
    args, repo, _, _ = cli_setup(tmp_path, monkeypatch, "get")
    index = args.index("--task-id")
    args[index : index + 2] = ["--key", "known-key"]
    (tmp_path / "a.txt").unlink()
    (tmp_path / "manifest.json").unlink()
    repo.get_import_by_key.return_value = None
    assert import_cli.main(args) == 0
    repo.get_import_by_key.assert_called_once_with("o", "s", "known-key")
    repo.get_import.assert_not_called()
