"""Opt-in macOS BGE-M3 query encoder. Importing this module starts nothing.

Pass explicit absolute paths to WarmBGE(root, assets).start(), inject the instance
as SearchService's encoder and close it on shutdown. Requires an installed
vka_core and the embedding dependencies in this interpreter's isolated mode.
The caller owns the instance. Only one query may be in flight at a time.
Each new process verifies the manifest and all files. An idle process is
retired after five minutes. The next call pays the cold start within its budget.
"""

from __future__ import annotations

import atexit
import hashlib
import json
import math
import os
import select
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from vka_core import local_encoding as le
from vka_core.local_encoding import EncodingError

_IDLE_SECONDS = 300
_SANDBOX = "(version 1)(allow default)(deny network*)(deny file-write*)"


def _paths(root, assets) -> tuple[Path, Path]:
    # Never resolve paths or silently anchor a relative name to the caller's cwd.
    # verify_assets must see the original components to enforce its symlink checks.
    try:
        paths = Path(root), Path(assets)
        if paths[0] != paths[1] and all(
            p.anchor == "/" and ".." not in p.parts and "\0" not in str(p) for p in paths
        ):
            return paths
    except Exception:
        pass
    raise EncodingError()


def _one(texts):
    if len(le._texts(texts)) != 1 or not texts[0].strip():
        raise EncodingError()
    return texts


def _frame(value, limit):
    data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode() + b"\n"
    if len(data) > limit:
        raise EncodingError()
    return data


def _load_encoder(root, assets):
    # Same trust boundary as local_encoding._encode_child, once per new worker.
    from vka_core.embedding_eval import ASSETS_SHA256, REPO, REVISION, BgeM3Encoder
    from vka_core.model_assets import AssetManifest, verify_assets

    value, raw = le.read_json(assets)
    if hashlib.sha256(raw).hexdigest() != ASSETS_SHA256:
        raise EncodingError()
    manifest = AssetManifest.model_validate(value)
    if manifest.repo_id != REPO or manifest.revision != REVISION:
        raise EncodingError()
    verify_assets(root, manifest)
    return BgeM3Encoder(root)


def _serve(root, assets):
    if sys.platform != "darwin":
        raise EncodingError()
    import resource

    from vka_core.embedding_eval import rss_bytes

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    encoder = _load_encoder(*_paths(root, assets))
    while True:
        # The parent handles idle expiry. EOF also releases the model on parent death.
        if rss_bytes() > le.MAX_RSS_BYTES:
            raise EncodingError("resource_limit")
        if not select.select([sys.stdin], [], [], le.POLL_SECONDS)[0]:
            continue
        data = sys.stdin.buffer.readline(le.MAX_INPUT_BYTES + 1)
        if not data:
            return
        if len(data) > le.MAX_INPUT_BYTES or not data.endswith(b"\n"):
            raise EncodingError()
        request = json.loads(data)
        if not isinstance(request, list) or len(request) != 2:
            raise EncodingError()
        sequence, texts = request
        if type(sequence) is not int or sequence < 1:
            raise EncodingError()
        vectors = le._vectors([encoder.encode(_one(texts)[0])[0]], 1)
        sys.stdout.buffer.write(_frame([sequence, rss_bytes(), vectors], le.MAX_OUTPUT_BYTES))
        sys.stdout.buffer.flush()
        del data, request, texts, vectors


def _spawn(root, assets):
    if sys.platform != "darwin" or not os.path.isabs(sys.executable):
        raise EncodingError()
    # No shell, inherited credentials, cwd imports, model downloads or writable files.
    return subprocess.Popen(
        [
            "/usr/bin/sandbox-exec",
            "-p",
            _SANDBOX,
            sys.executable,
            "-I",
            "-B",
            "-m",
            "vka_core.warm_bge",
            "--child",
            *map(str, _paths(root, assets)),
        ],
        cwd="/",
        env={
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "TOKENIZERS_PARALLELISM": "false",
            "OPENBLAS_NUM_THREADS": "1",
            "PATH": "/usr/bin:/bin",
            "LC_CTYPE": "UTF-8",
        },
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
        start_new_session=True,
        close_fds=True,
    )


class _Stop:
    def __init__(self, closed, stop):
        self.closed, self.stop = closed, stop

    def is_set(self):
        try:
            return self.closed.is_set() or self.stop.is_set()
        except Exception:
            raise EncodingError("monitor_failed") from None


def _transfer(child, request, guard):
    # Never block on a partial frame, even when a child stops mid-write.
    reader, writer = child.stdout.fileno(), child.stdin.fileno()
    os.set_blocking(reader, False)
    os.set_blocking(writer, False)
    result = bytearray()
    while True:
        timeout = guard()
        try:
            if request:
                if select.select([], [writer], [], timeout)[1]:
                    sent = os.write(writer, request)
                    if not sent:
                        raise EncodingError()
                    request = request[sent:]
                continue
            if not select.select([reader], [], [], timeout)[0]:
                continue
            part = os.read(reader, 65536)
        except BlockingIOError:
            continue
        if not part or len(result) + len(part) > le.MAX_OUTPUT_BYTES:
            raise EncodingError()
        result.extend(part)
        if b"\n" in part:
            if not result.endswith(b"\n") or result.count(b"\n") != 1:
                raise EncodingError()
            return json.loads(result)


class WarmBGE:
    """Revalidate after idle exit. Never replay a failed or partially sent request."""

    def __init__(self, root: Path, assets: Path):
        self._paths = _paths(root, assets)
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._busy = False
        self._child = None
        self._timer = None
        self._sequence = 0
        self.peak_rss = 0

    def _discard(self):
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        child, self._child = self._child, None
        if child is not None:
            atexit.unregister(self.close)
            try:
                with closing(child.stdin), closing(child.stdout):
                    le._reap_child(child, immediate=True)
            except Exception:
                raise EncodingError("monitor_failed") from None

    def _expire(self):
        with self._lock:
            # A cancelled timer may have begun waiting for the lock before cancel().
            if self._timer is threading.current_thread():
                self._discard()

    def close(self) -> None:
        """Permanently stop. During a call, its watchdog and caller own cleanup.

        Never wait for a synchronous heartbeat here: it may itself call close().
        """
        with self._lock:
            self._closed.set()
            if not self._busy:
                self._discard()

    def start(self) -> WarmBGE:
        self(["预热"], *self._paths, lambda: True, threading.Event())
        return self

    def __call__(
        self,
        texts: list[str],
        model_root: Path,
        assets: Path,
        heartbeat: Callable[[], bool],
        stop: threading.Event,
        *,
        wall_seconds: float = le.MAX_WALL_SECONDS,
    ) -> list[list[float]]:
        started = time.monotonic()
        if (
            sys.platform != "darwin"
            or type(wall_seconds) not in (int, float)
            or not 0 < wall_seconds <= le.MAX_WALL_SECONDS
            or not math.isfinite(wall_seconds)
            or _paths(model_root, assets) != self._paths
        ):
            raise EncodingError()
        texts = _one(texts)
        if not callable(heartbeat) or not callable(getattr(stop, "is_set", None)):
            raise EncodingError("monitor_failed")
        cancel = _Stop(self._closed, stop)
        with self._lock:
            if self._closed.is_set():
                raise EncodingError("stopped")
            if self._busy:
                raise EncodingError("resource_limit")
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._busy = True

        try:
            if cancel.is_set():
                raise EncodingError("stopped")
            self._sequence += 1
            request = _frame([self._sequence, texts], le.MAX_INPUT_BYTES)
            if self._child is not None and le._poll_child(self._child) is not None:
                self._discard()
            if time.monotonic() - started >= wall_seconds:
                raise EncodingError("resource_limit")
            if self._child is None:
                self._child = _spawn(*self._paths)
                atexit.register(self.close)
            vectors = self._exchange(request, heartbeat, cancel, started, wall_seconds)
            if cancel.is_set():
                raise EncodingError("stopped")
            with self._lock:
                if self._closed.is_set():
                    raise EncodingError("stopped")
                self._timer = threading.Timer(_IDLE_SECONDS, self._expire)
                self._timer.daemon = True
                self._timer.start()
                if time.monotonic() - started >= wall_seconds:
                    raise EncodingError("resource_limit")
                self._busy = False
            return vectors
        except BaseException as exc:
            with self._lock:
                self._busy = False
                self._discard()
            if isinstance(exc, EncodingError) or not isinstance(exc, Exception):
                raise
            raise EncodingError() from None

    def _exchange(self, request, heartbeat, stop, started, wall):
        child = self._child
        last = started
        watch = le._EncodingWatchdog(child, started, wall, last, stop)

        def guard(force=False):
            nonlocal last
            watch.check()
            watch._remaining()
            now = time.monotonic()
            if force or now - last >= le.HEARTBEAT_SECONDS:
                try:
                    renewed = heartbeat()
                except Exception:
                    raise EncodingError("monitor_failed") from None
                watch.check()
                watch._remaining()
                if not renewed:
                    raise EncodingError("lease_lost")
                watch.renewed(now)
                last = now
            return min(le.POLL_SECONDS, watch._remaining())

        try:
            watch.start()
            guard(True)
            result = _transfer(child, request, guard)
            guard()
            if not isinstance(result, list) or len(result) != 3:
                raise EncodingError()
            sequence, peak, vectors = result
            if type(sequence) is not int or sequence != self._sequence:
                raise EncodingError()
            if type(peak) is not int or peak <= 0:
                raise EncodingError("monitor_failed")
            self.peak_rss = max(self.peak_rss, peak)
            if peak > le.MAX_RSS_BYTES:
                raise EncodingError("resource_limit")
            vectors = le._vectors(vectors, 1)
            guard(True)
        finally:
            watch.close()
        watch._remaining()
        return vectors


if __name__ == "__main__":
    try:
        if not sys.flags.isolated or len(sys.argv) != 4 or sys.argv[1] != "--child":
            raise EncodingError()
        _serve(*sys.argv[2:])
    except BaseException:
        sys.exit(2)
