"""Local boundary and public projection adversarial probes, no PG or model calls."""

import asyncio
import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.requests import Request
from vka_api.main import create_app
from vka_core.chat_stream import StreamError
from vka_core.config import Settings

TOKEN = "synthetic-chat-token_" * 2
CID = "11111111-1111-4111-8111-111111111111"
BASE = "/v1/topics/topic"
OPTIONS = dict(
    api_search_enabled=True,
    api_chat_enabled=True,
    database_url="host=/tmp/synthetic-absent user=synthetic dbname=synthetic",
    api_token=TOKEN,
    search_model_root="/tmp/synthetic-models",
    search_assets="/tmp/synthetic-assets",
    text_model_id="deepseek-flash",
)


@pytest.mark.parametrize("change_after_started", [False, True])
def test_sse_never_sends_previously_read_text_after_authority_changes(change_after_started):
    from vka_api.chat_routes import events

    async def scenario():
        valid = True
        reads = []

        def page(owner, topic, response, after, limit):
            reads.append(after)
            assert limit == 1
            if not valid:
                raise StreamError("authorization_changed")
            seq = int(after.rsplit(":", 1)[1]) + 1
            return {
                "events": [
                    {
                        "stream_id": CID,
                        "generation": 1,
                        "stream_seq": seq,
                        "kind": "started" if seq == 1 else "text",
                        "batch_seq": None if seq == 1 else 1,
                        "text": None if seq == 1 else "private synthetic answer",
                        "state": "running" if seq == 1 else None,
                    }
                ],
                "cursor": f"{CID}:1:{seq}",
                "done": seq == 2,
            }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        app = SimpleNamespace(
            state=SimpleNamespace(
                settings=SimpleNamespace(api_owner_id="owner"),
                chat_streams=SimpleNamespace(events=page),
            )
        )
        request = Request(
            {"type": "http", "app": app, "query_string": f"after={CID}:1:0".encode()}, receive
        )
        response = await events(request, "topic", CID)
        assert len(reads) == 1  # HTTP preflight has already read the first event.
        if change_after_started:
            first = await anext(response.body_iterator)
            assert '"kind":"started"' in first
        valid = False  # A committed authority change while network send was paused.
        remaining = [part async for part in response.body_iterator]
        assert remaining == [": resnapshot required\n\n"]
        assert "private synthetic answer" not in "".join(remaining)
        assert reads[-1] == f"{CID}:1:{int(change_after_started)}"

    asyncio.run(scenario())


@pytest.fixture
def api():
    app = create_app(Settings(**OPTIONS))
    repo = Mock()
    app.state.chat_repository = repo
    app.state.chat_service = Mock(runtime=None)
    app.state.chat_service.answer = AsyncMock()
    app.state.chat_streams = Mock()
    with TestClient(
        app,
        base_url="http://127.0.0.1:8000",
        client=("127.0.0.1", 123),
        headers={"Authorization": "Bearer " + TOKEN},
    ) as client:
        yield app, client, repo


@pytest.mark.parametrize(
    "key,value",
    [
        ("api_search_enabled", False),
        ("text_base_url", "https://elsewhere.invalid"),
        ("text_model_id", "unverified"),
        ("text_timeout_seconds", 121),
        ("text_max_output_tokens", 8193),
        ("text_api_key", "private newline\n"),
    ],
)
def test_chat_configuration_fails_closed_without_io(key, value):
    values = {**OPTIONS, key: value}
    with pytest.raises(ValidationError) as exc:
        Settings(**values)
    assert "private newline" not in str(exc.value)


def test_default_off_and_config_has_no_key_or_grant_side_effect(api):
    assert not Settings().api_chat_enabled
    app, client, repo = api
    r = client.get("/v1/chat/config")
    assert r.status_code == 200 and not r.json()["configured"]
    assert r.json()["model_id"] == "deepseek-flash"
    assert "key" not in r.text and "token" not in r.json()
    assert not repo.mock_calls
    assert all(
        operation["security"] == [{"LocalBearer": []}]
        for p, methods in app.openapi()["paths"].items()
        if p.startswith("/v1/")
        for operation in methods.values()
    )


@pytest.mark.parametrize(
    "endpoint",
    [
        "/v1/chat/config",
        BASE + "/conversations",
        "/v1/memories",
        BASE + "/model-policy",
        BASE + "/model-operations",
        f"{BASE}/responses/{CID}/events?after={CID}:1:0",
    ],
)
def test_authentication_runs_before_any_repository_work(api, endpoint):
    app, client, repo = api
    r = client.get(endpoint, headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401 and r.headers["cache-control"] == "no-store"
    assert not repo.mock_calls and not app.state.chat_streams.mock_calls


@pytest.mark.parametrize(
    "raw",
    [
        '{"key":"x","key":"y","question":"q"}',
        '{"key":"x","question":NaN}',
        '{"key":"x","question":"\\ud800"}',
        "[1,2]",
        "null",
        "{}",
        '{"key":"x","question":"q","owner_id":"other"}',
    ],
)
def test_adversarial_json_rejected_without_dispatch(api, raw):
    app, client, repo = api
    r = client.post(
        f"{BASE}/conversations/{CID}/responses",
        content=raw,
        headers={"Content-Type": "application/json"},
    )
    assert r.status_code in (400, 422)
    assert not app.state.chat_service.answer.await_count
    assert not repo.mock_calls


@pytest.mark.parametrize("suffix", ["?owner_id=other", "?after=x&after=y", "?after=%ZZ"])
def test_forbidden_or_ambiguous_query_rejected(api, suffix):
    _, client, repo = api
    assert client.get(BASE + "/conversations" + suffix).status_code == 400
    assert not repo.mock_calls


def test_changed_shape_or_driver_message_never_leaks(api):
    _, client, repo = api
    repo.summary.return_value = {"private": "secret-synthetic-dsn"}
    r = client.get(BASE + "/model-policy")
    assert r.status_code == 500 and "secret-synthetic" not in r.text
    repo.summary.side_effect = RuntimeError("private-synthetic-provider-body")
    r = client.get(BASE + "/model-policy")
    assert r.json() == {"error": {"code": "operation_failed"}}
    assert "private-synthetic" not in r.text


def test_profile_policy_denied_before_any_database_mutation(api):
    _, client, repo = api
    profile = client.get("/v1/chat/config").json()["profile"]
    spec = dict(
        profile,
        provider="deepseek",
        model_id="deepseek-flash",
        monthly_limit_microusd=1_000_000,
        topic_limit_microusd=1_000_000,
        call_limit_microusd=400_000,
        output_token_limit=1024,
        allowed_data=["question", "evidence"],
        expires_at="2026-11-06T00:00:00Z",
    )
    for field, value in (
        ("input_price_microusd_per_million", 1),
        ("input_token_limit", 100),
        ("model_id", "deepseek-v4-pro"),
    ):
        invalid = copy.deepcopy(spec)
        invalid[field] = value
        r = client.post(
            BASE + "/model-policy",
            json={"spec": invalid, "expected_owner_version": 0, "expected_grant_version": 0},
        )
        assert r.status_code == 422 and not repo.mock_calls
