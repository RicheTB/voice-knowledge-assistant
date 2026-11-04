"""Offline CLI checks: real processes, no database or network fixtures."""

import os
import selectors
import signal
import subprocess
import sys
import time

import pytest


def worker_env(**overrides):
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("VKA_")}
    env.update(VKA_APP_ENV="test", VKA_LOG_LEVEL="INFO", VKA_WORKER_POLL_INTERVAL_SECONDS="60")
    env.pop("PYTHONPATH", None)
    env.update(overrides)
    return env


def run_worker(tmp_path, *args, **overrides):
    return subprocess.run(
        [sys.executable, "-m", "vka_worker.main", *args],
        cwd=tmp_path,
        env=worker_env(**overrides),
        capture_output=True,
        text=True,
        timeout=5,
    )


def test_once_performs_exactly_one_empty_poll(tmp_path):
    result = run_worker(tmp_path, "--once")
    assert result.returncode == 0, result.stderr
    assert result.stderr.count("idle: empty poll") == 1
    assert "queue=not_configured" in result.stderr
    assert "no tasks processed" in result.stderr
    assert "stopped gracefully" in result.stderr


@pytest.mark.parametrize("value", ["0", "-1", "not-a-number-secret", "nan", "inf"])
def test_invalid_poll_interval_is_rejected_without_input(tmp_path, value):
    result = run_worker(tmp_path, "--once", VKA_WORKER_POLL_INTERVAL_SECONDS=value)
    assert result.returncode == 2
    assert "worker_poll_interval_seconds" in result.stderr
    assert "type=ValidationError" in result.stderr
    assert "Traceback" not in result.stderr
    assert "input_value" not in result.stderr
    if value not in {"0", "-1"}:
        assert value not in result.stderr


def test_invalid_log_level_is_redacted(tmp_path):
    result = run_worker(tmp_path, "--once", VKA_LOG_LEVEL="private-log-secret")
    assert result.returncode == 2
    assert "log_level" in result.stderr
    assert "private-log-secret" not in result.stderr
    assert "Traceback" not in result.stderr


def test_unknown_dotenv_field_does_not_leak_key_or_value(tmp_path):
    (tmp_path / ".env").write_text("private_key_secret=private_value_secret\n")
    result = run_worker(tmp_path, "--once")
    assert result.returncode == 2
    assert "fields=configuration; type=ValidationError" in result.stderr
    assert "private_key_secret" not in result.stderr
    assert "private_value_secret" not in result.stderr


def test_invalid_utf8_dotenv_is_redacted(tmp_path):
    (tmp_path / ".env").write_bytes(b"private_value_secret=\xff\xfe\n")
    result = run_worker(tmp_path, "--once")
    assert result.returncode == 2
    assert result.stderr.strip() == "Invalid configuration: type=ConfigurationLoadError"


@pytest.mark.parametrize("error_type", [OSError, ValueError])
def test_config_read_failure_is_redacted(monkeypatch, capsys, error_type):
    from vka_worker import main as worker

    def fail():
        raise error_type("private-path-secret/private-input-secret")

    monkeypatch.setattr(worker, "load_settings", fail)
    assert worker.main(["--once"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip() == "Invalid configuration: type=ConfigurationLoadError"


@pytest.mark.parametrize("stop_signal", [signal.SIGINT, signal.SIGTERM])
def test_signal_interrupts_idle_wait_without_busy_polling(tmp_path, stop_signal):
    process = subprocess.Popen(
        [sys.executable, "-m", "vka_worker.main"],
        cwd=tmp_path,
        env=worker_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    output = bytearray()
    try:
        # Read unbuffered bytes to avoid text buffering hiding the readiness line.
        with selectors.DefaultSelector() as selector:
            selector.register(process.stderr, selectors.EVENT_READ)
            deadline = time.monotonic() + 5
            while b"idle: empty poll" not in output:
                remaining = deadline - time.monotonic()
                assert remaining > 0, bytes(output)
                assert selector.select(remaining), bytes(output)
                chunk = os.read(process.stderr.fileno(), 4096)
                assert chunk, bytes(output)
                output.extend(chunk)
            # With a 60-second interval, a second immediate poll indicates a busy loop.
            for key, _ in selector.select(0.15):
                output.extend(os.read(key.fd, 4096))
            assert output.count(b"idle: empty poll") == 1
        process.send_signal(stop_signal)
        _, remainder = process.communicate(timeout=3)
        output.extend(remainder)
        assert process.returncode == 0, bytes(output)
        assert b"stopped gracefully" in output
        assert output.count(b"idle: empty poll") == 1
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=3)


def test_unknown_argument_is_rejected(tmp_path):
    result = run_worker(tmp_path, "--nonexistent")
    assert result.returncode == 2
    assert "unrecognized arguments" in result.stderr
