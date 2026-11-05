"""Bounded, anonymous HTTPS fetching in a parent-supervised process.

The caller owns durable scope/attempt admission (``on_attempt``), cancellation,
DNS hard waits and the process wall clock. This module never claims a global
60-second/10-minute hard limit: synchronous DNS and trusted callbacks can block.
Every socket operation instead uses the remaining monotonic deadline. There are
no retries, proxies, cookies, credential stores or application configuration.

``_resolver`` and ``_connection_factory`` are private trusted test seams, not
user-configurable transports or a way to enable private addresses.
"""

from __future__ import annotations

import contextlib
import http.client
import io
import ipaddress
import math
import re
import socket
import ssl
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

_MAX_BYTES = 20 * 1024 * 1024
_MEDIA = frozenset({"text/html", "text/plain", "text/markdown", "application/pdf"})
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_CODES = frozenset(
    {
        "invalid_url",
        "host_denied",
        "address_denied",
        "redirect_limit",
        "attempt_limit",
        "byte_limit",
        "timeout",
        "fetch_failed",
        "unsupported_media",
        "cancelled",
    }
)
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
_BAD_ESCAPE = re.compile(r"%(?![0-9a-fA-F]{2})")
_TOKEN = rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+"
_QUOTED = rb'"(?:[\t !\x23-\x5b\x5d-\x7e\x80-\xff]|\\[\t \x21-\x7e\x80-\xff])*"'
_CHUNK_LINE = re.compile(
    rb"([0-9A-Fa-f]+)(?:[ \t]*;[ \t]*"
    + _TOKEN
    + rb"(?:[ \t]*=[ \t]*(?:"
    + _TOKEN
    + rb"|"
    + _QUOTED
    + rb"))?)*\r\n"
)
_TRAILER = re.compile(_TOKEN + rb":[\t\x20-\x7e\x80-\xff]*\r\n")
_MAX_FRAME_LINE = 8192
_MAX_TRAILERS = 65536
# Conservatively exclude special-use/transition blocks whose classification
# differs across stdlib versions (the project runs Python 3.11).
_SPECIAL_V4 = tuple(map(ipaddress.ip_network, ("192.0.0.0/24", "192.88.99.0/24")))
_SPECIAL_V6 = tuple(map(ipaddress.ip_network, ("2001::/23", "2002::/16")))
_V6_UNICAST = ipaddress.ip_network("2000::/3")
_resolver = socket.getaddrinfo


class FetchError(RuntimeError):
    """Only a static code crosses this boundary; never URL/body/OS details."""

    def __init__(self, code: str = "fetch_failed"):
        self.code = code if isinstance(code, str) and code in _CODES else "fetch_failed"
        super().__init__(self.code)


def _url_text(value: str) -> None:
    # Check before urlsplit/urljoin, which otherwise strip some control bytes.
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 2048
        or any(ord(c) <= 32 or 127 <= ord(c) <= 159 or 0xD800 <= ord(c) <= 0xDFFF for c in value)
        or "\\" in value
        or "#" in value
        or _BAD_ESCAPE.search(value)
    ):
        raise FetchError("invalid_url")


def _host(value: str) -> str:
    if not isinstance(value, str) or not value or any(c in value for c in "/:@[]%\\?#"):
        raise FetchError("invalid_url")
    try:
        host = value.encode("idna").decode("ascii").lower()
        decoded = host.encode("ascii").decode("idna").encode("idna").decode("ascii")
    except UnicodeError:
        raise FetchError("invalid_url") from None
    if (
        len(host) > 253
        or host == "localhost"
        or host.endswith(".localhost")
        or not all(_LABEL.fullmatch(label) for label in host.split("."))
        or host.rsplit(".", 1)[-1].isdigit()
    ):
        raise FetchError("invalid_url")
    # Validate A-labels too; the built-in codec passes ASCII input through.
    if decoded != host:
        raise FetchError("invalid_url")
    return host


def _canonical(url: str) -> tuple[str, str, str]:
    _url_text(url)
    try:
        parts = urlsplit(url)
    except ValueError:
        raise FetchError("invalid_url") from None
    # Even an explicit :443 is rejected: the sole port is implicit HTTPS 443.
    if parts.scheme.lower() != "https" or not parts.netloc or ":" in parts.netloc:
        raise FetchError("invalid_url")
    host = _host(parts.netloc)
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
    query = quote(parts.query, safe="/%?:@!$&'()*+,;=-._~")
    canonical = urlunsplit(("https", host, path, query, ""))
    if len(canonical) > 2048:
        raise FetchError("invalid_url")
    return canonical, host, path + ("?" + query if query else "")


class _Budget:
    def __init__(self, deadline: float, stop: Callable[[], bool]):
        self.deadline = deadline
        self.stop = stop

    def remaining(self) -> float:
        if self.stop():
            raise FetchError("cancelled")
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise FetchError("timeout")
        return remaining


def _addresses(host: str, budget: _Budget) -> list[tuple[int, str]]:
    budget.remaining()
    answers = _resolver(host, 443, socket.AF_UNSPEC, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    budget.remaining()  # DNS itself requires the parent's hard supervision.
    addresses = []
    for family, socktype, proto, _name, sockaddr in answers:
        if (
            family not in (socket.AF_INET, socket.AF_INET6)
            or socktype != socket.SOCK_STREAM
            or proto != socket.IPPROTO_TCP
            or "%" in sockaddr[0]
        ):
            raise FetchError("address_denied")
        ip = ipaddress.ip_address(sockaddr[0])
        if (ip.version == 4) != (family == socket.AF_INET):
            raise FetchError("address_denied")
        if (
            not ip.is_global
            or ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
            or (ip.version == 6 and ip.ipv4_mapped is not None)
            or (ip.version == 4 and any(ip in net for net in _SPECIAL_V4))
            or (
                ip.version == 6 and (ip not in _V6_UNICAST or any(ip in net for net in _SPECIAL_V6))
            )
        ):
            raise FetchError("address_denied")
        address = (family, str(ip))
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        raise FetchError("address_denied")
    return addresses


class _Reader(io.RawIOBase):
    def __init__(self, transport: _Transport):
        super().__init__()
        self.transport = transport

    def readable(self):
        return True

    def readinto(self, buffer):
        self.transport.prepare()
        return self.transport.sock.recv_into(buffer)

    def close(self):
        if not self.closed:
            super().close()
            self.transport.release_reader()


class _Transport:
    """Refresh the timeout at each actual TLS read/write, including headers."""

    def __init__(self, sock: ssl.SSLSocket, budget: _Budget):
        self.sock = sock
        self.budget = budget
        self.readers = 0
        self.closing = False

    def prepare(self):
        self.sock.settimeout(self.budget.remaining())

    def sendall(self, data):
        view = memoryview(data)
        while view:
            self.prepare()
            sent = self.sock.send(view)
            if sent <= 0:
                raise FetchError()
            view = view[sent:]

    def makefile(self, mode):
        if mode != "rb":
            raise FetchError()
        self.readers += 1
        return io.BufferedReader(_Reader(self))

    def release_reader(self):
        self.readers -= 1
        if self.closing and not self.readers:
            self.sock.close()

    def close(self):
        self.closing = True
        if not self.readers:
            self.sock.close()


def _tls_context() -> ssl.SSLContext:
    # create_default_context() can WRITE SSLKEYLOGFILE from the environment.
    # Construct explicitly to avoid that side effect; keep standard CA trust,
    # mandatory certificate verification and hostname checking.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs(ssl.Purpose.SERVER_AUTH)
    return context


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, address: tuple[int, str], budget: _Budget):
        super().__init__(host, 443, timeout=budget.remaining(), context=_tls_context())
        self._address = address
        self._budget = budget
        self.set_debuglevel(0)

    def connect(self):
        family, ip = self._address
        sock = socket.socket(family, socket.SOCK_STREAM, socket.IPPROTO_TCP)
        try:
            sock.settimeout(self._budget.remaining())
            # No create_connection/getaddrinfo here: only a validated numeric IP.
            sock.connect((ip, 443) if family == socket.AF_INET else (ip, 443, 0, 0))
            sock.settimeout(self._budget.remaining())
            sock = self._context.wrap_socket(
                sock, server_hostname=self.host, do_handshake_on_connect=False
            )
            sock.settimeout(self._budget.remaining())
            sock.do_handshake()
            self._budget.remaining()
            self.sock = _Transport(sock, self._budget)
        except BaseException:
            sock.close()
            raise


_connection_factory = _PinnedHTTPSConnection


def _header(response, name: str, code: str = "fetch_failed", *, ows=False) -> str | None:
    values = response.headers.get_all(name, [])
    if len(values) > 1:
        raise FetchError(code)
    if not values:
        return None
    value = values[0]
    if ows:
        value = value.strip(" \t")
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise FetchError(code)
    return value.strip()


def _frame_line(reader, budget: _Budget) -> bytes:
    budget.remaining()
    line = reader.readline(_MAX_FRAME_LINE + 1)
    budget.remaining()
    if len(line) > _MAX_FRAME_LINE or not line.endswith(b"\r\n"):
        raise FetchError()
    return line


def _chunked_body(response, max_bytes: int, budget: _Budget):
    """Decode validated TE ourselves, independent of HTTPResponse.chunked.

    The stdlib decoder accepts signed sizes, arbitrary data separators and EOF
    in trailers. Read its buffered wire stream instead; every underlying IO
    still passes through _Reader and refreshes cancellation/remaining deadline.
    """
    reader = response.fp
    size = 0
    while True:
        match = _CHUNK_LINE.fullmatch(_frame_line(reader, budget))
        if match is None:
            raise FetchError()
        left = int(match[1], 16)
        if left == 0:
            trailer_size = 0
            while True:
                line = _frame_line(reader, budget)
                trailer_size += len(line)
                if trailer_size > _MAX_TRAILERS:
                    raise FetchError()
                if line == b"\r\n":
                    return
                if _TRAILER.fullmatch(line) is None or line.split(b":", 1)[0].lower() in {
                    b"content-length",
                    b"transfer-encoding",
                    b"content-encoding",
                    b"content-type",
                }:
                    raise FetchError()
        while left:
            budget.remaining()
            chunk = reader.read1(min(left, 65536, max_bytes - size + 1))
            budget.remaining()
            if not chunk:
                raise FetchError()
            size += len(chunk)
            if size > max_bytes:
                raise FetchError("byte_limit")
            left -= len(chunk)
            yield chunk
        budget.remaining()
        separator = reader.read(2)
        budget.remaining()
        if separator != b"\r\n":
            raise FetchError()


def _body(response, max_bytes: int, budget: _Budget) -> tuple[bytes, str]:
    encoding = _header(response, "Content-Encoding")
    if encoding is not None and encoding.lower() != "identity":
        raise FetchError("unsupported_media")
    content_type = _header(response, "Content-Type")
    media = content_type.split(";", 1)[0].strip().lower() if content_type else ""
    if media not in _MEDIA:
        raise FetchError("unsupported_media")
    length = _header(response, "Content-Length")
    expected = None
    if length is not None:
        if not length or not length.isascii() or not length.isdecimal():
            raise FetchError()
        digits = length.lstrip("0") or "0"
        if len(digits) > len(str(max_bytes)) or int(digits) > max_bytes:
            raise FetchError("byte_limit")
        expected = int(digits)
    transfer = _header(response, "Transfer-Encoding", ows=True)
    if transfer is not None and (transfer.lower() != "chunked" or expected is not None):
        raise FetchError()
    if transfer is not None:
        return b"".join(_chunked_body(response, max_bytes, budget)), media
    if transfer is None:
        # Connection: close lets us check actual bytes even if CL understates
        # them. stdlib normally hides those extra bytes using response.length.
        response.length = None
    chunks = []
    size = 0
    while True:
        budget.remaining()
        chunk = response.read1(min(65536, max_bytes - size + 1))
        budget.remaining()
        if not chunk:
            break
        size += len(chunk)
        if size > max_bytes:
            raise FetchError("byte_limit")
        if expected is not None and size > expected:
            raise FetchError()
        chunks.append(chunk)
    if expected is not None and size != expected:
        raise FetchError()
    return b"".join(chunks), media


def _fetch(
    url, *, allowed_hosts, deadline, attempt_limit, redirect_limit, max_bytes, on_attempt, stop
):
    if type(deadline) not in (int, float) or not math.isfinite(deadline):
        raise FetchError("timeout")
    for value, ceiling, code in (
        (attempt_limit, 20, "attempt_limit"),
        (redirect_limit, 5, "redirect_limit"),
        (max_bytes, _MAX_BYTES, "byte_limit"),
    ):
        if type(value) is not int or not 0 <= value <= ceiling:
            raise FetchError(code)
    if not callable(on_attempt) or not callable(stop):
        raise FetchError()
    budget = _Budget(deadline, stop)
    budget.remaining()
    current, host, target = _canonical(url)
    original = current
    if isinstance(allowed_hosts, (str, bytes)):
        raise FetchError("host_denied")
    try:
        hosts = {_host(item) for item in allowed_hosts}
    except Exception:
        raise FetchError("host_denied") from None
    attempts = redirects = 0
    while True:
        budget.remaining()
        if host not in hosts:
            raise FetchError("host_denied")
        if attempts >= attempt_limit:
            raise FetchError("attempt_limit")
        addresses = _addresses(host, budget)  # Check ALL answers before choosing one.
        budget.remaining()
        if on_attempt(current) is False:
            raise FetchError("attempt_limit")
        budget.remaining()
        attempts += 1
        connection = response = None
        try:
            connection = _connection_factory(host, addresses[0], budget)
            budget.remaining()
            connection.request(
                "GET",
                target,
                headers={
                    "Host": host,
                    "Accept": "text/html, text/plain, text/markdown, application/pdf",
                    "Accept-Encoding": "identity",
                    "User-Agent": "VKA-SourceFetch/1",
                    "Connection": "close",
                },
            )
            budget.remaining()
            response = connection.getresponse()
            budget.remaining()
            if response.status in _REDIRECTS:
                if redirects >= redirect_limit:
                    raise FetchError("redirect_limit")
                location = _header(response, "Location", "invalid_url")
                _url_text(location)
                # urljoin treats malformed same-scheme strings like https:x as
                # relative paths. An explicit scheme must pass on its own.
                try:
                    destination = (
                        location if urlsplit(location).scheme else urljoin(current, location)
                    )
                except ValueError:
                    raise FetchError("invalid_url") from None
                current, host, target = _canonical(destination)
                redirects += 1
            elif response.status == 200:
                raw, media = _body(response, max_bytes, budget)
                budget.remaining()
                return {
                    "raw": raw,
                    "media_type": media,
                    "original_uri": original,
                    "resolved_uri": current,
                    "fetched_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                    "attempts": attempts,
                    "redirects": redirects,
                }
            else:
                raise FetchError()
        finally:
            for resource in (response, connection):
                if resource is not None:
                    with contextlib.suppress(Exception):
                        resource.close()


def fetch_source(
    url: str,
    *,
    allowed_hosts: Iterable[str],
    deadline: float,
    attempt_limit: int = 20,
    redirect_limit: int = 5,
    max_bytes: int = _MAX_BYTES,
    on_attempt: Callable[[str], object],
    stop: Callable[[], bool],
) -> dict:
    """Fetch one source, returning canonical input/final URIs and raw bytes.

    ``stop()`` returning true cancels. ``on_attempt(canonical_url)`` runs before
    creating/connecting each transport; it may raise FetchError to refuse scope
    or durable admission, or return False (attempt_limit). Each followed redirect
    requires fresh URL, exact-host and all-address authorization and admission.
    Only implicit port 443 is accepted. Limits may be tightened, never raised.
    Admission may conservatively count a connection failure without a sent GET;
    the caller must not refund/replay an uncertain attempt automatically.
    """
    try:
        return _fetch(
            url,
            allowed_hosts=allowed_hosts,
            deadline=deadline,
            attempt_limit=attempt_limit,
            redirect_limit=redirect_limit,
            max_bytes=max_bytes,
            on_attempt=on_attempt,
            stop=stop,
        )
    except FetchError as error:
        code = (
            error.code if isinstance(error.code, str) and error.code in _CODES else "fetch_failed"
        )
    except TimeoutError:
        code = "timeout"
    except Exception:
        code = "fetch_failed"
    # Raise outside the handler: even __context__ contains no underlying secrets.
    raise FetchError(code)
