"""Verify SQL 006 preserves source-era rows, sequences, billing and deletion state."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from importlib.resources import files
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from vka_core.billing import BillingRepository
from vka_core.migration_catalog import (
    migration_catalog_objects,
    require_migration_database_admission_closed,
)
from vka_core.migration_relation_facts import verify_migration_relation_facts
from vka_core.migration_rows import compare_migration_rows_after_sql006
from vka_core.privacy import PrivacyRepository
from vka_core.vector_store import VectorProfile, VectorRepository


def _unit(axis=0):
    vector = [0.0] * 1024
    vector[axis] = 1.0
    return vector


def _seed_vector(repo):
    text = "迁移前正文【关系：甲｜位于｜乙】及其尾部"
    declaration_start = text.index("【关系：")
    overlap_start = max(0, declaration_start - 2)
    repo.ingest(
        "migration-owner",
        "migration-topic",
        VectorProfile(
            profile_id="migration-profile",
            model_revision="synthetic-r1",
            assets_sha256="a" * 64,
            dimension=1024,
            preprocessing="NFC_LF_v1",
        ),
        [
            {
                "source_id": "migration-source",
                "normalized_text": text,
                "version_sha256": sha256(text.encode()).hexdigest(),
                "chunker_id": "migration-chunker",
                "chunks": [
                    {
                        "key": "chunk-0",
                        "ordinal": 0,
                        "start": 0,
                        "end": len(text),
                        "text": text,
                        "vector": _unit(),
                    },
                    {
                        "key": "chunk-1",
                        "ordinal": 1,
                        "start": overlap_start,
                        "end": len(text),
                        "text": text[overlap_start:],
                        "vector": _unit(1),
                    },
                ],
            }
        ],
        "migration-preservation-key",
    )


def _seed_billing_and_deletion(dsn):
    billing = BillingRepository(dsn)
    current = billing.summary("migration-owner", "migration-topic")
    billing.put_policy(
        "migration-owner",
        "migration-topic",
        {
            "provider": "deepseek",
            "model_id": "synthetic-model",
            "endpoint": "https://api.deepseek.com",
            "price_version": "synthetic-v1",
            "input_price_microusd_per_million": 1_000_000,
            "output_price_microusd_per_million": 2_000_000,
            "monthly_limit_microusd": 10_000,
            "topic_limit_microusd": 10_000,
            "call_limit_microusd": 1_000,
            "input_token_limit": 1000,
            "output_token_limit": 100,
            "allowed_data": ["question", "evidence"],
            "expires_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
        },
        current["owner_version"],
        current["grant"]["version"] if current["grant"] else 0,
    )
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO vka_vector.scopes(owner_id,scope_id,privacy_purged) "
            "VALUES ('migration-owner','purged-topic',true)"
        )
        conn.execute(
            "INSERT INTO vka_privacy.topic_purges(owner_id,topic_id,request_key) VALUES (%s,%s,%s)",
            ("migration-owner", "purged-topic", uuid4()),
        )


def test_sql006_preserves_legacy_rows_sequences_billing_and_deletion(pg_dsn):
    source_db = conninfo_to_dict(pg_dsn)["dbname"]
    target_db = "migration_target_" + uuid4().hex
    admin_dsn = make_conninfo(pg_dsn, dbname="postgres")
    target_dsn = make_conninfo(pg_dsn, dbname=target_db)
    target_created = False
    try:
        repository = VectorRepository(pg_dsn)
        repository.migrate()
        PrivacyRepository(pg_dsn).migrate()
        old_chat_events = files("vka_core").joinpath(
            "chat_sql/002_chat_events.sql"
        ).read_text(encoding="utf-8")
        old_function = old_chat_events[
            old_chat_events.index("CREATE FUNCTION vka_chat.capture_response_event()") :
            old_chat_events.index("\n\nCREATE TRIGGER chat_response_events")
        ]
        with psycopg.connect(pg_dsn) as conn:
            conn.execute(
                old_function.replace(
                    "CREATE FUNCTION vka_chat.capture_response_event()",
                    "CREATE OR REPLACE FUNCTION vka_chat.capture_response_event()",
                )
            )
            conn.execute(
                "DELETE FROM vka_chat.migrations "
                "WHERE version='003_chat_partial_answer_events.sql'"
            )
        _seed_vector(repository)
        _seed_billing_and_deletion(pg_dsn)
        with psycopg.connect(pg_dsn) as conn:
            conn.execute("CREATE SEQUENCE vka_queue.migration_sequence_probe START 37")
            conn.execute("SELECT nextval('vka_queue.migration_sequence_probe')")
            conn.execute("DELETE FROM vka_vector.relation_facts")
            conn.execute("ALTER TABLE vka_vector.generations DROP COLUMN relations_ready")
            conn.execute("DROP TABLE vka_vector.relation_facts")
            conn.execute(
                "DELETE FROM vka_vector.migrations WHERE version='006_persistent_relations.sql'"
            )

        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(
                sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                    sql.Identifier(target_db), sql.Identifier(source_db)
                )
            )
        target_created = True
        before_catalog = None
        snapshot_options = (
            "-c search_path=pg_catalog -c timezone=UTC -c datestyle=ISO,YMD "
            "-c intervalstyle=postgres -c row_security=off -c bytea_output=hex "
            "-c extra_float_digits=3 -c quote_all_identifiers=off -c lc_monetary=C "
            "-c standard_conforming_strings=on -c client_encoding=UTF8 "
            "-c statement_timeout=300000 -c lock_timeout=3000"
        )
        with psycopg.connect(target_dsn, options=snapshot_options) as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            before_catalog = migration_catalog_objects(conn)

        with psycopg.connect(target_dsn) as migration_conn:
            migration_result = VectorRepository.migrate_sql006_on_connection(migration_conn)
        assert migration_result["generation_count"] == 1
        assert migration_result["fact_count"] == 1

        with (
            psycopg.connect(pg_dsn, options=snapshot_options) as source_conn,
            psycopg.connect(target_dsn, options=snapshot_options) as target_conn,
        ):
            with pytest.raises(RuntimeError, match="migration_catalog_database_admission_open"):
                compare_migration_rows_after_sql006(source_conn, target_conn, before_catalog)
            source_conn.rollback()
            target_conn.rollback()
            # Keep verifier sessions open while closing admission. PostgreSQL
            # rejects new sessions, but existing read-only sessions remain valid.
            source_conn.execute("SELECT 1")
            target_conn.execute("SELECT 1")
            source_conn.rollback()
            target_conn.rollback()
            with psycopg.connect(admin_dsn, autocommit=True) as admin:
                for database_name in (source_db, target_db):
                    admin.execute(
                        sql.SQL("ALTER DATABASE {} WITH ALLOW_CONNECTIONS false").format(
                            sql.Identifier(database_name)
                        )
                    )
            target_conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            require_migration_database_admission_closed(target_conn)
            with psycopg.connect(admin_dsn, autocommit=True) as admin:
                admin.execute(
                    sql.SQL("ALTER DATABASE {} WITH ALLOW_CONNECTIONS true").format(
                        sql.Identifier(target_db)
                    )
                )
            with pytest.raises(RuntimeError, match="migration_catalog_database_admission_open"):
                require_migration_database_admission_closed(target_conn)
            with psycopg.connect(admin_dsn, autocommit=True) as admin:
                admin.execute(
                    sql.SQL("ALTER DATABASE {} WITH ALLOW_CONNECTIONS false").format(
                        sql.Identifier(target_db)
                    )
                )
            source_conn.rollback()
            target_conn.rollback()
            report = compare_migration_rows_after_sql006(source_conn, target_conn, before_catalog)
            fact_report = verify_migration_relation_facts(target_conn)
        assert report["status"] == "match"
        assert report["catalog"]["status"] == "match"
        assert report["sequences"]["status"] == "match"
        assert report["sequences"]["source_count"] >= 1
        assert report["sequences"]["target_count"] >= 1
        assert report["billing_unchanged"] is True
        assert report["deletion_unchanged"] is True
        assert report["source_database_admission_closed"] is True
        assert report["target_database_admission_closed"] is True
        assert report["difference_count"] == 0
        assert fact_report["status"] == "match"
        assert fact_report["eligible_generation_count"] == 1
        assert fact_report["expected_fact_count"] == 1
        assert fact_report["actual_fact_count"] == 1
        assert fact_report["database_admission_closed"] is True
    finally:
        if target_created:
            with psycopg.connect(admin_dsn, autocommit=True) as conn:
                conn.execute(
                    sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(target_db))
                )
