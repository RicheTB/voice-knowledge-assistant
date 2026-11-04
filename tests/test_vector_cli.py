import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError
from vka_core import vector_cli as cli


def test_existing_output_stops_before_encoding(tmp_path, monkeypatch, capsys):
    path = tmp_path / "keep.json"
    path.write_text("keep")
    encode = Mock(side_effect=AssertionError("unexpected inference"))
    monkeypatch.setattr(cli, "encode_corpus", encode)
    assert (
        cli.main(
            [
                "encode-eval",
                "--dataset",
                "missing",
                "--assets",
                "missing",
                "--model-root",
                "missing",
                "--output",
                str(path),
            ]
        )
        == 2
    )
    assert path.read_text() == "keep"
    encode.assert_not_called()
    assert "Traceback" not in capsys.readouterr().err


def test_missing_database_configuration_does_not_attempt_migration(monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_settings", lambda: SimpleNamespace(database_url=None))
    repository = Mock(side_effect=AssertionError("unexpected DB"))
    monkeypatch.setattr(cli, "VectorRepository", repository)
    assert cli.main(["migrate"]) == 2
    repository.assert_not_called()
    assert "VKA_DATABASE_URL" not in capsys.readouterr().err


def test_migration_failure_does_not_leak_dsn(monkeypatch, capsys):
    secret = "postgresql://secret-user:secret-password@private-host/private-db"
    monkeypatch.setattr(
        cli,
        "load_settings",
        lambda: SimpleNamespace(database_url=SimpleNamespace(get_secret_value=lambda: secret)),
    )
    monkeypatch.setattr(cli, "VectorRepository", lambda dsn: (_ for _ in ()).throw(ValueError(dsn)))
    assert cli.main(["migrate"]) == 2
    error = capsys.readouterr().err
    assert secret not in error and "secret-password" not in error and "private-host" not in error


def test_output_rejects_nan_without_creating_partial(tmp_path):
    path = tmp_path / "result.json"
    try:
        cli.write_new(path, {"score": float("nan")})
    except ValueError:
        pass
    else:
        raise AssertionError("NaN accepted")
    assert not path.exists()
    cli.write_new(path, {"ok": True})
    assert json.loads(path.read_text()) == {"ok": True}


def test_committed_delete_with_missing_receipt_is_distinct(tmp_path, monkeypatch, capsys):
    repo = Mock()
    repo.delete_source.return_value = True
    monkeypatch.setattr(cli, "VectorRepository", lambda *a: repo)
    monkeypatch.setattr(
        cli,
        "load_settings",
        lambda: SimpleNamespace(database_url=SimpleNamespace(get_secret_value=lambda: "private")),
    )
    assert (
        cli.main(
            [
                "delete-source",
                "--owner-id",
                "o",
                "--scope-id",
                "s",
                "--source-id",
                "d",
                "--output",
                str(tmp_path / "missing" / "receipt.json"),
            ]
        )
        == 3
    )
    repo.delete_source.assert_called_once_with("o", "s", "d")
    error = capsys.readouterr().err
    assert "write committed; receipt unavailable" in error
    assert "private" not in error


def test_corpus_rejects_duplicate_query_ids():
    from pathlib import Path

    value = json.loads(
        (
            Path(__file__).resolve().parents[1] / "evals/pgvector-smoke-v1/encoded-corpus.json"
        ).read_text()
    )
    value["queries"].append(value["queries"][0])
    with pytest.raises(ValidationError, match="duplicate corpus identifier"):
        cli.EncodedCorpus.model_validate(value)
