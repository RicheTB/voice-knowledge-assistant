"""Synthetic tests for durable, identity-bound migration receipts."""

import copy
import os
from datetime import datetime, timezone

import pytest
from vka_core import migration_receipt


@pytest.fixture
def roots(tmp_path):
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    source.chmod(0o700)
    target.chmod(0o700)
    source_stat, target_stat = source.stat(), target.stat()
    source_identity = {
        "root": str(source),
        "device": source_stat.st_dev,
        "inode": source_stat.st_ino,
        "system_id": "7412345678901234567",
        "config_sha256": "1" * 64,
    }
    target_identity = {
        "root": str(target),
        "device": target_stat.st_dev,
        "inode": target_stat.st_ino,
        "system_id": None,
    }
    receipt = migration_receipt.new_receipt(
        source=source_identity,
        target=target_identity,
        profile_sha256="2" * 64,
        preflight_report_sha256="3" * 64,
        backup_binding_sha256="4" * 64,
        backup_manifest_sha256="5" * 64,
        backup_dump_sha256="6" * 64,
        backup_dump_bytes=1,
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    return source, target, receipt


def test_initial_receipt_is_private_canonical_and_create_only(roots):
    _, target, receipt = roots

    digest = migration_receipt.write_receipt(target, receipt, create=True)
    loaded, read_digest = migration_receipt.read_receipt(target)

    assert digest == read_digest
    assert loaded == receipt
    assert (target / "migration-state.json").stat().st_mode & 0o777 == 0o600
    with pytest.raises(migration_receipt.MigrationReceiptError, match="migration_receipt_exists"):
        migration_receipt.write_receipt(target, receipt, create=True)


def test_receipt_transitions_bind_target_identity_and_comparison_digests(roots):
    _, target, receipt = roots
    digest = migration_receipt.write_receipt(target, receipt, create=True)

    initialized = copy.deepcopy(receipt)
    initialized["target_system_id"] = "8412345678901234567"
    digest = migration_receipt.write_receipt(target, initialized, expected_sha256=digest)

    restored = copy.deepcopy(initialized)
    restored["phase"] = "restored"
    restored["source_snapshot_sha256"] = "7" * 64
    restored["target_snapshot_sha256"] = "8" * 64
    restored["comparison_report_sha256"] = "9" * 64
    restored["source_inventory_sha256"] = "a" * 64
    restored["target_inventory_sha256"] = "b" * 64
    migration_receipt.write_receipt(target, restored, expected_sha256=digest)

    assert migration_receipt.read_receipt(target)[0] == restored


def test_receipt_rejects_skipped_phase_identity_drift_and_stale_write(roots):
    _, target, receipt = roots
    digest = migration_receipt.write_receipt(target, receipt, create=True)

    skipped = copy.deepcopy(receipt)
    skipped["phase"] = "migrating"
    skipped["target_system_id"] = "8412345678901234567"
    skipped["source_snapshot_sha256"] = "7" * 64
    skipped["target_snapshot_sha256"] = "8" * 64
    skipped["comparison_report_sha256"] = "9" * 64
    skipped["source_inventory_sha256"] = "a" * 64
    skipped["target_inventory_sha256"] = "b" * 64
    with pytest.raises(
        migration_receipt.MigrationReceiptError, match="migration_receipt_transition_invalid"
    ):
        migration_receipt.write_receipt(target, skipped, expected_sha256=digest)

    changed = copy.deepcopy(receipt)
    changed["source_system_id"] = "9412345678901234567"
    with pytest.raises(
        migration_receipt.MigrationReceiptError, match="migration_receipt_identity_changed"
    ):
        migration_receipt.write_receipt(target, changed, expected_sha256=digest)

    with pytest.raises(
        migration_receipt.MigrationReceiptError, match="migration_receipt_stale_write"
    ):
        migration_receipt.write_receipt(target, receipt, expected_sha256="0" * 64)


def test_activation_steps_cannot_be_pre_recorded_before_activation_pending(roots):
    _, target, receipt = roots
    digest = migration_receipt.write_receipt(target, receipt, create=True)
    premature = copy.deepcopy(receipt)
    premature["activation_steps"]["source_config_backup_saved"] = True

    with pytest.raises(
        migration_receipt.MigrationReceiptError, match="migration_receipt_invalid"
    ):
        migration_receipt.write_receipt(target, premature, expected_sha256=digest)


def test_failed_phase_is_terminal_and_requires_reason_and_timestamp(roots):
    _, target, receipt = roots
    digest = migration_receipt.write_receipt(target, receipt, create=True)
    failed = copy.deepcopy(receipt)
    failed.update(
        phase="failed",
        target_system_id="8412345678901234567",
        failure_reason="interrupted",
        failed_at=datetime.now(timezone.utc).isoformat(),
    )
    digest = migration_receipt.write_receipt(target, failed, expected_sha256=digest)

    restored = copy.deepcopy(failed)
    restored.update(
        phase="restored",
        failure_reason=None,
        failed_at=None,
        source_snapshot_sha256="7" * 64,
        target_snapshot_sha256="8" * 64,
        comparison_report_sha256="9" * 64,
        source_inventory_sha256="a" * 64,
        target_inventory_sha256="b" * 64,
    )
    with pytest.raises(
        migration_receipt.MigrationReceiptError, match="migration_receipt_transition_invalid"
    ):
        migration_receipt.write_receipt(target, restored, expected_sha256=digest)


def test_failure_before_target_initdb_keeps_target_system_id_unbound(roots):
    _, target, receipt = roots
    digest = migration_receipt.write_receipt(target, receipt, create=True)
    failed = copy.deepcopy(receipt)
    failed.update(
        phase="failed",
        failure_reason="preflight_failed",
        failed_at=datetime.now(timezone.utc).isoformat(),
    )

    migration_receipt.write_receipt(target, failed, expected_sha256=digest)

    assert migration_receipt.read_receipt(target)[0]["target_system_id"] is None


def test_receipt_detects_noncanonical_duplicate_keys_and_replaced_root(roots):
    _, target, receipt = roots
    migration_receipt.write_receipt(target, receipt, create=True)
    path = target / "migration-state.json"
    path.write_text('{"format":1,"format":1}')
    path.chmod(0o600)
    with pytest.raises(migration_receipt.MigrationReceiptError, match="migration_receipt_invalid"):
        migration_receipt.read_receipt(target)

    path.unlink()
    migration_receipt.write_receipt(target, receipt, create=True)
    migration_receipt.assert_root_identity(receipt, "target", target)
    moved = target.with_name("target-old")
    target.rename(moved)
    target.mkdir(mode=0o700)
    with pytest.raises(
        migration_receipt.MigrationReceiptError,
        match="migration_receipt_root_identity_mismatch",
    ):
        migration_receipt.assert_root_identity(receipt, "target", target)


def test_receipt_rejects_activation_phase_without_all_steps(roots):
    _, _, receipt = roots
    activated = copy.deepcopy(receipt)
    activated["phase"] = "activated"
    activated["target_system_id"] = "8412345678901234567"

    with pytest.raises(migration_receipt.MigrationReceiptError, match="migration_receipt_invalid"):
        migration_receipt.validate_receipt(activated)


def test_legacy_v1_receipt_remains_readable_and_can_upgrade_for_activation(roots):
    _, _, receipt = roots
    legacy = copy.deepcopy(receipt)
    legacy["format"] = 1
    legacy.pop("activation_report_sha256")
    legacy.pop("activation_intents")
    assert migration_receipt.validate_receipt(legacy) == legacy

    verified = copy.deepcopy(legacy)
    verified.update(
        phase="verified",
        target_system_id="8412345678901234567",
        source_snapshot_sha256="7" * 64,
        target_snapshot_sha256="8" * 64,
        comparison_report_sha256="9" * 64,
        source_inventory_sha256="a" * 64,
        target_inventory_sha256="b" * 64,
        billing_projection_sha256="c" * 64,
        source_removals_sha256="d" * 64,
        privacy_projection_sha256="e" * 64,
        backup_cleanup_sha256="f" * 64,
        audit_report_sha256="0" * 64,
    )
    pending = copy.deepcopy(verified)
    pending.update(
        format=2,
        phase="activation_pending",
        activation_report_sha256="1" * 64,
        activation_intents={step: None for step in migration_receipt._ACTIVATION_STEPS},
    )

    migration_receipt.validate_receipt(pending)
    migration_receipt._validate_transition(verified, pending)

    legacy_pending = dict(
        pending,
        format=3,
        legacy_chat_migration_report_sha256="2" * 64,
    )
    migration_receipt.validate_receipt(legacy_pending)
    migration_receipt._validate_transition(pending, legacy_pending)
    bound_pending = dict(
        pending,
        format=4,
        legacy_chat_migration_report_sha256="2" * 64,
        legacy_chat_migration_verified_receipt_sha256="5" * 64,
    )
    migration_receipt.validate_receipt(bound_pending)
    migration_receipt._validate_transition(pending, bound_pending)
    changed_bound_receipt = dict(
        bound_pending, legacy_chat_migration_verified_receipt_sha256="6" * 64
    )
    with pytest.raises(
        migration_receipt.MigrationReceiptError,
        match="migration_receipt_transition_invalid",
    ):
        migration_receipt._validate_transition(bound_pending, changed_bound_receipt)
    changed_phase = dict(legacy_pending, phase="activated")
    with pytest.raises(
        migration_receipt.MigrationReceiptError,
        match="migration_receipt_transition_invalid",
    ):
        migration_receipt._validate_transition(pending, changed_phase)
    changed_identity = dict(legacy_pending, source_config_sha256="3" * 64)
    with pytest.raises(
        migration_receipt.MigrationReceiptError,
        match="migration_receipt_transition_invalid",
    ):
        migration_receipt._validate_transition(pending, changed_identity)

    first_step = migration_receipt._ACTIVATION_STEPS[0]
    first_intent = {
        "format": 1,
        "step": first_step,
        "prepared_at": datetime.now(timezone.utc).isoformat(),
        "source_root": legacy_pending["source_root"],
        "source_device": legacy_pending["source_device"],
        "source_inode": legacy_pending["source_inode"],
        "source_system_id": legacy_pending["source_system_id"],
        "target_root": legacy_pending["target_root"],
        "target_device": legacy_pending["target_device"],
        "target_inode": legacy_pending["target_inode"],
        "target_system_id": legacy_pending["target_system_id"],
        "report_sha256": legacy_pending["activation_report_sha256"],
        "precondition_sha256": "3" * 64,
        "postcondition_sha256": "4" * 64,
    }
    intent_receipt = dict(
        legacy_pending,
        activation_intents={
            **legacy_pending["activation_intents"],
            first_step: first_intent,
        },
    )
    migration_receipt._validate_transition(legacy_pending, intent_receipt)
    completed_receipt = dict(
        intent_receipt,
        activation_steps={**intent_receipt["activation_steps"], first_step: True},
    )
    migration_receipt._validate_transition(intent_receipt, completed_receipt)
    assert migration_receipt.validate_receipt(completed_receipt) == completed_receipt

    step = migration_receipt._ACTIVATION_STEPS[0]
    intent = {
        "format": 1,
        "step": step,
        "prepared_at": datetime.now(timezone.utc).isoformat(),
        "source_root": pending["source_root"],
        "source_device": pending["source_device"],
        "source_inode": pending["source_inode"],
        "source_system_id": pending["source_system_id"],
        "target_root": pending["target_root"],
        "target_device": pending["target_device"],
        "target_inode": pending["target_inode"],
        "target_system_id": pending["target_system_id"],
        "report_sha256": pending["activation_report_sha256"],
        "precondition_sha256": "2" * 64,
        "postcondition_sha256": "3" * 64,
    }
    first_pending_with_intent = copy.deepcopy(pending)
    first_pending_with_intent["activation_intents"][step] = intent
    migration_receipt.validate_receipt(first_pending_with_intent)
    with pytest.raises(
        migration_receipt.MigrationReceiptError,
        match="migration_receipt_transition_invalid",
    ):
        migration_receipt._validate_transition(verified, first_pending_with_intent)

    stored_intent = copy.deepcopy(pending)
    stored_intent["activation_intents"][step] = intent
    migration_receipt._validate_transition(pending, stored_intent)
    completed_without_prior_intent = copy.deepcopy(pending)
    completed_without_prior_intent["activation_steps"][step] = True
    completed_without_prior_intent["activation_intents"][step] = intent
    with pytest.raises(
        migration_receipt.MigrationReceiptError,
        match="migration_receipt_transition_invalid",
    ):
        migration_receipt._validate_transition(pending, completed_without_prior_intent)
    completed = copy.deepcopy(stored_intent)
    completed["activation_steps"][step] = True
    migration_receipt._validate_transition(stored_intent, completed)


def test_activation_intent_is_root_report_and_step_bound(roots):
    _, _, receipt = roots
    pending = copy.deepcopy(receipt)
    pending.update(
        format=2,
        phase="activation_pending",
        target_system_id="8412345678901234567",
        source_snapshot_sha256="7" * 64,
        target_snapshot_sha256="8" * 64,
        comparison_report_sha256="9" * 64,
        source_inventory_sha256="a" * 64,
        target_inventory_sha256="b" * 64,
        billing_projection_sha256="c" * 64,
        source_removals_sha256="d" * 64,
        privacy_projection_sha256="e" * 64,
        backup_cleanup_sha256="f" * 64,
        audit_report_sha256="0" * 64,
        activation_report_sha256="1" * 64,
        activation_intents={step: None for step in migration_receipt._ACTIVATION_STEPS},
    )
    step = migration_receipt._ACTIVATION_STEPS[0]
    pending["activation_intents"][step] = {
        "format": 1,
        "step": step,
        "prepared_at": datetime.now(timezone.utc).isoformat(),
        "source_root": pending["source_root"],
        "source_device": pending["source_device"],
        "source_inode": pending["source_inode"],
        "source_system_id": pending["source_system_id"],
        "target_root": pending["target_root"],
        "target_device": pending["target_device"],
        "target_inode": pending["target_inode"],
        "target_system_id": pending["target_system_id"],
        "report_sha256": pending["activation_report_sha256"],
        "precondition_sha256": "2" * 64,
        "postcondition_sha256": "3" * 64,
    }
    migration_receipt.validate_receipt(pending)

    wrong_step = copy.deepcopy(pending)
    wrong_step["activation_intents"][step]["step"] = migration_receipt._ACTIVATION_STEPS[1]
    with pytest.raises(migration_receipt.MigrationReceiptError, match="migration_receipt_invalid"):
        migration_receipt.validate_receipt(wrong_step)


def test_activated_receipt_can_record_manual_recovery_requirement(roots):
    _, _, receipt = roots
    activated = copy.deepcopy(receipt)
    activated.update(
        phase="activated",
        target_system_id="8412345678901234567",
        source_held_config_sha256="1" * 64,
        manual_recovery_required=True,
        source_snapshot_sha256="7" * 64,
        target_snapshot_sha256="8" * 64,
        comparison_report_sha256="9" * 64,
        source_inventory_sha256="a" * 64,
        target_inventory_sha256="b" * 64,
        billing_projection_sha256="c" * 64,
        source_removals_sha256="d" * 64,
        privacy_projection_sha256="e" * 64,
        backup_cleanup_sha256="f" * 64,
        audit_report_sha256="0" * 64,
        activation_report_sha256="6" * 64,
        activation_steps={step: True for step in migration_receipt._ACTIVATION_STEPS},
        activation_intents={
            step: {
                "format": 1,
                "step": step,
                "prepared_at": datetime.now(timezone.utc).isoformat(),
                "source_root": receipt["source_root"],
                "source_device": receipt["source_device"],
                "source_inode": receipt["source_inode"],
                "source_system_id": receipt["source_system_id"],
                "target_root": receipt["target_root"],
                "target_device": receipt["target_device"],
                "target_inode": receipt["target_inode"],
                "target_system_id": "8412345678901234567",
                "report_sha256": "6" * 64,
                "precondition_sha256": "2" * 64,
                "postcondition_sha256": "3" * 64,
            }
            for step in migration_receipt._ACTIVATION_STEPS
        },
    )

    assert migration_receipt.validate_receipt(activated)["manual_recovery_required"] is True


def test_receipt_directory_is_fsynced_after_publication(roots, monkeypatch):
    _, target, receipt = roots
    calls = []
    original_fsync = os.fsync

    def record_fsync(fd):
        calls.append(fd)
        original_fsync(fd)

    monkeypatch.setattr(migration_receipt.os, "fsync", record_fsync)
    migration_receipt.write_receipt(target, receipt, create=True)

    assert len(calls) >= 2
