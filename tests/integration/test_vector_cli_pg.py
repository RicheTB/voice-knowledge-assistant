"""Installed CLI round trip, only in the explicitly marked scratch cluster."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import psycopg


def test_vector_console_roundtrip_and_output_guard(pg_dsn, tmp_path):
    vector = [1.0] + [0.0] * 1023
    body = "本地资料只用于测试。"
    batch = {
        "artifact_version": "encoded-eval-corpus-v1",
        "purpose": "development_evaluation",
        "dataset_sha256": "a" * 64,
        "profile": {
            "profile_id": "cli-test-profile",
            "model_revision": "b" * 40,
            "assets_sha256": "c" * 64,
            "dimension": 1024,
            "preprocessing": "test-only",
        },
        "documents": [
            {
                "source_id": "cli-source",
                "normalized_text": body,
                "version_sha256": hashlib.sha256(body.encode()).hexdigest(),
                "chunker_id": "test-span-v1",
                "chunks": [
                    {
                        "key": "chunk-1",
                        "ordinal": 0,
                        "start": 0,
                        "end": len(body),
                        "text": body,
                        "vector": vector,
                    }
                ],
            }
        ],
        "queries": [{"id": "q1", "vector": vector}],
    }
    source, query = tmp_path / "batch.json", tmp_path / "query.json"
    source.write_text(json.dumps(batch))
    query.write_text(json.dumps(vector))
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("VKA_")}
    env["VKA_DATABASE_URL"] = pg_dsn
    console = str(Path(sys.executable).with_name("vka-vectors"))

    def command(*args, status=0):
        run = subprocess.run(
            [console, *map(str, args)],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert run.returncode == status, run.stderr
        assert pg_dsn not in run.stdout + run.stderr
        return run

    command("migrate")
    receipt = tmp_path / "ingest.json"
    context = ["--owner-id", "test-owner", "--scope-id", "test-scope"]
    failed_receipt = command(
        "ingest",
        *context,
        "--input",
        source,
        "--key",
        "batch-1",
        "--output",
        tmp_path / "missing-parent" / "receipt.json",
        status=3,
    )
    assert "write committed; receipt unavailable" in failed_receipt.stderr
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_vector.generations").fetchone() == (1,)
    # The same input/key recovers the committed receipt instead of creating a second generation.
    command("ingest", *context, "--input", source, "--key", "batch-1", "--output", receipt)
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_vector.generations").fetchone() == (1,)
    generation = json.loads(receipt.read_text())["generation_id"]
    lookup = [*context, "--generation-id", generation, "--profile-id", "cli-test-profile"]
    hits = tmp_path / "hits.json"
    command("search", *lookup, "--vector-file", query, "--output", hits)
    values = json.loads(hits.read_text())
    assert len(values) == 1 and values[0]["text"] == body and values[0]["score"] == 1.0
    # Existing output must reject the deletion before touching the database.
    command("delete-source", *context, "--source-id", "cli-source", "--output", hits, status=2)
    again = tmp_path / "again.json"
    command("search", *lookup, "--vector-file", query, "--output", again)
    assert json.loads(again.read_text()) == values
    command(
        "delete-source", *context, "--source-id", "cli-source", "--output", tmp_path / "delete.json"
    )
    resolved = tmp_path / "resolved.json"
    command("resolve", *lookup, "--chunk-ids", values[0]["chunk_id"], "--output", resolved)
    assert json.loads(resolved.read_text()) == []
