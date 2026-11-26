"""Synthetic PostgreSQL coverage for explicit knowledge proposal review."""

from datetime import UTC, datetime
from uuid import uuid4

import psycopg
import pytest
from vka_core.chat_store import ChatError, ChatRepository
from vka_core.import_jobs import documents_from_bytes
from vka_core.knowledge import KnowledgeProposalRepository
from vka_core.privacy import PrivacyRepository


def indexed_topic(dsn, documents, topic="topic"):
    workspace = PrivacyRepository(dsn)
    workspace.migrate()
    workspace.create_topic("owner", topic, "Synthetic topic")
    workspace.submit("owner", topic, documents, "seed-" + topic)
    task = workspace.claim_import("synthetic-worker")
    workspace.publish(task["id"], task["lease_token"], [[1.0] + [0.0] * 1023] * len(documents))
    return workspace, KnowledgeProposalRepository(dsn), ChatRepository(dsn)


def docs(*items):
    return documents_from_bytes(
        [{"source_id": source, "raw": text.encode("utf-8")} for source, text in items]
    )


def test_import_is_idempotent_and_review_is_cas_with_temporal_conflicts(pg_dsn):
    workspace, proposals, chat = indexed_topic(
        pg_dsn,
        docs(
            ("source-a", "【关系：甲｜任职于｜乙】"),
            ("source-b", "【关系：甲｜任职于｜丙】"),
        ),
    )
    chat.put_memory("owner", None, "language", "中文", 0)
    with psycopg.connect(pg_dsn) as conn:
        revision_before = conn.execute(
            "SELECT revision FROM vka_chat.owner_context WHERE owner_id='owner'"
        ).fetchone()[0]

    assert proposals.import_current_relations("owner", "topic") == {
        "created_count": 2,
        "existing_count": 0,
    }
    assert proposals.import_current_relations("owner", "topic") == {
        "created_count": 0,
        "existing_count": 2,
    }
    rows = proposals.list_proposals("owner", "topic")["proposals"]
    assert len(rows) == 2
    assert all(row["status"] == "pending" and row["evidence_current"] for row in rows)
    assert all(len(row["conflicts_with"]) == 1 for row in rows)
    assert all(
        row["quote"] in ("【关系：甲｜任职于｜乙】", "【关系：甲｜任职于｜丙】") for row in rows
    )

    first, second = sorted(rows, key=lambda row: row["object"])
    start_a, end_a = datetime(2020, 1, 1, tzinfo=UTC), datetime(2030, 1, 1, tzinfo=UTC)
    start_b, end_b = datetime(2030, 1, 1, tzinfo=UTC), datetime(2040, 1, 1, tzinfo=UTC)
    receipt_a = proposals.review_proposal(
        "owner", "topic", first["proposal_id"], "accepted", 1, start_a, end_a
    )
    assert receipt_a["status"] == "accepted" and receipt_a["version"] == 2
    assert (
        proposals.review_proposal(
            "owner", "topic", first["proposal_id"], "accepted", 1, start_a, end_a
        )
        == receipt_a
    )
    receipt_b = proposals.review_proposal(
        "owner", "topic", second["proposal_id"], "accepted", 1, start_b, end_b
    )
    assert receipt_b["status"] == "accepted" and receipt_b["version"] == 2
    with pytest.raises(ChatError, match="version_conflict"):
        proposals.review_proposal("owner", "topic", first["proposal_id"], "rejected", 1)
    rows = proposals.list_proposals("owner", "topic")["proposals"]
    assert all(row["status"] == "accepted" and not row["conflicts_with"] for row in rows)
    with psycopg.connect(pg_dsn) as conn:
        assert (
            conn.execute(
                "SELECT revision FROM vka_chat.owner_context WHERE owner_id='owner'"
            ).fetchone()[0]
            == revision_before
        )
    assert chat.list_memories("owner", None)[0]["value"] == "中文"
    workspace.create_topic("owner", "other", "Other synthetic topic")
    assert proposals.list_proposals("owner", "other")["proposals"] == []


def test_stale_source_cannot_be_accepted_and_new_version_has_new_identity(pg_dsn):
    workspace, proposals, _ = indexed_topic(pg_dsn, docs(("source", "【关系：甲｜位于｜乙】")))
    proposals.import_current_relations("owner", "topic")
    old = proposals.list_proposals("owner", "topic")["proposals"][0]

    workspace.submit("owner", "topic", docs(("source", "【关系：甲｜位于｜丙】")), "replacement")
    task = workspace.claim_import("synthetic-worker")
    workspace.publish(task["id"], task["lease_token"], [[1.0] + [0.0] * 1023])
    old_after = next(
        row
        for row in proposals.list_proposals("owner", "topic")["proposals"]
        if row["proposal_id"] == old["proposal_id"]
    )
    assert not old_after["evidence_current"]
    with pytest.raises(ChatError, match="stale_evidence"):
        proposals.review_proposal("owner", "topic", old["proposal_id"], "accepted", 1)
    assert proposals.import_current_relations("owner", "topic")["created_count"] == 1
    rows = proposals.list_proposals("owner", "topic")["proposals"]
    assert len(rows) == 2
    assert sum(row["evidence_current"] for row in rows) == 1


def test_new_active_generation_stales_old_generation_proposal(pg_dsn):
    workspace, proposals, _ = indexed_topic(
        pg_dsn,
        docs(("source-a", "【关系：甲｜位于｜乙】")),
    )
    proposals.import_current_relations("owner", "topic")
    original = proposals.list_proposals("owner", "topic")["proposals"][0]

    workspace.submit(
        "owner",
        "topic",
        docs(
            ("source-a", "【关系：甲｜位于｜乙】"),
            ("source-b", "没有新增的关系标记"),
        ),
        "add-source",
    )
    task = workspace.claim_import("synthetic-worker")
    payload = workspace.payload(task["id"], task["lease_token"])
    chunk_count = sum(len(document["chunks"]) for document in payload["documents"])
    workspace.publish(
        task["id"], task["lease_token"], [[1.0] + [0.0] * 1023] * chunk_count
    )

    rows = proposals.list_proposals("owner", "topic")["proposals"]
    old = next(row for row in rows if row["proposal_id"] == original["proposal_id"])
    assert not old["evidence_current"]
    with pytest.raises(ChatError, match="stale_evidence"):
        proposals.review_proposal("owner", "topic", old["proposal_id"], "accepted", 1)

    refreshed = proposals.import_current_relations("owner", "topic")
    assert refreshed == {"created_count": 1, "existing_count": 0}
    rows = proposals.list_proposals("owner", "topic")["proposals"]
    current = next(row for row in rows if row["evidence_current"])
    assert current["proposal_id"] != original["proposal_id"]
    assert current["generation_id"] != original["generation_id"]
    assert current["status"] == "pending"
    assert proposals.import_current_relations("owner", "topic") == {
        "created_count": 0,
        "existing_count": 1,
    }


def test_proposal_history_cap_keeps_list_readable(pg_dsn):
    workspace, proposals, _ = indexed_topic(
        pg_dsn, docs(("source", "【关系：甲｜位于｜乙】"))
    )
    proposals.import_current_relations("owner", "topic")
    generation = proposals.list_proposals("owner", "topic")["proposals"][0]["generation_id"]
    with psycopg.connect(pg_dsn) as conn:
        conn.cursor().executemany(
            "INSERT INTO vka_chat.knowledge_proposals "
            "(owner_id,topic_id,proposal_id,generation_id,source_id,version_sha256,chunk_id,"
            "start_offset,end_offset,subject,predicate,object,quote,status,reviewed_at) "
            "VALUES ('owner','topic',%s,%s,%s,%s,%s,0,1,'甲','位于','乙','x','rejected',"
            "clock_timestamp())",
            [
                (
                    uuid4(),
                    generation,
                    f"old-{index}",
                    f"{index:064x}",
                    "c" * 64,
                )
                for index in range(499)
            ],
        )
    workspace.submit("owner", "topic", docs(("source", "【关系：甲｜位于｜丙】")), "new-version")
    task = workspace.claim_import("synthetic-worker")
    payload = workspace.payload(task["id"], task["lease_token"])
    count = sum(len(document["chunks"]) for document in payload["documents"])
    workspace.publish(task["id"], task["lease_token"], [[1.0] + [0.0] * 1023] * count)

    with pytest.raises(ChatError, match="^knowledge_proposal_limit$"):
        proposals.import_current_relations("owner", "topic")
    assert len(proposals.list_proposals("owner", "topic")["proposals"]) == 500


def test_topic_purge_counts_and_erases_proposals_without_touching_profile(pg_dsn):
    workspace, proposals, chat = indexed_topic(pg_dsn, docs(("source", "【关系：甲｜属于｜乙】")))
    chat.put_memory("owner", None, "language", "保留的个人记忆", 0)
    proposals.import_current_relations("owner", "topic")
    preview = workspace.preview("owner", "topic")
    assert preview["counts"]["knowledge_proposals"] == 1
    workspace.purge("owner", "topic", str(uuid4()), preview["confirmation_sha256"], "topic", True)
    assert workspace.preview("owner", "topic")["counts"]["knowledge_proposals"] == 0
    assert chat.list_memories("owner", None)[0]["value"] == "保留的个人记忆"
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_chat.knowledge_proposals").fetchone()[0] == 0
