"""Read-only recomputation checks for SQL 006's derived relation facts."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from typing import Any
from uuid import uuid4

from psycopg import sql
from psycopg.rows import dict_row

from vka_core.evidence_relations import iter_ordered_declarations
from vka_core.migration_catalog import (
    require_migration_database_admission_closed,
    require_migration_snapshot_transaction,
)
from vka_core.vector_store import _physical_table

_MAX_GENERATIONS = 10_000
_MAX_FACTS = 10_000_000


def _encoded(values) -> bytes:
    try:
        return json.dumps(
            list(values), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError):
        raise RuntimeError("migration_relation_facts_invalid") from None


def _source_query(table: str) -> sql.Composed:
    return sql.SQL(
        "SELECT e.chunk_id,s.source_id,v.version_sha256,c.start_offset AS start,c.text "
        "FROM vka_vector.{} AS e "
        "JOIN vka_vector.chunks AS c ON c.chunk_id=e.chunk_id "
        "JOIN vka_vector.versions AS v ON v.version_id=c.version_id "
        "JOIN vka_vector.sources AS s ON s.owner_id=v.owner_id AND s.scope_id=v.scope_id "
        "AND s.source_id=v.source_id "
        "WHERE s.owner_id=%s AND s.scope_id=%s AND NOT s.deleted "
        "AND s.current_version_id=v.version_id "
        'ORDER BY s.source_id COLLATE "C",c.start_offset,e.chunk_id'
    ).format(sql.Identifier(table))


def _actual_query():
    return sql.SQL(
        "SELECT f.source_id,f.version_sha256,f.chunk_id,f.start_offset,f.end_offset,"
        "f.subject,f.predicate,f.object,f.quote "
        "FROM vka_vector.relation_facts AS f "
        "JOIN vka_vector.chunks AS c ON c.chunk_id=f.chunk_id "
        "WHERE f.generation_id=%s "
        'ORDER BY f.source_id COLLATE "C",c.start_offset,f.chunk_id,'
        "f.start_offset,f.end_offset"
    )


def verify_migration_relation_facts(conn: Any) -> dict[str, Any]:
    """Recompute every eligible generation and compare all persisted facts.

    The caller supplies a fresh canonical read-only PostgreSQL 17 snapshot. The
    report contains only counts and keyed digests; fact text and identities stay
    out of the receipt.
    """
    require_migration_snapshot_transaction(conn)
    require_migration_database_admission_closed(conn)
    privacy_key = secrets.token_bytes(32)
    expected_hash = hmac.new(privacy_key, b"vka-migration-relation-expected-v1\0", hashlib.sha256)
    actual_hash = hmac.new(privacy_key, b"vka-migration-relation-actual-v1\0", hashlib.sha256)
    generation_count = eligible_count = expected_count = actual_count = 0
    mismatched_generations = 0
    query = """
        SELECT g.generation_id,g.owner_id,g.scope_id,g.physical_table,g.relations_ready,
               (s.owner_id IS NOT NULL AND g.state IN ('ready','active','retired')
                AND g.built_data_revision=s.data_revision) AS eligible
        FROM vka_vector.generations AS g
        LEFT JOIN vka_vector.scopes AS s
          ON s.owner_id=g.owner_id AND s.scope_id=g.scope_id
        ORDER BY g.owner_id COLLATE "C",g.scope_id COLLATE "C",g.generation_id
        LIMIT 10001
    """
    try:
        with conn.cursor(name="migration_relation_generations", row_factory=dict_row) as cursor:
            cursor.itersize = 100
            cursor.execute(query)
            for generation in cursor:
                generation_count += 1
                if generation_count > _MAX_GENERATIONS:
                    raise RuntimeError("migration_relation_generation_limit")
                generation_id = generation["generation_id"]
                owner_id, scope_id = generation["owner_id"], generation["scope_id"]
                eligible = generation["eligible"]
                ready = generation["relations_ready"]
                if type(eligible) is not bool or type(ready) is not bool:
                    raise RuntimeError("migration_relation_facts_invalid")
                generation_bad = False
                if not eligible:
                    with conn.cursor() as probe:
                        probe.execute(
                            "SELECT 1 FROM vka_vector.relation_facts "
                            "WHERE generation_id=%s LIMIT 1",
                            (generation_id,),
                        )
                        if probe.fetchone() is not None or ready:
                            generation_bad = True
                else:
                    eligible_count += 1
                    if not ready:
                        generation_bad = True
                    table = _physical_table(generation_id, generation["physical_table"])
                    expected_cursor_name = "migration_relation_source_" + uuid4().hex
                    actual_cursor_name = "migration_relation_actual_" + uuid4().hex
                    with conn.cursor(
                        name=expected_cursor_name, row_factory=dict_row
                    ) as source_cursor:
                        with conn.cursor(name=actual_cursor_name) as actual_cursor:
                            source_cursor.itersize = actual_cursor.itersize = 500
                            source_cursor.execute(_source_query(table), (owner_id, scope_id))
                            actual_cursor.execute(_actual_query(), (generation_id,))
                            try:
                                expected = iter_ordered_declarations(source_cursor)
                                expected_fact = next(expected, None)
                                actual_fact = actual_cursor.fetchone()
                                while expected_fact is not None or actual_fact is not None:
                                    if expected_fact is not None:
                                        expected_count += 1
                                        if expected_count > _MAX_FACTS:
                                            raise RuntimeError("migration_relation_fact_limit")
                                        expected_values = (
                                            expected_fact["source_id"],
                                            expected_fact["version_sha256"],
                                            expected_fact["chunk_id"],
                                            expected_fact["start"],
                                            expected_fact["end"],
                                            expected_fact["subject"],
                                            expected_fact["predicate"],
                                            expected_fact["object"],
                                            expected_fact["quote"],
                                        )
                                        raw = _encoded(
                                            [
                                                str(generation_id),
                                                owner_id,
                                                scope_id,
                                                *expected_values,
                                            ]
                                        )
                                        expected_hash.update(len(raw).to_bytes(8, "big"))
                                        expected_hash.update(raw)
                                    if actual_fact is not None:
                                        actual_count += 1
                                        if actual_count > _MAX_FACTS:
                                            raise RuntimeError("migration_relation_fact_limit")
                                        if len(actual_fact) != 9:
                                            raise RuntimeError("migration_relation_facts_invalid")
                                        raw = _encoded(
                                            [str(generation_id), owner_id, scope_id, *actual_fact]
                                        )
                                        actual_hash.update(len(raw).to_bytes(8, "big"))
                                        actual_hash.update(raw)
                                    if expected_fact is None or actual_fact is None:
                                        generation_bad = True
                                    elif expected_values != tuple(actual_fact):
                                        generation_bad = True
                                    expected_fact = next(expected, None)
                                    actual_fact = actual_cursor.fetchone()
                            except ValueError:
                                raise RuntimeError("migration_relation_facts_invalid") from None
                if generation_bad:
                    mismatched_generations += 1
    except RuntimeError:
        raise
    except Exception:
        raise RuntimeError("migration_relation_facts_read_failed") from None

    require_migration_database_admission_closed(conn)
    return {
        "format": 1,
        "status": "match" if mismatched_generations == 0 else "mismatch",
        "generation_count": generation_count,
        "eligible_generation_count": eligible_count,
        "expected_fact_count": expected_count,
        "actual_fact_count": actual_count,
        "mismatched_generation_count": mismatched_generations,
        "expected_hmac_sha256": expected_hash.hexdigest(),
        "actual_hmac_sha256": actual_hash.hexdigest(),
        "database_admission_closed": True,
    }
