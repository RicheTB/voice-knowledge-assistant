"""Fail-closed startup guard for roots created by cross-schema migration."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from vka_core import migration_receipt
from vka_core.schema_upgrade import source_profile_sha256

SPEC = importlib.util.spec_from_file_location(
    "local_mvp", Path(__file__).parents[1] / "scripts/local_mvp.py"
)
local = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(local)


def _root_config(root: Path, system_id: str, *, restore_hold: bool) -> dict:
    return {
        "format": 3,
        "uid": os.getuid(),
        "root": str(root),
        "pg_bin": "/synthetic/pg/bin",
        "redis_bin": "/synthetic/redis",
        "web_dist": "/synthetic/web",
        "model_root": "/synthetic/model",
        "assets": "/synthetic/assets.json",
        "api_port": 54321,
        "system_id": system_id,
        "restore_hold": restore_hold,
        "ready": True,
        "pg_config": {},
        "prerequisites": {},
    }


def _receipt(source: Path, target: Path) -> dict:
    source_stat, target_stat = source.stat(), target.stat()
    return migration_receipt.new_receipt(
        source={
            "root": str(source),
            "device": source_stat.st_dev,
            "inode": source_stat.st_ino,
            "system_id": "7412345678901234567",
            "config_sha256": hashlib.sha256((source / "local.json").read_bytes()).hexdigest(),
        },
        target={
            "root": str(target),
            "device": target_stat.st_dev,
            "inode": target_stat.st_ino,
            "system_id": None,
        },
        profile_sha256="2" * 64,
        preflight_report_sha256="3" * 64,
        backup_binding_sha256="4" * 64,
        backup_manifest_sha256="5" * 64,
        backup_dump_sha256="6" * 64,
        backup_dump_bytes=1,
        created_at=datetime.now(timezone.utc).isoformat(),
    )


def _activated_receipt(target: Path, receipt: dict) -> str:
    digest = migration_receipt.write_receipt(target, receipt, create=True)
    source = Path(receipt["source_root"])

    bound = dict(
        receipt,
        target_system_id="8412345678901234567",
        source_snapshot_sha256="7" * 64,
        target_snapshot_sha256="8" * 64,
        comparison_report_sha256="9" * 64,
        source_inventory_sha256="a" * 64,
        target_inventory_sha256="b" * 64,
    )
    digest = migration_receipt.write_receipt(target, bound, expected_sha256=digest)
    current = bound
    for phase in ("restored", "migrating"):
        current = dict(current, phase=phase)
        digest = migration_receipt.write_receipt(target, current, expected_sha256=digest)
    current = dict(
        current,
        phase="verified",
        billing_projection_sha256="c" * 64,
        source_removals_sha256="d" * 64,
        privacy_projection_sha256="e" * 64,
        backup_cleanup_sha256="f" * 64,
        audit_report_sha256="0" * 64,
    )
    digest = migration_receipt.write_receipt(target, current, expected_sha256=digest)
    current = dict(current, phase="activation_pending")
    digest = migration_receipt.write_receipt(target, current, expected_sha256=digest)
    for step in migration_receipt._ACTIVATION_STEPS[:-1]:
        updates = {
            **current["activation_steps"],
            step: True,
        }
        held_config_digest = current["source_held_config_sha256"]
        if step == "source_restore_hold_set":
            held_config_digest = hashlib.sha256((source / "local.json").read_bytes()).hexdigest()
        current = dict(
            current,
            activation_steps=updates,
            source_held_config_sha256=held_config_digest,
        )
        digest = migration_receipt.write_receipt(target, current, expected_sha256=digest)
    current = dict(
        current,
        phase="activated",
        activation_steps={
            **current["activation_steps"],
            "activated_phase_committed": True,
        },
    )
    return migration_receipt.write_receipt(target, current, expected_sha256=digest)


@pytest.fixture
def roots(tmp_path):
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    source.chmod(0o700)
    target.chmod(0o700)
    return source, target


def test_one_sided_migration_marker_blocks_startup(roots):
    _, target = roots
    config = _root_config(target, "8412345678901234567", restore_hold=False)
    config[local.MIGRATION_CONFIG_KEY] = "a" * 64
    local.write_new(target / "local.json", config)

    with pytest.raises(local.LocalError, match="migration_root_state_binding_invalid"):
        local.config(target)


def test_source_root_with_migration_admission_marker_blocks_startup(roots):
    source, _ = roots
    local.write_new(
        source / "local.json", _root_config(source, "7412345678901234567", restore_hold=False)
    )
    local.write_new(
        source / "migration-admission.json",
        {"format": 1, "state": "closing", "target_root": "/synthetic/target"},
    )

    with pytest.raises(local.LocalError, match="migration_admission_recovery_required"):
        local.config(source)


def test_empty_reserved_target_cleanup_removes_only_the_captured_root(tmp_path):
    root = tmp_path / "reserved"
    root.mkdir(mode=0o700)
    root.chmod(0o700)
    identity = root.stat()
    with local.locked(root):
        pass

    local._remove_empty_migration_reservation(root, identity)

    assert not root.exists()


def test_reserved_target_cleanup_preserves_nonempty_roots(tmp_path):
    root = tmp_path / "reserved"
    root.mkdir(mode=0o700)
    root.chmod(0o700)
    identity = root.stat()
    with local.locked(root):
        pass
    (root / "evidence.json").write_text("keep")

    local._remove_empty_migration_reservation(root, identity)

    assert (root / "evidence.json").read_text() == "keep"


def test_unactivated_receipt_blocks_even_review_only_startup(roots):
    source, target = roots
    local.write_new(
        source / "local.json", _root_config(source, "7412345678901234567", restore_hold=True)
    )
    receipt = _receipt(source, target)
    digest = migration_receipt.write_receipt(target, receipt, create=True)
    target_config = _root_config(target, "8412345678901234567", restore_hold=False)
    target_config[local.MIGRATION_CONFIG_KEY] = digest
    local.write_new(target / "local.json", target_config)

    with pytest.raises(local.LocalError, match="migration_root_not_activated"):
        local.config(target)


def test_activated_receipt_and_held_source_allow_config_read(roots):
    source, target = roots
    local.write_new(
        source / "local.json", _root_config(source, "7412345678901234567", restore_hold=True)
    )
    receipt = _receipt(source, target)
    digest = _activated_receipt(target, receipt)
    target_config = _root_config(target, "8412345678901234567", restore_hold=False)
    target_config[local.MIGRATION_CONFIG_KEY] = digest
    local.write_new(target / "local.json", target_config)

    assert local.config(target)["system_id"] == "8412345678901234567"

    with local.locked_stack(target):
        with pytest.raises(local.LocalError, match="stack_is_busy"):
            with local.locked(source):
                pytest.fail("migration source lock was not held")


def test_source_config_change_after_activation_blocks_target_startup(roots):
    source, target = roots
    local.write_new(
        source / "local.json", _root_config(source, "7412345678901234567", restore_hold=True)
    )
    digest = _activated_receipt(target, _receipt(source, target))
    local.write_new(
        target / "local.json",
        {
            **_root_config(target, "8412345678901234567", restore_hold=False),
            local.MIGRATION_CONFIG_KEY: digest,
        },
    )
    source_config = json.loads((source / "local.json").read_text())
    source_config["api_port"] += 1
    local.update_config(source, source_config)

    with pytest.raises(local.LocalError, match="migration_root_not_activated"):
        local.config(target)


def test_deleted_receipt_cannot_be_bypassed_by_clearing_only_one_marker(roots):
    source, target = roots
    local.write_new(
        source / "local.json", _root_config(source, "7412345678901234567", restore_hold=True)
    )
    receipt = _receipt(source, target)
    digest = migration_receipt.write_receipt(target, receipt, create=True)
    target_config = _root_config(target, "8412345678901234567", restore_hold=False)
    target_config[local.MIGRATION_CONFIG_KEY] = digest
    local.write_new(target / "local.json", target_config)
    (target / "migration-state.json").unlink()

    with pytest.raises(local.LocalError, match="migration_root_state_binding_invalid"):
        local.config(target)


def test_binding_report_validator_checks_manifest_privacy_and_cleanup_bindings():
    checked_at = datetime.now(timezone.utc)
    created = (checked_at - timedelta(minutes=1)).isoformat()
    checked = checked_at.isoformat()
    source = {
        "root": "/synthetic/source",
        "device": 1,
        "inode": 2,
        "system_id": "7412345678901234567",
        "local_config_sha256": "1" * 64,
    }
    manifests = []
    manifest = {
        "package_version": "0.37.0",
        "created_at": created,
        "snapshot_at": created,
        "inventory": {"__catalog__": {"format": 1}},
    }
    inputs = {
        "manifest": manifest,
        "manifest_sha256": "2" * 64,
        "dump_digest": {"sha256": "3" * 64, "bytes": 100},
        "preflight_bytes": b"synthetic-preflight",
    }
    removal_projection = {
        "format": "vka-source-removals-v1",
        "instance_id": "00000000-0000-4000-8000-000000000001",
        "source_system_id": source["system_id"],
        "backup_manifest_sha256": inputs["manifest_sha256"],
        "backup_dump_sha256": inputs["dump_digest"]["sha256"],
        "rows": [],
        "projection_sha256": "4" * 64,
    }
    report = {
        "format": "vka-source-backup-binding-v1",
        "status": "source_backup_bound",
        "checked_at": checked,
        "source": source,
        "profile_sha256": source_profile_sha256(),
        "preflight_report_sha256": hashlib.sha256(inputs["preflight_bytes"]).hexdigest(),
        "backup": {
            "manifest_sha256": inputs["manifest_sha256"],
            "dump_sha256": inputs["dump_digest"]["sha256"],
            "dump_bytes": inputs["dump_digest"]["bytes"],
            "package_version": manifest["package_version"],
            "snapshot_at": manifest["snapshot_at"],
            "inventory_sha256": local._inventory_sha256(manifest["inventory"]),
            "inventory_verified": True,
            "catalog": manifest["inventory"]["__catalog__"],
        },
        "privacy_projection": {
            "report_sha256": "5" * 64,
            "projection_sha256": local._inventory_sha256(manifests),
            "topic_count": 0,
        },
        "recovery_projection_sha256": "6" * 64,
        "source_removals": removal_projection,
        "privacy_manifests": manifests,
        "backup_cleanup": {
            "status": "not_required",
            "raw_sha256": None,
            "canonical_sha256": None,
            "topic_count": 0,
            "copy_count": 0,
        },
        "cleanup_file_sha256": None,
    }
    raw = json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    inputs["manifest_sha256"] = "2" * 64

    validated, digest = local._validate_migration_binding_report(
        inputs, source, raw, hashlib.sha256(raw).hexdigest()
    )

    assert validated == report
    assert digest == hashlib.sha256(raw).hexdigest()

    report["backup_cleanup"]["copy_count"] = 1
    invalid_raw = json.dumps(report, sort_keys=True, separators=(",", ":")).encode()
    with pytest.raises(local.LocalError, match="migration_binding_report_mismatch"):
        local._validate_migration_binding_report(
            inputs, source, invalid_raw, hashlib.sha256(invalid_raw).hexdigest()
        )
