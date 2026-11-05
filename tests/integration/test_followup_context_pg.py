"""Real PG, SearchService and Agents SDK; only vectors and HTTP replies are synthetic.

Use the existing owned-PG harness (scripts/test_pg_queue.py). This module never
provisions a cluster, downloads a model or contacts a provider.
"""

import asyncio
import json
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from vka_core.agent_runtime import AgentRuntime
from vka_core.chat_store import ChatRepository
from vka_core.grounded_chat import GroundedChatService
from vka_core.import_jobs import documents_from_bytes
from vka_core.index_lifecycle import IndexRepository
from vka_core.local_search import SearchService
from vka_core.workspace import WorkspaceRepository

PREVIOUS = "青岚资料室的扫描申请能选择哪种电子副本交付格式？"
Q13 = "那这份电子副本会保留多久，逾期怎样处理？"
ASSISTANT = "合成助手答复：已核验当前资料。"
VECTOR = [1.0] + [0.0] * 1023


class FollowupRig:
    def __init__(self, dsn, monkeypatch):
        self.workspace = WorkspaceRepository(dsn)
        self.workspace.migrate()
        self.repo = ChatRepository(dsn)
        self.repo.migrate()
        self.index = IndexRepository(dsn)
        self.search = SearchService(
            self.index,
            Path("/unused"),
            Path("/unused"),
            encoder=lambda *a, **k: [VECTOR],
        )
        self.queries = []
        self.prompts = []
        real_search = self.search.search

        def record_search(owner, topic, query, k=5):
            self.queries.append((owner, topic, query, k))
            return real_search(owner, topic, query, k)

        monkeypatch.setattr(self.search, "search", record_search)
        self.model = AgentRuntime(
            model_id="synthetic-deepseek-model",
            base_url="https://api.deepseek.com",
            api_key="synthetic-not-a-key",
            transport=httpx.MockTransport(self.reply),
        )
        self.service = GroundedChatService(self.repo, self.search, self.model)

    def reply(self, request):
        assert str(request.url) == "https://api.deepseek.com/chat/completions"
        body = json.loads(request.content)
        assert body["thinking"] == {"type": "disabled"}
        payload = json.loads(body["messages"][-1]["content"])
        self.prompts.append(payload)
        evidence = payload["evidence"][0]
        answer = {
            "status": "answered",
            "answer": ASSISTANT,
            "citations": [{"chunk_id": evidence["chunk_id"], "quote": evidence["text"][:30]}],
        }
        return httpx.Response(
            200,
            json={
                "id": "synthetic-followup-receipt",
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

    def scope(self, owner, topic):
        """Publish each scope independently before any conversation can use it."""
        self.workspace.create_topic(owner, topic, "合成追问主题")
        documents = documents_from_bytes(
            [
                {
                    "source_id": "digitization",
                    "raw": "青岚资料室电子副本可选PDF或纯文本，保留14天，逾期删除。".encode(),
                },
                {"source_id": "survivor", "raw": "另一份合成资料保留可核验的目录信息。".encode()},
            ]
        )
        self.workspace.submit(owner, topic, documents, "initial")
        claim = self.workspace.claim_import("followup-worker")
        assert claim is not None
        self.workspace.publish(
            claim["id"], claim["lease_token"], [VECTOR, [0.0, 1.0] + [0.0] * 1022]
        )
        state = self.index.status(owner, topic)
        assert state["active_generation_id"] is not None
        return self.conversation(owner, topic)

    def conversation(self, owner, topic):
        cid = str(uuid4())
        self.repo.create_conversation(owner, topic, cid, "追问回归")
        return owner, topic, cid

    async def ask(self, scope, key, question):
        before = len(self.prompts)
        response = await self.service.answer(*scope, key, question)
        assert response["state"] == "succeeded", response
        assert response["result"]["status"] == "answered", response
        assert len(self.prompts) == before + 1
        assert self.prompts[-1]["question"] == question
        return response

    def assert_query(self, scope, query):
        assert self.queries[-1] == (*scope[:2], query, 5)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.model.close()


@pytest.fixture
def rig(pg_dsn, monkeypatch):
    value = FollowupRig(pg_dsn, monkeypatch)
    try:
        yield value
    finally:
        value.search.close()


def test_q13_expands_only_retrieval_using_last_completed_user_question(rig):
    scope = rig.scope("owner", "topic")

    async def scenario():
        async with rig:
            await rig.ask(scope, "older", "扫描件的目录记录保存哪些信息？")
            await rig.ask(scope, "previous", PREVIOUS)
            failed_question = "失败轮次的借阅包问题是否会污染检索？"
            begun = rig.repo.begin(*scope, "failed", failed_question, str(uuid4()))
            assert rig.repo.fail(
                *scope[:2], begun["response"]["response_id"], begun["token"], "operation_failed"
            )
            await rig.ask(scope, "q13", Q13)
            rig.assert_query(scope, PREVIOUS + "\n追问：" + Q13)
            prompt = rig.prompts[-1]
            assert prompt["history"][-2:] == [
                {"role": "user", "text": PREVIOUS},
                {"role": "assistant", "text": ASSISTANT},
            ]
            assert failed_question not in json.dumps(prompt["history"], ensure_ascii=False)
            history = rig.repo.history(*scope)["messages"]
            assert any(m["text"] == failed_question for m in history)
            assert history[-2]["text"] == Q13

    asyncio.run(scenario())


@pytest.mark.parametrize("boundary", ["conversation", "topic", "owner"])
def test_followup_cannot_borrow_another_scope_but_can_use_its_own(rig, boundary):
    foreign = rig.scope("owner", "topic")
    if boundary == "conversation":
        target = rig.conversation("owner", "topic")
    elif boundary == "topic":
        target = rig.scope("owner", "other-topic")
    else:
        target = rig.scope("other-owner", "topic")

    async def scenario():
        async with rig:
            await rig.ask(foreign, "foreign", PREVIOUS)
            assert rig.repo.context(*foreign)["messages"]
            assert rig.repo.context(*target)["messages"] == []
            await rig.ask(target, "isolated", Q13)
            rig.assert_query(target, Q13)
            assert rig.prompts[-1]["history"] == []
            # A successful local turn is a positive control for each target index.
            next_question = "这些内容的来源呢？"
            await rig.ask(target, "local", next_question)
            rig.assert_query(target, Q13 + "\n追问：" + next_question)
            assert rig.prompts[-1]["history"] == [
                {"role": "user", "text": Q13},
                {"role": "assistant", "text": ASSISTANT},
            ]

    asyncio.run(scenario())


@pytest.mark.parametrize("mutation", ["forget", "correction"])
def test_memory_revision_keeps_audit_history_but_excludes_invalid_context(rig, mutation):
    scope = rig.scope("owner", "topic")
    rig.repo.put_memory("owner", "topic", "style", "旧显式记忆", 0)

    async def scenario():
        async with rig:
            await rig.ask(scope, "previous", PREVIOUS)
            assert rig.prompts[-1]["memories"][0]["value"] == "旧显式记忆"
            assert rig.repo.context(*scope)["messages"]
            before = rig.repo.history(*scope)["messages"]
            if mutation == "forget":
                assert rig.repo.delete_memory("owner", "topic", "style", 1)
            else:
                rig.repo.put_memory("owner", "topic", "style", "纠正后的显式记忆", 1)
            assert rig.repo.context(*scope)["messages"] == []
            assert rig.repo.history(*scope)["messages"] == before
            await rig.ask(scope, "q13", Q13)
            rig.assert_query(scope, Q13)
            prompt = rig.prompts[-1]
            assert prompt["history"] == []
            assert [m["value"] for m in prompt["memories"]] == (
                [] if mutation == "forget" else ["纠正后的显式记忆"]
            )
            assert rig.repo.history(*scope)["messages"][:2] == before

    asyncio.run(scenario())


def test_source_deletion_keeps_history_but_drops_antecedent_with_live_index(rig):
    scope = rig.scope("owner", "topic")

    async def scenario():
        async with rig:
            previous = await rig.ask(scope, "previous", PREVIOUS)
            assert previous["result"]["citations"][0]["source_id"] == "digitization"
            assert rig.repo.context(*scope)["messages"]
            before = rig.repo.history(*scope)["messages"]
            rig.index.delete_source("owner", "topic", "digitization")
            assert rig.repo.context(*scope)["messages"] == []
            assert rig.repo.history(*scope)["messages"] == before
            await rig.ask(scope, "q13", Q13)
            rig.assert_query(scope, Q13)
            assert rig.prompts[-1]["history"] == []
            assert {e["source_id"] for e in rig.prompts[-1]["evidence"]} == {"survivor"}
            assert rig.repo.history(*scope)["messages"][:2] == before

    asyncio.run(scenario())
