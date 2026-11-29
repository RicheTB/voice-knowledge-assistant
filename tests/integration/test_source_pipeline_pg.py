"""Owned PG plus actual parsing subprocess; vectors are synthetic in these tests."""

import hashlib
import logging
import os
import subprocess
import sys
from datetime import UTC, datetime
from threading import Event

import psycopg
import pytest
from fastapi.testclient import TestClient
from helpers.dev014_pdf import synthetic_pdf
from vka_api.main import create_app
from vka_core import source_worker
from vka_core.config import Settings
from vka_core.import_jobs import ImportRepository, documents_from_bytes, import_profile
from vka_core.index_lifecycle import IndexRepository
from vka_core.source_extract import extract_source
from vka_core.source_jobs import SourceRepository
from vka_core.workspace import WorkspaceRepository


@pytest.fixture
def repo(pg_dsn):
    repo = SourceRepository(pg_dsn)
    repo.migrate()
    WorkspaceRepository(pg_dsn).create_topic("owner", "topic", "合成资料")
    return repo


def indexed(repo, pg_dsn, collection):
    source = repo.get_source("owner", "topic", collection["task_id"])
    assert source["phase"] == "index_queued"
    imports = ImportRepository(pg_dsn)
    child = imports.claim_import("indexer")
    data = imports.payload(child["id"], child["lease_token"])
    vectors = [[1.0] + [0.0] * 1023 for d in data["documents"] for _ in d["chunks"]]
    result = imports.publish(child["id"], child["lease_token"], vectors)
    assert result["result_current"]
    return data["documents"]


def test_actual_worker_cli_pdf_to_pg_and_index_provenance(repo, pg_dsn, tmp_path):
    raw = synthetic_pdf(["same citation --- Page 3 ---", None, "same citation"], title="合成指南")
    parsed = extract_source(raw, "application/pdf")
    run = repo.submit_upload("owner", "topic", "guide", raw, "application/pdf", "pdf")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("VKA_", "PG"))}
    env.pop("PYTHONPATH", None)
    env["VKA_DATABASE_URL"] = pg_dsn
    process = subprocess.run(
        [sys.executable, "-B", "-m", "vka_worker.main", "--sources", "--once"],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert process.returncode == 0, process.stderr
    assert "prepared an index task" in process.stderr
    assert "合成" not in process.stderr and pg_dsn not in process.stderr
    documents = indexed(repo, pg_dsn, run)
    assert "--- Page 1 ---" in documents[0]["normalized_text"]
    assert "--- Page 2 ---" in documents[0]["normalized_text"]
    assert "--- Page 3 ---" in documents[0]["normalized_text"]
    info = repo.provenance("owner", "topic", "guide", documents[0]["version_sha256"])
    assert info["page_count"] == 3 and info["title"] == "合成指南"
    assert info["raw_sha256"] == hashlib.sha256(raw).hexdigest()

    with psycopg.connect(pg_dsn) as conn:
        specifications = conn.execute(
            "SELECT specifications FROM vka_source.runs WHERE task_id=%s", (run["task_id"],)
        ).fetchone()[0]
    assert specifications[0]["_source_result"]["page_ranges"] == parsed["page_ranges"]
    assert "_source_result" not in repo.get_source("owner", "topic", run["task_id"])

    index = IndexRepository(pg_dsn)
    profile = import_profile().profile_id
    lease = index.acquire("owner", "topic", profile)
    try:
        hits = index.search_leased(
            "owner", "topic", lease["lease_token"], profile, [1.0] + [0.0] * 1023
        )
        resolved = index.resolve_current_snapshot(
            "owner", "topic", lease["lease_token"], profile, [hits[0]["chunk_id"]]
        )
        assert resolved[0]["pdf_page_map"] == {
            "page_count": 3,
            "ranges": parsed["page_ranges"],
        }
    finally:
        index.release("owner", "topic", lease["lease_token"])

    # Model a pre-DEV-094 PDF receipt: its source item still identifies the
    # physical page count, but the historical run has no persisted page ranges.
    with psycopg.connect(pg_dsn) as conn:
        conn.execute(
            "UPDATE vka_source.runs r SET specifications=("
            "SELECT jsonb_agg(spec.value - '_source_result') "
            "FROM jsonb_array_elements(r.specifications) AS spec(value)) "
            "WHERE task_id=%s",
            (run["task_id"],),
        )
    lease = index.acquire("owner", "topic", profile)
    try:
        hits = index.search_leased(
            "owner", "topic", lease["lease_token"], profile, [1.0] + [0.0] * 1023
        )
        resolved = index.resolve_current_snapshot(
            "owner", "topic", lease["lease_token"], profile, [hits[0]["chunk_id"]]
        )
        assert resolved[0]["pdf_page_map"] == {"page_count": 3, "ranges": None}
    finally:
        index.release("owner", "topic", lease["lease_token"])

    imports = ImportRepository(pg_dsn)
    imports.submit(
        "owner",
        "topic",
        documents_from_bytes([dict(source_id="guide", raw=b"replacement plain text")]),
        "replacement",
    )
    replacement = imports.claim_import("replacement-indexer")
    replacement_payload = imports.payload(replacement["id"], replacement["lease_token"])
    replacement_vectors = [
        [1.0] + [0.0] * 1023
        for document in replacement_payload["documents"]
        for _ in document["chunks"]
    ]
    imports.publish(replacement["id"], replacement["lease_token"], replacement_vectors)
    lease = index.acquire("owner", "topic", profile)
    try:
        hits = index.search_leased(
            "owner", "topic", lease["lease_token"], profile, [1.0] + [0.0] * 1023
        )
        resolved = index.resolve_current_snapshot(
            "owner", "topic", lease["lease_token"], profile, [hits[0]["chunk_id"]]
        )
        assert resolved[0]["pdf_page_map"] is None
    finally:
        index.release("owner", "topic", lease["lease_token"])


@pytest.mark.parametrize(
    "raw,media,error",
    [
        (b"<script>hidden</script>", "text/html", "no_text"),
        (b"%PDF-1.7\nbroken private pdf", "application/pdf", "parse_failed"),
        (b"bad\xff", "text/plain", "invalid_source"),
    ],
)
def test_failed_real_parser_is_durable_and_creates_no_index(repo, pg_dsn, raw, media, error):
    run = repo.submit_upload("owner", "topic", "bad", raw, media, "bad")
    assert source_worker.poll_sources(repo, "worker", Event(), logging.getLogger("test")) == 2
    receipt = repo.get_source("owner", "topic", run["task_id"])
    assert receipt["state"] == "failed" and receipt["error_code"] == error
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_queue.import_jobs").fetchone() == (0,)


def test_fetch_callback_commits_each_attempt_before_controlled_fetch_returns(
    repo, pg_dsn, monkeypatch
):
    repo.set_policy(
        "owner", "topic", mode="progressive", allowed_hosts=["example.org"], ttl_seconds=600
    )
    run = repo.submit_urls(
        "owner", "topic", [{"source_id": "web", "url": "https://example.org/a"}], "web"
    )
    seen = []

    def controlled_fetch(url, *, on_attempt, heartbeat, stop, wall_seconds, allowed_hosts):
        assert heartbeat() and not stop.is_set() and 0 < wall_seconds <= 60
        assert allowed_hosts == ["example.org"]
        for path in ["a", "b"]:
            assert on_attempt("https://example.org/" + path)
            # Independent connection observes the commit before simulated HTTP.
            with psycopg.connect(pg_dsn) as conn:
                seen.append(conn.execute("SELECT request_count FROM vka_source.runs").fetchone()[0])
        return dict(
            raw=b"<p>Verified source.</p>",
            media_type="text/html",
            original_uri=url,
            resolved_uri="https://example.org/b",
            fetched_at=datetime.now(UTC).isoformat(),
            attempts=2,
            redirects=1,
        )

    monkeypatch.setattr(source_worker, "fetch_supervised", controlled_fetch)
    assert source_worker.poll_sources(repo, "worker", Event(), logging.getLogger("test")) == 0
    assert seen == [1, 2]
    documents = indexed(repo, pg_dsn, run)
    assert documents[0]["normalized_text"] == "Verified source."
    assert repo.get_source("owner", "topic", run["task_id"])["request_count"] == 2


def test_source_cli_requires_explicit_database_and_no_model_arguments(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("VKA_", "PG"))}
    env.pop("PYTHONPATH", None)
    for args, expected in [
        (["--sources", "--once"], "VKA_DATABASE_URL is required for source mode"),
        (["--sources", "--model-root", "/synthetic"], "Model arguments require --imports"),
    ]:
        result = subprocess.run(
            [sys.executable, "-m", "vka_worker.main", *args],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
        )
        assert result.returncode == 2 and expected in result.stderr


@pytest.mark.parametrize("terminal", ["cancelled", "lease_expired"])
def test_http_real_durable_terminal_is_serializable_and_recoverable(repo, pg_dsn, terminal):
    token = "synthetic-recovery-token-" * 2
    app = create_app(
        Settings(
            api_imports_enabled=True,
            api_sources_enabled=True,
            database_url=pg_dsn,
            api_owner_id="owner",
            api_token=token,
        )
    )
    with TestClient(
        app,
        base_url="http://127.0.0.1:8000",
        client=("127.0.0.1", 123),
        headers={"Authorization": "Bearer " + token},
    ) as client:
        base = "/v1/topics/topic"
        response = client.post(
            base + "/source-uploads/one/one",
            content=b"fixture",
            headers={"Content-Type": "text/plain"},
        )
        assert response.status_code == 202
        task_id = response.json()["job"]["task_id"]
        if terminal == "cancelled":
            assert client.post(base + "/collections/" + task_id + "/cancel").json() == {
                "cancelled": True
            }
        else:
            claim = repo.claim_source("worker")
            assert str(claim["id"]) == task_id
            with psycopg.connect(pg_dsn) as conn:
                conn.execute(
                    "UPDATE vka_queue.tasks SET lease_expires_at=clock_timestamp() "
                    "-interval '1 second' WHERE id=%s",
                    (task_id,),
                )
            assert repo.recover_sources() == 1
        recovered = client.get(base + "/collections/by-key/one")
        assert recovered.status_code == 200
        assert recovered.json()["job"]["error_code"] == terminal
        assert recovered.json()["job"]["state"] == (
            "cancelled" if terminal == "cancelled" else "failed"
        )
        assert client.get(base + "/collections/" + task_id).json() == recovered.json()
