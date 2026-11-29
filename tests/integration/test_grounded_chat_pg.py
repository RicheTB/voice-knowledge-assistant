"""Real PG + SearchService + Agents SDK, synthetic vectors and HTTP model replies.

This proves integration and fencing, not real embedding or DeepSeek answer quality.
"""

import asyncio
import json
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
import pytest
from vka_core.agent_runtime import AgentRuntime
from vka_core.chat_store import ChatRepository
from vka_core.grounded_chat import GroundedChatService
from vka_core.import_jobs import documents_from_bytes
from vka_core.index_lifecycle import IndexRepository
from vka_core.local_search import SearchService
from vka_core.workspace import WorkspaceRepository


@pytest.fixture
def setup(pg_dsn):
    imports = WorkspaceRepository(pg_dsn)
    imports.migrate()
    imports.create_topic("owner", "topic", "合成知识主题")
    documents = documents_from_bytes(
        [{"source_id": "pg", "raw": "PostgreSQL用于保存项目资料。".encode()}]
    )
    imports.submit("owner", "topic", documents, "first")
    claim = imports.claim_import("worker")
    imports.publish(claim["id"], claim["lease_token"], [[1.0] + [0.0] * 1023])
    repo = ChatRepository(pg_dsn)
    repo.migrate()
    cid = str(uuid4())
    repo.create_conversation("owner", "topic", cid, "测试对话")
    search = SearchService(
        IndexRepository(pg_dsn),
        Path("/unused"),
        Path("/unused"),
        encoder=lambda *a, **k: [[1.0] + [0.0] * 1023],
    )
    yield repo, cid, search
    search.close()


def runtime(calls, action=None):
    def handler(request):
        assert str(request.url) == "https://api.deepseek.com/chat/completions"
        body = json.loads(request.content)
        assert body["thinking"] == {"type": "disabled"}
        payload = json.loads(body["messages"][-1]["content"])
        calls.append(payload)
        if action:
            action(payload)
        evidence = payload["evidence"][0]
        answer = {
            "status": "answered",
            "answer": "项目资料保存在PostgreSQL中。",
            "citations": [{"chunk_id": evidence["chunk_id"], "quote": "用于保存项目资料"}],
        }
        return httpx.Response(
            200,
            json={
                "id": "synthetic-receipt",
                "object": "chat.completion",
                "created": 1,
                "model": "synthetic-deepseek-model",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(answer, ensure_ascii=False),
                        },
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 40, "total_tokens": 140},
            },
        )

    return AgentRuntime(
        model_id="synthetic-deepseek-model",
        base_url="https://api.deepseek.com",
        api_key="synthetic-not-a-key",
        transport=httpx.MockTransport(handler),
    )


def test_real_pg_sdk_roundtrip_reconnect_history_memory_and_idempotency(setup, pg_dsn):
    repo, cid, search = setup
    repo.put_memory("owner", None, "style", "简洁中文", 0)
    calls = []

    async def scenario():
        model = runtime(calls)
        try:
            service = GroundedChatService(repo, search, model)
            first = await service.answer("owner", "topic", cid, "q1", "项目资料存在哪里？")
            assert first["state"] == "succeeded", first
            assert first["result"]["citations"][0]["source_id"] == "pg"
            assert await service.answer("owner", "topic", cid, "q1", "项目资料存在哪里？") == first
            second = await service.answer("owner", "topic", cid, "q2", "它承担什么职责？")
            assert second["state"] == "succeeded", second
            assert len(calls) == 2
            assert calls[0]["memories"][0]["value"] == "简洁中文"
            assert calls[1]["history"][0]["text"] == "项目资料存在哪里？"
            fresh = ChatRepository(pg_dsn)
            history = fresh.history("owner", "topic", cid)["messages"]
            assert len(history) == 4
            assert [m["role"] for m in history] == ["user", "assistant", "user", "assistant"]
            assert fresh.get_by_key("owner", "topic", cid, "q1") == first
            fresh.delete_memory("owner", None, "style", 1)
            assert fresh.context("owner", "topic", cid)["messages"] == []
            assert fresh.context("owner", "topic", cid)["memories"] == []
            assert len(fresh.history("owner", "topic", cid)["messages"]) == 4
        finally:
            await model.close()

    asyncio.run(scenario())


def test_profile_memory_lifecycle_across_topics_and_conversations(setup, pg_dsn):
    repo, cid_a, search = setup
    imports = WorkspaceRepository(pg_dsn)
    imports.create_topic("owner", "topic-b", "另一个合成主题")
    documents = documents_from_bytes(
        [{"source_id": "pg-b", "raw": "PostgreSQL用于保存项目资料。".encode()}]
    )
    imports.submit("owner", "topic-b", documents, "topic-b-first")
    claim = imports.claim_import("worker")
    imports.publish(claim["id"], claim["lease_token"], [[1.0] + [0.0] * 1023])
    cid_b = str(uuid4())
    repo.create_conversation("owner", "topic-b", cid_b, "另一个会话")
    repo.put_memory("owner", "topic", "topic-only", "只在主题A使用", 0)
    repo.put_memory("owner", None, "answer-style", "简洁中文", 0)
    calls = []

    async def scenario():
        model = runtime(calls)
        try:
            service = GroundedChatService(repo, search, model)
            first_a = await service.answer("owner", "topic", cid_a, "a-1", "资料在哪里？")
            first_b = await service.answer("owner", "topic-b", cid_b, "b-1", "资料在哪里？")
            assert first_a["state"] == first_b["state"] == "succeeded"
            assert len(calls) == 2
            assert [(m["scope"], m["key"], m["value"]) for m in calls[0]["memories"]] == [
                ("profile", "answer-style", "简洁中文"),
                ("topic", "topic-only", "只在主题A使用"),
            ]
            assert [(m["scope"], m["key"], m["value"]) for m in calls[1]["memories"]] == [
                ("profile", "answer-style", "简洁中文"),
            ]

            before_correction = {
                ("topic", cid_a): repo.context("owner", "topic", cid_a),
                ("topic-b", cid_b): repo.context("owner", "topic-b", cid_b),
            }
            audit_before_correction = {
                key: tuple(
                    (message["response_id"], message["role"], message["text"])
                    for message in repo.history("owner", key[0], key[1])["messages"]
                )
                for key in before_correction
            }
            for context in before_correction.values():
                assert len(context["messages"]) == 2
            corrected = repo.put_memory("owner", None, "answer-style", "简洁英文", 1)
            assert corrected["version"] == 2
            for topic, conversation in (("topic", cid_a), ("topic-b", cid_b)):
                context = repo.context("owner", topic, conversation)
                assert (
                    context["revision"] == before_correction[(topic, conversation)]["revision"] + 1
                )
                assert context["messages"] == []
                assert (
                    tuple(
                        (message["response_id"], message["role"], message["text"])
                        for message in repo.history("owner", topic, conversation)["messages"]
                    )
                    == audit_before_correction[(topic, conversation)]
                )
                assert [(m["scope"], m["key"], m["value"]) for m in context["memories"]] == (
                    [
                        ("profile", "answer-style", "简洁英文"),
                        ("topic", "topic-only", "只在主题A使用"),
                    ]
                    if topic == "topic"
                    else [("profile", "answer-style", "简洁英文")]
                )

            second_a = await service.answer(
                "owner", "topic", cid_a, "a-2", "项目资料承担什么职责？"
            )
            second_b = await service.answer(
                "owner", "topic-b", cid_b, "b-2", "项目资料承担什么职责？"
            )
            assert second_a["state"] == second_b["state"] == "succeeded"
            assert len(calls) == 4
            assert calls[2]["history"] == calls[3]["history"] == []
            assert [(m["scope"], m["key"], m["value"]) for m in calls[2]["memories"]] == [
                ("profile", "answer-style", "简洁英文"),
                ("topic", "topic-only", "只在主题A使用"),
            ]
            assert [(m["scope"], m["key"], m["value"]) for m in calls[3]["memories"]] == [
                ("profile", "answer-style", "简洁英文"),
            ]
            audit_after_correction_b = repo.history("owner", "topic-b", cid_b)["messages"]
            assert [
                (message["response_id"], message["role"], message["text"])
                for message in audit_after_correction_b[-2:]
            ] == [
                (second_b["response_id"], "user", "项目资料承担什么职责？"),
                (second_b["response_id"], "assistant", "项目资料保存在PostgreSQL中。"),
            ]

            before_forget = {
                ("topic", cid_a): repo.context("owner", "topic", cid_a),
                ("topic-b", cid_b): repo.context("owner", "topic-b", cid_b),
            }
            assert all(len(context["messages"]) == 2 for context in before_forget.values())
            audit_before_forget = {
                key: tuple(
                    (m["response_id"], m["role"], m["text"])
                    for m in repo.history("owner", key[0], key[1])["messages"]
                )
                for key in before_forget
            }
            assert repo.delete_memory("owner", None, "answer-style", 2) is True
            for topic, conversation in (("topic", cid_a), ("topic-b", cid_b)):
                context = repo.context("owner", topic, conversation)
                assert context["revision"] == before_forget[(topic, conversation)]["revision"] + 1
                assert context["messages"] == []
                assert [(m["scope"], m["key"], m["value"]) for m in context["memories"]] == (
                    [("topic", "topic-only", "只在主题A使用")] if topic == "topic" else []
                )

            third_b = await service.answer("owner", "topic-b", cid_b, "b-3", "项目资料存放在哪里？")
            assert third_b["state"] == "succeeded"
            assert len(calls) == 5
            assert calls[4]["history"] == []
            assert calls[4]["memories"] == []
            audit_after_a = tuple(
                (m["response_id"], m["role"], m["text"])
                for m in repo.history("owner", "topic", cid_a)["messages"]
            )
            audit_after_b = tuple(
                (m["response_id"], m["role"], m["text"])
                for m in repo.history("owner", "topic-b", cid_b)["messages"]
            )
            assert audit_after_a == audit_before_forget[("topic", cid_a)]
            prior_b = audit_before_forget[("topic-b", cid_b)]
            assert audit_after_b[: len(prior_b)] == prior_b
            assert len(audit_after_b) == len(prior_b) + 2
            assert [(role, text) for _, role, text in audit_after_b[-2:]] == [
                ("user", "项目资料存放在哪里？"),
                ("assistant", "项目资料保存在PostgreSQL中。"),
            ]
            assert [response_id for response_id, _, _ in audit_after_b[-2:]] == [
                third_b["response_id"],
                third_b["response_id"],
            ]
        finally:
            await model.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("mutation", ["source", "memory", "cancel"])
def test_real_pg_late_sdk_reply_is_not_published(setup, pg_dsn, mutation):
    repo, cid, search = setup
    calls = []

    def mutate(payload):
        if mutation == "source":
            IndexRepository(pg_dsn).delete_source("owner", "topic", "pg")
        elif mutation == "memory":
            repo.put_memory("owner", None, "style", "改变记忆", 0)
        else:
            pending = repo.get_by_key("owner", "topic", cid, "q1")
            repo.cancel("owner", "topic", pending["response_id"])

    async def scenario():
        model = runtime(calls, mutate)
        try:
            service = GroundedChatService(repo, search, model)
            response = await service.answer("owner", "topic", cid, "q1", "项目资料存在哪里？")
            assert response["state"] in ("failed", "cancelled")
            assert response["result"] is None
            assert len(repo.history("owner", "topic", cid)["messages"]) == 1
            assert (
                await service.answer("owner", "topic", cid, "q1", "项目资料存在哪里？") == response
            )
            assert len(calls) == 1
        finally:
            await model.close()

    asyncio.run(scenario())


def test_deadline_recovery_preserves_user_message_and_prevents_old_writer(setup, pg_dsn):
    repo, cid, _ = setup
    begun = repo.begin("owner", "topic", cid, "crash", "未完成的问题", str(uuid4()))
    rid = begun["response"]["response_id"]
    with psycopg.connect(pg_dsn) as conn:
        conn.execute(
            "UPDATE vka_chat.responses SET deadline_at=clock_timestamp()-interval '1 second' "
            "WHERE response_id=%s",
            (rid,),
        )
    fresh = ChatRepository(pg_dsn)
    assert fresh.recover_expired("owner") == 1
    assert fresh.get_response("owner", "topic", rid)["error_code"] == "process_interrupted"
    assert len(fresh.history("owner", "topic", cid)["messages"]) == 1
    assert not fresh.fail("owner", "topic", rid, begun["token"], "other_error")
