"""The binary exception remains narrow and holds capacity through detached SQL."""

import asyncio

import pytest
from pydantic import ValidationError
from vka_api import local_http
from vka_core.config import Settings

TOKEN = "synthetic-token-" * 3
PATH = "/v1/topics/topic/source-uploads/source/key"


def config(**changes):
    return Settings(
        **(
            dict(
                api_imports_enabled=True,
                api_sources_enabled=True,
                database_url="host=/private/tmp/unused user=test dbname=test",
                api_token=TOKEN,
            )
            | changes
        )
    )


def scope(path=PATH, *, method="POST", auth=True, length=None, content_type=b"text/plain"):
    headers = [(b"host", b"127.0.0.1:8000"), (b"content-type", content_type)]
    if auth:
        headers.append((b"authorization", ("Bearer " + TOKEN).encode()))
    if length is not None:
        headers.append((b"content-length", str(length).encode()))
    return dict(
        type="http",
        path=path,
        method=method,
        headers=headers,
        client=("127.0.0.1", 123),
        query_string=b"",
    )


async def call(app, request, body=b"x"):
    messages, receives = [], []

    async def receive():
        receives.append(1)
        return dict(type="http.request", body=body, more_body=False)

    async def send(message):
        messages.append(message)

    await app(request, receive, send)
    return messages, receives


async def endpoint(scope, receive, send):
    await receive()
    await send(dict(type="http.response.start", status=200, headers=[]))
    await send(dict(type="http.response.body", body=b"ok"))


@pytest.mark.parametrize(
    "path,method,enabled,status",
    [
        (PATH, "POST", True, 200),
        (PATH, "GET", True, 413),
        (PATH, "POST", False, 413),
        (PATH + "/", "POST", True, 413),
        (PATH + "/extra", "POST", True, 413),
        ("/v1/topics/topic/collections", "POST", True, 413),
        ("/v1/topics/topic/source-uploads/../key", "POST", True, 413),
    ],
)
def test_large_body_exception_has_exact_route_method_and_feature(path, method, enabled, status):
    app = local_http.LocalHTTP(endpoint, config=config(api_sources_enabled=enabled))
    messages, _ = asyncio.run(call(app, scope(path, method=method), b"x" * 200000))
    assert messages[0]["status"] == status
    assert app.in_flight == app.source_uploads == 0


@pytest.mark.parametrize(
    "http_scope,status",
    [
        (scope(auth=False), 401),
        (scope(length=20 * 1024**2 + 1), 413),
        (scope(content_type=b"image/png"), 415),
        (scope() | {"query_string": b"owner=other"}, 400),
    ],
)
def test_rejected_large_upload_never_reads_body(http_scope, status):
    app = local_http.LocalHTTP(endpoint, config=config())
    messages, receives = asyncio.run(call(app, http_scope, b"private-placeholder"))
    assert messages[0]["status"] == status and receives == []
    assert app.in_flight == app.source_uploads == 0


def test_binary_body_timeout_releases_both_slots(monkeypatch):
    monkeypatch.setattr(local_http, "SOURCE_BODY_SECONDS", 0.01)

    async def run():
        app = local_http.LocalHTTP(endpoint, config=config())
        messages = []

        async def receive():
            await asyncio.sleep(1)

        async def send(message):
            messages.append(message)

        await app(scope(), receive, send)
        assert messages[0]["status"] == 408
        assert app.in_flight == app.source_uploads == 0

    asyncio.run(run())


def test_transport_cancel_does_not_release_binary_slot_before_handler_finishes():
    async def run():
        entered, release = asyncio.Event(), asyncio.Event()

        async def blocked(scope, receive, send):
            await receive()
            entered.set()
            await release.wait()
            await send(dict(type="http.response.start", status=200, headers=[]))
            await send(dict(type="http.response.body", body=b"ok"))

        app = local_http.LocalHTTP(blocked, config=config())
        first = asyncio.create_task(call(app, scope()))
        await entered.wait()
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        assert app.in_flight == app.source_uploads == 1
        messages, receives = await call(app, scope())
        assert messages[0]["status"] == 503 and receives == []
        release.set()
        for _ in range(10):
            await asyncio.sleep(0)
        assert app.in_flight == app.source_uploads == 0
        messages, _ = await call(app, scope())
        assert messages[0]["status"] == 200
        assert app.in_flight == app.source_uploads == 0

    asyncio.run(run())


def test_sources_cannot_bypass_base_api_configuration():
    with pytest.raises(ValidationError):
        Settings(api_sources_enabled=True)
    assert not Settings().api_sources_enabled
