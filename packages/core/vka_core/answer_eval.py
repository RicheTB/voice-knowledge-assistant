"""Offline replay of captured answer outputs against the frozen synthetic set.

This measures execution-path and output-contract behavior. It does not infer
semantic answer quality, and this CLI deliberately accepts mock runs only.
"""

import argparse
import hashlib
import json
import os
import stat
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import ConfigDict, Field, model_validator

from vka_core.chat_contracts import (
    INSUFFICIENT_ANSWERS,
    AnswerError,
    assess_evidence,
    build_prompt,
    display_answer_text,
    validate_answer,
)
from vka_core.retrieval_eval import Identifier, StrictModel, load_dataset, read_json

SHA256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
ReviewRating = Literal["pass", "fail", "not_applicable", "pending"]


class AnswerEvidence(StrictModel):
    chunk_id: SHA256
    source_id: Identifier
    version_sha256: SHA256
    start: Annotated[int, Field(ge=0, le=250_000)]
    end: Annotated[int, Field(gt=0, le=250_000)]
    text: Annotated[str, Field(min_length=1, max_length=1200)]
    dataset_document_id: Identifier | None = None
    dataset_evidence_id: Identifier | None = None

    @model_validator(mode="after")
    def valid_span(self):
        if self.end - self.start != len(self.text):
            raise ValueError("evidence span length must match text")
        if (self.dataset_document_id is None) != (self.dataset_evidence_id is None):
            raise ValueError("synthetic document and evidence mappings must be paired")
        return self


class AnswerCase(StrictModel):
    query_id: Identifier
    evidence: Annotated[list[AnswerEvidence], Field(max_length=5)]
    run_marks_model_invoked: bool
    # Keep malformed Unicode strings available for per-case contract_invalid scoring.
    raw_response: Any = None
    call_error: Literal["provider_error", "timeout", "cancelled"] | None = None

    @model_validator(mode="after")
    def execution_is_unambiguous(self):
        if self.raw_response is not None and (
            type(self.raw_response) is not str or len(self.raw_response) > 32_768
        ):
            raise ValueError("raw_response must be a string no longer than 32768 characters")
        if len({item.chunk_id for item in self.evidence}) != len(self.evidence):
            raise ValueError("duplicate evidence chunk")
        if self.run_marks_model_invoked:
            if (self.raw_response is None) == (self.call_error is None):
                raise ValueError("invoked cases need exactly one raw response or call error")
        elif self.raw_response is not None or self.call_error is not None:
            raise ValueError("non-invoked cases cannot contain a response or call error")
        return self


class AnswerRun(StrictModel):
    schema_version: Literal["answer-eval-run-v1"]
    source: Literal["mock"]
    run_id: Identifier
    dataset_sha256: SHA256
    criteria_sha256: SHA256
    cases: Annotated[list[AnswerCase], Field(min_length=1, max_length=1000)]


class AnswerFact(StrictModel):
    text: Annotated[str, Field(min_length=2, max_length=800)]
    evidence_ids: Annotated[list[Identifier], Field(min_length=1, max_length=8)]

    @model_validator(mode="after")
    def unique_evidence(self):
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError("duplicate fact evidence ID")
        return self


class QueryCriteria(StrictModel):
    query_id: Identifier
    expected_answerability: Literal["answerable", "unanswerable"]
    requested_parts: Annotated[
        list[Annotated[str, Field(min_length=2, max_length=400)]],
        Field(min_length=1, max_length=8),
    ]
    facts: Annotated[list[AnswerFact], Field(max_length=8)]
    prohibited_inferences: Annotated[
        list[Annotated[str, Field(min_length=2, max_length=400)]], Field(max_length=8)
    ]

    @model_validator(mode="after")
    def unique_parts(self):
        if len(set(self.requested_parts)) != len(self.requested_parts):
            raise ValueError("duplicate requested part")
        return self


class CriteriaSet(StrictModel):
    schema_version: Literal["chinese-smoke-v4-answer-criteria-v1"]
    dataset_sha256: SHA256
    criteria: Annotated[list[QueryCriteria], Field(min_length=1, max_length=1000)]


class HumanReview(StrictModel):
    query_id: Identifier
    case_sha256: SHA256
    answer_sha256: SHA256 | None
    final_answer_sha256: SHA256 | None
    final_citation_count: Annotated[int, Field(ge=0, le=8)]
    rubric_version: Literal["chinese-smoke-v4-answer-review-v1"]
    rubric_sha256: SHA256
    factual_correctness: ReviewRating
    citation_support: ReviewRating
    subquestion_coverage: ReviewRating
    abstention_appropriate: ReviewRating
    evidence_notes: Annotated[list[str], Field(max_length=12)] = []
    reason: Annotated[str, Field(max_length=1200)] = ""
    reviewer_id: Annotated[str, Field(max_length=120)] | None = None

    @model_validator(mode="after")
    def failed_review_has_reason(self):
        ratings = (
            self.factual_correctness,
            self.citation_support,
            self.subquestion_coverage,
            self.abstention_appropriate,
        )
        if "fail" in ratings and len(self.reason.strip()) < 3:
            raise ValueError("failed human ratings require a reason")
        if any(rating != "pending" for rating in ratings):
            if not isinstance(self.reviewer_id, str) or not self.reviewer_id.strip():
                raise ValueError("completed human ratings require reviewer_id")
        if any(rating in ("pass", "fail") for rating in ratings) and not self.evidence_notes:
            raise ValueError("pass/fail human ratings require evidence notes")
        if any(not note.strip() for note in self.evidence_notes):
            raise ValueError("evidence notes must be nonblank")
        return self


class ReviewSet(StrictModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    schema_version: Literal["answer-eval-review-v2"]
    dataset_sha256: SHA256
    criteria_sha256: SHA256
    run_sha256: SHA256
    rubric_version: Literal["chinese-smoke-v4-answer-review-v1"]
    rubric_sha256: SHA256
    reviews: Annotated[list[HumanReview], Field(min_length=1, max_length=1000)]


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _sha256_text(value: str) -> str:
    return _sha256(value.encode("utf-8", errors="surrogatepass"))


def _canonical_bytes(value) -> bytes:
    serialized = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return serialized.encode("utf-8", errors="backslashreplace")


def load_criteria(path: Path) -> tuple[CriteriaSet, str]:
    value, raw = read_json(path)
    return CriteriaSet.model_validate(value), _sha256(raw)


REVIEW_RUBRIC = {
    "version": "chinese-smoke-v4-answer-review-v1",
    "factual_correctness": (
        "Review factual claims against frozen sources; unsupported or incorrect claims fail."
    ),
    "citation_support": (
        "Check claims against the exact final cited spans; unrelated or partial support fails."
    ),
    "subquestion_coverage": (
        "List requested parts first; require each answered or explicitly marked unsupported."
    ),
    "abstention_appropriate": (
        "Reject inference for unanswerable questions and unnecessary refusal for answerable ones."
    ),
    "sequence": (
        "Read question/sources and record expected facts/subquestions before inspecting answer."
    ),
}
REVIEW_RUBRIC_VERSION = REVIEW_RUBRIC["version"]
REVIEW_RUBRIC_SHA256 = _sha256(_canonical_bytes(REVIEW_RUBRIC))


def score_answers(
    dataset,
    run: AnswerRun,
    run_sha256: str,
    criteria: CriteriaSet,
    criteria_sha256: str,
    reviews: ReviewSet | None = None,
) -> dict:
    if run.dataset_sha256 != dataset.sha256:
        raise ValueError("run does not match dataset bytes")
    if criteria.dataset_sha256 != dataset.sha256 or run.criteria_sha256 != criteria_sha256:
        raise ValueError("run or criteria do not match the frozen dataset/criteria bytes")
    queries = {query.id: query for query in dataset.data.queries}
    criteria_by_id = {item.query_id: item for item in criteria.criteria}
    if {case.query_id for case in run.cases} != set(queries):
        raise ValueError("run must include every query exactly once")
    if len({case.query_id for case in run.cases}) != len(run.cases):
        raise ValueError("duplicate query result")
    if set(criteria_by_id) != set(queries) or len(criteria_by_id) != len(criteria.criteria):
        raise ValueError("criteria must include every query exactly once")
    evidence_by_id = {item.id: item for item in dataset.data.evidence}
    for query_id, query in queries.items():
        item = criteria_by_id[query_id]
        gold = set(query.relevant_ids)
        fact_evidence = {evidence_id for fact in item.facts for evidence_id in fact.evidence_ids}
        if (
            item.expected_answerability != ("answerable" if gold else "unanswerable")
            or fact_evidence != gold
            or any(
                evidence_id not in gold
                for fact in item.facts
                for evidence_id in fact.evidence_ids
            )
        ):
            raise ValueError("query criteria do not match frozen answerability/gold evidence")
        if any(
            fact.text not in evidence_by_id[evidence_id].quote
            for fact in item.facts
            for evidence_id in fact.evidence_ids
        ):
            raise ValueError("query criteria facts must match the cited frozen evidence text")
    if reviews is not None:
        if (
            reviews.dataset_sha256 != dataset.sha256
            or reviews.criteria_sha256 != criteria_sha256
            or reviews.run_sha256 != run_sha256
        ):
            raise ValueError("review set is not bound to these input bytes")
        if (
            reviews.rubric_version != REVIEW_RUBRIC_VERSION
            or reviews.rubric_sha256 != REVIEW_RUBRIC_SHA256
        ):
            raise ValueError("review rubric does not match this evaluator version")
        if {item.query_id for item in reviews.reviews} != set(queries):
            raise ValueError("review set must include every query exactly once")
        if len({item.query_id for item in reviews.reviews}) != len(reviews.reviews):
            raise ValueError("duplicate human review")

    query_rows = []
    for case in run.cases:
        query = queries[case.query_id]
        query_criteria = criteria_by_id[case.query_id]
        if any(
            evidence.dataset_evidence_id is not None
            and evidence.dataset_evidence_id not in evidence_by_id
            for evidence in case.evidence
        ):
            raise ValueError("unknown synthetic dataset evidence ID")
        for evidence in case.evidence:
            if evidence.dataset_evidence_id is None:
                continue
            gold_evidence = evidence_by_id[evidence.dataset_evidence_id]
            if (
                evidence.dataset_document_id != gold_evidence.document_id
                or evidence.source_id != gold_evidence.document_id
                or evidence.start != gold_evidence.start
                or evidence.end != gold_evidence.end
                or evidence.text != gold_evidence.quote
            ):
                raise ValueError("synthetic evidence mapping does not match its exact gold span")

        prompt = build_prompt(
            query.text,
            {"revision": 0, "messages": [], "memories": []},
            [item.model_dump(exclude={"dataset_evidence_id"}) for item in case.evidence],
        )
        input_payload = {
            "query_id": case.query_id,
            "question": query.text,
            "review_criteria": query_criteria.model_dump(),
            "criteria_sha256": criteria_sha256,
            "prompt": prompt.payload,
            "dataset_evidence_map": {
                item.chunk_id: {
                    "document_id": item.dataset_document_id,
                    "evidence_id": item.dataset_evidence_id,
                    "start": item.start,
                    "end": item.end,
                }
                for item in case.evidence
            },
            "run_marks_model_invoked": case.run_marks_model_invoked,
            "raw_response": case.raw_response,
            "call_error": case.call_error,
        }
        input_case_sha256 = _sha256(_canonical_bytes(input_payload))
        answer_sha256 = _sha256_text(case.raw_response) if case.raw_response is not None else None

        raw_status = None
        final_status = None
        outcome = None
        final_answer = None
        final_answer_display = None
        final_unanswered_questions = []
        final_citations = []
        valid_contract = False
        if not case.run_marks_model_invoked:
            outcome = "no_candidates" if not case.evidence else "not_called"
            final_status = "insufficient_evidence" if not case.evidence else None
            if outcome == "no_candidates":
                final_answer = INSUFFICIENT_ANSWERS["no_candidates"]
                final_answer_display = final_answer
        elif case.call_error:
            outcome = "call_failed"
        else:
            try:
                answer = validate_answer(case.raw_response, prompt)
                raw_status = answer["status"]
                valid_contract = True
                final = assess_evidence(
                    answer,
                    len(prompt.evidence),
                    evidence=prompt.evidence,
                    question=prompt.payload["question"],
                )
                final_status = final["status"]
                outcome = final["evidence_assessment"]["outcome"]
                final_answer = final["answer"]
                final_answer_display = display_answer_text(final)
                final_unanswered_questions = final.get("unanswered_questions", [])
                final_citations = final["citations"]
            except AnswerError:
                outcome = "contract_invalid"

        cited_gold = {
            item.dataset_evidence_id
            for citation in final_citations
            for item in case.evidence
            if item.chunk_id == citation["chunk_id"] and item.dataset_evidence_id
        }
        gold = set(query.relevant_ids)
        coverage = (
            {
                "matched": len(gold & cited_gold),
                "total": len(gold),
            }
            if gold
            else None
        )
        final_answer_sha256 = _sha256_text(final_answer) if final_answer is not None else None
        final_answer_display_sha256 = (
            _sha256_text(final_answer_display) if final_answer_display is not None else None
        )
        final_unanswered_questions_sha256 = _sha256(
            _canonical_bytes(final_unanswered_questions)
        )
        result_payload = {
            "rule_version": "answer-eval-rules-v2",
            "review_rubric_version": REVIEW_RUBRIC_VERSION,
            "review_rubric_sha256": REVIEW_RUBRIC_SHA256,
            "input_case_sha256": input_case_sha256,
            "criteria_sha256": criteria_sha256,
            "answer_sha256": answer_sha256,
            "raw_status": raw_status,
            "final_status": final_status,
            "outcome": outcome,
            "final_answer": final_answer,
            "final_answer_display": final_answer_display,
            "final_answer_display_sha256": final_answer_display_sha256,
            "final_unanswered_questions": final_unanswered_questions,
            "final_unanswered_questions_sha256": final_unanswered_questions_sha256,
            "final_citations": final_citations,
        }
        case_sha256 = _sha256(_canonical_bytes(result_payload))
        query_rows.append(
            {
                "query_id": case.query_id,
                "review_criteria": query_criteria.model_dump(),
                "query_answerable_by_dataset": bool(gold),
                "run_marks_model_invoked": case.run_marks_model_invoked,
                "candidate_count": len(prompt.evidence),
                "raw_contract_valid": valid_contract,
                "raw_status": raw_status,
                "final_status": final_status,
                "final_answer": final_answer,
                "final_answer_display": final_answer_display,
                "final_answer_display_sha256": final_answer_display_sha256,
                "final_unanswered_questions": final_unanswered_questions,
                "final_unanswered_questions_sha256": final_unanswered_questions_sha256,
                "final_citation_count": len(final_citations),
                "outcome": outcome,
                "final_answer_gold_citation_coverage": coverage,
                "case_sha256": case_sha256,
                "answer_sha256": answer_sha256,
                "final_answer_sha256": final_answer_sha256,
                "final_citations": final_citations,
            }
        )

    review_by_id = {item.query_id: item for item in reviews.reviews} if reviews else {}
    rows_by_id = {row["query_id"]: row for row in query_rows}
    for query_id, review in review_by_id.items():
        row = rows_by_id[query_id]
        if (
            review.case_sha256 != row["case_sha256"]
            or review.answer_sha256 != row["answer_sha256"]
            or review.final_answer_sha256 != row["final_answer_sha256"]
            or review.final_citation_count != row["final_citation_count"]
            or reviews.criteria_sha256 != criteria_sha256
            or review.rubric_version != REVIEW_RUBRIC_VERSION
            or review.rubric_sha256 != REVIEW_RUBRIC_SHA256
        ):
            raise ValueError("human review is not bound to this exact final result and rubric")
        ratings = review.model_dump()
        no_substantive_answer = row["final_status"] not in (
            "answered",
            "partially_answered",
            "conflicting_evidence",
        )
        if no_substantive_answer and any(
            ratings[key] not in ("not_applicable", "pending")
            for key in ("factual_correctness", "subquestion_coverage")
        ):
            raise ValueError("no substantive answer cannot receive factual/coverage ratings")
        if row["final_citation_count"] == 0 and ratings["citation_support"] not in (
            "not_applicable",
            "pending",
        ):
            raise ValueError("answer without final citations cannot receive citation ratings")
        if row["final_status"] not in (
            "insufficient_evidence",
            "answered",
            "partially_answered",
            "conflicting_evidence",
        ) and ratings["abstention_appropriate"] not in ("not_applicable", "pending"):
            raise ValueError("call failures and invalid outputs cannot receive abstention ratings")
    for row in query_rows:
        row["human_review"] = review_by_id[row["query_id"]].model_dump() if reviews else None

    answerable = [row for row in query_rows if row["query_answerable_by_dataset"]]
    unanswerable = [row for row in query_rows if not row["query_answerable_by_dataset"]]
    called_with_candidates_unanswerable = [
        row
        for row in unanswerable
        if row["run_marks_model_invoked"] and row["candidate_count"] > 0
    ]
    outcome_counts = Counter(row["outcome"] for row in query_rows)
    human_fields = (
        "factual_correctness",
        "citation_support",
        "subquestion_coverage",
        "abstention_appropriate",
    )
    human_summary = {}
    for field in human_fields:
        counts = Counter(
            review_by_id[row["query_id"]].model_dump()[field]
            for row in query_rows
            if row["query_id"] in review_by_id
        )
        human_summary[field] = {
            "pass": counts["pass"],
            "fail": counts["fail"],
            "not_applicable": counts["not_applicable"],
            "pending": counts["pending"] + (len(query_rows) - len(review_by_id)),
        }

    reviews_complete = reviews is not None and all(
        review.model_dump()[field] != "pending"
        for review in reviews.reviews
        for field in human_fields
    )
    return {
        "report_version": "answer-eval-report-v2",
        "source": "mock",
        "run_id": run.run_id,
        "dataset_version": dataset.data.version,
        "dataset_sha256": dataset.sha256,
        "criteria_sha256": criteria_sha256,
        "run_sha256": run_sha256,
        "model_quality": "not_measured",
        "model_approval": False,
        "semantic_answer_quality": "not_measured",
        "raw_contract_valid_count": sum(row["raw_contract_valid"] for row in query_rows),
        "query_count": len(query_rows),
        "final_outcome_counts": dict(sorted(outcome_counts.items())),
        "unanswerable_final_abstention": {
            "count": sum(
                row["final_status"] == "insufficient_evidence" for row in unanswerable
            ),
            "denominator": len(unanswerable),
        },
        "answerable_final_refusal": {
            "count": sum(
                row["final_status"] == "insufficient_evidence" for row in answerable
            ),
            "denominator": len(answerable),
        },
        "unanswerable_run_marked_model_abstention_with_candidates": {
            "count": sum(
                row["raw_status"] == "insufficient_evidence"
                and row["outcome"] == "model_abstained"
                for row in called_with_candidates_unanswerable
            ),
            "denominator": len(called_with_candidates_unanswerable),
        },
        "manual_review": {
            "status": (
                "not_measured"
                if reviews is None
                else "complete"
                if reviews_complete
                else "in_progress"
            ),
            "rubric": REVIEW_RUBRIC,
            "metrics": human_summary,
            "does_not_change_model_approval": True,
            "rubric_version": REVIEW_RUBRIC_VERSION,
            "rubric_sha256": REVIEW_RUBRIC_SHA256,
        },
        "per_query": query_rows,
        "limitations": [
            "Mock outputs do not measure real model quality, latency, or provider cost.",
            "Contract and deterministic evidence checks do not establish semantic correctness.",
            "The companion per-query criteria are human-authored checks, not an "
            "independently validated semantic answer key.",
            "v4 has no dedicated partially-answerable or conflicting-answer labels.",
        ],
    }


def review_template(report: dict) -> dict:
    return {
        "schema_version": "answer-eval-review-v2",
        "dataset_sha256": report["dataset_sha256"],
        "criteria_sha256": report["criteria_sha256"],
        "run_sha256": report["run_sha256"],
        "rubric_version": REVIEW_RUBRIC_VERSION,
        "rubric_sha256": REVIEW_RUBRIC_SHA256,
        "reviews": [
            {
                "query_id": row["query_id"],
                "case_sha256": row["case_sha256"],
                "answer_sha256": row["answer_sha256"],
                "final_answer_sha256": row["final_answer_sha256"],
                "final_citation_count": row["final_citation_count"],
                "rubric_version": REVIEW_RUBRIC_VERSION,
                "rubric_sha256": REVIEW_RUBRIC_SHA256,
                "factual_correctness": "pending",
                "citation_support": "pending",
                "subquestion_coverage": "pending",
                "abstention_appropriate": "pending",
                "evidence_notes": [],
                "reason": "",
                "reviewer_id": None,
            }
            for row in report["per_query"]
        ],
    }


def _write_new_json(path: Path, value):
    serialized = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    payload = serialized.encode("utf-8", errors="backslashreplace")
    no_follow = getattr(os, "O_NOFOLLOW", None)
    directory_only = getattr(os, "O_DIRECTORY", None)
    if no_follow is None or directory_only is None:
        raise OSError("secure report creation requires O_NOFOLLOW and O_DIRECTORY support")

    # Stage privately beside the destination, then publish with an atomic,
    # no-overwrite hard link so a partial report is never visible at `path`.
    parent_path = path.parent.resolve(strict=True)
    parent_fd = os.open(parent_path, os.O_RDONLY | directory_only | no_follow)
    try:
        with tempfile.TemporaryDirectory(prefix=".vka-answer-eval-", dir=parent_path) as staging:
            staging_fd = os.open(Path(staging), os.O_RDONLY | directory_only | no_follow)
            try:
                descriptor = os.open(
                    "report.json",
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | no_follow,
                    0o600,
                    dir_fd=staging_fd,
                )
                try:
                    os.fchmod(descriptor, 0o600)
                    file_info = os.fstat(descriptor)
                    if (
                        not stat.S_ISREG(file_info.st_mode)
                        or stat.S_IMODE(file_info.st_mode) != 0o600
                    ):
                        raise OSError("report file permissions could not be restricted to 0600")
                    view = memoryview(payload)
                    while view:
                        written = os.write(descriptor, view)
                        if written <= 0:
                            raise OSError("short write while creating answer evaluation report")
                        view = view[written:]
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)

                os.link(
                    "report.json",
                    path.name,
                    src_dir_fd=staging_fd,
                    dst_dir_fd=parent_fd,
                    follow_symlinks=False,
                )
            finally:
                os.close(staging_fd)
    finally:
        os.close(parent_fd)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline replay of mock answer outputs")
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--criteria", required=True, type=Path)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument(
        "--output", required=True, type=Path, help="New JSON report; never overwritten"
    )
    parser.add_argument("--reviews", type=Path, help="Optional human review bound to run bytes")
    args = parser.parse_args(argv)
    try:
        dataset = load_dataset(args.dataset)
        criteria, criteria_hash = load_criteria(args.criteria)
        run_data, run_bytes = read_json(args.run)
        run = AnswerRun.model_validate(run_data)
        run_hash = _sha256(run_bytes)
        reviews = None
        if args.reviews:
            review_data, _ = read_json(args.reviews)
            reviews = ReviewSet.model_validate(review_data)
        report = score_answers(dataset, run, run_hash, criteria, criteria_hash, reviews)
        if not args.reviews:
            report["review_template"] = review_template(report)
        _write_new_json(args.output, report)
    except (OSError, ValueError, AnswerError):
        print(
            "Answer evaluation failed: check hashes, query IDs, evidence spans, and reviews.",
            file=sys.stderr,
        )
        return 2
    print(
        "Mock answer replay saved. Semantic model quality is not measured; "
        "model approval remains false."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
