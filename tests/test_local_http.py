import asyncio
import json
import threading
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from vka_api.local_http import LocalHTTP
from vka_api.main import create_app
from vka_core.config import Settings
from vka_core.import_jobs import documents_from_bytes, load_documents

TOKEN = "synthetic-test-token_" * 2
DSN = "host=/private/tmp/unused user=test dbname=test"
AUTH = [(b"host", b"127.0.0.1:8000"), (b"authorization", ("Bearer " + TOKEN).encode())]


def settings(**kw):
    return Settings(**(dict(api_imports_enabled=True, api_token=TOKEN, database_url=DSN) | kw))


def test_byte_upload_matches_file_import(tmp_path):
    raw = b"\xef\xbb\xbf" + "cafe\u0301\r\n中文\r尾".encode()
    path = tmp_path / "synthetic.txt"
    path.write_bytes(raw)
    assert documents_from_bytes([dict(source_id="s", raw=raw)]) == load_documents(
        [dict(source_id="s", path=str(path))]
    )


@pytest.mark.parametrize("raw", [b"", b"\xff", b"\x00", b" " * 256, b"a" * 65537])
def test_invalid_uploaded_bytes_rejected(raw):
    with pytest.raises(ValueError):
        documents_from_bytes([dict(source_id="s", raw=raw)])


@pytest.mark.parametrize(
    "kw",
    [
        {"api_token": None},
        {"api_token": "short"},
        {"api_token": "x" * 129},
        {"api_token": "中" * 32},
        {"database_url": None},
        {"database_url": "dbname=test"},
        {"database_url": "bogus"},
        {"api_owner_id": "../x"},
        {"api_owner_id": "a\n"},
    ],
)
def test_enabling_api_requires_explicit_config(kw):
    with pytest.raises(ValidationError):
        settings(**kw)


def test_disabled_api_has_no_repository_or_business_routes():
    app = create_app(Settings())
    assert not hasattr(app.state, "import_repository")
    assert not any(path.startswith("/v1") for path in app.openapi()["paths"])


async def exchange(headers=AUTH, events=None, client=("127.0.0.1", 123), app=None):
    calls, sent = [], []

    async def endpoint(scope, receive, send):
        calls.append(await receive())
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    queue = list(events if events is not None else [{"type": "http.request", "body": b""}])

    async def receive():
        calls.append("receive")
        if not queue:
            await asyncio.sleep(1)
        return queue.pop(0)

    async def send(message):
        sent.append(message)

    middleware = app or LocalHTTP(endpoint, config=settings())
    await middleware(
        {
            "type": "http",
            "path": "/v1/topics/t/imports",
            "method": "POST",
            "headers": headers,
            "client": client,
        },
        receive,
        send,
    )
    return calls, sent, middleware


@pytest.mark.parametrize(
    "headers,client,status",
    [
        (AUTH[:1], ("127.0.0.1", 1), 401),
        (AUTH, ("192.0.2.3", 1), 403),
        (AUTH, None, 403),
        ([(b"host", b"evil:8000"), AUTH[1]], ("127.0.0.1", 1), 403),
        (AUTH + [(b"origin", b"null")], ("127.0.0.1", 1), 403),
        (AUTH + [(b"origin", b"http://evil")], ("127.0.0.1", 1), 403),
        (AUTH + [AUTH[1]], ("127.0.0.1", 1), 400),
        (AUTH + [AUTH[0]], ("127.0.0.1", 1), 400),
        (AUTH + [(b"content-length", b"3"), (b"content-length", b"3")], ("::1", 1), 400),
        (AUTH + [(b"content-length", b"3"), (b"transfer-encoding", b"chunked")], ("::1", 1), 400),
        (AUTH + [(b"content-length", b"-1")], ("::1", 1), 400),
        (AUTH + [(b"content-length", b"131073")], ("::1", 1), 413),
        (AUTH + [(b"content-encoding", b"gzip")], ("::1", 1), 415),
    ],
)
def test_rejects_before_receiving_or_dispatching(headers, client, status):
    calls, sent, middleware = asyncio.run(exchange(headers=headers, client=client))
    assert calls == [] and sent[0]["status"] == status
    assert (b"cache-control", b"no-store") in sent[0]["headers"]
    assert middleware.in_flight == 0


@pytest.mark.parametrize(
    "headers,events,status",
    [
        (
            AUTH,
            [
                {"type": "http.request", "body": b"x" * 70000, "more_body": True},
                {"type": "http.request", "body": b"y" * 70000},
            ],
            413,
        ),
        (AUTH + [(b"content-length", b"2")], [{"type": "http.request", "body": b""}], 400),
        (AUTH, [{"type": "http.request", "body": b"{}"}], 415),
    ],
)
def test_bad_bodies_never_reach_endpoint(headers, events, status):
    calls, sent, middleware = asyncio.run(exchange(headers=headers, events=events))
    assert all(call == "receive" for call in calls)
    assert sent[0]["status"] == status and middleware.in_flight == 0


def test_disconnect_and_timeout_release_slot(monkeypatch):
    calls, sent, m = asyncio.run(exchange(events=[{"type": "http.disconnect"}]))
    assert calls == ["receive"] and sent == [] and m.in_flight == 0
    monkeypatch.setattr("vka_api.local_http.BODY_SECONDS", 0.01)
    calls, sent, m = asyncio.run(exchange(events=[]))
    assert sent[0]["status"] == 408 and m.in_flight == 0


def test_same_origin_and_body_replay():
    headers = AUTH + [
        (b"origin", b"http://127.0.0.1:8000"),
        (b"content-type", b"application/json; charset=utf-8"),
    ]
    calls, sent, m = asyncio.run(exchange(headers, [{"type": "http.request", "body": b"{}"}]))
    assert calls[-1]["body"] == b"{}" and sent[0]["status"] == 200 and m.in_flight == 0


def test_eight_inflight_is_bounded_and_cancellation_releases():
    async def run():
        gate = asyncio.Event()

        async def blocking(scope, receive, send):
            await gate.wait()

        m = LocalHTTP(blocking, config=settings())
        running = [asyncio.create_task(exchange(app=m)) for _ in range(8)]
        await asyncio.sleep(0)
        assert m.in_flight == 8
        calls, sent, _ = await exchange(app=m)
        assert not calls and sent[0]["status"] == 503
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)
        assert m.in_flight == 8
        calls, sent, _ = await exchange(app=m)
        assert not calls and sent[0]["status"] == 503
        gate.set()
        for _ in range(10):
            await asyncio.sleep(0)
        assert m.in_flight == 0

    asyncio.run(run())


def test_db_thread_does_not_block_event_loop():
    started, release = threading.Event(), threading.Event()

    def read(*args):
        started.set()
        assert release.wait(2)
        return None

    async def run():
        app = create_app(settings())
        app.state.import_repository = SimpleNamespace(get_import_by_key=read)
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 123))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as c:
            pending = asyncio.create_task(
                c.get("/v1/topics/t/imports?key=k", headers={"Authorization": "Bearer " + TOKEN})
            )
            try:
                assert await asyncio.to_thread(started.wait, 1)
                response = await asyncio.wait_for(c.get("/health/live"), 0.2)
                assert response.status_code == 200
            finally:
                release.set()
                await pending

    asyncio.run(run())


def test_enabled_health_is_explicitly_unverified_and_openapi_is_secret_free():
    app = create_app(settings())
    with TestClient(app) as c:
        ready = c.get("/health/ready").json()
        assert ready["scope"] == "local_import_api_process"
        assert ready["dependencies"]["database"] == "configured_unverified"
        assert ready["product_ready"] is False
    schema = app.openapi()
    assert schema["components"]["securitySchemes"]["LocalBearer"]["scheme"] == "bearer"
    assert TOKEN not in json.dumps(schema) and DSN not in json.dumps(schema)
    assert schema["paths"]["/v1/topics/{topic_id}/imports"]["post"]["security"] == [
        {"LocalBearer": []}
    ]


def test_ipv6_host_and_default_http_port_are_canonical():
    m = LocalHTTP(None, config=settings(api_host="::1", api_port=80))
    assert m.hosts == {b"[::1]", b"[::1]:80"}
    assert m.origins == {b"http://[::1]", b"http://[::1]:80"}
    assert isinstance(settings().api_token, SecretStr)


def test_cli_never_trusts_proxy_headers_or_logs_business_requests(monkeypatch):
    import vka_api.main as main

    called = {}
    monkeypatch.setattr(main, "load_settings", settings)
    monkeypatch.setattr(main.uvicorn, "run", lambda app, **kw: called.update(kw))
    assert main.main() == 0
    assert called["proxy_headers"] is False and called["access_log"] is False


def test_unknown_routes_and_methods_have_static_private_errors():
    with TestClient(
        create_app(settings()),
        base_url="http://127.0.0.1:8000",
        client=("127.0.0.1", 1),
        headers={"Authorization": "Bearer " + TOKEN},
    ) as c:
        for method, path, status, code in [
            ("GET", "/v1/private-path-do-not-echo", 404, "not_found"),
            ("DELETE", "/v1/topics/t/imports", 405, "method_not_allowed"),
        ]:
            r = c.request(method, path)
            assert r.status_code == status and r.json() == {"error": {"code": code}}
            assert r.headers["cache-control"] == "no-store"
