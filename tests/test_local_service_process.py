import os
import sys
import time

import pytest
from vka_core import local_process_probe, local_service_process
from vka_core.local_service_process import GatedService, ServiceProcessError


def _start(tmp_path, command, role="api"):
    log_fd = os.open(tmp_path / f"{role}.log", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        return GatedService.start(
            command,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C"},
            cwd=tmp_path,
            log_fd=log_fd,
            run_id="run-gated-123",
            role=role,
        )
    finally:
        os.close(log_fd)


def test_service_waits_behind_gate_until_identity_is_captured(tmp_path):
    ready = tmp_path / "service-started"
    service = _start(
        tmp_path,
        [
            sys.executable,
            "-c",
            "import pathlib,time; pathlib.Path('service-started').write_text('ok'); time.sleep(30)",
        ],
    )
    try:
        assert not ready.exists()
        assert local_process_probe.identity_status(service.identity) == "match"
        child_pid = service.release()
        assert child_pid != service.identity["pid"]
        deadline = time.monotonic() + 5
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ready.read_text() == "ok"
        assert local_process_probe.identity_status(service.identity) == "match"
        exit_code = service.stop(timeout=5)
        assert isinstance(exit_code, int)
        assert local_process_probe.identity_status(service.identity) == "absent"
    finally:
        try:
            if service._gate_fd is not None:
                service.abort(timeout=5)
            elif service.process.poll() is None:
                service.stop(timeout=5)
        finally:
            service.close()


def test_aborted_gate_never_starts_target_and_reaps_group(tmp_path):
    marker = tmp_path / "must-not-run"
    service = _start(
        tmp_path,
        [sys.executable, "-c", "import pathlib; pathlib.Path('must-not-run').touch()"],
    )
    try:
        assert service.abort(timeout=5) == 125
        assert not marker.exists()
        assert local_process_probe.identity_status(service.identity) == "absent"
    finally:
        service.close()


def test_child_exec_failure_is_reported_and_process_group_exits(tmp_path):
    service = _start(tmp_path, [str(tmp_path / "missing-service")])
    try:
        try:
            service.release(timeout=5)
        except ServiceProcessError as exc:
            assert str(exc) == "service_child_start_failed"
        else:
            raise AssertionError("missing child executable must fail the startup handshake")
        assert service.stop(timeout=5) == 126
        assert local_process_probe.identity_status(service.identity) == "absent"
    finally:
        service.close()


def test_second_gate_pipe_failure_closes_first_pair(tmp_path, monkeypatch):
    created, calls = [], 0
    real_pipe = os.pipe
    log_fd = os.open(tmp_path / "service.log", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)

    def fail_status_pipe():
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("synthetic descriptor exhaustion")
        pair = real_pipe()
        created.extend(pair)
        return pair

    monkeypatch.setattr(local_service_process.os, "pipe", fail_status_pipe)
    try:
        with pytest.raises(ServiceProcessError, match="service_pipe_create_failed"):
            GatedService.start(
                [sys.executable, "-c", "pass"],
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
                cwd=tmp_path,
                log_fd=log_fd,
                run_id="run-pipe-test",
                role="api",
            )
        assert calls == 2
        for fd in created:
            with pytest.raises(OSError):
                os.fstat(fd)
    finally:
        os.close(log_fd)


def test_start_identity_failure_stops_and_verifies_supervisor_group(tmp_path, monkeypatch):
    launched = []
    original_popen = local_service_process.subprocess.Popen

    def capture_popen(*args, **kwargs):
        process = original_popen(*args, **kwargs)
        if args and args[0][:2] == [sys.executable, "-I"]:
            launched.append(process)
        return process

    def identity_unavailable(_pid):
        raise local_process_probe.ProcessProbeError("identity_unavailable")

    monkeypatch.setattr(local_service_process.subprocess, "Popen", capture_popen)
    monkeypatch.setattr(local_process_probe, "identity", identity_unavailable)
    log_fd = os.open(tmp_path / "service.log", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with pytest.raises(local_process_probe.ProcessProbeError):
            GatedService.start(
                [sys.executable, "-c", "pass"],
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
                cwd=tmp_path,
                log_fd=log_fd,
                run_id="run-identity-test",
                role="api",
            )
        assert len(launched) == 1
        assert launched[0].poll() is not None
        assert not local_process_probe.process_group_members(launched[0].pid)
        assert not local_process_probe.process_group_exists(launched[0].pid)
    finally:
        os.close(log_fd)


@pytest.mark.parametrize("role", ["imports", "sources"])
def test_worker_supervisor_receives_only_worker_settings(role):
    env = {
        "VKA_DATABASE_URL": "local",
        "VKA_API_TOKEN": "synthetic",
        "VKA_TEXT_API_KEY": "synthetic",
        "VKA_API_CHAT_ENABLED": "true",
        "VKA_FUTURE_SECRET": "synthetic",
        "VKA_WORKER_POLL_INTERVAL_SECONDS": "1",
        "PATH": "/usr/bin",
    }
    assert local_service_process._service_env(role, env) == {
        "VKA_DATABASE_URL": "local",
        "VKA_WORKER_POLL_INTERVAL_SECONDS": "1",
        "PATH": "/usr/bin",
    }
    assert local_service_process._service_env("api", env)["VKA_TEXT_API_KEY"] == "synthetic"
