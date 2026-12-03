"""Exact, bounded comparison against the SQL 006 PostgreSQL catalog delta."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from importlib.resources import files
from typing import Any

from vka_core.migration_catalog import (
    _SECTIONS,
    _canonical_constraint_rows,
    migration_catalog_objects,
    require_migration_snapshot_transaction,
)
from vka_core.schema_upgrade import source_profile_sha256

_FIXTURE_NAME = "catalog-delta-0.37-to-0.38.json"
_MAX_FIXTURE_BYTES = 16 * 1024**2
_MAX_DEPTH = 32
_MAX_ROWS = 10_000
_HASH = re.compile(r"[0-9a-f]{64}\Z")
SQL_006_SHA256 = "b9ce610816afe3365a7d052859c1f65b1d12f8217b6796e163543a4df19e3eab"
_FIXTURE_SHA256 = "af37b7f41994a24fc6734efd628537754a5f145a8fbf36babac46ab913fc4e3f"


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
        raise ValueError("migration_catalog_delta_invalid") from None


def _valid_json(value: Any, depth: int = 0) -> bool:
    if depth > _MAX_DEPTH:
        return False
    if value is None or type(value) in {str, bool, int}:
        return True
    if type(value) is list:
        return all(_valid_json(item, depth + 1) for item in value)
    return False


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
        or tuple(value["sections"]) != _SECTIONS
    ):
        raise ValueError("migration_catalog_delta_invalid")
    for rows in value["sections"].values():
        if type(rows) is not list or len(rows) > _MAX_ROWS:
            raise ValueError("migration_catalog_delta_invalid")
        for row in rows:
            if type(row) is not list or len(row) > 256 or not _valid_json(row):
                raise ValueError("migration_catalog_delta_invalid")
    return value


def _row_bytes(row: Sequence[Any]) -> bytes:
    return _canonical(list(row))


def _comparison_row_bytes(section: str, row: Sequence[Any]) -> bytes:
    if section == "constraints":
        return _row_bytes(_canonical_constraint_rows([list(row)])[0])
    return _row_bytes(row)


def _catalog_digest(catalog: Mapping[str, Any]) -> str:
    digest = hashlib.sha256()
    digest.update(b"vka-catalog-projection-v1\0")
    for section in _SECTIONS:
        name = section.encode("ascii")
        digest.update(len(name).to_bytes(2, "big"))
        digest.update(name)
        rows = catalog["sections"][section]
        if section == "constraints":
            rows = _canonical_constraint_rows(rows)
        for encoded in sorted(_row_bytes(row) for row in rows):
            digest.update(len(encoded).to_bytes(8, "big"))
            digest.update(encoded)
    return digest.hexdigest()


def read_applied_sql006_checksum(conn: Any) -> str:
    """Read SQL 006's ledger checksum inside the canonical read-only snapshot."""
    require_migration_snapshot_transaction(conn)
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT checksum FROM vka_vector.migrations "
            "WHERE version='006_persistent_relations.sql'"
        )
        rows = cursor.fetchall()
    if (
        type(rows) not in {list, tuple}
        or len(rows) != 1
        or type(rows[0]) not in {list, tuple}
        or len(rows[0]) != 1
        or type(rows[0][0]) is not str
        or _HASH.fullmatch(rows[0][0]) is None
    ):
        raise ValueError("migration_catalog_delta_migration_mismatch")
    return rows[0][0]


def build_catalog_delta_fixture(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    *,
    source_profile_sha256_value: str,
    migration_sha256: str,
) -> dict[str, Any]:
    """Build deterministic added/removed rows for fixture generation and PG QA."""
    before_value = _validate_catalog(before)
    after_value = _validate_catalog(after)
    if (
        type(source_profile_sha256_value) is not str
        or _HASH.fullmatch(source_profile_sha256_value) is None
        or type(migration_sha256) is not str
        or _HASH.fullmatch(migration_sha256) is None
    ):
        raise ValueError("migration_catalog_delta_invalid")

    sections = {}
    for section in _SECTIONS:
        left = sorted(
            (_comparison_row_bytes(section, row), _row_bytes(row), row)
            for row in before_value["sections"][section]
        )
        right = sorted(
            (_comparison_row_bytes(section, row), _row_bytes(row), row)
            for row in after_value["sections"][section]
        )
        added, removed = [], []
        left_index = right_index = 0
        while left_index < len(left) or right_index < len(right):
            if left_index == len(left):
                added.append(right[right_index][2])
                right_index += 1
            elif right_index == len(right):
                removed.append(left[left_index][2])
                left_index += 1
            elif left[left_index][0] == right[right_index][0]:
                left_index += 1
                right_index += 1
            elif left[left_index][0] < right[right_index][0]:
                removed.append(left[left_index][2])
                left_index += 1
            else:
                added.append(right[right_index][2])
                right_index += 1
        added.sort(key=_row_bytes)
        removed.sort(key=_row_bytes)
        sections[section] = {"added": added, "removed": removed}

    return {
        "format": 1,
        "postgres_major": 17,
        "source_profile_sha256": source_profile_sha256_value,
        "migration_sha256": migration_sha256,
        "sections": sections,
    }


def _validate_fixture(value: Any) -> dict[str, Any]:
    if (
        type(value) is not dict
        or set(value)
        != {"format", "postgres_major", "source_profile_sha256", "migration_sha256", "sections"}
        or type(value["format"]) is not int
        or value["format"] != 1
        or type(value["postgres_major"]) is not int
        or value["postgres_major"] != 17
        or value["source_profile_sha256"] != source_profile_sha256()
        or value["migration_sha256"] != SQL_006_SHA256
        or type(value["sections"]) is not dict
        or tuple(value["sections"]) != _SECTIONS
    ):
        raise ValueError("migration_catalog_delta_fixture_invalid")
    for delta in value["sections"].values():
        if type(delta) is not dict or set(delta) != {"added", "removed"}:
            raise ValueError("migration_catalog_delta_fixture_invalid")
        for rows in delta.values():
            if type(rows) is not list or len(rows) > _MAX_ROWS:
                raise ValueError("migration_catalog_delta_fixture_invalid")
            encoded = []
            for row in rows:
                if type(row) is not list or len(row) > 256 or not _valid_json(row):
                    raise ValueError("migration_catalog_delta_fixture_invalid")
                encoded.append(_row_bytes(row))
            if encoded != sorted(encoded):
                raise ValueError("migration_catalog_delta_fixture_invalid")
    return value


def load_catalog_delta_fixture() -> tuple[dict[str, Any], str]:
    """Load only the exact in-package fixture reviewed for the pinned profile."""
    try:
        resource = files("vka_core").joinpath("migration_fixtures", _FIXTURE_NAME)
        raw = resource.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if len(raw) > _MAX_FIXTURE_BYTES or not _FIXTURE_SHA256 or digest != _FIXTURE_SHA256:
            raise ValueError
        fixture = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        raise ValueError("migration_catalog_delta_fixture_invalid") from None
    return _validate_fixture(fixture), digest


def _compare_section(before, after, expected, *, section):
    if section == "constraints":
        before = _canonical_constraint_rows(before)
        after = _canonical_constraint_rows(after)
        expected = {
            "added": _canonical_constraint_rows(expected["added"]),
            "removed": _canonical_constraint_rows(expected["removed"]),
        }
    left = sorted((_row_bytes(row), row) for row in before)
    right = sorted((_row_bytes(row), row) for row in after)
    added_expected = [_row_bytes(row) for row in expected["added"]]
    removed_expected = [_row_bytes(row) for row in expected["removed"]]
    added_hash, removed_hash = hashlib.sha256(), hashlib.sha256()
    added_count = removed_count = 0
    matches = True
    left_index = right_index = 0

    def record(digest, row_bytes):
        digest.update(len(row_bytes).to_bytes(8, "big"))
        digest.update(row_bytes)

    while left_index < len(left) or right_index < len(right):
        if left_index == len(left):
            row_bytes = right[right_index][0]
            record(added_hash, row_bytes)
            if added_count >= len(added_expected) or row_bytes != added_expected[added_count]:
                matches = False
            added_count += 1
            right_index += 1
        elif right_index == len(right):
            row_bytes = left[left_index][0]
            record(removed_hash, row_bytes)
            if (
                removed_count >= len(removed_expected)
                or row_bytes != removed_expected[removed_count]
            ):
                matches = False
            removed_count += 1
            left_index += 1
        elif left[left_index][0] == right[right_index][0]:
            left_index += 1
            right_index += 1
        elif left[left_index][0] < right[right_index][0]:
            row_bytes = left[left_index][0]
            record(removed_hash, row_bytes)
            if (
                removed_count >= len(removed_expected)
                or row_bytes != removed_expected[removed_count]
            ):
                matches = False
            removed_count += 1
            left_index += 1
        else:
            row_bytes = right[right_index][0]
            record(added_hash, row_bytes)
            if added_count >= len(added_expected) or row_bytes != added_expected[added_count]:
                matches = False
            added_count += 1
            right_index += 1

    matches = (
        matches and added_count == len(added_expected) and removed_count == len(removed_expected)
    )
    return {
        "matches": matches,
        "added_count": added_count,
        "removed_count": removed_count,
        "expected_added_count": len(added_expected),
        "expected_removed_count": len(removed_expected),
        "added_sha256": added_hash.hexdigest(),
        "removed_sha256": removed_hash.hexdigest(),
    }


def compare_catalog_delta(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    *,
    target_conn: Any,
) -> dict[str, Any]:
    """Compare deltas and bind the result to the live target snapshot and ledger."""
    if read_applied_sql006_checksum(target_conn) != SQL_006_SHA256:
        raise ValueError("migration_catalog_delta_migration_mismatch")
    before_value = _validate_catalog(before)
    after_value = _validate_catalog(after)
    live_target = _validate_catalog(migration_catalog_objects(target_conn))
    if _catalog_digest(live_target) != _catalog_digest(after_value):
        raise ValueError("migration_catalog_delta_target_snapshot_mismatch")
    expected, fixture_sha256 = load_catalog_delta_fixture()
    expected = _validate_fixture(expected)

    sections = {
        section: _compare_section(
            before_value["sections"][section],
            after_value["sections"][section],
            expected["sections"][section],
            section=section,
        )
        for section in _SECTIONS
    }
    return {
        "format": 1,
        "status": "match" if all(value["matches"] for value in sections.values()) else "mismatch",
        "source_catalog_sha256": _catalog_digest(before_value),
        "target_catalog_sha256": _catalog_digest(after_value),
        "fixture_sha256": fixture_sha256,
        "migration_sha256": SQL_006_SHA256,
        "sections": sections,
    }
