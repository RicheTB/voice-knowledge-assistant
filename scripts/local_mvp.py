"""Explicit, owned foreground stack and offline backup/held restore for the local MVP.

No external DSN, existing-service adoption, automatic migrations, daemon install,
model download or supplier fallback. Run with the project's installed Python.
"""

import argparse
import fcntl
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
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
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


def fail(code):
    raise LocalError(code)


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
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode() + b"\n"
    if len(raw) > limit:
        fail("private_file_limit")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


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
    ):
        fail("migration_root_not_activated")
    _assert_migration_admission_clear(source_root)


def binary(c, name):
    path = Path(c["pg_bin"]) / name
    if not path.is_file() or not os.access(path, os.X_OK):
        fail("postgres_binary_missing")
    return str(path)


def dsn(root):
    return make_conninfo(
        host=str(root / "socket"), port=5432, user="vka_local", dbname="postgres", connect_timeout=3
    )


def connect(root):
    return psycopg.connect(
        dsn(root),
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

    for signum in (signal.SIGINT, signal.SIGTERM):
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


@contextmanager
def database(c, *, verify=True):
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
    attempted = False
    preserve = False
    try:
        attempted = True
        with defer_signals():
            pg(c, "-l", str(root / "postgres.log"), "-w", "start")
            started = True
        with connect(root) as conn:
            actual = str(
                conn.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0]
            )
            if verify and actual != c["system_id"]:
                fail("database_identity_mismatch")
        yield actual
    except LocalError as exc:
        preserve = str(exc) == "shutdown_incomplete_preserve_dependencies"
        raise
    finally:
        if not preserve and (started or (attempted and (root / "pgdata/postmaster.pid").exists())):
            with defer_signals():
                pg(c, "-m", "fast", "-w", "stop")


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
        port=5432,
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


def migration_connect(root):
    """Connect to one owned PG root with the canonical read-only snapshot GUCs."""
    conninfo = make_conninfo(
        host=str(Path(root) / "socket"),
        port=5432,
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
def source_database(spec, pg_config, *, migration_snapshot=False):
    """Start only profile-validated PostgreSQL through the PG-only handoff."""
    root = Path(spec["root"])
    _source_validate_postgres(spec, pg_config)
    attempted = started = False
    try:
        attempted = True
        with defer_signals():
            _source_command(spec, "-l", str(root / "postgres.log"), "-w", "start")
            started = True
        with _source_connect(spec, migration_snapshot=migration_snapshot) as conn:
            yield conn
    finally:
        if started or (attempted and (Path(spec["pgdata"]) / "postmaster.pid").exists()):
            with defer_signals():
                _source_command(spec, "-m", "fast", "-w", "stop", timeout=90)
            _source_status_stopped(spec)
            if (Path(spec["pgdata"]) / "postmaster.pid").exists():
                fail("source_postgres_stop_unverified")
            _source_socket_clean(spec)
            _source_system_id(spec)


def assert_source_runtime_stopped(spec, api_port):
    """Check the old API endpoint and Redis socket before briefly opening PG."""
    try:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", api_port))
    except OSError:
        fail("source_runtime_not_stopped")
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
    for line in processes.stdout.decode(errors="replace").splitlines():
        fields = line.strip().split(None, 1)
        if len(fields) != 2 or fields[0] != str(os.getuid()):
            continue
        command = fields[1]
        if any(name in command for name in ("vka_api.main", "vka_worker.main")) or (
            "redis-server" in command and spec["root"] in command
        ):
            fail("source_runtime_not_stopped")


def _source_preflight_snapshot(conn, expected_system_id, *, read_only=True):
    from vka_core.embedding_eval import PROFILE
    from vka_core.recovery_audit import _ledger_checks, capture
    from vka_core.schema_upgrade import verify_source_database

    transaction_mode = ", READ ONLY" if read_only else ", READ WRITE"
    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ" + transaction_mode)
    actual_system_id = str(
        conn.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0]
    )
    if actual_system_id != expected_system_id:
        fail("source_database_identity_mismatch")
    client_query = (
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE pid<>pg_backend_pid() AND backend_type='client backend'"
    )
    if conn.execute(client_query).fetchone()[0]:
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
    if conn.execute(client_query).fetchone()[0]:
        fail("source_database_clients_present")
    return profile, projection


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
        assert_source_runtime_stopped(spec, old_config["api_port"])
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
        assert_source_runtime_stopped(spec, old_config["api_port"])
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

        assert_source_runtime_stopped(spec, old_config["api_port"])
        with source_database(spec, old_config["pg_config"]) as conn:
            _, recovery_projection = _source_preflight_snapshot(
                conn, spec["system_id"], read_only=False
            )
            current_inventory = inventory(conn, lock=True)
            if current_inventory != inputs["manifest"]["inventory"]:
                fail("source_removals_projection_mismatch")
            source_removal_rows = _source_removal_rows(conn)
            instance_id, purge_records = _source_privacy_records(conn)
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
                "preflight_report_sha256": hashlib.sha256(inputs["preflight_bytes"]).hexdigest(),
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
            other_clients = conn.execute(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE pid<>pg_backend_pid() AND backend_type='client backend'"
            ).fetchone()[0]
            if other_clients:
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


def verify_migrations(conn):
    result = {}
    for schema, folder in MIGRATIONS.items():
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


def schema_state(conn):
    path = Path(__file__).with_name("pg_snapshot.py")
    spec = importlib.util.spec_from_file_location("vka_operator_snapshot", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.snapshot_catalog(conn)


def inventory(conn, *, lock=False):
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
    result["__catalog__"] = schema_state(conn)
    return result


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
        search_retrieval_mode="dense",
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


def stop_children(children):
    for child in children:
        if child.poll() is None:
            child.terminate()
    deadline = time.monotonic() + 150
    for child in children:
        try:
            child.wait(timeout=max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            fail("shutdown_incomplete_preserve_dependencies")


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


def serve(args):
    root = absolute(args.root)
    stopped, children = threading.Event(), []
    previous = {}
    for signum in (signal.SIGINT, signal.SIGTERM):
        previous[signum] = signal.signal(signum, lambda *_: stopped.set())
    try:
        with locked_stack(root):
            c = config(root)
            if c["restore_hold"] and not args.review_only:
                fail("restored_stack_requires_review_only")
            private(root / "runs", directory=True)
            private(root / "redis", directory=True)
            validate_inputs(c)
            if artifact_state(c) != c["prerequisites"]:
                fail("runtime_artifacts_changed")
            env, token = settings_env(root, c, args.review_only)
            # Detect an occupied endpoint before starting the owned dependencies.
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", c["api_port"]))
            run_dir = root / "runs" / uuid4().hex
            run_dir.mkdir(mode=0o700)

            def start(argv, child_env, name):
                log = os.open(
                    run_dir / (name + ".log"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
                )
                try:
                    child = subprocess.Popen(
                        argv,
                        cwd=run_dir,
                        env=child_env,
                        stdin=subprocess.DEVNULL,
                        stdout=log,
                        stderr=log,
                        start_new_session=True,
                    )
                finally:
                    os.close(log)
                children.append(child)
                return child

            with database(c):
                with connect(root) as conn:
                    verify_migrations(conn)
                redis_sock = root / "redis/cache.sock"
                if redis_sock.exists() or redis_sock.is_symlink():
                    fail("redis_socket_present_manual_recovery_required")
                redis = start(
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
                    "redis",
                )
                try:
                    from redis import Redis

                    deadline = time.monotonic() + 10
                    while not stopped.is_set():
                        try:
                            with Redis(
                                unix_socket_path=str(redis_sock), socket_timeout=0.2
                            ) as client:
                                if client.ping():
                                    break
                        except Exception:
                            pass
                        if redis.poll() is not None or time.monotonic() > deadline:
                            fail("redis_start_failed")
                        stopped.wait(0.05)
                    if stopped.is_set():
                        return {"status": "stopped"}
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
                    api = start(api_command, env, "api")
                    deadline = time.monotonic() + 20
                    url = f"http://127.0.0.1:{c['api_port']}"
                    with httpx.Client(base_url=url, trust_env=False, timeout=0.5) as client:
                        while not stopped.is_set():
                            try:
                                result = client.get(
                                    "/v1/topics", headers={"Authorization": "Bearer " + token}
                                )
                                if result.status_code == 200 and isinstance(
                                    result.json().get("topics"), list
                                ):
                                    break
                            except Exception:
                                pass
                            if api.poll() is not None or time.monotonic() > deadline:
                                fail("api_start_failed")
                            stopped.wait(0.05)
                    if not args.review_only and not stopped.is_set():
                        start(
                            [sys.executable, "-I", "-B", "-m", "vka_worker.main", "--sources"],
                            env,
                            "sources",
                        )
                        start(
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
                            "imports",
                        )
                    if not stopped.is_set():
                        print(
                            json.dumps(
                                {
                                    "status": "serving",
                                    "url": url + "/app/",
                                    "review_only": args.review_only,
                                    "product_ready": False,
                                    "token_file": str(root / "api-token"),
                                }
                            ),
                            flush=True,
                        )
                    while not stopped.wait(0.2):
                        if any(child.poll() is not None for child in children):
                            fail("owned_service_exited")
                finally:
                    # Business services first; keep PG/Redis alive for cancellation settlement.
                    stop_children(list(reversed(children[1:])))
                    stop_children(children[:1])
            return {"status": "stopped", "data_retained": True}
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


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
    validate_inputs(values, model=True)
    return values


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
        or target_config.get("restore_hold") is not True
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
    if current_sha256 == intent["before_sha256"]:
        _sync_migration_config_digest(
            root,
            receipt,
            current_sha256,
            {intent["before_sha256"]},
            allowed_system_ids={intent["before_system_id"], intent["after_system_id"]},
            desired_system_id=intent["before_system_id"],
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
        or target_config.get("restore_hold") is not True
        or target_config.get(MIGRATION_CONFIG_KEY) != expected_sha256
    ):
        fail("migration_receipt_config_mismatch")
    validated = validate_receipt(dict(receipt))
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
    )
    _remove_migration_receipt_update(root)
    return actual_sha256


def _migration_receipt_digest(root):
    from vka_core.migration_receipt import read_receipt

    return read_receipt(root)[1]


def _migration_maintenance_dsn(root):
    return make_conninfo(
        host=str(Path(root) / "socket"),
        port=5432,
        user="vka_local",
        dbname="template1",
        passfile="/dev/null",
        connect_timeout=3,
    )


def _set_root_database_admission(root, allow_connections):
    if type(allow_connections) is not bool:
        fail("migration_database_admission_invalid")
    try:
        with psycopg.connect(
            _migration_maintenance_dsn(root),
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


def _root_database_admission(root):
    try:
        with psycopg.connect(
            _migration_maintenance_dsn(root),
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
def _closed_migration_connections(source_root, target_root, source_spec, identity):
    """Open existing verifier sessions, then keep both application DBs closed."""
    source_conn = target_conn = None
    _transition_migration_admission(source_root, identity, "closed", "opening")
    try:
        _set_root_database_admission(source_root, True)
        _set_root_database_admission(target_root, True)
        source_conn = _source_connect(source_spec, migration_snapshot=True)
        target_conn = migration_connect(target_root)
        _transition_migration_admission(source_root, identity, "opening", "closing")
        _set_root_database_admission(source_root, False)
        _set_root_database_admission(target_root, False)
        for root, conn in ((source_root, source_conn), (target_root, target_conn)):
            if _migration_client_count(conn) != 0 or _root_database_admission(root):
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
                _set_root_database_admission(source_root, False)
                _set_root_database_admission(target_root, False)
                if source_conn is not None and _migration_client_count(source_conn) != 0:
                    fail("migration_database_clients_present")
                if target_conn is not None and _migration_client_count(target_conn) != 0:
                    fail("migration_database_clients_present")
                if _root_database_admission(source_root) or _root_database_admission(target_root):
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
def _migration_postgres_servers(source_spec, source_config, target_spec, target_config):
    """Start only the two identity-checked PostgreSQL clusters and always stop them."""
    source_root, target_root = Path(source_spec["root"]), Path(target_config["root"])
    _source_validate_postgres(source_spec, source_config["pg_config"])
    _source_validate_postgres(target_spec, target_config["pg_config"])
    assert_source_runtime_stopped(source_spec, source_config["api_port"])
    assert_source_runtime_stopped(target_spec, target_config["api_port"])
    source_started = target_started = False
    try:
        with defer_signals():
            _source_command(source_spec, "-l", str(source_root / "postgres.log"), "-w", "start")
            source_started = True
            pg(target_config, "-l", str(target_root / "postgres.log"), "-w", "start")
            target_started = True
        for root, expected_system_id in (
            (source_root, source_spec["system_id"]),
            (target_root, target_config["system_id"]),
        ):
            with psycopg.connect(
                _migration_maintenance_dsn(root),
                options="-c search_path=pg_catalog -c statement_timeout=3000",
            ) as conn:
                actual = str(
                    conn.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0]
                )
            if actual != expected_system_id or _root_database_admission(root):
                fail("migration_database_identity_mismatch")
        yield
    finally:
        stop_failed = False
        if target_started or (Path(target_spec["pgdata"]) / "postmaster.pid").exists():
            try:
                with defer_signals():
                    pg(target_config, "-m", "fast", "-w", "stop")
            except Exception:
                stop_failed = True
        if source_started or (Path(source_spec["pgdata"]) / "postmaster.pid").exists():
            try:
                with defer_signals():
                    _source_command(source_spec, "-m", "fast", "-w", "stop", timeout=90)
            except Exception:
                stop_failed = True
        try:
            _source_status_stopped(source_spec)
            _source_status_stopped(target_spec)
            _source_socket_clean(source_spec)
            _source_socket_clean(target_spec)
            _source_system_id(source_spec)
            _source_system_id(target_spec)
            if (Path(source_spec["pgdata"]) / "postmaster.pid").exists() or (
                Path(target_spec["pgdata"]) / "postmaster.pid"
            ).exists():
                stop_failed = True
        except Exception:
            stop_failed = True
        if stop_failed:
            fail("migration_postgres_stop_unverified")


@contextmanager
def _migration_wall_deadline(seconds=1800):
    if type(seconds) is not int or seconds < 1:
        fail("migration_deadline_invalid")
    previous = signal.getsignal(signal.SIGALRM)

    def expired(_signum, _frame):
        fail("migration_deadline_exceeded")

    signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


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
        owner, command = process.stdout.decode("utf-8", errors="strict").strip().split(None, 1)
        argv = shlex.split(command)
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
        or spec["pgdata"] not in argv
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
                    source_spec, source_config, target_spec, target_config
                ):
                    with _closed_migration_connections(
                        source_root, target_root, source_spec, admission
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
        reason = str(exc) if isinstance(exc, LocalError) else "migration_restore_failed"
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

    reserved_identity = None
    receipt = None
    receipt_sha256 = None
    try:
        with defer_signals():
            root.mkdir(mode=0o700)
            reserved_identity = root.stat()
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
            assert_source_runtime_stopped(source_spec, source_config["api_port"])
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
            receipt_sha256 = write_receipt(root, receipt, create=True)
            try:
                target_config = create_root(
                    root,
                    target_config,
                    reserved=True,
                    migration_state_sha256=receipt_sha256,
                )
                copied_dump = root / "restore-input.dump"
                _copy_migration_dump(args.dump, copied_dump, inputs["dump_digest"])
                with database(target_config, verify=False) as target_system_id:
                    receipt = dict(receipt, target_system_id=target_system_id)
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
                        PGPORT="5432",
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
                        with migration_connect(root) as target_conn:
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
                                source_conn.rollback()
                                target_conn.rollback()
                                row_comparison = None
                                row_comparison_error = None
                                if snapshot_comparison["status"] == "match":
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
                            if snapshot_comparison["status"] == "match"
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
                            "status": snapshot_comparison["status"],
                            "difference_count": snapshot_comparison["difference_count"],
                            "truncated": snapshot_comparison["truncated"],
                        },
                        "snapshot_difference_count": snapshot_comparison["difference_count"],
                        "row_comparison": row_comparison,
                        "row_comparison_error": row_comparison_error,
                        "binding_sha256": binding_sha256,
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
                    receipt_sha256 = _write_migration_receipt_and_config(
                        root, receipt, receipt_sha256
                    )
                    target_config[MIGRATION_CONFIG_KEY] = receipt_sha256
                    if snapshot_comparison["status"] != "match":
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
                    receipt_sha256 = _write_migration_receipt_and_config(
                        root, receipt, receipt_sha256
                    )
                    target_config[MIGRATION_CONFIG_KEY] = receipt_sha256
            except BaseException as exc:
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
    recover_migration = commands.add_parser("migrate-recover", allow_abbrev=False)
    recover_migration.add_argument("--root", type=Path, required=True)
    recover_migration.add_argument("--expected-receipt-sha256", required=True)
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
                "backup": backup,
                "restore": restore,
                "upgrade-restore": upgrade_restore,
                "migrate-restore": migrate_restore,
                "migrate-sql006": migrate_sql006,
                "migrate-recover": migrate_recover,
                "inspect-source": inspect_source,
                "export-recovery-state": export_recovery_state,
                "compare-recovery-state": compare_recovery_state,
                "replay-deletion": privacy_operation,
                "export-deletion": privacy_operation,
                "deletion-receipt": privacy_operation,
            }[args.command](args)
        print(json.dumps(result, ensure_ascii=False), flush=True)
        return 0
    except LocalError as exc:
        print(json.dumps({"status": "failed", "code": str(exc)}), file=sys.stderr)
    except (Exception, KeyboardInterrupt):
        # Exceptions may contain DSNs, credentials or input JSON. Keep output static.
        print('{"status":"failed","code":"local_operation_failed"}', file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
