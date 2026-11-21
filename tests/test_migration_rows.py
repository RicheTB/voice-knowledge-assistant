"""Synthetic tests for the bounded primary-key migration row comparator."""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest
from psycopg.pq import TransactionStatus
from vka_core import migration_catalog, migration_rows

_SETTINGS = (
    170017,
    "repeatable read",
    "on",
    "pg_catalog",
    "UTC",
    "ISO, YMD",
    "postgres",
    "off",
    "hex",
    "3",
    "off",
    "C",
    "on",
    "UTF8",
    "UTF8",
)
_SCHEMAS = migration_rows._PROJECT_SCHEMAS


class FakeTable:
    def __init__(
        self,
        columns=("id",),
        types=("integer",),
        collatable=(False,),
        rows=(),
        out_of_scope_child=False,
    ):
        self.columns = tuple(columns)
        self.types = tuple(types)
        self.collatable = tuple(collatable)
        self.rows = list(rows)
        self.out_of_scope_child = out_of_scope_child


class FakeCursor:
    def __init__(self, connection, name=None):
        self.connection = connection
        self.name = name
        self.itersize = 2000
        self.arraysize = 1
        self.rows = []
        self.position = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def execute(self, statement, params=None):
        rendered = statement if isinstance(statement, str) else statement.as_string()
        self.connection.statements.append(rendered)
        self.position = 0

        if rendered.startswith("BEGIN TRANSACTION"):
            self.connection.info.transaction_status = TransactionStatus.INTRANS
            self.rows = []
        elif "current_setting('transaction_isolation'" in rendered:
            self.rows = [self.connection.settings]
        elif "SELECT d.datallowconn FROM pg_catalog.pg_database" in rendered:
            self.rows = [(False,)]
        elif "migration_rows:other_clients" in rendered:
            self.rows = [(self.connection.other_clients,)]
        elif "migration_rows:schemas" in rendered:
            self.rows = [(schema,) for schema in self.connection.schemas]
        elif "migration_rows:tables" in rendered:
            self.rows = [
                (
                    schema,
                    name,
                    list(table.columns),
                    list(table.types),
                    list(table.collatable),
                    table.out_of_scope_child,
                )
                for (schema, name), table in sorted(self.connection.tables.items())
            ]
        elif "migration_rows:other_clients" in rendered:
            self.rows = [(self.connection.other_clients,)]
        elif "migration_rows:stream" in rendered:
            assert self.name is not None
            assert self.itersize == 1
            assert self.arraysize == 1
            match = re.search(r'FROM ONLY "([^"]+)"\."([^"]+)" AS t', rendered)
            assert match is not None, rendered
            identity = match.groups()
            table = self.connection.tables[identity]
            self.connection.stream_queries.append(rendered)
            self.rows = [self._encode_row(table, key, row_text) for key, row_text in table.rows]
        else:
            raise AssertionError(f"unexpected query: {rendered}")

    @staticmethod
    def _encode_row(table, key, row_text):
        key_text = "(" + ",".join(str(value) for value in key) + ")"
        return (
            key_text,
            len(key_text.encode("utf-8")),
            row_text,
            len(row_text.encode("utf-8")),
            *key,
        )

    def fetchall(self):
        rows = self.rows[self.position :]
        self.position = len(self.rows)
        return rows

    def fetchone(self):
        if self.position >= len(self.rows):
            return None
        row = self.rows[self.position]
        self.position += 1
        return row

    def fetchmany(self, size=1):
        assert size == 1
        self.connection.fetch_sizes.append(size)
        if self.position >= len(self.rows):
            return []
        row = self.rows[self.position]
        self.position += 1
        return [row]


class FakeConnection:
    def __init__(
        self,
        *,
        tables=None,
        schemas=None,
        settings=_SETTINGS,
        other_clients=0,
        in_transaction=False,
    ):
        self.settings = settings
        self.autocommit = False
        self.info = SimpleNamespace(
            transaction_status=(
                TransactionStatus.INTRANS if in_transaction else TransactionStatus.IDLE
            ),
            dbname="postgres",
            host="/private/tmp/vka-test/socket",
            port=5432,
            user="vka_test",
        )
        self.other_clients = other_clients
        self.schemas = list(_SCHEMAS if schemas is None else schemas)
        self.tables = dict(
            tables
            if tables is not None
            else {("vka_chat", "messages"): FakeTable(rows=[((1,), "row-one"), ((2,), "row-two")])}
        )
        self.statements = []
        self.stream_queries = []
        self.fetch_sizes = []

    def cursor(self, name=None):
        return FakeCursor(self, name)


@pytest.fixture(autouse=True)
def _offline_admission_probe(monkeypatch):
    monkeypatch.setattr(
        migration_catalog, "_probe_database_admission", lambda _conn, _database: False
    )


def _table(
    rows,
    *,
    columns=("id",),
    types=("integer",),
    collatable=(False,),
    out_of_scope_child=False,
):
    return FakeTable(
        columns=columns,
        types=types,
        collatable=collatable,
        rows=rows,
        out_of_scope_child=out_of_scope_child,
    )


def test_equal_tables_stream_in_bounded_batches_and_return_no_row_values():
    source = FakeConnection()
    target = FakeConnection()

    result = migration_rows.compare_migration_rows(source, target)

    assert result["status"] == "match"
    assert result["difference_count"] == 0
    assert len(result["tables"]) == 1
    summary = result["tables"][0]
    assert (summary["schema"], summary["table"]) == ("vka_chat", "messages")
    assert (summary["source_rows"], summary["target_rows"]) == (2, 2)
    assert summary["difference_count"] == 0
    assert summary["source_hmac_sha256"] == summary["target_hmac_sha256"]
    assert len(summary["source_hmac_sha256"]) == 64
    assert source.fetch_sizes == target.fetch_sizes == [1, 1, 1]
    assert "row-one" not in repr(result) and "row-two" not in repr(result)
    assert "(1)" not in repr(result) and "(2)" not in repr(result)


def test_row_mismatch_reports_only_hashes_and_counts():
    source = FakeConnection(tables={("vka_chat", "messages"): _table([((7,), "secret-source")])})
    target = FakeConnection(tables={("vka_chat", "messages"): _table([((7,), "secret-target")])})

    result = migration_rows.compare_migration_rows(source, target)

    assert result["status"] == "mismatch"
    assert result["difference_count"] == 1
    detail = result["differences"][0]
    assert set(detail) == {
        "kind",
        "schema",
        "table",
        "key_hmac_sha256",
        "source_row_hmac_sha256",
        "target_row_hmac_sha256",
    }
    assert detail["kind"] == "row_mismatch"
    assert (detail["schema"], detail["table"]) == ("vka_chat", "messages")
    assert len(detail["key_hmac_sha256"]) == 64
    assert len(detail["source_row_hmac_sha256"]) == len(detail["target_row_hmac_sha256"]) == 64
    assert detail["source_row_hmac_sha256"] != detail["target_row_hmac_sha256"]
    rendered = repr(result)
    for secret in ("secret-source", "secret-target", "(7)"):
        assert secret not in rendered


def test_missing_and_extra_rows_are_reported_by_key_hash():
    source = FakeConnection(
        tables={("vka_chat", "messages"): _table([((1,), "one"), ((2,), "two")])}
    )
    target = FakeConnection(
        tables={("vka_chat", "messages"): _table([((2,), "two"), ((3,), "three")])}
    )

    result = migration_rows.compare_migration_rows(source, target)

    assert result["status"] == "mismatch"
    assert result["difference_count"] == 2
    assert [detail["kind"] for detail in result["differences"]] == [
        "row_missing_on_target",
        "row_extra_on_target",
    ]
    assert all(len(detail["key_hmac_sha256"]) == 64 for detail in result["differences"])
    assert result["tables"][0]["source_rows"] == 2
    assert result["tables"][0]["target_rows"] == 2


def test_schema_and_table_mismatch_is_bounded_and_skips_row_scans():
    source = FakeConnection(
        schemas=[schema for schema in _SCHEMAS if schema != "vka_source"],
        tables={("vka_chat", "messages"): _table([((1,), "ignored")])},
    )
    target = FakeConnection(
        tables={
            ("vka_chat", "messages"): _table([((1,), "ignored")]),
            ("vka_chat", "extra"): _table([((2,), "ignored")]),
        }
    )

    result = migration_rows.compare_migration_rows(source, target)

    assert result["status"] == "mismatch"
    assert result["difference_count"] == 2
    assert {detail["kind"] for detail in result["differences"]} == {
        "schema_missing",
        "table_missing",
    }
    assert result["tables"] == []
    assert source.stream_queries == target.stream_queries == []


def test_schemas_absent_from_both_roots_are_not_reported_as_mismatches():
    schemas = ["vka_billing", "vka_chat", "vka_queue", "vka_vector"]
    source = FakeConnection(schemas=schemas)
    target = FakeConnection(schemas=schemas)

    result = migration_rows.compare_migration_rows(source, target)

    assert result["status"] == "match"
    assert result["difference_count"] == 0


def test_out_of_scope_partition_child_fails_closed_before_streaming():
    source = FakeConnection(
        tables={("vka_chat", "messages"): _table([((1,), "row")], out_of_scope_child=True)}
    )
    target = FakeConnection()

    with pytest.raises(RuntimeError, match="migration_rows_relation_descendant_out_of_scope"):
        migration_rows.compare_migration_rows(source, target)

    assert source.stream_queries == target.stream_queries == []


def test_composite_primary_key_order_is_preserved_and_text_uses_c_collation():
    rows = [(("alpha", 2), "a2"), (("beta", 1), "b1")]
    table = lambda: _table(  # noqa: E731
        rows,
        columns=("owner_id", "sequence"),
        types=("text", "integer"),
        collatable=(True, False),
    )
    source = FakeConnection(tables={("vka_source", "items"): table()})
    target = FakeConnection(tables={("vka_source", "items"): table()})

    result = migration_rows.compare_migration_rows(source, target)

    assert result["status"] == "match"
    query = source.stream_queries[0]
    assert 'ORDER BY "t"."owner_id" COLLATE "pg_catalog"."C", "t"."sequence"' in query
    assert 'ROW("t"."owner_id", "t"."sequence")::text' in query
    assert "CASE WHEN ks.key_size <=" in query
    assert "pg_column_size" in query


def test_table_without_primary_key_fails_closed():
    source = FakeConnection(
        tables={("vka_chat", "messages"): _table([], columns=(), types=(), collatable=())}
    )
    target = FakeConnection(
        tables={("vka_chat", "messages"): _table([], columns=(), types=(), collatable=())}
    )

    with pytest.raises(RuntimeError, match="migration_rows_table_without_primary_key"):
        migration_rows.compare_migration_rows(source, target)

    assert source.stream_queries == target.stream_queries == []


def test_unsupported_primary_key_type_fails_closed_before_streaming():
    table = _table([], types=("numeric",))
    source = FakeConnection(tables={("vka_chat", "messages"): table})
    target = FakeConnection(tables={("vka_chat", "messages"): table})

    with pytest.raises(RuntimeError, match="migration_rows_catalog_invalid"):
        migration_rows.compare_migration_rows(source, target)

    assert source.stream_queries == target.stream_queries == []


def test_both_read_only_transactions_are_validated_before_project_reads():
    invalid = (*_SETTINGS[:1], "read committed", *_SETTINGS[2:])
    source = FakeConnection()
    target = FakeConnection(settings=invalid)

    with pytest.raises(RuntimeError, match="migration_catalog_requires_read_only_repeatable_read"):
        migration_rows.compare_migration_rows(source, target)

    assert len(source.statements) == 3
    assert len(target.statements) == 2
    for statement in source.statements + target.statements:
        assert "migration_rows:schemas" not in statement
        assert "migration_rows:tables" not in statement
        assert "migration_rows:stream" not in statement


def test_preexisting_repeatable_read_transaction_is_rejected_as_stale():
    source = FakeConnection(in_transaction=True)
    target = FakeConnection()

    with pytest.raises(RuntimeError, match="migration_rows_requires_fresh_transaction"):
        migration_rows.compare_migration_rows(source, target)

    assert source.statements == target.statements == []


def test_other_database_client_prevents_project_reads():
    source = FakeConnection(other_clients=1)
    target = FakeConnection()

    with pytest.raises(RuntimeError, match="migration_rows_database_clients_present"):
        migration_rows.compare_migration_rows(source, target)

    assert all("migration_rows:schemas" not in statement for statement in source.statements)
    assert all("migration_rows:schemas" not in statement for statement in target.statements)


def test_admission_gate_rechecks_outside_repeatable_read_snapshot(monkeypatch):
    conn = FakeConnection()
    migration_catalog.require_migration_database_admission_closed(conn)
    monkeypatch.setattr(
        migration_catalog, "_probe_database_admission", lambda _conn, _database: True
    )

    with pytest.raises(RuntimeError, match="migration_catalog_database_admission_open"):
        migration_catalog.require_migration_database_admission_closed(conn)


def test_difference_detail_retention_is_capped_but_count_remains_exact():
    source = FakeConnection(
        tables={("vka_chat", "messages"): _table([((key,), f"source-{key}") for key in range(5)])}
    )
    target = FakeConnection(
        tables={("vka_chat", "messages"): _table([((key,), f"target-{key}") for key in range(5)])}
    )

    result = migration_rows.compare_migration_rows(source, target, max_differences=2)

    assert result["difference_count"] == 5
    assert len(result["differences"]) == 2
    assert result["truncated"] is True
    assert result["tables"][0]["difference_count"] == 5
    assert all(
        "source-" not in repr(detail) and "target-" not in repr(detail)
        for detail in result["differences"]
    )


def test_report_hmacs_are_not_correlatable_across_comparison_runs():
    source_a, target_a = FakeConnection(), FakeConnection()
    source_b, target_b = FakeConnection(), FakeConnection()

    first = migration_rows.compare_migration_rows(source_a, target_a)
    second = migration_rows.compare_migration_rows(source_b, target_b)

    first_table = first["tables"][0]
    second_table = second["tables"][0]
    assert first_table["source_hmac_sha256"] == first_table["target_hmac_sha256"]
    assert second_table["source_hmac_sha256"] == second_table["target_hmac_sha256"]
    assert first_table["source_hmac_sha256"] != second_table["source_hmac_sha256"]
