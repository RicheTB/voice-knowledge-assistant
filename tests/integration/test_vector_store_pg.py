"""Real PG17/vector tests; use only the harness-owned per-test pg_dsn database.

No embedding model is used. The main agent runs these against the isolated PG
cluster; ordinary offline pytest skips them when its provisioning is absent.
"""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import sql
from vka_core.queue import QueueRepository
from vka_core.vector_store import VectorError, VectorProfile, VectorRepository


def unit(axis=0, sign=1.0):
    result = [0.0] * 1024
    result[axis] = sign
    return result


def profile(profile_id="p", **updates):
    data = dict(
        profile_id=profile_id,
        model_revision="revision-1",
        assets_sha256="a" * 64,
        preprocessing="NFC_LF_v1",
    )
    data.update(updates)
    return VectorProfile(**data)


def document(source="source", text="合成正文", axis=0, expected=None):
    return dict(
        source_id=source,
        normalized_text=text,
        version_sha256=sha256(text.encode()).hexdigest(),
        chunker_id="chunker-v1",
        expected_current_sha256=expected,
        chunks=[
            dict(key="chunk-0", ordinal=0, start=0, end=len(text), text=text, vector=unit(axis))
        ],
    )


def split_document():
    result = document()
    result["chunks"] = [
        dict(key="chunk-0", ordinal=0, start=0, end=2, text="合成", vector=unit()),
        dict(key="chunk-1", ordinal=1, start=2, end=4, text="正文", vector=unit(1)),
    ]
    return result


@pytest.fixture
def repo(pg_dsn):
    result = VectorRepository(pg_dsn)
    result.migrate()
    return result


def ingest(repo, docs=None, key="key", owner="owner", scope="scope", p=None):
    return repo.ingest(owner, scope, p or profile(), docs or [document()], key)


def search(repo, receipt, owner="owner", scope="scope", vector=None, k=5):
    return repo.search(
        owner, scope, receipt["generation_id"], receipt["profile_id"], vector or unit(), k=k
    )


def resolve(repo, receipt, ids, owner="owner", scope="scope"):
    return repo.resolve_hits(owner, scope, receipt["generation_id"], receipt["profile_id"], ids)


def test_real_type_exact_cosine_ties_and_reconnect(repo, pg_dsn):
    receipt = ingest(repo, [document("first"), document("second"), document("orthogonal", axis=1)])
    assert set(receipt) == {"generation_id", "profile_id", "chunk_count"}
    assert receipt["chunk_count"] == 3
    generation = UUID(receipt["generation_id"])
    hits = search(repo, receipt)
    assert [h["score"] for h in hits] == pytest.approx([1, 1, 0])
    assert [h["chunk_id"] for h in hits[:2]] == sorted(h["chunk_id"] for h in hits[:2])
    assert len({h["chunk_id"] for h in hits}) == 3
    assert all(h["generation_id"] == str(generation) and h["profile_id"] == "p" for h in hits)
    assert set(hits[0]) == {
        "chunk_id",
        "source_id",
        "version_sha256",
        "key",
        "text",
        "start",
        "end",
        "score",
        "generation_id",
        "profile_id",
    }
    with psycopg.connect(pg_dsn) as conn:
        row = conn.execute(
            sql.SQL(
                "SELECT pg_typeof(embedding)::text, public.vector_dims(embedding) "
                "FROM vka_vector.{} LIMIT 1"
            ).format(sql.Identifier("g_" + generation.hex))
        ).fetchone()
        assert row == ("vector", 1024)
        assert conn.execute("SELECT state FROM vka_vector.generations").fetchone() == ("ready",)
    # Every repository operation opens a fresh connection; no in-memory index is needed.
    assert search(VectorRepository(pg_dsn), receipt) == hits
    ids = [h["chunk_id"] for h in reversed(hits)]
    assert [h["chunk_id"] for h in resolve(repo, receipt, ids + ids[:1])] == ids + ids[:1]
    assert resolve(repo, receipt, ["0" * 64]) == []
    assert resolve(repo, receipt, []) == []


def test_atomic_idempotency_and_payload_conflict(repo, pg_dsn):
    with ThreadPoolExecutor(max_workers=4) as pool:
        receipts = list(pool.map(lambda _: ingest(repo), range(4)))
    assert receipts == [receipts[0]] * 4
    changed = document()
    changed["chunks"][0]["vector"] = unit(1)
    with pytest.raises(ValueError, match="idempotency"):
        ingest(repo, [changed])
    with psycopg.connect(pg_dsn) as conn:
        for table in ("generations", "versions", "chunks", "sources"):
            assert (
                conn.execute(
                    sql.SQL("SELECT count(*) FROM vka_vector.{}").format(sql.Identifier(table))
                ).fetchone()[0]
                == 1
            )


@pytest.mark.parametrize("context", ["owner", "scope", "profile", "generation"])
def test_wrong_context_rejected_for_search_and_resolve(repo, context):
    receipt = ingest(repo)
    hit = search(repo, receipt)[0]
    values = dict(
        owner_id="owner", scope_id="scope", generation_id=receipt["generation_id"], profile_id="p"
    )
    values[
        {
            "owner": "owner_id",
            "scope": "scope_id",
            "profile": "profile_id",
            "generation": "generation_id",
        }[context]
    ] = str(uuid4()) if context == "generation" else "other"
    with pytest.raises(VectorError, match="context"):
        repo.search(**values, query_vector=unit())
    with pytest.raises(VectorError, match="context"):
        repo.resolve_hits(**values, chunk_ids=[hit["chunk_id"]])


def test_same_source_names_and_text_across_scopes_remain_isolated(repo):
    receipts = [ingest(repo), ingest(repo, owner="other"), ingest(repo, scope="other")]
    hits = [
        search(repo, receipts[0]),
        search(repo, receipts[1], owner="other"),
        search(repo, receipts[2], scope="other"),
    ]
    assert len({h[0]["chunk_id"] for h in hits}) == 3
    assert repo.delete_source("owner", "scope", "source")
    assert search(repo, receipts[0]) == []
    assert search(repo, receipts[1], owner="other")
    assert search(repo, receipts[2], scope="other")


@pytest.mark.parametrize(
    "field,value",
    [
        ("model_revision", "revision-2"),
        ("assets_sha256", "b" * 64),
        ("preprocessing", "different-v1"),
    ],
)
def test_profile_is_immutable(repo, field, value):
    receipt = ingest(repo)
    with pytest.raises(VectorError, match="immutable"):
        ingest(repo, key="different", p=profile(**{field: value}))
    assert search(repo, receipt)
    other = ingest(repo, key="different-profile", p=profile("other-model"))
    assert search(repo, other)
    with pytest.raises(VectorError):
        repo.search("owner", "scope", other["generation_id"], "p", unit())


def test_version_update_filters_old_generations_and_does_not_touch_other_source(repo):
    original = [document("first"), document("second")]
    old = ingest(repo, original)
    old_hits = search(repo, old)
    old_ids = [h["chunk_id"] for h in old_hits]
    new = ingest(
        repo, [document("first", "更新正文", expected=original[0]["version_sha256"])], key="update"
    )
    assert [h["source_id"] for h in search(repo, old)] == ["second"]
    assert [h["source_id"] for h in resolve(repo, old, old_ids)] == ["second"]
    assert search(repo, new)[0]["text"] == "更新正文"
    # Retrying the first payload returns its receipt without reverting the current version.
    assert ingest(repo, original) == old
    assert [h["source_id"] for h in search(repo, old)] == ["second"]
    assert search(repo, new)[0]["text"] == "更新正文"


def test_new_source_requires_none_expected_hash(repo, pg_dsn):
    with pytest.raises(VectorError, match="new source"):
        ingest(repo, [document(expected="a" * 64)])
    with psycopg.connect(pg_dsn) as conn:
        for table in ("sources", "versions", "chunks", "generations", "profiles"):
            assert (
                conn.execute(
                    sql.SQL("SELECT count(*) FROM vka_vector.{}").format(sql.Identifier(table))
                ).fetchone()[0]
                == 0
            )
    assert ingest(repo)["chunk_count"] == 1


@pytest.mark.parametrize("case", ["late-v1", "stale-expected", "wrong-expected", "no-expected"])
def test_stale_source_writes_reject_entire_batch_without_generation(repo, pg_dsn, case):
    original = [document(), document("untouched", "旁支正文")]
    first = ingest(repo, original)
    current = document(text="第二版本", expected=original[0]["version_sha256"])
    second = ingest(repo, [current], key="second")
    # A valid change placed before the invalid source must not become visible.
    side_change = document("untouched", "不可提交", expected=original[1]["version_sha256"])
    bad = document(text="第三版本")
    if case in ("late-v1", "stale-expected"):
        bad = document()
    if case == "stale-expected":
        bad["expected_current_sha256"] = original[0]["version_sha256"]
    elif case == "wrong-expected":
        bad["expected_current_sha256"] = "b" * 64
    with psycopg.connect(pg_dsn) as conn:
        counts_before = [
            conn.execute(
                sql.SQL("SELECT count(*) FROM vka_vector.{}").format(sql.Identifier(table))
            ).fetchone()[0]
            for table in ("sources", "versions", "chunks", "generations", "profiles")
        ]
        tables_before = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='vka_vector' ORDER BY tablename"
        ).fetchall()
    with pytest.raises(VectorError, match="source current version mismatch"):
        ingest(
            repo,
            [side_change, document("new-source"), bad],
            key="rejected",
            p=profile("not-created"),
        )
    assert search(repo, second)[0]["text"] == "第二版本"
    assert [h["text"] for h in search(repo, first)] == ["旁支正文"]
    # Original receipts are still reusable, without replaying their old writes.
    assert ingest(repo, original) == first
    assert ingest(repo, [current], key="second") == second
    with psycopg.connect(pg_dsn) as conn:
        assert [
            conn.execute(
                sql.SQL("SELECT count(*) FROM vka_vector.{}").format(sql.Identifier(table))
            ).fetchone()[0]
            for table in ("sources", "versions", "chunks", "generations", "profiles")
        ] == counts_before
        assert (
            conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname='vka_vector' ORDER BY tablename"
            ).fetchall()
            == tables_before
        )


def test_same_current_content_can_rebuild_new_profile_without_matching_expected(repo):
    original = document()
    ingest(repo, [original])
    current = document(text="第二版本", expected=original["version_sha256"])
    receipt = ingest(repo, [current], key="update")
    for i, expected in enumerate((None, "b" * 64)):
        rebuilt = document(text="第二版本", expected=expected)
        rebuilt_receipt = ingest(repo, [rebuilt], key=f"rebuild-{i}", p=profile(f"new-p-{i}"))
        assert search(repo, rebuilt_receipt)[0]["text"] == "第二版本"
    assert search(repo, receipt)[0]["text"] == "第二版本"
    # expected_current_sha256 participates in the idempotency payload.
    with pytest.raises(ValueError, match="idempotency"):
        ingest(repo, [document(text="第二版本")], key="update")


def test_concurrent_content_updates_have_one_compare_and_set_winner(repo, pg_dsn):
    original = document()
    ingest(repo, [original])

    def update(i):
        changed = document(text=f"并发版本{i}", expected=original["version_sha256"])
        try:
            return ingest(repo, [changed], key=f"update-{i}")
        except VectorError as error:
            assert "source current version mismatch" in str(error)
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        receipts = list(pool.map(update, range(2)))
    winners = [r for r in receipts if r is not None]
    assert len(winners) == 1
    assert len(search(repo, winners[0])) == 1
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_vector.generations").fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM vka_vector.versions").fetchone()[0] == 2


def test_delete_filters_every_generation_resolve_and_late_ingest(repo, pg_dsn):
    first = ingest(repo)
    second = ingest(repo, key="second")
    ids = [h["chunk_id"] for h in search(repo, first)]
    assert repo.delete_source("owner", "scope", "source")
    assert repo.delete_source("owner", "scope", "source")
    for receipt in (first, second):
        assert search(repo, receipt) == []
        assert resolve(repo, receipt, ids) == []
    for key in ("key", "late-new-key"):
        with pytest.raises(VectorError, match="deleted"):
            ingest(repo, key=key)
    with pytest.raises(VectorError, match="deleted"):
        ingest(
            repo,
            [document(text="试图复活", expected=document()["version_sha256"])],
            key="deleted-with-valid-expected",
        )
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_vector.generations").fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM vka_vector.chunks").fetchone()[0] == 1


def test_delete_before_first_ingest_keeps_tombstone(repo):
    assert not repo.delete_source("owner", "scope", "never-arrived")
    assert not repo.delete_source("owner", "scope", "never-arrived")
    with pytest.raises(VectorError, match="deleted"):
        ingest(repo, [document("never-arrived")])


def test_delete_and_ingest_share_serialization_lock(repo):
    receipt = ingest(repo)

    def update():
        try:
            return ingest(
                repo,
                [document(text="新版正文", expected=document()["version_sha256"])],
                key="update",
            )
        except VectorError as error:
            assert "deleted" in str(error)
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        writing = pool.submit(update)
        deleting = pool.submit(repo.delete_source, "owner", "scope", "source")
        updated = writing.result()
        assert deleting.result()
    assert search(repo, receipt) == []
    if updated:
        assert search(repo, updated) == []
    with pytest.raises(VectorError, match="deleted"):
        ingest(repo, key="late")


def test_eight_generation_cap_and_idempotent_retry_at_cap(repo, pg_dsn):
    receipts = [ingest(repo, key=str(i)) for i in range(8)]
    assert len({r["generation_id"] for r in receipts}) == 8
    assert ingest(repo, key="0") == receipts[0]
    with pytest.raises(VectorError, match="generation limit"):
        ingest(
            repo, [document(text="不应写入", expected=document()["version_sha256"])], key="ninth"
        )
    assert search(repo, receipts[0])[0]["text"] == "合成正文"
    assert ingest(repo, scope="other")["chunk_count"] == 1
    assert ingest(repo, owner="other")["chunk_count"] == 1
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_vector.versions").fetchone()[0] == 3


def test_concurrent_cap_cannot_create_ninth_generation(repo):
    def write(i):
        try:
            return ingest(repo, key=str(i))
        except VectorError as error:
            assert "generation limit" in str(error)
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        receipts = list(pool.map(write, range(10)))
    assert sum(r is not None for r in receipts) == 8


def test_mid_batch_failure_rolls_back_facts_generation_and_ddl(repo, pg_dsn):
    original = ingest(repo)
    with psycopg.connect(pg_dsn) as conn:
        conn.execute(
            "CREATE FUNCTION vka_vector.reject_chunk() RETURNS trigger LANGUAGE plpgsql AS $$ "
            "BEGIN IF NEW.key='fail' THEN RAISE EXCEPTION 'private injected failure'; "
            "END IF; RETURN NEW; END $$"
        )
        conn.execute(
            "CREATE TRIGGER reject_chunk BEFORE INSERT ON vka_vector.chunks "
            "FOR EACH ROW EXECUTE FUNCTION vka_vector.reject_chunk()"
        )
        tables_before = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='vka_vector' ORDER BY tablename"
        ).fetchall()
    broken = document("second")
    broken["chunks"][0]["key"] = "fail"
    updated = document(text="原子更新", expected=document()["version_sha256"])
    with pytest.raises(VectorError, match="vector database operation failed") as error:
        ingest(repo, [updated, broken], key="broken", p=profile("rollback-p"))
    assert "private" not in str(error.value)
    assert search(repo, original)[0]["text"] == "合成正文"
    with psycopg.connect(pg_dsn) as conn:
        assert (
            conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname='vka_vector' ORDER BY tablename"
            ).fetchall()
            == tables_before
        )
        for table in ("sources", "versions", "chunks", "generations", "profiles"):
            assert (
                conn.execute(
                    sql.SQL("SELECT count(*) FROM vka_vector.{}").format(sql.Identifier(table))
                ).fetchone()[0]
                == 1
            )
        conn.execute("DROP TRIGGER reject_chunk ON vka_vector.chunks")
        conn.execute("DROP FUNCTION vka_vector.reject_chunk()")
    assert ingest(repo, [updated, broken], key="broken")["chunk_count"] == 2


def test_chunker_id_cannot_redefine_existing_ordinal_or_key(repo):
    receipt = ingest(repo)
    changed = document()
    changed["chunks"][0].update(end=2, text="合成")
    with pytest.raises(VectorError, match="chunk definition"):
        ingest(repo, [changed], key="redefined")
    assert search(repo, receipt)[0]["text"] == "合成正文"
    changed["chunker_id"] = "chunker-v2"
    assert ingest(repo, [changed], key="new-chunker")["chunk_count"] == 1


@pytest.mark.parametrize("change", ["added", "removed"])
def test_complete_chunk_set_rejects_addition_or_removal_without_partial_generation(
    repo, pg_dsn, change
):
    original = [split_document(), document("side", "旁支正文")]
    receipt = ingest(repo, original)
    hits_before = search(repo, receipt)
    changed = split_document()
    if change == "added":
        changed["chunks"].append(
            dict(key="extra", ordinal=2, start=0, end=4, text="合成正文", vector=unit(2))
        )
    else:
        changed["chunks"].pop()
    side_update = document("side", "不得提交", expected=original[1]["version_sha256"])
    with psycopg.connect(pg_dsn) as conn:
        tables_before = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='vka_vector' ORDER BY tablename"
        ).fetchall()
    with pytest.raises(VectorError, match="chunk definition set"):
        ingest(
            repo,
            [side_update, document("new-source"), changed],
            key="changed-set",
            p=profile("not-created"),
        )
    assert search(repo, receipt) == hits_before
    assert [
        h["chunk_id"] for h in resolve(repo, receipt, [h["chunk_id"] for h in hits_before])
    ] == [h["chunk_id"] for h in hits_before]
    with psycopg.connect(pg_dsn) as conn:
        for table, count in (
            ("sources", 2),
            ("versions", 2),
            ("chunks", 3),
            ("generations", 1),
            ("profiles", 1),
        ):
            assert (
                conn.execute(
                    sql.SQL("SELECT count(*) FROM vka_vector.{}").format(sql.Identifier(table))
                ).fetchone()[0]
                == count
            )
        assert (
            conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname='vka_vector' ORDER BY tablename"
            ).fetchall()
            == tables_before
        )
    # The rejected key did not reserve a receipt or any new profile/facts.
    assert ingest(repo, original, key="changed-set")["chunk_count"] == 3


def test_unchanged_chunk_set_rebuilds_with_reordered_input_and_new_vectors(repo):
    original = split_document()
    first = ingest(repo, [original])
    changed = split_document()
    changed["chunks"].reverse()
    changed["chunks"][0]["vector"] = unit(2)
    second = ingest(repo, [changed], key="rebuild", p=profile("new-profile"))
    assert {h["chunk_id"] for h in search(repo, first)} == {
        h["chunk_id"] for h in search(repo, second)
    }
    assert search(repo, first, vector=unit(1))[0]["text"] == "正文"
    assert search(repo, second, vector=unit(2))[0]["text"] == "正文"


def test_different_chunkers_coexist_in_explicit_generations(repo, pg_dsn):
    first = ingest(repo, [split_document()])
    new_chunks = document()
    new_chunks["chunker_id"] = "chunker-v2"
    second = ingest(repo, [new_chunks], key="other-chunker")
    first_hits = search(repo, first)
    second_hits = search(repo, second)
    assert len(first_hits) == 2
    assert [h["text"] for h in second_hits] == ["合成正文"]
    assert {h["chunk_id"] for h in first_hits}.isdisjoint(h["chunk_id"] for h in second_hits)
    assert resolve(repo, first, [second_hits[0]["chunk_id"]]) == []
    assert resolve(repo, second, [h["chunk_id"] for h in first_hits]) == []
    assert search(repo, first) == first_hits
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_vector.versions").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM vka_vector.chunks").fetchone()[0] == 3


def test_migration_repeat_and_queue_resources_are_independent(repo, pg_dsn):
    repo.migrate()
    queue = QueueRepository(pg_dsn)
    queue.migrate()
    repo.migrate()
    queue.migrate()
    assert queue.enqueue("queue-still-works")
    assert ingest(repo)
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute(
            "SELECT version FROM vka_vector.migrations ORDER BY version"
        ).fetchall() == [
            ("001_vectors.sql",),
            ("002_index_lifecycle.sql",),
            ("003_lexical_profile.sql",),
            ("004_topic_labels.sql",),
            ("005_topic_privacy.sql",),
            ("006_persistent_relations.sql",),
        ]
        assert conn.execute(
            "SELECT version FROM vka_queue.migrations ORDER BY version"
        ).fetchall() == [
            ("001_queue.sql",),
            ("002_import_jobs.sql",),
            ("003_source_collection.sql",),
            ("004_bounded_supplement.sql",),
            ("005_source_removals.sql",),
            ("006_automatic_research.sql",),
            ("007_partial_answer_research_opt_in.sql",),
        ]


def test_sql006_backfills_existing_generations_after_streamed_upgrade(repo, pg_dsn):
    text = "迁移前文本【关系：甲｜位于｜乙】继续保持原文"
    receipt = ingest(
        repo,
        [document(text=text)],
        key="synthetic-backfill-key",
        owner="synthetic-backfill-owner",
        scope="synthetic-backfill-scope",
    )
    generation_id = receipt["generation_id"]

    with psycopg.connect(pg_dsn) as conn:
        initial = conn.execute(
            "SELECT source_id,version_sha256,chunk_id,start_offset,end_offset,"
            "subject,predicate,object,quote FROM vka_vector.relation_facts "
            "WHERE generation_id=%s",
            (generation_id,),
        ).fetchall()
        assert len(initial) == 1
        conn.execute(
            "DELETE FROM vka_vector.relation_facts WHERE generation_id=%s", (generation_id,)
        )
        conn.execute("ALTER TABLE vka_vector.generations DROP COLUMN relations_ready")
        conn.execute("DROP TABLE vka_vector.relation_facts")
        conn.execute(
            "DELETE FROM vka_vector.migrations WHERE version='006_persistent_relations.sql'"
        )

    repo.migrate()

    with psycopg.connect(pg_dsn) as conn:
        ready = conn.execute(
            "SELECT relations_ready FROM vka_vector.generations WHERE generation_id=%s",
            (generation_id,),
        ).fetchone()
        restored = conn.execute(
            "SELECT source_id,version_sha256,chunk_id,start_offset,end_offset,"
            "subject,predicate,object,quote FROM vka_vector.relation_facts "
            "WHERE generation_id=%s",
            (generation_id,),
        ).fetchall()

    assert ready == (True,)
    assert restored == initial


@pytest.mark.parametrize("change,match", [("checksum", "checksum"), ("unknown", "unknown")])
def test_migration_drift_rejected(repo, pg_dsn, change, match):
    with psycopg.connect(pg_dsn) as conn:
        if change == "checksum":
            conn.execute("UPDATE vka_vector.migrations SET checksum='wrong'")
        else:
            conn.execute("INSERT INTO vka_vector.migrations VALUES ('future.sql','unknown')")
    with pytest.raises(VectorError, match=match):
        repo.migrate()


@pytest.mark.parametrize("with_empty_ledger", [False, True])
def test_unknown_schema_is_not_adopted(pg_dsn, with_empty_ledger):
    with psycopg.connect(pg_dsn) as conn:
        conn.execute("CREATE SCHEMA vka_vector")
        if with_empty_ledger:
            conn.execute("CREATE TABLE vka_vector.migrations(version text, checksum text)")
    with pytest.raises(VectorError):
        VectorRepository(pg_dsn).migrate()
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT to_regclass('vka_vector.generations')").fetchone()[0] is None


def test_vector_extension_wrong_schema_rejected(pg_dsn):
    with psycopg.connect(pg_dsn) as conn:
        conn.execute("CREATE SCHEMA wrong_vector")
        conn.execute("CREATE EXTENSION vector WITH SCHEMA wrong_vector VERSION '0.8.6'")
    with pytest.raises(VectorError, match="extension version or schema"):
        VectorRepository(pg_dsn).migrate()


def test_unmigrated_repository_does_not_auto_migrate(pg_dsn):
    with pytest.raises(VectorError, match="database operation failed"):
        ingest(VectorRepository(pg_dsn))
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT to_regnamespace('vka_vector')").fetchone()[0] is None
