"""Independent offline fault probes. Redis transport is FAKE; no server is started."""

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from vka_core import candidate_cache as module
from vka_core.candidate_cache import CandidateCache

TOKEN = "synthetic-review-token-012345678901234567890"
CONTEXT = dict(
    owner="owner",
    topic="topic",
    profile="profile",
    generation="generation",
    data_revision=1,
    index_revision=2,
    mode="hybrid",
    lexical_profile="lexical-v1",
    strategy="rrf60-v1",
    query="合成ABC",
    k=2,
)
HITS = [{"chunk_id": "a" * 64, "score": 0.3}]


class Wire:
    def __init__(self):
        self.values = {}
        self.calls = []
        self.policy = {
            b"maxmemory": b"1048576",
            b"maxmemory-policy": b"allkeys-lru",
            b"appendonly": b"no",
            b"save": b"",
        }
        self.failure = None

    def config_get(self, *args):
        self.calls.append(("config_get", args))
        if self.failure == "config":
            raise RuntimeError("SYNTHETIC_PRIVATE_error")
        return self.policy.copy()

    def getrange(self, key, start, end):
        self.calls.append(("getrange", key, start, end))
        assert (start, end) == (0, 16384)
        if self.failure == "get":
            raise RuntimeError("SYNTHETIC_PRIVATE_error")
        return self.values.get(key, b"")[start : end + 1]

    def set(self, key, value, *, ex):
        self.calls.append(("set", key, ex))
        assert ex == 300
        if self.failure == "set":
            raise RuntimeError("SYNTHETIC_PRIVATE_error")
        self.values[key] = value


@pytest.fixture
def subject(monkeypatch):
    wire = Wire()
    cache = CandidateCache(Path("/private/tmp/vka-dev010-review/unused.sock"), TOKEN, client=wire)
    monkeypatch.setattr(cache, "_socket_is_private", lambda: True)
    monkeypatch.setattr(module.time, "time", lambda: 1000.25)
    return cache, wire, cache.key(CONTEXT)


@pytest.mark.parametrize("field", list(CONTEXT))
def test_each_context_field_changes_authenticated_identity(subject, field):
    cache, _, key = subject
    changed = copy.deepcopy(CONTEXT)
    changed[field] = (
        changed[field] + 1 if type(changed[field]) is int else changed[field] + "-changed"
    )
    assert cache.key(changed) != key


def test_token_rotation_and_case_are_distinct(subject):
    cache, _, key = subject
    other = CandidateCache(Path("/private/tmp/unused.sock"), TOKEN + "-rotated")
    assert other.key(CONTEXT) != key
    assert cache.key(CONTEXT | {"query": "合成abc"}) != key


@pytest.mark.parametrize("hits", [[], HITS])
def test_roundtrip_empty_is_hit_and_wire_contains_only_candidate_data(subject, hits):
    cache, wire, key = subject
    cache.put(key, hits)
    assert cache.get(key) == hits
    raw = wire.values[key]
    assert all(
        x.encode() not in raw for x in [TOKEN, CONTEXT["query"], "owner", "topic", "profile"]
    )
    assert all(call[0] in {"config_get", "getrange", "set"} for call in wire.calls)


def test_authenticated_payload_cannot_be_replayed_under_another_key(subject):
    cache, wire, key = subject
    cache.put(key, HITS)
    other_key = cache.key(CONTEXT | {"owner": "other"})
    wire.values[other_key] = wire.values[key]
    assert cache.get(other_key) is None


@pytest.mark.parametrize(
    "kind", ["score", "id", "extra", "expiry", "mac", "duplicate_json", "oversize", "invalid_utf8"]
)
def test_unauthenticated_or_malformed_bytes_are_misses(subject, kind):
    cache, wire, key = subject
    cache.put(key, HITS)
    raw = wire.values[key]
    payload = json.loads(raw)
    if kind == "score":
        payload["hits"][0]["score"] = 0.8
    if kind == "id":
        payload["hits"][0]["chunk_id"] = "b" * 64
    if kind == "extra":
        payload["body"] = "SYNTHETIC_PRIVATE_body"
    if kind == "expiry":
        payload["expiry"] += 1
    if kind == "mac":
        payload["mac"] = "0" * 64
    raw = module._canonical(payload)
    if kind == "duplicate_json":
        raw = raw[:-1] + b',"version":1}'
    if kind == "oversize":
        raw = b" " * 16385
    if kind == "invalid_utf8":
        raw = b"\xff"
    wire.values[key] = raw
    assert cache.get(key) is None


@pytest.mark.parametrize(
    "change",
    [
        "expired",
        "future",
        "bool_expiry",
        "duplicate_id",
        "bool_score",
        "nan",
        "eleven",
        "extra_hit",
    ],
)
def test_even_valid_mac_does_not_bypass_structural_and_time_limits(subject, change):
    cache, wire, key = subject
    cache.put(key, HITS)
    payload = json.loads(wire.values[key])
    payload.pop("mac")
    if change == "expired":
        payload["expiry"] = 1000
    if change == "future":
        payload["expiry"] = 1301
    if change == "bool_expiry":
        payload["expiry"] = True
    if change == "duplicate_id":
        payload["hits"] *= 2
    if change == "bool_score":
        payload["hits"][0]["score"] = True
    if change == "nan":
        wire.values[key] = b'{"version":1,"score":NaN}'
        assert cache.get(key) is None
        return
    if change == "eleven":
        payload["hits"] = [{"chunk_id": f"{i:064x}", "score": 0.2} for i in range(11)]
    if change == "extra_hit":
        payload["hits"][0]["text"] = "SYNTHETIC_PRIVATE"
    wire.values[key] = module._canonical(payload | {"mac": cache._mac(payload)})
    assert cache.get(key) is None


@pytest.mark.parametrize(
    "field,value",
    [
        (b"appendonly", b"yes"),
        (b"save", b"900 1"),
        (b"maxmemory", b"0"),
        (b"maxmemory", b"268435457"),
        (b"maxmemory-policy", b"noeviction"),
    ],
)
def test_policy_drift_after_success_is_rechecked_without_server_mutation(subject, field, value):
    cache, wire, key = subject
    cache.put(key, HITS)
    assert cache.get(key) == HITS
    wire.policy[field] = value
    wire.calls.clear()
    assert cache.get(key) is None
    cache.put(key, HITS)
    assert [c[0] for c in wire.calls] == ["config_get", "config_get"]


@pytest.mark.parametrize("stage", ["config", "get", "set"])
def test_redis_faults_are_silent_best_effort(subject, stage, capsys):
    cache, wire, key = subject
    wire.failure = stage
    cache.put(key, HITS)
    assert cache.get(key) is None
    assert "SYNTHETIC_PRIVATE" not in str(capsys.readouterr())


def test_construction_and_key_have_no_filesystem_or_network_io(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("factory touched filesystem or Redis")

    monkeypatch.setattr(Path, "lstat", forbidden)
    monkeypatch.setattr(CandidateCache, "_make_client", forbidden)
    cache = CandidateCache(Path("/private/tmp/unused.sock"), TOKEN)
    assert cache.key(CONTEXT)
    cache.close()


def test_close_only_owned_pool_and_is_idempotent(subject):
    cache, wire, key = subject
    disconnected = []
    cache._pool = SimpleNamespace(disconnect=lambda: disconnected.append(True))
    cache.close()
    cache.close()
    cache.put(key, HITS)
    assert cache.get(key) is None
    assert disconnected == [True] and wire.calls == []
