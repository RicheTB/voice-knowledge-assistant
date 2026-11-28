"""Actual ASGI/PG/search/SDK integration, explicit synthetic HTTP model transport."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from vka_api.main import create_app
from vka_core.agent_runtime import AgentRuntime
from vka_core.billing import BillingRepository
from vka_core.chat_store import ChatRepository
from vka_core.config import Settings
from vka_core.import_jobs import documents_from_bytes
from vka_core.index_lifecycle import IndexRepository
from vka_core.workspace import WorkspaceRepository

TOKEN = "synthetic-local-token_" * 2
BASE = "/v1/topics/topic"


@pytest.fixture
def api(pg_dsn):
    workspace = WorkspaceRepository(pg_dsn)
    workspace.migrate()
    workspace.create_topic("owner", "topic", "合成测试主题")
    workspace.create_topic("other", "topic", "other")
    workspace.submit(
        "owner",
        "topic",
        documents_from_bytes([{"source_id": "pg", "raw": "PostgreSQL用于保存项目资料。".encode()}]),
        "source-key",
    )
    claim = workspace.claim_import("worker")
    workspace.publish(claim["id"], claim["lease_token"], [[1.0] + [0.0] * 1023])
    ChatRepository(pg_dsn).migrate()
    BillingRepository(pg_dsn).migrate()
    app = create_app(
        Settings(
            api_imports_enabled=True,
            api_search_enabled=True,
            api_chat_enabled=True,
            database_url=pg_dsn,
            api_token=TOKEN,
            api_owner_id="owner",
            search_model_root=Path("/synthetic-unused"),
            search_assets=Path("/synthetic-unused"),
            text_model_id="deepseek-flash",
        )
    )
    app.state.search_service.encoder = lambda *a, **kw: [[1.0] + [0.0] * 1023]
    calls = []
    behavior = {"mode": "success", "action": None}

    def handler(request):
        assert str(request.url) == "https://api.deepseek.com/chat/completions"
        payload = json.loads(json.loads(request.content)["messages"][-1]["content"])
        calls.append(payload)
        if behavior["action"]:
            behavior["action"]()
        if behavior["mode"] == "timeout":
            raise httpx.ReadTimeout("synthetic-private-provider")
        ev = payload["evidence"][0]
        content = {
            "status": "answered",
            "answer": "项目资料由PostgreSQL保存。",
            "citations": [{"chunk_id": ev["chunk_id"], "quote": "用于保存项目资料"}],
        }
        if behavior["mode"] == "unsupported_time":
            content["answer"] = "资料于 19:35 开放。"
        if behavior["mode"] == "bad_quote":
            content["citations"][0]["quote"] = "不存在的原文"
        if behavior["mode"] == "abstained":
            content = {
                "status": "insufficient_evidence",
                "answer": "合成错误断言：资料保存在火星，自动采集已完成。",
                "citations": [],
            }
        return httpx.Response(
            200,
            json={
                "id": "synthetic",
                "object": "chat.completion",
                "created": 1,
                "model": "deepseek-flash",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(content, ensure_ascii=False),
                        },
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 40, "total_tokens": 140},
            },
        )

    app.state.chat_service.runtime = AgentRuntime(
        model_id="deepseek-flash",
        base_url="https://api.deepseek.com",
        api_key="synthetic-not-a-key",
        transport=httpx.MockTransport(handler),
    )
    with TestClient(
        app,
        base_url="http://127.0.0.1:8000",
        client=("127.0.0.1", 123),
        headers={"Authorization": "Bearer " + TOKEN},
    ) as client:
        cid = str(uuid4())
        created = client.post(
            BASE + "/conversations", json={"conversation_id": cid, "title": "测试"}
        )
        assert created.status_code == 200, created.text
        yield app, client, cid, calls, behavior, pg_dsn


def grant(api, *, data=None, call_limit=400_000):
    client = api[1]
    profile = client.get("/v1/chat/config").json()["profile"]
    spec = {
        **profile,
        "provider": "deepseek",
        "model_id": "deepseek-flash",
        "monthly_limit_microusd": 10_000_000,
        "topic_limit_microusd": 10_000_000,
        "call_limit_microusd": call_limit,
        "output_token_limit": 1024,
        "allowed_data": data
        or ["question", "evidence", "history", "profile_memory", "topic_memory"],
        "expires_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
    }
    r = client.post(
        BASE + "/model-policy",
        json={"spec": spec, "expected_owner_version": 0, "expected_grant_version": 0},
    )
    assert r.status_code == 200, r.text
    return spec


def ask(api, key="question-1", *, question="项目资料存在哪里？"):
    return api[1].post(
        f"{BASE}/conversations/{api[2]}/responses",
        json={"key": key, "question": question},
    )


def test_authorized_roundtrip_full_history_reconnect_and_sse(api):
    _, client, cid, calls, _, _ = api
    before = client.get(BASE + "/model-policy").json()
    assert before["grant"] is None and before["monthly_limit_microusd"] is None
    grant(api)
    first = ask(api)
    assert first.status_code == 200, first.text
    response = first.json()["response"]
    assert response["state"] == "succeeded", response
    rid = response["response_id"]
    second = ask(api)
    assert second.json() == first.json() and len(calls) == 1
    get = client.get(f"{BASE}/conversations/{cid}/responses/by-key?key=question-1")
    assert get.json() == first.json()
    snap = client.get(f"{BASE}/responses/{rid}/snapshot")
    assert snap.status_code == 200, snap.text
    assert snap.json()["text"] == response["result"]["answer"]
    stream = client.get(f"{BASE}/responses/{rid}/events", params={"after": rid + ":1:0"})
    assert stream.status_code == 200 and stream.headers["cache-control"] == "no-store"
    events = [
        json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")
    ]
    assert [e["kind"] for e in events] == ["started", "text", "terminal"]
    assert events[1]["text"] == snap.json()["text"]
    assert (
        client.get(f"{BASE}/responses/{rid}/events", params={"after": rid + ":1:9"}).status_code
        == 409
    )
    history = client.get(f"{BASE}/conversations/{cid}/history").json()
    assert [m["role"] for m in history["messages"]] == ["user", "assistant"]
    ledger = client.get(BASE + "/model-policy").json()
    assert ledger["spent"] == 78 and ledger["reserved"] == 0
    operations = client.get(BASE + "/model-operations").json()["operations"]
    assert len(operations) == 1 and operations[0]["state"] == "settled"
    assert "dispatch_token" not in stream.text + json.dumps(operations)


@pytest.mark.parametrize("denial", ["missing", "budget", "scope"])
def test_no_authorized_admission_means_no_provider_request(api, denial):
    if denial != "missing":
        grant(
            api,
            data=["question"] if denial == "scope" else None,
            call_limit=1 if denial == "budget" else 400_000,
        )
    response = ask(api)
    assert response.status_code == 200, response.text
    assert response.json()["response"]["state"] == "failed"
    assert api[3] == []
    assert api[1].get(BASE + "/model-operations").json()["operations"] == []


@pytest.mark.parametrize("mutation", ["revoke", "memory", "source", "cancel"])
def test_inflight_mutation_blocks_text_but_settles_known_usage(api, mutation):
    app, client, cid, calls, behavior, dsn = api
    grant(api)
    repo = app.state.chat_repository

    def change():
        if mutation == "revoke":
            repo.revoke("owner", "topic", 1)
        elif mutation == "memory":
            repo.put_memory("owner", None, "style", "更正", 0)
        elif mutation == "source":
            IndexRepository(dsn).delete_source("owner", "topic", "pg")
        else:
            row = repo.get_by_key("owner", "topic", cid, "question-1")
            repo.cancel("owner", "topic", row["response_id"])

    behavior["action"] = change
    r = ask(api)
    assert r.status_code == 200, r.text
    response = r.json()["response"]
    assert response["state"] in ("failed", "cancelled") and response["result"] is None
    ledger = client.get(BASE + "/model-policy").json()
    assert ledger["spent"] == 78 and ledger["reserved"] == 0
    assert len(calls) == 1


def test_unknown_reconnect_never_redispatches_and_audit_reconcile_is_explicit(api):
    _, client, cid, calls, behavior, _ = api
    grant(api)
    behavior["mode"] = "timeout"
    r = ask(api)
    assert r.status_code == 200 and r.json()["response"]["state"] == "failed"
    assert ask(api).json() == r.json() and len(calls) == 1
    op = client.get(BASE + "/model-operations").json()["operations"][0]
    assert op["state"] == "unknown" and op["actual_microusd"] is None
    assert client.get(BASE + "/model-policy").json()["reserved"] == 315802
    # Explicit synthetic operator evidence; no automatic refund on timeout/cancel.
    audit = {
        "receipt_key": "audited-unbilled-1",
        "action": "release_proven_unbilled",
        "input_tokens": None,
        "output_tokens": None,
        "reason": "合成供应商核账确认未收费",
        "actor": "synthetic-operator",
    }
    url = f"/v1/model-operations/{op['operation_id']}/reconcile"
    settled = client.post(url, json=audit)
    assert settled.status_code == 200, settled.text
    assert settled.json()["operation"]["state"] == "released"
    assert client.post(url, json=audit).json() == settled.json()
    assert client.get(BASE + "/model-policy").json()["reserved"] == 0
    assert len(calls) == 1


def test_rejected_quote_preserves_known_charge_without_assistant_message(api):
    _, client, cid, calls, behavior, _ = api
    grant(api)
    behavior["mode"] = "bad_quote"
    r = ask(api)
    assert r.status_code == 200 and r.json()["response"]["state"] == "failed"
    assert r.json()["response"]["result"] is None
    assert client.get(BASE + "/model-policy").json()["spent"] == 78
    history = client.get(f"{BASE}/conversations/{cid}/history").json()["messages"]
    assert len(history) == 1 and history[0]["role"] == "user"
    assert len(calls) == 1


def test_memory_cas_forget_and_expired_authorization_invalidate_replay(api):
    _, client, cid, calls, _, dsn = api
    grant(api)
    first = ask(api).json()["response"]
    assert first["state"] == "succeeded"
    rid = first["response_id"]
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "UPDATE vka_billing.grants SET expires_at=clock_timestamp()-interval '1 second'"
        )
    for suffix in ("", "/snapshot", "/events?after=" + rid + ":1:0"):
        r = client.get(f"{BASE}/responses/{rid}" + suffix)
        assert r.status_code == 409, r.text
        assert "项目资料由" not in r.text
    assert client.get(f"{BASE}/conversations/{cid}/history").status_code == 200
    value = {"topic_id": None, "key": "preference", "value": "中文", "expected_version": 0}
    assert client.post("/v1/memories", json=value).status_code == 200
    value.update(value="简洁中文", expected_version=1)
    assert client.post("/v1/memories", json=value).json()["memory"]["version"] == 2
    value.update(value="过时更正")
    assert client.post("/v1/memories", json=value).status_code == 409
    assert client.post(
        "/v1/memories/delete", json={"topic_id": None, "key": "preference", "expected_version": 2}
    ).json() == {"deleted": True}
    assert client.get("/v1/memories").json() == {"memories": []}
    assert len(calls) == 1
