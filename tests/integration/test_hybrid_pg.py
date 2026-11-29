"""Real FTS, migration, current-fact filtering and service fusion on owned PG."""

from hashlib import sha256
from importlib.resources import files
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from vka_core import vector_store
from vka_core.embedding_eval import PROFILE
from vka_core.import_jobs import import_profile
from vka_core.index_lifecycle import IndexRepository, LexicalIndexNotReady
from vka_core.lexical import LEXICAL_PROFILE, query_terms
from vka_core.local_search import SearchError, SearchService
from vka_core.vector_store import VectorDocument


def document(source="pg", text="PostgreSQL 保存数据，禁止自动删除资料"):
    return dict(
        source_id=source,
        normalized_text=text,
        version_sha256=sha256(text.encode()).hexdigest(),
        chunker_id="span-v1",
        chunks=[
            dict(
                key=source,
                ordinal=0,
                start=0,
                end=len(text),
                text=text,
                vector=[1.0] + [0.0] * 1023,
            )
        ],
    )


def test_real_hybrid_ranking_and_deletion(pg_dsn):
    repo = IndexRepository(pg_dsn)
    repo.migrate()
    generation = repo.ingest(
        "o", "s", import_profile(), [document(), document("redis", "Redis 保存临时候选缓存")], "new"
    )
    repo.activate("o", "s", generation["generation_id"], PROFILE, 0)
    encoder = Mock(return_value=[[1.0] + [0.0] * 1023])
    service = SearchService(repo, Path("/model"), Path("/assets"), mode="hybrid", encoder=encoder)
    found = service.search("o", "s", "PostgreSQL", 2)
    assert found["retrieval_mode"] == "hybrid"
    assert found["evidence"][0]["source_id"] == "pg"
    assert 0 < found["evidence"][0]["score"] < 0.04
    assert repo.status("o", "s", include_lexical=True)["lexical_profile_id"] == LEXICAL_PROFILE
    assert repo.delete_source("o", "s", "pg")
    remaining = service.search("o", "s", "PostgreSQL", 2)
    assert [x["source_id"] for x in remaining["evidence"]] == ["redis"]
    assert repo.status("o", "s")["live_leases"] == 0


def test_answer_search_expands_a_two_hop_relation_from_current_postgres_generation(pg_dsn):
    repo = IndexRepository(pg_dsn)
    repo.migrate()
    toward = [1.0] + [0.0] * 1023
    away = [-1.0] + [0.0] * 1023
    neutral = [0.0, 1.0] + [0.0] * 1022

    first = document("relation-first", "资料：甲如何连接到乙【关系：甲｜连接｜乙】")
    second = document("relation-second", "资料：乙进一步属于丙【关系：乙｜属于｜丙】")
    first["chunks"][0]["vector"] = toward
    second["chunks"][0]["vector"] = away
    distractors = [document(f"neutral-{i}", f"中性资料{i}") for i in range(6)]
    for item in distractors:
        item["chunks"][0]["vector"] = neutral

    generation = repo.ingest(
        "o", "s", import_profile(), [first, second, *distractors], "two-hop-answer"
    )
    repo.activate("o", "s", generation["generation_id"], PROFILE, 0)
    service = SearchService(
        repo, Path("/model"), Path("/assets"), encoder=Mock(return_value=[toward])
    )

    initial = service.search("o", "s", "甲如何连接到丙？", 5)
    assert "relation-second" not in {item["source_id"] for item in initial["evidence"]}
    enriched = service.search_for_answer("o", "s", "甲如何连接到丙？", 5)

    assert {"relation-first", "relation-second"} <= {
        item["source_id"] for item in enriched["evidence"]
    }
    assert enriched["snapshot"]["generation_id"] == generation["generation_id"]
    assert repo.status("o", "s")["live_leases"] == 0


def test_actual_002_upgrade_preserves_active_dense_and_requires_explicit_rebuild(
    pg_dsn, tmp_path, monkeypatch
):
    local = tmp_path / "package" / "vector_sql"
    local.mkdir(parents=True)
    for name in ("001_vectors.sql", "002_index_lifecycle.sql"):
        (local / name).write_bytes(files("vka_core").joinpath("vector_sql", name).read_bytes())
    repo = IndexRepository(pg_dsn)
    with monkeypatch.context() as m:
        m.setattr(vector_store, "files", lambda _: local.parent)
        repo.migrate()
    generation = uuid4()
    table = "g_" + generation.hex
    with repo._transaction() as conn:
        conn.execute(
            "INSERT INTO vka_vector.profiles VALUES (%s,%s,%s,%s,%s)",
            tuple(import_profile().model_dump().values()),
        )
        conn.execute(
            "INSERT INTO vka_vector.generations "
            "(generation_id,owner_id,scope_id,profile_id,physical_table,state,"
            "idempotency_key,payload_sha256,chunk_count) "
            "VALUES (%s,'o','s',%s,%s,'ready','legacy',%s,1)",
            (generation, PROFILE, table, "b" * 64),
        )
        conn.execute(
            sql.SQL(
                "CREATE TABLE vka_vector.{} (chunk_id text PRIMARY KEY "
                "REFERENCES vka_vector.chunks(chunk_id),"
                "embedding public.vector(1024) NOT NULL)"
            ).format(sql.Identifier(table))
        )
        repo._write_document(conn, "o", "s", VectorDocument.model_validate(document()), table)
        conn.execute(
            "UPDATE vka_vector.generations SET built_data_revision=1 WHERE generation_id=%s",
            (generation,),
        )
    repo.activate("o", "s", str(generation), PROFILE, 0)
    repo.migrate()
    repo.migrate()
    assert repo.status("o", "s", include_lexical=True)["lexical_profile_id"] is None
    encoder = Mock(return_value=[[1.0] + [0.0] * 1023])
    dense = SearchService(repo, Path("/model"), Path("/assets"), encoder=encoder)
    assert dense.search("o", "s", "PostgreSQL")["evidence"]
    hybrid = SearchService(repo, Path("/model"), Path("/assets"), encoder=Mock(), mode="hybrid")
    with pytest.raises(SearchError, match="lexical_index_not_ready"):
        hybrid.search("o", "s", "PostgreSQL")
    hybrid.encoder.assert_not_called()
    lease = repo.acquire("o", "s", PROFILE)
    try:
        with pytest.raises(LexicalIndexNotReady):
            repo.lexical_leased("o", "s", lease["lease_token"], PROFILE, query_terms("数据库"))
    finally:
        repo.release("o", "s", lease["lease_token"])
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_schema='vka_vector' AND table_name=%s AND column_name='lexical'",
            (table,),
        ).fetchone() == (0,)
    new = repo.ingest("o", "s", import_profile(), [document()], "explicit-new")
    repo.activate("o", "s", new["generation_id"], PROFILE, 1)
    hybrid.encoder = encoder
    assert hybrid.search("o", "s", "数据库")["evidence"]
