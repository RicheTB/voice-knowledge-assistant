"""Offline fault tests: fake Redis and socket metadata in our own tmp directory.

No real socket is created, bound or connected; no Redis service is required.
"""

import builtins
import hashlib
import hmac
import json
import os
import socket
import stat
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest
import redis
from redis.backoff import NoBackoff
from redis.exceptions import ConnectionError, RedisError, ResponseError, TimeoutError
from vka_core import candidate_cache as module
from vka_core.candidate_cache import CandidateCache

SECRET = "synthetic-test-token-never-a-user-token"
PREFIX = "vka:retrieval:v1:"
NOW = 1_800_000_000.25
HITS = [{"chunk_id": "a" * 64, "score": 0.75}, {"chunk_id": "b" * 64, "score": 0.001}]
CONTEXT = {
    "owner": "synthetic-owner",
    "topic": "synthetic-topic",
    "model": "synthetic-model",
    "snapshot": {"generation_id": "generation-1", "data_revision": 2, "index_revision": 3},
    "mode": "hybrid",
    "strategy": {"lexical": "lexical-v1", "fusion": "rrf-60-v1"},
    "query": "合成问题，不是真实资料",
    "k": 5,
}


def dump(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def sign(payload):
    unsigned = {key: value for key, value in payload.items() if key != "mac"}
    secret = hmac.digest(SECRET.encode(), b"vka:retrieval:v1:payload\0", "sha256")
    return {**unsigned, "mac": hmac.new(secret, dump(unsigned), hashlib.sha256).hexdigest()}


class FakeRedis:
    def __init__(self):
        self.calls = []
        self.values = {}
        self.config = {
            "maxmemory": "67108864",
            "maxmemory-policy": "allkeys-lru",
            "appendonly": "no",
            "save": "",
        }
        self.failures = {}

    def _call(self, command, *args):
        self.calls.append((command, *args))
        if command in self.failures:
            raise self.failures[command]

    def config_get(self, *names):
        self._call("config_get", *names)
        return self.config.copy() if type(self.config) is dict else self.config

    def getrange(self, key, start, end):
        self._call("getrange", key, start, end)
        raw = self.values.get(key, b"")
        return raw[start : end + 1] if type(raw) is bytes else raw

    def set(self, key, value, *, ex):
        self._call("set", key, value, ex)
        self.values[key] = value
        return True


@pytest.fixture(autouse=True)
def forbid_connections(monkeypatch):
    attempted = []

    def forbidden(*_args, **_kwargs):
        attempted.append(True)
        raise AssertionError("test attempted a connection")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    yield
    assert not attempted


@pytest.fixture
def setup(tmp_path, monkeypatch):
    parent = tmp_path / "private"
    parent.mkdir(mode=0o700)
    endpoint = parent / "redis.sock"
    endpoint.touch(mode=0o600)
    real_lstat = Path.lstat
    metadata = {"emulate_socket": True}

    def lstat(path, *args, **kwargs):
        result = real_lstat(path, *args, **kwargs)
        values = list(result)
        if path == endpoint:
            if metadata["emulate_socket"] and stat.S_ISREG(values[0]):
                values[0] = stat.S_IFSOCK | stat.S_IMODE(values[0])
            values[0] = metadata.get("socket_mode", values[0])
            values[4] = metadata.get("socket_uid", values[4])
        elif path == parent:
            values[0] = metadata.get("parent_mode", values[0])
            values[4] = metadata.get("parent_uid", values[4])
        return os.stat_result(values)

    monkeypatch.setattr(Path, "lstat", lstat)
    monkeypatch.setattr(module.time, "time", lambda: NOW)
    client = FakeRedis()
    cache = CandidateCache(endpoint, SECRET, client=client)
    return cache, client, endpoint, metadata


def test_constructor_and_key_have_no_filesystem_import_or_connection_io(tmp_path, monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("construction performed IO or imported redis")

    real_import = builtins.__import__

    def checked_import(name, *args, **kwargs):
        if name == "redis" or name.startswith("redis."):
            forbidden()
        return real_import(name, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "stat", forbidden)
        patch.setattr(Path, "lstat", forbidden)
        patch.setattr(builtins, "open", forbidden)
        patch.setattr(builtins, "__import__", checked_import)
        cache = CandidateCache(tmp_path / "absent" / "redis.sock", SECRET)
        assert cache.key(CONTEXT).startswith(PREFIX)
        cache.close()


def test_key_matches_full_canonical_context_hmac_and_not_plain_hash(setup):
    cache, _, _, _ = setup
    secret = hmac.digest(SECRET.encode(), b"vka:retrieval:v1:key\0", "sha256")
    expected = PREFIX + hmac.new(secret, dump(CONTEXT), hashlib.sha256).hexdigest()
    assert cache.key(CONTEXT) == expected
    reversed_context = dict(reversed(list(CONTEXT.items())))
    reversed_context["snapshot"] = dict(reversed(list(CONTEXT["snapshot"].items())))
    assert cache.key(reversed_context) == expected
    assert hashlib.sha256(dump(CONTEXT)).hexdigest() not in expected
    assert SECRET not in expected and CONTEXT["query"] not in expected


@pytest.mark.parametrize("field", list(CONTEXT))
def test_every_context_field_and_rotated_token_isolated(setup, field):
    cache, _, endpoint, _ = setup
    changed = {**CONTEXT, field: "different"}
    assert cache.key(changed) != cache.key(CONTEXT)
    assert CandidateCache(endpoint, SECRET + "rotated").key(CONTEXT) != cache.key(CONTEXT)


@pytest.mark.parametrize("field", ["generation_id", "data_revision", "index_revision"])
def test_each_nested_snapshot_field_is_bound(setup, field):
    cache, _, _, _ = setup
    changed = {**CONTEXT, "snapshot": {**CONTEXT["snapshot"], field: "changed"}}
    assert cache.key(changed) != cache.key(CONTEXT)
    assert cache.key({**CONTEXT, "extra": 1}) != cache.key(CONTEXT)


@pytest.mark.parametrize(
    "context",
    [
        None,
        [],
        {1: "bad"},
        {"x": (1, 2)},
        {"x": float("nan")},
        {"x": float("inf")},
        {"x": "\ud800"},
        {"x": object()},
        {"x": {False: 1}},
    ],
)
def test_non_json_context_has_only_static_error(setup, context):
    cache, client, _, _ = setup
    with pytest.raises(ValueError, match="^invalid cache context$"):
        cache.key(context)
    assert not client.calls


@pytest.mark.parametrize(
    "hits",
    [
        [],
        HITS,
        [{"chunk_id": "c" * 64, "score": -1}],
        [{"chunk_id": "d" * 64, "score": 1.0}],
        [{"chunk_id": "e" * 64, "score": 0.0}],
    ],
)
def test_round_trip_empty_negative_and_hybrid_scores_and_payload_privacy(setup, hits):
    cache, client, endpoint, _ = setup
    key = cache.key(CONTEXT)
    assert cache.put(key, hits) is None
    expected = [{**hit, "score": float(hit["score"])} for hit in hits]
    assert cache.get(key) == expected
    raw = client.values[key]
    payload = json.loads(raw)
    assert set(payload) == {"version", "key", "expiry", "hits", "mac"}
    assert payload == sign(payload)
    assert payload["key"] == key[len(PREFIX) :]
    assert payload["expiry"] == int(NOW) + 300
    assert payload["hits"] == expected
    assert len(raw) <= 16384 and raw == dump(payload)
    for private in (SECRET, str(endpoint), CONTEXT["query"], CONTEXT["owner"], CONTEXT["topic"]):
        assert private.encode() not in raw
    assert [call[0] for call in client.calls] == ["config_get", "set", "config_get", "getrange"]
    assert client.calls[0][1:] == ("maxmemory", "maxmemory-policy", "appendonly", "save")
    assert client.calls[1][-1] == 300
    assert client.calls[-1] == ("getrange", key, 0, 16384)
    if hits:
        result = cache.get(key)
        result[0]["score"] = -0.123
        assert cache.get(key) == expected


def test_ten_distinct_hits_allowed(setup):
    cache, _, _, _ = setup
    hits = [{"chunk_id": f"{i:064x}", "score": 0.01} for i in range(10)]
    key = cache.key(CONTEXT)
    cache.put(key, hits)
    assert cache.get(key) == hits


@pytest.mark.parametrize(
    "score",
    [
        True,
        False,
        "0.5",
        None,
        [],
        {},
        float("nan"),
        float("inf"),
        float("-inf"),
        -1.000001,
        1.000001,
        10**1000,
    ],
)
def test_invalid_scores_do_not_touch_redis(setup, score):
    cache, client, _, _ = setup
    cache.put(cache.key(CONTEXT), [{"chunk_id": "a" * 64, "score": score}])
    assert not client.calls


@pytest.mark.parametrize(
    "chunk_id", [None, True, "a" * 63, "a" * 65, "A" * 64, "g" * 64, "a" * 64 + "\n", "é" * 64, ""]
)
def test_noncanonical_chunk_ids_rejected(setup, chunk_id):
    cache, client, _, _ = setup
    cache.put(cache.key(CONTEXT), [{"chunk_id": chunk_id, "score": 0.5}])
    assert not client.calls


@pytest.mark.parametrize(
    "hits",
    [
        None,
        {},
        tuple(HITS),
        [HITS[0], HITS[0]],
        HITS * 6,
        [{**HITS[0], "text": "forbidden"}],
        [{"chunk_id": "a" * 64}],
        [None],
    ],
)
def test_invalid_hits_and_unknown_fields_rejected_before_io(setup, hits):
    cache, client, _, _ = setup
    cache.put(cache.key(CONTEXT), hits)
    assert not client.calls


@pytest.mark.parametrize(
    "key",
    [
        None,
        True,
        b"abc",
        "",
        "wrong:" + "a" * 64,
        PREFIX + "a" * 63,
        PREFIX + "a" * 65,
        PREFIX + "A" * 64,
        PREFIX + "a" * 64 + "\n",
    ],
)
def test_invalid_keys_never_read_or_write(setup, key):
    cache, client, _, _ = setup
    assert cache.get(key) is None
    cache.put(key, HITS)
    assert not client.calls


@pytest.mark.parametrize(
    "elapsed,valid",
    [(0, True), (299.74, True), (299.75, False), (300, False), (301, False), (-1, False)],
)
def test_signed_expiry_enforced_without_redis_expiration(setup, monkeypatch, elapsed, valid):
    cache, _, _, _ = setup
    key = cache.key(CONTEXT)
    cache.put(key, HITS)
    monkeypatch.setattr(module.time, "time", lambda: NOW + elapsed)
    assert cache.get(key) == (HITS if valid else None)


@pytest.mark.parametrize(
    "field,value",
    [
        ("version", True),
        ("version", 1.0),
        ("version", 2),
        ("expiry", True),
        ("expiry", str(int(NOW) + 300)),
        ("expiry", NOW + 300),
        ("expiry", int(NOW)),
        ("expiry", int(NOW) + 301),
        ("key", "a" * 65),
        ("key", "A" * 64),
        ("key", "a" * 64),
        ("hits", [HITS[0], HITS[0]]),
        ("hits", HITS * 6),
        ("hits", {}),
        ("hits", [{"chunk_id": "a" * 65, "score": 0.5}]),
        ("hits", [{"chunk_id": "A" * 64, "score": 0.5}]),
        ("hits", [{"chunk_id": "a" * 64, "score": True}]),
        ("hits", [{"chunk_id": "a" * 64, "score": 1}]),
        ("hits", [{"chunk_id": "a" * 64, "score": "0.5"}]),
        ("hits", [{"chunk_id": "a" * 64, "score": 1.01}]),
        ("hits", [{**HITS[0], "text": "pollution"}]),
        ("context", CONTEXT),
    ],
)
def test_even_correctly_signed_noncanonical_fields_are_rejected(setup, field, value):
    cache, client, _, _ = setup
    key = cache.key(CONTEXT)
    cache.put(key, HITS)
    payload = json.loads(client.values[key])
    payload[field] = value
    client.values[key] = dump(sign(payload))
    assert cache.get(key) is None


def test_mac_tampering_cross_key_copy_and_token_rotation_are_misses(setup):
    cache, client, endpoint, _ = setup
    key = cache.key(CONTEXT)
    cache.put(key, HITS)
    original = client.values[key]
    other_key = cache.key({**CONTEXT, "query": "another synthetic query"})
    client.values[other_key] = original
    assert cache.get(other_key) is None
    payload = json.loads(original)
    payload["hits"][0]["score"] = -0.5
    client.values[key] = dump(payload)
    assert cache.get(key) is None
    client.values[key] = original
    rotated = CandidateCache(endpoint, SECRET + "rotated", client=client)
    assert rotated.get(key) is None


@pytest.mark.parametrize("mac", [None, True, "a" * 63, "a" * 65, "A" * 64, "z" * 64, "0" * 64])
def test_invalid_macs(setup, mac):
    cache, client, _, _ = setup
    key = cache.key(CONTEXT)
    cache.put(key, HITS)
    payload = json.loads(client.values[key])
    payload["mac"] = mac
    client.values[key] = dump(payload)
    assert cache.get(key) is None


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"{",
        b"[]",
        b"null",
        b"true",
        b"\xff",
        b'{"hits":NaN}',
        b'{"hits":Infinity}',
        b"{" + b'"x":' + b"[" * 2000 + b"0" + b"]" * 2000 + b"}",
        None,
        "{}",
        42,
        bytearray(b"{}"),
    ],
)
def test_corrupt_json_or_response_type_is_a_miss(setup, raw):
    cache, client, _, _ = setup
    key = cache.key(CONTEXT)
    client.values[key] = raw
    assert cache.get(key) is None


@pytest.mark.parametrize(
    "kind",
    [
        "missing",
        "duplicate-top",
        "duplicate-hit",
        "whitespace",
        "reordered",
        "bom",
        "nonfinite-score",
        "overflow-score",
        "unicode-escape",
        "exponent",
    ],
)
def test_noncanonical_json_is_rejected(setup, kind):
    cache, client, _, _ = setup
    key = cache.key(CONTEXT)
    cache.put(key, HITS)
    original = client.values[key]
    payload = json.loads(original)
    if kind == "missing":
        del payload["hits"]
        raw = dump(sign(payload))
    elif kind == "duplicate-top":
        raw = original[:-1] + b',"version":1}'
    elif kind == "duplicate-hit":
        raw = original.replace(b'"score":0.75', b'"score":0.75,"score":0.75')
    elif kind == "whitespace":
        raw = b" " + original
    elif kind == "reordered":
        raw = json.dumps(dict(reversed(list(payload.items()))), separators=(",", ":")).encode()
    elif kind == "bom":
        raw = b"\xef\xbb\xbf" + original
    elif kind == "nonfinite-score":
        raw = original.replace(b'"score":0.75', b'"score":NaN')
    elif kind == "overflow-score":
        raw = original.replace(b'"score":0.75', b'"score":1e999')
    elif kind == "unicode-escape":
        raw = original.replace(b'"chunk_id"', b'"chunk_\\u0069d"')
    else:
        raw = original.replace(b'"score":0.75', b'"score":75e-2')
    client.values[key] = raw
    assert cache.get(key) is None


@pytest.mark.parametrize("size", [16384, 16385, 100000])
def test_read_is_bounded_to_16k_plus_one_sentinel(setup, size):
    cache, client, _, _ = setup
    key = cache.key(CONTEXT)
    client.values[key] = b" " * size
    assert cache.get(key) is None
    assert client.calls[-1] == ("getrange", key, 0, 16384)


@pytest.mark.parametrize(
    "config_key,value",
    [
        ("maxmemory", "0"),
        ("maxmemory", "67108865"),
        ("maxmemory", "-1"),
        ("maxmemory", "+1"),
        ("maxmemory", "01"),
        ("maxmemory", "1.0"),
        ("maxmemory", "1e6"),
        ("maxmemory", " 1"),
        ("maxmemory", "１"),
        ("maxmemory", "9" * 10000),
        ("maxmemory", 1024),
        ("maxmemory", True),
        ("maxmemory-policy", "noeviction"),
        ("maxmemory-policy", "volatile-lru"),
        ("appendonly", "yes"),
        ("appendonly", "NO"),
        ("save", "900 1"),
        ("save", " "),
    ],
)
def test_unsafe_server_configuration_never_reads_or_writes(setup, config_key, value):
    cache, client, _, _ = setup
    client.config[config_key] = value
    key = cache.key(CONTEXT)
    assert cache.get(key) is None
    cache.put(key, HITS)
    assert [call[0] for call in client.calls] == ["config_get", "config_get"]


@pytest.mark.parametrize(
    "config",
    [
        None,
        [],
        {},
        {"maxmemory": "1"},
        {b"maxmemory": b"1", "maxmemory": "1", "appendonly": "no", "save": ""},
    ],
)
def test_missing_or_malformed_configuration_fails_closed(setup, config):
    cache, client, _, _ = setup
    client.config = config
    assert cache.get(cache.key(CONTEXT)) is None
    cache.put(cache.key(CONTEXT), HITS)
    assert all(call[0] == "config_get" for call in client.calls)


def test_bytes_config_and_small_positive_memory_allowed_and_config_rechecked(setup):
    cache, client, _, _ = setup
    client.config["maxmemory"] = "1"
    client.config = {key.encode(): value.encode() for key, value in client.config.items()}
    key = cache.key(CONTEXT)
    cache.put(key, HITS)
    assert cache.get(key) == HITS
    client.config[b"save"] = b"900 1"
    assert cache.get(key) is None
    cache.put(key, HITS)
    assert [call[0] for call in client.calls].count("config_get") == 4
    assert [call[0] for call in client.calls].count("set") == 1
    assert [call[0] for call in client.calls].count("getrange") == 1


@pytest.mark.parametrize(
    "field,value",
    [
        ("parent_mode", stat.S_IFDIR | 0o755),
        ("parent_mode", stat.S_IFDIR | 0o1700),
        ("parent_mode", stat.S_IFREG | 0o700),
        ("parent_mode", stat.S_IFLNK | 0o700),
        ("parent_uid", os.getuid() + 1),
        ("socket_mode", stat.S_IFSOCK | 0o660),
        ("socket_mode", stat.S_IFSOCK | 0o1600),
        ("socket_mode", stat.S_IFREG | 0o600),
        ("socket_mode", stat.S_IFDIR | 0o600),
        ("socket_mode", stat.S_IFLNK | 0o600),
        ("socket_uid", os.getuid() + 1),
        ("emulate_socket", False),
    ],
)
def test_socket_and_parent_owner_type_permissions_before_commands(setup, field, value):
    cache, client, _, metadata = setup
    metadata[field] = value
    key = cache.key(CONTEXT)
    assert cache.get(key) is None
    cache.put(key, HITS)
    assert not client.calls


@pytest.mark.parametrize("kind", ["missing", "socket-symlink", "parent-symlink"])
def test_real_missing_path_and_symlinks_rejected_without_connection(setup, kind):
    cache, client, endpoint, _ = setup
    if kind == "missing":
        endpoint.unlink()
    elif kind == "socket-symlink":
        endpoint.unlink()
        endpoint.symlink_to(endpoint.parent / "absent")
    else:
        link = endpoint.parent.parent / "link"
        link.symlink_to(endpoint.parent, target_is_directory=True)
        cache = CandidateCache(link / endpoint.name, SECRET, client=client)
    key = cache.key(CONTEXT)
    assert cache.get(key) is None
    cache.put(key, HITS)
    assert not client.calls


def test_socket_revalidated_each_operation_and_recovery_is_best_effort(setup):
    cache, client, endpoint, _ = setup
    key = cache.key(CONTEXT)
    cache.put(key, HITS)
    endpoint.chmod(0o644)
    before = len(client.calls)
    assert cache.get(key) is None
    cache.put(key, [])
    assert len(client.calls) == before
    endpoint.chmod(0o600)
    assert cache.get(key) == HITS


@pytest.mark.parametrize("stage", ["config_get", "getrange", "set"])
@pytest.mark.parametrize(
    "error", [RedisError, ResponseError, ConnectionError, TimeoutError, OSError, RuntimeError]
)
def test_faults_are_silent_no_retry_and_recover_without_poisoning(
    setup, stage, error, capsys, caplog
):
    cache, client, endpoint, _ = setup
    key = cache.key(CONTEXT)
    cache.put(key, HITS)
    client.calls.clear()
    client.failures[stage] = error(f"raw-secret-{SECRET}-{endpoint}-payload")
    if stage == "set":
        assert cache.put(key, []) is None
    else:
        assert cache.get(key) is None
    assert sum(call[0] == stage for call in client.calls) == 1
    assert len(client.calls) == (1 if stage == "config_get" else 2)
    client.failures.clear()
    assert cache.get(key) == HITS
    assert capsys.readouterr() == ("", "")
    assert not caplog.records


def test_client_factory_failure_is_also_static_miss(setup, monkeypatch):
    _, client, endpoint, _ = setup
    cache = CandidateCache(endpoint, SECRET)
    factory = Mock(side_effect=RedisError("private failure"))
    monkeypatch.setattr(cache, "_make_client", factory)
    assert cache.get(cache.key(CONTEXT)) is None
    assert cache.put(cache.key(CONTEXT), HITS) is None
    assert factory.call_count == 2
    assert not client.calls


def test_actual_redis_factory_constructs_objects_without_connection_or_commands(setup):
    _, _, endpoint, _ = setup
    cache = CandidateCache(endpoint, SECRET)
    client = cache._make_client()
    assert type(client) is redis.Redis
    assert client.connection_pool is cache._pool
    assert client.connection_pool._created_connections == 0
    assert client.auto_close_connection_pool is False
    cache.close()


def test_failed_redis_object_constructor_releases_new_pool(setup, monkeypatch):
    _, _, endpoint, _ = setup
    pool = Mock()
    monkeypatch.setattr(redis, "ConnectionPool", Mock(return_value=pool))
    monkeypatch.setattr(redis, "Redis", Mock(side_effect=RedisError("private factory error")))
    cache = CandidateCache(endpoint, SECRET)
    assert cache.get(cache.key(CONTEXT)) is None
    pool.disconnect.assert_called_once_with()
    assert cache._pool is None
    cache.close()
    pool.disconnect.assert_called_once_with()


def test_real_object_factory_is_lazy_bounded_resp2_zero_retry_and_owns_only_its_pool(
    setup, monkeypatch
):
    _, client, endpoint, _ = setup
    constructor = Mock(return_value=client)
    monkeypatch.setattr(redis, "Redis", constructor)
    cache = CandidateCache(endpoint, SECRET, timeout_seconds=0.15, ttl_seconds=17)
    assert cache._pool is None
    assert not constructor.called
    key = cache.key(CONTEXT)
    assert cache.get(key) is None
    pool = constructor.call_args.kwargs["connection_pool"]
    kwargs = pool.connection_kwargs
    assert pool.max_connections == 2
    assert pool.connection_class is redis.UnixDomainSocketConnection
    assert kwargs["path"] == str(endpoint)
    assert "host" not in kwargs and "port" not in kwargs and "password" not in kwargs
    assert kwargs["protocol"] == 2 and kwargs["decode_responses"] is False
    assert kwargs["socket_timeout"] == kwargs["socket_connect_timeout"] == 0.15
    assert kwargs["health_check_interval"] == 0
    assert kwargs["retry_on_error"] == [] and kwargs["retry_on_timeout"] is False
    retry = kwargs["retry"]
    assert retry._retries == 0 and isinstance(retry._backoff, NoBackoff)
    connection = pool.make_connection()  # Object creation only; never connect.
    assert connection.protocol == 2
    assert connection.socket_timeout == connection.socket_connect_timeout == 0.15
    assert connection.retry._retries == 0
    cache.put(key, HITS)
    assert cache.get(key) == HITS
    assert constructor.call_count == 1
    assert client.calls[-3][-1] == 17
    disconnect = Mock(wraps=pool.disconnect)
    monkeypatch.setattr(pool, "disconnect", disconnect)
    cache.close()
    cache.close()
    disconnect.assert_called_once_with()
    calls = list(client.calls)
    assert cache.get(key) is None
    cache.put(key, HITS)
    assert client.calls == calls and constructor.call_count == 1


def test_injected_client_and_pool_are_not_closed(setup):
    cache, client, _, _ = setup
    client.close = Mock()
    client.connection_pool = Mock()
    key = cache.key(CONTEXT)
    cache.close()
    cache.close()
    assert cache.get(key) is None
    cache.put(key, HITS)
    assert not client.calls
    client.close.assert_not_called()
    client.connection_pool.disconnect.assert_not_called()


def test_close_waits_for_inflight_operation_and_prevents_future_io(setup, monkeypatch):
    cache, client, _, _ = setup
    key = cache.key(CONTEXT)
    cache.put(key, HITS)
    reading, closing, proceed = threading.Event(), threading.Event(), threading.Event()
    original = client.getrange

    def blocking_read(*args):
        reading.set()
        assert proceed.wait(3)
        return original(*args)

    def close():
        closing.set()
        cache.close()

    monkeypatch.setattr(client, "getrange", blocking_read)
    with ThreadPoolExecutor(max_workers=2) as executor:
        reading_task = executor.submit(cache.get, key)
        try:
            assert reading.wait(3)
            closing_task = executor.submit(close)
            assert closing.wait(3)
            assert not closing_task.done()
        finally:
            proceed.set()
        assert reading_task.result(timeout=3) == HITS
        closing_task.result(timeout=3)
    before = list(client.calls)
    assert cache.get(key) is None
    cache.put(key, HITS)
    assert client.calls == before


def test_owned_pool_disconnect_failure_does_not_reopen(setup, monkeypatch):
    _, client, endpoint, _ = setup
    monkeypatch.setattr(redis, "Redis", Mock(return_value=client))
    cache = CandidateCache(endpoint, SECRET)
    key = cache.key(CONTEXT)
    cache.get(key)
    disconnect = Mock(side_effect=RedisError("private close error"))
    monkeypatch.setattr(cache._pool, "disconnect", disconnect)
    cache.close()
    cache.close()
    assert cache.get(key) is None
    cache.put(key, HITS)
    disconnect.assert_called_once_with()


@pytest.mark.parametrize(
    "field,value",
    [
        ("secret", ""),
        ("secret", True),
        ("secret", "\ud800"),
        ("socket_path", Path("relative.sock")),
        ("socket_path", "/tmp/redis.sock"),
        ("socket_path", Path("/tmp/../redis.sock")),
        ("socket_path", Path("/tmp/redis\0.sock")),
        ("ttl_seconds", True),
        ("ttl_seconds", 0),
        ("ttl_seconds", 3601),
        ("ttl_seconds", 1.5),
        ("timeout_seconds", True),
        ("timeout_seconds", 0.049),
        ("timeout_seconds", 1.001),
        ("timeout_seconds", float("nan")),
        ("timeout_seconds", float("inf")),
        ("maxmemory_bytes", True),
        ("maxmemory_bytes", 1048575),
        ("maxmemory_bytes", 268435457),
        ("maxmemory_bytes", 1048576.0),
    ],
)
def test_invalid_configuration_has_static_error_without_io(tmp_path, field, value):
    kwargs = {"socket_path": tmp_path / "redis.sock", "secret": SECRET, field: value}
    with pytest.raises(ValueError, match="^invalid cache configuration$"):
        CandidateCache(**kwargs)


@pytest.mark.parametrize("ttl,timeout,memory", [(1, 0.05, 1048576), (3600, 1, 268435456)])
def test_configuration_bounds_accepted(tmp_path, ttl, timeout, memory):
    cache = CandidateCache(
        tmp_path / "redis.sock",
        SECRET,
        ttl_seconds=ttl,
        timeout_seconds=timeout,
        maxmemory_bytes=memory,
    )
    cache.close()


@pytest.mark.parametrize("now", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_clock_is_a_miss_or_skipped_write(setup, monkeypatch, now):
    cache, client, _, _ = setup
    key = cache.key(CONTEXT)
    cache.put(key, HITS)
    monkeypatch.setattr(module.time, "time", lambda: now)
    assert cache.get(key) is None
    client.calls.clear()
    cache.put(key, HITS)
    assert not client.calls
