"""Real isolated CLI processes plus bounded-input and static-error fault tests."""

import io
import json
import logging
import os
import resource
import subprocess
import sys
import warnings

import pytest
from helpers.dev014_pdf import synthetic_pdf
from vka_core import source_extract as se
from vka_core import source_parser as sp


def run_parser(tmp_path, raw, *args, env=None):
    return subprocess.run(
        [sys.executable, "-I", "-m", "vka_core.source_parser", *args],
        input=raw,
        capture_output=True,
        cwd=tmp_path,
        env={} if env is None else env,
        timeout=10,
    )


@pytest.mark.parametrize(
    "raw,media",
    [
        ("中文é\r\n😀".encode(), "text/plain"),
        ("# 中文\n正文".encode(), "text/markdown"),
        ("<title>中文</title><p>正文</p><script>secret</script>".encode(), "text/html"),
        (synthetic_pdf(["中文合成"], compressed=True), "application/pdf"),
    ],
)
def test_real_isolated_cli_success_matches_pure_extraction(tmp_path, raw, media):
    result = run_parser(tmp_path, raw, "--media-type", media)
    assert result.returncode == 0, result.stderr
    assert result.stderr == b""
    assert json.loads(result.stdout) == se.extract_source(raw, media)
    assert result.stdout.endswith(b"\n")
    assert result.stdout.isascii()


@pytest.mark.parametrize(
    "raw,media,code",
    [
        (b"secret\xff", "text/plain", "invalid_source"),
        (b"", "text/plain", "no_text"),
        (b"<script>secret</script>", "text/html", "no_text"),
        (b"a" * (se.MAX_TEXT_BYTES + 1), "text/plain", "content_limit"),
        (b"private-pdf-path", "application/pdf", "invalid_source"),
        (b"%PDF-1.7\nprivate-pdf-body", "application/pdf", "parse_failed"),
        (synthetic_pdf([None]), "application/pdf", "no_text"),
        (synthetic_pdf([None], image_only=True), "application/pdf", "no_text"),
        (synthetic_pdf(["secret"], password="secret"), "application/pdf", "encrypted_pdf"),
        (synthetic_pdf(["secret"] + [None] * 200), "application/pdf", "page_limit"),
        (synthetic_pdf(["secret"], javascript=True), "application/pdf", "invalid_source"),
    ],
)
def test_real_cli_failure_is_only_structured_static_code(tmp_path, raw, media, code):
    result = run_parser(tmp_path, raw, "--media-type", media)
    assert result.returncode == 2
    assert json.loads(result.stdout) == {"error": {"code": code}}
    assert result.stderr == (code + "\n").encode()
    assert b"secret" not in result.stdout + result.stderr
    assert b"private" not in result.stdout + result.stderr
    assert b"Traceback" not in result.stdout + result.stderr


@pytest.mark.parametrize(
    "args",
    [
        (),
        ("--media-type",),
        ("--media-type", "private-argument"),
        ("--media-type", "text/html; charset=utf-8"),
        ("--media", "text/plain"),
        ("--media-type", "text/plain", "private-extra"),
        ("--help",),
    ],
)
def test_cli_arguments_never_echo_private_values_or_usage(tmp_path, args):
    result = run_parser(tmp_path, b"private-body", *args)
    assert result.returncode == 2
    assert json.loads(result.stdout) == {"error": {"code": "invalid_source"}}
    assert result.stderr == b"invalid_source\n"


def test_real_cli_rejects_input_over_20_mib(tmp_path):
    result = run_parser(tmp_path, b"x" * (se.MAX_INPUT_BYTES + 1), "--media-type", "text/plain")
    assert result.returncode == 2
    assert json.loads(result.stdout) == {"error": {"code": "content_limit"}}
    assert result.stderr == b"content_limit\n"


def test_real_cli_never_reads_dotenv_or_python_config(tmp_path):
    (tmp_path / ".env").write_bytes(b"private-config=\xff")
    (tmp_path / "sitecustomize.py").write_text("raise RuntimeError('private-startup')")
    result = run_parser(
        tmp_path,
        b"safe-body",
        "--media-type",
        "text/plain",
        env={
            "VKA_LOG_LEVEL": "private-invalid-config",
            "OPENAI_API_KEY": "synthetic-private-key",
            "PYTHONPATH": str(tmp_path),
        },
    )
    assert result.returncode == 0
    assert result.stderr == b""
    assert json.loads(result.stdout)["text"] == "safe-body"


def test_real_cli_regular_0600_files_match_parent_protocol(tmp_path):
    source = tmp_path / "synthetic-input"
    target = tmp_path / "synthetic-output"
    source.write_bytes("中文正文".encode())
    source.chmod(0o600)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with source.open("rb") as stdin, os.fdopen(fd, "wb") as stdout:
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-m",
                "vka_core.source_parser",
                "--media-type",
                "text/plain",
            ],
            stdin=stdin,
            stdout=stdout,
            stderr=subprocess.PIPE,
            cwd=tmp_path,
            env={},
            timeout=10,
        )
    assert result.returncode == 0
    assert result.stderr == b""
    assert target.stat().st_mode & 0o777 == 0o600
    assert json.loads(target.read_bytes()) == se.extract_source(source.read_bytes(), "text/plain")


@pytest.fixture
def local_main(monkeypatch):
    # Calling main must not clear pytest's own environment or change its CPU cap.
    monkeypatch.setattr(sp.os, "environ", {"SYNTHETIC_SECRET": "private-value"})
    monkeypatch.setattr(sp, "_set_cpu_limit", lambda: None)
    monkeypatch.setattr(sp.sys, "stdin", io.TextIOWrapper(io.BytesIO(b"safe")))


def test_cli_discards_third_party_diagnostics(local_main, monkeypatch, capsys):
    expected = se.extract_source(b"safe", "text/plain")

    def noisy(raw, media):
        print("private-library-stdout")
        print("private-library-stderr", file=sys.stderr)
        warnings.warn("private-library-warning", stacklevel=1)
        logging.getLogger("dev014-synthetic-library").warning("private-library-log")
        assert not os.environ
        return expected

    monkeypatch.setattr(sp, "extract_source", noisy)
    assert sp.main(["--media-type", "text/plain"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == expected
    assert captured.err == ""


@pytest.mark.parametrize("exception", [RuntimeError, MemoryError, RecursionError, OSError])
def test_cli_redacts_unexpected_failure(local_main, monkeypatch, capsys, exception):
    def fail(raw, media):
        raise exception("private-body-or-path")

    monkeypatch.setattr(sp, "extract_source", fail)
    assert sp.main(["--media-type", "text/plain"]) == 2
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"error": {"code": "parse_failed"}}
    assert captured.err == "parse_failed\n"


def test_cli_stdin_read_is_explicitly_bounded(local_main, monkeypatch, capsys):
    counts = []

    class Input:
        @property
        def buffer(self):
            return self

        def read(self, count):
            counts.append(count)
            return b"a" * count

    monkeypatch.setattr(sp.sys, "stdin", Input())
    assert sp.main(["--media-type", "text/plain"]) == 2
    assert counts == [se.MAX_INPUT_BYTES + 1]
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"error": {"code": "content_limit"}}
    assert captured.err == "content_limit\n"


@pytest.mark.parametrize("code", sorted(se.ERROR_CODES))
def test_cli_preserves_each_static_error_code(local_main, monkeypatch, capsys, code):
    def fail(raw, media):
        raise se.SourceExtractionError(code)

    monkeypatch.setattr(sp, "extract_source", fail)
    assert sp.main(["--media-type", "text/plain"]) == 2
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"error": {"code": code}}
    assert captured.err == code + "\n"


@pytest.mark.parametrize(
    "old,expected",
    [
        ((resource.RLIM_INFINITY, resource.RLIM_INFINITY), (60, 61)),
        ((20, 30), (20, 30)),
        ((100, 100), (60, 61)),
        ((resource.RLIM_INFINITY, 30), (30, 30)),
    ],
)
def test_cpu_limit_never_raises_inherited_limits(monkeypatch, old, expected):
    changes = []
    signals = []
    monkeypatch.setattr(sp.resource, "getrlimit", lambda kind: old)
    monkeypatch.setattr(sp.resource, "setrlimit", lambda kind, value: changes.append((kind, value)))
    monkeypatch.setattr(sp.signal, "signal", lambda kind, handler: signals.append((kind, handler)))
    sp._set_cpu_limit()
    assert changes == [(resource.RLIMIT_CPU, expected)]
    assert signals == [(sp.signal.SIGXCPU, sp._cpu_exceeded)]


def test_cpu_signal_becomes_only_static_failure():
    with pytest.raises(se.SourceExtractionError, match="^parse_failed$"):
        sp._cpu_exceeded(None, None)


def test_actual_cpu_signal_in_isolated_process_becomes_static_json(tmp_path):
    # Lower only this disposable process's cap; never spin in pytest itself.
    script = """
from vka_core import source_parser as sp
sp.CPU_SECONDS = 1
def busy(raw, media):
    while True:
        pass
sp.extract_source = busy
raise SystemExit(sp.main(['--media-type', 'text/plain']))
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", script],
        input=b"synthetic",
        capture_output=True,
        cwd=tmp_path,
        env={},
        timeout=6,
    )
    assert result.returncode == 2
    assert json.loads(result.stdout) == {"error": {"code": "parse_failed"}}
    assert result.stderr == b"parse_failed\n"


def test_cpu_setup_failure_is_static(local_main, monkeypatch, capsys):
    def fail():
        raise OSError("private-platform-error")

    monkeypatch.setattr(sp, "_set_cpu_limit", fail)
    assert sp.main(["--media-type", "text/plain"]) == 2
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"error": {"code": "parse_failed"}}
    assert captured.err == "parse_failed\n"


def test_maximum_escaped_output_stays_within_parent_file_bound(tmp_path):
    # Two-byte Unicode becomes six ASCII JSON bytes per codepoint.
    raw = ("é" * (se.MAX_TEXT_BYTES // 2)).encode()
    result = run_parser(tmp_path, raw, "--media-type", "text/plain")
    assert result.returncode == 0
    assert len(result.stdout) < 512 * 1024
    assert json.loads(result.stdout)["text"].encode() == raw
