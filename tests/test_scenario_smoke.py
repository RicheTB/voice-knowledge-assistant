"""Scoring/fixture honesty: frozen labels cannot become generated answers."""

import copy
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from scenario_smoke import (  # noqa: E402
    DATASET,
    SimulatedModel,
    deletion_proven,
    load_dataset,
    query_context,
    score_candidates,
    summarize,
)


def dataset_copy(tmp_path):
    for name in ("corpus.json", "cases.json"):
        (tmp_path / name).write_bytes((DATASET / name).read_bytes())
    return json.loads((tmp_path / "cases.json").read_text())


def test_frozen_dataset_literal_quotes_and_categories():
    corpus, cases, hashes = load_dataset()
    assert len(corpus["sources"]) == 8 and 12 <= len(cases) <= 16
    assert len(hashes["corpus_sha256"]) == len(hashes["cases_sha256"]) == 64


@pytest.mark.parametrize(
    "mutation,code",
    [
        ("quote", "nonliteral_gold"),
        ("unknown", "unknown_has_gold"),
        ("duplicate", "duplicate_case"),
        ("missing_source", "unknown_source"),
        ("followup", "followup_missing_referent"),
        ("coverage", "quote_coverage"),
    ],
)
def test_bad_gold_rejected(tmp_path, mutation, code):
    labels = dataset_copy(tmp_path)
    first = next(c for c in labels["cases"] if c["gold_quotes"])
    if mutation == "quote":
        first["gold_quotes"][0]["quote"] = "不存在的原文X999"
    elif mutation == "unknown":
        first["category"] = "unknown"
    elif mutation == "duplicate":
        labels["cases"][1]["id"] = labels["cases"][0]["id"]
    elif mutation == "missing_source":
        first["relevant_sources"] = ["missing-source"]
    elif mutation == "followup":
        next(c for c in labels["cases"] if c["category"] == "followup").pop("previous_question")
    else:
        first["gold_quotes"] = []
        code = "missing_gold"
    (tmp_path / "cases.json").write_text(json.dumps(labels))
    with pytest.raises(RuntimeError, match=code):
        load_dataset(tmp_path)


def test_conflicting_sources_need_both_not_one_hit():
    case = {
        "id": "conflict",
        "category": "conflict",
        "relevant_sources": ["old", "new"],
        "gold_quotes": [
            {"source_id": "old", "quote": "旧时间"},
            {"source_id": "new", "quote": "新时间"},
        ],
    }
    evidence = [{"source_id": "new", "text": "新时间", "score": 0.9}] * 2
    row = score_candidates(case, evidence)
    assert row["recall_at_5"] == 0.5 and row["reciprocal_rank"] == 1
    assert row["all_sources_found"] is False and row["gold_quotes_found"] == 1
    evidence += [{"source_id": "old", "text": "旧时间", "score": 0.4}]
    assert score_candidates(case, evidence)["recall_at_5"] == 1


def test_cutoff_unknown_denominator_and_no_abstention_claim():
    case = {
        "id": "known",
        "category": "answerable",
        "relevant_sources": ["target"],
        "gold_quotes": [{"source_id": "target", "quote": "答案"}],
    }
    evidence = [{"source_id": "noise", "text": "噪声", "score": 0.8}] * 5 + [
        {"source_id": "target", "text": "答案", "score": 0.1}
    ]
    known = score_candidates(case, evidence)
    assert known["recall_at_5"] == known["reciprocal_rank"] == 0
    unknown = score_candidates(
        {**case, "category": "unknown", "id": "unknown", "relevant_sources": [], "gold_quotes": []},
        evidence,
    )
    assert unknown["recall_at_5"] is None and unknown["unknown_candidate_count"] == 5
    summary = summarize([known, unknown])
    assert summary["answerable_count"] == 1 and summary["unknown_with_candidates"] == 1
    assert summary["unknown_answer_quality"] == "not_evaluated"


def payload():
    return {
        "question": "不会用于选择预设答案的问题",
        "history": [],
        "memories": [],
        "context_limited": False,
        "evidence": [{"chunk_id": "chunk", "text": "一段真实引用。", "source_id": "src"}],
    }


def simulate(model, data):
    request = httpx.Request(
        "POST",
        "https://api.deepseek.com/chat/completions",
        json={"messages": [{"content": json.dumps(data, ensure_ascii=False)}]},
    )
    response = model.handle(request)
    return json.loads(response.json()["choices"][0]["message"]["content"])


def test_fixture_echo_ignores_question_does_not_answer_gold():
    data = payload()
    a = simulate(SimulatedModel(), data)
    data["question"] = "另一个完全不同的问题"
    data["memories"] = [{"value": "也不作为答案"}]
    b = simulate(SimulatedModel(), data)
    assert a == b and a["answer"].startswith("模拟摘录（非语义回答）")
    assert a["citations"][0]["quote"] == "一段真实引用。"


@pytest.mark.parametrize("field", ["gold_quotes", "case_id", "relevant_sources"])
def test_gold_fields_cannot_enter_fixture_prompt(field):
    data = payload()
    data[field] = "injected-label"
    with pytest.raises(RuntimeError, match="unexpected_prompt_fields"):
        simulate(SimulatedModel(), data)


def test_error_fixture_and_semantic_counterexample_are_deliberate():
    data = payload()
    frozen = copy.deepcopy(data)
    bad = simulate(SimulatedModel("bad_quote"), data)
    assert bad["citations"][0]["quote"] not in data["evidence"][0]["text"]
    mismatch = simulate(SimulatedModel("semantic_mismatch"), data)
    assert "火星" in mismatch["answer"]
    assert mismatch["citations"][0]["quote"] == data["evidence"][0]["text"]
    assert data == frozen


@pytest.mark.parametrize("case_id,used", [("q12", True), ("q13", False)])
def test_actual_followup_context_limit_is_reported(case_id, used):
    _, cases, _ = load_dataset()
    case = next(c for c in cases if c["id"] == case_id)
    context = query_context(case)
    assert context["previous_question"] == case["previous_question"]
    assert context["previous_context_used"] is used
    if used:
        assert case["previous_question"] in context["query"]
        assert context["context_limitations"] == []
    else:
        assert context["query"] == case["question"]
        assert context["context_limitations"] == ["previous_question_not_used"]


@pytest.mark.parametrize(
    "error,calls,deletions",
    [
        ("retrieval_unavailable", 0, 0),
        ("provider_outcome_unknown", 2, 1),
        ("invalid_model_answer", 2, 1),
        ("evidence_changed", 1, 0),
        ("evidence_changed", 2, 0),
    ],
)
def test_unrelated_failure_cannot_prove_source_deletion(error, calls, deletions):
    assert not deletion_proven(
        {"state": "failed", "result": None, "error_code": error}, calls, deletions
    )


def test_exact_deletion_observation_proves_fence():
    assert deletion_proven(
        {"state": "failed", "result": None, "error_code": "evidence_changed"}, 2, 1
    )
