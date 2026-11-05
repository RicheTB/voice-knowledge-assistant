"""Private, bounded fetch worker; no database, secrets or application config.

stdin: one config (url, allowed_hosts, absolute monotonic deadline), then exactly
one {type: go|refuse, sequence: N} per flushed stdout attempt. No ACK means no
HTTP. stdout: attempt records followed by one done record or static error/exit2.
Raw bytes go only to the parent's preopened regular file, and only on success.
This process boundary is supervision, not an OS security sandbox.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import stat
import sys
import time

from vka_core import source_fetch as sf

MAX_CONFIG = 32 * 1024
MAX_OUTPUT = 512 * 1024
MAX_RAW = 20 * 1024**2


def _pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError
        value[key] = item
    return value


def _constant(_value):
    raise ValueError


def _decode(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant)


def _encode(value):
    return (
        json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":")) + "\n"
    ).encode()


def _line(stream, maximum):
    raw = stream.readline(maximum + 1)
    if not raw.endswith(b"\n") or len(raw) > maximum:
        raise ValueError
    return _decode(raw)


def _config(value):
    if not isinstance(value, dict) or set(value) != {"url", "allowed_hosts", "deadline"}:
        raise ValueError
    deadline = value["deadline"]
    if type(deadline) not in (int, float) or not math.isfinite(deadline):
        raise ValueError
    if not 0 < deadline - time.monotonic() <= 60:
        raise sf.FetchError("timeout")
    sf._canonical(value["url"])
    hosts = value["allowed_hosts"]
    if not isinstance(hosts, list) or not hosts:
        raise sf.FetchError("host_denied")
    for host in hosts:
        if not isinstance(host, str) or len(host) > 253 or sf._host(host) != host:
            raise sf.FetchError("host_denied")
    return value


def _run(input_stream, output_stream, raw_fd):
    total = 0

    def emit(value):
        nonlocal total
        raw = _encode(value)
        total += len(raw)
        if len(raw) > MAX_CONFIG or total > MAX_OUTPUT:
            raise sf.FetchError()
        output_stream.write(raw)
        output_stream.flush()

    try:
        info = os.fstat(raw_fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size != 0:
            raise ValueError
        config = _config(_line(input_stream, MAX_CONFIG))
        sequence = 0

        def admit(url):
            nonlocal sequence
            sequence += 1
            if sequence > 20:
                raise sf.FetchError("attempt_limit")
            emit({"type": "attempt", "sequence": sequence, "url": url})
            ack = _line(input_stream, MAX_CONFIG)
            if (
                not isinstance(ack, dict)
                or set(ack) != {"type", "sequence"}
                or type(ack["sequence"]) is not int
                or ack["sequence"] != sequence
                or ack["type"] not in ("go", "refuse")
            ):
                raise ValueError
            return ack["type"] == "go"

        result = sf.fetch_source(
            config["url"],
            allowed_hosts=config["allowed_hosts"],
            deadline=config["deadline"],
            on_attempt=admit,
            stop=lambda: False,
        )
        raw = result.pop("raw")
        if not isinstance(raw, bytes) or len(raw) > MAX_RAW:
            raise sf.FetchError("byte_limit")
        if time.monotonic() >= config["deadline"]:
            raise sf.FetchError("timeout")
        view = memoryview(raw)
        while view:
            written = os.write(raw_fd, view[:65536])
            if written <= 0:
                raise ValueError
            view = view[written:]
        emit(
            dict(
                type="done", **result, raw_size=len(raw), raw_sha256=hashlib.sha256(raw).hexdigest()
            )
        )
        return 0
    except sf.FetchError as exc:
        code = sf.FetchError(exc.code).code
    except Exception:
        code = "fetch_failed"
    # Never serialize exception text, URL or body on an error path.
    try:
        emit({"error": {"code": code}})
    except Exception:
        pass
    return 2


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) == 2 and args[0] == "--raw-fd" and args[1].isascii() and args[1].isdecimal():
        try:
            raw_fd = int(args[1])
            # Limits are defense in depth, never substitutes for parent's RSS
            # sampling or wall clock; RLIMIT_AS is not a portable RSS limit.
            import resource

            resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_RAW, MAX_RAW))
            resource.setrlimit(resource.RLIMIT_CPU, (60, 61))
            return _run(sys.stdin.buffer, sys.stdout.buffer, raw_fd)
        except Exception:
            pass
    sys.stdout.buffer.write(_encode({"error": {"code": "fetch_failed"}}))
    sys.stdout.buffer.flush()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
