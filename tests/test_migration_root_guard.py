"""Fail-closed startup guard for roots created by cross-schema migration."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from vka_core import migration_receipt
from vka_core.chat_store import ChatRepository
from vka_core.schema_upgrade import load_source_profile, source_profile_sha256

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


def _activated_receipt(
    target: Path,
    receipt: dict,
    *,
    finish_activation=True,
    stop_before_step_four=False,
    legacy_activation_report=False,
) -> str:
    digest = migration_receipt.write_receipt(target, receipt, create=True)
    source = Path(receipt["source_root"])
    local.write_new(
        source / "migration-admission.json",
        {
            "format": 1,
            "source_root": receipt["source_root"],
            "source_device": receipt["source_device"],
            "source_inode": receipt["source_inode"],
            "source_system_id": receipt["source_system_id"],
            "source_config_sha256": receipt["source_config_sha256"],
            "target_root": receipt["target_root"],
            "target_device": receipt["target_device"],
            "target_inode": receipt["target_inode"],
            "target_system_id": "8412345678901234567",
            "state": "closed",
        },
    )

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
    marker_sha256 = local.sha_file(source / "migration-admission.json")["sha256"]
    billing_projection = {
        "accounts": [],
        "months": [],
        "grants": [],
        "operations": [],
        "receipts": [],
    }
    report = {
        "format": "vka-migration-activation-report-v2",
        "status": "ready",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "verified_receipt_sha256": digest,
        "source_root": receipt["source_root"],
        "source_device": receipt["source_device"],
        "source_inode": receipt["source_inode"],
        "source_system_id": receipt["source_system_id"],
        "source_config_sha256": receipt["source_config_sha256"],
        "target_root": receipt["target_root"],
        "target_device": receipt["target_device"],
        "target_inode": receipt["target_inode"],
        "target_system_id": "8412345678901234567",
        "profile_sha256": receipt["profile_sha256"],
        "preflight_report_sha256": receipt["preflight_report_sha256"],
        "backup_manifest_sha256": receipt["backup_manifest_sha256"],
        "backup_dump_sha256": receipt["backup_dump_sha256"],
        "audit_report_sha256": current["audit_report_sha256"],
        "chat_migration_report_sha256": "",
        "billing_projection_sha256": "1" * 64,
        "source_admission_marker_sha256": marker_sha256,
        "database_admission": {"source": "closed", "target": "closed"},
        "billing_projection": local._activation_billing_summary(billing_projection),
        "billing_activation_gates": {
            "dispatching_or_unknown_operations": 0,
            "reserved_month_balances": 0,
            "reserved_grant_balances": 0,
            "provider_calls_performed": False,
            "provider_authorization_granted": False,
        },
        "deletion_projection_sha256": current["source_removals_sha256"],
        "privacy_projection_sha256": current["privacy_projection_sha256"],
        "confirmation": {
            "required_report_sha256": "<report_sha256>",
            "required_target_root": str(target),
            "external_calls_or_supplier_switch": False,
        },
    }
    manifest = ChatRepository.migration_manifest()
    table_projection = {
        name: {"rows": 0, "sha256": hashlib.sha256(b"").hexdigest()}
        for name in local._CHAT_MIGRATION_TABLES
    }
    data_projection = {
        "tables": table_projection,
        "sha256": local._migration_json_sha256(table_projection),
    }
    migration_state = {
        "manifest": manifest,
        "ledger": manifest,
        "function_source_sha256": hashlib.sha256(
            local._chat_migration_function_source().encode("utf-8")
        ).hexdigest(),
        "trigger": {
            "insert": {
                "enabled": "O",
                "events": 5,
                "language": "plpgsql",
                "return_type": "trigger",
                "columns": [],
                "definition": "CREATE TRIGGER chat_response_events_insert AFTER INSERT "
                "ON vka_chat.responses FOR EACH ROW EXECUTE FUNCTION "
                "vka_chat.capture_response_event()",
            },
            "update": {
                "enabled": "O",
                "events": 17,
                "language": "plpgsql",
                "return_type": "trigger",
                "columns": ["state"],
                "definition": "CREATE TRIGGER chat_response_events_update AFTER UPDATE OF "
                "state ON vka_chat.responses FOR EACH ROW WHEN (old.state IS DISTINCT FROM "
                "new.state) EXECUTE FUNCTION vka_chat.capture_response_event()",
            },
        },
        "knowledge_proposals_schema": {"exists": True, "sha256": "e" * 64},
        "data_projection": data_projection,
    }
    chat_report = {
        "format": "vka-chat-migration-audit-v1",
        "status": "verified",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "verified_receipt_sha256": digest,
        "source_root": current["source_root"],
        "source_device": current["source_device"],
        "source_inode": current["source_inode"],
        "source_system_id": current["source_system_id"],
        "source_config_sha256": current["source_config_sha256"],
        "target_root": current["target_root"],
        "target_device": current["target_device"],
        "target_inode": current["target_inode"],
        "target_system_id": current["target_system_id"],
        "profile_sha256": current["profile_sha256"],
        "sql006_audit_sha256": current["audit_report_sha256"],
        "source_admission_marker_sha256": marker_sha256,
        "baseline_ledger": load_source_profile()["migrations"]["vka_chat"],
        "baseline_ledger_sha256": local._migration_json_sha256(
            load_source_profile()["migrations"]["vka_chat"]
        ),
        "migration_state": migration_state,
        "preservation": {
            "before": data_projection,
            "after": data_projection,
            "status": "match",
        },
    }
    chat_raw = local._migration_canonical_bytes(chat_report)
    local._write_private_bytes(target / "migration-chat-audit.json", chat_raw, create=True)
    if legacy_activation_report:
        report["format"] = "vka-migration-activation-report-v1"
        report.pop("chat_migration_report_sha256")
    else:
        report["chat_migration_report_sha256"] = hashlib.sha256(chat_raw).hexdigest()
    report_raw = local._migration_canonical_bytes(report)
    report_sha256 = hashlib.sha256(report_raw).hexdigest()
    local._write_private_bytes(
        target / "migration-activation-report.json", report_raw, create=True
    )
    current = dict(
        current,
        phase="activation_pending",
        activation_report_sha256=report_sha256,
    )
    digest = migration_receipt.write_receipt(target, current, expected_sha256=digest)
    completed_steps = (
        migration_receipt._ACTIVATION_STEPS[:3]
        if stop_before_step_four
        else migration_receipt._ACTIVATION_STEPS[:-1]
    )
    for step in completed_steps:
        precondition_sha256 = "2" * 64
        postcondition_sha256 = "3" * 64
        if step == "target_restore_hold_cleared":
            held_target = _root_config(
                target, "8412345678901234567", restore_hold=True
            )
            held_target[local.MIGRATION_CONFIG_KEY] = digest
            open_target = dict(held_target, restore_hold=False)
            precondition_sha256 = local._activation_admission_fingerprint(
                held_target, False
            )
            postcondition_sha256 = local._activation_admission_fingerprint(
                open_target, True
            )
        intent = {
            "format": 1,
            "step": step,
            "prepared_at": datetime.now(timezone.utc).isoformat(),
            "source_root": current["source_root"],
            "source_device": current["source_device"],
            "source_inode": current["source_inode"],
            "source_system_id": current["source_system_id"],
            "target_root": current["target_root"],
            "target_device": current["target_device"],
            "target_inode": current["target_inode"],
            "target_system_id": current["target_system_id"],
            "report_sha256": report_sha256,
            "precondition_sha256": precondition_sha256,
            "postcondition_sha256": postcondition_sha256,
        }
        intents = {**current["activation_intents"], step: intent}
        current = dict(current, activation_intents=intents)
        digest = migration_receipt.write_receipt(target, current, expected_sha256=digest)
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
    if stop_before_step_four:
        step = "target_restore_hold_cleared"
        held_target = _root_config(target, "8412345678901234567", restore_hold=True)
        held_target[local.MIGRATION_CONFIG_KEY] = digest
        open_target = dict(held_target, restore_hold=False)
        intent = local._activation_intent(
            current,
            step,
            local._activation_admission_fingerprint(held_target, False),
            local._activation_admission_fingerprint(open_target, True),
        )
        current = dict(
            current,
            activation_intents={**current["activation_intents"], step: intent},
        )
        return migration_receipt.write_receipt(target, current, expected_sha256=digest)
    step = "activated_phase_committed"
    intent = {
        "format": 1,
        "step": step,
        "prepared_at": datetime.now(timezone.utc).isoformat(),
        "source_root": current["source_root"],
        "source_device": current["source_device"],
        "source_inode": current["source_inode"],
        "source_system_id": current["source_system_id"],
        "target_root": current["target_root"],
        "target_device": current["target_device"],
        "target_inode": current["target_inode"],
        "target_system_id": current["target_system_id"],
        "report_sha256": report_sha256,
        "precondition_sha256": "2" * 64,
        "postcondition_sha256": "3" * 64,
    }
    current = dict(
        current,
        activation_intents={**current["activation_intents"], step: intent},
    )
    digest = migration_receipt.write_receipt(target, current, expected_sha256=digest)
    if not finish_activation:
        return digest
    current = dict(
        current,
        phase="activated",
        activation_steps={
            **current["activation_steps"],
            "activated_phase_committed": True,
        },
    )
    digest = migration_receipt.write_receipt(target, current, expected_sha256=digest)
    if legacy_activation_report:
        current = dict(
            current,
            format=3,
            legacy_chat_migration_report_sha256=hashlib.sha256(chat_raw).hexdigest(),
        )
        digest = migration_receipt.write_receipt(target, current, expected_sha256=digest)
    return digest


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


def test_activated_source_admission_marker_must_remain_closed(roots):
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
    marker = json.loads((source / "migration-admission.json").read_text())
    marker["state"] = "opening"
    local._write_private_bytes(
        source / "migration-admission.json",
        local._migration_canonical_bytes(marker),
    )

    with pytest.raises(local.LocalError, match="migration_admission_recovery_required"):
        local.config(target)


def test_activated_root_accepts_bound_legacy_activation_report(roots):
    source, target = roots
    local.write_new(
        source / "local.json", _root_config(source, "7412345678901234567", restore_hold=True)
    )
    digest = _activated_receipt(
        target, _receipt(source, target), legacy_activation_report=True
    )
    local.write_new(
        target / "local.json",
        {
            **_root_config(target, "8412345678901234567", restore_hold=False),
            local.MIGRATION_CONFIG_KEY: digest,
        },
    )

    assert local.config(target)[local.MIGRATION_CONFIG_KEY] == digest


@pytest.mark.parametrize("report_state", ["missing", "tampered"])
def test_activated_root_requires_intact_activation_report(roots, report_state):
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
    report_path = target / "migration-activation-report.json"
    if report_state == "missing":
        report_path.unlink()
    else:
        report_path.write_bytes(report_path.read_bytes() + b" ")

    with pytest.raises(local.LocalError, match="migration_root_state_invalid"):
        local.config(target)


@pytest.mark.parametrize("supplied_digest", [None, "0" * 64])
def test_migrated_run_requires_current_receipt_digest_before_startup(
    roots, monkeypatch, supplied_digest
):
    from types import SimpleNamespace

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
    monkeypatch.setattr(
        local,
        "validate_inputs",
        lambda *_args, **_kwargs: pytest.fail("startup dependencies must not be touched"),
    )

    with pytest.raises(local.LocalError, match="migration_receipt_confirmation_mismatch"):
        local.serve(
            SimpleNamespace(
                root=target,
                review_only=False,
                migration_receipt_sha256=supplied_digest,
            )
        )


def test_normal_root_rejects_unexpected_migration_run_digest(roots, monkeypatch):
    from types import SimpleNamespace

    _source, target = roots
    local.write_new(
        target / "local.json", _root_config(target, "8412345678901234567", restore_hold=False)
    )
    monkeypatch.setattr(
        local,
        "validate_inputs",
        lambda *_args, **_kwargs: pytest.fail("startup dependencies must not be touched"),
    )

    with pytest.raises(local.LocalError, match="migration_receipt_unexpected"):
        local.serve(
            SimpleNamespace(
                root=target,
                review_only=False,
                migration_receipt_sha256="1" * 64,
            )
        )


def test_first_normal_start_timestamp_is_written_once(roots):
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

    first_config = local._record_migration_service_started(target, local.config(target))
    first_receipt, _ = migration_receipt.read_receipt(target)
    first_time = first_receipt["service_started_at"]
    second_config = local._record_migration_service_started(target, first_config)
    second_receipt, _ = migration_receipt.read_receipt(target)

    assert first_time is not None
    assert second_receipt["service_started_at"] == first_time
    assert second_config[local.MIGRATION_CONFIG_KEY] != digest


@pytest.mark.parametrize("failure_point", ["before_receipt", "after_receipt"])
def test_final_activation_commit_intent_recovers_after_crash(
    roots, monkeypatch, failure_point
):
    from vka_core import migration_receipt as receipt_module

    source, target = roots
    local.write_new(
        source / "local.json", _root_config(source, "7412345678901234567", restore_hold=True)
    )
    digest = _activated_receipt(target, _receipt(source, target), finish_activation=False)
    local.write_new(
        target / "local.json",
        {
            **_root_config(target, "8412345678901234567", restore_hold=False),
            local.MIGRATION_CONFIG_KEY: digest,
        },
    )
    pending, digest = migration_receipt.read_receipt(target)
    next_steps = dict(pending["activation_steps"], activated_phase_committed=True)
    activated = dict(pending, phase="activated", activation_steps=next_steps)

    if failure_point == "before_receipt":
        original_write = receipt_module.write_receipt

        def fail_once(*_args, **_kwargs):
            raise OSError("simulated interruption before final activation receipt")

        monkeypatch.setattr(receipt_module, "write_receipt", fail_once)
    else:
        original_update = local.update_config

        def fail_once(*_args, **_kwargs):
            raise OSError("simulated interruption after final activation receipt")

        monkeypatch.setattr(local, "update_config", fail_once)

    with pytest.raises(OSError):
        local._write_migration_receipt_and_config(target, activated, digest)

    if failure_point == "before_receipt":
        monkeypatch.setattr(receipt_module, "write_receipt", original_write)
    else:
        monkeypatch.setattr(local, "update_config", original_update)

    recovered, recovered_digest = local._resolve_migration_receipt_update(target)
    config = json.loads((target / "local.json").read_text())
    expected_phase = "activation_pending" if failure_point == "before_receipt" else "activated"
    assert recovered["phase"] == expected_phase
    assert config["restore_hold"] is False
    assert config[local.MIGRATION_CONFIG_KEY] == recovered_digest
    assert not (target / "migration-state-update.json").exists()

    if failure_point == "before_receipt":
        completed_digest = local._write_migration_receipt_and_config(
            target, activated, recovered_digest
        )
        completed, final_digest = migration_receipt.read_receipt(target)
        assert completed["phase"] == "activated"
        assert completed_digest == final_digest


def test_run_cli_parses_migration_receipt_digest(monkeypatch, capsys):
    captured = {}

    def operation(args):
        captured["root"] = str(args.root)
        captured["digest"] = args.migration_receipt_sha256
        return {"status": "stopped", "migration_receipt_sha256": args.migration_receipt_sha256}

    monkeypatch.setattr(local, "serve", operation)
    monkeypatch.setattr(local.os, "umask", lambda _value: None)
    monkeypatch.setattr(local.os, "environ", dict(local.os.environ))
    digest = "a" * 64

    assert (
        local.main(
            [
                "run",
                "--root",
                "/tmp/migrated-root",
                "--migration-receipt-sha256",
                digest,
            ]
        )
        == 0
    )
    assert captured == {"root": "/tmp/migrated-root", "digest": digest}
    assert json.loads(capsys.readouterr().out)["migration_receipt_sha256"] == digest


def test_step_four_config_drift_persists_manual_recovery_marker(roots):
    source, target = roots
    local.write_new(
        source / "local.json", _root_config(source, "7412345678901234567", restore_hold=True)
    )
    digest = _activated_receipt(
        target,
        _receipt(source, target),
        finish_activation=False,
        stop_before_step_four=True,
    )
    drifted_config = {
        **_root_config(target, "8412345678901234567", restore_hold=False),
        local.MIGRATION_CONFIG_KEY: digest,
    }
    drifted_config["api_port"] += 1
    local.write_new(target / "local.json", drifted_config)
    pending, digest = migration_receipt.read_receipt(target)
    assert pending["activation_intents"]["target_restore_hold_cleared"] is not None
    assert pending["activation_steps"]["target_restore_hold_cleared"] is False

    with pytest.raises(local.LocalError, match="migration_activation_target_changed"):
        local._run_activation_step_four(target, pending, digest)

    recovered, recovered_digest = migration_receipt.read_receipt(target)
    persisted = json.loads((target / "local.json").read_text())
    assert recovered["phase"] == "activation_pending"
    assert recovered["manual_recovery_required"] is True
    assert recovered["activation_steps"]["target_restore_hold_cleared"] is False
    assert persisted["restore_hold"] is False
    assert persisted[local.MIGRATION_CONFIG_KEY] == recovered_digest
    with pytest.raises(local.LocalError, match="migration_root_not_activated"):
        local.config(target)


def test_step_four_rejects_open_database_while_target_config_is_held(roots, monkeypatch):
    source, target = roots
    local.write_new(
        source / "local.json", _root_config(source, "7412345678901234567", restore_hold=True)
    )
    digest = _activated_receipt(
        target,
        _receipt(source, target),
        finish_activation=False,
        stop_before_step_four=True,
    )
    target_config = _root_config(target, "8412345678901234567", restore_hold=True)
    target_config[local.MIGRATION_CONFIG_KEY] = digest
    local.write_new(target / "local.json", target_config)
    pending, digest = migration_receipt.read_receipt(target)
    monkeypatch.setattr(
        local,
        "_migration_root_database",
        lambda *_args, **_kwargs: nullcontext((None, True)),
    )

    with pytest.raises(local.LocalError, match="migration_activation_recovery_required"):
        local._run_activation_step_four(target, pending, digest)

    recovered, recovered_digest = migration_receipt.read_receipt(target)
    config = json.loads((target / "local.json").read_text())
    assert recovered["manual_recovery_required"] is True
    assert recovered["activation_steps"]["target_restore_hold_cleared"] is False
    assert config["restore_hold"] is True
    assert config[local.MIGRATION_CONFIG_KEY] == recovered_digest


@pytest.mark.parametrize("invalid_restore_hold", [None, 0])
def test_manual_recovery_write_requires_boolean_false(roots, invalid_restore_hold):
    source, target = roots
    local.write_new(
        source / "local.json", _root_config(source, "7412345678901234567", restore_hold=True)
    )
    digest = _activated_receipt(
        target,
        _receipt(source, target),
        finish_activation=False,
        stop_before_step_four=True,
    )
    target_config = {
        **_root_config(target, "8412345678901234567", restore_hold=True),
        local.MIGRATION_CONFIG_KEY: digest,
    }
    target_config["restore_hold"] = invalid_restore_hold
    local.write_new(target / "local.json", target_config)
    pending, digest = migration_receipt.read_receipt(target)

    with pytest.raises(local.LocalError, match="migration_receipt_config_mismatch"):
        local._activation_manual_recovery(target, pending, digest)

    unchanged, unchanged_digest = migration_receipt.read_receipt(target)
    assert unchanged["manual_recovery_required"] is False
    assert unchanged_digest == digest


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
