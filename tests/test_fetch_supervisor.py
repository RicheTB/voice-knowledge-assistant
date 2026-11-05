import hashlib
import json
import os
import stat
import subprocess
import sys
import threading
import time
import traceback

import pytest
from test_source_downloader import URL, worker_program
from vka_core import fetch_supervisor as s


def fetch(**changes):
    options = dict(
        allowed_hosts=["example.com"],
        on_attempt=lambda url: True,
        heartbeat=lambda: True,
        stop=threading.Event(),
        wall_seconds=5,
    )
    options.update(changes)
    return s.fetch_supervised(URL, **options)


@pytest.fixture
def owned_child(monkeypatch, tmp_path):
    children, directories = [], []
    original_temp = s.tempfile.mkdtemp

    def temporary(**kwargs):
        path = original_temp(dir=tmp_path, **kwargs)
        directories.append(path)
        return path

    monkeypatch.setattr(s.tempfile, "mkdtemp", temporary)

    def factory(program=None, mode="ok"):
        def start(output, raw, cwd):
            assert stat.S_IMODE(cwd.stat().st_mode) == 0o700
            for file in (output, raw):
                assert stat.S_IMODE(os.fstat(file.fileno()).st_mode) == 0o600
            child = subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    program or worker_program(mode),
                    str(raw.fileno()),
                ],
                stdin=subprocess.PIPE,
                stdout=output,
                stderr=subprocess.DEVNULL,
                pass_fds=(raw.fileno(),),
                cwd=cwd,
                start_new_session=True,
                close_fds=True,
                env={"PATH": "/usr/bin:/bin"},
            )
            children.append(child)
            return child

        monkeypatch.setattr(s, "_start_downloader", start)

    yield factory, children, directories
    living = [child for child in children if child.poll() is None]
    leftovers = [path for path in directories if os.path.exists(path)]
    for child in living:
        s._reap_child(child, immediate=True)
    assert not living
    assert not leftovers


def test_real_fetch_child_redirect_and_parent_admission(owned_child):
    factory, children, _ = owned_child
    factory(mode="redirect")
    events = []
    caller = threading.get_ident()

    def admit(url):
        assert threading.get_ident() == caller
        events.append(url)
        return True

    result = fetch(on_attempt=admit)
    assert set(result) == {
        "raw",
        "media_type",
        "original_uri",
        "resolved_uri",
        "fetched_at",
        "attempts",
        "redirects",
    }
    assert result["raw"] == b"hello"
    assert result["media_type"] == "text/plain" and result["original_uri"] == URL
    assert (result["attempts"], result["redirects"]) == (2, 1)
    assert events == [URL, URL + "next"]
    assert children[0].returncode == 0


@pytest.mark.parametrize(
    "admission,code",
    [
        (False, "attempt_limit"),
        (None, "monitor_failed"),
        (1, "monitor_failed"),
        ("error", "monitor_failed"),
    ],
)
def test_parent_refusal_or_error_never_ack(owned_child, admission, code):
    factory, children, _ = owned_child
    factory()

    def admit(_url):
        if admission == "error":
            raise OSError("PRIVATE_DB_BODY_PATH")
        return admission

    with pytest.raises(s.FetchProcessError) as caught:
        fetch(on_attempt=admit)
    assert caught.value.code == code and children[0].returncode != 0
    assert "PRIVATE_DB_BODY_PATH" not in "".join(traceback.format_exception(caught.value))
    assert caught.value.__context__ is None and caught.value.__cause__ is None


@pytest.mark.parametrize("mode", ["dns_hang", "http_hang"])
def test_real_fetch_dns_and_http_hang_are_killed(owned_child, mode):
    factory, children, _ = owned_child
    factory(mode=mode)
    before = time.monotonic()
    with pytest.raises(s.FetchProcessError, match="^resource_limit$"):
        fetch(wall_seconds=0.6)
    assert time.monotonic() - before < 3 and children[0].returncode != 0


@pytest.mark.parametrize(
    "cause,code",
    [
        ("wall", "resource_limit"),
        ("rss", "resource_limit"),
        ("output", "resource_limit"),
        ("raw", "resource_limit"),
        ("stop", "stopped"),
        ("lease", "lease_lost"),
        ("monitor", "monitor_failed"),
    ],
)
def test_owned_process_killed_by_each_monitor(owned_child, monkeypatch, cause, code):
    factory, children, _ = owned_child
    program = "import time; time.sleep(30)"
    if cause == "output":
        program = "import os,time; os.write(1,b'x'*600000); time.sleep(30)"
    if cause == "raw":
        program = "import os,sys,time; os.ftruncate(int(sys.argv[1]),22000000); time.sleep(30)"
    if cause == "rss":
        monkeypatch.setattr(s, "MAX_RSS", 1024 * 1024)
        program = "import time; blob=bytearray(8*1024*1024); time.sleep(30)"
    if cause == "lease":
        monkeypatch.setattr(s, "LEASE_SECONDS", 0.3)
        monkeypatch.setattr(s, "HEARTBEAT_SECONDS", 10)
    if cause == "monitor":

        def broken(*_args):
            raise OSError("PRIVATE_PS_ERROR")

        monkeypatch.setattr(s, "_sample_rss", broken)
    factory(program)
    event = threading.Event()
    timer = threading.Timer(0.15, event.set) if cause == "stop" else None
    if timer:
        timer.start()
    try:
        with pytest.raises(s.FetchProcessError, match="^" + code + "$"):
            fetch(stop=event, wall_seconds=0.3 if cause == "wall" else 5)
        assert children[0].returncode != 0
    finally:
        if timer:
            timer.join()


@pytest.mark.parametrize(
    "callback,bound,code",
    [
        ("admission", "wall", "resource_limit"),
        ("admission", "lease", "lease_lost"),
        ("heartbeat", "wall", "resource_limit"),
        ("admission", "stop", "stopped"),
    ],
)
def test_watchdog_kills_independently_of_blocked_parent_callback(
    owned_child,
    monkeypatch,
    callback,
    bound,
    code,
):
    factory, children, _ = owned_child
    factory()
    entered, release, stop = threading.Event(), threading.Event(), threading.Event()
    failures, calls = [], []
    if bound == "lease":
        monkeypatch.setattr(s, "LEASE_SECONDS", 0.7)
        monkeypatch.setattr(s, "HEARTBEAT_SECONDS", 10)
    if callback == "heartbeat":
        monkeypatch.setattr(s, "HEARTBEAT_SECONDS", 0.01)

    def block():
        entered.set()
        release.wait(4)
        return True

    def heartbeat():
        calls.append(1)
        return block() if callback == "heartbeat" and len(calls) == 2 else True

    def run():
        try:
            fetch(
                on_attempt=lambda url: block() if callback == "admission" else True,
                heartbeat=heartbeat,
                stop=stop,
                wall_seconds=0.9 if bound == "wall" else 5,
            )
        except s.FetchProcessError as exc:
            failures.append(exc.code)

    parent = threading.Thread(target=run)
    parent.start()
    try:
        assert entered.wait(2)
        if bound == "stop":
            stop.set()
        assert children[0].wait(timeout=2) != 0
        assert parent.is_alive()
    finally:
        release.set()
        parent.join(timeout=3)
    assert not parent.is_alive() and failures == [code]


def good_done(**changes):
    value = dict(
        type="done",
        media_type="text/plain",
        original_uri=URL,
        resolved_uri=URL,
        fetched_at="2026-11-05T00:00:00Z",
        attempts=1,
        redirects=0,
        raw_size=5,
        raw_sha256=hashlib.sha256(b"hello").hexdigest(),
    )
    value.update(changes)
    return value


def fake_success(value=None, *, trailer="", exitcode=0, body=b"hello"):
    value = good_done() if value is None else value
    return (
        "import sys,json,os; json.loads(sys.stdin.readline()); "
        f"print({json.dumps(dict(type='attempt', sequence=1, url=URL))!r},flush=True); "
        "json.loads(sys.stdin.readline()); "
        f"os.write(int(sys.argv[1]),{body!r}); print({json.dumps(value)!r},flush=True); "
        + trailer
        + f"sys.exit({exitcode})"
    )


@pytest.mark.parametrize(
    "change",
    [
        {"raw_size": 4},
        {"raw_size": True},
        {"raw_sha256": "0" * 64},
        {"raw_sha256": []},
        {"media_type": "image/png"},
        {"media_type": []},
        {"attempts": 2},
        {"attempts": True},
        {"redirects": 1},
        {"redirects": True},
        {"original_uri": "https://other.com/"},
        {"resolved_uri": URL + "next"},
        {"fetched_at": "2026-02-31T00:00:00Z"},
        {"fetched_at": "private"},
        {"extra": 1},
    ],
)
def test_parent_revalidates_every_success_field(owned_child, change):
    factory, _, _ = owned_child
    factory(fake_success(good_done(**change)))
    with pytest.raises(s.FetchProcessError, match="^fetch_failed$"):
        fetch()


@pytest.mark.parametrize("sequence", [0, 2, True, "1"])
def test_bad_attempt_sequence_never_calls_admission(owned_child, sequence):
    factory, _, _ = owned_child
    record = json.dumps(dict(type="attempt", sequence=sequence, url=URL))
    factory(f"import time; print({record!r},flush=True); time.sleep(30)")
    with pytest.raises(s.FetchProcessError, match="^fetch_failed$"):
        fetch(on_attempt=lambda _: pytest.fail("admitted"))


@pytest.mark.parametrize(
    "record",
    [
        dict(type="attempt", sequence=1, url="https://other.com/"),
        dict(type="attempt", sequence=1, url="https://EXAMPLE.com/"),
        dict(type="attempt", sequence=1, url=URL + "other"),
        dict(type="attempt", sequence=1, url=URL, extra=1),
    ],
)
def test_invalid_attempt_url_or_shape_never_calls_admission(owned_child, record):
    factory, _, _ = owned_child
    factory(f"import time; print({json.dumps(record)!r},flush=True); time.sleep(30)")
    with pytest.raises(s.FetchProcessError, match="^fetch_failed$"):
        fetch(on_attempt=lambda _: pytest.fail("admitted"))


def test_duplicate_sequence_after_ack_refused(owned_child):
    factory, _, _ = owned_child
    attempt = json.dumps(dict(type="attempt", sequence=1, url=URL))
    factory(
        "import sys,time; sys.stdin.readline(); "
        f"print({attempt!r},flush=True); sys.stdin.readline(); "
        f"print({attempt!r},flush=True); time.sleep(30)"
    )
    calls = []
    with pytest.raises(s.FetchProcessError, match="^fetch_failed$"):
        fetch(on_attempt=lambda url: calls.append(url) or True)
    assert calls == [URL]


@pytest.mark.parametrize(
    "payload,exitcode",
    [
        (b"{}\n", 0),
        (b"[]\n", 0),
        (b"private-body\n", 0),
        (b'{"type":"attempt","sequence":1,"sequence":1,"url":"https://example.com/"}\n', 0),
        (b'{"error":{"code":"private"}}\n', 2),
        (b'{"error":{"code":[]}}\n', 2),
        (b'{"error":{"code":"timeout"}}\n', 0),
        (b'{"error":{"code":"timeout"}}', 2),
        (b'{"error":{"code":"timeout"}}\n{}\n', 2),
    ],
)
def test_malformed_terminal_or_duplicate_json_is_rejected(owned_child, payload, exitcode):
    factory, _, _ = owned_child
    factory(f"import os,sys; os.write(1,{payload!r}); sys.exit({exitcode})")
    with pytest.raises(s.FetchProcessError, match="^fetch_failed$"):
        fetch()


@pytest.mark.parametrize("code", sorted(s.sf._CODES))
def test_static_child_error_codes_roundtrip(owned_child, code):
    factory, _, _ = owned_child
    factory(f"import sys; print({json.dumps({'error': {'code': code}})!r}); sys.exit(2)")
    with pytest.raises(s.FetchProcessError, match="^" + code + "$"):
        fetch()


@pytest.mark.parametrize(
    "state,code",
    [
        ("lease", "lease_lost"),
        ("stop", "stopped"),
        ("error", "monitor_failed"),
        ("bad", "monitor_failed"),
    ],
)
def test_success_requires_final_heartbeat_and_stop_check(owned_child, state, code):
    factory, _, _ = owned_child
    factory(fake_success())
    calls, stop = [], threading.Event()

    def heartbeat():
        calls.append(1)
        if len(calls) == 1:
            return True
        if state == "error":
            raise OSError("private-path")
        if state == "stop":
            stop.set()
        return None if state == "bad" else state != "lease"

    with pytest.raises(s.FetchProcessError, match="^" + code + "$"):
        fetch(heartbeat=heartbeat, stop=stop)
    assert len(calls) == 2


@pytest.mark.parametrize("wall", [0, -1, 61, float("nan"), float("inf"), True, "60"])
def test_invalid_wall_never_starts(monkeypatch, wall):
    monkeypatch.setattr(s, "_start_downloader", lambda *a: pytest.fail("started"))
    with pytest.raises(s.FetchProcessError, match="^resource_limit$"):
        fetch(wall_seconds=wall)


def test_config_is_bounded_before_spawn(monkeypatch):
    monkeypatch.setattr(s, "_start_downloader", lambda *a: pytest.fail("started"))
    with pytest.raises(s.FetchProcessError, match="^resource_limit$"):
        fetch(allowed_hosts=["example.com"] * 3000)


def test_start_downloader_has_minimal_env_and_only_raw_pass_fd(monkeypatch, tmp_path):
    captured = {}
    monkeypatch.setenv("SECRET_SYNTHETIC", "must-not-inherit")

    def spawn(args, **kwargs):
        captured.update(args=args, **kwargs)

    monkeypatch.setattr(s.subprocess, "Popen", spawn)
    with (tmp_path / "raw").open("x+b") as raw:
        s._start_downloader("output", raw, tmp_path)
        assert captured["pass_fds"] == (raw.fileno(),)
        assert captured["args"] == [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "vka_core.source_downloader",
            "--raw-fd",
            str(raw.fileno()),
        ]
    assert captured["env"] == {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    assert captured["start_new_session"] and captured["close_fds"]
    assert captured["stdin"] == subprocess.PIPE and captured["stderr"] == subprocess.DEVNULL


def test_cleanup_attempts_all_resources_and_hides_paths(monkeypatch):
    events = []

    class Broken:
        def close(self):
            events.append("close")
            raise OSError("private-path")

    def reap(*_args, **_kwargs):
        events.append("reap")
        raise s.EncodingError("monitor_failed")

    monkeypatch.setattr(s, "_reap_child", reap)
    monkeypatch.setattr(s.shutil, "rmtree", lambda _: events.append("remove"))
    with pytest.raises(s.FetchProcessError, match="^monitor_failed$"):
        s._cleanup(None, object(), [Broken(), Broken()], "owned")
    assert events == ["reap", "close", "close", "remove"]


def test_error_code_fallback_and_no_logs(owned_child, capsys, caplog):
    factory, _, _ = owned_child
    factory("raise OSError('private-body')")
    with pytest.raises(s.FetchProcessError, match="^fetch_failed$"):
        fetch()
    assert s.FetchProcessError({}).code == s.FetchProcessError("secret").code == "fetch_failed"
    capture = capsys.readouterr()
    assert capture.out == capture.err == caplog.text == ""


def test_full_config_pipe_cannot_block_parent_without_supervision(owned_child):
    factory, children, _ = owned_child
    factory("import time; time.sleep(30)")
    before = time.monotonic()
    with pytest.raises(s.FetchProcessError, match="^resource_limit$"):
        # Near the config ceiling, larger than some platforms' pipe buffers.
        fetch(allowed_hosts=["example.com"] * 2100, wall_seconds=0.4)
    assert time.monotonic() - before < 3 and children[0].returncode != 0


@pytest.mark.parametrize("state,code", [("wall", "resource_limit"), ("lease", "lease_lost")])
def test_watchdog_keeps_final_success_deadline_during_blocked_heartbeat(
    owned_child,
    monkeypatch,
    state,
    code,
):
    factory, children, _ = owned_child
    factory(fake_success())
    entered, release = threading.Event(), threading.Event()
    calls, failures = [], []
    if state == "lease":
        monkeypatch.setattr(s, "LEASE_SECONDS", 0.5)
    monkeypatch.setattr(s, "HEARTBEAT_SECONDS", 10)

    def heartbeat():
        calls.append(1)
        if len(calls) == 2:
            entered.set()
            release.wait(3)
        return True

    def run():
        try:
            fetch(heartbeat=heartbeat, wall_seconds=0.5 if state == "wall" else 5)
        except s.FetchProcessError as exc:
            failures.append(exc.code)

    parent = threading.Thread(target=run)
    parent.start()
    try:
        assert entered.wait(2)
        assert children[0].returncode == 0
        # No live child remains, but watchdog must still latch the bound.
        release.wait(0.65)
    finally:
        release.set()
        parent.join(timeout=3)
    assert not parent.is_alive() and failures == [code]


@pytest.mark.parametrize("size", [0, s.MAX_RAW])
def test_raw_boundary_success_is_fully_rehashed(owned_child, size):
    factory, _, _ = owned_child
    digest = hashlib.sha256(b"x" * size).hexdigest()
    done = good_done(raw_size=size, raw_sha256=digest)
    # Generate bytes inside the child rather than passing 20MiB in argv.
    program = fake_success(done, body=b"")
    program = program.replace(
        "os.write(int(sys.argv[1]),b'');",
        f"os.write(int(sys.argv[1]),b'x'*{size});",
    )
    factory(program)
    result = fetch()
    assert len(result["raw"]) == size and hashlib.sha256(result["raw"]).hexdigest() == digest


def test_pipelined_attempts_are_rejected_before_admission(owned_child):
    factory, _, _ = owned_child
    records = b"".join(s._encode(dict(type="attempt", sequence=n, url=URL)) for n in (1, 2))
    factory(f"import os,time; os.write(1,{records!r}); time.sleep(30)")
    with pytest.raises(s.FetchProcessError, match="^fetch_failed$"):
        fetch(on_attempt=lambda _: pytest.fail("admitted"))


def test_cancel_in_admission_never_sends_go(owned_child):
    factory, children, _ = owned_child
    factory()
    stop = threading.Event()

    def admit(_url):
        stop.set()
        return True

    with pytest.raises(s.FetchProcessError, match="^stopped$"):
        fetch(on_attempt=admit, stop=stop)
    assert children[0].returncode != 0


def test_final_record_cannot_have_trailing_output(owned_child):
    factory, _, _ = owned_child
    factory(fake_success(trailer="print('{}',flush=True); "))
    with pytest.raises(s.FetchProcessError, match="^fetch_failed$"):
        fetch()


def test_cleanup_failure_at_public_boundary_has_no_exception_context(owned_child, monkeypatch):
    factory, _, _ = owned_child
    factory(fake_success())
    original = s._cleanup

    def cleanup(*args):
        original(*args)
        raise OSError("PRIVATE_CLEANUP_PATH")

    monkeypatch.setattr(s, "_cleanup", cleanup)
    with pytest.raises(s.FetchProcessError) as caught:
        fetch()
    # The normal cleanup helper maps its own errors to monitor_failed; an
    # unexpected exception is still sanitized by the public fallback.
    assert caught.value.code == "fetch_failed" and caught.value.__context__ is None
    assert "PRIVATE_CLEANUP_PATH" not in "".join(traceback.format_exception(caught.value))
