"""Bounded data inventory and exact comparison for held schema migrations.

The caller owns both connections, keeps writers stopped, and configures a
read-only PostgreSQL 17 REPEATABLE READ transaction with canonical GUCs before
calling this module. Sequence state is non-MVCC; a before/after check detects
changes during collection, and the stopped-writer boundary covers the interval
around each transaction snapshot. No statement here writes.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from psycopg import sql

from vka_core.migration_catalog import (
    _SECTIONS as _CATALOG_SECTIONS,
)
from vka_core.migration_catalog import (
    _canonical_constraint_rows as _normalize_constraint_rows,
)
from vka_core.migration_catalog import (
    migration_catalog_objects,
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
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_MAX_OBJECTS = 10_000
_MAX_ROW_BYTES = 64 * 1024**2
_MAX_CATALOG_BYTES = 64 * 1024**2
_MAX_CATALOG_DEPTH = 32


def _canonical(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError):
        raise ValueError("migration_snapshot_invalid") from None


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _same_catalog_json(left: Any, right: Any) -> bool:
    """Compare validated JSON values without copying large canonical buffers."""
    if type(left) is not type(right):
        return False
    if type(left) is list:
        return len(left) == len(right) and all(
            _same_catalog_json(before, after) for before, after in zip(left, right)
        )
    return left == right


def _snapshot_constraint_rows(rows: list[Any]) -> list[Any]:
    """Ignore pg_dump's associative CHECK-AND reparse while keeping semantics."""
    try:
        return _normalize_constraint_rows(rows)
    except ValueError:
        raise ValueError("migration_snapshot_invalid") from None


def _valid_identifier(value: Any) -> bool:
    if type(value) is not str or not value or "\x00" in value:
        return False
    try:
        return len(value.encode("utf-8")) <= 63
    except UnicodeEncodeError:
        return False


def _sequence_state(conn: Any, sequences: Sequence[Sequence[Any]]) -> list[dict[str, Any]]:
    rows = []
    with conn.cursor() as cursor:
        for schema, name in sequences:
            if not _valid_identifier(schema) or not _valid_identifier(name):
                raise RuntimeError("migration_snapshot_project_schema_mismatch")
            statement = sql.SQL("SELECT last_value,is_called FROM {}.{}").format(
                sql.Identifier(schema), sql.Identifier(name)
            )
            cursor.execute(statement)
            state = cursor.fetchone()
            if (
                state is None
                or len(state) != 2
                or type(state[0]) is not int
                or not -(2**63) <= state[0] <= 2**63 - 1
                or type(state[1]) is not bool
            ):
                raise RuntimeError("migration_snapshot_sequence_invalid")
            rows.append(
                {"schema": schema, "name": name, "last_value": state[0], "is_called": state[1]}
            )
    return rows


def _inventory_rows(conn: Any) -> dict[str, Any]:
    """Stream project rows into stable hashes and capture sequence state."""
    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT n.nspname
            FROM pg_catalog.pg_namespace AS n
            WHERE n.nspname = ANY(%s)
            ORDER BY n.nspname
            """,
            (list(_PROJECT_SCHEMAS),),
        )
        schemas = [row[0] for row in cursor.fetchall()]
        if schemas != list(_PROJECT_SCHEMAS):
            raise RuntimeError("migration_snapshot_project_schema_mismatch")

        cursor.execute(
            """
            SELECT n.nspname,c.relname
            FROM pg_catalog.pg_class AS c
            JOIN pg_catalog.pg_namespace AS n ON n.oid=c.relnamespace
            WHERE n.nspname = ANY(%s) AND c.relkind IN ('r','p')
            ORDER BY n.nspname,c.relname
            LIMIT 10001
            """,
            (list(_PROJECT_SCHEMAS),),
        )
        tables = cursor.fetchall()
        cursor.execute(
            """
            SELECT n.nspname,c.relname
            FROM pg_catalog.pg_class AS c
            JOIN pg_catalog.pg_namespace AS n ON n.oid=c.relnamespace
            WHERE n.nspname = ANY(%s) AND c.relkind='S'
            ORDER BY n.nspname,c.relname
            LIMIT 10001
            """,
            (list(_PROJECT_SCHEMAS),),
        )
        sequences = cursor.fetchall()

    if len(tables) + len(sequences) > _MAX_OBJECTS:
        raise RuntimeError("migration_snapshot_object_limit")

    sequence_before = _sequence_state(conn, sequences)
    table_rows = []
    for schema, name in tables:
        if not _valid_identifier(schema) or not _valid_identifier(name):
            raise RuntimeError("migration_snapshot_project_schema_mismatch")
        digest, count = hashlib.sha256(), 0
        statement = sql.SQL(
            """
            SELECT CASE WHEN pg_catalog.octet_length(r.row_text) <= {limit}
                        THEN r.row_text ELSE NULL END,
                   pg_catalog.octet_length(r.row_text)
            FROM {schema}.{table} AS t
            CROSS JOIN LATERAL (SELECT ROW(t.*)::text AS row_text) AS r
            ORDER BY r.row_text COLLATE "C"
            """
        ).format(
            limit=sql.Literal(_MAX_ROW_BYTES),
            schema=sql.Identifier(schema),
            table=sql.Identifier(name),
        )
        with conn.cursor(
            name="migration_snapshot_"
            + hashlib.sha256(f"{schema}.{name}".encode("utf-8")).hexdigest()[:16]
        ) as cursor:
            cursor.itersize = 1
            cursor.execute(statement)
            for row in cursor:
                if len(row) != 2 or type(row[1]) is not int:
                    raise RuntimeError("migration_snapshot_row_invalid")
                if row[1] > _MAX_ROW_BYTES or row[0] is None:
                    raise RuntimeError("migration_snapshot_row_limit")
                if type(row[0]) is not str:
                    raise RuntimeError("migration_snapshot_row_invalid")
                raw = row[0].encode("utf-8")
                if len(raw) != row[1]:
                    raise RuntimeError("migration_snapshot_row_invalid")
                digest.update(len(raw).to_bytes(8, "big"))
                digest.update(raw)
                count += 1
                if count > 2**63 - 1:
                    raise RuntimeError("migration_snapshot_row_limit")
        table_rows.append(
            {"schema": schema, "name": name, "rows": count, "sha256": digest.hexdigest()}
        )

    sequence_rows = _sequence_state(conn, sequences)
    if sequence_before != sequence_rows:
        raise RuntimeError("migration_snapshot_sequence_changed")

    return {"format": 1, "schemas": schemas, "tables": table_rows, "sequences": sequence_rows}


def migration_data_inventory(conn: Any) -> dict[str, Any]:
    """Capture stable hashes for all project tables and sequence values."""
    require_migration_snapshot_transaction(conn)
    return _inventory_rows(conn)


def migration_snapshot(conn: Any) -> dict[str, Any]:
    """Capture project data and catalog projections in the caller's one snapshot."""
    inventory = migration_data_inventory(conn)
    catalog = migration_catalog_objects(conn)
    return {"format": 1, "inventory": inventory, "catalog": catalog}


def _validate_inventory(value: Any) -> dict[str, Any]:
    if (
        type(value) is not dict
        or set(value) != {"format", "schemas", "tables", "sequences"}
        or type(value["format"]) is not int
        or value["format"] != 1
        or value["schemas"] != list(_PROJECT_SCHEMAS)
        or type(value["tables"]) is not list
        or type(value["sequences"]) is not list
        or len(value["tables"]) + len(value["sequences"]) > _MAX_OBJECTS
    ):
        raise ValueError("migration_snapshot_invalid")

    for field, keys in (
        ("tables", {"schema", "name", "rows", "sha256"}),
        ("sequences", {"schema", "name", "last_value", "is_called"}),
    ):
        previous = None
        seen = set()
        for row in value[field]:
            if type(row) is not dict or set(row) != keys:
                raise ValueError("migration_snapshot_invalid")
            schema, name = row["schema"], row["name"]
            if not _valid_identifier(schema) or schema not in _PROJECT_SCHEMAS:
                raise ValueError("migration_snapshot_invalid")
            if not _valid_identifier(name):
                raise ValueError("migration_snapshot_invalid")
            ordering = (schema.encode("utf-8"), name.encode("utf-8"))
            if ordering <= previous if previous is not None else False:
                raise ValueError("migration_snapshot_invalid")
            previous = ordering
            key = (schema, name)
            if key in seen:
                raise ValueError("migration_snapshot_invalid")
            seen.add(key)
            if field == "tables":
                if (
                    type(row["rows"]) is not int
                    or not 0 <= row["rows"] <= 2**63 - 1
                    or type(row["sha256"]) is not str
                    or _DIGEST.fullmatch(row["sha256"]) is None
                ):
                    raise ValueError("migration_snapshot_invalid")
            elif (
                type(row["last_value"]) is not int
                or not -(2**63) <= row["last_value"] <= 2**63 - 1
                or type(row["is_called"]) is not bool
            ):
                raise ValueError("migration_snapshot_invalid")
    return value


def _json_domain(value: Any, depth: int = 0) -> bool:
    if value is None or type(value) in {str, bool, int}:
        return True
    return (
        type(value) is list
        and depth < _MAX_CATALOG_DEPTH
        and all(_json_domain(item, depth + 1) for item in value)
    )


def _validate_catalog(value: Any) -> dict[str, Any]:
    if (
        type(value) is not dict
        or set(value) != {"format", "postgres_major", "owner_acl_included", "sections"}
        or type(value["format"]) is not int
        or value["format"] != 1
        or type(value["postgres_major"]) is not int
        or value["postgres_major"] != 17
        or value["owner_acl_included"] is not False
        or type(value["sections"]) is not dict
        or set(value["sections"]) != set(_CATALOG_SECTIONS)
    ):
        raise ValueError("migration_snapshot_invalid")
    total_bytes = 0
    for rows in value["sections"].values():
        if type(rows) is not list or len(rows) > _MAX_OBJECTS:
            raise ValueError("migration_snapshot_invalid")
        if any(type(row) is not list or not _json_domain(row) for row in rows):
            raise ValueError("migration_snapshot_invalid")
        for row in rows:
            total_bytes += len(_canonical(row))
            if total_bytes > _MAX_CATALOG_BYTES:
                raise ValueError("migration_snapshot_invalid")
    return value


def _validated_snapshot(value: Any) -> dict[str, Any]:
    if (
        type(value) is not dict
        or set(value) != {"format", "inventory", "catalog"}
        or type(value["format"]) is not int
        or value["format"] != 1
    ):
        raise ValueError("migration_snapshot_invalid")
    return {
        "format": 1,
        "inventory": _validate_inventory(value["inventory"]),
        "catalog": _validate_catalog(value["catalog"]),
    }


def _mapping(rows: Sequence[Mapping[str, Any]]) -> dict[tuple[str, str], Mapping[str, Any]]:
    return {(row["schema"], row["name"]): row for row in rows}


def compare_migration_snapshots(
    source: Mapping[str, Any], target: Mapping[str, Any], *, max_differences: int = 100
) -> dict[str, Any]:
    """Compare source and restored-target snapshots without exposing row contents."""
    if type(max_differences) is not int or not 1 <= max_differences <= 1_000:
        raise ValueError("migration_snapshot_invalid")
    source_value = _validated_snapshot(source)
    target_value = _validated_snapshot(target)
    differences = []
    difference_count = 0

    def record(build: Any) -> None:
        nonlocal difference_count
        difference_count += 1
        if len(differences) < max_differences:
            differences.append(build())

    source_inventory = source_value["inventory"]
    target_inventory = target_value["inventory"]
    for kind in ("tables", "sequences"):
        before = _mapping(source_inventory[kind])
        after = _mapping(target_inventory[kind])
        for schema, name in sorted(
            before.keys() | after.keys(), key=lambda item: (item[0].encode(), item[1].encode())
        ):
            old, new = before.get((schema, name)), after.get((schema, name))
            if old != new:

                def build_detail(old=old, new=new, kind=kind, schema=schema, name=name):
                    detail = {
                        "kind": "table" if kind == "tables" else "sequence",
                        "schema": schema,
                        "name": name,
                        "source_sha256": _sha256(old) if old is not None else None,
                        "target_sha256": _sha256(new) if new is not None else None,
                    }
                    if kind == "tables":
                        detail["source_rows"] = old["rows"] if old is not None else None
                        detail["target_rows"] = new["rows"] if new is not None else None
                    return detail

                record(build_detail)

    source_catalog = source_value["catalog"]["sections"]
    target_catalog = target_value["catalog"]["sections"]
    for section in _CATALOG_SECTIONS:
        old, new = source_catalog[section], target_catalog[section]
        comparable_old, comparable_new = old, new
        if section == "constraints":
            comparable_old = _snapshot_constraint_rows(old)
            comparable_new = _snapshot_constraint_rows(new)
        if not _same_catalog_json(comparable_old, comparable_new):

            def build_catalog_detail(old=old, new=new, section=section):
                return {
                    "kind": "catalog",
                    "section": section,
                    "source_rows": len(old),
                    "target_rows": len(new),
                    "source_sha256": _sha256(old),
                    "target_sha256": _sha256(new),
                }

            record(build_catalog_detail)

    return {
        "status": "exact_match" if not differences else "mismatch",
        "source_sha256": _sha256(source_value),
        "target_sha256": _sha256(target_value),
        "difference_count": difference_count,
        "differences": differences,
        "differences_truncated": difference_count > len(differences),
    }
