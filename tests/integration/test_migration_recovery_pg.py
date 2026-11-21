"""Exercise D4 recovery against two owned PostgreSQL 17 roots."""

import hashlib
import importlib.util
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from vka_core.migration_receipt import new_receipt, read_receipt, write_receipt
from vka_core.schema_upgrade import source_profile_sha256

SPEC = importlib.util.spec_from_file_location(
    "local_mvp_migration_recovery_pg", Path(__file__).parents[2] / "scripts/local_mvp.py"
)
local = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(local)


@pytest.fixture
def recovery_roots(pg_dsn):
    del pg_dsn  # Require the guarded, marked PG17 integration environment.
    pg_ctl = shutil.which("pg_ctl")
    if not pg_ctl:
        pytest.skip("PostgreSQL 17 binaries are not on PATH")
    pg_bin = Path(pg_ctl).resolve().parent
    version = subprocess.run(
        [str(pg_bin / "postgres"), "--version"],
        env=local.clean_env(),
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    if " 17." not in version:
        pytest.skip("PostgreSQL 17 is required for migration recovery integration")

    base = Path(tempfile.mkdtemp(prefix="vka-pg-dev042-recover-", dir="/private/tmp"))
    os.chmod(base, 0o700)
    marker = base / "DEV042_RECOVERY_CLUSTER"
    marker.touch(mode=0o600)
    roots = []
    try:
        for name in ("source", "target"):
            root = base / name
            root.mkdir(mode=0o700)
            roots.append(_initialize_root(root, pg_bin))
        yield roots
    finally:
        for root, _config, spec in roots:
            try:
                if local._migration_pg_running(spec):
                    local._migration_pg_control(spec, "-m", "fast", "-w", "stop", timeout=90)
            except local.LocalError:
                # Preserve any cluster whose identity can no longer be verified.
                raise
        for _root, _config, spec in roots:
            status = subprocess.run(
                [str(pg_bin / "pg_ctl"), "-D", spec["pgdata"], "status"],
                env=local.clean_env(),
                capture_output=True,
                check=False,
            )
            if status.returncode != 3 or (Path(spec["pgdata"]) / "postmaster.pid").exists():
                raise RuntimeError("marked PostgreSQL recovery cluster did not stop")
        info, marker_info = base.lstat(), marker.lstat()
        if (
            base.parent != Path("/private/tmp")
            or not base.name.startswith("vka-pg-dev042-recover-")
            or info.st_uid != os.getuid()
            or info.st_mode & 0o777 != 0o700
            or marker_info.st_uid != os.getuid()
            or marker_info.st_mode & 0o777 != 0o600
            or marker_info.st_size != 0
        ):
            raise RuntimeError("marked PostgreSQL recovery root is not safe to clean")
        shutil.rmtree(base)


def _initialize_root(root, pg_bin):
    socket_dir, redis_dir, pgdata = root / "socket", root / "redis", root / "pgdata"
    socket_dir.mkdir(mode=0o700)
    redis_dir.mkdir(mode=0o700)
    env = local.clean_env()
    subprocess.run(
        [
            str(pg_bin / "initdb"),
            "-D",
            str(pgdata),
            "-U",
            "vka_local",
            "--auth-local=trust",
            "--auth-host=reject",
            "--no-locale",
            "-E",
            "UTF8",
        ],
        env=env,
        capture_output=True,
        check=True,
        timeout=60,
    )
    with (pgdata / "postgresql.conf").open("a") as stream:
        stream.write(
            f"\nlisten_addresses = ''\nunix_socket_directories = '{socket_dir}'\n"
            "unix_socket_permissions = 0700\nport = 5432\nmax_connections = 30\n"
        )
    log_fd = os.open(root / "postgres.log", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(log_fd)
    pg_config = local.pg_configuration(root)
    spec = {
        "root": str(root),
        "pgdata": str(pgdata),
        "socket_dir": str(socket_dir),
        "pg_bin": str(pg_bin),
        "system_id": "pending",
    }
    spec["system_id"] = local._read_source_system_id(spec)
    identity = {
        "sha256": "a" * 64,
        "bytes": 1,
    }
    config = {
        "format": local.FORMAT,
        "uid": os.getuid(),
        "root": str(root),
        "pg_bin": str(pg_bin),
        "redis_bin": str(root / "redis-server"),
        "web_dist": str(root / "web"),
        "model_root": str(root / "model"),
        "assets": str(root / "assets"),
        "api_port": 19000 + (1 if root.name == "target" else 0),
        "system_id": spec["system_id"],
        "restore_hold": root.name == "target",
        "ready": True,
        "pg_config": pg_config,
        "prerequisites": {
            "assets": identity,
            "web": {"index.html": identity},
            "installed": {"voice-knowledge-assistant": "0.37.0"},
            "python": "3.11.0",
            "launcher": identity,
            "snapshot_helper": identity,
            "pyproject": identity,
            "uv_lock": identity,
        },
    }
    local.write_new(root / "local.json", config)
    return root, config, spec


def _make_receipt(roots, *, phase, marker_state="closed", target_system_id=None):
    (source, source_config, source_spec), (target, target_config, target_spec) = roots
    source_raw = local.read_private(source / "local.json")
    source_info, target_info = source.stat(), target.stat()
    receipt = new_receipt(
        source={
            "root": str(source),
            "device": source_info.st_dev,
            "inode": source_info.st_ino,
            "system_id": source_spec["system_id"],
            "config_sha256": hashlib.sha256(source_raw).hexdigest(),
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
    actual_target_system_id = target_system_id or target_spec["system_id"]
    receipt = dict(receipt, target_system_id=actual_target_system_id)
    digest = write_receipt(target, receipt, expected_sha256=digest)
    receipt = dict(
        receipt,
        phase="restored",
        source_snapshot_sha256="3" * 64,
        target_snapshot_sha256="4" * 64,
        comparison_report_sha256="5" * 64,
        source_inventory_sha256="6" * 64,
        target_inventory_sha256="7" * 64,
    )
    digest = write_receipt(target, receipt, expected_sha256=digest)
    if phase == "migrating":
        receipt = dict(receipt, phase="migrating")
        digest = write_receipt(target, receipt, expected_sha256=digest)
    target_config = dict(
        target_config,
        system_id=actual_target_system_id,
        **{local.MIGRATION_CONFIG_KEY: digest},
    )
    local.update_config(target, target_config)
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
        "state": marker_state,
    }
    local.write_new(source / "migration-admission.json", admission)
    return receipt, digest


def _assert_stopped(spec, pg_bin):
    status = subprocess.run(
        [str(pg_bin / "pg_ctl"), "-D", spec["pgdata"], "status"],
        env=local.clean_env(),
        capture_output=True,
        check=False,
    )
    assert status.returncode == 3
    assert not (Path(spec["pgdata"]) / "postmaster.pid").exists()
    assert not list(Path(spec["socket_dir"]).iterdir())


def _probe_app_admission(root, spec):
    local._migration_pg_control(
        spec, "-l", str(Path(root) / "postgres.log"), "-w", "start", timeout=90
    )
    try:
        assert local._root_database_admission(root) is False
        with pytest.raises(psycopg.OperationalError):
            psycopg.connect(
                make_conninfo(
                    host=str(Path(root) / "socket"),
                    port=5432,
                    user="vka_local",
                    dbname="postgres",
                    connect_timeout=3,
                )
            )
    finally:
        local._migration_pg_control(spec, "-m", "fast", "-w", "stop", timeout=90)


def test_migrate_recover_stops_running_restored_target_and_keeps_retryable(recovery_roots):
    roots = recovery_roots
    (source, _source_config, source_spec), (target, _target_config, target_spec) = roots
    receipt, digest = _make_receipt(roots, phase="restored")
    local._migration_pg_control(
        target_spec, "-l", str(target / "postgres.log"), "-w", "start", timeout=90
    )

    result = local.migrate_recover(
        type("Args", (), {"root": target, "expected_receipt_sha256": digest})()
    )

    current, current_digest = read_receipt(target)
    assert result["status"] == "migration_not_started_retry_allowed"
    assert current["phase"] == "restored" and current_digest == digest
    assert current["target_system_id"] == receipt["target_system_id"]
    marker = local.read_json(source / "migration-admission.json")
    assert marker["state"] == "closed"
    _assert_stopped(source_spec, Path(source_spec["pg_bin"]))
    _assert_stopped(target_spec, Path(target_spec["pg_bin"]))
    _probe_app_admission(source, source_spec)
    _probe_app_admission(target, target_spec)


def test_migrate_recover_interrupted_sql006_closes_both_and_fails_target(recovery_roots):
    roots = recovery_roots
    (source, _source_config, source_spec), (target, _target_config, target_spec) = roots
    _receipt, digest = _make_receipt(roots, phase="migrating", marker_state="opening")
    for root, _config, spec in roots:
        local._migration_pg_control(
            spec, "-l", str(Path(root) / "postgres.log"), "-w", "start", timeout=90
        )

    result = local.migrate_recover(
        type("Args", (), {"root": target, "expected_receipt_sha256": digest})()
    )

    failed, failed_digest = read_receipt(target)
    persisted_config = local.read_json(target / "local.json")
    marker = local.read_json(source / "migration-admission.json")
    assert result["status"] == "migration_interruption_recovered"
    assert result["new_target_required_for_retry"] is True
    assert failed["phase"] == "failed"
    assert failed["manual_recovery_required"] is True
    assert persisted_config[local.MIGRATION_CONFIG_KEY] == failed_digest
    assert marker["state"] == "closed"
    _assert_stopped(source_spec, Path(source_spec["pg_bin"]))
    _assert_stopped(target_spec, Path(target_spec["pg_bin"]))
    _probe_app_admission(source, source_spec)
    _probe_app_admission(target, target_spec)


def test_migrate_recover_rejects_target_system_id_mismatch_without_opening_target(
    recovery_roots,
):
    roots = recovery_roots
    (source, _source_config, source_spec), (target, target_config, target_spec) = roots
    wrong_system_id = str(int(target_spec["system_id"]) + 1)
    _receipt, digest = _make_receipt(
        roots, phase="migrating", marker_state="closing", target_system_id=wrong_system_id
    )
    target_config.update(
        system_id=wrong_system_id,
        **{local.MIGRATION_CONFIG_KEY: digest},
    )
    local.update_config(target, target_config)

    with pytest.raises(local.LocalError, match="source_database_identity_mismatch"):
        local.migrate_recover(
            type("Args", (), {"root": target, "expected_receipt_sha256": digest})()
        )

    marker = local.read_json(source / "migration-admission.json")
    assert marker["state"] == "closing"
    _assert_stopped(source_spec, Path(source_spec["pg_bin"]))
    _assert_stopped(target_spec, Path(target_spec["pg_bin"]))
    _probe_app_admission(source, source_spec)
    local._migration_pg_control(
        target_spec, "-l", str(target / "postgres.log"), "-w", "start", timeout=90
    )
    try:
        assert local._root_database_admission(target) is True
    finally:
        local._migration_pg_control(target_spec, "-m", "fast", "-w", "stop", timeout=90)
