"""Bounded, content-free recovery projections. Equality never unlocks a restore."""

import hashlib
import json
import os
import re
import stat
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from vka_core.privacy_cli import _new_output, _parent, _unique, _write
from vka_core.vector_store import _identifier

MAX_BYTES = 16 * 1024 * 1024
MAX_ROWS = 10_000
FORMAT = "vka-recovery-state-v1"

# Only these projections leave PG. No content, credentials, dispatch tokens,
# provider configuration or reconciliation prose can be included by SELECT *.
FIELDS = {
    "accounts": {"version": "positive", "monthly_limit_microusd": "positive", "frozen": "bool"},
    "months": {"month": "month", "spent": "amount", "reserved": "amount"},
    "grants": {
        "topic_id": "id",
        "version": "positive",
        "active": "bool",
        "expires_at": "time",
        "spent": "amount",
        "reserved": "amount",
        "spec_sha256": "hash",
    },
    "operations": {
        "operation_id": "uuid",
        "topic_id": "id",
        "response_id": "uuid",
        "month": "month",
        "grant_version": "positive",
        "spec_sha256": "hash",
        "input_tokens_bound": "positive",
        "output_tokens_bound": "positive",
        "reserved_microusd": "positive",
        "state": "state",
        "input_tokens": "nullable_amount",
        "output_tokens": "nullable_amount",
        "actual_microusd": "nullable_amount",
        "overrun": "bool",
        "created_at": "time",
        "updated_at": "time",
        "deadline_at": "time",
    },
    "receipts": {
        "receipt_key_sha256": "hash",
        "operation_id": "uuid",
        "event_sha256": "hash",
        "created_at": "time",
    },
    "deletions": {"topic_id": "id", "request_key": "uuid", "purged_at": "time"},
    "topics": {"topic_id": "id", "privacy_purged": "bool"},
}
KEYS = {
    "accounts": (),
    "months": ("month",),
    "grants": ("topic_id",),
    "operations": ("operation_id",),
    "receipts": ("receipt_key_sha256",),
    "deletions": ("topic_id",),
    "topics": ("topic_id",),
}
SQL_TABLES = {
    name: "vka_billing." + name
    for name in ("accounts", "months", "grants", "operations", "receipts")
}
SQL_TABLES.update(deletions="vka_privacy.topic_purges", topics="vka_vector.scopes")
EXPRESSIONS = {
    "spec_sha256": "encode(sha256(convert_to(spec::text,'UTF8')),'hex')",
    "event_sha256": "encode(sha256(convert_to(event::text,'UTF8')),'hex')",
    "receipt_key_sha256": "encode(sha256(convert_to(receipt_key,'UTF8')),'hex')",
}


def _bad():
    raise ValueError("invalid_recovery_state")


def _bytes(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _hash(value):
    return hashlib.sha256(_bytes(value)).hexdigest()


def _time(value):
    if type(value) is not str or not 1 <= len(value) <= 40:
        _bad()
    when = datetime.fromisoformat(value)
    if when.tzinfo is None or when.utcoffset() is None:
        _bad()


def _value(value, kind):
    if kind == "nullable_amount" and value is None:
        return
    if kind in ("amount", "positive", "nullable_amount"):
        if type(value) is not int or not (1 if kind == "positive" else 0) <= value <= 10**30:
            _bad()
    elif kind == "bool":
        if type(value) is not bool:
            _bad()
    elif kind == "time":
        _time(value)
    elif kind == "uuid":
        if type(value) is not str or str(UUID(value)) != value:
            _bad()
    elif kind == "state":
        if value not in ("dispatching", "unknown", "settled", "released"):
            _bad()
    elif kind == "id":
        if type(value) is not str:
            _bad()
        _identifier(value)
    elif type(value) is not str or not re.fullmatch(
        {
            "hash": r"[0-9a-f]{64}",
            "month": r"[0-9]{4}-(0[1-9]|1[0-2])",
        }[kind],
        value,
    ):
        _bad()


def _key(table, row):
    return tuple(row[name] for name in KEYS[table])


def validate(value):
    if type(value) is not dict or set(value) != {
        "format",
        "owner_id",
        "instance_id",
        "captured_at",
        "tables",
        "sha256",
    }:
        _bad()
    if value["format"] != FORMAT or len(_bytes(value)) > MAX_BYTES:
        _bad()
    _value(value["owner_id"], "id")
    _value(value["instance_id"], "uuid")
    _time(value["captured_at"])
    _value(value["sha256"], "hash")
    if value["sha256"] != _hash({k: v for k, v in value.items() if k != "sha256"}):
        _bad()
    tables = value["tables"]
    if type(tables) is not dict or set(tables) != set(FIELDS):
        _bad()
    count = 0
    for table, fields in FIELDS.items():
        rows = tables[table]
        if type(rows) is not list:
            _bad()
        count += len(rows)
        if count > MAX_ROWS:
            _bad()
        seen = set()
        secondary_seen = set()
        for row in rows:
            if type(row) is not dict or set(row) != set(fields):
                _bad()
            for name, kind in fields.items():
                _value(row[name], kind)
            identity = _key(table, row)
            if identity in seen:
                _bad()
            seen.add(identity)
            secondary = {"operations": "response_id", "deletions": "request_key"}.get(table)
            if secondary:
                if row[secondary] in secondary_seen:
                    _bad()
                secondary_seen.add(row[secondary])
            if table == "operations":
                terminal = row["state"] in ("settled", "released")
                tokens = row["input_tokens"] is not None and row["output_tokens"] is not None
                if (
                    terminal != (row["actual_microusd"] is not None)
                    or (row["state"] == "settled") != tokens
                    or (row["input_tokens"] is None) != (row["output_tokens"] is None)
                ):
                    _bad()
    return value


def _normalized(value):
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            _bad()
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Decimal):
        if not value.is_finite() or value != value.to_integral_value():
            _bad()
        return int(value)
    return value


def capture(conn, owner_id="local", *, require_read_only=True):
    """Capture one stable transaction; write mode is reserved for activation."""
    _value(owner_id, "id")
    cur = conn.execute(
        "SELECT current_setting('transaction_isolation'),current_setting('transaction_read_only')"
    )
    isolation, read_only = cur.fetchone()
    expected_read_only = "on" if require_read_only else "off"
    if isolation != "repeatable read" or read_only != expected_read_only:
        if require_read_only:
            raise ValueError("stable_read_only_transaction_required")
        raise ValueError("stable_recovery_transaction_required")
    identities = conn.execute("SELECT instance_id FROM vka_privacy.instance").fetchall()
    if len(identities) != 1:
        raise ValueError("recovery_instance_missing")
    point = conn.execute("SELECT transaction_timestamp()").fetchone()[0]
    tables, total = {}, 0
    for table, fields in FIELDS.items():
        columns = []
        for field in fields:
            expression = EXPRESSIONS.get(field, field)
            if table == "topics" and field == "topic_id":
                expression = "scope_id"
            columns.append(expression + " AS " + field)
        # All SQL identifiers/expressions above are fixed program constants.
        cur = conn.execute(
            "SELECT "
            + ",".join(columns)
            + " FROM "
            + SQL_TABLES[table]
            + " WHERE owner_id=%s LIMIT %s",
            (owner_id, MAX_ROWS + 1),
        )
        rows = [
            {field: _normalized(cell) for field, cell in zip(fields, row, strict=True)}
            for row in cur.fetchall()
        ]
        total += len(rows)
        if total > MAX_ROWS:
            raise ValueError("recovery_state_row_limit")
        tables[table] = sorted(rows, key=lambda row: _key(table, row))
    value = {
        "format": FORMAT,
        "owner_id": owner_id,
        "instance_id": str(identities[0][0]),
        "captured_at": _normalized(point),
        "tables": tables,
    }
    value["sha256"] = _hash(value)
    return validate(value)


def _ledger_checks(tables):
    """Check the exported ledger's arithmetic, without trusting totals as authority."""
    issues, month_sums, topic_sums = [], {}, {}
    ops = {r["operation_id"]: r for r in tables["operations"]}
    for row in ops.values():
        if row["state"] == "released" and row["actual_microusd"] != 0:
            issues.append(
                {"code": "released_operation_has_charge", "operation_id": row["operation_id"]}
            )
        spent = row["actual_microusd"] or 0
        reserved = row["reserved_microusd"] if row["state"] in ("unknown", "dispatching") else 0
        for target, key in ((month_sums, row["month"]), (topic_sums, row["topic_id"])):
            sums = target.setdefault(key, [0, 0])
            sums[0] += spent
            sums[1] += reserved
    for table, field, sums in (("months", "month", month_sums), ("grants", "topic_id", topic_sums)):
        indexed = {row[field]: row for row in tables[table]}
        for key in sorted(set(indexed) | set(sums)):
            row = indexed.get(key)
            expected = sums.get(key, [0, 0])
            if row is None or [row["spent"], row["reserved"]] != expected:
                issues.append({"code": "ledger_totals_mismatch", "table": table, "key": key})
    if not tables["accounts"] and any(
        tables[name] for name in ("months", "grants", "operations", "receipts")
    ):
        issues.append({"code": "billing_account_missing"})
    topics = {row["topic_id"] for row in tables["topics"]}
    for row in tables["grants"]:
        if row["topic_id"] not in topics:
            issues.append({"code": "grant_topic_missing", "topic_id": row["topic_id"]})
    for row in tables["receipts"]:
        if row["operation_id"] not in ops:
            issues.append({"code": "receipt_operation_missing", "key": row["receipt_key_sha256"]})
    sealed = {row["topic_id"] for row in tables["topics"] if row["privacy_purged"]}
    deleted = {row["topic_id"] for row in tables["deletions"]}
    for topic in sorted(sealed ^ deleted):
        issues.append({"code": "deletion_flag_receipt_mismatch", "topic_id": topic})
    return issues


def compare(reference, restored):
    reference, restored = validate(reference), validate(restored)
    if (reference["owner_id"], reference["instance_id"]) != (
        restored["owner_id"],
        restored["instance_id"],
    ):
        raise ValueError("recovery_identity_mismatch")
    differences, equal = {}, True
    for table in FIELDS:
        left = {_key(table, row): row for row in reference["tables"][table]}
        right = {_key(table, row): row for row in restored["tables"][table]}
        missing, extra = sorted(left.keys() - right.keys()), sorted(right.keys() - left.keys())
        changed = []
        for key in sorted(left.keys() & right.keys()):
            fields = [name for name in FIELDS[table] if left[key][name] != right[key][name]]
            if fields:
                changed.append(
                    {
                        "key": list(key),
                        "reference": {f: left[key][f] for f in fields},
                        "restored": {f: right[key][f] for f in fields},
                    }
                )
        differences[table] = {
            "missing_in_restored": [list(k) for k in missing],
            "extra_in_restored": [list(k) for k in extra],
            "changed": changed,
        }
        equal = equal and not (missing or extra or changed)
    unresolved = {
        side: [
            {
                "operation_id": row["operation_id"],
                "topic_id": row["topic_id"],
                "state": row["state"],
                "reserved_microusd": row["reserved_microusd"],
            }
            for row in sorted(value["tables"]["operations"], key=lambda r: r["operation_id"])
            if row["state"] in ("unknown", "dispatching")
        ]
        for side, value in (("reference", reference), ("restored", restored))
    }
    report = {
        "format": "vka-recovery-comparison-v1",
        "owner_id": reference["owner_id"],
        "instance_id": reference["instance_id"],
        "reference_sha256": reference["sha256"],
        "restored_sha256": restored["sha256"],
        "equal_projection": bool(equal),
        "differences": differences,
        "unresolved": unresolved,
        "consistency_issues": {
            "reference": _ledger_checks(reference["tables"]),
            "restored": _ledger_checks(restored["tables"]),
        },
        "external_verification_required": True,
        "safe_to_resume": False,
        "modifies_restore_hold": False,
        "coverage": "bounded_owner_financial_and_topic_deletion_projection_only",
    }
    if len(_bytes(report)) > MAX_BYTES:
        raise ValueError("recovery_report_byte_limit")
    return report


def read_snapshot(path: Path):
    with _parent(path) as (parent, name):
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, "rb") as file:
        before = os.fstat(file.fileno())
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or not 1 <= before.st_size <= MAX_BYTES
        ):
            _bad()
        raw = file.read(MAX_BYTES + 1)
        after = os.fstat(file.fileno())
        if (
            len(raw) != before.st_size
            or after.st_nlink != 1
            or (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
            != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        ):
            _bad()
    return validate(json.loads(raw.decode("utf-8"), object_pairs_hook=_unique))


@contextmanager
def output_file(path: Path):
    # Keep this exact directory FD open across capture; no parent re-resolution.
    with _parent(path) as (parent, name):
        _new_output(parent, name)

        def write(value):
            rendered = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
            if len(rendered.encode("utf-8")) > MAX_BYTES:
                raise ValueError("recovery_output_byte_limit")
            _write(path, value, parent=parent)

        yield write
