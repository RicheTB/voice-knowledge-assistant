"""DEV-022 synthetic PG erasure and write-back boundaries; no external calls."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

import psycopg
import pytest
from vka_core.billing import BillingError, BillingRepository
from vka_core.chat_store import ChatRepository
from vka_core.import_jobs import ImportJobError, ImportRepository, documents_from_bytes
from vka_core.privacy import PrivacyRepository
from vka_core.source_extract import extract_source
from vka_core.source_jobs import SourceJobError, SourceRepository
from vka_core.vector_store import TopicPurged


def purge(repo):
    preview = repo.preview("owner", "topic")
    return repo.purge("owner", "topic", str(uuid4()), preview["confirmation_sha256"], "topic", True)


def docs():
    return documents_from_bytes([{"source_id": "seed", "raw": b"synthetic secret normalized text"}])


def private_key(original):
    return "purged·" + sha256(("owner\0" + original).encode()).hexdigest()


def billing_spec():
    return dict(
        provider="deepseek",
        model_id="synthetic-model",
        endpoint="https://api.deepseek.com",
        price_version="synthetic",
        input_price_microusd_per_million=1_000_000,
        output_price_microusd_per_million=2_000_000,
        monthly_limit_microusd=1000,
        topic_limit_microusd=1000,
        call_limit_microusd=1000,
        input_token_limit=1000,
        output_token_limit=100,
        allowed_data=["question", "evidence"],
        expires_at=(datetime.now(UTC) + timedelta(days=1)).isoformat(),
    )


def start_billed(repo, key):
    cid = str(uuid4())
    repo.create_conversation("owner", "topic", cid, "synthetic private title")
    started = repo.begin("owner", "topic", cid, key, "synthetic private question", str(uuid4()))
    admitted = repo.admit(
        "owner",
        "topic",
        started["response"]["response_id"],
        started["token"],
        None,
        repo.context("owner", "topic", cid)["revision"],
        repo.summary("owner", "topic")["grant"]["version"],
        "synthetic-model",
        "f" * 64,
        ["question"],
        10,
        5,
    )
    return started, admitted


def test_privacy_extended_content_jobs_and_fencing(pg_dsn):
    p = PrivacyRepository(pg_dsn)
    p.migrate()
    for owner, topic in (("owner", "topic"), ("owner", "other"), ("other", "topic")):
        p.create_topic(owner, topic, "synthetic title")
    chat = ChatRepository(pg_dsn)
    chat.put_memory("owner", None, "pref", "retain profile", 0)
    chat.put_memory("owner", "topic", "secret", "erase topic memory", 0)
    chat.put_memory("owner", "other", "keep", "retain other topic", 0)
    chat.put_memory("other", "topic", "keep", "retain other owner", 0)
    cid = str(uuid4())
    chat.create_conversation("owner", "topic", cid, "private history")
    chat.begin("owner", "topic", cid, "chat-key", "private question", str(uuid4()))

    imports = ImportRepository(pg_dsn)
    imports.submit("owner", "topic", docs(), "seed")
    first = imports.claim_import("indexer")
    imports.publish(first["id"], first["lease_token"], [[1.0] + [0.0] * 1023])
    imports.submit("owner", "topic", docs(), "pending")
    late_import = imports.claim_import("late-indexer")
    source = SourceRepository(pg_dsn)
    source.set_policy(
        "owner", "topic", mode="progressive", allowed_hosts=["example.org"], ttl_seconds=600
    )
    source.submit_urls(
        "owner", "topic", [{"source_id": "web", "url": "https://example.org/private"}], "url"
    )
    late_source = source.claim_source("late-source")
    source.admit_request(
        late_source["id"], late_source["lease_token"], "https://example.org/private"
    )
    raw = b"synthetic secret raw"
    extraction = extract_source(raw, "text/plain")
    source.store_result(
        late_source["id"],
        late_source["lease_token"],
        "web",
        raw,
        extraction,
        original_uri="https://example.org/private",
        resolved_uri="https://example.org/private",
        fetched_at=datetime.now(UTC).isoformat(),
    )
    with psycopg.connect(pg_dsn) as c:
        physical = c.execute(
            "SELECT physical_table FROM vka_vector.generations "
            "WHERE owner_id='owner' AND scope_id='topic'"
        ).fetchall()
        assert physical
        assert c.execute("SELECT count(*) FROM vka_source.artifacts").fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM vka_chat.response_events").fetchone()[0] > 0
    purge(p)
    with psycopg.connect(pg_dsn) as c:
        for table in (
            "vka_source.artifacts",
            "vka_source.items",
            "vka_source.requests",
            "vka_source.runs",
            "vka_source.policies",
            "vka_queue.import_jobs",
            "vka_vector.versions",
            "vka_vector.chunks",
            "vka_chat.messages",
            "vka_chat.response_events",
        ):
            assert c.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0, table
        for (table,) in physical:
            assert (
                c.execute("SELECT to_regclass(%s)", ("vka_vector." + table,)).fetchone()[0] is None
            )
        assert c.execute("SELECT question, state, token FROM vka_chat.responses").fetchone() == (
            "",
            "cancelled",
            None,
        )
        assert (
            c.execute(
                "SELECT count(*) FROM vka_queue.tasks WHERE id=ANY(%s)",
                ([late_import["id"], late_source["id"]],),
            ).fetchone()[0]
            == 0
        )
    assert chat.list_memories("owner", None)
    assert chat.list_memories("owner", "other")
    assert chat.list_memories("other", "topic")
    with pytest.raises(ImportJobError, match="lease_lost"):
        imports.publish(late_import["id"], late_import["lease_token"], [[1.0] + [0.0] * 1023])
    with pytest.raises(SourceJobError, match="lease_lost"):
        source.store_result(
            late_source["id"],
            late_source["lease_token"],
            "web",
            raw,
            extraction,
            original_uri="https://example.org/private",
            resolved_uri="https://example.org/private",
            fetched_at=datetime.now(UTC).isoformat(),
        )
    for action in (
        lambda: imports.submit("owner", "topic", docs(), "new"),
        lambda: chat.create_conversation("owner", "topic", str(uuid4()), "late"),
        lambda: chat.put_memory("owner", "topic", "late", "late", 0),
        lambda: source.set_policy(
            "owner", "topic", mode="progressive", allowed_hosts=["example.org"], ttl_seconds=600
        ),
        lambda: source.submit_upload("owner", "topic", "late", b"late", "text/plain", "late"),
    ):
        with pytest.raises(TopicPurged):
            action()
    with psycopg.connect(pg_dsn) as c:
        assert c.execute("SELECT count(*) FROM vka_source.artifacts").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM vka_vector.versions").fetchone()[0] == 0


def test_privacy_extended_billing_evidence_and_late_settlement(pg_dsn):
    p = PrivacyRepository(pg_dsn)
    p.migrate()
    p.create_topic("owner", "topic", "private")
    b = BillingRepository(pg_dsn)
    b.put_policy("owner", "topic", billing_spec(), 0, 0)
    _, pending = start_billed(b, "pending")
    _, unknown = start_billed(b, "unknown")
    _, manual = start_billed(b, "manual")
    _, historic = start_billed(b, "historic")
    b.mark_unknown("owner", unknown["operation"]["operation_id"], unknown["dispatch_token"])
    b.mark_unknown("owner", manual["operation"]["operation_id"], manual["dispatch_token"])
    b.reconcile(
        "owner",
        manual["operation"]["operation_id"],
        "manual-receipt",
        "settle_usage",
        4,
        2,
        "synthetic private reason",
        "synthetic private actor",
    )
    historic_result = b.settle(
        "owner",
        historic["operation"]["operation_id"],
        historic["dispatch_token"],
        4,
        2,
        "historic-key",
    )
    with psycopg.connect(pg_dsn) as c:
        c.execute(
            "UPDATE vka_billing.operations SET snapshot=%s::jsonb WHERE operation_id=%s",
            ('{"synthetic":"private snapshot"}', pending["operation"]["operation_id"]),
        )
        before_grant = c.execute("SELECT spec FROM vka_billing.grants").fetchone()[0]
        before_ops = c.execute(
            "SELECT operation_id,spec,deadline_at,reserved_microusd FROM vka_billing.operations"
        ).fetchall()
    before = b.summary("owner", "topic")
    assert (
        before["spent"],
        before["reserved"],
        before["topic_spent"],
        before["topic_reserved"],
    ) == (16, 40, 16, 40)
    purge(p)
    after = b.summary("owner", "topic")
    assert tuple(after[k] for k in ("spent", "reserved", "topic_spent", "topic_reserved")) == (
        16,
        40,
        16,
        40,
    )
    assert not after["grant"]["active"]
    with psycopg.connect(pg_dsn) as c:
        receipt_key, event = c.execute(
            "SELECT receipt_key,event FROM vka_billing.receipts WHERE operation_id=%s",
            (manual["operation"]["operation_id"],),
        ).fetchone()
        assert receipt_key == private_key("manual-receipt")
        assert "reason" not in event and "actor" not in event
        assert event["input_tokens"] == 4 and event["output_tokens"] == 2
        grant_spec = c.execute("SELECT spec FROM vka_billing.grants").fetchone()[0]
        assert grant_spec == before_grant | {
            "model_id": "privacy-redacted",
            "price_version": "privacy-redacted",
        }
        for op_id, spec, deadline, reserved in before_ops:
            stored_spec, stored_deadline, stored_reserved, snapshot, payload_hash = c.execute(
                "SELECT spec,deadline_at,reserved_microusd,snapshot,payload_sha256 "
                "FROM vka_billing.operations WHERE operation_id=%s",
                (op_id,),
            ).fetchone()
            assert stored_spec == spec | {
                "model_id": "privacy-redacted",
                "price_version": "privacy-redacted",
            }
            assert (stored_deadline, stored_reserved, snapshot, payload_hash) == (
                deadline,
                reserved,
                None,
                "0" * 64,
            )
        assert c.execute(
            "SELECT receipt_key FROM vka_billing.receipts WHERE operation_id=%s",
            (historic["operation"]["operation_id"],),
        ).fetchone()[0] == private_key("historic-key")
        assert c.execute(
            "SELECT state,reserved_microusd FROM vka_billing.operations WHERE operation_id=%s",
            (unknown["operation"]["operation_id"],),
        ).fetchone() == ("unknown", 20)
    with pytest.raises(BillingError, match="idempotency_conflict"):
        b.reconcile(
            "owner",
            manual["operation"]["operation_id"],
            "manual-receipt",
            "settle_usage",
            4,
            2,
            "synthetic private reason",
            "synthetic private actor",
        )
    assert (
        b.settle(
            "owner",
            historic["operation"]["operation_id"],
            historic["dispatch_token"],
            4,
            2,
            "historic-key",
        )
        == historic_result
        | {
            "spec": historic_result["spec"]
            | {"model_id": "privacy-redacted", "price_version": "privacy-redacted"}
        }
    )
    with pytest.raises(BillingError, match="^idempotency_conflict$"):
        b.settle(
            "owner",
            pending["operation"]["operation_id"],
            pending["dispatch_token"],
            4,
            2,
            "historic-key",
        )
    with pytest.raises(BillingError, match="^idempotency_conflict$"):
        b.settle(
            "owner",
            pending["operation"]["operation_id"],
            pending["dispatch_token"],
            4,
            2,
            "manual-receipt",
        )
    settled = b.settle(
        "owner",
        pending["operation"]["operation_id"],
        pending["dispatch_token"],
        4,
        2,
        "late-receipt",
    )
    assert settled["state"] == "settled" and settled["actual_microusd"] == 8
    assert (
        b.settle(
            "owner",
            pending["operation"]["operation_id"],
            pending["dispatch_token"],
            4,
            2,
            "late-receipt",
        )
        == settled
    )
    with psycopg.connect(pg_dsn) as c:
        assert c.execute(
            "SELECT receipt_key FROM vka_billing.receipts WHERE operation_id=%s",
            (pending["operation"]["operation_id"],),
        ).fetchone()[0] == private_key("late-receipt")
    after = b.summary("owner", "topic")
    assert tuple(after[k] for k in ("spent", "reserved", "topic_spent", "topic_reserved")) == (
        24,
        20,
        24,
        20,
    )
    unknown_settled = b.settle(
        "owner",
        unknown["operation"]["operation_id"],
        unknown["dispatch_token"],
        5,
        1,
        "unknown-late",
    )
    assert unknown_settled["actual_microusd"] == 7
    after = b.summary("owner", "topic")
    assert tuple(after[k] for k in ("spent", "reserved", "topic_spent", "topic_reserved")) == (
        31,
        0,
        31,
        0,
    )
    with pytest.raises(TopicPurged):
        b.put_policy(
            "owner", "topic", billing_spec(), after["owner_version"], after["grant"]["version"]
        )


def test_privacy_extended_source_child_purge_serializes_late_publish(pg_dsn, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from vka_core.index_lifecycle import IndexRepository

    p = PrivacyRepository(pg_dsn)
    p.migrate()
    p.create_topic("owner", "topic", "synthetic")
    source = SourceRepository(pg_dsn)
    source.submit_upload(
        "owner", "topic", "child", b"private child content", "text/plain", "upload"
    )
    task = source.claim_source("source-worker")
    raw = source.payload(task["id"], task["lease_token"])["entries"][0]["raw"]
    source.store_result(
        task["id"],
        task["lease_token"],
        "child",
        raw,
        extract_source(raw, "text/plain"),
        original_uri="upload:child",
        resolved_uri="upload:child",
        fetched_at=datetime.now(UTC).isoformat(),
    )
    source.prepare_index(task["id"], task["lease_token"])
    imports = ImportRepository(pg_dsn)
    child = imports.claim_import("index-worker")
    with psycopg.connect(pg_dsn) as c:
        assert (
            c.execute(
                "SELECT result_import_id FROM vka_source.runs WHERE task_id=%s", (task["id"],)
            ).fetchone()[0]
            == child["id"]
        )
    erasing, release, writer_at_lock = Event(), Event(), Event()
    original_erase = p._erase
    original_lock = IndexRepository._lock_scope

    def held_erase(conn, owner, topic):
        erasing.set()
        assert release.wait(5)
        return original_erase(conn, owner, topic)

    def observe_lock(conn, owner, topic, **kwargs):
        writer_at_lock.set()
        return original_lock(conn, owner, topic, **kwargs)

    monkeypatch.setattr(p, "_erase", held_erase)
    monkeypatch.setattr(IndexRepository, "_lock_scope", staticmethod(observe_lock))
    with ThreadPoolExecutor(max_workers=2) as pool:
        deletion = pool.submit(purge, p)
        try:
            assert erasing.wait(5)
            publication = pool.submit(
                imports.publish, child["id"], child["lease_token"], [[1.0] + [0.0] * 1023]
            )
            assert writer_at_lock.wait(5)
            assert not publication.done()
        finally:
            release.set()
        assert deletion.result(timeout=10)["state"] == "purged"
        with pytest.raises((TopicPurged, ImportJobError)):
            publication.result(timeout=10)
    with psycopg.connect(pg_dsn) as c:
        assert c.execute("SELECT count(*) FROM vka_source.runs").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM vka_queue.import_jobs").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM vka_vector.versions").fetchone()[0] == 0


def test_privacy_extended_manual_reconcile_after_purge_keeps_numeric_evidence_anonymous(pg_dsn):
    p = PrivacyRepository(pg_dsn)
    p.migrate()
    p.create_topic("owner", "topic", "synthetic")
    b = BillingRepository(pg_dsn)
    b.put_policy("owner", "topic", billing_spec(), 0, 0)
    _, admitted = start_billed(b, "unknown-late-manual")
    op = admitted["operation"]["operation_id"]
    b.mark_unknown("owner", op, admitted["dispatch_token"])
    purge(p)
    result = b.reconcile(
        "owner",
        op,
        "late-manual",
        "settle_usage",
        4,
        2,
        "synthetic private reason",
        "synthetic private actor",
    )
    assert result["actual_microusd"] == 8
    repeated = b.reconcile(
        "owner", op, "late-manual", "settle_usage", 4, 2, "different reason", "different actor"
    )
    assert repeated == result
    with pytest.raises(BillingError, match="^idempotency_conflict$"):
        b.reconcile("owner", op, "late-manual", "settle_usage", 5, 2, "reason", "actor")
    summary = b.summary("owner", "topic")
    assert tuple(summary[k] for k in ("spent", "reserved", "topic_spent", "topic_reserved")) == (
        8,
        0,
        8,
        0,
    )
    with psycopg.connect(pg_dsn) as c:
        receipt_key, event = c.execute(
            "SELECT receipt_key,event FROM vka_billing.receipts WHERE operation_id=%s", (op,)
        ).fetchone()
        assert receipt_key == private_key("late-manual")
        assert "reason" not in event and "actor" not in event
        assert (event["input_tokens"], event["output_tokens"]) == (4, 2)
        assert event["action"] == "settle_usage"
        assert event["privacy_redacted"] is True
        assert event["reconciliation_policy"] == "numeric-only-v1"
        assert (
            c.execute(
                "SELECT count(*) FROM vka_billing.receipts WHERE operation_id=%s", (op,)
            ).fetchone()[0]
            == 1
        )


def test_privacy_extended_other_owners_and_topics_keep_indexed_data(pg_dsn):
    p = PrivacyRepository(pg_dsn)
    p.migrate()
    imports = ImportRepository(pg_dsn)
    for owner, topic in (("owner", "topic"), ("owner", "other"), ("other", "topic")):
        p.create_topic(owner, topic, "keep synthetic title")
        imports.submit(owner, topic, docs(), "seed")
        task = imports.claim_import("worker")
        imports.publish(task["id"], task["lease_token"], [[1.0] + [0.0] * 1023])
    with psycopg.connect(pg_dsn) as c:
        before = c.execute(
            "SELECT owner_id,scope_id,physical_table FROM vka_vector.generations "
            "ORDER BY owner_id,scope_id"
        ).fetchall()
        assert len(before) == 3
    purge(p)
    with psycopg.connect(pg_dsn) as c:
        after = c.execute(
            "SELECT owner_id,scope_id,physical_table FROM vka_vector.generations "
            "ORDER BY owner_id,scope_id"
        ).fetchall()
        assert after == [row for row in before if row[:2] != ("owner", "topic")]
        assert c.execute(
            "SELECT owner_id,scope_id FROM vka_vector.sources ORDER BY owner_id,scope_id"
        ).fetchall() == [("other", "topic"), ("owner", "other")]
        for _, _, table in after:
            assert (
                c.execute("SELECT to_regclass(%s)", ("vka_vector." + table,)).fetchone()[0]
                is not None
            )
