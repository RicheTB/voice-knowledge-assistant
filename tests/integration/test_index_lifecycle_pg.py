"""Real activation, migration, lease and concurrency faults in scratch PG only."""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from hashlib import sha256
from importlib.resources import files
from threading import Event
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from vka_core import vector_store
from vka_core.index_lifecycle import IndexRepository, IndexSnapshotChanged, RelationIndexNotReady
from vka_core.vector_store import VectorDocument, VectorError, VectorProfile


def unit():
    return [1.0] + [0.0] * 1023


def profile(name="p"):
    return VectorProfile(
        profile_id=name, model_revision="test-r1", assets_sha256="a" * 64, preprocessing="test-only"
    )


def document(source="a", text="合成资料", expected=None):
    return dict(
        source_id=source,
        normalized_text=text,
        version_sha256=sha256(text.encode()).hexdigest(),
        chunker_id="span-v1",
        expected_current_sha256=expected,
        chunks=[
            dict(key=source + "-0", ordinal=0, start=0, end=len(text), text=text, vector=unit())
        ],
    )


@pytest.fixture
def repo(pg_dsn):
    repo = IndexRepository(pg_dsn)
    repo.migrate()
    return repo


def build(repo, key="first", docs=None, p="p"):
    return repo.ingest("o", "s", profile(p), docs or [document()], key)


def activate(repo, g, expected=0):
    return repo.activate("o", "s", g["generation_id"], g["profile_id"], expected)


def search(repo, lease):
    return repo.search_leased("o", "s", lease["lease_token"], lease["profile_id"], unit())


def test_switch_pins_old_reader_and_supports_same_data_rollback(repo, pg_dsn):
    assert repo.status("o", "s") == dict(
        active_generation_id=None,
        profile_id=None,
        index_revision=0,
        data_revision=0,
        live_leases=0,
        generation_count=0,
    )
    first = build(repo)
    revision = repo.status("o", "s")["data_revision"]
    assert revision == 1
    assert activate(repo, first) == activate(repo, first)
    lease = repo.acquire("o", "s", "p")
    assert lease["expires_at"].endswith("+00:00")
    before = search(repo, lease)
    second = build(repo, "second")
    assert repo.status("o", "s")["data_revision"] == revision
    activate(repo, second, 1)
    assert search(repo, lease) == before
    assert build(repo) == first  # Receipt recovery still works after retirement.
    for method in (repo.search, repo.resolve_hits):
        for g in (first, second):
            with pytest.raises(VectorError, match="ready generation"):
                method("o", "s", g["generation_id"], "p", unit() if method == repo.search else [])
    activate(repo, first, 2)
    assert repo.status("o", "s")["index_revision"] == 3
    with pytest.raises(VectorError, match="revision conflict"):
        activate(repo, first, 0)  # A -> B -> A does not revive the old CAS.
    assert search(repo, lease) == before
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute(
            "SELECT count(*) FROM vka_vector.generations WHERE state='active'"
        ).fetchone() == (1,)
        assert conn.execute(
            "SELECT count(*) FROM vka_vector.generations WHERE size_bytes>0"
        ).fetchone() == (2,)


def test_partial_scope_candidate_rejected(repo):
    whole = build(repo, docs=[document("a"), document("b")])
    partial = build(repo, "partial")
    with pytest.raises(VectorError, match="cover"):
        activate(repo, partial)
    assert repo.status("o", "s")["active_generation_id"] is None
    activate(repo, whole)


def test_fact_update_rejects_stale_candidate_and_old_evidence(repo):
    first = build(repo)
    activate(repo, first)
    lease = repo.acquire("o", "s", "p")
    hit = search(repo, lease)[0]
    stale = build(repo, "stale")
    updated = document(text="新版资料", expected=document()["version_sha256"])
    second = build(repo, "updated", [updated])
    recovered = activate(repo, first, 0)  # Retry receipt reports current facts, not build snapshot.
    assert recovered["data_revision"] == 2 and recovered["index_revision"] == 1
    assert search(repo, lease) == []
    assert repo.resolve_leased("o", "s", lease["lease_token"], "p", [hit["chunk_id"]]) == []
    with pytest.raises(VectorError, match="data revision"):
        activate(repo, stale, 1)
    activate(repo, second, 1)
    with pytest.raises(VectorError, match="data revision"):
        activate(repo, first, 2)
    assert repo.status("o", "s")["active_generation_id"] == second["generation_id"]


def test_deleted_sources_and_unseen_tombstones_advance_data_revision(repo):
    first = build(repo)
    activate(repo, first)
    lease = repo.acquire("o", "s", "p")
    hit = search(repo, lease)[0]
    candidate = build(repo, "candidate")
    before = repo.status("o", "s")["data_revision"]
    assert repo.delete_source("o", "s", "unseen") is False
    assert repo.status("o", "s")["data_revision"] == before + 1
    assert repo.delete_source("o", "s", "unseen") is False
    assert repo.status("o", "s")["data_revision"] == before + 1
    with pytest.raises(VectorError, match="data revision"):
        activate(repo, candidate, 1)
    assert repo.delete_source("o", "s", "a")
    assert search(repo, lease) == []
    assert repo.resolve_leased("o", "s", lease["lease_token"], "p", [hit["chunk_id"]]) == []
    with pytest.raises(VectorError, match="deleted"):
        build(repo)


def test_concurrent_same_revision_has_one_winner(repo):
    a, b = build(repo), build(repo, "second")

    def attempt(g):
        try:
            return activate(repo, g)
        except VectorError as e:
            assert "revision conflict" in str(e)
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, [a, b]))
    assert sum(x is not None for x in results) == 1
    assert repo.status("o", "s")["index_revision"] == 1


def test_activation_commit_failure_preserves_both_states_and_pointer(repo, pg_dsn):
    a, b = build(repo), build(repo, "second")
    activate(repo, a)
    lease = repo.acquire("o", "s", "p")
    with psycopg.connect(pg_dsn) as conn:
        conn.execute(
            "CREATE FUNCTION vka_vector.test_commit_fail() RETURNS trigger LANGUAGE plpgsql "
            "AS $$ BEGIN RAISE EXCEPTION 'private failure'; END $$"
        )
        conn.execute(
            "CREATE CONSTRAINT TRIGGER test_commit_fail AFTER UPDATE ON vka_vector.scopes "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
            "EXECUTE FUNCTION vka_vector.test_commit_fail()"
        )
    with pytest.raises(VectorError, match="vector database operation failed"):
        activate(repo, b, 1)
    assert repo.status("o", "s")["active_generation_id"] == a["generation_id"]
    assert search(repo, lease)
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute(
            "SELECT state FROM vka_vector.generations WHERE generation_id=%s", (b["generation_id"],)
        ).fetchone() == ("ready",)
        conn.execute("DROP TRIGGER test_commit_fail ON vka_vector.scopes")
        conn.execute("DROP FUNCTION vka_vector.test_commit_fail()")
    activate(repo, b, 1)


@pytest.mark.parametrize("operation", ["search", "resolve"])
def test_legacy_ready_read_linearizes_before_activation(repo, pg_dsn, monkeypatch, operation):
    g = build(repo)
    selected, finish = Event(), Event()
    original = repo._generation

    def hold(*args):
        table = original(*args)
        selected.set()
        if not finish.wait(2):
            raise RuntimeError("test barrier timed out")
        return table

    monkeypatch.setattr(repo, "_generation", hold)

    def read():
        if operation == "search":
            return repo.search("o", "s", g["generation_id"], "p", unit())
        return repo.resolve_hits("o", "s", g["generation_id"], "p", [])

    with ThreadPoolExecutor(max_workers=2) as pool:
        reading = pool.submit(read)
        try:
            assert selected.wait(1)
            switching = pool.submit(activate, repo, g)
            deadline = time.monotonic() + 1
            waited = False
            while time.monotonic() < deadline:
                with psycopg.connect(pg_dsn) as conn:
                    waited = conn.execute(
                        "SELECT EXISTS(SELECT 1 FROM pg_stat_activity "
                        "WHERE datname=current_database() AND wait_event='advisory')"
                    ).fetchone()[0]
                if waited:
                    break
                time.sleep(0.01)
            assert waited and not switching.done()
        finally:
            finish.set()
        result = reading.result()
        if operation == "resolve":
            assert result == []
        else:
            assert len(result) == 1
        assert switching.result()["index_revision"] == 1


def test_lease_context_profile_and_retired_renewal(repo):
    first = build(repo)
    activate(repo, first)
    lease = repo.acquire("o", "s", "p")
    second = build(repo, "new-profile", p="p2")
    activate(repo, second, 1)
    assert search(repo, lease)
    repo.renew("o", "s", lease["lease_token"])
    with pytest.raises(VectorError, match="context"):
        repo.acquire("o", "s", "p")
    for owner, scope, p in [("other", "s", "p"), ("o", "other", "p"), ("o", "s", "p2")]:
        with pytest.raises(VectorError, match="context"):
            repo.search_leased(owner, scope, lease["lease_token"], p, unit())
    assert repo.release("other", "s", lease["lease_token"]) is False
    assert repo.release("o", "s", lease["lease_token"])
    assert repo.release("o", "s", lease["lease_token"]) is False
    with pytest.raises(VectorError, match="lease"):
        search(repo, lease)


def test_expiry_cannot_revive_and_renewal_stops_at_hard_deadline(repo, pg_dsn):
    activate(repo, build(repo))
    lease = repo.acquire("o", "s", "p")
    with psycopg.connect(pg_dsn) as conn:
        conn.execute(
            "UPDATE vka_vector.reader_leases SET expires_at=clock_timestamp()+interval '1 second',"
            "hard_expires_at=clock_timestamp()+interval '2 second' WHERE lease_token=%s",
            (lease["lease_token"],),
        )
    renewed = repo.renew("o", "s", lease["lease_token"], 60)
    assert datetime.fromisoformat(renewed["expires_at"]) == datetime.fromisoformat(
        renewed["hard_expires_at"]
    )
    with psycopg.connect(pg_dsn) as conn:
        conn.execute(
            "UPDATE vka_vector.reader_leases SET expires_at=clock_timestamp()-interval '1 second' "
            "WHERE lease_token=%s",
            (lease["lease_token"],),
        )
    for operation in [
        lambda: repo.renew("o", "s", lease["lease_token"]),
        lambda: search(repo, lease),
    ]:
        with pytest.raises(VectorError, match="expired"):
            operation()
    new = repo.acquire("o", "s", "p")
    assert new["lease_token"] != lease["lease_token"]
    assert repo.status("o", "s")["live_leases"] == 1


def test_lease_expiring_inside_query_discards_results(repo, monkeypatch):
    activate(repo, build(repo))
    lease = repo.acquire("o", "s", "p", 1)
    original = repo._visible_query

    # Delay inside the transaction, after the first lease check.
    def delayed(table, scored=False):
        time.sleep(1.1)
        return original(table, scored)

    monkeypatch.setattr(repo, "_visible_query", delayed)
    with pytest.raises(VectorError, match="expired"):
        search(repo, lease)


def test_reader_and_generation_limits_preserve_active(repo):
    first = build(repo)
    activate(repo, first)
    leases = [repo.acquire("o", "s", "p", 60) for _ in range(128)]
    with pytest.raises(VectorError, match="limit"):
        repo.acquire("o", "s", "p")
    assert search(repo, leases[0])
    repo.release("o", "s", leases[-1]["lease_token"])
    assert repo.acquire("o", "s", "p")
    for i in range(7):
        build(repo, "extra-" + str(i))
    with pytest.raises(VectorError, match="generation limit"):
        build(repo, "ninth")
    assert repo.status("o", "s")["active_generation_id"] == first["generation_id"]


def test_persistent_relations_are_indexed_versioned_and_not_limited_to_64_chunks(repo, pg_dsn):
    first_text = "【关系：甲｜连接｜乙】"
    second_text = "【关系：乙｜属于｜丙】"
    docs = [document("first", first_text), document("second", second_text)]
    docs.extend(document(f"filler-{i}", f"无标注合成资料{i}") for i in range(65))
    first = build(repo, "relation-first", docs)
    activate(repo, first)
    with psycopg.connect(pg_dsn) as conn:
        conn.execute(
            "DELETE FROM vka_vector.relation_facts WHERE generation_id=%s",
            (first["generation_id"],),
        )
        conn.execute(
            "UPDATE vka_vector.generations SET relations_ready=false WHERE generation_id=%s",
            (first["generation_id"],),
        )
    repo.migrate()  # Existing current generations are backfilled without re-embedding.
    lease = repo.acquire("o", "s", "p")
    rows = repo.read_entity_relation_rows(
        "o", "s", lease["lease_token"], "p", "甲", "outgoing"
    )
    assert [(row["subject"], row["object"]) for row in rows] == [("甲", "乙"), ("乙", "丙")]
    assert rows[0]["quote"] == first_text and rows[0]["start"] == 0
    assert rows[0]["evidence_text"] == first_text
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute(
            "SELECT count(*) FROM vka_vector.relation_facts WHERE generation_id=%s",
            (first["generation_id"],),
        ).fetchone()[0] == 2
        assert conn.execute(
            "SELECT relations_ready FROM vka_vector.generations WHERE generation_id=%s",
            (first["generation_id"],),
        ).fetchone()[0]

    updated_text = "【关系：甲｜连接｜丁】"
    updated = document("first", updated_text, expected=sha256(first_text.encode()).hexdigest())
    second = build(repo, "relation-updated", [updated, *docs[1:]])
    with pytest.raises(IndexSnapshotChanged, match="index snapshot changed"):
        repo.read_entity_relation_rows("o", "s", lease["lease_token"], "p", "甲", "outgoing")
    between_generations = repo.acquire("o", "s", "p")
    assert repo.read_entity_relation_rows(
        "o", "s", between_generations["lease_token"], "p", "甲", "outgoing"
    ) == []  # A new lease must not resurrect the replaced version from the old generation.
    repo.release("o", "s", between_generations["lease_token"])
    activate(repo, second, 1)
    repo.release("o", "s", lease["lease_token"])
    current = repo.acquire("o", "s", "p")
    current_rows = repo.read_entity_relation_rows(
        "o", "s", current["lease_token"], "p", "甲", "outgoing"
    )
    assert [(row["subject"], row["object"]) for row in current_rows] == [("甲", "丁")]

    unmaterialized = build(repo, "relation-old-format", [updated, *docs[1:]])
    with psycopg.connect(pg_dsn) as conn:
        conn.execute(
            "UPDATE vka_vector.generations SET relations_ready=false WHERE generation_id=%s",
            (unmaterialized["generation_id"],),
        )
    with pytest.raises(RelationIndexNotReady, match="relation_index_not_ready"):
        repo.activate("o", "s", unmaterialized["generation_id"], "p", 2)

    assert repo.delete_source("o", "s", "second")
    with pytest.raises(IndexSnapshotChanged, match="index snapshot changed"):
        repo.read_entity_relation_rows("o", "s", current["lease_token"], "p", "乙", "outgoing")
    after_delete = repo.acquire("o", "s", "p")
    assert repo.read_entity_relation_rows(
        "o", "s", after_delete["lease_token"], "p", "乙", "outgoing"
    ) == []  # A fresh lease may not disclose a logically deleted source's old relation.
    repo.release("o", "s", after_delete["lease_token"])
    remaining = [updated, *docs[2:]]
    third = build(repo, "relation-source-removed", remaining)
    activate(repo, third, 2)
    repo.release("o", "s", current["lease_token"])
    latest = repo.acquire("o", "s", "p")
    assert repo.read_entity_relation_rows(
        "o", "s", latest["lease_token"], "p", "乙", "outgoing"
    ) == []

    with psycopg.connect(pg_dsn) as conn:
        for generation in conn.execute(
            "SELECT generation_id,physical_table FROM vka_vector.generations "
            "WHERE owner_id='o' AND scope_id='s'"
        ).fetchall():
            conn.execute(sql.SQL("DROP TABLE vka_vector.{}").format(sql.Identifier(generation[1])))
        conn.execute(
            "UPDATE vka_vector.scopes SET active_generation_id=NULL "
            "WHERE owner_id='o' AND scope_id='s'"
        )
        conn.execute("DELETE FROM vka_vector.reader_leases WHERE owner_id='o' AND scope_id='s'")
        conn.execute("DELETE FROM vka_vector.generations WHERE owner_id='o' AND scope_id='s'")
        assert conn.execute(
            "SELECT count(*) FROM vka_vector.relation_facts WHERE owner_id='o' AND scope_id='s'"
        ).fetchone()[0] == 0


def test_upgrade_001_preserves_legacy_data_but_requires_rebuild(pg_dsn, tmp_path, monkeypatch):
    old_sql = files("vka_core").joinpath("vector_sql/001_vectors.sql").read_bytes()
    local = tmp_path / "package" / "vector_sql"
    local.mkdir(parents=True)
    (local / "001_vectors.sql").write_bytes(old_sql)
    repo = IndexRepository(pg_dsn)
    with monkeypatch.context() as m:
        m.setattr(vector_store, "files", lambda _: local.parent)
        repo.migrate()
    generation = uuid4()
    table = "g_" + generation.hex
    with repo._transaction() as conn:
        p = profile()
        conn.execute(
            "INSERT INTO vka_vector.profiles VALUES (%s,%s,%s,%s,%s)",
            tuple(p.model_dump().values()),
        )
        conn.execute(
            "INSERT INTO vka_vector.generations VALUES (%s,'o','s','p',%s,'ready','legacy',%s,1)",
            (generation, table, "b" * 64),
        )
        conn.execute(
            sql.SQL(
                "CREATE TABLE vka_vector.{} (chunk_id text PRIMARY KEY "
                "REFERENCES vka_vector.chunks(chunk_id),embedding public.vector(1024) NOT NULL)"
            ).format(sql.Identifier(table))
        )
        repo._write_document(conn, "o", "s", VectorDocument.model_validate(document()), table)
    repo.migrate()
    repo.migrate()
    assert repo.search("o", "s", str(generation), "p", unit())
    with pytest.raises(VectorError, match="rebuild"):
        repo.activate("o", "s", str(generation), "p", 0)
    new = build(repo, "rebuilt")
    activate(repo, new)
    assert search(repo, repo.acquire("o", "s", "p"))
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute(
            "SELECT checksum FROM vka_vector.migrations WHERE version='001_vectors.sql'"
        ).fetchone() == (sha256(old_sql).hexdigest(),)
        assert conn.execute("SELECT count(*) FROM vka_vector.{}".format(table)).fetchone() == (1,)
