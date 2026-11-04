"""Best-effort, authenticated candidates on a private, ephemeral Unix-socket Redis.

The caller supplies the complete normalized retrieval context to ``key`` and must
revalidate cached IDs against PostgreSQL before delivery. This cache is never an
authority for facts or permissions. Construction performs no filesystem or Redis
IO; all failures during get/put are silent cache misses/skipped writes.
"""

import hashlib
import hmac
import json
import math
import os
import re
import stat
import threading
import time
from pathlib import Path

_PREFIX = "vka:retrieval:v1:"
_HEX = re.compile(r"[0-9a-f]{64}\Z")
_MAX_BYTES = 16384
_CONFIG = ("maxmemory", "maxmemory-policy", "appendonly", "save")
_FIELDS = {"version", "key", "expiry", "hits", "mac"}


def _canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _json_context(value):
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise ValueError("invalid cache context")
            _json_context(item)
    elif type(value) is list:
        for item in value:
            _json_context(item)
    elif value is not None and type(value) not in (str, int, float, bool):
        raise ValueError("invalid cache context")


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("invalid cache payload")
        result[key] = value
    return result


def _constant(_value):
    raise ValueError("invalid cache payload")


def _digest(value):
    return type(value) is str and _HEX.fullmatch(value) is not None


def _key_digest(key):
    if type(key) is not str or not key.startswith(_PREFIX):
        raise ValueError("invalid cache key")
    digest = key[len(_PREFIX) :]
    if not _digest(digest):
        raise ValueError("invalid cache key")
    return digest


def _hits(value, *, canonical=False):
    if type(value) is not list or len(value) > 10:
        raise ValueError("invalid cache hits")
    result, seen = [], set()
    for hit in value:
        if type(hit) is not dict or set(hit) != {"chunk_id", "score"}:
            raise ValueError("invalid cache hits")
        chunk_id, score = hit["chunk_id"], hit["score"]
        if not _digest(chunk_id) or chunk_id in seen:
            raise ValueError("invalid cache hits")
        if type(score) not in (int, float) or (canonical and type(score) is not float):
            raise ValueError("invalid cache hits")
        if not -1 <= score <= 1 or not math.isfinite(score):
            raise ValueError("invalid cache hits")
        seen.add(chunk_id)
        result.append({"chunk_id": chunk_id, "score": float(score)})
    return result


class CandidateCache:
    """Synchronous cache; inject a client only for isolated tests.

    Payload v1 is canonical UTF-8 JSON containing exactly version, key (the key's
    HMAC digest), expiry (integer Unix seconds), hits, and mac. Scores on the wire
    are floats. Separate HMAC subkeys authenticate the full context and payload.
    No context, token, address, or exception content is logged or persisted here.
    """

    def __init__(
        self,
        socket_path: Path,
        secret: str,
        *,
        ttl_seconds=300,
        timeout_seconds=0.2,
        maxmemory_bytes=67108864,
        client=None,
    ):
        if (
            not isinstance(socket_path, Path)
            or not socket_path.is_absolute()
            or ".." in socket_path.parts
            or "\0" in str(socket_path)
            or type(secret) is not str
            or not secret
            or type(ttl_seconds) is not int
            or not 1 <= ttl_seconds <= 3600
            or type(timeout_seconds) not in (int, float)
            or not 0.05 <= timeout_seconds <= 1
            or type(maxmemory_bytes) is not int
            or not 1048576 <= maxmemory_bytes <= 268435456
        ):
            raise ValueError("invalid cache configuration")
        try:
            secret_bytes = secret.encode("utf-8")
        except UnicodeError:
            raise ValueError("invalid cache configuration") from None
        self._key_secret = hmac.digest(secret_bytes, b"vka:retrieval:v1:key\0", "sha256")
        self._payload_secret = hmac.digest(secret_bytes, b"vka:retrieval:v1:payload\0", "sha256")
        self._socket_path = socket_path
        self._ttl = ttl_seconds
        self._timeout = float(timeout_seconds)
        self._maxmemory = maxmemory_bytes
        self._client = client
        self._pool = None
        self._closed = False
        # Serialize lazy creation, operations and close so a pool cannot be
        # created after close or disconnected halfway through an operation.
        self._lock = threading.Lock()

    def key(self, context: dict) -> str:
        """Bind every context field without projecting away caller-supplied data."""
        try:
            if type(context) is not dict:
                raise ValueError("invalid cache context")
            _json_context(context)
            return (
                _PREFIX
                + hmac.new(self._key_secret, _canonical(context), hashlib.sha256).hexdigest()
            )
        except Exception:
            raise ValueError("invalid cache context") from None

    def _socket_is_private(self):
        parent = self._socket_path.parent.lstat()
        if (
            not stat.S_ISDIR(parent.st_mode)
            or parent.st_uid != os.getuid()
            or stat.S_IMODE(parent.st_mode) != 0o700
        ):
            return False
        endpoint = self._socket_path.lstat()
        return (
            stat.S_ISSOCK(endpoint.st_mode)
            and endpoint.st_uid == os.getuid()
            and stat.S_IMODE(endpoint.st_mode) == 0o600
        )

    def _make_client(self):
        # Import and construct objects only; redis-py connects on the first
        # command, after the private socket check in _ready_client.
        import redis
        from redis.backoff import NoBackoff
        from redis.connection import UnixDomainSocketConnection
        from redis.retry import Retry

        pool = redis.ConnectionPool(
            connection_class=UnixDomainSocketConnection,
            path=str(self._socket_path),
            max_connections=2,
            protocol=2,
            decode_responses=False,
            socket_timeout=self._timeout,
            socket_connect_timeout=self._timeout,
            retry=Retry(NoBackoff(), 0),
            retry_on_timeout=False,
            retry_on_error=[],
            health_check_interval=0,
        )
        try:
            client = redis.Redis(connection_pool=pool)
        except Exception:
            pool.disconnect()
            raise
        self._pool = pool
        return client

    def _ready_client(self):
        if not self._socket_is_private():
            return None
        if self._client is None:
            self._client = self._make_client()
        config = self._client.config_get(*_CONFIG)
        if type(config) is not dict or len(config) != len(_CONFIG):
            return None
        decoded = {}
        for key, value in config.items():
            if type(key) is bytes:
                key = key.decode("ascii")
            if type(value) is bytes:
                value = value.decode("ascii")
            if type(key) is not str or type(value) is not str or key in decoded:
                return None
            decoded[key] = value
        if set(decoded) != set(_CONFIG):
            return None
        memory = decoded["maxmemory"]
        if not memory.isascii() or not memory.isdecimal() or len(memory) > 9:
            return None
        if str(int(memory)) != memory or not 0 < int(memory) <= self._maxmemory:
            return None
        if (
            decoded["maxmemory-policy"] != "allkeys-lru"
            or decoded["appendonly"] != "no"
            or decoded["save"] != ""
        ):
            return None
        return self._client

    def _mac(self, payload):
        return hmac.new(self._payload_secret, _canonical(payload), hashlib.sha256).hexdigest()

    def get(self, key) -> list[dict] | None:
        with self._lock:
            if self._closed:
                return None
            try:
                digest = _key_digest(key)
                client = self._ready_client()
                if client is None:
                    return None
                raw = client.getrange(key, 0, _MAX_BYTES)
                if type(raw) is not bytes or not 0 < len(raw) <= _MAX_BYTES:
                    return None
                payload = json.loads(
                    raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_constant
                )
                if type(payload) is not dict or set(payload) != _FIELDS:
                    return None
                if type(payload["version"]) is not int or payload["version"] != 1:
                    return None
                if not _digest(payload["key"]) or payload["key"] != digest:
                    return None
                expiry, now = payload["expiry"], time.time()
                if type(expiry) is not int or not math.isfinite(now):
                    return None
                if not now < expiry <= now + self._ttl:
                    return None
                hits = _hits(payload["hits"], canonical=True)
                mac = payload["mac"]
                if not _digest(mac) or _canonical(payload) != raw:
                    return None
                unsigned = {field: value for field, value in payload.items() if field != "mac"}
                if not hmac.compare_digest(mac, self._mac(unsigned)):
                    return None
                return hits
            except Exception:
                # Redis errors (including GETRANGE WRONGTYPE), filesystem races,
                # malformed/oversized JSON and unavailable clients are all misses.
                return None

    def put(self, key, hits) -> None:
        with self._lock:
            if self._closed:
                return
            try:
                digest = _key_digest(key)
                candidates = _hits(hits)
                now = time.time()
                if not math.isfinite(now):
                    return
                payload = {
                    "version": 1,
                    "key": digest,
                    "expiry": int(now) + self._ttl,
                    "hits": candidates,
                }
                raw = _canonical({**payload, "mac": self._mac(payload)})
                if len(raw) > _MAX_BYTES:
                    return
                client = self._ready_client()
                if client is not None:
                    client.set(key, raw, ex=self._ttl)
            except Exception:
                # A cache failure must never replace a valid retrieval result.
                return

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._pool is not None:
                try:
                    self._pool.disconnect()
                except Exception:
                    pass
            self._client = None
            self._pool = None
