"""Offline contract tests for the trial launcher; no fixture or service is started."""

import importlib.util
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "try_mvp.py"


@pytest.fixture
def launcher(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected process or network operation")

    # Guard even the module import: none of these tests should create a process.
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    for name in ("execv", "execve", "execvp", "execvpe", "system"):
        monkeypatch.setattr(os, name, forbidden)
    spec = importlib.util.spec_from_file_location("trial_launcher_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def report(ready):
    return {
        "ready": ready,
        "mode": "trial",
        "checks": [{"id": "synthetic_dependency", "ok": ready, "detail": "synthetic result"}],
    }


def invoke(module, args):
    # argparse may terminate on invalid syntax; both conventions expose an exit code.
    try:
        return module.main(args)
    except SystemExit as exc:
        return exc.code


def test_empty_repository_preflight_is_structured_and_not_ready(launcher, monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "PG_BIN", tmp_path / "missing-pg-bin")
    result = launcher.preflight(tmp_path, tmp_path / "missing-dist")
    assert result["ready"] is False
    assert isinstance(result["mode"], str) and result["mode"]
    assert isinstance(result["checks"], list) and result["checks"]
    for check in result["checks"]:
        assert isinstance(check["id"], str) and check["id"]
        assert isinstance(check["ok"], bool)
        assert isinstance(check["detail"], str)
    assert any(not check["ok"] for check in result["checks"])


def test_check_reports_status_without_starting(launcher, monkeypatch, capsys):
    monkeypatch.setattr(launcher, "preflight", lambda root, web: report(True))
    assert invoke(launcher, ["--check"]) == 0
    assert capsys.readouterr().out.strip()


@pytest.mark.parametrize("ready,expected", [(True, 0), (False, 2)])
def test_check_json_reports_machine_readable_status(launcher, monkeypatch, capsys, ready, expected):
    expected_report = report(ready)
    monkeypatch.setattr(launcher, "preflight", lambda root, web: expected_report)
    assert invoke(launcher, ["--check", "--json"]) == expected
    assert json.loads(capsys.readouterr().out) == expected_report


def test_failed_preflight_never_executes(launcher, monkeypatch):
    monkeypatch.setattr(launcher, "preflight", lambda root, web: report(False))
    assert invoke(launcher, []) == 2


def test_success_executes_only_fixed_trial_command(launcher, monkeypatch, tmp_path):
    web = tmp_path / "web dist"
    seen = []
    monkeypatch.setattr(
        launcher, "preflight", lambda root, dist: seen.append((root, dist)) or report(True)
    )

    class ExecIntercept(Exception):
        pass

    def capture_exec(executable, argv):
        seen.append((executable, list(argv)))
        raise ExecIntercept

    monkeypatch.setattr(os, "execv", capture_exec)
    with pytest.raises(ExecIntercept):
        launcher.main(["--web-dist", str(web)])
    root, checked_web = seen[0]
    executable, argv = seen[1]
    assert Path(root) == ROOT
    assert Path(checked_web) == web
    assert executable == sys.executable
    assert argv == [
        sys.executable,
        "-I",
        str(ROOT / "scripts" / "chat_fixture.py"),
        "--trial",
        "--web-dist",
        str(web),
    ]
    assert len(seen) == 2


@pytest.mark.parametrize(
    "args",
    [
        ["--json"],
        ["--check", "--trial"],
        ["--check", "--web-dist", "relative/dist"],
    ],
)
def test_invalid_options_rejected_before_preflight(launcher, monkeypatch, args):
    def forbidden_preflight(*args):
        pytest.fail("invalid arguments reached preflight")

    monkeypatch.setattr(launcher, "preflight", forbidden_preflight)
    assert invoke(launcher, args) == 2


def test_none_argv_uses_sys_argv(launcher, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["try_mvp.py", "--check", "--json"])
    monkeypatch.setattr(launcher, "preflight", lambda root, web: report(False))
    assert launcher.main() == 2
    assert json.loads(capsys.readouterr().out)["ready"] is False
