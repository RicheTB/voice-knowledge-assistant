"""Delivery revalidation must be stricter than retired-reader resolution."""

from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from test_index_lifecycle_pg import document, profile, unit
from vka_core.embedding_eval import PROFILE
from vka_core.index_lifecycle import IndexRepository, IndexSnapshotChanged
from vka_core.local_search import SearchError, SearchService
from vka_core.vector_store import VectorError


@pytest.fixture
def state(pg_dsn):
    repo = IndexRepository(pg_dsn)
    repo.migrate()
    first = repo.ingest("o", "s", profile(PROFILE), [document()], "first")
    repo.activate("o", "s", first["generation_id"], PROFILE, 0)
    lease = repo.acquire("o", "s", PROFILE)
    ids = [
        r["chunk_id"] for r in repo.search_leased("o", "s", lease["lease_token"], PROFILE, unit())
    ]
    return repo, first, lease, ids


def resolve(state, ids=None):
    repo, _, lease, original = state
    return repo.resolve_current_snapshot(
        "o", "s", lease["lease_token"], PROFILE, original if ids is None else ids
    )


def test_current_snapshot_projects_exact_source_spans_and_missing(state):
    rows = resolve(state, state[3] + ["f" * 64])
    assert len(rows) == 1 and rows[0]["text"] == "合成资料"
    assert rows[0]["chunker"] == "span-v1" and rows[0]["ordinal"] == 0
    assert rows[0]["end"] - rows[0]["start"] == len(rows[0]["text"])


@pytest.mark.parametrize("mutation", ["delete", "update", "switch", "aba"])
def test_delivery_refuses_changed_snapshot_even_if_old_reader_remains_valid(state, mutation):
    repo, first, lease, ids = state
    if mutation == "delete":
        repo.delete_source("o", "s", "a")
    elif mutation == "update":
        repo.ingest(
            "o",
            "s",
            profile(PROFILE),
            [document(text="新资料", expected=document()["version_sha256"])],
            "update",
        )
    else:
        second = repo.ingest("o", "s", profile(PROFILE), [document()], "second")
        repo.activate("o", "s", second["generation_id"], PROFILE, 1)
        if mutation == "aba":
            repo.activate("o", "s", first["generation_id"], PROFILE, 2)
        assert repo.resolve_leased("o", "s", lease["lease_token"], PROFILE, ids)
    with pytest.raises(IndexSnapshotChanged):
        resolve(state)
    with pytest.raises(IndexSnapshotChanged):
        resolve(state, [])  # Even an empty result must not claim the old snapshot is current.


@pytest.mark.parametrize(
    "owner,scope,p", [("other", "s", PROFILE), ("o", "other", PROFILE), ("o", "s", "wrong-profile")]
)
def test_context_cannot_use_another_reader(state, owner, scope, p):
    repo, _, lease, ids = state
    with pytest.raises(VectorError):
        repo.resolve_current_snapshot(owner, scope, lease["lease_token"], p, ids)


def test_expired_reader_refused_at_delivery(state, pg_dsn):
    repo, _, lease, _ = state
    with psycopg.connect(pg_dsn) as conn:
        conn.execute(
            "UPDATE vka_vector.reader_leases "
            "SET expires_at=clock_timestamp()-interval '1 second' WHERE lease_token=%s",
            (lease["lease_token"],),
        )
    with pytest.raises(VectorError):
        resolve(state)


def test_service_change_during_search_returns_conflict_releases_and_can_retry(state):
    repo, _, _, _ = state
    original = repo.search_leased

    def race(*args):
        rows = original(*args)
        repo.delete_source("o", "s", "a")
        return rows

    repo.search_leased = race
    service = SearchService(
        repo, Path("/unused"), Path("/unused"), encoder=lambda *a, **k: [unit()]
    )
    before = repo.status("o", "s")["live_leases"]
    with pytest.raises(SearchError, match="snapshot_changed"):
        service.search("o", "s", "问题")
    assert repo.status("o", "s")["live_leases"] == before
    repo.search_leased = original
    assert service.search("o", "s", "问题")["evidence"] == []


def test_encode_time_switch_acquires_new_index_and_resolve_cannot_cross_scope(state):
    repo, _, _, _ = state
    second = repo.ingest("o", "s", profile(PROFILE), [document()], "second")

    def encode(*args, **kwargs):
        repo.activate("o", "s", second["generation_id"], PROFILE, 1)
        return [unit()]

    service = SearchService(repo, Path("/unused"), Path("/unused"), encoder=encode)
    response = service.search("o", "s", "问题")
    assert response["snapshot"]["generation_id"] == second["generation_id"]
    expected = {k: v for k, v in response["snapshot"].items() if k != "profile_id"}
    ids = [row["chunk_id"] for row in response["evidence"]]
    result = service.resolve("o", "s", expected, ids + ["f" * 64])
    assert result["missing_chunk_ids"] == ["f" * 64]
    other = repo.ingest("o", "other", profile(PROFILE), [document()], str(uuid4()))
    repo.activate("o", "other", other["generation_id"], PROFILE, 0)
    with pytest.raises(SearchError, match="snapshot_changed"):
        service.resolve("o", "other", expected, ids)
