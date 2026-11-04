"""Independent boundary probes. Real ASGI/routes; no sockets, DB, or model IO."""

import asyncio
import os
import threading
from types import SimpleNamespace

import httpx
import pytest
from vka_api.main import create_app
from vka_core.config import Settings
from vka_core.queue import QueueError

TOKEN = "review-synthetic-token_" * 2
AUTH = {"Authorization": "Bearer " + TOKEN}


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    for key in os.environ:
        if key.upper().startswith("VKA_"):
            monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)

    def forbidden(*args, **kwargs):
        raise AssertionError("DB/network IO forbidden in offline review")

    monkeypatch.setattr("psycopg.connect", forbidden)
    monkeypatch.setattr("socket.socket.connect", forbidden)


@pytest.fixture
def app(tmp_path):
    root = tmp_path / "dist"
    root.mkdir()
    (root / "assets").mkdir()
    (root / "index.html").write_text("<!doctype html><title>synthetic</title>")
    (root / "assets" / "entry-a.js").write_text('console.log("synthetic")')
    (root / "assets" / "entry-a.css").write_text("body{color:black}")
    (tmp_path / "secret.js").write_text("PRIVATE_SENTINEL")
    (root / "assets" / "escape.js").symlink_to(tmp_path / "secret.js")
    config = Settings(
        _env_file=None,
        api_workspace_enabled=True,
        api_imports_enabled=True,
        api_search_enabled=True,
        api_token=TOKEN,
        api_owner_id="review-owner",
        database_url="host=/private/tmp/NEVER_CONNECT dbname=review user=review",
        web_dist=root,
        search_model_root=tmp_path / "absent-model",
        search_assets=tmp_path / "absent-assets",
    )
    return create_app(config)


def run(app, callback, client=("127.0.0.1", 123)):
    async def scenario():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=client), base_url="http://127.0.0.1:8000"
        ) as c:
            await callback(c)

    asyncio.run(scenario())


def test_factory_no_db_model_or_build_io(app):
    assert app.state.workspace_repository is not None
    assert not app.state.settings.search_model_root.exists()
    assert "/v1/topics" in app.openapi()["paths"]


@pytest.mark.parametrize(
    "path",
    ["/app", "/app/", "/app/index.html", "/app/assets/entry-a.js", "/app/assets/entry-a.css"],
)
def test_public_shell_get_head_csp(app, path):
    async def check(c):
        for method in ("GET", "HEAD"):
            r = await c.request(method, path)
            assert r.status_code == 200
            assert r.headers["cache-control"] == "no-store"
            assert r.headers["x-content-type-options"] == "nosniff"
            assert "script-src 'self'" in r.headers["content-security-policy"]
            assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
            assert r.headers["referrer-policy"] == "no-referrer"
            if method == "HEAD":
                assert not r.content

    run(app, check)


@pytest.mark.parametrize(
    "path",
    [
        "/app/assets/escape.js",
        "/app/%2e%2e/secret.js",
        "/app/assets/%2e%2e/%2e%2e/secret.js",
        "/app/%252e%252e/secret.js",
        "/app/assets/entry-a.js.map",
        "/app/.env",
        "/app/assets/nested/entry.js",
        "/app/assets/x%5cy.js",
        "/app/assets/x%00.js",
    ],
)
def test_no_unlisted_or_escaped_files(app, path):
    async def check(c):
        r = await c.get(path)
        if "%00" in path:
            assert r.status_code == 400 and r.json() == {"error": {"code": "invalid_path"}}
        else:
            assert r.status_code in (404, 503)
        assert "PRIVATE_SENTINEL" not in r.text

    run(app, check)


@pytest.mark.parametrize(
    "kwargs,status",
    [
        ({"headers": {"Host": "evil.test:8000"}}, 403),
        ({"headers": {"Origin": "null"}}, 403),
        ({"headers": {"Origin": "http://evil.test"}}, 403),
        ({"params": {"token": TOKEN}}, 400),
        ({"content": b"body"}, 400),
        ({"headers": {"Content-Length": "131073"}}, 413),
        ({"headers": {"Content-Encoding": "gzip"}}, 415),
    ],
)
def test_public_shell_keeps_transport_boundary(app, kwargs, status):
    async def check(c):
        r = await c.request("GET", "/app/", **kwargs)
        assert r.status_code == status
        assert TOKEN not in r.text

    run(app, check)


def test_public_shell_peer_methods_and_business_auth(app):
    async def remote(c):
        assert (await c.get("/app/")).status_code == 403

    run(app, remote, ("192.0.2.1", 123))

    async def local(c):
        for method in ("POST", "OPTIONS", "PUT", "DELETE"):
            r = await c.request(method, "/app/")
            assert r.status_code == 405 and r.headers["allow"] == "GET, HEAD"
        for path in (
            "/v1/topics",
            "/v1/topics/t/sources",
            "/v1/topics/t/jobs",
            "/v1/topics/t/imports?key=k",
        ):
            assert (await c.get(path)).status_code == 401

    run(app, local)


def test_owner_query_and_output_whitelist(app):
    seen = []

    def topics(owner, after):
        seen.append((owner, after))
        return {"topics": [], "next_after": None}

    app.state.workspace_repository = SimpleNamespace(topics=topics)

    async def check(c):
        assert (await c.get("/v1/topics?after=A-1", headers=AUTH)).status_code == 200
        assert seen == [("review-owner", "A-1")]
        for q in (
            "owner_id=attacker",
            "after=a&after=b",
            "after=",
            "after=%",
            "after=%FF",
            "after=%0A",
            "after=中文",
        ):
            assert (await c.get("/v1/topics?" + q, headers=AUTH)).status_code == 400
        assert len(seen) == 1
        app.state.workspace_repository.topics = lambda *a: {
            "topics": [],
            "next_after": None,
            "payload": "PRIVATE_SENTINEL",
        }
        r = await c.get("/v1/topics", headers=AUTH)
        assert r.status_code == 500 and "PRIVATE_SENTINEL" not in r.text

    run(app, check)


def test_unknown_mutation_read_failure_and_strict_input(app):
    def fail(*a):
        raise QueueError("PRIVATE_SENTINEL")

    app.state.workspace_repository = SimpleNamespace(create_topic=fail, topics=fail)

    async def check(c):
        r = await c.post("/v1/topics", headers=AUTH, json={"topic_id": "t", "name": "名字"})
        assert r.status_code == 503 and r.json()["error"]["code"] == "storage_outcome_unknown"
        r = await c.get("/v1/topics", headers=AUTH)
        assert r.status_code == 503 and r.json()["error"]["code"] == "storage_unavailable"
        for body in (
            {"topic_id": "t", "name": "x", "owner_id": "attacker"},
            {"topic_id": "t", "name": "x\x00y"},
            {"topic_id": "t", "name": "x" * 81},
        ):
            assert (await c.post("/v1/topics", headers=AUTH, json=body)).status_code == 422
        r = await c.post(
            "/v1/topics",
            headers=AUTH | {"Content-Type": "application/json"},
            content=b'{"topic_id":"t","name":"x","name":"y"}',
        )
        assert r.status_code == 400

    run(app, check)


def test_cancelled_catalogue_read_retains_all_eight_slots(app):
    gate = threading.Event()
    started = []

    def topics(*args):
        started.append(1)
        assert gate.wait(5)
        return {"topics": [], "next_after": None}

    app.state.workspace_repository = SimpleNamespace(topics=topics)

    async def check(c):
        pending = [asyncio.create_task(c.get("/v1/topics", headers=AUTH)) for _ in range(8)]
        try:
            for _ in range(200):
                if len(started) == 8:
                    break
                await asyncio.sleep(0.005)
            assert len(started) == 8
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            assert (await c.get("/v1/topics", headers=AUTH)).status_code == 503
            assert (await c.get("/app/")).status_code == 503
            assert (await c.get("/health/live")).status_code == 200
        finally:
            gate.set()
            await asyncio.gather(*pending, return_exceptions=True)
            for _ in range(200):
                if (await c.get("/app/")).status_code == 200:
                    break
                await asyncio.sleep(0.005)
            else:
                pytest.fail("capacity did not recover")

    run(app, check)
