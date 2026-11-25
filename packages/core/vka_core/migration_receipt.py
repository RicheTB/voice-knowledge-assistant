"""Durable, identity-bound state for an explicit cross-schema migration.

This module handles receipt validation and atomic persistence only. It never
starts services, accesses PostgreSQL, or authorizes a migration phase.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4

_FILE = "migration-state.json"
_MAX_BYTES = 256 * 1024
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_SYSTEM_ID = re.compile(r"[1-9][0-9]{0,19}\Z")
_PHASES = {
    "requested",
    "restored",
    "migrating",
    "verified",
    "activation_pending",
    "activated",
    "aborted",
    "failed",
}
_PHASE_EDGES = {
    "requested": {"requested", "restored", "failed"},
    "restored": {"migrating", "failed"},
    "migrating": {"verified", "failed"},
    "verified": {"aborted", "activation_pending"},
    "activation_pending": {"activation_pending", "activated"},
    "activated": {"activated"},
    "aborted": set(),
    "failed": set(),
}
_ACTIVATION_STEPS = (
    "source_config_backup_saved",
    "source_restore_hold_set",
    "target_billing_frozen_grants_disabled",
    "target_restore_hold_cleared",
    "activated_phase_committed",
)
_ACTIVATION_INTENT_KEYS = {
    "format",
    "step",
    "prepared_at",
    "source_root",
    "source_device",
    "source_inode",
    "source_system_id",
    "target_root",
    "target_device",
    "target_inode",
    "target_system_id",
    "report_sha256",
    "precondition_sha256",
    "postcondition_sha256",
}
_KEYS_V1 = {
    "format",
    "phase",
    "created_at",
    "source_root",
    "source_device",
    "source_inode",
    "source_system_id",
    "source_config_sha256",
    "source_held_config_sha256",
    "target_root",
    "target_device",
    "target_inode",
    "target_system_id",
    "profile_sha256",
    "preflight_report_sha256",
    "backup_binding_sha256",
    "backup_manifest_sha256",
    "backup_dump_sha256",
    "backup_dump_bytes",
    "source_snapshot_sha256",
    "target_snapshot_sha256",
    "comparison_report_sha256",
    "source_inventory_sha256",
    "target_inventory_sha256",
    "billing_projection_sha256",
    "source_removals_sha256",
    "privacy_projection_sha256",
    "backup_cleanup_sha256",
    "audit_report_sha256",
    "failure_reason",
    "failed_at",
    "service_started_at",
    "manual_recovery_required",
    "activation_steps",
}
_KEYS_V2 = _KEYS_V1 | {"activation_report_sha256", "activation_intents"}
_KEYS_V3 = _KEYS_V2 | {"legacy_chat_migration_report_sha256"}
_KEYS_V4 = _KEYS_V3 | {"legacy_chat_migration_verified_receipt_sha256"}
_KEYS = _KEYS_V4
_OPTIONAL_DIGESTS = (
    "source_snapshot_sha256",
    "target_snapshot_sha256",
    "comparison_report_sha256",
    "source_inventory_sha256",
    "target_inventory_sha256",
    "billing_projection_sha256",
    "source_removals_sha256",
    "privacy_projection_sha256",
    "backup_cleanup_sha256",
    "audit_report_sha256",
    "activation_report_sha256",
)
_OPTIONAL_DIGESTS_V3 = _OPTIONAL_DIGESTS + ("legacy_chat_migration_report_sha256",)
_OPTIONAL_DIGESTS_V4 = _OPTIONAL_DIGESTS_V3 + (
    "legacy_chat_migration_verified_receipt_sha256",
)
_RESTORED_DIGESTS = (
    "source_snapshot_sha256",
    "target_snapshot_sha256",
    "comparison_report_sha256",
    "source_inventory_sha256",
    "target_inventory_sha256",
)
_VERIFIED_DIGESTS = _RESTORED_DIGESTS + (
    "billing_projection_sha256",
    "source_removals_sha256",
    "privacy_projection_sha256",
    "backup_cleanup_sha256",
    "audit_report_sha256",
)


class MigrationReceiptError(ValueError):
    """A fixed receipt error code safe to show at the CLI boundary."""


def _require(ok: bool, code: str = "migration_receipt_invalid") -> None:
    if not ok:
        raise MigrationReceiptError(code)


def _is_int(value: Any, minimum: int = 0) -> bool:
    return type(value) is int and minimum <= value < 2**64


def _is_path(value: Any) -> bool:
    if type(value) is not str or not value or len(value) > 4096:
        return False
    path = Path(value)
    return (
        path.is_absolute()
        and value == str(path)
        and value != "/"
        and ".." not in path.parts
        and all(char.isprintable() for char in value)
    )


def _is_hash(value: Any) -> bool:
    return type(value) is str and _HASH.fullmatch(value) is not None


def _is_system_id(value: Any) -> bool:
    return type(value) is str and _SYSTEM_ID.fullmatch(value) is not None


def _is_timestamp(value: Any) -> bool:
    if type(value) is not str:
        return False
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except (ValueError, OverflowError):
        return False


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise MigrationReceiptError("migration_receipt_invalid")
        result[key] = value
    return result


def canonical_bytes(value: Mapping[str, Any]) -> bytes:
    try:
        raw = (
            json.dumps(
                value,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
            + b"\n"
        )
    except (TypeError, ValueError, UnicodeEncodeError):
        raise MigrationReceiptError("migration_receipt_invalid") from None
    if len(raw) > _MAX_BYTES:
        raise MigrationReceiptError("migration_receipt_limit")
    return raw


def validate_receipt(value: Any) -> dict[str, Any]:
    """Validate the exact receipt schema and its one-way phase invariants."""
    _require(type(value) is dict)
    receipt_format = value.get("format")
    _require(
        type(receipt_format) is int
        and (
            receipt_format == 1
            and set(value) == _KEYS_V1
            or receipt_format == 2
            and set(value) == _KEYS_V2
            or receipt_format == 3
            and set(value) == _KEYS_V3
            or receipt_format == 4
            and set(value) == _KEYS_V4
        )
    )
    _require(type(value["phase"]) is str and value["phase"] in _PHASES)
    _require(_is_timestamp(value["created_at"]))

    for side in ("source", "target"):
        _require(_is_path(value[f"{side}_root"]))
        _require(_is_int(value[f"{side}_device"]))
        _require(_is_int(value[f"{side}_inode"], 1))
    _require(value["source_root"] != value["target_root"])
    _require(
        (value["source_device"], value["source_inode"])
        != (value["target_device"], value["target_inode"])
    )
    _require(_is_system_id(value["source_system_id"]))
    target_system_id = value["target_system_id"]
    _require(
        target_system_id is None
        and value["phase"] in {"requested", "failed"}
        or _is_system_id(target_system_id)
    )

    for key in (
        "source_config_sha256",
        "profile_sha256",
        "preflight_report_sha256",
        "backup_binding_sha256",
        "backup_manifest_sha256",
        "backup_dump_sha256",
    ):
        _require(_is_hash(value[key]))
    _require(
        value["source_held_config_sha256"] is None
        or _is_hash(value["source_held_config_sha256"])
    )
    _require(_is_int(value["backup_dump_bytes"], 1) and value["backup_dump_bytes"] <= 8 * 1024**3)
    optional_digests = (
        _OPTIONAL_DIGESTS_V4
        if receipt_format == 4
        else _OPTIONAL_DIGESTS_V3
        if receipt_format == 3
        else _OPTIONAL_DIGESTS
        if receipt_format == 2
        else _OPTIONAL_DIGESTS[:-1]
    )
    for key in optional_digests:
        _require(value[key] is None or _is_hash(value[key]))
    if value["phase"] in {
        "restored",
        "migrating",
        "verified",
        "activation_pending",
        "activated",
        "aborted",
    }:
        _require(all(value[key] is not None for key in _RESTORED_DIGESTS))
    if value["phase"] in {"verified", "activation_pending", "activated", "aborted"}:
        _require(all(value[key] is not None for key in _VERIFIED_DIGESTS))

    _require(type(value["manual_recovery_required"]) is bool)
    _require(value["service_started_at"] is None or _is_timestamp(value["service_started_at"]))
    _require(
        type(value["activation_steps"]) is dict
        and set(value["activation_steps"]) == set(_ACTIVATION_STEPS)
        and all(type(item) is bool for item in value["activation_steps"].values())
    )
    if receipt_format in {2, 3, 4}:
        intents = value["activation_intents"]
        _require(type(intents) is dict and set(intents) == set(_ACTIVATION_STEPS))
        for step, intent in intents.items():
            if intent is None:
                continue
            _require(
                type(intent) is dict
                and set(intent) == _ACTIVATION_INTENT_KEYS
                and type(intent["format"]) is int
                and intent["format"] == 1
                and intent["step"] == step
                and _is_timestamp(intent["prepared_at"])
                and intent["source_root"] == value["source_root"]
                and intent["source_device"] == value["source_device"]
                and intent["source_inode"] == value["source_inode"]
                and intent["source_system_id"] == value["source_system_id"]
                and intent["target_root"] == value["target_root"]
                and intent["target_device"] == value["target_device"]
                and intent["target_inode"] == value["target_inode"]
                and intent["target_system_id"] == value["target_system_id"]
                and intent["report_sha256"] == value["activation_report_sha256"]
                and _is_hash(intent["precondition_sha256"])
                and _is_hash(intent["postcondition_sha256"])
            )
        if value["phase"] in {"activation_pending", "activated"}:
            _require(_is_hash(value["activation_report_sha256"]))
        else:
            _require(value["activation_report_sha256"] is None)
        steps = value["activation_steps"]
        for index, step in enumerate(_ACTIVATION_STEPS):
            if steps[step]:
                _require(intents[step] is not None)
            if intents[step] is not None and index:
                _require(all(steps[prior] for prior in _ACTIVATION_STEPS[:index]))
        pending_intents = [step for step in _ACTIVATION_STEPS if intents[step] is not None]
        if value["phase"] not in {"activation_pending", "activated"}:
            _require(not pending_intents)
        _require(
            len(pending_intents) <= sum(steps.values()) + 1,
            "migration_receipt_invalid",
        )
    elif value["phase"] in {"activation_pending", "activated"}:
        _require(False)
    if receipt_format in {3, 4}:
        _require(
            value["phase"] in {"activation_pending", "activated"}
            and _is_hash(value["legacy_chat_migration_report_sha256"])
        )
    if receipt_format == 4:
        _require(_is_hash(value["legacy_chat_migration_verified_receipt_sha256"]))
    completed_steps = tuple(step for step in _ACTIVATION_STEPS if value["activation_steps"][step])
    _require(completed_steps == _ACTIVATION_STEPS[: len(completed_steps)])
    if value["phase"] == "activated":
        _require(receipt_format in {2, 3, 4})
        _require(all(value["activation_steps"].values()))
        _require(value["target_system_id"] is not None)
        _require(value["source_held_config_sha256"] is not None)
    else:
        _require(not value["activation_steps"]["activated_phase_committed"])
    if value["phase"] not in {"activation_pending", "activated", "failed"}:
        _require(not any(value["activation_steps"].values()))
    if value["source_held_config_sha256"] is not None:
        _require(value["activation_steps"]["source_restore_hold_set"])
    if value["service_started_at"] is not None:
        _require(value["phase"] == "activated")

    if value["phase"] == "failed":
        _require(
            type(value["failure_reason"]) is str
            and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", value["failure_reason"]) is not None
            and _is_timestamp(value["failed_at"])
        )
    else:
        _require(value["failure_reason"] is None and value["failed_at"] is None)
    return value


def new_receipt(
    *,
    source: Mapping[str, Any],
    target: Mapping[str, Any],
    profile_sha256: str,
    preflight_report_sha256: str,
    backup_binding_sha256: str,
    backup_manifest_sha256: str,
    backup_dump_sha256: str,
    backup_dump_bytes: int,
    created_at: str,
) -> dict[str, Any]:
    """Create a `requested` receipt before target database initialization."""
    required_identity = {"root", "device", "inode", "system_id"}
    _require(type(source) is dict and required_identity | {"config_sha256"} == set(source))
    _require(type(target) is dict and set(target) == required_identity)
    _require(target["system_id"] is None)
    value = {
        "format": 2,
        "phase": "requested",
        "created_at": created_at,
        "source_root": source["root"],
        "source_device": source["device"],
        "source_inode": source["inode"],
        "source_system_id": source["system_id"],
        "source_config_sha256": source["config_sha256"],
        "source_held_config_sha256": None,
        "target_root": target["root"],
        "target_device": target["device"],
        "target_inode": target["inode"],
        "target_system_id": None,
        "profile_sha256": profile_sha256,
        "preflight_report_sha256": preflight_report_sha256,
        "backup_binding_sha256": backup_binding_sha256,
        "backup_manifest_sha256": backup_manifest_sha256,
        "backup_dump_sha256": backup_dump_sha256,
        "backup_dump_bytes": backup_dump_bytes,
        "source_snapshot_sha256": None,
        "target_snapshot_sha256": None,
        "comparison_report_sha256": None,
        "source_inventory_sha256": None,
        "target_inventory_sha256": None,
        "billing_projection_sha256": None,
        "source_removals_sha256": None,
        "privacy_projection_sha256": None,
        "backup_cleanup_sha256": None,
        "audit_report_sha256": None,
        "failure_reason": None,
        "failed_at": None,
        "service_started_at": None,
        "manual_recovery_required": False,
        "activation_steps": {step: False for step in _ACTIVATION_STEPS},
        "activation_report_sha256": None,
        "activation_intents": {step: None for step in _ACTIVATION_STEPS},
    }
    return validate_receipt(value)


def _root_fd(root: Path) -> int:
    info = root.lstat()
    _require(
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.getuid()
        and stat.S_IMODE(info.st_mode) == 0o700,
        "migration_receipt_root_invalid",
    )
    try:
        return os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        raise MigrationReceiptError("migration_receipt_root_invalid") from None


def _read_at(root_fd: int) -> tuple[dict[str, Any], bytes, str]:
    try:
        fd = os.open(_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)
    except OSError:
        raise MigrationReceiptError("migration_receipt_unreadable") from None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        _require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == 0o600
            and info.st_size <= _MAX_BYTES,
            "migration_receipt_unreadable",
        )
        raw = stream.read(_MAX_BYTES + 1)
    _require(len(raw) <= _MAX_BYTES, "migration_receipt_limit")
    try:
        value = json.loads(raw, object_pairs_hook=_reject_duplicate_keys)
    except (UnicodeError, json.JSONDecodeError):
        raise MigrationReceiptError("migration_receipt_invalid") from None
    validate_receipt(value)
    _require(canonical_bytes(value) == raw, "migration_receipt_noncanonical")
    return value, raw, hashlib.sha256(raw).hexdigest()


def read_receipt(root: Path | str) -> tuple[dict[str, Any], str]:
    """Read a private canonical receipt and return its exact-byte digest."""
    root_fd = _root_fd(Path(root))
    try:
        value, _raw, digest = _read_at(root_fd)
        return value, digest
    finally:
        os.close(root_fd)


def assert_root_identity(value: Mapping[str, Any], side: str, root: Path | str) -> None:
    """Fail closed if a receipt is presented from a replaced root directory."""
    _require(side in ("source", "target"))
    path = Path(root)
    try:
        info = path.lstat()
    except OSError:
        raise MigrationReceiptError("migration_receipt_root_identity_mismatch") from None
    _require(
        str(path) == value[f"{side}_root"]
        and info.st_dev == value[f"{side}_device"]
        and info.st_ino == value[f"{side}_inode"],
        "migration_receipt_root_identity_mismatch",
    )


def _validate_transition(before: Mapping[str, Any], after: Mapping[str, Any]) -> None:
    _require(
        type(before) is dict
        and type(after) is dict
        and set(before)
        == (
            _KEYS_V1
            if before.get("format") == 1
            else _KEYS_V2
            if before.get("format") == 2
            else _KEYS_V4
            if before.get("format") == 4
            else _KEYS_V3
        )
        and set(after)
        == (
            _KEYS_V1
            if after.get("format") == 1
            else _KEYS_V2
            if after.get("format") == 2
            else _KEYS_V4
            if after.get("format") == 4
            else _KEYS_V3
        )
    )
    _require(
        after["phase"] in _PHASE_EDGES[before["phase"]], "migration_receipt_transition_invalid"
    )
    if before["format"] != after["format"]:
        if before["format"] == 1 and after["format"] == 2:
            _require(
                before["phase"] == "verified"
                and after["phase"] == "activation_pending"
                and all(value is None for value in after["activation_intents"].values()),
                "migration_receipt_transition_invalid",
            )
        elif before["format"] == 2 and after["format"] == 3:
            _require(
                before["phase"] in {"activation_pending", "activated"}
                and after["phase"] == before["phase"]
                and before.get("legacy_chat_migration_report_sha256") is None
                and _is_hash(after.get("legacy_chat_migration_report_sha256"))
                and all(
                    before[key] == after[key]
                    for key in set(_KEYS_V2) - {"format"}
                ),
                "migration_receipt_transition_invalid",
            )
            return
        elif before["format"] == 2 and after["format"] == 4:
            _require(
                before["phase"] in {"activation_pending", "activated"}
                and after["phase"] == before["phase"]
                and before.get("legacy_chat_migration_report_sha256") is None
                and _is_hash(after.get("legacy_chat_migration_report_sha256"))
                and _is_hash(after.get("legacy_chat_migration_verified_receipt_sha256"))
                and all(
                    before[key] == after[key]
                    for key in set(_KEYS_V2) - {"format"}
                ),
                "migration_receipt_transition_invalid",
            )
            return
        else:
            _require(False, "migration_receipt_transition_invalid")
    if before["phase"] == "verified" and after["phase"] == "activation_pending":
        _require(
            not any(after["activation_steps"].values())
            and after["format"] == 2
            and all(value is None for value in after["activation_intents"].values()),
            "migration_receipt_transition_invalid",
        )
    immutable = (
        "created_at",
        "source_root",
        "source_device",
        "source_inode",
        "source_system_id",
        "source_config_sha256",
        "target_root",
        "target_device",
        "target_inode",
        "profile_sha256",
        "preflight_report_sha256",
        "backup_binding_sha256",
        "backup_manifest_sha256",
        "backup_dump_sha256",
        "backup_dump_bytes",
    )
    _require(
        all(before[key] == after[key] for key in immutable), "migration_receipt_identity_changed"
    )
    _require(
        before["target_system_id"] is None
        and after["target_system_id"] is not None
        or before["target_system_id"] == after["target_system_id"],
        "migration_receipt_identity_changed",
    )
    _require(
        before["source_held_config_sha256"] is None
        and after["source_held_config_sha256"] is not None
        or before["source_held_config_sha256"] == after["source_held_config_sha256"],
        "migration_receipt_transition_invalid",
    )
    if after["source_held_config_sha256"] != before["source_held_config_sha256"]:
        _require(
            after["phase"] in {"activation_pending", "activated"}
            and after["activation_steps"]["source_restore_hold_set"],
            "migration_receipt_transition_invalid",
        )
    _require(
        before["manual_recovery_required"] is False or after["manual_recovery_required"] is True,
        "migration_receipt_transition_invalid",
    )
    _require(
        before["service_started_at"] is None
        and after["service_started_at"] is not None
        or before["service_started_at"] == after["service_started_at"],
        "migration_receipt_transition_invalid",
    )
    optional_digests = (
        _OPTIONAL_DIGESTS_V4
        if after["format"] == 4
        else _OPTIONAL_DIGESTS_V3
        if after["format"] == 3
        else _OPTIONAL_DIGESTS
        if after["format"] == 2
        else _OPTIONAL_DIGESTS[:-1]
    )
    for key in optional_digests:
        if key == "activation_report_sha256":
            _require(
                before.get(key) is None
                and after[key] is not None
                and before["phase"] == "verified"
                and after["phase"] == "activation_pending"
                or before.get(key) == after[key],
                "migration_receipt_transition_invalid",
            )
            continue
        _require(
            before[key] is None or before[key] == after[key], "migration_receipt_transition_invalid"
        )
    if after["format"] in {2, 3, 4}:
        before_intents = (
            {step: None for step in _ACTIVATION_STEPS}
            if before["format"] == 1
            else before["activation_intents"]
        )
        for step in _ACTIVATION_STEPS:
            _require(
                before_intents[step] is None
                or before_intents[step] == after["activation_intents"][step],
                "migration_receipt_transition_invalid",
            )
            if before_intents[step] is None and after["activation_intents"][step] is not None:
                prior_steps = _ACTIVATION_STEPS[: _ACTIVATION_STEPS.index(step)]
                _require(
                    after["phase"] in {"activation_pending", "activated"}
                    and all(after["activation_steps"][prior] for prior in prior_steps)
                    and after["activation_intents"][step]["report_sha256"]
                    == after["activation_report_sha256"],
                    "migration_receipt_transition_invalid",
                )
    for step, done in before["activation_steps"].items():
        _require(
            not done or after["activation_steps"][step], "migration_receipt_transition_invalid"
        )
        if not done and after["activation_steps"][step]:
            after_intents = (
                after["activation_intents"] if after["format"] in {2, 3, 4} else {}
            )
            _require(
                after["format"] in {2, 3, 4}
                and before["format"] == after["format"]
                and before["activation_intents"][step] is not None
                and before["activation_intents"][step] == after_intents[step],
                "migration_receipt_transition_invalid",
            )
    if before["activation_steps"] != after["activation_steps"]:
        _require(
            after["phase"] in {"activation_pending", "activated"},
            "migration_receipt_transition_invalid",
        )
        before_count = sum(before["activation_steps"].values())
        after_count = sum(after["activation_steps"].values())
        _require(after_count == before_count + 1, "migration_receipt_transition_invalid")
    if before["phase"] == "failed":
        _require(
            (before["failure_reason"], before["failed_at"])
            == (after["failure_reason"], after["failed_at"]),
            "migration_receipt_transition_invalid",
        )
    elif after["phase"] == "failed":
        _require(after["failure_reason"] is not None and after["failed_at"] is not None)
    else:
        _require(after["failure_reason"] is None and after["failed_at"] is None)


def _atomic_write(root_fd: int, raw: bytes, *, create: bool) -> None:
    temp = ".migration-state-" + uuid4().hex
    try:
        fd = os.open(
            temp,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=root_fd,
        )
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            if stream.write(raw) != len(raw):
                raise OSError("short receipt write")
            stream.flush()
            os.fsync(stream.fileno())
        if create:
            os.link(temp, _FILE, src_dir_fd=root_fd, dst_dir_fd=root_fd, follow_symlinks=False)
        else:
            os.replace(temp, _FILE, src_dir_fd=root_fd, dst_dir_fd=root_fd)
        os.fsync(root_fd)
    except FileExistsError:
        raise MigrationReceiptError("migration_receipt_exists") from None
    except OSError:
        raise MigrationReceiptError("migration_receipt_durability_unknown") from None
    finally:
        try:
            os.unlink(temp, dir_fd=root_fd)
        except FileNotFoundError:
            pass
        except OSError:
            raise MigrationReceiptError("migration_receipt_durability_unknown") from None


def write_receipt(
    root: Path | str,
    value: Mapping[str, Any],
    *,
    create: bool = False,
    expected_sha256: str | None = None,
) -> str:
    """Create or advance a receipt atomically under the caller's lifecycle lock."""
    root_fd = _root_fd(Path(root))
    try:
        validated = validate_receipt(dict(value))
        raw = canonical_bytes(validated)
        if create:
            _require(expected_sha256 is None, "migration_receipt_transition_invalid")
        else:
            current, _current_raw, digest = _read_at(root_fd)
            _require(
                _is_hash(expected_sha256) and digest == expected_sha256,
                "migration_receipt_stale_write",
            )
            _validate_transition(current, validated)
        _atomic_write(root_fd, raw, create=create)
        return hashlib.sha256(raw).hexdigest()
    finally:
        os.close(root_fd)
