"""Local operator boundary regressions; actual PG lifecycle has a separate smoke receipt."""

import importlib.util
import json
import os
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "local_mvp", Path(__file__).parents[1] / "scripts/local_mvp.py"
)
local = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(local)


@pytest.mark.parametrize("kind", ["interrupt", "timeout"])
def test_interrupted_owned_command_is_reaped(kind, monkeypatch):
    events = []
    exception = (
        KeyboardInterrupt() if kind == "interrupt" else local.subprocess.TimeoutExpired([], 1)
    )

    class Child:
        returncode = None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            events.append("context_exit")

        def communicate(self, **kwargs):
            events.append("communicate")
            if events.count("communicate") == 1:
                raise exception
            return b"", b""

        def kill(self):
            events.append("kill_owned_child")

    monkeypatch.setattr(local.subprocess, "Popen", lambda *args, **kwargs: Child())
    with pytest.raises(type(exception)):
        local.run_command(["owned-only"])
    assert events == ["communicate", "kill_owned_child", "communicate", "context_exit"]


def test_migration_admission_gate_returns_to_same_durable_closed_marker(tmp_path):
    identity = {
        "format": 1,
        "source_root": str(tmp_path),
        "source_device": 1,
        "source_inode": 2,
        "source_system_id": "12345",
        "source_config_sha256": "a" * 64,
        "target_root": str(tmp_path / "target"),
        "target_device": 1,
        "target_inode": 3,
        "target_system_id": "67890",
        "state": "closed",
    }
    local.write_new(tmp_path / "migration-admission.json", identity)
    before = local.sha_file(tmp_path / "migration-admission.json")["sha256"]

    local._transition_migration_admission(tmp_path, identity, "closed", "opening")
    local._transition_migration_admission(tmp_path, identity, "opening", "closing")
    after = local._transition_migration_admission(tmp_path, identity, "closing", "closed")

    assert after == before
    assert local._migration_admission_marker(tmp_path, identity)["state"] == "closed"


def test_migration_admission_gate_rejects_skipped_or_changed_identity(tmp_path):
    identity = {
        "format": 1,
        "source_root": str(tmp_path),
        "source_device": 1,
        "source_inode": 2,
        "source_system_id": "12345",
        "source_config_sha256": "a" * 64,
        "target_root": str(tmp_path / "target"),
        "target_device": 1,
        "target_inode": 3,
        "target_system_id": "67890",
        "state": "closed",
    }
    local.write_new(tmp_path / "migration-admission.json", identity)

    with pytest.raises(local.LocalError, match="migration_admission_state_invalid"):
        local._transition_migration_admission(tmp_path, identity, "closed", "closing")
    altered = {**identity, "target_inode": 4}
    with pytest.raises(local.LocalError, match="migration_admission_state_invalid"):
        local._migration_admission_marker(tmp_path, altered)


def test_closed_migration_connections_leave_both_databases_closed(tmp_path, monkeypatch):
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    identity = {
        "format": 1,
        "source_root": str(source),
        "source_device": source.stat().st_dev,
        "source_inode": source.stat().st_ino,
        "source_system_id": "12345",
        "source_config_sha256": "a" * 64,
        "target_root": str(target),
        "target_device": target.stat().st_dev,
        "target_inode": target.stat().st_ino,
        "target_system_id": "67890",
        "state": "closed",
    }
    local.write_new(source / "migration-admission.json", identity)
    states = {source: False, target: False}

    class Connection:
        closed = False

        def rollback(self):
            return None

        def close(self):
            self.closed = True

    source_conn, target_conn = Connection(), Connection()
    monkeypatch.setattr(
        local, "_set_root_database_admission", lambda root, value: states.__setitem__(root, value)
    )
    monkeypatch.setattr(local, "_root_database_admission", lambda root: states[root])
    monkeypatch.setattr(local, "_migration_client_count", lambda _conn: 0)
    monkeypatch.setattr(local, "_source_connect", lambda *_args, **_kwargs: source_conn)
    monkeypatch.setattr(local, "migration_connect", lambda _root: target_conn)

    with pytest.raises(RuntimeError, match="probe failure"):
        with local._closed_migration_connections(source, target, {}, identity):
            assert states == {source: False, target: False}
            assert local._migration_admission_marker(source, identity)["state"] == "closed"
            raise RuntimeError("probe failure")

    assert states == {source: False, target: False}
    assert local._migration_admission_marker(source, identity)["state"] == "closed"
    assert source_conn.closed and target_conn.closed


@pytest.mark.parametrize("command", ["init", "backup", "restore"])
def test_cli_termination_unwinds_owned_operation(command, monkeypatch, capsys):
    """Directly invoke registered handlers; no OS signal or process is sent."""
    import signal

    original = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
    events = []

    def operation(args):
        try:
            events.append("entered_owned_operation")
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
        finally:
            events.append("operation_finally_ran")

    monkeypatch.setattr(
        local, {"init": "initialize", "backup": "backup", "restore": "restore"}[command], operation
    )
    monkeypatch.setattr(local.os, "umask", lambda value: None)
    # Preserve pytest's environment while exercising main's sanitization path.
    monkeypatch.setattr(local.os, "environ", dict(local.os.environ))
    arguments = [command, "--root", "/synthetic-owned-only"]
    if command == "init":
        for option in ("pg-bin", "redis-bin", "web-dist", "model-root", "assets"):
            arguments.extend(["--" + option, "/synthetic-owned-only"])
    elif command == "backup":
        arguments.extend(["--output", "/synthetic-backup"])
    else:
        arguments.extend(["--backup", "/synthetic-backup"])
    assert local.main(arguments) == 2
    assert events == ["entered_owned_operation", "operation_finally_ran"]
    assert all(signal.getsignal(s) == handler for s, handler in original.items())
    assert json.loads(capsys.readouterr().err)["code"] == "local_operation_failed"


def test_migrate_sql006_cli_requires_receipt_digest_and_dispatches(monkeypatch, capsys):
    captured = {}

    def operation(args):
        captured["root"] = str(args.root)
        captured["digest"] = args.expected_receipt_sha256
        return {"status": "migration_sql006_verified"}

    monkeypatch.setattr(local, "migrate_sql006", operation)
    monkeypatch.setattr(local.os, "umask", lambda _value: None)
    monkeypatch.setattr(local.os, "environ", dict(local.os.environ))
    digest = "a" * 64

    assert (
        local.main(
            ["migrate-sql006", "--root", "/tmp/held-target", "--expected-receipt-sha256", digest]
        )
        == 0
    )
    assert captured == {"root": "/tmp/held-target", "digest": digest}
    assert json.loads(capsys.readouterr().out)["status"] == "migration_sql006_verified"


def test_migrate_recover_cli_requires_receipt_digest_and_dispatches(monkeypatch, capsys):
    captured = {}

    def operation(args):
        captured["root"] = str(args.root)
        captured["digest"] = args.expected_receipt_sha256
        return {"status": "migration_interruption_recovered"}

    monkeypatch.setattr(local, "migrate_recover", operation)
    monkeypatch.setattr(local.os, "umask", lambda _value: None)
    monkeypatch.setattr(local.os, "environ", dict(local.os.environ))
    digest = "a" * 64
    assert (
        local.main(
            ["migrate-recover", "--root", "/tmp/held-target", "--expected-receipt-sha256", digest]
        )
        == 0
    )
    assert captured == {"root": "/tmp/held-target", "digest": digest}
    assert json.loads(capsys.readouterr().out)["status"] == "migration_interruption_recovered"


def _migration_receipt_fixture(tmp_path, *, phase="restored"):
    from vka_core.migration_receipt import new_receipt, write_receipt
    from vka_core.schema_upgrade import source_profile_sha256

    source = (tmp_path / "source").resolve()
    target = (tmp_path / "target").resolve()
    source.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    source_info, target_info = source.stat(), target.stat()
    receipt = new_receipt(
        source={
            "root": str(source),
            "device": source_info.st_dev,
            "inode": source_info.st_ino,
            "system_id": "12345",
            "config_sha256": "a" * 64,
        },
        target={
            "root": str(target),
            "device": target_info.st_dev,
            "inode": target_info.st_ino,
            "system_id": None,
        },
        profile_sha256=source_profile_sha256(),
        preflight_report_sha256="b" * 64,
        backup_binding_sha256="c" * 64,
        backup_manifest_sha256="d" * 64,
        backup_dump_sha256="e" * 64,
        backup_dump_bytes=1,
        created_at="2026-11-22T12:00:00+00:00",
    )
    receipt = dict(
        receipt,
        source_removals_sha256="f" * 64,
        privacy_projection_sha256="1" * 64,
        backup_cleanup_sha256="2" * 64,
    )
    digest = write_receipt(target, receipt, create=True)
    receipt = dict(
        receipt,
        phase="restored",
        target_system_id="67890",
        source_snapshot_sha256="3" * 64,
        target_snapshot_sha256="4" * 64,
        comparison_report_sha256="5" * 64,
        source_inventory_sha256="6" * 64,
        target_inventory_sha256="7" * 64,
    )
    digest = write_receipt(target, receipt, expected_sha256=digest)
    if phase != "restored":
        receipt = dict(receipt, phase=phase)
        digest = write_receipt(target, receipt, expected_sha256=digest)
    pg_config = {
        name: f"{index:064x}"
        for index, name in enumerate(
            ("postgresql.conf", "postgresql.auto.conf", "pg_hba.conf", "pg_ident.conf"),
            start=1,
        )
    }
    config = {
        "format": local.FORMAT,
        "uid": os.getuid(),
        "root": str(target),
        "pg_bin": str(tmp_path / "pgbin"),
        "redis_bin": str(tmp_path / "redisbin"),
        "web_dist": str(tmp_path / "web"),
        "model_root": str(tmp_path / "model"),
        "assets": str(tmp_path / "assets"),
        "api_port": 8000,
        "system_id": "67890",
        "restore_hold": True,
        "ready": True,
        "pg_config": pg_config,
        "prerequisites": {},
        local.MIGRATION_CONFIG_KEY: digest,
    }
    local.write_new(target / "local.json", config)
    return source, target, receipt, digest, config, pg_config


@pytest.mark.parametrize("failure_point", ["before_receipt", "after_receipt"])
def test_migration_receipt_config_intent_recovers_each_crash_window(
    tmp_path, monkeypatch, failure_point
):
    from vka_core import migration_receipt
    from vka_core.migration_receipt import read_receipt

    _source, target, receipt, before_digest, _config, _pg_config = _migration_receipt_fixture(
        tmp_path
    )
    next_receipt = dict(receipt, phase="migrating")
    if failure_point == "before_receipt":
        original_write = migration_receipt.write_receipt

        def fail_once(*_args, **_kwargs):
            raise OSError("simulated receipt replace interruption")

        monkeypatch.setattr(migration_receipt, "write_receipt", fail_once)
    else:
        original_update = local.update_config
        calls = 0

        def fail_once(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise OSError("simulated config replace interruption")
            return original_update(*args, **kwargs)

        monkeypatch.setattr(local, "update_config", fail_once)

    with pytest.raises(OSError):
        local._write_migration_receipt_and_config(target, next_receipt, before_digest)
    assert (target / "migration-state-update.json").exists()
    with pytest.raises(local.LocalError, match="migration_receipt_recovery_required"):
        local._assert_migration_admission_clear(target)

    if failure_point == "before_receipt":
        monkeypatch.setattr(migration_receipt, "write_receipt", original_write)
    else:
        monkeypatch.setattr(local, "update_config", original_update)
    recovered, recovered_digest = local._resolve_migration_receipt_update(target)
    assert recovered["phase"] == ("restored" if failure_point == "before_receipt" else "migrating")
    assert recovered_digest == read_receipt(target)[1]
    persisted = json.loads((target / "local.json").read_text())
    assert persisted[local.MIGRATION_CONFIG_KEY] == recovered_digest
    assert not (target / "migration-state-update.json").exists()


@pytest.mark.parametrize("failure_point", ["before_receipt", "after_receipt"])
def test_migration_intent_recovers_target_system_id_transition(
    tmp_path, monkeypatch, failure_point
):
    from vka_core import migration_receipt
    from vka_core.migration_receipt import new_receipt, read_receipt, write_receipt
    from vka_core.schema_upgrade import source_profile_sha256

    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    source_info, target_info = source.stat(), target.stat()
    receipt = new_receipt(
        source={
            "root": str(source),
            "device": source_info.st_dev,
            "inode": source_info.st_ino,
            "system_id": "12345",
            "config_sha256": "a" * 64,
        },
        target={
            "root": str(target),
            "device": target_info.st_dev,
            "inode": target_info.st_ino,
            "system_id": None,
        },
        profile_sha256=source_profile_sha256(),
        preflight_report_sha256="b" * 64,
        backup_binding_sha256="c" * 64,
        backup_manifest_sha256="d" * 64,
        backup_dump_sha256="e" * 64,
        backup_dump_bytes=1,
        created_at="2026-11-22T12:00:00+00:00",
    )
    before_digest = write_receipt(target, receipt, create=True)
    pg_config = {
        name: f"{index:064x}"
        for index, name in enumerate(
            ("postgresql.conf", "postgresql.auto.conf", "pg_hba.conf", "pg_ident.conf"),
            start=1,
        )
    }
    config = {
        "format": local.FORMAT,
        "uid": os.getuid(),
        "root": str(target),
        "pg_bin": str(tmp_path / "pgbin"),
        "redis_bin": str(tmp_path / "redisbin"),
        "web_dist": str(tmp_path / "web"),
        "model_root": str(tmp_path / "model"),
        "assets": str(tmp_path / "assets"),
        "api_port": 8000,
        "system_id": "0",
        "restore_hold": True,
        "ready": False,
        "pg_config": pg_config,
        "prerequisites": {},
        local.MIGRATION_CONFIG_KEY: before_digest,
    }
    local.write_new(target / "local.json", config)
    after_receipt = dict(receipt, target_system_id="67890")

    if failure_point == "before_receipt":
        original_write = migration_receipt.write_receipt

        def fail_once(*_args, **_kwargs):
            raise OSError("simulated interruption before target identity receipt")

        monkeypatch.setattr(migration_receipt, "write_receipt", fail_once)
    else:
        original_update = local.update_config

        def fail_once(*_args, **_kwargs):
            raise OSError("simulated interruption after target identity receipt")

        monkeypatch.setattr(local, "update_config", fail_once)

    with pytest.raises(OSError):
        local._write_migration_receipt_and_config(target, after_receipt, before_digest)
    if failure_point == "before_receipt":
        monkeypatch.setattr(migration_receipt, "write_receipt", original_write)
    else:
        monkeypatch.setattr(local, "update_config", original_update)

    recovered, recovered_digest = local._resolve_migration_receipt_update(target)
    persisted = json.loads((target / "local.json").read_text())
    assert recovered["target_system_id"] == (
        None if failure_point == "before_receipt" else "67890"
    )
    assert persisted["system_id"] == (
        "0" if failure_point == "before_receipt" else "67890"
    )
    assert persisted[local.MIGRATION_CONFIG_KEY] == recovered_digest
    assert read_receipt(target)[1] == recovered_digest


def test_migrate_recover_fails_incomplete_requested_target(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from vka_core.migration_receipt import new_receipt, read_receipt, write_receipt
    from vka_core.schema_upgrade import source_profile_sha256

    source, target = (tmp_path / "source").resolve(), (tmp_path / "target").resolve()
    source.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    (target / "socket").mkdir(mode=0o700)
    source_info, target_info = source.stat(), target.stat()
    receipt = new_receipt(
        source={
            "root": str(source),
            "device": source_info.st_dev,
            "inode": source_info.st_ino,
            "system_id": "12345",
            "config_sha256": "a" * 64,
        },
        target={
            "root": str(target),
            "device": target_info.st_dev,
            "inode": target_info.st_ino,
            "system_id": None,
        },
        profile_sha256=source_profile_sha256(),
        preflight_report_sha256="b" * 64,
        backup_binding_sha256="c" * 64,
        backup_manifest_sha256="d" * 64,
        backup_dump_sha256="e" * 64,
        backup_dump_bytes=1,
        created_at="2026-11-22T12:00:00+00:00",
    )
    digest = write_receipt(target, receipt, create=True)
    pg_config = {}
    target_config = {
        "format": local.FORMAT,
        "uid": os.getuid(),
        "root": str(target),
        "pg_bin": str(tmp_path / "pgbin"),
        "redis_bin": str(tmp_path / "redisbin"),
        "web_dist": str(tmp_path / "web"),
        "model_root": str(tmp_path / "model"),
        "assets": str(tmp_path / "assets"),
        "api_port": 8000,
        "system_id": "0",
        "restore_hold": True,
        "ready": False,
        "pg_config": pg_config,
        "prerequisites": {},
        local.MIGRATION_CONFIG_KEY: digest,
    }
    local.write_new(target / "local.json", target_config)
    source_config = {"pg_config": {}, "api_port": 8001}
    source_spec = {
        "root": str(source),
        "pgdata": str(source / "pgdata"),
        "socket_dir": str(source / "socket"),
        "pg_bin": target_config["pg_bin"],
        "system_id": "12345",
    }
    stopped = []
    monkeypatch.setattr(
        local,
        "_source_binding_identity",
        lambda _root: (source_info, "a" * 64, source_config, source_spec, {}),
    )
    monkeypatch.setattr(
        local, "_migration_recovery_target_config", lambda *_args, **_kwargs: target_config
    )
    monkeypatch.setattr(local, "_source_system_id", lambda _spec: "12345")
    monkeypatch.setattr(
        local,
        "_stop_migration_postgres",
        lambda spec: stopped.append(spec["root"]),
    )
    monkeypatch.setattr(local, "_source_socket_clean", lambda _spec: None)

    result = local.migrate_recover(
        SimpleNamespace(root=target, expected_receipt_sha256=digest)
    )

    failed, failed_digest = read_receipt(target)
    persisted = json.loads((target / "local.json").read_text())
    assert result["status"] == "migration_restore_interruption_recovered"
    assert result["new_target_required_for_retry"] is True
    assert failed["phase"] == "failed"
    assert failed["target_system_id"] is None
    assert persisted["system_id"] == "0"
    assert persisted[local.MIGRATION_CONFIG_KEY] == failed_digest
    assert stopped == [str(source)]


def test_migration_admission_write_persists_without_context_manager(tmp_path):
    identity = {
        "format": 1,
        "source_root": str(tmp_path),
        "source_device": tmp_path.stat().st_dev,
        "source_inode": tmp_path.stat().st_ino,
        "source_system_id": "12345",
        "source_config_sha256": "a" * 64,
        "target_root": str(tmp_path / "target"),
        "target_device": tmp_path.stat().st_dev,
        "target_inode": 3,
        "target_system_id": "67890",
        "state": "closing",
    }
    local._write_migration_admission(tmp_path, identity, create=True)
    assert local._migration_admission_marker(tmp_path, identity)["state"] == "closing"


def test_failed_requested_receipt_persists_before_local_config_exists(tmp_path):
    from vka_core.migration_receipt import new_receipt, read_receipt, write_receipt
    from vka_core.schema_upgrade import source_profile_sha256

    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    source_info, target_info = source.stat(), target.stat()
    receipt = new_receipt(
        source={
            "root": str(source),
            "device": source_info.st_dev,
            "inode": source_info.st_ino,
            "system_id": "12345",
            "config_sha256": "a" * 64,
        },
        target={
            "root": str(target),
            "device": target_info.st_dev,
            "inode": target_info.st_ino,
            "system_id": None,
        },
        profile_sha256=source_profile_sha256(),
        preflight_report_sha256="b" * 64,
        backup_binding_sha256="c" * 64,
        backup_manifest_sha256="d" * 64,
        backup_dump_sha256="e" * 64,
        backup_dump_bytes=1,
        created_at="2026-11-22T12:00:00+00:00",
    )
    digest = write_receipt(target, receipt, create=True)

    local._mark_migration_failed(
        target, digest, local.LocalError("restore_initialization_failed")
    )

    failed, _failed_digest = read_receipt(target)
    assert failed["phase"] == "failed"
    assert failed["failure_reason"] == "restore_initialization_failed"
    assert not (target / "local.json").exists()


def test_migrate_recover_fails_pristine_requested_reservation_without_config(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from vka_core.migration_receipt import new_receipt, read_receipt, write_receipt
    from vka_core.schema_upgrade import source_profile_sha256

    source, target = (tmp_path / "source").resolve(), (tmp_path / "target").resolve()
    source.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    for name in ("socket", "redis", "runs"):
        (target / name).mkdir(mode=0o700)
    source_info, target_info = source.stat(), target.stat()
    receipt = new_receipt(
        source={
            "root": str(source),
            "device": source_info.st_dev,
            "inode": source_info.st_ino,
            "system_id": "12345",
            "config_sha256": "a" * 64,
        },
        target={
            "root": str(target),
            "device": target_info.st_dev,
            "inode": target_info.st_ino,
            "system_id": None,
        },
        profile_sha256=source_profile_sha256(),
        preflight_report_sha256="b" * 64,
        backup_binding_sha256="c" * 64,
        backup_manifest_sha256="d" * 64,
        backup_dump_sha256="e" * 64,
        backup_dump_bytes=1,
        created_at="2026-11-22T12:00:00+00:00",
    )
    digest = write_receipt(target, receipt, create=True)
    source_config = {"pg_config": {}, "api_port": 8001}
    source_spec = {"system_id": "12345"}
    monkeypatch.setattr(
        local,
        "_source_binding_identity",
        lambda _root: (source_info, "a" * 64, source_config, source_spec, {}),
    )
    monkeypatch.setattr(local, "_source_system_id", lambda _spec: "12345")
    monkeypatch.setattr(
        local,
        "_migration_recovery_target_config",
        lambda *_args, **_kwargs: pytest.fail("must not read missing local.json"),
    )

    result = local.migrate_recover(
        SimpleNamespace(root=target, expected_receipt_sha256=digest)
    )

    failed, failed_digest = read_receipt(target)
    assert result["status"] == "migration_reservation_interruption_recovered"
    assert result["new_target_required_for_retry"] is True
    assert result["receipt_sha256"] == failed_digest
    assert failed["phase"] == "failed"
    assert failed["failure_reason"] == "migration_interrupted_before_target_init"
    assert failed["manual_recovery_required"] is True
    assert not (target / "local.json").exists()
    assert not (target / "pgdata").exists()


def test_migrate_recover_rejects_requested_reservation_with_pg_artifact(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from vka_core.migration_receipt import new_receipt, write_receipt
    from vka_core.schema_upgrade import source_profile_sha256

    source, target = (tmp_path / "source").resolve(), (tmp_path / "target").resolve()
    source.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    (target / "pgdata").mkdir(mode=0o700)
    source_info, target_info = source.stat(), target.stat()
    receipt = new_receipt(
        source={
            "root": str(source),
            "device": source_info.st_dev,
            "inode": source_info.st_ino,
            "system_id": "12345",
            "config_sha256": "a" * 64,
        },
        target={
            "root": str(target),
            "device": target_info.st_dev,
            "inode": target_info.st_ino,
            "system_id": None,
        },
        profile_sha256=source_profile_sha256(),
        preflight_report_sha256="b" * 64,
        backup_binding_sha256="c" * 64,
        backup_manifest_sha256="d" * 64,
        backup_dump_sha256="e" * 64,
        backup_dump_bytes=1,
        created_at="2026-11-22T12:00:00+00:00",
    )
    digest = write_receipt(target, receipt, create=True)
    monkeypatch.setattr(
        local,
        "_source_binding_identity",
        lambda _root: (
            source_info,
            "a" * 64,
            {"pg_config": {}},
            {"system_id": "12345"},
            {},
        ),
    )
    monkeypatch.setattr(local, "_source_system_id", lambda _spec: "12345")

    with pytest.raises(local.LocalError, match="migration_target_reservation_changed"):
        local.migrate_recover(
            SimpleNamespace(root=target, expected_receipt_sha256=digest)
        )


def test_migration_writer_barrier_persists_closed_marker(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir(mode=0o700)
    target = tmp_path / "target"
    target.mkdir(mode=0o700)
    identity = {
        "format": 1,
        "source_root": str(source),
        "source_device": source.stat().st_dev,
        "source_inode": source.stat().st_ino,
        "source_system_id": "12345",
        "source_config_sha256": "a" * 64,
        "target_root": str(target),
        "target_device": target.stat().st_dev,
        "target_inode": target.stat().st_ino,
        "target_system_id": "67890",
        "state": "closing",
    }

    class Connection:
        def rollback(self):
            return None

    source_conn, target_conn = Connection(), Connection()
    blocked = []
    monkeypatch.setattr(local, "_migration_client_count", lambda _conn: 0)
    monkeypatch.setattr(
        local,
        "_set_migration_database_admission",
        lambda conn, value: blocked.append((conn, value)),
    )

    with local._migration_writer_barrier(source_conn, target_conn, source, identity):
        marker = local._migration_admission_marker(source, {**identity, "state": "closed"})
        assert marker["state"] == "closed"

    assert blocked == [(source_conn, False), (target_conn, False)]
    assert local._migration_admission_marker(source, {**identity, "state": "closed"})[
        "state"
    ] == "closed"


def test_migrate_recover_closes_interrupted_roots_and_fails_receipt(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from vka_core.migration_receipt import read_receipt

    source, target, receipt, digest, target_config, pg_config = _migration_receipt_fixture(
        tmp_path, phase="migrating"
    )
    source_info = source.stat()
    source_config = {"pg_config": pg_config, "api_port": 8001}
    source_spec = {
        "root": str(source),
        "pgdata": str(source / "pgdata"),
        "socket_dir": str(source / "socket"),
        "pg_bin": target_config["pg_bin"],
        "system_id": receipt["source_system_id"],
    }
    source.mkdir(exist_ok=True)
    closed_roots = []
    monkeypatch.setattr(
        local,
        "_source_binding_identity",
        lambda _root: (
            source_info,
            receipt["source_config_sha256"],
            source_config,
            source_spec,
            {},
        ),
    )
    monkeypatch.setattr(
        local, "_migration_recovery_target_config", lambda *_args, **_kwargs: target_config
    )
    monkeypatch.setattr(
        local,
        "_force_migration_database_closed",
        lambda spec, *_args: closed_roots.append(spec["root"]),
    )
    monkeypatch.setattr(local, "_migration_pg_running", lambda _spec: False)
    monkeypatch.setattr(local, "_source_status_stopped", lambda _spec: None)

    result = local.migrate_recover(
        SimpleNamespace(root=target, expected_receipt_sha256=digest)
    )

    recovered, recovered_digest = read_receipt(target)
    marker = json.loads((source / "migration-admission.json").read_text())
    persisted_config = json.loads((target / "local.json").read_text())
    assert result["status"] == "migration_interruption_recovered"
    assert result["new_target_required_for_retry"] is True
    assert recovered["phase"] == "failed"
    assert recovered["failure_reason"] == "migration_interrupted_recovered"
    assert recovered["manual_recovery_required"] is True
    assert persisted_config[local.MIGRATION_CONFIG_KEY] == recovered_digest
    assert marker["state"] == "closed"
    assert closed_roots == [str(source), str(target)]


@pytest.mark.parametrize("marker_matches", [True, False])
def test_migrate_recover_repairs_verified_config_only_with_bound_audit(
    tmp_path, monkeypatch, marker_matches
):
    from types import SimpleNamespace

    from vka_core.migration_catalog_delta import SQL_006_SHA256
    from vka_core.migration_receipt import read_receipt, write_receipt

    source, target, receipt, migrating_digest, target_config, pg_config = (
        _migration_receipt_fixture(tmp_path, phase="migrating")
    )
    source_info = source.stat()
    source_config = {"pg_config": pg_config, "api_port": 8001}
    source_spec = {
        "root": str(source),
        "pgdata": str(source / "pgdata"),
        "socket_dir": str(source / "socket"),
        "pg_bin": target_config["pg_bin"],
        "system_id": receipt["source_system_id"],
    }
    admission = {
        "format": 1,
        "source_root": receipt["source_root"],
        "source_device": receipt["source_device"],
        "source_inode": receipt["source_inode"],
        "source_system_id": receipt["source_system_id"],
        "source_config_sha256": receipt["source_config_sha256"],
        "target_root": receipt["target_root"],
        "target_device": receipt["target_device"],
        "target_inode": receipt["target_inode"],
        "target_system_id": receipt["target_system_id"],
        "state": "closed",
    }
    local.write_new(source / "migration-admission.json", admission)
    marker_digest = local.sha_file(source / "migration-admission.json")["sha256"]
    report = {
        "format": "vka-sql006-audit-v1",
        "status": "verified",
        "checks": {
            "catalog": True,
            "rows": True,
            "sequences": True,
            "billing": True,
            "deletion": True,
            "relation_facts": True,
        },
        "database_admission": {
            "marker_state": "closed",
            "marker_sha256": marker_digest if marker_matches else "0" * 64,
            "source_datallowconn": False,
            "target_datallowconn": False,
            "live_probe_database": "template1",
            "dual_root_lifecycle_locks_held": True,
        },
        "migration": {"migration_sha256": SQL_006_SHA256},
        "source_removals_sha256": receipt["source_removals_sha256"],
        "privacy_projection_sha256": receipt["privacy_projection_sha256"],
        "backup_cleanup_sha256": receipt["backup_cleanup_sha256"],
        "billing_projection_sha256": "8" * 64,
    }
    audit_path = target / "migration-sql006-audit.json"
    local.write_new(audit_path, report)
    audit_digest = local.sha_file(audit_path)["sha256"]
    verified = dict(
        receipt,
        phase="verified",
        billing_projection_sha256="8" * 64,
        audit_report_sha256=audit_digest,
    )
    verified_digest = write_receipt(target, verified, expected_sha256=migrating_digest)
    # Simulate a crash after receipt replacement and before local.json replacement.
    monkeypatch.setattr(
        local,
        "_source_binding_identity",
        lambda _root: (
            source_info,
            receipt["source_config_sha256"],
            source_config,
            source_spec,
            {},
        ),
    )
    monkeypatch.setattr(
        local, "_migration_recovery_target_config", lambda *_args, **_kwargs: target_config
    )
    monkeypatch.setattr(local, "_migration_pg_running", lambda _spec: False)
    monkeypatch.setattr(local, "_source_status_stopped", lambda _spec: None)
    monkeypatch.setattr(local, "_source_socket_clean", lambda _spec: None)
    monkeypatch.setattr(local, "_source_system_id", lambda _spec: "12345")

    def operation():
        return local.migrate_recover(
            SimpleNamespace(root=target, expected_receipt_sha256=verified_digest)
        )
    _verified, final_digest = read_receipt(target)
    persisted_config = json.loads((target / "local.json").read_text())
    if marker_matches:
        result = operation()
        persisted_config = json.loads((target / "local.json").read_text())
        assert result["status"] == "verified_migration_config_repaired"
    else:
        with pytest.raises(local.LocalError, match="migration_audit_report_invalid"):
            operation()
        assert persisted_config[local.MIGRATION_CONFIG_KEY] == migrating_digest
    assert final_digest == verified_digest
    if marker_matches:
        assert persisted_config[local.MIGRATION_CONFIG_KEY] == verified_digest
        assert persisted_config[local.MIGRATION_CONFIG_KEY] != migrating_digest


@pytest.mark.parametrize(
    ("row_status", "expected_phase"),
    [("match", "verified"), ("mismatch", "failed")],
)
def test_migrate_sql006_binds_audit_and_receipt_after_postcheck(
    tmp_path, monkeypatch, row_status, expected_phase
):
    from contextlib import contextmanager
    from types import SimpleNamespace

    from vka_core import migration_catalog, migration_relation_facts, migration_rows, schema_upgrade
    from vka_core.migration_receipt import new_receipt, read_receipt, write_receipt
    from vka_core.schema_upgrade import source_profile_sha256
    from vka_core.vector_store import VectorRepository

    source = (tmp_path / "source").resolve()
    target = (tmp_path / "target").resolve()
    source.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    source_info, target_info = source.stat(), target.stat()
    pg_config = {
        name: f"{index:064x}"
        for index, name in enumerate(
            ("postgresql.conf", "postgresql.auto.conf", "pg_hba.conf", "pg_ident.conf"), start=1
        )
    }
    receipt = new_receipt(
        source={
            "root": str(source),
            "device": source_info.st_dev,
            "inode": source_info.st_ino,
            "system_id": "12345",
            "config_sha256": "a" * 64,
        },
        target={
            "root": str(target),
            "device": target_info.st_dev,
            "inode": target_info.st_ino,
            "system_id": None,
        },
        profile_sha256=source_profile_sha256(),
        preflight_report_sha256="b" * 64,
        backup_binding_sha256="c" * 64,
        backup_manifest_sha256="d" * 64,
        backup_dump_sha256="e" * 64,
        backup_dump_bytes=1,
        created_at="2026-11-22T12:00:00+00:00",
    )
    receipt = dict(
        receipt,
        source_removals_sha256="f" * 64,
        privacy_projection_sha256="1" * 64,
        backup_cleanup_sha256="2" * 64,
    )
    receipt_sha256 = write_receipt(target, receipt, create=True)
    restored = dict(
        receipt,
        phase="restored",
        target_system_id="67890",
        source_snapshot_sha256="3" * 64,
        target_snapshot_sha256="4" * 64,
        comparison_report_sha256="5" * 64,
        source_inventory_sha256="6" * 64,
        target_inventory_sha256="7" * 64,
    )
    receipt_sha256 = write_receipt(target, restored, expected_sha256=receipt_sha256)
    target_config = {
        "format": local.FORMAT,
        "uid": os.getuid(),
        "root": str(target),
        "pg_bin": str(tmp_path / "pgbin"),
        "redis_bin": str(tmp_path / "redisbin"),
        "web_dist": str(tmp_path / "web"),
        "model_root": str(tmp_path / "model"),
        "assets": str(tmp_path / "assets"),
        "api_port": 8000,
        "system_id": "67890",
        "restore_hold": True,
        "ready": True,
        "pg_config": pg_config,
        "prerequisites": {},
        local.MIGRATION_CONFIG_KEY: receipt_sha256,
    }
    local.write_new(target / "local.json", target_config)
    admission = {
        "format": 1,
        "source_root": str(source),
        "source_device": source_info.st_dev,
        "source_inode": source_info.st_ino,
        "source_system_id": "12345",
        "source_config_sha256": "a" * 64,
        "target_root": str(target),
        "target_device": target_info.st_dev,
        "target_inode": target_info.st_ino,
        "target_system_id": "67890",
        "state": "closed",
    }
    local.write_new(source / "migration-admission.json", admission)
    source_config = {"pg_config": pg_config, "api_port": 8001}
    source_spec = {"root": str(source), "system_id": "12345"}

    class Connection:
        def execute(self, *_args, **_kwargs):
            return None

        def rollback(self):
            return None

    source_conn, target_conn = Connection(), Connection()

    @contextmanager
    def pg_servers(*_args):
        yield

    @contextmanager
    def held_connections(*_args):
        yield source_conn, target_conn

    rows_report = {
        "status": row_status,
        "catalog": {"status": "match"},
        "sequences": {"status": "match"},
        "billing_unchanged": True,
        "deletion_unchanged": True,
        "tables": [
            {
                "schema": "vka_billing",
                "table": "accounts",
                "source_rows": 1,
                "target_rows": 1,
                "source_hmac_sha256": "8" * 64,
                "target_hmac_sha256": "8" * 64,
                "difference_count": 0,
            }
        ],
    }
    monkeypatch.setattr(
        local,
        "_source_binding_identity",
        lambda _root: (source_info, "a" * 64, source_config, source_spec, {}),
    )
    monkeypatch.setattr(local, "pg_configuration", lambda _root: pg_config)
    monkeypatch.setattr(local, "_migration_postgres_servers", pg_servers)
    monkeypatch.setattr(local, "_closed_migration_connections", held_connections)
    monkeypatch.setattr(local, "_validate_source_unchanged", lambda *_args: None)
    monkeypatch.setattr(migration_catalog, "migration_catalog_objects", lambda _conn: {})
    monkeypatch.setattr(schema_upgrade, "verify_source_database", lambda _conn: None)
    monkeypatch.setattr(
        VectorRepository,
        "migrate_sql006_on_connection",
        staticmethod(
            lambda _conn: {
                "migration_sha256": "9" * 64,
                "generation_count": 1,
                "fact_count": 1,
            }
        ),
    )
    monkeypatch.setattr(
        migration_rows, "compare_migration_rows_after_sql006", lambda *_args: rows_report
    )
    monkeypatch.setattr(
        migration_relation_facts,
        "verify_migration_relation_facts",
        lambda _conn: {"status": "match", "expected_fact_count": 1, "actual_fact_count": 1},
    )

    def operation():
        return local.migrate_sql006(
            SimpleNamespace(root=target, expected_receipt_sha256=receipt_sha256)
        )
    if row_status == "match":
        result = operation()
    else:
        with pytest.raises(local.LocalError, match="migration_postcheck_mismatch"):
            operation()
        result = {"status": "migration_sql006_postcheck_failed"}

    verified, final_sha256 = read_receipt(target)
    report = json.loads((target / "migration-sql006-audit.json").read_text())
    assert result["status"] == (
        "migration_sql006_verified"
        if expected_phase == "verified"
        else "migration_sql006_postcheck_failed"
    )
    assert verified["phase"] == expected_phase
    assert (
        verified["audit_report_sha256"]
        == local.sha_file(target / "migration-sql006-audit.json")["sha256"]
    )
    assert target_config[local.MIGRATION_CONFIG_KEY] != final_sha256
    persisted_config = json.loads((target / "local.json").read_text())
    assert persisted_config[local.MIGRATION_CONFIG_KEY] == final_sha256
    assert report["status"] == ("verified" if expected_phase == "verified" else "mismatch")
    assert report["database_admission"]["marker_state"] == "closed"


def test_restore_validation_establishes_snapshot_before_reading(monkeypatch):
    class Connection:
        stable = False

        def execute(self, statement):
            assert statement == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"
            self.stable = True

    conn = Connection()

    def read(connection):
        assert connection is conn and connection.stable
        return {"fixture": "exact"}

    monkeypatch.setattr(local, "verify_migrations", read)
    monkeypatch.setattr(local, "inventory", read)
    meta = {"migrations": {"fixture": "exact"}, "inventory": {"fixture": "exact"}}
    local.verify_restored(conn, meta)
    meta["inventory"] = {"fixture": "changed"}
    with pytest.raises(local.LocalError, match="restored_facts_mismatch"):
        local.verify_restored(conn, meta)


@pytest.fixture
def root(tmp_path):
    path = tmp_path.resolve() / "owned"
    path.mkdir(mode=0o700)
    return path


def test_root_alias_and_parent_traversal_cannot_be_adopted(root):
    alias = root.parent / "alias"
    alias.symlink_to(root, target_is_directory=True)
    with pytest.raises(local.LocalError, match="symlink_path_denied"):
        local.absolute(alias / "child")
    with pytest.raises(local.LocalError, match="absolute_canonical"):
        local.absolute(root / ".." / "other")


def test_shared_or_foreign_root_rejected(root, monkeypatch):
    root.chmod(0o755)
    with pytest.raises(local.LocalError, match="private_owned"):
        local.private(root, directory=True)
    root.chmod(0o700)
    monkeypatch.setattr(local.os, "getuid", lambda: os.stat(root).st_uid + 1)
    with pytest.raises(local.LocalError, match="private_owned"):
        local.private(root, directory=True)


def test_existing_data_and_dangling_symlink_never_overwritten(root):
    path = root / "existing"
    local.write_new(path, {"fact": "preserve"})
    before = path.read_bytes()
    with pytest.raises(FileExistsError):
        local.write_new(path, {"fact": "destroy"})
    assert path.read_bytes() == before
    alias = root / "alias"
    alias.symlink_to(root / "absent")
    with pytest.raises(FileExistsError):
        local.write_new(alias, {})
    assert not (root / "absent").exists()
    with pytest.raises(local.LocalError, match="symlink_path_denied"):
        local.read_private(alias)


def test_fifo_not_read_or_hashed(root):
    fifo = root / "fifo"
    os.mkfifo(fifo, mode=0o600)
    for function in (local.read_private, local.sha_file):
        with pytest.raises(local.LocalError, match="private_owned"):
            function(fifo)


def test_config_duplicate_keys_rejected(root):
    path = root / "config"
    path.write_text('{"key":1,"key":2}')
    path.chmod(0o600)
    with pytest.raises(local.LocalError, match="duplicate_json_key"):
        local.read_json(path)


def test_config_and_dump_size_limits(root):
    path = root / "large"
    path.write_bytes(b"a" * 33)
    path.chmod(0o600)
    with pytest.raises(local.LocalError, match="private_file_limit"):
        local.read_private(path, limit=32)
    with pytest.raises(local.LocalError, match="backup_size_limit"):
        local.sha_file(path, limit=32)
    assert local.sha_file(path, limit=33)["bytes"] == 33


def test_lifecycle_lock_keeps_writers_out_until_release(root):
    with local.locked(root):
        with pytest.raises(local.LocalError, match="stack_is_busy"):
            with local.locked(root):
                pytest.fail("concurrent lifecycle operation entered")
    with local.locked(root):
        assert (root / "lifecycle.lock").stat().st_mode & 0o777 == 0o600


def test_inherited_credentials_proxy_and_pg_values_are_not_child_environment(monkeypatch):
    for key in (
        "PGHOSTADDR",
        "PGSERVICE",
        "VKA_DATABASE_URL",
        "OPENAI_API_KEY",
        "HTTPS_PROXY",
        "PYTHONPATH",
        "REDIS_URL",
    ):
        monkeypatch.setenv(key, "synthetic-private-value")
    assert not any("synthetic-private-value" in value for value in local.clean_env().values())
    assert set(local.clean_env()) == {"PATH", "LC_ALL", "LANG", "TZ"}


def test_review_mode_strips_configured_key_and_disables_collection(root):
    local.write_new(
        root / "text-model.json", {"model_id": "deepseek-flash", "api_key": "synthetic-key"}
    )
    (root / "api-token").write_text("a" * 40)
    (root / "api-token").chmod(0o600)
    c = {
        "api_port": 54321,
        "web_dist": str(root / "dist"),
        "model_root": str(root / "model"),
        "assets": str(root / "assets.json"),
    }
    env, _ = local.settings_env(root, c, review=True)
    assert "VKA_TEXT_API_KEY" not in env
    assert env["VKA_API_SOURCES_ENABLED"] == "false"
    assert env["VKA_API_CHAT_ENABLED"] == "true"
    assert env["VKA_TEXT_MODEL_ID"] == "deepseek-flash"
    normal, _ = local.settings_env(root, c, review=False)
    assert normal["VKA_TEXT_API_KEY"] == "synthetic-key"
    assert normal["VKA_API_SOURCES_ENABLED"] == "true"


def test_malformed_text_config_does_not_accept_other_fields(root):
    local.write_new(root / "text-model.json", {"model_id": None, "api_key": None, "url": "other"})
    (root / "api-token").write_text("a" * 40)
    (root / "api-token").chmod(0o600)
    with pytest.raises(local.LocalError, match="invalid_text_configuration"):
        local.settings_env(root, {}, False)


def test_config_cannot_point_to_other_root_or_change_uid(root):
    value = {
        "format": 3,
        "uid": os.getuid(),
        "root": str(root),
        "pg_bin": "/pg",
        "redis_bin": "/redis",
        "web_dist": "/dist",
        "model_root": "/model",
        "assets": "/assets",
        "api_port": 8000,
        "system_id": "123",
        "ready": True,
        "restore_hold": True,
        "pg_config": {},
        "prerequisites": {},
    }
    path = root / "local.json"
    local.write_new(path, value)
    assert local.config(root)["restore_hold"] is True
    for field, val in (
        ("root", str(root.parent)),
        ("uid", os.getuid() + 1),
        ("ready", 1),
        ("restore_hold", "false"),
        ("api_port", True),
    ):
        altered = dict(value, **{field: val})
        path.write_text(json.dumps(altered))
        with pytest.raises(local.LocalError, match="invalid_stack_config"):
            local.config(root)


@pytest.mark.parametrize(
    "method,path,allowed",
    [
        ("GET", "/v1/topics", True),
        ("HEAD", "/app/", True),
        ("POST", "/v1/topics/t/search", True),
        ("POST", "/v1/topics/t/evidence/resolve", True),
        ("POST", "/v1/topics", False),
        ("POST", "/v1/topics/t/imports", False),
        ("POST", "/v1/topics/t/source-uploads/s/key", False),
        ("POST", "/v1/topics/t/search/extra", False),
        ("POST", "/v1/topics/t/search/", False),
        ("PUT", "/v1/topics/t/memory", False),
        ("DELETE", "/v1/topics/t", False),
        ("POST", "/v1/topics/%74/search", False),
    ],
)
def test_recovery_guard_blocks_business_writes_before_app(method, path, allowed):
    import asyncio

    import httpx
    from starlette.responses import JSONResponse

    calls = []

    async def application(scope, receive, send):
        calls.append(scope["path"])
        await JSONResponse({"read": True})(scope, receive, send)

    async def probe():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=local.ReviewOnly(application)),
            base_url="http://local.test",
        ) as client:
            response = await client.request(method, path)
            assert response.status_code == (200 if allowed else 409)
            if not allowed:
                assert response.json() == {"error": {"code": "restore_review_only"}}
                assert response.headers["cache-control"] == "no-store"

    asyncio.run(probe())
    assert bool(calls) is allowed


def test_partial_start_error_reaps_owned_pidfile_before_releasing_stack(root, monkeypatch):
    """Regression for the start-before-flag window; deterministic fault, not an OS signal test."""
    (root / "pgdata").mkdir(mode=0o700)
    (root / "socket").mkdir(mode=0o700)
    (root / "postgres.log").touch(mode=0o600)
    c = {"root": str(root), "pg_bin": "/owned-pg", "system_id": "123"}
    commands = []
    monkeypatch.setattr(local, "pg_configuration", lambda root: {})
    c["pg_config"] = {}
    monkeypatch.setattr(local, "binary", lambda c, name: name)
    expected = {
        "listen_addresses": "",
        "unix_socket_directories": str(root / "socket"),
        "unix_socket_permissions": "448",
        "port": "5432",
        "data_directory": str(root / "pgdata"),
        "config_file": str(root / "pgdata/postgresql.conf"),
        "hba_file": str(root / "pgdata/pg_hba.conf"),
        "ident_file": str(root / "pgdata/pg_ident.conf"),
        "external_pid_file": "",
        "logging_collector": "off",
        "archive_mode": "off",
        "restore_command": "",
        "shared_preload_libraries": "",
    }
    monkeypatch.setattr(
        local,
        "run_command",
        lambda args: (
            b"Database system identifier: 123\n"
            if args[0] == "pg_controldata"
            else expected[args[-1]].encode() + b"\n"
        ),
    )

    def pg(config, *args):
        commands.append(args[-1])
        if args[-1] == "start":
            (root / "pgdata/postmaster.pid").write_text("synthetic owned startup marker")
            raise local.LocalError("owned_command_failed")
        assert args[-1] == "stop"
        (root / "pgdata/postmaster.pid").unlink()

    monkeypatch.setattr(local, "pg", pg)
    with pytest.raises(local.LocalError, match="owned_command_failed"):
        with local.database(c):
            pytest.fail("partially failed start was accepted")
    assert commands == ["start", "stop"]
    assert not (root / "pgdata/postmaster.pid").exists()


def test_cancellation_delivery_waits_until_owned_lifecycle_section_finishes(monkeypatch):
    """Call installed handlers directly; never deliver real signals to pytest or other processes."""
    import signal

    observed, handlers = [], {}
    for value in (signal.SIGINT, signal.SIGTERM):
        handlers[value] = lambda signum, frame: observed.append(signum)

    def install(signum, callback):
        previous = handlers[signum]
        handlers[signum] = callback
        return previous

    monkeypatch.setattr(local.signal, "signal", install)
    with local.defer_signals():
        handlers[signal.SIGINT](signal.SIGINT, None)
        handlers[signal.SIGTERM](signal.SIGTERM, None)
        assert observed == []
        observed.append("owned_command_finished")
    assert observed == ["owned_command_finished", signal.SIGINT, signal.SIGTERM]


@pytest.mark.parametrize(
    "setting,changed",
    [
        ("data_directory", "/outside/data"),
        ("external_pid_file", "/outside/pid"),
        ("hba_file", "/outside/hba"),
        ("logging_collector", "on"),
        ("archive_mode", "on"),
    ],
)
def test_effective_pg_settings_rejected_before_start(root, monkeypatch, setting, changed):
    (root / "pgdata").mkdir(mode=0o700)
    (root / "socket").mkdir(mode=0o700)
    (root / "postgres.log").touch(mode=0o600)
    c = {"root": str(root), "pg_config": {}, "system_id": "123"}
    defaults = {
        "listen_addresses": "",
        "unix_socket_directories": str(root / "socket"),
        "unix_socket_permissions": "448",
        "port": "5432",
        "data_directory": str(root / "pgdata"),
        "config_file": str(root / "pgdata/postgresql.conf"),
        "hba_file": str(root / "pgdata/pg_hba.conf"),
        "ident_file": str(root / "pgdata/pg_ident.conf"),
        "external_pid_file": "",
        "logging_collector": "off",
        "archive_mode": "off",
        "restore_command": "",
        "shared_preload_libraries": "",
    }
    monkeypatch.setattr(local, "pg_configuration", lambda root: {})
    monkeypatch.setattr(local, "binary", lambda c, name: name)
    monkeypatch.setattr(
        local,
        "run_command",
        lambda args: (changed if args[-1] == setting else defaults[args[-1]]).encode() + b"\n",
    )
    monkeypatch.setattr(local, "pg", lambda *args: pytest.fail("PG must not start"))
    with pytest.raises(local.LocalError, match="postgres_endpoint_configuration_changed"):
        with local.database(c):
            pytest.fail("changed endpoint accepted")


def test_pg_file_content_drift_rejected_before_effective_configuration_read(root, monkeypatch):
    (root / "pgdata").mkdir(mode=0o700)
    (root / "socket").mkdir(mode=0o700)
    (root / "postgres.log").touch(mode=0o600)
    for name in ("postgresql.conf", "postgresql.auto.conf", "pg_hba.conf", "pg_ident.conf"):
        path = root / "pgdata" / name
        path.write_text("synthetic configuration")
        path.chmod(0o600)
    c = {"root": str(root), "pg_config": local.pg_configuration(root)}
    (root / "pgdata/postgresql.auto.conf").write_text("changed")
    monkeypatch.setattr(
        local, "run_command", lambda *args: pytest.fail("no command before hash check")
    )
    with pytest.raises(local.LocalError, match="postgres_config_changed"):
        with local.database(c):
            pytest.fail("changed file accepted")


@pytest.mark.parametrize("name", ["runs", "redis"])
def test_runtime_subdirectory_alias_rejected_before_dependencies(root, monkeypatch, name):
    from types import SimpleNamespace

    for child in ("runs", "redis"):
        if child != name:
            (root / child).mkdir(mode=0o700)
    outside = root.parent / "outside"
    outside.mkdir(mode=0o700)
    (root / name).symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(local, "config", lambda r: {"restore_hold": True})
    monkeypatch.setattr(
        local, "validate_inputs", lambda *args: pytest.fail("no dependency startup")
    )
    with pytest.raises(local.LocalError, match="symlink_path_denied"):
        local.serve(SimpleNamespace(root=root, review_only=True))
    assert list(outside.iterdir()) == []


def test_web_bytes_and_pinned_manifest_bind_restore_prerequisites(root, monkeypatch):
    import hashlib

    import vka_core.embedding_eval as embedding

    web = root / "web"
    web.mkdir(mode=0o700)
    index = web / "index.html"
    index.write_text("original build")
    assets = root / "assets.json"
    assets.write_text('{"test":"manifest bytes"}')
    monkeypatch.setattr(embedding, "ASSETS_SHA256", hashlib.sha256(assets.read_bytes()).hexdigest())
    monkeypatch.setattr(local, "version", lambda name: "locked-test-version")
    original = local.public_hash

    def public_hash(path, limit=64 * 1024**2):
        if (
            Path(path) == Path(local.__file__).with_name("pg_snapshot.py")
            and not Path(path).exists()
        ):
            return {"sha256": "0" * 64, "bytes": 0}
        return original(path, limit)

    monkeypatch.setattr(local, "public_hash", public_hash)
    c = {"web_dist": str(web), "assets": str(assets)}
    from types import SimpleNamespace

    pinned = SimpleNamespace(metadata={"Name": "pydantic-settings"}, version="first")
    monkeypatch.setattr(local, "distributions", lambda: [pinned])
    before = local.artifact_state(c)
    pinned.version = "changed"
    assert local.artifact_state(c)["installed"] != before["installed"]
    pinned.version = "first"
    index.write_text("different build")
    assert local.artifact_state(c)["web"] != before["web"]
    assets.write_text('{"test":"different model manifest"}')
    with pytest.raises(local.LocalError, match="unverified_model_manifest"):
        local.artifact_state(c)
