"""Independent DEV009 core/ASGI/factory/shutdown probes.

Synthetic DB/model; a tiny real child uses a fake RSS observer.
Original failures and signed hashes: /private/tmp/vka-dev009-review.
"""

import asyncio
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from vka_api.local_http import LocalHTTP
from vka_api.main import create_app
from vka_core import local_encoding
from vka_core.config import Settings
from vka_core.embedding_eval import PROFILE
from vka_core.index_lifecycle import IndexRepository, IndexSnapshotChanged
from vka_core.local_encoding import EncodingError
from vka_core.local_search import SearchError, SearchService
from vka_core.vector_store import VectorError

G = "11111111-1111-4111-8111-111111111111"
G2 = "22222222-2222-4222-8222-222222222222"
LEASE_TOKEN = "33333333-3333-4333-8333-333333333333"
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
    score=0.9,
    owner_id="PRIVATE-SYNTHETIC",
    key="PRIVATE-SYNTHETIC",
)


class Repo:
    def __init__(self):
        self.events = []
        self.snapshot = dict(generation_id=G, profile_id=PROFILE, index_revision=1, data_revision=1)
        self.live = None
        self.on_search = lambda: None
        self.failure = None

    def check(self, stage, args):
        assert args[:2] == ("owner", "topic")
        self.events.append(stage)
        if stage == self.failure:
            raise VectorError("PRIVATE-SYNTHETIC-dsn-body-path")

    def status(self, *args):
        self.check("status", args)
        return dict(self.snapshot, active_generation_id=self.snapshot["generation_id"])

    def acquire(self, *args):
        self.check("acquire", args)
        assert args[2] == PROFILE
        self.live = dict(self.snapshot, lease_token=LEASE_TOKEN)
        return deepcopy(self.live)

    def search_leased(self, *args):
        self.check("search", args)
        self.on_search()
        return [deepcopy(ROW)]

    def resolve_current_snapshot(self, *args):
        self.check("final", args)
        if any((self.snapshot[k] != self.live[k] for k in self.snapshot)):
            raise IndexSnapshotChanged("changed")
        return [deepcopy(ROW)] if ID in args[4] else []

    def release(self, *args):
        self.check("release", args)
        assert args[2] == LEASE_TOKEN
        self.live = None
        return True


def setup():
    repo = Repo()

    def encoder(texts, root, assets, *, heartbeat, stop, wall_seconds):
        assert repo.events == ["status"] and repo.live is None
        assert heartbeat() and (not stop.is_set()) and (wall_seconds == 30)
        assert texts == ["合成查询"]
        repo.events.append("encode")
        return [[1.0] + [0.0] * 1023]

    service = SearchService(
        repo, Path("/abs/synthetic-model"), Path("/abs/synthetic-assets"), encoder=encoder
    )
    return (repo, service)


def search(service):
    return service.search("owner", "topic", "合成查询")


def test_order_encode_without_reader_and_fresh_body_projection():
    repo, service = setup()
    result = search(service)
    assert repo.events == ["status", "encode", "acquire", "search", "final", "release"]
    assert result["evidence"][0]["text"] == "合成"
    assert "PRIVATE-SYNTHETIC" not in json.dumps(result)
    assert "lease_token" not in json.dumps(result) and repo.live is None


@pytest.mark.parametrize(
    "field,value,code",
    [("generation_id", None, "index_not_ready"), ("profile_id", "other", "profile_mismatch")],
)
def test_unready_never_encodes_or_leases(field, value, code):
    repo, service = setup()
    repo.snapshot[field] = value
    with pytest.raises(SearchError, match="^" + code + "$"):
        search(service)
    assert repo.events == ["status"]


@pytest.mark.parametrize("stage", ["status", "acquire", "search", "final", "release"])
def test_storage_failure_static_and_cleanup(stage):
    repo, service = setup()
    repo.failure = stage
    with pytest.raises(SearchError, match="^retrieval_unavailable$"):
        search(service)
    if stage in ("search", "final", "release"):
        assert repo.events[-1] == "release"
    assert service._slot.acquire(False)
    service._slot.release()


@pytest.mark.parametrize("mutation", ["switch", "aba", "delete", "update", "data_aba"])
def test_mutation_between_search_and_final_cannot_deliver(mutation):
    repo, service = setup()

    def change():
        if mutation == "switch":
            repo.snapshot.update(generation_id=G2, index_revision=2)
        elif mutation == "aba":
            repo.snapshot["index_revision"] += 2
        else:
            repo.snapshot["data_revision"] += 2 if mutation == "data_aba" else 1

    repo.on_search = change
    with pytest.raises(SearchError, match="^snapshot_changed$"):
        search(service)
    assert repo.events[-1] == "release" and repo.live is None


def test_switch_during_encode_reads_latest_generation_without_retry():
    repo, service = setup()
    original = service.encoder

    def encode(*args, **kw):
        result = original(*args, **kw)
        repo.snapshot.update(generation_id=G2, index_revision=2)
        return result

    service.encoder = encode
    assert search(service)["snapshot"]["generation_id"] == G2
    assert repo.events.count("encode") == 1


@pytest.mark.parametrize(
    "field,value", [("generation_id", G2), ("index_revision", 3), ("data_revision", 2)]
)
def test_resolve_compares_every_revision_and_releases(field, value):
    repo, service = setup()
    old = {k: v for k, v in repo.snapshot.items() if k != "profile_id"}
    old[field] = value
    with pytest.raises(SearchError, match="^snapshot_changed$"):
        service.resolve("owner", "topic", old, [ID])
    assert repo.events == ["status", "acquire", "release"] and repo.live is None


def test_resolve_unknown_same_snapshot_has_missing_without_encoding():
    repo, service = setup()
    snap = {k: v for k, v in repo.snapshot.items() if k != "profile_id"}
    result = service.resolve("owner", "topic", snap, ["c" * 64])
    assert result["missing_chunk_ids"] == ["c" * 64] and result["evidence"] == []
    assert repo.events == ["status", "acquire", "final", "release"]


def test_search_slot_covers_final_release_and_close_cancels_encoder():
    repo, service = setup()
    entered, exit_gate = (threading.Event(), threading.Event())
    release = repo.release

    def blocking_release(*args):
        entered.set()
        assert exit_gate.wait(3)
        return release(*args)

    repo.release = blocking_release
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(search, service)
        try:
            assert entered.wait(2)
            with pytest.raises(SearchError, match="^search_busy$"):
                search(service)
        finally:
            exit_gate.set()
        assert future.result()["evidence"]
    service.close()
    with pytest.raises(SearchError, match="^retrieval_unavailable$"):
        search(service)


@pytest.mark.parametrize("failure", ["encode", "shutdown"])
def test_encoding_failure_no_reader_leak(failure):
    repo, service = setup()

    def encoder(*args, **kw):
        if failure == "shutdown":
            service.close()
        raise EncodingError("PRIVATE-SYNTHETIC")

    service.encoder = encoder
    with pytest.raises(SearchError, match="^encoding_unavailable$"):
        search(service)
    assert repo.events == ["status"] and repo.live is None


@pytest.mark.parametrize("change", ["active", "index", "data", "expiry", "none"])
def test_real_final_method_locks_checks_snapshot_and_checks_lease_after_query(change):
    repo = IndexRepository("host=/private/tmp/unused user=synthetic dbname=synthetic")
    events = []
    lease = dict(generation_id=UUID(G), index_revision=1, data_revision=1)
    state = dict(active_generation_id=UUID(G), index_revision=1, data_revision=1)
    if change == "active":
        state["active_generation_id"] = UUID(G2)
    if change == "index":
        state["index_revision"] = 3
    if change == "data":
        state["data_revision"] = 3

    class Conn:
        def execute(self, query, args):
            if query == "SELECT to_regclass('vka_source.items') IS NOT NULL AS available":
                assert args == ()
                return SimpleNamespace(fetchone=lambda: {"available": True})
            events.append("query")
            assert args[2:4] == ("owner", "topic")
            return SimpleNamespace(fetchall=lambda: [ROW])

    @contextmanager
    def transaction():
        events.append("begin")
        yield Conn()
        events.append("commit")

    def check_lease(*args):
        assert events[1] == "lock"
        if change == "expiry" and "query" in events:
            raise VectorError("expired")
        events.append("lease")
        return (lease, "g_" + UUID(G).hex)

    repo._transaction = transaction
    repo._lock_scope = lambda *args: events.append("lock")
    repo._lease = check_lease
    repo._scope = lambda *args: state

    def call():
        return repo.resolve_current_snapshot("owner", "topic", LEASE_TOKEN, PROFILE, [ID])

    if change in ("active", "index", "data"):
        with pytest.raises(IndexSnapshotChanged):
            call()
        assert "query" not in events
    elif change == "expiry":
        with pytest.raises(VectorError):
            call()
        assert "commit" not in events
    else:
        assert call()[0]["text"] == "合成"
        assert events == ["begin", "lock", "lease", "query", "lease", "commit"]


LEASE = LEASE_TOKEN
TOKEN = "synthetic-review-token-not-a-secret-0123456789"
AUTH = [
    (b"host", b"127.0.0.1:8000"),
    (b"authorization", ("Bearer " + TOKEN).encode()),
    (b"content-type", b"application/json"),
]


def config(**kw):
    return Settings(
        _env_file=None,
        **dict(
            api_search_enabled=True,
            api_token=TOKEN,
            api_owner_id="owner",
            database_url="host=/private/tmp/never-opened user=synthetic dbname=synthetic",
            search_model_root="/abs/synthetic-model",
            search_assets="/abs/synthetic-assets",
        )
        | kw,
    )


def make_client(app):
    return TestClient(
        app,
        base_url="http://127.0.0.1:8000",
        client=("127.0.0.1", 1),
        headers={"Authorization": "Bearer " + TOKEN},
    )


def test_enabled_and_disabled_factories_startup_auth_make_no_io(monkeypatch):
    import subprocess

    import psycopg
    from vka_core import embedding_eval, model_assets

    def forbidden(*args, **kw):
        pytest.fail("Factory/startup/unauthorized request performed forbidden I/O")

    for target, name in [
        (psycopg, "connect"),
        (subprocess, "Popen"),
        (embedding_eval, "BgeM3Encoder"),
        (model_assets, "verify_assets"),
    ]:
        monkeypatch.setattr(target, name, forbidden)
    original_stat, original_open = (Path.stat, Path.open)

    def stat(path, *args, **kw):
        if str(path).startswith("/abs/synthetic"):
            forbidden()
        return original_stat(path, *args, **kw)

    def open_(path, *args, **kw):
        if str(path).startswith("/abs/synthetic"):
            forbidden()
        return original_open(path, *args, **kw)

    monkeypatch.setattr(Path, "stat", stat)
    monkeypatch.setattr(Path, "open", open_)
    enabled = create_app(config())
    with make_client(enabled) as c:
        assert c.get("/health/live").status_code == 200
        r = c.post(
            "/v1/topics/topic/search", json={"query": "合成"}, headers={"Authorization": "wrong"}
        )
        assert r.status_code == 401
        assert r.json() == {"error": {"code": "unauthorized"}}
    disabled = create_app(Settings(_env_file=None))
    with make_client(disabled) as c:
        assert c.post("/v1/topics/topic/search", json={"query": "合成"}).status_code == 404


@pytest.mark.parametrize(
    "raw,path",
    [
        (b'{"query":"first","query":"second"}', "/search"),
        (b'{"query":"ok","k":NaN}', "/search"),
        (b'{"query":"ok","k":1e999}', "/search"),
        (b'{"query":"ok","owner":"other"}', "/search"),
        (b'{"query":"ok","k":true}', "/search"),
        (b'{"query":"\\ud800"}', "/search"),
        (b'{"query":"\\u0000"}', "/search"),
        ('{"query":"合成"}'.encode("utf-16"), "/search"),
        (json.dumps({"query": " " * 4096 + "x"}).encode(), "/search"),
        (b'{"query":"ok"}', "/search?query=private"),
        (
            json.dumps(
                {
                    "snapshot": {
                        "generation_id": G,
                        "index_revision": 1,
                        "data_revision": 1,
                        "profile_id": PROFILE,
                    },
                    "chunk_ids": [ID],
                }
            ).encode(),
            "/evidence/resolve",
        ),
        (
            json.dumps(
                {
                    "snapshot": {"generation_id": G, "index_revision": True, "data_revision": 1},
                    "chunk_ids": [ID],
                }
            ).encode(),
            "/evidence/resolve",
        ),
        (
            json.dumps(
                {
                    "snapshot": {"generation_id": G, "index_revision": 1, "data_revision": 1},
                    "chunk_ids": [ID, ID],
                }
            ).encode(),
            "/evidence/resolve",
        ),
    ],
)
def test_strict_boundary_before_service(raw, path):
    calls = []

    def unexpected(*args):
        calls.append(args)
        raise AssertionError("dispatch")

    app = create_app(config())
    app.state.search_service = SimpleNamespace(
        search=unexpected, resolve=unexpected, close=lambda: None
    )
    with make_client(app) as c:
        r = c.post(
            "/v1/topics/topic" + path, content=raw, headers={"Content-Type": "application/json"}
        )
        assert r.status_code in (400, 422), r.text
        assert set(r.json()) == {"error"} and r.headers["cache-control"] == "no-store"
        assert not calls


@pytest.mark.parametrize("stage", ["status", "acquire", "search", "final", "release"])
def test_real_route_static_storage_errors_do_not_log_or_return_private_data(stage, caplog, capfd):
    repo = Repo()
    repo.failure = stage
    service = SearchService(
        repo,
        Path("/abs/synthetic-model"),
        Path("/abs/synthetic-assets"),
        encoder=lambda *args, **kw: [[1.0] + [0.0] * 1023],
    )
    app = create_app(config())
    app.state.search_service = service
    with make_client(app) as c:
        r = c.post("/v1/topics/topic/search", json={"query": "PRIVATE-SYNTHETIC-question"})
        assert r.status_code == 503 and r.json() == {"error": {"code": "retrieval_unavailable"}}
        assert r.headers["cache-control"] == "no-store"
    captured = capfd.readouterr()
    assert "PRIVATE-SYNTHETIC" not in r.text + caplog.text + captured.out + captured.err


@pytest.mark.parametrize("query_failure", [False, True])
def test_actual_one_query_eight_http_and_cancelled_transport_hold_slots(query_failure):
    encode_started = threading.Event()
    release = threading.Event()
    resolves = []
    encodes = []

    class ConcurrentRepo(Repo):
        def acquire(self, *args):
            self.check("acquire", args)
            return dict(self.snapshot, lease_token=LEASE)

        def resolve_current_snapshot(self, *args):
            self.check("final", args)
            resolves.append(1)
            assert release.wait(5)
            return [deepcopy(ROW)]

        def release(self, *args):
            self.check("release", args)
            return True

    repo = ConcurrentRepo()

    def encoder(*args, **kw):
        encodes.append(1)
        encode_started.set()
        assert release.wait(5)
        if query_failure:
            raise VectorError("PRIVATE-SYNTHETIC")
        return [[1.0] + [0.0] * 1023]

    app = create_app(config())
    app.state.search_service = SearchService(
        repo, Path("/abs/synthetic-model"), Path("/abs/synthetic-assets"), encoder=encoder
    )

    async def run():
        sent = []

        async def request(path, payload=None, store=None):
            body = json.dumps(payload or {}).encode()

            async def receive():
                return {"type": "http.request", "body": body, "more_body": False}

            async def send(msg):
                (sent if store is None else store).append(msg)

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
                    headers=AUTH,
                    client=("127.0.0.1", 12),
                    server=("127.0.0.1", 8000),
                ),
                receive,
                send,
            )

        query = asyncio.create_task(request("/v1/topics/topic/search", {"query": "合成"}))
        tasks = [query]
        try:
            assert await asyncio.to_thread(encode_started.wait, 2)
            probe = []
            await request("/v1/topics/topic/search", {"query": "合成"}, probe)
            assert probe[0]["status"] == 429 and len(encodes) == 1
            payload = dict(
                snapshot=dict(generation_id=G, index_revision=1, data_revision=1), chunk_ids=[ID]
            )
            tasks += [
                asyncio.create_task(request("/v1/topics/topic/evidence/resolve", payload))
                for _ in range(7)
            ]
            async with asyncio.timeout(2):
                while len(resolves) < 7:
                    await asyncio.sleep(0.005)
            middleware = app.middleware_stack
            while not isinstance(middleware, LocalHTTP):
                middleware = middleware.app
            assert middleware.in_flight == 8
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            assert middleware.in_flight == 8
            full = []
            await request("/v1/topics/topic/search", {"query": "合成"}, full)
            assert full[0]["status"] == 503 and len(encodes) == 1
            health = []
            await asyncio.wait_for(request("/health/live", store=health), 0.5)
            assert health[0]["status"] == 200
        finally:
            release.set()
            await asyncio.gather(*tasks, return_exceptions=True)
            middleware = app.middleware_stack
            while not isinstance(middleware, LocalHTTP):
                middleware = middleware.app
            async with asyncio.timeout(2):
                while middleware.in_flight:
                    await asyncio.sleep(0.005)
        assert sent == []
        assert app.state.search_service._slot.acquire(False)
        app.state.search_service._slot.release()

    asyncio.run(run())


def test_app_service_shutdown_reaps_encoder_before_freeing_full_query_slot(monkeypatch, tmp_path):
    children = []
    directories = []
    real_start = local_encoding._start_child
    real_mkdtemp = local_encoding.tempfile.mkdtemp
    started = threading.Event()

    def make_dir(**kw):
        path = real_mkdtemp(dir=tmp_path, **kw)
        directories.append(Path(path))
        return path

    def start(cmd):
        child = real_start(cmd)
        children.append(child)
        started.set()
        return child

    monkeypatch.setattr(local_encoding.tempfile, "mkdtemp", make_dir)
    monkeypatch.setattr(local_encoding, "_start_child", start)
    monkeypatch.setattr(
        local_encoding,
        "_child_command",
        lambda *args: [sys.executable, "-c", "import time; time.sleep(10)"],
    )
    monkeypatch.setattr(local_encoding, "_sample_rss", lambda *args: 1024)
    repo = Repo()
    service = SearchService(
        repo, Path("/abs/unused"), Path("/abs/unused"), encoder=local_encoding.encode_vectors
    )
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(service.search, "owner", "topic", "合成查询")
        try:
            assert started.wait(2)
            assert children[0].poll() is None
            with pytest.raises(SearchError, match="^search_busy$"):
                service.search("owner", "topic", "重复查询")
            service.close()
            with pytest.raises(SearchError, match="^encoding_unavailable$"):
                future.result(timeout=3)
        finally:
            service.close()
    assert children[0].poll() is not None
    assert all((not directory.exists() for directory in directories))
    assert not any((t.name == "vka-encoding-watchdog" for t in threading.enumerate()))
    assert repo.events == ["status"] and repo.live is None
    assert service._slot.acquire(False)
    service._slot.release()
    with pytest.raises(SearchError, match="^retrieval_unavailable$"):
        service.search("owner", "topic", "关闭后查询")
