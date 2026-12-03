"""Reproduce the pinned SQL 006 catalog delta on isolated PostgreSQL 17."""

import hashlib
from importlib.resources import files

import psycopg
from vka_core import migration_catalog
from vka_core.migration_catalog import migration_catalog_objects
from vka_core.migration_catalog_delta import (
    SQL_006_SHA256,
    build_catalog_delta_fixture,
    compare_catalog_delta,
    load_catalog_delta_fixture,
    read_applied_sql006_checksum,
)
from vka_core.schema_upgrade import load_source_profile, source_profile_sha256


def _apply_source_profile(dsn):
    profile = load_source_profile()
    package = files("vka_core")
    directories = {
        "vka_queue": "sql",
        "vka_vector": "vector_sql",
        "vka_chat": "chat_sql",
        "vka_billing": "billing_sql",
    }
    with psycopg.connect(dsn) as conn:
        conn.execute("CREATE EXTENSION vector WITH SCHEMA public VERSION '0.8.6'")
        for schema in ("vka_vector", "vka_queue", "vka_chat", "vka_billing"):
            conn.execute(f"CREATE SCHEMA {schema}")
            conn.execute(
                f"CREATE TABLE {schema}.migrations "
                "(version text PRIMARY KEY, checksum text NOT NULL)"
            )
            directory = package.joinpath(directories[schema])
            available = {
                resource.name: resource
                for resource in directory.iterdir()
                if resource.name.endswith(".sql")
            }
            pinned = profile["migrations"][schema]
            assert set(pinned).issubset(available)
            for name in sorted(pinned):
                raw = available[name].read_bytes()
                digest = hashlib.sha256(raw).hexdigest()
                assert digest == pinned[name]
                conn.execute(raw.decode("utf-8"))
                conn.execute(f"INSERT INTO {schema}.migrations VALUES (%s,%s)", (name, digest))


def _catalog_snapshot(dsn):
    options = (
        "-c search_path=pg_catalog -c timezone=UTC -c datestyle=ISO,YMD "
        "-c intervalstyle=postgres -c row_security=off -c bytea_output=hex "
        "-c extra_float_digits=3 -c quote_all_identifiers=off -c lc_monetary=C "
        "-c standard_conforming_strings=on -c client_encoding=UTF8 "
        "-c statement_timeout=300000 -c lock_timeout=3000"
    )
    with psycopg.connect(dsn, options=options) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        return migration_catalog_objects(conn)


def test_sql006_matches_pinned_postgresql17_catalog_delta(pg_dsn):
    _apply_source_profile(pg_dsn)
    before = _catalog_snapshot(pg_dsn)
    migration = (
        files("vka_core").joinpath("vector_sql", "006_persistent_relations.sql").read_bytes()
    )
    digest = hashlib.sha256(migration).hexdigest()
    assert digest == SQL_006_SHA256
    with psycopg.connect(pg_dsn) as conn:
        conn.execute(migration.decode("utf-8"))
        conn.execute(
            "INSERT INTO vka_vector.migrations VALUES (%s,%s)",
            ("006_persistent_relations.sql", digest),
        )
    after = _catalog_snapshot(pg_dsn)
    with psycopg.connect(
        pg_dsn,
        options=(
            "-c search_path=pg_catalog -c timezone=UTC -c datestyle=ISO,YMD "
            "-c intervalstyle=postgres -c row_security=off -c bytea_output=hex "
            "-c extra_float_digits=3 -c quote_all_identifiers=off -c lc_monetary=C "
            "-c standard_conforming_strings=on -c client_encoding=UTF8 "
            "-c statement_timeout=300000 -c lock_timeout=3000"
        ),
    ) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        applied_digest = read_applied_sql006_checksum(conn)
        report = compare_catalog_delta(before, after, target_conn=conn)
    assert applied_digest == digest

    fixture, _ = load_catalog_delta_fixture()
    reproduced = build_catalog_delta_fixture(
        before,
        after,
        source_profile_sha256_value=source_profile_sha256(),
        migration_sha256=digest,
    )
    assert reproduced == fixture
    assert report["status"] == "match"
    assert report["migration_sha256"] == digest


def test_attribute_options_projection_filters_exact_key_and_preserves_null(pg_dsn):
    query = (
        f"SELECT {migration_catalog._ATTRIBUTE_OPTIONS_EXPRESSION} "
        "FROM (VALUES (%s::pg_catalog.text[])) AS a(attoptions)"
    )
    cases = (
        (None, None),
        ([], None),
        (["pg_attver=internal"], None),
        (
            [
                "pg_attver=internal",
                "pgXattver=custom",
                "pg_attver_custom=custom",
                "n_distinct=-1",
            ],
            ["pgXattver=custom", "pg_attver_custom=custom", "n_distinct=-1"],
        ),
    )
    with psycopg.connect(pg_dsn) as conn:
        for options, expected in cases:
            actual = conn.execute(query, (options,)).fetchone()[0]
            assert actual == expected
