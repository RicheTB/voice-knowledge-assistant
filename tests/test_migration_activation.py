"""Focused coverage for DEV-042 E activation projection and guard helpers."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import stat
from datetime import datetime, timezone
from pathlib import Path

import pytest
from vka_core import migration_receipt

SPEC = importlib.util.spec_from_file_location(
    "local_mvp", Path(__file__).parents[1] / "scripts/local_mvp.py"
)
local = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(local)


class _Cursor:
    def __init__(self, rows):
        self.rows = list(rows)

    def fetchmany(self, size):
        batch, self.rows = self.rows[:size], self.rows[size:]
        return [(row,) for row in batch]


class _ProjectionConnection:
    def __init__(self, projection):
        self.projection = projection

    def execute(self, query):
        table = query.split("FROM ", 1)[1].split(" AS ", 1)[0]
        name = table.rsplit(".", 1)[1]
        return _Cursor(self.projection[name])


@pytest.fixture
def billing_projection():
    return {
        "accounts": [
            {
                "owner_id": "owner-a",
                "version": 3,
                "monthly_limit_microusd": 100000,
                "frozen": False,
            }
        ],
        "months": [
            {
                "owner_id": "owner-a",
                "month": "2026-11",
                "spent": "1500",
                "reserved": "0",
            }
        ],
        "grants": [
            {
                "owner_id": "owner-a",
                "topic_id": "topic-a",
                "version": 4,
                "active": True,
                "spec": {"provider": "deepseek", "api_key": "private"},
                "expires_at": "2026-12-01T00:00:00+00:00",
                "spent": "1500",
                "reserved": "0",
            }
        ],
        "operations": [
            {"operation_id": "op-a", "state": "settled", "reserved_microusd": "0"}
        ],
        "receipts": [
            {"owner_id": "owner-a", "receipt_key": "receipt-a", "event": {"cost": "1500"}}
        ],
    }


def test_billing_projection_is_complete_and_canonical(billing_projection):
    projection = local._migration_billing_projection(
        _ProjectionConnection(billing_projection)
    )

    assert projection == billing_projection
    assert local._migration_billing_projection_sha256(projection) == (
        local._migration_billing_projection_sha256(
            local._migration_billing_projection(_ProjectionConnection(billing_projection))
        )
    )


def test_billing_post_projection_changes_only_freeze_and_grant_state(billing_projection):
    after = local._migration_billing_post_projection(billing_projection)

    assert after["accounts"][0]["frozen"] is True
    assert after["accounts"][0]["version"] == 4
    assert after["accounts"][0]["monthly_limit_microusd"] == 100000
    assert after["grants"][0]["active"] is False
    assert after["grants"][0]["version"] == 5
    assert after["grants"][0]["spec"] == billing_projection["grants"][0]["spec"]
    for name in ("months", "operations", "receipts"):
        assert after[name] == billing_projection[name]
    assert local._migration_billing_projection_sha256(after) != (
        local._migration_billing_projection_sha256(billing_projection)
    )


@pytest.mark.parametrize(
    "table,row,error",
    [
        ("operations", {"state": "unknown"}, "migration_billing_unsettled_operation"),
        ("operations", {"state": "dispatching"}, "migration_billing_unsettled_operation"),
        ("months", {"reserved": "1"}, "migration_billing_reserved_balance"),
        ("grants", {"reserved": "0.5"}, "migration_billing_reserved_balance"),
    ],
)
def test_activation_fee_gates_fail_closed(
    billing_projection, table, row, error
):
    projection = json.loads(json.dumps(billing_projection))
    projection[table][0].update(row)

    with pytest.raises(local.LocalError, match=error):
        local._migration_billing_activation_gates(projection)


def test_activation_report_redacts_credentials_and_binds_full_spec(billing_projection):
    report_projection = local._activation_billing_summary(billing_projection)
    grant = report_projection["grants"][0]

    assert grant["spec"]["api_key"] == "[redacted]"
    assert grant["spec_sha256"] == local._migration_json_sha256(
        billing_projection["grants"][0]["spec"]
    )


def test_activation_report_visible_billing_is_checked_against_live_projection(
    billing_projection, tmp_path
):
    source, target = tmp_path / "source", tmp_path / "target"
    receipt = {
        "source_root": str(source),
        "source_device": 1,
        "source_inode": 2,
        "source_system_id": "7412345678901234567",
        "source_config_sha256": "a" * 64,
        "target_root": str(target),
        "target_device": 1,
        "target_inode": 3,
        "target_system_id": "8412345678901234567",
        "profile_sha256": "b" * 64,
        "preflight_report_sha256": "c" * 64,
        "backup_manifest_sha256": "d" * 64,
        "backup_dump_sha256": "e" * 64,
        "audit_report_sha256": "f" * 64,
        "source_removals_sha256": "1" * 64,
        "privacy_projection_sha256": "2" * 64,
    }
    report = {
        "format": "vka-migration-activation-report-v2",
        "status": "ready",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "verified_receipt_sha256": "3" * 64,
        **{
            key: receipt[key]
            for key in (
                "source_root",
                "source_device",
                "source_inode",
                "source_system_id",
                "source_config_sha256",
                "target_root",
                "target_device",
                "target_inode",
                "target_system_id",
                "profile_sha256",
                "preflight_report_sha256",
                "backup_manifest_sha256",
                "backup_dump_sha256",
                "audit_report_sha256",
            )
        },
        "chat_migration_report_sha256": "7" * 64,
        "source_admission_marker_sha256": "4" * 64,
        "database_admission": {"source": "closed", "target": "closed"},
        "billing_projection_sha256": local._migration_billing_projection_sha256(
            billing_projection
        ),
        "billing_projection": local._activation_billing_summary(billing_projection),
        "billing_activation_gates": {
            "dispatching_or_unknown_operations": 0,
            "reserved_month_balances": 0,
            "reserved_grant_balances": 0,
            "provider_calls_performed": False,
            "provider_authorization_granted": False,
        },
        "deletion_projection_sha256": receipt["source_removals_sha256"],
        "privacy_projection_sha256": receipt["privacy_projection_sha256"],
        "confirmation": {
            "required_report_sha256": "<report_sha256>",
            "required_target_root": str(target),
            "external_calls_or_supplier_switch": False,
        },
    }
    report_sha256 = local._migration_json_sha256(report)

    local._assert_activation_report_matches(receipt, report, report_sha256, source, target)
    local._assert_activation_report_billing(report, billing_projection)

    legacy_report = dict(report, format="vka-migration-activation-report-v1")
    legacy_report.pop("chat_migration_report_sha256")
    local._assert_activation_report_matches(
        receipt,
        legacy_report,
        local._migration_json_sha256(legacy_report),
        source,
        target,
    )

    changed_visible_data = json.loads(json.dumps(report))
    changed_visible_data["billing_projection"]["grants"][0]["spec"]["provider"] = "other"
    changed_visible_sha = local._migration_json_sha256(changed_visible_data)
    local._assert_activation_report_matches(
        receipt, changed_visible_data, changed_visible_sha, source, target
    )
    with pytest.raises(local.LocalError, match="migration_activation_report_mismatch"):
        local._assert_activation_report_billing(changed_visible_data, billing_projection)

    changed_deletion = json.loads(json.dumps(report))
    changed_deletion["deletion_projection_sha256"] = "5" * 64
    with pytest.raises(local.LocalError, match="migration_activation_report_mismatch"):
        local._assert_activation_report_matches(
            receipt,
            changed_deletion,
            local._migration_json_sha256(changed_deletion),
            source,
            target,
        )


def test_chat_migration_intent_pins_the_original_ledger_and_data_projection(tmp_path):
    target, source = tmp_path / "target", tmp_path / "source"
    target.mkdir(mode=0o700)
    source.mkdir(mode=0o700)
    target.chmod(0o700)
    source.chmod(0o700)
    target_stat, source_stat = target.stat(), source.stat()
    receipt = {
        "source_root": str(source),
        "source_device": source_stat.st_dev,
        "source_inode": source_stat.st_ino,
        "source_system_id": "7412345678901234567",
        "source_config_sha256": "9" * 64,
        "target_root": str(target),
        "target_device": target_stat.st_dev,
        "target_inode": target_stat.st_ino,
        "target_system_id": "8412345678901234567",
        "profile_sha256": "a" * 64,
        "audit_report_sha256": "b" * 64,
    }
    from vka_core.schema_upgrade import load_source_profile

    baseline = load_source_profile()["migrations"]["vka_chat"]
    tables = {
        name: {"rows": 0, "sha256": hashlib.sha256(b"").hexdigest()}
        for name in local._CHAT_MIGRATION_TABLES
    }
    projection = {"tables": tables, "sha256": local._migration_json_sha256(tables)}
    intent = local._chat_migration_intent(
        receipt, "c" * 64, "d" * 64, baseline, projection
    )
    raw = local._migration_canonical_bytes(intent)
    local._write_private_bytes(local._chat_migration_intent_path(target), raw, create=True)

    verified, digest = local._verify_chat_migration_intent(target, receipt, "c" * 64)

    assert digest == hashlib.sha256(raw).hexdigest()
    assert verified["baseline_ledger"] == baseline
    assert verified["baseline_data_projection"] == projection

    changed = dict(intent, baseline_ledger_sha256="e" * 64)
    local._write_private_bytes(
        local._chat_migration_intent_path(target),
        local._migration_canonical_bytes(changed),
    )
    with pytest.raises(local.LocalError, match="migration_chat_intent_invalid"):
        local._verify_chat_migration_intent(target, receipt, "c" * 64)


def test_chat_migration_report_rejects_nonmatching_preservation_projections():
    before = {"tables": {"messages": {"rows": 1, "sha256": "a" * 64}}}
    after = {"tables": {"messages": {"rows": 2, "sha256": "b" * 64}}}

    local._assert_chat_migration_preservation(before, before, "migration_chat_report_invalid")
    with pytest.raises(local.LocalError, match="migration_chat_report_invalid"):
        local._assert_chat_migration_preservation(before, after, "migration_chat_report_invalid")


def test_database_admission_restores_before_intent_but_stays_closed_after_intent(
    tmp_path, monkeypatch
):
    root = tmp_path / "root"
    root.mkdir(mode=0o700)
    (root / "socket").mkdir(mode=0o700)
    admission = {"allowed": True}

    class Result:
        def fetchone(self):
            return ("8412345678901234567",)

    class Maintenance:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, *_args):
            return Result()

    class Connection:
        def rollback(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(local.psycopg, "connect", lambda *_args, **_kwargs: Maintenance())
    monkeypatch.setattr(local, "_migration_maintenance_dsn", lambda *_args, **_kwargs: "synthetic")
    monkeypatch.setattr(local, "_migration_pg_running", lambda _spec: False)
    monkeypatch.setattr(local, "_migration_pg_control", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(local, "_source_status_stopped", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(local, "_source_socket_clean", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(local, "_source_system_id", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(local, "_source_validate_postgres", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(local, "assert_source_runtime_stopped", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(local, "migration_connect", lambda *_args, **_kwargs: Connection())
    monkeypatch.setattr(
        local,
        "_root_database_admission",
        lambda *_args, **_kwargs: admission["allowed"],
    )
    monkeypatch.setattr(
        local,
        "_set_root_database_admission",
        lambda _root, value, **_kwargs: admission.update(allowed=value),
    )
    monkeypatch.setattr(local, "_source_database_client_count", lambda _conn: 1)
    config = {
        "pg_bin": "/synthetic/bin",
        "pg_config": {},
        "api_port": 18433,
        "redis_bin": "/synthetic/bin",
    }
    no_intent = {"preserve_closed_on_error": False}
    with pytest.raises(local.LocalError, match="^migration_database_clients_present$"):
        with local._migration_root_database(
            root,
            config,
            "8412345678901234567",
            final_admission=False,
            close_admission=True,
            admission_state=no_intent,
        ):
            pytest.fail("a live application connection should abort migration")
    assert admission["allowed"] is True

    monkeypatch.setattr(local, "_source_database_client_count", lambda _conn: 0)
    durable_intent = {"preserve_closed_on_error": True}
    with pytest.raises(RuntimeError, match="synthetic interruption"):
        with local._migration_root_database(
            root,
            config,
            "8412345678901234567",
            final_admission=False,
            close_admission=True,
            admission_state=durable_intent,
        ):
            raise RuntimeError("synthetic interruption")
    assert admission["allowed"] is False


def test_running_postgres_with_clients_is_not_stopped_or_left_closed(tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir(mode=0o700)
    (root / "socket").mkdir(mode=0o700)
    admission = {"allowed": True}
    stop_calls = []
    admission_changes = []

    class Result:
        def fetchone(self):
            return ("8412345678901234567",)

    class Maintenance:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, *_args):
            return Result()

    monkeypatch.setattr(local.psycopg, "connect", lambda *_args, **_kwargs: Maintenance())
    monkeypatch.setattr(local, "_migration_maintenance_dsn", lambda *_args, **_kwargs: "synthetic")
    monkeypatch.setattr(local, "_migration_pg_running", lambda _spec: True)
    monkeypatch.setattr(local, "_source_system_id", lambda _spec: "8412345678901234567")
    monkeypatch.setattr(
        local,
        "_root_database_admission",
        lambda *_args, **_kwargs: admission["allowed"],
    )

    def set_admission(_root, value, **_kwargs):
        admission["allowed"] = value
        admission_changes.append(value)

    monkeypatch.setattr(local, "_set_root_database_admission", set_admission)
    monkeypatch.setattr(local, "_source_database_client_count", lambda _conn: 1)
    monkeypatch.setattr(
        local,
        "_migration_pg_control",
        lambda *_args, **_kwargs: stop_calls.append(1),
    )

    with pytest.raises(local.LocalError, match="^migration_database_clients_present$"):
        with local._migration_root_database(
            root,
            {
                "pg_bin": "/synthetic/bin",
                "pg_config": {},
                "api_port": 18433,
                "redis_bin": "/synthetic/bin",
            },
            "8412345678901234567",
            final_admission=False,
        ):
            pytest.fail("a live application client must prevent takeover")

    assert stop_calls == []
    assert admission_changes == []
    assert admission["allowed"] is True
    assert stat.S_IMODE((root / "socket").stat().st_mode) == 0o700


def test_stale_postgres_pid_check_restores_socket_directory_first(tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir(mode=0o700)
    socket_dir = root / "socket"
    socket_dir.mkdir(mode=0o700)
    socket_dir.chmod(0)

    def stale_pid(_spec):
        assert stat.S_IMODE(socket_dir.stat().st_mode) == 0o700
        raise local.LocalError("migration_postgres_status_unverified")

    monkeypatch.setattr(local, "_migration_pg_running", stale_pid)

    with pytest.raises(local.LocalError, match="^migration_postgres_status_unverified$"):
        with local._migration_root_database(
            root,
            {
                "pg_bin": "/synthetic/bin",
                "pg_config": {},
                "api_port": 18433,
                "redis_bin": "/synthetic/bin",
            },
            "8412345678901234567",
            final_admission=None,
        ):
            pytest.fail("a stale postmaster PID must fail closed")

    assert stat.S_IMODE(socket_dir.stat().st_mode) == 0o700


def test_activated_chat_migration_allows_new_rows_but_pins_schema():
    expected = {
        "manifest": {1: "a" * 64},
        "ledger": {1: "a" * 64},
        "function_source_sha256": "b" * 64,
        "trigger": {"insert": {"definition": "stable"}},
        "data_projection": {"tables": {"messages": {"rows": 0}}, "sha256": "c" * 64},
    }
    live_after_chat = {
        **expected,
        "data_projection": {"tables": {"messages": {"rows": 1}}, "sha256": "d" * 64},
    }

    local._assert_chat_migration_state_compatible(
        live_after_chat, expected, require_data_match=False
    )
    with pytest.raises(local.LocalError, match="migration_chat_state_changed"):
        local._assert_chat_migration_state_compatible(
            live_after_chat, expected, require_data_match=True
        )

    schema_drift = {**live_after_chat, "function_source_sha256": "e" * 64}
    with pytest.raises(local.LocalError, match="migration_chat_state_changed"):
        local._assert_chat_migration_state_compatible(
            schema_drift, expected, require_data_match=False
        )


def test_activation_rejects_legacy_chat_proof_until_it_is_receipt_bound(monkeypatch):
    legacy_report = {
        "format": "vka-migration-activation-report-v1",
        "source_admission_marker_sha256": "d" * 64,
    }
    with pytest.raises(local.LocalError, match="migration_chat_report_required"):
        local._activation_chat_migration_report(
            "/synthetic/target", {"format": 1, "phase": "verified"}, legacy_report
        )
    with pytest.raises(local.LocalError, match="migration_chat_upgrade_required"):
        local._activation_chat_migration_report(
            "/synthetic/target", {"format": 2, "phase": "activation_pending"}, legacy_report
        )

    expected_chat_report = {"migration_state": {"manifest": {1: "a" * 64}}}
    monkeypatch.setattr(
        local,
        "_verify_bound_legacy_chat_migration_report",
        lambda *_args: (expected_chat_report, "f" * 64, "e" * 64),
    )
    assert local._activation_chat_migration_report(
        "/synthetic/target", {"format": 3, "phase": "activation_pending"}, legacy_report
    ) == expected_chat_report
    assert local._activation_chat_migration_report(
        "/synthetic/target", {"format": 4, "phase": "activation_pending"}, legacy_report
    ) == expected_chat_report


def test_bound_legacy_v1_chat_report_uses_activation_receipt_digest(monkeypatch):
    report = {
        "format": "vka-chat-migration-audit-v1",
        "verified_receipt_sha256": "b" * 64,
    }
    receipt = {
        "format": 3,
        "legacy_chat_migration_report_sha256": "c" * 64,
        "activation_report_sha256": "d" * 64,
        "source_root": "/synthetic/source",
        "target_root": "/synthetic/target",
    }
    activation = {"verified_receipt_sha256": "a" * 64}
    monkeypatch.setattr(
        local,
        "_read_migration_activation_report",
        lambda _root: (activation, "d" * 64),
    )
    monkeypatch.setattr(local, "_assert_activation_report_matches", lambda *_args: None)
    monkeypatch.setattr(local, "read_private", lambda *_args, **_kwargs: b"report")
    monkeypatch.setattr(local, "parse_json", lambda _raw: report)
    monkeypatch.setattr(
        local,
        "_verify_chat_migration_report",
        lambda *_args: pytest.fail("a self-supplied v1 receipt digest must be rejected"),
    )

    with pytest.raises(local.LocalError, match="migration_chat_report_invalid"):
        local._verify_bound_legacy_chat_migration_report(
            "/synthetic/target", receipt, "e" * 64
        )


def test_activation_chat_report_v2_digest_is_checked(monkeypatch):
    chat_report = {"migration_state": {"manifest": {1: "a" * 64}}}

    def verify_chat_report(*args):
        assert args[3] == "d" * 64
        return chat_report, "f" * 64

    monkeypatch.setattr(
        local,
        "_verify_chat_migration_report",
        verify_chat_report,
    )
    activation_report = {
        "format": "vka-migration-activation-report-v2",
        "verified_receipt_sha256": "e" * 64,
        "source_admission_marker_sha256": "d" * 64,
        "chat_migration_report_sha256": "f" * 64,
    }
    assert local._activation_chat_migration_report(
        "/synthetic/target", {"format": 2, "phase": "verified"}, activation_report
    ) == chat_report
    activation_report["chat_migration_report_sha256"] = "0" * 64
    with pytest.raises(local.LocalError, match="migration_activation_report_mismatch"):
        local._activation_chat_migration_report(
            "/synthetic/target", {"format": 2, "phase": "verified"}, activation_report
        )


def test_local_chat_migration_startup_checks_schema_without_hashing_history(
    monkeypatch, tmp_path
):
    report_state = {
        "manifest": {},
        "ledger": {},
        "function_source_sha256": "a" * 64,
        "trigger": {},
    }
    def read_legacy_artifact(path, **_kwargs):
        if "migration-v2-" in str(path):
            return None
        return b"present"

    monkeypatch.setattr(local, "_read_optional_private", read_legacy_artifact)
    monkeypatch.setattr(
        local,
        "_verify_local_chat_migration_intent",
        lambda *_args: ({"intent": "verified"}, "b" * 64),
    )
    monkeypatch.setattr(
        local,
        "_verify_local_chat_migration_report",
        lambda *_args: ({"migration_state": report_state}, "c" * 64, {"intent": "verified"}),
    )

    class Database:
        def __enter__(self):
            return object(), False

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(local, "_migration_root_database", lambda *_args, **_kwargs: Database())
    monkeypatch.setattr(
        local,
        "verify_migrations",
        lambda _conn, *, exclude_schemas: assert_excluded_chat(exclude_schemas),
    )
    projection_modes = []

    def schema_state(_conn, *, include_data_projection=True):
        projection_modes.append(include_data_projection)
        return dict(report_state)

    monkeypatch.setattr(local, "_chat_migration_state", schema_state)

    local._assert_local_chat_migration_ready(
        tmp_path, {"system_id": "8412345678901234567"}
    )

    assert projection_modes == [False]


def assert_excluded_chat(exclude_schemas):
    assert exclude_schemas == {"vka_chat"}


def test_activation_config_fingerprint_ignores_receipt_digest_only():
    base = {"restore_hold": True, "system_id": "8412345678901234567", "ready": True}
    first = {**base, local.MIGRATION_CONFIG_KEY: "1" * 64}
    second = {**base, local.MIGRATION_CONFIG_KEY: "2" * 64}

    assert local._migration_config_projection_sha256(first) == (
        local._migration_config_projection_sha256(second)
    )
    assert local._migration_config_projection_sha256(first) != (
        local._migration_config_projection_sha256({**base, "restore_hold": False})
    )


def test_atomic_activation_artifact_is_private_and_create_only(tmp_path):
    root = tmp_path / "root"
    root.mkdir(mode=0o700)
    root.chmod(0o700)
    path = root / "evidence.json"

    local._write_private_bytes(path, b"{}\n", create=True)

    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert path.read_bytes() == b"{}\n"
    with pytest.raises(local.LocalError, match="migration_activation_artifact_exists"):
        local._write_private_bytes(path, b"changed\n", create=True)


def test_activation_step_one_recovers_after_source_config_was_held(tmp_path):
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    source.chmod(0o700)
    target.chmod(0o700)
    source_stat, target_stat = source.stat(), target.stat()
    source_config = {
        "format": 3,
        "uid": os.getuid(),
        "root": str(source),
        "pg_bin": "/synthetic/pg",
        "redis_bin": "/synthetic/redis",
        "web_dist": "/synthetic/web",
        "model_root": "/synthetic/model",
        "assets": "/synthetic/assets.json",
        "api_port": 54321,
        "system_id": "7412345678901234567",
        "restore_hold": False,
        "ready": True,
        "pg_config": {},
        "prerequisites": {},
    }
    original_raw = local._migration_canonical_bytes(source_config)
    local._write_private_bytes(source / "local.json", original_raw, create=True)
    receipt = migration_receipt.new_receipt(
        source={
            "root": str(source),
            "device": source_stat.st_dev,
            "inode": source_stat.st_ino,
            "system_id": source_config["system_id"],
            "config_sha256": hashlib.sha256(original_raw).hexdigest(),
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
    digest = migration_receipt.write_receipt(target, receipt, create=True)
    initialized = dict(receipt, target_system_id="8412345678901234567")
    digest = migration_receipt.write_receipt(target, initialized, expected_sha256=digest)
    restored = dict(
        initialized,
        phase="restored",
        source_snapshot_sha256="7" * 64,
        target_snapshot_sha256="8" * 64,
        comparison_report_sha256="9" * 64,
        source_inventory_sha256="a" * 64,
        target_inventory_sha256="b" * 64,
    )
    digest = migration_receipt.write_receipt(target, restored, expected_sha256=digest)
    migrating = dict(restored, phase="migrating")
    digest = migration_receipt.write_receipt(target, migrating, expected_sha256=digest)
    verified = dict(
        migrating,
        phase="verified",
        billing_projection_sha256="c" * 64,
        source_removals_sha256="d" * 64,
        privacy_projection_sha256="e" * 64,
        backup_cleanup_sha256="f" * 64,
        audit_report_sha256="0" * 64,
    )
    digest = migration_receipt.write_receipt(target, verified, expected_sha256=digest)
    pending = dict(
        verified,
        phase="activation_pending",
        activation_report_sha256="1" * 64,
    )
    digest = migration_receipt.write_receipt(target, pending, expected_sha256=digest)
    target_config = {
        **source_config,
        "root": str(target),
        "system_id": pending["target_system_id"],
        "restore_hold": True,
        local.MIGRATION_CONFIG_KEY: digest,
    }
    local.write_new(target / "local.json", target_config)

    pending, digest = local._run_activation_step_one(target, pending, digest)
    held_raw = local._migration_canonical_bytes({**source_config, "restore_hold": True})
    local._write_private_bytes(source / "local.json", held_raw)
    pending, digest = local._run_activation_step_one(target, pending, digest)

    assert pending["activation_steps"]["source_config_backup_saved"] is True
    assert (source / "migration-original-local.json").read_bytes() == original_raw
