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


def test_partial_answer_keeps_supported_part_and_exact_unanswered_question():
    from vka_core.chat_contracts import assess_evidence

    question = "资料存在哪里？周日开放吗？"
    prompt = build_prompt(
        question, {"revision": 0, "messages": [], "memories": []}, [EVIDENCE]
    )
    raw = model_answer(
        status="partially_answered",
        answer="项目资料保存在PostgreSQL中。",
        citations=[{"chunk_id": EVIDENCE["chunk_id"], "quote": "用于保存项目资料"}],
        unanswered_questions=["周日开放吗？"],
    )

    checked = validate_answer(raw, prompt)
    assessed = assess_evidence(checked, 1, evidence=prompt.evidence)

    assert assessed["status"] == "partially_answered"
    assert assessed["answer"] == "项目资料保存在PostgreSQL中。"
    assert assessed["unanswered_questions"] == ["周日开放吗？"]
    assert assessed["evidence_assessment"] == {
        "outcome": "citations_validated",
        "provided_count": 1,
    }
    citation = assessed["citations"][0]
    assert citation["source_id"] == "postgres"
    assert EVIDENCE["text"][
        citation["start"] - EVIDENCE["start"] : citation["end"] - EVIDENCE["start"]
    ] == citation["quote"]


@pytest.mark.parametrize(
    "changes",
    [
        {"unanswered_questions": []},
        {"unanswered_questions": ["星期日开放吗？"]},
        {"unanswered_questions": ["周日开放吗？", "周日开放吗？"]},
        {"unanswered_questions": ["周日开放吗？\u202e"]},
        {"citations": []},
        {"citations": [{"chunk_id": EVIDENCE["chunk_id"]}]},
        {"status": "answered", "unanswered_questions": ["周日开放吗？"]},
    ],
)
def test_partial_answer_rejects_missing_or_unbound_gap_metadata(changes):
    answer = {
        "status": "partially_answered",
        "answer": "项目资料保存在PostgreSQL中。",
        "citations": [{"chunk_id": EVIDENCE["chunk_id"], "quote": "用于保存项目资料"}],
        "unanswered_questions": ["周日开放吗？"],
        **changes,
    }
    with pytest.raises(AnswerError, match="invalid_model_answer"):
        validate_answer(json.dumps(answer, ensure_ascii=False),
            build_prompt(
                "资料存在哪里？周日开放吗？",
                {"revision": 0, "messages": [], "memories": []},
                [EVIDENCE],
            ),
        )


def test_partial_answer_with_unsupported_location_is_downgraded_to_refusal():
    from vka_core.chat_contracts import assess_evidence

    prompt = build_prompt(
        "资料室在哪里？周日开放吗？",
        {"revision": 0, "messages": [], "memories": []},
        [EVIDENCE],
    )
    raw = model_answer(
        status="partially_answered",
        answer="资料室位于东厅。",
        citations=[{"chunk_id": EVIDENCE["chunk_id"], "quote": "项目资料"}],
        unanswered_questions=["周日开放吗？"],
    )

    result = assess_evidence(
        validate_answer(raw, prompt), 1, evidence=prompt.evidence
    )

    assert result["status"] == "insufficient_evidence"
    assert result["citations"] == []
    assert "unanswered_questions" not in result
    assert result["evidence_assessment"]["outcome"] == "location_unverified"


def test_api_response_requires_partial_gaps_to_belong_to_original_question():
    from pydantic import ValidationError
    from vka_api.chat_models import Response

    question = "资料室在哪里？周日开放吗？"
    response = {
        "response_id": str(uuid4()),
        "conversation_id": str(uuid4()),
        "topic_id": "synthetic-topic",
        "state": "succeeded",
        "question": question,
        "result": {
            "status": "partially_answered",
            "answer": "青岚资料室位于书林路。",
            "citations": [
                {
                    "chunk_id": "a" * 64,
                    "quote": "青岚资料室位于书林路。",
                    "source_id": "synthetic-source",
                    "version_sha256": "b" * 64,
                    "start": 0,
                    "end": 11,
                }
            ],
            "unanswered_questions": ["周日开放吗？"],
            "snapshot": {"generation_id": str(uuid4()), "index_revision": 1, "data_revision": 1},
            "context_revision": 0,
            "context_limited": False,
            "usage": {"input_tokens": 10, "output_tokens": 5},
            "model_id": "synthetic-model",
            "evidence_assessment": {"outcome": "citations_validated", "provided_count": 1},
        },
        "error_code": None,
        "created_at": "2026-11-24T00:00:00Z",
        "updated_at": "2026-11-24T00:00:01Z",
    }

    partial = Response.model_validate(response)
    assert partial.result.unanswered_questions == ["周日开放吗？"]
    assert "unanswered_questions" in partial.model_dump(mode="json")["result"]
    legacy_answered = copy.deepcopy(response)
    legacy_answered["result"]["status"] = "answered"
    legacy_answered["result"].pop("unanswered_questions")
    assert "unanswered_questions" not in Response.model_validate(
        legacy_answered
    ).model_dump(mode="json")["result"]
    response["result"]["unanswered_questions"] = ["周六开放吗？"]
    with pytest.raises(ValidationError, match="invalid_answer"):
        Response.model_validate(response)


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


def test_answer_search_uses_relation_enrichment_and_preserves_limited_context_warning():
    class RelationAwareSearch(Search):
        def __init__(self):
            super().__init__()
            self.answer_queries = []

        def search_for_answer(self, owner, topic, query, k):
            self.answer_queries.append((owner, topic, query, k))
            return {
                "snapshot": {**SNAPSHOT, "profile_id": "test"},
                "evidence": self.evidence,
                "_relation_context_limited": True,
            }

    repo, search, model = Repository(), RelationAwareSearch(), Runtime()
    result = run(GroundedChatService(repo, search, model), question="甲如何连接到丙？")

    assert search.answer_queries == [("owner", "topic", "甲如何连接到丙？", 5)]
    assert model.calls[0]["context_limited"] is True
    assert result["result"]["context_limited"] is True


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


def test_location_guard_replays_archived_semantic_mismatch_at_service_finish(monkeypatch):
    from pathlib import Path

    from vka_api.chat_models import Answer

    root = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(root / "scripts"))
    from scenario_smoke import SimulatedModel

    previous = json.loads((root / "evals/synthetic-scenarios-v1/main/run-03.json").read_text())
    case = next(row for row in previous["retrieval"]["cases"] if row["id"] == "q01")
    fixture = SimulatedModel("semantic_mismatch")
    repo, search = Repository(), Search()
    search.evidence = case["evidence"]

    async def replay():
        runtime = fixture.runtime()
        try:
            svc = GroundedChatService(repo, search, runtime)
            return await svc.answer(
                "owner", "topic", "conversation", "location-probe", case["query"]
            )
        finally:
            await runtime.close()

    response = asyncio.run(replay())
    assert len(fixture.calls) == 1 and repo.finished == 1 and response["state"] == "succeeded"
    saved = repo.rows[response["response_id"]]["result"]
    wire = Answer.model_validate(saved)
    assert wire.status == "insufficient_evidence" and wire.citations == []
    assert wire.evidence_assessment.outcome == "location_unverified"
    assert wire.evidence_assessment.provided_count == len(fixture.calls[0]["evidence"]) == 5
    assert "火星" not in wire.answer and wire.model_id == "synthetic-deepseek-model"
    assert wire.usage.model_dump() == {"input_tokens": 100, "output_tokens": 40}


@pytest.mark.parametrize(
    "source,quote,answer,expected",
    [
        ("公告。资料室位于东厅。", "资料室位于东厅", "资料室位于东厅。", "citations_validated"),
        ("资料室并非位于东厅。", "位于东厅", "资料室位于东厅。", "location_unverified"),
        (
            "资料室位于东厅，但仅在三月。",
            "资料室位于东厅",
            "资料室位于东厅。",
            "location_unverified",
        ),
        ("资料室位于东厅，实际", "资料室位于东厅", "资料室位于东厅。", "location_unverified"),
        ("阅览服务免费。", "服务免费", "查阅资料无需付费。", "citations_validated"),
    ],
)
def test_location_guard_new_claim_boundaries(source, quote, answer, expected):
    from vka_core.chat_contracts import assess_evidence

    original = EVIDENCE | {"text": source, "start": 0, "end": len(source)}
    prompt = build_prompt(
        "资料在哪里？", {"revision": 0, "messages": [], "memories": []}, [original]
    )
    output = model_answer(
        answer=answer, citations=[{"chunk_id": original["chunk_id"], "quote": quote}]
    )
    result = assess_evidence(validate_answer(output, prompt), 1, evidence=prompt.evidence)
    assert result["evidence_assessment"]["outcome"] == expected
    if expected == "citations_validated":
        assert result["answer"] == answer and result["citations"][0]["quote"] == quote
    else:
        assert result["status"] == "insufficient_evidence" and not result["citations"]


@pytest.mark.parametrize(
    "bridge,expected", [(True, "citations_validated"), (False, "location_unverified")]
)
def test_location_guard_requires_supplied_prefix_to_establish_attribution(bridge, expected):
    from vka_core.chat_contracts import assess_evidence

    # The second chunk alone starts after a gap; punctuation there cannot prove
    # whether a quote was opened in the missing prefix.
    prior = "小院公告。"
    statement = "资料室位于东厅。"
    head = EVIDENCE | {"text": prior, "start": 0, "end": len(prior)}
    tail = EVIDENCE | {
        "chunk_id": "d" * 64,
        "text": "附录。" + statement,
        "start": len(prior),
        "end": len(prior) + 3 + len(statement),
    }
    prompt = build_prompt(
        "地点？",
        {"revision": 0, "messages": [], "memories": []},
        [head, tail] if bridge else [tail],
    )
    output = model_answer(
        answer=statement, citations=[{"chunk_id": tail["chunk_id"], "quote": statement}]
    )
    result = assess_evidence(
        validate_answer(output, prompt), len(prompt.evidence), evidence=prompt.evidence
    )
    assert result["evidence_assessment"]["outcome"] == expected


def test_conflict_answer_replays_archived_two_source_booking_disagreement():
    from pathlib import Path

    from vka_api.chat_models import Answer

    report = Path(__file__).resolve().parents[1] / "evals/synthetic-scenarios-v1/main/run-03.json"
    case = next(
        row for row in json.loads(report.read_text())["retrieval"]["cases"] if row["id"] == "q06"
    )

    class ArchivedSearch(Search):
        def resolve(self, owner, topic, snapshot, ids):
            result = super().resolve(owner, topic, snapshot, ids)
            return {
                **result,
                "evidence": [row for row in result["evidence"] if row["chunk_id"] in ids],
            }

    repo, search = Repository(), ArchivedSearch()
    search.evidence = case["evidence"]
    quotes = {
        "qinglan-booking-rules": "研读桌须提前3天预约，每个研读小组最多4人。",
        "qinglan-booking-notice": "研读桌须提前5天预约，每个研读小组最多6人。",
    }

    class Model(Runtime):
        async def generate(self, payload):
            self.calls.append(payload)
            cited = [
                {"chunk_id": row["chunk_id"], "quote": quotes[row["source_id"]]}
                for row in payload["evidence"]
                if row["source_id"] in quotes
            ]
            assert len(cited) == 2
            return {
                "text": model_answer(
                    status="conflicting_evidence",
                    answer="随意裁决：统一提前五天。",
                    citations=cited,
                ),
                "input_tokens": 80,
                "output_tokens": 30,
            }

    model = Model()
    response = run(GroundedChatService(repo, search, model), question=case["query"])
    assert len(model.calls) == repo.finished == 1 and response["state"] == "succeeded"
    saved = Answer.model_validate(repo.rows[response["response_id"]]["result"])
    assert (
        saved.status == "conflicting_evidence"
        and saved.evidence_assessment.outcome == "possible_conflict"
    )
    assert saved.evidence_assessment.provided_count == len(model.calls[0]["evidence"]) == 5
    assert saved.model_id == model.model_id and saved.usage.model_dump() == {
        "input_tokens": 80,
        "output_tokens": 30,
    }
    assert "随意裁决" not in saved.answer
    assert saved.answer == "两份资料的说法可能不一致。请核对日期和适用范围。\n\n" + "\n\n".join(
        f"来源 {c.source_id}：{quotes[c.source_id]}" for c in saved.citations
    )
    for c in saved.citations:
        row = next(item for item in search.evidence if item["chunk_id"] == c.chunk_id)
        assert c.quote == row["text"][c.start - row["start"] : c.end - row["start"]]
        assert c.version_sha256 == row["version_sha256"]


@pytest.mark.parametrize(
    "question,answer,quotes,expected",
    [
        ("东线几点发车？", "东线 08:05 发车。", ["东线 08:05"], "citations_validated"),
        ("哪几点发车？", "东线 08:05 发车。", ["东线 08:05"], "citations_validated"),
        ("哪几点发车？", "东线 08:05 发车。", ["西线 19:30"], "time_unverified"),
        (
            "巡检要记录哪几点？",
            "记录温度和压力，例如 09:20 的读数。",
            ["记录温度和压力"],
            "citations_validated",
        ),
        ("能否告知闭馆时间？", "闭馆时间为 21:40。", ["闭馆前清场"], "time_unverified"),
        ("能否告知调整后的闭馆时间？", "闭馆时间为 21:40。", ["闭馆前清场"], "time_unverified"),
        ("能否延长开放时间？", "延长至 08:05。", ["西线 19:30"], "citations_validated"),
        (
            "是否能延长陶艺室的开放时间？",
            "可以申请延长至 20:46。",
            ["陶艺室的申请由前台处理"],
            "citations_validated",
        ),
        (
            "能否延长陶艺室的开放时间？",
            "可以申请延长至 20:46。",
            ["陶艺室的申请由前台处理"],
            "citations_validated",
        ),
        (
            "调整后的渡船发船时间是什么？",
            "调整后 12:47 发船。",
            ["新班表写明 12:37 发船"],
            "time_unverified",
        ),
        ("如何查询开放时间？", "开放时间为 08:05。", ["西线 19:30"], "time_unverified"),
        (
            "巡检要记录哪几点？发车前要签字吗？",
            "记录温度和压力，例如 09:20 的读数。",
            ["记录温度和压力"],
            "citations_validated",
        ),
        ("东线何时发车？", "东线 08:05 发车。", ["西线 19:30"], "time_unverified"),
        (
            "首末班发车时间？",
            "08:05 和 19:30。",
            ["东线 08:05", "西线 19:30"],
            "citations_validated",
        ),
        ("首末班发车时间？", "08:05 和 19:30。", ["东线 08:05"], "time_unverified"),
        ("东线几点发车？", "08:05。", ["东线 08:", "05 发车"], "time_unverified"),
        ("东线几点发车？", "10:00。", ["10:00"], "time_unverified"),  # cropped from 110:00
        ("东线几点发车？", "08:59。", ["东线 08:05"], "time_unverified"),
        ("东线几点发车？", "早上八点零五分。", ["西线 19:30"], "citations_validated"),
        ("东线几点发车？", "８：０５ 或 8:05。", ["西线 19:30"], "citations_validated"),
        ("东线几点发车？", "编号 108:05，记录 12:30:45。", ["西线 19:30"], "citations_validated"),
        ("东线在哪里？", "东线 08:05 发车。", ["西线 19:30"], "citations_validated"),
        ("这几点建议有什么用？", "08:05 发车。", ["西线 19:30"], "citations_validated"),
        ("怎么修改开放时间？", "08:05 发车。", ["西线 19:30"], "citations_validated"),
        ("时间？", "08:05 发车。", ["西线 19:30"], "time_unverified"),
        ("需要多长时间？", "08:05 发车。", ["西线 19:30"], "citations_validated"),
        ("东线几点发车？", "资料室位于东厅。08:59 发车。", ["西线 19:30"], "location_unverified"),
    ],
)
def test_dev082_cited_clock_times(question, answer, quotes, expected):
    from vka_core.chat_contracts import assess_evidence

    source = (
        "🚌东线 08:05 发车。西线 19:30 发车。编号 110:00。闭馆前清场。"
        "记录温度和压力。陶艺室的申请由前台处理。新班表写明 12:37 发船。"
    )
    row = EVIDENCE | {"text": source, "end": EVIDENCE["start"] + len(source)}
    prompt = build_prompt(question, {"revision": 0, "messages": [], "memories": []}, [row])
    raw = model_answer(
        answer=answer, citations=[{"chunk_id": row["chunk_id"], "quote": q} for q in quotes]
    )
    checked = validate_answer(raw, prompt)
    result = assess_evidence(checked, 1, evidence=prompt.evidence, question=question)
    assert result["evidence_assessment"] == {"outcome": expected, "provided_count": 1}
    if expected == "citations_validated":
        assert result["status"] == "answered" and result["answer"] == answer
        for citation in result["citations"]:
            assert (
                source[citation["start"] - row["start"] : citation["end"] - row["start"]]
                == citation["quote"]
            )
    else:
        assert result["status"] == "insufficient_evidence" and result["citations"] == []
        assert result["answer"] != answer


def test_dev082_partial_refusal_discards_unanswered_questions():
    from vka_core.chat_contracts import assess_evidence

    question = "几点开放？周日呢？"
    prompt = build_prompt(question, {"revision": 0, "messages": [], "memories": []}, [EVIDENCE])
    raw = model_answer(
        status="partially_answered", answer="10:15 开放。", unanswered_questions=["周日呢？"]
    )
    result = assess_evidence(
        validate_answer(raw, prompt), 1, evidence=prompt.evidence, question=question
    )
    assert result["evidence_assessment"]["outcome"] == "time_unverified"
    assert result["status"] == "insufficient_evidence" and result["citations"] == []
    assert "unanswered_questions" not in result


@pytest.mark.parametrize(
    "question,answer,quote,expected",
    [
        (
            "霜桥书苑几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑周一至周五18:25闭馆。",
            "citations_validated",
        ),
        (
            "请问杭州城西图书馆几点闭馆？",
            "18:25闭馆。",
            "杭州城西图书馆每日18:25闭馆。",
            "citations_validated",
        ),
        (
            "我想问一下杭州城西图书馆几点闭馆？",
            "18:25闭馆。",
            "杭州城西图书馆每日18:25闭馆。",
            "citations_validated",
        ),
        (
            "杭州城西图书馆几点闭馆？",
            "18:25闭馆。",
            "南京城西图书馆每日18:25闭馆。",
            "time_unverified",
        ),
        (
            "杭州城西图书馆闭馆时刻是什么？",
            "18:25闭馆。",
            "南京城西图书馆每日18:25闭馆。",
            "time_unverified",
        ),
        (
            "杭州城西图书馆闭馆时刻是什么？",
            "18:25闭馆。",
            "杭州城西图书馆每日18:25闭馆。",
            "citations_validated",
        ),
        (
            "霜桥书苑几点闭馆？",
            "19:10闭馆。",
            "蓝塔展馆每日19:10闭馆。",
            "time_unverified",
        ),
        (
            "霜桥书苑几点闭馆？",
            "蓝塔展馆19:10闭馆。",
            "蓝塔展馆每日19:10闭馆。",
            "time_unverified",
        ),
        ("几点闭馆？", "19:10闭馆。", "蓝塔展馆每日19:10闭馆。", "citations_validated"),
        (
            "霜桥书苑和蓝塔展馆分别几点闭馆？",
            "18:25和19:10。",
            "霜桥书苑周一至周五18:25闭馆；蓝塔展馆每日19:10闭馆。",
            "time_unverified",
        ),
        (
            "杭州霜桥书苑和南京霜桥书苑分别几点闭馆？",
            "杭州霜桥书苑18:25闭馆；南京霜桥书苑19:10闭馆。",
            "杭州霜桥书苑18:25闭馆；南京霜桥书苑19:10闭馆。",
            "time_unverified",
        ),
        (
            "霜桥书苑几点闭馆？",
            "08:05闭馆。",
            "蓝塔展馆08:05闭馆；霜桥书苑编号108:05。",
            "time_unverified",
        ),
        (
            "霜桥书苑几点闭馆？",
            "08:05闭馆。",
            "蓝塔展馆08:05闭馆；霜桥书苑编号A08:05。",
            "time_unverified",
        ),
        (
            "霜桥书苑几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑，周一至周五18:25闭馆。",
            "citations_validated",
        ),
    ],
)
def test_dev084_named_place_binds_answer_clock_to_cited_clause(
    question, answer, quote, expected
):
    from vka_core.chat_contracts import assess_evidence

    row = EVIDENCE | {"text": quote, "end": EVIDENCE["start"] + len(quote)}
    prompt = build_prompt(question, {"revision": 0, "messages": [], "memories": []}, [row])
    raw = model_answer(
        answer=answer,
        citations=[{"chunk_id": row["chunk_id"], "quote": quote}],
    )
    result = assess_evidence(
        validate_answer(raw, prompt), 1, evidence=prompt.evidence, question=question
    )
    assert result["evidence_assessment"]["outcome"] == expected
    if expected == "citations_validated":
        assert result["status"] == "answered" and result["citations"]
    else:
        assert result["status"] == "insufficient_evidence" and result["citations"] == []


@pytest.mark.parametrize(
    "question,answer,quote,expected",
    [
        (
            "霜桥书苑周日几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑周六18:25闭馆。",
            "time_unverified",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑周日17:00闭馆。",
            "citations_validated",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑星期天17:00闭馆。",
            "citations_validated",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑周六至周日17:00闭馆。",
            "citations_validated",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑周天至周二17:00闭馆。",
            "citations_validated",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑周六18:25闭馆，周日17:00闭馆。",
            "time_unverified",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑周六18:25闭馆，周日17:00闭馆。",
            "citations_validated",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "周六17:00闭馆。",
            "霜桥书苑周日17:00闭馆。",
            "time_unverified",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑每天18:25闭馆。",
            "citations_validated",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑周一至周五18:25闭馆。",
            "time_unverified",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑每天开放阅览，工作日18:25闭馆。",
            "time_unverified",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑每天18:25闭馆，周日除外。",
            "time_unverified",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑除周日外18:25闭馆。",
            "time_unverified",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑每天18:25闭馆，除了周日之外。",
            "time_unverified",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑周一至周日17:00闭馆，周日除外。",
            "time_unverified",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "每天17:00闭馆。",
            "霜桥书苑周日17:00闭馆。",
            "time_unverified",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "仅工作日17:00闭馆。",
            "霜桥书苑周日17:00闭馆。",
            "time_unverified",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "仅寒假17:00闭馆。",
            "霜桥书苑周日17:00闭馆。",
            "time_unverified",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "周日每天17:00闭馆。",
            "霜桥书苑周日17:00闭馆。",
            "time_unverified",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑每天开放阅览但仅寒假18:25闭馆。",
            "time_unverified",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑闭馆时间为18:25（周六）、17:00（周日）。",
            "citations_validated",
        ),
        (
            "霜桥书苑周六几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑闭馆时间为18:25（周六）、17:00（周日）。",
            "time_unverified",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑周六18:25、周日17:00闭馆。",
            "citations_validated",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑工作日18:25闭馆，周日17:00闭馆。",
            "citations_validated",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑周日下午17:00闭馆。",
            "citations_validated",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑周日17:00闭馆（可从东门或西门离场）。",
            "citations_validated",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑每天17:00闭馆。工作日提供咨询。",
            "citations_validated",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑周日17:00闭馆。蓝塔展馆周日除外。",
            "citations_validated",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑周日17:00闭馆，蓝塔展馆周日除外。",
            "citations_validated",
        ),
        (
            "周六去过后，霜桥书苑周日几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑周日17:00闭馆。",
            "citations_validated",
        ),
        (
            "霜桥书苑周日营业时间？",
            "09:00-17:00开放。",
            "霜桥书苑周日09:00-17:00开放。",
            "citations_validated",
        ),
        (
            "霜桥书苑周日营业时间？",
            "09:00-17:00开放。",
            "霜桥书苑周日营业时间09:00-17:00开放。",
            "citations_validated",
        ),
        (
            "霜桥书苑，上周六去过；它平时几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑周六17:00闭馆。",
            "time_unverified",
        ),
        (
            "霜桥书苑，上周六去过；它平时几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑每天18:25闭馆。",
            "citations_validated",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "周六和周日17:00闭馆。",
            "霜桥书苑周日17:00闭馆。",
            "time_unverified",
        ),
        (
            "霜桥书苑周日几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑将择周六或周日17:00闭馆，具体日期待定。",
            "time_unverified",
        ),
        (
            "霜桥书苑周六几点闭馆？",
            "17:00闭馆。",
            "霜桥书苑周六、周日17:00闭馆。",
            "citations_validated",
        ),
        (
            "霜桥书苑几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑周六18:25闭馆。",
            "citations_validated",
        ),
        (
            "周日几点闭馆？",
            "17:00闭馆。",
            "蓝塔展馆周日17:00闭馆。",
            "citations_validated",
        ),
        (
            "每周一次的读书会几点开始？",
            "18:25开始。",
            "读书会18:25开始。",
            "citations_validated",
        ),
        (
            "霜桥书苑周六和周日几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑周六18:25闭馆；周日17:00闭馆。",
            "time_unverified",
        ),
    ],
)
def test_dev107_weekday_clock_is_supported_for_the_requested_day(question, answer, quote, expected):
    from vka_core.chat_contracts import assess_evidence

    row = EVIDENCE | {"text": quote, "end": EVIDENCE["start"] + len(quote)}
    prompt = build_prompt(question, {"revision": 0, "messages": [], "memories": []}, [row])
    raw = model_answer(
        answer=answer,
        citations=[{"chunk_id": row["chunk_id"], "quote": quote}],
    )
    result = assess_evidence(
        validate_answer(raw, prompt), 1, evidence=prompt.evidence, question=question
    )
    assert result["evidence_assessment"]["outcome"] == expected
    if expected == "citations_validated":
        assert result["status"] == "answered" and result["citations"]
    else:
        assert result["status"] == "insufficient_evidence" and result["citations"] == []


@pytest.mark.parametrize(
    "question,answer,quote,expected",
    [
        (
            "2026-12-12霜桥书苑几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑2026-12-12 18:25闭馆。",
            "citations_validated",
        ),
        (
            "2026-12-12霜桥书苑几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑2026年12月12日18:25闭馆。",
            "citations_validated",
        ),
        (
            "2026年12月12日霜桥书苑几点闭馆？",
            "18:25闭馆。",
            "2026-12-12霜桥书苑18:25闭馆。",
            "citations_validated",
        ),
        (
            "2026-12-12霜桥书苑几点闭馆？",
            "18:25闭馆。",
            "2026年12月12日霜桥书苑18:25闭馆。",
            "citations_validated",
        ),
        (
            "2026-02-03霜桥书苑几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑2026-02-04 18:25闭馆。",
            "time_unverified",
        ),
        (
            "2026-12-12霜桥书苑几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑2026-12-11，18:25闭馆。",
            "time_unverified",
        ),
        (
            "2026-12-12霜桥书苑几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑2026-12-11或2026-12-12 18:25闭馆。",
            "time_unverified",
        ),
        (
            "2026-12-12霜桥书苑几点闭馆？",
            "2026-12-13 18:25闭馆。",
            "霜桥书苑2026-12-12 18:25闭馆。",
            "time_unverified",
        ),
        (
            "2026-02-30霜桥书苑几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑2026-02-28 18:25闭馆。",
            "time_unverified",
        ),
        (
            "2026-12-12到2026-12-13霜桥书苑几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑2026-12-12 18:25闭馆。",
            "time_unverified",
        ),
        (
            "2026-12-12周五霜桥书苑几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑2026-12-12周六18:25闭馆。",
            "time_unverified",
        ),
        (
            "周五2026-12-12霜桥书苑几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑2026-12-12周六18:25闭馆。",
            "time_unverified",
        ),
        (
            "2026-12-12霜桥书苑几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑2026-12-12周五18:25闭馆。",
            "time_unverified",
        ),
        (
            "2026-12-12霜桥书苑几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑2026-12-12周五的闭馆时间是18:25。",
            "time_unverified",
        ),
        (
            "霜桥书苑2026年2月3日几点闭馆？",
            "18:25闭馆。",
            "霜桥书苑2026年2月3日18:25闭馆。",
            "citations_validated",
        ),
    ],
)
def test_dev109_explicit_calendar_date_is_bound_to_cited_clock(
    question, answer, quote, expected
):
    from vka_core.chat_contracts import assess_evidence

    row = EVIDENCE | {"text": quote, "end": EVIDENCE["start"] + len(quote)}
    prompt = build_prompt(question, {"revision": 0, "messages": [], "memories": []}, [row])
    raw = model_answer(
        answer=answer,
        citations=[{"chunk_id": row["chunk_id"], "quote": quote}],
    )
    result = assess_evidence(
        validate_answer(raw, prompt), 1, evidence=prompt.evidence, question=question
    )
    assert result["evidence_assessment"]["outcome"] == expected
    if expected == "citations_validated":
        assert result["status"] == "answered" and result["citations"]
    else:
        assert result["status"] == "insufficient_evidence" and result["citations"] == []
