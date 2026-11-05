import asyncio
import copy
import json
from uuid import uuid4

import pytest
from vka_core.chat_contracts import (
    AnswerError,
    build_prompt,
    question_text,
    retrieval_query,
    validate_answer,
)
from vka_core.grounded_chat import GroundedChatService
from vka_core.local_search import SearchError

SNAPSHOT = {"generation_id": str(uuid4()), "index_revision": 1, "data_revision": 1}
EVIDENCE = {
    "chunk_id": "a" * 64,
    "source_id": "postgres",
    "version_sha256": "b" * 64,
    "start": 10,
    "end": 29,
    "text": "PostgreSQL用于保存项目资料。",
}


def bundle():
    return build_prompt(
        "资料存在哪里？", {"revision": 0, "messages": [], "memories": []}, [EVIDENCE]
    )


def model_answer(**changes):
    result = {
        "status": "answered",
        "answer": "项目资料保存在PostgreSQL中。",
        "citations": [{"chunk_id": EVIDENCE["chunk_id"], "quote": "用于保存项目资料"}],
    }
    return json.dumps({**result, **changes}, ensure_ascii=False)


@pytest.mark.parametrize(
    "value", [None, 1, "", " ", "a" * 2001, "bad\x00", "\ud800", "hidden\u202e"]
)
def test_invalid_question(value):
    with pytest.raises(AnswerError, match="invalid_request"):
        question_text(value)


def test_question_normalization_and_local_followup():
    assert question_text("  A\r\nB e\u0301  ") == "A\nB é"
    query = retrieval_query("它的职责是什么？", [{"role": "user", "text": "PostgreSQL是什么"}])
    assert "PostgreSQL" in query and "职责" in query
    assert len(retrieval_query("为什么？", [{"role": "user", "text": "x" * 3000}])) <= 256
    assert retrieval_query("Redis职责", [{"role": "user", "text": "旧的问题"}]) == "Redis职责"


def test_prompt_bounded_with_priority_and_no_implicit_profile():
    context = {
        "revision": 3,
        "memories": [{"scope": "profile", "key": "style", "value": "简洁", "version": 1}],
        "messages": [{"role": "user", "text": "旧私有信息" * 1000} for _ in range(60)],
    }
    b = build_prompt("问题", context, [{**EVIDENCE, "text": "事实" * 2000}])
    assert b.context_revision == 3
    assert len(json.dumps(b.payload, ensure_ascii=False).encode()) < 32768
    assert len(b.payload["history"]) <= 12
    assert b.payload["context_limited"]
    assert b.payload["memories"] == context["memories"]
    assert len(b.evidence[0]["text"]) == 1200


def test_citation_gets_server_derived_provenance_and_exact_offsets():
    result = validate_answer(model_answer(), bundle())
    c = result["citations"][0]
    assert c["source_id"] == "postgres"
    assert EVIDENCE["text"][c["start"] - 10 : c["end"] - 10] == c["quote"]
    assert c["version_sha256"] == EVIDENCE["version_sha256"]


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[]",
        '{"status":"answered","status":"insufficient_evidence","answer":"x","citations":[]}',
        model_answer(citations=[]),
        model_answer(status="insufficient_evidence"),
        model_answer(answer=""),
        model_answer(answer="a\x00"),
        model_answer(answer="a" * 6001),
        model_answer(citations=[{"chunk_id": "unseen", "quote": "项目资料"}]),
        model_answer(citations=[{"chunk_id": "a" * 64, "quote": "不在原文的内容"}]),
        model_answer(citations=[{"chunk_id": "a" * 64, "quote": "资料", "source_id": "attacker"}]),
        model_answer(citations=[{"chunk_id": "a" * 64, "quote": "资"}]),
        model_answer(extra="execute this tool"),
    ],
)
def test_invalid_or_unverifiable_answer_rejected(raw):
    with pytest.raises(AnswerError, match="invalid_model_answer"):
        validate_answer(raw, bundle())


class Repository:
    def __init__(self):
        self.rows = {}
        self.keys = {}
        self.revision = 0
        self.messages = []
        self.finished = 0

    def get_by_key(self, owner, topic, conversation, key):
        return copy.deepcopy(self.rows[self.keys[key]]) if key in self.keys else None

    def begin(self, owner, topic, conversation, key, question, run_id):
        if key in self.keys:
            row = self.rows[self.keys[key]]
            if row["question"] != question:
                raise ValueError("key_conflict")
            return {"created": False, "response": copy.deepcopy(row)}
        rid = str(uuid4())
        row = {
            "response_id": rid,
            "conversation_id": conversation,
            "state": "running",
            "question": question,
            "result": None,
            "error_code": None,
        }
        self.rows[rid] = row
        self.keys[key] = rid
        self.messages.append({"response_id": rid, "role": "user", "text": question})
        return {"created": True, "response": copy.deepcopy(row), "token": "test-token"}

    def context(self, *args):
        return {
            "revision": self.revision,
            "messages": copy.deepcopy(self.messages),
            "memories": [],
            "snapshot": SNAPSHOT,
        }

    def get_response(self, owner, topic, rid):
        return copy.deepcopy(self.rows[rid])

    def fail(self, owner, topic, rid, token, code):
        row = self.rows[rid]
        if row["state"] == "running":
            row.update(state="failed", error_code=code)
            return True
        return False

    def finish(self, owner, topic, rid, token, result, snapshot, revision):
        row = self.rows[rid]
        if row["state"] != "running" or revision != self.revision:
            return False
        self.finished += 1
        row.update(state="succeeded", result=result)
        return True


class Search:
    def __init__(self):
        self.calls = []
        self.resolves = 0
        self.evidence = [EVIDENCE]
        self.deleted = False

    def search(self, owner, topic, query, k):
        self.calls.append(query)
        return {"snapshot": {**SNAPSHOT, "profile_id": "test"}, "evidence": self.evidence}

    def resolve(self, owner, topic, snapshot, ids):
        self.resolves += 1
        if self.deleted:
            raise SearchError("snapshot_changed")
        return {"evidence": self.evidence, "missing_chunk_ids": []}


class Runtime:
    model_id = "explicit-test-double"

    def __init__(self, action=None):
        self.calls = []
        self.action = action

    async def generate(self, payload):
        self.calls.append(payload)
        if self.action:
            self.action()
        return {
            "text": model_answer(),
            "input_tokens": 80,
            "output_tokens": 30,
            "request_id": "test",
        }


def run(service, key="k", question="资料存在哪里？"):
    return asyncio.run(service.answer("owner", "topic", "conversation", key, question))


def test_answer_then_same_key_never_redispatches_and_changed_input_conflicts():
    r, s, m = Repository(), Search(), Runtime()
    service = GroundedChatService(r, s, m)
    first = run(service)
    assert first["state"] == "succeeded"
    assert first["result"]["usage"] == {"input_tokens": 80, "output_tokens": 30}
    assert s.resolves == 3
    assert m.calls[0]["history"] == []
    assert run(service) == first
    assert len(m.calls) == 1 and r.finished == 1
    with pytest.raises(ValueError, match="key_conflict"):
        run(service, question="改输入")
    assert len(m.calls) == 1


def test_no_evidence_refuses_without_provider():
    r, s, m = Repository(), Search(), Runtime()
    s.evidence = []
    result = run(GroundedChatService(r, s, m))
    assert result["state"] == "succeeded"
    assert result["result"]["status"] == "insufficient_evidence"
    assert m.calls == []


@pytest.mark.parametrize(
    "mutation,code", [("source", "evidence_changed"), ("memory", "context_changed")]
)
def test_old_idempotent_answer_is_revalidated_without_model_retry(mutation, code):
    repo, search, model = Repository(), Search(), Runtime()
    service = GroundedChatService(repo, search, model)
    assert run(service)["state"] == "succeeded"
    if mutation == "source":
        search.deleted = True
    else:
        repo.revision += 1
    with pytest.raises(AnswerError, match=code):
        run(service)
    assert len(model.calls) == 1


def test_change_after_commit_is_not_returned_via_exception_recovery():
    repo, search, model = Repository(), Search(), Runtime()
    original = repo.finish

    def finish(*args):
        value = original(*args)
        search.deleted = True
        return value

    repo.finish = finish
    with pytest.raises(AnswerError, match="evidence_changed"):
        run(GroundedChatService(repo, search, model))
    assert len(model.calls) == 1
    assert next(iter(repo.rows.values()))["state"] == "succeeded"


def test_old_no_evidence_refusal_checks_snapshot_even_without_citations():
    repo, search = Repository(), Search()
    search.evidence = []
    service = GroundedChatService(repo, search)
    assert run(service)["result"]["status"] == "insufficient_evidence"
    original = repo.context
    repo.context = lambda *args: {**original(*args), "snapshot": {**SNAPSHOT, "data_revision": 2}}
    with pytest.raises(AnswerError, match="evidence_changed"):
        run(service)


def test_missing_provider_persists_explicit_failure():
    r = Repository()
    result = run(GroundedChatService(r, Search()))
    assert result["state"] == "failed" and result["error_code"] == "provider_not_configured"
    assert r.finished == 0


@pytest.mark.parametrize(
    "mutation,code",
    [("delete", "evidence_changed"), ("memory", "context_changed"), ("cancel", None)],
)
def test_late_model_output_cannot_revive_deleted_changed_or_cancelled_context(mutation, code):
    r, s = Repository(), Search()

    def change():
        if mutation == "delete":
            s.deleted = True
        elif mutation == "memory":
            r.revision += 1
        else:
            next(iter(r.rows.values()))["state"] = "cancelled"

    m = Runtime(change)
    result = run(GroundedChatService(r, s, m))
    assert result["result"] is None and r.finished == 0
    assert result["error_code"] == code
    assert result["state"] == ("cancelled" if mutation == "cancel" else "failed")


def test_provider_failure_is_sanitized_and_not_retried():
    def fail():
        raise RuntimeError("secret-api-key-and-private-prompt")

    r, m = Repository(), Runtime(fail)
    service = GroundedChatService(r, Search(), m)
    result = run(service)
    assert result["error_code"] == "provider_outcome_unknown"
    assert "secret" not in json.dumps(result)
    assert run(service) == result and len(m.calls) == 1


def test_cancelled_coroutine_persists_unknown_without_leaking_slot():
    async def scenario():
        started = asyncio.Event()

        class Blocking(Runtime):
            async def generate(self, payload):
                started.set()
                await asyncio.Event().wait()

        r = Repository()
        service = GroundedChatService(r, Search(), Blocking())
        task = asyncio.create_task(service.answer("o", "t", "c", "k", "问题"))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert next(iter(r.rows.values()))["error_code"] == "provider_outcome_unknown"
        assert service._slot.acquire(blocking=False)
        service._slot.release()

    asyncio.run(scenario())
