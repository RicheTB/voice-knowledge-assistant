"""Real scoped catalogue metadata and task/source recovery, no model/network."""

import json

import psycopg
import pytest
from vka_core.import_jobs import documents_from_bytes
from vka_core.index_lifecycle import IndexRepository
from vka_core.workspace import WorkspaceError, WorkspaceRepository


@pytest.fixture
def repo(pg_dsn):
    r = WorkspaceRepository(pg_dsn)
    r.migrate()
    return r


def documents():
    return documents_from_bytes([{"source_id": "doc", "raw": "合成资料：隐私正文".encode()}])


def test_topic_idempotency_persistence_and_owner_isolation(repo, pg_dsn):
    result = repo.create_topic("owner", "topic", " cafe\u0301 ")
    assert result == {
        "topic": {"topic_id": "topic", "name": "café", "source_count": 0, "indexed": False}
    }
    assert repo.create_topic("owner", "topic", "café") == result
    with pytest.raises(WorkspaceError, match="topic_conflict"):
        repo.create_topic("owner", "topic", "different")
    repo.create_topic("other", "topic", "other's topic")
    reconnected = WorkspaceRepository(pg_dsn)
    assert reconnected.topics("owner") == {"topics": [result["topic"]], "next_after": None}
    assert reconnected.topics("absent")["topics"] == []
    assert repo.sources("owner", "topic") == {"sources": [], "has_more": False}
    for method in (repo.sources, repo.jobs):
        with pytest.raises(WorkspaceError, match="not_found"):
            method("absent", "topic")
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute(
            "SELECT data_revision,index_revision FROM vka_vector.scopes WHERE owner_id='owner'"
        ).fetchone() == (0, 0)


def test_legacy_queued_topic_then_source_publication_and_delete(repo, pg_dsn):
    job = repo.submit("owner", "legacy", documents(), "first")
    assert repo.topics("owner")["topics"] == [
        {"topic_id": "legacy", "name": "legacy", "source_count": 0, "indexed": False}
    ]
    pending = repo.jobs("owner", "legacy")
    assert pending == {"jobs": [job], "has_more": False}
    assert "隐私正文" not in json.dumps(pending, ensure_ascii=False)
    assert repo.jobs("owner", "legacy")["jobs"][0]["state"] == "queued"
    claim = repo.claim_import("worker")
    repo.publish(claim["id"], claim["lease_token"], [[1.0] + [0.0] * 1023])
    assert repo.topics("owner")["topics"][0]["indexed"]
    assert repo.topics("owner")["topics"][0]["source_count"] == 1
    assert repo.jobs("owner", "legacy")["jobs"][0]["result_current"]
    sources = repo.sources("owner", "legacy")["sources"]
    assert sources == [
        {
            "source_id": "doc",
            "version_sha256": documents()[0]["version_sha256"],
            "char_count": len("合成资料：隐私正文"),
        }
    ]
    IndexRepository(pg_dsn).delete_source("owner", "legacy", "doc")
    assert repo.sources("owner", "legacy")["sources"] == []
    assert not repo.topics("owner")["topics"][0]["indexed"]
    assert not repo.jobs("owner", "legacy")["jobs"][0]["result_current"]


def test_pages_are_bounded_stable_and_jobs_history_excludes_private_fields(repo):
    for i in range(52):
        repo.create_topic("owner", f"t{i:02}", str(i))
    a = repo.topics("owner")
    assert len(a["topics"]) == 50 and a["next_after"] == "t49"
    b = repo.topics("owner", a["next_after"])
    assert [t["topic_id"] for t in b["topics"]] == ["t50", "t51"] and b["next_after"] is None
    for i in range(22):
        job = repo.submit("owner", "t00", documents(), f"k{i:02}")
        repo.cancel_import("owner", "t00", job["task_id"])
    result = repo.jobs("owner", "t00")
    assert len(result["jobs"]) == 20 and result["has_more"]
    assert result["jobs"][0]["task_id"] == job["task_id"]
    assert all(j["state"] == "cancelled" for j in result["jobs"])
    assert not any(
        x in json.dumps(result) for x in ("payload", "lease_token", "normalized_text", "user_key")
    )
