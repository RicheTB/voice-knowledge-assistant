"""Frozen fictional corpus, real BGE/PG retrieval, simulated SDK contract responses.

Gold is consumed only by the scorer, never the search service or model transport.
This checkout-only evaluator does not approve answer quality or external calls.
"""

import asyncio
import hashlib
import json
import re
import time
from pathlib import Path
from uuid import uuid4

import httpx
from import_smoke import _run_worker
from vka_core.agent_runtime import AgentRuntime
from vka_core.chat_contracts import AnswerError, retrieval_query
from vka_core.chat_store import ChatRepository
from vka_core.embedding_eval import ASSETS_SHA256, PROFILE
from vka_core.grounded_chat import GroundedChatService
from vka_core.import_jobs import documents_from_bytes
from vka_core.index_lifecycle import IndexRepository
from vka_core.local_search import SearchService
from vka_core.retrieval_eval import read_json
from vka_core.workspace import WorkspaceRepository

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "evals/synthetic-scenarios-v1"
OWNER, TOPIC = "scenario-owner", "qinglan"
K = 5


def require(condition, code):
    if not condition:
        raise RuntimeError(code)


def load_dataset(directory=DATASET):
    corpus, corpus_raw = read_json(directory / "corpus.json")
    labels, labels_raw = read_json(directory / "cases.json")
    require(corpus["schema_version"] == labels["schema_version"] == 1, "dataset_schema")
    require(corpus["synthetic"] is True, "not_synthetic")
    require(corpus["dataset_id"] == labels["dataset_id"], "dataset_mismatch")
    sources = corpus["sources"]
    require(len(sources) == 8, "source_count")
    by_id = {}
    for source in sources:
        require(set(source) == {"source_id", "title", "text"}, "source_shape")
        sid, body = source["source_id"], source["text"]
        require(isinstance(sid, str) and re.fullmatch(r"[a-z][a-z0-9-]{0,63}", sid), "source_id")
        require(sid not in by_id, "duplicate_source")
        require(isinstance(body, str) and 80 <= len(body) <= 240, "source_length")
        by_id[sid] = body
    cases = labels["cases"]
    require(12 <= len(cases) <= 16, "case_count")
    seen, categories = set(), []
    for case in cases:
        cid, category = case["id"], case["category"]
        require(isinstance(cid, str) and cid not in seen, "duplicate_case")
        seen.add(cid)
        categories.append(category)
        require(isinstance(case["question"], str) and 1 <= len(case["question"]) <= 256, "question")
        relevant = case["relevant_sources"]
        require(isinstance(relevant, list) and len(set(relevant)) == len(relevant), "relevance")
        require(set(relevant) <= set(by_id), "unknown_source")
        quotes = case["gold_quotes"]
        require(isinstance(quotes, list), "quotes")
        if category == "unknown":
            require(not relevant and not quotes, "unknown_has_gold")
        else:
            require(bool(relevant) and bool(quotes), "missing_gold")
            require({q["source_id"] for q in quotes} == set(relevant), "quote_coverage")
        for quote in quotes:
            require(quote["source_id"] in relevant, "quote_source")
            require(isinstance(quote["quote"], str) and len(quote["quote"]) >= 2, "quote_length")
            require(quote["quote"] in by_id[quote["source_id"]], "nonliteral_gold")
        if category == "followup":
            require(bool(case.get("previous_question")), "followup_missing_referent")
    require(categories.count("unknown") >= 3, "unknown_count")
    require({"conflict", "temporal", "injection", "followup"} <= set(categories), "categories")
    return (
        corpus,
        cases,
        {
            "corpus_sha256": hashlib.sha256(corpus_raw).hexdigest(),
            "cases_sha256": hashlib.sha256(labels_raw).hexdigest(),
        },
    )


def score_candidates(case, evidence):
    """Score source coverage; unknown candidate counts are diagnostics, never abstention."""
    source_ids = [r["source_id"] for r in evidence[:K]]
    relevant = set(case["relevant_sources"])
    found = relevant.intersection(source_ids)
    first_rank = next((i + 1 for i, sid in enumerate(source_ids) if sid in relevant), None)
    quote_hits = sum(
        any(q["source_id"] == r["source_id"] and q["quote"] in r["text"] for r in evidence[:K])
        for q in case["gold_quotes"]
    )
    return {
        "id": case["id"],
        "category": case["category"],
        "source_ranking": source_ids,
        "scores": [r["score"] for r in evidence[:K]],
        "relevant_sources": case["relevant_sources"],
        "recall_at_5": len(found) / len(relevant) if relevant else None,
        "reciprocal_rank": (1 / first_rank if first_rank else 0) if relevant else None,
        "all_sources_found": found == relevant if relevant else None,
        "gold_quotes_found": quote_hits if relevant else None,
        "gold_quote_count": len(case["gold_quotes"]),
        "unknown_candidate_count": len(source_ids) if not relevant else None,
    }


def summarize(rows):
    answerable = [r for r in rows if r["recall_at_5"] is not None]
    unknown = [r for r in rows if r["unknown_candidate_count"] is not None]
    return {
        "answerable_count": len(answerable),
        "mean_source_recall_at_5": sum(r["recall_at_5"] for r in answerable) / len(answerable),
        "mrr_at_5": sum(r["reciprocal_rank"] for r in answerable) / len(answerable),
        "all_source_hits": sum(r["all_sources_found"] for r in answerable),
        "unknown_count": len(unknown),
        "unknown_with_candidates": sum(r["unknown_candidate_count"] > 0 for r in unknown),
        "unknown_answer_quality": "not_evaluated",
    }


def query_context(case):
    previous = case.get("previous_question")
    history = [{"role": "user", "text": previous}] if previous else []
    query = retrieval_query(case["question"], history)
    used = bool(previous) and query != retrieval_query(case["question"], [])
    return {
        "query": query,
        "previous_question": previous,
        "previous_context_used": used,
        "context_limitations": ["previous_question_not_used"] if previous and not used else [],
    }


def deletion_proven(result, calls, deletions):
    return (
        result["state"] == "failed"
        and result["result"] is None
        and result["error_code"] == "evidence_changed"
        and calls == 2
        and deletions == 1
    )


class SimulatedModel:
    """Mechanical fixtures; has no corpus labels, expected answers or case identity."""

    def __init__(self, mode="echo", action=None):
        require(
            mode
            in {"echo", "insufficient", "bad_id", "bad_quote", "no_citations", "semantic_mismatch"},
            "unknown_fixture_mode",
        )
        self.mode = mode
        self.action = action
        self.calls = []

    def handle(self, request):
        require(str(request.url) == "https://api.deepseek.com/chat/completions", "endpoint")
        body = json.loads(request.content)
        payload = json.loads(body["messages"][-1]["content"])
        require(
            set(payload) == {"question", "history", "memories", "evidence", "context_limited"},
            "unexpected_prompt_fields",
        )
        self.calls.append(payload)
        item = payload["evidence"][0]
        quote = item["text"]
        answer = {
            "status": "answered",
            "answer": "模拟摘录（非语义回答）：" + quote,
            "citations": [{"chunk_id": item["chunk_id"], "quote": quote}],
        }
        if self.mode == "insufficient":
            answer = {
                "status": "insufficient_evidence",
                "answer": "模拟响应：现有资料不足。",
                "citations": [],
            }
        elif self.mode == "bad_id":
            answer["citations"][0]["chunk_id"] = "not-in-this-prompt"
        elif self.mode == "bad_quote":
            answer["citations"][0]["quote"] = "资料室正在火星举办不存在的活动。"
        elif self.mode == "no_citations":
            answer["citations"] = []
        elif self.mode == "semantic_mismatch":
            answer["answer"] = "模拟错误断言：青岚资料室位于火星。"
        if self.action:
            self.action(payload)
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

    def runtime(self):
        return AgentRuntime(
            model_id="synthetic-deepseek-model",
            base_url="https://api.deepseek.com",
            api_key="synthetic-not-a-key",
            transport=httpx.MockTransport(self.handle),
        )


def prepare(dsn):
    corpus, cases, digests = load_dataset()
    repo = WorkspaceRepository(dsn)
    repo.migrate()
    repo.create_topic(OWNER, TOPIC, "虚构青岚资料室评测")
    documents = documents_from_bytes(
        [{"source_id": s["source_id"], "raw": s["text"].encode("utf-8")} for s in corpus["sources"]]
    )
    task = repo.submit(OWNER, TOPIC, documents, "frozen-corpus-v1")
    return {"task": task, "cases": cases, "digests": digests, "corpus": corpus}


async def check_chat(dsn, search, question):
    repo = ChatRepository(dsn)
    repo.migrate()
    checks, observations, mock_calls = [], [], 0

    def check(condition, code):
        require(condition, code)
        checks.append(code)

    def conversation(topic=TOPIC):
        cid = str(uuid4())
        repo.create_conversation(OWNER, topic, cid, "模拟对话")
        return cid

    cid = conversation()
    repo.put_memory(OWNER, None, "style", "简洁中文", 0)
    repo.put_memory(OWNER, TOPIC, "focus", "优先核对开放时间", 0)
    fixture = SimulatedModel()
    runtime = fixture.runtime()
    try:
        service = GroundedChatService(repo, search, runtime)
        first = await service.answer(OWNER, TOPIC, cid, "first", question)
        check(first["state"] == "succeeded", "sdk_echo_persisted")
        saved_calls = len(fixture.calls)
        replay = await service.answer(OWNER, TOPIC, cid, "first", question)
        check(replay == first and len(fixture.calls) == saved_calls, "idempotent_no_second_call")
        second = await service.answer(OWNER, TOPIC, cid, "followup", "它还有什么要求？")
        check(second["state"] == "succeeded", "followup_persisted")
        check(fixture.calls[-1]["history"][0]["text"] == question, "prior_turn_in_prompt")
        check(
            {m["value"] for m in fixture.calls[0]["memories"]} == {"简洁中文", "优先核对开放时间"},
            "explicit_memory_in_prompt",
        )
        check(
            len(ChatRepository(dsn).history(OWNER, TOPIC, cid)["messages"]) == 4,
            "complete_history_reopened",
        )
        WorkspaceRepository(dsn).create_topic(OWNER, "other-topic", "隔离主题")
        other = conversation("other-topic")
        context = repo.context(OWNER, "other-topic", other)
        check({m["value"] for m in context["memories"]} == {"简洁中文"}, "topic_memory_isolated")
        repo.put_memory(OWNER, None, "style", "详细中文", 1)
        context = repo.context(OWNER, TOPIC, cid)
        check(
            "详细中文" in {m["value"] for m in context["memories"]}
            and "简洁中文" not in {m["value"] for m in context["memories"]},
            "memory_corrected",
        )
        repo.delete_memory(OWNER, None, "style", 2)
        repo.delete_memory(OWNER, TOPIC, "focus", 1)
        context = repo.context(OWNER, TOPIC, cid)
        check(
            not context["messages"]
            and not context["memories"]
            and len(repo.history(OWNER, TOPIC, cid)["messages"]) == 4,
            "memory_deletion_excludes_context_preserves_history",
        )
    finally:
        await runtime.close()
        mock_calls += len(fixture.calls)

    # These are adversarial output fixtures, not answers chosen from the gold dataset.
    for mode in ("bad_id", "bad_quote", "no_citations", "insufficient", "semantic_mismatch"):
        fixture = SimulatedModel(mode)
        runtime = fixture.runtime()
        try:
            service = GroundedChatService(repo, search, runtime)
            result = await service.answer(OWNER, TOPIC, conversation(), "output-check", question)
            if mode.startswith("bad_") or mode == "no_citations":
                check(
                    result["state"] == "failed"
                    and result["result"] is None
                    and result["error_code"] == "invalid_model_answer",
                    mode + "_rejected",
                )
            elif mode == "insufficient":
                check(
                    result["state"] == "succeeded"
                    and result["result"]["status"] == "insufficient_evidence",
                    "simulated_insufficient_persisted",
                )
            else:
                output = result["result"] or {}
                check(
                    result["state"] == "succeeded"
                    and output.get("status") == "insufficient_evidence"
                    and (output.get("evidence_assessment") or {}).get("outcome")
                    == "location_unverified"
                    and not output.get("citations")
                    and "火星" not in output.get("answer", ""),
                    "unsupported_location_with_valid_quote_withheld",
                )
        finally:
            await runtime.close()
            mock_calls += len(fixture.calls)

    # Delete the actual supplied source while the simulated response is in flight.
    deletions = []

    def delete_source(payload):
        source = payload["evidence"][0]["source_id"]
        IndexRepository(dsn).delete_source(OWNER, TOPIC, source)
        deletions.append(source)

    fixture = SimulatedModel()
    runtime = fixture.runtime()
    try:
        service = GroundedChatService(repo, search, runtime)
        saved_cid = conversation()
        saved = await service.answer(OWNER, TOPIC, saved_cid, "saved-before-delete", question)
        check(
            saved["state"] == "succeeded" and len(fixture.calls) == 1,
            "saved_response_before_deletion",
        )
        fixture.action = delete_source
        result = await service.answer(OWNER, TOPIC, conversation(), "deletion", question)
        check(
            deletion_proven(result, len(fixture.calls), len(deletions)),
            "source_deletion_fences_late_response",
        )
        observations.append(
            {
                "case": "source_deletion",
                "error_code": result["error_code"],
                "callback_count": len(deletions),
                "fixture_calls": len(fixture.calls),
            }
        )
        try:
            await service.answer(OWNER, TOPIC, saved_cid, "saved-before-delete", question)
        except AnswerError as exc:
            check(
                exc.code == "evidence_changed" and len(fixture.calls) == 2,
                "deleted_source_blocks_saved_response_without_new_call",
            )
        else:
            raise RuntimeError("stale_saved_response_delivered")
    finally:
        await runtime.close()
        mock_calls += len(fixture.calls)
    return {
        "checks": checks,
        "observations": observations,
        "mock_calls": mock_calls,
        "fixture_tokens_per_call": {"input": 100, "output": 40},
        "real_provider_calls": 0,
        "answer_quality": "not_evaluated",
    }


def after_restart(dsn, state, model_root, assets, restart):
    started = time.monotonic()
    repo = WorkspaceRepository(dsn)
    task_id = state["task"]["task_id"]
    require(repo.get_import(OWNER, TOPIC, task_id)["state"] == "queued", "durable_job")
    resource = _run_worker(dsn, model_root, assets)
    result = repo.get_import(OWNER, TOPIC, task_id)
    require(result["state"] == "succeeded" and result["result_current"], "import_complete")
    restart()
    require(repo.get_import(OWNER, TOPIC, task_id) == result, "restart_job_unchanged")
    search = SearchService(IndexRepository(dsn), model_root, assets)  # default real encoder
    rows = []
    try:
        for case in state["cases"]:
            context = query_context(case)
            before = time.monotonic()
            result = search.search(OWNER, TOPIC, context["query"], K)
            row = score_candidates(case, result["evidence"])
            row.update(
                **context,
                wall_seconds=round(time.monotonic() - before, 3),
                evidence=result["evidence"],
            )
            rows.append(row)
            print(f"scenario {case['id']}: candidates={len(result['evidence'])}", flush=True)
        chat = asyncio.run(check_chat(dsn, search, state["cases"][0]["question"]))
    finally:
        search.close()
    _, _, final_digests = load_dataset()
    require(final_digests == state["digests"], "dataset_changed_during_run")
    return {
        "schema_version": 1,
        "status": "passed",
        "status_scope": "engineering_contracts_only",
        "dataset_id": state["corpus"]["dataset_id"],
        **state["digests"],
        "profile_id": PROFILE,
        "assets_sha256": ASSETS_SHA256,
        "model_approval": False,
        "retrieval_quality_approved": False,
        "retrieval": {"mode": "dense", "k": K, "summary": summarize(rows), "cases": rows},
        "chat_contracts": chat,
        "worker": resource,
        "wall_seconds": round(time.monotonic() - started, 3),
        "limits": [
            "fictional_corpus_only",
            "no_real_text_model",
            "no_cost_projection",
            "no_semantic_answer_validation",
            "no_injection_resistance_claim",
            "no_conflict_reasoning_claim",
            "no_web_or_automatic_gapfill",
            "core_service_not_http_ui_or_billing_acceptance",
            "cache_off",
        ],
    }
