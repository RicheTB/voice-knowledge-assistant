import json
import os
import stat
import subprocess
import sys
import threading
import time

import pytest
from vka_core import source_supervisor as s


def output(**changes):
    value = dict(
        text="项目资料",
        title="",
        page_count=None,
        page_ranges=None,
        media_type="text/plain",
        parser_version="fixture-v1",
    )
    value.update(changes)
    return value


@pytest.fixture
def owned_child(monkeypatch, tmp_path):
    children, directories = [], []
    original_temp = s.tempfile.mkdtemp

    def temporary(**kwargs):
        path = original_temp(dir=tmp_path, **kwargs)
        directories.append(path)
        return path

    monkeypatch.setattr(s.tempfile, "mkdtemp", temporary)

    def factory(program):
        def start(input_file, output_file, media, cwd):
            assert stat.S_IMODE(os.stat(cwd).st_mode) == 0o700
            assert stat.S_IMODE(os.fstat(input_file.fileno()).st_mode) == 0o600
            assert stat.S_IMODE(os.fstat(output_file.fileno()).st_mode) == 0o600
            child = subprocess.Popen(
                [sys.executable, "-I", "-c", program],
                stdin=input_file,
                stdout=output_file,
                stderr=subprocess.DEVNULL,
                cwd=cwd,
                start_new_session=True,
                close_fds=True,
                env={"PATH": "/usr/bin:/bin"},
            )
            children.append(child)
            return child

        monkeypatch.setattr(s, "_start_parser", start)

    yield factory, children, directories
    # Fixture cleanup never turns a missing production cleanup into a test pass.
    living = [p for p in children if p.poll() is None]
    leftovers = [p for p in directories if os.path.exists(p)]
    for child in living:
        s._reap_child(child, immediate=True)
    assert not living
    assert not leftovers


def test_actual_parser_nfc_private_files_and_no_parent_env(monkeypatch, tmp_path):
    original = s._start_parser
    seen = []
    marker = tmp_path / "startup-ran"
    (tmp_path / "sitecustomize.py").write_text(
        "from pathlib import Path\nPath(" + repr(str(marker)) + ").touch()\n"
    )
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-do-not-inherit")

    def start(inp, out, media, cwd):
        assert stat.S_IMODE(cwd.stat().st_mode) == 0o700
        assert stat.S_IMODE(os.fstat(inp.fileno()).st_mode) == 0o600
        assert stat.S_IMODE(os.fstat(out.fileno()).st_mode) == 0o600
        child = original(inp, out, media, cwd)
        seen.append((cwd, child))
        return child

    monkeypatch.setattr(s, "_start_parser", start)
    calls = []
    result = s.parse_source(
        "e\u0301\r\n资料".encode(), "text/plain", lambda: calls.append(1) or True, threading.Event()
    )
    assert result["text"] == "é\n资料"
    assert result["page_count"] is None
    assert len(calls) >= 2
    assert not marker.exists()
    assert all(not path.exists() and child.poll() == 0 for path, child in seen)


def test_start_parser_whitelists_environment_and_isolates_interpreter(monkeypatch, tmp_path):
    monkeypatch.setenv("SECRET_SENTINEL", "private-value")
    captured = {}

    def spawn(args, **kwargs):
        captured.update(args=args, **kwargs)
        return object()

    monkeypatch.setattr(s.subprocess, "Popen", spawn)
    s._start_parser("input", "output", "text/plain", tmp_path)
    assert captured["args"] == [
        sys.executable,
        "-I",
        "-B",
        "-m",
        "vka_core.source_parser",
        "--media-type",
        "text/plain",
    ]
    assert captured["env"] == {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    assert captured["close_fds"] and captured["start_new_session"]
    assert captured["stderr"] == subprocess.DEVNULL


@pytest.mark.parametrize(
    "raw,media,wall,code",
    [
        (b"", "text/plain", 1, "invalid_source"),
        ("secret", "text/plain", 1, "invalid_source"),
        (b"x", [], 1, "unsupported_media"),
        (b"x", "image/png", 1, "unsupported_media"),
        (b"x", "text/plain", float("nan"), "invalid_source"),
        (b"x", "text/plain", True, "invalid_source"),
        (b"x", "text/plain", 61, "invalid_source"),
        (b"x", "text/plain", 0, "invalid_source"),
    ],
)
def test_invalid_configuration_never_starts(monkeypatch, raw, media, wall, code):
    monkeypatch.setattr(s, "_start_parser", lambda *a: pytest.fail("started"))
    with pytest.raises(s.SourceProcessError, match="^" + code + "$"):
        s.parse_source(raw, media, lambda: True, threading.Event(), wall_seconds=wall)


@pytest.mark.parametrize(
    "state,code", [("stop", "stopped"), ("lease", "lease_lost"), ("error", "monitor_failed")]
)
def test_preflight_failure_never_starts(monkeypatch, state, code):
    monkeypatch.setattr(s, "_start_parser", lambda *a: pytest.fail("started"))
    event = threading.Event()
    if state == "stop":
        event.set()

    def heartbeat():
        if state == "error":
            raise OSError("secret-path")
        return False

    with pytest.raises(s.SourceProcessError, match="^" + code + "$"):
        s.parse_source(b"x", "text/plain", heartbeat, event)


@pytest.mark.parametrize(
    "cause,code",
    [
        ("wall", "resource_limit"),
        ("rss", "resource_limit"),
        ("output", "resource_limit"),
        ("stop", "stopped"),
        ("monitor", "monitor_failed"),
        ("lease", "lease_lost"),
    ],
)
def test_owned_process_is_killed_and_reaped(owned_child, monkeypatch, cause, code):
    factory, children, _ = owned_child
    program = "import time; time.sleep(30)"
    event = threading.Event()
    wall = 0.3 if cause == "wall" else 5
    if cause == "output":
        program = "import os,time; os.write(1,b'x'*600000); time.sleep(30)"
    if cause == "rss":
        monkeypatch.setattr(s, "MAX_RSS", 1024 * 1024)
        program = "import time; blob=bytearray(8*1024*1024); time.sleep(30)"
    if cause == "monitor":

        def broken(*args):
            raise s.EncodingError("monitor_failed")

        monkeypatch.setattr(s, "_sample_rss", broken)
    if cause == "lease":
        monkeypatch.setattr(s, "LEASE_SECONDS", 0.2)
        monkeypatch.setattr(s, "HEARTBEAT_SECONDS", 10)
    factory(program)
    timer = threading.Timer(0.15, event.set) if cause == "stop" else None
    if timer:
        timer.start()
    try:
        before = time.monotonic()
        with pytest.raises(s.SourceProcessError, match="^" + code + "$"):
            s.parse_source(b"x", "text/plain", lambda: True, event, wall_seconds=wall)
        assert time.monotonic() - before < 4
        assert len(children) == 1 and children[0].returncode is not None
    finally:
        if timer:
            timer.join()


def test_watchdog_kills_while_parent_heartbeat_blocked(owned_child, monkeypatch):
    factory, children, _ = owned_child
    factory("import time; time.sleep(30)")
    monkeypatch.setattr(s, "HEARTBEAT_SECONDS", 0.01)
    entered, release = threading.Event(), threading.Event()
    calls, failures = [], []

    def heartbeat():
        calls.append(1)
        if len(calls) == 2:
            entered.set()
            release.wait(3)
        return True

    def run():
        try:
            s.parse_source(b"x", "text/plain", heartbeat, threading.Event(), wall_seconds=0.4)
        except s.SourceProcessError as exc:
            failures.append(exc.code)

    parent = threading.Thread(target=run)
    parent.start()
    try:
        assert entered.wait(2)
        assert children[0].wait(timeout=2) is not None
        assert parent.is_alive()  # child bound is independent of caller's DB wait
    finally:
        release.set()
        parent.join(timeout=3)
    assert not parent.is_alive()
    assert failures == ["resource_limit"]


@pytest.mark.parametrize("code", sorted(s.PARSE_CODES))
def test_static_child_error_roundtrip(owned_child, code):
    factory, _, _ = owned_child
    payload = json.dumps({"error": {"code": code}})
    factory("import sys; print(" + repr(payload) + "); sys.exit(2)")
    with pytest.raises(s.SourceProcessError, match="^" + code + "$"):
        s.parse_source(b"x", "text/plain", lambda: True, threading.Event())


@pytest.mark.parametrize(
    "change",
    [
        {"text": "\ud800"},
        {"text": "\x85"},
        {"text": "e\u0301"},
        {"text": "中" * 22000},
        {"text": " "},
        {"text": "\r"},
        {"title": "x" * 201},
        {"page_count": True},
        {"page_count": 1},
        {"page_ranges": []},
        {"media_type": "application/pdf"},
        {"parser_version": "v 1"},
        {"parser_version": ""},
        {"text": 123},
    ],
)
def test_parent_revalidates_child_values(change):
    value = output()
    value.update(change)
    with pytest.raises(s.SourceProcessError, match="^parse_failed$"):
        s._result(json.dumps(value).encode(), 0, "text/plain")


def test_parent_validates_pdf_page_ranges_and_blank_pages():
    value = output(
        text="--- Page 1 ---\n😀引文\n\n--- Page 2 ---\n\n\n--- Page 3 ---\n😀引文",
        page_count=3,
        page_ranges=[
            {"page": 1, "start": 15, "end": 18},
            {"page": 2, "start": 35, "end": 35},
            {"page": 3, "start": 52, "end": 55},
        ],
        media_type="application/pdf",
    )
    assert s._result(json.dumps(value).encode(), 0, "application/pdf")["page_ranges"] == value[
        "page_ranges"
    ]


@pytest.mark.parametrize(
    "page_ranges",
    [
        [{"page": 2, "start": 0, "end": 1}],
        [{"page": 1, "start": True, "end": 1}],
        [{"page": 1, "start": 2, "end": 1}],
        [{"page": 1, "start": 0, "end": 999}],
        [{"page": 1, "start": 0, "end": 1, "ignored": "x"}],
    ],
)
def test_parent_rejects_malformed_pdf_page_ranges(page_ranges):
    value = output(
        text="PDF text",
        page_count=1,
        page_ranges=page_ranges,
        media_type="application/pdf",
    )
    with pytest.raises(s.SourceProcessError, match="^parse_failed$"):
        s._result(json.dumps(value).encode(), 0, "application/pdf")


@pytest.mark.parametrize(
    "payload,exitcode",
    [
        (b"{}", 0),
        (b"[]", 0),
        (b"null", 0),
        (b"not-json-private", 0),
        (b'{"text":"a","text":"b"}', 0),
        (b'{"error":{"code":"secret"}}', 2),
        (b'{"error":{"code":[]}}', 2),
        (b'{"error":{"code":"no_text"}}', 0),
    ],
)
def test_parent_rejects_malformed_protocol(payload, exitcode):
    with pytest.raises(s.SourceProcessError, match="^parse_failed$"):
        s._result(payload, exitcode, "text/plain")


def test_zero_exit_success_needs_final_lease(owned_child):
    factory, _, _ = owned_child
    factory("print(" + repr(json.dumps(output())) + ")")
    calls = []
    with pytest.raises(s.SourceProcessError, match="^lease_lost$"):
        s.parse_source(
            b"x", "text/plain", lambda: calls.append(1) or len(calls) == 1, threading.Event()
        )
    assert len(calls) == 2


def test_cleanup_attempts_all_resources_and_hides_failure(monkeypatch):
    events = []

    class FailingFile:
        def close(self):
            events.append("close")
            raise OSError("private/path")

    def reap(*args):
        events.append("reap")
        raise s.EncodingError("monitor_failed")

    monkeypatch.setattr(s, "_reap_child", reap)
    monkeypatch.setattr(s.shutil, "rmtree", lambda p: events.append("remove"))
    with pytest.raises(s.SourceProcessError, match="^monitor_failed$"):
        s._cleanup(None, object(), [FailingFile(), FailingFile()], "owned")
    assert events == ["reap", "close", "close", "remove"]


def test_persistent_monitor_failure_kills_child_while_callback_blocks(
    owned_child, monkeypatch, capfd
):
    factory, children, _ = owned_child
    factory("import time; time.sleep(30)")
    monkeypatch.setattr(s, "HEARTBEAT_SECONDS", 0.01)
    entered, release = threading.Event(), threading.Event()
    calls, failures = [], []
    real_fstat = os.fstat

    def broken_monitor(fd):
        if entered.is_set() and threading.current_thread().name == "vka-source-watchdog":
            raise OSError("SYNTHETIC_SECRET_STORAGE_PATH")
        return real_fstat(fd)

    monkeypatch.setattr(s.os, "fstat", broken_monitor)

    def heartbeat():
        calls.append(1)
        if len(calls) == 2:
            entered.set()
            release.wait(5)
        return True

    def run():
        try:
            s.parse_source(b"x", "text/plain", heartbeat, threading.Event(), wall_seconds=2)
        except s.SourceProcessError as exc:
            failures.append(exc.code)

    parent = threading.Thread(target=run)
    parent.start()
    try:
        assert entered.wait(2)
        assert children[0].wait(timeout=1) == -9
        assert parent.is_alive()
    finally:
        release.set()
        parent.join(timeout=3)
    assert not parent.is_alive()
    assert failures == ["monitor_failed"]
    assert capfd.readouterr().err == ""


def test_parser_real_interpreter_disables_bytecode(monkeypatch, tmp_path):
    program = tmp_path / "fixture_module.py"
    program.write_text("value=1\n")
    actual_spawn = subprocess.Popen

    def inspect_flags(args, **kwargs):
        index = args.index("-m")
        code = (
            "import sys,json;sys.path.insert(0," + repr(str(tmp_path)) + ");"
            "import fixture_module;print(json.dumps([sys.flags.isolated,sys.dont_write_bytecode]))"
        )
        return actual_spawn([*args[:index], "-c", code], **kwargs)

    monkeypatch.setattr(s.subprocess, "Popen", inspect_flags)
    with (tmp_path / "input").open("w+b") as inp, (tmp_path / "output").open("w+b") as out:
        child = s._start_parser(inp, out, "text/plain", tmp_path)
        try:
            assert child.wait(timeout=5) == 0
            out.seek(0)
            assert json.load(out) == [1, True]
        finally:
            s._reap_child(child)
    assert not (tmp_path / "__pycache__").exists()
