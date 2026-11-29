from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from vka_core.index_lifecycle import (
    TOPIC_RELATION_CHUNKS,
    IndexRepository,
    IndexSnapshotChanged,
    RelationScopeLimit,
)
from vka_core.vector_store import TopicPurged, VectorError


@pytest.mark.parametrize("value", [True, -1, 2**63, 1.0, "1", None])
def test_invalid_revision_never_opens_connection(value):
    repo = IndexRepository("host=unused user=unused dbname=unused")
    transaction = Mock(side_effect=AssertionError("unexpected database access"))
    repo._transaction = transaction
    with pytest.raises(ValueError):
        repo.activate("o", "s", str(uuid4()), "p", value)
    transaction.assert_not_called()


@pytest.mark.parametrize("method", ["acquire", "renew"])
@pytest.mark.parametrize("ttl", [0, 61, True, 1.5, "30"])
def test_invalid_lease_budget_never_opens_connection(method, ttl):
    repo = IndexRepository("host=unused user=unused dbname=unused")
    transaction = Mock(side_effect=AssertionError("unexpected database access"))
    repo._transaction = transaction
    with pytest.raises(ValueError):
        getattr(repo, method)("o", "s", "p" if method == "acquire" else str(uuid4()), ttl)
    transaction.assert_not_called()


@pytest.fixture
def snapshot_repository():
    """Exercise the real repository checks with a scripted connection, without PG."""
    generation, token = uuid4(), uuid4()
    db = SimpleNamespace(
        token=token,
        lease=dict(generation_id=generation, profile_id="p", index_revision=2, data_revision=3),
        generation=dict(
            generation_id=generation,
            profile_id="p",
            state="active",
            relations_ready=True,
            physical_table="g_" + generation.hex,
        ),
        state=dict(active_generation_id=generation, index_revision=2, data_revision=3),
        rows=[],
        queries=[],
        events=[],
        purged=False,
        expired=False,
        expire_after_read=False,
    )

    def execute(statement, params):
        query = statement if isinstance(statement, str) else statement.as_string()
        db.queries.append((query, params))
        if query.startswith("SELECT pg_advisory_xact_lock"):
            db.events.append("lock")
            return Mock()
        assert "lock" in db.events
        if query.startswith("SELECT to_regclass('vka_source.items')"):
            assert params == ()
            return Mock(fetchone=lambda: {"available": False})
        if query.startswith("SELECT privacy_purged"):
            db.events.append("purge")
            row = {"privacy_purged": db.purged} if params == ("o", "s") else None
            return Mock(fetchone=lambda: row)
        if "FROM vka_vector.reader_leases" in query:
            db.events.append("lease")
            assert "expires_at>clock_timestamp()" in query
            assert "hard_expires_at>clock_timestamp()" in query
            lease = db.lease if params == ("o", "s", token) and not db.expired else None
            return Mock(fetchone=lambda: lease)
        if "FROM vka_vector.generations" in query:
            db.events.append("generation")
            assert params == ("o", "s", generation)
            return Mock(fetchone=lambda: db.generation)
        if query.startswith("SELECT * FROM vka_vector.scopes"):
            db.events.append("scope")
            assert params == ("o", "s")
            return Mock(fetchone=lambda: db.state)
        assert query.startswith("SELECT c.chunk_id")
        assert params[:4] == (str(generation), "p", "o", "s")
        db.events.append("read")
        if db.expire_after_read:
            db.expired = True
        if "LIMIT %s" in query:
            assert params[4] == 65
            rows = sorted(db.rows, key=lambda row: row["chunk_id"])[: params[4]]
        else:
            rows = [row for row in db.rows if row["chunk_id"] in params[4]]
        return Mock(fetchall=lambda: rows)

    conn = Mock(execute=execute)

    @contextmanager
    def transaction():
        db.events.append("begin")
        try:
            yield conn
        except Exception:
            db.events.append("rollback")
            raise
        else:
            db.events.append("commit")

    repo = IndexRepository("host=unused user=unused dbname=unused")
    repo._transaction = transaction
    return repo, db


def read_snapshot(repo, db, method, owner="o", scope="s", profile="p"):
    args = (owner, scope, str(db.token), profile)
    if method == "resolve_current_snapshot":
        args += ([row["chunk_id"] for row in db.rows],)
    return getattr(repo, method)(*args)


@pytest.mark.parametrize("count", [0, 1, 64, 65, 66])
def test_topic_relations_complete_limit_and_visible_query(snapshot_repository, count):
    repo, db = snapshot_repository
    db.rows = [
        dict(chunk_id=f"{i:064x}", text="合成证据", chunker="span-v1", ordinal=i)
        for i in reversed(range(count))
    ]
    assert TOPIC_RELATION_CHUNKS == 64
    if count > 64:
        with pytest.raises(RelationScopeLimit, match="^relation_scope_limit$"):
            read_snapshot(repo, db, "read_topic_relation_rows")
        assert db.events[-1] == "rollback"
    else:
        result = read_snapshot(repo, db, "read_topic_relation_rows")
        assert result == sorted(db.rows, key=lambda row: row["chunk_id"])
        assert all(type(row) is dict for row in result)
        assert db.events[-1] == "commit"
    assert db.events == [
        "begin",
        "lock",
        "purge",
        "lease",
        "generation",
        "scope",
        "read",
        "lease",
        "generation",
        db.events[-1],
    ]
    query, _ = next(pair for pair in db.queries if pair[0].startswith("SELECT c.chunk_id"))
    assert 'ORDER BY c.chunk_id COLLATE "C" ASC LIMIT %s' in query
    assert "c.chunker_id AS chunker, c.ordinal" in query
    assert "s.owner_id=%s AND s.scope_id=%s AND NOT s.deleted" in query
    assert "s.current_version_id=v.version_id" in query
    assert 'FROM vka_vector."' + db.generation["physical_table"] + '" e' in query


@pytest.mark.parametrize("method", ["read_topic_relation_rows", "resolve_current_snapshot"])
@pytest.mark.parametrize("change", ["generation", "index", "data", "aba"])
def test_current_readers_refuse_snapshot_changes(snapshot_repository, method, change):
    repo, db = snapshot_repository
    if change == "generation":
        db.state["active_generation_id"] = uuid4()
        db.generation["state"] = "retired"
    elif change in ("index", "aba"):
        db.state["index_revision"] += 2 if change == "aba" else 1
    else:
        db.state["data_revision"] += 1
    with pytest.raises(IndexSnapshotChanged, match="^index snapshot changed$"):
        read_snapshot(repo, db, method)
    assert "read" not in db.events
    assert db.events[-1] == "rollback"


@pytest.mark.parametrize("method", ["read_topic_relation_rows", "resolve_current_snapshot"])
@pytest.mark.parametrize("change", ["owner", "scope", "profile", "expired", "purged"])
def test_current_readers_enforce_context_lease_and_purge(snapshot_repository, method, change):
    repo, db = snapshot_repository
    kwargs = {change: "other"} if change in ("owner", "scope", "profile") else {}
    db.expired = change == "expired"
    db.purged = change == "purged"
    with pytest.raises(TopicPurged if db.purged else VectorError):
        read_snapshot(repo, db, method, **kwargs)
    assert "read" not in db.events
    assert db.events[-1] == "rollback"


@pytest.mark.parametrize("method", ["read_topic_relation_rows", "resolve_current_snapshot"])
@pytest.mark.parametrize("count", [0, 1, 65])
def test_current_readers_recheck_lease_after_query(snapshot_repository, method, count):
    repo, db = snapshot_repository
    db.rows = [dict(chunk_id=f"{i:064x}") for i in range(count)]
    db.expire_after_read = True
    with pytest.raises(VectorError, match="^reader lease missing, expired or context mismatch$"):
        read_snapshot(repo, db, method)
    assert db.events[-3:] == ["read", "lease", "rollback"]


def test_current_resolve_preserves_order_missing_and_duplicate_validation(snapshot_repository):
    repo, db = snapshot_repository
    first, second, missing = (f"{i:064x}" for i in range(3))
    db.rows = [dict(chunk_id=first), dict(chunk_id=second)]
    assert repo.resolve_current_snapshot(
        "o", "s", str(db.token), "p", [second, missing, first]
    ) == [
        db.rows[1],
        db.rows[0],
    ]
    before = list(db.events)
    with pytest.raises(ValueError, match="^duplicate chunk IDs$"):
        repo.resolve_current_snapshot("o", "s", str(db.token), "p", [first, first])
    assert db.events == before


def test_resolve_leased_still_supports_retired_readers_and_duplicate_ids(snapshot_repository):
    repo, db = snapshot_repository
    first, second, missing = (f"{i:064x}" for i in range(3))
    db.rows = [dict(chunk_id=first), dict(chunk_id=second)]
    db.generation["state"] = "retired"
    db.state.update(active_generation_id=uuid4(), index_revision=3, data_revision=4)
    assert repo.resolve_leased("o", "s", str(db.token), "p", [second, missing, first, second]) == [
        db.rows[1],
        db.rows[0],
        db.rows[1],
    ]
    assert "scope" not in db.events
    assert db.events[-3:] == ["lease", "generation", "commit"]


@pytest.mark.parametrize(
    "args",
    [
        ("", "s", str(uuid4()), "p"),
        ("o", "s", "invalid", "p"),
        ("o", "", str(uuid4()), "p"),
        ("o", "s", str(uuid4()), ""),
    ],
)
def test_topic_relations_invalid_input_never_opens_connection(args):
    repo = IndexRepository("host=unused user=unused dbname=unused")
    repo._transaction = Mock(side_effect=AssertionError("unexpected database access"))
    with pytest.raises(ValueError):
        repo.read_topic_relation_rows(*args)
    repo._transaction.assert_not_called()
