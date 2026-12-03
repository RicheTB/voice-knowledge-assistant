"""Local operator boundary regressions; actual PG lifecycle has a separate smoke receipt."""

import errno
import hashlib
import importlib.util
import inspect
import json
import os
import signal
import socket
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SPEC = importlib.util.spec_from_file_location(
    "local_mvp", Path(__file__).parents[1] / "scripts/local_mvp.py"
)
local = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(local)


def test_bind_local_tcp_port_allows_closed_connection_time_wait():
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    address = listener.getsockname()
    client = socket.socket()
    client.connect(address)
    server, _ = listener.accept()
    listener.close()
    try:
        server.shutdown(socket.SHUT_WR)
        assert client.recv(1) == b""
    finally:
        client.close()
        server.close()

    try:
        with socket.socket() as probe:
            probe.bind(address)
    except OSError:
        pass
    else:
        pytest.skip("this platform did not retain server-side TIME_WAIT")
    local._bind_local_tcp_port(address)


def test_bind_local_tcp_port_rejects_an_active_listener():
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        with pytest.raises(OSError):
            local._bind_local_tcp_port(listener.getsockname())


def test_bind_local_tcp_port_rejects_a_wildcard_listener():
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("0.0.0.0", 0))
        listener.listen(1)
        with pytest.raises(OSError):
            local._bind_local_tcp_port(("127.0.0.1", listener.getsockname()[1]))


def test_migration_ready_wait_tolerates_empty_pidfile_until_sql_is_ready(monkeypatch):
    process = SimpleNamespace(pid=4321, exited_unreaped=lambda: False)
    entry = {
        "process": process,
        "spec": {"root": "/unused"},
        "runtime_port": 23456,
        "identity": None,
        "restart_options_sanitized": True,
    }
    pid_states = iter((None, process.pid, process.pid))
    observed = []
    connection = object()

    monkeypatch.setattr(local, "_migration_postmaster_pid", lambda _entry: next(pid_states))
    monkeypatch.setattr(
        local, "_record_migration_postgres", lambda _entry: observed.append("record")
    )
    monkeypatch.setattr(local.time, "sleep", lambda _seconds: None)

    def connect():
        observed.append("sql_ready")
        return connection

    assert local._wait_migration_postgres(entry, connect, timeout=1) is connection
    assert observed == ["record", "sql_ready"]


def test_migration_ready_waits_for_current_postmaster_opts(monkeypatch, tmp_path):
    process = SimpleNamespace(pid=4321, exited_unreaped=lambda: False)
    entry = {
        "process": process,
        "spec": {
            "root": str(tmp_path),
            "pgdata": str(tmp_path / "pgdata"),
            "pg_bin": "/private/postgres/bin",
        },
        "runtime_port": 23456,
        "restart_port": 23457,
        "identity": None,
    }
    monkeypatch.setattr(
        local, "_source_binary", lambda *_args: "/private/postgres/bin/postgres"
    )
    expected = local._migration_postmaster_opts_line(
        entry, entry["runtime_port"], escape_shell=False
    )
    sentinel = local._migration_postmaster_opts_line(
        entry, entry["restart_port"], escape_shell=True
    )
    entry["temporary_restart_options"] = sentinel
    entry["postmaster_opts_pending"] = True
    states = [sentinel, None, b"previous launch options\n", expected, expected]
    observed = {"options": [], "sleep": 0, "recorded": 0}

    def read_options(_path, *, limit):
        assert limit == 16 * 1024
        raw = states.pop(0) if states else expected
        observed["options"].append(raw)
        if raw is None:
            raise FileNotFoundError
        return raw

    monkeypatch.setattr(local, "read_private", read_options)
    monkeypatch.setattr(local, "_migration_postmaster_pid", lambda _entry: process.pid)
    monkeypatch.setattr(
        local,
        "_write_private_bytes",
        lambda _path, _raw: observed.update(written=True),
    )
    monkeypatch.setattr(
        local,
        "_record_migration_postgres",
        lambda _entry: observed.update(recorded=observed["recorded"] + 1),
    )
    monkeypatch.setattr(
        local.time,
        "sleep",
        lambda _seconds: observed.update(sleep=observed["sleep"] + 1),
    )
    connection = object()

    assert local._wait_migration_postgres(entry, lambda: connection, timeout=1) is connection
    assert observed["options"] == [sentinel, None, b"previous launch options\n", expected, expected]
    assert observed["sleep"] == 3
    assert observed["written"] is True
    assert observed["recorded"] == 1


def test_prepare_migration_postmaster_opts_replaces_stale_runtime_line(monkeypatch, tmp_path):
    spec = {
        "root": str(tmp_path),
        "pgdata": str(tmp_path / "pgdata"),
        "pg_bin": "/private/postgres/bin",
    }
    Path(spec["pgdata"]).mkdir(mode=0o700)
    entry = {"spec": spec, "runtime_port": 23456, "restart_port": 23457}
    monkeypatch.setattr(
        local, "_source_binary", lambda *_args: "/private/postgres/bin/postgres"
    )
    stale = local._migration_postmaster_opts_line(entry, 23456, escape_shell=False)
    path = Path(spec["pgdata"]) / "postmaster.opts"
    path.write_bytes(stale)
    path.chmod(0o600)

    local._prepare_migration_postmaster_opts(entry)

    assert entry["previous_postmaster_options"] == stale
    assert path.read_bytes() == entry["temporary_restart_options"]
    assert path.read_bytes() != stale
    assert entry["postmaster_opts_pending"] is True


@pytest.mark.parametrize(
    "previous", [None, b"/old/postgres -D /old/pgdata\n"], ids=["absent", "legacy"]
)
def test_pending_migration_postmaster_opts_restore_after_spawn_failure(
    monkeypatch, tmp_path, previous
):
    spec = {
        "root": str(tmp_path),
        "pgdata": str(tmp_path / "pgdata"),
        "pg_bin": "/private/postgres/bin",
    }
    Path(spec["pgdata"]).mkdir(mode=0o700)
    entry = {"spec": spec, "runtime_port": 23456, "restart_port": 23457}
    monkeypatch.setattr(
        local, "_source_binary", lambda *_args: "/private/postgres/bin/postgres"
    )

    path = Path(spec["pgdata"]) / "postmaster.opts"
    if previous is not None:
        path.write_bytes(previous)
        path.chmod(0o600)

    local._prepare_migration_postmaster_opts(entry)

    assert path.read_bytes() == entry["temporary_restart_options"]
    assert entry["postmaster_opts_pending"] is True
    assert entry.get("started") is None

    local._restore_migration_postmaster_opts(entry)

    if previous is None:
        assert not path.exists()
    else:
        assert path.read_bytes() == previous
    assert entry["postmaster_opts_pending"] is False
    local._restore_migration_postmaster_opts(entry)
    assert (path.read_bytes() if path.exists() else None) == previous


@pytest.mark.parametrize(
    "previous", [None, b"/old/postgres -D /old/pgdata\n"], ids=["absent", "legacy"]
)
def test_pending_migration_postmaster_opts_restore_retries_fsync_failure(
    monkeypatch, tmp_path, previous
):
    spec = {
        "root": str(tmp_path),
        "pgdata": str(tmp_path / "pgdata"),
        "pg_bin": "/private/postgres/bin",
    }
    Path(spec["pgdata"]).mkdir(mode=0o700)
    path = Path(spec["pgdata"]) / "postmaster.opts"
    entry = {"spec": spec, "runtime_port": 23456, "restart_port": 23457}
    monkeypatch.setattr(
        local, "_source_binary", lambda *_args: "/private/postgres/bin/postgres"
    )
    if previous is not None:
        path.write_bytes(previous)
        path.chmod(0o600)
    local._prepare_migration_postmaster_opts(entry)

    if previous is None:
        original_fsync = local.os.fsync
        failures = {"remaining": 1}

        def fsync_once(fd):
            if failures["remaining"]:
                failures["remaining"] -= 1
                raise OSError("simulated directory fsync failure")
            return original_fsync(fd)

        monkeypatch.setattr(local.os, "fsync", fsync_once)
    else:
        writes = []

        def publish_then_fail_once(target, raw):
            writes.append(raw)
            target.write_bytes(raw)
            target.chmod(0o600)
            if len(writes) == 1:
                raise local.LocalError("migration_activation_durability_unknown")

        monkeypatch.setattr(local, "_write_private_bytes", publish_then_fail_once)

    with pytest.raises(local.LocalError, match="^migration_activation_durability_unknown$"):
        local._restore_migration_postmaster_opts(entry)
    assert entry["postmaster_opts_pending"] is True

    local._restore_migration_postmaster_opts(entry)

    assert (path.read_bytes() if path.exists() else None) == previous
    assert entry["postmaster_opts_pending"] is False
    if previous is not None:
        assert writes == [previous, previous]


def test_migration_pidfile_parses_only_complete_ascii_identity_fields(monkeypatch):
    process = SimpleNamespace(pid=4321)
    entry = {
        "process": process,
        "spec": {"pgdata": "/unused"},
        "runtime_port": 23456,
    }
    monkeypatch.setattr(local, "read_private", lambda *_args: b"43")
    assert local._migration_postmaster_pid(entry) is None

    monkeypatch.setattr(
        local,
        "read_private",
        lambda *_args: "4321\n/Users/test/知识库\n123\n234".encode(),
    )
    assert local._migration_postmaster_pid(entry) is None

    monkeypatch.setattr(
        local,
        "read_private",
        lambda *_args: "4321\n/Users/test/知识库\n123\n23456\n".encode(),
    )
    assert local._migration_postmaster_pid(entry) == process.pid

    monkeypatch.setattr(
        local,
        "read_private",
        lambda *_args: "4321\n/Users/test/知识库\n123\n234\n".encode(),
    )
    with pytest.raises(local.LocalError, match="^migration_postgres_identity_unverified$"):
        local._migration_postmaster_pid(entry)


def test_migration_postmaster_restart_options_quote_real_pg17_format(monkeypatch, tmp_path):
    dollar_marker = tmp_path / "dollar-expanded"
    tick_marker = tmp_path / "backtick-expanded"
    postgres = str(
        tmp_path
        / "pg bin"
        / f"pg$(touch${{IFS}}{dollar_marker})-`touch${{IFS}}{tick_marker}`"
        / "postgres"
    )
    spec = {"pgdata": "/tmp/迁移 数据/pgdata", "pg_bin": "/private/postgres/bin"}
    entry = {"spec": spec, "runtime_port": 23456, "restart_port": 23457}
    original = (
        f'{Path(postgres).resolve()} "-D" "{spec["pgdata"]}" "-c" "port=23456"\n'
    ).encode()
    monkeypatch.setattr(local, "_source_binary", lambda *_args: postgres)
    monkeypatch.setattr(local, "read_private", lambda *_args, **_kwargs: original)
    written = []
    monkeypatch.setattr(
        local, "_write_private_bytes", lambda path, raw: written.append((path, raw))
    )

    local._sanitize_migration_postmaster_opts(entry)

    assert len(written) == 1
    path, options = written[0]
    assert path == Path(spec["pgdata"]) / "postmaster.opts"
    assert b"port=23456" not in options
    assert b'"port=23457"' in options

    # pg_ctl wraps the program field in double quotes before passing it to a
    # shell; escaped substitutions must remain literal path characters.
    program_field = options.split(b' "', 1)[0].decode()
    local.subprocess.run(
        ["/bin/sh", "-c", f'exec "{program_field}"'],
        check=False,
        stdout=local.subprocess.DEVNULL,
        stderr=local.subprocess.DEVNULL,
    )
    assert not dollar_marker.exists()
    assert not tick_marker.exists()

    monkeypatch.setattr(
        local, "read_private", lambda *_args, **_kwargs: written[-1][1]
    )
    entry["started"] = True
    entry["restart_options_sanitized"] = True
    local._restore_migration_postmaster_opts(entry)
    assert len(written) == 2
    _, stable_options = written[-1]
    assert b'"port=5432"' in stable_options
    assert b'"port=23457"' not in stable_options
    local._restore_migration_postmaster_opts(entry)
    assert len(written) == 2


def test_restore_migration_postmaster_opts_rejects_unexpected_file(monkeypatch, tmp_path):
    entry = {
        "spec": {
            "pgdata": str(tmp_path / "pgdata"),
            "pg_bin": "/private/postgres/bin",
        },
        "runtime_port": 23456,
        "restart_port": 23457,
        "started": True,
        "restart_options_sanitized": True,
        "temporary_restart_options": b"expected temporary options\n",
    }
    writes = []
    monkeypatch.setattr(
        local, "_source_binary", lambda *_args: "/private/postgres/bin/postgres"
    )
    monkeypatch.setattr(local, "read_private", lambda *_args, **_kwargs: b"changed\n")
    monkeypatch.setattr(
        local, "_write_private_bytes", lambda *_args: writes.append(_args)
    )

    with pytest.raises(local.LocalError, match="^migration_postgres_restart_options_invalid$"):
        local._restore_migration_postmaster_opts(entry)
    assert writes == []


def test_restore_migration_postmaster_opts_accepts_pg17_rewritten_line(monkeypatch, tmp_path):
    entry = {
        "spec": {
            "pgdata": str(tmp_path / "pgdata"),
            "pg_bin": "/private/postgres/bin",
        },
        "runtime_port": 23456,
        "restart_port": 23457,
        "started": True,
        "restart_options_sanitized": True,
        "temporary_restart_options": b"temporary options\n",
    }
    monkeypatch.setattr(
        local, "_source_binary", lambda *_args: "/private/postgres/bin/postgres"
    )
    pg17_written = local._migration_postmaster_opts_line(
        entry, 23457, escape_shell=False
    )
    writes = []
    monkeypatch.setattr(
        local, "read_private", lambda *_args, **_kwargs: pg17_written
    )
    monkeypatch.setattr(
        local, "_write_private_bytes", lambda _path, data: writes.append(data)
    )

    local._restore_migration_postmaster_opts(entry)

    assert len(writes) == 1
    assert b'"port=5432"' in writes[0]


@pytest.mark.parametrize("publish_before_error", [False, True])
def test_migration_opts_write_failure_remains_recoverable(
    monkeypatch, tmp_path, publish_before_error
):
    entry = {
        "spec": {
            "pgdata": str(tmp_path / "pgdata"),
            "pg_bin": "/private/postgres/bin",
        },
        "runtime_port": 23456,
        "restart_port": 23457,
        "started": True,
    }
    monkeypatch.setattr(
        local, "_source_binary", lambda *_args: "/private/postgres/bin/postgres"
    )
    current = {
        "raw": local._migration_postmaster_opts_line(
            entry, entry["runtime_port"], escape_shell=False
        )
    }
    writes = []
    monkeypatch.setattr(
        local, "read_private", lambda *_args, **_kwargs: current["raw"]
    )

    def write(_path, raw):
        writes.append(raw)
        if len(writes) == 1:
            if publish_before_error:
                current["raw"] = raw
            raise OSError("simulated directory fsync failure")
        current["raw"] = raw

    monkeypatch.setattr(local, "_write_private_bytes", write)
    with pytest.raises(OSError, match="simulated directory fsync failure"):
        local._sanitize_migration_postmaster_opts(entry)

    assert entry["restart_options_sanitized"] is True
    assert entry["temporary_restart_options"] == writes[0]
    local._restore_migration_postmaster_opts(entry)
    assert current["raw"] == local._migration_postmaster_opts_line(
        entry, 5432, escape_shell=True
    )


@pytest.mark.parametrize("field", ["postgres", "pgdata"])
def test_migration_postmaster_restart_options_reject_line_breaks(monkeypatch, field):
    postgres = (
        "/private/postgres/bin/postgres\n"
        if field == "postgres"
        else "/private/postgres/bin/postgres"
    )
    pgdata = "/tmp/pgdata\ninvalid" if field == "pgdata" else "/tmp/pgdata"
    entry = {
        "spec": {"pgdata": pgdata, "pg_bin": "/private/postgres/bin"},
        "runtime_port": 23456,
        "restart_port": 23457,
    }
    monkeypatch.setattr(local, "_source_binary", lambda *_args: postgres)
    monkeypatch.setattr(local, "read_private", lambda *_args, **_kwargs: b"")
    with pytest.raises(local.LocalError, match="^migration_postgres_restart_options_invalid$"):
        local._sanitize_migration_postmaster_opts(entry)


def test_cleanup_retries_sigterm_at_its_entry_before_signal_deferral(monkeypatch):
    calls = []
    monkeypatch.setattr(
        local, "_cleanup_migration_postgres", lambda ownership: calls.append(ownership)
    )
    lines, first_line = inspect.getsourcelines(local._cleanup_migration_postgres_interrupt_safe)
    target_line = first_line + next(
        index for index, line in enumerate(lines) if line.strip() == "completed = False"
    )

    def inject_at_wrapper_entry(frame, event, _arg):
        if (
            event == "line"
            and frame.f_code is local._cleanup_migration_postgres_interrupt_safe.__code__
            and frame.f_lineno == target_line
        ):
            sys.settrace(None)
            os.kill(os.getpid(), signal.SIGTERM)
        return inject_at_wrapper_entry

    ownership = [{"synthetic": "owner"}]
    with local.cancellation_signals():
        sys.settrace(inject_at_wrapper_entry)
        try:
            with pytest.raises(KeyboardInterrupt):
                local._cleanup_migration_postgres_interrupt_safe(ownership)
        finally:
            sys.settrace(None)
    assert calls == [ownership]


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
        local,
        "_set_root_database_admission",
        lambda root, value, *, port=5432: states.__setitem__(root, value),
    )
    monkeypatch.setattr(
        local, "_root_database_admission", lambda root, *, port=5432: states[root]
    )
    monkeypatch.setattr(local, "_migration_client_count", lambda _conn: 0)
    monkeypatch.setattr(local, "_source_connect", lambda *_args, **_kwargs: source_conn)
    monkeypatch.setattr(local, "migration_connect", lambda _root, *, port=5432: target_conn)

    with pytest.raises(RuntimeError, match="probe failure"):
        with local._closed_migration_connections(source, target, {}, {}, identity):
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


def test_run_reconcile_cli_requires_exact_manifest_confirmation_and_dispatches(
    monkeypatch, capsys
):
    captured = {}

    def operation(args):
        captured.update(
            root=str(args.root),
            run_id=args.run_id,
            manifest=args.expected_manifest_sha256,
            confirm=args.confirm_run_id,
        )
        return {"status": "reconciled_failed"}

    monkeypatch.setattr(local, "run_reconcile", operation)
    monkeypatch.setattr(local.os, "umask", lambda _value: None)
    monkeypatch.setattr(local.os, "environ", dict(local.os.environ))
    digest = "a" * 64
    assert local.main(
        [
            "run-reconcile",
            "--root",
            "/tmp/private-root",
            "--run-id",
            "run-123",
            "--expected-manifest-sha256",
            digest,
            "--confirm-run-id",
            "run-123",
            "--output",
            "/tmp/private-root/runs/run-123/reconcile-receipt.json",
        ]
    ) == 0
    assert captured == {
        "root": "/tmp/private-root",
        "run_id": "run-123",
        "manifest": digest,
        "confirm": "run-123",
    }
    assert json.loads(capsys.readouterr().out)["status"] == "reconciled_failed"


def _manual_reconcile_root(
    tmp_path,
    *,
    review_only=True,
    register_roles=None,
    startup_failure=False,
    startup_interruption=False,
    migration_receipt=False,
):
    from vka_core import local_run_state

    root = tmp_path / "run-root"
    root.mkdir(mode=0o700)
    (root / "pgdata").mkdir(mode=0o700)
    (root / "socket").mkdir(mode=0o700)
    (root / "redis").mkdir(mode=0o700)
    (root / "runs").mkdir(mode=0o700)
    run_id = "run-reconcile-1"
    local.write_new(
        root / "local.json",
        {
            "synthetic": True,
            **({local.MIGRATION_CONFIG_KEY: "a" * 64} if migration_receipt else {}),
        },
    )
    endpoint_context = local._service_endpoint_context(
        root, run_id, {"system_id": "12345", "api_port": 39123}, review_only
    )
    endpoint_context_sha = hashlib.sha256(local._private_json_bytes(endpoint_context)).hexdigest()
    digest = local_run_state.create_run(
        root,
        run_id,
        review_only=review_only,
        endpoint_context_sha256=endpoint_context_sha,
    )
    digest = local_run_state.update_run(root, run_id, expected_sha256=digest, state="starting")
    if startup_interruption:
        digest = local_run_state.update_run(
            root,
            run_id,
            expected_sha256=digest,
            state="manual_recovery_required",
        )
        run_dir = root / "runs" / run_id
        local.write_new(run_dir / "service-endpoints.json", endpoint_context)
        return root, run_id, digest
    if startup_failure:
        digest = local_run_state.update_run(
            root,
            run_id,
            expected_sha256=digest,
            state="failed",
            evidence={key: True for key in local_run_state._STARTUP_EXIT},
        )
        local_run_state.create_recovery_block(
            root,
            run_id,
            expected_sha256=digest,
            scan_sha256="c" * 64,
            reason="residual_process",
        )
        run_dir = root / "runs" / run_id
        local.write_new(run_dir / "service-endpoints.json", endpoint_context)
        return root, run_id, digest
    roles = register_roles or (
        ("postgres", "redis", "api")
        if review_only
        else ("postgres", "redis", "api", "imports", "sources")
    )
    for role in roles:
        pid = 500 + local_run_state.ROLES.index(role) + 1
        digest = local_run_state.update_run(
            root,
            run_id,
            expected_sha256=digest,
            state="registered",
            role=role,
            identity={
                "pid": pid,
                "pgid": None if role == "postgres" else pid,
                "os_start_ns": pid * 1000,
                "exe_path": "/bin/synthetic",
                "exe_sha256": "a" * 64,
                "argv_sha256": "b" * 64,
            },
        )
    required = set(local_run_state.ROLES)
    if review_only:
        required -= {"imports", "sources"}
    if set(roles) == required:
        digest = local_run_state.update_run(root, run_id, expected_sha256=digest, state="running")
        for role in roles:
            digest = local_run_state.update_run(
                root, run_id, expected_sha256=digest, state="running", role=role
            )
    digest = local_run_state.update_run(
        root,
        run_id,
        expected_sha256=digest,
        state="manual_recovery_required",
    )
    run_dir = root / "runs" / run_id
    local.write_new(run_dir / "service-endpoints.json", endpoint_context)
    return root, run_id, digest


def _patch_reconcile_os_probes(
    monkeypatch, *, group_members=None, pg_status=3, port_busy=False, identity_status="absent"
):
    import contextlib
    import subprocess

    from vka_core import local_process_probe

    monkeypatch.setattr(local, "locked_stack", lambda _root: contextlib.nullcontext())
    monkeypatch.setattr(
        local,
        "config",
        lambda root: {"root": str(root), "api_port": 39123, "system_id": "12345"},
    )
    monkeypatch.setattr(local, "binary", lambda _config, _name: "/fake/pg_ctl")
    monkeypatch.setattr(
        local,
        "run_command",
        lambda *_args, **_kwargs: b"Database system identifier: 12345\n",
    )
    monkeypatch.setattr(
        local.subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess([], pg_status),
    )
    monkeypatch.setattr(
        local_process_probe, "identity_status", lambda _record: identity_status
    )
    monkeypatch.setattr(
        local_process_probe,
        "process_group_members",
        lambda _pgid: list(group_members or []),
    )
    monkeypatch.setattr(local_process_probe, "process_group_exists", lambda _pgid: False)
    monkeypatch.setattr(local_process_probe, "processes_for_run", lambda _path, _run_id: [])

    class ProbeSocket:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def setsockopt(self, level, option, value):
            assert level == socket.SOL_SOCKET
            assert option == socket.SO_REUSEADDR
            assert value == 1

        def settimeout(self, _timeout):
            pass

        def bind(self, _address):
            if port_busy:
                raise OSError("busy")

        def connect_ex(self, _address):
            return errno.ECONNREFUSED

    monkeypatch.setattr(local.socket, "socket", ProbeSocket)


def test_run_reconcile_requires_all_os_evidence_and_writes_private_receipt(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from vka_core import local_run_state

    root, run_id, digest = _manual_reconcile_root(tmp_path)
    _patch_reconcile_os_probes(monkeypatch)
    result = local.run_reconcile(
        SimpleNamespace(
            root=root,
            run_id=run_id,
            expected_manifest_sha256=digest,
            confirm_run_id=run_id,
            output=root / "runs" / run_id / "reconcile-receipt.json",
        )
    )
    manifest, new_digest = local_run_state.read_run(root, run_id)
    receipt_path = root / "runs" / run_id / "reconcile-receipt.json"
    assert result["status"] == "reconciled_failed"
    assert result["manifest_sha256"] == new_digest
    assert manifest["state"] == "reconciled_failed"
    assert receipt_path.stat().st_mode & 0o777 == 0o600
    receipt = json.loads(receipt_path.read_text())
    assert receipt["run_manifest_sha256"] == digest
    assert receipt["reconciled_manifest_sha256"] == new_digest

    replay = local.run_reconcile(
        SimpleNamespace(
            root=root,
            run_id=run_id,
            expected_manifest_sha256=digest,
            confirm_run_id=run_id,
            output=root / "runs" / run_id / "reconcile-receipt.json",
        )
    )
    assert replay["manifest_sha256"] == new_digest

    receipt_path.unlink()
    with pytest.raises(local.LocalError, match="run_reconcile_original_receipt_missing"):
        local.run_reconcile(
            SimpleNamespace(
                root=root,
                run_id=run_id,
                expected_manifest_sha256=new_digest,
                confirm_run_id=run_id,
                output=receipt_path,
            )
        )

    local.write_new(receipt_path, dict(receipt, format=2))
    with pytest.raises(local.LocalError, match="run_reconcile_original_receipt_invalid"):
        local.run_reconcile(
            SimpleNamespace(
                root=root,
                run_id=run_id,
                expected_manifest_sha256=new_digest,
                confirm_run_id=run_id,
                output=receipt_path,
            )
        )
    receipt_path.unlink()

    local_run_state.create_recovery_block(
        root,
        run_id,
        expected_sha256=new_digest,
        scan_sha256="d" * 64,
        reason="identity_mismatch",
    )
    block_receipt = root / "runs" / run_id / "reconcile-receipt-block-1.json"
    with pytest.raises(local.LocalError, match="run_reconcile_original_receipt_missing"):
        local.run_reconcile(
            SimpleNamespace(
                root=root,
                run_id=run_id,
                expected_manifest_sha256=new_digest,
                confirm_run_id=run_id,
                output=block_receipt,
            )
        )
    assert local_run_state.read_recovery_block(root, run_id)[0]["state"] == "blocked"
    local.write_new(receipt_path, receipt)
    blocked_replay = local.run_reconcile(
        SimpleNamespace(
            root=root,
            run_id=run_id,
            expected_manifest_sha256=new_digest,
            confirm_run_id=run_id,
            output=block_receipt,
        )
    )
    assert blocked_replay["status"] == "recovery_block_cleared"
    assert local_run_state.read_run(root, run_id)[1] == new_digest
    assert local_run_state.read_recovery_block(root, run_id)[0]["state"] == "cleared"
    local_run_state.create_run(root, "run-after-block-clear", review_only=True)


def test_run_reconcile_replay_rechecks_no_block_under_f1_lock(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from vka_core import local_run_state

    root, run_id, digest = _manual_reconcile_root(tmp_path)
    _patch_reconcile_os_probes(monkeypatch)
    initial_args = SimpleNamespace(
        root=root,
        run_id=run_id,
        expected_manifest_sha256=digest,
        confirm_run_id=run_id,
        output=root / "runs" / run_id / "reconcile-receipt.json",
    )
    local.run_reconcile(initial_args)
    verify_snapshot = local_run_state.verify_recovery_snapshot

    def create_block_before_snapshot_check(
        root, run_id, *, expected_manifest_sha256, expected_block_sha256
    ):
        local_run_state.create_recovery_block(
            root,
            run_id,
            expected_sha256=expected_manifest_sha256,
            scan_sha256="c" * 64,
            reason="residual_process",
        )
        return verify_snapshot(
            root,
            run_id,
            expected_manifest_sha256=expected_manifest_sha256,
            expected_block_sha256=expected_block_sha256,
        )

    monkeypatch.setattr(
        local_run_state, "verify_recovery_snapshot", create_block_before_snapshot_check
    )
    with pytest.raises(local.LocalError, match="run_reconcile_final_state_changed"):
        local.run_reconcile(initial_args)
    block, _ = local_run_state.read_recovery_block(root, run_id)
    assert block["state"] == "blocked"


def test_run_reconcile_refuses_unregistered_process_in_run_directory(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from vka_core import local_process_probe

    root, run_id, digest = _manual_reconcile_root(tmp_path)
    _patch_reconcile_os_probes(monkeypatch)
    monkeypatch.setattr(local_process_probe, "processes_for_run", lambda _path, _run_id: [9876])
    with pytest.raises(local.LocalError, match="run_reconcile_unregistered_process_residue"):
        local.run_reconcile(
            SimpleNamespace(
                root=root,
                run_id=run_id,
                expected_manifest_sha256=digest,
                confirm_run_id=run_id,
                output=root / "runs" / run_id / "reconcile-receipt.json",
            )
        )


def test_run_reconcile_replays_durable_receipt_after_manifest_write_interruption(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from vka_core import local_run_state

    root, run_id, digest = _manual_reconcile_root(tmp_path)
    _patch_reconcile_os_probes(monkeypatch)
    original = local_run_state.reconcile_run
    monkeypatch.setattr(
        local_run_state,
        "reconcile_run",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(local_run_state.RunStateError("simulated")),
    )
    args = SimpleNamespace(
        root=root,
        run_id=run_id,
        expected_manifest_sha256=digest,
        confirm_run_id=run_id,
        output=root / "runs" / run_id / "reconcile-receipt.json",
    )
    with pytest.raises(local.LocalError, match="run_reconcile_state_write_failed"):
        local.run_reconcile(args)
    assert local_run_state.read_run(root, run_id)[1] == digest
    receipt_path = root / "runs" / run_id / "reconcile-receipt.json"
    valid_receipt = json.loads(receipt_path.read_text())

    monkeypatch.setattr(local_run_state, "reconcile_run", original)
    malformed_receipts = []
    missing_binding = dict(valid_receipt)
    missing_binding.pop("run_state_before")
    missing_binding.pop("endpoint_context_sha256")
    malformed_receipts.append(missing_binding)
    malformed_receipts.append(dict(valid_receipt, format=2))
    malformed_receipts.append(dict(valid_receipt, reconciled_at=None))
    malformed_receipts.append(dict(valid_receipt, reconciled_at="2026-11-22T12:00:00"))
    for malformed in malformed_receipts:
        receipt_path.unlink()
        local.write_new(receipt_path, malformed)
        with pytest.raises(local.LocalError, match="run_reconcile_receipt_conflict"):
            local.run_reconcile(args)
        assert local_run_state.read_run(root, run_id)[1] == digest

    receipt_path.unlink()
    local.write_new(receipt_path, valid_receipt)
    run_dir = root / "runs" / run_id
    real_fsync = os.fsync
    run_dir_syncs = []

    def record_sync(fd):
        if os.fstat(fd).st_ino == run_dir.stat().st_ino:
            run_dir_syncs.append(True)
        return real_fsync(fd)

    def require_sync_before_commit(*commit_args, **commit_kwargs):
        assert run_dir_syncs
        return original(*commit_args, **commit_kwargs)

    monkeypatch.setattr(local.os, "fsync", record_sync)
    monkeypatch.setattr(local_run_state, "reconcile_run", require_sync_before_commit)
    result = local.run_reconcile(args)
    assert result["status"] == "reconciled_failed"
    assert local_run_state.read_run(root, run_id)[0]["state"] == "reconciled_failed"


@pytest.mark.parametrize("review_only", [True, False])
@pytest.mark.parametrize("legacy_receipt", [True, False])
def test_run_reconcile_replays_held_gate_never_launched_receipt_after_interruption(
    tmp_path, monkeypatch, review_only, legacy_receipt
):
    from types import SimpleNamespace

    from vka_core import local_run_state

    root, run_id, digest = _manual_reconcile_root(
        tmp_path, review_only=review_only, startup_interruption=True
    )
    _patch_reconcile_os_probes(monkeypatch)
    original = local_run_state.reconcile_run
    monkeypatch.setattr(
        local_run_state,
        "reconcile_run",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            local_run_state.RunStateError("simulated")
        ),
    )
    run_dir = root / "runs" / run_id
    args = SimpleNamespace(
        root=root,
        run_id=run_id,
        expected_manifest_sha256=digest,
        confirm_run_id=run_id,
        output=run_dir / "reconcile-receipt.json",
    )

    with pytest.raises(local.LocalError, match="run_reconcile_state_write_failed"):
        local.run_reconcile(args)
    assert local_run_state.read_run(root, run_id)[1] == digest
    receipt = json.loads(args.output.read_text())
    assert receipt["run_state_before"] == "manual_recovery_required"
    assert receipt["scan"]["processes"]["postgres"] == {
        "pid": None,
        "status": "launch_unverified",
    }
    assert all(
        receipt["scan"]["processes"][role] == {"pid": None, "status": "never_launched"}
        for role in ("redis", "api")
    )
    if not review_only:
        assert all(
            receipt["scan"]["processes"][role] == {"pid": None, "status": "never_launched"}
            for role in ("imports", "sources")
        )

    if legacy_receipt:
        # Reconstruct the prior HEAD's on-disk representation, including the
        # successor manifest digest. Its PostgreSQL status was never_launched.
        receipt["scan"]["processes"]["postgres"]["status"] = "never_launched"
        scan_sha = hashlib.sha256(json.dumps(
            receipt["scan"], sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()).hexdigest()
        receipt["scan_sha256"] = scan_sha
        old_manifest, _ = local_run_state.read_run(root, run_id)
        evidence = {key: True for key in local_run_state._RECOVERY_FLAGS}
        evidence.update(
            scan_run_id=run_id, scan_manifest_sha256=digest,
            unregistered_child_scan_sha256=scan_sha,
        )
        successor = local_run_state.transition_manifest(
            old_manifest, "reconciled_failed", confirm_run_id=run_id,
            evidence=evidence, expected_sha256=digest,
        )
        receipt["reconciled_manifest_sha256"] = hashlib.sha256(
            json.dumps(
                successor, sort_keys=True, ensure_ascii=False, separators=(",", ":")
            ).encode()
        ).hexdigest()
        args.output.write_bytes(local._private_json_bytes(receipt))
    monkeypatch.setattr(local_run_state, "reconcile_run", original)
    result = local.run_reconcile(args)
    assert result["status"] == "reconciled_failed"
    reconciled_manifest, reconciled_sha = local_run_state.read_run(root, run_id)
    assert reconciled_manifest["state"] == "reconciled_failed"

    def report_stale_endpoint(*_args, **_kwargs):
        raise local.LocalError("api_port_busy_after_stop")

    monkeypatch.setattr(local, "_service_run_exit_evidence", report_stale_endpoint)
    with pytest.raises(local.LocalError, match="run_restart_blocked"):
        local._assert_prior_service_runs_clean(root, {"api_port": 39123})
    block, _ = local_run_state.read_recovery_block(root, run_id)
    assert block["state"] == "blocked"

    block_receipt_path = run_dir / "reconcile-receipt-block-1.json"
    block_args = SimpleNamespace(
        root=root,
        run_id=run_id,
        expected_manifest_sha256=reconciled_sha,
        confirm_run_id=run_id,
        output=block_receipt_path,
    )
    monkeypatch.setattr(
        local_run_state,
        "reconcile_run",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            local_run_state.RunStateError("simulated block-clear interruption")
        ),
    )
    with pytest.raises(local.LocalError, match="run_reconcile_state_write_failed"):
        local.run_reconcile(block_args)
    assert local_run_state.read_recovery_block(root, run_id)[0]["state"] == "blocked"
    assert json.loads(block_receipt_path.read_text())["run_state_before"] == "reconciled_failed"

    monkeypatch.setattr(local_run_state, "reconcile_run", original)
    retry = local.run_reconcile(block_args)
    assert retry["status"] == "recovery_block_cleared"
    block_receipt = json.loads(block_receipt_path.read_text())
    assert block_receipt["scan"]["processes"]["postgres"] == {
        "pid": None,
        "status": "never_launched" if legacy_receipt else "launch_unverified",
    }
    assert local_run_state.read_recovery_block(root, run_id)[0]["state"] == "cleared"


def test_run_reconcile_retry_syncs_receipt_directory_after_fsync_failure(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from vka_core import local_run_state

    root, run_id, digest = _manual_reconcile_root(tmp_path)
    _patch_reconcile_os_probes(monkeypatch)
    run_dir = root / "runs" / run_id
    real_fsync = os.fsync
    failed = []

    def fail_once_on_run_directory(fd):
        if os.fstat(fd).st_ino == run_dir.stat().st_ino and not failed:
            failed.append(True)
            raise OSError("simulated directory fsync failure")
        return real_fsync(fd)

    monkeypatch.setattr(local.os, "fsync", fail_once_on_run_directory)
    args = SimpleNamespace(
        root=root,
        run_id=run_id,
        expected_manifest_sha256=digest,
        confirm_run_id=run_id,
        output=run_dir / "reconcile-receipt.json",
    )
    with pytest.raises(local.LocalError, match="run_reconcile_receipt_write_failed"):
        local.run_reconcile(args)
    assert local_run_state.read_run(root, run_id)[1] == digest
    assert args.output.exists()

    monkeypatch.setattr(local.os, "fsync", real_fsync)
    result = local.run_reconcile(args)
    assert result["status"] == "reconciled_failed"
    assert local_run_state.read_run(root, run_id)[0]["state"] == "reconciled_failed"


@pytest.mark.parametrize(
    "probe_options,error",
    [
        ({"group_members": [900]}, "run_reconcile_process_group_residue"),
        ({"identity_status": "mismatch"}, "run_reconcile_process_residue"),
        ({"pg_status": 0}, "run_reconcile_postgres_not_stopped"),
        ({"port_busy": True}, "run_reconcile_api_port_busy"),
    ],
)
def test_run_reconcile_refuses_residual_services_without_mutating_manifest(
    tmp_path, monkeypatch, probe_options, error
):
    from types import SimpleNamespace

    from vka_core import local_run_state

    root, run_id, digest = _manual_reconcile_root(tmp_path)
    _patch_reconcile_os_probes(monkeypatch, **probe_options)
    with pytest.raises(local.LocalError, match=error):
        local.run_reconcile(
            SimpleNamespace(
                root=root,
                run_id=run_id,
                expected_manifest_sha256=digest,
                confirm_run_id=run_id,
                output=root / "runs" / run_id / "reconcile-receipt.json",
            )
        )
    assert local_run_state.read_run(root, run_id)[1] == digest
    assert not (root / "runs" / run_id / "reconcile-receipt.json").exists()


def test_run_reconcile_accepts_unregistered_workers_only_behind_held_gate(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from vka_core import local_run_state

    root, run_id, digest = _manual_reconcile_root(
        tmp_path,
        review_only=False,
        register_roles=("postgres", "redis", "api"),
    )
    _patch_reconcile_os_probes(monkeypatch)
    output = root / "runs" / run_id / "reconcile-receipt.json"
    result = local.run_reconcile(
        SimpleNamespace(
            root=root,
            run_id=run_id,
            expected_manifest_sha256=digest,
            confirm_run_id=run_id,
            output=output,
        )
    )
    manifest, _ = local_run_state.read_run(root, run_id)
    receipt = json.loads(output.read_text())
    assert result["status"] == "reconciled_failed"
    assert manifest["state"] == "reconciled_failed"
    assert all(
        receipt["scan"]["processes"][role]["status"] == "never_launched"
        for role in ("imports", "sources")
    )


def test_run_reconcile_recovers_failed_startup_with_unverified_postgres_launch(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from vka_core import local_run_state

    root, run_id, digest = _manual_reconcile_root(tmp_path, startup_failure=True)
    run_dir = root / "runs" / run_id
    args = SimpleNamespace(
        root=root,
        run_id=run_id,
        expected_manifest_sha256=digest,
        confirm_run_id=run_id,
        output=run_dir / "reconcile-receipt-block-1.json",
    )
    _patch_reconcile_os_probes(monkeypatch, port_busy=True)
    with pytest.raises(local.LocalError, match="run_reconcile_api_port_busy"):
        local.run_reconcile(args)
    assert not args.output.exists()

    _patch_reconcile_os_probes(monkeypatch)
    result = local.run_reconcile(args)
    manifest, _ = local_run_state.read_run(root, run_id)
    block, _ = local_run_state.read_recovery_block(root, run_id)
    receipt = json.loads(args.output.read_text())
    assert result["status"] == "recovery_block_cleared"
    assert manifest["state"] == "failed"
    assert receipt["scan"]["processes"]["postgres"] == {
        "pid": None,
        "status": "launch_unverified",
    }
    assert all(
        receipt["scan"]["processes"][role] == {"pid": None, "status": "never_launched"}
        for role in ("redis", "api")
    )
    assert block["state"] == "cleared"


@pytest.mark.parametrize("review_only", [True, False])
def test_run_reconcile_recovers_orphaned_startup_with_unverified_postgres_launch(
    tmp_path, monkeypatch, review_only
):
    from types import SimpleNamespace

    from vka_core import local_run_state

    root, run_id, digest = _manual_reconcile_root(
        tmp_path, review_only=review_only, startup_interruption=True
    )
    run_dir = root / "runs" / run_id
    args = SimpleNamespace(
        root=root,
        run_id=run_id,
        expected_manifest_sha256=digest,
        confirm_run_id=run_id,
        output=run_dir / "reconcile-receipt.json",
    )
    _patch_reconcile_os_probes(monkeypatch)

    result = local.run_reconcile(args)

    manifest, _ = local_run_state.read_run(root, run_id)
    receipt = json.loads(args.output.read_text())
    assert result["status"] == "reconciled_failed"
    assert manifest["state"] == "reconciled_failed"
    expected_roles = ("postgres", "redis", "api") if review_only else local_run_state.ROLES
    assert receipt["scan"]["processes"]["postgres"] == {
        "pid": None,
        "status": "launch_unverified",
    }
    assert all(
        receipt["scan"]["processes"][role]
        == {"pid": None, "status": "never_launched"}
        for role in expected_roles
        if role != "postgres"
    )


def _serve_until_sources_registration(root_path, window, run_id):
    from contextlib import contextmanager, nullcontext

    root = Path(root_path)
    config = local.read_json(root / "local.json")
    local.config = lambda _root: config
    local.validate_inputs = lambda _config: None
    local.artifact_state = lambda _config: config["prerequisites"]
    local.settings_env = lambda *_args: (local.clean_env(), "synthetic")
    local.connect = lambda _root: nullcontext(object())
    local.verify_migrations = lambda _conn: None
    local.uuid4 = lambda: SimpleNamespace(hex=run_id)

    @contextmanager
    def database(_config, *, on_started, on_stopping, on_stopped):
        # Use the launcher PID as the synthetic DB dependency. Its real OS
        # identity disappears with the launcher, without running a postmaster.
        on_started(os.getpid())
        yield

    local.database = database
    from vka_core import local_service_process

    gated_start = local_service_process.GatedService.start

    def start(command, *, env, cwd, log_fd, run_id, role):
        if role in ("redis", "api", "sources"):
            command = [
                sys.executable,
                "-I",
                "-c",
                "from pathlib import Path; import sys,time; "
                "Path(sys.argv[1]).touch(); time.sleep(30)",
                str(root / f"{role}-started"),
                f"--vka-local-run-id={run_id}",
                f"--vka-local-role={role}-target",
            ]
        service = gated_start(
            command,
            env=env,
            cwd=cwd,
            log_fd=log_fd,
            run_id=run_id,
            role=role,
        )
        descriptor = os.open(
            root / "gated-identities.jsonl",
            os.O_WRONLY | os.O_CREAT | os.O_APPEND,
            0o600,
        )
        try:
            os.write(
                descriptor,
                (json.dumps({"role": role, "identity": service.identity}) + "\n").encode(),
            )
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        return service

    local_service_process.GatedService.start = staticmethod(start)
    update = local._RunJournal.update

    def checkpoint(journal, state, **changes):
        if state != "registered" or changes.get("role") != "sources":
            return update(journal, state, **changes)
        if window == "after-registration":
            update(journal, state, **changes)
        # serve() has returned from the real GatedService.start() here.
        identity = changes["identity"]
        print(json.dumps({"run_id": journal.run_id, "identity": identity}), flush=True)
        sys.stdin.buffer.read(1)
        raise AssertionError("launcher was not killed at the held registration gate")

    local._RunJournal.update = checkpoint
    local.serve(SimpleNamespace(root=root, review_only=False))


def _enable_isolated_linux_subreaper():
    if not sys.platform.startswith("linux"):
        return
    if not hasattr(os, "pidfd_open"):
        pytest.skip("Linux handshake ownership test requires pidfd support")

    import ctypes

    # The test runs in its own helper process, so it adopts only processes
    # created by this scenario and cannot change pytest's process tree.
    libc = ctypes.CDLL(None, use_errno=True)
    assert libc.prctl(36, 1, 0, 0, 0) == 0  # PR_SET_CHILD_SUBREAPER


def _reap_isolated_linux_children(*, timeout=10):
    import time

    if not sys.platform.startswith("linux"):
        return

    children_file = Path(f"/proc/{os.getpid()}/task/{os.getpid()}/children")
    deadline = time.monotonic() + timeout
    while True:
        try:
            child_pids = [
                int(value)
                for value in children_file.read_text().split()
            ]
        except (OSError, ValueError) as exc:
            raise AssertionError("cannot enumerate isolated test children") from exc
        if not child_pids:
            return
        for pid in child_pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        for pid in child_pids:
            try:
                os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                pass
            except InterruptedError:
                pass
        if time.monotonic() >= deadline:
            raise AssertionError(f"isolated test children remain: {child_pids}")
        time.sleep(0.01)


def _assert_no_isolated_linux_children():
    if not sys.platform.startswith("linux"):
        return
    children_file = Path(f"/proc/{os.getpid()}/task/{os.getpid()}/children")
    try:
        child_pids = children_file.read_text().split()
    except OSError as exc:
        raise AssertionError("cannot verify isolated test children") from exc
    assert not child_pids, f"unexpected isolated test children remain: {child_pids}"


def _read_line_before_deadline(stream, *, timeout):
    import select
    import time

    deadline = time.monotonic() + timeout
    value = bytearray()
    while not value.endswith(b"\n"):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError("launcher checkpoint read timed out")
        ready, _, _ = select.select([stream], [], [], remaining)
        if not ready:
            raise AssertionError("launcher checkpoint read timed out")
        byte = os.read(stream.fileno(), 1)
        if not byte:
            raise AssertionError("launcher exited before checkpoint line completed")
        value.extend(byte)
        if len(value) > 8192:
            raise AssertionError("launcher checkpoint line exceeded limit")
    return bytes(value)


def _valid_test_process_identity(record, *, supervisor=False):
    role = record.get("role") if type(record) is dict else None
    return (
        type(record) is dict
        and (role in {"redis", "api", "sources"} if supervisor else role is None)
        and type(record.get("pid")) is int
        and record["pid"] > 0
        and record["pid"] <= 2**31 - 1
        and type(record.get("pgid")) is int
        and record["pgid"] > 0
        and record["pgid"] <= 2**31 - 1
        and type(record.get("os_start_ns")) is int
        and record["os_start_ns"] >= 0
        and type(record.get("exe_path")) is str
        and bool(record["exe_path"])
        and type(record.get("exe_sha256")) is str
        and len(record["exe_sha256"]) == 64
        and all(char in "0123456789abcdef" for char in record["exe_sha256"])
        and type(record.get("argv_sha256")) is str
        and len(record["argv_sha256"]) == 64
        and all(char in "0123456789abcdef" for char in record["argv_sha256"])
    )


def _cleanup_gated_supervisors(root, run_id, identities):
    import time

    from vka_core import local_process_probe

    run_dir = root / "runs" / run_id
    identity_records = list(identities)
    identity_log = root / "gated-identities.jsonl"
    launcher_identity_file = root / "launcher-identity.json"
    identity_log_error = None
    try:
        for line in identity_log.read_text().splitlines():
            try:
                envelope = json.loads(line)
                record = envelope["identity"]
                role = envelope["role"]
                if role not in {"redis", "api", "sources"}:
                    raise ValueError("supervisor role is invalid")
                record = {**record, "role": role}
                if not _valid_test_process_identity(record, supervisor=True):
                    raise ValueError("identity record is incomplete")
                identity_records.append(record)
            except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
                identity_log_error = exc
    except FileNotFoundError:
        pass
    except (OSError, UnicodeError) as exc:
        identity_log_error = exc
    launcher_records = []
    try:
        launcher_record = json.loads(launcher_identity_file.read_text())
        if not _valid_test_process_identity(launcher_record):
            raise ValueError("launcher identity record is incomplete")
        launcher_records.append(launcher_record)
    except FileNotFoundError:
        pass
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        identity_log_error = exc
    pids = {
        record["pid"]
        for record in identity_records
        if _valid_test_process_identity(record, supervisor=True)
    }
    census_error = None
    for attempt in range(3):
        try:
            all_candidates = set(
                local_process_probe.processes_for_run(run_dir, run_id)
            )
            if run_dir.exists():
                in_private_directory = set(
                    local_process_probe.processes_in_directory(run_dir)
                )
            else:
                in_private_directory = set()
            candidates = all_candidates.intersection(in_private_directory)
            marker_candidates = all_candidates.difference(in_private_directory)
            census_error = None
            break
        except (OSError, local_process_probe.ProcessProbeError) as exc:
            census_error = exc
            if attempt < 2:
                time.sleep(0.02)
    if census_error is not None:
        candidates = set()
        marker_candidates = set()

    marker = f"--vka-local-run-id={run_id}"
    groups_to_wait = {
        record["pgid"]
        for record in identity_records
        if _valid_test_process_identity(record, supervisor=True)
    }
    groups_to_kill = set()
    target_records = []
    for record in identity_records:
        if not _valid_test_process_identity(record, supervisor=True):
            continue
        try:
            status = local_process_probe.identity_status(record)
        except local_process_probe.ProcessProbeError:
            continue
        if status != "match" or record["pid"] != record["pgid"]:
            continue
        if not run_dir.exists() or record["pid"] not in candidates:
            continue
        try:
            argv = local_process_probe.process_argv(record["pid"])
            process_group = os.getpgid(record["pid"])
        except (OSError, local_process_probe.ProcessProbeError):
            continue
        if (
            marker in argv
            and f"--vka-local-role={record['role']}" in argv
            and process_group == record["pgid"]
        ):
            groups_to_kill.add(record["pgid"])
    for pid in candidates:
        try:
            argv = local_process_probe.process_argv(pid)
            if marker not in argv:
                continue
            target_role = next(
                (
                    role
                    for role in ("redis", "api", "sources")
                    if f"--vka-local-role={role}-target" in argv
                ),
                None,
            )
            if target_role is not None:
                target_identity = local_process_probe.identity(pid)
                if (
                    _valid_test_process_identity(target_identity)
                    and f"--vka-local-role={target_role}-target" in argv
                ):
                    target_records.append(target_identity)
                    pids.add(pid)
            pgid = os.getpgid(pid)
            if pgid not in groups_to_kill and pid == pgid:
                role = next(
                    (
                        candidate_role
                        for candidate_role in ("redis", "api", "sources")
                        if f"--vka-local-role={candidate_role}" in argv
                    ),
                    None,
                )
                if role is not None:
                    discovered = local_process_probe.identity(pid)
                    discovered["role"] = role
                    if (
                        _valid_test_process_identity(discovered, supervisor=True)
                        and local_process_probe.identity_status(discovered) == "match"
                        and pid in candidates
                    ):
                        groups_to_wait.add(pgid)
                        groups_to_kill.add(pgid)
            if pgid in groups_to_kill:
                pids.add(pid)
                groups_to_wait.add(pgid)
        except ProcessLookupError:
            continue
        except (OSError, local_process_probe.ProcessProbeError) as exc:
            identity_log_error = exc
            continue
    for pid in marker_candidates:
        try:
            argv = local_process_probe.process_argv(pid)
            if marker not in argv:
                continue
            if any(
                f"--vka-local-role={role}" in argv
                for role in ("redis", "api", "sources")
            ):
                continue
            observed_identity = local_process_probe.identity(pid)
            if not _valid_test_process_identity(observed_identity):
                continue
            if observed_identity["pid"] == observed_identity["pgid"]:
                continue
            launcher_records.append(observed_identity)
        except ProcessLookupError:
            continue
        except (OSError, local_process_probe.ProcessProbeError) as exc:
            identity_log_error = exc
            continue
    launcher_records = list(
        {
            (record["pid"], record["os_start_ns"]): record
            for record in launcher_records
        }.values()
    )
    target_records = list(
        {
            (record["pid"], record["os_start_ns"]): record
            for record in target_records
        }.values()
    )

    for record in launcher_records:
        try:
            argv = local_process_probe.process_argv(record["pid"])
            status = local_process_probe.identity_status(record)
        except local_process_probe.ProcessProbeError:
            continue
        if status == "match" and marker in argv and not any(
            f"--vka-local-role={role}" in argv
            for role in ("redis", "api", "sources")
        ):
            try:
                os.kill(record["pid"], signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError:
                pass
    for record in target_records:
        try:
            argv = local_process_probe.process_argv(record["pid"])
            status = local_process_probe.identity_status(record)
        except local_process_probe.ProcessProbeError:
            continue
        if status == "match" and marker in argv and any(
            f"--vka-local-role={role}-target" in argv
            for role in ("redis", "api", "sources")
        ):
            try:
                os.kill(record["pid"], signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError:
                pass
    for pgid in groups_to_kill:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            pass

    deadline = time.monotonic() + 10
    timed_out_groups = []
    timed_out_single_process_pids = []
    while True:
        if sys.platform.startswith("linux"):
            for pid in tuple(pids):
                try:
                    os.waitpid(pid, os.WNOHANG)
                except ChildProcessError:
                    pass
                except InterruptedError:
                    pass
        remaining_groups = []
        for pgid in groups_to_wait:
            try:
                if local_process_probe.process_group_members(pgid) or (
                    local_process_probe.process_group_exists(pgid)
                ):
                    remaining_groups.append(pgid)
            except local_process_probe.ProcessProbeError:
                remaining_groups.append(pgid)
        remaining_single_process_pids = []
        for record in [*launcher_records, *target_records]:
            try:
                if local_process_probe.identity_status(record) == "match":
                    remaining_single_process_pids.append(record["pid"])
            except local_process_probe.ProcessProbeError:
                remaining_single_process_pids.append(record["pid"])
        if not remaining_groups and not remaining_single_process_pids:
            break
        if time.monotonic() >= deadline:
            timed_out_groups = remaining_groups
            timed_out_single_process_pids = remaining_single_process_pids
            break
        time.sleep(0.01)
    if timed_out_groups or timed_out_single_process_pids:
        raise AssertionError(
            "test-owned processes remain: "
            f"groups={timed_out_groups}, "
            f"single_process_pids={timed_out_single_process_pids}"
        )
    if census_error is not None:
        raise AssertionError(
            "cannot confirm cleanup of gated service processes after known-child reaping"
        ) from census_error
    if identity_log_error is not None:
        raise AssertionError("cannot read all gated supervisor identity receipts") from (
            identity_log_error
        )


def _assert_gated_process_groups_gone(identities, *, timeout=10):
    import time

    from vka_core import local_process_probe

    expected_groups = {record["pgid"] for record in identities}
    deadline = time.monotonic() + timeout
    while True:
        remaining = []
        for pgid in expected_groups:
            if local_process_probe.process_group_members(pgid) or (
                local_process_probe.process_group_exists(pgid)
            ):
                remaining.append(pgid)
        if not remaining:
            return
        if time.monotonic() >= deadline:
            raise AssertionError(f"gated service process groups remain: {remaining}")
        time.sleep(0.01)


def _kill_launcher_and_wait_for_gated_supervisors(launcher, identities):
    import select
    import time
    from contextlib import ExitStack

    pids = [record["pid"] for record in identities]
    deadline = time.monotonic() + 10
    with ExitStack() as stack:
        if sys.platform == "darwin":
            watcher = select.kqueue()
            stack.callback(watcher.close)
            events = [
                select.kevent(
                    pid,
                    filter=select.KQ_FILTER_PROC,
                    flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                    fflags=select.KQ_NOTE_EXIT,
                )
                for pid in pids
            ]
            watcher.control(events, 0, 0)
        else:
            pidfds = {}
            for pid in pids:
                pidfd = os.pidfd_open(pid)
                pidfds[pid] = pidfd
                stack.callback(os.close, pidfd)

        if launcher.poll() is None:
            launcher.kill()
        assert launcher.wait(timeout=10) == -signal.SIGKILL
        if sys.platform == "darwin":
            pending = set(pids)
            while pending:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(
                        f"gated supervisors did not exit: {sorted(pending)}"
                    )
                observed = watcher.control(None, len(pending), remaining)
                if not observed:
                    raise AssertionError(
                        f"gated supervisors did not exit: {sorted(pending)}"
                    )
                pending.difference_update(event.ident for event in observed)
        else:
            pending = dict(pidfds)
            while pending:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(
                        f"gated supervisors did not exit: {sorted(pending)}"
                    )
                ready, _, _ = select.select(list(pending.values()), [], [], remaining)
                if not ready:
                    raise AssertionError(
                        f"gated supervisors did not exit: {sorted(pending)}"
                    )
                for pid in [pid for pid, fd in pending.items() if fd in ready]:
                    waited_pid, _ = os.waitpid(pid, 0)
                    assert waited_pid == pid
                    del pending[pid]
        _assert_gated_process_groups_gone(identities)


def _run_serve_handshake_reconcile_scenario(root_path, window, run_id):
    import subprocess

    _enable_isolated_linux_subreaper()

    root = Path(root_path)
    from vka_core import local_process_probe, local_run_state

    for directory in ("pgdata", "socket", "redis", "runs"):
        (root / directory).mkdir(mode=0o700)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        api_port = probe.getsockname()[1]
    config = {
        "root": str(root),
        "restore_hold": False,
        "api_port": api_port,
        "system_id": "12345",
        "prerequisites": {"synthetic": "fixed"},
        "redis_bin": str(root / "redis-target"),
        "pg_bin": str(root),
        "model_root": str(root / "model"),
        "assets": str(root / "assets.json"),
    }
    local.write_new(root / "local.json", config)
    for name, script in (
        ("redis-target", ': > "$0.started"'),
        ("pg_controldata", "printf '%s\\n' 'Database system identifier: 12345'"),
        ("pg_ctl", "exit 3"),
    ):
        (root / name).write_text(f"#!/bin/sh\n{script}\n")
        (root / name).chmod(0o700)

    markers = [root / f"{role}-started" for role in ("redis", "api", "sources")]
    launch_code = (
        "import runpy, sys; "
        "runpy.run_path(sys.argv[1])['_serve_until_sources_registration'](*sys.argv[2:5])"
    )
    log = root / "launcher.log"
    identities = []
    launcher = None
    try:
        with log.open("wb") as stderr:
            with subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    launch_code,
                    __file__,
                    str(root),
                    window,
                    run_id,
                    f"--vka-local-run-id={run_id}",
                ],
                env=local.clean_env(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=stderr,
            ) as launcher:
                try:
                    from vka_core import local_process_probe

                    launcher_identity = local_process_probe.identity(launcher.pid)
                    descriptor = os.open(
                        root / "launcher-identity.json",
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                        0o600,
                    )
                    try:
                        payload = json.dumps(launcher_identity).encode()
                        written = 0
                        while written < len(payload):
                            written += os.write(descriptor, payload[written:])
                        os.fsync(descriptor)
                    finally:
                        os.close(descriptor)
                    checkpoint = _read_line_before_deadline(launcher.stdout, timeout=15)
                    reached = json.loads(checkpoint)
                    assert reached["run_id"] == run_id
                    identity = reached["identity"]
                    pid = identity["pid"]
                    manifest_before_kill, _ = local_run_state.read_run(root, run_id)
                    assert manifest_before_kill["state"] == "starting"
                    assert manifest_before_kill["startup_gate"] == "held"
                    identities = [
                        {
                            **manifest_before_kill["processes"][role],
                            "role": role,
                        }
                        for role in ("redis", "api")
                    ]
                    identities.append({**identity, "role": "sources"})
                    assert all(
                        record["state"] == "registered" for record in identities[:-1]
                    )
                    assert len({record["pid"] for record in identities}) == 3
                    assert all(record["pid"] == record["pgid"] for record in identities)
                    assert all(
                        local_process_probe.identity_status(record) == "match"
                        for record in identities
                    )
                    assert not any(marker.exists() for marker in markers)
                    _kill_launcher_and_wait_for_gated_supervisors(launcher, identities)
                    _assert_no_isolated_linux_children()
                except BaseException as failure:
                    if launcher.poll() is None:
                        try:
                            launcher.kill()
                            launcher.wait(timeout=10)
                        except BaseException as cleanup_error:
                            failure.add_note(
                                f"launcher cleanup also failed: {cleanup_error!r}"
                            )
                    raise

        # From here to the final assertion, failure cleanup is the only path
        # allowed to send signals. A passing scenario must prove the manifest,
        # marker, and reconciliation evidence before any cleanup can run.
        assert all(not marker.exists() for marker in markers)

        manifest, crashed_sha = local_run_state.read_run(root, run_id)
        assert manifest["state"] == "starting"
        assert manifest["startup_gate"] == "held"
        assert manifest["processes"]["postgres"]["pid"] == launcher.pid
        assert manifest["processes"]["api"]["state"] == "registered"
        assert manifest["processes"]["redis"]["state"] == "registered"
        worker = manifest["processes"]["sources"]
        if window == "before-registration":
            assert (worker["state"], worker["pid"], worker["pgid"]) == (
                "prepared",
                None,
                None,
            )
            worker_observation = {"pid": None, "status": "never_launched"}
        else:
            assert worker == {**identity, "state": "registered", "exit_code": None}
            worker_observation = {"pid": pid, "status": "absent"}
        assert manifest["processes"]["imports"]["state"] == "prepared"

        output = root / "runs" / run_id / "reconcile-receipt.json"
        args = SimpleNamespace(
            root=root,
            run_id=run_id,
            expected_manifest_sha256=crashed_sha,
            confirm_run_id=run_id,
            output=output,
        )
        original_config = local.config
        local.config = lambda _root: config
        try:
            with pytest.raises(
                local.LocalError,
                match="^run_reconcile_requires_manual_recovery$",
            ):
                local.run_reconcile(args)
            assert not output.exists()
            assert local_run_state.read_run(root, run_id) == (manifest, crashed_sha)

            with local.locked_stack(root), pytest.raises(
                local.LocalError,
                match="^run_restart_blocked$",
            ):
                local._assert_prior_service_runs_clean(root, config)
            manual, manual_sha = local_run_state.read_run(root, run_id)
            assert manual == {**manifest, "state": "manual_recovery_required"}
            args.expected_manifest_sha256 = manual_sha
            assert local.run_reconcile(args)["status"] == "reconciled_failed"

            reconciled, reconciled_sha = local_run_state.read_run(root, run_id)
            receipt = json.loads(output.read_text())
            assert reconciled["state"] == "reconciled_failed"
            assert reconciled["startup_gate"] == "held"
            assert reconciled["processes"] == manifest["processes"]
            assert receipt["run_manifest_sha256"] == manual_sha
            assert receipt["reconciled_manifest_sha256"] == reconciled_sha
            assert receipt["scan"]["processes"]["sources"] == worker_observation
            assert receipt["scan"]["unregistered_run_directory_pids"] == []
            assert all(not marker.exists() for marker in markers)
        finally:
            local.config = original_config
    except BaseException as failure:
        cleanup_errors = []
        if launcher is not None and launcher.poll() is None:
            try:
                launcher.kill()
                launcher.wait(timeout=10)
            except BaseException as exc:
                cleanup_errors.append(exc)
        try:
            _cleanup_gated_supervisors(root, run_id, identities)
        except BaseException as exc:
            cleanup_errors.append(exc)
        try:
            _reap_isolated_linux_children(timeout=10)
        except BaseException as exc:
            cleanup_errors.append(exc)
        for error in cleanup_errors:
            failure.add_note(f"scenario cleanup also failed: {error!r}")
        raise


@pytest.mark.parametrize("window", ["before-registration", "after-registration"])
def test_serve_sigkill_at_worker_held_gate_registration_reconciles(root, window):
    import subprocess
    import uuid

    if sys.platform.startswith("linux") and not hasattr(os, "pidfd_open"):
        pytest.skip("Linux handshake ownership test requires pidfd support")
    run_id = f"run-handshake-{uuid.uuid4().hex}"
    helper_code = (
        "import runpy, signal, sys\n"
        "def _request_cleanup(signum, frame):\n"
        "    raise TimeoutError('isolated handshake helper deadline exceeded')\n"
        "signal.signal(signal.SIGTERM, _request_cleanup)\n"
        "runpy.run_path(sys.argv[1])['_run_serve_handshake_reconcile_scenario'](*sys.argv[2:])\n"
    )
    command = [
        sys.executable,
        "-I",
        "-B",
        "-c",
        helper_code,
        __file__,
        str(root),
        window,
        run_id,
    ]
    with subprocess.Popen(
        command,
        env=local.clean_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as helper:
        try:
            stdout, stderr = helper.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            try:
                helper.send_signal(signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                stdout, stderr = helper.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                try:
                    helper.kill()
                except ProcessLookupError:
                    pass
                stdout, stderr = helper.communicate()
                cleanup_error = None
                try:
                    _cleanup_gated_supervisors(Path(root), run_id, [])
                except BaseException as exc:
                    cleanup_error = repr(exc)
                raise AssertionError(
                    "isolated handshake helper exceeded its cleanup deadline; "
                    f"parent fallback cleanup error={cleanup_error!r}\n"
                    f"stdout:\n{stdout}\nstderr:\n{stderr}"
                ) from None
    result = SimpleNamespace(returncode=helper.returncode, stdout=stdout, stderr=stderr)
    assert result.returncode == 0, (
        f"isolated handshake scenario failed ({result.returncode})\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


def test_live_stack_lock_prevents_serve_and_reconcile_manifest_mutations(
    tmp_path, monkeypatch
):
    import subprocess
    from types import SimpleNamespace

    from vka_core import local_run_state

    root = tmp_path / "locked-root"
    root.mkdir(mode=0o700)
    (root / "runs").mkdir(mode=0o700)
    run_id = "held-stack-run"
    digest = local_run_state.create_run(root, run_id, review_only=True)
    digest = local_run_state.update_run(
        root, run_id, expected_sha256=digest, state="starting"
    )
    for index, role in enumerate(("postgres", "redis", "api"), start=1):
        pid = 9000 + index
        digest = local_run_state.update_run(
            root,
            run_id,
            expected_sha256=digest,
            state="registered",
            role=role,
            identity={
                "pid": pid,
                "pgid": None if role == "postgres" else pid,
                "os_start_ns": 200 + index,
                "exe_path": "/bin/synthetic",
                "exe_sha256": "a" * 64,
                "argv_sha256": "b" * 64,
            },
        )
    digest = local_run_state.update_run(
        root, run_id, expected_sha256=digest, state="running"
    )
    for role in ("postgres", "redis", "api"):
        digest = local_run_state.update_run(
            root, run_id, expected_sha256=digest, state="running", role=role
        )

    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import fcntl,os,sys,time; fd=os.open(sys.argv[1], "
            "os.O_CREAT|os.O_RDWR, 0o600); "
            "fcntl.flock(fd, fcntl.LOCK_EX|fcntl.LOCK_NB); "
            "print('ready', flush=True); time.sleep(30)",
            str(root / "lifecycle.lock"),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "ready"
        with pytest.raises(local.LocalError, match="stack_is_busy"):
            local.serve(SimpleNamespace(root=root, review_only=False))
        with pytest.raises(local.LocalError, match="stack_is_busy"):
            local.run_reconcile(
                SimpleNamespace(
                    root=root,
                    run_id=run_id,
                    expected_manifest_sha256=digest,
                    confirm_run_id=run_id,
                    output=root / "runs" / run_id / "reconcile-receipt.json",
                )
            )
        manifest, current_digest = local_run_state.read_run(root, run_id)
        assert current_digest == digest
        assert manifest["state"] == "running"
        assert not (root / "runs" / run_id / "reconcile-receipt.json").exists()
    finally:
        holder.terminate()
        holder.wait(timeout=5)


def test_run_reconcile_binds_postgres_and_api_to_persisted_endpoint_context(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from vka_core import local_run_state

    root, run_id, digest = _manual_reconcile_root(tmp_path)
    _patch_reconcile_os_probes(monkeypatch)
    monkeypatch.setattr(
        local,
        "config",
        lambda selected: {
            "root": str(selected),
            "api_port": 39124,
            "system_id": "12345",
        },
    )
    with pytest.raises(local.LocalError, match="run_reconcile_endpoint_context_mismatch"):
        local.run_reconcile(
            SimpleNamespace(
                root=root,
                run_id=run_id,
                expected_manifest_sha256=digest,
                confirm_run_id=run_id,
                output=root / "runs" / run_id / "reconcile-receipt.json",
            )
        )
    assert local_run_state.read_run(root, run_id)[1] == digest


def test_run_reconcile_rejects_postgres_system_id_mismatch(tmp_path, monkeypatch):
    from types import SimpleNamespace

    root, run_id, digest = _manual_reconcile_root(tmp_path)
    _patch_reconcile_os_probes(monkeypatch)
    monkeypatch.setattr(
        local,
        "config",
        lambda selected: {
            "root": str(selected),
            "api_port": 39123,
            "system_id": "54321",
        },
    )
    with pytest.raises(local.LocalError, match="run_reconcile_endpoint_context_mismatch"):
        local.run_reconcile(
            SimpleNamespace(
                root=root,
                run_id=run_id,
                expected_manifest_sha256=digest,
                confirm_run_id=run_id,
                output=root / "runs" / run_id / "reconcile-receipt.json",
            )
        )


def test_run_reconcile_accepts_activated_root_config_sha_change(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from vka_core import local_run_state

    root, run_id, digest = _manual_reconcile_root(tmp_path, migration_receipt=True)
    config_path = root / "local.json"
    updated_config = {"synthetic": True, local.MIGRATION_CONFIG_KEY: "f" * 64}
    config_path.write_bytes(local._private_json_bytes(updated_config))
    config_path.chmod(0o600)
    _patch_reconcile_os_probes(monkeypatch)
    monkeypatch.setattr(local, "config", lambda selected: {
        "root": str(selected), "api_port": 39123, "system_id": "12345",
        local.MIGRATION_CONFIG_KEY: "f" * 64,
    })

    result = local.run_reconcile(
        SimpleNamespace(
            root=root,
            run_id=run_id,
            expected_manifest_sha256=digest,
            confirm_run_id=run_id,
            output=root / "runs" / run_id / "reconcile-receipt.json",
        )
    )

    assert result["status"] == "reconciled_failed"
    receipt = json.loads((root / "runs" / run_id / "reconcile-receipt.json").read_text())
    assert receipt["endpoint_context_sha256"] == local_run_state.read_run(root, run_id)[0][
        "endpoint_context_sha256"
    ]
    assert local_run_state.read_run(root, run_id)[0]["state"] == "reconciled_failed"


def test_migration_wall_deadline_installs_one_total_timer():
    import time

    with pytest.raises(local.MigrationDeadlineExceeded, match="migration_deadline_exceeded"):
        with local._migration_wall_deadline(1):
            time.sleep(0.6)
            time.sleep(0.6)


@pytest.mark.parametrize("migration_root", [False, True])
def test_endpoint_config_drift_cannot_change_pg_binary(tmp_path, monkeypatch, migration_root):
    from types import SimpleNamespace

    root, run_id, digest = _manual_reconcile_root(
        tmp_path, migration_receipt=migration_root
    )
    _patch_reconcile_os_probes(monkeypatch)
    path = root / "local.json"
    changed = json.loads(path.read_text())
    changed["pg_bin"] = "/different-postgres"
    path.write_bytes(local._private_json_bytes(changed))
    current = {"root": str(root), "api_port": 39123, "system_id": "12345", **changed}
    monkeypatch.setattr(local, "config", lambda _root: current)
    monkeypatch.setattr(local, "binary", lambda *_args: pytest.fail("must reject before probe"))
    with pytest.raises(local.LocalError, match="run_reconcile_endpoint_context_mismatch"):
        local.run_reconcile(SimpleNamespace(
            root=root, run_id=run_id, expected_manifest_sha256=digest,
            confirm_run_id=run_id, output=root / "runs" / run_id / "reconcile-receipt.json",
        ))
    from vka_core import local_run_state

    manifest, _ = local_run_state.read_run(root, run_id)
    with pytest.raises(local.LocalError, match="run_endpoint_context_mismatch"):
        local._prior_run_endpoint_config(root, run_id, current, manifest)


def test_migration_deadline_after_root_reservation_removes_owned_empty_root(
    tmp_path, monkeypatch
):
    root = tmp_path / "reserved-target"

    def signal_pending_alarm(how, _mask):
        if how == local.signal.SIG_BLOCK:
            return set()
        raise local.LocalError("migration_deadline_exceeded")

    monkeypatch.setattr(local.signal, "pthread_sigmask", signal_pending_alarm)
    reserved_identity = None
    with pytest.raises(local.LocalError, match="migration_deadline_exceeded"):
        try:
            with local._migration_root_reservation(root) as reserved_identity:
                pass
        except local.LocalError:
            local._remove_empty_migration_reservation(root, reserved_identity)
            raise

    assert reserved_identity is not None
    assert not root.exists()


def test_run_reconcile_rejects_replaced_context_even_when_current_config_matches(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from vka_core import local_run_state

    root, run_id, digest = _manual_reconcile_root(tmp_path)
    run_dir = root / "runs" / run_id
    context_path = run_dir / "service-endpoints.json"
    context_path.unlink()
    replacement = local._service_endpoint_context(
        root,
        run_id,
        {"system_id": "12345", "api_port": 39124},
        True,
    )
    local.write_new(context_path, replacement)
    _patch_reconcile_os_probes(monkeypatch)
    monkeypatch.setattr(
        local,
        "config",
        lambda selected: {
            "root": str(selected),
            "api_port": 39124,
            "system_id": "12345",
        },
    )
    with pytest.raises(local.LocalError, match="run_reconcile_endpoint_context_unbound"):
        local.run_reconcile(
            SimpleNamespace(
                root=root,
                run_id=run_id,
                expected_manifest_sha256=digest,
                confirm_run_id=run_id,
                output=root / "runs" / run_id / "reconcile-receipt.json",
            )
        )
    assert local_run_state.read_run(root, run_id)[1] == digest


def test_run_reconcile_probes_reused_historical_pgid_once(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from vka_core import local_process_probe, local_run_state

    root, run_id, _digest = _manual_reconcile_root(tmp_path)
    manifest, _ = local_run_state.read_run(root, run_id)
    shared_pgid = manifest["processes"]["redis"]["pgid"]
    manifest["processes"]["api"]["pgid"] = shared_pgid
    for role in ("redis", "api"):
        manifest["processes"][role]["state"] = "stopped"
        manifest["processes"][role]["exit_code"] = 0
    manifest_path = root / "runs" / run_id / "service-run.json"
    manifest_path.write_bytes(local_run_state._canonical(manifest))
    digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()

    _patch_reconcile_os_probes(monkeypatch)
    group_calls = []
    monkeypatch.setattr(
        local_process_probe,
        "process_group_members",
        lambda pgid: group_calls.append(pgid) or [],
    )
    result = local.run_reconcile(
        SimpleNamespace(
            root=root,
            run_id=run_id,
            expected_manifest_sha256=digest,
            confirm_run_id=run_id,
            output=root / "runs" / run_id / "reconcile-receipt.json",
        )
    )
    assert result["status"] == "reconciled_failed"
    assert group_calls.count(shared_pgid) == 1


def test_run_reconcile_clears_terminal_recovery_block_and_unblocks_next_run(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from vka_core import local_run_state

    root = tmp_path / "terminal-root"
    root.mkdir(mode=0o700)
    for name in ("pgdata", "socket", "redis"):
        (root / name).mkdir(mode=0o700)
    run_id = "run-terminal-1"
    local.write_new(root / "local.json", {"synthetic": True})
    endpoint_context = local._service_endpoint_context(
        root, run_id, {"system_id": "12345", "api_port": 39123}, True
    )
    endpoint_context_sha = hashlib.sha256(local._private_json_bytes(endpoint_context)).hexdigest()
    digest = local_run_state.create_run(
        root,
        run_id,
        review_only=True,
        endpoint_context_sha256=endpoint_context_sha,
    )
    digest = local_run_state.update_run(root, run_id, expected_sha256=digest, state="starting")
    for role, pid in (("postgres", 601), ("redis", 602), ("api", 603)):
        digest = local_run_state.update_run(
            root,
            run_id,
            expected_sha256=digest,
            state="registered",
            role=role,
            identity={
                "pid": pid,
                "pgid": None if role == "postgres" else pid,
                "os_start_ns": pid * 1000,
                "exe_path": "/bin/synthetic",
                "exe_sha256": "a" * 64,
                "argv_sha256": "b" * 64,
            },
        )
    digest = local_run_state.update_run(root, run_id, expected_sha256=digest, state="running")
    for role in ("postgres", "redis", "api"):
        digest = local_run_state.update_run(
            root, run_id, expected_sha256=digest, state="running", role=role
        )
    digest = local_run_state.update_run(root, run_id, expected_sha256=digest, state="stopping")
    group_exit = {"pid_exited": True, "group_gone": True}
    pg_exit = {
        "pg_status_stopped": True,
        "postmaster_pid_absent": True,
        "pg_socket_absent": True,
        "pid_exited": True,
    }
    for role in ("api", "redis", "postgres"):
        digest = local_run_state.update_run(
            root, run_id, expected_sha256=digest, state="stopping", role=role
        )
        digest = local_run_state.update_run(
            root,
            run_id,
            expected_sha256=digest,
            state="stopped",
            role=role,
            evidence=pg_exit if role == "postgres" else group_exit,
            exit_code=0,
        )
    all_exit = pg_exit | {
        "all_groups_gone": True,
        "all_pids_exited": True,
        "api_port_free": True,
        "redis_socket_absent": True,
    }
    digest = local_run_state.update_run(
        root, run_id, expected_sha256=digest, state="stopped", evidence=all_exit
    )
    local_run_state.create_recovery_block(
        root,
        run_id,
        expected_sha256=digest,
        scan_sha256="c" * 64,
        reason="residual_process",
    )
    local.write_new(root / "runs" / run_id / "service-endpoints.json", endpoint_context)
    _patch_reconcile_os_probes(monkeypatch)
    args = SimpleNamespace(
        root=root,
        run_id=run_id,
        expected_manifest_sha256=digest,
        confirm_run_id=run_id,
        output=root / "runs" / run_id / "reconcile-receipt-block-1.json",
    )
    result = local.run_reconcile(args)
    assert result["status"] == "recovery_block_cleared"
    manifest, manifest_sha = local_run_state.read_run(root, run_id)
    block, _ = local_run_state.read_recovery_block(root, run_id)
    assert manifest["state"] == "stopped"
    assert manifest_sha == digest
    assert block["state"] == "cleared"

    receipt_path = args.output
    valid_receipt = json.loads(receipt_path.read_text())
    malformed = dict(valid_receipt)
    malformed.pop("recovery_block_sha256_before")
    receipt_path.unlink()
    local.write_new(receipt_path, malformed)
    with pytest.raises(local.LocalError, match="run_reconcile_receipt_conflict"):
        local.run_reconcile(args)
    receipt_path.unlink()
    local.write_new(receipt_path, valid_receipt)
    replay = local.run_reconcile(args)
    assert replay["status"] == "recovery_block_cleared"
    local_run_state.create_run(root, "next-run", review_only=True)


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
        yield source_spec, {"root": str(target)}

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
    assert "chat_migrations" not in report["migration"]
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


@pytest.mark.parametrize("fault", ["command_failed", "deadline_before_pidfile"])
def test_partial_start_error_reaps_owned_pidfile_before_releasing_stack(root, monkeypatch, fault):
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
            if fault == "deadline_before_pidfile":
                # pg_ctl has forked, but its postmaster has not written a PID
                # file and the database context has not registered ownership.
                handler = local.signal.getsignal(local.signal.SIGALRM)
                handler(local.signal.SIGALRM, None)
            (root / "pgdata/postmaster.pid").write_text("synthetic owned startup marker")
            if fault == "command_failed":
                raise local.LocalError("owned_command_failed")
            return
        assert args[-1] == "stop"
        (root / "pgdata/postmaster.pid").unlink()

    monkeypatch.setattr(local, "pg", pg)
    exception = (local.LocalError if fault == "command_failed" else local.MigrationDeadlineExceeded)
    reason = "owned_command_failed" if fault == "command_failed" else "migration_deadline_exceeded"
    with local._migration_wall_deadline(30):
        with pytest.raises(exception, match=reason):
            with local.database(c):
                pytest.fail("partially failed start was accepted")
    assert commands == ["start", "stop"]
    assert not (root / "pgdata/postmaster.pid").exists()


def test_cancellation_delivery_waits_until_owned_lifecycle_section_finishes(monkeypatch):
    """Call installed handlers directly; never deliver real signals to pytest or other processes."""
    import signal

    observed, handlers = [], {}
    for value in (signal.SIGINT, signal.SIGTERM, signal.SIGALRM):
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


def test_database_preserves_postgres_exit_failure_when_pg_ctl_stop_fails(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    root = tmp_path / "owned"
    root.mkdir(mode=0o700)
    (root / "pgdata").mkdir(mode=0o700)
    (root / "socket").mkdir(mode=0o700)
    (root / "postgres.log").write_text("")
    (root / "postgres.log").chmod(0o600)
    config = {"root": str(root), "pg_config": "fixed", "system_id": "123456"}
    settings = {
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
    monkeypatch.setattr(local, "pg_configuration", lambda _root: "fixed")
    monkeypatch.setattr(local, "binary", lambda _config, _name: "/bin/postgres")
    monkeypatch.setattr(
        local,
        "run_command",
        lambda argv, **_kwargs: settings[argv[-1]].encode("utf-8"),
    )
    pg_calls = []

    def fake_pg(_config, *args):
        pg_calls.append(args)
        if "stop" in args:
            raise local.LocalError("owned_command_failed")
        return b""

    monkeypatch.setattr(local, "pg", fake_pg)
    conn = SimpleNamespace(
        execute=lambda *_args: SimpleNamespace(fetchone=lambda: ("123456",))
    )
    monkeypatch.setattr(local, "connect", lambda _root: nullcontext(conn))
    events = []

    with pytest.raises(local.LocalError, match="owned_service_exited"):
        with local.database(
            config,
            verify=False,
            on_stopping=lambda: events.append("stopping"),
            on_stopped=lambda: events.append("stopped"),
        ):
            raise local.LocalError("owned_service_exited")

    assert pg_calls == [
        ("-l", str(root / "postgres.log"), "-w", "start"),
        ("-m", "fast", "-w", "stop"),
    ]
    assert events == ["stopping"]

    pg_calls.clear()

    def ownership_unproven():
        raise local.LocalError("shutdown_incomplete_preserve_dependencies")

    with pytest.raises(local.LocalError, match="shutdown_incomplete_preserve_dependencies"):
        with local.database(
            config,
            verify=False,
            on_stopping=ownership_unproven,
        ):
            pass
    assert pg_calls == [("-l", str(root / "postgres.log"), "-w", "start")]


@pytest.mark.parametrize(
    "scenario",
    [
        "normal",
        "redis_start_failure",
        "stop_failure",
        "postgres_exit",
        "postgres_absent_during_initial_signal_stop_failure",
        "postgres_absent_during_initial_signal_manual_write_failure",
        "postgres_mismatch",
        "postgres_probe_failure",
        "postgres_probe_failure_then_match",
        "postgres_probe_initial_timeout",
        "postgres_signal_during_initial_probe",
        "postgres_signal_after_mismatch",
        "postgres_mismatch_after_migration",
        "postgres_mismatch_before_workers",
        "postgres_probe_join_timeout",
        "postgres_replaced_during_child_drain",
        "postgres_replaced_during_stop_journal",
        "postgres_worker_group_uncertain_and_postgres_absent",
        "postgres_slow_probe",
        "postgres_stale_probe",
    ],
)
def test_serve_persists_and_stops_service_run(root, monkeypatch, scenario):
    from contextlib import contextmanager, nullcontext
    from threading import Event
    from time import monotonic as wall_monotonic
    from types import SimpleNamespace

    from vka_core import local_process_probe, local_run_state, local_service_process

    redis_ready = scenario != "redis_start_failure"
    for name in ("pgdata", "socket", "redis", "runs"):
        (root / name).mkdir(mode=0o700)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        api_port = probe.getsockname()[1]
    c = {
        "root": str(root),
        "restore_hold": False,
        "api_port": api_port,
        "system_id": "123456",
        "prerequisites": {"artifact": "fixed"},
        "redis_bin": "/usr/bin/redis-server",
        "model_root": str(root / "model"),
        "assets": str(root / "assets.json"),
    }
    local.write_new(root / "local.json", c)
    monkeypatch.setattr(local, "config", lambda _root: c)
    monkeypatch.setattr(local, "locked_stack", lambda _root: nullcontext())
    monkeypatch.setattr(local, "validate_inputs", lambda _config: None)
    monkeypatch.setattr(local, "artifact_state", lambda _config: c["prerequisites"])
    monkeypatch.setattr(local, "_record_migration_service_started", lambda _root, config: config)
    monkeypatch.setattr(local, "settings_env", lambda *_args: ({"PATH": "/usr/bin:/bin"}, "token"))
    monkeypatch.setattr(local, "connect", lambda _root: nullcontext(object()))

    def fake_verify_migrations(_conn):
        if scenario == "postgres_mismatch_after_migration":
            probe_phase_entered.set()
            assert probe_failure_returning.wait(timeout=2)
            monitor_threads[0].join(timeout=2)
            assert not monitor_threads[0].is_alive()

    monkeypatch.setattr(local, "verify_migrations", fake_verify_migrations)
    real_postgres_stopped_evidence = local._postgres_stopped_evidence
    stale_pid_evidence_seen = {"value": False}

    def fake_postgres_stopped_evidence(*_args):
        if scenario in ("postgres_mismatch", "postgres_probe_failure"):
            raise local.LocalError("postgres_not_stopped")
        if scenario in (
            "postgres_absent_during_initial_signal_stop_failure",
            "postgres_absent_during_initial_signal_manual_write_failure",
        ):
            monkeypatch.setattr(local, "binary", lambda _config, _name: "/fake/pg_ctl")
            monkeypatch.setattr(
                local.subprocess,
                "run",
                lambda *_args, **_kwargs: SimpleNamespace(returncode=3),
            )
            try:
                return real_postgres_stopped_evidence(*_args)
            except local.LocalError as exc:
                if str(exc) == "postgres_pid_present_after_stop":
                    stale_pid_evidence_seen["value"] = True
                raise
        return {
            "pg_status_stopped": True,
            "postmaster_pid_absent": True,
            "pg_socket_absent": True,
            "pid_exited": True,
        }

    monkeypatch.setattr(local, "_postgres_stopped_evidence", fake_postgres_stopped_evidence)

    alive, groups, events = {}, {}, []
    fake_services = {}

    def identity(pid, role):
        value = {
            "pid": pid,
            "pgid": None if role == "postgres" else pid,
            "os_start_ns": pid + 1000,
            "exe_path": sys.executable,
            "exe_sha256": "a" * 64,
            "argv_sha256": "b" * 64,
        }
        alive[(pid, value["os_start_ns"])] = True
        groups[pid] = True
        return value

    postgres_identity = identity(9000, "postgres")
    if scenario == "postgres_replaced_during_stop_journal":
        real_update_run = local_run_state.update_run
        replacement_triggered = {"value": False}

        def replace_postgres_after_journal_write(*args, **kwargs):
            result = real_update_run(*args, **kwargs)
            if kwargs.get("state") == "stopping" and kwargs.get("role") == "postgres":
                replacement_triggered["value"] = True
                alive[(9000, postgres_identity["os_start_ns"])] = False
                (root / "pgdata/postmaster.pid").write_text("9001\n")
            return result

        monkeypatch.setattr(
            local_run_state, "update_run", replace_postgres_after_journal_write
        )
    if scenario == "postgres_absent_during_initial_signal_manual_write_failure":
        real_update_run = local_run_state.update_run

        def fail_manual_recovery_journal_write(*args, **kwargs):
            if kwargs.get("state") == "manual_recovery_required":
                raise local_run_state.RunStateError("simulated journal write failure")
            return real_update_run(*args, **kwargs)

        monkeypatch.setattr(
            local_run_state, "update_run", fail_manual_recovery_journal_write
        )
    if scenario in ("postgres_stale_probe", "postgres_probe_initial_timeout"):
        real_update_run = local_run_state.update_run

        def release_probe_after_stale_state(*args, **kwargs):
            result = real_update_run(*args, **kwargs)
            if kwargs.get("state") == "unknown" and kwargs.get("role") == "postgres":
                probe_release.set()
            return result

        monkeypatch.setattr(
            local_run_state, "update_run", release_probe_after_stale_state
        )
    monkeypatch.setattr(
        local_process_probe,
        "identity",
        lambda pid: postgres_identity if pid == 9000 else pytest.fail("unexpected pid"),
    )
    pg_probe_calls = 0
    probe_entered = Event()
    probe_failure_returning = Event()
    probe_phase_entered = Event()
    initial_wait_entered = Event()
    probe_release = Event()
    probe_completed = Event()
    probe_next_started = Event()
    probe_allow_second = Event()
    probe_start_times = []
    probe_second_completed_at = None
    monitor_threads = []
    thread_class = local.threading.Thread

    def tracked_thread(*args, **kwargs):
        thread = thread_class(*args, **kwargs)
        monitor_threads.append(thread)
        return thread

    monkeypatch.setattr(local.threading, "Thread", tracked_thread)
    if scenario in (
        "postgres_signal_during_initial_probe",
        "postgres_absent_during_initial_signal_stop_failure",
        "postgres_absent_during_initial_signal_manual_write_failure",
    ):
        event_type = local.threading.Event
        local_events = []

        class ObservedEvent(event_type):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                local_events.append(self)

            def wait(self, timeout=None):
                if len(local_events) >= 2 and self is local_events[1]:
                    initial_wait_entered.set()
                return super().wait(timeout)

        monkeypatch.setattr(local.threading, "Event", ObservedEvent)
    if scenario in (
        "postgres_probe_initial_timeout",
        "postgres_stale_probe",
    ):
        monkeypatch.setattr(local, "_POSTGRES_PROBE_FIRST_RESULT_TIMEOUT_SECONDS", 0.05)
        monkeypatch.setattr(local, "_POSTGRES_PROBE_MAX_AGE_SECONDS", 5.0)
        monkeypatch.setattr(local, "_POSTGRES_PROBE_JOIN_TIMEOUT_SECONDS", 0.5)
        monkeypatch.setattr(local, "_POSTGRES_PROBE_PERIOD_SECONDS", 0.01)
    elif scenario == "postgres_slow_probe":
        monkeypatch.setattr(local, "_POSTGRES_PROBE_PERIOD_SECONDS", 0.1)
    elif scenario in (
        "postgres_signal_after_mismatch",
        "postgres_mismatch_after_migration",
        "postgres_mismatch_before_workers",
        "postgres_replaced_during_child_drain",
        "postgres_worker_group_uncertain_and_postgres_absent",
        "postgres_probe_join_timeout",
    ):
        monkeypatch.setattr(local, "_POSTGRES_PROBE_PERIOD_SECONDS", 0.01)
        if scenario == "postgres_probe_join_timeout":
            monkeypatch.setattr(local, "_POSTGRES_PROBE_JOIN_TIMEOUT_SECONDS", 0.05)

    clock_value = {"value": 0.0}
    if scenario == "postgres_stale_probe":
        monkeypatch.setattr(
            local,
            "time",
            SimpleNamespace(monotonic=lambda: clock_value["value"]),
        )

    def fake_identity_status(record):
        nonlocal pg_probe_calls, probe_second_completed_at
        if record["pid"] == 9000:
            pg_probe_calls += 1
            if scenario == "postgres_slow_probe":
                probe_start_times.append(wall_monotonic())
            if scenario == "postgres_mismatch":
                return "mismatch"
            if scenario == "postgres_signal_after_mismatch" and pg_probe_calls == 2:
                assert probe_phase_entered.wait(timeout=2)
                local.signal.getsignal(local.signal.SIGTERM)(local.signal.SIGTERM, None)
                probe_failure_returning.set()
                return "mismatch"
            if scenario == "postgres_mismatch_after_migration" and pg_probe_calls == 2:
                assert probe_phase_entered.wait(timeout=2)
                probe_failure_returning.set()
                return "mismatch"
            if scenario == "postgres_mismatch_before_workers" and pg_probe_calls == 2:
                assert probe_phase_entered.wait(timeout=2)
                probe_failure_returning.set()
                return "mismatch"
            if (
                scenario
                in (
                    "postgres_absent_during_initial_signal_stop_failure",
                    "postgres_absent_during_initial_signal_manual_write_failure",
                )
                and pg_probe_calls == 1
            ):
                probe_entered.set()
                assert initial_wait_entered.wait(timeout=2)
                local.signal.getsignal(local.signal.SIGTERM)(local.signal.SIGTERM, None)
                alive[(9000, postgres_identity["os_start_ns"])] = False
                return "absent"
            if scenario == "postgres_probe_join_timeout" and pg_probe_calls == 2:
                probe_entered.set()
                assert probe_release.wait(timeout=5)
            if scenario == "postgres_probe_failure":
                raise local_process_probe.ProcessProbeError("process_probe_unavailable")
            if scenario == "postgres_probe_failure_then_match" and pg_probe_calls == 1:
                raise local_process_probe.ProcessProbeError("process_probe_unavailable")
            if scenario == "postgres_probe_initial_timeout":
                probe_entered.set()
                assert probe_release.wait(timeout=5)
                probe_completed.set()
            if scenario == "postgres_signal_during_initial_probe":
                probe_entered.set()
                assert initial_wait_entered.wait(timeout=2)
                local.signal.getsignal(local.signal.SIGTERM)(local.signal.SIGTERM, None)
            if scenario == "postgres_slow_probe" and pg_probe_calls == 2:
                probe_entered.set()
                assert probe_release.wait(timeout=5)
                probe_second_completed_at = wall_monotonic()
                probe_completed.set()
            elif scenario == "postgres_slow_probe" and pg_probe_calls == 3:
                probe_next_started.set()
                local.signal.getsignal(local.signal.SIGTERM)(local.signal.SIGTERM, None)
            if scenario == "postgres_stale_probe" and pg_probe_calls == 2:
                assert probe_allow_second.wait(timeout=5)
                probe_entered.set()
                assert probe_release.wait(timeout=5)
                probe_completed.set()
        return (
            "match"
            if alive.get((record["pid"], record["os_start_ns"]), False)
            else "absent"
        )

    monkeypatch.setattr(local_process_probe, "identity_status", fake_identity_status)
    monkeypatch.setattr(
        local_process_probe,
        "process_group_members",
        lambda pgid: [] if not groups.get(pgid) else [pgid],
    )
    monkeypatch.setattr(
        local_process_probe, "process_group_exists", lambda pgid: groups.get(pgid, False)
    )
    monkeypatch.setattr(local_process_probe, "processes_for_run", lambda *_args: [])

    class FakeProcess:
        def __init__(self, pid, start_ns, role):
            self.pid = pid
            self.start_ns = start_ns
            self.role = role
            self.returncode = None

        def poll(self):
            events.append(f"poll:{self.role}")
            return self.returncode

        def wait(self, timeout=None):
            if self.returncode is None:
                raise local.subprocess.TimeoutExpired("fake-service", timeout)
            if (
                scenario == "postgres_worker_group_uncertain_and_postgres_absent"
                and self.role == "sources"
            ):
                alive[(9000, postgres_identity["os_start_ns"])] = False
                monitor_threads[0].join(timeout=2)
                assert not monitor_threads[0].is_alive()
            return self.returncode

    class FakeService:
        def __init__(self, role, process_identity):
            self.identity = process_identity
            self.role = role
            self.process = FakeProcess(
                process_identity["pid"], process_identity["os_start_ns"], role
            )
            self._released = False

        def release(self):
            self._released = True
            events.append(f"release:{self.role}")

        def abort(self, *, timeout=10):
            del timeout
            events.append(f"stop:{self.role}")
            self.process.returncode = 125
            alive[(self.identity["pid"], self.identity["os_start_ns"])] = False
            groups[self.identity["pgid"]] = False
            return self.process.returncode

        def stop(self, *, timeout=150):
            del timeout
            if (
                scenario == "postgres_worker_group_uncertain_and_postgres_absent"
                and self.role == "sources"
            ):
                events.append(f"stop:{self.role}")
                raise local_service_process.ServiceProcessError(
                    "shutdown_incomplete_preserve_dependencies"
                )
            if (
                scenario == "postgres_replaced_during_child_drain"
                and self.role == "sources"
            ):
                alive[(9000, postgres_identity["os_start_ns"])] = False
                (root / "pgdata/postmaster.pid").write_text("9001\n")
            if scenario == "stop_failure" and self.role == "api":
                events.append(f"stop:{self.role}")
                raise local_service_process.ServiceProcessError(
                    "shutdown_incomplete_preserve_dependencies"
                )
            if not self._released:
                return self.abort()
            events.append(f"stop:{self.role}")
            self.process.returncode = 0
            alive[(self.identity["pid"], self.identity["os_start_ns"])] = False
            groups[self.identity["pgid"]] = False
            return self.process.returncode

        def _assert_group_gone(self):
            assert self.process.returncode is not None
            if (
                scenario == "postgres_worker_group_uncertain_and_postgres_absent"
                and self.role == "sources"
            ):
                raise local_service_process.ServiceProcessError(
                    "shutdown_incomplete_preserve_dependencies"
                )
            assert not groups[self.identity["pgid"]]

        def close(self):
            pass

    next_pid = 9100

    class FakeGatedService:
        @staticmethod
        def start(command, *, role, **_kwargs):
            nonlocal next_pid
            del command
            events.append(f"start:{role}")
            next_pid += 1
            service = FakeService(role, identity(next_pid, role))
            fake_services[role] = service
            return service

    monkeypatch.setattr(local_service_process, "GatedService", FakeGatedService)

    @contextmanager
    def fake_database(_config, *, on_started, on_stopping, on_stopped):
        on_started(9000)
        postmaster_pid = root / "pgdata/postmaster.pid"
        postmaster_pid.write_text("9000\n")
        postmaster_pid.chmod(0o600)
        events.append("postgres_started")
        if scenario == "postgres_probe_initial_timeout":
            assert probe_entered.wait(timeout=2)
        preserve = False
        pending_error = None
        try:
            yield "123456"
        except local.LocalError as exc:
            pending_error = exc
            preserve = str(exc) == "shutdown_incomplete_preserve_dependencies"
            raise
        finally:
            if not preserve:
                on_stopping()
                events.append("postgres_stopping")
                events.append("pg_ctl_stop")
                if scenario in (
                    "postgres_exit",
                    "postgres_absent_during_initial_signal_stop_failure",
                    "postgres_absent_during_initial_signal_manual_write_failure",
                ):
                    events.append("postgres_stop_failed")
                    if (
                        isinstance(pending_error, local.LocalError)
                        and str(pending_error) == "owned_service_exited"
                    ):
                        raise pending_error
                    raise local.LocalError("owned_command_failed")
                alive[(9000, postgres_identity["os_start_ns"])] = False
                on_stopped()
                events.append("postgres_stopped")

    monkeypatch.setattr(local, "database", fake_database)

    class FakeRedis:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def ping(self):
            if redis_ready:
                events.append("redis_ready")
            elif scenario == "redis_start_failure":
                clock_value["value"] = 11.0
            return redis_ready

    monkeypatch.setitem(sys.modules, "redis", SimpleNamespace(Redis=FakeRedis))

    class FakeHttp:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def get(self, *_args, **_kwargs):
            if scenario == "postgres_mismatch_before_workers":
                probe_phase_entered.set()
                assert probe_failure_returning.wait(timeout=2)
                monitor_threads[0].join(timeout=2)
                assert not monitor_threads[0].is_alive()
            events.append("api_healthy")
            return SimpleNamespace(status_code=200, json=lambda: {"topics": []})

    monkeypatch.setattr(local.httpx, "Client", FakeHttp)

    def fake_print(*_args, **_kwargs):
        events.append("serving")
        if scenario == "postgres_exit":
            alive[(9000, postgres_identity["os_start_ns"])] = False
            events.append("postgres_crashed")
        elif scenario == "postgres_slow_probe":
            assert probe_entered.wait(timeout=2)
            probe_release.set()
            assert probe_completed.wait(timeout=2)
            assert probe_next_started.wait(timeout=2)
        elif scenario == "postgres_stale_probe":
            probe_allow_second.set()
            assert probe_entered.wait(timeout=2)
            clock_value["value"] = 10.0
        elif scenario == "postgres_signal_after_mismatch":
            probe_phase_entered.set()
            assert probe_failure_returning.wait(timeout=2)
            monitor_threads[0].join(timeout=2)
            assert not monitor_threads[0].is_alive()
        elif scenario == "postgres_probe_join_timeout":
            assert probe_entered.wait(timeout=2)
            local.signal.getsignal(local.signal.SIGTERM)(local.signal.SIGTERM, None)
        elif scenario == "postgres_worker_group_uncertain_and_postgres_absent":
            fake_services["sources"].process.returncode = 17
        elif scenario == "postgres_probe_initial_timeout":
            pytest.fail("an unverified PostgreSQL identity reached serving")
        elif scenario in (
            "postgres_signal_during_initial_probe",
            "postgres_absent_during_initial_signal_stop_failure",
            "postgres_absent_during_initial_signal_manual_write_failure",
        ):
            pytest.fail("a stopped startup reached serving")
        elif scenario == "postgres_probe_failure_then_match":
            pytest.fail("a failed first PostgreSQL probe reached serving")
        elif scenario != "redis_start_failure":
            local.signal.getsignal(local.signal.SIGTERM)(local.signal.SIGTERM, None)

    monkeypatch.setattr(local, "print", fake_print, raising=False)
    if scenario == "redis_start_failure":
        def fake_monotonic():
            if local.threading.current_thread().name == "vka-postgres-liveness":
                return 0
            return clock_value["value"]

        monkeypatch.setattr(
            local,
            "time",
            SimpleNamespace(monotonic=fake_monotonic),
        )
        with pytest.raises(local.LocalError, match="redis_start_failed"):
            local.serve(SimpleNamespace(root=root, review_only=False))
        expected_state = "failed"
        assert events.index("release:redis") < events.index("stop:api")
        assert events.index("stop:redis") < events.index("postgres_stopping")
    elif scenario == "postgres_slow_probe":
        try:
            result = local.serve(SimpleNamespace(root=root, review_only=False))
        finally:
            probe_release.set()
        assert result["status"] == "stopped"
        expected_state = "stopped"
        assert pg_probe_calls >= 3
        assert probe_start_times[2] - probe_second_completed_at >= 0.09
        assert len(monitor_threads) == 1
        assert not monitor_threads[0].is_alive()
    elif scenario == "postgres_signal_during_initial_probe":
        with pytest.raises(local.LocalError, match="serve_startup_cancelled"):
            local.serve(SimpleNamespace(root=root, review_only=False))
        expected_state = "failed"
        assert initial_wait_entered.is_set()
        assert not any(event.startswith(("release:", "stop:")) for event in events)
    elif scenario == "postgres_absent_during_initial_signal_stop_failure":
        with pytest.raises(local.LocalError, match="owned_service_exited"):
            local.serve(SimpleNamespace(root=root, review_only=False))
        expected_state = "manual_recovery_required"
        assert initial_wait_entered.is_set()
        assert "postgres_stop_failed" in events
        assert not any(event.startswith(("release:", "stop:")) for event in events)
        assert stale_pid_evidence_seen["value"]
    elif scenario == "postgres_absent_during_initial_signal_manual_write_failure":
        with pytest.raises(local.LocalError, match="service_run_recovery_required"):
            local.serve(SimpleNamespace(root=root, review_only=False))
        expected_state = "starting"
        assert stale_pid_evidence_seen["value"]
        assert initial_wait_entered.is_set()
        assert "postgres_stop_failed" in events
    elif scenario == "stop_failure":
        with pytest.raises(local.LocalError, match="shutdown_incomplete_preserve_dependencies"):
            local.serve(SimpleNamespace(root=root, review_only=False))
        expected_state = "manual_recovery_required"
        assert events.index("release:redis") < events.index("redis_ready")
        assert events.index("redis_ready") < events.index("release:api")
        assert events.index("release:api") < events.index("api_healthy")
        assert events.index("api_healthy") < events.index("release:sources")
        assert events.index("release:sources") < events.index("release:imports")
        assert "stop:redis" not in events
        assert "postgres_stopping" not in events
    elif scenario == "postgres_exit":
        with pytest.raises(local.LocalError, match="owned_service_exited"):
            local.serve(SimpleNamespace(root=root, review_only=False))
        expected_state = "failed"
        assert events.index("postgres_crashed") < events.index("stop:sources")
        assert events.index("stop:sources") < events.index("stop:imports")
        assert events.index("stop:imports") < events.index("stop:api")
        assert events.index("stop:api") < events.index("stop:redis")
        assert events.index("stop:redis") < events.index("postgres_stopping")
        assert "postgres_stop_failed" in events
    elif scenario == "postgres_replaced_during_child_drain":
        with pytest.raises(local.LocalError, match="shutdown_incomplete_preserve_dependencies"):
            local.serve(SimpleNamespace(root=root, review_only=False))
        expected_state = "manual_recovery_required"
        assert events.index("stop:sources") < events.index("stop:imports")
        assert events.index("stop:imports") < events.index("stop:api")
        assert events.index("stop:api") < events.index("stop:redis")
        assert "pg_ctl_stop" not in events
    elif scenario == "postgres_replaced_during_stop_journal":
        with pytest.raises(
            local.LocalError, match="shutdown_incomplete_preserve_dependencies"
        ):
            local.serve(SimpleNamespace(root=root, review_only=False))
        expected_state = "manual_recovery_required"
        assert replacement_triggered["value"]
        assert "pg_ctl_stop" not in events
    elif scenario == "postgres_worker_group_uncertain_and_postgres_absent":
        with pytest.raises(
            local.LocalError, match="shutdown_incomplete_preserve_dependencies"
        ):
            local.serve(SimpleNamespace(root=root, review_only=False))
        expected_state = "manual_recovery_required"
        assert "pg_ctl_stop" not in events
    elif scenario in (
        "postgres_mismatch",
        "postgres_probe_failure",
        "postgres_probe_failure_then_match",
        "postgres_probe_initial_timeout",
        "postgres_signal_after_mismatch",
        "postgres_mismatch_after_migration",
        "postgres_mismatch_before_workers",
        "postgres_probe_join_timeout",
        "postgres_stale_probe",
    ):
        monitor_alive_on_return = False
        with pytest.raises(
            local.LocalError, match="shutdown_incomplete_preserve_dependencies"
        ):
            try:
                local.serve(SimpleNamespace(root=root, review_only=False))
            finally:
                if scenario == "postgres_probe_join_timeout":
                    monitor_alive_on_return = any(
                        thread.is_alive() for thread in monitor_threads
                    )
                    probe_release.set()
                for thread in monitor_threads:
                    thread.join(timeout=1)
        expected_state = "manual_recovery_required"
        assert "postgres_stopping" not in events
        assert not any(event.startswith("stop:") for event in events)
        assert all(not thread.is_alive() for thread in monitor_threads)
        if scenario == "postgres_probe_join_timeout":
            assert monitor_alive_on_return
        if scenario in ("postgres_stale_probe", "postgres_probe_initial_timeout"):
            assert probe_completed.is_set()
        if scenario == "postgres_mismatch_after_migration":
            assert not any(event.startswith("start:") for event in events)
        if scenario == "postgres_mismatch_before_workers":
            assert "release:api" in events
            assert "release:sources" not in events
            assert "release:imports" not in events
        if scenario == "postgres_signal_after_mismatch":
            assert any(event.startswith("release:") for event in events)
        if scenario == "postgres_probe_failure_then_match":
            assert pg_probe_calls == 1
    else:
        result = local.serve(SimpleNamespace(root=root, review_only=False))
        assert result["status"] == "stopped"
        expected_state = "stopped"
        assert events.index("release:redis") < events.index("redis_ready")
        assert events.index("redis_ready") < events.index("release:api")
        assert events.index("release:api") < events.index("api_healthy")
        assert events.index("api_healthy") < events.index("release:sources")
        assert events.index("release:sources") < events.index("release:imports")
        assert events.index("poll:sources") < events.index("serving")
        assert events.index("poll:imports") < events.index("serving")
        assert events.index("stop:sources") < events.index("stop:imports")
        assert events.index("stop:imports") < events.index("stop:api")
        assert events.index("stop:api") < events.index("stop:redis")
        assert events.index("stop:redis") < events.index("postgres_stopping")
        assert events.index("postgres_stopping") < events.index("postgres_stopped")

    assert all(not thread.is_alive() for thread in monitor_threads)

    run_ids = [path.name for path in (root / "runs").iterdir() if path.is_dir()]
    assert len(run_ids) == 1
    manifest, _ = local_run_state.read_run(root, run_ids[0])
    endpoint_context = root / "runs" / run_ids[0] / "service-endpoints.json"
    assert manifest["state"] == expected_state
    expected_gate = (
        "held"
        if scenario
        in (
            "postgres_mismatch",
            "postgres_probe_failure",
            "postgres_probe_failure_then_match",
            "postgres_probe_initial_timeout",
            "postgres_mismatch_after_migration",
            "postgres_signal_during_initial_probe",
            "postgres_absent_during_initial_signal_stop_failure",
            "postgres_absent_during_initial_signal_manual_write_failure",
        )
        else "released"
    )
    assert manifest["startup_gate"] == expected_gate
    assert endpoint_context.stat().st_mode & 0o777 == 0o600
    assert hashlib.sha256(endpoint_context.read_bytes()).hexdigest() == manifest[
        "endpoint_context_sha256"
    ]
    if scenario == "stop_failure":
        assert manifest["processes"]["api"]["state"] == "unknown"
        assert manifest["processes"]["redis"]["state"] == "running"
        assert manifest["processes"]["postgres"]["state"] == "running"
    elif scenario == "postgres_signal_during_initial_probe":
        assert manifest["processes"]["postgres"]["state"] == "failed"
        assert all(
            manifest["processes"][role]["state"] == "prepared"
            for role in ("redis", "api", "imports", "sources")
        )
    elif scenario == "postgres_absent_during_initial_signal_stop_failure":
        assert manifest["processes"]["postgres"]["state"] == "registered"
        assert all(
            manifest["processes"][role]["state"] == "prepared"
            for role in ("redis", "api", "imports", "sources")
        )
    elif scenario == "postgres_absent_during_initial_signal_manual_write_failure":
        assert manifest["state"] == "starting"
        assert manifest["processes"]["postgres"]["state"] == "registered"
    elif scenario == "postgres_exit":
        assert manifest["processes"]["postgres"]["state"] == "failed"
        assert all(
            manifest["processes"][role]["state"] == "stopped"
            for role in ("redis", "api", "imports", "sources")
        )
    elif scenario == "postgres_replaced_during_child_drain":
        assert manifest["processes"]["postgres"]["state"] == "unknown"
        assert all(
            manifest["processes"][role]["state"] == "stopped"
            for role in ("redis", "api", "imports", "sources")
        )
    elif scenario == "postgres_replaced_during_stop_journal":
        assert manifest["processes"]["postgres"]["state"] == "unknown"
    elif scenario == "postgres_worker_group_uncertain_and_postgres_absent":
        assert manifest["processes"]["sources"]["state"] == "unknown"
        assert manifest["processes"]["postgres"]["state"] != "stopped"
    elif scenario in (
        "postgres_mismatch",
        "postgres_probe_failure",
        "postgres_probe_failure_then_match",
        "postgres_probe_initial_timeout",
        "postgres_signal_after_mismatch",
        "postgres_mismatch_after_migration",
        "postgres_mismatch_before_workers",
        "postgres_probe_join_timeout",
        "postgres_stale_probe",
    ):
        assert manifest["processes"]["postgres"]["state"] == "unknown"
        if scenario in (
            "postgres_stale_probe",
            "postgres_signal_after_mismatch",
            "postgres_mismatch_before_workers",
            "postgres_probe_join_timeout",
        ):
            assert all(
                manifest["processes"][role]["state"] == "running"
                for role in ("redis", "api", "imports", "sources")
            )
        else:
            assert all(
                manifest["processes"][role]["state"] == "prepared"
                for role in ("redis", "api", "imports", "sources")
            )
    else:
        assert all(
            manifest["processes"][role]["state"] == "stopped"
            for role in ("postgres", "redis", "api", "imports", "sources")
        )


@pytest.mark.parametrize(
    "case",
    [
        "active_run",
        "legacy_active_run",
        "terminal_residue",
        "terminal_clean",
        "terminal_config_changed",
        "terminal_malformed_context",
    ],
)
def test_serve_preflight_checks_prior_run_residue(root, monkeypatch, case):
    from vka_core import local_run_state

    for name in ("pgdata", "socket", "redis", "runs"):
        (root / name).mkdir(mode=0o700)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        api_port = probe.getsockname()[1]
    c = {
        "root": str(root),
        "restore_hold": True,
        "api_port": api_port,
        "system_id": "123456",
    }
    local.write_new(root / "local.json", c)
    run_id = "prior-run"
    context = local._service_endpoint_context(root, run_id, c, True)
    if case == "terminal_malformed_context":
        context["format"] = True
    if case == "legacy_active_run":
        digest = local_run_state.create_run(root, run_id, review_only=True)
    else:
        digest = local_run_state.create_run(
            root, run_id, review_only=True, endpoint_context=context
        )
    if case in ("active_run", "legacy_active_run"):
        digest = local_run_state.update_run(
            root, run_id, expected_sha256=digest, state="starting"
        )
        for index, role in enumerate(("postgres", "redis", "api"), start=1):
            pid = 8000 + index
            digest = local_run_state.update_run(
                root,
                run_id,
                expected_sha256=digest,
                state="registered",
                role=role,
                identity={
                    "pid": pid,
                    "pgid": None if role == "postgres" else pid,
                    "os_start_ns": 100 + index,
                    "exe_path": "/bin/synthetic",
                    "exe_sha256": "a" * 64,
                    "argv_sha256": "b" * 64,
                },
            )
        digest = local_run_state.update_run(
            root, run_id, expected_sha256=digest, state="running"
        )
        for role in ("postgres", "redis", "api"):
            digest = local_run_state.update_run(
                root, run_id, expected_sha256=digest, state="running", role=role
            )
        if case == "legacy_active_run":
            legacy, _ = local_run_state.read_run(root, run_id)
            legacy["format"] = 1
            legacy.pop("endpoint_context_sha256")
            manifest_path = root / "runs" / run_id / "service-run.json"
            manifest_path.write_bytes(local._private_json_bytes(legacy))
            os.chmod(manifest_path, 0o600)
            digest = local_run_state.read_run(root, run_id)[1]
    else:
        digest = local_run_state.update_run(
            root, run_id, expected_sha256=local_run_state.read_run(root, run_id)[1], state="failed",
            evidence={key: True for key in local_run_state._STARTUP_EXIT},
        )
        assert local_run_state.read_run(root, run_id)[1] == digest

    if case == "terminal_residue":
        monkeypatch.setattr(
            local,
            "_service_run_exit_evidence",
            lambda *_args: local.fail("service_process_residue"),
        )
        with pytest.raises(local.LocalError, match="run_restart_blocked"):
            local._assert_prior_service_runs_clean(root, c)
        block, _ = local_run_state.read_recovery_block(root, run_id)
        assert block["state"] == "blocked"
        assert block["reason"] == "residual_process"
    elif case == "terminal_malformed_context":
        with pytest.raises(local.LocalError, match="run_restart_blocked"):
            local._assert_prior_service_runs_clean(root, c)
        block, _ = local_run_state.read_recovery_block(root, run_id)
        assert block["state"] == "blocked"
        assert block["reason"] == "stale_endpoint"
    elif case == "active_run":
        monkeypatch.setattr(
            local,
            "_service_run_exit_evidence",
            lambda *_args: pytest.fail("active run must block before process probing"),
        )
        with pytest.raises(local.LocalError, match="run_restart_blocked"):
            local._assert_prior_service_runs_clean(root, c)
        manifest, _ = local_run_state.read_run(root, run_id)
        assert manifest["state"] == "manual_recovery_required"
        assert manifest["startup_gate"] == "released"
    elif case == "legacy_active_run":
        monkeypatch.setattr(
            local,
            "_service_run_exit_evidence",
            lambda *_args: pytest.fail("unbound legacy run must not be probed or mutated"),
        )
        with pytest.raises(local.LocalError, match="run_endpoint_context_unbound"):
            local._assert_prior_service_runs_clean(root, c)
        manifest, current_digest = local_run_state.read_run(root, run_id)
        assert current_digest == digest
        assert manifest["format"] == 1
        assert manifest["state"] == "running"
    else:
        observed_ports = []

        def capture_historical_config(_root, historical, *_args):
            observed_ports.append(historical["api_port"])
            return {}

        monkeypatch.setattr(local, "_service_run_exit_evidence", capture_historical_config)
        if case == "terminal_config_changed":
            c["api_port"] = api_port + 1
        assert local._assert_prior_service_runs_clean(root, c) is None
        assert observed_ports == [api_port]
        assert not (root / "runs" / run_id / "recovery-block.json").exists()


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
