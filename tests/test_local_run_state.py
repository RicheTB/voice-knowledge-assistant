"""Synthetic manifest tests. All process identities and probe results are fixtures."""

import hashlib
import json
import os
import stat
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier
from types import SimpleNamespace

import pytest
from vka_core import local_run_state as rs

ID = "run-123"
PG_EXIT = dict.fromkeys(
    ("pg_status_stopped", "postmaster_pid_absent", "pg_socket_absent", "pid_exited"), True
)
ALL_EXIT = PG_EXIT | {"all_groups_gone": True, "all_pids_exited": True}
RECONCILE = ALL_EXIT | {"api_port_free": True, "redis_socket_absent": True}
GROUP_EXIT = {"pid_exited": True, "group_gone": True}
RUN = {
    "prepared": {"starting", "failed", "manual_recovery_required"},
    "starting": {"running", "failed", "manual_recovery_required"},
    "running": {"stopping", "manual_recovery_required"},
    "stopping": {"stopped", "failed", "manual_recovery_required"},
    "stopped": set(),
    "failed": set(),
    "manual_recovery_required": {"reconciled_failed"},
    "reconciled_failed": set(),
}
PROCESS = {
    "prepared": {"registered", "failed", "unknown"},
    "registered": {"running", "failed", "unknown"},
    "running": {"stopping", "failed", "unknown"},
    "stopping": {"stopped", "failed", "unknown"},
    "stopped": set(),
    "failed": set(),
    "unknown": set(),
}


def identity(role):
    pid = 300 + rs.ROLES.index(role)
    return dict(
        pid=pid,
        pgid=None if role == "postgres" else pid,
        os_start_ns=123456789,
        exe_path="/bin/synthetic",
        exe_sha256="0" * 64,
        argv_sha256="a" * 64,
    )


def process(role, state):
    ids = identity(role)
    if state == "prepared":
        ids = dict.fromkeys(ids)
    return ids | {"state": state, "exit_code": 9 if state == "failed" else None}


def manifest(state="prepared", phase="prepared"):
    return dict(
        format=1,
        root="/private/example",
        root_dev=0,
        root_ino=17,
        run_id=ID,
        review_only=False,
        state=state,
        processes={r: process(r, phase) for r in rs.ROLES},
    )


@pytest.mark.parametrize("old", RUN)
@pytest.mark.parametrize("new", RUN)
def test_run_edges(old, new):
    phase = {"running": "running", "stopped": "stopped", "stopping": "stopped"}.get(old, "prepared")
    if old == "starting" and new == "running":
        phase = "running"
    before = manifest(old, phase)
    rs.validate_manifest(before)
    proof = (
        RECONCILE
        if new == "reconciled_failed"
        else ALL_EXIT
        if new in ("failed", "stopped")
        else None
    )
    args = (before, new, None, None, None, proof, ID)
    if new in RUN[old]:
        assert rs.transition_manifest(*args)["state"] == new
        assert before["state"] == old
    else:
        with pytest.raises(rs.RunStateError):
            rs.transition_manifest(*args)


@pytest.mark.parametrize("old", PROCESS)
@pytest.mark.parametrize("new", PROCESS)
def test_process_edges(old, new):
    before = manifest("manual_recovery_required" if old == "unknown" else "starting")
    before["processes"]["api"] = process("api", old)
    rs.validate_manifest(before)
    ids = identity("api") if old == "prepared" and new in ("registered", "failed") else None
    code = 7 if new == "failed" else None
    evidence = GROUP_EXIT if new in ("failed", "stopped") else None
    args = (before, new, "api", ids, code, evidence, None)
    if new in PROCESS[old]:
        after = rs.transition_manifest(*args)
        assert after["processes"]["api"]["state"] == new
        assert before["processes"]["api"]["state"] == old
        if new == "unknown":
            assert after["state"] == "manual_recovery_required"
    else:
        with pytest.raises(rs.RunStateError):
            rs.transition_manifest(*args)


@pytest.fixture
def root(tmp_path):
    base = tmp_path.resolve()
    (base / "runs").mkdir(mode=0o700)
    (base / "runs" / ID).mkdir(mode=0o700)
    return base


def file(root):
    return root / "runs" / ID / "service-run.json"


@pytest.mark.parametrize("review", [False, True])
def test_normal_lifecycle(root, review):
    digest = rs.create_run(root, ID, review_only=review)
    path = file(root)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    initial = rs.read_run(root, ID)[0]
    assert set(initial["processes"]) == {"postgres", "redis", "api", "imports", "sources"}
    assert (initial["root"], initial["root_dev"], initial["root_ino"]) == (
        str(root),
        root.stat().st_dev,
        root.stat().st_ino,
    )
    with pytest.raises(rs.RunStateError, match="run_manifest_exists"):
        rs.create_run(root, ID)

    def update(state, **kw):
        nonlocal digest
        previous_inode = path.stat().st_ino
        digest = rs.update_run(root, ID, expected_sha256=digest, state=state, **kw)
        assert path.stat().st_ino != previous_inode
        assert digest == hashlib.sha256(path.read_bytes()).hexdigest()

    update("starting")
    roles = rs.ROLES[:3] if review else rs.ROLES
    for role in roles:
        update("registered", role=role, identity=identity(role))
        update("running", role=role)
    update("running")
    update("stopping")
    with pytest.raises(rs.RunStateError, match="run_shutdown_order"):
        update("stopping", role="postgres")
    for role in reversed(roles):
        update("stopping", role=role)
        update("stopped", role=role, evidence=PG_EXIT if role == "postgres" else GROUP_EXIT)
    update("stopped", evidence=ALL_EXIT)
    result, actual = rs.read_run(root, ID)
    assert actual == digest and result["state"] == "stopped"


@pytest.mark.parametrize("missing", RECONCILE)
def test_explicit_reconcile(root, missing):
    digest = rs.create_run(root, ID)
    digest = rs.update_run(root, ID, expected_sha256=digest, state="unknown", role="redis")
    state, _ = rs.read_run(root, ID)
    assert (
        state["state"] == "manual_recovery_required"
        and state["processes"]["redis"]["state"] == "unknown"
    )
    kwargs = dict(expected_sha256=digest, evidence=RECONCILE)
    with pytest.raises(rs.RunStateError, match="run_confirmation_required"):
        rs.update_run(root, ID, state="reconciled_failed", **kwargs)
    with pytest.raises(rs.RunStateError, match="run_confirmation_required"):
        rs.reconcile_run(root, ID, confirm_run_id="wrong", **kwargs)
    with pytest.raises(rs.RunStateError, match="run_evidence_required"):
        rs.reconcile_run(
            root,
            ID,
            confirm_run_id=ID,
            expected_sha256=digest,
            evidence={k: v for k, v in RECONCILE.items() if k != missing},
        )
    assert rs.read_run(root, ID)[1] == digest
    rs.reconcile_run(root, ID, confirm_run_id=ID, **kwargs)
    assert rs.read_run(root, ID)[0]["state"] == "reconciled_failed"


@pytest.mark.parametrize("field", PG_EXIT)
def test_pg_exit_needs_each_probe(field):
    before = manifest("stopping", "stopped")
    before["processes"]["postgres"] = process("postgres", "stopping")
    with pytest.raises(rs.RunStateError, match="run_evidence_required"):
        rs.transition_manifest(
            before, "stopped", "postgres", None, None, PG_EXIT | {field: False}, None
        )


@pytest.mark.parametrize("state", ["prepared", "starting", "stopping"])
def test_run_failure_needs_evidence(state):
    before = manifest(state, "stopped" if state == "stopping" else "prepared")
    with pytest.raises(rs.RunStateError, match="run_evidence_required"):
        rs.transition_manifest(
            before, "failed", None, None, None, ALL_EXIT | {"all_pids_exited": 1}, None
        )


def test_process_failure_does_not_finish_a_live_run():
    before = manifest("running", "running")
    after = rs.transition_manifest(before, "failed", "api", None, -9, GROUP_EXIT, None)
    assert after["state"] == "stopping"
    assert after["processes"]["api"] == identity("api") | {"state": "failed", "exit_code": -9}
    with pytest.raises(rs.RunStateError):
        rs.transition_manifest(after, "failed", None, None, None, ALL_EXIT, None)
    with pytest.raises(rs.RunStateError):
        rs.transition_manifest(before, "failed", "api", None, None, GROUP_EXIT, None)


def test_identity_cannot_be_swapped():
    before = manifest("starting", "registered")
    with pytest.raises(rs.RunStateError, match="invalid_process_identity"):
        rs.transition_manifest(before, "running", "api", identity("redis"), None, None, None)


@pytest.mark.parametrize("key", identity("api"))
@pytest.mark.parametrize("mutation", ["omit", "null"])
def test_registered_identity_required(key, mutation):
    doc = manifest("starting", "registered")
    rec = doc["processes"]["api"]
    if mutation == "omit":
        del rec[key]
    else:
        rec[key] = None
    with pytest.raises(rs.RunStateError):
        rs.validate_manifest(doc)


@pytest.mark.parametrize(
    ("segments", "value"),
    [
        (("format",), True),
        (("review_only",), 1),
        (("root_dev",), False),
        (("root_ino",), -1),
        (("root",), "/tmp/../x"),
        (("run_id",), "../abc"),
        (("state",), []),
        (("state",), "ended"),
        (("unexpected",), None),
        (("processes", "other"), {}),
        (("processes", "api", "unknown"), False),
        (("processes", "api", "pid"), True),
        (("processes", "api", "os_start_ns"), "123"),
        (("processes", "api", "state"), []),
        (("processes", "api", "exe_path"), "/tmp//exe"),
        (("processes", "api", "exe_sha256"), "A" * 64),
        (("processes", "api", "argv_sha256"), []),
        (("processes", "api", "exit_code"), False),
    ],
)
def test_strict_types_and_closed_keys(segments, value):
    doc = manifest("starting", "registered")
    part = doc
    for key in segments[:-1]:
        part = part[key]
    part[segments[-1]] = value
    with pytest.raises(rs.RunStateError):
        rs.validate_manifest(doc)


@pytest.mark.parametrize(
    "mutation",
    [
        "truncated",
        "duplicate_root",
        "duplicate_process",
        "unknown_key",
        "missing_role",
        "non_object",
        "oversize",
        "wrong_inode",
        "invalid_utf8",
    ],
)
def test_invalid_bytes_preserved(root, mutation):
    digest = rs.create_run(root, ID)
    path = file(root)
    raw = path.read_bytes()
    doc = json.loads(raw)
    doc["processes"].pop("sources")
    damaged = {
        "truncated": raw[:20],
        "duplicate_root": b'{"state":"starting",' + raw[1:],
        "duplicate_process": raw.replace(b'"pid":null', b'"pid":null,"pid":null', 1),
        "unknown_key": b'{"other":0,' + raw[1:],
        "missing_role": json.dumps(doc).encode(),
        "non_object": b"[]",
        "oversize": b" " * 65537,
        "invalid_utf8": b"\xff",
        "wrong_inode": json.dumps(json.loads(raw) | {"root_ino": root.stat().st_ino + 1}).encode(),
    }[mutation]
    path.write_bytes(damaged)
    with pytest.raises(rs.RunRecoveryRequired) as error:
        rs.read_run(root, ID)
    assert error.value.state == "manual_recovery_required"
    with pytest.raises(rs.RunStateError):
        rs.update_run(root, ID, expected_sha256=digest, state="manual_recovery_required")
    assert path.read_bytes() == damaged


@pytest.mark.parametrize(
    "kind",
    [
        "symlink_file",
        "symlink_directory",
        "fifo",
        "file_mode",
        "dir_mode",
        "foreign_file",
        "foreign_dir",
    ],
)
def test_private_paths(root, kind, monkeypatch):
    digest = rs.create_run(root, ID)
    path = file(root)
    if kind == "symlink_file":
        target = path.rename(path.with_suffix(".saved"))
        path.symlink_to(target)
    elif kind == "symlink_directory":
        target = path.parent.rename(path.parent.with_name("saved"))
        path.parent.symlink_to(target, target_is_directory=True)
    elif kind == "fifo":
        path.unlink()
        os.mkfifo(path, mode=0o600)
    elif kind in ("file_mode", "dir_mode"):
        (path if kind == "file_mode" else path.parent).chmod(
            0o640 if kind == "file_mode" else 0o750
        )
    else:
        original = os.fstat
        inode = (path if kind == "foreign_file" else path.parent).stat().st_ino

        def fake(fd):
            info = original(fd)
            if info.st_ino == inode:
                fields = list(info)
                fields[stat.ST_UID] += 1
                return os.stat_result(fields)
            return info

        monkeypatch.setattr(os, "fstat", fake)
    for call in (
        lambda: rs.read_run(root, ID),
        lambda: rs.update_run(root, ID, expected_sha256=digest, state="starting"),
    ):
        with pytest.raises(rs.RunStateError) as error:
            call()
        assert str(root) not in str(error.value)


@pytest.mark.parametrize("create", [True, False])
@pytest.mark.parametrize("point", ["partial_write", "file_fsync", "publish", "dir_fsync"])
def test_interrupted_publish(root, monkeypatch, create, point):
    path = file(root)
    if not create:
        digest = rs.create_run(root, ID)
        previous = path.read_bytes()
    fsync = os.fsync

    def sync(fd):
        directory = stat.S_ISDIR(os.fstat(fd).st_mode)
        if (point == "file_fsync" and not directory) or (point == "dir_fsync" and directory):
            raise OSError("sensitive data")
        return fsync(fd)

    def abort(*args, **kwargs):
        raise OSError("sensitive data")

    if point == "partial_write":
        original_open = os.fdopen

        @contextmanager
        def fail_mid_write(descriptor, mode):
            with original_open(descriptor, mode) as stream:
                if mode == "wb":

                    def write(raw):
                        stream.write(raw[:20])
                        stream.flush()
                        assert (not path.exists()) if create else (path.read_bytes() == previous)
                        raise OSError("sensitive data")

                    yield SimpleNamespace(fileno=stream.fileno, write=write)
                else:
                    yield stream

        monkeypatch.setattr(os, "fdopen", fail_mid_write)
    monkeypatch.setattr(os, "fsync", sync)
    if point == "publish":
        monkeypatch.setattr(os, "link" if create else "replace", abort)
    with pytest.raises(rs.RunStateError) as error:
        if create:
            rs.create_run(root, ID)
        else:
            rs.update_run(root, ID, expected_sha256=digest, state="starting")
    assert "sensitive" not in str(error.value)
    if point == "dir_fsync":
        assert str(error.value) == "run_manifest_durability_unknown"
        assert rs.read_run(root, ID)[0]["state"] == ("prepared" if create else "starting")
    elif create:
        assert not path.exists()
    else:
        assert path.read_bytes() == previous
    assert not list(path.parent.glob(".service-run-*"))


def test_concurrent_compare_and_swap(root):
    digest = rs.create_run(root, ID)
    barrier = Barrier(2)

    def update():
        barrier.wait(timeout=5)
        try:
            rs.update_run(root, ID, expected_sha256=digest, state="starting")
            return "written"
        except rs.RunStateError as error:
            return str(error)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(update) for _ in range(2)]
        assert sorted(f.result(timeout=5) for f in results) == ["run_manifest_changed", "written"]


def test_update_requires_existing_manifest(root):
    with pytest.raises(rs.RunStateError):
        rs.update_run(root, ID, expected_sha256="0" * 64, state="starting")
    assert not file(root).exists()


def test_permission_change_during_read_blocks_update(root, monkeypatch):
    digest = rs.create_run(root, ID)
    path = file(root)
    before = path.read_bytes()
    original_open = os.fdopen

    @contextmanager
    def change_mode_mid_read(descriptor, mode):
        with original_open(descriptor, mode) as stream:

            def read(limit):
                raw = stream.read(limit)
                path.chmod(0o640)
                return raw

            yield SimpleNamespace(fileno=stream.fileno, read=read)

    monkeypatch.setattr(os, "fdopen", change_mode_mid_read)
    with pytest.raises(rs.RunRecoveryRequired, match="private_owned_path_required"):
        rs.update_run(root, ID, expected_sha256=digest, state="starting")
    assert path.read_bytes() == before


def test_pure_transition_refuses_invalid_input():
    before = manifest("starting")
    del before["processes"]["api"]
    with pytest.raises(rs.RunStateError, match="invalid_run_manifest"):
        rs.transition_manifest(before, "registered", role="api", identity=identity("api"))
