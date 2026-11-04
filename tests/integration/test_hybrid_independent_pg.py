"""MAIN ONLY: integrate under tests/integration to reuse isolated pg_dsn fixture.

Synthetic vectors, no model; reviewer has NOT executed PostgreSQL tests.
"""

from hashlib import sha256
from uuid import UUID

import psycopg
import pytest
from psycopg import sql
from vka_core import lexical
from vka_core.import_jobs import import_profile
from vka_core.index_lifecycle import IndexRepository


def document(text="不允许删除 PostgreSQL 数据库"):
    return dict(
        source_id="review-source",
        normalized_text=text,
        version_sha256=sha256(text.encode()).hexdigest(),
        chunker_id="review-span-v1",
        chunks=[
            dict(
                key="chunk",
                ordinal=0,
                start=0,
                end=len(text),
                text=text,
                vector=[1.0] + [0.0] * 1023,
            )
        ],
    )


@pytest.mark.parametrize(
    "text",
    [
        "不允许删除数据库",
        "x'); DROP TABLE x; --",
        "ABC123 中文",
        "é\nStraße",
        "a" * 256,
        "&& | ! :* ()",
    ],
)
def test_real_pg_parser_preserves_encoded_jieba_lexemes(pg_dsn, text):
    terms = lexical.document_terms(text)
    query = lexical.query_terms(text)
    with psycopg.connect(pg_dsn) as conn:
        actual = conn.execute(
            "SELECT tsvector_to_array(to_tsvector('pg_catalog.simple', %s))", (terms,)
        ).fetchone()[0]
        assert actual == sorted(set(terms.split()))
        if query:
            assert conn.execute(
                "SELECT to_tsvector('pg_catalog.simple', %s) "
                "@@ to_tsquery('pg_catalog.simple', %s)",
                (terms, query),
            ).fetchone()[0]


def test_real_generation_lexemes_and_profile_are_not_overwritten_by_later_policy(
    pg_dsn, monkeypatch
):
    repo = IndexRepository(pg_dsn)
    repo.migrate()
    old_profile = lexical.LEXICAL_PROFILE
    first = repo.ingest("review-owner", "review-topic", import_profile(), [document()], "first")
    monkeypatch.setattr(lexical, "LEXICAL_PROFILE", "synthetic-review-next-policy")
    monkeypatch.setattr(lexical, "document_terms", lambda _: "reviewnextlexeme")
    second = repo.ingest("review-owner", "review-topic", import_profile(), [document()], "second")
    with psycopg.connect(pg_dsn) as conn:
        rows = conn.execute(
            "SELECT generation_id,lexical_profile_id FROM vka_vector.generations "
            "ORDER BY generation_id"
        ).fetchall()
        profiles = {str(g): p for g, p in rows}
        assert profiles[first["generation_id"]] == old_profile
        assert profiles[second["generation_id"]] == "synthetic-review-next-policy"
        terms = []
        for generation in (first, second):
            name = "g_" + UUID(generation["generation_id"]).hex
            terms.append(
                conn.execute(
                    sql.SQL("SELECT lexical::text FROM vka_vector.{}").format(sql.Identifier(name))
                ).fetchone()[0]
            )
            indexes = conn.execute(
                "SELECT indexdef FROM pg_indexes WHERE schemaname='vka_vector' AND tablename=%s",
                (name,),
            ).fetchall()
            assert any("USING gin (lexical)" in x[0] for x in indexes)
        assert "reviewnextlexeme" not in terms[0] and "reviewnextlexeme" in terms[1]
        assert terms[0] != terms[1]
