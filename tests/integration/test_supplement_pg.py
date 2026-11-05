"""DEV019 author regressions: real disposable PG, synthetic extraction/vectors.

No downloader, model, vendor SDK, signal probe, or live HTTP endpoint is invoked.
The pg_dsn fixture requires the repository's explicitly owned scratch cluster.
"""

import hashlib
import logging
from datetime import UTC, datetime, timedelta
from threading import Event
from uuid import uuid4

import psycopg
import pytest
from vka_core import source_worker
from vka_core.import_jobs import ImportJobError, ImportRepository
from vka_core.source_extract import extract_source
from vka_core.source_jobs import SourceJobError, SourceRepository
from vka_core.workspace import WorkspaceRepository

OWNER, SCOPE = "owner", "topic"
A, B, C = ("https://example.org/" + path for path in ("a", "b", "c"))
QUESTION = "这项约定有哪些证据？"


def query(dsn, statement, parameters=()):
    with psycopg.connect(dsn) as conn:
        return conn.execute(statement, parameters).fetchall()


def source_id(canonical_url):
    # Independent oracle: callers supply literal expected canonical URLs.
    return "web-" + hashlib.sha256(canonical_url.encode()).hexdigest()


def authorize(repo, owner=OWNER, scope=SCOPE):
    return repo.set_policy(
        owner, scope, mode="progressive", allowed_hosts=["example.org"], ttl_seconds=600
    )


@pytest.fixture
def repo(pg_dsn):
    result = SourceRepository(pg_dsn)
    result.migrate()
    WorkspaceRepository(pg_dsn).create_topic(OWNER, SCOPE, "合成补采主题")
    authorize(result)
    return result


def submit(repo, urls=None, key="supplement", *, owner=OWNER, scope=SCOPE, **overrides):
    limits = dict(question=QUESTION, gap_kind="missing_evidence", request_limit=5, run_seconds=120)
    limits.update(overrides)
    return repo.submit_supplement(owner, scope, [A] if urls is None else urls, key, **limits)


def store(repo, task, url, raw):
    repo.admit_request(task["id"], task["lease_token"], url)
    repo.store_result(
        task["id"],
        task["lease_token"],
        source_id(url),
        raw,
        extract_source(raw, "text/plain"),
        original_uri=url,
        resolved_uri=url,
        fetched_at=datetime.now(UTC).isoformat(),
    )


def collected(repo, pages, key="supplement", **limits):
    receipt = submit(repo, list(pages), key, **limits)
    task = repo.claim_source("synthetic-collector")
    assert str(task["id"]) == receipt["task_id"]
    payload = repo.payload(task["id"], task["lease_token"])
    assert {entry["url"]: entry["source_id"] for entry in payload["entries"]} == {
        url: source_id(url) for url in pages
    }
    for url, raw in pages.items():
        store(repo, task, url, raw)
    return receipt, task


def prepared(repo, pages, key="supplement", **limits):
    receipt, task = collected(repo, pages, key, **limits)
    result = repo.prepare_index(task["id"], task["lease_token"])
    assert result["task_id"] == receipt["task_id"]
    return result, task


def claim_index(dsn, receipt):
    imports = ImportRepository(dsn)
    child = imports.claim_import("synthetic-indexer")
    assert child is not None and str(child["id"]) == receipt["index"]["task_id"]
    documents = imports.payload(child["id"], child["lease_token"])["documents"]
    vectors = [[1.0] + [0.0] * 1023 for doc in documents for _ in doc["chunks"]]
    return imports, child, documents, vectors


def publish(dsn, receipt):
    imports, child, documents, vectors = claim_index(dsn, receipt)
    assert imports.publish(child["id"], child["lease_token"], vectors)["result_current"]
    return documents


def facts(dsn):
    """Capture identities/revisions, including historical rows, without timestamps."""
    return {
        "scope": query(
            dsn,
            "SELECT data_revision,index_revision,active_generation_id FROM vka_vector.scopes "
            "WHERE owner_id=%s AND scope_id=%s",
            (OWNER, SCOPE),
        ),
        "sources": query(
            dsn, "SELECT source_id,current_version_id,deleted FROM vka_vector.sources ORDER BY 1"
        ),
        "versions": query(
            dsn, "SELECT source_id,version_id,version_sha256 FROM vka_vector.versions ORDER BY 1,2"
        ),
        "generations": query(
            dsn, "SELECT generation_id,state FROM vka_vector.generations ORDER BY 1"
        ),
        "imports": query(dsn, "SELECT task_id FROM vka_queue.import_jobs ORDER BY 1"),
    }


def change_context(repo, dsn, change, task):
    if change == "revoke":
        repo.set_policy(OWNER, SCOPE, mode="local_only", allowed_hosts=[], ttl_seconds=0)
    elif change == "expire":
        query(
            dsn,
            "UPDATE vka_source.policies SET expires_at=clock_timestamp()-interval '1 second' "
            "RETURNING revision",
        )
    elif change == "policy_revision":
        authorize(repo)
    elif change in {"data_revision", "index_revision"}:
        # Closed test values only; never interpolate external data into SQL.
        query(dsn, f"UPDATE vka_vector.scopes SET {change}={change}+1 RETURNING scope_id")
    elif change == "cancel":
        assert repo.cancel_source(OWNER, SCOPE, task["parent_id"])
    else:
        column = {"lease": "lease_expires_at", "deadline": "deadline_at"}[change]
        query(
            dsn,
            f"UPDATE vka_queue.tasks SET {column}=clock_timestamp()-interval '1 second' "
            "WHERE id=%s RETURNING id",
            (task["id"],),
        )


def test_canonical_ids_and_metadata_survive_by_key_and_repository_restart(repo, pg_dsn):
    canonical = "https://example.org/"
    first = submit(repo, ["HTTPS://EXAMPLE.ORG", B], question="  " + QUESTION + "  ")
    assert set(first["source_ids"]) == {source_id(canonical), source_id(B)}
    assert first["supplement"] == dict(
        question=QUESTION, gap_kind="missing_evidence", request_limit=5, run_seconds=120
    )
    assert submit(repo, [B, canonical]) == first
    restarted = SourceRepository(pg_dsn)
    assert restarted.get_source_by_key(OWNER, SCOPE, "supplement") == first
    assert restarted.get_source(OWNER, SCOPE, first["task_id"]) == first
    assert query(pg_dsn, "SELECT count(*) FROM vka_source.runs") == [(1,)]
    task = restarted.claim_source("collector")
    entries = restarted.payload(task["id"], task["lease_token"])["entries"]
    assert {entry["url"] for entry in entries} == {canonical, B}
    assert all(QUESTION not in entry["url"] for entry in entries)


@pytest.mark.parametrize(
    "changed",
    [
        {"question": "另一个问题"},
        {"gap_kind": "stale_evidence"},
        {"request_limit": 6},
        {"run_seconds": 121},
        {"urls": [B]},
    ],
)
def test_idempotency_conflict_covers_every_supplement_input(repo, pg_dsn, changed):
    original = submit(repo)
    with pytest.raises(SourceJobError, match="idempotency_conflict"):
        submit(repo, **changed)
    assert repo.get_source_by_key(OWNER, SCOPE, "supplement") == original
    assert query(pg_dsn, "SELECT count(*) FROM vka_source.runs") == [(1,)]


@pytest.mark.parametrize("first_kind", ["ordinary", "supplement"])
def test_ordinary_and_supplement_keys_share_recovery_namespace(repo, first_kind):
    def ordinary():
        return repo.submit_urls(OWNER, SCOPE, [{"source_id": source_id(A), "url": A}], "shared")

    def supplement():
        return submit(repo, key="shared")

    first, second = (ordinary, supplement) if first_kind == "ordinary" else (supplement, ordinary)
    receipt = first()
    with pytest.raises(SourceJobError, match="idempotency_conflict"):
        second()
    assert repo.get_source_by_key(OWNER, SCOPE, "shared") == receipt
    assert ("supplement" in receipt) == (first_kind == "supplement")


@pytest.mark.parametrize(
    "invalid",
    [
        {"request_limit": 0},
        {"request_limit": 21},
        {"request_limit": True},
        {"request_limit": 1.0},
        {"request_limit": "2"},
        {"request_limit": 1, "urls": [A, B]},
        {"run_seconds": 29},
        {"run_seconds": 601},
        {"run_seconds": True},
        {"run_seconds": 30.0},
        {"run_seconds": "30"},
        {"question": "   "},
        {"question": "问" * 2001},
        {"question": "bad\nquestion"},
        {"question": "bad\x00question"},
        {"question": "bad\x85question"},
        {"gap_kind": "inferred_gap"},
        {"urls": []},
        {"urls": [A] * 6},
        {"urls": [A, A]},
        {"urls": ["HTTPS://EXAMPLE.ORG", "https://example.org/"]},
        {"urls": ["http://example.org/a"]},
        {"urls": ["https://example.org/" + "a" * 2048]},
    ],
)
def test_invalid_supplement_is_rejected_before_any_task_is_persisted(repo, pg_dsn, invalid):
    with pytest.raises((ValueError, SourceJobError)):
        submit(repo, **invalid)
    assert query(pg_dsn, "SELECT count(*) FROM vka_source.runs") == [(0,)]
    assert query(pg_dsn, "SELECT count(*) FROM vka_queue.tasks") == [(0,)]


@pytest.mark.parametrize("request_limit,seconds", [(1, 30), (20, 600)])
def test_valid_numeric_boundaries_are_persisted_without_expansion(
    repo, pg_dsn, request_limit, seconds
):
    before = query(pg_dsn, "SELECT clock_timestamp()")[0][0]
    receipt = submit(repo, request_limit=request_limit, run_seconds=seconds, question="😀" * 2000)
    after = query(pg_dsn, "SELECT clock_timestamp()")[0][0]
    assert receipt["supplement"]["request_limit"] == request_limit
    assert receipt["supplement"]["run_seconds"] == seconds
    deadline_seconds, max_attempts, deadline = query(
        pg_dsn,
        "SELECT deadline_seconds,max_attempts,deadline_at FROM vka_queue.tasks WHERE id=%s",
        (receipt["task_id"],),
    )[0]
    assert (deadline_seconds, max_attempts) == (seconds, 1)
    # INSERT timestamp expressions can differ; bracket submission with the DB wall clock.
    assert before + timedelta(seconds=seconds) <= deadline <= after + timedelta(seconds=seconds)


def test_same_url_normalized_versions_stop_without_index_or_fact_changes(repo, pg_dsn):
    pages = {A: "Café\n资料".encode(), B: "第二份资料".encode()}
    initial, _ = prepared(repo, pages, "initial")
    publish(pg_dsn, initial)
    before = facts(pg_dsn)
    # BOM, NFC and CRLF differ in raw bytes, but the current normalized text is identical.
    repeated = {A: "\ufeffCafe\u0301\r\n资料".encode(), B: pages[B]}
    result, task = prepared(repo, repeated, "unchanged", request_limit=2)
    assert result["phase"] == "no_new_information"
    assert result["state"] == "succeeded"
    assert result["index"] is None and result["error_code"] is None
    assert result["request_count"] == 2
    assert set(result["source_ids"]) == {source_id(A), source_id(B)}
    assert facts(pg_dsn) == before
    assert ImportRepository(pg_dsn).claim_import("must-not-index") is None
    assert query(
        pg_dsn,
        "SELECT no_new_information,result_import_id FROM vka_source.runs WHERE task_id=%s",
        (task["id"],),
    ) == [(True, None)]
    assert query(
        pg_dsn, "SELECT extracted_text FROM vka_source.items WHERE task_id=%s", (task["id"],)
    ) == [(None,), (None,)]
    restarted = SourceRepository(pg_dsn)
    assert restarted.get_source_by_key(OWNER, SCOPE, "unchanged") == result
    assert submit(restarted, [B, A], "unchanged", request_limit=2) == result
    assert facts(pg_dsn) == before


@pytest.mark.parametrize("revision", ["data_revision", "index_revision"])
def test_no_new_information_receipt_becomes_stale_after_scope_revision(repo, pg_dsn, revision):
    initial, _ = prepared(repo, {A: b"same"}, "initial")
    publish(pg_dsn, initial)
    unchanged, _ = prepared(repo, {A: b"same"}, "unchanged")
    assert unchanged["phase"] == "no_new_information"
    change_context(repo, pg_dsn, revision, {})
    receipt = repo.get_source(OWNER, SCOPE, unchanged["task_id"])
    assert receipt["phase"] == "index_stale" and receipt["state"] == "succeeded"
    assert receipt["index"] is None and receipt["error_code"] is None
    assert repo.get_source_by_key(OWNER, SCOPE, "unchanged") == receipt


def test_partial_change_keeps_selected_ids_and_builds_full_topic_snapshot(repo, pg_dsn):
    original = {A: b"first", B: b"second", C: b"outside this supplement"}
    initial, _ = prepared(repo, original, "initial")
    publish(pg_dsn, initial)
    before = facts(pg_dsn)
    update, _ = prepared(repo, {A: b"first revised", B: original[B]}, "partial")
    assert update["phase"] == "index_queued"
    assert set(update["source_ids"]) == {source_id(A), source_id(B)}
    assert {doc["source_id"] for doc in update["index"]["inputs"]} == {
        source_id(A),
        source_id(B),
        source_id(C),
    }
    docs = publish(pg_dsn, update)
    assert {doc["source_id"]: doc["normalized_text"] for doc in docs} == {
        source_id(A): "first revised",
        source_id(B): "second",
        source_id(C): "outside this supplement",
    }
    after = facts(pg_dsn)
    assert len(after["sources"]) == 3 and len(after["versions"]) == 4
    previous = {row[0]: row[1] for row in before["sources"]}
    current = {row[0]: row[1] for row in after["sources"]}
    assert current[source_id(A)] != previous[source_id(A)]
    assert all(current[source_id(url)] == previous[source_id(url)] for url in (B, C))
    assert repo.get_source(OWNER, SCOPE, update["task_id"])["phase"] == "complete"


def test_different_url_same_content_is_new_source_with_separate_provenance(repo, pg_dsn):
    raw = b"Identical text from two independent URLs."
    initial, _ = prepared(repo, {A: raw}, "initial")
    publish(pg_dsn, initial)
    new_source, _ = prepared(repo, {B: raw}, "different-url")
    assert new_source["phase"] == "index_queued"
    assert new_source["source_ids"] == [source_id(B)]
    docs = publish(pg_dsn, new_source)
    assert {doc["source_id"] for doc in docs} == {source_id(A), source_id(B)}
    assert len({doc["version_sha256"] for doc in docs}) == 1
    assert query(pg_dsn, "SELECT count(*) FROM vka_source.artifacts") == [(1,)]
    assert query(pg_dsn, "SELECT count(*) FROM vka_vector.sources WHERE NOT deleted") == [(2,)]
    digest = hashlib.sha256(raw).hexdigest()
    for url in (A, B):
        provenance = repo.provenance(OWNER, SCOPE, source_id(url), digest)
        assert provenance["original_uri"] == provenance["resolved_uri"] == url
        assert provenance["raw_sha256"] == digest


def test_historical_same_url_version_is_not_mistaken_for_current_content(repo, pg_dsn):
    for key, raw in (("v1", b"original"), ("v2", b"revised")):
        receipt, _ = prepared(repo, {A: raw}, key)
        publish(pg_dsn, receipt)
    reverted, _ = prepared(repo, {A: b"original"}, "v1-again")
    assert reverted["phase"] == "index_queued" and reverted["index"] is not None
    docs = publish(pg_dsn, reverted)
    assert docs[0]["normalized_text"] == "original"
    assert repo.get_source(OWNER, SCOPE, reverted["task_id"])["phase"] == "complete"


def test_missing_result_cannot_short_circuit_to_no_new_information(repo, pg_dsn):
    initial, _ = prepared(repo, {A: b"first", B: b"second"}, "initial")
    publish(pg_dsn, initial)
    receipt = submit(repo, [A, B], "incomplete")
    task = repo.claim_source("collector")
    store(repo, task, A, b"first")
    before = facts(pg_dsn)
    with pytest.raises(SourceJobError, match="invalid_source"):
        repo.prepare_index(task["id"], task["lease_token"])
    assert facts(pg_dsn) == before
    assert repo.get_source(OWNER, SCOPE, receipt["task_id"])["state"] == "running"


def test_child_index_failure_never_looks_complete(repo, pg_dsn):
    receipt, _ = prepared(repo, {A: b"synthetic"})
    imports, child, _, _ = claim_index(pg_dsn, receipt)
    before = facts(pg_dsn)
    assert imports.fail_import(child["id"], child["lease_token"], "index_failed")
    result = repo.get_source(OWNER, SCOPE, receipt["task_id"])
    assert result["phase"] == "index_failed"
    assert result["index"]["error_code"] == "index_failed"
    assert not result["index"]["result_current"]
    assert facts(pg_dsn) == before


def test_ordinary_uploads_keep_original_receipt_shape_and_reindex_behavior(repo, pg_dsn):
    for key in ("initial-upload", "same-upload"):
        receipt = repo.submit_upload(OWNER, SCOPE, "local", b"same", "text/plain", key)
        assert "supplement" not in receipt
        task = repo.claim_source("local-collector")
        repo.store_result(
            task["id"],
            task["lease_token"],
            "local",
            b"same",
            extract_source(b"same", "text/plain"),
            original_uri="upload:local",
            resolved_uri="upload:local",
            fetched_at=datetime.now(UTC).isoformat(),
        )
        prepared_receipt = repo.prepare_index(task["id"], task["lease_token"])
        assert prepared_receipt["phase"] == "index_queued"
        assert "supplement" not in prepared_receipt
        publish(pg_dsn, prepared_receipt)
        assert "supplement" not in repo.get_source_by_key(OWNER, SCOPE, key)


def test_authorization_owner_scope_and_key_recovery_are_isolated(repo, pg_dsn):
    workspace = WorkspaceRepository(pg_dsn)
    for owner, scope in (("other", SCOPE), (OWNER, "other-topic")):
        workspace.create_topic(owner, scope, "隔离主题")
        with pytest.raises(SourceJobError, match="authorization_required"):
            submit(repo, owner=owner, scope=scope)
    with pytest.raises(SourceJobError, match="host_denied"):
        submit(repo, ["https://other.org/a"], "denied-host")
    first = submit(repo)
    for owner, scope in (("other", SCOPE), (OWNER, "other-topic")):
        assert repo.get_source(owner, scope, first["task_id"]) is None
        assert repo.get_source_by_key(owner, scope, "supplement") is None
        assert not repo.cancel_source(owner, scope, first["task_id"])
        authorize(repo, owner, scope)
        other = submit(repo, owner=owner, scope=scope)
        assert other["task_id"] != first["task_id"]
        assert other["source_ids"] == first["source_ids"]
    assert repo.get_source(OWNER, SCOPE, first["task_id"]) == first


def test_each_redirect_consumes_exact_user_request_budget(repo, pg_dsn):
    receipt = submit(repo, request_limit=2)
    task = repo.claim_source("collector")
    for url in (A, B):
        assert repo.admit_request(task["id"], task["lease_token"], url)
    with pytest.raises(SourceJobError, match="attempt_limit"):
        repo.admit_request(task["id"], task["lease_token"], C)
    assert query(pg_dsn, "SELECT sequence,uri FROM vka_source.requests ORDER BY sequence") == [
        (1, A),
        (2, B),
    ]
    assert repo.get_source(OWNER, SCOPE, receipt["task_id"])["request_count"] == 2


@pytest.mark.parametrize(
    "change",
    [
        "revoke",
        "expire",
        "policy_revision",
        "data_revision",
        "index_revision",
        "cancel",
        "lease",
        "deadline",
    ],
)
def test_context_change_fences_requests_results_and_index_handoff(repo, pg_dsn, change):
    receipt, task = collected(repo, {A: b"synthetic"})
    task["parent_id"] = receipt["task_id"]
    change_context(repo, pg_dsn, change, task)
    before = facts(pg_dsn)
    with pytest.raises(SourceJobError):
        repo.admit_request(task["id"], task["lease_token"], B)
    with pytest.raises(SourceJobError):
        repo.store_result(
            task["id"],
            task["lease_token"],
            source_id(A),
            b"late",
            extract_source(b"late", "text/plain"),
            original_uri=A,
            resolved_uri=A,
            fetched_at=datetime.now(UTC).isoformat(),
        )
    with pytest.raises(SourceJobError):
        repo.prepare_index(task["id"], task["lease_token"])
    assert not repo.heartbeat(task["id"], task["lease_token"])
    assert facts(pg_dsn) == before
    assert query(pg_dsn, "SELECT count(*) FROM vka_source.requests") == [(1,)]
    assert repo.get_source(OWNER, SCOPE, receipt["task_id"])["phase"] != "complete"


@pytest.mark.parametrize(
    "change",
    [
        "revoke",
        "expire",
        "policy_revision",
        "data_revision",
        "index_revision",
        "cancel",
        "lease",
        "deadline",
    ],
)
def test_prepared_supplement_cannot_publish_after_fence_changes(repo, pg_dsn, change):
    receipt, parent = prepared(repo, {A: b"synthetic"})
    imports, child, _, vectors = claim_index(pg_dsn, receipt)
    child["parent_id"] = parent["id"]
    change_context(repo, pg_dsn, change, child)
    before = facts(pg_dsn)
    with pytest.raises(ImportJobError):
        imports.publish(child["id"], child["lease_token"], vectors)
    assert facts(pg_dsn) == before
    assert query(
        pg_dsn,
        "SELECT count(*) FROM vka_queue.events WHERE task_id=%s AND state='succeeded'",
        (child["id"],),
    ) == [(0,)]
    assert repo.get_source(OWNER, SCOPE, receipt["task_id"])["phase"] != "complete"


def test_collection_deadline_includes_queue_wait_and_is_inherited_by_child(repo, pg_dsn):
    receipt = submit(repo, run_seconds=30)
    # Simulate time spent queued without sleeps or resetting the user runtime on claim.
    query(
        pg_dsn,
        "UPDATE vka_queue.tasks SET deadline_at=clock_timestamp()+interval '10 seconds' "
        "WHERE id=%s RETURNING id",
        (receipt["task_id"],),
    )
    deadline = query(
        pg_dsn, "SELECT deadline_at FROM vka_queue.tasks WHERE id=%s", (receipt["task_id"],)
    )[0][0]
    parent = repo.claim_source("collector")
    assert parent["deadline_at"] == deadline
    assert 0 < repo.payload(parent["id"], parent["lease_token"])["remaining_seconds"] <= 10
    store(repo, parent, A, b"synthetic")
    result = repo.prepare_index(parent["id"], parent["lease_token"])
    child_id = result["index"]["task_id"]
    assert query(pg_dsn, "SELECT deadline_at FROM vka_queue.tasks WHERE id=%s", (child_id,)) == [
        (deadline,)
    ]
    imports, child, _, vectors = claim_index(pg_dsn, result)
    assert child["deadline_at"] == deadline
    query(
        pg_dsn,
        "UPDATE vka_queue.tasks SET deadline_at=clock_timestamp()-interval '1 second' "
        "WHERE id=%s RETURNING id",
        (child_id,),
    )
    before = facts(pg_dsn)
    with pytest.raises(ImportJobError, match="lease_lost"):
        imports.publish(child["id"], child["lease_token"], vectors)
    assert facts(pg_dsn) == before
    assert repo.get_source(OWNER, SCOPE, receipt["task_id"])["phase"] != "complete"


def test_expired_collection_is_terminal_and_never_retried(repo, pg_dsn):
    receipt = submit(repo)
    task = repo.claim_source("collector")
    change_context(repo, pg_dsn, "lease", task)
    assert repo.recover_sources() == 1
    assert repo.claim_source("restart") is None
    recovered = repo.get_source_by_key(OWNER, SCOPE, "supplement")
    assert recovered["task_id"] == receipt["task_id"] and recovered["state"] == "failed"
    assert recovered["index"] is None
    assert submit(repo) == recovered
    assert query(pg_dsn, "SELECT attempts,max_attempts FROM vka_queue.tasks") == [(1, 1)]


def test_cancelled_queued_supplement_is_recoverable_without_collection(repo):
    receipt = submit(repo)
    assert repo.cancel_source(OWNER, SCOPE, receipt["task_id"])
    assert repo.claim_source("collector") is None
    recovered = repo.get_source_by_key(OWNER, SCOPE, "supplement")
    assert recovered["state"] == "cancelled" and recovered["phase"] == "cancelled"
    assert recovered["error_code"] == "cancelled" and recovered["index"] is None
    assert recovered["supplement"] == receipt["supplement"]


def test_no_new_information_stop_rolls_back_terminal_write(repo, pg_dsn, monkeypatch):
    initial, _ = prepared(repo, {A: b"same"}, "initial")
    publish(pg_dsn, initial)
    receipt, task = collected(repo, {A: b"same"}, "stopped")
    before = facts(pg_dsn)
    stop = Event()
    original = repo._public

    def stop_after_terminal_write(conn, row):
        result = original(conn, row)
        stop.set()
        return result

    monkeypatch.setattr(repo, "_public", stop_after_terminal_write)
    with pytest.raises(SourceJobError, match="stopped"):
        repo.prepare_index(task["id"], task["lease_token"], stop=stop)
    assert facts(pg_dsn) == before
    assert repo.get_source(OWNER, SCOPE, receipt["task_id"])["state"] == "running"
    assert query(
        pg_dsn, "SELECT no_new_information FROM vka_source.runs WHERE task_id=%s", (task["id"],)
    ) == [(False,)]
    with pytest.raises(SourceJobError, match="lease_lost"):
        repo.prepare_index(task["id"], str(uuid4()))


def test_actual_source_worker_parses_publishes_then_stops_unchanged(
    repo, pg_dsn, monkeypatch, caplog
):
    raw = b"<html><title>Synthetic guide</title><body><p>Worker evidence.</p></body></html>"
    admitted_counts = []

    def synthetic_fetch(url, *, allowed_hosts, on_attempt, heartbeat, stop, wall_seconds):
        assert url == A and allowed_hosts == ["example.org"]
        assert heartbeat() and not stop.is_set() and 0 < wall_seconds <= 30
        assert on_attempt(url)
        # A separate PG connection must see admission committed before simulated HTTP.
        admitted_counts.append(
            query(pg_dsn, "SELECT sum(request_count) FROM vka_source.runs")[0][0]
        )
        return dict(
            raw=raw,
            media_type="text/html",
            original_uri=url,
            resolved_uri=url,
            fetched_at=datetime.now(UTC).isoformat(),
            attempts=1,
            redirects=0,
        )

    monkeypatch.setattr(source_worker, "fetch_supervised", synthetic_fetch)
    logger = logging.getLogger("dev019.author.pg")
    caplog.set_level(logging.INFO, logger=logger.name)
    first = submit(repo, key="worker-initial", run_seconds=30, request_limit=1)
    assert source_worker.poll_sources(repo, "worker", Event(), logger) == 0
    queued = repo.get_source(OWNER, SCOPE, first["task_id"])
    assert queued["phase"] == "index_queued"
    assert "prepared an index task" in caplog.text
    docs = publish(pg_dsn, queued)
    assert docs[0]["normalized_text"] == "Worker evidence."
    assert repo.get_source_by_key(OWNER, SCOPE, "worker-initial")["phase"] == "complete"
    provenance = repo.provenance(OWNER, SCOPE, source_id(A), docs[0]["version_sha256"])
    assert provenance["title"] == "Synthetic guide"
    assert provenance["raw_sha256"] == hashlib.sha256(raw).hexdigest()
    before = facts(pg_dsn)
    second = submit(repo, key="worker-repeat", run_seconds=30, request_limit=1)
    caplog.clear()
    assert source_worker.poll_sources(repo, "worker", Event(), logger) == 0
    unchanged = repo.get_source(OWNER, SCOPE, second["task_id"])
    assert unchanged["phase"] == "no_new_information" and unchanged["state"] == "succeeded"
    assert unchanged["index"] is None and unchanged["error_code"] is None
    assert "specified content unchanged" in caplog.text
    assert "prepared an index task" not in caplog.text
    assert facts(pg_dsn) == before and admitted_counts == [1, 2]
    assert ImportRepository(pg_dsn).claim_import("must-not-index") is None


def test_supplement_child_does_not_retry_after_lease_loss(repo, pg_dsn):
    # Main integration regression for the independent review's retry finding.
    receipt, _ = prepared(repo, {A: b"single attempt"})
    imports, child, _, _ = claim_index(pg_dsn, receipt)
    assert child["max_attempts"] == 1
    query(
        pg_dsn,
        "UPDATE vka_queue.tasks SET lease_expires_at=clock_timestamp() "
        "- interval '1 second' WHERE id=%s RETURNING id",
        (child["id"],),
    )
    assert imports.recover_expired(kind="txt_import", retry_delay_seconds=0) == 1
    assert imports.claim_import("must-not-retry") is None
    assert repo.get_source(OWNER, SCOPE, receipt["task_id"])["phase"] == "index_failed"
