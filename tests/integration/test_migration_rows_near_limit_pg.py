"""Opt-in PG17 probe for client memory with rows near the migration limit.

Run with MIGRATION_ROWS_NEAR_LIMIT=1 through scripts/test_pg_queue.py so the
standard private Unix-socket-only cluster and per-test database are used.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

_OPTIONS = (
    "-c search_path=pg_catalog -c timezone=UTC -c datestyle=ISO,YMD "
    "-c intervalstyle=postgres -c row_security=off -c bytea_output=hex "
    "-c extra_float_digits=3 -c quote_all_identifiers=off -c lc_monetary=C "
    "-c standard_conforming_strings=on -c client_encoding=UTF8 "
    "-c statement_timeout=300000 -c lock_timeout=3000"
)

_MEASURE = r"""
import json, platform, resource, sys, time
import psycopg
from psycopg import sql
from vka_core.migration_rows import compare_migration_rows

source_dsn, target_dsn, admin_dsn, source_db, target_db, expected_rows = sys.argv[1:]
source = psycopg.connect(source_dsn)
target = psycopg.connect(target_dsn)
try:
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        for database in (source_db, target_db):
            admin.execute(
                sql.SQL("ALTER DATABASE {} WITH ALLOW_CONNECTIONS false").format(
                    sql.Identifier(database)
                )
            )
    rss_before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    started = time.perf_counter()
    report = compare_migration_rows(source, target)
    elapsed = time.perf_counter() - started
    rss_peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    scale = 1 if platform.system() == "Darwin" else 1024
    print(json.dumps({
        "status": report["status"],
        "rows_expected": int(expected_rows),
        "source_rows": report["tables"][0]["source_rows"],
        "target_rows": report["tables"][0]["target_rows"],
        "source_table_count": report["source_table_count"],
        "elapsed_seconds": round(elapsed, 3),
        "rss_before_mib": round(rss_before * scale / 1024**2, 2),
        "rss_peak_mib": round(rss_peak * scale / 1024**2, 2),
    }, sort_keys=True))
    if report["status"] != "match":
        raise SystemExit(2)
finally:
    target.close()
    source.close()
"""


@pytest.mark.parametrize("row_count", (2, 8))
def test_migration_rows_near_limit(pg_dsn, row_count):
    if os.environ.get("MIGRATION_ROWS_NEAR_LIMIT") != "1":
        pytest.skip("Opt in with MIGRATION_ROWS_NEAR_LIMIT=1")

    source_db = conninfo_to_dict(pg_dsn)["dbname"]
    target_db = "vka_bench_" + uuid.uuid4().hex
    admin_dsn = make_conninfo(pg_dsn, dbname="postgres")
    target_created = False
    try:
        with psycopg.connect(pg_dsn) as source:
            source.execute("CREATE SCHEMA vka_chat")
            source.execute(
                "CREATE TABLE vka_chat.row_probe "
                "(id integer PRIMARY KEY, payload text NOT NULL)"
            )
            source.execute(
                "INSERT INTO vka_chat.row_probe "
                "SELECT i, repeat(md5(i::text), 2064384) "
                "FROM generate_series(1, %s) AS g(i)",
                (row_count,),
            )
            widths = source.execute(
                "SELECT min(octet_length(ROW(t.*)::text)), "
                "max(octet_length(ROW(t.*)::text)) "
                "FROM vka_chat.row_probe AS t"
            ).fetchone()
        expected_width = 63 * 1024**2 + 4
        assert widths == (expected_width, expected_width)

        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            admin.execute(
                sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                    sql.Identifier(target_db), sql.Identifier(source_db)
                )
            )
        target_created = True
        source_compare = make_conninfo(pg_dsn, options=_OPTIONS)
        target_compare = make_conninfo(pg_dsn, dbname=target_db, options=_OPTIONS)
        measured = subprocess.run(
            [
                sys.executable,
                "-c",
                _MEASURE,
                source_compare,
                target_compare,
                admin_dsn,
                source_db,
                target_db,
                str(row_count),
            ],
            capture_output=True,
            text=True,
            timeout=90,
            check=True,
        )
        report = json.loads(measured.stdout.strip().splitlines()[-1])
        report.update(
            row_count=row_count,
            row_width_bytes=expected_width,
            row_limit_bytes=64 * 1024**2,
            payload_bytes_per_database=row_count * expected_width,
        )
        print("MIGRATION_ROWS_NEAR_LIMIT " + json.dumps(report, sort_keys=True), flush=True)
        assert report["source_rows"] == report["target_rows"] == row_count
        assert report["source_table_count"] == 1
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            for database in (source_db, target_db):
                try:
                    admin.execute(
                        sql.SQL("ALTER DATABASE {} WITH ALLOW_CONNECTIONS true").format(
                            sql.Identifier(database)
                        )
                    )
                except psycopg.Error:
                    if database == source_db:
                        raise
            if target_created:
                admin.execute(
                    sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                        sql.Identifier(target_db)
                    )
                )
