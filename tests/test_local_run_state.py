"""Regression tests for private service-run state and explicit recovery evidence."""

import hashlib
import json
import os
import stat
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from vka_core import local_run_state as rs

RUN_ID = "run-123"
NEXT_ID = "run-456"
GROUP_EXIT = {"pid_exited": True, "group_gone": True}
PG_EXIT = {
    "pg_status_stopped": True,
    "postmaster_pid_absent": True,
    "pg_socket_absent": True,
    "pid_exited": True,
}
ALL_EXIT = PG_EXIT | {
    "all_groups_gone": True,
    "all_pids_exited": True,
    "api_port_free": True,
    "redis_socket_absent": True,
}
STARTUP_EXIT = ALL_EXIT | {
    "startup_gate_held": True,
    "no_service_process_alive": True,
    "parent_pipe_eof": True,
}
RECONCILE = ALL_EXIT | {"api_port_free": True, "redis_socket_absent": True}


def identity(role, *, pid=None, start=123456789):
    selected_pid = pid if pid is not None else 300 + rs.ROLES.index(role)
    return {
        "pid": selected_pid,
        "pgid": None if role == "postgres" else selected_pid,
        "os_start_ns": start,
        "exe_path": "/bin/synthetic",
        "exe_sha256": "0" * 64,
        "argv_sha256": "a" * 64,
    }


def prepared_process():
    return {**dict.fromkeys(rs._IDENTITY | {"exit_code"}), "state": "prepared"}


def manifest(state="prepared", *, gate="held", review=False, processes=None, reconciliation=None):
    return {
        "format": 2,
        "root": "/private/example",
        "root_dev": 0,
        "root_ino": 17,
        "run_id": RUN_ID,
        "endpoint_context_sha256": None,
        "state": state,
        "review_only": review,
        "startup_gate": gate,
        "reconciliation": reconciliation,
        "processes": processes or {role: prepared_process() for role in rs.ROLES},
    }


@pytest.fixture
def root(tmp_path):
    path = tmp_path / "private-root"
    path.mkdir(mode=0o700)
    path.chmod(0o700)
    return path


def manifest_path(root, run_id=RUN_ID):
    return root / "runs" / run_id / "service-run.json"


def register_all(root, run_id=RUN_ID, *, review=False):
    digest = rs.create_run(root, run_id, review_only=review)
    digest = rs.update_run(root, run_id, expected_sha256=digest, state="starting")
    roles = rs.ROLES[:3] if review else rs.ROLES
    for role in roles:
        digest = rs.update_run(
            root,
            run_id,
            expected_sha256=digest,
            state="registered",
            role=role,
            identity=identity(role),
        )
    return digest, roles


def start_all(root, run_id=RUN_ID, *, review=False):
    digest, roles = register_all(root, run_id, review=review)
    digest = rs.update_run(root, run_id, expected_sha256=digest, state="running")
    for role in roles:
        digest = rs.update_run(root, run_id, expected_sha256=digest, state="running", role=role)
    return digest, roles


def stop_all(root, run_id=RUN_ID, *, review=False):
    digest, roles = start_all(root, run_id, review=review)
    digest = rs.update_run(root, run_id, expected_sha256=digest, state="stopping")
    for role in reversed(roles):
        digest = rs.update_run(root, run_id, expected_sha256=digest, state="stopping", role=role)
        evidence = PG_EXIT if role == "postgres" else GROUP_EXIT
        digest = rs.update_run(
            root,
            run_id,
            expected_sha256=digest,
            state="stopped",
            role=role,
            evidence=evidence,
            exit_code=0,
        )
    digest = rs.update_run(root, run_id, expected_sha256=digest, state="stopped", evidence=ALL_EXIT)
    return digest


def recovery_evidence(manifest_sha, run_id=RUN_ID, *, scan_sha="b" * 64, **changes):
    return (
        RECONCILE
        | {
            "unregistered_child_scan_sha256": scan_sha,
            "scan_manifest_sha256": manifest_sha,
            "scan_run_id": run_id,
        }
        | changes
    )


def test_create_uses_private_files_and_records_root_identity(root):
    digest = rs.create_run(root, RUN_ID)
    path = manifest_path(root)
    value, actual = rs.read_run(root, RUN_ID)
    assert digest == actual == hashlib.sha256(path.read_bytes()).hexdigest()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.parent.parent.stat().st_mode) == 0o700
    assert (value["root"], value["root_dev"], value["root_ino"]) == (
        str(root),
        root.stat().st_dev,
        root.stat().st_ino,
    )
    assert value["startup_gate"] == "held"
    assert set(value["processes"]) == set(rs.ROLES)
    with pytest.raises(rs.RunStateError, match="run_manifest_exists"):
        rs.create_run(root, RUN_ID)


def test_create_publishes_only_a_complete_run_directory(root, monkeypatch):
    endpoint = {"format": 1, "run_id": RUN_ID, "api_port": 54321}
    original_rename = rs.os.rename
    published = []

    def inspect_then_rename(source, destination, *, src_dir_fd, dst_dir_fd):
        assert source.startswith(".pending-run-")
        assert destination == RUN_ID
        staging = root / "runs" / source
        assert set(os.listdir(staging)) == {"service-endpoints.json", "service-run.json"}
        staged_manifest = json.loads((staging / "service-run.json").read_text())
        assert staged_manifest["run_id"] == RUN_ID
        assert staged_manifest["endpoint_context_sha256"] == hashlib.sha256(
            (staging / "service-endpoints.json").read_bytes()
        ).hexdigest()
        assert not (root / "runs" / RUN_ID).exists()
        published.append(source)
        return original_rename(
            source,
            destination,
            src_dir_fd=src_dir_fd,
            dst_dir_fd=dst_dir_fd,
        )

    monkeypatch.setattr(rs.os, "rename", inspect_then_rename)
    digest = rs.create_run(root, RUN_ID, endpoint_context=endpoint)

    assert len(published) == 1
    assert rs.read_run(root, RUN_ID)[1] == digest
    assert not list((root / "runs").glob(".pending-run-*"))


def test_create_cleans_staging_directory_when_manifest_write_is_interrupted(root, monkeypatch):
    endpoint = {"format": 1, "run_id": RUN_ID, "api_port": 54321}

    def interrupt_manifest_write(*_args, **_kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(rs, "_write_file", interrupt_manifest_write)
    with pytest.raises(KeyboardInterrupt):
        rs.create_run(root, RUN_ID, endpoint_context=endpoint)

    assert not (root / "runs" / RUN_ID).exists()
    assert not list((root / "runs").glob(".pending-run-*"))


def test_invalid_pending_directory_closes_open_descriptor(root, monkeypatch):
    runs = root / "runs"
    runs.mkdir(mode=0o700)
    name = ".pending-run-" + "a" * 32
    (runs / name).mkdir(mode=0o755)
    os.chmod(runs / name, 0o755)
    opened = []
    original = rs.os.open

    def track(*args, **kwargs):
        fd = original(*args, **kwargs)
        if args[0] == name:
            opened.append(fd)
        return fd

    runs_fd = os.open(runs, os.O_RDONLY | os.O_DIRECTORY)
    try:
        monkeypatch.setattr(rs.os, "open", track)
        with pytest.raises(rs.RunStateError):
            rs._pending_run_dir(runs_fd, name)
        assert len(opened) == 1
        with pytest.raises(OSError):
            os.fstat(opened[0])
    finally:
        os.close(runs_fd)


def test_create_removes_private_unpublished_staging_directory_after_crash(root):
    runs = root / "runs"
    runs.mkdir(mode=0o700)
    staging = runs / (".pending-run-" + "a" * 32)
    staging.mkdir(mode=0o700)
    partial = staging / "service-run.json"
    partial.write_bytes(b'{"format":2')
    partial.chmod(0o600)

    rs.create_run(root, NEXT_ID)

    assert not staging.exists()
    assert rs.read_run(root, NEXT_ID)[0]["state"] == "prepared"


def test_create_cleans_staging_hardlink_left_by_interrupted_publish(root):
    runs = root / "runs"
    runs.mkdir(mode=0o700)
    staging = runs / (".pending-run-" + "c" * 32)
    staging.mkdir(mode=0o700)
    temporary = staging / (".state-" + "d" * 32)
    temporary.write_bytes(b'{"format":2')
    temporary.chmod(0o600)
    os.link(temporary, staging / "service-run.json")
    assert temporary.stat().st_nlink == 2

    rs.create_run(root, NEXT_ID)

    assert not staging.exists()
    assert rs.read_run(root, NEXT_ID)[0]["state"] == "prepared"


def test_create_preserves_staging_hardlink_with_an_external_name(root):
    runs = root / "runs"
    runs.mkdir(mode=0o700)
    staging = runs / (".pending-run-" + "e" * 32)
    staging.mkdir(mode=0o700)
    temporary = staging / (".state-" + "f" * 32)
    temporary.write_bytes(b'{"format":2')
    temporary.chmod(0o600)
    os.link(temporary, staging / "service-run.json")
    outside = root / "outside-link"
    os.link(temporary, outside)

    with pytest.raises(rs.RunRecoveryRequired, match="run_staging_contents_invalid"):
        rs.create_run(root, NEXT_ID)

    assert staging.exists()
    assert outside.exists()
    assert temporary.stat().st_nlink == 3
    assert not (runs / NEXT_ID).exists()


def test_create_keeps_run_published_if_interrupted_after_atomic_rename(root, monkeypatch):
    original_rename = rs.os.rename

    def rename_then_interrupt(source, destination, *, src_dir_fd, dst_dir_fd):
        original_rename(
            source,
            destination,
            src_dir_fd=src_dir_fd,
            dst_dir_fd=dst_dir_fd,
        )
        raise KeyboardInterrupt

    monkeypatch.setattr(rs.os, "rename", rename_then_interrupt)
    with pytest.raises(KeyboardInterrupt):
        rs.create_run(root, RUN_ID)

    assert rs.read_run(root, RUN_ID)[0]["state"] == "prepared"
    assert not list((root / "runs").glob(".pending-run-*"))


def test_create_refuses_unknown_content_in_unpublished_staging_directory(root):
    runs = root / "runs"
    runs.mkdir(mode=0o700)
    staging = runs / (".pending-run-" + "b" * 32)
    staging.mkdir(mode=0o700)
    unknown = staging / "operator-data"
    unknown.write_text("preserve")
    unknown.chmod(0o600)

    with pytest.raises(rs.RunRecoveryRequired, match="run_staging_contents_invalid"):
        rs.create_run(root, NEXT_ID)

    assert unknown.read_text() == "preserve"
    assert not (runs / NEXT_ID).exists()


def test_create_publishes_bound_endpoint_context_before_run_manifest(root):
    endpoint = {"format": 1, "run_id": RUN_ID, "api_port": 54321}
    digest = rs.create_run(root, RUN_ID, endpoint_context=endpoint)
    manifest, manifest_sha = rs.read_run(root, RUN_ID)
    raw_context = (root / "runs" / RUN_ID / "service-endpoints.json").read_bytes()
    assert manifest["state"] == "prepared"
    assert manifest["endpoint_context_sha256"] == hashlib.sha256(raw_context).hexdigest()
    assert json.loads(raw_context) == endpoint
    assert manifest_sha == digest
    assert os.stat(root / "runs" / RUN_ID / "service-endpoints.json").st_mode & 0o777 == 0o600


def test_create_rejects_endpoint_context_digest_mismatch(root):
    with pytest.raises(rs.RunStateError, match="invalid_run_location"):
        rs.create_run(
            root,
            RUN_ID,
            endpoint_context_sha256="0" * 64,
            endpoint_context={"format": 1, "run_id": RUN_ID},
        )
    assert not (root / "runs" / RUN_ID).exists()


def test_legacy_format_one_terminal_manifest_remains_readable_for_next_run(root):
    stop_all(root)
    path = manifest_path(root)
    value = json.loads(path.read_bytes())
    value["format"] = 1
    value.pop("endpoint_context_sha256")
    path.write_bytes(rs._canonical(value))
    legacy, _ = rs.read_run(root, RUN_ID)
    assert legacy["format"] == 1
    assert "endpoint_context_sha256" not in legacy
    rs.create_run(root, NEXT_ID)
    created, _ = rs.read_run(root, NEXT_ID)
    assert created["format"] == 2


def test_create_syncs_each_parent_before_publishing_child(root, monkeypatch):
    original = os.fsync
    synced_dirs = []

    def record(fd):
        info = os.fstat(fd)
        if stat.S_ISDIR(info.st_mode):
            synced_dirs.append(info.st_ino)
        return original(fd)

    monkeypatch.setattr(os, "fsync", record)
    rs.create_run(root, RUN_ID)
    root_inode = root.stat().st_ino
    runs_inode = (root / "runs").stat().st_ino
    run_inode = (root / "runs" / RUN_ID).stat().st_ino
    root_sync = synced_dirs.index(root_inode)
    runs_syncs = [i for i, inode in enumerate(synced_dirs) if inode == runs_inode]
    run_sync = synced_dirs.index(run_inode)
    assert len(runs_syncs) == 3
    assert root_sync < runs_syncs[0] < runs_syncs[1] < run_sync < runs_syncs[-1]


def test_normal_lifecycle_keeps_one_way_start_gate_and_shutdown_order(root):
    digest, roles = register_all(root)
    value, _ = rs.read_run(root, RUN_ID)
    assert value["startup_gate"] == "held"
    digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="running")
    value, _ = rs.read_run(root, RUN_ID)
    assert value["startup_gate"] == "released"
    with pytest.raises(rs.RunStateError, match="invalid_run_transition"):
        rs.update_run(root, RUN_ID, expected_sha256=digest, state="failed", evidence=STARTUP_EXIT)
    for role in roles:
        digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="running", role=role)
    digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="stopping")
    with pytest.raises(rs.RunStateError, match="run_shutdown_order"):
        rs.update_run(root, RUN_ID, expected_sha256=digest, state="stopping", role="postgres")
    for role in reversed(roles):
        digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="stopping", role=role)
        digest = rs.update_run(
            root,
            RUN_ID,
            expected_sha256=digest,
            state="stopped",
            role=role,
            evidence=PG_EXIT if role == "postgres" else GROUP_EXIT,
            exit_code=0,
        )
    digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="stopped", evidence=ALL_EXIT)
    assert rs.read_run(root, RUN_ID)[0]["state"] == "stopped"


def test_review_run_keeps_workers_unstarted(root):
    digest, roles = register_all(root, review=True)
    assert roles == ("postgres", "redis", "api")
    digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="running")
    for role in roles:
        digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="running", role=role)
    assert rs.read_run(root, RUN_ID)[0]["processes"]["sources"]["state"] == "prepared"


def test_starting_cannot_fail_after_gate_release(root):
    digest, _ = register_all(root)
    digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="running")
    value, _ = rs.read_run(root, RUN_ID)
    assert value["startup_gate"] == "released"
    with pytest.raises(rs.RunStateError, match="invalid_run_transition"):
        rs.update_run(root, RUN_ID, expected_sha256=digest, state="failed", evidence=STARTUP_EXIT)


def test_starting_failure_requires_held_gate_and_no_live_services(root):
    digest = rs.create_run(root, RUN_ID)
    digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="starting")
    digest = rs.update_run(
        root, RUN_ID, expected_sha256=digest, state="failed", evidence=STARTUP_EXIT
    )
    value, _ = rs.read_run(root, RUN_ID)
    assert value["state"] == "failed" and value["startup_gate"] == "held"


@pytest.mark.parametrize("role", ["redis", "postgres"])
def test_false_exit_probe_persists_unknown_and_manual_recovery_in_one_cas(root, role):
    digest, roles = start_all(root)
    digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="stopping")
    for candidate in reversed(roles):
        if candidate == role:
            break
        digest = rs.update_run(
            root, RUN_ID, expected_sha256=digest, state="stopping", role=candidate
        )
        digest = rs.update_run(
            root,
            RUN_ID,
            expected_sha256=digest,
            state="stopped",
            role=candidate,
            evidence=PG_EXIT if candidate == "postgres" else GROUP_EXIT,
            exit_code=0,
        )
    digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="stopping", role=role)
    evidence = dict(PG_EXIT if role == "postgres" else GROUP_EXIT)
    evidence[next(iter(evidence))] = False
    with pytest.raises(rs.RunRecoveryRequired, match="run_exit_unverified"):
        rs.update_run(
            root, RUN_ID, expected_sha256=digest, state="stopped", role=role, evidence=evidence
        )
    state, new_digest = rs.read_run(root, RUN_ID)
    assert new_digest != digest
    assert state["state"] == "manual_recovery_required"
    assert state["processes"][role]["state"] == "unknown"
    assert state["processes"][role]["exit_code"] is None


def test_identityless_unknown_cannot_be_reconciled_from_manifest_alone(root):
    digest = rs.create_run(root, RUN_ID)
    digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="starting")
    digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="unknown", role="sources")
    before, _ = rs.read_run(root, RUN_ID)
    assert before["processes"]["sources"]["pid"] is None
    evidence = recovery_evidence(digest)
    with pytest.raises(rs.RunStateError, match="run_evidence_required"):
        rs.reconcile_run(root, RUN_ID, expected_sha256=digest, confirm_run_id=RUN_ID, evidence=None)
    with pytest.raises(rs.RunStateError, match="run_recovery_scan_unbound"):
        rs.reconcile_run(
            root,
            RUN_ID,
            expected_sha256=digest,
            confirm_run_id=RUN_ID,
            evidence=recovery_evidence("f" * 64),
        )
    assert rs.read_run(root, RUN_ID)[1] == digest
    rs.reconcile_run(
        root,
        RUN_ID,
        expected_sha256=digest,
        confirm_run_id=RUN_ID,
        evidence=evidence,
    )
    after, _ = rs.read_run(root, RUN_ID)
    assert after["state"] == "reconciled_failed"
    assert after["processes"]["sources"]["state"] == "unknown"
    assert after["reconciliation"]["scan_manifest_sha256"] == digest
    assert after["reconciliation"]["unregistered_child_scan_sha256"] == "b" * 64


def test_explicit_reconcile_requires_every_scan_and_process_probe(root):
    digest = rs.create_run(root, RUN_ID)
    digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="manual_recovery_required")
    evidence = recovery_evidence(digest)
    with pytest.raises(rs.RunStateError, match="run_confirmation_required"):
        rs.reconcile_run(
            root, RUN_ID, expected_sha256=digest, confirm_run_id="wrong", evidence=evidence
        )
    with pytest.raises(rs.RunStateError, match="run_evidence_required"):
        rs.reconcile_run(
            root,
            RUN_ID,
            expected_sha256=digest,
            confirm_run_id=RUN_ID,
            evidence={k: v for k, v in evidence.items() if k != "unregistered_child_scan_sha256"},
        )
    assert rs.read_run(root, RUN_ID)[1] == digest
    rs.reconcile_run(
        root,
        RUN_ID,
        expected_sha256=digest,
        confirm_run_id=RUN_ID,
        evidence=evidence,
    )


def test_terminal_run_recovery_block_blocks_restart_and_reconcile_preserves_terminal(root):
    digest = stop_all(root)
    original, _ = rs.read_run(root, RUN_ID)
    block_sha = rs.create_recovery_block(
        root,
        RUN_ID,
        expected_sha256=digest,
        scan_sha256="c" * 64,
        reason="residual_process",
    )
    block, actual_block_sha = rs.read_recovery_block(root, RUN_ID)
    assert block_sha == actual_block_sha
    assert block["state"] == "blocked" and block["run_manifest_sha256"] == digest
    with pytest.raises(rs.RunRecoveryRequired, match="run_restart_blocked"):
        rs.create_run(root, NEXT_ID)
    evidence = recovery_evidence(digest, scan_sha="d" * 64)
    rs.reconcile_run(
        root,
        RUN_ID,
        expected_sha256=digest,
        confirm_run_id=RUN_ID,
        evidence=evidence,
        expected_block_sha256=block_sha,
    )
    final, _ = rs.read_run(root, RUN_ID)
    cleared, _ = rs.read_recovery_block(root, RUN_ID)
    assert final == original and final["state"] == "stopped"
    assert cleared["state"] == "cleared"
    assert cleared["format"] == 2
    assert cleared["cleared_by"]["run_manifest_sha256"] == digest
    assert cleared["cleared_by"]["previous_block_sha256"] == block_sha
    rs.create_run(root, NEXT_ID)


def test_terminal_recovery_block_is_bound_to_manifest(root):
    digest = stop_all(root)
    with pytest.raises(rs.RunStateError, match="run_manifest_changed"):
        rs.create_recovery_block(
            root, RUN_ID, expected_sha256="f" * 64, scan_sha256="c" * 64, reason="residual_process"
        )
    block = rs.create_recovery_block(
        root, RUN_ID, expected_sha256=digest, scan_sha256="c" * 64, reason="stale_endpoint"
    )
    evidence = recovery_evidence(digest, scan_sha="d" * 64)
    with pytest.raises(rs.RunRecoveryRequired, match="run_evidence_required"):
        rs.reconcile_run(
            root,
            RUN_ID,
            expected_sha256=digest,
            confirm_run_id=RUN_ID,
            evidence={k: v for k, v in evidence.items() if k != "api_port_free"},
            expected_block_sha256=block,
        )
    assert rs.read_recovery_block(root, RUN_ID)[1] == block


def test_recovery_snapshot_checks_manifest_and_block_under_one_f1_lock(root):
    digest = stop_all(root)
    manifest, actual, block, block_sha = rs.verify_recovery_snapshot(
        root,
        RUN_ID,
        expected_manifest_sha256=digest,
        expected_block_sha256=None,
    )
    assert actual == digest and manifest["state"] == "stopped"
    assert block is None and block_sha is None

    created = rs.create_recovery_block(
        root,
        RUN_ID,
        expected_sha256=digest,
        scan_sha256="c" * 64,
        reason="residual_process",
    )
    with pytest.raises(rs.RunRecoveryRequired, match="run_recovery_snapshot_changed"):
        rs.verify_recovery_snapshot(
            root,
            RUN_ID,
            expected_manifest_sha256=digest,
            expected_block_sha256=None,
        )
    manifest, actual, block, block_sha = rs.verify_recovery_snapshot(
        root,
        RUN_ID,
        expected_manifest_sha256=digest,
        expected_block_sha256=created,
    )
    assert actual == digest and manifest["state"] == "stopped"
    assert block["state"] == "blocked" and block_sha == created
    assert rs.read_run(root, RUN_ID)[1] == digest


def test_terminal_states_are_irreversible(root):
    digest = stop_all(root)
    for state in ("starting", "running", "stopping", "failed", "manual_recovery_required"):
        with pytest.raises(rs.RunStateError):
            rs.update_run(root, RUN_ID, expected_sha256=digest, state=state)


def test_all_known_process_identities_are_unique_even_after_failure():
    records = {role: prepared_process() for role in rs.ROLES}
    records["api"] = identity("api") | {"state": "failed", "exit_code": 1}
    records["redis"] = identity("redis") | {"state": "stopped", "exit_code": 0}
    value = manifest("failed", gate="released", processes=records)
    value["processes"]["redis"]["pid"] = value["processes"]["api"]["pid"]
    value["processes"]["redis"]["os_start_ns"] = value["processes"]["api"]["os_start_ns"]
    with pytest.raises(rs.RunStateError, match="duplicate_process_identity"):
        rs.validate_manifest(value)


def test_pid_reuse_is_allowed_only_when_os_start_time_differs():
    records = {role: prepared_process() for role in rs.ROLES}
    records["api"] = identity("api", pid=444) | {"state": "failed", "exit_code": 1}
    records["redis"] = identity("redis", pid=444, start=987654321) | {
        "state": "stopped",
        "exit_code": 0,
    }
    value = manifest("failed", gate="released", processes=records)
    rs.validate_manifest(value)


@pytest.mark.parametrize(
    "field", ["pid", "pgid", "os_start_ns", "exe_path", "exe_sha256", "argv_sha256"]
)
def test_registered_process_identity_fields_are_required(field):
    value = manifest("starting")
    value["processes"]["api"] = identity("api") | {"state": "registered", "exit_code": None}
    value["processes"]["api"][field] = None
    with pytest.raises(rs.RunStateError):
        rs.validate_manifest(value)


@pytest.mark.parametrize(
    "mutation",
    [
        "truncated",
        "duplicate_key",
        "unknown_key",
        "missing_role",
        "non_object",
        "oversize",
        "wrong_inode",
        "invalid_utf8",
    ],
)
def test_corrupt_manifest_is_preserved_and_requires_recovery(root, mutation):
    digest = rs.create_run(root, RUN_ID)
    path = manifest_path(root)
    raw = path.read_bytes()
    document = json.loads(raw)
    document["processes"].pop("sources")
    bad = {
        "truncated": raw[:20],
        "duplicate_key": b'{"state":"starting",' + raw[1:],
        "unknown_key": b'{"other":0,' + raw[1:],
        "missing_role": json.dumps(document).encode(),
        "non_object": b"[]",
        "oversize": b" " * (rs._LIMIT + 1),
        "wrong_inode": json.dumps(json.loads(raw) | {"root_ino": root.stat().st_ino + 1}).encode(),
        "invalid_utf8": b"\xff",
    }[mutation]
    path.write_bytes(bad)
    with pytest.raises(rs.RunRecoveryRequired) as error:
        rs.read_run(root, RUN_ID)
    assert error.value.state == "manual_recovery_required"
    with pytest.raises(rs.RunRecoveryRequired):
        rs.create_run(root, NEXT_ID)
    assert path.read_bytes() == bad
    assert digest != hashlib.sha256(bad).hexdigest()


@pytest.mark.parametrize(
    "kind",
    [
        "symlink_file",
        "symlink_run_dir",
        "symlink_runs_dir",
        "fifo",
        "file_mode",
        "dir_mode",
        "foreign_file",
    ],
)
def test_unsafe_manifest_paths_fail_closed(root, kind, monkeypatch):
    rs.create_run(root, RUN_ID)
    path = manifest_path(root)
    if kind == "symlink_file":
        target = path.with_suffix(".saved")
        path.rename(target)
        path.symlink_to(target)
    elif kind == "symlink_run_dir":
        target = path.parent.with_name("saved")
        path.parent.rename(target)
        path.parent.symlink_to(target, target_is_directory=True)
    elif kind == "symlink_runs_dir":
        target = path.parent.parent.with_name("saved-runs")
        path.parent.parent.rename(target)
        path.parent.parent.symlink_to(target, target_is_directory=True)
    elif kind == "fifo":
        path.unlink()
        os.mkfifo(path, mode=0o600)
    elif kind in ("file_mode", "dir_mode"):
        (path if kind == "file_mode" else path.parent).chmod(
            0o640 if kind == "file_mode" else 0o750
        )
    else:
        original = os.fstat
        inode = path.stat().st_ino

        def fake(fd):
            info = original(fd)
            if info.st_ino == inode:
                fields = list(info)
                fields[stat.ST_UID] += 1
                return os.stat_result(fields)
            return info

        monkeypatch.setattr(os, "fstat", fake)
    with pytest.raises(rs.RunRecoveryRequired):
        rs.read_run(root, RUN_ID)


@pytest.mark.parametrize("mode", ["partial_write", "file_fsync", "replace", "dir_fsync"])
def test_interrupted_update_never_exposes_partial_json(root, monkeypatch, mode):
    digest = rs.create_run(root, RUN_ID)
    path = manifest_path(root)
    before = path.read_bytes()
    original_fsync = os.fsync
    original_fdopen = os.fdopen

    def fail_sync(fd):
        if mode in ("file_fsync", "dir_fsync"):
            info = os.fstat(fd)
            if mode == "file_fsync" and stat.S_ISREG(info.st_mode) and info.st_size != 0:
                raise OSError("private diagnostic")
            if mode == "dir_fsync" and stat.S_ISDIR(info.st_mode):
                raise OSError("private diagnostic")
        return original_fsync(fd)

    if mode == "partial_write":

        @contextmanager
        def partial(descriptor, file_mode):
            with original_fdopen(descriptor, file_mode) as stream:
                if file_mode != "wb":
                    yield stream
                else:

                    def write(data):
                        stream.write(data[:20])
                        stream.flush()
                        assert path.read_bytes() == before
                        raise OSError("private diagnostic")

                    yield SimpleNamespace(fileno=stream.fileno, write=write)

        monkeypatch.setattr(os, "fdopen", partial)
    if mode in ("file_fsync", "dir_fsync"):
        monkeypatch.setattr(os, "fsync", fail_sync)
    if mode == "replace":
        monkeypatch.setattr(
            os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("private diagnostic"))
        )
    with pytest.raises(rs.RunStateError) as error:
        rs.update_run(root, RUN_ID, expected_sha256=digest, state="starting")
    assert "private diagnostic" not in str(error.value)
    if mode == "dir_fsync":
        assert json.loads(path.read_bytes())["state"] == "starting"
        assert rs.read_run(root, RUN_ID)[0]["state"] == "starting"
    else:
        assert path.read_bytes() == before
    assert not list(path.parent.glob(".state-*"))


def test_compare_and_swap_serializes_read_and_publish_under_root_lock(root, monkeypatch):
    digest = rs.create_run(root, RUN_ID)
    first_inside_write = threading.Event()
    allow_first_write = threading.Event()
    second_lock_contended = threading.Event()
    unexpected_lock_acquire = threading.Event()
    second_done = threading.Event()
    write_calls = 0
    read_calls = 0
    original_write = rs._write_file
    original_read = rs._read_file
    original_flock = rs.fcntl.flock

    def pause_first_write(fd, name, value, *, create):
        nonlocal write_calls
        if name == rs._FILE:
            write_calls += 1
            if write_calls == 1:
                first_inside_write.set()
                assert allow_first_write.wait(timeout=5)
        return original_write(fd, name, value, create=create)

    def count_reads(fd, name, binding, *, error="run_manifest_unreadable"):
        nonlocal read_calls
        if name == rs._FILE:
            read_calls += 1
        return original_read(fd, name, binding, error=error)

    lock_calls = 0
    lock_calls_guard = threading.Lock()

    def observe_lock(fd, operation):
        nonlocal lock_calls
        with lock_calls_guard:
            lock_calls += 1
            call_number = lock_calls
        if call_number == 2:
            try:
                original_flock(fd, operation | rs.fcntl.LOCK_NB)
            except BlockingIOError:
                second_lock_contended.set()
            else:
                unexpected_lock_acquire.set()
                original_flock(fd, rs.fcntl.LOCK_UN)
            return original_flock(fd, operation)
        return original_flock(fd, operation)

    monkeypatch.setattr(rs, "_write_file", pause_first_write)
    monkeypatch.setattr(rs, "_read_file", count_reads)
    monkeypatch.setattr(rs.fcntl, "flock", observe_lock)

    def first():
        return rs.update_run(root, RUN_ID, expected_sha256=digest, state="starting")

    def second():
        try:
            return rs.update_run(root, RUN_ID, expected_sha256=digest, state="starting")
        except rs.RunStateError as error:
            return str(error)
        finally:
            second_done.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_future = pool.submit(first)
        assert first_inside_write.wait(timeout=5)
        second_future = pool.submit(second)
        assert second_lock_contended.wait(timeout=5)
        assert first_inside_write.is_set() and not allow_first_write.is_set()
        assert not unexpected_lock_acquire.is_set()
        assert not second_done.is_set()
        assert read_calls == 1
        allow_first_write.set()
        first_sha = first_future.result(timeout=5)
        assert second_future.result(timeout=5) == "run_manifest_changed"
    assert rs.read_run(root, RUN_ID)[1] == first_sha


def test_update_requires_existing_manifest_and_rejects_bad_run_ids(root):
    with pytest.raises(rs.RunRecoveryRequired):
        rs.update_run(root, RUN_ID, expected_sha256="0" * 64, state="starting")
    for run_id in ("../escape", "a/b", ""):
        with pytest.raises(rs.RunStateError):
            rs.create_run(root, run_id)


def test_terminal_block_clearing_requires_current_manifest_scan_sha(root):
    digest = stop_all(root)
    rs.create_recovery_block(
        root, RUN_ID, expected_sha256=digest, scan_sha256="c" * 64, reason="residual_process"
    )
    evidence = recovery_evidence(digest, scan_sha="d" * 64)
    evidence["scan_manifest_sha256"] = "f" * 64
    with pytest.raises(rs.RunRecoveryRequired, match="run_recovery_scan_unbound"):
        rs.reconcile_run(
            root,
            RUN_ID,
            expected_sha256=digest,
            confirm_run_id=RUN_ID,
            evidence=evidence,
            expected_block_sha256=rs.read_recovery_block(root, RUN_ID)[1],
        )
    assert rs.read_recovery_block(root, RUN_ID)[0]["state"] == "blocked"
    assert rs.read_run(root, RUN_ID)[1] == digest


def test_prepared_run_can_fail_only_with_gate_held_and_exit_proof(root):
    digest = rs.create_run(root, RUN_ID)
    evidence = dict(STARTUP_EXIT)
    evidence["startup_gate_held"] = False
    with pytest.raises(rs.RunRecoveryRequired, match="run_exit_unverified"):
        rs.update_run(root, RUN_ID, expected_sha256=digest, state="failed", evidence=evidence)
    failed, _ = rs.read_run(root, RUN_ID)
    assert failed["state"] == "manual_recovery_required"


def test_process_stop_is_rejected_until_run_is_stopping(root):
    digest, _ = start_all(root)
    with pytest.raises(rs.RunStateError, match="invalid_run_transition"):
        rs.update_run(root, RUN_ID, expected_sha256=digest, state="stopping", role="sources")
    assert rs.read_run(root, RUN_ID)[0]["state"] == "running"


def test_prepared_processes_require_scan_evidence_for_reconciliation(root):
    digest = rs.create_run(root, RUN_ID)
    digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="manual_recovery_required")
    evidence = recovery_evidence(digest)
    assert all(
        p["pid"] is None and p["state"] == "prepared"
        for p in rs.read_run(root, RUN_ID)[0]["processes"].values()
    )
    with pytest.raises(rs.RunRecoveryRequired, match="run_recovery_scan_unbound"):
        rs.reconcile_run(
            root,
            RUN_ID,
            expected_sha256=digest,
            confirm_run_id=RUN_ID,
            evidence=evidence | {"scan_manifest_sha256": "f" * 64},
        )
    assert rs.read_run(root, RUN_ID)[1] == digest
    rs.reconcile_run(
        root,
        RUN_ID,
        expected_sha256=digest,
        confirm_run_id=RUN_ID,
        evidence=evidence,
    )


@pytest.mark.parametrize("bad_state", [[], {}, True, 4])
def test_unhashable_or_wrong_status_types_return_static_errors(bad_state):
    value = manifest("starting")
    value["processes"]["api"] = {
        **identity("api"),
        "state": "registered",
        "exit_code": None,
    }
    value["processes"]["api"]["state"] = bad_state
    with pytest.raises(rs.RunStateError, match="invalid_run_manifest"):
        rs.validate_manifest(value)


def _run_state_fixture(state, proposed):
    if state == "prepared":
        return manifest(state)
    if state == "starting":
        phase = "registered" if proposed == "running" else "prepared"
        return manifest(
            state,
            processes={
                r: (
                    identity(r) | {"state": phase, "exit_code": None}
                    if phase == "registered"
                    else prepared_process()
                )
                for r in rs.ROLES
            },
        )
    if state == "running":
        return manifest(
            state,
            gate="released",
            processes={
                r: identity(r) | {"state": "registered", "exit_code": None} for r in rs.ROLES
            },
        )
    if state == "stopping":
        phase = (
            "stopped" if proposed == "stopped" else "failed" if proposed == "failed" else "running"
        )
        code = 0 if phase == "stopped" else 1 if phase == "failed" else None
        return manifest(
            state,
            gate="released",
            processes={r: identity(r) | {"state": phase, "exit_code": code} for r in rs.ROLES},
        )
    if state == "stopped":
        return manifest(
            state,
            gate="released",
            processes={r: identity(r) | {"state": "stopped", "exit_code": 0} for r in rs.ROLES},
        )
    if state == "failed":
        return manifest(state, processes={r: prepared_process() for r in rs.ROLES})
    if state == "manual_recovery_required":
        procs = {r: prepared_process() for r in rs.ROLES}
        procs["sources"]["state"] = "unknown"
        return manifest(state, processes=procs)
    receipt = {
        "unregistered_child_scan_sha256": "b" * 64,
        "scan_manifest_sha256": "c" * 64,
        "scan_run_id": RUN_ID,
    }
    procs = {r: prepared_process() for r in rs.ROLES}
    procs["sources"] = {**dict.fromkeys(rs._IDENTITY | {"exit_code"}), "state": "unknown"}
    return manifest("reconciled_failed", reconciliation=receipt, processes=procs)


@pytest.mark.parametrize("old", tuple(rs.RUN_EDGES))
@pytest.mark.parametrize("new", tuple(rs.RUN_EDGES))
def test_every_run_state_edge_is_forward_only(old, new):
    before = _run_state_fixture(old, new)
    rs.validate_manifest(before)
    evidence = None
    confirmation = None
    if new == "running":
        evidence = None
    elif new in ("stopped", "failed"):
        evidence = STARTUP_EXIT if old in ("prepared", "starting") else ALL_EXIT
    elif new == "reconciled_failed":
        manifest_sha = hashlib.sha256(rs._canonical(before)).hexdigest()
        evidence = recovery_evidence(manifest_sha)
        confirmation = RUN_ID
    args = (before, new, None, None, None, evidence, confirmation)
    if new in rs.RUN_EDGES[old]:
        result = rs.transition_manifest(*args)
        assert result["state"] == new
        assert before["state"] == old
    else:
        with pytest.raises(rs.RunStateError):
            rs.transition_manifest(*args)


@pytest.mark.parametrize("old", tuple(rs.PROCESS_EDGES))
@pytest.mark.parametrize("new", tuple(rs.PROCESS_EDGES))
def test_every_process_state_edge_is_forward_only(old, new):
    role = "sources"
    if old == "prepared":
        run_phase = "starting"
        process_phase = "prepared"
    elif old == "registered":
        run_phase = "running" if new == "running" else "stopping" if new == "failed" else "starting"
        process_phase = "registered"
    elif old == "running":
        run_phase = "running" if new == "failed" else "stopping"
        process_phase = "running"
    elif old == "stopping":
        run_phase = "stopping"
        process_phase = "stopping"
    else:
        run_phase = "manual_recovery_required" if old == "unknown" else "stopping"
        process_phase = old

    procs = {r: prepared_process() for r in rs.ROLES}
    if process_phase != "prepared":
        procs[role] = identity(role) | {
            "state": process_phase,
            "exit_code": 0
            if process_phase == "stopped"
            else 1
            if process_phase == "failed"
            else None,
        }
    if run_phase == "running":
        for r in rs.ROLES:
            phase = process_phase if r == role else "registered"
            procs[r] = identity(r) | {
                "state": phase,
                "exit_code": 1 if phase == "failed" else None,
            }
    before = manifest(
        run_phase,
        gate="released" if run_phase in ("running", "stopping") else "held",
        processes=procs,
    )
    rs.validate_manifest(before)
    new_identity = identity(role) if old == "prepared" and new in ("registered", "failed") else None
    code = 0 if new == "stopped" else 1 if new == "failed" else None
    evidence = None
    if new in ("stopped", "failed"):
        evidence = PG_EXIT | {"group_gone": True} if role == "postgres" else GROUP_EXIT
        if run_phase == "starting":
            evidence = evidence | {
                "startup_gate_held": True,
                "no_service_process_alive": True,
                "parent_pipe_eof": True,
            }
    args = (before, new, role, new_identity, code, evidence, None)
    if new in rs.PROCESS_EDGES[old]:
        result = rs.transition_manifest(*args)
        assert result["processes"][role]["state"] == new
        assert before["processes"][role]["state"] == old
        if new == "unknown":
            assert result["state"] == "manual_recovery_required"
    else:
        with pytest.raises(rs.RunStateError):
            rs.transition_manifest(*args)


def test_cleared_terminal_block_can_be_reblocked_with_hash_chain(root):
    digest = stop_all(root)
    block_sha = rs.create_recovery_block(
        root, RUN_ID, expected_sha256=digest, scan_sha256="c" * 64, reason="residual_process"
    )
    rs.reconcile_run(
        root,
        RUN_ID,
        expected_sha256=digest,
        confirm_run_id=RUN_ID,
        evidence=recovery_evidence(digest, scan_sha="d" * 64),
        expected_block_sha256=block_sha,
    )
    previous_sha = rs.read_recovery_block(root, RUN_ID)[1]
    new_sha = rs.create_recovery_block(
        root, RUN_ID, expected_sha256=digest, scan_sha256="e" * 64, reason="stale_endpoint"
    )
    block, actual = rs.read_recovery_block(root, RUN_ID)
    assert actual == new_sha
    assert block["state"] == "blocked"
    assert block["generation"] == 2
    assert block["previous_block_sha256"] == previous_sha
    with pytest.raises(rs.RunRecoveryRequired, match="recovery_block_changed"):
        rs.reconcile_run(
            root,
            RUN_ID,
            expected_sha256=digest,
            confirm_run_id=RUN_ID,
            evidence=recovery_evidence(digest, scan_sha="f" * 64),
            expected_block_sha256=previous_sha,
        )
    assert rs.read_recovery_block(root, RUN_ID)[1] == new_sha
    assert rs.read_recovery_block(root, RUN_ID)[0]["state"] == "blocked"
    with pytest.raises(rs.RunRecoveryRequired, match="run_restart_blocked"):
        rs.create_run(root, NEXT_ID)


def test_reconcile_transition_uses_verified_raw_manifest_sha(root):
    digest = rs.create_run(root, RUN_ID)
    digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="manual_recovery_required")
    path = manifest_path(root)
    path.write_bytes(path.read_bytes() + b"\n")
    manifest_value, raw_digest = rs.read_run(root, RUN_ID)
    assert raw_digest != hashlib.sha256(rs._canonical(manifest_value)).hexdigest()
    evidence = recovery_evidence(raw_digest)
    successor = rs.transition_manifest(
        manifest_value,
        "reconciled_failed",
        confirm_run_id=RUN_ID,
        evidence=evidence,
        expected_sha256=raw_digest,
    )
    assert successor["reconciliation"]["scan_manifest_sha256"] == raw_digest


def test_permission_drift_during_open_manifest_read_fails_closed(root, monkeypatch):
    rs.create_run(root, RUN_ID)
    path = manifest_path(root)
    original_fdopen = os.fdopen

    @contextmanager
    def change_mode(descriptor, mode):
        with original_fdopen(descriptor, mode) as stream:

            def read(limit):
                raw = stream.read(limit)
                path.chmod(0o640)
                return raw

            yield SimpleNamespace(fileno=stream.fileno, read=read)

    monkeypatch.setattr(os, "fdopen", change_mode)
    with pytest.raises(rs.RunRecoveryRequired, match="private_owned_path_required"):
        rs.read_run(root, RUN_ID)


def test_start_gate_cannot_release_before_every_service_registered(root):
    digest = rs.create_run(root, RUN_ID)
    digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="starting")
    with pytest.raises(rs.RunStateError, match="run_start_incomplete"):
        rs.update_run(root, RUN_ID, expected_sha256=digest, state="running")
    value, unchanged = rs.read_run(root, RUN_ID)
    assert unchanged == digest
    assert value["state"] == "starting" and value["startup_gate"] == "held"


def test_recovery_block_manifest_hash_must_match_terminal_snapshot(root):
    digest = stop_all(root)
    rs.create_recovery_block(
        root, RUN_ID, expected_sha256=digest, scan_sha256="c" * 64, reason="residual_process"
    )
    path = manifest_path(root)
    value = json.loads(path.read_bytes())
    value["processes"]["api"]["exe_path"] = "/bin/changed"
    path.write_bytes(rs._canonical(value))
    with pytest.raises(rs.RunRecoveryRequired, match="recovery_block_manifest_mismatch"):
        rs.create_run(root, NEXT_ID)
    with pytest.raises(rs.RunRecoveryRequired, match="recovery_block_manifest_mismatch"):
        rs.read_recovery_block(root, RUN_ID)


def test_invalid_recovery_scan_hash_is_rejected_without_mutation(root):
    digest = rs.create_run(root, RUN_ID)
    digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="manual_recovery_required")
    evidence = recovery_evidence(digest, scan_sha="not-a-sha")
    with pytest.raises(rs.RunRecoveryRequired, match="run_recovery_scan_unbound"):
        rs.reconcile_run(
            root, RUN_ID, expected_sha256=digest, confirm_run_id=RUN_ID, evidence=evidence
        )
    assert rs.read_run(root, RUN_ID)[1] == digest


def test_run_level_false_exit_probe_also_persists_manual_recovery(root):
    digest = start_all(root)[0]
    digest = rs.update_run(root, RUN_ID, expected_sha256=digest, state="stopping")
    evidence = dict(ALL_EXIT)
    evidence["pg_socket_absent"] = False
    with pytest.raises(rs.RunRecoveryRequired, match="run_exit_unverified"):
        rs.update_run(root, RUN_ID, expected_sha256=digest, state="stopped", evidence=evidence)
    state, updated_sha = rs.read_run(root, RUN_ID)
    assert state["state"] == "manual_recovery_required"
    assert updated_sha != digest


def test_pid_cannot_be_reused_while_old_identity_is_nonterminal():
    records = {role: prepared_process() for role in rs.ROLES}
    records["api"] = identity("api", pid=444) | {"state": "registered", "exit_code": None}
    records["redis"] = identity("redis", pid=444, start=987654321) | {
        "state": "registered",
        "exit_code": None,
    }
    with pytest.raises(rs.RunStateError, match="pid_reuse_while_live"):
        rs.validate_manifest(manifest("starting", processes=records))


def test_start_gate_and_run_state_cannot_move_backward():
    value = manifest("starting")
    value["startup_gate"] = "released"
    with pytest.raises(rs.RunStateError):
        rs.validate_manifest(value)
    running = manifest(
        "running",
        gate="released",
        processes={
            role: identity(role) | {"state": "registered", "exit_code": None} for role in rs.ROLES
        },
    )
    result = rs.transition_manifest(running, "stopping")
    with pytest.raises(rs.RunStateError):
        rs.transition_manifest(result, "running")


def test_active_process_groups_must_be_unique():
    processes = {role: prepared_process() for role in rs.ROLES}
    processes["api"] = identity("api", pid=410) | {
        "pgid": 900,
        "state": "registered",
        "exit_code": None,
    }
    processes["redis"] = identity("redis", pid=411) | {
        "pgid": 900,
        "state": "registered",
        "exit_code": None,
    }
    with pytest.raises(rs.RunStateError, match="duplicate_active_process_group"):
        rs.validate_manifest(manifest("starting", processes=processes))


def test_unknown_process_group_blocks_reuse_until_reconciled():
    processes = {role: prepared_process() for role in rs.ROLES}
    processes["api"] = identity("api", pid=410) | {
        "pgid": 901,
        "state": "unknown",
        "exit_code": None,
    }
    processes["redis"] = identity("redis", pid=411) | {
        "pgid": 901,
        "state": "registered",
        "exit_code": None,
    }
    with pytest.raises(rs.RunStateError, match="duplicate_active_process_group"):
        rs.validate_manifest(manifest("manual_recovery_required", processes=processes))

    receipt = {
        "unregistered_child_scan_sha256": "b" * 64,
        "scan_manifest_sha256": "c" * 64,
        "scan_run_id": RUN_ID,
    }
    reconciled = manifest("reconciled_failed", processes=processes, reconciliation=receipt)
    rs.validate_manifest(reconciled)


def test_confirmed_exit_releases_process_group_for_reuse():
    processes = {role: prepared_process() for role in rs.ROLES}
    processes["api"] = identity("api", pid=410) | {
        "pgid": 902,
        "state": "failed",
        "exit_code": 1,
    }
    processes["redis"] = identity("redis", pid=411) | {
        "pgid": 902,
        "state": "registered",
        "exit_code": None,
    }
    rs.validate_manifest(manifest("stopping", gate="released", processes=processes))


def test_different_active_process_groups_remain_valid():
    processes = {role: prepared_process() for role in rs.ROLES}
    processes["api"] = identity("api", pid=410) | {
        "pgid": 902,
        "state": "registered",
        "exit_code": None,
    }
    processes["redis"] = identity("redis", pid=411) | {
        "pgid": 903,
        "state": "registered",
        "exit_code": None,
    }
    rs.validate_manifest(manifest("starting", processes=processes))
