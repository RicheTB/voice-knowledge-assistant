import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


def module():
    source = Path(__file__).resolve().parents[1] / "scripts/benchmark_bge_m3.py"
    spec = importlib.util.spec_from_file_location("bge_supervisor", source)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def test_watchdog_stops_over_rss_child_and_records_failure(tmp_path, monkeypatch):
    run = module()
    result = tmp_path / "result.json"
    watch = tmp_path / "watch.json"
    monkeypatch.setattr(
        run.sys, "argv", ["bench", "--output", str(result), "--watch-output", str(watch)]
    )
    monkeypatch.setattr(run, "host_swap", lambda: None)
    child = SimpleNamespace(pid=123, returncode=None)
    child.poll = lambda: child.returncode
    child.terminate = lambda: setattr(child, "returncode", -15)
    child.wait = lambda timeout: child.returncode
    monkeypatch.setattr(run.subprocess, "Popen", lambda *args, **kwargs: child)
    monkeypatch.setattr(
        run.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="5000000"),
    )
    assert run.main() == 2
    data = json.loads(watch.read_text())
    assert data["reason"] == "rss_limit_exceeded"
    assert data["exit_code"] == -15
    assert data["result_sha256"] is None
    assert not result.exists()


def test_zero_exit_without_report_is_not_success(tmp_path, monkeypatch):
    run = module()
    result = tmp_path / "result.json"
    watch = tmp_path / "watch.json"
    monkeypatch.setattr(
        run.sys, "argv", ["bench", "--output", str(result), "--watch-output", str(watch)]
    )
    monkeypatch.setattr(run, "host_swap", lambda: None)
    child = SimpleNamespace(pid=123, returncode=0, poll=lambda: 0)
    monkeypatch.setattr(run.subprocess, "Popen", lambda *args, **kwargs: child)
    assert run.main() == 2
    assert json.loads(watch.read_text())["reason"] == "missing_result"


@pytest.mark.parametrize("failure", ["timeout", "oserror", "malformed"])
def test_monitor_failure_stops_child_and_still_writes_receipt(tmp_path, monkeypatch, failure):
    run = module()
    result, watch = tmp_path / "result.json", tmp_path / "watch.json"
    monkeypatch.setattr(
        run.sys, "argv", ["bench", "--output", str(result), "--watch-output", str(watch)]
    )
    monkeypatch.setattr(run, "host_swap", lambda: None)
    child = SimpleNamespace(pid=123, returncode=None)
    child.poll = lambda: child.returncode
    child.terminate = lambda: setattr(child, "returncode", -15)
    child.wait = lambda timeout: child.returncode
    monkeypatch.setattr(run.subprocess, "Popen", lambda *a, **kw: child)

    def sample(*args, **kwargs):
        if failure == "timeout":
            raise run.subprocess.TimeoutExpired("ps", 2)
        if failure == "oserror":
            raise OSError("ps failed")
        return SimpleNamespace(returncode=0, stdout="not a number")

    monkeypatch.setattr(run.subprocess, "run", sample)
    assert run.main() == 2
    data = json.loads(watch.read_text())
    assert data["reason"] == "monitor_failed"
    assert data["exit_code"] == -15
    assert data["result_sha256"] is None


def test_optional_observation_failure_is_recorded_without_losing_result(tmp_path, monkeypatch):
    run = module()
    result, watch = tmp_path / "result.json", tmp_path / "watch.json"
    monkeypatch.setattr(
        run.sys, "argv", ["bench", "--output", str(result), "--watch-output", str(watch)]
    )

    def broken_swap():
        raise run.subprocess.TimeoutExpired("sysctl", 3)

    def spawn(*args, **kwargs):
        result.write_text("{}")
        return SimpleNamespace(pid=123, returncode=0, poll=lambda: 0)

    monkeypatch.setattr(run, "host_swap", broken_swap)
    monkeypatch.setattr(run.subprocess, "Popen", spawn)
    assert run.main() == 0
    data = json.loads(watch.read_text())
    assert data["reason"] == "completed"
    assert data["observation_errors"] == ["swap_before", "swap_after"]
    assert data["result_sha256"]


def test_nonzero_swap_observation_is_recorded(monkeypatch):
    run = module()
    monkeypatch.setattr(run.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(
        run.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout="")
    )
    errors = []
    assert run.observation(run.host_swap, errors, "swap_before") is None
    assert errors == ["swap_before"]


def test_child_exit_after_wall_limit_is_failure(tmp_path, monkeypatch):
    run = module()
    result, watch = tmp_path / "result.json", tmp_path / "watch.json"
    monkeypatch.setattr(
        run.sys, "argv", ["bench", "--output", str(result), "--watch-output", str(watch)]
    )
    monkeypatch.setattr(run, "host_swap", lambda: None)
    clock = iter([0, 601, 601])
    monkeypatch.setattr(run.time, "monotonic", lambda: next(clock))

    def spawn(*args, **kwargs):
        result.write_text("{}")
        return SimpleNamespace(pid=123, returncode=0, poll=lambda: 0)

    monkeypatch.setattr(run.subprocess, "Popen", spawn)
    assert run.main() == 2
    assert json.loads(watch.read_text())["reason"] == "wall_limit_exceeded"
