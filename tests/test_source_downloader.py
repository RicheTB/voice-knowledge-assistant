"""Trusted offline transport fixtures used inside real isolated workers."""

import json
import os
import select
import socket
import subprocess
import sys
import time
from email.message import Message
from pathlib import Path

import pytest
from vka_core import source_downloader as d
from vka_core import source_fetch as sf

URL = "https://example.com/"


def install_transport(mode="ok"):
    """Executed by run_path only in a test-owned child; never a production flag."""

    def resolver(*_args):
        if mode == "dns_hang":
            time.sleep(30)
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("8.8.8.8", 443))]

    class Response:
        def __init__(self, redirect):
            self.status = 302 if redirect else 200
            self.redirect, self.sent = redirect, False
            self.headers = Message()
            if redirect:
                self.headers["Location"] = "/next"
            else:
                self.headers["Content-Type"] = "text/plain"
                self.headers["Content-Length"] = "5"

        def read1(self, _maximum):
            if self.sent:
                return b""
            self.sent = True
            return b"hello"

        def close(self):
            pass

    class Connection:
        def __init__(self, *_args):
            self.target = None

        def request(self, method, target, headers):
            # This marks the actual HTTP boundary, strictly after ACK.
            assert method == "GET"
            self.target = target
            if mode == "http_hang":
                time.sleep(30)

        def getresponse(self):
            return Response(mode == "redirect" and self.target == "/")

        def close(self):
            pass

    sf._resolver, sf._connection_factory = resolver, Connection


def worker_program(mode="ok"):
    return (
        "import runpy,sys; "
        f"ns=runpy.run_path({str(Path(__file__).resolve())!r}); "
        f"ns['install_transport']({mode!r}); "
        "from vka_core.source_downloader import main; "
        "sys.exit(main(['--raw-fd',sys.argv[1]]))"
    )


@pytest.fixture
def worker(tmp_path):
    children = []

    def start(mode="ok", config=None):
        raw = open(tmp_path / f"raw{len(children)}", "x+b")
        os.fchmod(raw.fileno(), 0o600)
        child = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", worker_program(mode), str(raw.fileno())],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            pass_fds=(raw.fileno(),),
            cwd=tmp_path,
            start_new_session=True,
            env={"PATH": "/usr/bin:/bin"},
        )
        children.append((child, raw))
        if config is None:
            config = d._encode(
                dict(url=URL, allowed_hosts=["example.com"], deadline=time.monotonic() + 5)
            )
        child.stdin.write(config)
        child.stdin.flush()
        return child, raw

    yield start
    for child, raw in children:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=2)
        for stream in (child.stdin, child.stdout, child.stderr, raw):
            stream.close()


def read_record(child):
    assert select.select([child.stdout], [], [], 3)[0]
    return json.loads(child.stdout.readline(d.MAX_CONFIG + 1))


def ack(child, sequence, kind="go"):
    child.stdin.write(d._encode(dict(type=kind, sequence=sequence)))
    child.stdin.flush()


def test_real_worker_waits_for_ack_before_http_and_raw_write(worker):
    child, raw = worker()
    assert read_record(child) == dict(type="attempt", sequence=1, url=URL)
    assert not select.select([child.stdout], [], [], 0.15)[0]
    assert child.poll() is None and os.fstat(raw.fileno()).st_size == 0
    ack(child, 1)
    done = read_record(child)
    assert done["type"] == "done" and done["raw_size"] == 5
    assert set(done) == {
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
    assert child.wait(timeout=2) == 0
    assert os.pread(raw.fileno(), 6, 0) == b"hello"
    assert child.stderr.read() == b""


def test_each_real_redirect_requires_another_ack(worker):
    child, raw = worker("redirect")
    assert read_record(child)["sequence"] == 1
    ack(child, 1)
    assert read_record(child) == dict(type="attempt", sequence=2, url=URL + "next")
    assert os.fstat(raw.fileno()).st_size == 0
    assert not select.select([child.stdout], [], [], 0.1)[0]
    ack(child, 2)
    done = read_record(child)
    assert (done["attempts"], done["redirects"], done["resolved_uri"]) == (2, 1, URL + "next")
    assert child.wait(timeout=2) == 0


@pytest.mark.parametrize(
    "payload,code",
    [
        (b'{"type":"refuse","sequence":1}\n', "attempt_limit"),
        (b'{"type":"go","sequence":2}\n', "fetch_failed"),
        (b'{"type":"go","sequence":true}\n', "fetch_failed"),
        (b'{"type":"go","sequence":1,"extra":1}\n', "fetch_failed"),
        (b'{"type":"go","sequence":1,"sequence":1}\n', "fetch_failed"),
        (b'{"type":"go","sequence":NaN}\n', "fetch_failed"),
        (b"x" * (d.MAX_CONFIG + 1), "fetch_failed"),
    ],
)
def test_invalid_refused_ack_never_writes_raw(worker, payload, code):
    child, raw = worker()
    assert read_record(child)["type"] == "attempt"
    child.stdin.write(payload)
    child.stdin.flush()
    assert read_record(child) == {"error": {"code": code}}
    assert child.wait(timeout=2) == 2
    assert os.fstat(raw.fileno()).st_size == 0
    assert child.stderr.read() == b""


@pytest.mark.parametrize(
    "config",
    [
        b"{}\n",
        b"[]\n",
        b'{"url":1,"url":2}\n',
        b"\xff\n",
        b"x" * (d.MAX_CONFIG + 1),
    ],
)
def test_bounded_strict_config_errors_are_static(worker, config):
    child, raw = worker(config=config)
    assert read_record(child) == {"error": {"code": "fetch_failed"}}
    assert child.wait(timeout=2) == 2
    assert os.fstat(raw.fileno()).st_size == 0 and child.stderr.read() == b""


def test_eof_during_ack_is_terminal(worker):
    child, raw = worker()
    assert read_record(child)["type"] == "attempt"
    child.stdin.close()
    assert read_record(child) == {"error": {"code": "fetch_failed"}}
    assert child.wait(timeout=2) == 2
    assert os.fstat(raw.fileno()).st_size == 0


def test_production_entry_can_reject_without_any_network(tmp_path):
    raw = tmp_path / "raw"
    with raw.open("x+b") as stream:
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-m",
                "vka_core.source_downloader",
                "--raw-fd",
                str(stream.fileno()),
            ],
            input=b"{}\n",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            pass_fds=(stream.fileno(),),
            timeout=3,
            cwd=tmp_path,
            env={"PATH": "/usr/bin:/bin"},
        )
    assert result.returncode == 2 and result.stderr == b""
    assert json.loads(result.stdout) == {"error": {"code": "fetch_failed"}}
