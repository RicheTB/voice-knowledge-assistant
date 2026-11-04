"""MAIN AGENT ONLY: run in existing disposable PG harness; synthetic vectors, no model.

Use pytest plugin fixture from tests/integration/conftest.py (or copy this file into
that directory at main agent discretion). Reviewer has NOT run these PG tests.
"""

import time
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from threading import Event

import psycopg
import pytest
from vka_core.embedding_eval import PROFILE
from vka_core.import_jobs import import_profile
from vka_core.index_lifecycle import IndexRepository, IndexSnapshotChanged
from vka_core.local_search import SearchService
from vka_core.vector_store import VectorError


def doc(text="合成正文", expected=None):
    return dict(
        source_id="a",
        normalized_text=text,
        version_sha256=sha256(text.encode()).hexdigest(),
        chunker_id="span-v1",
        expected_current_sha256=expected,
        chunks=[
            dict(
                key="a0", ordinal=0, start=0, end=len(text), text=text, vector=[1.0] + [0.0] * 1023
            )
        ],
    )


@pytest.fixture
def index(pg_dsn):
    repo = IndexRepository(pg_dsn)
    repo.migrate()
    g = repo.ingest("o", "s", import_profile(), [doc()], "initial")
    repo.activate("o", "s", g["generation_id"], PROFILE, 0)
    return repo


def final(repo, lease, ids):
    return repo.resolve_current_snapshot("o", "s", lease["lease_token"], PROFILE, ids)


@pytest.mark.parametrize(
    "change", ["switch", "index_aba", "delete", "update", "data_aba", "unseen_tombstone"]
)
def test_real_final_rejects_all_mutations(index, change):
    lease = index.acquire("o", "s", PROFILE)
    ids = [
        r["chunk_id"]
        for r in index.search_leased("o", "s", lease["lease_token"], PROFILE, [1.0] + [0.0] * 1023)
    ]
    try:
        if change in ("switch", "index_aba"):
            second = index.ingest("o", "s", import_profile(), [doc()], "second")
            index.activate("o", "s", second["generation_id"], PROFILE, 1)
            if change == "index_aba":
                index.activate("o", "s", lease["generation_id"], PROFILE, 2)
                assert index.resolve_leased("o", "s", lease["lease_token"], PROFILE, ids)
        elif change in ("delete", "unseen_tombstone"):
            index.delete_source("o", "s", "a" if change == "delete" else "unseen")
        else:
            index.ingest(
                "o", "s", import_profile(), [doc("新版正文", doc()["version_sha256"])], "updated"
            )
            if change == "data_aba":
                index.ingest(
                    "o",
                    "s",
                    import_profile(),
                    [doc("合成正文", doc("新版正文")["version_sha256"])],
                    "restored",
                )
                assert index.resolve_leased("o", "s", lease["lease_token"], PROFILE, ids)
        with pytest.raises(IndexSnapshotChanged):
            final(index, lease, ids)
        with pytest.raises(IndexSnapshotChanged):
            final(index, lease, [])  # Empty results still require snapshot validation.
    finally:
        index.release("o", "s", lease["lease_token"])
    assert index.status("o", "s")["live_leases"] == 0


@pytest.mark.parametrize(
    "owner,topic,profile", [("other", "s", PROFILE), ("o", "other", PROFILE), ("o", "s", "other")]
)
def test_real_foreign_context_cannot_use_lease(index, owner, topic, profile):
    lease = index.acquire("o", "s", PROFILE)
    try:
        with pytest.raises(VectorError):
            index.resolve_current_snapshot(owner, topic, lease["lease_token"], profile, [])
    finally:
        index.release("o", "s", lease["lease_token"])


def test_real_foreign_chunk_missing_and_owner_topic_isolation(index):
    foreign = index.ingest("other", "elsewhere", import_profile(), [doc("异域正文")], "foreign")
    index.activate("other", "elsewhere", foreign["generation_id"], PROFILE, 0)
    a = index.acquire("other", "elsewhere", PROFILE)
    b = index.acquire("o", "s", PROFILE)
    try:
        foreign_id = index.search_leased(
            "other", "elsewhere", a["lease_token"], PROFILE, [1.0] + [0.0] * 1023
        )[0]["chunk_id"]
        assert final(index, b, [foreign_id]) == []
    finally:
        index.release("other", "elsewhere", a["lease_token"])
        index.release("o", "s", b["lease_token"])


def test_real_lease_expiry_during_final_query_discards_rows(index, monkeypatch):
    lease = index.acquire("o", "s", PROFILE, 1)
    original = index._visible_query

    def slow(*args, **kw):
        time.sleep(1.05)
        return original(*args, **kw)

    monkeypatch.setattr(index, "_visible_query", slow)
    try:
        with pytest.raises(VectorError):
            final(index, lease, [])
    finally:
        index.release("o", "s", lease["lease_token"])


def test_real_encode_without_db_lease_or_scope_lock_reads_latest(index, pg_dsn):
    def encoder(*args, **kw):
        # The caller itself has no DB transaction; observe externally on a fresh connection.
        assert index.status("o", "s")["live_leases"] == 0
        with psycopg.connect(pg_dsn) as c:
            assert (
                c.execute(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
                    "AND pid<>pg_backend_pid() AND xact_start IS NOT NULL"
                ).fetchone()[0]
                == 0
            )
        second = index.ingest("o", "s", import_profile(), [doc()], "during-encoding")
        index.activate("o", "s", second["generation_id"], PROFILE, 1)
        return [[1.0] + [0.0] * 1023]

    service = SearchService(index, Path("/unused"), Path("/unused"), encoder=encoder)
    response = service.search("o", "s", "合成")
    assert response["snapshot"]["index_revision"] == 2
    assert index.status("o", "s")["live_leases"] == 0


def test_real_scope_lock_linearizes_delete_after_final_read(index, pg_dsn, monkeypatch):
    lease = index.acquire("o", "s", PROFILE)
    hit = index.search_leased("o", "s", lease["lease_token"], PROFILE, [1.0] + [0.0] * 1023)[0]
    entered, proceed = Event(), Event()
    original = index._visible_query

    def pause(*args, **kw):
        entered.set()
        assert proceed.wait(2)
        return original(*args, **kw)

    monkeypatch.setattr(index, "_visible_query", pause)
    with ThreadPoolExecutor(2) as pool:
        reading = pool.submit(final, index, lease, [hit["chunk_id"]])
        try:
            assert entered.wait(1)
            deleting = pool.submit(index.delete_source, "o", "s", "a")
            blocked = False
            end = time.monotonic() + 1
            while time.monotonic() < end:
                with psycopg.connect(pg_dsn) as c:
                    blocked = c.execute(
                        "SELECT EXISTS(SELECT 1 FROM pg_stat_activity "
                        "WHERE datname=current_database() AND wait_event='advisory')"
                    ).fetchone()[0]
                if blocked:
                    break
                time.sleep(0.01)
            assert blocked and not deleting.done()
        finally:
            proceed.set()
        assert reading.result()[0]["text"] == "合成正文"
        assert deleting.result()
    monkeypatch.setattr(index, "_visible_query", original)
    try:
        with pytest.raises(IndexSnapshotChanged):
            final(index, lease, [hit["chunk_id"]])
    finally:
        index.release("o", "s", lease["lease_token"])
