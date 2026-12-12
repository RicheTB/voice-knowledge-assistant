import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from vka_api import discovery

PATH = "/v1/discovery/search"
BODY = dict(
    scope="private",
    topic="星海",
    query="星海 时装",
    intent="experience",
    language="zh",
    consent=True,
)


def client(key="mock", limit=1):
    app = FastAPI()
    discovery.install(app, key, limit)
    return TestClient(app)


@pytest.mark.parametrize(
    "changes",
    [
        {"query": "别的主题"},
        {"consent": 1},
        {"consent": False},
        {"query": "星海 a@b.cn"},
        {"unexpected": True},
        {"query": "星海\n内容"},
        {"language": []},
    ],
)
def test_denied(changes, monkeypatch):
    monkeypatch.setattr(discovery, "tavily", lambda *_: pytest.fail("unexpected external query"))
    assert client().post(PATH, json=BODY | changes).status_code == 422
    assert client(None).post(PATH, json=BODY).status_code == 503


def test_search(monkeypatch):
    calls = []

    async def provider(query, key):
        calls.append(query)
        return [
            dict(url="https://tieba.baidu.com/p/1", title="星海", content="时装不好看"),
            dict(url="https://store.example/item", title="星海", content="时装", sponsored=True),
            dict(url="https://127.0.0.1/", title="星海", content="时装"),
        ]

    monkeypatch.setattr(discovery, "tavily", provider)
    api = client()
    for intent in ["experience", "facts"]:
        response = api.post(PATH, json=BODY | dict(intent=intent))
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        items = response.json()["candidates"]
        assert [item["status"] for item in items] == ["keep", "ad"]
        assert items[0]["source_id"].startswith("web-")
    assert api.post(PATH, json=BODY | dict(query="星海 公告")).status_code == 429
    assert calls == [BODY["query"]]


def test_fail_closed(monkeypatch):
    async def fail(*args):
        raise httpx.ReadTimeout("sensitive")

    monkeypatch.setattr(discovery, "tavily", fail)
    api = client()
    response = api.post(PATH, json=BODY)
    assert response.status_code == 503 and "sensitive" not in response.text
    assert api.post(PATH, json=BODY).status_code == 429


def test_real_app(monkeypatch):
    from secrets import token_urlsafe

    from vka_api.main import create_app
    from vka_core.config import Settings

    token = token_urlsafe(32)
    cfg = Settings(
        _env_file=None,
        api_imports_enabled=True,
        api_sources_enabled=True,
        database_url="postgresql://tester@localhost/test",
        api_token=token,
    )
    calls = []

    async def fake(q, key):
        calls.append(q)
        return []

    monkeypatch.setattr(discovery, "tavily", fake)
    monkeypatch.delenv("VKA_SESSION_DISCOVERY_KEY", raising=False)
    auth = {"Authorization": "Bearer " + token}

    def api():
        return TestClient(
            create_app(cfg), base_url="http://127.0.0.1:8000", client=("127.0.0.1", 12345)
        )

    with api() as a:
        assert a.post(PATH, json=BODY, headers=auth).status_code == 503
    monkeypatch.setenv("VKA_SESSION_DISCOVERY_KEY", "mock")
    monkeypatch.setenv("VKA_SESSION_DISCOVERY_LIMIT", "1")
    with api() as a:
        assert a.post(PATH, json=BODY).status_code == 401
        assert a.post(PATH, json=BODY | dict(consent=False), headers=auth).status_code == 422
        assert a.post(PATH, json=BODY, headers=auth).status_code == 200
        assert a.post(PATH, json=BODY | dict(scope="another"), headers=auth).status_code == 429
    assert calls == [BODY["query"]]


def test_mixed_language():
    from vka_core.discovery_rank import rank

    item = dict(
        title="星海", content="星海 is a fun game with great costumes", url="https://example.org/"
    )
    assert rank("星海", "experience", "en", [item])[0]["status"] == "keep"


def test_provider_payload(monkeypatch):
    import asyncio
    import json

    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, stream=httpx.ByteStream(b'{"results":[]}'))

    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(handle), **kw)
    )
    assert asyncio.run(discovery.tavily("星海", "mock")) == []
    [request] = requests
    assert str(request.url) == "https://api.tavily.com/search"
    assert json.loads(request.content) == dict(
        query="星海",
        search_depth="basic",
        auto_parameters=False,
        max_results=10,
        include_answer=False,
        include_raw_content=False,
    )


def test_promo_hidden_in_discussion():
    from vka_core.discovery_rank import rank

    item = dict(title="星海广告太多", content="使用我的优惠码", url="https://example.org/")
    assert rank("星海", "experience", "zh", [item])[0]["status"] == "ad"


def test_expiry(monkeypatch):
    import asyncio

    callbacks = []
    original = asyncio.BaseEventLoop.call_later

    def schedule(loop, delay, callback, *args, **kwargs):
        if delay == 900:
            callbacks.append((callback, args))
            return None
        return original(loop, delay, callback, *args, **kwargs)

    async def provider(*args):
        return []

    monkeypatch.setattr(asyncio.BaseEventLoop, "call_later", schedule)
    monkeypatch.setattr(discovery, "tavily", provider)
    with client() as api:
        assert api.post(PATH, json=BODY).status_code == 200
        [(expire, args)] = callbacks
        expire(*args)
        assert api.post(PATH, json=BODY).status_code == 429
