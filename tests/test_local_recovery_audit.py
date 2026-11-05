"""Offline CLI wiring checks using only the frozen recovery-audit interface."""

import importlib.util
import json
import sys
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import ModuleType

import pytest

SPEC = importlib.util.spec_from_file_location(
    "local_recovery_audit_cli", Path(__file__).parents[1] / "scripts/local_mvp.py"
)
local = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(local)


@pytest.fixture
def audit(monkeypatch):
    module = ModuleType("vka_core.recovery_audit")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    return module


@pytest.fixture
def safe_main(monkeypatch):
    monkeypatch.setattr(local, "cancellation_signals", nullcontext)
    monkeypatch.setattr(local.os, "umask", lambda _: None)
    monkeypatch.setattr(local.os, "environ", dict(local.os.environ))


def test_export_holds_lock_preflights_output_and_uses_read_only_snapshot(
    audit, monkeypatch, capsys, safe_main, tmp_path
):
    events = []
    root, output = tmp_path / "root", tmp_path / "snapshot.json"
    cfg = {"prerequisites": {"verified": True}, "restore_hold": True}
    snapshot = {"secret_fixture": "not-for-stdout"}

    @contextmanager
    def locked(path):
        assert path == root
        events.append("lock")
        yield
        events.append("unlock")

    @contextmanager
    def output_file(path):
        assert path == output
        events.append("preflight")
        yield lambda value: events.append(("write", value))
        events.append("output_close")

    @contextmanager
    def database(value):
        assert value is cfg
        events.append("database_start")
        yield
        events.append("database_stop")

    class Connection:
        def __enter__(self):
            events.append("connect")
            return self

        def __exit__(self, *args):
            events.append("disconnect")

        def execute(self, sql):
            events.append(("sql", sql))

    def capture(conn, owner_id="local"):
        assert isinstance(conn, Connection)
        events.append(("capture", owner_id))
        return snapshot

    monkeypatch.setattr(local, "locked", locked)
    monkeypatch.setattr(local, "config", lambda path: cfg)
    monkeypatch.setattr(local, "artifact_state", lambda value: {"verified": True})
    monkeypatch.setattr(local, "database", database)
    monkeypatch.setattr(local, "connect", lambda path: Connection())
    monkeypatch.setattr(local, "verify_migrations", lambda conn: events.append("migrations"))
    audit.output_file, audit.capture = output_file, capture

    assert local.main(["export-recovery-state", "--root", str(root), "--output", str(output)]) == 0
    assert events == [
        "lock",
        "preflight",
        "database_start",
        "connect",
        ("sql", "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"),
        "migrations",
        ("capture", "local"),
        ("write", snapshot),
        "disconnect",
        "database_stop",
        "output_close",
        "unlock",
    ]
    stdout = capsys.readouterr().out
    assert "not-for-stdout" not in stdout
    assert json.loads(stdout) == {
        "status": "recovery_state_exported",
        "output": str(output),
        "restore_hold": True,
        "outside_verification_required": True,
    }


def test_compare_uses_only_file_interfaces(audit, monkeypatch, capsys, safe_main, tmp_path):
    from vka_core.config import Settings

    events = []
    reference, restored, output = (tmp_path / name for name in ("ref", "restored", "report"))
    first, second = {"fixture": "private-reference"}, {"fixture": "private-restored"}
    report = {"fixture": "private-report"}

    @contextmanager
    def output_file(path):
        events.append(("preflight", path))
        yield lambda value: events.append(("write", value))
        events.append("output_close")

    def read_snapshot(path):
        events.append(("read", path))
        return {reference: first, restored: second}[path]

    def compare(left, right):
        events.append(("compare", left, right))
        return report

    def forbidden(*args, **kwargs):
        pytest.fail("file comparison accessed stack")

    for name in ("locked", "config", "artifact_state", "database", "connect"):
        monkeypatch.setattr(local, name, forbidden)
    monkeypatch.setattr(Settings, "__init__", forbidden)
    monkeypatch.setattr(local.subprocess, "Popen", forbidden)
    audit.output_file, audit.read_snapshot, audit.compare = output_file, read_snapshot, compare
    assert (
        local.main(
            [
                "compare-recovery-state",
                "--reference",
                str(reference),
                "--restored",
                str(restored),
                "--output",
                str(output),
            ]
        )
        == 0
    )
    assert events == [
        ("preflight", output),
        ("read", reference),
        ("read", restored),
        ("compare", first, second),
        ("write", report),
        "output_close",
    ]
    stdout = capsys.readouterr().out
    assert "private-" not in stdout
    assert json.loads(stdout) == {
        "status": "recovery_state_compared",
        "output": str(output),
        "outside_verification_required": True,
    }


def test_real_core_exports_frozen_interfaces():
    from vka_core import recovery_audit

    for name in ("capture", "read_snapshot", "compare", "output_file"):
        assert callable(getattr(recovery_audit, name))
    assert Path(recovery_audit.__file__).name == "recovery_audit.py"


def test_existing_output_preflight_prevents_database(monkeypatch, capsys, safe_main, tmp_path):
    from vka_core.recovery_audit import output_file

    root = tmp_path.resolve() / "root"
    output = tmp_path.resolve() / "existing.json"
    output.write_text("already here")
    events = []
    monkeypatch.setattr(local, "locked", lambda root: nullcontext())
    monkeypatch.setattr(local, "config", lambda root: {"prerequisites": {}, "restore_hold": True})
    monkeypatch.setattr(local, "artifact_state", lambda c: {})
    monkeypatch.setattr(local, "database", lambda c: events.append("database"))
    # Exercise the real output_file preflight and real CLI import.
    assert callable(output_file)
    assert local.main(["export-recovery-state", "--root", str(root), "--output", str(output)]) == 2
    result = capsys.readouterr()
    assert result.out == ""
    assert json.loads(result.err) == {"status": "failed", "code": "local_operation_failed"}
    assert events == []
    assert output.read_text() == "already here"


def test_busy_lock_prevents_config_and_artifacts(audit, monkeypatch, capsys, safe_main, tmp_path):
    import fcntl

    root = tmp_path.resolve() / "root"
    root.mkdir(mode=0o700)
    lockfile = root / "lifecycle.lock"
    lockfile.touch(mode=0o600)
    events = []
    audit.capture = lambda *args, **kwargs: events.append("capture")
    audit.output_file = lambda *args: events.append("output")
    monkeypatch.setattr(local, "config", lambda *args: events.append("config"))
    monkeypatch.setattr(local, "artifact_state", lambda *args: events.append("assets"))
    with lockfile.open("r+") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert (
            local.main(
                ["export-recovery-state", "--root", str(root), "--output", str(tmp_path / "out")]
            )
            == 2
        )
    result = capsys.readouterr()
    assert result.out == ""
    assert json.loads(result.err) == {"status": "failed", "code": "stack_is_busy"}
    assert events == []


def test_artifact_drift_prevents_output_and_database(
    audit, monkeypatch, capsys, safe_main, tmp_path
):
    events = []
    audit.capture = lambda *args, **kwargs: events.append("capture")
    audit.output_file = lambda *args: events.append("output")
    monkeypatch.setattr(local, "locked", lambda root: nullcontext())
    monkeypatch.setattr(local, "config", lambda root: {"prerequisites": {"expected": 1}})
    monkeypatch.setattr(local, "artifact_state", lambda config: {"expected": 2})
    monkeypatch.setattr(local, "database", lambda config: events.append("database"))
    assert (
        local.main(
            [
                "export-recovery-state",
                "--root",
                str(tmp_path / "root"),
                "--output",
                str(tmp_path / "out"),
            ]
        )
        == 2
    )
    result = capsys.readouterr()
    assert result.out == ""
    assert json.loads(result.err) == {"status": "failed", "code": "runtime_artifacts_changed"}
    assert events == []


def test_capture_failure_unwinds_and_redacts(audit, monkeypatch, capsys, safe_main, tmp_path):
    events = []

    @contextmanager
    def tracked(name, value=None):
        events.append(name + "_enter")
        try:
            yield value
        finally:
            events.append(name + "_exit")

    class Connection:
        def execute(self, sql):
            events.append("sql")

    def capture(conn, owner_id):
        assert owner_id == "local"
        events.append("capture")
        raise ValueError("private-capture-secret")

    monkeypatch.setattr(local, "locked", lambda root: tracked("lock"))
    monkeypatch.setattr(local, "config", lambda root: {"prerequisites": {}})
    monkeypatch.setattr(local, "artifact_state", lambda config: {})
    monkeypatch.setattr(local, "database", lambda config: tracked("database"))
    monkeypatch.setattr(local, "connect", lambda root: tracked("connection", Connection()))
    monkeypatch.setattr(local, "verify_migrations", lambda conn: events.append("migrations"))
    audit.output_file = lambda path: tracked("output", lambda value: events.append("write"))
    audit.capture = capture
    assert (
        local.main(
            [
                "export-recovery-state",
                "--root",
                str(tmp_path / "root"),
                "--output",
                str(tmp_path / "out"),
            ]
        )
        == 2
    )
    result = capsys.readouterr()
    assert result.out == ""
    assert "private-capture-secret" not in result.err
    assert json.loads(result.err) == {"status": "failed", "code": "local_operation_failed"}
    assert events == [
        "lock_enter",
        "output_enter",
        "database_enter",
        "connection_enter",
        "sql",
        "migrations",
        "capture",
        "connection_exit",
        "database_exit",
        "output_exit",
        "lock_exit",
    ]
