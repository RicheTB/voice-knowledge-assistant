"""MAIN ONLY: existing disposable private Redis Unix socket; no daemon/config changes.

Set PGTEST_REDIS_SOCKET to the main agent's synthetic dedicated socket.
All writes use unique HMAC keys; cleanup deletes only this fixture's own keys.
Reviewer has NOT executed these real-Redis tests.
"""

import os
from pathlib import Path
from uuid import uuid4

import pytest
from vka_core.candidate_cache import CandidateCache

TOKEN = "synthetic-redis-review-token-01234567890123456789"


@pytest.fixture
def live_cache():
    endpoint = os.environ.get("PGTEST_REDIS_SOCKET")
    if not endpoint:
        pytest.skip("main agent must provide dedicated synthetic Redis socket")
    path = Path(endpoint)
    assert path.is_absolute() and str(path).startswith("/private/tmp/")
    cache = CandidateCache(path, TOKEN)
    assert cache._socket_is_private(), "fixture socket must be private 0700/0600 and owned"
    client = cache._ready_client()
    assert client is not None, "dedicated fixture Redis must satisfy read-only policy checks"
    keys = []

    def new_key(**changes):
        context = dict(
            owner="review-owner",
            topic="synthetic",
            profile="profile",
            generation=uuid4().hex,
            data_revision=1,
            index_revision=1,
            mode="hybrid",
            lexical_profile="lex-v1",
            strategy="rrf60-v1",
            query="合成查询",
            k=2,
        )
        key = cache.key(context | changes)
        keys.append(key)
        return key

    try:
        yield cache, client, new_key
    finally:
        try:
            if keys and not cache._closed:
                client.delete(*keys)
        finally:
            cache.close()


@pytest.mark.parametrize("hits", [[], [{"chunk_id": "a" * 64, "score": 0.02}]])
def test_actual_wire_roundtrip_and_ttl(live_cache, hits):
    cache, client, new_key = live_cache
    key = new_key()
    cache.put(key, hits)
    assert cache.get(key) == hits
    assert 0 < client.ttl(key) <= 300


def test_actual_wrongtype_oversize_and_cross_key_replay_are_misses(live_cache):
    cache, client, new_key = live_cache
    wrong, huge, good, copied = (new_key() for _ in range(4))
    client.lpush(wrong, b"synthetic-list")
    client.expire(wrong, 300)
    client.set(huge, b"x" * 32769, ex=300)
    # GETRANGE must return a bounded prefix; oversize is a miss.
    assert cache.get(wrong) is None
    assert cache.get(huge) is None
    cache.put(good, [{"chunk_id": "b" * 64, "score": 0.1}])
    raw = client.getrange(good, 0, 16384)
    assert raw
    client.set(copied, raw, ex=300)
    assert cache.get(copied) is None


def test_actual_connection_pool_limits_and_close(live_cache):
    cache, client, new_key = live_cache
    assert cache._pool.max_connections == 2
    settings = cache._pool.connection_kwargs
    assert settings["protocol"] == 2
    assert settings["socket_timeout"] == settings["socket_connect_timeout"] == 0.2
    assert settings["retry"].get_retries() == 0
    key = new_key()
    cache.put(key, [])
    client.delete(key)  # remove before explicit close
    cache.close()
    cache.close()
    assert cache.get(key) is None
