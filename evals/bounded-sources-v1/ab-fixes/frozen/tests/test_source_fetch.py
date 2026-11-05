"""Synthetic DNS/TLS/HTTP tests. No real socket, DNS, server or external data."""

from __future__ import annotations

import io
import socket
import ssl
import time
import traceback
from datetime import datetime

import pytest
from vka_core import source_fetch as sf

PUBLIC = "93.184.216.34"
V6 = "2001:4860:4860::8888"
URL = "https://example.com/article?chosen=yes"


def answer(ip=PUBLIC):
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    return (family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, 443))


def wire(body=b"hello", *, status=200, headers=None):
    fields = [("Content-Type", "text/plain"), ("Connection", "close")]
    if headers is not None:
        names = {name.lower() for name, _value in headers}
        fields = [(name, value) for name, value in fields if name.lower() not in names]
        fields.extend(headers)
    return (
        f"HTTP/1.1 {status} synthetic\r\n".encode()
        + b"".join(f"{name}: {value}\r\n".encode() for name, value in fields)
        + b"\r\n"
        + body
    )


class WireSocket:
    """Numeric TCP, TLS and HTTP wire stand-in, exercising real http.client."""

    def __init__(self, raw, network):
        self.raw = io.BytesIO(raw)
        self.network = network
        self.closed = False
        self.timeouts = []
        self.sent = bytearray()
        self.target = None
        self.sni = None

    def step(self, stage):
        self.network.events.append(stage)
        self.network.hook(stage, self)

    def settimeout(self, value):
        assert value > 0
        self.timeouts.append(value)

    def connect(self, target):
        self.target = target
        self.step("connect")

    def do_handshake(self):
        self.step("handshake")

    def send(self, view):
        assert not self.closed
        self.step("send")
        amount = min(len(view), self.network.send_quantum)
        self.sent.extend(view[:amount])
        return amount

    def recv_into(self, buffer):
        assert not self.closed
        self.step("read")
        data = self.raw.read(min(len(buffer), self.network.read_quantum))
        buffer[: len(data)] = data
        return len(data)

    def close(self):
        self.closed = True


class Network:
    def __init__(self, monkeypatch):
        self.wires = [wire()]
        self.answers = [answer()]
        self.resolutions = []
        self.sockets = []
        self.admitted = []
        self.events = []
        self.contexts = []
        self.hook = lambda *_: None
        self.send_quantum = 1 << 20
        self.read_quantum = 1 << 20
        self.context_factory = sf._tls_context
        monkeypatch.setattr(sf, "_resolver", self.resolve)
        monkeypatch.setattr(sf.socket, "socket", self.socket)
        monkeypatch.setattr(sf, "_tls_context", self.context)
        # A second resolution via a generic client's connect would be a bug.
        monkeypatch.setattr(sf.socket, "getaddrinfo", self.forbid_dns)

    @staticmethod
    def forbid_dns(*_args, **_kwargs):
        pytest.fail("unvalidated second DNS lookup")

    def resolve(self, *args):
        self.events.append("dns")
        self.resolutions.append(args)
        self.hook("dns", None)
        return list(self.answers)

    def socket(self, family, socktype, proto):
        self.events.append("factory")
        assert family in (socket.AF_INET, socket.AF_INET6)
        assert (socktype, proto) == (socket.SOCK_STREAM, socket.IPPROTO_TCP)
        sock = WireSocket(self.wires[len(self.sockets)], self)
        self.sockets.append(sock)
        return sock

    def context(self):
        context = self.context_factory()
        assert context.check_hostname is True
        assert context.verify_mode == ssl.CERT_REQUIRED
        self.contexts.append(context)

        def wrap(sock, *, server_hostname, do_handshake_on_connect):
            assert do_handshake_on_connect is False
            sock.sni = server_hostname
            sock.step("wrap")
            return sock

        context.wrap_socket = wrap
        return context

    def admit(self, url):
        self.events.append("admit")
        self.admitted.append(url)

    def fetch(self, url=URL, **kwargs):
        options = dict(
            allowed_hosts={"example.com"},
            deadline=time.monotonic() + 30,
            on_attempt=self.admit,
            stop=lambda: False,
        )
        options.update(kwargs)
        return sf.fetch_source(url, **options)


@pytest.fixture
def net(monkeypatch):
    return Network(monkeypatch)


def fails(net, code, *args, **kwargs):
    with pytest.raises(sf.FetchError) as caught:
        net.fetch(*args, **kwargs)
    assert caught.value.code == code
    assert str(caught.value) == code
    assert caught.value.args == (code,)
    assert caught.value.__context__ is None
    assert all(sock.closed for sock in net.sockets)
    return caught.value


def test_success_exact_schema_canonical_query_headers_and_tls_pin(net, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://secret-user:secret-password@127.0.0.1:9999")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9999")
    monkeypatch.setenv("SSLKEYLOGFILE", "/unusable/private/keylog")
    # Do not let the stdlib context read SSLKEYLOGFILE either (see production).
    net.wires = [wire(b"\x00raw\xff", headers=[("Content-Type", "Text/HTML; charset=UTF-8")])]
    result = net.fetch("HTTPS://EXAMPLE.COM/资料?chosen=中文&x=%20")
    canonical = "https://example.com/%E8%B5%84%E6%96%99?chosen=%E4%B8%AD%E6%96%87&x=%20"
    assert set(result) == {
        "raw",
        "media_type",
        "original_uri",
        "resolved_uri",
        "fetched_at",
        "attempts",
        "redirects",
    }
    assert result["raw"] == b"\x00raw\xff"
    assert result["media_type"] == "text/html"
    assert result["original_uri"] == result["resolved_uri"] == canonical
    assert (result["attempts"], result["redirects"]) == (1, 0)
    assert datetime.fromisoformat(result["fetched_at"].replace("Z", "+00:00")).utcoffset().days == 0
    assert net.admitted == [canonical]
    assert net.resolutions == [
        ("example.com", 443, socket.AF_UNSPEC, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    ]
    sock = net.sockets[0]
    assert sock.target == (PUBLIC, 443)
    assert sock.sni == "example.com"
    assert sock.closed
    request = bytes(sock.sent).decode("ascii")
    assert request.startswith("GET /%E8%B5%84%E6%96%99?chosen=")
    assert "Host: example.com\r\n" in request
    assert "Accept-Encoding: identity\r\n" in request
    assert "Connection: close\r\n" in request
    assert "Cookie:" not in request and "Authorization:" not in request
    assert "secret" not in request and "Proxy" not in request
    assert net.events.index("dns") < net.events.index("admit") < net.events.index("connect")


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "ftp://example.com",
        "//example.com/",
        "https:example.com",
        "https://example.com:443/",
        "https://example.com:80/",
        "https://example.com:/",
        "https://u:p@example.com/",
        "https://u@example.com/",
        "https://example.com/#fragment",
        "https://example.com/#",
        "https://127.0.0.1/",
        "https://[::1]/",
        "https://[::1",
        "https://2130706433/",
        "https://127.1/",
        "https://localhost/",
        "https://foo.localhost/",
        "https://example.com\\@evil.com/",
        "https://example.com/\r\nx",
        "\nhttps://example.com/",
        "https://example.com/a b",
        "https://example.com/%xx",
        "https://example.com/%",
        "https://%65xample.com/",
        "https://example.com./",
        "https://*.example.com/",
        "https://-example.com/",
        "https://example..com/",
        "https://xn--.com/",
        "https://example.com/\ud800",
        "https://example.com/\u0085",
        "",
        None,
        "https://example.com/" + "x" * 2048,
        "https://example.com/" + "中" * 700,
    ],
)
def test_invalid_urls_never_resolve_or_connect(net, url):
    fails(net, "invalid_url", url)
    assert not net.resolutions and not net.sockets and not net.admitted


def test_idna_exact_allowlist(net):
    result = net.fetch("https://例子.中国/a", allowed_hosts={"例子.中国"})
    assert result["resolved_uri"] == "https://xn--fsqu00a.xn--fiqs8s/a"
    assert net.sockets[0].sni == "xn--fsqu00a.xn--fiqs8s"


@pytest.mark.parametrize(
    "url,hosts",
    [
        ("https://sub.example.com/", {"example.com"}),
        (URL, set()),
        (URL, {"other.com"}),
        (URL, "example.com"),
        (URL, {"*.example.com"}),
        (URL, {"https://example.com"}),
        (URL, {"example.com:443"}),
        (URL, {None}),
        (URL, None),
    ],
)
def test_host_denied_has_zero_dns_connections_admissions(net, url, hosts):
    fails(net, "host_denied", url, allowed_hosts=hosts)
    assert net.events == []


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "240.0.0.1",
        "255.255.255.255",
        "192.0.2.1",
        "198.51.100.1",
        "203.0.113.1",
        "198.18.0.1",
        "192.0.0.8",
        "192.88.99.1",
        "::",
        "::1",
        "fe80::1",
        "fc00::1",
        "ff0e::1",
        "2001:db8::1",
        "::ffff:8.8.8.8",
        "::ffff:127.0.0.1",
        "2002:0808:0808::1",
        "2001::1",
        "64:ff9b::808:808",
        "fe80::1%en0",
    ],
)
@pytest.mark.parametrize("mixed", [False, True])
def test_every_dns_address_checked_before_any_connection(net, ip, mixed):
    net.answers = ([answer()] if mixed else []) + [answer(ip)]
    fails(net, "address_denied")
    assert not net.sockets and not net.admitted


def test_public_v4_v6_answers_are_accepted_and_only_one_attempt(net):
    net.answers = [answer(V6), answer(PUBLIC)]
    assert net.fetch()["attempts"] == 1
    assert net.sockets[0].target == (V6, 443, 0, 0)


def test_empty_dns_refused(net):
    net.answers = []
    fails(net, "address_denied")
    assert not net.sockets


def test_rebinding_after_validation_does_not_resolve_again(net):
    def hook(stage, _sock):
        if stage == "connect":
            net.answers = [answer("127.0.0.1")]

    net.hook = hook
    assert net.fetch()["raw"] == b"hello"
    assert len(net.resolutions) == 1
    assert net.sockets[0].target == (PUBLIC, 443)


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirect_reauthorizes_reresolves_counts_and_keeps_no_cookies(net, status):
    net.wires = [
        wire(status=status, headers=[("Location", "/next?explicit=1"), ("Set-Cookie", "secret=1")]),
        wire(b"final", headers=[("Content-Length", "5")]),
    ]
    result = net.fetch()
    assert result["original_uri"] == URL
    assert result["resolved_uri"] == "https://example.com/next?explicit=1"
    assert (result["attempts"], result["redirects"]) == (2, 1)
    assert net.admitted == [URL, result["resolved_uri"]]
    assert len(net.resolutions) == len(net.sockets) == 2
    assert all(sock.closed for sock in net.sockets)
    assert all(b"Cookie:" not in sock.sent for sock in net.sockets)


def test_cross_host_redirect_denied_without_second_resolution_or_connection(net):
    net.wires = [wire(status=302, headers=[("Location", "https://other.com/private")])]
    fails(net, "host_denied")
    assert len(net.resolutions) == len(net.sockets) == len(net.admitted) == 1


def test_cross_host_explicit_allowlist_still_requires_fresh_dns_admission_sni(net):
    net.wires = [wire(status=302, headers=[("Location", "https://other.com/a")]), wire()]
    result = net.fetch(allowed_hosts={"example.com", "other.com"})
    assert result["resolved_uri"] == "https://other.com/a"
    assert net.resolutions[1][0] == net.sockets[1].sni == "other.com"
    assert net.admitted == [URL, "https://other.com/a"]


def test_redirect_rebinding_same_host_refused(net):
    net.wires = [wire(status=302, headers=[("Location", "/next")])]

    def hook(stage, _sock):
        if stage == "connect":
            net.answers = [answer(), answer("10.0.0.1")]

    net.hook = hook
    fails(net, "address_denied")
    assert len(net.resolutions) == 2
    assert len(net.sockets) == len(net.admitted) == 1


@pytest.mark.parametrize(
    "location",
    [
        "http://example.com/a",
        "https://other.com:443/a",
        "https://u:p@example.com/a",
        "/a#fragment",
        "//localhost/a",
        "/\\evil.com/a",
        "/a\x00b",
        "",
        "/" + "a" * 2048,
    ],
)
def test_invalid_redirect_is_not_requested(net, location):
    net.wires = [wire(status=302, headers=[("Location", location)])]
    fails(net, "invalid_url")
    assert len(net.sockets) == len(net.admitted) == 1


@pytest.mark.parametrize("limit,count", [(0, 1), (1, 2), (5, 6)])
def test_redirect_limit_including_cycle_has_no_extra_attempt(net, limit, count):
    net.wires = [wire(status=302, headers=[("Location", "/again")])] * count
    fails(net, "redirect_limit", redirect_limit=limit)
    assert len(net.sockets) == len(net.admitted) == count


@pytest.mark.parametrize("limit", [0, 1, 2, 20])
def test_attempt_limit_counts_each_redirect_not_only_original(net, limit):
    net.wires = [wire(status=302, headers=[("Location", "/again")])] * limit
    if limit <= 2:
        fails(net, "attempt_limit", attempt_limit=limit, redirect_limit=5)
        assert len(net.resolutions) == len(net.sockets) == len(net.admitted) == limit
    else:
        # Max redirects (5) is deliberately stricter than the 20-request ceiling.
        fails(net, "redirect_limit", attempt_limit=limit)
        assert len(net.sockets) == 6


def test_exact_attempt_and_redirect_bounds_can_succeed(net):
    net.wires = [wire(status=302, headers=[("Location", "/next")]), wire()]
    result = net.fetch(attempt_limit=2, redirect_limit=1)
    assert (result["attempts"], result["redirects"]) == (2, 1)


@pytest.mark.parametrize("kind", ["scope", "budget", "false", "exception"])
def test_admission_denial_causes_zero_connection(net, kind):
    def deny(_url):
        if kind == "scope":
            raise sf.FetchError("host_denied")
        if kind == "budget":
            raise sf.FetchError("attempt_limit")
        if kind == "exception":
            raise RuntimeError("private URL and body")
        return False

    code = {
        "scope": "host_denied",
        "budget": "attempt_limit",
        "false": "attempt_limit",
        "exception": "fetch_failed",
    }[kind]
    fails(net, code, on_attempt=deny)
    assert not net.sockets


def test_redirect_admission_denial_causes_no_second_connection(net):
    net.wires = [wire(status=302, headers=[("Location", "/next")])]

    def admit(url):
        if net.admitted:
            raise sf.FetchError("cancelled")
        net.admitted.append(url)

    fails(net, "cancelled", on_attempt=admit)
    assert len(net.sockets) == len(net.admitted) == 1


@pytest.mark.parametrize("media", ["text/html", "text/plain", "text/markdown", "application/pdf"])
def test_supported_media_return_raw_bytes_without_decoding(net, media):
    net.wires = [wire(b"\xff\x00", headers=[("Content-Type", media)])]
    result = net.fetch()
    assert result["raw"] == b"\xff\x00" and result["media_type"] == media


@pytest.mark.parametrize(
    "headers",
    [
        [("Content-Type", "application/json")],
        [("Content-Type", "")],
        [("Content-Type", "image/png")],
        [("Content-Encoding", "gzip")],
        [("Content-Encoding", "br")],
        [("Content-Encoding", "identity, gzip")],
        [("Content-Encoding", "")],
    ],
)
def test_unknown_media_and_nonidentity_encoding_refused(net, headers):
    net.wires = [wire(b"private body", headers=headers)]
    fails(net, "unsupported_media")


def test_missing_media_refused(net):
    net.wires = [b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\nprivate body"]
    fails(net, "unsupported_media")


@pytest.mark.parametrize(
    "body,length,limit,code",
    [
        (b"12345", None, 4, "byte_limit"),
        (b"12345", "5", 4, "byte_limit"),
        (b"", "99999999999999999999999999", 4, "byte_limit"),
        (b"12345", "2", 4, "byte_limit"),
        (b"123", "2", 4, "fetch_failed"),
        (b"12", "3", 4, "fetch_failed"),
        (b"1", "0", 4, "fetch_failed"),
        (b"", "-1", 4, "fetch_failed"),
        (b"", "+1", 4, "fetch_failed"),
        (b"", "1, 1", 4, "fetch_failed"),
        (b"", "", 4, "fetch_failed"),
        (b"x", None, 0, "byte_limit"),
    ],
)
def test_actual_and_declared_lengths_fail_closed(net, body, length, limit, code):
    net.wires = [wire(body, headers=[] if length is None else [("Content-Length", length)])]
    fails(net, code, max_bytes=limit)


@pytest.mark.parametrize(
    "body,length,limit",
    [
        (b"1234", None, 4),
        (b"1234", "4", 4),
        (b"1234", "0004", 4),
        (b"", "0", 0),
        (b"", None, 0),
        (b"x" * 65537, "65537", 65537),
    ],
)
def test_byte_bound_accepts_exact_length_and_empty_response(net, body, length, limit):
    net.wires = [wire(body, headers=[] if length is None else [("Content-Length", length)])]
    assert net.fetch(max_bytes=limit)["raw"] == body


def test_actual_reader_never_requests_unbounded_body_allocation(net, monkeypatch):
    amounts = []
    original = sf.http.client.HTTPResponse.read1

    def read1(response, amount):
        amounts.append(amount)
        return original(response, amount)

    monkeypatch.setattr(sf.http.client.HTTPResponse, "read1", read1)
    net.wires = [wire(b"x" * 100000)]
    fails(net, "byte_limit", max_bytes=17)
    assert amounts == [18]


@pytest.mark.parametrize(
    "body,limit,expected",
    [
        (b"2\r\nhe\r\n3\r\nllo\r\n0\r\n\r\n", 5, b"hello"),
        (b"2\r\nhe\r\n3\r\nllo\r\n0\r\n\r\n", 4, "byte_limit"),
        (b"ffffffffff\r\nabc", 4, "fetch_failed"),
        (b"invalid\r\n", 4, "fetch_failed"),
        (b"3\r\nab", 4, "fetch_failed"),
    ],
)
def test_chunked_actual_bytes_and_malformed_framing(net, body, limit, expected):
    net.wires = [wire(body, headers=[("Transfer-Encoding", "chunked")])]
    if isinstance(expected, bytes):
        assert net.fetch(max_bytes=limit)["raw"] == expected
    else:
        fails(net, expected, max_bytes=limit)


@pytest.mark.parametrize(
    "transfer", ["chunked", "chunked ", "CHUNKED  ", "chunked\t", " chunked \t"]
)
@pytest.mark.parametrize("quantum", [1, 1 << 20])
def test_chunked_header_ows_decodes_wire_not_transfer_frames(net, transfer, quantum):
    net.read_quantum = quantum
    net.wires = [wire(b"5\r\nhello\r\n0\r\n\r\n", headers=[("Transfer-Encoding", transfer)])]
    assert net.fetch(max_bytes=5)["raw"] == b"hello"
    assert all(sock.closed for sock in net.sockets)


@pytest.mark.parametrize(
    "body",
    [
        b"5\r\nhelloXX0\r\n\r\n",  # never discard unverified separators
        b"5\r\nhello\r\n0\r\n",  # EOF does not terminate trailers
        b"+5\r\nhello\r\n0\r\n\r\n",
        b"-5\r\nhello\r\n0\r\n\r\n",
        b"0x5\r\nhello\r\n0\r\n\r\n",
        b"5_0\r\nhello\r\n0\r\n\r\n",
        b" 5\r\nhello\r\n0\r\n\r\n",
        b"5\nhello\r\n0\r\n\r\n",
        b"5\r\nhello\r\n",  # no terminal zero chunk
        b"5\r\nhello\r\n0\r\nX-Fixture: yes\r\n",
        b"5\r\nhello\r\n0\r\ninvalid-trailer\r\n\r\n",
        b"5\r\nhello\r\n0\r\nX-Fixture: bad\x00value\r\n\r\n",
        b"5\r\nhello\r\n0\r\nContent-Length: 5\r\n\r\n",
        b'5;ext="unclosed\r\nhello\r\n0\r\n\r\n',
        b"5;=bad\r\nhello\r\n0\r\n\r\n",
        b"5;ext=bad\x01\r\nhello\r\n0\r\n\r\n",
        b"1;ext=" + b"a" * 8192 + b"\r\nx\r\n0\r\n\r\n",
        b"0\r\n" + (b"X-Fixture: " + b"a" * 8000 + b"\r\n") * 9 + b"\r\n",
    ],
)
@pytest.mark.parametrize("quantum", [1, 1 << 20])
def test_chunked_rejects_incomplete_or_invalid_wire(net, body, quantum):
    net.read_quantum = quantum
    net.wires = [wire(body, headers=[("Transfer-Encoding", "chunked")])]
    fails(net, "fetch_failed", max_bytes=100)


@pytest.mark.parametrize("quantum", [1, 1 << 20])
def test_chunked_extensions_trailers_and_exact_bound(net, quantum):
    net.read_quantum = quantum
    body = b'0002 ; fixture="a;\\"b"\r\nhe\r\n3;flag\r\nllo\r\n0\r\nX-Fixture: yes\r\n\r\n'
    net.wires = [wire(body, headers=[("Transfer-Encoding", "chunked ")])]
    assert net.fetch(max_bytes=5)["raw"] == b"hello"


def test_chunked_zero_body_at_zero_bound(net):
    net.wires = [wire(b"0\r\n\r\n", headers=[("Transfer-Encoding", "chunked ")])]
    assert net.fetch(max_bytes=0)["raw"] == b""


def test_chunked_overflow_reads_at_most_limit_plus_one_body_bytes(net, monkeypatch):
    amounts = []
    original = sf.io.BufferedReader.read1

    class ObservedReader(sf.io.BufferedReader):
        def read1(self, amount):
            amounts.append(amount)
            return original(self, amount)

    monkeypatch.setattr(sf.io, "BufferedReader", ObservedReader)
    net.wires = [wire(b"100000\r\n" + b"x" * 1000, headers=[("Transfer-Encoding", "chunked")])]
    fails(net, "byte_limit", max_bytes=17)
    assert amounts == [18]


@pytest.mark.parametrize(
    "headers",
    [
        [("Content-Length", "5"), ("Content-Length", "5")],
        [("Content-Length", "5"), ("Content-Length", "2")],
        [("Content-Type", "text/plain"), ("Content-Type", "application/pdf")],
        [("Content-Encoding", "identity"), ("Content-Encoding", "gzip")],
        [("Transfer-Encoding", "chunked"), ("Content-Length", "5")],
        [("Transfer-Encoding", "gzip, chunked")],
        [("Transfer-Encoding", "identity")],
    ],
)
def test_ambiguous_or_unsupported_framing_refused(net, headers):
    net.wires = [wire(headers=headers)]
    fails(net, "fetch_failed")


@pytest.mark.parametrize("status", [201, 204, 206, 300, 304, 305, 400, 401, 403, 429, 500, 503])
def test_only_200_or_explicit_redirect_statuses_accepted_without_retry(net, status):
    net.wires = [wire(status=status)]
    fails(net, "fetch_failed")
    assert len(net.sockets) == len(net.admitted) == 1


@pytest.mark.parametrize("stage", ["dns", "connect", "wrap", "handshake", "send", "read"])
@pytest.mark.parametrize("reason", ["cancelled", "timeout", "failure"])
def test_cancel_timeout_and_failures_at_io_boundaries_are_static(net, monkeypatch, stage, reason):
    stopped = False
    clock = [10.0]
    monkeypatch.setattr(sf.time, "monotonic", lambda: clock[0])

    def hook(current, _sock):
        nonlocal stopped
        if current != stage:
            return
        if reason == "cancelled":
            stopped = True
        elif reason == "timeout":
            clock[0] = 21.0
        else:
            raise OSError("private URL / response secret")

    net.hook = hook
    fails(
        net, "fetch_failed" if reason == "failure" else reason, deadline=20.0, stop=lambda: stopped
    )
    assert len(net.admitted) <= 1


@pytest.mark.parametrize("stage", ["connect", "wrap", "handshake", "send", "read"])
def test_socket_timeout_has_no_retry_and_closes_socket(net, stage):
    def hook(current, _sock):
        if current == stage:
            raise TimeoutError("secret url body")

    net.hook = hook
    fails(net, "timeout")
    assert len(net.sockets) == len(net.admitted) == 1


def test_initial_stop_and_expired_deadline_have_zero_dns_or_connections(net):
    fails(net, "cancelled", stop=lambda: True)
    fails(net, "timeout", deadline=time.monotonic() - 1)
    assert net.events == []


def test_deadline_expires_inside_admission_before_connection(net, monkeypatch):
    clock = [10.0]
    monkeypatch.setattr(sf.time, "monotonic", lambda: clock[0])

    def admit(_url):
        clock[0] = 12.0

    fails(net, "timeout", deadline=11.0, on_attempt=admit)
    assert not net.sockets


def test_cancellation_inside_admission_before_connection(net):
    stopped = False

    def admit(_url):
        nonlocal stopped
        stopped = True

    fails(net, "cancelled", on_attempt=admit, stop=lambda: stopped)
    assert not net.sockets


def test_every_partial_read_write_gets_decreasing_remaining_timeout(net, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(sf.time, "monotonic", lambda: clock[0])

    def hook(stage, _sock):
        clock[0] += 0.01

    net.hook = hook
    net.send_quantum = 3
    net.read_quantum = 1
    assert net.fetch(deadline=100)["raw"] == b"hello"
    values = net.sockets[0].timeouts
    assert len(values) > 100
    assert all(a >= b for a, b in zip(values, values[1:]))
    assert values[-1] < values[0] - 1


@pytest.mark.parametrize(
    "name,value,code",
    [
        ("attempt_limit", -1, "attempt_limit"),
        ("attempt_limit", 21, "attempt_limit"),
        ("attempt_limit", True, "attempt_limit"),
        ("redirect_limit", 6, "redirect_limit"),
        ("redirect_limit", -1, "redirect_limit"),
        ("max_bytes", -1, "byte_limit"),
        ("max_bytes", 20971521, "byte_limit"),
        ("max_bytes", 1.5, "byte_limit"),
        ("deadline", float("nan"), "timeout"),
        ("deadline", float("inf"), "timeout"),
        ("deadline", True, "timeout"),
        ("deadline", "123", "timeout"),
        ("stop", None, "fetch_failed"),
        ("on_attempt", None, "fetch_failed"),
    ],
)
def test_invalid_or_expanded_limits_refused_before_network(net, name, value, code):
    fails(net, code, **{name: value})
    assert net.events == []


def test_static_errors_never_log_url_body_credentials_or_underlying_exception(net, capsys, caplog):
    secret = "private-url-body-credential"

    def fail(_stage, _sock):
        raise RuntimeError(secret)

    net.hook = fail
    error = fails(net, "fetch_failed", "https://example.com/?q=" + secret)
    assert secret not in "".join(traceback.format_exception(error))
    assert error.__cause__ is None and error.__context__ is None
    captured = capsys.readouterr()
    assert captured.out == captured.err == caplog.text == ""
    assert sf.FetchError(secret).code == "fetch_failed"
    assert sf.FetchError({}).code == "fetch_failed"


def test_no_retry_of_first_ip_when_it_fails_even_if_second_ip_is_public(net):
    net.answers = [answer(PUBLIC), answer("8.8.8.8")]

    def hook(stage, _sock):
        if stage == "connect":
            raise ConnectionRefusedError("private OS error")

    net.hook = hook
    fails(net, "fetch_failed")
    assert len(net.sockets) == len(net.admitted) == len(net.resolutions) == 1


@pytest.mark.parametrize("extra", [0, 1])
def test_full_twenty_mib_boundary_without_truncation(net, extra):
    body = b"x" * (20971520 + extra)
    net.wires = [wire(body)]
    if extra:
        fails(net, "byte_limit")
    else:
        result = net.fetch()
        assert len(result["raw"]) == 20971520
        assert result["raw"] == body


@pytest.mark.parametrize("reason", ["cancelled", "timeout"])
def test_cancel_or_timeout_during_body_prevents_success(net, monkeypatch, reason):
    clock = [1.0]
    stopped = False
    monkeypatch.setattr(sf.time, "monotonic", lambda: clock[0])
    body = b"private-body"
    raw = wire(body)
    net.wires = [raw]
    net.read_quantum = 1

    def hook(stage, sock):
        nonlocal stopped
        if stage == "read" and sock.raw.tell() >= len(raw) - len(body):
            if reason == "cancelled":
                stopped = True
            else:
                clock[0] = 11.0

    net.hook = hook
    fails(net, reason, deadline=10.0, stop=lambda: stopped)


def test_slow_drip_headers_use_total_remaining_deadline(net, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(sf.time, "monotonic", lambda: clock[0])
    net.read_quantum = 1

    def hook(stage, _sock):
        if stage == "read":
            clock[0] += 0.25

    net.hook = hook
    fails(net, "timeout", deadline=1.0)
    assert net.events.count("read") == 4


@pytest.mark.parametrize("location", ["https:other.com", "https:///other.com", "https://[::1"])
def test_malformed_absolute_redirect_is_not_repaired_by_urljoin(net, location):
    net.wires = [wire(status=302, headers=[("Location", location)])]
    fails(net, "invalid_url")
    assert len(net.sockets) == 1


def test_certificate_failure_uses_static_error_and_closes_socket(net):
    def hook(stage, _sock):
        if stage == "handshake":
            raise ssl.SSLCertVerificationError("private certificate host info")

    net.hook = hook
    fails(net, "fetch_failed")
    assert net.sockets[0].sent == b""


def test_tls_context_ignores_keylog_environment_without_creating_file(net, monkeypatch, tmp_path):
    target = tmp_path / "must-not-exist-keylog"
    monkeypatch.setenv("SSLKEYLOGFILE", str(target))
    assert net.fetch()["raw"] == b"hello"
    assert not target.exists()
    assert net.contexts[0].keylog_filename is None


def test_connection_factory_is_private_and_not_called_on_scope_denial(net, monkeypatch):
    called = []

    def factory(*args):
        called.append(args)
        pytest.fail("factory must not run before durable admission")

    monkeypatch.setattr(sf, "_connection_factory", factory)

    def deny(_url):
        raise sf.FetchError("host_denied")

    fails(net, "host_denied", on_attempt=deny)
    assert not called


def test_malformed_dns_records_do_not_reach_transport(net):
    net.answers = [(socket.AF_UNIX, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (PUBLIC, 443))]
    fails(net, "address_denied")
    assert not net.sockets and not net.admitted


def test_missing_or_multiple_redirect_locations_fail_without_requesting_again(net):
    net.wires = [wire(status=302)]
    fails(net, "invalid_url")
    net.wires.append(wire(status=302, headers=[("Location", "/a"), ("Location", "/b")]))
    fails(net, "invalid_url")
    assert len(net.sockets) == 2


def test_unusual_callback_error_code_cannot_escape_static_error_boundary(net):
    def admit(_url):
        error = sf.FetchError()
        error.code = {"private-body": "secret"}
        raise error

    fails(net, "fetch_failed", on_attempt=admit)
    assert not net.sockets
