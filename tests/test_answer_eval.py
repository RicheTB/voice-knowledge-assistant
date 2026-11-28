import hashlib
import json
import os
import stat
from pathlib import Path

import pytest
import vka_core.answer_eval as answer_eval
from pydantic import ValidationError
from vka_core.answer_eval import (
    AnswerRun,
    CriteriaSet,
    ReviewSet,
    _write_new_json,
    load_criteria,
    main,
    review_template,
    score_answers,
)
from vka_core.retrieval_eval import load_dataset, read_json

ROOT = Path(__file__).resolve().parents[1]


def _hash(letter):
    return letter * 64


def _case(query_id, *, invoked=False, evidence=None, raw=None):
    return {
        "query_id": query_id,
        "evidence": evidence or [],
        "run_marks_model_invoked": invoked,
        "raw_response": raw,
    }


def _criteria_for(dataset, tmp_path):
    evidence = {item.id: item for item in dataset.data.evidence}
    criteria = CriteriaSet.model_validate(
        {
            "schema_version": "chinese-smoke-v4-answer-criteria-v1",
            "dataset_sha256": dataset.sha256,
            "criteria": [
                {
                    "query_id": query.id,
                    "expected_answerability": (
                        "answerable" if query.relevant_ids else "unanswerable"
                    ),
                    "requested_parts": [query.text],
                    "facts": [
                        {"text": evidence[item].quote, "evidence_ids": [item]}
                        for item in query.relevant_ids
                    ],
                    "prohibited_inferences": [],
                }
                for query in dataset.data.queries
            ],
        }
    )
    path = tmp_path / "criteria.json"
    path.write_text(json.dumps(criteria.model_dump(), ensure_ascii=False, indent=2) + "\n")
    return load_criteria(path)


def _all_refusal_run(dataset, criteria_sha256):
    return AnswerRun.model_validate(
        {
            "schema_version": "answer-eval-run-v1",
            "source": "mock",
            "run_id": "all-no-candidates-v1",
            "dataset_sha256": dataset.sha256,
            "criteria_sha256": criteria_sha256,
            "cases": [_case(query.id) for query in dataset.data.queries],
        }
    )


def test_frozen_v4_all_refusal_is_not_a_quality_pass(tmp_path):
    dataset = load_dataset(ROOT / "evals/chinese-smoke-v4/dataset.json")
    criteria, criteria_sha = load_criteria(ROOT / "evals/chinese-smoke-v4/answer-criteria-v1.json")
    run = _all_refusal_run(dataset, criteria_sha)
    run_bytes = json.dumps(run.model_dump(), ensure_ascii=False).encode()
    report = score_answers(
        dataset, run, hashlib.sha256(run_bytes).hexdigest(), criteria, criteria_sha
    )

    assert report["query_count"] == 20
    assert report["unanswerable_final_abstention"] == {"count": 8, "denominator": 8}
    assert report["answerable_final_refusal"] == {"count": 12, "denominator": 12}
    assert report["raw_contract_valid_count"] == 0
    assert report["model_quality"] == "not_measured"
    assert report["semantic_answer_quality"] == "not_measured"
    assert report["model_approval"] is False


def _load_unit_dataset(tmp_path, data):
    path = tmp_path / "dataset.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return load_dataset(path)


def test_machine_metrics_keep_answering_and_model_abstention_separate(tmp_path):
    data = {
        "version": "unit-v1",
        "description": "mock answer evaluator contract cases",
        "documents": [{"id": "d", "text": "红灯停止\n绿灯通行\n蓝灯检修"}],
        "evidence": [
            {"id": "a", "document_id": "d", "start": 0, "end": 4, "quote": "红灯停止"},
            {"id": "b", "document_id": "d", "start": 5, "end": 9, "quote": "绿灯通行"},
            {"id": "c", "document_id": "d", "start": 10, "end": 14, "quote": "蓝灯检修"},
        ],
        "queries": [
            {"id": "q1", "text": "红灯？", "tags": ["single_hop"], "relevant_ids": ["a"]},
            {"id": "q2", "text": "绿灯？", "tags": ["single_hop"], "relevant_ids": ["b"]},
            {"id": "q3", "text": "天气？", "tags": ["unanswerable"], "relevant_ids": []},
            {"id": "q4", "text": "湿度？", "tags": ["unanswerable"], "relevant_ids": []},
        ],
    }
    dataset = _load_unit_dataset(tmp_path, data)
    criteria, criteria_sha = _criteria_for(dataset, tmp_path)
    evidence = {
        "chunk_id": _hash("a"),
        "source_id": "d",
        "version_sha256": _hash("b"),
        "start": 0,
        "end": 4,
        "text": "红灯停止",
        "dataset_document_id": "d",
        "dataset_evidence_id": "a",
    }
    answer = json.dumps(
        {
            "status": "answered",
            "answer": "天气晴。",
            "citations": [{"chunk_id": _hash("a"), "quote": "红灯停止"}],
        },
        ensure_ascii=False,
    )
    refusal = json.dumps(
        {"status": "insufficient_evidence", "answer": "没有足够资料。", "citations": []},
        ensure_ascii=False,
    )
    run = AnswerRun.model_validate(
        {
            "schema_version": "answer-eval-run-v1",
            "source": "mock",
            "run_id": "mixed-v1",
            "dataset_sha256": dataset.sha256,
            "criteria_sha256": criteria_sha,
            "cases": [
                _case("q1"),
                _case("q2", evidence=[evidence]),
                _case("q3", invoked=True, evidence=[evidence], raw=answer),
                _case("q4", invoked=True, evidence=[evidence], raw=refusal),
            ],
        }
    )
    raw = json.dumps(run.model_dump(), ensure_ascii=False).encode()
    run_hash = hashlib.sha256(raw).hexdigest()
    report = score_answers(dataset, run, run_hash, criteria, criteria_sha)

    assert report["raw_contract_valid_count"] == 2
    assert report["answerable_final_refusal"] == {"count": 1, "denominator": 2}
    assert report["unanswerable_final_abstention"] == {"count": 1, "denominator": 2}
    assert report["unanswerable_run_marked_model_abstention_with_candidates"] == {
        "count": 1,
        "denominator": 2,
    }
    assert report["final_outcome_counts"]["citations_validated"] == 1
    assert report["per_query"][2]["final_citation_count"] == 1
    assert report["per_query"][2]["final_citations"][0]["quote"] == "红灯停止"
    assert report["model_approval"] is False


def test_human_review_requires_exact_run_and_case_hashes(tmp_path):
    data = {
        "version": "unit-v1",
        "description": "human-review binding case",
        "documents": [{"id": "d", "text": "红灯停止"}],
        "evidence": [{"id": "a", "document_id": "d", "start": 0, "end": 4, "quote": "红灯停止"}],
        "queries": [{"id": "q1", "text": "红灯？", "tags": ["single_hop"], "relevant_ids": ["a"]}],
    }
    dataset = _load_unit_dataset(tmp_path, data)
    criteria, criteria_sha = _criteria_for(dataset, tmp_path)
    run = _all_refusal_run(dataset, criteria_sha)
    run_bytes = json.dumps(run.model_dump(), ensure_ascii=False).encode()
    run_hash = hashlib.sha256(run_bytes).hexdigest()
    report = score_answers(dataset, run, run_hash, criteria, criteria_sha)
    template = review_template(report)
    reviews = ReviewSet.model_validate(template)
    assert reviews.reviews[0].case_sha256 == report["per_query"][0]["case_sha256"]

    changed = {**template, "run_sha256": _hash("f")}
    with pytest.raises(ValueError, match="bound to these input bytes"):
        score_answers(
            dataset, run, run_hash, criteria, criteria_sha, ReviewSet.model_validate(changed)
        )

    changed = {**template, "reviews": [dict(template["reviews"][0])]}
    changed["reviews"][0]["case_sha256"] = _hash("f")
    with pytest.raises(ValueError, match="exact final result"):
        score_answers(
            dataset, run, run_hash, criteria, criteria_sha, ReviewSet.model_validate(changed)
        )

    changed_criteria_data = criteria.model_dump()
    changed_criteria_data["criteria"][0]["facts"][0]["text"] = "改写后的判定事实"
    changed_criteria = CriteriaSet.model_validate(changed_criteria_data)
    with pytest.raises(ValueError, match="frozen evidence text"):
        score_answers(dataset, run, run_hash, changed_criteria, criteria_sha)


def test_unanswered_fixture_cannot_claim_human_answer_quality(tmp_path):
    data = {
        "version": "unit-v1",
        "description": "review must not pass an absent answer",
        "documents": [{"id": "d", "text": "红灯停止"}],
        "evidence": [{"id": "a", "document_id": "d", "start": 0, "end": 4, "quote": "红灯停止"}],
        "queries": [{"id": "q1", "text": "红灯？", "tags": ["single_hop"], "relevant_ids": ["a"]}],
    }
    dataset = _load_unit_dataset(tmp_path, data)
    criteria, criteria_sha = _criteria_for(dataset, tmp_path)
    run = _all_refusal_run(dataset, criteria_sha)
    run_bytes = json.dumps(run.model_dump(), ensure_ascii=False).encode()
    run_hash = hashlib.sha256(run_bytes).hexdigest()
    report = score_answers(dataset, run, run_hash, criteria, criteria_sha)
    template = review_template(report)
    review = template["reviews"][0]
    review.update(
        factual_correctness="pass",
        citation_support="pass",
        evidence_notes=["No answer or citations were returned."],
    )
    with pytest.raises(ValidationError, match="reviewer_id"):
        ReviewSet.model_validate(template)
    review["reviewer_id"] = "reviewer-1"
    with pytest.raises(ValueError, match="no substantive answer"):
        score_answers(
            dataset, run, run_hash, criteria, criteria_sha, ReviewSet.model_validate(template)
        )


def test_call_failure_cannot_be_scored_as_appropriate_abstention(tmp_path):
    dataset = load_dataset(ROOT / "evals/chinese-smoke-v4/dataset.json")
    criteria, criteria_sha = load_criteria(ROOT / "evals/chinese-smoke-v4/answer-criteria-v1.json")
    cases = [_case(query.id) for query in dataset.data.queries]
    cases[0] = {
        "query_id": dataset.data.queries[0].id,
        "evidence": [],
        "run_marks_model_invoked": True,
        "call_error": "timeout",
    }
    run = AnswerRun.model_validate(
        {
            "schema_version": "answer-eval-run-v1",
            "source": "mock",
            "run_id": "call-failure-not-a-refusal-v1",
            "dataset_sha256": dataset.sha256,
            "criteria_sha256": criteria_sha,
            "cases": cases,
        }
    )
    run_bytes = json.dumps(run.model_dump(), ensure_ascii=False).encode()
    run_hash = hashlib.sha256(run_bytes).hexdigest()
    template = review_template(
        score_answers(dataset, run, run_hash, criteria, criteria_sha)
    )
    template["reviews"][0].update(
        abstention_appropriate="pass",
        reviewer_id="reviewer-1",
        evidence_notes=["Timeout is not a refusal decision."],
    )
    with pytest.raises(ValueError, match="call failures and invalid outputs"):
        score_answers(
            dataset,
            run,
            run_hash,
            criteria,
            criteria_sha,
            ReviewSet.model_validate(template),
        )


def test_gold_evidence_mapping_must_match_the_actual_passage(tmp_path):
    data = {
        "version": "unit-v1",
        "description": "wrong gold evidence mapping must not score coverage",
        "documents": [{"id": "d", "text": "红灯停止\n绿灯通行"}],
        "evidence": [
            {"id": "a", "document_id": "d", "start": 0, "end": 4, "quote": "红灯停止"},
            {"id": "b", "document_id": "d", "start": 5, "end": 9, "quote": "绿灯通行"},
        ],
        "queries": [{"id": "q1", "text": "红灯？", "tags": ["single_hop"], "relevant_ids": ["a"]}],
    }
    dataset = _load_unit_dataset(tmp_path, data)
    evidence = {
        "chunk_id": _hash("a"),
        "source_id": "d",
        "version_sha256": _hash("b"),
        "start": 0,
        "end": 4,
        "text": "红灯停止",
        "dataset_document_id": "d",
        "dataset_evidence_id": "b",
    }
    raw = json.dumps(
        {
            "status": "answered",
            "answer": "红灯停止。",
            "citations": [{"chunk_id": _hash("a"), "quote": "红灯停止"}],
        },
        ensure_ascii=False,
    )
    run = AnswerRun.model_validate(
        {
            "schema_version": "answer-eval-run-v1",
            "source": "mock",
            "run_id": "wrong-gold-map",
            "dataset_sha256": dataset.sha256,
            "criteria_sha256": "c" * 64,
            "cases": [_case("q1", invoked=True, evidence=[evidence], raw=raw)],
        }
    )
    with pytest.raises(ValueError, match="does not match its exact gold span"):
        criteria, criteria_sha = _criteria_for(dataset, tmp_path)
        run = run.model_copy(update={"criteria_sha256": criteria_sha})
        score_answers(dataset, run, _hash("c"), criteria, criteria_sha)


def test_gold_evidence_mapping_rejects_wrong_source_and_coordinates(tmp_path):
    data = {
        "version": "unit-v1",
        "description": "source and coordinate mapping must match the frozen gold span",
        "documents": [{"id": "d", "text": "红灯停止"}],
        "evidence": [{"id": "a", "document_id": "d", "start": 0, "end": 4, "quote": "红灯停止"}],
        "queries": [{"id": "q1", "text": "红灯？", "tags": ["single_hop"], "relevant_ids": ["a"]}],
    }
    dataset = _load_unit_dataset(tmp_path, data)
    criteria, criteria_sha = _criteria_for(dataset, tmp_path)
    evidence = {
        "chunk_id": _hash("a"),
        "source_id": "wrong-source",
        "version_sha256": _hash("b"),
        "start": 100,
        "end": 104,
        "text": "红灯停止",
        "dataset_document_id": "d",
        "dataset_evidence_id": "a",
    }
    run = AnswerRun.model_validate(
        {
            "schema_version": "answer-eval-run-v1",
            "source": "mock",
            "run_id": "wrong-source-span",
            "dataset_sha256": dataset.sha256,
            "criteria_sha256": criteria_sha,
            "cases": [_case("q1", evidence=[evidence])],
        }
    )
    with pytest.raises(ValueError, match="exact gold span"):
        score_answers(dataset, run, _hash("c"), criteria, criteria_sha)


def test_empty_raw_response_still_has_a_distinct_sha256(tmp_path):
    dataset = load_dataset(ROOT / "evals/chinese-smoke-v4/dataset.json")
    criteria, criteria_sha = load_criteria(ROOT / "evals/chinese-smoke-v4/answer-criteria-v1.json")
    run = AnswerRun.model_validate(
        {
            "schema_version": "answer-eval-run-v1",
            "source": "mock",
            "run_id": "empty-response-v1",
            "dataset_sha256": dataset.sha256,
            "criteria_sha256": criteria_sha,
                "cases": [
                    {
                        "query_id": query.id,
                        "evidence": [],
                        "run_marks_model_invoked": query_index == 0,
                        **({"raw_response": ""} if query_index == 0 else {}),
                    }
                    for query_index, query in enumerate(dataset.data.queries)
                ],
        }
    )
    report = score_answers(dataset, run, _hash("c"), criteria, criteria_sha)
    assert report["per_query"][0]["answer_sha256"] == hashlib.sha256(b"").hexdigest()
    assert report["per_query"][0]["outcome"] == "contract_invalid"
    assert report["per_query"][0]["raw_contract_valid"] is False


def test_lone_surrogate_output_is_invalid_but_remains_in_the_denominator(tmp_path):
    dataset = load_dataset(ROOT / "evals/chinese-smoke-v4/dataset.json")
    criteria, criteria_sha = load_criteria(ROOT / "evals/chinese-smoke-v4/answer-criteria-v1.json")
    run_path = tmp_path / "run.json"
    run_path.write_text(
        json.dumps(
            {
                "schema_version": "answer-eval-run-v1",
                "source": "mock",
                "run_id": "invalid-surrogate-output",
                "dataset_sha256": dataset.sha256,
                "criteria_sha256": criteria_sha,
                "cases": [
                    {
                        "query_id": query.id,
                        "evidence": [],
                        "run_marks_model_invoked": index == 0,
                        **({"raw_response": "\ud800"} if index == 0 else {}),
                    }
                    for index, query in enumerate(dataset.data.queries)
                ],
            },
            ensure_ascii=True,
        ),
        encoding="utf-8",
    )
    run_data, run_bytes = read_json(run_path)
    run = AnswerRun.model_validate(run_data)

    report = score_answers(
        dataset, run, hashlib.sha256(run_bytes).hexdigest(), criteria, criteria_sha
    )

    assert report["query_count"] == 20
    assert report["raw_contract_valid_count"] == 0
    assert report["per_query"][0]["outcome"] == "contract_invalid"
    assert report["per_query"][0]["answer_sha256"] == hashlib.sha256(
        "\ud800".encode("utf-8", errors="surrogatepass")
    ).hexdigest()

    output_path = tmp_path / "surrogate-report.json"
    assert main(
        [
            "--dataset",
            str(ROOT / "evals/chinese-smoke-v4/dataset.json"),
            "--criteria",
            str(ROOT / "evals/chinese-smoke-v4/answer-criteria-v1.json"),
            "--run",
            str(run_path),
            "--output",
            str(output_path),
        ]
    ) == 0
    saved_report = json.loads(output_path.read_text(encoding="utf-8"))
    assert stat.S_IMODE(output_path.stat().st_mode) == 0o600
    assert saved_report["query_count"] == 20
    assert saved_report["per_query"][0]["outcome"] == "contract_invalid"


def test_gold_citation_coverage_uses_final_delivered_answer(tmp_path):
    dataset = load_dataset(ROOT / "evals/chinese-smoke-v4/dataset.json")
    criteria, criteria_sha = load_criteria(ROOT / "evals/chinese-smoke-v4/answer-criteria-v1.json")
    query = next(item for item in dataset.data.queries if item.id == "v4-q03")
    gold = next(item for item in dataset.data.evidence if item.id == "doc-xieyu-rain-p1")
    evidence = {
        "chunk_id": _hash("a"),
        "source_id": gold.document_id,
        "version_sha256": _hash("b"),
        "start": 0,
        "end": len(gold.quote),
        "text": gold.quote,
        "dataset_document_id": gold.document_id,
        "dataset_evidence_id": gold.id,
    }
    raw = json.dumps(
        {
            "status": "answered",
            "answer": "06:21",
            "citations": [{"chunk_id": _hash("a"), "quote": gold.quote}],
        },
        ensure_ascii=False,
    )
    cases = []
    for current in dataset.data.queries:
        if current.id == query.id:
            cases.append(_case(current.id, invoked=True, evidence=[evidence], raw=raw))
        else:
            cases.append(_case(current.id))
    run = AnswerRun.model_validate(
        {
            "schema_version": "answer-eval-run-v1",
            "source": "mock",
            "run_id": "citation-removed-by-assessment",
            "dataset_sha256": dataset.sha256,
            "criteria_sha256": criteria_sha,
            "cases": cases,
        }
    )
    report = score_answers(dataset, run, _hash("c"), criteria, criteria_sha)
    row = next(item for item in report["per_query"] if item["query_id"] == query.id)

    assert row["raw_contract_valid"] is True
    assert row["outcome"] == "time_unverified"
    assert row["final_status"] == "insufficient_evidence"
    assert row["final_citation_count"] == 0
    assert row["final_answer_gold_citation_coverage"] == {"matched": 0, "total": 1}


def test_run_rejects_non_mock_source_and_ambiguous_execution():
    with pytest.raises(ValidationError):
        AnswerRun.model_validate(
            {
                "schema_version": "answer-eval-run-v1",
                "source": "provider",
                "run_id": "bad-source",
                "dataset_sha256": _hash("a"),
                "cases": [_case("q1")],
            }
        )


def test_report_creation_is_private_and_does_not_follow_symlinks(tmp_path):
    report_path = tmp_path / "report.json"
    previous_umask = os.umask(0)
    try:
        _write_new_json(report_path, {"answer": "私密原文"})
    finally:
        os.umask(previous_umask)

    assert stat.S_IMODE(report_path.stat().st_mode) == 0o600
    assert json.loads(report_path.read_text(encoding="utf-8")) == {"answer": "私密原文"}

    invalid_report = tmp_path / "invalid.json"
    with pytest.raises(ValueError, match="Out of range float values"):
        _write_new_json(invalid_report, {"bad": float("nan")})
    assert not invalid_report.exists()

    target = tmp_path / "existing.json"
    target.write_text("keep", encoding="utf-8")
    symlink = tmp_path / "report-link.json"
    symlink.symlink_to(target)
    with pytest.raises(OSError):
        _write_new_json(symlink, {"answer": "must not overwrite"})
    assert symlink.is_symlink()
    assert target.read_text(encoding="utf-8") == "keep"
    assert not list(tmp_path.glob(".vka-answer-eval-*"))


def test_partial_answer_report_keeps_user_visible_gaps_and_binds_the_receipt(
    tmp_path, monkeypatch
):
    dataset = _load_unit_dataset(
        tmp_path,
        {
            "version": "partial-answer-v1",
            "description": "two-part partial answer contract",
            "documents": [{"id": "d", "text": "红灯停止\n绿灯通行"}],
            "evidence": [
                {"id": "red", "document_id": "d", "start": 0, "end": 4, "quote": "红灯停止"},
                {"id": "green", "document_id": "d", "start": 5, "end": 9, "quote": "绿灯通行"},
            ],
            "queries": [
                {
                    "id": "q-partial",
                    "text": "红灯是什么状态？绿灯是什么状态？",
                    "tags": ["multi_evidence"],
                    "relevant_ids": ["red", "green"],
                }
            ],
        },
    )
    criteria = CriteriaSet.model_validate(
        {
            "schema_version": "chinese-smoke-v4-answer-criteria-v1",
            "dataset_sha256": dataset.sha256,
            "criteria": [
                {
                    "query_id": "q-partial",
                    "expected_answerability": "answerable",
                    "requested_parts": ["红灯状态", "绿灯状态"],
                    "facts": [
                        {"text": "红灯停止", "evidence_ids": ["red"]},
                        {"text": "绿灯通行", "evidence_ids": ["green"]},
                    ],
                    "prohibited_inferences": [],
                }
            ],
        }
    )
    criteria_path = tmp_path / "criteria.json"
    criteria_path.write_text(
        json.dumps(criteria.model_dump(), ensure_ascii=False), encoding="utf-8"
    )
    criteria, criteria_sha = load_criteria(criteria_path)
    evidence = {
        "chunk_id": _hash("a"),
        "source_id": "d",
        "version_sha256": _hash("b"),
        "start": 0,
        "end": 4,
        "text": "红灯停止",
        "dataset_document_id": "d",
        "dataset_evidence_id": "red",
    }

    def make_run(unanswered, run_id):
        raw = json.dumps(
            {
                "status": "partially_answered",
                "answer": "红灯为停止状态。",
                "citations": [{"chunk_id": _hash("a"), "quote": "红灯停止"}],
                "unanswered_questions": unanswered,
            },
            ensure_ascii=False,
        )
        run = AnswerRun.model_validate(
            {
                "schema_version": "answer-eval-run-v1",
                "source": "mock",
                "run_id": run_id,
                "dataset_sha256": dataset.sha256,
                "criteria_sha256": criteria_sha,
                "cases": [_case("q-partial", invoked=True, evidence=[evidence], raw=raw)],
            }
        )
        run_bytes = json.dumps(run.model_dump(), ensure_ascii=False).encode()
        return run, hashlib.sha256(run_bytes).hexdigest()

    run, run_sha = make_run(["绿灯是什么状态？"], "partial-v1")
    report = score_answers(dataset, run, run_sha, criteria, criteria_sha)
    row = report["per_query"][0]
    assert row["final_status"] == "partially_answered"
    assert row["final_unanswered_questions"] == ["绿灯是什么状态？"]
    assert row["final_answer_display"] == "红灯为停止状态。\n\n本次未能回答：\n- 绿灯是什么状态？"
    assert row["final_answer_display_sha256"] == hashlib.sha256(
        row["final_answer_display"].encode("utf-8")
    ).hexdigest()
    assert row["final_unanswered_questions_sha256"] == hashlib.sha256(
        json.dumps(
            row["final_unanswered_questions"],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    assert report["report_version"] == "answer-eval-report-v2"
    assert review_template(report)["schema_version"] == "answer-eval-review-v2"

    original_assessment = answer_eval.assess_evidence

    def changed_final_gap(result, provided_count, **kwargs):
        assessed = original_assessment(result, provided_count, **kwargs)
        assessed["unanswered_questions"] = ["红灯是什么状态？"]
        return assessed

    monkeypatch.setattr(answer_eval, "assess_evidence", changed_final_gap)
    changed_report = score_answers(dataset, run, run_sha, criteria, criteria_sha)
    changed_row = changed_report["per_query"][0]
    assert changed_row["answer_sha256"] == row["answer_sha256"]
    assert changed_row["final_answer_sha256"] == row["final_answer_sha256"]
    assert changed_row["final_citations"] == row["final_citations"]
    assert changed_row["final_unanswered_questions"] == ["红灯是什么状态？"]
    assert changed_row["case_sha256"] != row["case_sha256"]

    stale_review = review_template(report)
    with pytest.raises(ValueError, match="not bound to this exact final result"):
        score_answers(
            dataset,
            run,
            run_sha,
            criteria,
            criteria_sha,
            ReviewSet.model_validate(stale_review),
        )
