"""Operator-confirmed activation receipts for same-schema backup restores.

The receipt proves only that the local source and restored bounded projections
matched at review time, and records explicit operator attestations. It never
proves that external billing/deletion records are authoritative.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from vka_core import recovery_audit

FORMAT = "vka-restore-activation-v1"
CONFIRMATIONS = (
    "source_is_current",
    "costs_reviewed",
    "deletions_reviewed",
    "recovery_point_accepted",
    "original_and_backup_retained",
    "unresolved_operations_will_not_be_replayed",
)
_PHASES = {"prepared", "freezing", "activated"}
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_SYSTEM_ID = re.compile(r"[1-9][0-9]{0,19}\Z")


def _fail(code: str) -> None:
    raise ValueError(code)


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
        _fail("restore_activation_invalid")


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def facts_projection(snapshot: dict[str, Any]) -> dict[str, Any]:
    value = recovery_audit.validate(snapshot)
    return {
        "format": value["format"],
        "owner_id": value["owner_id"],
        "instance_id": value["instance_id"],
        "tables": value["tables"],
    }


def facts_sha256(snapshot: dict[str, Any]) -> str:
    return _digest(facts_projection(snapshot))


def freeze_projection(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Project the exact billing safety updates before they are committed."""
    value = copy.deepcopy(recovery_audit.validate(snapshot))
    for account in value["tables"]["accounts"]:
        if not account["frozen"]:
            account["frozen"] = True
            account["version"] += 1
    for grant in value["tables"]["grants"]:
        if grant["active"]:
            grant["active"] = False
            grant["version"] += 1
    value.pop("sha256")
    value["sha256"] = _digest(value)
    return recovery_audit.validate(value)


def _seal(report: dict[str, Any]) -> dict[str, Any]:
    value = dict(report)
    value.pop("sha256", None)
    value["sha256"] = _digest(value)
    return validate(value)


def validate(report: Any) -> dict[str, Any]:
    keys = {
        "format",
        "phase",
        "prepared_at",
        "activated_at",
        "source_root",
        "source_device",
        "source_inode",
        "source_system_id",
        "target_root",
        "target_device",
        "target_inode",
        "target_system_id",
        "instance_id",
        "source_snapshot_sha256",
        "target_snapshot_sha256",
        "source_facts_sha256",
        "target_facts_sha256",
        "frozen_facts_sha256",
        "comparison_sha256",
        "unresolved_operation_count",
        "confirmations",
        "approval_sha256",
        "provider_calls_performed",
        "provider_authorization_granted",
        "accounts_frozen_before_normal_run",
        "sha256",
    }
    if type(report) is not dict or set(report) != keys:
        _fail("restore_activation_invalid")
    if (
        type(report["format"]) is not str
        or report["format"] != FORMAT
        or type(report["phase"]) is not str
        or report["phase"] not in _PHASES
    ):
        _fail("restore_activation_invalid")
    for field in ("prepared_at",):
        try:
            value = report[field]
            if type(value) is not str or datetime.fromisoformat(value).tzinfo is None:
                _fail("restore_activation_invalid")
        except (ValueError, OverflowError):
            _fail("restore_activation_invalid")
    if report["phase"] == "activated":
        try:
            if type(report["activated_at"]) is not str or datetime.fromisoformat(
                report["activated_at"]
            ).tzinfo is None:
                _fail("restore_activation_invalid")
        except (ValueError, OverflowError):
            _fail("restore_activation_invalid")
    elif report["activated_at"] is not None:
        _fail("restore_activation_invalid")
    for side in ("source", "target"):
        root = report[f"{side}_root"]
        if (
            type(root) is not str
            or not Path(root).is_absolute()
            or str(Path(root)) != root
            or ".." in Path(root).parts
            or type(report[f"{side}_device"]) is not int
            or report[f"{side}_device"] < 0
            or type(report[f"{side}_inode"]) is not int
            or report[f"{side}_inode"] < 1
            or type(report[f"{side}_system_id"]) is not str
            or not _SYSTEM_ID.fullmatch(report[f"{side}_system_id"])
        ):
            _fail("restore_activation_invalid")
    if (
        report["source_root"] == report["target_root"]
        or (report["source_device"], report["source_inode"])
        == (report["target_device"], report["target_inode"])
        or report["source_system_id"] == report["target_system_id"]
    ):
        _fail("restore_activation_invalid")
    try:
        if (
            type(report["instance_id"]) is not str
            or str(UUID(report["instance_id"])) != report["instance_id"]
        ):
            _fail("restore_activation_invalid")
    except (ValueError, AttributeError):
        _fail("restore_activation_invalid")
    for field in (
        "approval_sha256",
        "source_snapshot_sha256",
        "target_snapshot_sha256",
        "source_facts_sha256",
        "target_facts_sha256",
        "frozen_facts_sha256",
        "comparison_sha256",
        "sha256",
    ):
        if type(report[field]) is not str or not _HASH.fullmatch(report[field]):
            _fail("restore_activation_invalid")
    if (
        type(report["unresolved_operation_count"]) is not int
        or report["unresolved_operation_count"] < 0
        or type(report["confirmations"]) is not dict
        or set(report["confirmations"]) != set(CONFIRMATIONS)
        or any(
            type(value) is not bool or value is not True
            for value in report["confirmations"].values()
        )
        or report["provider_calls_performed"] is not False
        or report["provider_authorization_granted"] is not False
        or report["accounts_frozen_before_normal_run"] is not True
    ):
        _fail("restore_activation_invalid")
    unsigned = dict(report)
    digest = unsigned.pop("sha256")
    if _digest(unsigned) != digest:
        _fail("restore_activation_digest_mismatch")
    if report["approval_sha256"] != _approval_digest(report):
        _fail("restore_activation_approval_digest_mismatch")
    return report


def _approval_digest(report: dict[str, Any]) -> str:
    value = dict(report)
    for key in ("phase", "activated_at", "approval_sha256", "sha256"):
        value.pop(key, None)
    return _digest(value)


def prepare(
    reference: dict[str, Any],
    restored: dict[str, Any],
    live_target: dict[str, Any],
    *,
    source_identity: dict[str, Any],
    target_identity: dict[str, Any],
    confirmations: dict[str, bool],
    prepared_at: str,
) -> dict[str, Any]:
    if (
        type(confirmations) is not dict
        or set(confirmations) != set(CONFIRMATIONS)
        or any(
            type(value) is not bool or value is not True for value in confirmations.values()
        )
    ):
        _fail("restore_activation_confirmation_required")
    first = recovery_audit.compare(reference, restored)
    current = recovery_audit.compare(restored, live_target)
    if (
        not first["equal_projection"]
        or not current["equal_projection"]
        or first["consistency_issues"] != {"reference": [], "restored": []}
        or current["consistency_issues"] != {"reference": [], "restored": []}
    ):
        _fail("restore_recovery_state_not_reconciled")
    if source_identity.get("system_id") == target_identity.get("system_id"):
        _fail("restore_activation_identity_conflict")
    frozen = freeze_projection(live_target)
    unresolved = len(first["unresolved"]["reference"])
    unsigned = {
        "format": FORMAT,
        "phase": "prepared",
        "prepared_at": prepared_at,
        "activated_at": None,
        "source_root": source_identity["root"],
        "source_device": source_identity["device"],
        "source_inode": source_identity["inode"],
        "source_system_id": source_identity["system_id"],
        "target_root": target_identity["root"],
        "target_device": target_identity["device"],
        "target_inode": target_identity["inode"],
        "target_system_id": target_identity["system_id"],
        "instance_id": reference["instance_id"],
        "source_snapshot_sha256": reference["sha256"],
        "target_snapshot_sha256": restored["sha256"],
        "source_facts_sha256": facts_sha256(reference),
        "target_facts_sha256": facts_sha256(live_target),
        "frozen_facts_sha256": facts_sha256(frozen),
        "comparison_sha256": _digest({"source_restore": first, "restore_live": current}),
        "unresolved_operation_count": unresolved,
        "confirmations": confirmations,
        "provider_calls_performed": False,
        "provider_authorization_granted": False,
        "accounts_frozen_before_normal_run": True,
    }
    unsigned["approval_sha256"] = _approval_digest(unsigned)
    return _seal(unsigned)


def transition(report: dict[str, Any], phase: str, *, activated_at: str | None = None):
    current = validate(report)
    allowed = {"prepared": {"freezing"}, "freezing": {"freezing", "activated"}, "activated": {}}
    if phase not in allowed[current["phase"]]:
        if current["phase"] == phase == "freezing":
            return current
        _fail("restore_activation_phase_rejected")
    updated = dict(current, phase=phase)
    if phase == "activated":
        if type(activated_at) is not str:
            _fail("restore_activation_invalid")
        updated["activated_at"] = activated_at
    return _seal(updated)
