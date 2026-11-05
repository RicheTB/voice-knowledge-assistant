"""Real owned PG removal/rebuild boundaries using synthetic vectors and text."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from uuid import uuid4

import psycopg
import pytest
from vka_core.chat_store import ChatRepository
from vka_core.import_jobs import ImportJobError, documents_from_bytes
from vka_core.source_jobs import SourceJobError, SourceRepository
from vka_core.workspace import WorkspaceError, WorkspaceRepository


@pytest.fixture
def state(pg_dsn):
    repo = WorkspaceRepository(pg_dsn)
    repo.migrate()
    repo.create_topic("owner", "topic", "移除合成资料")
    docs = documents_from_bytes(
        [
            {"source_id": "a", "raw": "资料甲计划移除。".encode()},
            {"source_id": "b", "raw": "资料乙需要保留。".encode()},
        ]
    )
    repo.submit("owner", "topic", docs, "first")
    publish(repo)
    return repo, docs, pg_dsn


def publish(repo):
    claim = repo.claim_import("worker")
    assert claim
    prepared = repo.payload(claim["id"], claim["lease_token"])
    count = sum(len(d["chunks"]) for d in prepared["documents"])
    return repo.publish(claim["id"], claim["lease_token"], [[1.0] + [0.0] * 1023] * count)


def query(dsn, sql, args=()):
    with psycopg.connect(dsn) as conn:
        return conn.execute(sql, args).fetchall()


def test_remove_rebuild_remaining_then_remove_last_retains_audit(state):
    repo, docs, dsn = state
    before = query(dsn, "SELECT data_revision,index_revision FROM vka_vector.scopes")
    value = repo.remove_source("owner", "topic", "a", docs[0]["version_sha256"])
    assert value["removed"] and value["retention"] == "audit_retained"
    assert value["index_state"] == "rebuilding"
    assert [x["source_id"] for x in value["index"]["inputs"]] == ["b"]
    assert [x["source_id"] for x in repo.sources("owner", "topic")["sources"]] == ["b"]
    assert not repo.topics("owner")["topics"][0]["indexed"]
    assert query(dsn, "SELECT data_revision FROM vka_vector.scopes")[0][0] == before[0][0] + 1
    publish(repo)
    recovered = repo.source_removal("owner", "topic", "a", docs[0]["version_sha256"])
    assert recovered["index_state"] == "ready" and recovered["index"]["result_current"]
    assert repo.topics("owner")["topics"][0]["indexed"]
    result = repo.remove_source("owner", "topic", "b", docs[1]["version_sha256"])
    assert result["index_state"] == "empty" and result["index"] is None
    assert len(query(dsn, "SELECT normalized_text FROM vka_vector.versions")) == 2
    assert query(dsn, "SELECT count(*) FROM vka_vector.sources WHERE deleted")[0][0] == 2


def test_replay_and_concurrent_removal_do_not_cancel_or_duplicate_rebuild(state):
    repo, docs, dsn = state
    version = docs[0]["version_sha256"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(
            pool.map(lambda _: repo.remove_source("owner", "topic", "a", version), range(4))
        )
    assert len({r["index"]["task_id"] for r in rows}) == 1
    assert query(dsn, "SELECT count(*) FROM vka_queue.import_jobs")[0][0] == 2
    revision = query(dsn, "SELECT data_revision FROM vka_vector.scopes")
    task = rows[0]["index"]["task_id"]
    assert repo.cancel_import("owner", "topic", task)
    result = repo.remove_source("owner", "topic", "a", version)
    assert result["index_state"] == "cancelled"
    assert query(dsn, "SELECT data_revision FROM vka_vector.scopes") == revision
    assert query(dsn, "SELECT count(*) FROM vka_queue.import_jobs")[0][0] == 2


@pytest.mark.parametrize(
    "owner,topic,source,version,code",
    [
        ("other", "topic", "a", None, "not_found"),
        ("owner", "other", "a", None, "not_found"),
        ("owner", "topic", "missing", None, "not_found"),
        ("owner", "topic", "a", "f" * 64, "version_conflict"),
    ],
)
def test_mismatch_is_atomic_and_read_only_recovery_does_not_remove(
    state, owner, topic, source, version, code
):
    repo, docs, dsn = state
    before = query(dsn, "SELECT data_revision FROM vka_vector.scopes")
    for operation in (repo.remove_source, repo.source_removal):
        with pytest.raises(WorkspaceError, match=code):
            operation(owner, topic, source, version or docs[0]["version_sha256"])
    assert query(dsn, "SELECT data_revision FROM vka_vector.scopes") == before
    assert not repo.source_removal("owner", "topic", "a", docs[0]["version_sha256"])["removed"]


def test_old_import_and_collection_are_cancelled_and_cannot_commit_late(state):
    repo, docs, dsn = state
    repo.submit("owner", "topic", docs, "pending")
    claim = repo.claim_import("old-worker")
    src = SourceRepository(dsn)
    collection = src.submit_upload(
        "owner", "topic", "c", b"synthetic pending", "text/plain", "source"
    )
    source_claim = src.claim_source("collector")
    repo.remove_source("owner", "topic", "a", docs[0]["version_sha256"])
    assert repo.get_import("owner", "topic", str(claim["id"]))["state"] == "cancelled"
    assert src.get_source("owner", "topic", collection["task_id"])["state"] == "cancelled"
    with pytest.raises(ImportJobError, match="lease_lost"):
        repo.payload(claim["id"], claim["lease_token"])
    with pytest.raises(SourceJobError, match="lease_lost"):
        src.prepare_index(source_claim["id"], source_claim["lease_token"])
    assert not repo.fail_import(claim["id"], claim["lease_token"], "encoding_failed")


def test_legacy_oversized_remaining_text_does_not_undo_valid_removal(state):
    repo, docs, dsn = state
    text = "x" * 65537
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO vka_vector.versions VALUES ('oversized','owner','topic','b',%s,%s)",
            (sha256(text.encode()).hexdigest(), text),
        )
        conn.execute(
            "UPDATE vka_vector.sources SET current_version_id='oversized' WHERE source_id='b'"
        )
    value = repo.remove_source("owner", "topic", "a", docs[0]["version_sha256"])
    assert (
        value["removed"] and value["index_state"] == "rebuild_required" and value["index"] is None
    )
    assert query(dsn, "SELECT deleted FROM vka_vector.sources WHERE source_id='a'") == [(True,)]


def test_removal_expires_old_chat_excerpts_without_erasing_text_or_explicit_memory(state):
    repo, docs, dsn = state
    chat = ChatRepository(dsn)
    chat.migrate()
    cid = str(uuid4())
    chat.create_conversation("owner", "topic", cid, "已移除资料的合成会话")
    chat.put_memory("owner", None, "style", "简洁中文", 0)
    context = chat.context("owner", "topic", cid)
    for i in range(8):
        started = chat.begin("owner", "topic", cid, f"q{i}", "资料甲是什么", str(uuid4()))
        result = dict(
            status="insufficient_evidence",
            answer="合成旧回答",
            citations=[],
            snapshot=context["snapshot"],
            context_revision=context["revision"],
            context_limited=False,
            model_id=None,
            usage={"input_tokens": 0, "output_tokens": 0},
        )
        assert chat.finish(
            "owner",
            "topic",
            started["response"]["response_id"],
            started["token"],
            result,
            context["snapshot"],
            context["revision"],
        )
    before = chat.history("owner", "topic", cid)
    assert chat.context("owner", "topic", cid)["summary"]
    repo.remove_source("owner", "topic", "a", docs[0]["version_sha256"])
    after = chat.context("owner", "topic", cid)
    assert after["messages"] == [] and "summary" not in after
    assert after["memories"][0]["value"] == "简洁中文"
    assert chat.history("owner", "topic", cid) == before


def test_new_collection_or_import_cannot_resurrect_removed_source(state):
    repo, docs, dsn = state
    repo.remove_source("owner", "topic", "a", docs[0]["version_sha256"])
    with pytest.raises(ImportJobError, match="snapshot_stale"):
        repo.submit("owner", "topic", docs, "recreate")
    with pytest.raises(SourceJobError, match="snapshot_stale"):
        SourceRepository(dsn).submit_upload("owner", "topic", "a", b"new", "text/plain", "again")
    assert query(dsn, "SELECT deleted FROM vka_vector.sources WHERE source_id='a'") == [(True,)]
