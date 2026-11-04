# Author: Avicenna / DEV007 independent review.
# Place under tests/integration to reuse the repository private-cluster pg_dsn fixture.
# Uses synthetic text/vectors or a tiny sleeping child; never loads a real model.
"""Independent DEV007 remaining boundary checks. Uses repository pg_dsn fixture."""

import json
import threading

import pytest
from vka_core import import_cli
from vka_core.embedding_eval import prepare_text
from vka_core.import_jobs import ImportJobError, ImportRepository, load_documents


def setup_job(pg_dsn, tmp_path):
    repo = ImportRepository(pg_dsn)
    repo.migrate()
    source = tmp_path / "a.txt"
    source.write_text("独立边界测试资料。")
    docs = load_documents([dict(source_id="a", path=str(source))])
    job = repo.submit("o", "s", docs, "boundary")
    claim = repo.claim_import("review")
    return repo, job, claim


def test_stop_after_last_lease_sql_rolls_back(pg_dsn, tmp_path, monkeypatch):
    repo, job, claim = setup_job(pg_dsn, tmp_path)
    stop = threading.Event()
    original = repo._live
    calls = 0

    def stop_after_final_sql(conn, row, token):
        nonlocal calls
        result = original(conn, row, token)
        calls += 1
        if calls == 2:
            stop.set()
        return result

    monkeypatch.setattr(repo, "_live", stop_after_final_sql)
    with pytest.raises(ImportJobError, match="stopped"):
        repo.publish(claim["id"], claim["lease_token"], [[1.0] + [0.0] * 1023], stop=stop)
    assert calls == 2
    assert repo.get_import("o", "s", job["task_id"])["state"] == "running"


def test_lost_receipt_recovers_by_key_without_original_text(pg_dsn, tmp_path, monkeypatch):
    ImportRepository(pg_dsn).migrate()
    monkeypatch.setenv("VKA_DATABASE_URL", pg_dsn)
    source = tmp_path / "a.txt"
    source.write_text("独立回执恢复资料。")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"documents": [dict(source_id="a", path=str(source))]}))
    common = ["--owner-id", "o", "--scope-id", "s"]
    first = import_cli.main(
        [
            "submit",
            *common,
            "--key",
            "known-key",
            "--manifest",
            str(manifest),
            "--output",
            str(tmp_path / "missing-parent" / "receipt.json"),
        ]
    )
    assert first == 3
    source.unlink()
    manifest.unlink()
    receipt = tmp_path / "recovered.json"
    assert import_cli.main(["get", *common, "--key", "known-key", "--output", str(receipt)]) == 0
    result = json.loads(receipt.read_text())["job"]
    assert result["state"] == "queued" and result["owner_id"] == "o"
    assert "normalized_text" not in str(result) and "lease_token" not in str(result)


def test_accepted_chunks_are_compatible_with_encoder_preprocessing(tmp_path):
    source = tmp_path / "whitespace.txt"
    source.write_text(" " * 256 + "正文")
    try:
        documents = load_documents([dict(source_id="a", path=str(source))])
    except ValueError:
        return  # Explicit early input rejection is a safe supported policy.
    for doc in documents:
        for chunk in doc["chunks"]:
            prepare_text(chunk["text"])  # No model/tokenizer is loaded or invoked.
