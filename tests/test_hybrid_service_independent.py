"""Independent integration of REAL SearchService/CandidateCache with FAKE DB/Redis/model.

No network sockets, Redis server, PostgreSQL or large model are started.
"""

import copy
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from vka_core.candidate_cache import CandidateCache
from vka_core.embedding_eval import PROFILE
from vka_core.index_lifecycle import IndexSnapshotChanged, LexicalIndexNotReady
from vka_core.lexical import LEXICAL_PROFILE
from vka_core.local_search import SearchError, SearchService
from vka_core.vector_store import VectorError

G = "11111111-1111-4111-8111-111111111111"
G2 = "22222222-2222-4222-8222-222222222222"
TOKEN = "synthetic-independent-review-token-0123456789"
ID = "a" * 64
ROW = dict(
    chunk_id=ID,
    source_id="synthetic",
    version_sha256="b" * 64,
    chunker="span-v1",
    ordinal=0,
    start=0,
    end=2,
    text="合成",
    private="DO_NOT_RETURN",
)


class Repo:
    def __init__(self, events):
        self.events = events
        self.snapshot = dict(generation_id=G, profile_id=PROFILE, index_revision=1, data_revision=1)
        self.lexical_profile = LEXICAL_PROFILE
        self.hits = [{"chunk_id": ID, "score": 0.5}]
        self.live = None
        self.failure = None
        self.hooks = {}
        self.return_missing = False

    def stage(self, stage):
        self.events.append(stage)
        if stage in self.hooks:
            self.hooks[stage]()
        if self.failure == stage:
            raise VectorError("SYNTHETIC_PRIVATE_DB_failure")

    def status(self, owner, topic, *, include_lexical=False):
        self.stage("status")
        result = dict(self.snapshot, active_generation_id=self.snapshot["generation_id"])
        if include_lexical:
            result["lexical_profile_id"] = self.lexical_profile
        return result

    def acquire(self, owner, topic, profile):
        self.stage("acquire")
        assert profile == self.snapshot["profile_id"] and self.live is None
        self.live = dict(self.snapshot, lease_token="33333333-3333-4333-8333-333333333333")
        return copy.deepcopy(self.live)

    def search_leased(self, owner, topic, token, profile, vector, k):
        self.stage("dense")
        assert self.live and token == self.live["lease_token"]
        self.events.append(("dense_k", k))
        return copy.deepcopy(self.hits)

    def lexical_leased(self, owner, topic, token, profile, expression, k):
        self.stage("lexical")
        assert self.live and token == self.live["lease_token"] and k == 50
        if self.lexical_profile != LEXICAL_PROFILE:
            raise LexicalIndexNotReady("legacy generation")
        return copy.deepcopy(self.hits)

    def resolve_current_snapshot(self, owner, topic, token, profile, ids):
        self.stage("final")
        assert self.live and self.live["lease_token"] == token
        if any(self.live[key] != self.snapshot[key] for key in self.snapshot):
            raise IndexSnapshotChanged("changed")
        if self.return_missing:
            return []
        return [dict(ROW) for key in ids if key == ID]

    def release(self, owner, topic, token):
        self.stage("release")
        assert self.live and token == self.live["lease_token"]
        self.live = None
        return True


class Wire:
    def __init__(self, events):
        self.events = events
        self.values = {}
        self.hooks = {}
        self.failure = None

    def stage(self, stage):
        self.events.append(stage)
        if stage in self.hooks:
            self.hooks[stage]()
        if self.failure == stage:
            raise RuntimeError("SYNTHETIC_PRIVATE_REDIS_failure")

    def config_get(self, *names):
        self.stage("redis_policy")
        return {
            b"maxmemory": b"67108864",
            b"maxmemory-policy": b"allkeys-lru",
            b"save": b"",
            b"appendonly": b"no",
        }

    def getrange(self, key, start, end):
        self.stage("redis_get")
        assert (start, end) == (0, 16384)
        return self.values.get(key, b"")[start : end + 1]

    def set(self, key, raw, *, ex):
        self.stage("redis_set")
        assert ex == 300
        self.values[key] = raw


@pytest.fixture
def build(monkeypatch):
    services = []

    def make(mode="hybrid", empty=False):
        events = []
        repo = Repo(events)
        if empty:
            repo.hits = []
        wire = Wire(events)
        cache = CandidateCache(
            Path("/private/tmp/vka-dev010-review/never-connect.sock"), TOKEN, client=wire
        )
        monkeypatch.setattr(cache, "_socket_is_private", lambda: True)
        encodes = []

        def encode(texts, *args, **kwargs):
            assert repo.live is None and kwargs["heartbeat"]()
            events.append("encode")
            encodes.append(texts)
            return [[1.0] + [0.0] * 1023]

        service = SearchService(
            repo,
            Path("/unused/model"),
            Path("/unused/assets"),
            encoder=encode,
            mode=mode,
            cache=cache,
        )
        services.append(service)
        return service, repo, wire, events, encodes

    yield make
    for service in services:
        service.close()


def call(service, **changes):
    args = dict(owner="owner", topic="topic", query="合成ABC", k=2) | changes
    return service.search(**args)


def warm(subject):
    service, repo, wire, events, encodes = subject
    result = call(service)
    assert len(encodes) == 1
    assert events.index("final") < events.index("release") < events.index("redis_set")
    events.clear()
    return result


@pytest.mark.parametrize("mode", ["dense", "hybrid"])
@pytest.mark.parametrize("empty", [False, True])
def test_hot_real_service_and_cache_skip_encoder_but_revalidate_even_empty(build, mode, empty):
    subject = build(mode, empty)
    service, repo, wire, events, encodes = subject
    cold = warm(subject)
    assert call(service) == cold
    assert events == ["status", "redis_policy", "redis_get", "acquire", "final", "release"]
    assert len(encodes) == 1 and repo.live is None
    assert "DO_NOT_RETURN" not in str(cold)


@pytest.mark.parametrize("mode", ["dense", "hybrid"])
@pytest.mark.parametrize("stage", ["status", "acquire", "final", "release"])
def test_hot_pg_failure_never_returns_stale_or_invokes_encoder(build, mode, stage):
    subject = build(mode)
    service, repo, wire, events, encodes = subject
    warm(subject)
    repo.failure = stage
    with pytest.raises(SearchError, match="^retrieval_unavailable$"):
        call(service)
    assert len(encodes) == 1 and "redis_set" not in events
    if stage in {"final", "release"}:
        assert events[-1] == "release"
    assert service._slot.acquire(False)
    service._slot.release()


def mutation(repo, kind):
    if kind == "generation":
        repo.snapshot.update(generation_id=G2, index_revision=2)
    elif kind == "index_aba":
        repo.snapshot["index_revision"] += 2
    elif kind == "data_aba":
        repo.snapshot["data_revision"] += 2
    else:
        repo.snapshot["data_revision"] += 1


@pytest.mark.parametrize("mode", ["dense", "hybrid"])
@pytest.mark.parametrize("empty", [False, True])
@pytest.mark.parametrize("point", ["redis_get", "final"])
@pytest.mark.parametrize("kind", ["generation", "index_aba", "delete", "update", "data_aba"])
def test_hot_mutations_reject_stale_snapshot_including_empty_hits(build, mode, empty, point, kind):
    subject = build(mode, empty)
    service, repo, wire, events, encodes = subject
    warm(subject)
    target = wire if point == "redis_get" else repo
    target.hooks[point] = lambda: mutation(repo, kind)
    with pytest.raises(SearchError, match="^snapshot_changed$"):
        call(service)
    assert len(encodes) == 1 and repo.live is None and events[-1] == "release"
    if point == "redis_get":
        assert "final" not in events


@pytest.mark.parametrize("mode", ["dense", "hybrid"])
def test_missing_cached_candidate_is_not_a_successful_empty_response(build, mode):
    subject = build(mode)
    service, repo, wire, events, encodes = subject
    warm(subject)
    repo.return_missing = True
    with pytest.raises(SearchError, match="^snapshot_changed$"):
        call(service)
    assert len(encodes) == 1 and repo.live is None


@pytest.mark.parametrize("stage", ["redis_policy", "redis_get", "redis_set"])
def test_cache_failure_isolated_from_pg_failure_and_success(build, stage):
    subject = build()
    service, repo, wire, events, encodes = subject
    wire.failure = stage
    assert call(service)["evidence"]
    assert len(encodes) == 1 and repo.live is None
    repo.failure = "final"
    with pytest.raises(SearchError, match="^retrieval_unavailable$"):
        call(service, query="different query avoids prior successful set")
    assert events[-1] == "release" and repo.live is None


@pytest.mark.parametrize("legacy", [None, "unsupported-policy"])
def test_hybrid_legacy_preflight_never_reads_cache_or_encodes(build, legacy):
    subject = build()
    service, repo, wire, events, encodes = subject
    warm(subject)
    repo.lexical_profile = legacy
    with pytest.raises(SearchError, match="^lexical_index_not_ready$"):
        call(service)
    assert events == ["status"] and len(encodes) == 1


def test_dense_legacy_still_works_and_caches(build):
    subject = build("dense")
    service, repo, wire, events, encodes = subject
    repo.lexical_profile = None
    cold = warm(subject)
    assert call(service) == cold and len(encodes) == 1
    assert "lexical" not in events


def test_legacy_generation_switch_during_encode_is_rejected_and_released(build):
    service, repo, wire, events, encodes = build()
    encode = service.encoder

    def switch(*args, **kwargs):
        result = encode(*args, **kwargs)
        mutation(repo, "generation")
        repo.lexical_profile = None
        return result

    service.encoder = switch
    with pytest.raises(SearchError, match="^lexical_index_not_ready$"):
        call(service)
    assert events[-1] == "release" and repo.live is None and not wire.values


def test_switch_during_encode_writes_actual_snapshot_key_then_hot_skips_encode(build):
    service, repo, wire, events, encodes = build()
    encode = service.encoder

    def switch(*args, **kwargs):
        result = encode(*args, **kwargs)
        mutation(repo, "generation")
        return result

    service.encoder = switch
    cold = call(service)
    assert cold["snapshot"]["generation_id"] == G2
    assert len(wire.values) == 1
    assert call(service) == cold and len(encodes) == 1


@pytest.mark.parametrize(
    "change", [{"owner": "other"}, {"topic": "other"}, {"query": "合成abc"}, {"k": 1}]
)
def test_service_cache_context_isolation_uses_distinct_entries(build, change):
    subject = build()
    service, repo, wire, events, encodes = subject
    warm(subject)
    call(service, **change)
    assert len(encodes) == 2 and len(wire.values) == 2


def test_nfc_lf_strip_equivalence_hits_but_case_changes_miss(build):
    service, repo, wire, events, encodes = build()
    first = call(service, query=" É\r\nABC ")
    assert call(service, query="E\u0301\nABC") == first and len(encodes) == 1
    call(service, query="é\nabc")
    assert len(encodes) == 2


@pytest.mark.parametrize("stage", ["redis_get", "final", "release"])
def test_hot_request_holds_full_operation_slot_through_release(build, stage):
    subject = build()
    service, repo, wire, events, encodes = subject
    warm(subject)
    entered, proceed = threading.Event(), threading.Event()

    def block():
        entered.set()
        assert proceed.wait(3)

    target = wire if stage == "redis_get" else repo
    target.hooks[stage] = block
    with ThreadPoolExecutor(1) as pool:
        request = pool.submit(call, service)
        try:
            assert entered.wait(2)
            with pytest.raises(SearchError, match="^search_busy$"):
                call(service)
            assert len(encodes) == 1
        finally:
            proceed.set()
        assert request.result(timeout=3)["evidence"]
    assert repo.live is None


def test_hot_request_does_not_retokenize_or_read_dictionary(build, monkeypatch):
    from vka_core import local_search

    subject = build()
    service, repo, wire, events, encodes = subject
    warm(subject)

    def forbidden(*args, **kwargs):
        pytest.fail("hot cache hit retokenized query")

    monkeypatch.setattr(local_search, "query_terms", forbidden)
    assert call(service)["evidence"] and len(encodes) == 1


@pytest.mark.parametrize("kind", ["generation", "index_aba", "delete", "data_aba", "mode", "token"])
def test_fresh_request_after_revision_mode_or_token_change_cannot_reuse_old_cache(
    build, monkeypatch, kind
):
    subject = build()
    service, repo, wire, events, encodes = subject
    warm(subject)
    if kind == "mode":
        service.mode = "dense"
    elif kind == "token":
        service.cache.close()
        service.cache = CandidateCache(
            Path("/private/tmp/never-connect.sock"), TOKEN + "-rotated", client=wire
        )
        monkeypatch.setattr(service.cache, "_socket_is_private", lambda: True)
    else:
        mutation(repo, kind)
    assert call(service)["evidence"]
    assert len(encodes) == 2 and len(wire.values) == 2


@pytest.mark.parametrize(
    "failure,code,status",
    [
        ("status", "retrieval_unavailable", 503),
        ("acquire", "retrieval_unavailable", 503),
        ("final", "retrieval_unavailable", 503),
        ("release", "retrieval_unavailable", 503),
        ("legacy", "lexical_index_not_ready", 409),
        ("race", "snapshot_changed", 409),
    ],
)
def test_real_http_hot_errors_are_static_and_never_stale(build, failure, code, status):
    from fastapi.testclient import TestClient
    from vka_api.main import create_app
    from vka_core.config import Settings

    subject = build()
    service, repo, wire, events, encodes = subject
    warm(subject)
    if failure == "legacy":
        repo.lexical_profile = None
    elif failure == "race":
        wire.hooks["redis_get"] = lambda: mutation(repo, "delete")
    else:
        repo.failure = failure
    app = create_app(
        Settings(
            _env_file=None,
            api_search_enabled=True,
            api_owner_id="owner",
            api_token=TOKEN,
            database_url="host=/private/tmp/never-opened user=synthetic dbname=synthetic",
            search_model_root="/unused/model",
            search_assets="/unused/assets",
            search_retrieval_mode="hybrid",
        )
    )
    app.state.search_service = service
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 1)) as client:
        response = client.post(
            "/v1/topics/topic/search",
            json={"query": "合成ABC", "k": 2},
            headers={"Authorization": "Bearer " + TOKEN},
        )
    assert response.status_code == status and response.json() == {"error": {"code": code}}
    assert response.headers["cache-control"] == "no-store" and len(encodes) == 1
    assert "SYNTHETIC_PRIVATE" not in response.text


def test_actual_asgi_disconnected_hot_request_retains_http_and_search_slots(build):
    import asyncio
    import json

    from vka_api.local_http import LocalHTTP
    from vka_api.main import create_app
    from vka_core.config import Settings

    subject = build()
    service, repo, wire, events, encodes = subject
    warm(subject)
    entered, proceed = threading.Event(), threading.Event()

    def block():
        entered.set()
        assert proceed.wait(4)

    repo.hooks["final"] = block
    app = create_app(
        Settings(
            _env_file=None,
            api_search_enabled=True,
            api_owner_id="owner",
            api_token=TOKEN,
            database_url="host=/private/tmp/never-opened user=synthetic dbname=synthetic",
            search_model_root="/unused/model",
            search_assets="/unused/assets",
            search_retrieval_mode="hybrid",
        )
    )
    app.state.search_service = service

    async def exercise():
        sent = []

        async def request(path, output):
            body = json.dumps({"query": "合成ABC", "k": 2}).encode()

            async def receive():
                return {"type": "http.request", "body": body, "more_body": False}

            async def send(message):
                output.append(message)

            await app(
                dict(
                    type="http",
                    asgi={"version": "3.0"},
                    http_version="1.1",
                    method="GET" if path == "/health/live" else "POST",
                    scheme="http",
                    path=path,
                    raw_path=path.encode(),
                    query_string=b"",
                    root_path="",
                    headers=[
                        (b"host", b"127.0.0.1:8000"),
                        (b"authorization", ("Bearer " + TOKEN).encode()),
                        (b"content-type", b"application/json"),
                    ],
                    client=("127.0.0.1", 1),
                    server=("127.0.0.1", 8000),
                ),
                receive,
                send,
            )

        work = asyncio.create_task(request("/v1/topics/topic/search", sent))
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            middleware = app.middleware_stack
            while not isinstance(middleware, LocalHTTP):
                middleware = middleware.app
            assert middleware.in_flight == 1
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)
            assert middleware.in_flight == 1
            busy = []
            await request("/v1/topics/topic/search", busy)
            assert busy[0]["status"] == 429 and len(encodes) == 1
            health = []
            await asyncio.wait_for(request("/health/live", health), 0.5)
            assert health[0]["status"] == 200
        finally:
            proceed.set()
            await asyncio.gather(work, return_exceptions=True)
            middleware = app.middleware_stack
            while not isinstance(middleware, LocalHTTP):
                middleware = middleware.app
            async with asyncio.timeout(2):
                while middleware.in_flight:
                    await asyncio.sleep(0.005)
        assert sent == [] and repo.live is None
        assert service._slot.acquire(False)
        service._slot.release()

    asyncio.run(exercise())
