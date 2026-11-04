"""Independent real PG probes, using the repository guarded pg_dsn fixture."""

import json
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from threading import Barrier

import psycopg
import pytest
from vka_core.import_jobs import documents_from_bytes
from vka_core.workspace import WorkspaceError, WorkspaceRepository


@pytest.fixture
def repo(pg_dsn):
    repository = WorkspaceRepository(pg_dsn)
    repository.migrate()
    return repository


def test_source_cutoff_after_tombstones_and_pointer_update(repo, pg_dsn):
    # Synthetic facts only; no vector model/worker required. Exercise real FK,
    # revision triggers, 51-row cutoff and current-version join together.
    repo.create_topic("o", "s", "synthetic")
    with psycopg.connect(pg_dsn) as conn:
        for owner in ("o", "other"):
            for i in range(52):
                source = f"s{i:02}"
                text = f"PRIVATE_SENTINEL_{owner}_{i}"
                digest = sha256(text.encode()).hexdigest()
                version = f"{owner}-{source}"
                conn.execute(
                    "INSERT INTO vka_vector.sources(owner_id,scope_id,source_id) VALUES (%s,%s,%s)",
                    (owner, "s", source),
                )
                conn.execute(
                    "INSERT INTO vka_vector.versions VALUES (%s,%s,%s,%s,%s,%s)",
                    (version, owner, "s", source, digest, text),
                )
                conn.execute(
                    "UPDATE vka_vector.sources SET current_version_id=%s "
                    "WHERE owner_id=%s AND scope_id=%s AND source_id=%s",
                    (version, owner, "s", source),
                )
    result = repo.sources("o", "s")
    assert len(result["sources"]) == 50 and result["has_more"]
    assert [r["source_id"] for r in result["sources"]] == [f"s{i:02}" for i in range(50)]
    assert all(
        set(row) == {"source_id", "version_sha256", "char_count"} for row in result["sources"]
    )
    assert "PRIVATE_SENTINEL" not in json.dumps(result)
    with psycopg.connect(pg_dsn) as conn:
        conn.execute(
            "UPDATE vka_vector.sources SET deleted=true WHERE owner_id='o' "
            "AND scope_id='s' AND source_id IN ('s00','s01')"
        )
        text = "UPDATED_SYNTHETIC"
        digest = sha256(text.encode()).hexdigest()
        conn.execute(
            "INSERT INTO vka_vector.versions VALUES (%s,%s,%s,%s,%s,%s)",
            ("new-version", "o", "s", "s02", digest, text),
        )
        conn.execute(
            "UPDATE vka_vector.sources SET current_version_id='new-version' "
            "WHERE owner_id='o' AND scope_id='s' AND source_id='s02'"
        )
    result = repo.sources("o", "s")
    assert len(result["sources"]) == 50 and not result["has_more"]
    assert result["sources"][0] == {
        "source_id": "s02",
        "version_sha256": digest,
        "char_count": len(text),
    }
    assert repo.topics("o")["topics"][0]["source_count"] == 50
    assert (
        len(repo.sources("other", "s")["sources"]) == 50 and repo.sources("other", "s")["has_more"]
    )


def test_mixed_ascii_cursor_union_and_concurrent_name_conflict(repo, pg_dsn):
    ids = [f"{prefix}{i:02}" for prefix in ("a", "Z", "0") for i in range(18)]
    for scope in reversed(ids):
        repo.create_topic("o", scope, scope)
    document = documents_from_bytes([{"source_id": "s", "raw": b"synthetic"}])
    pending = repo.submit("o", "B-pending-only", document, "pending")
    repo.create_topic("other", "A-secret", "other")
    expected = sorted(ids + ["B-pending-only"])
    first = repo.topics("o")
    second = repo.topics("o", first["next_after"])
    assert [r["topic_id"] for r in first["topics"] + second["topics"]] == expected
    assert first["next_after"] == expected[49] and second["next_after"] is None
    assert repo.jobs("o", "B-pending-only")["jobs"][0]["task_id"] == pending["task_id"]
    barrier = Barrier(2)

    def create(name):
        barrier.wait(timeout=3)
        try:
            return WorkspaceRepository(pg_dsn).create_topic("o", "race", name)
        except WorkspaceError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(create, "first")
        b = pool.submit(create, "second")
        outcomes = [a.result(timeout=10), b.result(timeout=10)]
    assert sum(isinstance(value, dict) for value in outcomes) == 1
    assert outcomes.count("topic_conflict") == 1
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute(
            "SELECT data_revision,index_revision FROM vka_vector.scopes "
            "WHERE owner_id='o' AND scope_id='race'"
        ).fetchone() == (0, 0)


def test_jobs_same_timestamp_tiebreak_and_owner(repo, pg_dsn):
    documents = documents_from_bytes([{"source_id": "s", "raw": b"PRIVATE_SENTINEL"}])
    task_ids = []
    for i in range(23):
        job = repo.submit("o", "history", documents, f"key{i}")
        task_ids.append(job["task_id"])
        repo.cancel_import("o", "history", job["task_id"])
    repo.submit("other", "history", documents, "other")
    with psycopg.connect(pg_dsn) as conn:
        conn.execute(
            "UPDATE vka_queue.tasks SET created_at='2026-01-01T00:00:00Z' WHERE id=ANY(%s::uuid[])",
            (task_ids,),
        )
    result = repo.jobs("o", "history")
    assert result["has_more"] and len(result["jobs"]) == 20
    assert [r["task_id"] for r in result["jobs"]] == sorted(task_ids, reverse=True)[:20]
    assert all(r["owner_id"] == "o" for r in result["jobs"])
    assert not any(
        secret in json.dumps(result)
        for secret in ("PRIVATE_SENTINEL", "payload", "lease_token", "user_key", "normalized_text")
    )
