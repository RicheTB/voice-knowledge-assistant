"""Explicit, owned foreground stack and offline backup/held restore for the local MVP.

No external DSN, existing-service adoption, automatic migrations, daemon install,
model download or supplier fallback. Run with the project's installed Python.
"""

import argparse
import errno
import fcntl
import functools
import hashlib
import hmac
import importlib.util
import json
import math
import os
import re
import secrets
import shlex
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from importlib.metadata import distributions, version
from importlib.resources import files
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

FORMAT = 3
SCHEMAS = (
    "vka_billing",
    "vka_chat",
    "vka_privacy",
    "vka_queue",
    "vka_research",
    "vka_source",
    "vka_vector",
)
MIGRATIONS = {
    "vka_queue": "sql",
    "vka_vector": "vector_sql",
    "vka_chat": "chat_sql",
    "vka_billing": "billing_sql",
}
CONFIG_KEYS = {
    "format",
    "uid",
    "root",
    "pg_bin",
    "redis_bin",
    "web_dist",
    "model_root",
    "assets",
    "api_port",
    "system_id",
    "restore_hold",
    "ready",
    "pg_config",
    "prerequisites",
}
MIGRATION_CONFIG_KEY = "migration_state_sha256"
DUMP_LIMIT = 8 * 1024**3
BACKUP_KEYS = {
    "format",
    "package_version",
    "created_at",
    "snapshot_at",
    "dump",
    "migrations",
    "inventory",
    "resources",
    "artifacts",
    "elapsed_seconds",
    "settings",
    "external_reconciliation_required",
    "credentials_included",
}


class LocalError(RuntimeError):
    """Only static, safe error codes cross the CLI boundary."""


class MigrationDeadlineExceeded(BaseException):
    """Cancellation must cross adapters that translate ordinary data errors."""


def fail(code):
    raise LocalError(code)


def _bind_local_tcp_port(address):
    """Check that no listener accepts the endpoint, ignoring harmless TIME_WAIT."""
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(address)
    with socket.socket() as probe:
        probe.settimeout(0.25)
        result = probe.connect_ex(address)
    if result == 0:
        raise OSError(errno.EADDRINUSE, "TCP listener accepts connections", address)
    if result != errno.ECONNREFUSED:
        raise OSError(result, os.strerror(result), address)


def absolute(path):
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts or any(c in str(path) for c in "\r\n\0'"):
        fail("absolute_canonical_path_required")
    for parent in reversed((path, *path.parents)):
        if parent.is_symlink():
            fail("symlink_path_denied")
    return path


def private(path, directory=False):
    path = absolute(path)
    info = path.lstat()
    expected = 0o700 if directory else 0o600
    if (
        info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != expected
        or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
    ):
        fail("private_owned_path_required")
    return path


def read_private(path, limit=2 * 1024**2):
    path = private(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            fail("private_file_limit")
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        fail("private_file_limit")
    return raw


def parse_json(raw):
    def pairs(values):
        result = {}
        for k, v in values:
            if k in result:
                fail("duplicate_json_key")
            result[k] = v
        return result

    return json.loads(raw, object_pairs_hook=pairs)


def read_json(path):
    return parse_json(read_private(path))


def write_new(path, value, *, limit=2 * 1024**2):
    raw = _private_json_bytes(value)
    if len(raw) > limit:
        fail("private_file_limit")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def _private_json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode() + b"\n"


def update_config(root, value):
    private(root / "local.json")
    temp = root / (".config-" + uuid4().hex)
    try:
        write_new(temp, value)
        os.replace(temp, root / "local.json")
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


def clean_env():
    # Do not carry proxy, libpq, model credentials, dotenv or Python injection settings.
    return {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "LANG": "C", "TZ": "UTC"}


def run_command(argv, *, env=None, timeout=60):
    with subprocess.Popen(
        argv,
        env=env or clean_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as process:
        try:
            stdout, _ = process.communicate(timeout=timeout)
        except BaseException:
            # Only the handle created here is cancelled; never inspect or kill
            # an ambient PID. Reap it before the database context unwinds.
            process.kill()
            process.communicate()
            raise
        if process.returncode:
            fail("owned_command_failed")
        return stdout


def sha_file(path, limit=DUMP_LIMIT):
    path = private(path)
    h, total = hashlib.sha256(), 0
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            fail("regular_file_required")
        while block := stream.read(1024**2):
            total += len(block)
            if total > limit:
                fail("backup_size_limit")
            h.update(block)
    return {"sha256": h.hexdigest(), "bytes": total}


def resources():
    result = {}
    for package in ("vka_core", "vka_api", "vka_worker"):

        def walk(p, prefix):
            for child in sorted(p.iterdir(), key=lambda x: x.name):
                name = prefix + "/" + child.name
                if child.is_dir() and child.name != "__pycache__":
                    walk(child, name)
                elif child.name.endswith((".py", ".sql")):
                    result[name] = hashlib.sha256(child.read_bytes()).hexdigest()

        walk(files(package), package)
    return result


def public_hash(path, limit=64 * 1024**2):
    path = absolute(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            fail("artifact_file_invalid")
        h, count = hashlib.sha256(), 0
        while block := stream.read(1024**2):
            count += len(block)
            if count > limit:
                fail("artifact_file_limit")
            h.update(block)
    return {"sha256": h.hexdigest(), "bytes": count}


def artifact_state(c):
    """Bind required public model/build/lock/launcher bytes; no secrets or data files."""
    from vka_core.embedding_eval import ASSETS_SHA256

    assets = public_hash(Path(c["assets"]), 1024**2)
    if assets["sha256"] != ASSETS_SHA256:
        fail("unverified_model_manifest")
    root, web, total = absolute(c["web_dist"]), {}, 0
    for path in sorted(root.rglob("*")):
        absolute(path)
        if path.is_file():
            item = public_hash(path, 16 * 1024**2)
            total += item["bytes"]
            web[str(path.relative_to(root))] = item
            if len(web) > 512 or total > 64 * 1024**2:
                fail("web_artifact_limit")
    if "index.html" not in web:
        fail("web_build_missing")
    checkout = Path(__file__).resolve().parents[1]
    installed = {}
    for distribution in distributions():
        name = re.sub(r"[-_.]+", "-", distribution.metadata["Name"].lower())
        if name in installed and installed[name] != distribution.version:
            fail("conflicting_installed_versions")
        installed[name] = distribution.version
    installed = dict(sorted(installed.items()))
    return {
        "assets": assets,
        "web": web,
        "installed": installed,
        "python": sys.version.split()[0],
        "launcher": public_hash(Path(__file__)),
        "snapshot_helper": public_hash(Path(__file__).with_name("pg_snapshot.py")),
        "pyproject": public_hash(checkout / "pyproject.toml"),
        "uv_lock": public_hash(checkout / "uv.lock"),
    }


def pg_configuration(root):
    return {
        name: sha_file(root / "pgdata" / name, 1024**2)["sha256"]
        for name in ("postgresql.conf", "postgresql.auto.conf", "pg_hba.conf", "pg_ident.conf")
    }


@contextmanager
def locked(root):
    private(root, directory=True)
    path = root / "lifecycle.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        private(path)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fail("stack_is_busy")
        yield
    finally:
        os.close(fd)


@contextmanager
def locked_roots(*roots):
    """Acquire multiple root lifecycle locks in one normalized byte order."""
    ordered = sorted((absolute(root) for root in roots), key=lambda path: os.fsencode(str(path)))
    if len(set(ordered)) != len(ordered):
        fail("migration_root_identity_conflict")
    with ExitStack() as stack:
        for root in ordered:
            stack.enter_context(locked(root))
        yield


@contextmanager
def locked_stack(root):
    """Hold both identities for a migration root's ordinary local operation."""
    root = absolute(root)
    state_path = root / "migration-state.json"
    try:
        state_path.lstat()
        state_present = True
    except FileNotFoundError:
        state_present = False
    except OSError:
        state_present = True

    if not state_present:
        with locked(root):
            yield
        return

    try:
        from vka_core.migration_receipt import assert_root_identity, read_receipt

        initial, initial_sha256 = read_receipt(root)
        source_root = absolute(Path(initial["source_root"]))
        with locked_roots(source_root, root):
            current, current_sha256 = read_receipt(root)
            if current_sha256 != initial_sha256 or current["source_root"] != initial["source_root"]:
                fail("migration_root_state_changed")
            assert_root_identity(current, "target", root)
            assert_root_identity(current, "source", source_root)
            yield
    except Exception:
        if isinstance(locals().get("initial"), dict):
            raise
        # A corrupt receipt cannot supply an untrusted source path. Acquire the
        # target lock only; config() then rejects its state before any service starts.
        with locked(root):
            yield


def _assert_migration_admission_clear(root):
    for name, code in (
        ("migration-admission.json", "migration_admission_recovery_required"),
        ("migration-state-update.json", "migration_receipt_recovery_required"),
    ):
        try:
            (root / name).lstat()
        except FileNotFoundError:
            continue
        except OSError:
            fail(code)
        fail(code)


def config(root):
    private(root, directory=True)
    _assert_migration_admission_clear(root)
    c = read_json(root / "local.json")
    if (
        not isinstance(c, dict)
        or set(c) not in (CONFIG_KEYS, CONFIG_KEYS | {MIGRATION_CONFIG_KEY})
        or c["format"] != FORMAT
        or type(c["uid"]) is not int
        or c["uid"] != os.getuid()
        or c["root"] != str(root)
        or type(c["ready"]) is not bool
        or type(c["restore_hold"]) is not bool
        or type(c["api_port"]) is not int
        or not 1024 <= c["api_port"] <= 65535
        or not isinstance(c["system_id"], str)
        or not c["system_id"].isdigit()
    ):
        fail("invalid_stack_config")
    for key in ("pg_bin", "redis_bin", "web_dist", "model_root", "assets"):
        absolute(c[key])
    if not c["ready"]:
        fail("initialization_incomplete")
    _validate_migration_root(root, c)
    return c


def _validate_migration_root(root, c):
    """Fail closed when either half of a migration-root marker is present."""
    state_path = root / "migration-state.json"
    try:
        state_path.lstat()
        state_present = True
    except FileNotFoundError:
        state_present = False
    except OSError:
        fail("migration_root_state_invalid")

    marker_present = MIGRATION_CONFIG_KEY in c
    if not state_present and not marker_present:
        return
    if not state_present or not marker_present:
        fail("migration_root_state_binding_invalid")

    try:
        from vka_core.migration_receipt import assert_root_identity, read_receipt

        receipt, digest = read_receipt(root)
        assert_root_identity(receipt, "target", root)
        source_root = absolute(Path(receipt["source_root"]))
        assert_root_identity(receipt, "source", source_root)
        source_config_raw = read_private(source_root / "local.json")
        source_config = parse_json(source_config_raw)
        source_held_config_sha256 = hashlib.sha256(source_config_raw).hexdigest()
        activation_report = None
        if receipt["phase"] == "activated" and receipt["format"] in {2, 3, 4}:
            activation_report, activation_report_sha256 = _read_migration_activation_report(root)
            _assert_activation_report_matches(
                receipt,
                activation_report,
                activation_report_sha256,
                source_root,
                root,
            )
            if activation_report["format"] == "vka-migration-activation-report-v2":
                if receipt["format"] in {3, 4}:
                    fail("migration_activation_report_mismatch")
                _chat_report, chat_report_sha256 = _verify_chat_migration_report(
                    root,
                    receipt,
                    activation_report["verified_receipt_sha256"],
                    activation_report["source_admission_marker_sha256"],
                )
                if chat_report_sha256 != activation_report["chat_migration_report_sha256"]:
                    fail("migration_activation_report_mismatch")
            elif receipt["format"] in {3, 4}:
                _verify_bound_legacy_chat_migration_report(
                    root, receipt, activation_report["source_admission_marker_sha256"]
                )
            else:
                fail("migration_chat_upgrade_required")
            if activation_report_sha256 != receipt["activation_report_sha256"]:
                fail("migration_activation_report_mismatch")
    except Exception:
        fail("migration_root_state_invalid")

    if (
        c[MIGRATION_CONFIG_KEY] != digest
        or receipt["phase"] != "activated"
        or receipt["manual_recovery_required"]
        or not all(receipt["activation_steps"].values())
        or c["restore_hold"]
        or c["system_id"] != receipt["target_system_id"]
        or source_held_config_sha256 != receipt["source_held_config_sha256"]
        or not isinstance(source_config, dict)
        or set(source_config) != CONFIG_KEYS
        or source_config["format"] != FORMAT
        or source_config["uid"] != os.getuid()
        or source_config["root"] != str(source_root)
        or source_config["system_id"] != receipt["source_system_id"]
        or source_config["ready"] is not True
        or source_config["restore_hold"] is not True
        or activation_report is None
    ):
        fail("migration_root_not_activated")
    _assert_activated_source_admission(
        source_root,
        receipt,
        activation_report["source_admission_marker_sha256"],
    )


def _migration_admission_identity_from_receipt(receipt):
    return {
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
    }


def _assert_activated_source_admission(source_root, receipt, expected_sha256):
    marker = _migration_admission_marker(
        source_root, _migration_admission_identity_from_receipt(receipt)
    )
    if (
        marker["state"] != "closed"
        or sha_file(source_root / "migration-admission.json", 16 * 1024)["sha256"]
        != expected_sha256
    ):
        fail("migration_admission_recovery_required")


def binary(c, name):
    path = Path(c["pg_bin"]) / name
    if not path.is_file() or not os.access(path, os.X_OK):
        fail("postgres_binary_missing")
    return str(path)


def dsn(root, *, port=5432):
    return make_conninfo(
        host=str(root / "socket"),
        port=port,
        user="vka_local",
        dbname="postgres",
        connect_timeout=3,
    )


def connect(root, *, port=5432):
    return psycopg.connect(
        dsn(root, port=port),
        options="-c timezone=UTC -c statement_timeout=300000 "
        "-c lock_timeout=3000 -c extra_float_digits=3",
    )


def pg(c, *args):
    return run_command(
        [binary(c, "pg_ctl"), "-D", str(Path(c["root"]) / "pgdata"), *args], timeout=40
    )


@contextmanager
def cancellation_signals():
    """Translate termination into stack unwinding for init/backup/restore too."""
    previous = {}

    def cancel(signum, frame):
        raise KeyboardInterrupt

    for signum in (signal.SIGINT, signal.SIGTERM):
        previous[signum] = signal.signal(signum, cancel)
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


@contextmanager
def defer_signals():
    """Finish owned PG lifecycle operations before delivering cancellation to Python."""
    pending, previous = [], {}

    def remember(signum, frame):
        if signum not in pending:
            pending.append(signum)

    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGALRM):
        previous[signum] = signal.signal(signum, remember)
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
        for signum in pending:
            handler = previous[signum]
            if callable(handler):
                handler(signum, None)
            elif handler != signal.SIG_IGN:
                raise KeyboardInterrupt


def _postmaster_pid(root):
    raw = read_private(root / "pgdata/postmaster.pid", 4096)
    try:
        pid = int(raw.splitlines()[0])
    except (ValueError, IndexError):
        fail("postgres_pid_invalid")
    if pid < 1:
        fail("postgres_pid_invalid")
    return pid


@contextmanager
def database(
    c, *, verify=True, on_started=None, on_stopping=None, on_stopped=None, migration_owner=None
):
    root = Path(c["root"])
    private(root / "pgdata", directory=True)
    private(root / "socket", directory=True)
    if (root / "pgdata/postmaster.pid").exists():
        fail("postgres_already_running_or_unclean")
    private(root / "postgres.log")
    if pg_configuration(root) != c["pg_config"]:
        fail("postgres_config_changed")
    if (root / "pgdata/standby.signal").exists() or (root / "pgdata/recovery.signal").exists():
        fail("unexpected_physical_recovery")
    expected_settings = {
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
    for name, expected in expected_settings.items():
        actual = run_command([binary(c, "postgres"), "-D", str(root / "pgdata"), "-C", name])
        if actual.decode().strip() != expected:
            fail("postgres_endpoint_configuration_changed")
    if verify:
        control = run_command([binary(c, "pg_controldata"), "-D", str(root / "pgdata")])
        identity = [
            line.split(":", 1)[1].strip()
            for line in control.decode().splitlines()
            if line.startswith("Database system identifier:")
        ]
        if identity != [c["system_id"]]:
            fail("database_identity_mismatch")
    started = False
    owned_entry = None
    attempted = False
    preserve = False
    try:
        attempted = True
        with defer_signals():
            if migration_owner is not None:
                ownership, spec = migration_owner
                owned_entry = _prepare_migration_postgres(ownership, spec)
                spec["runtime_port"] = owned_entry["runtime_port"]
                _launch_migration_postgres(owned_entry)
            else:
                pg(c, "-l", str(root / "postgres.log"), "-w", "start")
            started = True
            if owned_entry is not None:
                connection = _wait_migration_postgres(
                    owned_entry,
                    lambda: connect(root, port=owned_entry["runtime_port"]),
                )
            else:
                connection = connect(root)
        with connection as conn:
            actual = str(
                conn.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0]
            )
            if verify and actual != c["system_id"]:
                fail("database_identity_mismatch")
        if on_started is not None:
            on_started(_postmaster_pid(root))
        yield actual
    except LocalError as exc:
        preserve = str(exc) == "shutdown_incomplete_preserve_dependencies"
        raise
    finally:
        if migration_owner is not None:
            if owned_entry is not None:
                _cleanup_migration_postgres_interrupt_safe([owned_entry])
        elif not preserve and (
            started or (attempted and (root / "pgdata/postmaster.pid").exists())
        ):
            pending_error = sys.exc_info()[1]
            stopping_error = None
            if on_stopping is not None:
                try:
                    on_stopping()
                except BaseException as exc:
                    stopping_error = exc
            if stopping_error is not None:
                # The callback performs the last ownership check. If it cannot
                # prove this is still our postmaster, never ask pg_ctl to stop it.
                raise stopping_error
            try:
                with defer_signals():
                    pg(c, "-m", "fast", "-w", "stop")
            except BaseException:
                # A process-exit probe is the original service failure. The
                # outer runner still verifies the stopped state independently;
                # do not replace that diagnosis with pg_ctl's expected failure
                # when PostgreSQL has already exited.
                if (
                    isinstance(pending_error, LocalError)
                    and str(pending_error) == "owned_service_exited"
                ):
                    raise pending_error from None
                raise
            if on_stopped is not None:
                on_stopped()


_SOURCE_PG_SETTINGS = {
    "listen_addresses": "",
    "unix_socket_directories": None,
    "unix_socket_permissions": "448",
    "port": "5432",
    "data_directory": None,
    "config_file": None,
    "hba_file": None,
    "ident_file": None,
    "external_pid_file": "",
    "logging_collector": "off",
    "archive_mode": "off",
    "restore_command": "",
    "shared_preload_libraries": "",
}


def _source_binary(spec, name):
    path = absolute(Path(spec["pg_bin"]) / name)
    if not path.is_file() or not os.access(path, os.X_OK):
        fail("source_postgres_binary_missing")
    return str(path)


def _source_command(spec, *args, timeout=40):
    return run_command(
        [_source_binary(spec, "pg_ctl"), "-D", spec["pgdata"], *args], timeout=timeout
    )


def _read_source_system_id(spec):
    raw = run_command(
        [_source_binary(spec, "pg_controldata"), "-D", spec["pgdata"]], timeout=20
    ).decode()
    values = [
        line.split(":", 1)[1].strip()
        for line in raw.splitlines()
        if line.startswith("Database system identifier:")
    ]
    if len(values) != 1 or not values[0].isdigit():
        fail("source_database_identity_mismatch")
    return values[0]


def _source_system_id(spec):
    actual = _read_source_system_id(spec)
    if actual != spec["system_id"]:
        fail("source_database_identity_mismatch")
    return actual


def _source_status_stopped(spec):
    try:
        result = subprocess.run(
            [_source_binary(spec, "pg_ctl"), "-D", spec["pgdata"], "status"],
            env=clean_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
            check=False,
        )
    except Exception:
        fail("source_postgres_stop_unverified")
    # pg_ctl status uses 3 for a cleanly stopped cluster, 0 for running.
    if result.returncode != 3:
        fail("source_postgres_stop_unverified")


_MIGRATION_CONNECT_OPTIONS = (
    "-c search_path=pg_catalog -c timezone=UTC -c datestyle=ISO,YMD "
    "-c intervalstyle=postgres -c row_security=off -c bytea_output=hex "
    "-c extra_float_digits=3 -c quote_all_identifiers=off -c lc_monetary=C "
    "-c standard_conforming_strings=on -c client_encoding=UTF8 "
    "-c statement_timeout=300000 -c lock_timeout=3000"
)


def _source_connect(spec, *, migration_snapshot=False):
    conninfo = make_conninfo(
        host=spec["socket_dir"],
        port=spec.get("runtime_port", 5432),
        user="vka_local",
        dbname="postgres",
        connect_timeout=3,
        passfile="/dev/null",
        options=(
            _MIGRATION_CONNECT_OPTIONS
            if migration_snapshot
            else "-c timezone=UTC -c statement_timeout=300000 -c lock_timeout=3000"
        ),
    )
    return psycopg.connect(conninfo)


def _migration_child_wait_scope(function):
    """Keep SIGCHLD waitable through command-level post-cleanup checks."""

    @functools.wraps(function)
    def wrapped(*args, **kwargs):
        from vka_core.local_postgres_process import OwnedPostgres

        OwnedPostgres.retain_child_wait_semantics()
        try:
            return function(*args, **kwargs)
        finally:
            OwnedPostgres.release_child_wait_semantics()

    return wrapped


def migration_connect(root, *, port=5432):
    """Connect to one owned PG root with the canonical read-only snapshot GUCs."""
    conninfo = make_conninfo(
        host=str(Path(root) / "socket"),
        port=port,
        user="vka_local",
        dbname="postgres",
        connect_timeout=3,
        passfile="/dev/null",
        options=_MIGRATION_CONNECT_OPTIONS,
    )
    return psycopg.connect(conninfo)


def _source_socket_clean(spec):
    socket_dir = Path(spec["socket_dir"])
    if any(socket_dir.iterdir()):
        fail("source_postgres_socket_not_clean")


def _source_validate_postgres(spec, pg_config):
    root, pgdata = Path(spec["root"]), Path(spec["pgdata"])
    private(root, directory=True)
    private(pgdata, directory=True)
    private(Path(spec["socket_dir"]), directory=True)
    private(root / "redis", directory=True)
    private(root / "local.json")
    private(root / "postgres.log")
    if (pgdata / "postmaster.pid").exists():
        fail("source_postgres_already_running_or_unclean")
    if (pgdata / "standby.signal").exists() or (pgdata / "recovery.signal").exists():
        fail("source_physical_recovery_not_supported")
    _source_socket_clean(spec)
    if (root / "redis/cache.sock").exists() or (root / "redis/cache.sock").is_symlink():
        fail("source_runtime_not_stopped")
    if pg_configuration(root) != pg_config:
        fail("source_postgres_config_changed")

    binaries = ("postgres", "pg_ctl", "pg_controldata")
    for name in binaries:
        output = run_command([_source_binary(spec, name), "--version"], timeout=10)
        if b" 17." not in output:
            fail("postgres_17_required")
    expected_settings = {
        name: (
            str(Path(spec["socket_dir"]))
            if name == "unix_socket_directories"
            else str(pgdata)
            if name == "data_directory"
            else str(pgdata / "postgresql.conf")
            if name == "config_file"
            else str(pgdata / "pg_hba.conf")
            if name == "hba_file"
            else str(pgdata / "pg_ident.conf")
            if name == "ident_file"
            else expected
        )
        for name, expected in _SOURCE_PG_SETTINGS.items()
    }
    for name, expected in expected_settings.items():
        actual = (
            run_command(
                [_source_binary(spec, "postgres"), "-D", str(pgdata), "-C", name], timeout=10
            )
            .decode()
            .strip()
        )
        if actual != expected:
            fail("source_postgres_endpoint_configuration_changed")
    _source_system_id(spec)


@contextmanager
def source_database(
    spec, pg_config, *, migration_snapshot=False, stop_while_locked=False, migration_owner=None
):
    """Start only profile-validated PostgreSQL through the PG-only handoff."""
    root = Path(spec["root"])
    _source_validate_postgres(spec, pg_config)
    attempted = started = stopped_while_locked = False
    owned_entry = None
    try:
        attempted = True
        with defer_signals():
            if migration_owner is not None:
                owned_entry = _prepare_migration_postgres(migration_owner, spec)
                _launch_migration_postgres(owned_entry)
                conn = _wait_migration_postgres(
                    owned_entry,
                    lambda: _source_connect(
                        {**spec, "runtime_port": owned_entry["runtime_port"]},
                        migration_snapshot=migration_snapshot,
                    ),
                )
            else:
                _source_command(spec, "-l", str(root / "postgres.log"), "-w", "start")
            started = True
        if migration_owner is None:
            conn = _source_connect(spec, migration_snapshot=migration_snapshot)
        try:
            yield conn
            if stop_while_locked:
                # Stop PostgreSQL while the caller's table locks are still held.
                # Fast shutdown terminates any writer that connected after the
                # final client check but is waiting behind those locks.
                with defer_signals():
                    if owned_entry is not None:
                        _cleanup_migration_postgres_interrupt_safe([owned_entry])
                    else:
                        _source_command(spec, "-m", "fast", "-w", "stop", timeout=90)
                stopped_while_locked = True
        finally:
            # Closing without commit rolls back the snapshot/lock transaction.
            # In stop_while_locked mode the backend was terminated first.
            conn.close()
    finally:
        if migration_owner is not None:
            if owned_entry is not None:
                _cleanup_migration_postgres_interrupt_safe([owned_entry])
        elif started or (attempted and (Path(spec["pgdata"]) / "postmaster.pid").exists()):
            if not stopped_while_locked:
                with defer_signals():
                    _source_command(spec, "-m", "fast", "-w", "stop", timeout=90)
            _source_status_stopped(spec)
            if (Path(spec["pgdata"]) / "postmaster.pid").exists():
                fail("source_postgres_stop_unverified")
            _source_socket_clean(spec)
            _source_system_id(spec)


def assert_source_runtime_stopped(spec, api_port, redis_bin=None, *, allow_postgres=False):
    """Check the old API endpoint and Redis socket before briefly opening PG."""
    try:
        _bind_local_tcp_port(("127.0.0.1", api_port))
    except OSError:
        fail("source_runtime_not_stopped")
    if not allow_postgres:
        _source_socket_clean(spec)
    redis_socket = Path(spec["root"]) / "redis/cache.sock"
    if redis_socket.exists() or redis_socket.is_symlink():
        fail("source_runtime_not_stopped")
    try:
        processes = subprocess.run(
            ["ps", "-axo", "uid=,command="],
            env=clean_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
            check=False,
        )
    except Exception:
        fail("source_runtime_state_unverified")
    if processes.returncode:
        fail("source_runtime_state_unverified")
    redis_binary = str(redis_bin or "redis-server")
    redis_prefixes = tuple(
        prefix + separator
        for prefix in (redis_binary, '"' + redis_binary + '"', "'" + redis_binary + "'")
        for separator in (" ", "\t")
    )
    for line in processes.stdout.decode(errors="replace").splitlines():
        fields = line.strip().split(None, 1)
        if len(fields) != 2 or fields[0] != str(os.getuid()):
            continue
        command = fields[1]
        raw_command = command.lstrip()
        redis_candidate = raw_command.startswith(redis_prefixes)
        try:
            argv = shlex.split(command)
        except ValueError:
            # An unreadable command line cannot prove that an owned runtime is
            # absent. Refuse the source handoff instead of treating it as idle.
            if redis_candidate or _source_service_command_prefix(command):
                fail("source_runtime_state_unverified")
            continue
        service_module = _source_service_argv(argv)
        redis_argv0 = bool(argv) and Path(argv[0]).name == "redis-server"
        redis_raw_argv0 = raw_command.startswith(redis_prefixes)
        owned_redis = (redis_argv0 or redis_raw_argv0) and spec["root"] in command
        if service_module or owned_redis:
            fail("source_runtime_not_stopped")


def _source_preflight_snapshot(
    conn,
    expected_system_id,
    *,
    read_only=True,
    allowed_client_pids=(),
):
    from vka_core.embedding_eval import PROFILE
    from vka_core.recovery_audit import _ledger_checks, capture
    from vka_core.schema_upgrade import verify_source_database

    access = "READ ONLY" if read_only else "READ WRITE"
    conn.execute(f"SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, {access}")
    actual_system_id = str(
        conn.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0]
    )
    if actual_system_id != expected_system_id:
        fail("source_database_identity_mismatch")
    if _source_database_client_count(conn, allowed_client_pids):
        fail("source_database_clients_present")
    profile = verify_source_database(conn)
    removals = conn.execute(
        "WITH bounded_removals AS ("
        " SELECT * FROM vka_queue.source_removals WHERE owner_id=%s"
        " ORDER BY owner_id,scope_id,source_id,version_sha256 LIMIT 10001"
        "), evaluated AS ("
        " SELECT r.*,t.id AS found_task_id,t.kind AS task_kind,t.state AS task_state,"
        " s.deleted AS source_deleted,v.version_sha256 AS current_version_sha256,"
        " sc.active_generation_id,sc.data_revision AS scope_data_revision,"
        " sc.index_revision AS scope_index_revision,"
        " (SELECT count(*) FROM vka_vector.sources live WHERE live.owner_id=r.owner_id"
        "  AND live.scope_id=r.scope_id AND NOT live.deleted"
        "  AND live.current_version_id IS NOT NULL) AS live_source_count,"
        " g.state AS active_generation_state,g.profile_id AS active_generation_profile_id,"
        " g.built_data_revision,"
        " EXISTS (SELECT 1 FROM vka_queue.import_jobs ij WHERE ij.task_id=r.task_id"
        "  AND ij.owner_id=r.owner_id AND ij.scope_id=r.scope_id) AS matching_import_job"
        " FROM bounded_removals r"
        " LEFT JOIN vka_queue.tasks t ON t.id=r.task_id"
        " LEFT JOIN vka_vector.sources s ON s.owner_id=r.owner_id"
        "  AND s.scope_id=r.scope_id AND s.source_id=r.source_id"
        " LEFT JOIN vka_vector.versions v ON v.version_id=s.current_version_id"
        " LEFT JOIN vka_vector.scopes sc ON sc.owner_id=r.owner_id AND sc.scope_id=r.scope_id"
        " LEFT JOIN vka_vector.generations g ON g.generation_id=sc.active_generation_id"
        "  AND g.owner_id=sc.owner_id AND g.scope_id=sc.scope_id"
        ") SELECT count(*),"
        " count(*) FILTER (WHERE task_state IN ('queued','running')) AS pending_tasks,"
        " count(*) FILTER (WHERE source_deleted IS DISTINCT FROM true"
        "  OR current_version_sha256 IS DISTINCT FROM version_sha256) AS stale_rows,"
        " count(*) FILTER (WHERE task_id IS NOT NULL AND (found_task_id IS NULL"
        "  OR task_kind IS DISTINCT FROM 'txt_import' OR NOT matching_import_job)) AS bad_tasks,"
        " count(*) FILTER (WHERE live_source_count>0 AND ("
        "  active_generation_id IS NOT NULL AND active_generation_state='active'"
        "  AND active_generation_profile_id=%s"
        "  AND built_data_revision=scope_data_revision AND scope_index_revision>=1"
        " ) IS NOT TRUE) AS incomplete_indexes FROM evaluated",
        ("local", PROFILE),
    ).fetchone()
    if len(removals) != 5:
        fail("source_removal_preflight_invalid")
    total_removals, pending_removals, stale_removals, invalid_tasks, incomplete_indexes = removals
    if total_removals > 10_000:
        fail("source_removal_preflight_limit")
    if pending_removals:
        fail("source_removal_task_pending")
    if stale_removals:
        fail("source_removal_stale_version")
    if invalid_tasks:
        fail("source_removal_binding_mismatch")
    if incomplete_indexes:
        fail("source_removal_rebuild_incomplete")
    try:
        projection = capture(conn, owner_id="local")
        ledger_issues = _ledger_checks(projection["tables"])
    except Exception:
        fail("source_recovery_projection_invalid")
    if ledger_issues:
        fail("source_billing_or_privacy_ledger_invalid")
    if any(
        row["state"] in ("unknown", "dispatching") for row in projection["tables"]["operations"]
    ):
        fail("source_billing_operation_unresolved")
    if _source_database_client_count(conn, allowed_client_pids):
        fail("source_database_clients_present")
    return profile, projection


def _source_database_client_count(conn, allowed_client_pids=()):
    allowed = tuple(sorted(set(allowed_client_pids)))
    if any(type(pid) is not int or pid <= 0 for pid in allowed):
        fail("source_database_clients_present")
    return conn.execute(
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE pid<>pg_backend_pid() AND backend_type='client backend' "
        "AND NOT (pid=ANY(%s::integer[]))",
        (list(allowed),),
    ).fetchone()[0]


_SOURCE_REMOVAL_COLUMNS = (
    "owner_id",
    "scope_id",
    "source_id",
    "version_sha256",
    "task_id",
    "created_at",
    "source_deleted",
    "current_version_sha256",
    "task_kind",
    "task_state",
    "task_attempts",
    "task_deadline_at",
    "import_job_exists",
    "import_job_owner_id",
    "import_job_scope_id",
    "import_job_error_code",
    "result_generation_id",
    "result_index_revision",
    "result_generation_owner_id",
    "result_generation_scope_id",
    "result_generation_profile_id",
    "result_generation_state",
    "result_generation_idempotency_key",
    "scope_live_source_count",
    "scope_active_generation_id",
    "scope_active_generation_state",
    "scope_active_generation_built_data_revision",
    "scope_active_generation_profile_id",
    "scope_index_revision",
    "scope_data_revision",
)


def _rfc3339_utc(value):
    if not isinstance(value, datetime) or value.tzinfo is None:
        fail("source_removals_format")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _source_removal_rows(conn):
    """Read a bounded, content-free source-removals projection."""
    query = """
        SELECT
            r.owner_id,r.scope_id,r.source_id,r.version_sha256,r.task_id,r.created_at,
            s.deleted,v.version_sha256,
            t.kind,t.state,t.attempts,t.deadline_at,
            (j.task_id IS NOT NULL),j.owner_id,j.scope_id,j.error_code,
            j.result_generation_id,j.result_index_revision,
            result_g.owner_id,result_g.scope_id,result_g.profile_id,result_g.state,
            result_g.idempotency_key,
            (SELECT count(*) FROM vka_vector.sources live
             WHERE live.owner_id=r.owner_id AND live.scope_id=r.scope_id
               AND NOT live.deleted AND live.current_version_id IS NOT NULL),
            s_scope.active_generation_id,active_g.state,active_g.built_data_revision,
            active_g.profile_id,s_scope.index_revision,s_scope.data_revision
        FROM vka_queue.source_removals r
        LEFT JOIN vka_vector.sources s
          ON s.owner_id=r.owner_id AND s.scope_id=r.scope_id AND s.source_id=r.source_id
        LEFT JOIN vka_vector.versions v ON v.version_id=s.current_version_id
        LEFT JOIN vka_queue.tasks t ON t.id=r.task_id
        LEFT JOIN vka_queue.import_jobs j ON j.task_id=r.task_id
        LEFT JOIN vka_vector.generations result_g
          ON result_g.generation_id=j.result_generation_id
         AND result_g.owner_id=j.owner_id AND result_g.scope_id=j.scope_id
        LEFT JOIN vka_vector.scopes s_scope
          ON s_scope.owner_id=r.owner_id AND s_scope.scope_id=r.scope_id
        LEFT JOIN vka_vector.generations active_g
          ON active_g.generation_id=s_scope.active_generation_id
         AND active_g.owner_id=s_scope.owner_id AND active_g.scope_id=s_scope.scope_id
        WHERE r.owner_id='local'
        ORDER BY r.owner_id,r.scope_id,r.source_id,r.version_sha256
        LIMIT 10001
    """
    rows = []
    with conn.cursor(name="source_removals_" + uuid4().hex) as cursor:
        cursor.itersize = 500
        cursor.execute(query)
        for values in cursor:
            if len(rows) == 10_000:
                fail("source_removals_limit")
            if len(values) != len(_SOURCE_REMOVAL_COLUMNS):
                fail("source_removals_format")
            row = dict(zip(_SOURCE_REMOVAL_COLUMNS, values, strict=True))
            row["task_id"] = str(row["task_id"]) if row["task_id"] is not None else None
            row["created_at_utc"] = _rfc3339_utc(row.pop("created_at"))
            deadline = row.pop("task_deadline_at")
            row["task_deadline_at_utc"] = _rfc3339_utc(deadline) if deadline is not None else None
            for key in ("result_generation_id", "scope_active_generation_id"):
                if row[key] is not None:
                    row[key] = str(row[key])
            rows.append(row)
    return rows


def _source_privacy_records(conn):
    """Read the single privacy instance and bounded purge tombstones."""
    instances = conn.execute(
        "SELECT instance_id FROM vka_privacy.instance WHERE singleton IS TRUE LIMIT 2"
    ).fetchall()
    if len(instances) != 1:
        fail("privacy_cleanup_binding_mismatch")
    instance_id = str(instances[0][0])
    purges = []
    with conn.cursor(name="privacy_purges_" + uuid4().hex) as cursor:
        cursor.itersize = 500
        cursor.execute(
            "SELECT owner_id,topic_id,request_key,purged_at FROM vka_privacy.topic_purges "
            "ORDER BY owner_id,topic_id LIMIT 10001"
        )
        for owner_id, topic_id, request_key, purged_at in cursor:
            if len(purges) == 10_000:
                fail("privacy_cleanup_limit")
            if not isinstance(purged_at, datetime) or purged_at.tzinfo is None:
                fail("privacy_cleanup_format")
            purges.append(
                {
                    "owner_id": owner_id,
                    "topic_id": topic_id,
                    "request_key": str(request_key),
                    "purged_at": purged_at.astimezone(timezone.utc).isoformat(),
                }
            )
    return instance_id, purges


def _write_private_report(path, value, *, limit=2 * 1024**2):
    parent = path.parent
    if not parent.is_dir() or parent.is_symlink():
        fail("preflight_output_parent_invalid")
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode() + b"\n"
    if len(encoded) > limit:
        fail("private_file_limit")
    temporary = parent / (".preflight-" + uuid4().hex)
    published_identity = None
    temp_info = None
    try:
        write_new(temporary, value, limit=limit)
        temp_info = temporary.stat(follow_symlinks=False)
        os.link(temporary, path, follow_symlinks=False)
        published_identity = (temp_info.st_dev, temp_info.st_ino)
        fd = os.open(parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except FileExistsError:
        fail("preflight_output_exists")
    except BaseException:
        rollback_identity = published_identity
        if rollback_identity is None and temp_info is not None:
            rollback_identity = (temp_info.st_dev, temp_info.st_ino)
        if rollback_identity is not None:
            try:
                current = path.lstat()
                if (current.st_dev, current.st_ino) == rollback_identity:
                    path.unlink()
                fd = os.open(parent, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except FileNotFoundError:
                pass
            except Exception:
                fail("preflight_output_rollback_failed")
        raise
    finally:
        try:
            temporary.unlink()
        except OSError:
            pass


def inspect_source(args):
    if getattr(args, "prepare_cleanup", False):
        if args.cleanup_file is not None or args.privacy_projection is not None:
            fail("source_binding_mode_inputs_invalid")
        return prepare_source_cleanup(args)
    if getattr(args, "bind_backup", False):
        return inspect_source_bind_backup(args)
    if hasattr(args, "preflight") and not args.preflight:
        fail("source_inspection_mode_required")
    if hasattr(args, "preflight") and any(
        getattr(args, name, None) is not None
        for name in ("preflight_report", "manifest", "dump", "privacy_projection", "cleanup_file")
    ):
        fail("source_preflight_mode_inputs_invalid")
    from vka_core.schema_upgrade import source_postgres_spec, source_profile_sha256

    root, output = absolute(args.source_root), absolute(args.output)
    if root == output or root in output.parents:
        fail("preflight_output_must_be_outside_source")
    if not output.parent.is_dir():
        fail("preflight_output_parent_missing")
    if output.parent.is_symlink():
        fail("preflight_output_parent_invalid")
    if output.exists():
        fail("preflight_output_exists")
    with locked(root):
        root_identity = root.stat()
        config_bytes = read_private(root / "local.json")
        config_digest = hashlib.sha256(config_bytes).hexdigest()
        old_config = parse_json(config_bytes)
        try:
            spec = source_postgres_spec(old_config, str(root), os.getuid())
            profile_sha256 = source_profile_sha256()
        except ValueError as exc:
            fail(str(exc))
        pg_config = old_config["pg_config"]
        assert_source_runtime_stopped(spec, old_config["api_port"], old_config["redis_bin"])
        with source_database(spec, pg_config) as conn:
            profile_result, projection = _source_preflight_snapshot(conn, spec["system_id"])
        current_root = root.stat()
        current_config = read_private(root / "local.json")
        if (
            (root_identity.st_dev, root_identity.st_ino)
            != (current_root.st_dev, current_root.st_ino)
            or hashlib.sha256(current_config).hexdigest() != config_digest
            or pg_configuration(root) != pg_config
        ):
            fail("source_identity_changed_during_preflight")
        _source_status_stopped(spec)
        _source_socket_clean(spec)
        report = {
            "format": "vka-source-preflight-v1",
            "status": "source_preflight_passed",
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "source": {
                "root": str(root),
                "device": root_identity.st_dev,
                "inode": root_identity.st_ino,
                "system_id": spec["system_id"],
                "local_config_sha256": config_digest,
            },
            "profile_sha256": profile_sha256,
            "postgres_major": profile_result["postgres_major"],
            "vector_extension": profile_result["vector_version"],
            "migration_schemas": sorted(profile_result["migrations"]),
            "other_clients": 0,
            "pending_source_removal_tasks": 0,
            "unresolved_billing_operations": 0,
            "ledger_issues": 0,
            "recovery_projection_sha256": projection["sha256"],
            "backup_bound": False,
        }
        _write_private_report(output, report)
    return {"status": report["status"], "report": str(output)}


def _parse_aware_timestamp(value, code):
    if type(value) is not str:
        fail(code)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, OverflowError):
        fail(code)
    if parsed.tzinfo is None:
        fail(code)
    return parsed.astimezone(timezone.utc)


def _require_timestamp_after(value, lower_bound, code):
    timestamp = _parse_aware_timestamp(value, code)
    if timestamp <= lower_bound.astimezone(timezone.utc):
        fail(code)
    return timestamp


def _validate_preflight_binding(report, source, profile_sha256):
    expected = {
        "format",
        "status",
        "checked_at",
        "source",
        "profile_sha256",
        "postgres_major",
        "vector_extension",
        "migration_schemas",
        "other_clients",
        "pending_source_removal_tasks",
        "unresolved_billing_operations",
        "ledger_issues",
        "recovery_projection_sha256",
        "backup_bound",
    }
    if (
        type(report) is not dict
        or set(report) != expected
        or report["format"] != "vka-source-preflight-v1"
        or report["status"] != "source_preflight_passed"
        or report["backup_bound"] is not False
        or report["profile_sha256"] != profile_sha256
        or report["postgres_major"] != 17
        or report["vector_extension"] != "0.8.6"
        or type(report["migration_schemas"]) is not list
        or report["other_clients"] != 0
        or report["pending_source_removal_tasks"] != 0
        or report["unresolved_billing_operations"] != 0
        or report["ledger_issues"] != 0
        or not isinstance(report["recovery_projection_sha256"], str)
        or len(report["recovery_projection_sha256"]) != 64
    ):
        fail("source_preflight_report_invalid")
    source_keys = {"root", "device", "inode", "system_id", "local_config_sha256"}
    if type(report["source"]) is not dict or set(report["source"]) != source_keys:
        fail("source_preflight_report_invalid")
    expected_schemas = sorted(source["migrations"])
    if report["migration_schemas"] != expected_schemas:
        fail("source_preflight_report_invalid")
    checked_at = _parse_aware_timestamp(report["checked_at"], "source_preflight_report_invalid")
    actual_source = report["source"]
    if (
        actual_source["root"] != source["root"]
        or type(actual_source["device"]) is not int
        or type(actual_source["inode"]) is not int
        or actual_source["device"] != source["device"]
        or actual_source["inode"] != source["inode"]
        or actual_source["system_id"] != source["system_id"]
        or actual_source["local_config_sha256"] != source["local_config_sha256"]
    ):
        fail("source_preflight_report_binding_mismatch")
    return checked_at


def _inventory_sha256(value):
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _source_backup_paths(args):
    if any(getattr(args, name, None) is None for name in ("preflight_report", "manifest", "dump")):
        fail("source_binding_inputs_required")
    return [absolute(args.preflight_report), absolute(args.manifest), absolute(args.dump)]


def _source_backup_inputs(args):
    from vka_core.schema_upgrade import source_profile_sha256, verify_source_manifest

    preflight_path, manifest_path, dump_path = _source_backup_paths(args)
    preflight_bytes = read_private(preflight_path)
    manifest_bytes = read_private(manifest_path, limit=16 * 1024**2)
    dump_digest = sha_file(dump_path, limit=DUMP_LIMIT)
    try:
        preflight = parse_json(preflight_bytes)
        manifest = parse_json(manifest_bytes)
        validated_manifest = verify_source_manifest(manifest, dump_digest["sha256"])
        profile_sha256 = source_profile_sha256()
    except (KeyError, TypeError, ValueError):
        fail("source_backup_manifest_rejected")
    if len(manifest_bytes) > 16 * 1024**2:
        fail("source_backup_manifest_limit")
    return {
        "paths": [preflight_path, manifest_path, dump_path],
        "preflight_bytes": preflight_bytes,
        "manifest_bytes": manifest_bytes,
        "dump_digest": dump_digest,
        "preflight": preflight,
        "manifest": manifest,
        "validated_manifest": validated_manifest,
        "profile_sha256": profile_sha256,
        "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
    }


def _source_binding_identity(root):
    from vka_core.schema_upgrade import source_postgres_spec

    root_identity = root.stat()
    config_bytes = read_private(root / "local.json")
    config_digest = hashlib.sha256(config_bytes).hexdigest()
    old_config = parse_json(config_bytes)
    try:
        spec = source_postgres_spec(old_config, str(root), os.getuid())
        if spec["system_id"] != old_config["system_id"]:
            fail("source_root_config_rejected")
    except (KeyError, TypeError, ValueError) as exc:
        fail(str(exc) if isinstance(exc, ValueError) else "source_root_config_rejected")
    source_identity = {
        "root": str(root),
        "device": root_identity.st_dev,
        "inode": root_identity.st_ino,
        "system_id": spec["system_id"],
        "local_config_sha256": config_digest,
    }
    return root_identity, config_digest, old_config, spec, source_identity


def _validate_source_backup_inputs(inputs, source_identity):
    manifest = inputs["manifest"]
    preflight_checked_at = _validate_preflight_binding(
        inputs["preflight"],
        {"migrations": manifest["migrations"], **source_identity},
        inputs["profile_sha256"],
    )
    manifest_snapshot_at = _parse_aware_timestamp(
        manifest["snapshot_at"], "source_backup_manifest_rejected"
    )
    manifest_created_at = _parse_aware_timestamp(
        manifest["created_at"], "source_backup_manifest_rejected"
    )
    if manifest_snapshot_at < preflight_checked_at or manifest_created_at < manifest_snapshot_at:
        fail("source_backup_preflight_order_mismatch")
    return manifest_created_at


def _validate_source_unchanged(root, root_identity, config_digest, spec, pg_config):
    current_root = root.stat()
    current_config = read_private(root / "local.json")
    if (
        (root_identity.st_dev, root_identity.st_ino) != (current_root.st_dev, current_root.st_ino)
        or hashlib.sha256(current_config).hexdigest() != config_digest
        or pg_configuration(root) != pg_config
    ):
        fail("source_identity_changed_during_preflight")
    _source_status_stopped(spec)
    _source_socket_clean(spec)


def prepare_source_cleanup(args):
    """Create a privacy-manifest report so an operator can prepare cleanup input."""
    from vka_core.migration_binding import build_privacy_manifests

    root, output = absolute(args.source_root), absolute(args.output)
    paths = _source_backup_paths(args)
    if len(set(paths)) != len(paths) or output in paths:
        fail("source_binding_path_conflict")
    if any(path == root or root in path.parents for path in (*paths, output)):
        fail("source_binding_files_must_be_outside_source")
    if output.exists():
        fail("preflight_output_exists")
    if not output.parent.is_dir() or output.parent.is_symlink():
        fail("preflight_output_parent_invalid")
    inputs = _source_backup_inputs(args)

    with locked(root):
        root_identity, config_digest, old_config, spec, source_identity = _source_binding_identity(
            root
        )
        manifest_created_at = _validate_source_backup_inputs(inputs, source_identity)
        assert_source_runtime_stopped(spec, old_config["api_port"], old_config["redis_bin"])
        with source_database(spec, old_config["pg_config"]) as conn:
            _source_preflight_snapshot(conn, spec["system_id"], read_only=True)
            instance_id, purge_records = _source_privacy_records(conn)
            other_clients = conn.execute(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE pid<>pg_backend_pid() AND backend_type='client backend'"
            ).fetchone()[0]
            if other_clients:
                fail("source_database_clients_present")
            try:
                privacy_manifests = build_privacy_manifests(instance_id, purge_records)
            except ValueError as exc:
                fail(str(exc))
        _validate_source_unchanged(
            root, root_identity, config_digest, spec, old_config["pg_config"]
        )
        checked_at = datetime.now(timezone.utc).isoformat()
        _require_timestamp_after(
            checked_at, manifest_created_at, "source_backup_preflight_order_mismatch"
        )
        canonical = json.dumps(
            privacy_manifests,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        report = {
            "format": "vka-privacy-cleanup-prep-v1",
            "status": "privacy_cleanup_prepared",
            "checked_at": checked_at,
            "source": source_identity,
            "profile_sha256": inputs["profile_sha256"],
            "preflight_report_sha256": hashlib.sha256(inputs["preflight_bytes"]).hexdigest(),
            "backup_manifest_sha256": inputs["manifest_sha256"],
            "backup_dump_sha256": inputs["dump_digest"]["sha256"],
            "privacy_manifests": privacy_manifests,
            "privacy_projection_sha256": hashlib.sha256(canonical).hexdigest(),
        }
        _write_private_report(output, report, limit=2 * 1024**2)
    return {"status": report["status"], "report": str(output)}


def inspect_source_bind_backup(args):
    from vka_core.migration_binding import (
        build_privacy_manifests,
        build_source_removals,
        validate_backup_cleanup,
        validate_privacy_projection,
    )

    root = absolute(args.source_root)
    output = absolute(args.output)
    base_paths = _source_backup_paths(args)
    if getattr(args, "privacy_projection", None) is None:
        fail("privacy_cleanup_missing")
    privacy_path = absolute(args.privacy_projection)
    cleanup_path = absolute(args.cleanup_file) if args.cleanup_file is not None else None
    paths = [*base_paths, privacy_path]
    if cleanup_path is not None:
        paths.append(cleanup_path)
    if len(set(paths)) != len(paths) or output in paths:
        fail("source_binding_path_conflict")
    if any(path == root or root in path.parents for path in (*paths, output)):
        fail("source_binding_files_must_be_outside_source")
    if output.exists():
        fail("preflight_output_exists")
    if not output.parent.is_dir() or output.parent.is_symlink():
        fail("preflight_output_parent_invalid")
    inputs = _source_backup_inputs(args)

    privacy_bytes = read_private(privacy_path)
    cleanup_bytes = (
        read_private(cleanup_path, limit=16 * 1024**2) if cleanup_path is not None else None
    )
    cleanup_file_sha256 = (
        hashlib.sha256(cleanup_bytes).hexdigest() if cleanup_bytes is not None else None
    )

    with locked(root):
        root_identity, config_digest, old_config, spec, source_identity = _source_binding_identity(
            root
        )
        manifest_created_at = _validate_source_backup_inputs(inputs, source_identity)

        assert_source_runtime_stopped(spec, old_config["api_port"], old_config["redis_bin"])
        with source_database(
            spec, old_config["pg_config"], stop_while_locked=True
        ) as lock_conn:
            # The guard transaction stays READ COMMITTED while it resolves and
            # acquires all locks. Later statements on this same connection see
            # commits that completed while lock acquisition waited. Once the
            # locks are held, table, sequence, and catalog state cannot drift.
            lock_conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED, READ WRITE")
            _lock_source_backup_tables(lock_conn, inputs["manifest"]["inventory"])
            lock_backend_pid = lock_conn.execute("SELECT pg_backend_pid()").fetchone()[0]
            with psycopg.connect(
                make_conninfo(lock_conn.info.dsn, options=_MIGRATION_CONNECT_OPTIONS)
            ) as recovery_conn:
                _, recovery_projection = _source_preflight_snapshot(
                    recovery_conn,
                    spec["system_id"],
                    allowed_client_pids=(lock_backend_pid,),
                )
            current_inventory = inventory(
                lock_conn, lock=False, catalog_state_locked=True
            )
            if current_inventory != inputs["manifest"]["inventory"]:
                fail("source_removals_projection_mismatch")
            source_removal_rows = _source_removal_rows(lock_conn)
            instance_id, purge_records = _source_privacy_records(lock_conn)
            bindings = {
                "instance_id": instance_id,
                "source_system_id": spec["system_id"],
                "backup_manifest_sha256": inputs["manifest_sha256"],
                "backup_dump_sha256": inputs["dump_digest"]["sha256"],
            }
            try:
                source_removals = build_source_removals(source_removal_rows, bindings)
                privacy_manifests = build_privacy_manifests(instance_id, purge_records)
            except ValueError as exc:
                fail(str(exc))
            prep_bindings = {
                "source": source_identity,
                "profile_sha256": inputs["profile_sha256"],
                "preflight_report_sha256": hashlib.sha256(
                    inputs["preflight_bytes"]
                ).hexdigest(),
                "backup_manifest_sha256": inputs["manifest_sha256"],
                "backup_dump_sha256": inputs["dump_digest"]["sha256"],
            }
            try:
                verified_privacy = validate_privacy_projection(
                    privacy_bytes, privacy_manifests, prep_bindings
                )
            except ValueError as exc:
                fail(str(exc))
            prep_report = verified_privacy["prep_report"]
            prep_checked_at = _require_timestamp_after(
                prep_report["checked_at"],
                manifest_created_at,
                "source_backup_preflight_order_mismatch",
            )
            if cleanup_bytes is None:
                if privacy_manifests:
                    fail("privacy_cleanup_missing")
                cleanup_result = {
                    "status": "not_required",
                    "raw_sha256": None,
                    "canonical_sha256": None,
                    "topic_count": 0,
                    "copy_count": 0,
                }
            else:
                try:
                    validated_cleanup = validate_backup_cleanup(
                        cleanup_bytes, privacy_manifests, bindings
                    )
                except ValueError as exc:
                    fail(str(exc))
                cleanup_result = {
                    "status": "validated",
                    "raw_sha256": validated_cleanup["cleanup_bytes_sha256"],
                    "canonical_sha256": validated_cleanup["cleanup_canonical_sha256"],
                    "topic_count": validated_cleanup["topic_count"],
                    "copy_count": validated_cleanup["copy_count"],
                }
            if _source_database_client_count(lock_conn):
                fail("source_database_clients_present")

        _validate_source_unchanged(
            root, root_identity, config_digest, spec, old_config["pg_config"]
        )
        bind_checked_at = datetime.now(timezone.utc).isoformat()
        _require_timestamp_after(
            bind_checked_at, prep_checked_at, "privacy_cleanup_binding_mismatch"
        )
        report = {
            "format": "vka-source-backup-binding-v1",
            "status": "source_backup_bound",
            "checked_at": bind_checked_at,
            "source": source_identity,
            "profile_sha256": inputs["profile_sha256"],
            "preflight_report_sha256": hashlib.sha256(inputs["preflight_bytes"]).hexdigest(),
            "backup": {
                "manifest_sha256": bindings["backup_manifest_sha256"],
                "dump_sha256": inputs["dump_digest"]["sha256"],
                "dump_bytes": inputs["dump_digest"]["bytes"],
                "package_version": inputs["validated_manifest"]["package_version"],
                "snapshot_at": inputs["manifest"]["snapshot_at"],
                "inventory_sha256": _inventory_sha256(current_inventory),
                "inventory_verified": True,
                "catalog": current_inventory["__catalog__"],
            },
            "privacy_projection": {
                "report_sha256": verified_privacy["prep_report_bytes_sha256"],
                "projection_sha256": verified_privacy["privacy_projection_sha256"],
                "topic_count": len(privacy_manifests),
            },
            "recovery_projection_sha256": recovery_projection["sha256"],
            "source_removals": source_removals,
            "privacy_manifests": privacy_manifests,
            "backup_cleanup": cleanup_result,
            "cleanup_file_sha256": cleanup_file_sha256,
        }
        _write_private_report(output, report, limit=40 * 1024**2)
    return {"status": report["status"], "report": str(output)}


def verify_migrations(conn, *, exclude_schemas=()):
    result = {}
    for schema, folder in MIGRATIONS.items():
        if schema in exclude_schemas:
            continue
        expected = {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in files("vka_core").joinpath(folder).iterdir()
            if p.name.endswith(".sql")
        }
        current = dict(
            conn.execute(
                sql.SQL("SELECT version,checksum FROM {}.migrations").format(sql.Identifier(schema))
            ).fetchall()
        )
        if current != expected:
            fail("migration_version_mismatch")
        result[schema] = current
    ext = conn.execute("SELECT extversion FROM pg_extension WHERE extname='vector'").fetchone()
    if ext != ("0.8.6",):
        fail("vector_extension_mismatch")
    return result


def schema_state(conn, *, catalog_state_locked=False):
    path = Path(__file__).with_name("pg_snapshot.py")
    spec = importlib.util.spec_from_file_location("vka_operator_snapshot", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.snapshot_catalog(conn, catalog_state_locked=catalog_state_locked)


def inventory(conn, *, lock=False, catalog_state_locked=False):
    present = conn.execute(
        "SELECT nspname FROM pg_namespace WHERE left(nspname,4)='vka_' ORDER BY nspname"
    ).fetchall()
    if tuple(row[0] for row in present) != SCHEMAS:
        fail("project_schema_mismatch")
    tables = conn.execute(
        "SELECT n.nspname,c.relname FROM pg_class c JOIN pg_namespace n "
        "ON n.oid=c.relnamespace WHERE n.nspname=ANY(%s) "
        "AND c.relkind IN ('r','p') ORDER BY 1,2",
        (list(SCHEMAS),),
    ).fetchall()
    if not tables:
        fail("project_tables_missing")
    if lock:
        conn.execute(
            sql.SQL("LOCK TABLE {} IN SHARE MODE").format(
                sql.SQL(",").join(sql.Identifier(schema, table) for schema, table in tables)
            )
        )
    result = {}
    for schema, table in tables:
        h, count = hashlib.sha256(), 0
        statement = sql.SQL(
            'SELECT to_jsonb(t)::text FROM {} t ORDER BY to_jsonb(t)::text COLLATE "C"'
        )
        with conn.cursor(name="inventory_" + uuid4().hex) as cursor:
            cursor.execute(statement.format(sql.Identifier(schema, table)))
            for (text,) in cursor:
                raw = text.encode("utf-8")
                h.update(len(raw).to_bytes(8, "big"))
                h.update(raw)
                count += 1
        result[schema + "." + table] = {"rows": count, "sha256": h.hexdigest()}
    sequences = conn.execute(
        "SELECT n.nspname,c.relname FROM pg_class c JOIN pg_namespace n "
        "ON n.oid=c.relnamespace WHERE n.nspname=ANY(%s) "
        "AND c.relkind='S' ORDER BY 1,2",
        (list(SCHEMAS),),
    ).fetchall()
    for schema, name in sequences:
        state = conn.execute(
            sql.SQL("SELECT last_value,is_called FROM {}").format(sql.Identifier(schema, name))
        ).fetchone()
        result[schema + "." + name] = {"sequence": list(state)}
    result["__catalog__"] = schema_state(conn, catalog_state_locked=catalog_state_locked)
    return result


def _lock_source_backup_tables(conn, manifest_inventory):
    """Freeze source rows, sequence values, and DDL before binding a backup."""
    if type(manifest_inventory) is not dict or len(manifest_inventory) > 10_000:
        fail("source_backup_manifest_rejected")
    tables = []
    sequences = []
    for identity, item in manifest_inventory.items():
        if identity == "__catalog__":
            continue
        if type(identity) is not str or type(item) is not dict:
            fail("source_backup_manifest_rejected")
        schema, separator, name = identity.partition(".")
        if (
            not separator
            or schema not in SCHEMAS
            or not name
            or "\x00" in name
            or _utf8_name_too_long(name)
        ):
            fail("source_backup_manifest_rejected")
        if set(item) == {"rows", "sha256"}:
            if type(item["rows"]) is not int or item["rows"] < 0 or not _valid_sha256(
                item["sha256"]
            ):
                fail("source_backup_manifest_rejected")
            tables.append((schema, name))
        elif set(item) == {"sequence"}:
            state = item["sequence"]
            if (
                type(state) is not list
                or len(state) != 2
                or type(state[0]) is not int
                or type(state[1]) is not bool
            ):
                fail("source_backup_manifest_rejected")
            sequences.append((schema, name))
        else:
            fail("source_backup_manifest_rejected")
    if not tables or len(tables) + len(sequences) > 10_000:
        fail("source_backup_manifest_rejected")

    # SHARE locks on every pg_catalog base table prevent objects from being
    # created or altered while the profile/catalog inventory is captured.
    # Lock project tables in the same statement before the catalogs, matching
    # normal DDL's object-then-catalog lock order.
    catalog_tables = _source_catalog_lock_relations(conn)
    if not catalog_tables:
        fail("source_backup_catalog_lock_failed")
    lockables = [
        sql.Identifier(schema, name) for schema, name in tables
    ] + [sql.Identifier("pg_catalog", row[0]) for row in catalog_tables]
    conn.execute(
        sql.SQL("LOCK TABLE {} IN SHARE MODE").format(sql.SQL(",").join(lockables))
    )

    # PostgreSQL does not support LOCK TABLE on sequences. Lock each sequence
    # through ALTER SEQUENCE with its unchanged cache setting. pg_sequence is
    # already SHARE-locked, so the setting cannot drift between reading it and
    # acquiring the sequence's AccessExclusive lock. source_database() always
    # rolls this transaction back by closing it without commit.
    for schema, name in sequences:
        cache_row = conn.execute(
            "SELECT seqcache FROM pg_catalog.pg_sequence WHERE seqrelid=to_regclass(%s)",
            (sql.Identifier(schema, name).as_string(conn),),
        ).fetchone()
        if cache_row is None or type(cache_row[0]) is not int or cache_row[0] < 1:
            fail("source_backup_sequence_lock_failed")
        conn.execute(
            sql.SQL("ALTER SEQUENCE {}.{} CACHE {}").format(
                sql.Identifier(schema), sql.Identifier(name), sql.Literal(cache_row[0])
            )
        )
    return len(tables) + len(sequences) + len(catalog_tables)


def _source_service_argv(argv):
    if not argv or re.fullmatch(r"python(?:\d+(?:\.\d+)*)?", Path(argv[0]).name) is None:
        return False
    index = 1
    while index < len(argv):
        value = argv[index]
        if value == "-m":
            return index + 1 < len(argv) and argv[index + 1] in {
                "vka_api.main",
                "vka_worker.main",
            }
        if value in {"-X", "-W"}:
            index += 2
            continue
        if value.startswith("-") and value != "-":
            index += 1
            continue
        # The first non-option is a script or stdin; later arguments are data.
        break
    return False


def _source_catalog_lock_relations(conn):
    return conn.execute(
        "SELECT c.relname FROM pg_catalog.pg_class c "
        "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
        "WHERE n.nspname='pg_catalog' AND c.relkind IN ('r','p') "
        "ORDER BY c.relname"
    ).fetchall()


def _source_service_command_prefix(command):
    return re.match(
        r"^(?:\S*/)?python(?:\d+(?:\.\d+)*)?(?:\s+(?:-I|-B|-u))*\s+-m\s+"
        r"vka_(?:api|worker)\.main(?:\s|$)",
        command,
    ) is not None


def _utf8_name_too_long(value):
    try:
        return len(value.encode("utf-8")) > 63
    except UnicodeEncodeError:
        return True


def validate_inputs(c, *, model=True):
    if b" 17." not in run_command([binary(c, "postgres"), "--version"]):
        fail("postgres_17_required")
    for name in ("initdb", "pg_ctl", "pg_dump", "pg_restore", "pg_controldata"):
        binary(c, name)
    redis = Path(c["redis_bin"])
    if not redis.is_file() or not os.access(redis, os.X_OK):
        fail("redis_binary_missing")
    if not (Path(c["web_dist"]) / "index.html").is_file():
        fail("web_build_missing")
    if model:
        from vka_core.model_assets import load_manifest, verify_assets

        verify_assets(Path(c["model_root"]), load_manifest(Path(c["assets"])))
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
        import tokenizers  # noqa: F401


def create_root(root, c, *, reserved=False, migration_state_sha256=None):
    # Resolve executable symlinks at the explicit init boundary; never adopt a data root alias.
    root = absolute(root)
    if not root.parent.is_dir() or len(os.fsencode(root / "socket/.s.PGSQL.5432")) > 100:
        fail("new_root_parent_or_socket_path_invalid")
    if reserved:
        private(root, directory=True)
        if {path.name for path in root.iterdir()} != {"lifecycle.lock", "migration-state.json"}:
            fail("migration_target_reservation_changed")
    else:
        root.mkdir(mode=0o700)
    for name in ("socket", "redis", "runs"):
        (root / name).mkdir(mode=0o700)
    c = dict(
        c,
        format=FORMAT,
        uid=os.getuid(),
        root=str(root),
        system_id="0",
        ready=False,
        pg_config={},
        prerequisites=artifact_state(c),
    )
    if migration_state_sha256 is not None:
        if not _valid_sha256(migration_state_sha256):
            fail("migration_receipt_invalid")
        c[MIGRATION_CONFIG_KEY] = migration_state_sha256
    with defer_signals():
        write_new(root / "local.json", c)
    write_new(root / "text-model.json", {"model_id": None, "api_key": None})
    token = secrets.token_urlsafe(32)
    fd = os.open(root / "api-token", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write(token + "\n")
    run_command(
        [
            binary(c, "initdb"),
            "-D",
            str(root / "pgdata"),
            "-U",
            "vka_local",
            "-A",
            "trust",
            "--no-locale",
            "-E",
            "UTF8",
        ],
        timeout=90,
    )
    with (root / "pgdata/postgresql.conf").open("a") as stream:
        stream.write(f"\nlisten_addresses=''\nunix_socket_directories='{root / 'socket'}'\n")
        stream.write("unix_socket_permissions=0700\nmax_connections=30\n")
    # pg_ctl creates no permissive log file from an ambient umask.
    fd = os.open(root / "postgres.log", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    c["pg_config"] = pg_configuration(root)
    update_config(root, c)
    return c


def initialize(args):
    c = {
        k: str(Path(getattr(args, k)).resolve(strict=True))
        for k in ("pg_bin", "redis_bin", "web_dist", "model_root", "assets")
    }
    c.update(api_port=args.api_port, restore_hold=False)
    validate_inputs(c)
    root = absolute(args.root)
    c = create_root(root, c)
    with locked(root), database(c, verify=False) as system_id:
        from vka_core.privacy import PrivacyRepository

        PrivacyRepository(dsn(root)).migrate()
        with connect(root) as conn:
            verify_migrations(conn)
        c.update(system_id=system_id, ready=True)
        update_config(root, c)
    return {
        "status": "initialized_stopped",
        "root": str(root),
        "token_file": str(root / "api-token"),
    }


def settings_env(root, c, review):
    token = read_private(root / "api-token", 256).decode().strip()
    text = read_json(root / "text-model.json")
    if not isinstance(text, dict) or set(text) != {"model_id", "api_key"}:
        fail("invalid_text_configuration")
    from vka_core.config import Settings

    cfg = Settings(
        _env_file=None,
        database_url=dsn(root),
        api_host="127.0.0.1",
        api_port=c["api_port"],
        api_imports_enabled=True,
        api_search_enabled=True,
        api_workspace_enabled=True,
        api_chat_enabled=True,
        api_sources_enabled=not review,
        api_token=token,
        api_owner_id="local",
        web_dist=c["web_dist"],
        search_model_root=c["model_root"],
        search_assets=c["assets"],
        search_cache_enabled=True,
        search_cache_socket=root / "redis/cache.sock",
        search_retrieval_mode="hybrid",
        text_model_id=text["model_id"],
        text_api_key=None if review else text["api_key"],
    )
    env = clean_env()
    for k, v in cfg.model_dump().items():
        if v is not None:
            if hasattr(v, "get_secret_value"):
                v = v.get_secret_value()
            env["VKA_" + k.upper()] = str(v).lower() if isinstance(v, bool) else str(v)
    return env, token


class _RunJournal:
    def __init__(self, root, run_id, digest):
        from vka_core import local_run_state

        self.local_run_state = local_run_state
        self.root = root
        self.run_id = run_id
        self.digest = digest
        self.refresh()

    def refresh(self):
        self.manifest, self.digest = self.local_run_state.read_run(self.root, self.run_id)
        self.state = self.manifest["state"]

    def update(self, state, *, role=None, identity=None, exit_code=None, evidence=None):
        self.digest = self.local_run_state.update_run(
            self.root,
            self.run_id,
            expected_sha256=self.digest,
            state=state,
            role=role,
            identity=identity,
            exit_code=exit_code,
            evidence=evidence,
        )
        self.refresh()
        return self.digest


def _postgres_stopped_evidence(root, c, identity=None):
    from vka_core import local_process_probe

    try:
        status = subprocess.run(
            [binary(c, "pg_ctl"), "-D", str(root / "pgdata"), "status"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=clean_env(),
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        fail("postgres_stop_probe_failed")
    if status.returncode != 3:
        fail("postgres_not_stopped")
    pg_pid = root / "pgdata/postmaster.pid"
    pg_socket = root / "socket/.s.PGSQL.5432"
    pg_lock = root / "socket/.s.PGSQL.5432.lock"
    for path, code in (
        (pg_pid, "postgres_pid_present_after_stop"),
        (pg_socket, "postgres_socket_present_after_stop"),
        (pg_lock, "postgres_socket_present_after_stop"),
    ):
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            fail("postgres_stop_probe_failed")
        fail(code)
    if identity is not None:
        try:
            process_status = local_process_probe.identity_status(identity)
        except local_process_probe.ProcessProbeError:
            fail("postgres_stop_probe_failed")
        if process_status != "absent":
            fail("postgres_process_present_after_stop")
    return {
        "pg_status_stopped": True,
        "postmaster_pid_absent": True,
        "pg_socket_absent": True,
        "pid_exited": True,
    }


def _service_run_exit_evidence(root, c, run_id, run_dir, journal, pg_identity=None):
    from vka_core import local_process_probe

    pg_proof = _postgres_stopped_evidence(root, c, pg_identity)
    journal.refresh()
    required = set(journal.local_run_state.ROLES)
    if journal.manifest["review_only"]:
        required -= {"imports", "sources"}
    seen_groups = set()
    for role in required:
        record = journal.manifest["processes"][role]
        if record["pid"] is None:
            if record["state"] != "prepared":
                fail("service_exit_identity_missing")
            continue
        try:
            status = local_process_probe.identity_status(record)
        except local_process_probe.ProcessProbeError:
            fail("service_exit_probe_failed")
        if status != "absent":
            fail("service_process_residue")
        pgid = record["pgid"]
        if pgid is None or pgid in seen_groups:
            continue
        seen_groups.add(pgid)
        try:
            members = local_process_probe.process_group_members(pgid)
            exists = local_process_probe.process_group_exists(pgid)
        except local_process_probe.ProcessProbeError:
            fail("service_exit_probe_failed")
        if members or exists:
            fail("service_process_group_residue")
    try:
        unregistered = local_process_probe.processes_for_run(run_dir, run_id)
    except local_process_probe.ProcessProbeError:
        fail("service_process_census_failed")
    if unregistered:
        fail("service_process_residue")
    try:
        _bind_local_tcp_port(("127.0.0.1", c["api_port"]))
    except OSError:
        fail("api_port_busy_after_stop")
    redis_socket = root / "redis/cache.sock"
    try:
        redis_socket.lstat()
    except FileNotFoundError:
        pass
    except OSError:
        fail("redis_socket_probe_failed")
    else:
        fail("redis_socket_present_after_stop")
    return {
        **pg_proof,
        "all_groups_gone": True,
        "all_pids_exited": True,
        "api_port_free": True,
        "redis_socket_absent": True,
    }


def _assert_prior_service_runs_clean(root, c):
    """Block a new run when any terminal run still owns processes or endpoints."""
    from vka_core import local_run_state

    runs_root = private(root / "runs", directory=True)
    try:
        run_dirs = sorted(runs_root.iterdir(), key=lambda path: path.name)
    except OSError:
        fail("run_manifest_unreadable")
    for run_dir in run_dirs:
        run_id = run_dir.name
        if run_id.startswith("."):
            continue
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", run_id):
            fail("run_manifest_unreadable")
        try:
            manifest, manifest_sha = local_run_state.read_run(root, run_id)
        except local_run_state.RunStateError:
            fail("run_manifest_unreadable")
        if manifest["state"] not in ("stopped", "failed", "reconciled_failed"):
            if manifest["state"] != "manual_recovery_required":
                if manifest.get("endpoint_context_sha256") is None:
                    fail("run_endpoint_context_unbound")
                # serve() holds the root lifecycle lock for its entire lifetime.
                # Reaching this preflight under that lock means a nonterminal
                # manifest was left by a process that exited without cleanup.
                try:
                    local_run_state.update_run(
                        root,
                        run_id,
                        expected_sha256=manifest_sha,
                        state="manual_recovery_required",
                    )
                except local_run_state.RunStateError:
                    fail("run_recovery_state_write_failed")
            fail("run_restart_blocked")
        run_dir = private(run_dir, directory=True)
        block_path = run_dir / "recovery-block.json"
        try:
            block_path.lstat()
        except FileNotFoundError:
            block = None
        except OSError:
            fail("run_recovery_block_invalid")
        else:
            try:
                block, _ = local_run_state.read_recovery_block(root, run_id)
            except local_run_state.RunStateError:
                fail("run_recovery_block_invalid")
            if block["state"] == "blocked":
                fail("run_restart_blocked")
        journal = _RunJournal(root, run_id, manifest_sha)
        try:
            historical_config = _prior_run_endpoint_config(root, run_id, c, manifest)
            _service_run_exit_evidence(
                root, historical_config, run_id, run_dir, journal
            )
        except LocalError as exc:
            reason_code = str(exc)
            if any(
                token in reason_code for token in ("process_residue", "group_residue", "census")
            ):
                reason = "residual_process"
            elif "identity" in reason_code or "probe" in reason_code:
                reason = "identity_mismatch"
            else:
                reason = "stale_endpoint"
            scan_sha = hashlib.sha256(
                json.dumps(
                    {
                        "run_id": run_id,
                        "run_manifest_sha256": manifest_sha,
                        "probe_error": reason_code,
                    },
                    sort_keys=True,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
            try:
                local_run_state.create_recovery_block(
                    root,
                    run_id,
                    expected_sha256=manifest_sha,
                    scan_sha256=scan_sha,
                    reason=reason,
                )
            except local_run_state.RunStateError:
                fail("run_recovery_block_write_failed")
            fail("run_restart_blocked")


def _prior_run_endpoint_config(root, run_id, current_config, manifest):
    """Validate the durable endpoint binding and probe its historical API port."""
    expected_digest = manifest.get("endpoint_context_sha256")
    if expected_digest is None:
        fail("run_endpoint_context_unbound")
    try:
        context_raw = read_private(root / "runs" / run_id / "service-endpoints.json", 16 * 1024)
        context = parse_json(context_raw)
    except (LocalError, OSError):
        fail("run_endpoint_context_invalid")
    if hashlib.sha256(context_raw).hexdigest() != expected_digest:
        fail("run_endpoint_context_mismatch")
    if type(context) is not dict:
        fail("run_endpoint_context_invalid")
    historical = dict(current_config)
    historical["api_port"] = context.get("api_port")
    historical["system_id"] = context.get("system_id")
    expected = _service_endpoint_context(
        root, run_id, historical, manifest["review_only"]
    )
    if not _endpoint_context_matches(context, expected, current_config):
        fail("run_endpoint_context_mismatch")
    return historical


class ReviewOnly:
    """No business mutation on a restored root; permit only read-query POST routes."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope.get("path", "")
            raw = scope.get("raw_path", b"")
            query_post = (
                scope["method"] == "POST"
                and raw == path.encode("ascii", errors="replace")
                and re.fullmatch(
                    r"/v1/topics/[A-Za-z0-9][A-Za-z0-9._-]{0,127}/(?:search|evidence/resolve)", path
                )
            )
            if scope["method"] not in {"GET", "HEAD"} and not query_post:
                from starlette.responses import JSONResponse

                await JSONResponse(
                    {"error": {"code": "restore_review_only"}},
                    status_code=409,
                    headers={"Cache-Control": "no-store"},
                )(scope, receive, send)
                return
        await self.app(scope, receive, send)


def review_api():
    """Private launcher entry; environment comes only from settings_env(review=True)."""
    import uvicorn
    from vka_api.main import create_app
    from vka_core.config import load_settings

    settings = load_settings(env_file=None)
    if settings.text_api_key is not None or settings.api_sources_enabled:
        fail("unsafe_review_configuration")
    uvicorn.run(
        ReviewOnly(create_app(settings)),
        host="127.0.0.1",
        port=settings.api_port,
        log_level="info",
        proxy_headers=False,
        access_log=False,
    )


_POSTGRES_PROBE_PERIOD_SECONDS = 1.0
_POSTGRES_PROBE_FIRST_RESULT_TIMEOUT_SECONDS = 7.0
_POSTGRES_PROBE_MAX_AGE_SECONDS = 8.0
_POSTGRES_PROBE_JOIN_TIMEOUT_SECONDS = 7.0


def discovery_credentials(args):
    limit = getattr(args, "tavily_requests", None)
    if limit is None:
        return {}
    if args.review_only or not sys.stdin.isatty():
        fail("interactive_search_required")
    import getpass
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        key = getpass.getpass(f"Tavily Basic（本次最多 {limit} 次请求）请输入专用密钥，回车取消启用：")
    if not key:
        return {}
    if not key.startswith("tvly-") or not key.isascii() or not key.isprintable() or " " in key:
        fail("invalid_search_key")
    return {"VKA_SESSION_DISCOVERY_KEY": key, "VKA_SESSION_DISCOVERY_LIMIT": str(limit)}


def serve(args):
    discovery_env = discovery_credentials(args)
    root = absolute(args.root)
    stopped = threading.Event()
    previous = {}
    for signum in (signal.SIGINT, signal.SIGTERM):
        previous[signum] = signal.signal(signum, lambda *_: stopped.set())
    try:
        with locked_stack(root):
            c = config(root)
            _assert_restore_activation_launch_allowed(root, c)
            requested_receipt_sha256 = getattr(args, "migration_receipt_sha256", None)
            actual_receipt_sha256 = c.get(MIGRATION_CONFIG_KEY)
            if actual_receipt_sha256 is not None:
                if requested_receipt_sha256 != actual_receipt_sha256:
                    fail("migration_receipt_confirmation_mismatch")
            elif requested_receipt_sha256 is not None:
                fail("migration_receipt_unexpected")
            if c["restore_hold"] and not args.review_only:
                fail("restored_stack_requires_review_only")
            private(root / "runs", directory=True)
            private(root / "redis", directory=True)
            validate_inputs(c)
            if artifact_state(c) != c["prerequisites"]:
                fail("runtime_artifacts_changed")
            env, token = settings_env(root, c, args.review_only)
            _assert_prior_service_runs_clean(root, c)
            # Detect an occupied endpoint before starting the owned dependencies.
            _bind_local_tcp_port(("127.0.0.1", c["api_port"]))
            _assert_local_chat_migration_ready(root, c)
            if not args.review_only:
                c = _record_migration_service_started(root, c)
            from vka_core import local_process_probe, local_run_state
            from vka_core.local_service_process import GatedService, ServiceProcessError

            run_id = uuid4().hex
            endpoint_context = _service_endpoint_context(root, run_id, c, args.review_only)
            digest = local_run_state.create_run(
                root,
                run_id,
                review_only=args.review_only,
                endpoint_context=endpoint_context,
            )
            run_dir = root / "runs" / run_id
            journal = _RunJournal(root, run_id, digest)
            services = {}
            pg_identity = {}
            postgres_probe = {
                "status": None,
                "last_completed_at": None,
                "failure": None,
            }
            postgres_probe_lock = threading.Lock()
            postgres_probe_ready = threading.Event()
            postgres_probe_stop = threading.Event()
            postgres_probe_thread = None
            failure = None

            def register_postgres(pid):
                nonlocal postgres_probe_thread
                identity = local_process_probe.identity(pid)
                identity["pgid"] = None
                pg_identity["record"] = identity
                journal.update("registered", role="postgres", identity=identity)

                def monitor_postgres():
                    while not postgres_probe_stop.is_set():
                        try:
                            status = local_process_probe.identity_status(identity)
                        except Exception:
                            status = "unavailable"
                        completed_at = time.monotonic()
                        if status != "match":
                            # Shutdown may race with a completed probe. Preserve an
                            # unhealthy ownership result instead of discarding it.
                            with postgres_probe_lock:
                                if postgres_probe["failure"] is None:
                                    postgres_probe["failure"] = status
                                postgres_probe["status"] = status
                                postgres_probe["last_completed_at"] = completed_at
                                postgres_probe_ready.set()
                            break
                        if postgres_probe_stop.is_set() or stopped.is_set():
                            break
                        with postgres_probe_lock:
                            if postgres_probe_stop.is_set() or stopped.is_set():
                                break
                            postgres_probe["status"] = status
                            postgres_probe["last_completed_at"] = completed_at
                            postgres_probe_ready.set()
                        if postgres_probe_stop.wait(_POSTGRES_PROBE_PERIOD_SECONDS):
                            break

                postgres_probe_thread = threading.Thread(
                    target=monitor_postgres,
                    name="vka-postgres-liveness",
                    daemon=True,
                )
                postgres_probe_thread.start()

            def postgres_stopping():
                if (
                    isinstance(failure, LocalError)
                    and str(failure) == "shutdown_incomplete_preserve_dependencies"
                ):
                    preserve_dependencies()
                journal.refresh()
                if journal.state == "running":
                    journal.update("stopping")
                if journal.state == "stopping":
                    postgres = journal.manifest["processes"]["postgres"]
                    if postgres["state"] == "running":
                        journal.update("stopping", role="postgres")

                record = pg_identity.get("record")
                if record is None:
                    preserve_dependencies("postgres")
                try:
                    identity_state = local_process_probe.identity_status(record)
                    postmaster_pid = _postmaster_pid(root)
                except Exception:
                    preserve_dependencies("postgres")
                if identity_state not in ("match", "absent") or postmaster_pid != record["pid"]:
                    preserve_dependencies("postgres")

            def postgres_stopped():
                journal.refresh()
                if journal.state == "stopping":
                    postgres = journal.manifest["processes"]["postgres"]
                    if postgres["state"] == "stopping":
                        evidence = _postgres_stopped_evidence(
                            root, c, pg_identity.get("record")
                        )
                        journal.update(
                            "stopped",
                            role="postgres",
                            exit_code=0,
                            evidence=evidence,
                        )

            def preserve_dependencies(role=None):
                try:
                    journal.refresh()
                    if role is None:
                        if journal.state in ("prepared", "starting", "running", "stopping"):
                            journal.update("manual_recovery_required")
                    else:
                        process = journal.manifest["processes"][role]
                        if process["state"] not in (
                            "unknown",
                            "failed",
                            "stopped",
                            "prepared",
                        ):
                            journal.update("unknown", role=role)
                except BaseException:
                    pass
                fail("shutdown_incomplete_preserve_dependencies")

            def record_exited_service(role):
                service = services[role]
                try:
                    service.process.wait(timeout=0)
                    service._assert_group_gone()
                except (subprocess.TimeoutExpired, ServiceProcessError):
                    preserve_dependencies(role)
                try:
                    journal.update(
                        "failed",
                        role=role,
                        exit_code=service.process.returncode,
                        evidence={"pid_exited": True, "group_gone": True},
                    )
                except BaseException:
                    preserve_dependencies(role)

            def check_postgres_identity(*, wait_for_initial=False):
                record = pg_identity.get("record")
                if record is None or postgres_probe_thread is None:
                    preserve_dependencies("postgres")
                if wait_for_initial and stopped.is_set():
                    fail("serve_startup_cancelled")
                if not postgres_probe_ready.is_set():
                    if not wait_for_initial:
                        preserve_dependencies("postgres")
                    if stopped.is_set():
                        fail("serve_startup_cancelled")
                    deadline = (
                        time.monotonic()
                        + _POSTGRES_PROBE_FIRST_RESULT_TIMEOUT_SECONDS
                    )
                    while not postgres_probe_ready.is_set() and not stopped.is_set():
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        postgres_probe_ready.wait(timeout=min(0.05, remaining))
                    if stopped.is_set():
                        fail("serve_startup_cancelled")
                if not postgres_probe_ready.is_set():
                    preserve_dependencies("postgres")
                if wait_for_initial and stopped.is_set():
                    fail("serve_startup_cancelled")
                with postgres_probe_lock:
                    status = postgres_probe["status"]
                    completed_at = postgres_probe["last_completed_at"]
                    latched_failure = postgres_probe["failure"]
                if latched_failure is not None:
                    status = latched_failure
                if status == "absent":
                    fail("owned_service_exited")
                if status != "match":
                    preserve_dependencies("postgres")
                now = time.monotonic()
                if (
                    completed_at is None
                    or now < completed_at
                    or now - completed_at > _POSTGRES_PROBE_MAX_AGE_SECONDS
                ):
                    preserve_dependencies("postgres")

            def check_before_service_release():
                if stopped.is_set():
                    fail("serve_startup_cancelled")
                check_postgres_identity()
                if stopped.is_set():
                    fail("serve_startup_cancelled")

            try:
                journal.update("starting")
                with database(
                    c,
                    on_started=register_postgres,
                    on_stopping=postgres_stopping,
                    on_stopped=postgres_stopped,
                ):
                    try:
                        check_postgres_identity(wait_for_initial=True)
                        with connect(root) as conn:
                            verify_migrations(conn)
                        check_postgres_identity()
                        redis_sock = root / "redis/cache.sock"
                        if redis_sock.exists() or redis_sock.is_symlink():
                            fail("redis_socket_present_manual_recovery_required")

                        api_command = [sys.executable, "-I", "-B", "-m", "vka_api.main"]
                        if args.review_only:
                            api_command = [
                                sys.executable,
                                "-I",
                                "-B",
                                "-c",
                                (
                                    "import runpy,sys;"
                                    "runpy.run_path(sys.argv[1], "
                                    "run_name='vka_local_api')['review_api']()"
                                ),
                                str(Path(__file__).resolve()),
                            ]
                        service_commands = {
                            "redis": (
                                [
                                    c["redis_bin"],
                                    "--port",
                                    "0",
                                    "--unixsocket",
                                    str(redis_sock),
                                    "--unixsocketperm",
                                    "600",
                                    "--save",
                                    "",
                                    "--appendonly",
                                    "no",
                                    "--maxmemory",
                                    "64mb",
                                    "--maxmemory-policy",
                                    "allkeys-lru",
                                    "--daemonize",
                                    "no",
                                    "--dir",
                                    str(root / "redis"),
                                    "--logfile",
                                    "",
                                    "--pidfile",
                                    str(run_dir / "redis.pid"),
                                ],
                                clean_env(),
                            ),
                            "api": (api_command, {**env, **discovery_env}),
                        }
                        if not args.review_only:
                            service_commands["sources"] = (
                                [
                                    sys.executable,
                                    "-I",
                                    "-B",
                                    "-m",
                                    "vka_worker.main",
                                    "--sources",
                                ],
                                env,
                            )
                            service_commands["imports"] = (
                                [
                                    sys.executable,
                                    "-I",
                                    "-B",
                                    "-m",
                                    "vka_worker.main",
                                    "--imports",
                                    "--model-root",
                                    c["model_root"],
                                    "--assets",
                                    c["assets"],
                                ],
                                env,
                            )
                        for role, (command, child_env) in service_commands.items():
                            check_postgres_identity()
                            if stopped.is_set():
                                fail("serve_startup_cancelled")
                            log = os.open(
                                run_dir / (role + ".log"),
                                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                                0o600,
                            )
                            try:
                                service = GatedService.start(
                                    command,
                                    env=child_env,
                                    cwd=run_dir,
                                    log_fd=log,
                                    run_id=run_id,
                                    role=role,
                                )
                            finally:
                                os.close(log)
                            services[role] = service
                            journal.update(
                                "registered", role=role, identity=service.identity
                            )

                        if stopped.is_set():
                            fail("serve_startup_cancelled")
                        check_postgres_identity()
                        journal.update("running")
                        for role in ("postgres", *services):
                            journal.update("running", role=role)

                        if not stopped.is_set():
                            check_before_service_release()
                            services["redis"].release()
                            from redis import Redis

                            deadline = time.monotonic() + 10
                            while not stopped.is_set():
                                check_postgres_identity()
                                try:
                                    with Redis(
                                        unix_socket_path=str(redis_sock), socket_timeout=0.2
                                    ) as client:
                                        if client.ping():
                                            break
                                except Exception:
                                    pass
                                if (
                                    services["redis"].process.poll() is not None
                                    or time.monotonic() > deadline
                                ):
                                    fail("redis_start_failed")
                                stopped.wait(0.05)

                        url = f"http://127.0.0.1:{c['api_port']}"
                        if not stopped.is_set():
                            check_before_service_release()
                            services["api"].release()
                            deadline = time.monotonic() + 20
                            with httpx.Client(
                                base_url=url, trust_env=False, timeout=0.5
                            ) as client:
                                while not stopped.is_set():
                                    check_postgres_identity()
                                    try:
                                        result = client.get(
                                            "/v1/topics",
                                            headers={"Authorization": "Bearer " + token},
                                        )
                                        if result.status_code == 200 and isinstance(
                                            result.json().get("topics"), list
                                        ):
                                            break
                                    except Exception:
                                        pass
                                    if (
                                        services["api"].process.poll() is not None
                                        or time.monotonic() > deadline
                                    ):
                                        fail("api_start_failed")
                                    stopped.wait(0.05)

                        if not stopped.is_set():
                            for role in ("sources", "imports"):
                                if role in services:
                                    check_before_service_release()
                                    services[role].release()
                                    if stopped.is_set():
                                        fail("serve_startup_cancelled")
                            if "sources" in services or "imports" in services:
                                stopped.wait(0.1)
                        if not stopped.is_set():
                            exited = next(
                                (
                                    role
                                    for role, service in services.items()
                                    if service.process.poll() is not None
                                ),
                                None,
                            )
                            if exited is not None:
                                record_exited_service(exited)
                                fail(
                                    "worker_start_failed"
                                    if exited in ("sources", "imports")
                                    else "owned_service_exited"
                                )
                        if not stopped.is_set():
                            check_postgres_identity()
                            print(
                                json.dumps(
                                    {
                                        "status": "serving",
                                        "url": url + "/app/",
                                        "review_only": args.review_only,
                                        "product_ready": False,
                                        "token_file": str(root / "api-token"),
                                        "migration_receipt_sha256": c.get(
                                            MIGRATION_CONFIG_KEY
                                        ),
                                    }
                                ),
                                flush=True,
                            )
                        while not stopped.wait(0.2):
                            check_postgres_identity()
                            exited = next(
                                (
                                    role
                                    for role, service in services.items()
                                    if service.process.poll() is not None
                                ),
                                None,
                            )
                            if exited is not None:
                                record_exited_service(exited)
                                fail("owned_service_exited")
                    except BaseException as exc:
                        failure = exc
                    finally:
                        with postgres_probe_lock:
                            postgres_probe_stop.set()
                        if postgres_probe_thread is not None:
                            postgres_probe_thread.join(
                                timeout=_POSTGRES_PROBE_JOIN_TIMEOUT_SECONDS
                            )
                            if postgres_probe_thread.is_alive():
                                preserve_dependencies("postgres")
                        with postgres_probe_lock:
                            postgres_failure = postgres_probe["failure"]
                        if postgres_failure == "absent" and not (
                            isinstance(failure, LocalError)
                            and str(failure)
                            == "shutdown_incomplete_preserve_dependencies"
                        ):
                            failure = LocalError("owned_service_exited")
                        elif postgres_failure is not None:
                            preserve_dependencies("postgres")
                        try:
                            journal.refresh()
                        except BaseException:
                            for role in ("sources", "imports", "api", "redis"):
                                service = services.get(role)
                                if service is None:
                                    continue
                                try:
                                    if service._released:
                                        service.stop(timeout=150)
                                    else:
                                        service.abort(timeout=10)
                                except ServiceProcessError:
                                    preserve_dependencies()
                                finally:
                                    service.close()
                            preserve_dependencies()
                        if journal.state == "starting":
                            for role in ("sources", "imports", "api", "redis"):
                                service = services.get(role)
                                if service is None:
                                    continue
                                try:
                                    service.abort(timeout=10)
                                except ServiceProcessError:
                                    preserve_dependencies(role)
                                finally:
                                    service.close()
                        elif journal.state in ("running", "stopping"):
                            try:
                                if journal.state == "running":
                                    journal.update("stopping")
                            except BaseException:
                                preserve_dependencies()
                            for role in ("sources", "imports", "api", "redis"):
                                service = services.get(role)
                                if service is None:
                                    continue
                                try:
                                    journal.refresh()
                                    phase = journal.manifest["processes"][role]["state"]
                                    if phase in ("stopped", "failed", "prepared"):
                                        continue
                                    if phase == "registered":
                                        journal.update("running", role=role)
                                    if phase in ("registered", "running"):
                                        journal.update("stopping", role=role)
                                    exit_code = service.stop(timeout=150)
                                    journal.update(
                                        "stopped",
                                        role=role,
                                        exit_code=exit_code,
                                        evidence={"pid_exited": True, "group_gone": True},
                                    )
                                except BaseException:
                                    preserve_dependencies(role)
                                finally:
                                    service.close()
                    if (
                        isinstance(failure, LocalError)
                        and str(failure)
                        in (
                            "shutdown_incomplete_preserve_dependencies",
                            "owned_service_exited",
                        )
                    ):
                        raise failure
            except BaseException as exc:
                failure = exc

            try:
                journal.refresh()
                if journal.state in ("prepared", "starting"):
                    evidence = _service_run_exit_evidence(
                        root, c, run_id, run_dir, journal, pg_identity.get("record")
                    )
                    startup_flags = {
                        "startup_gate_held": True,
                        "no_service_process_alive": True,
                        "parent_pipe_eof": True,
                    }
                    for role in ("postgres", "redis", "api", "imports", "sources"):
                        journal.refresh()
                        record = journal.manifest["processes"][role]
                        if record["state"] != "registered":
                            continue
                        if role == "postgres":
                            role_evidence = _postgres_stopped_evidence(
                                root, c, pg_identity.get("record")
                            )
                            exit_code = 0
                        else:
                            service = services[role]
                            service.process.wait(timeout=0)
                            service._assert_group_gone()
                            role_evidence = {"pid_exited": True, "group_gone": True}
                            exit_code = service.process.returncode
                        journal.update(
                            "failed",
                            role=role,
                            exit_code=exit_code,
                            evidence={**role_evidence, **startup_flags},
                        )
                    journal.update("failed", evidence={**evidence, **startup_flags})
                elif journal.state in ("running", "stopping"):
                    if journal.state == "running":
                        journal.update("stopping")
                    evidence = _service_run_exit_evidence(
                        root, c, run_id, run_dir, journal, pg_identity.get("record")
                    )
                    for role in ("postgres", "redis", "api", "imports", "sources"):
                        journal.refresh()
                        record = journal.manifest["processes"][role]
                        if record["state"] not in ("registered", "running", "stopping"):
                            continue
                        if role == "postgres":
                            role_evidence = _postgres_stopped_evidence(
                                root, c, pg_identity.get("record")
                            )
                            exit_code = 0
                        else:
                            role_evidence = {"pid_exited": True, "group_gone": True}
                            service = services[role]
                            service.process.wait(timeout=0)
                            exit_code = service.process.returncode
                        journal.update(
                            "failed",
                            role=role,
                            exit_code=exit_code,
                            evidence=role_evidence,
                        )
                        if failure is None:
                            failure = LocalError("service_run_journal_incomplete")
                    journal.update(
                        "failed" if failure is not None else "stopped", evidence=evidence
                    )
                elif journal.state == "manual_recovery_required":
                    if failure is None:
                        failure = LocalError("service_run_recovery_required")
            except BaseException as exc:
                recovery_recorded = False
                try:
                    journal.refresh()
                    if journal.state in ("prepared", "starting", "running", "stopping"):
                        journal.update("manual_recovery_required")
                    journal.refresh()
                    recovery_recorded = journal.state == "manual_recovery_required"
                except BaseException:
                    pass
                if failure is None:
                    failure = exc
                elif not (
                    isinstance(failure, LocalError)
                    and str(failure) == "owned_service_exited"
                    and isinstance(exc, LocalError)
                    and str(exc) == "postgres_pid_present_after_stop"
                    and recovery_recorded
                ):
                    failure = LocalError("service_run_recovery_required")
            finally:
                for service in services.values():
                    service.close()

            if failure is not None:
                raise failure
            return {
                "status": "stopped",
                "data_retained": True,
                "migration_receipt_sha256": c.get(MIGRATION_CONFIG_KEY),
            }
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def _service_endpoint_context(root, run_id, c, review_only):
    """Bind the endpoints for a run to the exact root, config, and private dirs."""
    root = absolute(root)
    if (
        type(run_id) is not str
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", run_id)
        or type(review_only) is not bool
        or type(c.get("api_port")) is not int
        or not 1024 <= c["api_port"] <= 65535
        or type(c.get("system_id")) is not str
        or not c["system_id"].isdigit()
    ):
        fail("run_endpoint_context_invalid")
    root_info = root.stat()
    directories = {}
    for label, path in (
        ("pgdata", root / "pgdata"),
        ("socket_dir", root / "socket"),
        ("redis_dir", root / "redis"),
    ):
        info = private(path, directory=True).stat()
        directories[label] = {"device": info.st_dev, "inode": info.st_ino}
    config_raw = read_private(root / "local.json")
    config_sha = hashlib.sha256(config_raw).hexdigest()
    identity_config = parse_json(config_raw)
    identity_config.pop(MIGRATION_CONFIG_KEY, None)
    identity_sha = hashlib.sha256(_private_json_bytes(identity_config)).hexdigest()
    return {
        "format": 2,
        "root": str(root),
        "root_device": root_info.st_dev,
        "root_inode": root_info.st_ino,
        "run_id": run_id,
        "review_only": review_only,
        "local_config_sha256": config_sha,
        "local_config_identity_sha256": identity_sha,
        "system_id": c["system_id"],
        "api_host": "127.0.0.1",
        "api_port": c["api_port"],
        "pgdata": str(root / "pgdata"),
        "pgdata_device": directories["pgdata"]["device"],
        "pgdata_inode": directories["pgdata"]["inode"],
        "socket_dir": str(root / "socket"),
        "socket_dir_device": directories["socket_dir"]["device"],
        "socket_dir_inode": directories["socket_dir"]["inode"],
        "pg_socket": str(root / "socket/.s.PGSQL.5432"),
        "redis_dir": str(root / "redis"),
        "redis_dir_device": directories["redis_dir"]["device"],
        "redis_dir_inode": directories["redis_dir"]["inode"],
        "redis_socket": str(root / "redis/cache.sock"),
    }


def _endpoint_context_matches(context, expected, current_config):
    """Only a bound migration receipt digest may change after a recorded run."""
    observed, expected = dict(context), dict(expected)
    if type(observed.get("format")) is int and observed["format"] == 1:
        expected["format"] = 1
        expected.pop("local_config_identity_sha256")
    elif (
        type(observed.get("format")) is int
        and observed["format"] == 2
        and MIGRATION_CONFIG_KEY in current_config
    ):
        digest = observed.get("local_config_sha256")
        if not _valid_sha256(digest):
            return False
        # The normalized digest still binds pg_bin, artifacts and every other
        # config field. Only the receipt CAS hash is excluded from it.
        expected["local_config_sha256"] = digest
    return observed.keys() == expected.keys() and all(
        type(observed[key]) is type(value) and observed[key] == value
        for key, value in expected.items()
    )


_RECONCILE_RECEIPT_KEYS = {
    "format",
    "root",
    "root_device",
    "root_inode",
    "run_id",
    "confirm_run_id",
    "run_manifest_sha256",
    "scan_sha256",
    "scan",
    "endpoint_context_sha256",
    "reconciled_at",
    "run_state_before",
    "reconciled_manifest_sha256",
}
_RECONCILE_RECEIPT_BLOCK_KEYS = {
    "recovery_block_generation",
    "recovery_block_sha256_before",
    "recovery_block_sha256_after",
}


def _reconcile_receipt_is_valid(
    value,
    *,
    run_manifest,
    root,
    root_info,
    run_id,
    confirm_run_id,
    endpoint_context_sha256,
    has_block,
    roles,
    review_only,
    prior_receipt=None,
):
    if type(value) is not dict:
        return False
    expected_keys = _RECONCILE_RECEIPT_KEYS | (
        _RECONCILE_RECEIPT_BLOCK_KEYS if has_block else set()
    )
    if value.keys() != expected_keys:
        return False
    if (
        type(value["format"]) is not int
        or value["format"] != 1
        or value["root"] != str(root)
        or type(value["root_device"]) is not int
        or value["root_device"] != root_info.st_dev
        or type(value["root_inode"]) is not int
        or value["root_inode"] != root_info.st_ino
        or value["run_id"] != run_id
        or value["confirm_run_id"] != confirm_run_id
        or value["endpoint_context_sha256"] != endpoint_context_sha256
        or value["run_state_before"]
        not in ("manual_recovery_required", "stopped", "failed", "reconciled_failed")
        or type(value["scan"]) is not dict
    ):
        return False
    for key in (
        "run_manifest_sha256",
        "scan_sha256",
        "endpoint_context_sha256",
        "reconciled_manifest_sha256",
    ):
        if type(value[key]) is not str or not re.fullmatch(r"[0-9a-f]{64}", value[key]):
            return False
    try:
        timestamp = datetime.fromisoformat(value["reconciled_at"])
    except (TypeError, ValueError):
        return False
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        return False
    scan_sha256 = hashlib.sha256(
        json.dumps(
            value["scan"], sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()
    if scan_sha256 != value["scan_sha256"]:
        return False
    scan = value["scan"]
    scan_keys = {
        "run_id",
        "endpoint_context_sha256",
        "api_host",
        "api_port",
        "postgres_system_id",
        "processes",
        "groups",
        "unregistered_run_directory_pids",
        "pg_ctl_status",
        "postmaster_pid_absent",
        "postgres_socket_absent",
        "redis_socket_absent",
        "api_port_free",
    }
    if (
        scan.keys() != scan_keys
        or scan["run_id"] != run_id
        or scan["endpoint_context_sha256"] != endpoint_context_sha256
        or type(scan["api_host"]) is not str
        or type(scan["api_port"]) is not int
        or not 1 <= scan["api_port"] <= 65535
        or type(scan["postgres_system_id"]) is not str
        or not scan["postgres_system_id"]
        or type(scan["processes"]) is not dict
        or scan["processes"].keys() != set(roles)
        or type(scan["groups"]) is not dict
        or type(scan["unregistered_run_directory_pids"]) is not list
        or scan["unregistered_run_directory_pids"]
        or scan["pg_ctl_status"] != 3
        or any(scan[key] is not True for key in (
            "postmaster_pid_absent",
            "postgres_socket_absent",
            "redis_socket_absent",
            "api_port_free",
        ))
    ):
        return False
    for role, process in scan["processes"].items():
        if type(process) is not dict or process.keys() != {"pid", "status"}:
            return False
        status, pid = process["status"], process["pid"]
        if status == "absent":
            if type(pid) is not int or pid < 1:
                return False
        elif status == "never_launched":
            record = run_manifest["processes"].get(role)
            replayed = value["run_state_before"] == "reconciled_failed"
            prior = (
                prior_receipt.get("scan", {}).get("processes", {}).get(role)
                if type(prior_receipt) is dict
                else None
            )
            if (
                not (
                    value["run_state_before"] in ("failed", "manual_recovery_required")
                    or replayed
                    and type(prior) is dict
                    and prior.get("pid") is None
                    and prior.get("status") == status
                )
                or run_manifest["startup_gate"] != "held"
                or record is None
                or record["state"] != "prepared"
                or record["pid"] is not None
                or pid is not None
            ):
                return False
        elif status == "launch_unverified":
            record = run_manifest["processes"].get(role)
            replayed = value["run_state_before"] == "reconciled_failed"
            prior = (
                prior_receipt.get("scan", {}).get("processes", {}).get(role)
                if type(prior_receipt) is dict
                else None
            )
            if (
                role != "postgres"
                or not (
                    value["run_state_before"] in ("failed", "manual_recovery_required")
                    or replayed
                    and type(prior) is dict
                    and prior.get("pid") is None
                    and prior.get("status") == status
                )
                or run_manifest["startup_gate"] != "held"
                or record is None
                or record["state"] != "prepared"
                or record["pid"] is not None
                or pid is not None
            ):
                return False
        elif status == "disabled_review_only":
            if not review_only or role not in ("imports", "sources") or pid is not None:
                return False
        else:
            return False
    if any(
        type(group) is not dict
        or group.keys() != {"members", "exists"}
        or type(group["members"]) is not list
        or group["members"]
        or group["exists"] is not False
        for group in scan["groups"].values()
    ):
        return False
    if has_block:
        if type(value["recovery_block_generation"]) is not int or value[
            "recovery_block_generation"
        ] < 1:
            return False
        for key in ("recovery_block_sha256_before", "recovery_block_sha256_after"):
            if type(value[key]) is not str or not re.fullmatch(r"[0-9a-f]{64}", value[key]):
                return False
    return True


def run_reconcile(args):
    """Prove one recorded run is fully gone, then write its SHA-bound receipt."""
    from vka_core import local_process_probe, local_run_state

    root = absolute(args.root)
    run_id = args.run_id
    expected = args.expected_manifest_sha256
    confirm = args.confirm_run_id
    output = absolute(args.output)
    if (
        confirm != run_id
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", run_id or "")
        or not re.fullmatch(r"[0-9a-f]{64}", expected or "")
    ):
        fail("run_reconcile_confirmation_invalid")

    with locked_stack(root):
        c = config(root)
        try:
            manifest, actual = local_run_state.read_run(root, run_id)
        except local_run_state.RunStateError:
            fail("run_reconcile_manifest_invalid")
        state = manifest["state"]
        retry_after_commit = (
            state == "reconciled_failed"
            and not (root / "runs" / run_id / "recovery-block.json").exists()
            and manifest["reconciliation"]["scan_manifest_sha256"] == expected
        )
        if actual != expected and not retry_after_commit:
            fail("run_manifest_changed")
        if state not in (
            "manual_recovery_required",
            "stopped",
            "failed",
            "reconciled_failed",
        ):
            fail("run_reconcile_requires_manual_recovery")

        run_dir = private(root / "runs" / run_id, directory=True)
        block_path = run_dir / "recovery-block.json"
        try:
            block_path.lstat()
            if state == "manual_recovery_required":
                fail("run_reconcile_recovery_block_state_mismatch")
            block, block_sha_before = local_run_state.read_recovery_block(root, run_id)
            block_present = True
        except FileNotFoundError:
            block, block_sha_before, block_present = None, None, False
        except local_run_state.RunStateError:
            fail("run_reconcile_recovery_block_invalid")
        if state in ("stopped", "failed") and not block_present:
            fail("run_reconcile_recovery_block_missing")
        if state == "reconciled_failed" and block_present and actual != expected:
            fail("run_manifest_changed")
        receipt_name = (
            f"reconcile-receipt-block-{block['generation']}.json"
            if block_present
            else "reconcile-receipt.json"
        )
        receipt_path = run_dir / receipt_name
        if output != receipt_path:
            fail("run_reconcile_output_path_invalid")
        context_path = run_dir / "service-endpoints.json"
        try:
            context_raw = read_private(context_path, 16 * 1024)
            context = parse_json(context_raw)
            private(root / "pgdata", directory=True)
            private(root / "socket", directory=True)
            private(root / "redis", directory=True)
            private(root / "runs", directory=True)
        except (LocalError, OSError):
            fail("run_reconcile_endpoint_context_invalid")
        root_info = root.stat()
        if type(context) is not dict:
            fail("run_reconcile_endpoint_context_mismatch")
        try:
            expected_context = _service_endpoint_context(
                root, run_id, c, manifest["review_only"]
            )
        except LocalError:
            fail("run_reconcile_endpoint_context_mismatch")
        if not _endpoint_context_matches(context, expected_context, c):
            fail("run_reconcile_endpoint_context_mismatch")
        context_sha = hashlib.sha256(context_raw).hexdigest()

        required_roles = set(local_run_state.ROLES)
        if manifest["review_only"]:
            required_roles -= {"imports", "sources"}
        observed = {
            "run_id": run_id,
            "endpoint_context_sha256": context_sha,
            "api_host": context["api_host"],
            "api_port": context["api_port"],
            "postgres_system_id": context["system_id"],
            "processes": {},
            "groups": {},
        }
        if manifest.get("endpoint_context_sha256") != context_sha:
            fail("run_reconcile_endpoint_context_unbound")
        original_receipt = None
        if state == "reconciled_failed":
            recovery = manifest["reconciliation"]
            original_receipt_path = run_dir / "reconcile-receipt.json"
            try:
                original_receipt = parse_json(read_private(original_receipt_path, 256 * 1024))
            except (LocalError, OSError, ValueError):
                fail("run_reconcile_original_receipt_missing")
            if type(original_receipt) is not dict:
                fail("run_reconcile_original_receipt_invalid")
            if not _reconcile_receipt_is_valid(
                original_receipt,
                root=root,
                root_info=root_info,
                run_id=run_id,
                run_manifest=manifest,
                confirm_run_id=confirm,
                endpoint_context_sha256=context_sha,
                has_block=False,
                roles=local_run_state.ROLES,
                review_only=manifest["review_only"],
            ):
                fail("run_reconcile_original_receipt_invalid")
            original_scan_sha = hashlib.sha256(
                json.dumps(
                    original_receipt.get("scan"),
                    sort_keys=True,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
            if (
                original_receipt.get("root") != str(root)
                or original_receipt.get("root_device") != root_info.st_dev
                or original_receipt.get("root_inode") != root_info.st_ino
                or original_receipt.get("run_id") != run_id
                or original_receipt.get("confirm_run_id") != confirm
                or original_receipt.get("run_manifest_sha256")
                != recovery["scan_manifest_sha256"]
                or original_receipt.get("scan_sha256")
                != recovery["unregistered_child_scan_sha256"]
                or original_scan_sha != recovery["unregistered_child_scan_sha256"]
                or original_receipt.get("reconciled_manifest_sha256") != actual
                or original_receipt.get("run_state_before") != "manual_recovery_required"
                or original_receipt.get("endpoint_context_sha256") != context_sha
            ):
                fail("run_reconcile_original_receipt_invalid")
        # A previous version may have durably published a receipt before the
        # manifest/block CAS. Validate it first, then preserve its PG label when
        # reconstructing the fresh scan; every OS/endpoint probe still runs.
        interrupted_receipt = None
        if receipt_path.exists() or receipt_path.is_symlink():
            candidate = read_json(receipt_path)
            if not _reconcile_receipt_is_valid(
                candidate,
                root=root,
                root_info=root_info,
                run_id=run_id,
                run_manifest=manifest,
                confirm_run_id=confirm,
                endpoint_context_sha256=context_sha,
                has_block=block_present,
                roles=local_run_state.ROLES,
                review_only=manifest["review_only"],
                prior_receipt=original_receipt,
            ):
                fail("run_reconcile_receipt_conflict")
            interrupted_receipt = candidate
        seen_groups = set()
        for role in local_run_state.ROLES:
            record = manifest["processes"][role]
            if role not in required_roles:
                if record["state"] != "prepared" or record["pid"] is not None:
                    fail("run_reconcile_disabled_service_changed")
                observed["processes"][role] = {"pid": None, "status": "disabled_review_only"}
                continue
            if record["pid"] is None:
                if manifest["startup_gate"] != "held" or record["state"] != "prepared":
                    fail("run_reconcile_process_identity_missing")
                if state == "reconciled_failed":
                    previous = original_receipt["scan"]["processes"][role]
                    if previous["pid"] is not None or previous["status"] not in (
                        "never_launched",
                        "launch_unverified",
                    ):
                        fail("run_reconcile_process_identity_missing")
                    status = previous["status"]
                elif state in ("failed", "manual_recovery_required"):
                    status = "launch_unverified" if role == "postgres" else "never_launched"
                    if role == "postgres" and interrupted_receipt is not None:
                        status = interrupted_receipt["scan"]["processes"][role]["status"]
                else:
                    fail("run_reconcile_process_identity_missing")
                observed["processes"][role] = {"pid": None, "status": status}
                continue
            if record["state"] == "prepared":
                fail("run_reconcile_process_identity_missing")
            try:
                status = local_process_probe.identity_status(record)
            except local_process_probe.ProcessProbeError:
                fail("run_reconcile_process_probe_failed")
            if status != "absent":
                fail("run_reconcile_process_residue")
            observed["processes"][role] = {"pid": record["pid"], "status": status}
            pgid = record["pgid"]
            if pgid is not None:
                if pgid in seen_groups:
                    continue
                seen_groups.add(pgid)
                try:
                    members = local_process_probe.process_group_members(pgid)
                    group_exists = local_process_probe.process_group_exists(pgid)
                except local_process_probe.ProcessProbeError:
                    fail("run_reconcile_group_probe_failed")
                if members or group_exists:
                    fail("run_reconcile_process_group_residue")
                observed["groups"][str(pgid)] = {"members": members, "exists": group_exists}

        try:
            unregistered_pids = local_process_probe.processes_for_run(run_dir, run_id)
        except local_process_probe.ProcessProbeError:
            fail("run_reconcile_process_census_failed")
        if unregistered_pids:
            fail("run_reconcile_unregistered_process_residue")
        observed["unregistered_run_directory_pids"] = unregistered_pids

        try:
            pg_control = run_command(
                [binary(c, "pg_controldata"), "-D", str(root / "pgdata")], timeout=10
            )
        except LocalError:
            fail("run_reconcile_postgres_identity_probe_failed")
        system_ids = [
            line.split(":", 1)[1].strip()
            for line in pg_control.decode("utf-8", errors="replace").splitlines()
            if line.startswith("Database system identifier:")
        ]
        if system_ids != [context["system_id"]]:
            fail("run_reconcile_postgres_identity_mismatch")

        try:
            pg_status = subprocess.run(
                [binary(c, "pg_ctl"), "-D", str(root / "pgdata"), "status"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=clean_env(),
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            fail("run_reconcile_postgres_status_probe_failed")
        if pg_status.returncode != 3:
            fail("run_reconcile_postgres_not_stopped")
        observed["pg_ctl_status"] = pg_status.returncode
        pg_pid = root / "pgdata/postmaster.pid"
        pg_socket = root / "socket/.s.PGSQL.5432"
        pg_lock = root / "socket/.s.PGSQL.5432.lock"
        redis_socket = root / "redis/cache.sock"
        for path, code in (
            (pg_pid, "run_reconcile_postmaster_pid_present"),
            (pg_socket, "run_reconcile_postgres_socket_present"),
            (pg_lock, "run_reconcile_postgres_socket_present"),
            (redis_socket, "run_reconcile_redis_socket_present"),
        ):
            try:
                path.lstat()
            except FileNotFoundError:
                continue
            except OSError:
                fail("run_reconcile_endpoint_probe_failed")
            fail(code)
        observed["postmaster_pid_absent"] = True
        observed["postgres_socket_absent"] = True
        observed["redis_socket_absent"] = True
        try:
            _bind_local_tcp_port((context["api_host"], context["api_port"]))
        except OSError:
            fail("run_reconcile_api_port_busy")
        observed["api_port_free"] = True

        scan_sha = hashlib.sha256(
            json.dumps(observed, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest()
        evidence = {
            "pg_status_stopped": True,
            "postmaster_pid_absent": True,
            "pg_socket_absent": True,
            "pid_exited": True,
            "all_groups_gone": True,
            "all_pids_exited": True,
            "api_port_free": True,
            "redis_socket_absent": True,
            "unregistered_child_scan_sha256": scan_sha,
            "scan_manifest_sha256": actual,
            "scan_run_id": run_id,
        }
        receipt = {
            "format": 1,
            "root": str(root),
            "root_device": root_info.st_dev,
            "root_inode": root_info.st_ino,
            "run_id": run_id,
            "confirm_run_id": confirm,
            "run_manifest_sha256": (
                manifest["reconciliation"]["scan_manifest_sha256"]
                if state == "reconciled_failed" and not block_present
                else actual
            ),
            "scan_sha256": scan_sha,
            "scan": observed,
            "endpoint_context_sha256": context_sha,
            "reconciled_at": datetime.now(timezone.utc).isoformat(),
            "run_state_before": state,
        }

        if state == "manual_recovery_required":
            try:
                successor = local_run_state.transition_manifest(
                    manifest,
                    "reconciled_failed",
                    confirm_run_id=confirm,
                    evidence=evidence,
                    expected_sha256=actual,
                )
            except local_run_state.RunStateError:
                fail("run_reconcile_transition_invalid")
            predicted = hashlib.sha256(
                json.dumps(
                    successor, sort_keys=True, ensure_ascii=False, separators=(",", ":")
                ).encode()
            ).hexdigest()
            receipt["reconciled_manifest_sha256"] = predicted
        else:
            receipt["reconciled_manifest_sha256"] = actual
        if block_present:
            receipt["recovery_block_generation"] = block["generation"]
            receipt["recovery_block_sha256_before"] = block_sha_before
            if block["state"] == "blocked":
                if block["run_manifest_sha256"] != actual:
                    fail("run_reconcile_recovery_block_manifest_mismatch")
                cleared_block = dict(
                    block,
                    format=2,
                    state="cleared",
                    cleared_by={
                        "run_manifest_sha256": actual,
                        "unregistered_child_scan_sha256": scan_sha,
                        "confirm_run_id": confirm,
                        "previous_block_sha256": block_sha_before,
                    },
                )
                block_sha_after = hashlib.sha256(
                    json.dumps(
                        cleared_block,
                        sort_keys=True,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ).encode()
                ).hexdigest()
            else:
                cleared = block["cleared_by"]
                if (
                    cleared["run_manifest_sha256"] != actual
                    or cleared["unregistered_child_scan_sha256"] != scan_sha
                    or cleared["confirm_run_id"] != confirm
                ):
                    fail("run_reconcile_recovery_block_changed")
                block_sha_after = block_sha_before
            receipt["recovery_block_sha256_after"] = block_sha_after

        receipt_binding = (
            str(root),
            root_info.st_dev,
            root_info.st_ino,
            run_id,
            confirm,
        )

        try:
            if receipt_path.exists() or receipt_path.is_symlink():
                existing = read_json(receipt_path)
                if not _reconcile_receipt_is_valid(
                    existing,
                    root=root,
                    root_info=root_info,
                    run_id=run_id,
                    run_manifest=manifest,
                    confirm_run_id=confirm,
                    endpoint_context_sha256=context_sha,
                    has_block=block_present,
                    roles=local_run_state.ROLES,
                    review_only=manifest["review_only"],
                    prior_receipt=original_receipt,
                ):
                    fail("run_reconcile_receipt_conflict")
                exact_binding = (
                    existing.get("root"),
                    existing.get("root_device"),
                    existing.get("root_inode"),
                    existing.get("run_id"),
                    existing.get("confirm_run_id"),
                ) == receipt_binding and existing.get("endpoint_context_sha256") == context_sha
                stored_scan_sha = hashlib.sha256(
                    json.dumps(
                        existing.get("scan"),
                        sort_keys=True,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ).encode()
                ).hexdigest()
                if state == "manual_recovery_required":
                    matching = (
                        exact_binding
                        and existing.get("run_manifest_sha256") == actual
                        and existing.get("scan_sha256") == scan_sha
                        and stored_scan_sha == scan_sha
                        and existing.get("reconciled_manifest_sha256")
                        == receipt["reconciled_manifest_sha256"]
                        and existing.get("run_state_before") == "manual_recovery_required"
                    )
                elif state == "reconciled_failed" and not block_present:
                    recovery = manifest["reconciliation"]
                    matching = (
                        exact_binding
                        and existing.get("run_manifest_sha256")
                        == recovery["scan_manifest_sha256"]
                        and existing.get("scan_sha256")
                        == recovery["unregistered_child_scan_sha256"]
                        and stored_scan_sha == existing.get("scan_sha256") == scan_sha
                        and existing.get("reconciled_manifest_sha256") == actual
                    )
                else:
                    matching = (
                        exact_binding
                        and existing.get("run_manifest_sha256") == actual
                        and existing.get("reconciled_manifest_sha256") == actual
                        and existing.get("scan_sha256") == scan_sha
                        and stored_scan_sha == scan_sha
                        and existing.get("recovery_block_generation")
                        == receipt.get("recovery_block_generation")
                        and existing.get("run_state_before") == state
                    )
                    if block_present:
                        if block["state"] == "blocked":
                            matching = (
                                matching
                                and existing.get("recovery_block_sha256_before")
                                == receipt.get("recovery_block_sha256_before")
                                and existing.get("recovery_block_sha256_after")
                                == receipt.get("recovery_block_sha256_after")
                            )
                        else:
                            matching = (
                                matching
                                and block["format"] == 2
                                and existing.get("recovery_block_sha256_before")
                                == block["cleared_by"].get("previous_block_sha256")
                                and existing.get("recovery_block_sha256_after")
                                == block_sha_before
                            )
                if not matching:
                    fail("run_reconcile_receipt_conflict")
                receipt = existing
            else:
                if (state == "reconciled_failed" and not block_present) or (
                    block_present and block["state"] == "cleared"
                ):
                    fail("run_reconcile_receipt_missing")
                temp = run_dir / (".reconcile-" + uuid4().hex)
                try:
                    write_new(temp, receipt, limit=256 * 1024)
                    os.replace(temp, receipt_path)
                finally:
                    try:
                        temp.unlink()
                    except FileNotFoundError:
                        pass
            dir_fd = os.open(run_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except LocalError:
            raise
        except OSError:
            fail("run_reconcile_receipt_write_failed")

        if state == "manual_recovery_required" or (
            block_present and block["state"] == "blocked"
        ):
            try:
                updated = local_run_state.reconcile_run(
                    root,
                    run_id,
                    expected_sha256=actual,
                    confirm_run_id=confirm,
                    evidence=evidence,
                    expected_block_sha256=block_sha_before,
                )
            except local_run_state.RunStateError:
                fail("run_reconcile_state_write_failed")
            expected_updated = (
                receipt["reconciled_manifest_sha256"]
                if state == "manual_recovery_required"
                else receipt["recovery_block_sha256_after"]
            )
            if updated != expected_updated:
                fail("run_reconcile_state_sha_mismatch")
        expected_final_sha = (
            receipt["reconciled_manifest_sha256"]
            if state == "manual_recovery_required"
            else actual
        )
        expected_final_block_sha = (
            receipt["recovery_block_sha256_after"] if block_present else None
        )
        try:
            final_manifest, final_sha, final_block, final_block_sha = (
                local_run_state.verify_recovery_snapshot(
                    root,
                    run_id,
                    expected_manifest_sha256=expected_final_sha,
                    expected_block_sha256=expected_final_block_sha,
                )
            )
        except local_run_state.RunStateError:
            fail("run_reconcile_final_state_changed")
        if block_present and (
            final_block is None
            or final_block["state"] != "cleared"
            or final_block_sha != expected_final_block_sha
        ):
            fail("run_reconcile_recovery_block_not_cleared")
        return {
            "status": (
                "reconciled_failed"
                if final_manifest["state"] == "reconciled_failed" and not block_present
                else "recovery_block_cleared"
            ),
            "run_id": run_id,
            "manifest_sha256": final_sha,
            "receipt": str(receipt_path),
            "scan_sha256": scan_sha,
        }


def backup(args):
    root, out = absolute(args.root), absolute(args.output)
    with locked_stack(root):
        c = config(root)
        if artifact_state(c) != c["prerequisites"]:
            fail("runtime_artifacts_changed")
        if not out.parent.is_dir() or out == root or root in out.parents:
            fail("new_separate_backup_directory_required")
        out.mkdir(mode=0o700)
        started = time.monotonic()
        with database(c), connect(root) as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            others = conn.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
                "AND pid<>pg_backend_pid() AND backend_type='client backend'"
            ).fetchone()[0]
            if others:
                fail("other_database_clients_present")
            migrations = verify_migrations(conn)
            data = inventory(conn, lock=True)
            snapshot = conn.execute("SELECT pg_export_snapshot()").fetchone()[0]
            point = conn.execute("SELECT transaction_timestamp()::text").fetchone()[0]
            dump = out / "database.dump"
            fd = os.open(dump, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
            env = dict(
                clean_env(),
                PGHOST=str(root / "socket"),
                PGPORT="5432",
                PGUSER="vka_local",
                PGDATABASE="postgres",
                PGCONNECT_TIMEOUT="3",
            )
            run_command(
                [
                    binary(c, "pg_dump"),
                    "--format=custom",
                    "--no-owner",
                    "--no-acl",
                    "--snapshot=" + snapshot,
                    "--file=" + str(dump),
                ],
                env=env,
                timeout=300,
            )
        meta = {
            "format": FORMAT,
            "package_version": version("voice-knowledge-assistant"),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "snapshot_at": point,
            "dump": sha_file(dump),
            "migrations": migrations,
            "inventory": data,
            "resources": resources(),
            "artifacts": c["prerequisites"],
            "elapsed_seconds": time.monotonic() - started,
            "settings": {
                k: c[k]
                for k in ("pg_bin", "redis_bin", "web_dist", "model_root", "assets", "api_port")
            },
            "external_reconciliation_required": True,
            "credentials_included": False,
        }
        write_new(out / "manifest.json", meta)
        return {
            "status": "backed_up_stopped",
            "backup": str(out),
            "dump": meta["dump"],
            "snapshot_at": point,
            "elapsed_seconds": meta["elapsed_seconds"],
        }


def verify_restored(conn, meta):
    # Both data and catalog must use one stable snapshot. The catalog helper
    # uses rolled-back TEMP DDL, so this must be read-write, not READ ONLY.
    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
    if verify_migrations(conn) != meta["migrations"] or inventory(conn) != meta["inventory"]:
        fail("restored_facts_mismatch")


def restore(args):
    source, root = absolute(args.backup), absolute(args.root)
    private(source, directory=True)
    meta = read_json(source / "manifest.json")
    if (
        not isinstance(meta, dict)
        or set(meta) != BACKUP_KEYS
        or meta["format"] != FORMAT
        or meta["package_version"] != version("voice-knowledge-assistant")
        or meta["resources"] != resources()
        or meta["credentials_included"] is not False
        or meta["external_reconciliation_required"] is not True
    ):
        fail("backup_version_mismatch")
    if sha_file(source / "database.dump") != meta["dump"]:
        fail("backup_hash_mismatch")
    expected = {"pg_bin", "redis_bin", "web_dist", "model_root", "assets", "api_port"}
    if not isinstance(meta["settings"], dict) or set(meta["settings"]) != expected:
        fail("backup_settings_invalid")
    c = dict(meta["settings"], restore_hold=True)
    if type(c["api_port"]) is not int or not 1024 <= c["api_port"] <= 65535:
        fail("invalid_port")
    for key in expected - {"api_port"}:
        absolute(c[key])
    validate_inputs(c, model=True)
    if artifact_state(c) != meta["artifacts"]:
        fail("restore_artifacts_changed")
    return restore_verified(source, root, meta, c)


def _valid_sha256(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _validate_migration_binding_report(inputs, source_identity, raw, expected_sha256):
    from vka_core.schema_upgrade import source_profile_sha256

    if not _valid_sha256(expected_sha256) or hashlib.sha256(raw).hexdigest() != expected_sha256:
        fail("migration_binding_digest_mismatch")
    try:
        report = parse_json(raw)
    except (ValueError, TypeError):
        fail("migration_binding_report_invalid")
    keys = {
        "format",
        "status",
        "checked_at",
        "source",
        "profile_sha256",
        "preflight_report_sha256",
        "backup",
        "privacy_projection",
        "recovery_projection_sha256",
        "source_removals",
        "privacy_manifests",
        "backup_cleanup",
        "cleanup_file_sha256",
    }
    backup_keys = {
        "manifest_sha256",
        "dump_sha256",
        "dump_bytes",
        "package_version",
        "snapshot_at",
        "inventory_sha256",
        "inventory_verified",
        "catalog",
    }
    if (
        type(report) is not dict
        or set(report) != keys
        or report["format"] != "vka-source-backup-binding-v1"
        or report["status"] != "source_backup_bound"
        or report["source"] != source_identity
        or report["profile_sha256"] != source_profile_sha256()
        or report["preflight_report_sha256"]
        != hashlib.sha256(inputs["preflight_bytes"]).hexdigest()
        or type(report["backup"]) is not dict
        or set(report["backup"]) != backup_keys
    ):
        fail("migration_binding_report_invalid")
    backup = report["backup"]
    manifest = inputs["manifest"]
    if (
        backup["manifest_sha256"] != inputs["manifest_sha256"]
        or backup["dump_sha256"] != inputs["dump_digest"]["sha256"]
        or backup["dump_bytes"] != inputs["dump_digest"]["bytes"]
        or backup["package_version"] != manifest["package_version"]
        or backup["snapshot_at"] != manifest["snapshot_at"]
        or backup["inventory_sha256"] != _inventory_sha256(manifest["inventory"])
        or backup["inventory_verified"] is not True
        or backup["catalog"] != manifest["inventory"].get("__catalog__")
        or not _valid_sha256(report["recovery_projection_sha256"])
        or type(report["privacy_manifests"]) is not list
        or len(report["privacy_manifests"]) > 10_000
        or type(report["source_removals"]) is not dict
        or set(report["source_removals"])
        != {
            "format",
            "instance_id",
            "source_system_id",
            "backup_manifest_sha256",
            "backup_dump_sha256",
            "rows",
            "projection_sha256",
        }
        or report["source_removals"]["format"] != "vka-source-removals-v1"
        or report["source_removals"]["source_system_id"] != source_identity["system_id"]
        or report["source_removals"]["backup_manifest_sha256"] != inputs["manifest_sha256"]
        or report["source_removals"]["backup_dump_sha256"] != inputs["dump_digest"]["sha256"]
        or type(report["source_removals"]["rows"]) is not list
        or len(report["source_removals"]["rows"]) > 10_000
        or not _valid_sha256(report["source_removals"]["projection_sha256"])
    ):
        fail("migration_binding_report_mismatch")
    privacy = report["privacy_projection"]
    if (
        type(privacy) is not dict
        or set(privacy) != {"report_sha256", "projection_sha256", "topic_count"}
        or not _valid_sha256(privacy["report_sha256"])
        or not _valid_sha256(privacy["projection_sha256"])
        or type(privacy["topic_count"]) is not int
        or privacy["topic_count"] != len(report["privacy_manifests"])
        or privacy["projection_sha256"] != _inventory_sha256(report["privacy_manifests"])
    ):
        fail("migration_binding_report_mismatch")
    cleanup = report["backup_cleanup"]
    cleanup_keys = {"status", "raw_sha256", "canonical_sha256", "topic_count", "copy_count"}
    if type(cleanup) is not dict or set(cleanup) != cleanup_keys:
        fail("migration_binding_report_mismatch")
    if cleanup["status"] == "not_required":
        if (
            cleanup["raw_sha256"] is not None
            or cleanup["canonical_sha256"] is not None
            or type(cleanup["topic_count"]) is not int
            or cleanup["topic_count"] != 0
            or type(cleanup["copy_count"]) is not int
            or cleanup["copy_count"] != 0
            or report["cleanup_file_sha256"] is not None
        ):
            fail("migration_binding_report_mismatch")
    elif cleanup["status"] == "validated":
        if (
            type(cleanup["topic_count"]) is not int
            or type(cleanup["copy_count"]) is not int
            or cleanup["topic_count"] != len(report["privacy_manifests"])
            or cleanup["copy_count"] < cleanup["topic_count"]
            or not _valid_sha256(cleanup["raw_sha256"])
            or not _valid_sha256(cleanup["canonical_sha256"])
            or cleanup["topic_count"] < 1
            or cleanup["copy_count"] < 1
            or report["cleanup_file_sha256"] != cleanup["raw_sha256"]
        ):
            fail("migration_binding_report_mismatch")
    else:
        fail("migration_binding_report_mismatch")
    if report["cleanup_file_sha256"] is not None and not _valid_sha256(
        report["cleanup_file_sha256"]
    ):
        fail("migration_binding_report_mismatch")
    manifest_created = _parse_aware_timestamp(
        manifest["created_at"], "migration_binding_report_invalid"
    )
    _require_timestamp_after(
        report["checked_at"], manifest_created, "migration_binding_report_invalid"
    )
    return report, expected_sha256


def _migration_target_config(args, manifest):
    expected = {"pg_bin", "redis_bin", "web_dist", "model_root", "assets", "api_port"}
    settings = manifest["settings"]
    if type(settings) is not dict or set(settings) != expected:
        fail("backup_settings_invalid")
    values = dict(settings, restore_hold=True)
    for key in ("pg_bin", "redis_bin", "web_dist", "model_root", "assets"):
        override = getattr(args, key, None)
        if override is not None:
            values[key] = str(absolute(override))
        else:
            values[key] = str(absolute(values[key]))
    if getattr(args, "api_port", None) is not None:
        values["api_port"] = args.api_port
    if type(values["api_port"]) is not int or not 1024 <= values["api_port"] <= 65535:
        fail("invalid_port")
    # A schema-only restore must not load or require the local embedding model.
    # The held target cannot serve requests until explicitly activated; model
    # availability is checked by the normal runtime path before service use.
    validate_inputs(values, model=False)
    return values


def _migration_bound_model_manifest_sha256(target_root, receipt):
    path = Path(target_root) / "migration-pre-restore-comparison.json"
    try:
        raw = read_private(path, limit=40 * 1024**2)
        report = parse_json(raw)
    except Exception:
        fail("migration_model_assets_unavailable")
    if (
        hashlib.sha256(raw).hexdigest() != receipt["comparison_report_sha256"]
        or type(report) is not dict
        or report.get("format") != "vka-migration-pre-restore-comparison-v1"
        or report.get("status") != "match"
        or report.get("binding_sha256") != receipt["backup_binding_sha256"]
        or not _valid_sha256(report.get("model_assets_manifest_sha256"))
    ):
        fail("migration_model_assets_unavailable")
    return report["model_assets_manifest_sha256"]


def _validate_migration_activation_assets(target_config, receipt):
    """Verify the restore-bound, fixed model manifest before irreversible activation."""
    try:
        from vka_core.embedding_eval import ASSETS_SHA256
        from vka_core.model_assets import AssetManifest, verify_assets
        from vka_core.retrieval_eval import read_json

        expected_sha256 = _migration_bound_model_manifest_sha256(
            target_config["root"], receipt
        )
        manifest_value, manifest_bytes = read_json(Path(target_config["assets"]))
        manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
        if (
            manifest_sha256 != expected_sha256
            or manifest_sha256 != ASSETS_SHA256
        ):
            fail("migration_model_assets_unavailable")
        verify_assets(
            Path(target_config["model_root"]),
            AssetManifest.model_validate(manifest_value),
        )
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
        import tokenizers  # noqa: F401
    except Exception:
        fail("migration_model_assets_unavailable")


def _copy_migration_dump(source, destination, expected):
    source_fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        target_fd = os.open(
            destination,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
        )
    except BaseException:
        os.close(source_fd)
        raise
    digest, total = hashlib.sha256(), 0
    with os.fdopen(source_fd, "rb") as reader, os.fdopen(target_fd, "wb") as writer:
        os.fchmod(writer.fileno(), 0o600)
        source_stat = os.fstat(reader.fileno())
        if (
            not stat.S_ISREG(source_stat.st_mode)
            or source_stat.st_uid != os.getuid()
            or stat.S_IMODE(source_stat.st_mode) != 0o600
            or source_stat.st_size != expected["bytes"]
        ):
            fail("regular_file_required")
        while block := reader.read(1024**2):
            total += len(block)
            if total > DUMP_LIMIT:
                fail("backup_size_limit")
            digest.update(block)
            if writer.write(block) != len(block):
                fail("backup_copy_failed")
        writer.flush()
        os.fsync(writer.fileno())
    dir_fd = os.open(Path(destination).parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)
    if digest.hexdigest() != expected["sha256"] or total != expected["bytes"]:
        fail("backup_hash_mismatch")


def _migration_hmac(value, key, domain):
    raw = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    digest = hmac.new(key, domain, hashlib.sha256)
    digest.update(len(raw).to_bytes(8, "big"))
    digest.update(raw)
    return digest.hexdigest()


def _migration_privacy_safe_differences(differences, privacy_key):
    safe = []
    for difference in differences:
        item = dict(difference)
        for digest_key in ("source_sha256", "target_sha256"):
            raw_digest = item.pop(digest_key, None)
            output_key = digest_key.replace("sha256", "hmac_sha256")
            item[output_key] = (
                _migration_hmac(
                    raw_digest,
                    privacy_key,
                    b"vka-migration-difference-value-v1\0",
                )
                if raw_digest is not None
                else None
            )
        safe.append(item)
    return safe


def _migration_client_count(conn):
    return conn.execute(
        "SELECT count(*) FROM pg_catalog.pg_stat_activity "
        "WHERE pid<>pg_catalog.pg_backend_pid() AND backend_type='client backend'"
    ).fetchone()[0]


def _set_migration_database_admission(conn, allow_connections):
    """Toggle logins through a short maintenance-database session."""
    if type(allow_connections) is not bool:
        fail("migration_database_admission_invalid")
    try:
        conn.rollback()
        admin_dsn = make_conninfo(conn.info.dsn, dbname="template1")
        admin_conn = psycopg.connect(admin_dsn, autocommit=True)
    except Exception:
        fail("migration_database_admission_connect_failed")
    try:
        admin_conn.execute(
            "ALTER DATABASE postgres WITH ALLOW_CONNECTIONS "
            + ("true" if allow_connections else "false")
        )
    except Exception:
        fail("migration_database_admission_change_failed")
    finally:
        admin_conn.close()


def _write_migration_admission(root, value, *, create):
    """Durably record source/target database admission state for crash recovery."""
    path = root / "migration-admission.json"
    if not create:
        current = parse_json(read_private(path, limit=16 * 1024))
        immutable = {key: item for key, item in value.items() if key != "state"}
        prior = {key: item for key, item in current.items() if key != "state"}
        if (
            prior != immutable
            or current.get("state") != "closing"
            or value.get("state") != "closed"
        ):
            fail("migration_admission_state_invalid")
    temp = root / (".migration-admission-" + uuid4().hex)
    try:
        write_new(temp, value, limit=16 * 1024)
        if create:
            os.link(temp, path, follow_symlinks=False)
        else:
            os.replace(temp, path)
        dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except FileExistsError:
        fail("migration_admission_already_pending")
    except OSError:
        fail("migration_admission_durability_unknown")
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            fail("migration_admission_durability_unknown")


@contextmanager
def _migration_writer_barrier(source_conn, target_conn, source_root, admission):
    """Block new logins, record crash recovery state, and leave both DBs closed."""
    connections = (source_conn, target_conn)
    _write_migration_admission(source_root, admission, create=True)
    for conn in connections:
        try:
            conn.rollback()
        except Exception:
            fail("migration_database_transaction_reset_failed")
    for conn in connections:
        try:
            if _migration_client_count(conn) != 0:
                fail("migration_database_clients_present")
        except LocalError:
            raise
        except Exception:
            fail("migration_database_client_check_failed")

    blocked = []
    try:
        for conn in connections:
            # Track before the ALTER so finally also repairs an uncertain result.
            blocked.append(conn)
            _set_migration_database_admission(conn, False)
        for conn in connections:
            try:
                if _migration_client_count(conn) != 0:
                    fail("migration_database_clients_present")
            except LocalError:
                raise
            except Exception:
                fail("migration_database_client_check_failed")
        for conn in connections:
            conn.rollback()
        _write_migration_admission(
            source_root,
            {**admission, "state": "closed"},
            create=False,
        )
        yield
    finally:
        for conn in blocked:
            try:
                conn.rollback()
            except Exception:
                fail("migration_database_transaction_reset_failed")


def _migration_admission_marker(root, identity):
    marker = parse_json(read_private(root / "migration-admission.json", limit=16 * 1024))
    if type(marker) is not dict:
        fail("migration_admission_state_invalid")
    expected = {key: value for key, value in identity.items() if key != "state"}
    actual = {key: value for key, value in marker.items() if key != "state"}
    if actual != expected or marker.get("state") not in {
        "closing",
        "closed",
        "opening",
    }:
        fail("migration_admission_state_invalid")
    return marker


def _transition_migration_admission(root, identity, expected_state, next_state):
    transitions = {("closed", "opening"), ("opening", "closing"), ("closing", "closed")}
    if (expected_state, next_state) not in transitions:
        fail("migration_admission_state_invalid")
    current = _migration_admission_marker(root, identity)
    if current["state"] != expected_state:
        fail("migration_admission_recovery_required")
    value = {**identity, "state": next_state}
    temp = root / (".migration-admission-" + uuid4().hex)
    try:
        write_new(temp, value, limit=16 * 1024)
        os.replace(temp, root / "migration-admission.json")
        dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        fail("migration_admission_durability_unknown")
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            fail("migration_admission_durability_unknown")
    marker_bytes = read_private(root / "migration-admission.json", limit=16 * 1024)
    return hashlib.sha256(marker_bytes).hexdigest()


def _assert_migration_receipt_update_clear(root):
    path = root / "migration-state-update.json"
    try:
        path.lstat()
    except FileNotFoundError:
        return
    except OSError:
        fail("migration_receipt_recovery_required")
    fail("migration_receipt_recovery_required")


def _sync_migration_config_digest(
    root,
    receipt,
    digest,
    allowed_current,
    *,
    allowed_system_ids=None,
    desired_system_id=None,
    required_restore_hold=True,
):
    target_config = parse_json(read_private(root / "local.json"))
    current_system_id = target_config.get("system_id") if type(target_config) is dict else None
    allowed_system_ids = (
        {current_system_id} if allowed_system_ids is None else set(allowed_system_ids)
    )
    desired_system_id = current_system_id if desired_system_id is None else desired_system_id
    if (
        type(target_config) is not dict
        or set(target_config) != CONFIG_KEYS | {MIGRATION_CONFIG_KEY}
        or type(target_config.get("format")) is not int
        or target_config["format"] != FORMAT
        or target_config.get("root") != str(root)
        or type(target_config.get("uid")) is not int
        or target_config["uid"] != os.getuid()
        or type(target_config.get("ready")) is not bool
        or type(current_system_id) is not str
        or current_system_id not in allowed_system_ids
        or type(desired_system_id) is not str
        or (
            receipt["target_system_id"] is not None
            and desired_system_id != receipt["target_system_id"]
        )
        or target_config.get("restore_hold") is not required_restore_hold
        or target_config.get(MIGRATION_CONFIG_KEY) not in allowed_current
    ):
        fail("migration_receipt_config_mismatch")
    target_config["system_id"] = desired_system_id
    target_config[MIGRATION_CONFIG_KEY] = digest
    update_config(root, target_config)


def _remove_migration_receipt_update(root):
    path = root / "migration-state-update.json"
    try:
        read_private(path, limit=16 * 1024)
        path.unlink()
        dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        fail("migration_receipt_recovery_required")


def _resolve_migration_receipt_update(root):
    from vka_core.migration_receipt import read_receipt

    path = root / "migration-state-update.json"
    try:
        path.lstat()
    except FileNotFoundError:
        return read_receipt(root)
    except OSError:
        fail("migration_receipt_recovery_required")
    intent = parse_json(read_private(path, limit=16 * 1024))
    keys = {
        "format",
        "before_sha256",
        "after_sha256",
        "target_root",
        "target_device",
        "target_inode",
        "before_system_id",
        "after_system_id",
        "next_phase",
    }
    if (
        type(intent) is not dict
        or set(intent) != keys
        or intent["format"] != 1
        or intent["target_root"] != str(root)
        or not _valid_sha256(intent["before_sha256"])
        or not _valid_sha256(intent["after_sha256"])
        or type(intent["target_device"]) is not int
        or type(intent["target_inode"]) is not int
        or type(intent["before_system_id"]) is not str
        or type(intent["after_system_id"]) is not str
        or type(intent["next_phase"]) is not str
    ):
        fail("migration_receipt_recovery_required")
    info = root.stat()
    if (info.st_dev, info.st_ino) != (intent["target_device"], intent["target_inode"]):
        fail("migration_receipt_root_identity_mismatch")
    receipt, current_sha256 = read_receipt(root)
    target_config = parse_json(read_private(root / "local.json"))
    required_restore_hold = (
        target_config.get("restore_hold") if type(target_config) is dict else None
    )
    if required_restore_hold is False and not (
        receipt["phase"] == "activation_pending"
        and intent["next_phase"] == "activation_pending"
        and receipt["activation_intents"].get("target_restore_hold_cleared") is not None
        or receipt["phase"] == "activation_pending"
        and intent["next_phase"] == "activated"
        and receipt["activation_steps"].get("target_restore_hold_cleared") is True
        and receipt["activation_intents"].get("activated_phase_committed") is not None
        or receipt["phase"] == "activated"
        and receipt["activation_steps"]["target_restore_hold_cleared"]
    ):
        fail("migration_receipt_recovery_required")
    if required_restore_hold not in (True, False):
        fail("migration_receipt_recovery_required")
    if current_sha256 == intent["before_sha256"]:
        _sync_migration_config_digest(
            root,
            receipt,
            current_sha256,
            {intent["before_sha256"]},
            allowed_system_ids={intent["before_system_id"], intent["after_system_id"]},
            desired_system_id=intent["before_system_id"],
            required_restore_hold=required_restore_hold,
        )
    elif current_sha256 == intent["after_sha256"]:
        if receipt["phase"] != intent["next_phase"]:
            fail("migration_receipt_recovery_required")
        _sync_migration_config_digest(
            root,
            receipt,
            current_sha256,
            {intent["before_sha256"], intent["after_sha256"]},
            allowed_system_ids={intent["before_system_id"], intent["after_system_id"]},
            desired_system_id=intent["after_system_id"],
            required_restore_hold=required_restore_hold,
        )
    else:
        fail("migration_receipt_recovery_required")
    _remove_migration_receipt_update(root)
    return receipt, current_sha256


def _write_migration_receipt_and_config(root, receipt, expected_sha256):
    from vka_core.migration_receipt import (
        canonical_bytes,
        read_receipt,
        validate_receipt,
        write_receipt,
    )

    _assert_migration_receipt_update_clear(root)
    current, current_sha256 = read_receipt(root)
    if current_sha256 != expected_sha256:
        fail("migration_receipt_stale_write")
    target_config = parse_json(read_private(root / "local.json"))
    if (
        type(target_config) is not dict
        or set(target_config) != CONFIG_KEYS | {MIGRATION_CONFIG_KEY}
        or type(target_config.get("format")) is not int
        or target_config["format"] != FORMAT
        or type(target_config.get("uid")) is not int
        or target_config["uid"] != os.getuid()
        or type(target_config.get("ready")) is not bool
        or target_config.get("root") != str(root)
        or type(target_config.get("system_id")) is not str
        or target_config.get(MIGRATION_CONFIG_KEY) != expected_sha256
    ):
        fail("migration_receipt_config_mismatch")
    validated = validate_receipt(dict(receipt))
    restore_hold = target_config.get("restore_hold")
    manual_recovery_only = (
        restore_hold is False
        and current["phase"] == "activation_pending"
        and validated["phase"] == "activation_pending"
        and current["manual_recovery_required"] is False
        and validated["manual_recovery_required"] is True
        and all(
            current[key] == validated[key]
            for key in current
            if key != "manual_recovery_required"
        )
    )
    if restore_hold is not True and not (
        restore_hold is False
        and current["phase"] in {"activation_pending", "activated"}
        and validated["phase"] in {"activation_pending", "activated"}
        and validated["activation_steps"]["target_restore_hold_cleared"]
        and (
            validated["phase"] != "activated"
            or all(validated["activation_steps"].values())
        )
        or manual_recovery_only
    ):
        fail("migration_receipt_config_mismatch")
    before_system_id = target_config["system_id"]
    after_system_id = validated["target_system_id"] or before_system_id
    after_sha256 = hashlib.sha256(canonical_bytes(validated)).hexdigest()
    intent = {
        "format": 1,
        "before_sha256": expected_sha256,
        "after_sha256": after_sha256,
        "target_root": str(root),
        "target_device": root.stat().st_dev,
        "target_inode": root.stat().st_ino,
        "before_system_id": before_system_id,
        "after_system_id": after_system_id,
        "next_phase": validated["phase"],
    }
    marker = root / "migration-state-update.json"
    write_new(marker, intent, limit=16 * 1024)
    dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)
    actual_sha256 = write_receipt(root, validated, expected_sha256=expected_sha256)
    if actual_sha256 != after_sha256:
        fail("migration_receipt_digest_mismatch")
    _sync_migration_config_digest(
        root,
        validated,
        actual_sha256,
        {expected_sha256, actual_sha256},
        allowed_system_ids={before_system_id, after_system_id},
        desired_system_id=after_system_id,
        required_restore_hold=restore_hold,
    )
    _remove_migration_receipt_update(root)
    return actual_sha256


def _migration_receipt_digest(root):
    from vka_core.migration_receipt import read_receipt

    return read_receipt(root)[1]


def _migration_maintenance_dsn(root, *, port=5432):
    return make_conninfo(
        host=str(Path(root) / "socket"),
        port=port,
        user="vka_local",
        dbname="template1",
        passfile="/dev/null",
        connect_timeout=3,
    )


def _set_root_database_admission(root, allow_connections, *, port=5432):
    if type(allow_connections) is not bool:
        fail("migration_database_admission_invalid")
    try:
        with psycopg.connect(
            _migration_maintenance_dsn(root, port=port),
            autocommit=True,
            options="-c search_path=pg_catalog -c statement_timeout=3000 -c lock_timeout=3000",
        ) as conn:
            conn.execute(
                "ALTER DATABASE postgres WITH ALLOW_CONNECTIONS "
                + ("true" if allow_connections else "false")
            )
            rows = conn.execute(
                "SELECT datallowconn FROM pg_catalog.pg_database WHERE datname='postgres'"
            ).fetchall()
    except Exception:
        fail("migration_database_admission_change_failed")
    if rows != [(allow_connections,)]:
        fail("migration_database_admission_change_failed")


def _root_database_admission(root, *, port=5432):
    try:
        with psycopg.connect(
            _migration_maintenance_dsn(root, port=port),
            autocommit=True,
            options="-c search_path=pg_catalog -c statement_timeout=3000 -c lock_timeout=3000",
        ) as conn:
            rows = conn.execute(
                "SELECT datallowconn FROM pg_catalog.pg_database WHERE datname='postgres'"
            ).fetchall()
    except Exception:
        fail("migration_database_admission_unavailable")
    if len(rows) != 1 or len(rows[0]) != 1 or type(rows[0][0]) is not bool:
        fail("migration_database_admission_unavailable")
    return rows[0][0]


@contextmanager
def _closed_migration_connections(
    source_root, target_root, source_spec, target_spec, identity
):
    """Open existing verifier sessions, then keep both application DBs closed."""
    source_conn = target_conn = None
    _transition_migration_admission(source_root, identity, "closed", "opening")
    try:
        source_port = source_spec.get("runtime_port", 5432)
        target_port = target_spec.get("runtime_port", 5432)
        _set_root_database_admission(source_root, True, port=source_port)
        _set_root_database_admission(target_root, True, port=target_port)
        source_conn = _source_connect(source_spec, migration_snapshot=True)
        target_conn = migration_connect(target_root, port=target_port)
        _transition_migration_admission(source_root, identity, "opening", "closing")
        _set_root_database_admission(source_root, False, port=source_port)
        _set_root_database_admission(target_root, False, port=target_port)
        for root, port, conn in (
            (source_root, source_port, source_conn),
            (target_root, target_port, target_conn),
        ):
            if _migration_client_count(conn) != 0 or _root_database_admission(root, port=port):
                fail("migration_database_clients_present")
        _transition_migration_admission(source_root, identity, "closing", "closed")
        source_conn.rollback()
        target_conn.rollback()
        yield source_conn, target_conn
    except BaseException:
        try:
            marker = _migration_admission_marker(source_root, identity)
            if marker["state"] == "opening":
                _transition_migration_admission(source_root, identity, "opening", "closing")
            marker = _migration_admission_marker(source_root, identity)
            if marker["state"] == "closing":
                _set_root_database_admission(source_root, False, port=source_port)
                _set_root_database_admission(target_root, False, port=target_port)
                if source_conn is not None and _migration_client_count(source_conn) != 0:
                    fail("migration_database_clients_present")
                if target_conn is not None and _migration_client_count(target_conn) != 0:
                    fail("migration_database_clients_present")
                source_open = _root_database_admission(source_root, port=source_port)
                target_open = _root_database_admission(target_root, port=target_port)
                if source_open or target_open:
                    fail("migration_database_admission_change_failed")
                _transition_migration_admission(source_root, identity, "closing", "closed")
        except BaseException:
            fail("migration_admission_recovery_required")
        raise
    finally:
        if source_conn is not None:
            source_conn.close()
        if target_conn is not None:
            target_conn.close()


@contextmanager
def _migration_postgres_servers(
    source_spec, source_config, target_spec, target_config, ownership=None
):
    """Start only the two identity-checked PostgreSQL clusters and always stop them."""
    ownership = [] if ownership is None else ownership
    source_root, target_root = Path(source_spec["root"]), Path(target_config["root"])
    _source_validate_postgres(source_spec, source_config["pg_config"])
    _source_validate_postgres(target_spec, target_config["pg_config"])
    assert_source_runtime_stopped(
        source_spec, source_config["api_port"], source_config["redis_bin"]
    )
    assert_source_runtime_stopped(
        target_spec, target_config["api_port"], target_config["redis_bin"]
    )
    try:
        with defer_signals():
            source_entry = _prepare_migration_postgres(ownership, source_spec)
            _launch_migration_postgres(source_entry)
            with _wait_migration_postgres(
                source_entry,
                lambda: psycopg.connect(
                    _migration_maintenance_dsn(
                        source_root, port=source_entry["runtime_port"]
                    )
                ),
            ):
                pass
            target_entry = _prepare_migration_postgres(ownership, target_spec)
            _launch_migration_postgres(target_entry)
            with _wait_migration_postgres(
                target_entry,
                lambda: psycopg.connect(
                    _migration_maintenance_dsn(
                        target_root, port=target_entry["runtime_port"]
                    )
                ),
            ):
                pass
        for entry, expected_system_id in (
            (source_entry, source_spec["system_id"]),
            (target_entry, target_config["system_id"]),
        ):
            with psycopg.connect(
                _migration_maintenance_dsn(
                    entry["spec"]["root"], port=entry["runtime_port"]
                ),
                options="-c search_path=pg_catalog -c statement_timeout=3000",
            ) as conn:
                actual = str(
                    conn.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0]
                )
            if actual != expected_system_id or _root_database_admission(
                entry["spec"]["root"], port=entry["runtime_port"]
            ):
                fail("migration_database_identity_mismatch")
        yield source_entry["spec"], target_entry["spec"]
    finally:
        _cleanup_migration_postgres_interrupt_safe(ownership)


def _migration_postmaster_opts_line(entry, port, *, escape_shell):
    spec = entry["spec"]
    postgres = _source_binary(spec, "postgres")
    expected_binary = str(Path(postgres).resolve())
    args = ("-D", str(spec["pgdata"]), "-c", f"port={port}")
    if any("\n" in value or "\r" in value for value in (expected_binary, *args)):
        fail("migration_postgres_restart_options_invalid")

    # PostgreSQL 17 writes my_exec_path verbatim, followed by each argv item
    # in double quotes. shlex.split() cannot recover an executable path with
    # spaces because that first field is intentionally unquoted.
    if not escape_shell:
        return os.fsencode(expected_binary) + b" " + b" ".join(
            b'"' + os.fsencode(value) + b'"' for value in args
        ) + b"\n"

    def pg_ctl_shell_escape(value):
        return (
            value.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("$", "\\$")
            .replace("`", "\\`")
        )

    return os.fsencode(pg_ctl_shell_escape(expected_binary)) + b" " + b" ".join(
        b'"' + os.fsencode(pg_ctl_shell_escape(value)) + b'"' for value in args
    ) + b"\n"


def _sanitize_migration_postmaster_opts(entry):
    """Use an isolated restart port while another PG instance can be substituted."""
    spec = entry["spec"]
    options_path = Path(spec["pgdata"]) / "postmaster.opts"
    raw = read_private(options_path, limit=16 * 1024)
    expected_original = _migration_postmaster_opts_line(
        entry, entry["runtime_port"], escape_shell=False
    )
    if raw != expected_original:
        fail("migration_postgres_restart_options_invalid")

    safe_options = _migration_postmaster_opts_line(
        entry, entry["restart_port"], escape_shell=True
    )
    entry["temporary_restart_options"] = safe_options
    entry["restart_options_sanitized"] = True
    _write_private_bytes(options_path, safe_options)


def _prepare_migration_postmaster_opts(entry):
    """Snapshot restart options, then install a safe sentinel before startup."""
    spec = entry["spec"]
    options_path = Path(spec["pgdata"]) / "postmaster.opts"
    previous = _read_optional_private(options_path, limit=16 * 1024)

    safe_options = _migration_postmaster_opts_line(
        entry, entry["restart_port"], escape_shell=True
    )
    entry["previous_postmaster_options"] = previous
    entry["temporary_restart_options"] = safe_options
    # Record recovery intent before publishing the sentinel. The atomic write
    # can report an fsync error after the replacement has already happened.
    entry["postmaster_opts_pending"] = True
    _write_private_bytes(options_path, safe_options)


def _migration_postmaster_opts_ready(entry):
    """Wait until PostgreSQL replaces the pre-start restart sentinel."""
    spec = entry["spec"]
    options_path = Path(spec["pgdata"]) / "postmaster.opts"
    try:
        raw = read_private(options_path, limit=16 * 1024)
    except FileNotFoundError:
        return False
    expected = _migration_postmaster_opts_line(
        entry, entry["runtime_port"], escape_shell=False
    )
    return raw == expected


def _restore_migration_postmaster_opts(entry):
    """Remove the per-run port after verified shutdown so normal restart works."""
    if entry.get("started") is not True and entry.get("postmaster_opts_pending") is not True:
        return
    spec = entry["spec"]
    options_path = Path(spec["pgdata"]) / "postmaster.opts"
    temporary_options = entry.get("temporary_restart_options")

    if entry.get("started") is not True:
        # A failed spawn must leave a pre-existing PostgreSQL restart file
        # byte-for-byte intact (or restore its original absence).
        previous = entry.get("previous_postmaster_options")
        try:
            raw = read_private(options_path, limit=16 * 1024)
        except FileNotFoundError:
            raw = None
        if previous is None and raw is None:
            _fsync_migration_postmaster_opts_dir(options_path)
            entry["postmaster_opts_pending"] = False
            return
        if raw not in (previous, temporary_options):
            fail("migration_postgres_restart_options_invalid")
        if previous is None:
            _remove_migration_postmaster_opts(options_path, temporary_options)
        else:
            # Rewrite even when the bytes already match: a prior atomic
            # replacement may have published them but failed its directory fsync.
            _write_private_bytes(options_path, previous)
        entry["postmaster_opts_pending"] = False
        return

    stable_port = int(_SOURCE_PG_SETTINGS["port"])
    stable_options = _migration_postmaster_opts_line(
        entry, stable_port, escape_shell=True
    )
    try:
        raw = read_private(options_path, limit=16 * 1024)
    except FileNotFoundError:
        _write_private_bytes(options_path, stable_options)
        return
    allowed_options = {
        _migration_postmaster_opts_line(entry, entry["runtime_port"], escape_shell=False),
        _migration_postmaster_opts_line(entry, entry["restart_port"], escape_shell=False),
        stable_options,
        _migration_postmaster_opts_line(entry, stable_port, escape_shell=False),
    }
    if isinstance(temporary_options, bytes):
        allowed_options.add(temporary_options)
    if raw not in allowed_options:
        fail("migration_postgres_restart_options_invalid")
    if raw != stable_options:
        _write_private_bytes(options_path, stable_options)


def _fsync_migration_postmaster_opts_dir(path):
    """Confirm a private postmaster.opts directory state is durable."""
    parent = private(Path(path).parent, directory=True)
    try:
        dir_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        fail("migration_activation_durability_unknown")


def _remove_migration_postmaster_opts(path, expected):
    """Remove only our private sentinel and persist the directory update."""
    path = Path(path)
    parent = private(path.parent, directory=True)
    try:
        dir_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        fail("migration_activation_durability_unknown")
    try:
        try:
            fd = os.open(
                path.name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=dir_fd,
            )
        except FileNotFoundError:
            try:
                os.fsync(dir_fd)
            except OSError:
                fail("migration_activation_durability_unknown")
            return
        except OSError:
            fail("migration_postgres_restart_options_invalid")
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600
                or stream.read(16 * 1024 + 1) != expected
            ):
                fail("migration_postgres_restart_options_invalid")
        try:
            os.unlink(path.name, dir_fd=dir_fd)
            os.fsync(dir_fd)
        except OSError:
            fail("migration_activation_durability_unknown")
    finally:
        os.close(dir_fd)


def _allocate_migration_postgres_port(spec, *, excluded=()):
    socket_dir = private(Path(spec["socket_dir"]), directory=True)
    excluded = set(excluded)
    for _attempt in range(32):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
        except OSError:
            fail("migration_postgres_port_unavailable")
        if port < 1024 or port in excluded:
            continue
        if any(
            path.exists() or path.is_symlink()
            for path in (
                socket_dir / f".s.PGSQL.{port}",
                socket_dir / f".s.PGSQL.{port}.lock",
            )
        ):
            continue
        return port
    fail("migration_postgres_port_unavailable")


def _prepare_migration_postgres(ownership, spec):
    runtime_spec = dict(spec)
    runtime_spec["runtime_port"] = _allocate_migration_postgres_port(runtime_spec)
    runtime_spec["restart_port"] = _allocate_migration_postgres_port(
        runtime_spec, excluded=(runtime_spec["runtime_port"],)
    )
    entry = {
        "spec": runtime_spec,
        "runtime_port": runtime_spec["runtime_port"],
        "restart_port": runtime_spec["restart_port"],
        "started": False,
        "identity": None,
        "process": None,
    }
    ownership.append(entry)
    return entry


def _launch_migration_postgres(entry):
    """Start a foreground PostgreSQL child and register its handle immediately."""
    from vka_core.local_postgres_process import OwnedPostgres, PostgresProcessError

    spec = entry["spec"]
    log_path = private(Path(spec["root"]) / "postgres.log")
    flags = os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        log_fd = os.open(log_path, flags)
    except OSError:
        fail("migration_postgres_log_unavailable")
    try:
        info = os.fstat(log_fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            fail("private_owned_path_required")
        _prepare_migration_postmaster_opts(entry)
        process = OwnedPostgres.start(
            [
                _source_binary(spec, "postgres"),
                "-D",
                spec["pgdata"],
                "-c",
                f"port={entry['runtime_port']}",
            ],
            env=clean_env(),
            cwd=spec["root"],
            log_fd=log_fd,
        )
        entry["process"] = process
        entry["started"] = True
    except PostgresProcessError as exc:
        fail(str(exc))
    finally:
        try:
            os.close(log_fd)
        except OSError:
            pass


def _wait_migration_postgres(entry, connect, *, timeout=40):
    """Wait for the owned PID file and a real SQL connection without reaping."""
    from vka_core.local_postgres_process import PostgresProcessError

    process = entry["process"]
    if process is None:
        fail("migration_postgres_start_failed")
    deadline = time.monotonic() + timeout
    while True:
        try:
            if process.exited_unreaped():
                fail("migration_postgres_start_failed")
        except PostgresProcessError as exc:
            fail(str(exc))
        try:
            pid = _migration_postmaster_pid(entry)
        except FileNotFoundError:
            pid = None
        if pid is not None:
            if pid != process.pid:
                fail("migration_postgres_identity_unverified")
            if not entry.get("restart_options_sanitized"):
                if not _migration_postmaster_opts_ready(entry):
                    if time.monotonic() >= deadline:
                        fail("migration_postgres_restart_options_invalid")
                    time.sleep(0.1)
                    continue
                _sanitize_migration_postmaster_opts(entry)
                entry["restart_options_sanitized"] = True
            if entry["identity"] is None:
                _record_migration_postgres(entry)
            try:
                conn = connect()
            except psycopg.Error:
                conn = None
            if conn is not None:
                try:
                    if process.exited_unreaped():
                        fail("migration_postgres_start_failed")
                    if _migration_postmaster_pid(entry) != process.pid:
                        fail("migration_postgres_identity_unverified")
                    return conn
                except BaseException:
                    conn.close()
                    raise
        if time.monotonic() >= deadline:
            fail("migration_postgres_start_timeout")
        time.sleep(0.1)


def _migration_postmaster_pid(entry):
    """Return the owned PID, waiting through PostgreSQL's short file-write gap."""
    spec = entry["spec"]
    raw = read_private(Path(spec["pgdata"]) / "postmaster.pid", 4096)
    if not raw:
        return None
    lines = raw.splitlines(keepends=True)
    if not lines or not lines[0].endswith(b"\n"):
        return None
    try:
        pid = int(lines[0].rstrip(b"\r\n").decode("ascii"))
    except (ValueError, UnicodeDecodeError):
        fail("postgres_pid_invalid")
    if pid != entry["process"].pid:
        fail("migration_postgres_identity_unverified")
    if len(lines) <= 3 or not lines[3].endswith(b"\n"):
        return None
    try:
        port = int(lines[3].rstrip(b"\r\n").decode("ascii"))
    except (ValueError, UnicodeDecodeError):
        fail("postgres_pid_invalid")
    if port != entry["runtime_port"]:
        fail("migration_postgres_identity_unverified")
    return pid


def _record_migration_postgres(entry):
    """Capture audit identity after the direct child owns the PG PID file."""
    from vka_core import local_process_probe

    process = entry["process"]
    if entry["started"] is not True or process is None:
        fail("migration_postgres_identity_unverified")
    spec = entry["spec"]

    if not (Path(spec["pgdata"]) / "postmaster.pid").exists():
        fail("migration_postgres_identity_unverified")
    try:
        pid = _postmaster_pid(Path(spec["root"]))
        if pid != process.pid:
            fail("migration_postgres_identity_unverified")
        record = local_process_probe.identity(pid)
        argv = local_process_probe.process_argv(record["pid"])
        if (
            Path(record["exe_path"]).resolve() != Path(_source_binary(spec, "postgres")).resolve()
            or argv[1:3] != ["-D", spec["pgdata"]]
        ):
            fail("migration_postgres_identity_unverified")
        _source_system_id(spec)
    except local_process_probe.ProcessProbeError:
        fail("migration_postgres_identity_unverified")
    entry["identity"] = record


def _cleanup_migration_postgres(ownership):
    """Signal/reap only retained children, then independently verify clusters."""

    with defer_signals():
        stop_failed = False
        for entry in reversed(ownership):
            process = entry["process"]
            if process is None:
                continue
            try:
                _stop_owned_migration_postgres(entry, timeout=90)
            except Exception:
                stop_failed = True
        for entry in ownership:
            spec = entry["spec"]
            try:
                _source_status_stopped(spec)
                _source_socket_clean(spec)
                _source_system_id(spec)
                if (Path(spec["pgdata"]) / "postmaster.pid").exists():
                    stop_failed = True
            except Exception:
                stop_failed = True
        if stop_failed:
            fail("migration_postgres_stop_unverified")
        for entry in ownership:
            try:
                _restore_migration_postmaster_opts(entry)
            except Exception:
                stop_failed = True
        if stop_failed:
            fail("migration_postgres_stop_unverified")
    try:
        from vka_core.local_postgres_process import OwnedPostgres

        OwnedPostgres.restore_child_wait_semantics()
    except Exception:
        fail("migration_postgres_stop_unverified")


def _cleanup_migration_postgres_interrupt_safe(ownership):
    """Finish and verify owned-child cleanup before re-delivering cancellation."""
    try:
        completed = False
        with defer_signals():
            _cleanup_migration_postgres(ownership)
            completed = True
    except (KeyboardInterrupt, MigrationDeadlineExceeded) as cancellation:
        if not locals().get("completed", False):
            while True:
                completed = False
                try:
                    with defer_signals():
                        _cleanup_migration_postgres(ownership)
                        completed = True
                    break
                except (KeyboardInterrupt, MigrationDeadlineExceeded):
                    if completed:
                        break
        raise cancellation


def _stop_owned_migration_postgres(entry, *, timeout=90):
    process = entry["process"]
    if process is None:
        return None
    return process.stop(timeout=timeout)


@contextmanager
def _migration_wall_deadline(seconds=1800):
    if type(seconds) is not int or seconds < 1:
        fail("migration_deadline_invalid")
    previous = signal.getsignal(signal.SIGALRM)

    def expired(_signum, _frame):
        raise MigrationDeadlineExceeded("migration_deadline_exceeded")

    signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


@contextmanager
def _migration_root_reservation(root):
    """Keep the total deadline pending until the reserved root has an identity."""
    previous_mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGALRM})
    try:
        root.mkdir(mode=0o700)
        yield root.stat()
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask)


def _held_migration_target_config(root, receipt, receipt_sha256):
    root = private(root, directory=True)
    info = root.stat()
    if (info.st_dev, info.st_ino) != (receipt["target_device"], receipt["target_inode"]):
        fail("migration_receipt_root_identity_mismatch")
    config_bytes = read_private(root / "local.json")
    value = parse_json(config_bytes)
    if (
        type(value) is not dict
        or set(value) != CONFIG_KEYS | {MIGRATION_CONFIG_KEY}
        or type(value.get("format")) is not int
        or value["format"] != FORMAT
        or type(value.get("uid")) is not int
        or value["uid"] != os.getuid()
        or value.get("root") != str(root)
        or value.get("ready") is not True
        or value.get("restore_hold") is not True
        or value.get("system_id") != receipt["target_system_id"]
        or value.get(MIGRATION_CONFIG_KEY) != receipt_sha256
    ):
        fail("migration_target_config_rejected")
    for key in ("pg_bin", "redis_bin", "web_dist", "model_root", "assets"):
        absolute(value[key])
    if pg_configuration(root) != value["pg_config"]:
        fail("postgres_config_changed")
    return value


def _migration_recovery_target_config(root, receipt, *, allow_stale_receipt_digest=False):
    root = private(root, directory=True)
    info = root.stat()
    if (info.st_dev, info.st_ino) != (receipt["target_device"], receipt["target_inode"]):
        fail("migration_receipt_root_identity_mismatch")
    value = parse_json(read_private(root / "local.json"))
    digest = value.get(MIGRATION_CONFIG_KEY) if type(value) is dict else None
    if (
        type(value) is not dict
        or set(value) != CONFIG_KEYS | {MIGRATION_CONFIG_KEY}
        or type(value.get("format")) is not int
        or value["format"] != FORMAT
        or type(value.get("uid")) is not int
        or value["uid"] != os.getuid()
        or value.get("root") != str(root)
        or type(value.get("ready")) is not bool
        or (receipt["phase"] != "requested" and value.get("ready") is not True)
        or value.get("restore_hold") is not True
        or value.get("system_id")
        != (receipt["target_system_id"] or "0")
        or not _valid_sha256(digest)
    ):
        fail("migration_target_config_rejected")
    if not allow_stale_receipt_digest and digest != _migration_receipt_digest(root):
        fail("migration_receipt_config_mismatch")
    for key in ("pg_bin", "redis_bin", "web_dist", "model_root", "assets"):
        absolute(value[key])
    if receipt["target_system_id"] is not None or value["pg_config"]:
        if pg_configuration(root) != value["pg_config"]:
            fail("postgres_config_changed")
    elif type(value["pg_config"]) is not dict:
        fail("postgres_config_changed")
    return value


def _assert_uninitialized_migration_target(root, receipt):
    """Accept only the pristine reservation left before local.json/PG creation."""
    root = private(root, directory=True)
    info = root.stat()
    if (info.st_dev, info.st_ino) != (receipt["target_device"], receipt["target_inode"]):
        fail("migration_receipt_root_identity_mismatch")

    allowed_files = {"lifecycle.lock", "migration-state.json"}
    allowed_dirs = {"socket", "redis", "runs"}
    names = set()
    for entry in root.iterdir():
        names.add(entry.name)
        if entry.name in allowed_files:
            private(entry)
        elif entry.name in allowed_dirs:
            private(entry, directory=True)
            if any(entry.iterdir()):
                fail("migration_target_reservation_changed")
        else:
            # In particular, pgdata, postgres.log, api-token and local.json
            # prove this is not the initial pre-configuration crash window.
            fail("migration_target_reservation_changed")
    if not {"lifecycle.lock", "migration-state.json"} <= names:
        fail("migration_target_reservation_changed")


def _migration_pg_control(spec, *args, timeout=90):
    return run_command(
        [_source_binary(spec, "pg_ctl"), "-D", spec["pgdata"], *args], timeout=timeout
    )


def _migration_pg_running(spec):
    try:
        result = subprocess.run(
            [_source_binary(spec, "pg_ctl"), "-D", spec["pgdata"], "status"],
            env=clean_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
            check=False,
        )
    except Exception:
        fail("migration_postgres_status_unverified")
    pid_path = Path(spec["pgdata"]) / "postmaster.pid"
    if result.returncode == 3:
        try:
            pid_path.lstat()
        except FileNotFoundError:
            return False
        except OSError:
            fail("migration_postgres_status_unverified")
        fail("migration_postgres_status_unverified")
    if result.returncode != 0:
        fail("migration_postgres_status_unverified")
    output = result.stdout.decode("utf-8", errors="replace") + result.stderr.decode(
        "utf-8", errors="replace"
    )
    match = re.search(r"server is running \(PID:\s*(\d+)\)", output)
    if match is None:
        fail("migration_postgres_status_unverified")
    pid = int(match.group(1))
    try:
        pid_raw = read_private(pid_path, limit=16 * 1024).decode("ascii").splitlines()
        process = subprocess.run(
            ["ps", "-p", str(pid), "-o", "uid=,command="],
            env=clean_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
            check=False,
        )
        from vka_core import local_process_probe

        owner, _command = process.stdout.decode("utf-8", errors="strict").strip().split(None, 1)
        argv = local_process_probe.process_argv(pid)
    except Exception:
        fail("migration_postgres_identity_unverified")
    expected_binary = Path(_source_binary(spec, "postgres")).resolve()
    if (
        not pid_raw
        or pid_raw[0] != str(pid)
        or process.returncode != 0
        or owner != str(os.getuid())
        or not argv
        or Path(argv[0]).resolve() != expected_binary
        or argv[1:3] != ["-D", spec["pgdata"]]
    ):
        fail("migration_postgres_identity_unverified")
    _source_system_id(spec)
    return True


def _stop_migration_postgres(spec):
    if not _migration_pg_running(spec):
        return
    with defer_signals():
        _migration_pg_control(spec, "-m", "fast", "-w", "stop", timeout=90)
    _source_status_stopped(spec)
    if (Path(spec["pgdata"]) / "postmaster.pid").exists():
        fail("migration_postgres_stop_unverified")
    _source_socket_clean(spec)
    _source_system_id(spec)


def _force_migration_database_closed(spec, pg_config):
    """Close postgres DB admission through template1, then stop this verified root."""
    _stop_migration_postgres(spec)
    _source_validate_postgres(spec, pg_config)
    attempted_start = False
    try:
        attempted_start = True
        with defer_signals():
            _migration_pg_control(
                spec,
                "-l",
                str(Path(spec["root"]) / "postgres.log"),
                "-w",
                "start",
                timeout=90,
            )
        with psycopg.connect(
            _migration_maintenance_dsn(spec["root"]),
            autocommit=True,
            options="-c search_path=pg_catalog -c statement_timeout=5000 -c lock_timeout=3000",
        ) as conn:
            actual_system_id = str(
                conn.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0]
            )
            if actual_system_id != spec["system_id"]:
                fail("migration_database_identity_mismatch")
            conn.execute("ALTER DATABASE postgres WITH ALLOW_CONNECTIONS false")
            rows = conn.execute(
                "SELECT datallowconn FROM pg_catalog.pg_database WHERE datname='postgres'"
            ).fetchall()
            clients = conn.execute(
                "SELECT count(*) FROM pg_catalog.pg_stat_activity "
                "WHERE datname='postgres' AND pid<>pg_catalog.pg_backend_pid() "
                "AND backend_type='client backend'"
            ).fetchone()[0]
            if rows != [(False,)] or clients != 0:
                fail("migration_database_clients_present")
    finally:
        if attempted_start and (Path(spec["pgdata"]) / "postmaster.pid").exists():
            if _migration_pg_running(spec):
                with defer_signals():
                    _migration_pg_control(spec, "-m", "fast", "-w", "stop", timeout=90)
            _source_status_stopped(spec)
            if (Path(spec["pgdata"]) / "postmaster.pid").exists():
                fail("migration_postgres_stop_unverified")
            _source_socket_clean(spec)
            _source_system_id(spec)


def _prepare_migration_recovery_marker(source_root, identity):
    path = source_root / "migration-admission.json"
    try:
        path.lstat()
    except FileNotFoundError:
        _write_migration_admission(
            source_root, {**identity, "state": "closing"}, create=True
        )
        return "closing"
    except OSError:
        fail("migration_admission_recovery_required")
    marker = _migration_admission_marker(source_root, identity)
    if marker["state"] == "opening":
        _transition_migration_admission(source_root, identity, "opening", "closing")
        return "closing"
    return marker["state"]


def _finish_migration_recovery_marker(source_root, identity, state):
    if state == "closing":
        _transition_migration_admission(source_root, identity, "closing", "closed")
    elif state != "closed":
        fail("migration_admission_recovery_required")


def migrate_recover(args):
    """Close a crashed SQL006 migration or repair a verified receipt pointer."""
    from vka_core.migration_receipt import assert_root_identity, read_receipt, write_receipt
    from vka_core.schema_upgrade import source_profile_sha256

    target_root = absolute(args.root)
    receipt, initial_digest = read_receipt(target_root)
    if (
        not _valid_sha256(args.expected_receipt_sha256)
        or args.expected_receipt_sha256 != initial_digest
    ):
        fail("migration_receipt_stale_write")
    source_root = absolute(Path(receipt["source_root"]))
    if source_root == target_root:
        fail("migration_root_identity_conflict")

    with locked_roots(source_root, target_root):
        current, current_digest = read_receipt(target_root)
        if current_digest != initial_digest or current != receipt:
            fail("migration_receipt_stale_write")
        receipt, digest = _resolve_migration_receipt_update(target_root)
        _assert_migration_receipt_update_clear(target_root)
        assert_root_identity(receipt, "source", source_root)
        assert_root_identity(receipt, "target", target_root)
        if receipt["phase"] not in {"requested", "restored", "migrating", "verified"}:
            fail("migration_phase_rejected")
        if receipt["profile_sha256"] != source_profile_sha256():
            fail("migration_source_identity_mismatch")
        source_identity, source_config_sha256, source_config, source_spec, _ = (
            _source_binding_identity(source_root)
        )
        if (
            source_config_sha256 != receipt["source_config_sha256"]
            or source_identity.st_dev != receipt["source_device"]
            or source_identity.st_ino != receipt["source_inode"]
            or source_spec["system_id"] != receipt["source_system_id"]
        ):
            fail("migration_source_identity_mismatch")
        target_config_path = target_root / "local.json"
        if receipt["phase"] == "requested":
            try:
                target_config_path.lstat()
                target_config_exists = True
            except FileNotFoundError:
                target_config_exists = False
            except OSError:
                fail("migration_target_config_rejected")
            if not target_config_exists:
                if receipt["target_system_id"] is not None:
                    fail("migration_target_config_rejected")
                _assert_uninitialized_migration_target(target_root, receipt)
                _source_system_id(source_spec)
                marker_path = source_root / "migration-admission.json"
                try:
                    marker_path.lstat()
                except FileNotFoundError:
                    pass
                except OSError:
                    fail("migration_admission_recovery_required")
                else:
                    fail("migration_admission_recovery_required")
                failed = dict(
                    receipt,
                    phase="failed",
                    failure_reason="migration_interrupted_before_target_init",
                    failed_at=datetime.now(timezone.utc).isoformat(),
                    manual_recovery_required=True,
                )
                digest = write_receipt(target_root, failed, expected_sha256=digest)
                return {
                    "status": "migration_reservation_interruption_recovered",
                    "target_root": str(target_root),
                    "receipt_sha256": digest,
                    "new_target_required_for_retry": True,
                }

        target_config = _migration_recovery_target_config(
            target_root,
            receipt,
            allow_stale_receipt_digest=receipt["phase"] == "verified",
        )
        target_spec = {
            "root": str(target_root),
            "pgdata": str(target_root / "pgdata"),
            "socket_dir": str(target_root / "socket"),
            "pg_bin": target_config["pg_bin"],
            "system_id": receipt["target_system_id"],
        }
        target_data = Path(target_spec["pgdata"])
        target_initialized = (target_data / "PG_VERSION").is_file()
        if receipt["target_system_id"] is None and target_initialized:
            target_spec["system_id"] = _read_source_system_id(target_spec)
        elif receipt["target_system_id"] is not None:
            target_spec["system_id"] = receipt["target_system_id"]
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

        if receipt["phase"] == "requested":
            _source_system_id(source_spec)
            marker_path = source_root / "migration-admission.json"
            try:
                marker_path.lstat()
                marker_exists = True
            except FileNotFoundError:
                marker_exists = False
            except OSError:
                fail("migration_admission_recovery_required")

            if marker_exists:
                if target_spec["system_id"] is None:
                    fail("migration_admission_state_invalid")
                marker_state = _prepare_migration_recovery_marker(source_root, admission)
                _force_migration_database_closed(source_spec, source_config["pg_config"])
                _force_migration_database_closed(target_spec, target_config["pg_config"])
                _finish_migration_recovery_marker(source_root, admission, marker_state)
            else:
                _stop_migration_postgres(source_spec)
                if target_spec["system_id"] is not None:
                    _stop_migration_postgres(target_spec)
                    _source_system_id(target_spec)
                else:
                    if (target_data / "postmaster.pid").exists():
                        fail("migration_postgres_identity_unverified")
                    _source_socket_clean(target_spec)
            _source_system_id(source_spec)
            failed = dict(
                receipt,
                phase="failed",
                failure_reason="migration_interrupted_recovered",
                failed_at=datetime.now(timezone.utc).isoformat(),
                manual_recovery_required=True,
            )
            digest = _write_migration_receipt_and_config(target_root, failed, digest)
            return {
                "status": "migration_restore_interruption_recovered",
                "target_root": str(target_root),
                "admission_marker_sha256": (
                    sha_file(marker_path)["sha256"] if marker_exists else None
                ),
                "receipt_sha256": digest,
                "new_target_required_for_retry": True,
            }

        if receipt["phase"] == "restored":
            marker = _migration_admission_marker(source_root, admission)
            if marker["state"] != "closed":
                fail("migration_admission_recovery_required")
            _force_migration_database_closed(source_spec, source_config["pg_config"])
            _force_migration_database_closed(target_spec, target_config["pg_config"])
            if _migration_pg_running(source_spec) or _migration_pg_running(target_spec):
                fail("migration_postgres_stop_unverified")
            return {
                "status": "migration_not_started_retry_allowed",
                "target_root": str(target_root),
                "receipt_sha256": digest,
            }

        marker_state = _prepare_migration_recovery_marker(source_root, admission)
        if receipt["phase"] == "migrating":
            _force_migration_database_closed(
                source_spec, source_config["pg_config"]
            )
            _force_migration_database_closed(
                target_spec, target_config["pg_config"]
            )
            _finish_migration_recovery_marker(source_root, admission, marker_state)
            marker_digest = sha_file(source_root / "migration-admission.json")["sha256"]
            _migration_admission_marker(source_root, admission)
            if _migration_pg_running(source_spec) or _migration_pg_running(target_spec):
                fail("migration_postgres_stop_unverified")
            failed = dict(
                receipt,
                phase="failed",
                failure_reason="migration_interrupted_recovered",
                failed_at=datetime.now(timezone.utc).isoformat(),
                manual_recovery_required=True,
            )
            digest = _write_migration_receipt_and_config(target_root, failed, digest)
            return {
                "status": "migration_interruption_recovered",
                "target_root": str(target_root),
                "admission_marker_sha256": marker_digest,
                "receipt_sha256": digest,
                "new_target_required_for_retry": True,
            }

        _migration_admission_marker(source_root, admission)
        marker = parse_json(read_private(source_root / "migration-admission.json", limit=16 * 1024))
        if marker.get("state") != "closed":
            fail("migration_admission_recovery_required")
        _source_status_stopped(source_spec)
        _source_status_stopped(target_spec)
        _source_socket_clean(source_spec)
        _source_socket_clean(target_spec)
        _source_system_id(source_spec)
        _source_system_id(target_spec)
        report = _verify_migration_audit_report(target_root, receipt)
        if (
            report.get("database_admission", {}).get("marker_sha256")
            != sha_file(source_root / "migration-admission.json")["sha256"]
        ):
            fail("migration_audit_report_invalid")
        target_value = parse_json(read_private(target_root / "local.json"))
        previous_config_digest = target_value[MIGRATION_CONFIG_KEY]
        _sync_migration_config_digest(
            target_root, receipt, digest, {previous_config_digest, digest}
        )
        return {
            "status": "verified_migration_config_repaired",
            "target_root": str(target_root),
            "receipt_sha256": digest,
        }


@_migration_child_wait_scope
def migrate_sql006(args):
    """Apply SQL 006 to a restored held target and bind the exact audit receipt."""
    from vka_core.migration_catalog import migration_catalog_objects
    from vka_core.migration_receipt import assert_root_identity, read_receipt
    from vka_core.migration_relation_facts import verify_migration_relation_facts
    from vka_core.migration_rows import compare_migration_rows_after_sql006
    from vka_core.schema_upgrade import source_profile_sha256, verify_source_database
    from vka_core.vector_store import VectorRepository

    target_root = absolute(args.root)
    receipt, initial_sha256 = read_receipt(target_root)
    if (
        not _valid_sha256(args.expected_receipt_sha256)
        or args.expected_receipt_sha256 != initial_sha256
    ):
        fail("migration_receipt_stale_write")
    source_root = absolute(Path(receipt["source_root"]))
    if source_root == target_root:
        fail("migration_root_identity_conflict")
    started_at = time.monotonic()
    ownership = []
    receipt_sha256 = initial_sha256

    with locked_roots(source_root, target_root):
        current, current_sha256 = read_receipt(target_root)
        if current_sha256 != initial_sha256 or current != receipt:
            fail("migration_receipt_stale_write")
        _assert_migration_receipt_update_clear(target_root)
        assert_root_identity(receipt, "source", source_root)
        assert_root_identity(receipt, "target", target_root)
        if (
            receipt["phase"] != "restored"
            or receipt["manual_recovery_required"]
            or receipt["target_system_id"] is None
            or any(receipt["activation_steps"].values())
        ):
            fail("migration_phase_rejected")

        source_root_identity, source_config_sha256, source_config, source_spec, _ = (
            _source_binding_identity(source_root)
        )
        if (
            source_config_sha256 != receipt["source_config_sha256"]
            or source_root_identity.st_dev != receipt["source_device"]
            or source_root_identity.st_ino != receipt["source_inode"]
            or source_spec["system_id"] != receipt["source_system_id"]
            or receipt["profile_sha256"] != source_profile_sha256()
        ):
            fail("migration_source_identity_mismatch")
        target_config = _held_migration_target_config(target_root, receipt, initial_sha256)
        target_spec = {
            "root": str(target_root),
            "pgdata": str(target_root / "pgdata"),
            "socket_dir": str(target_root / "socket"),
            "pg_bin": target_config["pg_bin"],
            "system_id": receipt["target_system_id"],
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
        marker = _migration_admission_marker(source_root, admission)
        if marker["state"] != "closed":
            fail("migration_admission_recovery_required")
        marker_sha_before = hashlib.sha256(
            read_private(source_root / "migration-admission.json", limit=16 * 1024)
        ).hexdigest()

        try:
            receipt = dict(receipt, phase="migrating")
            receipt_sha256 = _write_migration_receipt_and_config(
                target_root, receipt, initial_sha256
            )
            target_config = parse_json(read_private(target_root / "local.json"))
            with _migration_wall_deadline(1800):
                with _migration_postgres_servers(
                    source_spec, source_config, target_spec, target_config, ownership
                ) as (runtime_source_spec, runtime_target_spec):
                    with _closed_migration_connections(
                        source_root,
                        target_root,
                        runtime_source_spec,
                        runtime_target_spec,
                        admission,
                    ) as (source_conn, target_conn):
                        source_conn.execute(
                            "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
                        )
                        verify_source_database(source_conn)
                        source_conn.rollback()
                        target_conn.execute(
                            "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
                        )
                        verify_source_database(target_conn)
                        before_catalog = migration_catalog_objects(target_conn)
                        target_conn.rollback()
                        migration_result = VectorRepository.migrate_sql006_on_connection(
                            target_conn
                        )
                        rows_report = compare_migration_rows_after_sql006(
                            source_conn, target_conn, before_catalog
                        )
                        source_conn.rollback()
                        target_conn.rollback()
                        target_conn.execute(
                            "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
                        )
                        facts_report = verify_migration_relation_facts(target_conn)
                        target_conn.rollback()
                        marker_after = _migration_admission_marker(source_root, admission)
                        if marker_after["state"] != "closed":
                            fail("migration_admission_recovery_required")
                        marker_sha256 = hashlib.sha256(
                            read_private(source_root / "migration-admission.json", limit=16 * 1024)
                        ).hexdigest()
                        if marker_sha256 != marker_sha_before:
                            fail("migration_admission_state_changed")

            _validate_source_unchanged(
                source_root,
                source_root_identity,
                source_config_sha256,
                source_spec,
                source_config["pg_config"],
            )
            _held_migration_target_config(target_root, receipt, receipt_sha256)

            billing_tables = [
                item for item in rows_report["tables"] if item["schema"] == "vka_billing"
            ]
            billing_projection_sha256 = hashlib.sha256(
                json.dumps(
                    billing_tables,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    allow_nan=False,
                ).encode("utf-8")
            ).hexdigest()
            checks = {
                "catalog": rows_report["catalog"]["status"] == "match",
                "rows": rows_report["status"] == "match",
                "sequences": rows_report["sequences"]["status"] == "match",
                "billing": rows_report["billing_unchanged"],
                "deletion": rows_report["deletion_unchanged"],
                "relation_facts": facts_report["status"] == "match",
            }
            audit_report = {
                "format": "vka-sql006-audit-v1",
                "status": "verified" if all(checks.values()) else "mismatch",
                "checked_at": datetime.now(timezone.utc).isoformat(),
                "elapsed_seconds": round(time.monotonic() - started_at, 3),
                "checks": checks,
                "database_admission": {
                    "marker_state": "closed",
                    "marker_sha256": marker_sha256,
                    "source_datallowconn": False,
                    "target_datallowconn": False,
                    "live_probe_database": "template1",
                    "dual_root_lifecycle_locks_held": True,
                },
                "migration": migration_result,
                "catalog": rows_report["catalog"],
                "rows": rows_report,
                "relation_facts": facts_report,
                "billing_projection_sha256": billing_projection_sha256,
                "source_removals_sha256": receipt["source_removals_sha256"],
                "privacy_projection_sha256": receipt["privacy_projection_sha256"],
                "backup_cleanup_sha256": receipt["backup_cleanup_sha256"],
            }
            audit_path = target_root / "migration-sql006-audit.json"
            _write_private_report(audit_path, audit_report, limit=16 * 1024**2)
            audit_sha256 = sha_file(audit_path, limit=16 * 1024**2)["sha256"]
            receipt, receipt_sha256 = read_receipt(target_root)
            verified = dict(
                receipt,
                phase="verified" if all(checks.values()) else "failed",
                billing_projection_sha256=billing_projection_sha256,
                audit_report_sha256=audit_sha256,
            )
            if not all(checks.values()):
                verified.update(
                    failure_reason="migration_postcheck_mismatch",
                    failed_at=datetime.now(timezone.utc).isoformat(),
                    manual_recovery_required=True,
                )
            receipt_sha256 = _write_migration_receipt_and_config(
                target_root, verified, receipt_sha256
            )
            if not all(checks.values()):
                fail("migration_postcheck_mismatch")
        except BaseException as exc:
            if ownership:
                try:
                    _cleanup_migration_postgres_interrupt_safe(ownership)
                except BaseException as cleanup_error:
                    _mark_migration_failed(target_root, None, cleanup_error)
                    raise
            _mark_migration_failed(target_root, None, exc)
            raise

    return {
        "status": "migration_sql006_verified",
        "target_root": str(target_root),
        "audit_report": str(target_root / "migration-sql006-audit.json"),
        "receipt_sha256": receipt_sha256,
    }


def _mark_migration_failed(root, expected_sha256, exc):
    from vka_core.migration_receipt import read_receipt, write_receipt

    try:
        _resolve_migration_receipt_update(root)
        current, digest = read_receipt(root)
        if expected_sha256 is not None and digest != expected_sha256:
            return
        if current["phase"] in {"failed", "aborted", "activated"}:
            return
        if current["phase"] == "verified":
            _verify_migration_audit_report(root, current)
            config_value = parse_json(read_private(root / "local.json"))
            current_config_digest = (
                config_value.get(MIGRATION_CONFIG_KEY)
                if type(config_value) is dict
                else None
            )
            if not _valid_sha256(current_config_digest):
                fail("migration_receipt_config_mismatch")
            _sync_migration_config_digest(
                root, current, digest, {current_config_digest, digest}
            )
            return
        reason = (
            str(exc)
            if isinstance(exc, (LocalError, MigrationDeadlineExceeded))
            else "migration_restore_failed"
        )
        if re.fullmatch(r"[a-z][a-z0-9_]{0,63}", reason) is None:
            reason = "migration_restore_failed"
        failed = dict(
            current,
            phase="failed",
            failure_reason=reason,
            failed_at=datetime.now(timezone.utc).isoformat(),
            manual_recovery_required=True,
        )
        if current["phase"] == "requested":
            try:
                (root / "local.json").lstat()
            except FileNotFoundError:
                write_receipt(root, failed, expected_sha256=digest)
                return
            except OSError:
                fail("migration_receipt_config_mismatch")
        _write_migration_receipt_and_config(root, failed, digest)
    except Exception:
        return


def _verify_migration_audit_report(root, receipt):
    from vka_core.migration_catalog_delta import SQL_006_SHA256

    if not _valid_sha256(receipt.get("audit_report_sha256")):
        fail("migration_audit_report_invalid")
    path = root / "migration-sql006-audit.json"
    if sha_file(path, limit=16 * 1024**2)["sha256"] != receipt["audit_report_sha256"]:
        fail("migration_audit_report_invalid")
    report = parse_json(read_private(path, limit=16 * 1024**2))
    required_checks = {
        "catalog",
        "rows",
        "sequences",
        "billing",
        "deletion",
        "relation_facts",
    }
    database_admission = report.get("database_admission") if type(report) is dict else None
    if (
        type(report) is not dict
        or report.get("format") != "vka-sql006-audit-v1"
        or report.get("status") != "verified"
        or type(report.get("migration")) is not dict
        or report["migration"].get("migration_sha256") != SQL_006_SHA256
        or type(report.get("checks")) is not dict
        or set(report["checks"]) != required_checks
        or not all(value is True for value in report["checks"].values())
        or type(database_admission) is not dict
        or database_admission.get("marker_state") != "closed"
        or database_admission.get("source_datallowconn") is not False
        or database_admission.get("target_datallowconn") is not False
        or database_admission.get("live_probe_database") != "template1"
        or database_admission.get("dual_root_lifecycle_locks_held") is not True
        or not _valid_sha256(database_admission.get("marker_sha256"))
        or report.get("billing_projection_sha256")
        != receipt.get("billing_projection_sha256")
        or report.get("source_removals_sha256") != receipt["source_removals_sha256"]
        or report.get("privacy_projection_sha256") != receipt["privacy_projection_sha256"]
        or report.get("backup_cleanup_sha256") != receipt["backup_cleanup_sha256"]
    ):
        fail("migration_audit_report_invalid")
    return report


_CHAT_MIGRATION_TABLES = (
    "conversations",
    "knowledge_proposals",
    "memory_heads",
    "memory_versions",
    "messages",
    "owner_context",
    "responses",
    "response_events",
)
_CHAT_PRE_004_TABLES = tuple(
    name for name in _CHAT_MIGRATION_TABLES if name != "knowledge_proposals"
)


def _chat_migration_report_path(root):
    return Path(root) / "migration-chat-audit.json"


def _chat_migration_intent_path(root):
    return Path(root) / "migration-chat-intent.json"


def _chat_migration_function_source():
    migration = files("vka_core").joinpath(
        "chat_sql/003_chat_partial_answer_events.sql"
    ).read_text(encoding="utf-8")
    marker = "AS $$"
    start = migration.find(marker)
    end = migration.rfind("$$;")
    if start < 0 or end <= start + len(marker):
        fail("migration_chat_contract_invalid")
    return migration[start + len(marker) : end]


def _chat_pre_004_manifest():
    names = (
        "001_chat.sql",
        "002_chat_events.sql",
        "003_chat_partial_answer_events.sql",
    )
    directory = files("vka_core").joinpath("chat_sql")
    return {
        name: hashlib.sha256(directory.joinpath(name).read_bytes()).hexdigest()
        for name in names
    }


def _chat_data_projection(conn):
    """Hash every preexisting chat row without copying user text into the receipt."""
    tables = {}
    for name in _CHAT_MIGRATION_TABLES:
        if conn.execute("SELECT to_regclass(%s)", (f"vka_chat.{name}",)).fetchone()[0] is None:
            tables[name] = {"rows": 0, "sha256": hashlib.sha256().hexdigest()}
            continue
        digest = hashlib.sha256()
        count = 0
        with conn.cursor(name="chat_migration_" + uuid4().hex) as cursor:
            cursor.execute(
                sql.SQL(
                    "SELECT row_to_json(row_value)::text AS row_json "
                    "FROM vka_chat.{} AS row_value "
                    "ORDER BY row_to_json(row_value)::text"
                ).format(sql.Identifier(name))
            )
            for row in cursor:
                value = row["row_json"] if isinstance(row, Mapping) else row[0]
                encoded = value.encode("utf-8")
                digest.update(len(encoded).to_bytes(8, "big"))
                digest.update(encoded)
                count += 1
        tables[name] = {"rows": count, "sha256": digest.hexdigest()}
    return {"tables": tables, "sha256": _migration_json_sha256(tables)}


def _knowledge_proposal_table_schema(conn):
    table = conn.execute(
        "SELECT to_regclass('vka_chat.knowledge_proposals') AS relation"
    ).fetchone()
    relation = table["relation"] if isinstance(table, Mapping) else table[0]
    if relation is None:
        return {"exists": False, "sha256": hashlib.sha256(b"").hexdigest()}
    columns = conn.execute(
        "SELECT column_name,data_type,is_nullable,column_default,ordinal_position "
        "FROM information_schema.columns WHERE table_schema='vka_chat' "
        "AND table_name='knowledge_proposals' ORDER BY ordinal_position"
    ).fetchall()
    constraints = conn.execute(
        "SELECT conname,contype,pg_get_constraintdef(oid,true) AS definition "
        "FROM pg_catalog.pg_constraint WHERE conrelid='vka_chat.knowledge_proposals'::regclass "
        "ORDER BY conname"
    ).fetchall()
    indexes = conn.execute(
        "SELECT indexname,indexdef FROM pg_catalog.pg_indexes "
        "WHERE schemaname='vka_chat' AND tablename='knowledge_proposals' ORDER BY indexname"
    ).fetchall()
    def values(rows, keys):
        return [
            {key: row[key] for key in keys}
            if isinstance(row, Mapping)
            else dict(zip(keys, row, strict=True))
            for row in rows
        ]

    structure = {
        "columns": values(
            columns,
            ("column_name", "data_type", "is_nullable", "column_default", "ordinal_position"),
        ),
        "constraints": values(constraints, ("conname", "contype", "definition")),
        "indexes": values(indexes, ("indexname", "indexdef")),
    }
    return {"exists": True, "sha256": _migration_json_sha256(structure)}


def _chat_migration_state(conn, *, include_data_projection=True):
    from vka_core.chat_store import ChatRepository

    manifest = ChatRepository.migration_manifest()
    ledger_rows = conn.execute(
        "SELECT version,checksum FROM vka_chat.migrations ORDER BY version"
    ).fetchall()
    ledger = {
        (row["version"] if isinstance(row, Mapping) else row[0]): (
            row["checksum"] if isinstance(row, Mapping) else row[1]
        )
        for row in ledger_rows
    }
    if ledger != manifest:
        fail("migration_chat_ledger_mismatch")

    trigger_rows = conn.execute(
        "SELECT t.tgname,p.prosrc,l.lanname,p.prorettype::regtype::text,t.tgenabled,t.tgtype,"
        "t.tgattr::text,pg_catalog.pg_get_triggerdef(t.oid,true),"
        "(SELECT a.attnum FROM pg_catalog.pg_attribute AS a "
        "WHERE a.attrelid=t.tgrelid AND a.attname='state' AND NOT a.attisdropped) "
        "FROM pg_catalog.pg_trigger AS t "
        "JOIN pg_catalog.pg_class AS r ON r.oid=t.tgrelid "
        "JOIN pg_catalog.pg_namespace AS n ON n.oid=r.relnamespace "
        "JOIN pg_catalog.pg_proc AS p ON p.oid=t.tgfoid "
        "JOIN pg_catalog.pg_language AS l ON l.oid=p.prolang "
        "WHERE n.nspname='vka_chat' AND r.relname='responses' "
        "AND t.tgname IN ('chat_response_events_insert','chat_response_events_update') "
        "AND NOT t.tgisinternal ORDER BY t.tgname"
    ).fetchall()
    if len(trigger_rows) != 2:
        fail("migration_chat_trigger_mismatch")
    expected_source = _chat_migration_function_source()
    triggers = {}
    for row in trigger_rows:
        (
            name,
            actual_source,
            language,
            return_type,
            enabled,
            events,
            columns,
            definition,
            state_attnum,
        ) = (
            (
                row["tgname"],
                row["prosrc"],
                row["lanname"],
                row["prorettype"],
                row["tgenabled"],
                row["tgtype"],
                row["tgattr"],
                row["pg_get_triggerdef"],
                row["attnum"],
            )
            if isinstance(row, Mapping)
            else row
        )
        expected = {
            "chat_response_events_insert": (
                5,
                "",
                "CREATE TRIGGER chat_response_events_insert AFTER INSERT ON "
                "vka_chat.responses FOR EACH ROW EXECUTE FUNCTION "
                "vka_chat.capture_response_event()",
                [],
            ),
            "chat_response_events_update": (
                17,
                str(state_attnum),
                "CREATE TRIGGER chat_response_events_update AFTER UPDATE OF state ON "
                "vka_chat.responses FOR EACH ROW WHEN (old.state IS DISTINCT FROM "
                "new.state) EXECUTE FUNCTION vka_chat.capture_response_event()",
                ["state"],
            ),
        }.get(name)
        if (
            expected is None
            or actual_source != expected_source
            or language != "plpgsql"
            or return_type != "trigger"
            or enabled != "O"
            or (events, columns, definition) != expected[:3]
        ):
            fail("migration_chat_trigger_mismatch")
        triggers[name.removeprefix("chat_response_events_")] = {
            "enabled": "O",
            "events": events,
            "language": "plpgsql",
            "return_type": "trigger",
            "columns": expected[3],
            "definition": definition,
        }
    state = {
        "manifest": manifest,
        "ledger": ledger,
        "function_source_sha256": hashlib.sha256(expected_source.encode("utf-8")).hexdigest(),
        "trigger": triggers,
        "knowledge_proposals_schema": _knowledge_proposal_table_schema(conn),
    }
    if include_data_projection:
        state["data_projection"] = _chat_data_projection(conn)
    return state


def _chat_migration_schema_projection(value):
    if type(value) is not dict:
        fail("migration_chat_report_invalid")
    return {
        key: value[key]
        for key in (
            "manifest",
            "ledger",
            "function_source_sha256",
            "trigger",
            "knowledge_proposals_schema",
        )
        if key in value
    }


def _assert_chat_migration_state_compatible(current, expected, *, require_data_match):
    """Always pin the migrated schema; pin pre-migration rows only before activation."""
    if _chat_migration_schema_projection(current) != _chat_migration_schema_projection(
        expected
    ):
        fail("migration_chat_state_changed")
    if require_data_match and current != expected:
        fail("migration_chat_state_changed")


def _assert_chat_migration_preservation(before, after, code):
    if before != after:
        fail(code)


def _assert_local_chat_migration_ready(root, config_value):
    """Block ordinary startup until an interrupted local chat migration is reported."""
    if MIGRATION_CONFIG_KEY in config_value:
        return
    v2_intent_raw = _read_optional_private(
        _local_chat_migration_v2_intent_path(root), limit=16 * 1024**2
    )
    v2_report_raw = _read_optional_private(
        _local_chat_migration_v2_report_path(root), limit=16 * 1024**2
    )
    if v2_intent_raw is not None or v2_report_raw is not None:
        if v2_intent_raw is None or v2_report_raw is None:
            fail("migration_chat_report_required")
        intent, _ = _verify_local_chat_migration_v2_intent(root, config_value)
        report, _, report_intent = _verify_local_chat_migration_v2_report(root, config_value)
        if intent != report_intent:
            fail("migration_chat_report_invalid")
        with _migration_root_database(
            root,
            config_value,
            config_value["system_id"],
            final_admission=True,
        ) as (conn, _initial_admission):
            verify_migrations(conn, exclude_schemas={"vka_chat"})
            current = _chat_migration_state(conn, include_data_projection=False)
            if _chat_migration_schema_projection(current) != _chat_migration_schema_projection(
                report["migration_state"]
            ):
                fail("migration_chat_state_changed")
        return
    intent_raw = _read_optional_private(
        _local_chat_migration_intent_path(root), limit=16 * 1024**2
    )
    report_raw = _read_optional_private(
        _local_chat_migration_report_path(root), limit=16 * 1024**2
    )
    if intent_raw is None and report_raw is None:
        return
    if intent_raw is None or report_raw is None:
        fail("migration_chat_report_required")
    intent, _ = _verify_local_chat_migration_intent(root, config_value)
    report, _, report_intent = _verify_local_chat_migration_report(root, config_value)
    if intent != report_intent:
        fail("migration_chat_report_invalid")
    with _migration_root_database(
        root,
        config_value,
        config_value["system_id"],
        final_admission=True,
    ) as (conn, _initial_admission):
        verify_migrations(conn, exclude_schemas={"vka_chat"})
        current = _chat_migration_state(conn, include_data_projection=False)
        if _chat_migration_schema_projection(current) != _chat_migration_schema_projection(
            report["migration_state"]
        ):
            fail("migration_chat_state_changed")


def _validate_chat_migration_state(value):
    from vka_core.chat_store import ChatRepository
    from vka_core.schema_upgrade import load_source_profile

    tables = value.get("data_projection") if type(value) is dict else None
    expected_source = _chat_migration_function_source()
    current_manifest = ChatRepository.migration_manifest()
    legacy_manifest = _chat_pre_004_manifest()
    accepted_manifests = (
        current_manifest,
        legacy_manifest,
        load_source_profile()["migrations"]["vka_chat"],
    )
    current_schema = type(value) is dict and value.get("manifest") == current_manifest
    expected_keys = {
        "manifest",
        "ledger",
        "function_source_sha256",
        "trigger",
        "data_projection",
    }
    if current_schema:
        expected_keys.add("knowledge_proposals_schema")
    expected_tables = set(_CHAT_MIGRATION_TABLES)
    if type(value) is dict and not current_schema:
        expected_tables = set(_CHAT_PRE_004_TABLES)
    proposal_schema = value.get("knowledge_proposals_schema") if type(value) is dict else None
    if (
        type(value) is not dict
        or set(value) != expected_keys
        or value.get("manifest") not in accepted_manifests
        or value.get("ledger") != value.get("manifest")
        or value.get("function_source_sha256")
        != hashlib.sha256(expected_source.encode("utf-8")).hexdigest()
        or value.get("trigger")
        != {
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
        }
        or type(tables) is not dict
        or set(tables) != {"tables", "sha256"}
        or type(tables.get("tables")) is not dict
        or set(tables["tables"]) != expected_tables
        or not _valid_sha256(tables.get("sha256"))
        or tables.get("sha256") != _migration_json_sha256(tables["tables"])
        or (
            current_schema
            and (
                type(proposal_schema) is not dict
                or set(proposal_schema) != {"exists", "sha256"}
                or proposal_schema.get("exists") is not True
                or not _valid_sha256(proposal_schema.get("sha256"))
            )
        )
    ):
        fail("migration_chat_report_invalid")
    for entry in tables["tables"].values():
        if (
            type(entry) is not dict
            or set(entry) != {"rows", "sha256"}
            or type(entry.get("rows")) is not int
            or entry["rows"] < 0
            or not _valid_sha256(entry.get("sha256"))
        ):
            fail("migration_chat_report_invalid")


def _chat_migration_intent(receipt, receipt_sha256, marker_sha256, baseline_ledger, data):
    return {
        "format": "vka-chat-migration-intent-v1",
        "status": "prepared",
        "prepared_at": datetime.now(timezone.utc).isoformat(),
        "verified_receipt_sha256": receipt_sha256,
        "source_root": receipt["source_root"],
        "source_device": receipt["source_device"],
        "source_inode": receipt["source_inode"],
        "source_system_id": receipt["source_system_id"],
        "source_config_sha256": receipt["source_config_sha256"],
        "target_root": receipt["target_root"],
        "target_device": receipt["target_device"],
        "target_inode": receipt["target_inode"],
        "target_system_id": receipt["target_system_id"],
        "profile_sha256": receipt["profile_sha256"],
        "sql006_audit_sha256": receipt["audit_report_sha256"],
        "source_admission_marker_sha256": marker_sha256,
        "baseline_ledger": baseline_ledger,
        "baseline_ledger_sha256": _migration_json_sha256(baseline_ledger),
        "baseline_data_projection": data,
    }


def _verify_chat_migration_intent(root, receipt, receipt_sha256):
    path = _chat_migration_intent_path(root)
    raw = read_private(path, limit=16 * 1024**2)
    intent = parse_json(raw)
    required = {
        "format",
        "status",
        "prepared_at",
        "verified_receipt_sha256",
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
        "sql006_audit_sha256",
        "source_admission_marker_sha256",
        "baseline_ledger",
        "baseline_ledger_sha256",
        "baseline_data_projection",
    }
    from vka_core.schema_upgrade import load_source_profile

    baseline = load_source_profile()["migrations"]["vka_chat"]
    projection = intent.get("baseline_data_projection") if type(intent) is dict else None
    if (
        type(intent) is not dict
        or set(intent) != required
        or _migration_canonical_bytes(intent) != raw
        or intent.get("format") != "vka-chat-migration-intent-v1"
        or intent.get("status") != "prepared"
        or type(intent.get("prepared_at")) is not str
        or not _valid_sha256(intent.get("verified_receipt_sha256"))
        or intent.get("verified_receipt_sha256") != receipt_sha256
        or any(
            intent.get(key) != receipt.get(key)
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
            )
        )
        or intent.get("sql006_audit_sha256") != receipt["audit_report_sha256"]
        or not _valid_sha256(intent.get("source_admission_marker_sha256"))
        or intent.get("baseline_ledger") != baseline
        or intent.get("baseline_ledger_sha256") != _migration_json_sha256(baseline)
        or type(projection) is not dict
        or set(projection) != {"tables", "sha256"}
        or type(projection.get("tables")) is not dict
        or set(projection["tables"])
        not in (set(_CHAT_MIGRATION_TABLES), set(_CHAT_PRE_004_TABLES))
        or not _valid_sha256(projection.get("sha256"))
        or projection.get("sha256") != _migration_json_sha256(projection["tables"])
    ):
        fail("migration_chat_intent_invalid")
    _parse_aware_timestamp(intent["prepared_at"], "migration_chat_intent_invalid")
    for item in projection["tables"].values():
        if (
            type(item) is not dict
            or set(item) != {"rows", "sha256"}
            or type(item.get("rows")) is not int
            or item["rows"] < 0
            or not _valid_sha256(item.get("sha256"))
        ):
            fail("migration_chat_intent_invalid")
    return intent, hashlib.sha256(raw).hexdigest()


def _verify_chat_migration_report(root, receipt, receipt_sha256, expected_marker_sha256):
    path = _chat_migration_report_path(root)
    raw = read_private(path, limit=16 * 1024**2)
    report = parse_json(raw)
    from vka_core.schema_upgrade import load_source_profile

    profile = load_source_profile()
    required_v1 = {
        "format",
        "status",
        "generated_at",
        "verified_receipt_sha256",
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
        "sql006_audit_sha256",
        "source_admission_marker_sha256",
        "baseline_ledger",
        "baseline_ledger_sha256",
        "migration_state",
        "preservation",
    }
    required_v2 = required_v1 | {"baseline_intent_sha256"}
    if (
        type(report) is not dict
        or _migration_canonical_bytes(report) != raw
        or (
            report.get("format") == "vka-chat-migration-audit-v1"
            and set(report) != required_v1
        )
        or (
            report.get("format") == "vka-chat-migration-audit-v2"
            and set(report) != required_v2
        )
        or report.get("format") not in {
            "vka-chat-migration-audit-v1",
            "vka-chat-migration-audit-v2",
        }
        or report.get("status") != "verified"
        or report.get("verified_receipt_sha256") != receipt_sha256
        or report.get("source_root") != receipt["source_root"]
        or report.get("source_device") != receipt["source_device"]
        or report.get("source_inode") != receipt["source_inode"]
        or report.get("source_system_id") != receipt["source_system_id"]
        or report.get("source_config_sha256") != receipt["source_config_sha256"]
        or report.get("target_root") != receipt["target_root"]
        or report.get("target_device") != receipt["target_device"]
        or report.get("target_inode") != receipt["target_inode"]
        or report.get("target_system_id") != receipt["target_system_id"]
        or report.get("profile_sha256") != receipt["profile_sha256"]
        or report.get("sql006_audit_sha256") != receipt["audit_report_sha256"]
        or not _valid_sha256(report.get("source_admission_marker_sha256"))
        or not _valid_sha256(expected_marker_sha256)
        or report.get("source_admission_marker_sha256") != expected_marker_sha256
        or report.get("baseline_ledger")
        not in (
            profile["migrations"]["vka_chat"],
            report.get("migration_state", {}).get("manifest"),
        )
        or not _valid_sha256(report.get("baseline_ledger_sha256"))
        or report.get("baseline_ledger_sha256")
        != _migration_json_sha256(report["baseline_ledger"])
    ):
        fail("migration_chat_report_invalid")
    _validate_chat_migration_state(report.get("migration_state"))
    after = report["migration_state"]["data_projection"]
    if report["format"] == "vka-chat-migration-audit-v1":
        # Backward-compatible validation for already-written reports. New runs
        # bind a durable pre-migration intent so a retry cannot recapture data.
        before = after
    else:
        intent, intent_sha256 = _verify_chat_migration_intent(root, receipt, receipt_sha256)
        if (
            report.get("baseline_intent_sha256") != intent_sha256
            or report.get("baseline_ledger") != intent["baseline_ledger"]
            or report.get("source_admission_marker_sha256")
            != intent["source_admission_marker_sha256"]
        ):
            fail("migration_chat_report_invalid")
        before = intent["baseline_data_projection"]
    if report.get("preservation") != {
        "before": before,
        "after": after,
        "status": "match",
    }:
        fail("migration_chat_report_invalid")
    _assert_chat_migration_preservation(before, after, "migration_chat_report_invalid")
    return report, hashlib.sha256(raw).hexdigest()


def _verify_bound_legacy_chat_migration_report(root, receipt, expected_marker_sha256):
    """Verify the legacy 002→003 proof bound by a newer activation receipt."""
    if (
        receipt.get("format") not in {3, 4}
        or not _valid_sha256(receipt.get("legacy_chat_migration_report_sha256"))
    ):
        fail("migration_chat_upgrade_required")
    activation_report, activation_report_sha256 = _read_migration_activation_report(root)
    _assert_activation_report_matches(
        receipt,
        activation_report,
        activation_report_sha256,
        absolute(Path(receipt["source_root"])),
        absolute(Path(receipt["target_root"])),
    )
    if activation_report_sha256 != receipt["activation_report_sha256"]:
        fail("migration_activation_report_mismatch")
    raw = read_private(_chat_migration_report_path(root), limit=16 * 1024**2)
    value = parse_json(raw)
    if type(value) is not dict:
        fail("migration_chat_report_invalid")
    report_format = value.get("format")
    if receipt["format"] == 4:
        receipt_sha256 = receipt.get("legacy_chat_migration_verified_receipt_sha256")
    elif report_format == "vka-chat-migration-audit-v1":
        # A historical v1 proof predates activation and must use the verified
        # receipt digest anchored by the activation report, never its own field.
        receipt_sha256 = activation_report.get("verified_receipt_sha256")
    elif report_format == "vka-chat-migration-audit-v2":
        intent = parse_json(
            read_private(_chat_migration_intent_path(root), limit=16 * 1024**2)
        )
        receipt_sha256 = (
            intent.get("verified_receipt_sha256") if type(intent) is dict else None
        )
    else:
        receipt_sha256 = None
    if (
        report_format not in {
            "vka-chat-migration-audit-v1",
            "vka-chat-migration-audit-v2",
        }
        or not _valid_sha256(receipt_sha256)
        or value.get("verified_receipt_sha256") != receipt_sha256
        or receipt["format"] == 4
        and value.get("verified_receipt_sha256")
        != receipt.get("legacy_chat_migration_verified_receipt_sha256")
        or receipt["format"] == 4
        and report_format == "vka-chat-migration-audit-v1"
        and receipt_sha256 != activation_report.get("verified_receipt_sha256")
    ):
        fail("migration_chat_report_invalid")
    report, report_sha256 = _verify_chat_migration_report(
        root, receipt, receipt_sha256, expected_marker_sha256
    )
    if report_sha256 != receipt["legacy_chat_migration_report_sha256"]:
        fail("migration_chat_report_invalid")
    return report, report_sha256, receipt_sha256


def _bind_legacy_chat_migration_report(
    root, receipt, digest, report_sha256, report_receipt_sha256
):
    if receipt["format"] in {3, 4}:
        if (
            receipt["legacy_chat_migration_report_sha256"] != report_sha256
            or receipt["format"] == 4
            and receipt["legacy_chat_migration_verified_receipt_sha256"]
            != report_receipt_sha256
        ):
            fail("migration_chat_report_invalid")
        return receipt, digest
    if receipt["format"] != 2 or receipt["phase"] not in {
        "activation_pending",
        "activated",
    }:
        fail("migration_phase_rejected")
    updated = dict(
        receipt,
        format=4,
        legacy_chat_migration_report_sha256=report_sha256,
        legacy_chat_migration_verified_receipt_sha256=report_receipt_sha256,
    )
    new_digest = _write_migration_receipt_and_config(root, updated, digest)
    return updated, new_digest


def _activation_chat_migration_report(root, receipt, activation_report):
    """Resolve the chat proof required by the activation report/receipt generation."""
    if activation_report["format"] == "vka-migration-activation-report-v2":
        chat_report, report_sha256 = _verify_chat_migration_report(
            root,
            receipt,
            activation_report["verified_receipt_sha256"],
            activation_report["source_admission_marker_sha256"],
        )
        if report_sha256 != activation_report["chat_migration_report_sha256"]:
            fail("migration_activation_report_mismatch")
        return chat_report
    if receipt["phase"] == "verified":
        fail("migration_chat_report_required")
    if receipt["format"] in {3, 4}:
        chat_report, _report_sha256, _verified_receipt_sha256 = (
            _verify_bound_legacy_chat_migration_report(
                root, receipt, activation_report["source_admission_marker_sha256"]
            )
        )
        return chat_report
    fail("migration_chat_upgrade_required")


def _verify_activation_source_marker(source_root, target_root, receipt, report):
    """Verify the live closed source marker before any activation side effect."""
    identity = _migration_admission_identity_from_receipt(receipt)
    marker = _migration_admission_marker(source_root, identity)
    marker_sha256 = sha_file(source_root / "migration-admission.json", 16 * 1024)[
        "sha256"
    ]
    audit = _verify_migration_audit_report(target_root, receipt)
    if marker["state"] != "closed" or marker_sha256 != report[
        "source_admission_marker_sha256"
    ]:
        fail("migration_admission_recovery_required")
    if audit["database_admission"]["marker_sha256"] != marker_sha256:
        fail("migration_audit_report_invalid")
    return marker_sha256


def _verify_source_marker_before_receipt_recovery(
    source_root, target_root, receipt
):
    """Check the persisted source marker before consuming a receipt-update journal."""
    if receipt["phase"] in {"activation_pending", "activated"}:
        report, report_sha256 = _read_migration_activation_report(target_root)
        _assert_activation_report_matches(
            receipt, report, report_sha256, source_root, target_root
        )
        if report_sha256 != receipt["activation_report_sha256"]:
            fail("migration_activation_report_mismatch")
        return _verify_activation_source_marker(
            source_root, target_root, receipt, report
        )

    identity = _migration_admission_identity_from_receipt(receipt)
    marker = _migration_admission_marker(source_root, identity)
    marker_sha256 = sha_file(
        source_root / "migration-admission.json", 16 * 1024
    )["sha256"]
    audit = _verify_migration_audit_report(target_root, receipt)
    if (
        marker["state"] != "closed"
        or audit["database_admission"]["marker_sha256"] != marker_sha256
    ):
        fail("migration_admission_recovery_required")
    return marker_sha256


def _verify_legacy_chat_report_before_receipt_recovery(
    target_root, receipt, receipt_sha256, expected_marker_sha256
):
    """Validate any legacy chat proof before a receipt-update journal is consumed."""
    if receipt["phase"] not in {"activation_pending", "activated"}:
        return
    if receipt["format"] in {3, 4}:
        _verify_bound_legacy_chat_migration_report(
            target_root, receipt, expected_marker_sha256
        )
        return
    if receipt["format"] != 2:
        fail("migration_phase_rejected")
    raw = _read_optional_private(
        _chat_migration_report_path(target_root), limit=16 * 1024**2
    )
    activation_report, _activation_sha256 = _read_migration_activation_report(
        target_root
    )
    if raw is None:
        if activation_report["format"] == "vka-migration-activation-report-v2":
            fail("migration_chat_report_invalid")
        return
    report = parse_json(raw)
    if type(report) is not dict:
        fail("migration_chat_report_invalid")
    report_receipt_sha256 = report.get("verified_receipt_sha256")
    if report.get("format") == "vka-chat-migration-audit-v1":
        expected_receipt_sha256 = activation_report.get("verified_receipt_sha256")
    elif report.get("format") == "vka-chat-migration-audit-v2":
        # A v2 audit carries a durable baseline intent and may legitimately
        # predate the receipt currently being recovered (for example, an
        # activation step committed after the intent was written). The audit
        # verifier checks this digest against that separate intent artifact.
        expected_receipt_sha256 = report_receipt_sha256
    else:
        fail("migration_chat_report_invalid")
    if report_receipt_sha256 != expected_receipt_sha256:
        fail("migration_chat_report_invalid")
    _verify_chat_migration_report(
        target_root, receipt, expected_receipt_sha256, expected_marker_sha256
    )


def migrate_chat(args):
    """Apply chat SQL or safely repair a v1 activation report's legacy target."""
    from vka_core.chat_store import ChatRepository
    from vka_core.migration_receipt import assert_root_identity, read_receipt
    from vka_core.schema_upgrade import load_source_profile

    target_root = absolute(args.root)
    receipt, initial_digest = read_receipt(target_root)
    if (
        not _valid_sha256(args.expected_receipt_sha256)
        or args.expected_receipt_sha256 != initial_digest
    ):
        fail("migration_receipt_stale_write")
    source_root = absolute(Path(receipt["source_root"]))
    with locked_roots(source_root, target_root):
        receipt, digest = read_receipt(target_root)
        if digest != initial_digest:
            fail("migration_receipt_stale_write")
        assert_root_identity(receipt, "source", source_root)
        assert_root_identity(receipt, "target", target_root)
        marker_digest = _verify_source_marker_before_receipt_recovery(
            source_root, target_root, receipt
        )
        _verify_legacy_chat_report_before_receipt_recovery(
            target_root, receipt, digest, marker_digest
        )
        receipt, digest = _resolve_migration_receipt_update(target_root)
        legacy_phase = receipt["phase"] in {"activation_pending", "activated"}
        if digest != initial_digest or receipt["phase"] not in {
            "verified",
            "activation_pending",
            "activated",
        }:
            fail("migration_phase_rejected")
        _assert_migration_receipt_update_clear(target_root)
        assert_root_identity(receipt, "source", source_root)
        assert_root_identity(receipt, "target", target_root)
        if receipt["manual_recovery_required"] or (
            not legacy_phase and any(receipt["activation_steps"].values())
        ):
            fail("migration_phase_rejected")
        if legacy_phase:
            if receipt["format"] not in {2, 3, 4}:
                fail("migration_phase_rejected")
            activation_report, activation_report_sha256 = _read_migration_activation_report(
                target_root
            )
            _assert_activation_report_matches(
                receipt,
                activation_report,
                activation_report_sha256,
                source_root,
                target_root,
            )
            if (
                activation_report["format"] != "vka-migration-activation-report-v1"
                or activation_report_sha256 != receipt["activation_report_sha256"]
            ):
                fail("migration_chat_upgrade_required")
            source_raw, source_config = _activation_source_config(target_root, receipt)
            source_sha256 = hashlib.sha256(source_raw).hexdigest()
            if receipt["phase"] == "activated" or receipt["activation_steps"][
                "source_restore_hold_set"
            ]:
                if (
                    source_sha256 != receipt["source_held_config_sha256"]
                    or source_config.get("restore_hold") is not True
                ):
                    fail("migration_activation_source_changed")
            elif source_sha256 != receipt["source_config_sha256"]:
                if not _verify_pending_source_hold_write(
                    source_root, receipt, source_raw, source_config
                ):
                    fail("migration_activation_source_changed")
            target_config = _activation_target_config(target_root, receipt, digest)
        else:
            source_raw = read_private(source_root / "local.json")
            source_config = parse_json(source_raw)
            target_config = _migration_recovery_target_config(target_root, receipt)
            if (
                hashlib.sha256(source_raw).hexdigest() != receipt["source_config_sha256"]
                or source_config.get("restore_hold") is not False
                or target_config.get("restore_hold") is not True
            ):
                fail("migration_activation_source_changed")
        identity = _migration_admission_identity_from_receipt(receipt)
        marker = _migration_admission_marker(source_root, identity)
        if marker["state"] != "closed":
            fail("migration_admission_recovery_required")
        marker_digest = sha_file(source_root / "migration-admission.json", 16 * 1024)["sha256"]
        audit = _verify_migration_audit_report(target_root, receipt)
        if audit["database_admission"]["marker_sha256"] != marker_digest:
            fail("migration_audit_report_invalid")
        source_spec = {
            "root": str(source_root),
            "pgdata": str(source_root / "pgdata"),
            "socket_dir": str(source_root / "socket"),
            "pg_bin": source_config["pg_bin"],
            "system_id": receipt["source_system_id"],
        }
        _source_status_stopped(source_spec)
        _source_socket_clean(source_spec)
        _source_system_id(source_spec)

        target_spec = {
            "root": str(target_root),
            "pgdata": str(target_root / "pgdata"),
            "socket_dir": str(target_root / "socket"),
            "pg_bin": target_config["pg_bin"],
            "system_id": receipt["target_system_id"],
        }
        intent_path = _chat_migration_intent_path(target_root)
        report_path = _chat_migration_report_path(target_root)
        existing_intent_raw = _read_optional_private(intent_path, limit=16 * 1024**2)
        existing_report_raw = _read_optional_private(report_path, limit=16 * 1024**2)
        target_hold_clear_pending = (
            legacy_phase
            and _pending_target_hold_clear_write(receipt, target_config)
        )
        target_should_be_open = legacy_phase and (
            receipt["phase"] == "activated"
            or receipt["activation_steps"]["target_restore_hold_cleared"]
            or target_hold_clear_pending
        )

        if legacy_phase and receipt["format"] in {3, 4}:
            (
                report,
                report_sha256,
                verified_receipt_sha256,
            ) = _verify_bound_legacy_chat_migration_report(
                target_root, receipt, marker_digest
            )
            if report["migration_state"]["manifest"] != ChatRepository.migration_manifest():
                # Existing receipt-bound targets may have the pre-004 schema.
                # Keep their historical proof readable, but never claim that it
                # satisfies the current runtime until a receipt successor exists.
                fail("migration_chat_upgrade_required")
            assert_source_runtime_stopped(
                target_spec,
                target_config["api_port"],
                target_config["redis_bin"],
                allow_postgres=True,
            )
            with _migration_root_database(
                target_root,
                target_config,
                receipt["target_system_id"],
                final_admission=target_should_be_open,
                close_admission=True,
            ) as (target_conn, _target_admission):
                if _target_admission is not target_should_be_open and not (
                    target_should_be_open and _target_admission is False
                ):
                    fail("migration_database_admission_recovery_required")
                current = _chat_migration_state(target_conn)
                _assert_chat_migration_state_compatible(
                    current,
                    report["migration_state"],
                    require_data_match=(
                        receipt["phase"] == "activation_pending"
                        and not receipt["activation_steps"]["target_restore_hold_cleared"]
                    ),
                )
            if target_hold_clear_pending:
                receipt, digest = _mark_activation_step(
                    target_root,
                    receipt,
                    digest,
                    "target_restore_hold_cleared",
                )
            return {
                "status": "chat_migration_already_verified",
                "target_root": str(target_root),
                "report": str(report_path),
                "report_sha256": report_sha256,
                "verified_receipt_sha256": verified_receipt_sha256,
                "receipt_sha256": digest,
            }

        resume_incomplete = existing_intent_raw is not None and existing_report_raw is None
        if resume_incomplete:
            _verify_chat_migration_intent(target_root, receipt, digest)
        assert_source_runtime_stopped(
            target_spec,
            target_config["api_port"],
            target_config["redis_bin"],
            allow_postgres=legacy_phase or resume_incomplete,
        )

        if existing_report_raw is not None:
            report_receipt_sha256 = digest
            if legacy_phase:
                existing_report = parse_json(existing_report_raw)
                if type(existing_report) is not dict:
                    fail("migration_chat_report_invalid")
                if existing_report.get("format") == "vka-chat-migration-audit-v1":
                    report_receipt_sha256 = activation_report.get(
                        "verified_receipt_sha256"
                    )
                else:
                    report_receipt_sha256 = existing_report.get(
                        "verified_receipt_sha256"
                    )
                if not _valid_sha256(report_receipt_sha256):
                    fail("migration_chat_report_invalid")
            report, report_sha256 = _verify_chat_migration_report(
                target_root, receipt, report_receipt_sha256, marker_digest
            )
            with _migration_root_database(
                target_root,
                target_config,
                receipt["target_system_id"],
                final_admission=target_should_be_open,
                close_admission=target_should_be_open,
            ) as (target_conn, target_admission):
                if legacy_phase and target_admission is not target_should_be_open and not (
                    target_should_be_open and target_admission is False
                ):
                    fail("migration_database_admission_recovery_required")
                if not legacy_phase and target_admission is not False:
                    fail("migration_database_admission_recovery_required")
                current = _chat_migration_state(target_conn)
                _assert_chat_migration_state_compatible(
                    current,
                    report["migration_state"],
                    require_data_match=(
                        not legacy_phase
                        or receipt["phase"] == "activation_pending"
                        and not receipt["activation_steps"]["target_restore_hold_cleared"]
                    ),
                )
            if legacy_phase:
                if target_hold_clear_pending:
                    receipt, digest = _mark_activation_step(
                        target_root,
                        receipt,
                        digest,
                        "target_restore_hold_cleared",
                    )
                receipt, digest = _bind_legacy_chat_migration_report(
                    target_root,
                    receipt,
                    digest,
                    report_sha256,
                    report["verified_receipt_sha256"],
                )
                if receipt["phase"] == "activated":
                    with _migration_root_database(
                        target_root,
                        _activation_target_config(target_root, receipt, digest),
                        receipt["target_system_id"],
                        final_admission=True,
                    ) as (target_conn, _):
                        _chat_migration_state(target_conn)
            return {
                "status": "chat_migration_already_verified",
                "target_root": str(target_root),
                "report": str(report_path),
                "report_sha256": report_sha256,
                "verified_receipt_sha256": report["verified_receipt_sha256"],
                "receipt_sha256": digest,
            }

        baseline = load_source_profile()["migrations"]["vka_chat"]
        if existing_intent_raw is not None:
            intent, intent_sha256 = _verify_chat_migration_intent(
                target_root, receipt, digest
            )
            if intent["source_admission_marker_sha256"] != marker_digest:
                fail("migration_chat_intent_invalid")
        else:
            intent = None
            intent_sha256 = None
        with _migration_root_database(
            target_root,
            target_config,
            receipt["target_system_id"],
            final_admission=target_should_be_open,
            close_admission=target_should_be_open,
        ) as (target_conn, target_admission):
            if legacy_phase and target_admission is not target_should_be_open and not (
                target_should_be_open and target_admission is False
            ):
                fail("migration_database_admission_recovery_required")
            if not legacy_phase and target_admission is not False:
                fail("migration_database_admission_recovery_required")
            other_clients = target_conn.execute(
                "SELECT count(*) FROM pg_catalog.pg_stat_activity "
                "WHERE datname=pg_catalog.current_database() "
                "AND pid<>pg_catalog.pg_backend_pid() "
                "AND backend_type='client backend'"
            ).fetchone()[0]
            if other_clients != 0:
                fail("migration_database_clients_present")
            baseline_rows = target_conn.execute(
                "SELECT version,checksum FROM vka_chat.migrations ORDER BY version"
            ).fetchall()
            baseline_ledger = {
                (row["version"] if isinstance(row, Mapping) else row[0]): (
                    row["checksum"] if isinstance(row, Mapping) else row[1]
                )
                for row in baseline_rows
            }
            if baseline_ledger not in (baseline, ChatRepository.migration_manifest()):
                fail("migration_chat_ledger_mismatch")
            before = _chat_data_projection(target_conn)
            target_conn.commit()
            if intent is None:
                if baseline_ledger != baseline:
                    # A current ledger without a durable intent could be the
                    # result of a prior commit whose report write was lost.
                    # Never recapture that post-migration state as the baseline.
                    fail("migration_chat_baseline_missing")
                intent = _chat_migration_intent(
                    receipt, digest, marker_digest, baseline_ledger, before
                )
                intent_raw = _migration_canonical_bytes(intent)
                if len(intent_raw) > 16 * 1024**2:
                    fail("migration_chat_intent_limit")
                _write_private_bytes(intent_path, intent_raw, create=True)
                intent_sha256 = hashlib.sha256(intent_raw).hexdigest()
            elif before != intent["baseline_data_projection"]:
                fail("migration_chat_data_changed")
            ChatRepository.migrate_on_connection(target_conn)
            target_conn.commit()
            migration_state = _chat_migration_state(target_conn)
            if intent["baseline_data_projection"] != migration_state["data_projection"]:
                fail("migration_chat_data_changed")
        report = {
            "format": "vka-chat-migration-audit-v2",
            "status": "verified",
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
            "target_system_id": receipt["target_system_id"],
            "profile_sha256": receipt["profile_sha256"],
            "sql006_audit_sha256": receipt["audit_report_sha256"],
            "source_admission_marker_sha256": marker_digest,
            "baseline_ledger": intent["baseline_ledger"],
            "baseline_ledger_sha256": _migration_json_sha256(intent["baseline_ledger"]),
            "baseline_intent_sha256": intent_sha256,
            "migration_state": migration_state,
            "preservation": {
                "before": intent["baseline_data_projection"],
                "after": migration_state["data_projection"],
                "status": "match",
            },
        }
        _validate_chat_migration_state(migration_state)
        raw = _migration_canonical_bytes(report)
        if len(raw) > 16 * 1024**2:
            fail("migration_chat_report_limit")
        _write_private_bytes(report_path, raw, create=True)
        report_sha256 = hashlib.sha256(raw).hexdigest()
        if legacy_phase:
            if target_hold_clear_pending:
                receipt, digest = _mark_activation_step(
                    target_root,
                    receipt,
                    digest,
                    "target_restore_hold_cleared",
                )
            receipt, digest = _bind_legacy_chat_migration_report(
                target_root,
                receipt,
                digest,
                report_sha256,
                report["verified_receipt_sha256"],
            )
            if receipt["phase"] == "activated":
                with _migration_root_database(
                    target_root,
                    _activation_target_config(target_root, receipt, digest),
                    receipt["target_system_id"],
                    final_admission=True,
                ) as (target_conn, _):
                    current = _chat_migration_state(target_conn)
                    _assert_chat_migration_state_compatible(
                        current, migration_state, require_data_match=False
                    )
        return {
            "status": "migration_chat_verified",
            "target_root": str(target_root),
            "report": str(report_path),
            "report_sha256": report_sha256,
            "verified_receipt_sha256": report["verified_receipt_sha256"],
            "receipt_sha256": digest,
        }


def _local_chat_migration_intent_path(root):
    return Path(root) / "chat-local-migration-intent.json"


def _local_chat_migration_report_path(root):
    return Path(root) / "chat-local-migration-report.json"


def _local_chat_migration_v2_intent_path(root):
    return Path(root) / "chat-local-migration-v2-intent.json"


def _local_chat_migration_v2_report_path(root):
    return Path(root) / "chat-local-migration-v2-report.json"


def _local_chat_migration_identity(root, config_value):
    info = Path(root).lstat()
    return {
        "root": str(root),
        "device": info.st_dev,
        "inode": info.st_ino,
        "system_id": config_value["system_id"],
    }


def _local_chat_migration_intent(identity, baseline_ledger, target_manifest, data):
    return {
        "format": "vka-local-chat-migration-intent-v1",
        "status": "prepared",
        "prepared_at": datetime.now(timezone.utc).isoformat(),
        **identity,
        "baseline_ledger": baseline_ledger,
        "baseline_ledger_sha256": _migration_json_sha256(baseline_ledger),
        "target_manifest_sha256": _migration_json_sha256(target_manifest),
        "baseline_data_projection": data,
    }


def _validate_chat_data_projection(value, code, *, allow_pre_004=True):
    actual_tables = value.get("tables") if type(value) is dict else None
    allowed_table_sets = (set(_CHAT_MIGRATION_TABLES),)
    if allow_pre_004:
        allowed_table_sets += (set(_CHAT_PRE_004_TABLES),)
    if (
        type(value) is not dict
        or set(value) != {"tables", "sha256"}
        or type(value.get("tables")) is not dict
        or set(actual_tables) not in allowed_table_sets
        or not _valid_sha256(value.get("sha256"))
        or value["sha256"] != _migration_json_sha256(value["tables"])
    ):
        fail(code)
    for entry in value["tables"].values():
        if (
            type(entry) is not dict
            or set(entry) != {"rows", "sha256"}
            or type(entry.get("rows")) is not int
            or entry["rows"] < 0
            or not _valid_sha256(entry.get("sha256"))
        ):
            fail(code)


def _verify_local_chat_migration_intent(root, config_value):
    path = _local_chat_migration_intent_path(root)
    raw = read_private(path, limit=16 * 1024**2)
    intent = parse_json(raw)
    from vka_core.chat_store import ChatRepository
    from vka_core.schema_upgrade import load_source_profile

    baseline = load_source_profile()["migrations"]["vka_chat"]
    manifest = ChatRepository.migration_manifest()
    identity = _local_chat_migration_identity(root, config_value)
    required = {
        "format",
        "status",
        "prepared_at",
        "root",
        "device",
        "inode",
        "system_id",
        "baseline_ledger",
        "baseline_ledger_sha256",
        "target_manifest_sha256",
        "baseline_data_projection",
    }
    if (
        type(intent) is not dict
        or set(intent) != required
        or _migration_canonical_bytes(intent) != raw
        or intent.get("format") != "vka-local-chat-migration-intent-v1"
        or intent.get("status") != "prepared"
        or any(intent.get(key) != value for key, value in identity.items())
        or intent.get("baseline_ledger") != baseline
        or intent.get("baseline_ledger_sha256") != _migration_json_sha256(baseline)
        or intent.get("target_manifest_sha256") != _migration_json_sha256(manifest)
    ):
        fail("migration_chat_intent_invalid")
    _parse_aware_timestamp(intent.get("prepared_at"), "migration_chat_intent_invalid")
    _validate_chat_data_projection(
        intent.get("baseline_data_projection"), "migration_chat_intent_invalid"
    )
    return intent, hashlib.sha256(raw).hexdigest()


def _verify_local_chat_migration_report(root, config_value):
    path = _local_chat_migration_report_path(root)
    raw = read_private(path, limit=16 * 1024**2)
    report = parse_json(raw)
    identity = _local_chat_migration_identity(root, config_value)
    required = {
        "format",
        "status",
        "generated_at",
        "root",
        "device",
        "inode",
        "system_id",
        "baseline_ledger",
        "baseline_ledger_sha256",
        "target_manifest_sha256",
        "baseline_intent_sha256",
        "migration_state",
        "preservation",
    }
    if (
        type(report) is not dict
        or set(report) != required
        or _migration_canonical_bytes(report) != raw
        or report.get("format") != "vka-local-chat-migration-report-v1"
        or report.get("status") != "verified"
        or any(report.get(key) != value for key, value in identity.items())
        or type(report.get("generated_at")) is not str
        or report.get("baseline_ledger_sha256")
        != _migration_json_sha256(report.get("baseline_ledger"))
    ):
        fail("migration_chat_report_invalid")
    _parse_aware_timestamp(report["generated_at"], "migration_chat_report_invalid")
    intent, intent_sha256 = _verify_local_chat_migration_intent(root, config_value)
    from vka_core.chat_store import ChatRepository

    manifest = ChatRepository.migration_manifest()
    if (
        report.get("baseline_intent_sha256") != intent_sha256
        or report.get("baseline_ledger") != intent["baseline_ledger"]
        or report.get("target_manifest_sha256") != _migration_json_sha256(manifest)
    ):
        fail("migration_chat_report_invalid")
    _validate_chat_migration_state(report.get("migration_state"))
    if report.get("preservation") != {
        "before": intent["baseline_data_projection"],
        "after": report["migration_state"]["data_projection"],
        "status": "match",
    }:
        fail("migration_chat_report_invalid")
    _assert_chat_migration_preservation(
        intent["baseline_data_projection"],
        report["migration_state"]["data_projection"],
        "migration_chat_report_invalid",
    )
    return report, hashlib.sha256(raw).hexdigest(), intent


def _local_chat_migration_v2_intent(
    identity, baseline_ledger, target_manifest, data, table_schema, previous
):
    return {
        "format": "vka-local-chat-migration-intent-v2",
        "status": "prepared",
        "prepared_at": datetime.now(timezone.utc).isoformat(),
        **identity,
        "baseline_ledger": baseline_ledger,
        "baseline_ledger_sha256": _migration_json_sha256(baseline_ledger),
        "target_manifest_sha256": _migration_json_sha256(target_manifest),
        "baseline_data_projection": data,
        "baseline_knowledge_proposals_schema": table_schema,
        "previous_v1_artifacts_sha256": previous,
    }


def _verify_local_chat_migration_v2_intent(root, config_value):
    path = _local_chat_migration_v2_intent_path(root)
    raw = read_private(path, limit=16 * 1024**2)
    intent = parse_json(raw)
    from vka_core.chat_store import ChatRepository
    from vka_core.schema_upgrade import load_source_profile

    target = ChatRepository.migration_manifest()
    allowed_baselines = (
        load_source_profile()["migrations"]["vka_chat"],
        _chat_pre_004_manifest(),
        target,
    )
    identity = _local_chat_migration_identity(root, config_value)
    required = {
        "format",
        "status",
        "prepared_at",
        "root",
        "device",
        "inode",
        "system_id",
        "baseline_ledger",
        "baseline_ledger_sha256",
        "target_manifest_sha256",
        "baseline_data_projection",
        "baseline_knowledge_proposals_schema",
        "previous_v1_artifacts_sha256",
    }
    previous = intent.get("previous_v1_artifacts_sha256") if type(intent) is dict else None
    table_schema = (
        intent.get("baseline_knowledge_proposals_schema") if type(intent) is dict else None
    )
    if (
        type(intent) is not dict
        or set(intent) != required
        or _migration_canonical_bytes(intent) != raw
        or intent.get("format") != "vka-local-chat-migration-intent-v2"
        or intent.get("status") != "prepared"
        or any(intent.get(key) != value for key, value in identity.items())
        or intent.get("baseline_ledger") not in allowed_baselines
        or intent.get("baseline_ledger_sha256")
        != _migration_json_sha256(intent["baseline_ledger"])
        or intent.get("target_manifest_sha256") != _migration_json_sha256(target)
        or type(table_schema) is not dict
        or set(table_schema) != {"exists", "sha256"}
        or type(table_schema.get("exists")) is not bool
        or not _valid_sha256(table_schema.get("sha256"))
        or (
            not table_schema["exists"]
            and table_schema["sha256"] != hashlib.sha256(b"").hexdigest()
        )
        or type(previous) is not dict
        or set(previous) != {"intent", "report"}
        or any(
            digest is not None and not _valid_sha256(digest)
            for digest in previous.values()
        )
    ):
        fail("migration_chat_intent_invalid")
    _parse_aware_timestamp(intent.get("prepared_at"), "migration_chat_intent_invalid")
    _validate_chat_data_projection(
        intent.get("baseline_data_projection"),
        "migration_chat_intent_invalid",
        allow_pre_004=False,
    )
    for name, path_func in (
        ("intent", _local_chat_migration_intent_path),
        ("report", _local_chat_migration_report_path),
    ):
        previous_raw = _read_optional_private(path_func(root), limit=16 * 1024**2)
        actual = hashlib.sha256(previous_raw).hexdigest() if previous_raw is not None else None
        if actual != previous[name]:
            fail("migration_chat_intent_invalid")
    return intent, hashlib.sha256(raw).hexdigest()


def _verify_local_chat_migration_v2_report(root, config_value):
    path = _local_chat_migration_v2_report_path(root)
    raw = read_private(path, limit=16 * 1024**2)
    report = parse_json(raw)
    identity = _local_chat_migration_identity(root, config_value)
    required = {
        "format",
        "status",
        "generated_at",
        "root",
        "device",
        "inode",
        "system_id",
        "baseline_ledger",
        "baseline_ledger_sha256",
        "target_manifest_sha256",
        "baseline_intent_sha256",
        "migration_state",
        "preservation",
    }
    if (
        type(report) is not dict
        or set(report) != required
        or _migration_canonical_bytes(report) != raw
        or report.get("format") != "vka-local-chat-migration-report-v2"
        or report.get("status") != "verified"
        or any(report.get(key) != value for key, value in identity.items())
        or report.get("baseline_ledger_sha256")
        != _migration_json_sha256(report.get("baseline_ledger"))
    ):
        fail("migration_chat_report_invalid")
    _parse_aware_timestamp(report.get("generated_at"), "migration_chat_report_invalid")
    intent, intent_sha256 = _verify_local_chat_migration_v2_intent(root, config_value)
    from vka_core.chat_store import ChatRepository

    target = ChatRepository.migration_manifest()
    if (
        report.get("baseline_intent_sha256") != intent_sha256
        or report.get("baseline_ledger") != intent["baseline_ledger"]
        or report.get("target_manifest_sha256") != _migration_json_sha256(target)
    ):
        fail("migration_chat_report_invalid")
    _validate_chat_migration_state(report.get("migration_state"))
    if report.get("preservation") != {
        "before": intent["baseline_data_projection"],
        "after": report["migration_state"]["data_projection"],
        "status": "match",
    }:
        fail("migration_chat_report_invalid")
    _assert_chat_migration_preservation(
        intent["baseline_data_projection"],
        report["migration_state"]["data_projection"],
        "migration_chat_report_invalid",
    )
    return report, hashlib.sha256(raw).hexdigest(), intent


def migrate_chat_local(args):
    """Upgrade a stopped local chat database with a resumable v2 proof."""
    from vka_core.chat_store import ChatRepository
    from vka_core.schema_upgrade import load_source_profile

    root = absolute(args.root)
    inspect_only = bool(args.inspect)
    if inspect_only:
        if args.confirm_root is not None or args.expected_chat_ledger_sha256 is not None:
            fail("migration_chat_confirmation_mismatch")
    elif (
        args.confirm_root != str(root)
        or not _valid_sha256(args.expected_chat_ledger_sha256)
    ):
        fail("migration_chat_confirmation_mismatch")

    with locked_stack(root):
        config_value = config(root)
        if (
            MIGRATION_CONFIG_KEY in config_value
            or config_value["restore_hold"]
            or not config_value["ready"]
        ):
            fail("migration_chat_normal_root_required")
        identity = _local_chat_migration_identity(root, config_value)
        spec = {
            "root": str(root),
            "pgdata": str(root / "pgdata"),
            "socket_dir": str(root / "socket"),
            "pg_bin": config_value["pg_bin"],
            "system_id": config_value["system_id"],
        }
        v2_intent_path = _local_chat_migration_v2_intent_path(root)
        v2_report_path = _local_chat_migration_v2_report_path(root)
        v2_intent_raw = _read_optional_private(v2_intent_path, limit=16 * 1024**2)
        v2_report_raw = _read_optional_private(v2_report_path, limit=16 * 1024**2)
        resume_incomplete = v2_intent_raw is not None and v2_report_raw is None
        admission_state = (
            None
            if v2_report_raw is not None or inspect_only
            else {"preserve_closed_on_error": resume_incomplete}
        )
        if resume_incomplete:
            _verify_local_chat_migration_v2_intent(root, config_value)
        assert_source_runtime_stopped(
            spec,
            config_value["api_port"],
            config_value["redis_bin"],
            allow_postgres=resume_incomplete,
        )

        already_current_result = None
        with _migration_root_database(
            root,
            config_value,
            config_value["system_id"],
            final_admission=(None if v2_report_raw is not None or inspect_only else False),
            close_admission=True,
            admission_state=admission_state,
        ) as (conn, initial_admission):
            if type(initial_admission) is not bool:
                fail("migration_database_admission_unavailable")
            if _source_database_client_count(conn):
                fail("source_database_clients_present")
            conn.execute("SELECT pg_advisory_xact_lock(846271930131)")
            chat_tables = [
                name
                for name in _CHAT_MIGRATION_TABLES
                if conn.execute("SELECT to_regclass(%s)", (f"vka_chat.{name}",)).fetchone()[0]
                is not None
            ]
            conn.execute(
                sql.SQL("LOCK TABLE {} IN SHARE MODE").format(
                    sql.SQL(",").join(
                        sql.Identifier("vka_chat", name) for name in (*chat_tables, "migrations")
                    )
                )
            )
            if _source_database_client_count(conn):
                fail("source_database_clients_present")
            verify_migrations(conn, exclude_schemas={"vka_chat"})
            ledger_rows = conn.execute(
                "SELECT version,checksum FROM vka_chat.migrations ORDER BY version"
            ).fetchall()
            current_ledger = {
                (row["version"] if isinstance(row, Mapping) else row[0]): (
                    row["checksum"] if isinstance(row, Mapping) else row[1]
                )
                for row in ledger_rows
            }
            current_ledger_sha256 = _migration_json_sha256(current_ledger)
            current_data = _chat_data_projection(conn)
            current_table_schema = _knowledge_proposal_table_schema(conn)
            target_manifest = ChatRepository.migration_manifest()
            allowed_baselines = (
                load_source_profile()["migrations"]["vka_chat"],
                _chat_pre_004_manifest(),
                target_manifest,
            )
            if current_ledger not in allowed_baselines:
                fail("migration_chat_ledger_mismatch")

            if v2_report_raw is not None:
                report, report_sha256, intent = _verify_local_chat_migration_v2_report(
                    root, config_value
                )
                expected_sha256 = intent["baseline_ledger_sha256"]
                if not inspect_only and args.expected_chat_ledger_sha256 != expected_sha256:
                    fail("migration_chat_confirmation_mismatch")
                current_state = _chat_migration_state(conn)
                if (
                    current_ledger != target_manifest
                    or _chat_migration_schema_projection(current_state)
                    != _chat_migration_schema_projection(report["migration_state"])
                    or current_state["data_projection"]
                    != report["migration_state"]["data_projection"]
                ):
                    fail("migration_chat_state_changed")
                return {
                    "status": "chat_migration_already_verified",
                    "root": str(root),
                    "report": str(v2_report_path),
                    "report_sha256": report_sha256,
                    "baseline_ledger_sha256": expected_sha256,
                }

            if v2_intent_raw is not None:
                intent, intent_sha256 = _verify_local_chat_migration_v2_intent(
                    root, config_value
                )
                expected_sha256 = intent["baseline_ledger_sha256"]
                if not inspect_only and args.expected_chat_ledger_sha256 != expected_sha256:
                    fail("migration_chat_confirmation_mismatch")
                if (
                    current_ledger not in (intent["baseline_ledger"], target_manifest)
                    or current_data != intent["baseline_data_projection"]
                ):
                    fail("migration_chat_data_changed")
                if current_ledger == intent["baseline_ledger"] and current_table_schema != intent[
                    "baseline_knowledge_proposals_schema"
                ]:
                    fail("migration_chat_state_changed")
            else:
                if inspect_only:
                    if current_ledger == target_manifest:
                        _chat_migration_state(conn)
                    return {
                        "status": "chat_migration_inspection_ready",
                        "root": str(root),
                        "current_ledger_sha256": current_ledger_sha256,
                        "target_manifest_sha256": _migration_json_sha256(target_manifest),
                        "upgrade_required": current_ledger != target_manifest,
                        "confirm_root": str(root),
                    }
                if args.expected_chat_ledger_sha256 != current_ledger_sha256:
                    fail("migration_chat_confirmation_mismatch")
                legacy_intent = _read_optional_private(
                    _local_chat_migration_intent_path(root), limit=16 * 1024**2
                )
                legacy_report = _read_optional_private(
                    _local_chat_migration_report_path(root), limit=16 * 1024**2
                )
                if (
                    current_ledger == target_manifest
                    and legacy_intent is None
                    and legacy_report is None
                ):
                    _chat_migration_state(conn)
                    already_current_result = {
                        "status": "chat_schema_already_current",
                        "root": str(root),
                        "ledger_sha256": current_ledger_sha256,
                    }
                else:
                    intent = _local_chat_migration_v2_intent(
                        identity,
                        current_ledger,
                        target_manifest,
                        current_data,
                        current_table_schema,
                        {
                            "intent": hashlib.sha256(legacy_intent).hexdigest()
                            if legacy_intent is not None
                            else None,
                            "report": hashlib.sha256(legacy_report).hexdigest()
                            if legacy_report is not None
                            else None,
                        },
                    )
                    intent_bytes = _migration_canonical_bytes(intent)
                    if len(intent_bytes) > 16 * 1024**2:
                        fail("migration_chat_intent_limit")
                    try:
                        _write_private_bytes(v2_intent_path, intent_bytes, create=True)
                    finally:
                        try:
                            v2_intent_path.lstat()
                        except FileNotFoundError:
                            pass
                        except OSError:
                            admission_state["preserve_closed_on_error"] = True
                            raise
                        else:
                            admission_state["preserve_closed_on_error"] = True
                    intent_sha256 = hashlib.sha256(intent_bytes).hexdigest()
                    expected_sha256 = intent["baseline_ledger_sha256"]

            if already_current_result is None:
                if inspect_only:
                    return {
                        "status": "chat_migration_inspection_ready",
                        "root": str(root),
                        "current_ledger_sha256": current_ledger_sha256,
                        "baseline_ledger_sha256": expected_sha256,
                        "target_manifest_sha256": _migration_json_sha256(target_manifest),
                        "upgrade_required": current_ledger != target_manifest,
                        "resume_intent_present": True,
                        "confirm_root": str(root),
                    }

                if current_ledger != target_manifest:
                    ChatRepository.migrate_on_connection(conn)
                    conn.commit()
                verify_migrations(conn)
                migration_state = _chat_migration_state(conn)
                if (
                    migration_state["data_projection"] != intent["baseline_data_projection"]
                    or migration_state["manifest"] != target_manifest
                    or migration_state["knowledge_proposals_schema"]["exists"] is not True
                ):
                    fail("migration_chat_data_changed")

        if already_current_result is not None:
            with _migration_root_database(
                root,
                config_value,
                config_value["system_id"],
                final_admission=initial_admission,
            ) as (conn, _):
                _chat_migration_state(conn)
            return already_current_result

        report = {
            "format": "vka-local-chat-migration-report-v2",
            "status": "verified",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            **identity,
            "baseline_ledger": intent["baseline_ledger"],
            "baseline_ledger_sha256": intent["baseline_ledger_sha256"],
            "target_manifest_sha256": _migration_json_sha256(target_manifest),
            "baseline_intent_sha256": intent_sha256,
            "migration_state": migration_state,
            "preservation": {
                "before": intent["baseline_data_projection"],
                "after": migration_state["data_projection"],
                "status": "match",
            },
        }
        report_bytes = _migration_canonical_bytes(report)
        if len(report_bytes) > 16 * 1024**2:
            fail("migration_chat_report_limit")
        _write_private_bytes(v2_report_path, report_bytes, create=True)
        with _migration_root_database(
            root,
            config_value,
            config_value["system_id"],
            final_admission=True,
        ) as (conn, _initial_admission):
            current_state = _chat_migration_state(conn)
            _assert_chat_migration_state_compatible(
                current_state, migration_state, require_data_match=False
            )
        return {
            "status": "chat_migration_verified",
            "root": str(root),
            "report": str(v2_report_path),
            "report_sha256": hashlib.sha256(report_bytes).hexdigest(),
            "baseline_ledger_sha256": intent["baseline_ledger_sha256"],
        }


def _migration_canonical_bytes(value):
    try:
        return (
            json.dumps(
                value,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
            + b"\n"
        )
    except (TypeError, ValueError, UnicodeEncodeError):
        fail("migration_activation_report_invalid")


def _migration_json_sha256(value):
    return hashlib.sha256(_migration_canonical_bytes(value)).hexdigest()


def _write_private_bytes(path, raw, *, create=False):
    """Publish private bytes atomically and fsync both file and containing root."""
    path = Path(path)
    parent = private(path.parent, directory=True)
    temp = parent / ("." + path.name + "-" + uuid4().hex)
    try:
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            if stream.write(raw) != len(raw):
                fail("migration_activation_durability_unknown")
            stream.flush()
            os.fsync(stream.fileno())
        if create:
            os.link(temp, path, follow_symlinks=False)
        else:
            os.replace(temp, path)
        dir_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except FileExistsError:
        fail("migration_activation_artifact_exists")
    except OSError:
        fail("migration_activation_durability_unknown")
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            fail("migration_activation_durability_unknown")
        try:
            dir_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            fail("migration_activation_durability_unknown")


def _read_optional_private(path, *, limit=2 * 1024**2):
    path = Path(path)
    try:
        path.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        fail("migration_activation_artifact_invalid")
    return read_private(path, limit=limit)


def _migration_restore_socket_directory(socket_dir):
    socket_dir = Path(socket_dir)
    try:
        info = socket_dir.lstat()
    except OSError:
        fail("migration_database_socket_state_unverified")
    if (
        info.st_uid != os.getuid()
        or not stat.S_ISDIR(info.st_mode)
        or stat.S_IMODE(info.st_mode) not in {0, 0o700}
    ):
        fail("migration_database_socket_state_unverified")
    if stat.S_IMODE(info.st_mode) == 0:
        try:
            os.chmod(socket_dir, 0o700)
            dir_fd = os.open(socket_dir.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            fail("migration_database_socket_state_unverified")


def _migration_remove_stale_socket_files(socket_dir):
    socket_dir = private(Path(socket_dir), directory=True)
    allowed = {".s.PGSQL.5432", ".s.PGSQL.5432.lock"}
    changed = False
    try:
        for entry in socket_dir.iterdir():
            if entry.name not in allowed:
                fail("source_postgres_socket_not_clean")
            info = entry.lstat()
            expected_type = (
                stat.S_ISSOCK(info.st_mode)
                if entry.name == ".s.PGSQL.5432"
                else stat.S_ISREG(info.st_mode)
            )
            if (
                info.st_uid != os.getuid()
                or not expected_type
                or stat.S_IMODE(info.st_mode) & 0o077
            ):
                fail("source_postgres_socket_not_clean")
            entry.unlink()
            changed = True
        if changed:
            dir_fd = os.open(socket_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
    except OSError:
        fail("source_postgres_socket_not_clean")


def _normalise_json_value(value):
    from datetime import date, datetime
    from decimal import Decimal
    from uuid import UUID

    if isinstance(value, dict):
        return {str(key): _normalise_json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalise_json_value(item) for item in value]
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if value is None or type(value) in (str, int, bool):
        return value
    fail("migration_billing_projection_invalid")


def _migration_billing_projection(conn):
    projection = {}
    total_bytes = 0
    for name, table, order in (
        ("accounts", "vka_billing.accounts", "owner_id"),
        ("months", "vka_billing.months", "owner_id, month"),
        ("grants", "vka_billing.grants", "owner_id, topic_id"),
        ("operations", "vka_billing.operations", "operation_id"),
        ("receipts", "vka_billing.receipts", "owner_id, receipt_key"),
    ):
        try:
            cursor = conn.execute(
                f"SELECT to_jsonb(row_value) FROM {table} AS row_value ORDER BY {order}"
            )
            rows = []
            while batch := cursor.fetchmany(256):
                for row in batch:
                    value = _normalise_json_value(row[0])
                    total_bytes += len(_migration_canonical_bytes(value))
                    if total_bytes > 16 * 1024**2:
                        fail("migration_billing_projection_limit")
                    rows.append(value)
        except LocalError:
            raise
        except Exception:
            fail("migration_billing_projection_invalid")
        projection[name] = rows
    return projection


def _migration_billing_projection_sha256(projection):
    return _migration_json_sha256(projection)


def _migration_billing_post_projection(projection):
    value = json.loads(json.dumps(projection))
    for row in value["accounts"]:
        if row["version"] >= 2**63 - 1:
            fail("migration_billing_version_exhausted")
        row["version"] += 1
        row["frozen"] = True
    for row in value["grants"]:
        if row["version"] >= 2**63 - 1:
            fail("migration_billing_version_exhausted")
        row["version"] += 1
        row["active"] = False
    return value


def _migration_billing_activation_gates(projection):
    if any(row["state"] in {"dispatching", "unknown"} for row in projection["operations"]):
        fail("migration_billing_unsettled_operation")
    if any(Decimal(row["reserved"]) != 0 for row in projection["months"]):
        fail("migration_billing_reserved_balance")
    if any(Decimal(row["reserved"]) != 0 for row in projection["grants"]):
        fail("migration_billing_reserved_balance")


@contextmanager
def _migration_root_database(
    root,
    config_value,
    expected_system_id,
    *,
    final_admission,
    close_admission=False,
    admission_state=None,
):
    """Open one owned PG17 root in maintenance-only mode for one bounded operation."""
    root = Path(root)
    spec = {
        "root": str(root),
        "pgdata": str(root / "pgdata"),
        "socket_dir": str(root / "socket"),
        "pg_bin": config_value["pg_bin"],
        "system_id": expected_system_id,
    }
    if final_admission is not None and type(final_admission) is not bool:
        fail("migration_database_admission_invalid")
    if admission_state is not None and (
        type(admission_state) is not dict
        or set(admission_state) != {"preserve_closed_on_error"}
        or type(admission_state["preserve_closed_on_error"]) is not bool
    ):
        fail("migration_database_admission_invalid")
    # A previous process may have died after restricting this directory. Restore
    # its validated private mode before checking the postmaster PID so stale-PID
    # recovery cannot strand the owned root at mode 000.
    _migration_restore_socket_directory(spec["socket_dir"])
    if _migration_pg_running(spec):
        _source_system_id(spec)
        socket_dir = Path(spec["socket_dir"])
        private(socket_dir, directory=True)
        try:
            try:
                maintenance = psycopg.connect(
                    _migration_maintenance_dsn(root),
                    options="-c search_path=pg_catalog -c statement_timeout=5000",
                )
            except psycopg.OperationalError:
                # A prior smart-shutdown attempt may still be draining sessions;
                # PostgreSQL rejects fresh connections in that state. Reissuing
                # smart stop is safe and waits for the same owned postmaster.
                maintenance = None
            if maintenance is not None:
                with maintenance:
                    for check in range(3):
                        if _source_database_client_count(maintenance):
                            fail("migration_database_clients_present")
                        if check < 2:
                            time.sleep(0.05)
            with defer_signals():
                # Smart shutdown closes admission across every active listener
                # and waits for existing client sessions to disconnect. The
                # preceding count provides a fast refusal for visible clients;
                # smart mode protects the race after that count and in-flight
                # connection attempts without forcibly disconnecting them.
                _migration_pg_control(
                    spec,
                    "-m",
                    "smart",
                    "-w",
                    "-t",
                    "90",
                    "stop",
                    timeout=100,
                )
        except BaseException:
            _migration_restore_socket_directory(socket_dir)
            if not _migration_pg_running(spec):
                _migration_remove_stale_socket_files(socket_dir)
            raise
        _source_status_stopped(spec)
        _migration_remove_stale_socket_files(socket_dir)
    else:
        _migration_remove_stale_socket_files(spec["socket_dir"])
    _source_status_stopped(spec)
    _source_socket_clean(spec)
    _source_validate_postgres(spec, config_value["pg_config"])
    assert_source_runtime_stopped(spec, config_value["api_port"], config_value["redis_bin"])
    started = False
    connection = None
    initial_admission = None
    operation_failed = False
    try:
        with defer_signals():
            _migration_pg_control(
                spec, "-l", str(root / "postgres.log"), "-w", "start", timeout=90
            )
        started = True
        with psycopg.connect(
            _migration_maintenance_dsn(root),
            options="-c search_path=pg_catalog -c statement_timeout=5000",
        ) as maintenance:
            actual = str(
                maintenance.execute("SELECT system_identifier FROM pg_control_system()")
                .fetchone()[0]
            )
        if actual != expected_system_id:
            fail("migration_database_identity_mismatch")
        initial_admission = _root_database_admission(root)
        if not initial_admission:
            _set_root_database_admission(root, True)
        connection = migration_connect(root)
        if final_admission is False or close_admission:
            # Stop new application sessions before counting existing clients.
            # The verifier connection remains usable while ALTER DATABASE
            # prevents a client from entering between the count and row hash.
            _set_root_database_admission(root, False)
            if _source_database_client_count(connection):
                fail("migration_database_clients_present")
        yield connection, initial_admission
    except BaseException:
        operation_failed = True
        raise
    finally:
        cleanup_error = None
        if connection is not None:
            try:
                connection.rollback()
                connection.close()
            except Exception:
                cleanup_error = "migration_database_transaction_reset_failed"
        if started or (Path(spec["pgdata"]) / "postmaster.pid").exists():
            restore_admission = initial_admission if final_admission is None else final_admission
            if (
                operation_failed
                and final_admission is False
                and admission_state is not None
                and not admission_state["preserve_closed_on_error"]
            ):
                restore_admission = initial_admission
            if restore_admission is not None:
                try:
                    if _root_database_admission(root) is not restore_admission:
                        _set_root_database_admission(root, restore_admission)
                except Exception:
                    cleanup_error = (
                        cleanup_error or "migration_database_admission_recovery_required"
                    )
            try:
                with defer_signals():
                    _migration_pg_control(
                        spec,
                        "-m",
                        "smart",
                        "-w",
                        "-t",
                        "90",
                        "stop",
                        timeout=100,
                    )
            except Exception:
                cleanup_error = cleanup_error or "migration_postgres_stop_unverified"
        try:
            _source_status_stopped(spec)
            if (Path(spec["pgdata"]) / "postmaster.pid").exists():
                cleanup_error = cleanup_error or "migration_postgres_stop_unverified"
            _source_socket_clean(spec)
            _source_system_id(spec)
        except Exception:
            cleanup_error = cleanup_error or "migration_postgres_stop_unverified"
        if cleanup_error:
            fail(cleanup_error)


def _migration_activation_report_path(root):
    return Path(root) / "migration-activation-report.json"


def _migration_config_projection_sha256(config_value):
    value = {key: item for key, item in config_value.items() if key != MIGRATION_CONFIG_KEY}
    return _migration_json_sha256(value)


def _redact_activation_spec(value):
    if isinstance(value, dict):
        return {
            key: (
                "[redacted]"
                if any(part in key.lower() for part in ("secret", "token", "password", "api_key"))
                else _redact_activation_spec(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_activation_spec(item) for item in value]
    return value


def _activation_billing_summary(projection):
    grants = []
    for row in projection["grants"]:
        spec_raw = _migration_canonical_bytes(row["spec"])
        grants.append(
            {
                "owner_id": row["owner_id"],
                "topic_id": row["topic_id"],
                "version": row["version"],
                "active": row["active"],
                "spec": _redact_activation_spec(row["spec"]),
                "spec_sha256": hashlib.sha256(spec_raw).hexdigest(),
                "expires_at": row["expires_at"],
                "spent": row["spent"],
                "reserved": row["reserved"],
            }
        )
    return {
        "accounts": projection["accounts"],
        "months": projection["months"],
        "grants": grants,
        "operation_count": len(projection["operations"]),
        "operation_states": {
            state: sum(row["state"] == state for row in projection["operations"])
            for state in ("dispatching", "unknown", "settled", "released")
        },
        "receipt_count": len(projection["receipts"]),
        "receipt_projection_sha256": _migration_json_sha256(projection["receipts"]),
    }


_ACTIVATION_REPORT_KEYS = {
    "format",
    "status",
    "generated_at",
    "verified_receipt_sha256",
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
    "chat_migration_report_sha256",
    "source_admission_marker_sha256",
    "database_admission",
    "billing_projection_sha256",
    "billing_projection",
    "billing_activation_gates",
    "deletion_projection_sha256",
    "privacy_projection_sha256",
    "confirmation",
}
_ACTIVATION_BILLING_SUMMARY_KEYS = {
    "accounts",
    "months",
    "grants",
    "operation_count",
    "operation_states",
    "receipt_count",
    "receipt_projection_sha256",
}


def _assert_activation_report_matches(receipt, report, report_sha256, source_root, target_root):
    report_format = report.get("format") if type(report) is dict else None
    expected_keys = (
        _ACTIVATION_REPORT_KEYS
        if report_format == "vka-migration-activation-report-v2"
        else _ACTIVATION_REPORT_KEYS - {"chat_migration_report_sha256"}
    )
    if (
        type(report) is not dict
        or set(report) != expected_keys
        or not _valid_sha256(report_sha256)
        or _migration_json_sha256(report) != report_sha256
        or report_format
        not in {
            "vka-migration-activation-report-v1",
            "vka-migration-activation-report-v2",
        }
        or report.get("status") != "ready"
        or type(report.get("generated_at")) is not str
        or not _valid_sha256(report.get("verified_receipt_sha256"))
        or report.get("source_config_sha256") != receipt["source_config_sha256"]
        or report.get("source_root") != str(source_root)
        or report.get("target_root") != str(target_root)
        or report.get("source_device") != receipt["source_device"]
        or report.get("source_inode") != receipt["source_inode"]
        or report.get("source_system_id") != receipt["source_system_id"]
        or report.get("target_device") != receipt["target_device"]
        or report.get("target_inode") != receipt["target_inode"]
        or report.get("target_system_id") != receipt["target_system_id"]
        or report.get("profile_sha256") != receipt["profile_sha256"]
        or report.get("preflight_report_sha256") != receipt["preflight_report_sha256"]
        or report.get("backup_manifest_sha256") != receipt["backup_manifest_sha256"]
        or report.get("backup_dump_sha256") != receipt["backup_dump_sha256"]
        or report.get("audit_report_sha256") != receipt["audit_report_sha256"]
        or (
            report_format == "vka-migration-activation-report-v2"
            and not _valid_sha256(report.get("chat_migration_report_sha256"))
        )
        or report.get("deletion_projection_sha256") != receipt["source_removals_sha256"]
        or report.get("privacy_projection_sha256") != receipt["privacy_projection_sha256"]
        or not _valid_sha256(report.get("source_admission_marker_sha256"))
        or not _valid_sha256(report.get("billing_projection_sha256"))
        or report.get("database_admission") != {"source": "closed", "target": "closed"}
        or report.get("billing_activation_gates")
        != {
            "dispatching_or_unknown_operations": 0,
            "reserved_month_balances": 0,
            "reserved_grant_balances": 0,
            "provider_calls_performed": False,
            "provider_authorization_granted": False,
        }
        or report.get("confirmation")
        != {
            "required_report_sha256": "<report_sha256>",
            "required_target_root": str(target_root),
            "external_calls_or_supplier_switch": False,
        }
    ):
        fail("migration_activation_report_mismatch")
    projection = report["billing_projection"]
    if (
        type(projection) is not dict
        or set(projection) != _ACTIVATION_BILLING_SUMMARY_KEYS
        or type(projection["accounts"]) is not list
        or type(projection["months"]) is not list
        or type(projection["grants"]) is not list
        or type(projection["operation_count"]) is not int
        or projection["operation_count"] < 0
        or type(projection["operation_states"]) is not dict
        or set(projection["operation_states"])
        != {"dispatching", "unknown", "settled", "released"}
        or any(
            type(value) is not int or value < 0
            for value in projection["operation_states"].values()
        )
        or type(projection["receipt_count"]) is not int
        or projection["receipt_count"] < 0
        or not _valid_sha256(projection["receipt_projection_sha256"])
        or sum(projection["operation_states"].values()) != projection["operation_count"]
        or any(type(row) is not dict for row in projection["accounts"] + projection["months"])
        or any(
            type(row) is not dict
            or set(row)
            != {
                "owner_id",
                "topic_id",
                "version",
                "active",
                "spec",
                "spec_sha256",
                "expires_at",
                "spent",
                "reserved",
            }
            or not _valid_sha256(row["spec_sha256"])
            or _redact_activation_spec(row["spec"]) != row["spec"]
            for row in projection["grants"]
        )
    ):
        fail("migration_activation_report_mismatch")


def _assert_activation_report_billing(report, projection):
    if (
        report.get("billing_projection_sha256")
        != _migration_billing_projection_sha256(projection)
        or report.get("billing_projection") != _activation_billing_summary(projection)
    ):
        fail("migration_activation_report_mismatch")


def migrate_activation_report(args):
    """Write a private, receipt-bound activation review artifact."""
    from vka_core.migration_receipt import assert_root_identity, read_receipt

    target_root = absolute(args.root)
    receipt, initial_digest = read_receipt(target_root)
    if (
        not _valid_sha256(args.expected_receipt_sha256)
        or args.expected_receipt_sha256 != initial_digest
    ):
        fail("migration_receipt_stale_write")
    source_root = absolute(Path(receipt["source_root"]))
    with locked_roots(source_root, target_root):
        receipt, digest = _resolve_migration_receipt_update(target_root)
        if digest != initial_digest or receipt["phase"] != "verified":
            fail("migration_phase_rejected")
        _assert_migration_receipt_update_clear(target_root)
        assert_root_identity(receipt, "source", source_root)
        assert_root_identity(receipt, "target", target_root)
        if receipt["manual_recovery_required"] or any(receipt["activation_steps"].values()):
            fail("migration_phase_rejected")
        source_raw = read_private(source_root / "local.json")
        source_config = parse_json(source_raw)
        target_config = _migration_recovery_target_config(target_root, receipt)
        if (
            hashlib.sha256(source_raw).hexdigest() != receipt["source_config_sha256"]
            or type(source_config) is not dict
            or source_config.get("restore_hold") is not False
            or target_config.get("restore_hold") is not True
        ):
            fail("migration_activation_source_changed")
        identity = _migration_admission_identity_from_receipt(receipt)
        marker = _migration_admission_marker(source_root, identity)
        if marker["state"] != "closed":
            fail("migration_admission_recovery_required")
        marker_digest = sha_file(source_root / "migration-admission.json", 16 * 1024)["sha256"]
        audit = _verify_migration_audit_report(target_root, receipt)
        if audit["database_admission"]["marker_sha256"] != marker_digest:
            fail("migration_audit_report_invalid")
        chat_report, chat_report_sha256 = _verify_chat_migration_report(
            target_root, receipt, digest, marker_digest
        )
        source_spec = {
            "root": str(source_root),
            "pgdata": str(source_root / "pgdata"),
            "socket_dir": str(source_root / "socket"),
            "pg_bin": source_config["pg_bin"],
            "system_id": receipt["source_system_id"],
        }
        _source_status_stopped(source_spec)
        _source_socket_clean(source_spec)
        with _migration_root_database(
            source_root,
            source_config,
            receipt["source_system_id"],
            final_admission=False,
        ) as (_source_conn, source_admission):
            if source_admission is not False:
                fail("migration_database_admission_recovery_required")
        with _migration_root_database(
            target_root,
            target_config,
            receipt["target_system_id"],
            final_admission=False,
        ) as (target_conn, target_admission):
            if target_admission is not False:
                fail("migration_database_admission_recovery_required")
            if _chat_migration_state(target_conn) != chat_report["migration_state"]:
                fail("migration_chat_state_changed")
            projection = _migration_billing_projection(target_conn)
            _migration_billing_activation_gates(projection)
        projection_sha256 = _migration_billing_projection_sha256(projection)
        backup_path = source_root / "migration-original-local.json"
        try:
            backup_path.lstat()
        except FileNotFoundError:
            pass
        except OSError:
            fail("migration_activation_backup_invalid")
        else:
            fail("migration_activation_backup_exists")
        report = {
            "format": "vka-migration-activation-report-v2",
            "status": "ready",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "verified_receipt_sha256": digest,
            "source_root": str(source_root),
            "source_device": receipt["source_device"],
            "source_inode": receipt["source_inode"],
            "source_system_id": receipt["source_system_id"],
            "source_config_sha256": receipt["source_config_sha256"],
            "target_root": str(target_root),
            "target_device": receipt["target_device"],
            "target_inode": receipt["target_inode"],
            "target_system_id": receipt["target_system_id"],
            "profile_sha256": receipt["profile_sha256"],
            "preflight_report_sha256": receipt["preflight_report_sha256"],
            "backup_manifest_sha256": receipt["backup_manifest_sha256"],
            "backup_dump_sha256": receipt["backup_dump_sha256"],
            "audit_report_sha256": receipt["audit_report_sha256"],
            "chat_migration_report_sha256": chat_report_sha256,
            "source_admission_marker_sha256": marker_digest,
            "database_admission": {"source": "closed", "target": "closed"},
            "billing_projection_sha256": projection_sha256,
            "billing_projection": _activation_billing_summary(projection),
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
                "required_target_root": str(target_root),
                "external_calls_or_supplier_switch": False,
            },
        }
        _assert_activation_report_matches(
            receipt,
            report,
            _migration_json_sha256(report),
            source_root,
            target_root,
        )
        path = _migration_activation_report_path(target_root)
        try:
            path.lstat()
        except FileNotFoundError:
            pass
        else:
            private(path)
        raw = _migration_canonical_bytes(report)
        if len(raw) > 16 * 1024**2:
            fail("migration_activation_report_limit")
        _write_private_bytes(path, raw)
        report_sha256 = hashlib.sha256(raw).hexdigest()
        return {
            "status": "activation_report_ready",
            "report": str(path),
            "report_sha256": report_sha256,
            "verified_receipt_sha256": digest,
            "accounts": len(projection["accounts"]),
            "grants": len(projection["grants"]),
        }


def _read_migration_activation_report(root):
    path = _migration_activation_report_path(root)
    raw = read_private(path, limit=16 * 1024**2)
    report = parse_json(raw)
    if type(report) is not dict or _migration_canonical_bytes(report) != raw:
        fail("migration_activation_report_invalid")
    return report, hashlib.sha256(raw).hexdigest()


def _activation_intent(receipt, step, precondition_sha256, postcondition_sha256):
    return {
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
        "target_system_id": receipt["target_system_id"],
        "report_sha256": receipt["activation_report_sha256"],
        "precondition_sha256": precondition_sha256,
        "postcondition_sha256": postcondition_sha256,
    }


def _store_activation_intent(root, receipt, digest, step, intent):
    existing = receipt["activation_intents"][step]
    if existing is not None:
        if existing != intent:
            fail("migration_activation_intent_changed")
        return receipt, digest
    updated_intents = dict(receipt["activation_intents"])
    updated_intents[step] = intent
    updated = dict(receipt, activation_intents=updated_intents)
    digest = _write_migration_receipt_and_config(root, updated, digest)
    return updated, digest


def _mark_activation_step(root, receipt, digest, step, *, source_held_config_sha256=None):
    if receipt["activation_steps"][step]:
        return receipt, digest
    steps = dict(receipt["activation_steps"])
    steps[step] = True
    updates = {"activation_steps": steps}
    if source_held_config_sha256 is not None:
        updates["source_held_config_sha256"] = source_held_config_sha256
    updated = dict(receipt, **updates)
    digest = _write_migration_receipt_and_config(root, updated, digest)
    return updated, digest


def _activation_manual_recovery(
    root, receipt, digest, code="migration_activation_recovery_required"
):
    if not receipt["manual_recovery_required"]:
        updated = dict(receipt, manual_recovery_required=True)
        _write_migration_receipt_and_config(root, updated, digest)
    fail(code)


def _activation_source_config(root, receipt):
    source_root = Path(receipt["source_root"])
    raw = read_private(source_root / "local.json")
    value = parse_json(raw)
    if (
        type(value) is not dict
        or set(value) != CONFIG_KEYS
        or value.get("root") != str(source_root)
        or value.get("system_id") != receipt["source_system_id"]
        or value.get("ready") is not True
    ):
        fail("migration_activation_source_changed")
    return raw, value


def _verify_pending_source_hold_write(source_root, receipt, source_raw, source_config):
    """Recognize only the exact source-config postcondition of an unmarked step 2."""
    step = "source_restore_hold_set"
    intent = receipt.get("activation_intents", {}).get(step)
    if (
        receipt["phase"] != "activation_pending"
        or receipt["activation_steps"][step]
        or type(intent) is not dict
        or hashlib.sha256(source_raw).hexdigest() != intent["postcondition_sha256"]
    ):
        return False
    backup_raw = _read_optional_private(Path(source_root) / "migration-original-local.json")
    if backup_raw is None or hashlib.sha256(backup_raw).hexdigest() != receipt[
        "source_config_sha256"
    ]:
        fail("migration_activation_backup_invalid")
    if intent["precondition_sha256"] != receipt["source_config_sha256"]:
        fail("migration_activation_source_changed")
    original = parse_json(backup_raw)
    held = dict(original, restore_hold=True)
    held_raw = _migration_canonical_bytes(held)
    if (
        source_raw != held_raw
        or source_config != held
        or hashlib.sha256(held_raw).hexdigest() != intent["postcondition_sha256"]
    ):
        fail("migration_activation_source_changed")
    return True


def _activation_target_config(root, receipt, digest):
    value = parse_json(read_private(Path(root) / "local.json"))
    if (
        type(value) is not dict
        or set(value) != CONFIG_KEYS | {MIGRATION_CONFIG_KEY}
        or value.get("root") != str(root)
        or value.get("system_id") != receipt["target_system_id"]
        or value.get(MIGRATION_CONFIG_KEY) != digest
    ):
        fail("migration_activation_target_changed")
    return value


def _run_activation_step_one(root, receipt, digest):
    step = "source_config_backup_saved"
    source_root = Path(receipt["source_root"])
    backup_path = source_root / "migration-original-local.json"
    source_raw, source_config = _activation_source_config(root, receipt)
    backup_raw = _read_optional_private(backup_path)
    if backup_raw is not None and hashlib.sha256(backup_raw).hexdigest() != receipt[
        "source_config_sha256"
    ]:
        _activation_manual_recovery(root, receipt, digest, "migration_activation_backup_invalid")
    if backup_raw is None and hashlib.sha256(source_raw).hexdigest() != receipt[
        "source_config_sha256"
    ]:
        _activation_manual_recovery(root, receipt, digest, "migration_activation_source_changed")
    original_raw = backup_raw or source_raw
    original = parse_json(original_raw)
    held = dict(original, restore_hold=True)
    held_raw = _migration_canonical_bytes(held)
    source_sha = hashlib.sha256(source_raw).hexdigest()
    if source_sha not in {
        receipt["source_config_sha256"],
        hashlib.sha256(held_raw).hexdigest(),
    } or source_config not in (original, held):
        _activation_manual_recovery(root, receipt, digest, "migration_activation_source_changed")
    if receipt["activation_intents"][step] is None:
        missing_sha = hashlib.sha256(b"missing").hexdigest()
        intent = _activation_intent(
            receipt, step, missing_sha, receipt["source_config_sha256"]
        )
        receipt, digest = _store_activation_intent(root, receipt, digest, step, intent)
    intent = receipt["activation_intents"][step]
    backup_raw = _read_optional_private(backup_path)
    if backup_raw is None:
        if hashlib.sha256(b"missing").hexdigest() != intent["precondition_sha256"]:
            _activation_manual_recovery(root, receipt, digest)
        _write_private_bytes(backup_path, source_raw, create=True)
        backup_raw = read_private(backup_path)
    if hashlib.sha256(backup_raw).hexdigest() != intent["postcondition_sha256"]:
        _activation_manual_recovery(root, receipt, digest, "migration_activation_backup_invalid")
    receipt, digest = _mark_activation_step(root, receipt, digest, step)
    return receipt, digest


def _run_activation_step_two(root, receipt, digest):
    step = "source_restore_hold_set"
    source_root = Path(receipt["source_root"])
    backup_path = source_root / "migration-original-local.json"
    try:
        backup_raw = read_private(backup_path)
    except Exception:
        _activation_manual_recovery(root, receipt, digest, "migration_activation_backup_invalid")
    if hashlib.sha256(backup_raw).hexdigest() != receipt["source_config_sha256"]:
        _activation_manual_recovery(root, receipt, digest, "migration_activation_backup_invalid")
    original = parse_json(backup_raw)
    held = dict(original, restore_hold=True)
    held_raw = _migration_canonical_bytes(held)
    if receipt["activation_intents"][step] is None:
        intent = _activation_intent(
            receipt,
            step,
            receipt["source_config_sha256"],
            hashlib.sha256(held_raw).hexdigest(),
        )
        receipt, digest = _store_activation_intent(root, receipt, digest, step, intent)
    intent = receipt["activation_intents"][step]
    source_raw, source_value = _activation_source_config(root, receipt)
    source_sha = hashlib.sha256(source_raw).hexdigest()
    held_sha = intent["postcondition_sha256"]
    if source_sha == intent["precondition_sha256"]:
        if source_value != original:
            _activation_manual_recovery(
                root, receipt, digest, "migration_activation_source_changed"
            )
        _write_private_bytes(source_root / "local.json", held_raw)
        source_raw, source_value = _activation_source_config(root, receipt)
        source_sha = hashlib.sha256(source_raw).hexdigest()
    elif source_sha == held_sha:
        if source_value != held:
            _activation_manual_recovery(
                root, receipt, digest, "migration_activation_source_changed"
            )
    else:
        _activation_manual_recovery(root, receipt, digest, "migration_activation_source_changed")
    if source_sha != held_sha:
        _activation_manual_recovery(root, receipt, digest, "migration_activation_source_changed")
    if (
        receipt["activation_steps"][step]
        and receipt["source_held_config_sha256"] != held_sha
    ):
        _activation_manual_recovery(root, receipt, digest, "migration_activation_source_changed")
    receipt, digest = _mark_activation_step(
        root, receipt, digest, step, source_held_config_sha256=held_sha
    )
    return receipt, digest


def _run_activation_step_three(root, receipt, digest, report):
    step = "target_billing_frozen_grants_disabled"
    target_root = Path(root)
    target_config = _activation_target_config(target_root, receipt, digest)
    if receipt["activation_intents"][step] is None:
        with _migration_root_database(
            target_root,
            target_config,
            receipt["target_system_id"],
            final_admission=False,
        ) as (conn, _initial_admission):
            projection = _migration_billing_projection(conn)
            _migration_billing_activation_gates(projection)
        pre_sha = _migration_billing_projection_sha256(projection)
        if pre_sha != report["billing_projection_sha256"]:
            _activation_manual_recovery(
                root, receipt, digest, "migration_activation_billing_changed"
            )
        _assert_activation_report_billing(report, projection)
        post_sha = _migration_billing_projection_sha256(
            _migration_billing_post_projection(projection)
        )
        intent = _activation_intent(receipt, step, pre_sha, post_sha)
        receipt, digest = _store_activation_intent(root, receipt, digest, step, intent)
    intent = receipt["activation_intents"][step]
    target_config = _activation_target_config(target_root, receipt, digest)
    with _migration_root_database(
        target_root,
        target_config,
        receipt["target_system_id"],
        final_admission=False,
    ) as (conn, _initial_admission):
        tables = (
            "vka_billing.accounts",
            "vka_billing.months",
            "vka_billing.grants",
            "vka_billing.operations",
            "vka_billing.receipts",
        )
        with conn.transaction():
            conn.execute(
                "LOCK TABLE " + ", ".join(tables) + " IN SHARE ROW EXCLUSIVE MODE"
            )
            projection = _migration_billing_projection(conn)
            current_sha = _migration_billing_projection_sha256(projection)
            if current_sha == intent["precondition_sha256"]:
                _migration_billing_activation_gates(projection)
                conn.execute(
                    "UPDATE vka_billing.accounts SET frozen=true,version=version+1"
                )
                conn.execute(
                    "UPDATE vka_billing.grants SET active=false,version=version+1"
                )
                after = _migration_billing_projection(conn)
                if _migration_billing_projection_sha256(after) != intent["postcondition_sha256"]:
                    _activation_manual_recovery(
                        root, receipt, digest, "migration_activation_billing_changed"
                    )
            elif current_sha == intent["postcondition_sha256"]:
                pass
            else:
                _activation_manual_recovery(
                    root, receipt, digest, "migration_activation_billing_changed"
                )
        # The projection read above opened an outer transaction, so this
        # transaction context commits only a savepoint. The database helper
        # rolls back any remaining transaction on exit; commit the verified
        # freeze before it tears the owned server down.
        conn.commit()
    receipt, digest = _mark_activation_step(root, receipt, digest, step)
    return receipt, digest


def _activation_admission_fingerprint(config_value, allow_connections):
    return _migration_json_sha256(
        {
            "config_projection_sha256": _migration_config_projection_sha256(config_value),
            "postgres_allow_connections": allow_connections,
        }
    )


def _pending_target_hold_clear_write(receipt, target_config):
    """Recognize the exact open-config postcondition before step 4 is recorded."""
    step = "target_restore_hold_cleared"
    if (
        receipt["phase"] != "activation_pending"
        or receipt["activation_steps"][step]
        or target_config.get("restore_hold") is not False
    ):
        return False
    intent = receipt["activation_intents"].get(step)
    if type(intent) is not dict:
        fail("migration_activation_target_changed")
    held_config = dict(target_config, restore_hold=True)
    open_config = dict(target_config, restore_hold=False)
    if (
        _activation_admission_fingerprint(held_config, False)
        != intent["precondition_sha256"]
        or _activation_admission_fingerprint(open_config, True)
        != intent["postcondition_sha256"]
    ):
        fail("migration_activation_target_changed")
    return True


def _run_activation_step_four(root, receipt, digest):
    step = "target_restore_hold_cleared"
    target_root = Path(root)
    target_config = _activation_target_config(target_root, receipt, digest)
    if receipt["activation_intents"][step] is None:
        with _migration_root_database(
            target_root,
            target_config,
            receipt["target_system_id"],
            final_admission=False,
        ) as (_conn, initial_admission):
            if initial_admission is not False or target_config.get("restore_hold") is not True:
                _activation_manual_recovery(root, receipt, digest)
        held_config = dict(target_config, restore_hold=True)
        open_config = dict(target_config, restore_hold=False)
        intent = _activation_intent(
            receipt,
            step,
            _activation_admission_fingerprint(held_config, False),
            _activation_admission_fingerprint(open_config, True),
        )
        receipt, digest = _store_activation_intent(root, receipt, digest, step, intent)
    intent = receipt["activation_intents"][step]
    target_config = _activation_target_config(target_root, receipt, digest)
    current_config_sha = _migration_config_projection_sha256(target_config)
    held_config = dict(target_config, restore_hold=True)
    open_config = dict(target_config, restore_hold=False)
    held_config_sha = _migration_config_projection_sha256(held_config)
    open_config_sha = _migration_config_projection_sha256(open_config)
    if (
        _activation_admission_fingerprint(held_config, False)
        != intent["precondition_sha256"]
        or _activation_admission_fingerprint(open_config, True)
        != intent["postcondition_sha256"]
    ):
        _activation_manual_recovery(root, receipt, digest, "migration_activation_target_changed")
    if current_config_sha not in {
        held_config_sha,
        open_config_sha,
    }:
        _activation_manual_recovery(root, receipt, digest, "migration_activation_target_changed")
    with _migration_root_database(
        target_root,
        target_config,
        receipt["target_system_id"],
        final_admission=True,
    ) as (_conn, initial_admission):
        if type(initial_admission) is not bool or (
            current_config_sha == held_config_sha and initial_admission is not False
        ):
            _activation_manual_recovery(root, receipt, digest)
        if current_config_sha == held_config_sha:
            target_config["restore_hold"] = False
            update_config(target_root, target_config)
    final_config = _activation_target_config(target_root, receipt, digest)
    if (
        final_config.get("restore_hold") is not False
        or _migration_config_projection_sha256(final_config)
        != open_config_sha
        or _activation_admission_fingerprint(final_config, True)
        != intent["postcondition_sha256"]
    ):
        _activation_manual_recovery(root, receipt, digest, "migration_activation_target_changed")
    receipt, digest = _mark_activation_step(root, receipt, digest, step)
    return receipt, digest


def _activation_commit_projection(
    receipt, source_config, target_config, marker_digest, phase, steps
):
    return {
        "phase": phase,
        "steps": steps,
        "source_root": receipt["source_root"],
        "source_device": receipt["source_device"],
        "source_inode": receipt["source_inode"],
        "source_system_id": receipt["source_system_id"],
        "target_root": receipt["target_root"],
        "target_device": receipt["target_device"],
        "target_inode": receipt["target_inode"],
        "target_system_id": receipt["target_system_id"],
        "source_held_config_sha256": hashlib.sha256(source_config).hexdigest(),
        "target_config_projection_sha256": _migration_config_projection_sha256(target_config),
        "source_admission_marker_sha256": marker_digest,
        "activation_report_sha256": receipt["activation_report_sha256"],
        "audit_report_sha256": receipt["audit_report_sha256"],
    }


def _run_activation_step_five(root, receipt, digest, source_root, report):
    from vka_core.migration_receipt import _ACTIVATION_STEPS, assert_root_identity

    step = "activated_phase_committed"
    source_config_raw, source_config = _activation_source_config(root, receipt)
    target_config = _activation_target_config(root, receipt, digest)
    if (
        source_config.get("restore_hold") is not True
        or hashlib.sha256(source_config_raw).hexdigest() != receipt["source_held_config_sha256"]
        or target_config.get("restore_hold") is not False
        or not all(receipt["activation_steps"][prior] for prior in _ACTIVATION_STEPS[:-1])
    ):
        _activation_manual_recovery(root, receipt, digest, "migration_activation_state_mismatch")
    assert_root_identity(receipt, "source", source_root)
    assert_root_identity(receipt, "target", root)
    identity = _migration_admission_identity_from_receipt(receipt)
    marker = _migration_admission_marker(source_root, identity)
    if marker["state"] != "closed":
        _activation_manual_recovery(root, receipt, digest, "migration_admission_recovery_required")
    marker_sha = sha_file(source_root / "migration-admission.json", 16 * 1024)["sha256"]
    if marker_sha != report["source_admission_marker_sha256"]:
        _activation_manual_recovery(root, receipt, digest, "migration_admission_state_changed")
    source_config_value = _activation_source_config(root, receipt)[1]
    with _migration_root_database(
        source_root,
        source_config_value,
        receipt["source_system_id"],
        final_admission=False,
    ) as (_conn, source_admission):
        if source_admission is not False:
            _activation_manual_recovery(root, receipt, digest)
    with _migration_root_database(
        root,
        target_config,
        receipt["target_system_id"],
        final_admission=True,
    ) as (_conn, target_admission):
        if target_admission is not True:
            _activation_manual_recovery(root, receipt, digest)
    if receipt["activation_intents"][step] is None:
        pre_steps = dict(receipt["activation_steps"])
        post_steps = dict(pre_steps, **{step: True})
        pre = _activation_commit_projection(
            receipt, source_config_raw, target_config, marker_sha,
            "activation_pending", pre_steps,
        )
        post = _activation_commit_projection(
            receipt, source_config_raw, target_config, marker_sha,
            "activated", post_steps,
        )
        intent = _activation_intent(
            receipt, step, _migration_json_sha256(pre), _migration_json_sha256(post)
        )
        receipt, digest = _store_activation_intent(root, receipt, digest, step, intent)
    intent = receipt["activation_intents"][step]
    pre_steps = dict(receipt["activation_steps"])
    post_steps = dict(pre_steps, **{step: True})
    pre = _activation_commit_projection(
        receipt, source_config_raw, target_config, marker_sha,
        "activation_pending", pre_steps,
    )
    post = _activation_commit_projection(
        receipt, source_config_raw, target_config, marker_sha,
        "activated", post_steps,
    )
    if _migration_json_sha256(post) != intent["postcondition_sha256"]:
        _activation_manual_recovery(root, receipt, digest, "migration_activation_state_mismatch")
    if _migration_json_sha256(pre) != intent["precondition_sha256"]:
        _activation_manual_recovery(root, receipt, digest, "migration_activation_state_mismatch")
    activated = dict(
        receipt,
        phase="activated",
        activation_steps=post_steps,
    )
    digest = _write_migration_receipt_and_config(root, activated, digest)
    return activated, digest


def migrate_activate(args):
    """Explicitly activate, or resume activation after an exact report confirmation."""
    from vka_core.migration_receipt import (
        _ACTIVATION_STEPS,
        assert_root_identity,
        read_receipt,
    )

    target_root = absolute(args.root)
    receipt, initial_digest = read_receipt(target_root)
    source_root = absolute(Path(receipt["source_root"]))
    if (
        not _valid_sha256(args.expected_receipt_sha256)
        or args.expected_receipt_sha256 != initial_digest
        or args.confirm_target_root != str(target_root)
    ):
        fail("migration_activation_confirmation_mismatch")
    if source_root == target_root:
        fail("migration_root_identity_conflict")
    with locked_roots(source_root, target_root):
        receipt, digest = read_receipt(target_root)
        if digest != initial_digest:
            fail("migration_receipt_stale_write")
        assert_root_identity(receipt, "source", source_root)
        assert_root_identity(receipt, "target", target_root)
        preflight_report, preflight_report_sha = _read_migration_activation_report(
            target_root
        )
        if (
            not _valid_sha256(args.expected_report_sha256)
            or args.expected_report_sha256 != preflight_report_sha
        ):
            fail("migration_activation_confirmation_mismatch")
        _assert_activation_report_matches(
            receipt,
            preflight_report,
            preflight_report_sha,
            source_root,
            target_root,
        )
        if receipt["phase"] in {"activation_pending", "activated"}:
            if preflight_report_sha != receipt["activation_report_sha256"]:
                fail("migration_activation_report_mismatch")
        elif preflight_report.get("verified_receipt_sha256") != digest:
            fail("migration_activation_report_mismatch")
        marker_digest = None
        if receipt["phase"] in {"verified", "activation_pending", "activated"}:
            marker_digest = _verify_activation_source_marker(
                source_root, target_root, receipt, preflight_report
            )
        if receipt["phase"] in {"activation_pending", "activated"}:
            _verify_legacy_chat_report_before_receipt_recovery(
                target_root, receipt, digest, marker_digest
            )
        elif (
            receipt["phase"] == "verified"
            and preflight_report["format"] == "vka-migration-activation-report-v2"
        ):
            _activation_chat_migration_report(target_root, receipt, preflight_report)
        receipt, digest = _resolve_migration_receipt_update(target_root)
        if digest != initial_digest:
            fail("migration_receipt_stale_write")
        _assert_migration_receipt_update_clear(target_root)
        assert_root_identity(receipt, "source", source_root)
        assert_root_identity(receipt, "target", target_root)
        report, report_file_sha = _read_migration_activation_report(target_root)
        if (
            not _valid_sha256(args.expected_report_sha256)
            or args.expected_report_sha256 != report_file_sha
        ):
            fail("migration_activation_confirmation_mismatch")
        _assert_activation_report_matches(
            receipt, report, report_file_sha, source_root, target_root
        )
        if receipt["phase"] in {"verified", "activation_pending", "activated"}:
            _verify_activation_source_marker(source_root, target_root, receipt, report)
        chat_report = _activation_chat_migration_report(target_root, receipt, report)
        if receipt["phase"] == "verified":
            if (
                report.get("verified_receipt_sha256") != digest
                or receipt["manual_recovery_required"]
                or any(receipt["activation_steps"].values())
                or any(
                    value is not None
                    for value in receipt.get("activation_intents", {}).values()
                )
            ):
                fail("migration_activation_report_mismatch")
            source_raw, source_config = _activation_source_config(target_root, receipt)
            target_config = _migration_recovery_target_config(target_root, receipt)
            if (
                hashlib.sha256(source_raw).hexdigest() != receipt["source_config_sha256"]
                or source_config.get("restore_hold") is not False
                or target_config.get("restore_hold") is not True
            ):
                fail("migration_activation_source_changed")
            with _migration_root_database(
                source_root, source_config, receipt["source_system_id"], final_admission=False
            ) as (_conn, source_admission):
                if source_admission is not False:
                    fail("migration_database_admission_recovery_required")
            with _migration_root_database(
                target_root, target_config, receipt["target_system_id"], final_admission=False
            ) as (conn, target_admission):
                if target_admission is not False:
                    fail("migration_database_admission_recovery_required")
                live_chat_state = _chat_migration_state(conn)
                if chat_report is not None:
                    _assert_chat_migration_state_compatible(
                        live_chat_state,
                        chat_report["migration_state"],
                        require_data_match=True,
                    )
                projection = _migration_billing_projection(conn)
                _migration_billing_activation_gates(projection)
            if (
                _migration_billing_projection_sha256(projection)
                != report["billing_projection_sha256"]
            ):
                fail("migration_activation_billing_changed")
            _assert_activation_report_billing(report, projection)
            _validate_migration_activation_assets(target_config, receipt)
            upgraded = dict(
                receipt,
                format=2,
                phase="activation_pending",
                activation_report_sha256=report_file_sha,
                activation_intents={step: None for step in _ACTIVATION_STEPS},
            )
            digest = _write_migration_receipt_and_config(target_root, upgraded, digest)
            receipt = upgraded
        elif receipt["phase"] in {"activation_pending", "activated"}:
            if (
                receipt["activation_report_sha256"] != report_file_sha
                or receipt["manual_recovery_required"]
            ):
                fail("migration_activation_report_mismatch")
            if receipt["phase"] == "activated":
                active_config = config(target_root)
                source_raw = read_private(source_root / "local.json")
                if (
                    active_config.get("restore_hold") is not False
                    or hashlib.sha256(source_raw).hexdigest()
                    != receipt["source_held_config_sha256"]
                ):
                    fail("migration_root_not_activated")
                with _migration_root_database(
                    target_root,
                    active_config,
                    receipt["target_system_id"],
                    final_admission=True,
                ) as (conn, initial_admission):
                    if type(initial_admission) is not bool:
                        fail("migration_database_admission_recovery_required")
                    live_chat_state = _chat_migration_state(conn)
                    if chat_report is not None:
                        _assert_chat_migration_state_compatible(
                            live_chat_state,
                            chat_report["migration_state"],
                            require_data_match=False,
                        )
                return {
                    "status": "already_activated",
                    "target_root": str(target_root),
                    "receipt_sha256": digest,
                    "activation_report_sha256": report_file_sha,
                }
            target_config = _activation_target_config(target_root, receipt, digest)
            _validate_migration_activation_assets(target_config, receipt)
            with _migration_root_database(
                target_root,
                target_config,
                receipt["target_system_id"],
                final_admission=None,
            ) as (conn, initial_admission):
                if type(initial_admission) is not bool:
                    fail("migration_database_admission_recovery_required")
                live_chat_state = _chat_migration_state(conn)
                if chat_report is not None:
                    _assert_chat_migration_state_compatible(
                        live_chat_state,
                        chat_report["migration_state"],
                        require_data_match=not receipt["activation_steps"][
                            "target_restore_hold_cleared"
                        ],
                    )
        else:
            fail("migration_phase_rejected")

        receipt, digest = _run_activation_step_one(target_root, receipt, digest)
        receipt, digest = _run_activation_step_two(target_root, receipt, digest)
        receipt, digest = _run_activation_step_three(target_root, receipt, digest, report)
        receipt, digest = _run_activation_step_four(target_root, receipt, digest)
        receipt, digest = _run_activation_step_five(
            target_root, receipt, digest, source_root, report
        )
        return {
            "status": "activated",
            "target_root": str(target_root),
            "receipt_sha256": digest,
            "activation_report_sha256": report_file_sha,
        }


def _remove_migration_admission_marker(source_root, receipt, expected_sha256):
    path = Path(source_root) / "migration-admission.json"
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        fail("migration_admission_recovery_required")
    identity = _migration_admission_identity_from_receipt(receipt)
    marker = _migration_admission_marker(source_root, identity)
    if (
        marker["state"] != "closed"
        or sha_file(path, 16 * 1024)["sha256"] != expected_sha256
    ):
        fail("migration_admission_state_changed")
    dir_fd = os.open(source_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.unlink(path.name, dir_fd=dir_fd)
        os.fsync(dir_fd)
    except OSError:
        fail("migration_admission_durability_unknown")
    finally:
        os.close(dir_fd)
    return True


def migrate_abort(args):
    """Abort only a clean verified migration and durably reopen the unchanged source."""
    from vka_core.migration_receipt import assert_root_identity, read_receipt

    target_root = absolute(args.root)
    receipt, initial_digest = read_receipt(target_root)
    source_root = absolute(Path(receipt["source_root"]))
    if (
        not _valid_sha256(args.expected_receipt_sha256)
        or args.expected_receipt_sha256 != initial_digest
        or args.confirm_source_root != str(source_root)
    ):
        fail("migration_abort_confirmation_mismatch")
    if source_root == target_root:
        fail("migration_root_identity_conflict")
    with locked_roots(source_root, target_root):
        receipt, digest = _resolve_migration_receipt_update(target_root)
        if digest != initial_digest:
            fail("migration_receipt_stale_write")
        _assert_migration_receipt_update_clear(target_root)
        assert_root_identity(receipt, "source", source_root)
        assert_root_identity(receipt, "target", target_root)
        if receipt["phase"] not in {"verified", "aborted"}:
            fail("migration_abort_phase_rejected")
        if receipt["manual_recovery_required"] or any(receipt["activation_steps"].values()):
            fail("migration_abort_phase_rejected")
        if any(
            value is not None
            for value in receipt.get("activation_intents", {}).values()
        ):
            fail("migration_abort_phase_rejected")
        source_raw, source_config = _activation_source_config(target_root, receipt)
        target_config = _migration_recovery_target_config(target_root, receipt)
        if (
            hashlib.sha256(source_raw).hexdigest() != receipt["source_config_sha256"]
            or source_config.get("restore_hold") is not False
            or target_config.get("restore_hold") is not True
        ):
            fail("migration_abort_source_changed")
        identity = _migration_admission_identity_from_receipt(receipt)
        marker_path = source_root / "migration-admission.json"
        audit = _verify_migration_audit_report(target_root, receipt)
        expected_marker_sha256 = audit["database_admission"]["marker_sha256"]
        marker_raw = _read_optional_private(marker_path, limit=16 * 1024)
        if receipt["phase"] == "verified":
            if marker_raw is None:
                fail("migration_admission_recovery_required")
            marker = _migration_admission_marker(source_root, identity)
            if (
                marker["state"] != "closed"
                or hashlib.sha256(marker_raw).hexdigest() != expected_marker_sha256
            ):
                fail("migration_abort_source_changed")
            source_admission = _migration_root_database(
                source_root,
                source_config,
                receipt["source_system_id"],
                final_admission=False,
            )
            with source_admission as (_conn, initial_source_admission):
                if initial_source_admission is not False:
                    fail("migration_database_admission_recovery_required")
            target_admission = _migration_root_database(
                target_root,
                target_config,
                receipt["target_system_id"],
                final_admission=False,
            )
            with target_admission as (_conn, initial_target_admission):
                if initial_target_admission is not False:
                    fail("migration_database_admission_recovery_required")
            aborted = dict(receipt, phase="aborted")
            digest = _write_migration_receipt_and_config(target_root, aborted, digest)
            receipt = aborted

        target_config = _activation_target_config(target_root, receipt, digest)
        with _migration_root_database(
            target_root,
            target_config,
            receipt["target_system_id"],
            final_admission=False,
        ) as (_conn, target_admission):
            if target_admission is not False:
                fail("migration_database_admission_recovery_required")

        # `aborted` is the durable forward recovery intent. Reopening source
        # admission and removing its marker are safe to repeat after a crash.
        with _migration_root_database(
            source_root,
            source_config,
            receipt["source_system_id"],
            final_admission=True,
        ) as (_conn, _initial_source_admission):
            pass
        _remove_migration_admission_marker(
            source_root, receipt, expected_marker_sha256
        )
        if hashlib.sha256(read_private(source_root / "local.json")).hexdigest() != receipt[
            "source_config_sha256"
        ]:
            fail("migration_abort_source_changed")
        return {
            "status": "aborted_source_reopened",
            "source_root": str(source_root),
            "target_root": str(target_root),
            "receipt_sha256": digest,
            "source_admission_marker_removed": not (
                source_root / "migration-admission.json"
            ).exists(),
        }


def _record_migration_service_started(root, config_value):
    if MIGRATION_CONFIG_KEY not in config_value:
        return config_value
    from vka_core.migration_receipt import read_receipt

    receipt, digest = read_receipt(root)
    if receipt["phase"] != "activated" or receipt["manual_recovery_required"]:
        fail("migration_root_not_activated")
    if receipt["service_started_at"] is None:
        updated = dict(
            receipt,
            service_started_at=datetime.now(timezone.utc).isoformat(),
        )
        _write_migration_receipt_and_config(root, updated, digest)
    return config(root)


def _remove_empty_migration_reservation(root, expected_identity):
    """Remove only this invocation's untouched target directory reservation."""
    try:
        with locked(root):
            info = root.lstat()
            if (
                info.st_dev != expected_identity.st_dev
                or info.st_ino != expected_identity.st_ino
                or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o700
                or (root / "migration-state.json").exists()
                or (root / "migration-state.json").is_symlink()
            ):
                return
            entries = list(root.iterdir())
            if entries:
                if len(entries) != 1 or entries[0].name != "lifecycle.lock":
                    return
                lock_info = entries[0].lstat()
                if (
                    not stat.S_ISREG(lock_info.st_mode)
                    or lock_info.st_uid != os.getuid()
                    or stat.S_IMODE(lock_info.st_mode) != 0o600
                ):
                    return
                entries[0].unlink()
            root.rmdir()
            parent_fd = os.open(root.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(parent_fd)
            finally:
                os.close(parent_fd)
    except Exception:
        return


def migrate_restore(args):
    """Restore a verified backup under one total 30-minute wall-clock budget."""
    with _migration_wall_deadline(1800):
        return _migrate_restore_with_deadline(args)


@_migration_child_wait_scope
def _migrate_restore_with_deadline(args):
    """Restore a verified 0.37 backup into a new, held migration root."""
    from vka_core.migration_binding import build_privacy_manifests, build_source_removals
    from vka_core.migration_receipt import new_receipt, write_receipt
    from vka_core.migration_rows import compare_migration_rows
    from vka_core.migration_snapshot import compare_migration_snapshots, migration_snapshot
    from vka_core.schema_upgrade import source_profile_sha256, verify_source_database

    source, root = absolute(args.source_root), absolute(args.root)
    if root == source or source in root.parents or root in source.parents:
        fail("new_separate_migration_root_required")
    if root.exists() or root.is_symlink() or not root.parent.is_dir():
        fail("new_migration_root_required")
    input_paths = [
        absolute(args.preflight_report),
        absolute(args.manifest),
        absolute(args.dump),
        absolute(args.binding_report),
    ]
    if len(set(input_paths)) != len(input_paths) or any(
        path == source or source in path.parents or path == root or root in path.parents
        for path in input_paths
    ):
        fail("migration_input_path_conflict")
    # Validate the profile before reserving a target. Hash the large dump once
    # under both lifecycle locks, then again while copying it.
    manifest_raw = read_private(input_paths[1], limit=16 * 1024**2)
    try:
        manifest = parse_json(manifest_raw)
        from vka_core.schema_upgrade import verify_source_manifest

        verify_source_manifest(manifest, manifest.get("dump"))
    except (AttributeError, KeyError, TypeError, ValueError):
        fail("source_backup_manifest_rejected")
    manifest_sha256 = hashlib.sha256(manifest_raw).hexdigest()
    target_config = _migration_target_config(args, manifest)
    target_config["prerequisites"] = artifact_state(target_config)

    ownership = []
    reserved_identity = None
    receipt = None
    receipt_sha256 = None
    try:
        with defer_signals():
            with _migration_root_reservation(root) as reserved_identity:
                pass
        with locked_roots(source, root):
            _assert_migration_admission_clear(source)
            root_identity, source_config_sha256, source_config, source_spec, source_identity = (
                _source_binding_identity(source)
            )
            inputs = _source_backup_inputs(args)
            if inputs["manifest_sha256"] != manifest_sha256:
                fail("migration_input_changed")
            _validate_source_backup_inputs(inputs, source_identity)
            binding_raw = read_private(input_paths[3], limit=40 * 1024**2)
            binding, binding_sha256 = _validate_migration_binding_report(
                inputs,
                source_identity,
                binding_raw,
                args.expected_binding_sha256,
            )
            assert_source_runtime_stopped(
                source_spec, source_config["api_port"], source_config["redis_bin"]
            )
            if {path.name for path in root.iterdir()} != {"lifecycle.lock"}:
                fail("migration_target_reservation_changed")

            target_stat = root.stat()
            receipt = new_receipt(
                source={
                    "root": str(source),
                    "device": root_identity.st_dev,
                    "inode": root_identity.st_ino,
                    "system_id": source_spec["system_id"],
                    "config_sha256": source_config_sha256,
                },
                target={
                    "root": str(root),
                    "device": target_stat.st_dev,
                    "inode": target_stat.st_ino,
                    "system_id": None,
                },
                profile_sha256=source_profile_sha256(),
                preflight_report_sha256=hashlib.sha256(inputs["preflight_bytes"]).hexdigest(),
                backup_binding_sha256=binding_sha256,
                backup_manifest_sha256=inputs["manifest_sha256"],
                backup_dump_sha256=inputs["dump_digest"]["sha256"],
                backup_dump_bytes=inputs["dump_digest"]["bytes"],
                created_at=datetime.now(timezone.utc).isoformat(),
            )
            receipt = dict(
                receipt,
                source_removals_sha256=binding["source_removals"]["projection_sha256"],
                privacy_projection_sha256=binding["privacy_projection"]["projection_sha256"],
                backup_cleanup_sha256=(
                    binding["backup_cleanup"]["canonical_sha256"]
                    if binding["backup_cleanup"]["status"] == "validated"
                    else hashlib.sha256(b"vka-backup-cleanup-not-required-v1").hexdigest()
                ),
            )
            with defer_signals():
                receipt_sha256 = write_receipt(root, receipt, create=True)
            try:
                target_config = create_root(
                    root,
                    target_config,
                    reserved=True,
                    migration_state_sha256=receipt_sha256,
                )
                target_spec = {
                    "root": str(root), "pgdata": str(root / "pgdata"),
                    "socket_dir": str(root / "socket"), "pg_bin": target_config["pg_bin"],
                }
                target_spec["system_id"] = _read_source_system_id(target_spec)
                copied_dump = root / "restore-input.dump"
                _copy_migration_dump(args.dump, copied_dump, inputs["dump_digest"])
                with database(
                    target_config, verify=False,
                    migration_owner=(ownership, target_spec),
                ) as target_system_id:
                    receipt = dict(receipt, target_system_id=target_system_id)
                    with defer_signals():
                        receipt_sha256 = _write_migration_receipt_and_config(
                            root, receipt, receipt_sha256
                        )
                        target_config.update(
                            system_id=target_system_id,
                            **{MIGRATION_CONFIG_KEY: receipt_sha256},
                        )
                    env = dict(
                        clean_env(),
                        PGHOST=str(root / "socket"),
                        PGPORT=str(target_spec["runtime_port"]),
                        PGUSER="vka_local",
                        PGDATABASE="postgres",
                        PGCONNECT_TIMEOUT="3",
                    )
                    run_command(
                        [
                            binary(target_config, "pg_restore"),
                            "--exit-on-error",
                            "--single-transaction",
                            "--no-owner",
                            "--no-acl",
                            "--dbname=postgres",
                            str(copied_dump),
                        ],
                        env=env,
                        timeout=1800,
                    )
                    with source_database(
                        source_spec,
                        source_config["pg_config"],
                        migration_snapshot=True,
                        migration_owner=ownership,
                    ) as source_conn:
                        _source_preflight_snapshot(source_conn, source_spec["system_id"])
                        instance_id, purge_records = _source_privacy_records(source_conn)
                        source_removals = build_source_removals(
                            _source_removal_rows(source_conn),
                            {
                                "instance_id": instance_id,
                                "source_system_id": source_spec["system_id"],
                                "backup_manifest_sha256": inputs["manifest_sha256"],
                                "backup_dump_sha256": inputs["dump_digest"]["sha256"],
                            },
                        )
                        privacy_manifests = build_privacy_manifests(instance_id, purge_records)
                        if (
                            source_removals != binding["source_removals"]
                            or privacy_manifests != binding["privacy_manifests"]
                        ):
                            fail("migration_binding_source_projection_mismatch")
                        admission_marker = {
                            "format": 1,
                            "state": "closing",
                            "source_root": receipt["source_root"],
                            "source_device": receipt["source_device"],
                            "source_inode": receipt["source_inode"],
                            "source_system_id": receipt["source_system_id"],
                            "source_config_sha256": receipt["source_config_sha256"],
                            "target_root": receipt["target_root"],
                            "target_device": receipt["target_device"],
                            "target_inode": receipt["target_inode"],
                            "target_system_id": receipt["target_system_id"],
                        }
                        with migration_connect(
                            root, port=target_spec["runtime_port"]
                        ) as target_conn:
                            with _migration_writer_barrier(
                                source_conn,
                                target_conn,
                                source,
                                admission_marker,
                            ):
                                source_conn.execute(
                                    "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
                                )
                                target_conn.execute(
                                    "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
                                )
                                verify_source_database(target_conn)
                                source_snapshot = migration_snapshot(source_conn)
                                target_snapshot = migration_snapshot(target_conn)
                                snapshot_comparison = compare_migration_snapshots(
                                    source_snapshot, target_snapshot
                                )
                                snapshot_matches = snapshot_comparison["status"] == "exact_match"
                                source_conn.rollback()
                                target_conn.rollback()
                                row_comparison = None
                                row_comparison_error = None
                                if snapshot_matches:
                                    try:
                                        row_comparison = compare_migration_rows(
                                            source_conn, target_conn
                                        )
                                    except Exception as exc:
                                        source_conn.rollback()
                                        target_conn.rollback()
                                        row_comparison_error = (
                                            str(exc)
                                            if re.fullmatch(r"[a-z][a-z0-9_]{0,63}", str(exc))
                                            else "migration_rows_comparison_failed"
                                        )
                    privacy_key = secrets.token_bytes(32)
                    comparison_report = {
                        "format": "vka-migration-pre-restore-comparison-v1",
                        "status": (
                            "match"
                            if snapshot_matches
                            and row_comparison is not None
                            and row_comparison["status"] == "match"
                            else "mismatch"
                        ),
                        "source_snapshot_hmac_sha256": _migration_hmac(
                            source_snapshot, privacy_key, b"vka-migration-snapshot-v1\0"
                        ),
                        "target_snapshot_hmac_sha256": _migration_hmac(
                            target_snapshot, privacy_key, b"vka-migration-snapshot-v1\0"
                        ),
                        "source_inventory_hmac_sha256": _migration_hmac(
                            source_snapshot["inventory"],
                            privacy_key,
                            b"vka-migration-inventory-v1\0",
                        ),
                        "target_inventory_hmac_sha256": _migration_hmac(
                            target_snapshot["inventory"],
                            privacy_key,
                            b"vka-migration-inventory-v1\0",
                        ),
                        "snapshot_comparison": {
                            "status": "match" if snapshot_matches else "mismatch",
                            "difference_count": snapshot_comparison["difference_count"],
                            "truncated": snapshot_comparison["differences_truncated"],
                            "differences": _migration_privacy_safe_differences(
                                snapshot_comparison["differences"], privacy_key
                            ),
                        },
                        "snapshot_difference_count": snapshot_comparison["difference_count"],
                        "row_comparison": row_comparison,
                        "row_comparison_error": row_comparison_error,
                        "binding_sha256": binding_sha256,
                        "model_assets_manifest_sha256": target_config[
                            "prerequisites"
                        ]["assets"]["sha256"],
                    }
                    report_path = root / "migration-pre-restore-comparison.json"
                    _write_private_report(report_path, comparison_report, limit=40 * 1024**2)
                    comparison_sha256 = sha_file(report_path, limit=40 * 1024**2)["sha256"]
                    receipt = dict(
                        receipt,
                        source_snapshot_sha256=comparison_report["source_snapshot_hmac_sha256"],
                        target_snapshot_sha256=comparison_report["target_snapshot_hmac_sha256"],
                        source_inventory_sha256=comparison_report["source_inventory_hmac_sha256"],
                        target_inventory_sha256=comparison_report["target_inventory_hmac_sha256"],
                        comparison_report_sha256=comparison_sha256,
                    )
                    with defer_signals():
                        receipt_sha256 = _write_migration_receipt_and_config(
                            root, receipt, receipt_sha256
                        )
                        target_config[MIGRATION_CONFIG_KEY] = receipt_sha256
                    if not snapshot_matches:
                        fail("migration_pre_restore_snapshot_mismatch")
                    if row_comparison is None or row_comparison["status"] != "match":
                        fail("migration_pre_restore_row_mismatch")
                    _validate_source_unchanged(
                        source,
                        root_identity,
                        source_config_sha256,
                        source_spec,
                        source_config["pg_config"],
                    )
                    copied_dump.unlink()
                    dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        os.fsync(dir_fd)
                    finally:
                        os.close(dir_fd)
                    target_config.update(ready=True, restore_hold=True)
                    update_config(root, target_config)
                    receipt = dict(receipt, phase="restored")
                    with defer_signals():
                        receipt_sha256 = _write_migration_receipt_and_config(
                            root, receipt, receipt_sha256
                        )
                        target_config[MIGRATION_CONFIG_KEY] = receipt_sha256
                # Commit success only after database() has completed its stop.
                # A pending alarm is delivered while failure bookkeeping still
                # owns the current receipt SHA; no timer survives into result
                # construction or the caller's return-value handoff.
                with defer_signals():
                    signal.setitimer(signal.ITIMER_REAL, 0)
            except BaseException as exc:
                if ownership:
                    try:
                        _cleanup_migration_postgres_interrupt_safe(ownership)
                    except BaseException as cleanup_error:
                        _mark_migration_failed(root, receipt_sha256, cleanup_error)
                        raise
                _mark_migration_failed(root, receipt_sha256, exc)
                raise
    except BaseException as exc:
        if receipt is not None:
            _mark_migration_failed(root, receipt_sha256, exc)
        if reserved_identity is not None:
            _remove_empty_migration_reservation(root, reserved_identity)
        raise

    return {
        "status": "migration_restored_held",
        "source_root": str(source),
        "target_root": str(root),
        "source_system_id": source_spec["system_id"],
        "target_system_id": target_config["system_id"],
        "receipt_sha256": receipt_sha256,
        "comparison_report": str(root / "migration-pre-restore-comparison.json"),
        "review_only_required": True,
    }


def upgrade_restore(args):
    """Explicit same-schema transition into a new, held root; never alters input."""
    from vka_core.upgrade_policy import validate_upgrade

    if not args.acknowledge_version_change:
        fail("version_change_confirmation_required")
    expected_hash = args.expected_manifest_sha256
    if not isinstance(expected_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
        fail("manifest_digest_required")
    source, root = absolute(args.backup), absolute(args.root)
    if root == source or source in root.parents:
        fail("new_separate_restore_directory_required")
    private(source, directory=True)
    raw = read_private(source / "manifest.json")
    if hashlib.sha256(raw).hexdigest() != expected_hash:
        fail("backup_manifest_changed")
    meta = parse_json(raw)
    if (
        not isinstance(meta, dict)
        or set(meta) != BACKUP_KEYS
        or type(meta["format"]) is not int
        or meta["format"] != FORMAT
        or meta["credentials_included"] is not False
        or meta["external_reconciliation_required"] is not True
    ):
        fail("backup_version_mismatch")
    try:
        for key in ("created_at", "snapshot_at"):
            if not isinstance(meta[key], str) or datetime.fromisoformat(meta[key]).tzinfo is None:
                fail("backup_metadata_invalid")
        if (
            type(meta["elapsed_seconds"]) not in (int, float)
            or not math.isfinite(meta["elapsed_seconds"])
            or meta["elapsed_seconds"] < 0
            or not isinstance(meta["inventory"], dict)
        ):
            fail("backup_metadata_invalid")
    except (ValueError, OverflowError):
        fail("backup_metadata_invalid")
    expected_migrations = {
        schema: {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in files("vka_core").joinpath(folder).iterdir()
            if path.name.endswith(".sql")
        }
        for schema, folder in MIGRATIONS.items()
    }
    if meta["migrations"] != expected_migrations:
        fail("migration_version_mismatch")
    if sha_file(source / "database.dump") != meta["dump"]:
        fail("backup_hash_mismatch")
    expected = {"pg_bin", "redis_bin", "web_dist", "model_root", "assets", "api_port"}
    if not isinstance(meta["settings"], dict) or set(meta["settings"]) != expected:
        fail("backup_settings_invalid")
    c = dict(meta["settings"], restore_hold=True)
    if args.web_dist is not None:
        c["web_dist"] = str(absolute(args.web_dist))
    if type(c["api_port"]) is not int or not 1024 <= c["api_port"] <= 65535:
        fail("invalid_port")
    for key in expected - {"api_port"}:
        absolute(c[key])
    validate_inputs(c, model=True)
    current_resources = resources()
    current_artifacts = artifact_state(c)
    try:
        policy = validate_upgrade(
            meta["package_version"],
            version("voice-knowledge-assistant"),
            meta["artifacts"],
            current_artifacts,
            meta["resources"],
            current_resources,
        )
    except ValueError:
        fail("upgrade_policy_rejected")
    receipt = {
        "status": "facts_verified",
        "backup_manifest_sha256": expected_hash,
        "policy": policy,
        "source_snapshot_at": meta["snapshot_at"],
        "source_resources_sha256": hashlib.sha256(
            json.dumps(meta["resources"], sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        "target_resources_sha256": hashlib.sha256(
            json.dumps(current_resources, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
    }
    return restore_verified(
        source,
        root,
        meta,
        c,
        upgrade_receipt=receipt,
        approved_artifacts=current_artifacts,
        approved_resources=current_resources,
    )


def restore_verified(
    source,
    root,
    meta,
    c,
    *,
    upgrade_receipt=None,
    approved_artifacts=None,
    approved_resources=None,
):
    """Shared import and exact facts check after the caller's distinct version gate."""
    started = time.monotonic()
    c = create_root(root, c)
    if approved_artifacts is not None and (
        c["prerequisites"] != approved_artifacts or resources() != approved_resources
    ):
        fail("upgrade_runtime_changed")
    copied = root / "restore-input.dump"
    inp = os.open(source / "database.dump", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    out = os.open(copied, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(inp, "rb") as reader, os.fdopen(out, "wb") as writer:
        if not stat.S_ISREG(os.fstat(reader.fileno()).st_mode):
            fail("regular_file_required")
        total = 0
        while block := reader.read(1024**2):
            total += len(block)
            if total > DUMP_LIMIT:
                fail("backup_size_limit")
            writer.write(block)
    if sha_file(copied) != meta["dump"]:
        fail("backup_hash_mismatch")
    with locked(root), database(c, verify=False) as system_id:
        env = dict(
            clean_env(),
            PGHOST=str(root / "socket"),
            PGPORT="5432",
            PGUSER="vka_local",
            PGDATABASE="postgres",
            PGCONNECT_TIMEOUT="3",
        )
        run_command(
            [
                binary(c, "pg_restore"),
                "--exit-on-error",
                "--single-transaction",
                "--no-owner",
                "--no-acl",
                "--dbname=postgres",
                str(copied),
            ],
            env=env,
            timeout=300,
        )
        with connect(root) as conn:
            verify_restored(conn, meta)
        if upgrade_receipt is not None:
            if artifact_state(c) != approved_artifacts or resources() != approved_resources:
                fail("upgrade_runtime_changed")
            write_new(root / "upgrade-receipt.json", upgrade_receipt)
        c.update(system_id=system_id, ready=True)
        update_config(root, c)
    copied.unlink()
    return {
        "status": "upgraded_stopped_hold"
        if upgrade_receipt is not None
        else "restored_stopped_hold",
        "root": str(root),
        "snapshot_at": meta["snapshot_at"],
        "elapsed_seconds": time.monotonic() - started,
        "external_reconciliation_required": True,
    }


def privacy_operation(args):
    """Run the existing file-safe privacy CLI only under our stopped-root lock."""
    root, output = absolute(args.root), absolute(args.output)
    operations = {
        "replay-deletion": "replay",
        "export-deletion": "export",
        "deletion-receipt": "get",
    }
    operation = operations[args.command]
    with locked_stack(root):
        c = config(root)
        if operation == "replay" and not c["restore_hold"]:
            fail("restored_hold_required")
        if operation == "replay" and not args.acknowledge_stopped_restore:
            fail("stopped_restore_confirmation_required")
        if artifact_state(c) != c["prerequisites"]:
            fail("runtime_artifacts_changed")
        argv = [
            sys.executable,
            "-I",
            "-m",
            "vka_core.privacy_cli",
            "--no-env-file",
            operation,
            "--owner-id",
            "local",
            "--output",
            str(output),
        ]
        if operation == "replay":
            argv += [
                "--manifest",
                str(absolute(args.manifest)),
                "--confirm-instance-id",
                args.confirm_instance_id,
                "--confirm-topic-id",
                args.confirm_topic_id,
                "--acknowledge-stopped-restore",
            ]
        else:
            argv += ["--topic-id", args.topic_id]
            if operation == "get":
                argv += ["--key", args.key]
        with database(c):
            with connect(root) as conn:
                verify_migrations(conn)
            # No ambient provider configuration, token, proxy or other-app secret.
            env = dict(clean_env(), VKA_DATABASE_URL=dsn(root))
            try:
                run_command(argv, env=env, timeout=300)
            except Exception:
                fail("privacy_outcome_unknown_check_original_receipt")
        return {
            "status": "privacy_operation_stopped",
            "operation": operation,
            "output": str(output),
            "restore_hold": c["restore_hold"],
            "external_reconciliation_required": True,
        }


def export_recovery_state(args):
    from vka_core.recovery_audit import capture, output_file

    root, output = absolute(args.root), Path(args.output)
    with locked_stack(root):
        c = config(root)
        if artifact_state(c) != c["prerequisites"]:
            fail("runtime_artifacts_changed")
        with output_file(output) as write:
            with database(c), connect(root) as conn:
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                verify_migrations(conn)
                snapshot = capture(conn, owner_id="local")
                write(snapshot)
        return {
            "status": "recovery_state_exported",
            "output": str(output),
            "restore_hold": c["restore_hold"],
            "outside_verification_required": True,
        }


def compare_recovery_state(args):
    from vka_core.recovery_audit import compare, output_file, read_snapshot

    output = Path(args.output)
    with output_file(output) as write:
        reference = read_snapshot(Path(args.reference))
        restored = read_snapshot(Path(args.restored))
        write(compare(reference, restored))
    return {
        "status": "recovery_state_compared",
        "output": str(output),
        "outside_verification_required": True,
    }


def _restore_activation_path(root):
    return Path(root) / "restore-activation.json"


def _restore_activation_identity(root, c):
    info = root.stat(follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode):
        fail("restore_activation_root_invalid")
    return {
        "root": str(root),
        "device": info.st_dev,
        "inode": info.st_ino,
        "system_id": c["system_id"],
    }


def _has_local_file(root, name):
    try:
        (Path(root) / name).lstat()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        fail("restore_activation_state_invalid")


def _read_restore_activation(root):
    from vka_core import restore_activation

    path = _restore_activation_path(root)
    if not _has_local_file(root, path.name):
        return None, None
    try:
        if path.lstat().st_nlink != 1:
            fail("restore_activation_state_invalid")
    except OSError:
        fail("restore_activation_state_invalid")
    raw = read_private(path)
    try:
        report = parse_json(raw)
        restore_activation.validate(report)
    except (ValueError, TypeError):
        fail("restore_activation_state_invalid")
    if raw != _private_json_bytes(report):
        fail("restore_activation_state_invalid")
    return report, hashlib.sha256(raw).hexdigest()


def _assert_restore_activation_launch_allowed(root, c):
    report, _ = _read_restore_activation(root)
    if report is None:
        return
    from vka_core import restore_activation

    _assert_restore_activation_identity(report, root, c, "target")
    if report["phase"] == "freezing":
        fail("restore_activation_recovery_required")
    if report["phase"] == "prepared" and not c["restore_hold"]:
        fail("restore_activation_state_mismatch")
    if report["phase"] == "activated" and c["restore_hold"]:
        fail("restore_activation_state_mismatch")
    restore_activation.validate(report)


def _write_restore_activation(root, report, *, replace=False):
    path = _restore_activation_path(root)
    if replace:
        private(path)
        parent = path.parent
        temporary = parent / (".restore-activation-" + uuid4().hex)
        try:
            write_new(temporary, report)
            os.replace(temporary, path)
            fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
    else:
        write_new(path, report)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    return hashlib.sha256(_private_json_bytes(report)).hexdigest()


def _restore_projection(root, c):
    from vka_core.recovery_audit import capture

    with database(c), connect(root) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        verify_migrations(conn)
        others = conn.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
            "AND pid<>pg_backend_pid() AND backend_type='client backend'"
        ).fetchone()[0]
        if others:
            fail("other_database_clients_present")
        return capture(conn, owner_id="local")


def _restore_activation_postmaster_pid(root):
    """Read a postmaster PID file only after binding it to this owned root."""
    root = Path(root)
    raw = read_private(root / "pgdata/postmaster.pid", 4096).decode("utf-8")
    lines = raw.splitlines()
    try:
        pid = int(lines[0])
    except (ValueError, IndexError):
        fail("restore_activation_postgres_pid_invalid")
    if (
        pid < 1
        or len(lines) < 5
        or lines[1] != str(root / "pgdata")
        or lines[3] != "5432"
        or lines[4] != str(root / "socket")
    ):
        fail("restore_activation_postgres_pid_mismatch")
    return pid


def _restore_activation_postgres_status(root, c):
    try:
        result = subprocess.run(
            [binary(c, "pg_ctl"), "-D", str(Path(root) / "pgdata"), "status"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=clean_env(),
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        fail("restore_activation_postgres_status_failed")
    if result.returncode not in {0, 3}:
        fail("restore_activation_postgres_status_failed")
    return result.returncode


def _recover_restore_activation_postgres(root, c):
    """Stop a matching idle postmaster or clear its proven stale PID after interruption.

    The caller must hold the restore-operation locks and have a valid prepared
    or freezing report. That report is durable evidence that this command owns
    recovery of a database process left behind by an interrupted activation.
    """
    root = Path(root)
    pid_path = root / "pgdata/postmaster.pid"
    status = _restore_activation_postgres_status(root, c)
    if status == 3:
        if pid_path.exists():
            _restore_activation_postmaster_pid(root)
            pid_path.unlink()
            fd = os.open(root / "pgdata", os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        return

    pid = _restore_activation_postmaster_pid(root)
    if pg_configuration(root) != c["pg_config"]:
        fail("postgres_config_changed")
    with connect(root) as conn:
        system_id = str(
            conn.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0]
        )
        if system_id != c["system_id"]:
            fail("database_identity_mismatch")
        clients = conn.execute(
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE pid<>pg_backend_pid() AND backend_type='client backend'"
        ).fetchone()[0]
        if clients:
            fail("restore_activation_postgres_in_use")
    if _postmaster_pid(root) != pid or _restore_activation_postgres_status(root, c) != 0:
        fail("restore_activation_postgres_changed")
    pg(c, "-m", "fast", "-w", "stop")
    _postgres_stopped_evidence(root, c)


def restore_review(args):
    """Bind current source/restore projections and operator attestations."""
    from vka_core import restore_activation

    source, target = absolute(args.source_root), absolute(args.root)
    if (
        source == target
        or args.confirm_source_root != str(source)
        or args.confirm_target_root != str(target)
    ):
        fail("restore_activation_confirmation_mismatch")
    if any(
        _has_local_file(root, "migration-state.json")
        for root in (source, target)
    ):
        fail("cross_schema_restore_requires_migration_activation")
    with locked_roots(source, target):
        source_config, target_config = config(source), config(target)
        if source_config["restore_hold"] or not target_config["restore_hold"]:
            fail("restore_activation_state_mismatch")
        if artifact_state(source_config) != source_config["prerequisites"] or artifact_state(
            target_config
        ) != target_config["prerequisites"]:
            fail("runtime_artifacts_changed")
        source_snapshot = _restore_projection(source, source_config)
        target_snapshot = _restore_projection(target, target_config)
        report = restore_activation.prepare(
            source_snapshot,
            target_snapshot,
            target_snapshot,
            source_identity=_restore_activation_identity(source, source_config),
            target_identity=_restore_activation_identity(target, target_config),
            confirmations={
                "source_is_current": args.acknowledge_current_source,
                "costs_reviewed": args.acknowledge_costs_reviewed,
                "deletions_reviewed": args.acknowledge_deletions_reviewed,
                "recovery_point_accepted": args.acknowledge_recovery_point,
                "original_and_backup_retained": args.acknowledge_original_retained,
                "unresolved_operations_will_not_be_replayed": (
                    args.acknowledge_unresolved_not_replayed
                ),
            },
            prepared_at=datetime.now(timezone.utc).isoformat(),
        )
        path = _restore_activation_path(target)
        replace = False
        old, _ = _read_restore_activation(target)
        if old is not None:
            if (
                old["phase"] != "prepared"
                or args.replace_expected_approval_sha256 != old["approval_sha256"]
            ):
                fail("restore_activation_report_exists")
            replace = True
        elif args.replace_expected_approval_sha256 is not None:
            fail("restore_activation_report_stale")
        report_file_sha256 = _write_restore_activation(target, report, replace=replace)
        return {
            "status": "restore_activation_review_ready",
            "report": str(path),
            "approval_sha256": report["approval_sha256"],
            "report_file_sha256": report_file_sha256,
            "equal_projection": True,
            "unresolved_operations_preserved": report["unresolved_operation_count"],
            "provider_calls_performed": False,
            "restore_hold": True,
            "outside_verification_required": True,
        }


def _assert_restore_activation_identity(report, root, c, side):
    identity = _restore_activation_identity(root, c)
    if (
        report[f"{side}_root"] != identity["root"]
        or report[f"{side}_device"] != identity["device"]
        or report[f"{side}_inode"] != identity["inode"]
        or report[f"{side}_system_id"] != identity["system_id"]
    ):
        fail("restore_activation_root_changed")


def _freeze_restore_billing(root, c, report):
    from vka_core import restore_activation
    from vka_core.recovery_audit import capture

    relations = (
        "vka_billing.accounts",
        "vka_billing.months",
        "vka_billing.grants",
        "vka_billing.operations",
        "vka_billing.receipts",
        "vka_privacy.topic_purges",
        "vka_vector.scopes",
    )
    with database(c), connect(root) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        conn.execute("SET LOCAL lock_timeout = '2s'")
        conn.execute("LOCK TABLE " + ", ".join(relations) + " IN SHARE ROW EXCLUSIVE MODE")
        others = conn.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
            "AND pid<>pg_backend_pid() AND backend_type='client backend'"
        ).fetchone()[0]
        if others:
            fail("other_database_clients_present")
        verify_migrations(conn)
        current = capture(conn, owner_id="local", require_read_only=False)
        facts = restore_activation.facts_sha256(current)
        if facts == report["target_facts_sha256"]:
            conn.execute(
                "UPDATE vka_billing.accounts SET frozen=true,version=version+1 "
                "WHERE owner_id='local' AND frozen=false"
            )
            conn.execute(
                "UPDATE vka_billing.grants SET active=false,version=version+1 "
                "WHERE owner_id='local' AND active=true"
            )
        elif facts != report["frozen_facts_sha256"]:
            fail("restore_activation_state_changed")
        frozen = capture(conn, owner_id="local", require_read_only=False)
        if restore_activation.facts_sha256(frozen) != report["frozen_facts_sha256"]:
            fail("restore_activation_billing_freeze_mismatch")
    return report["frozen_facts_sha256"]


def restore_activate(args):
    """Freeze restored billing, retire the old root and release the restore hold."""
    from vka_core import restore_activation

    target = absolute(args.root)
    report, _ = _read_restore_activation(target)
    if report is None or args.confirm_target_root != str(target):
        fail("restore_activation_confirmation_mismatch")
    source = absolute(Path(report["source_root"]))
    if (
        args.confirm_source_root != str(source)
        or args.expected_approval_sha256 != report["approval_sha256"]
    ):
        fail("restore_activation_confirmation_mismatch")
    if any(_has_local_file(root, "migration-state.json") for root in (source, target)):
        fail("cross_schema_restore_requires_migration_activation")
    with locked_roots(source, target):
        report, _ = _read_restore_activation(target)
        if report is None or report["approval_sha256"] != args.expected_approval_sha256:
            fail("restore_activation_approval_changed")
        source_config, target_config = config(source), config(target)
        _assert_restore_activation_identity(report, source, source_config, "source")
        _assert_restore_activation_identity(report, target, target_config, "target")
        if artifact_state(source_config) != source_config["prerequisites"] or artifact_state(
            target_config
        ) != target_config["prerequisites"]:
            fail("runtime_artifacts_changed")
        if report["phase"] == "activated":
            if source_config["restore_hold"] and not target_config["restore_hold"]:
                return {
                    "status": "restore_already_activated",
                    "restore_hold": False,
                    "provider_authorization_granted": False,
                }
            fail("restore_activation_state_mismatch")
        if report["phase"] == "prepared":
            if source_config["restore_hold"] or not target_config["restore_hold"]:
                fail("restore_activation_state_mismatch")
        elif not target_config["restore_hold"] and not source_config["restore_hold"]:
            fail("restore_activation_state_mismatch")

        # A prior interrupted activation may have left either owned PG running.
        _recover_restore_activation_postgres(source, source_config)
        _recover_restore_activation_postgres(target, target_config)
        source_snapshot = _restore_projection(source, source_config)
        target_snapshot = _restore_projection(target, target_config)
        if restore_activation.facts_sha256(source_snapshot) != report["source_facts_sha256"]:
            fail("restore_activation_source_changed")
        target_facts = restore_activation.facts_sha256(target_snapshot)
        if target_facts not in {
            report["target_facts_sha256"],
            report["frozen_facts_sha256"],
        }:
            fail("restore_activation_state_changed")
        if report["phase"] == "prepared":
            # Persist the retry gate before the first billing mutation.
            report = restore_activation.transition(report, "freezing")
            _write_restore_activation(target, report, replace=True)
        _freeze_restore_billing(target, target_config, report)
        if not source_config["restore_hold"]:
            source_config = dict(source_config, restore_hold=True)
            update_config(source, source_config)
        if target_config["restore_hold"]:
            target_config = dict(target_config, restore_hold=False)
            update_config(target, target_config)
        report = restore_activation.transition(
            report, "activated", activated_at=datetime.now(timezone.utc).isoformat()
        )
        _write_restore_activation(target, report, replace=True)
        return {
            "status": "restore_activated_billing_frozen",
            "report": str(_restore_activation_path(target)),
            "restore_hold": False,
            "source_restore_hold": source_config["restore_hold"],
            "provider_authorization_granted": False,
            "unresolved_operations_preserved": report["unresolved_operation_count"],
            "outside_verification_required": True,
        }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init")
    for name in ("root", "pg-bin", "redis-bin", "web-dist", "model-root", "assets"):
        init.add_argument("--" + name, type=Path, required=True)
    init.add_argument("--api-port", type=int, default=8000)
    run = commands.add_parser("run")
    run.add_argument("--root", type=Path, required=True)
    run.add_argument("--review-only", action="store_true")
    run.add_argument("--tavily-requests", type=int, choices=range(1, 11))
    run.add_argument(
        "--migration-receipt",
        "--migration-receipt-sha256",
        dest="migration_receipt_sha256",
    )
    restore_review_command = commands.add_parser("restore-review", allow_abbrev=False)
    restore_review_command.add_argument("--source-root", type=Path, required=True)
    restore_review_command.add_argument("--root", type=Path, required=True)
    restore_review_command.add_argument("--confirm-source-root", required=True)
    restore_review_command.add_argument("--confirm-target-root", required=True)
    for name in (
        "current-source",
        "costs-reviewed",
        "deletions-reviewed",
        "recovery-point",
        "original-retained",
        "unresolved-not-replayed",
    ):
        restore_review_command.add_argument(
            "--acknowledge-" + name, action="store_true", required=True
        )
    restore_review_command.add_argument("--replace-expected-approval-sha256")
    restore_activate_command = commands.add_parser("restore-activate", allow_abbrev=False)
    restore_activate_command.add_argument("--root", type=Path, required=True)
    restore_activate_command.add_argument("--confirm-source-root", required=True)
    restore_activate_command.add_argument("--confirm-target-root", required=True)
    restore_activate_command.add_argument("--expected-approval-sha256", required=True)
    reconcile_run = commands.add_parser("run-reconcile", allow_abbrev=False)
    reconcile_run.add_argument("--root", type=Path, required=True)
    reconcile_run.add_argument("--run-id", required=True)
    reconcile_run.add_argument("--expected-manifest-sha256", required=True)
    reconcile_run.add_argument("--confirm-run-id", required=True)
    reconcile_run.add_argument("--output", type=Path, required=True)
    save = commands.add_parser("backup")
    save.add_argument("--root", type=Path, required=True)
    save.add_argument("--output", type=Path, required=True)
    load = commands.add_parser("restore")
    load.add_argument("--root", type=Path, required=True)
    load.add_argument("--backup", type=Path, required=True)
    upgrade = commands.add_parser("upgrade-restore", allow_abbrev=False)
    upgrade.add_argument("--root", type=Path, required=True)
    upgrade.add_argument("--backup", type=Path, required=True)
    upgrade.add_argument("--expected-manifest-sha256", required=True)
    upgrade.add_argument("--acknowledge-version-change", action="store_true")
    upgrade.add_argument("--web-dist", type=Path)
    migration = commands.add_parser("migrate-restore", allow_abbrev=False)
    for name in (
        "source-root",
        "root",
        "preflight-report",
        "manifest",
        "dump",
        "binding-report",
    ):
        migration.add_argument("--" + name, type=Path, required=True)
    migration.add_argument("--expected-binding-sha256", required=True)
    for name in ("pg-bin", "redis-bin", "web-dist", "model-root", "assets"):
        migration.add_argument("--" + name, type=Path)
    migration.add_argument("--api-port", type=int)
    apply_migration = commands.add_parser("migrate-sql006", allow_abbrev=False)
    apply_migration.add_argument("--root", type=Path, required=True)
    apply_migration.add_argument("--expected-receipt-sha256", required=True)
    chat_migration = commands.add_parser("migrate-chat", allow_abbrev=False)
    chat_migration.add_argument("--root", type=Path, required=True)
    chat_migration.add_argument("--expected-receipt-sha256", required=True)
    local_chat_migration = commands.add_parser("migrate-chat-local", allow_abbrev=False)
    local_chat_migration.add_argument("--root", type=Path, required=True)
    local_chat_migration.add_argument("--inspect", action="store_true")
    local_chat_migration.add_argument("--expected-chat-ledger-sha256")
    local_chat_migration.add_argument("--confirm-root")
    recover_migration = commands.add_parser("migrate-recover", allow_abbrev=False)
    recover_migration.add_argument("--root", type=Path, required=True)
    recover_migration.add_argument("--expected-receipt-sha256", required=True)
    activation_report = commands.add_parser("migrate-activation-report", allow_abbrev=False)
    activation_report.add_argument("--root", type=Path, required=True)
    activation_report.add_argument("--expected-receipt-sha256", required=True)
    activate_migration = commands.add_parser("migrate-activate", allow_abbrev=False)
    activate_migration.add_argument("--root", type=Path, required=True)
    activate_migration.add_argument("--expected-receipt-sha256", required=True)
    activate_migration.add_argument("--expected-report-sha256", required=True)
    activate_migration.add_argument("--confirm-target-root", required=True)
    abort_migration = commands.add_parser("migrate-abort", allow_abbrev=False)
    abort_migration.add_argument("--root", type=Path, required=True)
    abort_migration.add_argument("--expected-receipt-sha256", required=True)
    abort_migration.add_argument("--confirm-source-root", required=True)
    source_check = commands.add_parser("inspect-source", allow_abbrev=False)
    source_modes = source_check.add_mutually_exclusive_group(required=True)
    source_modes.add_argument("--preflight", action="store_true")
    source_modes.add_argument("--prepare-cleanup", action="store_true")
    source_modes.add_argument("--bind-backup", action="store_true")
    source_check.add_argument("--source-root", type=Path, required=True)
    source_check.add_argument("--preflight-report", type=Path)
    source_check.add_argument("--manifest", type=Path)
    source_check.add_argument("--dump", type=Path)
    source_check.add_argument("--privacy-projection", type=Path)
    source_check.add_argument("--cleanup-file", type=Path)
    source_check.add_argument("--output", type=Path, required=True)
    export_audit = commands.add_parser("export-recovery-state", allow_abbrev=False)
    export_audit.add_argument("--root", type=Path, required=True)
    export_audit.add_argument("--output", type=Path, required=True)
    compare_audit = commands.add_parser("compare-recovery-state", allow_abbrev=False)
    for name in ("reference", "restored", "output"):
        compare_audit.add_argument("--" + name, type=Path, required=True)
    for name in ("replay-deletion", "export-deletion", "deletion-receipt"):
        privacy = commands.add_parser(name, allow_abbrev=False)
        privacy.add_argument("--root", type=Path, required=True)
        privacy.add_argument("--output", type=Path, required=True)
        if name == "replay-deletion":
            privacy.add_argument("--manifest", type=Path, required=True)
            privacy.add_argument("--confirm-instance-id", required=True)
            privacy.add_argument("--confirm-topic-id", required=True)
            privacy.add_argument(
                "--acknowledge-stopped-restore", action="store_true", required=True
            )
        else:
            privacy.add_argument("--topic-id", required=True)
            if name == "deletion-receipt":
                privacy.add_argument("--key", required=True)
    args = parser.parse_args(argv)
    if getattr(args, "api_port", 8000) not in range(1024, 65536):
        parser.error("api port must be 1024..65535")
    # Standalone operator process: libpq/Settings must not consult ambient credentials.
    for key in list(os.environ):
        if key.upper().startswith(("PG", "VKA_")):
            os.environ.pop(key)
    os.umask(0o077)
    try:
        with cancellation_signals():
            result = {
                "init": initialize,
                "run": serve,
                "run-reconcile": run_reconcile,
                "backup": backup,
                "restore": restore,
                "upgrade-restore": upgrade_restore,
                "migrate-restore": migrate_restore,
                "migrate-sql006": migrate_sql006,
                "migrate-chat": migrate_chat,
                "migrate-chat-local": migrate_chat_local,
                "migrate-recover": migrate_recover,
                "migrate-activation-report": migrate_activation_report,
                "migrate-activate": migrate_activate,
                "migrate-abort": migrate_abort,
                "inspect-source": inspect_source,
                "export-recovery-state": export_recovery_state,
                "compare-recovery-state": compare_recovery_state,
                "restore-review": restore_review,
                "restore-activate": restore_activate,
                "replay-deletion": privacy_operation,
                "export-deletion": privacy_operation,
                "deletion-receipt": privacy_operation,
            }[args.command](args)
        print(json.dumps(result, ensure_ascii=False), flush=True)
        return 0
    except (LocalError, MigrationDeadlineExceeded) as exc:
        print(json.dumps({"status": "failed", "code": str(exc)}), file=sys.stderr)
    except (Exception, KeyboardInterrupt):
        # Exceptions may contain DSNs, credentials or input JSON. Keep output static.
        print('{"status":"failed","code":"local_operation_failed"}', file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
