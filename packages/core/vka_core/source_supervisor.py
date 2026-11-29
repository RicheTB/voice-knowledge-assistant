"""Run untrusted source parsing in one owned process with bounded observation.

The watchdog never renews a DB lease. It terminates the parser even while the
caller waits for a synchronous heartbeat; returning still depends on that
caller's timeout. RSS is sampled, not an OS allocation reservation.
"""

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

from vka_core.local_encoding import EncodingError, _poll_child, _reap_child, _sample_rss

MAX_INPUT = 20 * 1024**2
MAX_OUTPUT = 512 * 1024
MAX_TEXT = 65536
MAX_RSS = 512 * 1024**2
MAX_WALL = 60.0
LEASE_SECONDS = 30.0
HEARTBEAT_SECONDS = 5.0
POLL_SECONDS = 0.05
MEDIA = {"text/plain", "text/markdown", "text/html", "application/pdf"}
PARSE_CODES = {
    "invalid_source",
    "unsupported_media",
    "no_text",
    "encrypted_pdf",
    "page_limit",
    "content_limit",
    "parse_failed",
}
CODES = PARSE_CODES | {"resource_limit", "lease_lost", "stopped", "monitor_failed"}


class SourceProcessError(RuntimeError):
    def __init__(self, code="parse_failed"):
        self.code = code if isinstance(code, str) and code in CODES else "parse_failed"
        super().__init__(self.code)


def _json_pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise SourceProcessError()
        value[key] = item
    return value


def _text(value, *, maximum, nonblank=False):
    if not isinstance(value, str) or len(value) > maximum:
        raise SourceProcessError()
    if nonblank and not value.strip():
        raise SourceProcessError()
    if any(
        (unicodedata.category(c) == "Cc" and c not in "\t\n") or 0xD800 <= ord(c) <= 0xDFFF
        for c in value
    ):
        raise SourceProcessError()
    if unicodedata.normalize("NFC", value) != value:
        raise SourceProcessError()
    return value


def _result(raw, code, media_type):
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_json_pairs)
        if code == 2 and isinstance(value, dict) and set(value) == {"error"}:
            error = value["error"]
            if isinstance(error, dict) and set(error) == {"code"} and error["code"] in PARSE_CODES:
                raise SourceProcessError(error["code"])
        if (
            code != 0
            or not isinstance(value, dict)
            or set(value)
            != {
                "text",
                "title",
                "page_count",
                "page_ranges",
                "media_type",
                "parser_version",
            }
        ):
            raise SourceProcessError()
        text = _text(value["text"], maximum=MAX_TEXT, nonblank=True)
        if len(text.encode("utf-8")) > MAX_TEXT:
            raise SourceProcessError()
        _text(value["title"], maximum=200)
        if value["media_type"] != media_type:
            raise SourceProcessError()
        if media_type == "application/pdf":
            if type(value["page_count"]) is not int or not 1 <= value["page_count"] <= 200:
                raise SourceProcessError()
            ranges = value["page_ranges"]
            if not isinstance(ranges, list) or len(ranges) != value["page_count"]:
                raise SourceProcessError()
            previous_end = 0
            for page, item in enumerate(ranges, 1):
                if (
                    not isinstance(item, dict)
                    or set(item) != {"page", "start", "end"}
                    or type(item["page"]) is not int
                    or item["page"] != page
                    or type(item["start"]) is not int
                    or type(item["end"]) is not int
                    or not previous_end <= item["start"] <= item["end"] <= len(text)
                ):
                    raise SourceProcessError()
                previous_end = item["end"]
        elif value["page_count"] is not None or value["page_ranges"] is not None:
            raise SourceProcessError()
        version = value["parser_version"]
        if (
            not isinstance(version, str)
            or not 1 <= len(version) <= 128
            or not all(33 <= ord(c) <= 126 for c in version)
        ):
            raise SourceProcessError()
        return value
    except SourceProcessError:
        raise
    except Exception:
        raise SourceProcessError() from None


class _Watchdog:
    def __init__(self, child, output, deadline, last_heartbeat, stop):
        self.child, self.output, self.deadline = child, output, deadline
        self.last_heartbeat, self.stop = last_heartbeat, stop
        self.failure = None
        self.lock = threading.Lock()
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._run, name="vka-source-watchdog")

    def remaining(self):
        with self.lock:
            failure, renewed_at = self.failure, self.last_heartbeat
        if failure:
            raise SourceProcessError(failure)
        if self.stop.is_set():
            raise SourceProcessError("stopped")
        now = time.monotonic()
        if now >= self.deadline:
            raise SourceProcessError("resource_limit")
        if now - renewed_at >= LEASE_SECONDS:
            raise SourceProcessError("lease_lost")
        if os.fstat(self.output.fileno()).st_size > MAX_OUTPUT:
            raise SourceProcessError("resource_limit")
        return min(self.deadline - now, LEASE_SECONDS - (now - renewed_at))

    def renewed(self, when):
        with self.lock:
            if self.failure:
                raise SourceProcessError(self.failure)
            self.last_heartbeat = when

    def _run(self):
        try:
            while not self.done.is_set():
                remaining = self.remaining()
                if _poll_child(self.child) is not None:
                    return
                rss = _sample_rss(self.child, min(1.0, remaining))
                remaining = self.remaining()
                if rss > MAX_RSS:
                    raise SourceProcessError("resource_limit")
                self.done.wait(min(POLL_SECONDS, remaining))
            return
        except (SourceProcessError, EncodingError) as exc:
            code = exc.code
        except Exception:
            code = "monitor_failed"
        if code == "monitor_failed":
            try:
                self.remaining()
            except SourceProcessError as exc:
                code = exc.code
            except Exception:
                # Monitoring can keep failing. Never let a failed priority
                # recheck bypass the independent failure latch and child reap.
                code = "monitor_failed"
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
            raise SourceProcessError(failure)


def _start_parser(input_file, output_file, media_type, cwd):
    return subprocess.Popen(
        [sys.executable, "-I", "-B", "-m", "vka_core.source_parser", "--media-type", media_type],
        stdin=input_file,
        stdout=output_file,
        stderr=subprocess.DEVNULL,
        cwd=cwd,
        start_new_session=True,
        close_fds=True,
        env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"},
    )


def _cleanup(watchdog, child, files, directory):
    """Attempt every owned cleanup; never expose OS paths or exception text."""
    failure = None
    if watchdog:
        try:
            watchdog.close()
        except SourceProcessError as exc:
            failure = exc.code
        except Exception:
            failure = "monitor_failed"
    if child:
        try:
            _reap_child(child)
        except Exception:
            failure = "monitor_failed"
    for file in files:
        if file:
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
        raise SourceProcessError(failure) from None


def parse_source(raw, media_type, heartbeat, stop, *, wall_seconds=MAX_WALL):
    """Validate the child result again; no inherited model secrets or .env lookup."""
    started = time.monotonic()
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_INPUT:
        raise SourceProcessError("invalid_source")
    if not isinstance(media_type, str) or media_type not in MEDIA:
        raise SourceProcessError("unsupported_media")
    if (
        type(wall_seconds) not in (float, int)
        or not math.isfinite(wall_seconds)
        or not 0 < wall_seconds <= MAX_WALL
    ):
        raise SourceProcessError("invalid_source")
    deadline, last_heartbeat = started + wall_seconds, started
    child = watchdog = directory = None
    input_file = output_file = None

    def guard(renew=False):
        nonlocal last_heartbeat
        if watchdog:
            watchdog.remaining()
        now = time.monotonic()
        if stop.is_set():
            raise SourceProcessError("stopped")
        if now >= deadline:
            raise SourceProcessError("resource_limit")
        if now - last_heartbeat >= LEASE_SECONDS:
            raise SourceProcessError("lease_lost")
        if renew or now - last_heartbeat >= HEARTBEAT_SECONDS:
            try:
                ok = heartbeat()
            except Exception:
                if watchdog:
                    watchdog.remaining()
                raise SourceProcessError("monitor_failed") from None
            if watchdog:
                watchdog.remaining()
            if stop.is_set():
                raise SourceProcessError("stopped")
            if time.monotonic() >= deadline:
                raise SourceProcessError("resource_limit")
            if not ok or time.monotonic() - last_heartbeat >= LEASE_SECONDS:
                raise SourceProcessError("lease_lost")
            last_heartbeat = now
            if watchdog:
                watchdog.renewed(now)

    try:
        guard(True)
        directory = Path(tempfile.mkdtemp(prefix="vka-source-"))
        directory.chmod(0o700)
        input_file = os.fdopen(
            os.open(directory / "input", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600), "w+b"
        )
        output_file = os.fdopen(
            os.open(directory / "output", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600), "w+b"
        )
        input_file.write(raw)
        input_file.flush()
        input_file.seek(0)
        guard()
        child = _start_parser(input_file, output_file, media_type, directory)
        watchdog = _Watchdog(child, output_file, deadline, last_heartbeat, stop)
        watchdog.thread.start()
        while _poll_child(child) is None:
            guard()
            stop.wait(min(POLL_SECONDS, max(0, deadline - time.monotonic())))
        guard()
        output_file.seek(0)
        result = output_file.read(MAX_OUTPUT + 1)
        if len(result) > MAX_OUTPUT:
            raise SourceProcessError("resource_limit")
        result = _result(result, child.returncode, media_type)
        guard(True)
        return result
    except SourceProcessError:
        raise
    except EncodingError as exc:
        raise SourceProcessError(exc.code) from None
    except Exception:
        raise SourceProcessError() from None
    finally:
        _cleanup(watchdog, child, (input_file, output_file), directory)
