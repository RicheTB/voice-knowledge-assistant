"""Actual app factory, redis-py constructors and repository method; all I/O prohibited/faked."""

import os
import socket
import subprocess
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import psycopg
import pytest
import redis
from fastapi.testclient import TestClient
from vka_api.main import create_app
from vka_core import embedding_eval, lexical, local_encoding, model_assets
from vka_core.candidate_cache import CandidateCache
from vka_core.config import Settings
from vka_core.embedding_eval import PROFILE
from vka_core.index_lifecycle import IndexRepository, LexicalIndexNotReady
from vka_core.vector_store import VectorError

TOKEN = "synthetic-independent-review-token-0123456789"
ROOT = "/private/tmp/vka-dev010-review/nonexistent-private-assets"
G = UUID("11111111-1111-4111-8111-111111111111")
LEASE = "33333333-3333-4333-8333-333333333333"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for key in os.environ:
        if key.upper().startswith("VKA_"):
            monkeypatch.delenv(key)


def settings(**overrides):
    return Settings(
        _env_file=None,
        **dict(
            api_search_enabled=True,
            api_token=TOKEN,
            api_owner_id="owner",
            database_url="host=/private/tmp/never-opened user=synthetic dbname=synthetic",
            search_model_root=ROOT + "/model",
            search_assets=ROOT + "/assets.json",
            search_cache_enabled=True,
            search_cache_socket=ROOT + "/redis.sock",
            search_retrieval_mode="hybrid",
        )
        | overrides,
    )


@pytest.mark.parametrize("mode", ["dense", "hybrid"])
@pytest.mark.parametrize("cache_enabled", [False, True])
def test_enabled_factory_startup_health_unauthorized_and_shutdown_perform_no_io(
    monkeypatch, mode, cache_enabled
):
    def forbidden(*args, **kwargs):
        pytest.fail("factory/startup/unauthorized/health touched runtime resources")

    for target, name in [
        (psycopg, "connect"),
        (subprocess, "Popen"),
        (socket.socket, "connect"),
        (redis.ConnectionPool, "make_connection"),
        (lexical, "_tokenizer"),
        (embedding_eval, "BgeM3Encoder"),
        (local_encoding, "encode_vectors"),
        (model_assets, "verify_assets"),
    ]:
        monkeypatch.setattr(target, name, forbidden)
    for name in ("stat", "lstat", "open"):
        original = getattr(Path, name)

        def guarded(path, *args, _original=original, **kwargs):
            if str(path).startswith(ROOT) or str(path).endswith("/jieba/dict.txt"):
                forbidden()
            return _original(path, *args, **kwargs)

        monkeypatch.setattr(Path, name, guarded)
    app = create_app(settings(search_retrieval_mode=mode, search_cache_enabled=cache_enabled))
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 1)) as client:
        assert client.get("/health/live").status_code == 200
        ready = client.get("/health/ready").json()
        assert ready["product_ready"] is False
        assert ready["dependencies"]["redis"] == (
            "configured_unverified" if cache_enabled else "not_configured"
        )
        response = client.post("/v1/topics/topic/search", json={"query": "合成"})
        assert response.status_code == 401 and response.headers["cache-control"] == "no-store"
        assert client.get("/openapi.json").status_code == 200
    assert app.state.search_service._stop.is_set()
    if cache_enabled:
        assert app.state.search_service.cache._closed


def test_default_factory_keeps_dense_cache_off_and_no_clients():
    app = create_app(Settings(_env_file=None))
    assert app.state.settings.search_retrieval_mode == "dense"
    assert app.state.settings.search_cache_enabled is False
    assert not hasattr(app.state, "search_service")


def test_actual_redis81_connection_and_command_api_without_connect(monkeypatch):
    assert redis.__version__ == "8.1.0"

    def forbidden(*args, **kwargs):
        pytest.fail("no Redis socket may be opened by compatibility test")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(redis.connection.UnixDomainSocketConnection, "connect", forbidden)
    cache = CandidateCache(Path(ROOT + "/redis.sock"), TOKEN)
    try:
        client = cache._make_client()
        assert type(client) is redis.Redis
        pool = cache._pool
        assert pool.max_connections == 2 and pool._created_connections == 0
        connection = pool.make_connection()
        assert connection.protocol == 2
        assert connection.socket_timeout == connection.socket_connect_timeout == 0.2
        assert connection.retry.get_retries() == 0
        # Exercise redis-py 8.1's actual RESP2 CONFIG GET response callback.
        parsed = client.response_callbacks["CONFIG GET"](
            [
                b"maxmemory",
                b"67108864",
                b"maxmemory-policy",
                b"allkeys-lru",
                b"appendonly",
                b"no",
                b"save",
                b"",
            ]
        )
        assert parsed == {
            "maxmemory": "67108864",
            "maxmemory-policy": "allkeys-lru",
            "appendonly": "no",
            "save": "",
        }
        calls = []
        monkeypatch.setattr(client, "execute_command", lambda *args, **kw: calls.append((args, kw)))
        client.config_get("maxmemory", "maxmemory-policy", "appendonly", "save")
        client.getrange("synthetic", 0, 16384)
        client.set("synthetic", b"synthetic", ex=300)
        assert calls[0][0] == ("CONFIG GET", "maxmemory", "maxmemory-policy", "appendonly", "save")
        assert calls[1][0] == ("GETRANGE", "synthetic", 0, 16384)
        assert calls[2][0] == ("SET", "synthetic", b"synthetic", "EX", 300)
        assert connection._sock is None
    finally:
        cache.close()


@pytest.mark.parametrize("stored_profile", [None, "wrong-strategy", lexical.LEXICAL_PROFILE])
@pytest.mark.parametrize("expression", ["", "x6162"])
def test_real_lexical_repository_checks_actual_leased_generation_even_empty(
    stored_profile, expression
):
    repo = IndexRepository("host=/private/tmp/never-opened user=synthetic dbname=synthetic")
    events = []
    table = "g_" + G.hex
    lease = dict(generation_id=G)

    class Conn:
        def execute(self, statement, args):
            events.append("query")
            rendered = statement.as_string()
            assert table in rendered and "e.lexical" in rendered
            assert "NOT s.deleted" in rendered and "s.current_version_id=v.version_id" in rendered
            assert args == (expression, "owner", "topic", 50)
            return SimpleNamespace(fetchall=lambda: [{"chunk_id": "a" * 64, "score": 0.1}])

    @contextmanager
    def transaction():
        events.append("begin")
        yield Conn()
        events.append("commit")

    repo._transaction = transaction
    repo._lock_scope = lambda *args: events.append("lock")

    def check_lease(*args):
        events.append("lease")
        return lease, table

    repo._lease = check_lease

    def registered(*args):
        events.append("generation")
        assert args[3] == G
        return {"lexical_profile_id": stored_profile}

    repo._registered = registered
    if stored_profile != lexical.LEXICAL_PROFILE:
        with pytest.raises(LexicalIndexNotReady):
            repo.lexical_leased("owner", "topic", LEASE, PROFILE, expression)
        assert events == ["begin", "lock", "lease", "generation"]
    else:
        result = repo.lexical_leased("owner", "topic", LEASE, PROFILE, expression)
        assert bool(result) == bool(expression)
        assert events == ["begin", "lock", "lease", "generation"] + (
            ["query"] if expression else []
        ) + ["lease", "commit"]


@pytest.mark.parametrize("expression", ["", "x6162"])
def test_real_lexical_repository_rechecks_expired_lease_before_commit(expression):
    repo = IndexRepository("host=/private/tmp/never-opened user=synthetic dbname=synthetic")
    events = []

    @contextmanager
    def transaction():
        yield SimpleNamespace(execute=lambda *args: SimpleNamespace(fetchall=lambda: []))
        events.append("commit")

    repo._transaction = transaction
    repo._lock_scope = lambda *args: None
    checks = []

    def check(*args):
        checks.append(1)
        if len(checks) == 2:
            raise VectorError("expired")
        return {"generation_id": G}, "g_" + G.hex

    repo._lease = check
    repo._registered = lambda *args: {"lexical_profile_id": lexical.LEXICAL_PROFILE}
    with pytest.raises(VectorError, match="expired"):
        repo.lexical_leased("owner", "topic", LEASE, PROFILE, expression)
    assert "commit" not in events
