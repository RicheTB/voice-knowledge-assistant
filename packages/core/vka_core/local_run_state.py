"""Durable service-run records for the local launcher.

The caller creates private root/runs/<run_id> directories and holds the lifecycle
locks for service operations. A per-directory flock serializes manifest CAS
updates. Probe results come from the launcher under those locks. This module
does no process inspection. OS start times use integral Unix epoch nanoseconds.
"""

import copy
import fcntl
import hashlib
import json
import os
import re
import stat
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import uuid4

from vka_core.privacy_cli import _parent, _unique

ROLES = ("postgres", "redis", "api", "imports", "sources")
RUN_EDGES = {
    "prepared": ("starting", "failed", "manual_recovery_required"),
    "starting": ("running", "failed", "manual_recovery_required"),
    "running": ("stopping", "manual_recovery_required"),
    "stopping": ("stopped", "failed", "manual_recovery_required"),
    "manual_recovery_required": ("reconciled_failed",),
    "stopped": (),
    "failed": (),
    "reconciled_failed": (),
}
PROCESS_EDGES = {
    "prepared": ("registered", "failed", "unknown"),
    "registered": ("running", "failed", "unknown"),
    "running": ("stopping", "failed", "unknown"),
    "stopping": ("stopped", "failed", "unknown"),
    "stopped": (),
    "failed": (),
    "unknown": (),
}
_IDENTITY = {"pid", "pgid", "os_start_ns", "exe_path", "exe_sha256", "argv_sha256"}
_ROOT_KEYS = {
    "format",
    "root",
    "root_dev",
    "root_ino",
    "run_id",
    "state",
    "review_only",
    "processes",
}
_PG_EXIT = {"pg_status_stopped", "postmaster_pid_absent", "pg_socket_absent", "pid_exited"}
_ALL_EXIT = _PG_EXIT | {"all_groups_gone", "all_pids_exited"}
_RECONCILE = _ALL_EXIT | {"api_port_free", "redis_socket_absent"}
_FILE = "service-run.json"
_LIMIT = 65536


class RunStateError(ValueError):
    """Only a static error code crosses the launcher boundary."""


class RunRecoveryRequired(RunStateError):
    """Effective run state when the persisted record cannot be trusted."""

    state = "manual_recovery_required"


def _require(ok, code="invalid_run_manifest"):
    if not ok:
        raise RunStateError(code)


def _integer(value, minimum):
    return type(value) is int and minimum <= value < 2**64


def _path(value):
    return (
        type(value) is str
        and 0 < len(value) <= 4096
        and value.startswith("/")
        and not value.startswith("//")
        and str(Path(value)) == value
        and ".." not in Path(value).parts
        and all(c.isprintable() for c in value)
    )


def _id(value):
    return type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", value)


def _hash(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value)


def _record(role, record):
    _require(type(record) is dict and record.keys() == _IDENTITY | {"state", "exit_code"})
    state = record["state"]
    _require(type(state) is str and state in PROCESS_EDGES)
    absent = all(record[k] is None for k in _IDENTITY)
    if absent:
        _require(state in ("prepared", "unknown"))
    else:
        _require(state != "prepared")
        _require(_integer(record["pid"], 1) and _integer(record["os_start_ns"], 1))
        _require(_integer(record["pgid"], 1) or (role == "postgres" and record["pgid"] is None))
        _require(_path(record["exe_path"]) and record["exe_path"] != "/")
        _require(_hash(record["exe_sha256"]) and _hash(record["argv_sha256"]))
    code = record["exit_code"]
    if state == "failed":
        _require(type(code) is int and -(2**31) <= code < 2**31)
    else:
        _require(code is None)


def validate_manifest(value):
    """Validate the closed wire schema and cross-record invariants."""
    _require(type(value) is dict and value.keys() == _ROOT_KEYS)
    _require(type(value["format"]) is int and value["format"] == 1)
    _require(_path(value["root"]) and value["root"] != "/" and _id(value["run_id"]))
    _require(_integer(value["root_dev"], 0) and _integer(value["root_ino"], 1))
    state = value["state"]
    _require(type(state) is str and state in RUN_EDGES and type(value["review_only"]) is bool)
    processes = value["processes"]
    _require(type(processes) is dict and processes.keys() == set(ROLES))
    states = []
    active_pids = set()
    active_groups = set()
    for role, record in processes.items():
        _record(role, record)
        phase = record["state"]
        if value["review_only"] and role in ("imports", "sources"):
            _require(phase == "prepared")
            continue
        states.append(phase)
        if phase in ("registered", "running", "stopping"):
            _require(record["pid"] not in active_pids)
            active_pids.add(record["pid"])
            if record["pgid"] is not None:
                _require(record["pgid"] not in active_groups)
                active_groups.add(record["pgid"])
    allowed = {
        "prepared": {"prepared"},
        "starting": PROCESS_EDGES.keys() - {"unknown"},
        "running": {"running"},
        "stopping": {"running", "stopping", "stopped", "failed"},
        "stopped": {"stopped"},
        "failed": {"prepared", "stopped", "failed"},
    }
    _require(set(states) <= allowed.get(state, PROCESS_EDGES.keys()))
    if state == "stopping":
        # A normal stop completes each dependent service before its dependency.
        for role, dependents in (
            ("api", ("imports", "sources")),
            ("redis", ("api", "imports", "sources")),
            ("postgres", ("redis", "api", "imports", "sources")),
        ):
            if processes[role]["state"] in ("stopping", "stopped"):
                _require(
                    all(
                        processes[d]["state"] in ("stopped", "failed", "prepared")
                        for d in dependents
                    ),
                    "run_shutdown_order",
                )


def _proof(evidence, keys):
    _require(
        type(evidence) is dict
        and evidence.keys() == keys
        and all(v is True for v in evidence.values()),
        "run_evidence_required",
    )


def _edge(edges, old, new):
    _require(type(new) is str and new in edges[old], "invalid_run_transition")


def transition_manifest(
    old, state, role=None, identity=None, exit_code=None, evidence=None, confirm_run_id=None
):
    """Return a validated successor without I/O or mutation of the input.

    Supply identity once on registration (or failure before registration).
    Process exit requires pid_exited and group_gone. PostgreSQL requires
    pid_exited, pg_status_stopped, postmaster_pid_absent and pg_socket_absent,
    plus group_gone when it has a recorded PGID. Run exit replaces group_gone
    with all_groups_gone and all_pids_exited on top of the PostgreSQL checks.
    Reconciliation additionally requires api_port_free and redis_socket_absent.
    Every requested probe must be exactly True for this run under its locks.
    """
    validate_manifest(old)
    value = copy.deepcopy(old)
    phase = old["state"]
    checks = set()
    if role is None:
        _require(identity is None and exit_code is None, "invalid_run_transition")
        _edge(RUN_EDGES, phase, state)
        if state == "reconciled_failed":
            _require(confirm_run_id == old["run_id"], "run_confirmation_required")
            checks = _RECONCILE
        elif state in ("failed", "stopped"):
            checks = _ALL_EXIT
        value["state"] = state
    else:
        _require(type(role) is str and role in ROLES, "invalid_run_role")
        _require(phase in ("prepared", "starting", "running", "stopping"), "invalid_run_transition")
        rec = value["processes"][role]
        _edge(PROCESS_EDGES, rec["state"], state)
        if state == "unknown":
            value["state"] = "manual_recovery_required"
        elif state == "failed" and phase == "running":
            value["state"] = "stopping"
        elif phase == "prepared" or (phase == "running" and state == "stopping"):
            raise RunStateError("invalid_run_transition")
        if rec["state"] == "prepared" and state in ("registered", "failed"):
            _require(
                type(identity) is dict and identity.keys() == _IDENTITY, "invalid_process_identity"
            )
            rec.update(identity)
        else:
            _require(identity is None, "invalid_process_identity")
        if state in ("failed", "stopped"):
            checks = _PG_EXIT if role == "postgres" else {"pid_exited", "group_gone"}
            if role == "postgres" and rec["pgid"] is not None:
                checks = checks | {"group_gone"}
        rec["exit_code"] = exit_code
        rec["state"] = state
    _proof({} if evidence is None else evidence, checks)
    validate_manifest(value)
    return value


def _private(info, mode):
    kind = stat.S_ISDIR if mode == 0o700 else stat.S_ISREG
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != mode or not kind(info.st_mode):
        raise RunRecoveryRequired("private_owned_path_required")


@contextmanager
def _directory(root, run_id):
    _require(isinstance(root, (str, Path)), "invalid_run_location")
    root = Path(root)
    _require(_path(str(root)) and str(root) != "/" and _id(run_id), "invalid_run_location")
    try:
        with _parent(root / "runs") as (fd, _), ExitStack() as stack:
            info = os.fstat(fd)
            _private(info, 0o700)
            for name in ("runs", run_id):
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=fd)
                stack.callback(os.close, fd)
                _private(os.fstat(fd), 0o700)
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield fd, (str(root), info.st_dev, info.st_ino, run_id)
    except RunStateError:
        raise
    except (OSError, ValueError, RecursionError):
        raise RunRecoveryRequired("run_manifest_unreadable") from None


def _read(fd, binding):
    try:
        return _read_bound(fd, binding)
    except RunStateError as error:
        raise RunRecoveryRequired(*error.args) from None


def _read_bound(fd, binding):
    descriptor = os.open(_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(descriptor)
        _private(info, 0o600)
        _require(0 < info.st_size <= _LIMIT)
        raw = stream.read(_LIMIT + 1)
        after = os.fstat(descriptor)
        _private(after, 0o600)
        _require(
            len(raw) == info.st_size == after.st_size
            and info.st_ctime_ns == after.st_ctime_ns
            and info.st_mtime_ns == after.st_mtime_ns,
            "run_manifest_changed",
        )
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    validate_manifest(value)
    _require(
        tuple(value[k] for k in ("root", "root_dev", "root_ino", "run_id")) == binding,
        "run_identity_mismatch",
    )
    return value, hashlib.sha256(raw).hexdigest()


def _write(fd, value, create):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    _require(len(raw) <= _LIMIT)
    name = ".service-run-" + uuid4().hex
    descriptor = os.open(
        name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd
    )
    try:
        with os.fdopen(descriptor, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if create:
            try:
                os.link(name, _FILE, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            except FileExistsError:
                raise RunStateError("run_manifest_exists") from None
        else:
            os.replace(name, _FILE, src_dir_fd=fd, dst_dir_fd=fd)
    except OSError:
        raise RunStateError("run_manifest_write_failed") from None
    finally:
        try:
            os.unlink(name, dir_fd=fd)
        except FileNotFoundError:
            pass
        except OSError:
            raise RunRecoveryRequired("run_manifest_durability_unknown") from None
    try:
        os.fsync(fd)
    except OSError:
        raise RunRecoveryRequired("run_manifest_durability_unknown") from None
    return hashlib.sha256(raw).hexdigest()


def create_run(root, run_id, *, review_only=False):
    """Exclusively publish a prepared snapshot and return its raw byte SHA-256."""
    with _directory(root, run_id) as (fd, binding):
        path, dev, ino, _ = binding
        value = dict(
            format=1,
            root=path,
            root_dev=dev,
            root_ino=ino,
            run_id=run_id,
            state="prepared",
            review_only=review_only,
            processes={
                role: dict.fromkeys(_IDENTITY | {"exit_code"}) | {"state": "prepared"}
                for role in ROLES
            },
        )
        validate_manifest(value)
        return _write(fd, value, create=True)


def read_run(root, run_id):
    """Return (validated manifest, raw SHA-256). On error require manual recovery.

    A corrupt/unbound manifest cannot safely be rewritten or reconciled here.
    The caller retains the file and blocks restart.
    """
    with _directory(root, run_id) as (fd, binding):
        return _read(fd, binding)


def _update(root, run_id, expected_sha256, state, role, identity, exit_code, evidence, confirm):
    with _directory(root, run_id) as (fd, binding):
        value, actual = _read(fd, binding)
        _require(_hash(expected_sha256) and expected_sha256 == actual, "run_manifest_changed")
        new = transition_manifest(value, state, role, identity, exit_code, evidence, confirm)
        return _write(fd, new, create=False)


def update_run(
    root, run_id, *, expected_sha256, state, role=None, identity=None, exit_code=None, evidence=None
):
    """Commit one run or process transition under SHA CAS and return its new SHA."""
    return _update(root, run_id, expected_sha256, state, role, identity, exit_code, evidence, None)


def reconcile_run(root, run_id, *, expected_sha256, confirm_run_id, evidence):
    """Commit explicit reconciliation after all external checks on this exact run."""
    return _update(
        root,
        run_id,
        expected_sha256,
        "reconciled_failed",
        None,
        None,
        None,
        evidence,
        confirm_run_id,
    )
