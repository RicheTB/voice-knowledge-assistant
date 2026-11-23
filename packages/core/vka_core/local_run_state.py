"""Durable, private service-run records for the local launcher.

Callers hold the root lifecycle lock while probing operating-system state.
This module serializes manifest updates, validates the persisted contract and
atomically publishes state. It never starts, stops, kills, or probes processes.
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
_RECORD_KEYS = _IDENTITY | {"state", "exit_code"}
_ROOT_KEYS_V1 = {
    "format",
    "root",
    "root_dev",
    "root_ino",
    "run_id",
    "state",
    "review_only",
    "startup_gate",
    "processes",
    "reconciliation",
}
_ROOT_KEYS = _ROOT_KEYS_V1 | {"endpoint_context_sha256"}
_PG_EXIT = {"pg_status_stopped", "postmaster_pid_absent", "pg_socket_absent", "pid_exited"}
_GROUP_EXIT = {"pid_exited", "group_gone"}
_ALL_EXIT = _PG_EXIT | {
    "all_groups_gone",
    "all_pids_exited",
    "api_port_free",
    "redis_socket_absent",
}
_STARTUP_EXIT = _ALL_EXIT | {"startup_gate_held", "no_service_process_alive", "parent_pipe_eof"}
_RECOVERY_FLAGS = _ALL_EXIT | {"api_port_free", "redis_socket_absent"}
_RECOVERY_KEYS = _RECOVERY_FLAGS | {
    "unregistered_child_scan_sha256",
    "scan_manifest_sha256",
    "scan_run_id",
}
_FILE = "service-run.json"
_ENDPOINT_CONTEXT_FILE = "service-endpoints.json"
_BLOCK_FILE = "recovery-block.json"
_LOCK_FILE = ".run-state.lock"
_PENDING_RUN_RE = re.compile(r"\.pending-run-[0-9a-f]{32}")
_LIMIT = 65536
_BLOCK_REASONS = {"residual_process", "stale_endpoint", "identity_mismatch"}


class RunStateError(ValueError):
    """Only a static error code crosses the launcher boundary."""


class RunRecoveryRequired(RunStateError):
    """The persisted record cannot safely authorize a new service run."""

    state = "manual_recovery_required"


class _UnverifiedExit(Exception):
    """Internal signal to atomically persist an unknown/manual state."""


def _require(ok, code="invalid_run_manifest", error=RunStateError):
    if not ok:
        raise error(code)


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
    _require(type(record) is dict and record.keys() == _RECORD_KEYS)
    _require(type(record["state"]) is str and record["state"] in PROCESS_EDGES)
    absent = all(record[k] is None for k in _IDENTITY)
    if absent:
        _require(record["state"] in ("prepared", "unknown"))
    else:
        _require(record["state"] != "prepared")
        _require(_integer(record["pid"], 1) and _integer(record["os_start_ns"], 1))
        _require(_integer(record["pgid"], 1) or (role == "postgres" and record["pgid"] is None))
        _require(_path(record["exe_path"]) and record["exe_path"] != "/")
        _require(_hash(record["exe_sha256"]) and _hash(record["argv_sha256"]))
    code = record["exit_code"]
    if record["state"] in ("failed", "stopped"):
        _require(type(code) is int and -(2**31) <= code < 2**31)
    else:
        _require(code is None)


def _validate_reconciliation(value):
    if value is None:
        return
    _require(
        type(value) is dict
        and value.keys()
        == {
            "unregistered_child_scan_sha256",
            "scan_manifest_sha256",
            "scan_run_id",
        }
    )
    _require(
        _hash(value["unregistered_child_scan_sha256"])
        and _hash(value["scan_manifest_sha256"])
        and _id(value["scan_run_id"])
    )


def validate_manifest(value):
    """Validate a closed run manifest and cross-process state invariants."""
    _require(type(value) is dict)
    manifest_format = value.get("format")
    _require(
        type(manifest_format) is int
        and (
            (manifest_format == 1 and value.keys() == _ROOT_KEYS_V1)
            or (manifest_format == 2 and value.keys() == _ROOT_KEYS)
        ),
    )
    _require(_path(value["root"]) and value["root"] != "/" and _id(value["run_id"]))
    _require(_integer(value["root_dev"], 0) and _integer(value["root_ino"], 1))
    endpoint_context_sha256 = value.get("endpoint_context_sha256")
    _require(endpoint_context_sha256 is None or _hash(endpoint_context_sha256))
    state = value["state"]
    _require(type(state) is str and state in RUN_EDGES and type(value["review_only"]) is bool)
    gate = value["startup_gate"]
    _require(type(gate) is str and gate in ("held", "released"))
    _require(not (state == "prepared" and gate != "held"))
    _require(not (state == "starting" and gate != "held"))
    _require(not (state in ("running", "stopping", "stopped") and gate != "released"))
    _validate_reconciliation(value["reconciliation"])
    _require((state == "reconciled_failed") == (value["reconciliation"] is not None))
    if value["reconciliation"] is not None:
        _require(value["reconciliation"]["scan_run_id"] == value["run_id"])

    processes = value["processes"]
    _require(type(processes) is dict and processes.keys() == set(ROLES))
    states = []
    identities = set()
    active_groups = set()
    pid_generations = {}
    for role, record in processes.items():
        _record(role, record)
        phase = record["state"]
        if value["review_only"] and role in ("imports", "sources"):
            _require(phase == "prepared")
            continue
        states.append(phase)
        if record["pid"] is not None:
            identity = (record["pid"], record["os_start_ns"])
            _require(identity not in identities, "duplicate_process_identity")
            identities.add(identity)
            previous = pid_generations.setdefault(record["pid"], [])
            for previous_start, previous_state in previous:
                if previous_start < record["os_start_ns"]:
                    _require(previous_state in ("stopped", "failed"), "pid_reuse_while_live")
                else:
                    _require(record["state"] in ("stopped", "failed"), "pid_reuse_while_live")
            previous.append((record["os_start_ns"], record["state"]))

        group_is_unresolved = state != "reconciled_failed" and phase in (
            "registered",
            "running",
            "stopping",
            "unknown",
        )
        if group_is_unresolved and record["pgid"] is not None:
            _require(record["pgid"] not in active_groups, "duplicate_active_process_group")
            active_groups.add(record["pgid"])

    allowed = {
        "prepared": {"prepared"},
        "starting": {"prepared", "registered", "failed"},
        "running": {"prepared", "registered", "running"},
        "stopping": {"prepared", "registered", "running", "stopping", "stopped", "failed"},
        "stopped": {"prepared", "stopped"},
        "failed": {"prepared", "stopped", "failed"},
    }
    _require(set(states) <= allowed.get(state, PROCESS_EDGES.keys()))

    if state == "starting":
        _require(all(p["state"] != "running" for p in processes.values()))
    if state == "running":
        expected = set(ROLES) - ({"imports", "sources"} if value["review_only"] else set())
        _require(
            all(processes[r]["state"] in ("registered", "running") for r in expected),
            "run_start_incomplete",
        )
    if state in ("running", "stopping", "stopped"):
        _require(gate == "released")
    if state == "stopped":
        expected = set(ROLES) - ({"imports", "sources"} if value["review_only"] else set())
        _require(
            all(processes[r]["state"] == "stopped" for r in expected), "run_processes_not_exited"
        )
    if state == "failed":
        _require(
            all(p["state"] in ("prepared", "stopped", "failed") for p in processes.values()),
            "run_processes_not_exited",
        )
    if state == "stopping":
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
        and all(type(v) is bool and v is True for v in evidence.values()),
        "run_evidence_required",
    )


def _recovery_proof(evidence, manifest_sha, run_id):
    _require(
        type(evidence) is dict and evidence.keys() == _RECOVERY_KEYS,
        "run_evidence_required",
        RunRecoveryRequired,
    )
    flags = {key: evidence[key] for key in _RECOVERY_FLAGS}
    _proof(flags, _RECOVERY_FLAGS)
    _require(
        _hash(evidence["unregistered_child_scan_sha256"])
        and evidence["scan_manifest_sha256"] == manifest_sha
        and evidence["scan_run_id"] == run_id,
        "run_recovery_scan_unbound",
        RunRecoveryRequired,
    )


def _exit_checks(role, pgid):
    if role == "postgres":
        return _PG_EXIT | ({"group_gone"} if pgid is not None else set())
    return _GROUP_EXIT


def _transition(old, state, role, identity, exit_code, evidence, confirm_run_id, manifest_sha):
    value = copy.deepcopy(old)
    phase = old["state"]
    _require(value["reconciliation"] is None, "invalid_run_transition")
    if role is None:
        _require(identity is None and exit_code is None, "invalid_run_transition")
        if state != "reconciled_failed":
            _require(confirm_run_id is None, "invalid_run_transition")
        if state == "reconciled_failed":
            _require(phase == "manual_recovery_required", "invalid_run_transition")
            _require(confirm_run_id == old["run_id"], "run_confirmation_required")
            _recovery_proof(evidence, manifest_sha, old["run_id"])
            value["reconciliation"] = {
                "unregistered_child_scan_sha256": evidence["unregistered_child_scan_sha256"],
                "scan_manifest_sha256": manifest_sha,
                "scan_run_id": old["run_id"],
            }
        elif state in ("stopped", "failed"):
            _require(phase in ("prepared", "starting", "stopping"), "invalid_run_transition")
            if phase in ("prepared", "starting"):
                _require(value["startup_gate"] == "held", "invalid_run_transition")
                try:
                    _proof(evidence, _STARTUP_EXIT)
                except RunStateError:
                    raise _UnverifiedExit from None
                _require(
                    all(
                        p["state"] in ("prepared", "stopped", "failed")
                        for p in value["processes"].values()
                    ),
                    "run_processes_not_exited",
                )
            else:
                try:
                    _proof(evidence, _ALL_EXIT)
                except RunStateError:
                    raise _UnverifiedExit from None
                _require(
                    all(
                        p["state"] in ("prepared", "stopped", "failed")
                        for p in value["processes"].values()
                    ),
                    "run_processes_not_exited",
                )
        elif state == "running":
            _require(
                phase == "starting" and value["startup_gate"] == "held", "invalid_run_transition"
            )
            expected = set(ROLES) - ({"imports", "sources"} if value["review_only"] else set())
            _require(
                all(value["processes"][r]["state"] == "registered" for r in expected),
                "run_start_incomplete",
            )
            _require(confirm_run_id is None, "invalid_run_transition")
            value["startup_gate"] = "released"
        else:
            _require(evidence is None, "invalid_run_transition")
        _require(state in RUN_EDGES[phase], "invalid_run_transition")
        value["state"] = state
    else:
        _require(confirm_run_id is None, "invalid_run_transition")
        _require(type(role) is str and role in ROLES, "invalid_run_role")
        rec = value["processes"][role]
        _require(
            type(state) is str and state in PROCESS_EDGES[rec["state"]], "invalid_run_transition"
        )
        if state == "unknown":
            _require(
                identity is None and exit_code is None and evidence is None,
                "invalid_process_identity",
            )
            value["state"] = "manual_recovery_required"
            rec["state"] = "unknown"
            rec["exit_code"] = None
        else:
            if state in ("stopping", "stopped"):
                _require(phase == "stopping", "invalid_run_transition")
            if phase == "starting":
                _require(value["startup_gate"] == "held", "invalid_run_transition")
                _require(state in ("registered", "failed"), "invalid_run_transition")
            elif phase == "running":
                _require(state in ("running", "failed"), "invalid_run_transition")
            elif phase == "stopping":
                _require(state in ("stopping", "stopped", "failed"), "invalid_run_transition")
            else:
                raise RunStateError("invalid_run_transition")

            if rec["state"] == "prepared" and state in ("registered", "failed"):
                _require(
                    type(identity) is dict and identity.keys() == _IDENTITY,
                    "invalid_process_identity",
                )
                candidate = dict(rec)
                candidate.update(identity)
                candidate["state"] = "registered"
                candidate["exit_code"] = None
                try:
                    _record(role, candidate)
                except RunStateError:
                    raise RunStateError("invalid_process_identity") from None
                rec.update(identity)
            else:
                _require(identity is None, "invalid_process_identity")

            if state in ("stopped", "failed"):
                checks = _exit_checks(role, rec["pgid"])
                if phase == "starting":
                    checks = checks | {
                        "startup_gate_held",
                        "no_service_process_alive",
                        "parent_pipe_eof",
                    }
                try:
                    _proof(evidence, checks)
                    if type(exit_code) is not int or not -(2**31) <= exit_code < 2**31:
                        raise _UnverifiedExit
                except (RunStateError, _UnverifiedExit):
                    raise _UnverifiedExit from None
            else:
                _require(exit_code is None and evidence is None, "invalid_run_transition")

            rec["exit_code"] = exit_code
            rec["state"] = state
            if state == "failed" and phase == "running":
                value["state"] = "stopping"

    validate_manifest(value)
    return value


def transition_manifest(
    old,
    state,
    role=None,
    identity=None,
    exit_code=None,
    evidence=None,
    confirm_run_id=None,
    expected_sha256=None,
):
    """Return a pure, validated successor; recovery evidence is SHA-bound to old."""
    validate_manifest(old)
    canonical_digest = hashlib.sha256(_canonical(old)).hexdigest()
    digest = canonical_digest if expected_sha256 is None else expected_sha256
    _require(_hash(digest), "run_manifest_changed")
    try:
        return _transition(old, state, role, identity, exit_code, evidence, confirm_run_id, digest)
    except _UnverifiedExit:
        raise RunStateError("run_exit_unverified") from None


def _canonical(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _private(info, mode, is_dir=False):
    kind = stat.S_ISDIR if is_dir else stat.S_ISREG
    if (
        info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != mode
        or not kind(info.st_mode)
        or (not is_dir and info.st_nlink != 1)
    ):
        raise RunRecoveryRequired("private_owned_path_required")


def _root_path(root):
    _require(isinstance(root, (str, Path)), "invalid_run_location")
    path = Path(root)
    _require(_path(str(path)) and str(path) != "/", "invalid_run_location")
    return path


@contextmanager
def _root_scope(root, *, create=False):
    root = _root_path(root)
    try:
        with _parent(root / ".run-state-root") as (root_fd, _), ExitStack() as stack:
            root_info = os.fstat(root_fd)
            _private(root_info, 0o700, is_dir=True)
            try:
                runs_fd = os.open(
                    "runs", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd
                )
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir("runs", 0o700, dir_fd=root_fd)
                os.fsync(root_fd)
                runs_fd = os.open(
                    "runs", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd
                )
            stack.callback(os.close, runs_fd)
            _private(os.fstat(runs_fd), 0o700, is_dir=True)

            try:
                lock_fd = os.open(
                    _LOCK_FILE,
                    os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=runs_fd,
                )
            except FileExistsError:
                lock_fd = os.open(
                    _LOCK_FILE, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=runs_fd
                )
            else:
                os.fsync(lock_fd)
                os.fsync(runs_fd)
            stack.callback(os.close, lock_fd)
            _private(os.fstat(lock_fd), 0o600)
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            yield root_fd, runs_fd, (str(root), root_info.st_dev, root_info.st_ino)
    except RunStateError:
        raise
    except (OSError, ValueError, RecursionError):
        raise RunRecoveryRequired("run_manifest_unreadable") from None


def _run_dir(runs_fd, run_id):
    if not _id(run_id):
        raise RunStateError("invalid_run_location")
    fd = os.open(
        run_id, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=runs_fd
    )
    _private(os.fstat(fd), 0o700, is_dir=True)
    return fd


def _pending_run_dir(runs_fd, name):
    if not _PENDING_RUN_RE.fullmatch(name):
        raise RunRecoveryRequired("run_staging_directory_invalid")
    fd = os.open(
        name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=runs_fd
    )
    try:
        _private(os.fstat(fd), 0o700, is_dir=True)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _remove_pending_run(runs_fd, name):
    """Remove only an unpublished, private staging directory with known files."""
    run_fd = _pending_run_dir(runs_fd, name)
    try:
        entries = []
        for child in os.listdir(run_fd):
            is_temp = re.fullmatch(r"\.state-[0-9a-f]{32}", child) is not None
            if child not in (_FILE, _ENDPOINT_CONTEXT_FILE) and not is_temp:
                raise RunRecoveryRequired("run_staging_contents_invalid")
            try:
                info = os.stat(child, dir_fd=run_fd, follow_symlinks=False)
            except OSError:
                raise RunRecoveryRequired("run_staging_contents_invalid") from None
            if (
                info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600
                or not stat.S_ISREG(info.st_mode)
            ):
                raise RunRecoveryRequired("run_staging_contents_invalid")
            entries.append((child, info, is_temp))
        for child, info, is_temp in entries:
            peers = [
                (peer_name, peer_temp)
                for peer_name, peer_info, peer_temp in entries
                if (peer_info.st_dev, peer_info.st_ino) == (info.st_dev, info.st_ino)
            ]
            if info.st_nlink != len(peers) or len(peers) > 2:
                raise RunRecoveryRequired("run_staging_contents_invalid")
            if len(peers) == 2 and not (
                sum(peer_temp for _, peer_temp in peers) == 1
                and sum(peer_name in (_FILE, _ENDPOINT_CONTEXT_FILE) for peer_name, _ in peers)
                == 1
            ):
                raise RunRecoveryRequired("run_staging_contents_invalid")
        for child, _info, _is_temp in entries:
            try:
                os.unlink(child, dir_fd=run_fd)
            except OSError:
                raise RunRecoveryRequired("run_staging_cleanup_failed") from None
        try:
            os.fsync(run_fd)
        except OSError:
            raise RunRecoveryRequired("run_staging_cleanup_failed") from None
    finally:
        os.close(run_fd)
    try:
        os.rmdir(name, dir_fd=runs_fd)
        os.fsync(runs_fd)
    except OSError:
        raise RunRecoveryRequired("run_staging_cleanup_failed") from None


def _cleanup_pending_runs(runs_fd):
    try:
        names = os.listdir(runs_fd)
    except OSError:
        raise RunRecoveryRequired("run_manifest_unreadable") from None
    for name in names:
        if not name.startswith(".pending-run-"):
            continue
        _remove_pending_run(runs_fd, name)


def _reject_json_constant(_value):
    raise ValueError("invalid JSON constant")


def _read_file(fd, name, binding, *, error="run_manifest_unreadable"):
    try:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(descriptor, "rb") as stream:
            before = os.fstat(descriptor)
            _private(before, 0o600)
            _require(0 < before.st_size <= _LIMIT)
            raw = stream.read(_LIMIT + 1)
            after = os.fstat(descriptor)
            named = os.stat(name, dir_fd=fd, follow_symlinks=False)
            _private(after, 0o600)
            _private(named, 0o600)
            _require(
                (before.st_dev, before.st_ino)
                == (after.st_dev, after.st_ino)
                == (named.st_dev, named.st_ino)
                and len(raw) == before.st_size == after.st_size == named.st_size
                and before.st_ctime_ns == after.st_ctime_ns == named.st_ctime_ns
                and before.st_mtime_ns == after.st_mtime_ns == named.st_mtime_ns,
                "run_manifest_changed",
            )
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique,
            parse_constant=_reject_json_constant,
        )
        if name == _FILE:
            validate_manifest(value)
            _require(
                tuple(value[k] for k in ("root", "root_dev", "root_ino", "run_id")) == binding,
                "run_identity_mismatch",
            )
        else:
            _validate_block(value, binding)
        return value, hashlib.sha256(raw).hexdigest()
    except RunStateError as exc:
        raise RunRecoveryRequired(*exc.args) from None
    except (OSError, ValueError, UnicodeError, RecursionError):
        raise RunRecoveryRequired(error) from None


def _validate_block(value, binding):
    keys = {
        "format",
        "root",
        "root_dev",
        "root_ino",
        "run_id",
        "run_manifest_sha256",
        "scan_sha256",
        "reason",
        "generation",
        "previous_block_sha256",
        "state",
        "cleared_by",
    }
    _require(type(value) is dict and value.keys() == keys)
    block_format = value["format"]
    _require(type(block_format) is int and block_format in (1, 2))
    _require(
        tuple(value[k] for k in ("root", "root_dev", "root_ino", "run_id")) == binding,
        "run_identity_mismatch",
    )
    _require(_hash(value["run_manifest_sha256"]) and _hash(value["scan_sha256"]))
    _require(_integer(value["generation"], 1))
    if value["generation"] == 1:
        _require(value["previous_block_sha256"] is None)
    else:
        _require(_hash(value["previous_block_sha256"]))
    _require(type(value["reason"]) is str and value["reason"] in _BLOCK_REASONS)
    _require(type(value["state"]) is str and value["state"] in ("blocked", "cleared"))
    cleared = value["cleared_by"]
    if value["state"] == "blocked":
        _require(cleared is None)
    else:
        cleared_keys = {
            "run_manifest_sha256",
            "unregistered_child_scan_sha256",
            "confirm_run_id",
        }
        if block_format == 2:
            cleared_keys.add("previous_block_sha256")
        _require(
            type(cleared) is dict
            and cleared.keys() == cleared_keys
        )
        _require(
            _hash(cleared["run_manifest_sha256"])
            and cleared["run_manifest_sha256"] == value["run_manifest_sha256"]
            and _hash(cleared["unregistered_child_scan_sha256"])
            and cleared["confirm_run_id"] == value["run_id"]
        )
        if block_format == 2:
            _require(_hash(cleared["previous_block_sha256"]))


def _write_bytes(fd, name, raw, *, create):
    _require(len(raw) <= _LIMIT)
    temp = ".state-" + uuid4().hex
    try:
        descriptor = os.open(
            temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd
        )
        with os.fdopen(descriptor, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            if stream.write(raw) != len(raw):
                raise OSError("short state write")
            stream.flush()
            os.fsync(stream.fileno())
        if create:
            os.link(temp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        else:
            os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
    except FileExistsError:
        raise RunStateError("run_manifest_exists") from None
    except OSError:
        raise RunStateError("run_manifest_write_failed") from None
    finally:
        try:
            os.unlink(temp, dir_fd=fd)
        except FileNotFoundError:
            pass
        except OSError:
            raise RunRecoveryRequired("run_manifest_durability_unknown") from None
    try:
        os.fsync(fd)
    except OSError:
        raise RunRecoveryRequired("run_manifest_durability_unknown") from None
    return hashlib.sha256(raw).hexdigest()


def _write_file(fd, name, value, *, create):
    return _write_bytes(fd, name, _canonical(value), create=create)


def _assert_no_recovery_block(runs_fd, binding):
    try:
        names = os.listdir(runs_fd)
    except OSError:
        raise RunRecoveryRequired("run_manifest_unreadable") from None
    for name in names:
        if name.startswith("."):
            continue
        if not _id(name):
            raise RunRecoveryRequired("run_manifest_unreadable")
        try:
            run_fd = _run_dir(runs_fd, name)
        except OSError:
            raise RunRecoveryRequired("run_manifest_unreadable") from None
        try:
            run_binding = (*binding, name)
            manifest, manifest_sha = _read_file(run_fd, _FILE, run_binding)
            if manifest["state"] not in ("stopped", "failed", "reconciled_failed"):
                raise RunRecoveryRequired("run_restart_blocked")
            try:
                os.stat(_BLOCK_FILE, dir_fd=run_fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            except OSError:
                raise RunRecoveryRequired("run_manifest_unreadable") from None
            block, _ = _read_file(run_fd, _BLOCK_FILE, run_binding)
            _require(
                block["run_manifest_sha256"] == manifest_sha,
                "recovery_block_manifest_mismatch",
                RunRecoveryRequired,
            )
            if block["state"] == "blocked":
                raise RunRecoveryRequired("run_restart_blocked")
        finally:
            os.close(run_fd)


def create_run(
    root,
    run_id,
    *,
    review_only=False,
    endpoint_context_sha256=None,
    endpoint_context=None,
):
    """Create all run directories durably, then exclusively publish prepared state."""
    context_raw = None
    if endpoint_context is not None:
        _require(type(endpoint_context) is dict, "invalid_run_location")
        context_raw = _canonical(endpoint_context)
        context_digest = hashlib.sha256(context_raw).hexdigest()
        _require(
            endpoint_context_sha256 is None or endpoint_context_sha256 == context_digest,
            "invalid_run_location",
        )
        endpoint_context_sha256 = context_digest
    _require(
        type(review_only) is bool
        and _id(run_id)
        and (endpoint_context_sha256 is None or _hash(endpoint_context_sha256)),
        "invalid_run_location",
    )
    with _root_scope(root, create=True) as (_, runs_fd, binding):
        _cleanup_pending_runs(runs_fd)
        try:
            os.stat(run_id, dir_fd=runs_fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise RunStateError("run_manifest_exists")
        _assert_no_recovery_block(runs_fd, binding)
        pending_name = ".pending-run-" + uuid4().hex
        pending_created = False
        published = False
        try:
            os.mkdir(pending_name, 0o700, dir_fd=runs_fd)
            pending_created = True
            os.fsync(runs_fd)
            run_fd = _pending_run_dir(runs_fd, pending_name)
            try:
                if context_raw is not None:
                    _write_bytes(run_fd, _ENDPOINT_CONTEXT_FILE, context_raw, create=True)
                path, dev, ino = binding
                value = {
                    "format": 2,
                    "root": path,
                    "root_dev": dev,
                    "root_ino": ino,
                    "run_id": run_id,
                    "endpoint_context_sha256": endpoint_context_sha256,
                    "state": "prepared",
                    "review_only": review_only,
                    "startup_gate": "held",
                    "reconciliation": None,
                    "processes": {
                        role: {
                            **dict.fromkeys(_IDENTITY | {"exit_code"}),
                            "state": "prepared",
                        }
                        for role in ROLES
                    },
                }
                validate_manifest(value)
                digest = _write_file(run_fd, _FILE, value, create=True)
            finally:
                os.close(run_fd)
            try:
                os.rename(
                    pending_name,
                    run_id,
                    src_dir_fd=runs_fd,
                    dst_dir_fd=runs_fd,
                )
            except FileExistsError:
                raise RunStateError("run_manifest_exists") from None
            except OSError:
                raise RunStateError("run_manifest_write_failed") from None
            published = True
            try:
                os.fsync(runs_fd)
            except OSError:
                raise RunRecoveryRequired("run_manifest_durability_unknown") from None
            return digest
        except BaseException:
            if pending_created and not published:
                try:
                    os.stat(pending_name, dir_fd=runs_fd, follow_symlinks=False)
                except FileNotFoundError:
                    try:
                        os.stat(run_id, dir_fd=runs_fd, follow_symlinks=False)
                    except FileNotFoundError:
                        raise RunRecoveryRequired(
                            "run_manifest_durability_unknown"
                        ) from None
                    except OSError:
                        raise RunRecoveryRequired(
                            "run_manifest_durability_unknown"
                        ) from None
                    published = True
                except OSError:
                    raise RunRecoveryRequired("run_manifest_durability_unknown") from None
                if not published:
                    _remove_pending_run(runs_fd, pending_name)
            raise


def _read_locked(runs_fd, binding, run_id):
    run_fd = _run_dir(runs_fd, run_id)
    try:
        return _read_file(run_fd, _FILE, (*binding, run_id))
    finally:
        os.close(run_fd)


def read_run(root, run_id):
    """Return (validated manifest, raw SHA-256), failing closed on damaged state."""
    with _root_scope(root) as (_, runs_fd, binding):
        return _read_locked(runs_fd, binding, run_id)


def _recovery_successor(value):
    result = copy.deepcopy(value)
    result["state"] = "manual_recovery_required"
    return result


def _update(
    root, run_id, expected_sha256, state, role, identity, exit_code, evidence, confirm_run_id
):
    with _root_scope(root) as (_, runs_fd, binding):
        value, actual = _read_locked(runs_fd, binding, run_id)
        _require(_hash(expected_sha256) and expected_sha256 == actual, "run_manifest_changed")
        try:
            new = _transition(
                value, state, role, identity, exit_code, evidence, confirm_run_id, actual
            )
        except _UnverifiedExit:
            new = _recovery_successor(value)
            if role is None:
                new["state"] = "manual_recovery_required"
            else:
                record = new["processes"][role]
                record["state"] = "unknown"
                record["exit_code"] = None
            validate_manifest(new)
            run_fd = _run_dir(runs_fd, run_id)
            try:
                _write_file(run_fd, _FILE, new, create=False)
            finally:
                os.close(run_fd)
            raise RunRecoveryRequired("run_exit_unverified") from None

        run_fd = _run_dir(runs_fd, run_id)
        try:
            new_sha = _write_file(run_fd, _FILE, new, create=False)
        finally:
            os.close(run_fd)
        return new_sha


def update_run(
    root, run_id, *, expected_sha256, state, role=None, identity=None, exit_code=None, evidence=None
):
    """Commit one forward run/process transition under root lock and SHA CAS."""
    return _update(root, run_id, expected_sha256, state, role, identity, exit_code, evidence, None)


def _validate_recovery_evidence(evidence, expected_sha256, run_id):
    _recovery_proof(evidence, expected_sha256, run_id)


def _clear_block_locked(
    runs_fd,
    binding,
    run_id,
    manifest_sha,
    evidence,
    expected_block_sha256,
    *,
    required=False,
):
    run_fd = _run_dir(runs_fd, run_id)
    try:
        try:
            os.stat(_BLOCK_FILE, dir_fd=run_fd, follow_symlinks=False)
        except FileNotFoundError:
            if required:
                raise RunRecoveryRequired("recovery_block_missing") from None
            _require(
                expected_block_sha256 is None,
                "recovery_block_changed",
                RunRecoveryRequired,
            )
            return None
        except OSError:
            raise RunRecoveryRequired("run_manifest_unreadable") from None
        block, block_sha = _read_file(run_fd, _BLOCK_FILE, binding)
        _require(
            block_sha == expected_block_sha256,
            "recovery_block_changed",
            RunRecoveryRequired,
        )
        _validate_recovery_evidence(evidence, manifest_sha, run_id)
        if block["state"] == "cleared":
            cleared = block["cleared_by"]
            _require(
                block["run_manifest_sha256"] == manifest_sha
                and cleared["run_manifest_sha256"] == manifest_sha
                and cleared["unregistered_child_scan_sha256"]
                == evidence["unregistered_child_scan_sha256"],
                "recovery_block_changed",
                RunRecoveryRequired,
            )
            return block_sha
        _require(
            block["run_manifest_sha256"] == manifest_sha,
            "recovery_block_changed",
            RunRecoveryRequired,
        )
        updated = copy.deepcopy(block)
        updated["format"] = 2
        updated["state"] = "cleared"
        updated["cleared_by"] = {
            "run_manifest_sha256": manifest_sha,
            "unregistered_child_scan_sha256": evidence["unregistered_child_scan_sha256"],
            "confirm_run_id": run_id,
            "previous_block_sha256": block_sha,
        }
        return _write_file(run_fd, _BLOCK_FILE, updated, create=False)
    finally:
        os.close(run_fd)


def reconcile_run(
    root,
    run_id,
    *,
    expected_sha256,
    confirm_run_id,
    evidence,
    expected_block_sha256=None,
):
    """Explicitly reconcile a manual run or clear its SHA-bound terminal block."""
    with _root_scope(root) as (_, runs_fd, binding):
        value, actual = _read_locked(runs_fd, binding, run_id)
        _require(_hash(expected_sha256) and expected_sha256 == actual, "run_manifest_changed")
        _require(confirm_run_id == run_id, "run_confirmation_required")
        _validate_recovery_evidence(evidence, actual, run_id)
        if value["state"] == "manual_recovery_required":
            _clear_block_locked(
                runs_fd,
                (*binding, run_id),
                run_id,
                actual,
                evidence,
                expected_block_sha256,
            )
            value = _transition(
                value, "reconciled_failed", None, None, None, evidence, confirm_run_id, actual
            )
            run_fd = _run_dir(runs_fd, run_id)
            try:
                new_sha = _write_file(run_fd, _FILE, value, create=False)
            finally:
                os.close(run_fd)
            return new_sha
        _require(
            value["state"] in ("stopped", "failed", "reconciled_failed"), "invalid_run_transition"
        )
        return _clear_block_locked(
            runs_fd,
            (*binding, run_id),
            run_id,
            actual,
            evidence,
            expected_block_sha256,
            required=True,
        )


def create_recovery_block(root, run_id, *, expected_sha256, scan_sha256, reason):
    """Persist an independent block after a terminal-run restart scan finds residue."""
    with _root_scope(root) as (_, runs_fd, binding):
        value, actual = _read_locked(runs_fd, binding, run_id)
        _require(_hash(expected_sha256) and actual == expected_sha256, "run_manifest_changed")
        _require(
            value["state"] in ("stopped", "failed", "reconciled_failed"), "invalid_run_transition"
        )
        _require(
            _hash(scan_sha256) and type(reason) is str and reason in _BLOCK_REASONS,
            "invalid_recovery_block",
        )
        run_fd = _run_dir(runs_fd, run_id)
        try:
            try:
                os.stat(_BLOCK_FILE, dir_fd=run_fd, follow_symlinks=False)
            except FileNotFoundError:
                previous = None
                generation = 1
                create = True
            else:
                previous_block, previous = _read_file(run_fd, _BLOCK_FILE, (*binding, run_id))
                _require(
                    previous_block["state"] == "cleared",
                    "recovery_block_already_active",
                    RunRecoveryRequired,
                )
                generation = previous_block["generation"] + 1
                create = False
            block = {
                "format": 2,
                "root": binding[0],
                "root_dev": binding[1],
                "root_ino": binding[2],
                "run_id": run_id,
                "run_manifest_sha256": actual,
                "scan_sha256": scan_sha256,
                "reason": reason,
                "generation": generation,
                "previous_block_sha256": previous,
                "state": "blocked",
                "cleared_by": None,
            }
            return _write_file(run_fd, _BLOCK_FILE, block, create=create)
        finally:
            os.close(run_fd)


def read_recovery_block(root, run_id):
    """Read and validate one independent recovery block."""
    with _root_scope(root) as (_, runs_fd, binding):
        run_manifest, manifest_sha = _read_locked(runs_fd, binding, run_id)
        _require(
            run_manifest["state"] in ("stopped", "failed", "reconciled_failed"),
            "invalid_run_transition",
        )
        run_fd = _run_dir(runs_fd, run_id)
        try:
            block = _read_file(run_fd, _BLOCK_FILE, (*binding, run_id))
            _require(
                block[0]["run_manifest_sha256"] == manifest_sha,
                "recovery_block_manifest_mismatch",
                RunRecoveryRequired,
            )
            return block
        finally:
            os.close(run_fd)


def verify_recovery_snapshot(
    root, run_id, *, expected_manifest_sha256, expected_block_sha256
):
    """Atomically verify a terminal manifest and optional block generation under F1 lock."""
    with _root_scope(root) as (_, runs_fd, binding):
        manifest, manifest_sha = _read_locked(runs_fd, binding, run_id)
        _require(
            manifest_sha == expected_manifest_sha256,
            "run_recovery_snapshot_changed",
            RunRecoveryRequired,
        )
        run_fd = _run_dir(runs_fd, run_id)
        try:
            try:
                os.stat(_BLOCK_FILE, dir_fd=run_fd, follow_symlinks=False)
            except FileNotFoundError:
                _require(
                    expected_block_sha256 is None,
                    "run_recovery_snapshot_changed",
                    RunRecoveryRequired,
                )
                return manifest, manifest_sha, None, None
            except OSError:
                raise RunRecoveryRequired("run_recovery_snapshot_changed") from None
            block, block_sha = _read_file(run_fd, _BLOCK_FILE, (*binding, run_id))
            _require(
                block_sha == expected_block_sha256
                and block["run_manifest_sha256"] == manifest_sha,
                "run_recovery_snapshot_changed",
                RunRecoveryRequired,
            )
            return manifest, manifest_sha, block, block_sha
        finally:
            os.close(run_fd)
