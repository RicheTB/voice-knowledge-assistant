"""Supervise bounded local BGE-M3 encoding; never download or log input data.

The parent owns synchronous lease renewal and its private temporary directory.
Cleanup covers normal Python unwinding, including stop signals handled by Worker;
SIGKILL or a host crash can leave temporary files for manual removal.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

from vka_core.retrieval_eval import read_json

MAX_RSS_BYTES = 4 * 1024**3
MAX_WALL_SECONDS = 120
HEARTBEAT_SECONDS = 5
LEASE_SECONDS = 30
POLL_SECONDS = 0.1
MAX_INPUT_BYTES = 128 * 1024
MAX_OUTPUT_BYTES = 2 * 1024**2
DIMENSION = 1024
_CODES = frozenset({"encoding_failed", "resource_limit", "lease_lost", "stopped", "monitor_failed"})
_LOGGER = logging.getLogger(__name__)


class EncodingError(RuntimeError):
    """Only a static public code crosses the encoding boundary."""

    def __init__(self, code: str = "encoding_failed"):
        self.code = code if code in _CODES else "encoding_failed"
        super().__init__(self.code)


def _texts(value: object) -> list[str]:
    if not isinstance(value, list) or not 1 <= len(value) <= 64:
        raise EncodingError()
    for text in value:
        if (
            not isinstance(text, str)
            or not 1 <= len(text) <= 256
            or any(char == "\0" or 0xD800 <= ord(char) <= 0xDFFF for char in text)
        ):
            raise EncodingError()
    return value


def _vectors(value: object, count: int) -> list[list[float]]:
    if not isinstance(value, list) or len(value) != count:
        raise EncodingError()
    result = []
    for vector in value:
        if (
            not isinstance(vector, list)
            or len(vector) != DIMENSION
            or any(type(x) not in (float, int) for x in vector)
        ):
            raise EncodingError()
        converted = [float(x) for x in vector]
        if not all(math.isfinite(x) for x in converted) or abs(math.hypot(*converted) - 1) > 1e-5:
            raise EncodingError()
        result.append(converted)
    return result


def _bounded_json(path: Path, limit: int):
    # read_json additionally rejects final symlinks, FIFOs and duplicate keys and
    # caps its own read at 10 MiB even if a file changes after this precheck.
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
        raise EncodingError()
    value, raw = read_json(path)
    if len(raw) > limit:
        raise EncodingError()
    return value


def _private_json(path: Path, value: object, limit: int) -> None:
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(raw) > limit:
        raise EncodingError()
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(raw)


def _child_command(input_path: Path, output_path: Path, root: Path, assets: Path) -> list[str]:
    return [
        sys.executable,
        "-m",
        "vka_core.local_encoding",
        "--input",
        str(input_path),
        "--output",
        str(output_path),
        "--model-root",
        str(root),
        "--assets",
        str(assets),
    ]


def _start_child(command: list[str]) -> subprocess.Popen:
    env = dict(
        os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false"
    )
    return subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=env,
    )


def _poll_child(child: subprocess.Popen) -> int | None:
    try:
        return child.poll()
    except Exception:
        raise EncodingError("monitor_failed") from None


def _sample_rss(child: subprocess.Popen, timeout: float) -> int:
    try:
        sample = subprocess.run(
            ["/bin/ps", "-o", "rss=", "-p", str(child.pid)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=timeout,
            check=False,
        )
        if sample.returncode != 0 or not sample.stdout.strip():
            # ps can race normal exit. Only an already reaped child is exempt.
            if _poll_child(child) is not None:
                return 0
            raise EncodingError("monitor_failed")
        rss = int(sample.stdout.strip()) * 1024
        if rss < 0:
            raise EncodingError("monitor_failed")
        return rss
    except EncodingError:
        raise
    except Exception:
        raise EncodingError("monitor_failed") from None


def _reap_child(child: subprocess.Popen, *, immediate: bool = False) -> None:
    try:
        if child.poll() is None:
            try:
                os.killpg(child.pid, signal.SIGKILL if immediate else signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                child.wait(timeout=1)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait(timeout=2)
        else:
            child.wait(timeout=2)
    except Exception:
        # Still try the owned process directly if process-group observation or
        # signalling failed. Neither failure details nor command paths escape.
        try:
            child.kill()
            child.wait(timeout=2)
        except Exception:
            pass
        _LOGGER.error("Encoding child cleanup failed.")
        raise EncodingError("monitor_failed") from None


class _EncodingWatchdog:
    """Bounded observation only: this thread never calls the database/heartbeat."""

    def __init__(self, child, started, wall_seconds, last_heartbeat, stop):
        self.child = child
        self.started = started
        self.wall_seconds = wall_seconds
        self.stop = stop
        self._last_heartbeat = last_heartbeat
        self._failure = None
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._run, name="vka-encoding-watchdog")

    def start(self) -> None:
        try:
            self._thread.start()
        except Exception:
            raise EncodingError("monitor_failed") from None

    def check(self) -> None:
        with self._lock:
            failure = self._failure
        if failure is not None:
            raise EncodingError(failure)

    def renewed(self, called_at: float) -> None:
        with self._lock:
            # A late heartbeat must never resurrect an already stopped child.
            if self._failure is not None:
                raise EncodingError(self._failure)
            self._last_heartbeat = called_at

    def _remaining(self) -> float:
        now = time.monotonic()
        with self._lock:
            lease_remaining = LEASE_SECONDS - (now - self._last_heartbeat)
        if self.stop.is_set():
            raise EncodingError("stopped")
        wall_remaining = self.wall_seconds - (now - self.started)
        if wall_remaining <= 0:
            raise EncodingError("resource_limit")
        if lease_remaining <= 0:
            raise EncodingError("lease_lost")
        return min(wall_remaining, lease_remaining)

    def _run(self) -> None:
        try:
            while not self._done.is_set():
                remaining = self._remaining()
                if _poll_child(self.child) is not None:
                    return
                # ps itself is bounded independently of the synchronous DB call.
                rss = _sample_rss(self.child, min(1.0, remaining))
                remaining = self._remaining()
                if rss > MAX_RSS_BYTES:
                    raise EncodingError("resource_limit")
                self._done.wait(min(POLL_SECONDS, remaining))
            return
        except EncodingError as exc:
            code = exc.code
        except Exception:
            code = "monitor_failed"
        if code == "monitor_failed":
            # ps may exhaust exactly the remaining wall/lease budget, or stop
            # may arrive while it runs. Recheck those bounds at observation
            # failure before latching a monitor code that close() would later
            # raise over the caller's correctly detected deadline/stop error.
            try:
                self._remaining()
            except EncodingError as exc:
                code = exc.code
        with self._lock:
            self._failure = code
        try:
            # Once a bound is violated, do not spend another grace period with
            # a live encoder while the caller may still be waiting on the DB.
            _reap_child(self.child, immediate=True)
        except EncodingError:
            with self._lock:
                self._failure = "monitor_failed"

    def close(self) -> None:
        self._done.set()
        if self._thread.ident is not None:
            # All watchdog IO has explicit timeouts. Join before returning or
            # removing files, including when the synchronous heartbeat failed.
            self._thread.join()
        self.check()


def encode_vectors(
    texts: list[str],
    model_root: Path,
    assets: Path,
    heartbeat: Callable[[], bool],
    stop: threading.Event,
    wall_seconds: float = MAX_WALL_SECONDS,
) -> list[list[float]]:
    """Encode in input order, with no background heartbeat or surviving child.

    RSS is sampled externally; the 4 GiB ceiling is an observed limit rather
    than an OS allocation reservation. The wall budget includes input/result IO.
    A watchdog kills the child even if a synchronous heartbeat blocks; returning
    from that heartbeat still depends on the repository's existing DB timeout.
    """
    started = time.monotonic()
    child = None
    watchdog = None
    directory = None
    last_heartbeat = started

    def guard(force_heartbeat: bool = False) -> None:
        nonlocal last_heartbeat
        if watchdog is not None:
            watchdog.check()
        now = time.monotonic()
        if stop.is_set():
            raise EncodingError("stopped")
        if now - started >= wall_seconds:
            raise EncodingError("resource_limit")
        if now - last_heartbeat >= LEASE_SECONDS:
            raise EncodingError("lease_lost")
        if force_heartbeat or now - last_heartbeat >= HEARTBEAT_SECONDS:
            try:
                renewed = heartbeat()
            except Exception:
                if watchdog is not None:
                    watchdog.check()
                raise EncodingError("monitor_failed") from None
            if watchdog is not None:
                watchdog.check()
            finished = time.monotonic()
            if stop.is_set():
                raise EncodingError("stopped")
            if finished - started >= wall_seconds:
                raise EncodingError("resource_limit")
            if not renewed or finished - last_heartbeat >= LEASE_SECONDS:
                raise EncodingError("lease_lost")
            # Start of the call is conservative about time spent returning from DB.
            last_heartbeat = now
            if watchdog is not None:
                watchdog.renewed(now)

    try:
        if (
            type(wall_seconds) not in (int, float)
            or not math.isfinite(wall_seconds)
            or not 0 < wall_seconds <= MAX_WALL_SECONDS
        ):
            raise EncodingError()
        texts = _texts(texts)
        guard(force_heartbeat=True)
        directory = Path(tempfile.mkdtemp(prefix="vka-encoding-"))
        directory.chmod(0o700)
        input_path, output_path = directory / "input.json", directory / "output.json"
        _private_json(input_path, texts, MAX_INPUT_BYTES)
        guard()
        child = _start_child(
            _child_command(
                input_path, output_path, Path(model_root).absolute(), Path(assets).absolute()
            )
        )
        watchdog = _EncodingWatchdog(child, started, wall_seconds, last_heartbeat, stop)
        watchdog.start()
        while True:
            guard()
            if _poll_child(child) is not None:
                break
            remaining = wall_seconds - (time.monotonic() - started)
            if remaining <= 0:
                raise EncodingError("resource_limit")
            stop.wait(min(POLL_SECONDS, max(0, wall_seconds - (time.monotonic() - started))))
        # Enforce limits even when exit races polling or result parsing takes time.
        guard()
        if child.returncode != 0:
            raise EncodingError()
        vectors = _vectors(_bounded_json(output_path, MAX_OUTPUT_BYTES), len(texts))
        guard(force_heartbeat=True)
        return vectors
    except EncodingError:
        raise
    except Exception:
        raise EncodingError() from None
    finally:
        try:
            try:
                if watchdog is not None:
                    watchdog.close()
            finally:
                if child is not None:
                    _reap_child(child)
        finally:
            if directory is not None:
                try:
                    shutil.rmtree(directory)
                except Exception:
                    _LOGGER.error("Encoding temporary cleanup failed.")
                    raise EncodingError("monitor_failed") from None


def _encode_child(input_path: Path, output_path: Path, root: Path, assets: Path) -> None:
    # Optional embedding packages are only imported inside BgeM3Encoder, after
    # the pinned official manifest and every asset have passed verification.
    from vka_core.embedding_eval import ASSETS_SHA256, REPO, REVISION, BgeM3Encoder
    from vka_core.model_assets import AssetManifest, verify_assets

    texts = _texts(_bounded_json(input_path, MAX_INPUT_BYTES))
    value, raw = read_json(assets)
    if hashlib.sha256(raw).hexdigest() != ASSETS_SHA256:
        raise EncodingError()
    manifest = AssetManifest.model_validate(value)
    if manifest.repo_id != REPO or manifest.revision != REVISION:
        raise EncodingError()
    verify_assets(root, manifest)
    encoder = BgeM3Encoder(root)
    vectors = _vectors([encoder.encode(text)[0] for text in texts], len(texts))
    _private_json(output_path, vectors, MAX_OUTPUT_BYTES)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Private local encoding child; no downloads")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model-root", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        _encode_child(args.input, args.output, args.model_root, args.assets)
    except Exception:
        print("Local encoding failed.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
