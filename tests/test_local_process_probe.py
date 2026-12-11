"""OS process identity probes fail closed when identity evidence changes."""

import os
import subprocess
import sys
import time

from vka_core import local_process_probe as probe


def test_kernel_argv_preserves_spaces_and_argument_boundaries():
    script = "import time; print('ready', flush=True); time.sleep(30)"
    child = subprocess.Popen(
        [sys.executable, "-c", script, "directory with spaces", "-D"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    try:
        assert child.stdout.readline() == b"ready\n"
        assert probe.process_argv(child.pid)[1:] == [
            "-c", script, "directory with spaces", "-D",
        ]
    finally:
        child.terminate()
        child.wait(timeout=5)
        child.stdout.close()


def test_identity_status_requires_all_recorded_process_fields(monkeypatch):
    expected = {
        "pid": 42,
        "pgid": 42,
        "os_start_ns": 123,
        "exe_path": "/bin/service",
        "exe_sha256": "a" * 64,
        "argv_sha256": "b" * 64,
    }
    snapshot = {
        "pgid": expected["pgid"],
        "os_start_ns": expected["os_start_ns"],
        "exe_path": expected["exe_path"],
        "exe_sha256": expected["exe_sha256"],
        "argv_sha256": expected["argv_sha256"],
    }
    monkeypatch.setattr(probe.os, "kill", lambda *_: None)
    monkeypatch.setattr(probe, "process_snapshot", lambda _pid: dict(snapshot))
    assert probe.identity_status(expected) == "match"
    snapshot["argv_sha256"] = "c" * 64
    assert probe.identity_status(expected) == "mismatch"


def test_postgres_identity_can_omit_process_group(monkeypatch):
    expected = {
        "pid": 42,
        "pgid": None,
        "os_start_ns": 123,
        "exe_path": "/bin/postgres",
        "exe_sha256": "a" * 64,
        "argv_sha256": "b" * 64,
    }
    monkeypatch.setattr(probe.os, "kill", lambda *_: None)
    monkeypatch.setattr(
        probe,
        "process_snapshot",
        lambda _pid: {
            "pgid": 42,
            "os_start_ns": 123,
            "exe_path": "/bin/postgres",
            "exe_sha256": "a" * 64,
            "argv_sha256": "b" * 64,
        },
    )
    assert probe.identity_status(expected) == "match"


def test_identity_status_distinguishes_absent_and_unreadable(monkeypatch):
    expected = {
        "pid": 42,
        "pgid": 42,
        "os_start_ns": 123,
        "exe_path": "/bin/service",
        "exe_sha256": "a" * 64,
        "argv_sha256": "b" * 64,
    }
    monkeypatch.setattr(probe.os, "kill", lambda *_: (_ for _ in ()).throw(ProcessLookupError()))
    assert probe.identity_status(expected) == "absent"

    def denied(*_args):
        raise PermissionError

    monkeypatch.setattr(probe.os, "kill", denied)
    try:
        probe.identity_status(expected)
    except probe.ProcessProbeError as exc:
        assert str(exc) == "process_probe_permission_denied"
    else:
        raise AssertionError("permission errors must not count as exited")


def test_current_process_identity_is_stable_and_listed_in_its_group():
    record = probe.identity(os.getpid())
    assert record["pid"] == os.getpid()
    assert probe.identity_status(record) == "match"
    assert os.getpid() in probe.process_group_members(record["pgid"])
    assert probe.process_group_exists(record["pgid"])


def test_incomplete_identity_snapshot_does_not_prove_live_pid_is_gone(monkeypatch):
    expected = {
        "pid": 42,
        "pgid": None,
        "os_start_ns": 123,
        "exe_path": "/bin/service",
        "exe_sha256": "a" * 64,
        "argv_sha256": "b" * 64,
    }
    monkeypatch.setattr(probe.os, "kill", lambda *_: None)
    monkeypatch.setattr(
        probe,
        "process_snapshot",
        lambda _pid: (_ for _ in ()).throw(probe.ProcessProbeError("incomplete")),
    )
    try:
        probe.identity_status(expected)
    except probe.ProcessProbeError as exc:
        assert str(exc) == "incomplete"
    else:
        raise AssertionError("incomplete data for a live PID must not count as exit evidence")


def test_process_group_is_absent_only_after_esrch(monkeypatch):
    monkeypatch.setattr(
        probe.os,
        "killpg",
        lambda *_: (_ for _ in ()).throw(ProcessLookupError()),
    )
    assert not probe.process_group_exists(4242)

    monkeypatch.setattr(probe.os, "killpg", lambda *_: None)
    assert probe.process_group_exists(4242)


def test_process_census_finds_its_own_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert os.getpid() in probe.processes_in_directory(tmp_path)


def test_process_census_finds_run_marker_after_chdir(tmp_path):
    run_dir = tmp_path / "runs" / "run-census-123"
    run_dir.mkdir(parents=True)
    other_dir = tmp_path / "elsewhere"
    other_dir.mkdir()
    marker = "--vka-local-run-id=run-census-123"
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)", marker],
        cwd=other_dir,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 3
        while child.poll() is None:
            found = probe.processes_for_run(run_dir, "run-census-123")
            if child.pid in found:
                break
            if time.monotonic() >= deadline:
                raise AssertionError("run marker did not survive a working-directory change")
            time.sleep(0.02)
        assert child.pid in probe.processes_for_run(run_dir, "run-census-123")
    finally:
        child.terminate()
        child.wait(timeout=5)


def test_argv_run_matching_requires_exact_marker_or_path_component(tmp_path):
    run_dir = str(tmp_path / "run-1")
    assert probe._argv_matches_run(
        [b"worker", b"--vka-local-run-id=run-1"], "--vka-local-run-id=run-1", run_dir
    )
    assert not probe._argv_matches_run(
        [b"worker", b"--vka-local-run-id=run-10"], "--vka-local-run-id=run-1", run_dir
    )
    assert probe._argv_matches_run(
        [os.fsencode("--root=" + run_dir + "/socket")],
        "--vka-local-run-id=run-1",
        run_dir,
    )
    assert not probe._argv_matches_run(
        [os.fsencode("--root=" + run_dir + "0/socket")],
        "--vka-local-run-id=run-1",
        run_dir,
    )
    equal_path = "/tmp/a=b/runs/run-1"
    assert probe._argv_matches_run(
        [b"--pidfile=/tmp/a=b/runs/run-1/pid"],
        "--vka-local-run-id=run-1",
        equal_path,
    )


def test_macos_process_census_filters_effective_uid_and_exact_run_identity(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    directory = str(tmp_path / "知识" / "run-1")
    uid = os.geteuid()
    rows = [
        f"{uid} 101",
        f"{uid} 102",
        f"{uid + 1} 103",
        f"{uid} 104",
        f"{uid} 105",
    ]
    args_by_pid = {
        101: [b"worker", b"--vka-local-run-id=run-10"],
        102: [b"worker", b"--vka-local-run-id=run-1"],
        104: [b"worker", b"description --vka-local-run-id=run-1 is not a token"],
        105: [b"worker", os.fsencode(directory + "/pid")],
    }
    monkeypatch.setattr(probe, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(probe, "processes_in_directory", lambda _directory: [])
    monkeypatch.setattr(
        probe,
        "_run_ps",
        lambda *_args: subprocess.CompletedProcess(
            [], 0, stdout=("\n".join(rows) + "\n").encode(), stderr=b""
        ),
    )
    monkeypatch.setattr(probe, "_darwin_process_argv", args_by_pid.__getitem__)
    assert probe.processes_for_run(directory, "run-1") == [102, 105]




def test_macos_cwd_census_rejects_lsof_warnings(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(probe, "sys", SimpleNamespace(platform="darwin"))

    def warning_run(*_args, **kwargs):
        assert kwargs["stderr"] == subprocess.PIPE
        return subprocess.CompletedProcess(
            [], 0, stdout=b"p101\nn/tmp/other\n", stderr=b"partial"
        )

    monkeypatch.setattr(
        probe.subprocess,
        "run",
        warning_run,
    )
    try:
        probe.processes_in_directory(tmp_path)
    except probe.ProcessProbeError as exc:
        assert str(exc) == "process_census_incomplete"
    else:
        raise AssertionError("lsof warnings must not be accepted as a complete census")


def test_macos_process_census_rejects_ps_warnings(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(probe, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(probe, "processes_in_directory", lambda _directory: [])
    monkeypatch.setattr(
        probe,
        "_run_ps",
        lambda *_args: subprocess.CompletedProcess([], 0, stdout=b"", stderr=b"partial"),
    )
    try:
        probe.processes_for_run(tmp_path, "run-1")
    except probe.ProcessProbeError as exc:
        assert str(exc) == "process_census_incomplete"
    else:
        raise AssertionError("ps warnings must not be accepted as a complete census")


def test_darwin_unreadable_argv_requires_confirmed_zombie(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import pytest

    pid = os.getpid() + 1
    listing = f"{os.geteuid()} {pid}".encode()

    def unreadable(_pid):
        raise probe.ProcessProbeError("process_census_incomplete")

    def ps(*args):
        if args[0] == "-Ao":
            return subprocess.CompletedProcess([], 0, listing, b"")
        assert args == ("-p", str(pid), "-o", "pid=,state=")
        return subprocess.CompletedProcess([], 0, status, b"")

    monkeypatch.setattr(probe, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(probe, "processes_in_directory", lambda _: [])
    monkeypatch.setattr(probe, "_darwin_process_argv", unreadable)
    monkeypatch.setattr(probe, "_run_ps", ps)
    status = f"{pid} Z".encode()
    assert probe.processes_for_run(tmp_path, "trial") == []
    for status in (f"{pid} S".encode(), f"{pid + 1} Z".encode(), b""):
        with pytest.raises(probe.ProcessProbeError, match="process_census_incomplete"):
            probe.processes_for_run(tmp_path, "trial")
