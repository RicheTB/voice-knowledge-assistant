"""Supervise one fetch; every HTTP requires durable parent admission first.

The watchdog has no DB callbacks. It can kill a child during a blocked callback,
but returning to the caller still depends on that callback's own DB timeout.
RSS and file sizes are sampled; this is not an OS sandbox or allocation quota.
The caller enforces the aggregate run's 600-second/20-attempt durable budget.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import select
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

from vka_core import source_fetch as sf
from vka_core.local_encoding import EncodingError, _poll_child, _reap_child, _sample_rss
from vka_core.source_downloader import MAX_CONFIG, MAX_OUTPUT, MAX_RAW, _decode, _encode

MAX_RSS = 512 * 1024**2
MAX_WALL = 60.0
LEASE_SECONDS = 30.0
HEARTBEAT_SECONDS = 5.0
POLL_SECONDS = 0.05
CODES = sf._CODES | {"resource_limit", "lease_lost", "stopped", "monitor_failed"}


class FetchProcessError(RuntimeError):
    def __init__(self, code="fetch_failed"):
        self.code = code if isinstance(code, str) and code in CODES else "fetch_failed"
        super().__init__(self.code)


class _Watchdog:
    def __init__(self, child, output, raw, deadline, renewed_at, stop):
        self.child, self.output, self.raw = child, output, raw
        self.deadline, self.renewed_at, self.stop = deadline, renewed_at, stop
        self.failure = None
        self.lock = threading.Lock()
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._run, name="vka-fetch-watchdog")

    def remaining(self):
        with self.lock:
            failure, renewed_at = self.failure, self.renewed_at
        if failure:
            raise FetchProcessError(failure)
        if self.stop.is_set():
            raise FetchProcessError("stopped")
        now = time.monotonic()
        if now >= self.deadline:
            raise FetchProcessError("resource_limit")
        if now - renewed_at >= LEASE_SECONDS:
            raise FetchProcessError("lease_lost")
        for file, maximum in ((self.output, MAX_OUTPUT), (self.raw, MAX_RAW)):
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise FetchProcessError("monitor_failed")
            if info.st_size > maximum:
                raise FetchProcessError("resource_limit")
        return min(self.deadline - now, LEASE_SECONDS - (now - renewed_at))

    def renewed(self, when):
        with self.lock:
            if self.failure:
                raise FetchProcessError(self.failure)
            self.renewed_at = when

    def _run(self):
        try:
            while not self.done.is_set():
                remaining = self.remaining()
                # Keep watching after exit too: final validation/heartbeat may
                # block, and a late lease renewal must never revive success.
                if _poll_child(self.child) is None:
                    rss = _sample_rss(self.child, min(0.2, remaining))
                    remaining = self.remaining()
                    if rss > MAX_RSS:
                        raise FetchProcessError("resource_limit")
                self.done.wait(min(POLL_SECONDS, remaining))
            return
        except (FetchProcessError, EncodingError) as exc:
            code = exc.code
        except Exception:
            code = "monitor_failed"
        if code == "monitor_failed":
            try:
                self.remaining()
            except FetchProcessError as exc:
                code = exc.code
            except Exception:
                pass
        with self.lock:
            self.failure = code
        try:
            _reap_child(self.child, immediate=True)
        except Exception:
            with self.lock:
                self.failure = "monitor_failed"

    def close(self):
        self.done.set()
        if self.thread.ident is not None:
            self.thread.join()
        with self.lock:
            failure = self.failure
        if failure:
            raise FetchProcessError(failure)


def _start_downloader(output, raw, cwd):
    return subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "vka_core.source_downloader",
            "--raw-fd",
            str(raw.fileno()),
        ],
        stdin=subprocess.PIPE,
        stdout=output,
        stderr=subprocess.DEVNULL,
        cwd=cwd,
        start_new_session=True,
        close_fds=True,
        pass_fds=(raw.fileno(),),
        env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"},
    )


def _cleanup(watchdog, child, files, directory):
    failure = None
    if watchdog:
        try:
            watchdog.close()
        except FetchProcessError as exc:
            failure = exc.code
        except Exception:
            failure = "monitor_failed"
    if child:
        try:
            _reap_child(child, immediate=True)
        except Exception:
            failure = "monitor_failed"
    for file in files:
        if file is not None:
            try:
                file.close()
            except Exception:
                failure = "monitor_failed"
    if directory:
        try:
            shutil.rmtree(directory)
        except Exception:
            failure = "monitor_failed"
    if failure:
        raise FetchProcessError(failure)


def _prepare(url, allowed_hosts, deadline):
    original, host, _ = sf._canonical(url)
    if isinstance(allowed_hosts, (str, bytes)):
        raise FetchProcessError("host_denied")
    hosts, size = [], 0
    try:
        for value in allowed_hosts:
            if not isinstance(value, str) or len(value) > 253:
                raise FetchProcessError("host_denied")
            item = sf._host(value)
            hosts.append(item)
            size += len(item) + 3
            if size > MAX_CONFIG:
                raise FetchProcessError("resource_limit")
    except FetchProcessError:
        raise
    except Exception:
        raise FetchProcessError("host_denied") from None
    if host not in hosts:
        raise FetchProcessError("host_denied")
    config = _encode(dict(url=original, allowed_hosts=hosts, deadline=deadline))
    if len(config) > MAX_CONFIG:
        raise FetchProcessError("resource_limit")
    return original, frozenset(hosts), config


def _send(child, data, guard):
    view = memoryview(data)
    while view:
        guard()
        if _poll_child(child) is not None:
            raise FetchProcessError()
        try:
            count = os.write(child.stdin.fileno(), view)
        except BlockingIOError:
            select.select([], [child.stdin.fileno()], [], POLL_SECONDS)
            continue
        if count <= 0:
            raise FetchProcessError()
        view = view[count:]


def _result(value, raw_file, original, admitted):
    fields = {
        "type",
        "media_type",
        "original_uri",
        "resolved_uri",
        "fetched_at",
        "attempts",
        "redirects",
        "raw_size",
        "raw_sha256",
    }
    if not isinstance(value, dict) or set(value) != fields or value["type"] != "done":
        raise FetchProcessError()
    if (
        type(value["attempts"]) is not int
        or value["attempts"] != len(admitted)
        or not 1 <= value["attempts"] <= 20
        or type(value["redirects"]) is not int
        or value["redirects"] != value["attempts"] - 1
        or not 0 <= value["redirects"] <= 5
        or value["original_uri"] != original
        or value["resolved_uri"] != admitted[-1]
        or not isinstance(value["media_type"], str)
        or value["media_type"] not in sf._MEDIA
        or type(value["raw_size"]) is not int
        or not 0 <= value["raw_size"] <= MAX_RAW
        or not isinstance(value["raw_sha256"], str)
        or not re.fullmatch(r"[0-9a-f]{64}", value["raw_sha256"])
    ):
        raise FetchProcessError()
    stamp = value["fetched_at"]
    if not isinstance(stamp, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", stamp, flags=re.ASCII
    ):
        raise FetchProcessError()
    datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    info = os.fstat(raw_file.fileno())
    if not stat.S_ISREG(info.st_mode) or info.st_size != value["raw_size"]:
        raise FetchProcessError()
    raw = os.pread(raw_file.fileno(), MAX_RAW + 1, 0)
    if len(raw) != value["raw_size"] or hashlib.sha256(raw).hexdigest() != value["raw_sha256"]:
        raise FetchProcessError()
    return {
        "raw": raw,
        **{
            key: value[key]
            for key in (
                "media_type",
                "original_uri",
                "resolved_uri",
                "fetched_at",
                "attempts",
                "redirects",
            )
        },
    }


def _fetch_supervised(url, *, allowed_hosts, on_attempt, heartbeat, stop, wall_seconds):
    started = time.monotonic()
    if (
        type(wall_seconds) not in (float, int)
        or not math.isfinite(wall_seconds)
        or not 0 < wall_seconds <= MAX_WALL
    ):
        raise FetchProcessError("resource_limit")
    if not callable(on_attempt) or not callable(heartbeat) or not isinstance(stop, threading.Event):
        raise FetchProcessError("monitor_failed")
    deadline, last_heartbeat = started + wall_seconds, started
    original, hosts, config = _prepare(url, allowed_hosts, deadline)
    child = watchdog = directory = output = raw_file = None

    def guard(renew=False):
        nonlocal last_heartbeat

        def check():
            if watchdog:
                watchdog.remaining()
            if stop.is_set():
                raise FetchProcessError("stopped")
            now = time.monotonic()
            if now >= deadline:
                raise FetchProcessError("resource_limit")
            if now - last_heartbeat >= LEASE_SECONDS:
                raise FetchProcessError("lease_lost")
            return now

        now = check()
        if renew or now - last_heartbeat >= HEARTBEAT_SECONDS:
            try:
                ok = heartbeat()
            except Exception:
                check()
                raise FetchProcessError("monitor_failed") from None
            check()
            if type(ok) is not bool:
                raise FetchProcessError("monitor_failed")
            if not ok:
                raise FetchProcessError("lease_lost")
            last_heartbeat = now  # callback's start; late renewals never buy extra time
            if watchdog:
                watchdog.renewed(now)

    try:
        guard(True)
        directory = Path(tempfile.mkdtemp(prefix="vka-fetch-"))
        directory.chmod(0o700)
        output = os.fdopen(
            os.open(directory / "control", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600),
            "w+b",
            buffering=0,
        )
        raw_file = os.fdopen(
            os.open(directory / "raw", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600),
            "w+b",
            buffering=0,
        )
        guard()
        child = _start_downloader(output, raw_file, directory)
        watchdog = _Watchdog(child, output, raw_file, deadline, last_heartbeat, stop)
        watchdog.thread.start()
        os.set_blocking(child.stdin.fileno(), False)
        _send(child, config, guard)
        offset, pending, admitted, terminal = 0, b"", [], None
        while True:
            guard()
            exited = _poll_child(child) is not None
            size = os.fstat(output.fileno()).st_size
            if size < offset:
                raise FetchProcessError()
            chunk = os.pread(output.fileno(), MAX_OUTPUT + 1 - offset, offset)
            offset += len(chunk)
            pending += chunk
            if offset > MAX_OUTPUT:
                raise FetchProcessError("resource_limit")
            while b"\n" in pending:
                line, pending = pending.split(b"\n", 1)
                if len(line) + 1 > MAX_CONFIG:
                    raise FetchProcessError("resource_limit")
                value = _decode(line)
                if terminal is not None or not isinstance(value, dict):
                    raise FetchProcessError()
                if value.get("type") == "attempt":
                    seq, url = value.get("sequence"), value.get("url")
                    if (
                        set(value) != {"type", "sequence", "url"}
                        or type(seq) is not int
                        or seq != len(admitted) + 1
                        or seq > 20
                        or pending
                    ):
                        raise FetchProcessError()
                    canonical, host, _ = sf._canonical(url)
                    if canonical != url or host not in hosts or (seq == 1 and url != original):
                        raise FetchProcessError()
                    guard()
                    try:
                        ok = on_attempt(url)
                    except Exception:
                        guard()
                        raise FetchProcessError("monitor_failed") from None
                    guard()  # includes renewal if due; never ACK a stale/blocked admission
                    if type(ok) is not bool:
                        raise FetchProcessError("monitor_failed")
                    if not ok:
                        # Refusal is terminal. Killing the waiting worker is
                        # safer than waiting for an untrusted refusal response.
                        raise FetchProcessError("attempt_limit")
                    if os.fstat(output.fileno()).st_size != offset:
                        raise FetchProcessError()  # pipelining before ACK
                    _send(child, _encode({"type": "go", "sequence": seq}), guard)
                    admitted.append(url)
                else:
                    terminal = value
            if len(pending) > MAX_CONFIG:
                raise FetchProcessError("resource_limit")
            if exited:
                if pending or terminal is None:
                    raise FetchProcessError()
                break
            stop.wait(min(POLL_SECONDS, max(0, deadline - time.monotonic())))
        guard()
        if child.returncode == 2 and set(terminal) == {"error"}:
            error = terminal["error"]
            if (
                isinstance(error, dict)
                and set(error) == {"code"}
                and isinstance(error["code"], str)
                and error["code"] in sf._CODES
            ):
                raise FetchProcessError(error["code"])
        if child.returncode != 0:
            raise FetchProcessError()
        result = _result(terminal, raw_file, original, admitted)
        guard(True)
        return result
    finally:
        _cleanup(watchdog, child, (child.stdin if child else None, output, raw_file), directory)


def fetch_supervised(
    url,
    *,
    allowed_hosts,
    on_attempt,
    heartbeat,
    stop,
    wall_seconds=60.0,
):
    """Return source_fetch's exact seven fields, or a sanitized static code.

    on_attempt is synchronous in the parent and must durably count before True.
    False is attempt_limit; any exception/non-bool is monitor_failed. Admission
    may consume budget without sending HTTP: never refund/retry unknown work.
    """
    try:
        return _fetch_supervised(
            url,
            allowed_hosts=allowed_hosts,
            on_attempt=on_attempt,
            heartbeat=heartbeat,
            stop=stop,
            wall_seconds=wall_seconds,
        )
    except (FetchProcessError, EncodingError, sf.FetchError) as exc:
        code = FetchProcessError(exc.code).code
    except Exception:
        code = "fetch_failed"
    # Raise outside handlers so exception context cannot retain DB/OS secrets.
    raise FetchProcessError(code)
