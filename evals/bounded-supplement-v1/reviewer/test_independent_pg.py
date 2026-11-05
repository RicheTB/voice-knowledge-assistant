"""Independent synthetic PG checks for DEV019 contract and migration boundaries."""
from datetime import UTC, datetime
import hashlib
from pathlib import Path
from threading import Event
from uuid import uuid4

import psycopg
import pytest
from vka_core.import_jobs import ImportRepository
from vka_core.queue import QueueRepository
from vka_core.source_extract import extract_source
from vka_core.source_jobs import SourceJobError, SourceRepository
from vka_core.workspace import WorkspaceRepository

ROOT = Path(__file__).resolve().parents[3]
URL = "https://example.org/reviewer"
SOURCE = "web-" + hashlib.sha256(URL.encode()).hexdigest()


def query(dsn, sql, args=()):
    with psycopg.connect(dsn) as conn:
        cursor = conn.execute(sql, args)
        return cursor.fetchall() if cursor.description else []


@pytest.fixture
def repo(pg_dsn):
    repo = SourceRepository(pg_dsn)
    repo.migrate()
    WorkspaceRepository(pg_dsn).create_topic("review", "topic", "Synthetic")
    repo.set_policy("review", "topic", mode="progressive", allowed_hosts=["example.org"],
                    ttl_seconds=600)
    return repo


def collected(repo, key="review"):
    receipt = repo.submit_supplement("review", "topic", [URL], key, question="Synthetic gap?",
                                     gap_kind="missing_evidence", request_limit=1, run_seconds=120)
    task = repo.claim_source("review")
    assert str(task["id"]) == receipt["task_id"]
    repo.admit_request(task["id"], task["lease_token"], URL)
    repo.store_result(task["id"], task["lease_token"], SOURCE, b"synthetic text",
                      extract_source(b"synthetic text", "text/plain"), original_uri=URL,
                      resolved_uri=URL, fetched_at=datetime.now(UTC).isoformat())
    return task


def publish_initial(repo, dsn):
    task = collected(repo, "initial")
    repo.prepare_index(task["id"], task["lease_token"])
    imports = ImportRepository(dsn)
    child = imports.claim_import("review-index")
    docs = imports.payload(child["id"], child["lease_token"])["documents"]
    imports.publish(child["id"], child["lease_token"],
                    [[1.0] + [0.0] * 1023 for doc in docs for _ in doc["chunks"]])


def test_queue_only_migrate_and_noop_completion_without_vector(pg_dsn):
    queue = QueueRepository(pg_dsn)
    queue.migrate()
    queue.migrate()
    assert query(pg_dsn, "SELECT to_regnamespace('vka_vector')") == [(None,)]
    queue.enqueue("review-noop")
    task = queue.claim("review")
    assert queue.renew(task["id"], task["lease_token"])
    assert queue.complete(task["id"], task["lease_token"])
    assert queue.get(task["id"])["state"] == "succeeded"


def test_upgrade_preserves_ordinary_request_fingerprint(repo, pg_dsn):
    # Independent v003 fingerprint oracle; no calls to the implementation hash helper.
    import json
    spec = [{"kind": "url", "source_id": "old-source", "url": URL}]
    expected = hashlib.sha256(json.dumps(spec, ensure_ascii=False, sort_keys=True,
                                       separators=(",", ":")).encode()).hexdigest()
    old = repo.submit_urls("review", "topic", [{"source_id": "old-source", "url": URL}], "old-key")
    assert query(pg_dsn, "SELECT request_sha256 FROM vka_source.runs WHERE task_id=%s",
                 (old["task_id"],)) == [(expected,)]
    repo.migrate()
    assert repo.submit_urls("review", "topic", [{"source_id": "old-source", "url": URL}],
                            "old-key") == old
    assert "supplement" not in old


def test_index_child_obeys_single_attempt_contract(repo, pg_dsn):
    task = collected(repo)
    result = repo.prepare_index(task["id"], task["lease_token"])
    imports = ImportRepository(pg_dsn)
    child = imports.claim_import("first-index-attempt")
    query(pg_dsn, "UPDATE vka_queue.tasks SET lease_expires_at=clock_timestamp()-interval '1 second' "
                  "WHERE id=%s", (child["id"],))
    assert imports.recover_expired(kind="txt_import", retry_delay_seconds=0) == 1
    recovered = imports.get_import("review", "topic", result["index"]["task_id"])
    assert recovered["state"] == "failed", recovered
    assert imports.claim_import("unapproved-second-attempt") is None


def test_ordinary_index_child_retains_three_attempts(repo, pg_dsn):
    repo.submit_urls("review", "topic", [{"source_id": SOURCE, "url": URL}], "ordinary")
    task = repo.claim_source("ordinary")
    repo.admit_request(task["id"], task["lease_token"], URL)
    repo.store_result(task["id"], task["lease_token"], SOURCE, b"ordinary",
                      extract_source(b"ordinary", "text/plain"), original_uri=URL,
                      resolved_uri=URL, fetched_at=datetime.now(UTC).isoformat())
    result = repo.prepare_index(task["id"], task["lease_token"])
    assert query(pg_dsn, "SELECT max_attempts FROM vka_queue.tasks WHERE id=%s",
                 (result["index"]["task_id"],)) == [(3,)]


def test_actual_asgi_worker_publication_and_unchanged_stop(repo, pg_dsn, monkeypatch):
    import logging
    from fastapi.testclient import TestClient
    from test_source_routes import build_app, TOKEN
    from vka_core import source_worker

    calls = []

    def synthetic_fetch(url, *, allowed_hosts, on_attempt, heartbeat, stop, wall_seconds):
        assert url == URL and allowed_hosts == ["example.org"]
        assert heartbeat() and not stop.is_set() and 0 < wall_seconds <= 30
        assert on_attempt(url)
        calls.append(url)
        return dict(raw=b"<html><body><p>Synthetic reviewer evidence.</p></body></html>",
                    media_type="text/html", original_uri=url, resolved_uri=url,
                    fetched_at=datetime.now(UTC).isoformat())

    monkeypatch.setattr(source_worker, "fetch_supervised", synthetic_fetch)
    app, transport = build_app(repo)
    app.state.settings.api_owner_id = "review"
    with TestClient(transport, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 1),
                    headers={"Authorization": "Bearer " + TOKEN}) as client:
        for key in ("first", "repeat"):
            body = dict(key=key, question="Synthetic gap?", gap_kind="missing_evidence",
                        urls=[URL], request_limit=1, run_seconds=30)
            response = client.post("/v1/topics/topic/supplements", json=body)
            assert response.status_code == 202, response.text
            assert source_worker.poll_sources(repo, "real-worker", Event(), logging.getLogger("review")) == 0
            current = client.get(f"/v1/topics/topic/collections/by-key/{key}").json()["job"]
            if key == "first":
                assert current["phase"] == "index_queued"
                imports = ImportRepository(pg_dsn)
                child = imports.claim_import("synthetic-encoder")
                docs = imports.payload(child["id"], child["lease_token"])["documents"]
                assert docs[0]["normalized_text"] == "Synthetic reviewer evidence."
                imports.publish(child["id"], child["lease_token"],
                                [[1.0] + [0.0] * 1023 for doc in docs for _ in doc["chunks"]])
                assert client.get(f"/v1/topics/topic/collections/by-key/{key}").json()["job"]["phase"] == "complete"
            else:
                assert current["state"] == "succeeded" and current["phase"] == "no_new_information"
                assert current["index"] is None and current["error_code"] is None
        assert calls == [URL, URL]
        assert query(pg_dsn, "SELECT count(*) FROM vka_queue.import_jobs") == [(1,)]
        assert query(pg_dsn, "SELECT count(*) FROM vka_vector.generations") == [(1,)]


@pytest.mark.parametrize("change", ["data_revision", "index_revision", "wrong_scope", "wrong_hash", "missing_item"])
def test_sql_unchanged_completion_cannot_bypass_current_snapshot(repo, pg_dsn, change):
    publish_initial(repo, pg_dsn)
    task = collected(repo, "unchanged")
    with psycopg.connect(pg_dsn) as conn:
        conn.execute("UPDATE vka_source.runs SET no_new_information=true WHERE task_id=%s", (task["id"],))
        if change in ("data_revision", "index_revision"):
            conn.execute(f"UPDATE vka_source.runs SET base_{change}=base_{change}+1 WHERE task_id=%s", (task["id"],))
        elif change == "wrong_scope":
            conn.execute("UPDATE vka_vector.sources SET deleted=true WHERE owner_id='review'")
        elif change == "wrong_hash":
            conn.execute("UPDATE vka_source.items SET version_sha256=%s WHERE task_id=%s", ("0" * 64, task["id"]))
        else:
            conn.execute("DELETE FROM vka_source.items WHERE task_id=%s", (task["id"],))
        with pytest.raises(psycopg.Error, match="collection index task or unchanged supplement"):
            conn.execute("UPDATE vka_queue.tasks SET state='succeeded',lease_token=NULL,lease_expires_at=NULL,worker_id=NULL WHERE id=%s", (task["id"],))
        conn.rollback()


@pytest.mark.parametrize("change", ["revoke", "cancel", "deadline", "stale", "stop"])
def test_unchanged_path_fences_without_success_event(repo, pg_dsn, change):
    publish_initial(repo, pg_dsn)
    task = collected(repo, "unchanged")
    stop = Event()
    if change == "revoke":
        repo.set_policy("review", "topic", mode="local_only", allowed_hosts=[], ttl_seconds=0)
    elif change == "cancel":
        repo.cancel_source("review", "topic", task["id"])
    elif change == "deadline":
        query(pg_dsn, "UPDATE vka_queue.tasks SET deadline_at=clock_timestamp()-interval '1 second' WHERE id=%s", (task["id"],))
    elif change == "stale":
        query(pg_dsn, "UPDATE vka_vector.scopes SET index_revision=index_revision+1")
    else:
        stop.set()
    with pytest.raises(SourceJobError):
        repo.prepare_index(task["id"], task["lease_token"], stop=stop)
    assert query(pg_dsn, "SELECT count(*) FROM vka_queue.events WHERE task_id=%s AND state='succeeded'", (task["id"],)) == [(0,)]
    assert query(pg_dsn, "SELECT no_new_information,result_import_id FROM vka_source.runs WHERE task_id=%s", (task["id"],)) == [(False, None)]
