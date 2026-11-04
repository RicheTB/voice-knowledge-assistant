"""Real tiny supervised children; all model encoding and assets are mocked."""

import hashlib
import json
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from vka_core import embedding_eval, local_encoding, model_assets


@pytest.fixture
def tiny_child(monkeypatch, tmp_path):
    directories, children = [], []
    mkdtemp = local_encoding.tempfile.mkdtemp
    start_child = local_encoding._start_child

    def make_directory(**kwargs):
        directory = mkdtemp(dir=tmp_path, **kwargs)
        directories.append(Path(directory))
        return directory

    def start(command):
        child = start_child(command)
        children.append(child)
        return child

    monkeypatch.setattr(local_encoding.tempfile, "mkdtemp", make_directory)
    monkeypatch.setattr(local_encoding, "_start_child", start)

    def configure(script):
        monkeypatch.setattr(
            local_encoding,
            "_child_command",
            lambda source, output, root, assets: [
                sys.executable,
                "-c",
                script,
                str(source),
                str(output),
            ],
        )

    def check_cleanup():
        assert children, "the test must launch a real subprocess"
        assert all(child.poll() is not None for child in children)
        assert directories and all(not directory.exists() for directory in directories)
        assert not any(thread.name == "vka-encoding-watchdog" for thread in threading.enumerate())

    return SimpleNamespace(
        configure=configure, cleanup=check_cleanup, children=children, directories=directories
    )


SUCCESS = """
import json, os, stat, sys
from pathlib import Path
source, output = map(Path, sys.argv[1:])
if stat.S_IMODE(source.parent.stat().st_mode) != 0o700:
    raise SystemExit(7)
if stat.S_IMODE(source.stat().st_mode) != 0o600:
    raise SystemExit(8)
vectors = []
for i, text in enumerate(json.loads(source.read_text())):
    vector = [0.0] * 1024
    vector[i] = 1.0
    vectors.append(vector)
print('private-text-and-path', file=sys.stderr)
output.write_text(json.dumps(vectors))
"""


def encode(stop=None, heartbeat=lambda: True, **kwargs):
    return local_encoding.encode_vectors(
        ["甲", "乙"],
        Path("unused-model"),
        Path("unused-assets"),
        heartbeat,
        stop if stop is not None else threading.Event(),
        **kwargs,
    )


def test_real_child_order_private_permissions_and_cleanup(tiny_child, capfd):
    tiny_child.configure(SUCCESS)
    caller = threading.get_ident()
    heartbeats = []

    def heartbeat():
        heartbeats.append(threading.get_ident())
        return True

    vectors = encode(heartbeat=heartbeat)
    assert vectors[0][0] == vectors[1][1] == 1.0
    assert vectors[0][1] == 0.0
    assert len(heartbeats) >= 2 and set(heartbeats) == {caller}
    tiny_child.cleanup()
    captured = capfd.readouterr()
    assert "private-text-and-path" not in captured.out + captured.err


def test_real_child_wall_timeout_terminates_and_cleans(tiny_child):
    tiny_child.configure("import time; time.sleep(60)")
    with pytest.raises(local_encoding.EncodingError, match="^resource_limit$"):
        encode(wall_seconds=0.25)
    tiny_child.cleanup()


def test_busy_child_keeps_synchronous_periodic_heartbeats(tiny_child, monkeypatch):
    tiny_child.configure(
        SUCCESS
        + """
import time
until = time.monotonic() + 0.25
while time.monotonic() < until:
    sum(range(1000))
"""
    )
    monkeypatch.setattr(local_encoding, "HEARTBEAT_SECONDS", 0.03)
    monkeypatch.setattr(local_encoding, "POLL_SECONDS", 0.01)
    beats = []
    caller = threading.get_ident()

    def heartbeat():
        beats.append(threading.get_ident())
        return True

    encode(heartbeat=heartbeat)
    assert len(beats) >= 4 and set(beats) == {caller}
    tiny_child.cleanup()
    count = len(beats)
    time.sleep(0.05)
    assert len(beats) == count


@pytest.mark.parametrize("failure", ["wall", "stop", "lease", "rss", "monitor"])
def test_blocked_heartbeat_cannot_disable_child_watchdog(tiny_child, monkeypatch, failure):
    tiny_child.configure("import time; time.sleep(60)")
    monkeypatch.setattr(local_encoding, "HEARTBEAT_SECONDS", 0.03)
    monkeypatch.setattr(local_encoding, "LEASE_SECONDS", 0.2 if failure == "lease" else 30)
    entered, release, stop = threading.Event(), threading.Event(), threading.Event()
    calls = []
    sample = local_encoding._sample_rss

    def observe(*args):
        if entered.is_set():
            if failure == "rss":
                return local_encoding.MAX_RSS_BYTES + 1
            if failure == "monitor":
                raise OSError("private-observation-error")
        return sample(*args)

    monkeypatch.setattr(local_encoding, "_sample_rss", observe)

    def heartbeat():
        calls.append(threading.get_ident())
        if len(calls) == 2:
            entered.set()
            released = release.wait(3)
            assert released
        return True

    def run():
        with pytest.raises(local_encoding.EncodingError) as caught:
            encode(stop=stop, heartbeat=heartbeat, wall_seconds=0.2 if failure == "wall" else 2)
        return caught.value.code, threading.get_ident()

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(run)
        try:
            assert entered.wait(2), "the second synchronous DB callback must actually block"
            if failure == "stop":
                stop.set()
            time.sleep(0.4)
            # Check before unblocking the callback: the child must already be
            # reaped, while encode still waits for the existing DB call to return.
            assert not future.done()
            assert tiny_child.children[0].poll() is not None
        finally:
            release.set()
        code, caller = future.result(timeout=3)
    expected = {
        "wall": "resource_limit",
        "stop": "stopped",
        "lease": "lease_lost",
        "rss": "resource_limit",
        "monitor": "monitor_failed",
    }[failure]
    assert code == expected
    assert len(calls) == 2 and set(calls) == {caller}
    tiny_child.cleanup()


def test_real_child_stop_escalates_to_kill_and_cleans(tiny_child, monkeypatch):
    tiny_child.configure("""
import signal, sys, time
from pathlib import Path
signal.signal(signal.SIGTERM, signal.SIG_IGN)
Path(sys.argv[1]).with_name('ready').touch()
time.sleep(60)
""")
    stop = threading.Event()

    def observe(child, timeout):
        ready = tiny_child.directories[0] / "ready"
        until = time.monotonic() + 3
        while not ready.exists() and time.monotonic() < until:
            time.sleep(0.01)
        assert ready.exists()
        stop.set()
        return 1

    monkeypatch.setattr(local_encoding, "_sample_rss", observe)
    with pytest.raises(local_encoding.EncodingError, match="^stopped$"):
        encode(stop=stop)
    tiny_child.cleanup()
    assert tiny_child.children[0].returncode == -signal.SIGKILL


@pytest.mark.parametrize("failure", ["rss", "monitor", "heartbeat_error", "lease"])
def test_real_child_resource_observation_and_lease_failures(tiny_child, monkeypatch, failure):
    tiny_child.configure("import time; time.sleep(60)")
    monkeypatch.setattr(local_encoding, "HEARTBEAT_SECONDS", 0.01)
    calls = 0

    def heartbeat():
        nonlocal calls
        calls += 1
        if calls > 1 and failure == "heartbeat_error":
            raise OSError("private-DSN-and-text")
        return calls == 1 or failure != "lease"

    if failure == "rss":
        monkeypatch.setattr(
            local_encoding, "_sample_rss", lambda *args: local_encoding.MAX_RSS_BYTES + 1
        )
    elif failure == "monitor":

        def broken(*args):
            raise local_encoding.EncodingError("monitor_failed")

        monkeypatch.setattr(local_encoding, "_sample_rss", broken)
    code = {"rss": "resource_limit", "lease": "lease_lost"}.get(failure, "monitor_failed")
    with pytest.raises(local_encoding.EncodingError, match=f"^{code}$"):
        encode(heartbeat=heartbeat)
    tiny_child.cleanup()


@pytest.mark.parametrize("kind", ["timeout", "malformed", "missing", "oserror"])
def test_actual_monitor_failures_are_static_and_clean(tiny_child, monkeypatch, kind):
    tiny_child.configure("import time; time.sleep(60)")

    def broken(*args, **kwargs):
        if kind == "timeout":
            raise local_encoding.subprocess.TimeoutExpired("private-path", 1)
        if kind == "oserror":
            raise OSError("private-path")
        return SimpleNamespace(returncode=1 if kind == "missing" else 0, stdout="private-text")

    monkeypatch.setattr(local_encoding.subprocess, "run", broken)
    with pytest.raises(local_encoding.EncodingError, match="^monitor_failed$"):
        encode()
    tiny_child.cleanup()


@pytest.mark.parametrize(
    ("bound", "expected"),
    [
        ("wall", "resource_limit"),
        ("stop", "stopped"),
        ("lease", "lease_lost"),
        ("none", "monitor_failed"),
    ],
)
def test_monitor_timeout_rechecks_concurrent_bounds_before_latching(monkeypatch, bound, expected):
    # Drive the precise ps-timeout race with a clock, without depending on
    # scheduler load. _sample_rss must translate the real TimeoutExpired type,
    # and _run/close must preserve the applicable bound rather than override it.
    now, reaped, timeouts = [0.0], [], []
    stop = threading.Event()
    wall_seconds = 0.025 if bound == "wall" else 120
    lease_seconds = 0.025 if bound == "lease" else 30
    monkeypatch.setattr(local_encoding.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(local_encoding, "LEASE_SECONDS", lease_seconds)
    child = SimpleNamespace(pid=123, poll=lambda: None)

    def timeout(*args, **kwargs):
        timeouts.append(kwargs["timeout"])
        now[0] += kwargs["timeout"]  # Observation consumes its entire allowed budget.
        if bound == "stop":
            stop.set()
        raise local_encoding.subprocess.TimeoutExpired(
            "private-observation-path", kwargs["timeout"]
        )

    monkeypatch.setattr(local_encoding.subprocess, "run", timeout)
    monkeypatch.setattr(
        local_encoding,
        "_reap_child",
        lambda process, *, immediate: reaped.append((process, immediate)),
    )
    watchdog = local_encoding._EncodingWatchdog(child, 0, wall_seconds, 0, stop)
    watchdog._run()
    assert timeouts == [min(1.0, wall_seconds, lease_seconds)]
    assert reaped == [(child, True)]
    with pytest.raises(local_encoding.EncodingError, match=f"^{expected}$"):
        watchdog.close()


def test_deadline_covers_child_exit_between_polls(tiny_child, monkeypatch):
    tiny_child.configure(SUCCESS + "\nimport time; time.sleep(0.1)")
    start = local_encoding._start_child

    def already_exited(command):
        child = start(command)
        child.wait(timeout=3)
        return child

    monkeypatch.setattr(local_encoding, "_start_child", already_exited)
    with pytest.raises(local_encoding.EncodingError, match="^resource_limit$"):
        encode(wall_seconds=0.05)
    tiny_child.cleanup()


def test_deadline_covers_result_read(tiny_child, monkeypatch):
    tiny_child.configure(SUCCESS)
    read = local_encoding._bounded_json

    def slow_read(*args):
        value = read(*args)
        time.sleep(0.3)
        return value

    monkeypatch.setattr(local_encoding, "_bounded_json", slow_read)
    with pytest.raises(local_encoding.EncodingError, match="^resource_limit$"):
        encode(wall_seconds=0.25)
    tiny_child.cleanup()


@pytest.mark.parametrize("bad", ["count", "dimension", "nonfinite", "norm", "bool", "size"])
def test_parent_rejects_untrusted_child_results(tiny_child, bad):
    mutation = {
        "count": "vectors.pop()",
        "dimension": "vectors[0].pop()",
        "nonfinite": "vectors[0][0] = float('nan')",
        "norm": "vectors[0][0] = 2.0",
        "bool": "vectors[0][0] = True",
        "size": "vectors = 'x' * (3 * 1024**2)",
    }[bad]
    tiny_child.configure(SUCCESS + "\n" + mutation + "\noutput.write_text(json.dumps(vectors))")
    with pytest.raises(local_encoding.EncodingError, match="^encoding_failed$"):
        encode()
    tiny_child.cleanup()


def test_child_failure_and_launch_failure_do_not_leak(tiny_child, monkeypatch, capfd):
    tiny_child.configure("raise RuntimeError('private-text-and-path')")
    with pytest.raises(local_encoding.EncodingError, match="^encoding_failed$"):
        encode()
    tiny_child.cleanup()

    def broken(command):
        raise OSError("private-text-and-path")

    monkeypatch.setattr(local_encoding, "_start_child", broken)
    with pytest.raises(local_encoding.EncodingError, match="^encoding_failed$"):
        encode()
    assert all(not path.exists() for path in tiny_child.directories)
    captured = capfd.readouterr()
    assert "private-text-and-path" not in captured.out + captured.err


def test_stopped_before_start_does_not_check_assets_or_create_directory(tiny_child):
    stop = threading.Event()
    stop.set()
    with pytest.raises(local_encoding.EncodingError, match="^stopped$"):
        encode(stop=stop)
    assert not tiny_child.children and not tiny_child.directories


def test_oversized_text_rejected_before_launch(tiny_child):
    with pytest.raises(local_encoding.EncodingError, match="^encoding_failed$"):
        local_encoding.encode_vectors(
            ["x" * 257], Path("unused"), Path("unused"), lambda: True, threading.Event()
        )
    assert not tiny_child.children and not tiny_child.directories


def test_child_checks_all_asset_bytes_before_mock_encoder(tmp_path, monkeypatch):
    root = tmp_path / "assets"
    root.mkdir()
    weight = root / "tiny.onnx"
    weight.write_bytes(b"synthetic-model")
    manifest = {
        "repo_id": embedding_eval.REPO,
        "revision": embedding_eval.REVISION,
        "files": [
            {
                "path": weight.name,
                "size": weight.stat().st_size,
                "sha256": hashlib.sha256(weight.read_bytes()).hexdigest(),
            }
        ],
    }
    assets, source, output = tmp_path / "manifest.json", tmp_path / "input.json", tmp_path / "out"
    assets.write_text(json.dumps(manifest))
    source.write_text(json.dumps(["first", "second"]))
    monkeypatch.setattr(
        embedding_eval, "ASSETS_SHA256", hashlib.sha256(assets.read_bytes()).hexdigest()
    )
    events = []
    verify = model_assets.verify_assets

    def verified(*args):
        result = verify(*args)
        events.append("verified")
        return result

    class FakeEncoder:
        def __init__(self, selected_root):
            assert events == ["verified"] and selected_root == root
            events.append("loaded")

        def encode(self, text):
            events.append(text)
            return [1.0] + [0.0] * 1023, 4

    monkeypatch.setattr(model_assets, "verify_assets", verified)
    monkeypatch.setattr(embedding_eval, "BgeM3Encoder", FakeEncoder)
    local_encoding._encode_child(source, output, root, assets)
    assert events == ["verified", "loaded", "first", "second"]
    assert len(json.loads(output.read_text())) == 2
    assert output.stat().st_mode & 0o777 == 0o600
    output.unlink()
    events.clear()
    weight.write_bytes(b"corrupted-model")
    with pytest.raises(ValueError, match="^asset verification failed$"):
        local_encoding._encode_child(source, output, root, assets)
    assert not events and not output.exists()


def test_child_rejects_unpinned_manifest_before_asset_or_model_access(tmp_path, monkeypatch):
    source, assets = tmp_path / "input", tmp_path / "manifest"
    source.write_text('["synthetic"]')
    assets.write_text("{}")

    def forbidden(*args):
        pytest.fail("unrecognized manifests must not reach model or asset access")

    monkeypatch.setattr(model_assets, "verify_assets", forbidden)
    monkeypatch.setattr(embedding_eval, "BgeM3Encoder", forbidden)
    with pytest.raises(local_encoding.EncodingError, match="^encoding_failed$"):
        local_encoding._encode_child(source, tmp_path / "out", tmp_path, assets)


def test_child_main_sanitizes_model_errors(monkeypatch, capsys):
    def fail(*args):
        raise OSError("private-path-and-text")

    monkeypatch.setattr(local_encoding, "_encode_child", fail)
    assert (
        local_encoding.main(
            [
                "--input",
                "unused",
                "--output",
                "unused",
                "--assets",
                "unused",
                "--model-root",
                "unused",
            ]
        )
        == 2
    )
    assert capsys.readouterr().err == "Local encoding failed.\n"


def test_cleanup_failure_is_static(tiny_child, monkeypatch, caplog):
    tiny_child.configure(SUCCESS)
    rmtree = local_encoding.shutil.rmtree

    def fail(path):
        rmtree(path)
        raise OSError("private-path-and-text")

    monkeypatch.setattr(local_encoding.shutil, "rmtree", fail)
    with pytest.raises(local_encoding.EncodingError, match="^monitor_failed$"):
        encode()
    tiny_child.cleanup()
    assert "Encoding temporary cleanup failed." in caplog.text
    assert "private-path-and-text" not in caplog.text


def test_process_group_cleanup_error_still_reaps_owned_child(tiny_child, monkeypatch, caplog):
    tiny_child.configure("import time; time.sleep(60)")

    def broken_group_signal(*args):
        raise OSError("private-path-and-text")

    monkeypatch.setattr(local_encoding.os, "killpg", broken_group_signal)
    with pytest.raises(local_encoding.EncodingError, match="^monitor_failed$"):
        encode(wall_seconds=0.2)
    tiny_child.cleanup()
    assert "Encoding child cleanup failed." in caplog.text
    assert "private-path-and-text" not in caplog.text
