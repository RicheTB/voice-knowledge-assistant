"""One extraction per process: bounded raw stdin -> JSON stdout, static stderr.

Run with ``python -I -m vka_core.source_parser --media-type text/html``.
The parent must start with a minimal environment and enforce 60s wall time, RSS,
cancellation and bounded stdout. We clear inherited environment before parsing
and never load .env/settings, credentials, browser data or source paths.

RLIMIT_CPU is additional protection on macOS/Linux; it does not bound IO/wall
time. RLIMIT_AS is deliberately not used: macOS support is unreliable and virtual
address space is not an RSS ceiling. Neither pypdf nor this CLI is a sandbox.
"""

import argparse
import contextlib
import io
import json
import os
import resource
import signal
import sys
import warnings

from vka_core.source_extract import (
    MAX_INPUT_BYTES,
    MEDIA_TYPES,
    SourceExtractionError,
    extract_source,
)

CPU_SECONDS = 60


class _Arguments(argparse.ArgumentParser):
    def error(self, message):
        raise SourceExtractionError("invalid_source")


class _Discard(io.TextIOBase):
    def write(self, value):
        return len(value)


def _cpu_exceeded(signum, frame):
    raise SourceExtractionError("parse_failed")


def _set_cpu_limit():
    old_soft, old_hard = resource.getrlimit(resource.RLIMIT_CPU)

    def bounded(old, wanted):
        return wanted if old == resource.RLIM_INFINITY else min(old, wanted)

    hard = bounded(old_hard, CPU_SECONDS + 1)
    soft = min(bounded(old_soft, CPU_SECONDS), hard)
    resource.setrlimit(resource.RLIMIT_CPU, (soft, hard))
    signal.signal(signal.SIGXCPU, _cpu_exceeded)


def main(argv=None) -> int:
    result = None
    code = None
    try:
        os.environ.clear()
        parser = _Arguments(add_help=False, allow_abbrev=False)
        parser.add_argument("--media-type", required=True, choices=MEDIA_TYPES)
        args = parser.parse_args(argv)
        _set_cpu_limit()
        raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        # Third-party warnings/diagnostics must never become protocol or logs.
        # A discard sink also avoids unbounded diagnostic accumulation in RAM.
        with (
            contextlib.redirect_stdout(_Discard()),
            contextlib.redirect_stderr(_Discard()),
            warnings.catch_warnings(),
        ):
            warnings.simplefilter("ignore")
            result = extract_source(raw, args.media_type)
    except SourceExtractionError as exc:
        code = exc.code
    except Exception:
        code = "parse_failed"
    if code is not None:
        result = {"error": {"code": code}}
    try:
        serialized = json.dumps(result, ensure_ascii=True, separators=(",", ":")) + "\n"
        sys.stdout.write(serialized)
        sys.stdout.flush()
        if code is not None:
            sys.stderr.write(code + "\n")
            sys.stderr.flush()
    except Exception:
        return 2
    return 2 if code is not None else 0


if __name__ == "__main__":
    raise SystemExit(main())
