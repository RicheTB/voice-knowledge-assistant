"""Real PG source authorization, accounting, provenance and atomic index handoff."""

import hashlib
from datetime import UTC, datetime
from threading import Event

import psycopg
import pytest
from vka_core.import_jobs import ImportJobError, ImportRepository, documents_from_bytes
from vka_core.index_lifecycle import IndexRepository
from vka_core.queue import QueueRepository
from vka_core.source_extract import extract_source
from vka_core.source_jobs import SourceJobError, SourceRepository
from vka_core.workspace import WorkspaceRepository


@pytest.fixture
def repo(pg_dsn):
    repo = SourceRepository(pg_dsn)
    repo.migrate()
    WorkspaceRepository(pg_dsn).create_topic("owner", "topic", "合成主题")
    return repo


def upload(repo, source="one", text="合成资料", key="one"):
    return repo.submit_upload("owner", "topic", source, text.encode(), "text/plain", key)


def prepare(repo, text="合成资料", source="one", key="one"):
    receipt = upload(repo, source, text, key)
    task = repo.claim_source("worker")
    data = repo.payload(task["id"], task["lease_token"])
    raw = data["entries"][0]["raw"]
    extraction = extract_source(raw, "text/plain")
    repo.store_result(
        task["id"],
        task["lease_token"],
        source,
        raw,
        extraction,
        original_uri="upload:" + source,
        resolved_uri="upload:" + source,
        fetched_at=datetime.now(UTC).isoformat(),
    )
    return receipt, task


def publish(pg_dsn):
    repo = ImportRepository(pg_dsn)
    claim = repo.claim_import("indexer")
    data = repo.payload(claim["id"], claim["lease_token"])
    vectors = [[1.0] + [0.0] * 1023 for d in data["documents"] for _ in d["chunks"]]
    return repo.publish(claim["id"], claim["lease_token"], vectors)


def sql(pg_dsn, query, args=()):
    with psycopg.connect(pg_dsn) as conn:
        return conn.execute(query, args).fetchall()


def test_upload_to_index_provenance_is_versioned_and_noop_isolated(repo, pg_dsn):
    receipt, task = prepare(repo)
    assert repo.get_policy("owner", "topic")["mode"] == "local_only"
    assert repo.get_policy("owner", "topic")["search_provider"] == "not_configured"
    noop = QueueRepository(pg_dsn)
    assert noop.claim("noop") is None
    assert not noop.complete(task["id"], task["lease_token"])
    assert not noop.cancel(task["id"])
    assert noop.events(task["id"]) == []
    version = hashlib.sha256("合成资料".encode()).hexdigest()
    assert repo.provenance("owner", "topic", "one", version) is None
    prepared = repo.prepare_index(task["id"], task["lease_token"])
    assert prepared["phase"] == "index_queued" and prepared["state"] == "succeeded"
    assert repo.provenance("owner", "topic", "one", version) is None
    assert sql(pg_dsn, "SELECT extracted_text FROM vka_source.items") == [(None,)]
    assert sql(pg_dsn, "SELECT raw FROM vka_source.artifacts") == [("合成资料".encode(),)]
    result = publish(pg_dsn)
    assert result["result_current"]
    assert repo.get_source("owner", "topic", receipt["task_id"])["phase"] == "complete"
    provenance = repo.provenance("owner", "topic", "one", version)
    assert provenance["original_uri"] == "upload:one"
    assert provenance["raw_size"] == len("合成资料".encode())
    assert "raw" not in provenance and "extracted_text" not in provenance
    assert repo.provenance("other", "topic", "one", version) is None
    assert repo.get_source("other", "topic", receipt["task_id"]) is None
    assert upload(repo) == repo.get_source_by_key("owner", "topic", "one")
    IndexRepository(pg_dsn).delete_source("owner", "topic", "one")
    assert repo.provenance("owner", "topic", "one", version) is None
    with pytest.raises(SourceJobError, match="snapshot_stale"):
        upload(repo, key="deleted")


def test_same_content_different_sources_preserves_identity_and_complete_snapshot(repo, pg_dsn):
    _, first = prepare(repo)
    repo.prepare_index(first["id"], first["lease_token"])
    publish(pg_dsn)
    _, second = prepare(repo, source="two", key="two")
    repo.prepare_index(second["id"], second["lease_token"])
    publish(pg_dsn)
    assert sql(pg_dsn, "SELECT count(*) FROM vka_source.artifacts") == [(1,)]
    assert sql(pg_dsn, "SELECT count(*) FROM vka_vector.sources WHERE NOT deleted") == [(2,)]
    digest = hashlib.sha256("合成资料".encode()).hexdigest()
    assert repo.provenance("owner", "topic", "one", digest)["original_uri"] == "upload:one"
    assert repo.provenance("owner", "topic", "two", digest)["original_uri"] == "upload:two"


def test_idempotency_collision_and_raw_hash_distinct_from_text(repo, pg_dsn):
    raw = b"\xef\xbb\xbf" + "原文\r\n资料".encode()
    first = repo.submit_upload("owner", "topic", "one", raw, "text/plain", "one")
    assert repo.submit_upload("owner", "topic", "one", raw, "text/plain", "one") == first
    with pytest.raises(SourceJobError, match="idempotency_conflict"):
        repo.submit_upload("owner", "topic", "one", b"changed", "text/plain", "one")
    task = repo.claim_source("w")
    extraction = extract_source(raw, "text/plain")
    repo.store_result(
        task["id"],
        task["lease_token"],
        "one",
        raw,
        extraction,
        original_uri="upload:one",
        resolved_uri="upload:one",
        fetched_at=datetime.now(UTC).isoformat(),
    )
    prepared = repo.prepare_index(task["id"], task["lease_token"])
    assert prepared["index"]["inputs"][0]["raw_sha256"] != hashlib.sha256(raw).hexdigest()
    publish(pg_dsn)
    actual = repo.provenance(
        "owner", "topic", "one", hashlib.sha256(extraction["text"].encode()).hexdigest()
    )
    assert actual["raw_sha256"] == hashlib.sha256(raw).hexdigest()


def authorize(repo):
    return repo.set_policy(
        "owner", "topic", mode="progressive", allowed_hosts=["example.org"], ttl_seconds=600
    )


def url_run(repo, key="network"):
    return repo.submit_urls(
        "owner", "topic", [{"source_id": "web", "url": "https://example.org/a"}], key
    )


def test_network_requires_explicit_scope_each_request_counts_and_never_retries(repo, pg_dsn):
    with pytest.raises(SourceJobError, match="authorization_required"):
        url_run(repo)
    authorize(repo)
    with pytest.raises(SourceJobError, match="host_denied"):
        repo.submit_urls(
            "owner", "topic", [{"source_id": "web", "url": "https://other.org/a"}], "bad"
        )
    receipt = url_run(repo)
    task = repo.claim_source("network-worker")
    for _ in range(20):
        assert repo.admit_request(task["id"], task["lease_token"], "https://example.org/a")
    with pytest.raises(SourceJobError, match="attempt_limit"):
        repo.admit_request(task["id"], task["lease_token"], "https://example.org/a")
    assert repo.get_source("owner", "topic", receipt["task_id"])["request_count"] == 20
    assert sql(pg_dsn, "SELECT count(*) FROM vka_source.requests") == [(20,)]
    sql(
        pg_dsn,
        "UPDATE vka_queue.tasks SET lease_expires_at=clock_timestamp()-interval '1 second' "
        "WHERE id=%s RETURNING id",
        (task["id"],),
    )
    assert repo.recover_sources() == 1
    assert repo.claim_source("restarted") is None
    assert repo.get_source("owner", "topic", receipt["task_id"])["state"] == "failed"


@pytest.mark.parametrize("change", ["revoke", "expire", "cancel", "snapshot"])
def test_late_network_admission_cannot_survive_context_change(repo, pg_dsn, change):
    authorize(repo)
    url_run(repo)
    task = repo.claim_source("w")
    if change == "revoke":
        repo.set_policy("owner", "topic", mode="local_only", allowed_hosts=[], ttl_seconds=0)
    elif change == "expire":
        sql(
            pg_dsn,
            "UPDATE vka_source.policies SET expires_at=clock_timestamp()-interval '1 second' "
            "RETURNING revision",
        )
    elif change == "cancel":
        repo.cancel_source("owner", "topic", task["id"])
    else:
        sql(pg_dsn, "UPDATE vka_vector.scopes SET data_revision=data_revision+1 RETURNING scope_id")
    assert not repo.heartbeat(task["id"], task["lease_token"])
    with pytest.raises(SourceJobError):
        repo.admit_request(task["id"], task["lease_token"], "https://example.org/a")
    assert sql(pg_dsn, "SELECT count(*) FROM vka_source.requests") == [(0,)]


def test_url_result_requires_prior_admission_and_retains_exact_provenance(repo, pg_dsn):
    authorize(repo)
    url_run(repo)
    task = repo.claim_source("w")
    raw = b"<html><title>Guide</title><body>PG stores source material.</body></html>"
    parsed = extract_source(raw, "text/html")
    args = dict(
        original_uri="https://example.org/a",
        resolved_uri="https://example.org/b",
        fetched_at=datetime.now(UTC).isoformat(),
    )
    with pytest.raises(SourceJobError, match="invalid_source"):
        repo.store_result(task["id"], task["lease_token"], "web", raw, parsed, **args)
    repo.admit_request(task["id"], task["lease_token"], "https://example.org/a")
    repo.admit_request(task["id"], task["lease_token"], "https://example.org/b")
    repo.store_result(task["id"], task["lease_token"], "web", raw, parsed, **args)
    repo.prepare_index(task["id"], task["lease_token"])
    publish(pg_dsn)
    p = repo.provenance(
        "owner", "topic", "web", hashlib.sha256(parsed["text"].encode()).hexdigest()
    )
    assert p["original_uri"] == args["original_uri"] and p["resolved_uri"] == args["resolved_uri"]
    assert p["raw_sha256"] == hashlib.sha256(raw).hexdigest() and p["title"] == "Guide"


@pytest.mark.parametrize("change", ["policy", "cancel", "deadline"])
def test_prepared_index_remains_fenced_by_collection(repo, pg_dsn, change):
    _, task = prepare(repo)
    receipt = repo.prepare_index(task["id"], task["lease_token"])
    imports = ImportRepository(pg_dsn)
    child = imports.claim_import("indexer")
    payload = imports.payload(child["id"], child["lease_token"])
    vectors = [[1.0] + [0.0] * 1023 for d in payload["documents"] for _ in d["chunks"]]
    if change == "policy":
        authorize(repo)
    elif change == "cancel":
        assert repo.cancel_source("owner", "topic", task["id"])
    else:
        sql(
            pg_dsn,
            "UPDATE vka_queue.tasks SET deadline_at=clock_timestamp()-interval '1 second' "
            "WHERE id=%s RETURNING id",
            (child["id"],),
        )
    with pytest.raises(ImportJobError):
        imports.publish(child["id"], child["lease_token"], vectors)
    assert sql(pg_dsn, "SELECT count(*) FROM vka_vector.sources") == [(0,)]
    assert receipt["phase"] == "index_queued"


def test_handoff_rollback_on_stop_keeps_no_partial_index_job(repo, pg_dsn, monkeypatch):
    _, task = prepare(repo)
    event = Event()
    original = repo._public

    def stop_after_final_write(conn, row):
        result = original(conn, row)
        event.set()
        return result

    monkeypatch.setattr(repo, "_public", stop_after_final_write)
    with pytest.raises(SourceJobError, match="stopped"):
        repo.prepare_index(task["id"], task["lease_token"], stop=event)
    assert sql(pg_dsn, "SELECT count(*) FROM vka_queue.import_jobs") == [(0,)]
    assert sql(pg_dsn, "SELECT extracted_text FROM vka_source.items") == [("合成资料",)]
    assert sql(pg_dsn, "SELECT state FROM vka_queue.tasks") == [("running",)]


def test_raw_capacity_and_complete_snapshot_chunk_limit_fail_explicitly(repo, pg_dsn, monkeypatch):
    from vka_core import source_jobs

    monkeypatch.setattr(source_jobs, "MAX_TOPIC_RAW", 3)
    with pytest.raises(SourceJobError, match="content_limit"):
        upload(repo)
    assert sql(pg_dsn, "SELECT count(*) FROM vka_source.artifacts") == [(0,)]
    monkeypatch.setattr(source_jobs, "MAX_TOPIC_RAW", 200 * 1024**2)
    imports = ImportRepository(pg_dsn)
    old = documents_from_bytes([dict(source_id="old", raw=b"a" * (224 * 63 + 256))])
    imports.submit("owner", "topic", old, "existing")
    publish(pg_dsn)
    _, task = prepare(repo)
    with pytest.raises(SourceJobError, match="content_limit"):
        repo.prepare_index(task["id"], task["lease_token"])
    assert sql(pg_dsn, "SELECT count(*) FROM vka_queue.import_jobs") == [(1,)]
