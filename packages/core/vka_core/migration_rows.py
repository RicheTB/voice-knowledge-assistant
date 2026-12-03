"""Bounded exact row comparison for held PostgreSQL schema migrations.

Both connections must belong to the same stopped-writer migration window and
use the read-only PostgreSQL 17 snapshot contract. Table contents are streamed
in primary-key order; only hashes, counts, and capped difference summaries are
returned. Row and key values are never included in the result.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from psycopg import sql
from psycopg.pq import TransactionStatus

from vka_core.migration_catalog import (
    require_migration_database_admission_closed,
    require_migration_snapshot_transaction,
)

_PROJECT_SCHEMAS = (
    "vka_billing",
    "vka_chat",
    "vka_privacy",
    "vka_queue",
    "vka_research",
    "vka_source",
    "vka_vector",
)
_MAX_TABLES = 10_000
_MAX_PRIMARY_KEY_COLUMNS = 32
_MAX_ROW_BYTES = 64 * 1024**2
_MAX_DIFFERENCES = 1_000
_ORDERABLE_KEY_TYPES = {
    "bigint",
    "boolean",
    "integer",
    "smallint",
    "text",
    "uuid",
}

_SCHEMAS_QUERY = """
    /* migration_rows:schemas */
    SELECT n.nspname
    FROM pg_catalog.pg_namespace AS n
    WHERE n.nspname = ANY(%s)
    ORDER BY n.nspname COLLATE pg_catalog."C"
"""

_TABLES_QUERY = """
    /* migration_rows:tables */
    SELECT n.nspname,c.relname,
           COALESCE(pk.attnames, ARRAY[]::pg_catalog.name[]),
           COALESCE(pk.type_names, ARRAY[]::pg_catalog.text[]),
           COALESCE(pk.collatable, ARRAY[]::pg_catalog.bool[]),
           EXISTS (
               SELECT 1
               FROM pg_catalog.pg_inherits AS inh
               JOIN pg_catalog.pg_class AS child ON child.oid=inh.inhrelid
               JOIN pg_catalog.pg_namespace AS child_ns
                 ON child_ns.oid=child.relnamespace
               WHERE inh.inhparent=c.oid AND child_ns.nspname <> ALL(%s)
           )
    FROM pg_catalog.pg_class AS c
    JOIN pg_catalog.pg_namespace AS n ON n.oid=c.relnamespace
    LEFT JOIN pg_catalog.pg_index AS i
      ON i.indrelid=c.oid AND i.indisprimary
    LEFT JOIN LATERAL (
        SELECT pg_catalog.array_agg(a.attname ORDER BY k.ordinality) AS attnames,
               pg_catalog.array_agg(
                   pg_catalog.format_type(a.atttypid,a.atttypmod)
                   ORDER BY k.ordinality
               ) AS type_names,
               pg_catalog.array_agg(t.typcollation<>0 ORDER BY k.ordinality) AS collatable
        FROM pg_catalog.unnest(i.indkey) WITH ORDINALITY AS k(attnum,ordinality)
        JOIN pg_catalog.pg_attribute AS a
          ON a.attrelid=c.oid AND a.attnum=k.attnum AND NOT a.attisdropped
        JOIN pg_catalog.pg_type AS t ON t.oid=a.atttypid
        WHERE k.ordinality<=i.indnkeyatts
    ) AS pk ON TRUE
    WHERE n.nspname = ANY(%s) AND c.relkind IN ('r','p')
    ORDER BY n.nspname COLLATE pg_catalog."C",
             c.relname COLLATE pg_catalog."C"
    LIMIT 10001
"""

_OTHER_CLIENTS_QUERY = """
    /* migration_rows:other_clients */
    SELECT pg_catalog.count(*)
    FROM pg_catalog.pg_stat_activity
    WHERE pid<>pg_catalog.pg_backend_pid() AND backend_type='client backend'
      AND datid=(SELECT oid FROM pg_catalog.pg_database
                 WHERE datname=pg_catalog.current_database())
"""


@dataclass(frozen=True)
class _Table:
    schema: str
    name: str
    key_columns: tuple[str, ...]
    key_types: tuple[str, ...]
    key_collatable: tuple[bool, ...]
    row_columns: tuple[str, ...] | None = None

    @property
    def identity(self) -> tuple[str, str]:
        return (self.schema, self.name)


@dataclass(frozen=True)
class _Row:
    key_text: str
    row_text: str
    key_values: tuple[Any, ...]
    key_bytes: bytes
    row_bytes: bytes


def _valid_identifier(value: Any) -> bool:
    if type(value) is not str or not value or "\x00" in value:
        return False
    try:
        return len(value.encode("utf-8")) <= 63
    except UnicodeEncodeError:
        return False


def _discover(conn: Any) -> tuple[list[str], dict[tuple[str, str], _Table]]:
    try:
        with conn.cursor() as cursor:
            cursor.execute(_SCHEMAS_QUERY, (list(_PROJECT_SCHEMAS),))
            schema_rows = cursor.fetchall()
            cursor.execute(
                _TABLES_QUERY,
                (list(_PROJECT_SCHEMAS), list(_PROJECT_SCHEMAS)),
            )
            table_rows = cursor.fetchall()
    except Exception:
        raise RuntimeError("migration_rows_catalog_read_failed") from None

    if (
        type(schema_rows) not in {list, tuple}
        or len(schema_rows) > len(_PROJECT_SCHEMAS)
        or type(table_rows) not in {list, tuple}
        or len(table_rows) > _MAX_TABLES
    ):
        raise RuntimeError("migration_rows_catalog_invalid")

    schemas: list[str] = []
    for row in schema_rows:
        if type(row) not in {list, tuple} or len(row) != 1 or not _valid_identifier(row[0]):
            raise RuntimeError("migration_rows_catalog_invalid")
        schemas.append(row[0])
    if schemas != sorted(set(schemas), key=lambda item: item.encode("utf-8")):
        raise RuntimeError("migration_rows_catalog_invalid")
    if any(schema not in _PROJECT_SCHEMAS for schema in schemas):
        raise RuntimeError("migration_rows_catalog_invalid")

    tables: dict[tuple[str, str], _Table] = {}
    for row in table_rows:
        if type(row) not in {list, tuple} or len(row) != 6:
            raise RuntimeError("migration_rows_catalog_invalid")
        schema, name, columns, types, collatable, has_out_of_scope_child = row
        if type(has_out_of_scope_child) is not bool:
            raise RuntimeError("migration_rows_catalog_invalid")
        if has_out_of_scope_child:
            raise RuntimeError("migration_rows_relation_descendant_out_of_scope")
        if (
            not _valid_identifier(schema)
            or schema not in _PROJECT_SCHEMAS
            or not _valid_identifier(name)
            or type(columns) not in {list, tuple}
            or type(types) not in {list, tuple}
            or type(collatable) not in {list, tuple}
            or len(columns) != len(types)
            or len(columns) != len(collatable)
            or len(columns) > _MAX_PRIMARY_KEY_COLUMNS
            or any(not _valid_identifier(column) for column in columns)
            or any(
                type(type_name) is not str or type_name not in _ORDERABLE_KEY_TYPES
                for type_name in types
            )
            or any(type(flag) is not bool for flag in collatable)
        ):
            raise RuntimeError("migration_rows_catalog_invalid")
        if not columns:
            raise RuntimeError("migration_rows_table_without_primary_key")
        identity = (schema, name)
        if identity in tables:
            raise RuntimeError("migration_rows_catalog_invalid")
        tables[identity] = _Table(
            schema=schema,
            name=name,
            key_columns=tuple(columns),
            key_types=tuple(types),
            key_collatable=tuple(collatable),
        )
    return schemas, tables


def _key_definition_hash(table: _Table | None) -> str | None:
    if table is None:
        return None
    digest = hashlib.sha256(b"vka-migration-primary-key-v1\0")
    for column, type_name, collatable in zip(
        table.key_columns, table.key_types, table.key_collatable
    ):
        for value in (column, type_name, "1" if collatable else "0"):
            encoded = value.encode("utf-8")
            digest.update(len(encoded).to_bytes(8, "big"))
            digest.update(encoded)
    return digest.hexdigest()


def _structural_differences(
    source_schemas: Sequence[str],
    target_schemas: Sequence[str],
    source_tables: Mapping[tuple[str, str], _Table],
    target_tables: Mapping[tuple[str, str], _Table],
    max_differences: int,
) -> tuple[list[dict[str, Any]], int]:
    details: list[dict[str, Any]] = []
    count = 0

    def add(detail: dict[str, Any]) -> None:
        nonlocal count
        count += 1
        if len(details) < max_differences:
            details.append(detail)

    source_schema_set, target_schema_set = set(source_schemas), set(target_schemas)
    for schema in sorted(
        source_schema_set ^ target_schema_set, key=lambda item: item.encode("utf-8")
    ):
        add(
            {
                "kind": "schema_missing",
                "side": "source" if schema not in source_schema_set else "target",
                "schema": schema,
            }
        )

    for identity in sorted(
        source_tables.keys() | target_tables.keys(),
        key=lambda item: (item[0].encode("utf-8"), item[1].encode("utf-8")),
    ):
        source_table = source_tables.get(identity)
        target_table = target_tables.get(identity)
        if source_table is None or target_table is None:
            add(
                {
                    "kind": "table_missing",
                    "side": "source" if source_table is None else "target",
                    "schema": identity[0],
                    "table": identity[1],
                }
            )
        elif (
            source_table.key_columns != target_table.key_columns
            or source_table.key_types != target_table.key_types
            or source_table.key_collatable != target_table.key_collatable
        ):
            add(
                {
                    "kind": "primary_key_definition_mismatch",
                    "schema": identity[0],
                    "table": identity[1],
                    "source_key_sha256": _key_definition_hash(source_table),
                    "target_key_sha256": _key_definition_hash(target_table),
                }
            )
    return details, count


def _table_query(table: _Table, *, excluded_key: tuple[Any, ...] | None = None) -> sql.Composed:
    key_expr = sql.SQL("ROW({})::text").format(
        sql.SQL(", ").join(sql.Identifier("t", column) for column in table.key_columns)
    )
    row_expr = (
        sql.SQL("ROW(t.*)::text")
        if table.row_columns is None
        else sql.SQL("ROW({})::text").format(
            sql.SQL(", ").join(sql.Identifier("t", column) for column in table.row_columns)
        )
    )
    key_order = []
    for column, collatable in zip(table.key_columns, table.key_collatable):
        identifier = sql.Identifier("t", column)
        if collatable:
            key_order.append(
                sql.SQL("{} COLLATE {}").format(identifier, sql.Identifier("pg_catalog", "C"))
            )
        else:
            key_order.append(identifier)
    key_fields = sql.SQL(", ").join(
        sql.SQL("CASE WHEN ks.key_size <= {limit} THEN t.{} END").format(
            sql.Identifier(column), limit=sql.Literal(_MAX_ROW_BYTES)
        )
        for column in table.key_columns
    )
    key_stored_size = sql.SQL(" + ").join(
        sql.SQL("pg_catalog.pg_column_size(t.{})::pg_catalog.int8").format(sql.Identifier(column))
        for column in table.key_columns
    )
    where = sql.SQL("")
    if excluded_key is not None:
        if len(excluded_key) != len(table.key_columns):
            raise RuntimeError("migration_rows_primary_key_mismatch")
        excluded_parts = [
            sql.SQL("t.{} IS NOT DISTINCT FROM %s").format(sql.Identifier(column))
            for column in table.key_columns
        ]
        where = sql.SQL("WHERE NOT ({})").format(sql.SQL(" AND ").join(excluded_parts))
    return sql.SQL(
        """
        /* migration_rows:stream */
        SELECT CASE WHEN ks.key_size <= {limit} THEN k.key_text END,
               ks.key_size,
               CASE WHEN r.row_size <= {limit} THEN r.row_text END,
               r.row_size,
               {key_fields}
        FROM ONLY {schema}.{table} AS t
        CROSS JOIN LATERAL (
            SELECT {key_stored_size} AS stored_size
        ) AS k0
        CROSS JOIN LATERAL (
            SELECT CASE WHEN k0.stored_size <= {limit}
                        THEN {key_expr} END AS key_text
        ) AS k
        CROSS JOIN LATERAL (
            SELECT CASE WHEN k0.stored_size <= {limit}
                        THEN pg_catalog.octet_length(k.key_text)
                        ELSE {limit_plus_one} END AS key_size
        ) AS ks
        CROSS JOIN LATERAL (
            SELECT pg_catalog.pg_column_size(t)::pg_catalog.int8 AS stored_size
        ) AS r0
        CROSS JOIN LATERAL (
            SELECT CASE WHEN r0.stored_size <= {limit}
                        THEN {row_expr} END AS row_text
        ) AS r1
        CROSS JOIN LATERAL (
            SELECT CASE WHEN r0.stored_size > {limit}
                        THEN {limit_plus_one}
                        ELSE pg_catalog.octet_length(r1.row_text) END AS row_size,
                   r1.row_text
        ) AS r
        {where}
        ORDER BY {key_order}
        """
    ).format(
        limit=sql.Literal(_MAX_ROW_BYTES),
        limit_plus_one=sql.Literal(_MAX_ROW_BYTES + 1),
        key_fields=key_fields,
        schema=sql.Identifier(table.schema),
        table=sql.Identifier(table.name),
        key_expr=key_expr,
        row_expr=row_expr,
        key_stored_size=key_stored_size,
        key_order=sql.SQL(", ").join(key_order),
        where=where,
    )


def _read_next(cursor: Any, key_count: int) -> _Row | None:
    try:
        fetched = cursor.fetchmany(1)
    except Exception:
        raise RuntimeError("migration_rows_stream_failed") from None
    if type(fetched) not in {list, tuple} or len(fetched) > 1:
        raise RuntimeError("migration_rows_stream_invalid")
    if not fetched:
        return None
    row = fetched[0]
    if type(row) not in {list, tuple} or len(row) != key_count + 4:
        raise RuntimeError("migration_rows_stream_invalid")
    key_text, key_size, row_text, row_size, *key_values = row
    if (
        type(key_size) is not int
        or type(row_size) is not int
        or not 0 <= key_size <= _MAX_ROW_BYTES
        or not 0 <= row_size <= _MAX_ROW_BYTES
        or type(key_text) is not str
        or type(row_text) is not str
    ):
        raise RuntimeError("migration_rows_row_limit")
    try:
        key_bytes = key_text.encode("utf-8")
        row_bytes = row_text.encode("utf-8")
    except UnicodeEncodeError:
        raise RuntimeError("migration_rows_stream_invalid") from None
    if len(key_bytes) != key_size or len(row_bytes) != row_size:
        raise RuntimeError("migration_rows_stream_invalid")
    if any(value is None for value in key_values):
        raise RuntimeError("migration_rows_stream_invalid")
    return _Row(key_text, row_text, tuple(key_values), key_bytes, row_bytes)


def _compare_keys(left: _Row, right: _Row) -> int:
    if len(left.key_values) != len(right.key_values):
        raise RuntimeError("migration_rows_primary_key_mismatch")
    for before, after in zip(left.key_values, right.key_values):
        if type(before) is not type(after):
            raise RuntimeError("migration_rows_primary_key_mismatch")
    try:
        if left.key_values == right.key_values:
            return 0
        if left.key_values < right.key_values:
            return -1
        if right.key_values < left.key_values:
            return 1
    except (TypeError, ValueError, ArithmeticError):
        raise RuntimeError("migration_rows_primary_key_not_orderable") from None
    raise RuntimeError("migration_rows_primary_key_not_orderable")


def _text_hash(data: bytes, domain: bytes, privacy_key: bytes) -> str:
    digest = hmac.new(privacy_key, domain, hashlib.sha256)
    digest.update(len(data).to_bytes(8, "big"))
    digest.update(data)
    return digest.hexdigest()


def _stream_table(
    source_conn: Any,
    target_conn: Any,
    source_table: _Table,
    target_table: _Table,
    differences: list[dict[str, Any]],
    max_differences: int,
    privacy_key: bytes,
    *,
    excluded_target_key: tuple[Any, ...] | None = None,
) -> dict[str, Any]:
    source_hash = hmac.new(privacy_key, b"vka-migration-table-v1\0", hashlib.sha256)
    target_hash = hmac.new(privacy_key, b"vka-migration-table-v1\0", hashlib.sha256)
    source_count = target_count = table_difference_count = 0
    source_name = "migration_rows_source"
    target_name = "migration_rows_target"

    def next_row(cursor: Any, key_count: int, side: str) -> _Row | None:
        nonlocal source_count, target_count
        row = _read_next(cursor, key_count)
        if row is not None:
            digest = source_hash if side == "source" else target_hash
            digest.update(len(row.key_bytes).to_bytes(8, "big"))
            digest.update(row.key_bytes)
            digest.update(len(row.row_bytes).to_bytes(8, "big"))
            digest.update(row.row_bytes)
            if side == "source":
                source_count += 1
            else:
                target_count += 1
        return row

    try:
        with source_conn.cursor(name=source_name) as source_cursor:
            with target_conn.cursor(name=target_name) as target_cursor:
                source_cursor.itersize = target_cursor.itersize = 1
                source_cursor.arraysize = target_cursor.arraysize = 1
                source_cursor.execute(_table_query(source_table))
                target_cursor.execute(
                    _table_query(target_table, excluded_key=excluded_target_key),
                    excluded_target_key,
                )

                source_row = next_row(source_cursor, len(source_table.key_columns), "source")
                target_row = next_row(target_cursor, len(target_table.key_columns), "target")
                while source_row is not None or target_row is not None:
                    if source_row is None:
                        kind, changed_source, changed_target = (
                            "row_extra_on_target",
                            None,
                            target_row,
                        )
                    elif target_row is None:
                        kind, changed_source, changed_target = (
                            "row_missing_on_target",
                            source_row,
                            None,
                        )
                    else:
                        key_order = _compare_keys(source_row, target_row)
                        if key_order == 0:
                            if source_row.row_bytes == target_row.row_bytes:
                                source_row = next_row(
                                    source_cursor, len(source_table.key_columns), "source"
                                )
                                target_row = next_row(
                                    target_cursor, len(target_table.key_columns), "target"
                                )
                                continue
                            kind, changed_source, changed_target = (
                                "row_mismatch",
                                source_row,
                                target_row,
                            )
                        elif key_order < 0:
                            kind, changed_source, changed_target = (
                                "row_missing_on_target",
                                source_row,
                                None,
                            )
                        else:
                            kind, changed_source, changed_target = (
                                "row_extra_on_target",
                                None,
                                target_row,
                            )

                    table_difference_count += 1
                    if len(differences) < max_differences:
                        key_row = changed_source or changed_target
                        differences.append(
                            {
                                "kind": kind,
                                "schema": source_table.schema,
                                "table": source_table.name,
                                "key_hmac_sha256": _text_hash(
                                    key_row.key_bytes,
                                    b"vka-migration-primary-key-v1\0",
                                    privacy_key,
                                ),
                                "source_row_hmac_sha256": (
                                    _text_hash(
                                        changed_source.row_bytes,
                                        b"vka-migration-row-v1\0",
                                        privacy_key,
                                    )
                                    if changed_source is not None
                                    else None
                                ),
                                "target_row_hmac_sha256": (
                                    _text_hash(
                                        changed_target.row_bytes,
                                        b"vka-migration-row-v1\0",
                                        privacy_key,
                                    )
                                    if changed_target is not None
                                    else None
                                ),
                            }
                        )

                    if changed_source is not None:
                        source_row = next_row(
                            source_cursor, len(source_table.key_columns), "source"
                        )
                    if changed_target is not None:
                        target_row = next_row(
                            target_cursor, len(target_table.key_columns), "target"
                        )
    except RuntimeError:
        raise
    except Exception:
        raise RuntimeError("migration_rows_stream_failed") from None

    return {
        "schema": source_table.schema,
        "table": source_table.name,
        "source_rows": source_count,
        "target_rows": target_count,
        "source_hmac_sha256": source_hash.hexdigest(),
        "target_hmac_sha256": target_hash.hexdigest(),
        "difference_count": table_difference_count,
    }


def _begin_fresh_snapshot(conn: Any) -> None:
    if getattr(conn, "autocommit", False):
        raise RuntimeError("migration_catalog_requires_caller_transaction")
    try:
        status = conn.info.transaction_status
    except Exception:
        raise RuntimeError("migration_rows_transaction_state_unavailable") from None
    if status != TransactionStatus.IDLE:
        raise RuntimeError("migration_rows_requires_fresh_transaction")
    try:
        with conn.cursor() as cursor:
            cursor.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        require_migration_snapshot_transaction(conn)
        with conn.cursor() as cursor:
            cursor.execute(_OTHER_CLIENTS_QUERY)
            rows = cursor.fetchall()
    except RuntimeError:
        raise
    except Exception:
        raise RuntimeError("migration_rows_transaction_start_failed") from None
    if (
        type(rows) not in {list, tuple}
        or len(rows) != 1
        or type(rows[0]) not in {list, tuple}
        or len(rows[0]) != 1
        or type(rows[0][0]) is not int
        or rows[0][0] != 0
    ):
        raise RuntimeError("migration_rows_database_clients_present")


def compare_migration_rows(
    source_conn: Any,
    target_conn: Any,
    *,
    max_differences: int = 100,
) -> dict[str, Any]:
    """Compare every project table by primary key with bounded client memory.

    Both idle connections must be opened after the caller has stopped every
    writer. This function starts a fresh read-only REPEATABLE READ transaction
    on each connection, rejects existing client backends, and then reads.
    A schema, table,
    or primary-key definition mismatch is reported as a bounded structural
    difference and prevents row scans. Tables without a primary key fail closed.
    """
    if type(max_differences) is not int or not 1 <= max_differences <= _MAX_DIFFERENCES:
        raise ValueError("migration_rows_invalid_limit")

    _begin_fresh_snapshot(source_conn)
    _begin_fresh_snapshot(target_conn)
    require_migration_database_admission_closed(source_conn)
    require_migration_database_admission_closed(target_conn)
    # The secret is intentionally ephemeral: report hashes can be compared
    # within this run but cannot be used to guess or correlate low-entropy rows.
    privacy_key = secrets.token_bytes(32)
    source_schemas, source_tables = _discover(source_conn)
    target_schemas, target_tables = _discover(target_conn)

    differences, difference_count = _structural_differences(
        source_schemas,
        target_schemas,
        source_tables,
        target_tables,
        max_differences,
    )
    summaries: list[dict[str, Any]] = []
    if difference_count == 0:
        for identity in sorted(
            source_tables,
            key=lambda item: (item[0].encode("utf-8"), item[1].encode("utf-8")),
        ):
            summary = _stream_table(
                source_conn,
                target_conn,
                source_tables[identity],
                target_tables[identity],
                differences,
                max_differences,
                privacy_key,
            )
            summaries.append(summary)
            difference_count += summary["difference_count"]

    return {
        "format": 1,
        "status": "match" if difference_count == 0 else "mismatch",
        "source_schema_count": len(source_schemas),
        "target_schema_count": len(target_schemas),
        "source_table_count": len(source_tables),
        "target_table_count": len(target_tables),
        "tables": summaries,
        "difference_count": difference_count,
        "differences": differences,
        "truncated": difference_count > len(differences),
    }


def _catalog_columns(catalog: Mapping[str, Any]) -> dict[tuple[str, str], tuple[str, ...]]:
    columns: dict[tuple[str, str], list[tuple[int, str]]] = {}
    for row in catalog["sections"]["columns"]:
        if (
            type(row) is not list
            or len(row) < 4
            or type(row[0]) is not str
            or type(row[1]) is not str
            or type(row[2]) is not int
            or row[2] < 1
            or type(row[3]) is not str
            or not _valid_identifier(row[3])
        ):
            raise RuntimeError("migration_rows_catalog_invalid")
        columns.setdefault((row[0], row[1]), []).append((row[2], row[3]))
    result = {}
    for identity, entries in columns.items():
        entries.sort()
        if [ordinal for ordinal, _name in entries] != list(range(1, len(entries) + 1)):
            raise RuntimeError("migration_rows_catalog_invalid")
        names = tuple(name for _ordinal, name in entries)
        if len(set(names)) != len(names):
            raise RuntimeError("migration_rows_catalog_invalid")
        result[identity] = names
    return result


def _sequence_projection(conn: Any) -> list[tuple[str, str, int, bool]]:
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT n.nspname,c.relname FROM pg_catalog.pg_class AS c "
                "JOIN pg_catalog.pg_namespace AS n ON n.oid=c.relnamespace "
                "WHERE n.nspname=ANY(%s) AND c.relkind='S' "
                'ORDER BY n.nspname COLLATE "C",c.relname COLLATE "C" LIMIT 10001',
                (list(_PROJECT_SCHEMAS),),
            )
            names = cursor.fetchall()
        if (
            type(names) not in {list, tuple}
            or len(names) > _MAX_TABLES
            or any(
                type(row) not in {list, tuple}
                or len(row) != 2
                or not _valid_identifier(row[0])
                or not _valid_identifier(row[1])
                for row in names
            )
        ):
            raise RuntimeError("migration_rows_sequence_invalid")
        result = []
        for schema, name in names:
            statement = sql.SQL("SELECT last_value,is_called FROM {}.{}").format(
                sql.Identifier(schema), sql.Identifier(name)
            )
            with conn.cursor() as cursor:
                cursor.execute(statement)
                state = cursor.fetchone()
            if (
                type(state) not in {list, tuple}
                or len(state) != 2
                or type(state[0]) is not int
                or not -(2**63) <= state[0] <= 2**63 - 1
                or type(state[1]) is not bool
            ):
                raise RuntimeError("migration_rows_sequence_invalid")
            result.append((schema, name, state[0], state[1]))
        return result
    except RuntimeError:
        raise
    except Exception:
        raise RuntimeError("migration_rows_sequence_read_failed") from None


def _sequence_summary(source_rows, target_rows, privacy_key):
    source_map = {
        (schema, name): (last_value, is_called)
        for schema, name, last_value, is_called in source_rows
    }
    target_map = {
        (schema, name): (last_value, is_called)
        for schema, name, last_value, is_called in target_rows
    }
    identities = sorted(
        source_map.keys() | target_map.keys(),
        key=lambda item: (item[0].encode("utf-8"), item[1].encode("utf-8")),
    )

    def digest(rows):
        h = hmac.new(privacy_key, b"vka-migration-sequences-v1\0", hashlib.sha256)
        for schema, name in sorted(rows, key=lambda item: (item[0].encode(), item[1].encode())):
            raw = json.dumps(
                [schema, name, *rows[(schema, name)]],
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
            h.update(len(raw).to_bytes(8, "big"))
            h.update(raw)
        return h.hexdigest()

    differences = [
        {"schema": schema, "sequence": name}
        for schema, name in identities
        if source_map.get((schema, name)) != target_map.get((schema, name))
    ]
    return {
        "status": "match" if not differences else "mismatch",
        "source_count": len(source_map),
        "target_count": len(target_map),
        "source_hmac_sha256": digest(source_map),
        "target_hmac_sha256": digest(target_map),
        "difference_count": len(differences),
        "differences": differences[:_MAX_DIFFERENCES],
        "truncated": len(differences) > _MAX_DIFFERENCES,
    }


def compare_migration_rows_after_sql006(
    source_conn: Any,
    target_conn: Any,
    before_catalog: Mapping[str, Any],
    *,
    max_differences: int = 100,
) -> dict[str, Any]:
    """Compare all source-era columns after SQL 006, allowing only its row additions.

    The SQL 006 ledger row and derived relation_facts table are excluded from the
    old-row stream and must be independently checked by their dedicated verifiers.
    """
    if type(max_differences) is not int or not 1 <= max_differences <= _MAX_DIFFERENCES:
        raise ValueError("migration_rows_invalid_limit")

    from vka_core.migration_catalog import migration_catalog_objects
    from vka_core.migration_catalog_delta import (
        _catalog_digest,
        _validate_catalog,
        compare_catalog_delta,
    )

    _begin_fresh_snapshot(source_conn)
    _begin_fresh_snapshot(target_conn)
    require_migration_database_admission_closed(source_conn)
    require_migration_database_admission_closed(target_conn)
    before_value = _validate_catalog(before_catalog)
    source_catalog = _validate_catalog(migration_catalog_objects(source_conn))
    target_catalog = _validate_catalog(migration_catalog_objects(target_conn))
    if _catalog_digest(source_catalog) != _catalog_digest(before_value):
        raise RuntimeError("migration_rows_source_catalog_changed")
    catalog_report = compare_catalog_delta(before_value, target_catalog, target_conn=target_conn)

    source_schemas, source_tables = _discover(source_conn)
    target_schemas, target_tables = _discover(target_conn)
    source_columns = _catalog_columns(source_catalog)
    target_columns = _catalog_columns(target_catalog)
    structural = []
    if source_schemas != target_schemas:
        structural.append({"kind": "schema_set_changed"})
    source_keys, target_keys = set(source_tables), set(target_tables)
    expected_target_only = {("vka_vector", "relation_facts")}
    if source_keys - target_keys:
        structural.extend(
            {"kind": "table_missing_on_target", "schema": schema, "table": name}
            for schema, name in sorted(source_keys - target_keys)
        )
    extra_tables = target_keys - source_keys
    if extra_tables != expected_target_only:
        structural.extend(
            {"kind": "unexpected_target_table", "schema": schema, "table": name}
            for schema, name in sorted(extra_tables ^ expected_target_only)
        )

    compared = []
    for identity in sorted(
        source_keys & target_keys,
        key=lambda item: (item[0].encode("utf-8"), item[1].encode("utf-8")),
    ):
        source_table, target_table = source_tables[identity], target_tables[identity]
        old_columns = source_columns.get(identity)
        new_columns = target_columns.get(identity)
        expected_columns = (
            old_columns + ("relations_ready",)
            if identity == ("vka_vector", "generations")
            else old_columns
        )
        if (
            old_columns is None
            or new_columns != expected_columns
            or source_table.key_columns != target_table.key_columns
            or source_table.key_types != target_table.key_types
            or source_table.key_collatable != target_table.key_collatable
        ):
            structural.append(
                {"kind": "legacy_table_shape_changed", "schema": identity[0], "table": identity[1]}
            )
            continue
        source_table = _Table(
            source_table.schema,
            source_table.name,
            source_table.key_columns,
            source_table.key_types,
            source_table.key_collatable,
            old_columns,
        )
        target_table = _Table(
            target_table.schema,
            target_table.name,
            target_table.key_columns,
            target_table.key_types,
            target_table.key_collatable,
            old_columns,
        )
        compared.append((identity, source_table, target_table))

    differences = list(structural[:max_differences])
    difference_count = len(structural)
    summaries = []
    if not structural:
        privacy_key = secrets.token_bytes(32)
        for identity, source_table, target_table in compared:
            excluded = (
                ("006_persistent_relations.sql",)
                if identity == ("vka_vector", "migrations")
                else None
            )
            summary = _stream_table(
                source_conn,
                target_conn,
                source_table,
                target_table,
                differences,
                max_differences,
                privacy_key,
                excluded_target_key=excluded,
            )
            summaries.append(summary)
            difference_count += summary["difference_count"]
        sequences = _sequence_summary(
            _sequence_projection(source_conn),
            _sequence_projection(target_conn),
            privacy_key,
        )
        difference_count += sequences["difference_count"]
        if catalog_report["status"] != "match":
            difference_count += 1
    else:
        sequences = {"status": "not_compared", "difference_count": 0}

    for conn in (source_conn, target_conn):
        require_migration_database_admission_closed(conn)
        try:
            with conn.cursor() as cursor:
                cursor.execute(_OTHER_CLIENTS_QUERY)
                clients = cursor.fetchall()
        except Exception:
            raise RuntimeError("migration_rows_client_check_failed") from None
        if (
            type(clients) not in {list, tuple}
            or len(clients) != 1
            or type(clients[0]) not in {list, tuple}
            or len(clients[0]) != 1
            or type(clients[0][0]) is not int
            or clients[0][0] != 0
        ):
            raise RuntimeError("migration_rows_database_clients_present")

    billing_tables = [item for item in summaries if item["schema"] == "vka_billing"]
    deletion_tables = [
        item
        for item in summaries
        if item["schema"] == "vka_privacy"
        or (item["schema"], item["table"]) == ("vka_vector", "sources")
    ]
    billing_unchanged = bool(billing_tables) and all(
        item["difference_count"] == 0 for item in billing_tables
    )
    deletion_unchanged = any(
        (item["schema"], item["table"]) == ("vka_vector", "sources") for item in deletion_tables
    ) and all(item["difference_count"] == 0 for item in deletion_tables)
    return {
        "format": 1,
        "status": "match" if difference_count == 0 else "mismatch",
        "catalog": catalog_report,
        "source_schema_count": len(source_schemas),
        "target_schema_count": len(target_schemas),
        "source_table_count": len(source_tables),
        "target_table_count": len(target_tables),
        "tables": summaries,
        "sequences": sequences,
        "billing_unchanged": billing_unchanged,
        "deletion_unchanged": deletion_unchanged,
        "source_database_admission_closed": True,
        "target_database_admission_closed": True,
        "difference_count": difference_count,
        "differences": differences,
        "truncated": difference_count > len(differences),
    }
