"""Bounded DeepSeek answer evaluation on the frozen synthetic v4 set."""

import argparse
import asyncio
import hashlib
import json
import os
import re
import stat
import sys
import time
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from vka_core.agent_runtime import AgentRuntime, AgentRuntimeError
from vka_core.answer_eval import (
    AnswerCase,
    AnswerRun,
    AnswerUsage,
    CriteriaSet,
    ProviderEvaluation,
    _canonical_bytes,
    _sha256,
    _write_new_json,
    load_criteria,
    review_template,
    score_answers,
)
from vka_core.chat_contracts import build_prompt
from vka_core.retrieval_eval import Dataset, load_dataset, read_json

DATASET_SHA256 = "70395eaefb00a7d683744f7a51c48121522bec5f8e8cc1e55dd827cb93ee4238"
CRITERIA_SHA256 = "8bbd2239f79e7bcd166d6c9be063c54c48944e947e995530b7e66ca740e70b63"
RETRIEVAL_SHA256 = "5ce7659eb8f68b8338ff9ce51831d858ea66992d74a23172a84a8186b051f178"
RETRIEVAL_VERSION = "dev063-small-reranker-v1"
PROVIDER = "deepseek"
ENDPOINT = "https://api.deepseek.com"
DEFAULT_MODEL_ID = "deepseek-flash"
REQUEST_LIMIT = 19
EVIDENCE_PER_QUERY = 5
TIMEOUT_SECONDS = 30
MAX_OUTPUT_TOKENS = 384
MAX_PROMPT_BYTES = 4_000
MAX_INPUT_TOKENS_PER_CALL = 8_192
MAX_PROVIDER_REQUEST_BYTES = 6_000
MAX_CREDENTIAL_BYTES = 4_096
PRICING_CHECKED_ON = "2026-11-30"
PRICING_SOURCE_URL = "https://api-docs.deepseek.com/quick_start/pricing/"
INPUT_PRICE_USD_PER_MILLION = 0.30
OUTPUT_PRICE_USD_PER_MILLION = 1.20
CONSERVATIVE_MAX_COST_USD = 0.0554496
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")


def _read_credential(path: Path) -> str:
    """Read one 0600 credential file without following symlinks or printing content."""
    no_follow = getattr(os, "O_NOFOLLOW", None)
    if no_follow is None:
        raise ValueError("secure credential access is unavailable")
    descriptor = os.open(path, os.O_RDONLY | no_follow)
    secret_buffer = bytearray()
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
            raise ValueError("credential file must be a regular 0600 file")
        while len(secret_buffer) <= MAX_CREDENTIAL_BYTES:
            chunk = os.read(descriptor, min(1024, MAX_CREDENTIAL_BYTES + 1 - len(secret_buffer)))
            if not chunk:
                break
            secret_buffer.extend(chunk)
        if len(secret_buffer) > MAX_CREDENTIAL_BYTES:
            raise ValueError("credential file exceeds the private input limit")
        if any(byte > 0x7F for byte in secret_buffer):
            raise ValueError("credential file must contain ASCII text")
        text = secret_buffer.decode("ascii").strip()
    finally:
        for index in range(len(secret_buffer)):
            secret_buffer[index] = 0
        os.close(descriptor)

    if text.startswith("DEEPSEEK_API_KEY="):
        text = text.removeprefix("DEEPSEEK_API_KEY=").strip()
    if not text or "\n" in text or "\r" in text or not re.fullmatch(r"[\x21-\x7e]{1,4096}", text):
        raise ValueError("credential file must contain one ASCII key")
    return text


def _validate_destination(path: Path):
    parent = path.parent.resolve(strict=True)
    if not parent.is_dir():
        raise ValueError("output parent must be an existing directory")
    if os.path.lexists(path):
        raise ValueError("output path already exists")


def _prepare_cases(dataset: Dataset, criteria: CriteriaSet, rankings: dict) -> list[dict]:
    evidence_by_id = {item.id: item for item in dataset.data.evidence}
    documents_by_id = {item.id: item for item in dataset.data.documents}
    queries_by_id = {item.id: item for item in dataset.data.queries}
    criteria_by_id = {item.query_id: item for item in criteria.criteria}
    if set(rankings) != set(queries_by_id):
        raise ValueError("retrieval artifact must cover every frozen query")

    plan = []
    for query in dataset.data.queries:
        ranked_ids = rankings[query.id]
        if (
            not isinstance(ranked_ids, list)
            or len(ranked_ids) < EVIDENCE_PER_QUERY
            or len(ranked_ids) != len(set(ranked_ids))
            or any(item_id not in evidence_by_id for item_id in ranked_ids)
        ):
            raise ValueError("retrieval artifact contains invalid evidence rankings")
        selected = []
        for evidence_id in ranked_ids[:EVIDENCE_PER_QUERY]:
            item = evidence_by_id[evidence_id]
            document = documents_by_id[item.document_id]
            chunk_id = _sha256(
                _canonical_bytes({"dataset_sha256": dataset.sha256, "evidence_id": item.id})
            )
            selected.append(
                {
                    "chunk_id": chunk_id,
                    "source_id": item.document_id,
                    "version_sha256": hashlib.sha256(document.text.encode("utf-8")).hexdigest(),
                    "start": item.start,
                    "end": item.end,
                    "text": item.quote,
                    "dataset_document_id": item.document_id,
                    "dataset_evidence_id": item.id,
                }
            )
        prompt_evidence = [
            {key: value for key, value in item.items() if not key.startswith("dataset_")}
            for item in selected
        ]
        prompt = build_prompt(
            query.text,
            {"revision": 0, "messages": [], "memories": []},
            prompt_evidence,
        )
        if len(_canonical_bytes(prompt.payload)) > MAX_PROMPT_BYTES:
            raise ValueError("prepared provider prompt exceeds the fixed byte limit")
        criterion = criteria_by_id[query.id]
        plan.append(
            {
                "query_id": query.id,
                "evidence": selected,
                "prompt": prompt.payload,
                "invoke": criterion.expected_answerability != "ambiguous",
            }
        )
    if sum(item["invoke"] for item in plan) != REQUEST_LIMIT:
        raise ValueError("frozen criteria do not match the request cap")
    return plan


def _load_plan(dataset_path: Path, criteria_path: Path, retrieval_path: Path):
    dataset = load_dataset(dataset_path)
    if dataset.sha256 != DATASET_SHA256 or dataset.data.version != "chinese-smoke-v4":
        raise ValueError("dataset does not match the frozen synthetic v4 bytes")
    criteria, criteria_sha = load_criteria(criteria_path)
    if criteria_sha != CRITERIA_SHA256 or not criteria.schema_version.endswith("-v2"):
        raise ValueError("criteria do not match the frozen synthetic v4 v2 bytes")
    if criteria.dataset_sha256 != dataset.sha256:
        raise ValueError("criteria are not bound to this dataset")
    retrieval, retrieval_bytes = read_json(retrieval_path)
    retrieval_sha = _sha256(retrieval_bytes)
    if retrieval_sha != RETRIEVAL_SHA256:
        raise ValueError("retrieval artifact does not match the frozen local reranker bytes")
    if (
        retrieval.get("report_version") != RETRIEVAL_VERSION
        or retrieval.get("mode") != "local_model"
        or retrieval.get("dataset_sha256") != dataset.sha256
        or retrieval.get("model_approval") is not False
        or retrieval.get("reranked_scope", retrieval.get("rerank_scope"))
        != "permutation_of_candidates_only"
    ):
        raise ValueError("retrieval artifact metadata is not eligible for this evaluation")
    reranked = retrieval.get("reranked")
    rankings = reranked.get("rankings") if isinstance(reranked, dict) else None
    if not isinstance(rankings, dict):
        raise ValueError("retrieval artifact has no reranked query mapping")
    plan = _prepare_cases(dataset, criteria, rankings)
    return dataset, criteria, criteria_sha, retrieval_sha, plan


def _provider_runtime(*, model_id: str, api_key: str):
    return AgentRuntime(
        model_id=model_id,
        base_url=ENDPOINT,
        api_key=api_key,
        timeout_seconds=TIMEOUT_SECONDS,
        max_output_tokens=MAX_OUTPUT_TOKENS,
        max_request_bytes=MAX_PROVIDER_REQUEST_BYTES,
    )


async def _collect(
    plan: list[dict],
    *,
    api_key: str,
    model_id: str,
    dataset_sha256: str,
    criteria_sha256: str,
    retrieval_sha256: str,
    runtime_factory=_provider_runtime,
) -> AnswerRun:
    runtime = runtime_factory(model_id=model_id, api_key=api_key)
    cases = []
    attempted_calls = 0
    failed_calls = 0
    input_tokens = 0
    output_tokens = 0
    complete_usage_count = 0
    stop_after_failure = False
    runtime_close_failed = False
    try:
        for item in plan:
            if not item["invoke"] or stop_after_failure:
                cases.append(
                    AnswerCase(
                        query_id=item["query_id"],
                        evidence=item["evidence"],
                        run_marks_model_invoked=False,
                    )
                )
                continue

            attempted_calls += 1
            started = time.monotonic()
            try:
                response = await runtime.generate(item["prompt"])
                duration_ms = max(0, min(300_000, round((time.monotonic() - started) * 1000)))
                text = response["text"]
                if not isinstance(text, str) or len(text) > 32_768:
                    raise ValueError("provider response exceeded the evaluation output limit")
                usage = AnswerUsage(
                    input_tokens=response["input_tokens"],
                    output_tokens=response["output_tokens"],
                    duration_ms=duration_ms,
                )
                input_tokens += usage.input_tokens or 0
                output_tokens += usage.output_tokens or 0
                complete_usage_count += 1
                if (
                    (usage.input_tokens or 0) > MAX_INPUT_TOKENS_PER_CALL
                    or (usage.output_tokens or 0) > MAX_OUTPUT_TOKENS
                ):
                    failed_calls += 1
                    stop_after_failure = True
                    cases.append(
                        AnswerCase(
                            query_id=item["query_id"],
                            evidence=item["evidence"],
                            run_marks_model_invoked=True,
                            call_error="provider_error",
                            usage=usage,
                        )
                    )
                    continue
                if api_key in text:
                    failed_calls += 1
                    stop_after_failure = True
                    cases.append(
                        AnswerCase(
                            query_id=item["query_id"],
                            evidence=item["evidence"],
                            run_marks_model_invoked=True,
                            call_error="sensitive_output_rejected",
                            usage=usage,
                        )
                    )
                    continue
                cases.append(
                    AnswerCase(
                        query_id=item["query_id"],
                        evidence=item["evidence"],
                        run_marks_model_invoked=True,
                        raw_response=text,
                        usage=usage,
                    )
                )
            except AgentRuntimeError as exc:
                duration_ms = max(0, min(300_000, round((time.monotonic() - started) * 1000)))
                usage = None
                if exc.usage:
                    usage = AnswerUsage(
                        input_tokens=exc.usage["input_tokens"],
                        output_tokens=exc.usage["output_tokens"],
                        duration_ms=duration_ms,
                    )
                    input_tokens += usage.input_tokens or 0
                    output_tokens += usage.output_tokens or 0
                    complete_usage_count += 1
                failed_calls += 1
                stop_after_failure = True
                cases.append(
                    AnswerCase(
                        query_id=item["query_id"],
                        evidence=item["evidence"],
                        run_marks_model_invoked=True,
                        call_error="provider_error",
                        usage=usage,
                    )
                )
            except TimeoutError:
                duration_ms = max(0, min(300_000, round((time.monotonic() - started) * 1000)))
                failed_calls += 1
                stop_after_failure = True
                cases.append(
                    AnswerCase(
                        query_id=item["query_id"],
                        evidence=item["evidence"],
                        run_marks_model_invoked=True,
                        call_error="timeout",
                        usage=AnswerUsage(duration_ms=duration_ms),
                    )
                )
            except (KeyError, TypeError, ValueError, ValidationError):
                duration_ms = max(0, min(300_000, round((time.monotonic() - started) * 1000)))
                failed_calls += 1
                stop_after_failure = True
                cases.append(
                    AnswerCase(
                        query_id=item["query_id"],
                        evidence=item["evidence"],
                        run_marks_model_invoked=True,
                        call_error="provider_error",
                        usage=AnswerUsage(duration_ms=duration_ms),
                    )
                )
    finally:
        try:
            await runtime.close()
        except AgentRuntimeError:
            runtime_close_failed = True

    metadata = ProviderEvaluation(
        provider=PROVIDER,
        model_id=model_id,
        retrieval_run_sha256=retrieval_sha256,
        request_limit=REQUEST_LIMIT,
        max_request_bytes=MAX_PROVIDER_REQUEST_BYTES,
        input_token_stop_threshold_per_call=MAX_INPUT_TOKENS_PER_CALL,
        max_output_tokens_per_call=MAX_OUTPUT_TOKENS,
        attempted_calls=attempted_calls,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        complete_usage_count=complete_usage_count,
        failed_calls=failed_calls,
        pricing_checked_on=PRICING_CHECKED_ON,
        pricing_basis="peak_cache_miss_upper_estimate",
        cost_ceiling_assumption=(
            "input_usage_at_most_8192_tokens_per_call; stop_after_reported_overage; "
            "not_a_provider_billing_cap"
        ),
        pricing_source_url=PRICING_SOURCE_URL,
        input_price_usd_per_million=INPUT_PRICE_USD_PER_MILLION,
        output_price_usd_per_million=OUTPUT_PRICE_USD_PER_MILLION,
        estimated_cost_usd=round(
            (
                input_tokens * INPUT_PRICE_USD_PER_MILLION
                + output_tokens * OUTPUT_PRICE_USD_PER_MILLION
            )
            / 1_000_000,
            8,
        ),
        estimated_cost_complete=complete_usage_count == attempted_calls,
        estimated_cost_ceiling_usd=CONSERVATIVE_MAX_COST_USD,
        cost_ceiling_is_hard_provider_cap=False,
        runtime_close_failed=runtime_close_failed,
    )
    return AnswerRun(
        schema_version="answer-eval-run-v2",
        source="provider",
        run_id="deepseek-v4-" + uuid4().hex,
        dataset_sha256=dataset_sha256,
        criteria_sha256=criteria_sha256,
        cases=cases,
        provider_evaluation=metadata,
    )


async def evaluate(
    *,
    dataset_path: Path,
    criteria_path: Path,
    retrieval_path: Path,
    credential_file: Path,
    output_path: Path,
    model_id: str = DEFAULT_MODEL_ID,
    runtime_factory=_provider_runtime,
) -> dict:
    if not _MODEL_ID.fullmatch(model_id):
        raise ValueError("invalid DeepSeek model identifier")
    _validate_destination(output_path)
    dataset, criteria, criteria_sha, retrieval_sha, plan = _load_plan(
        dataset_path, criteria_path, retrieval_path
    )
    api_key = _read_credential(credential_file)
    run = await _collect(
        plan,
        api_key=api_key,
        model_id=model_id,
        dataset_sha256=dataset.sha256,
        criteria_sha256=criteria_sha,
        retrieval_sha256=retrieval_sha,
        runtime_factory=runtime_factory,
    )
    run_bytes = _canonical_bytes(run.model_dump())
    report = score_answers(dataset, run, _sha256(run_bytes), criteria, criteria_sha)
    report["review_template"] = review_template(report)
    serialized_report = json.dumps(report, ensure_ascii=False, separators=(",", ":"))
    if api_key in serialized_report:
        raise ValueError("private credential matched the generated report")
    _write_new_json(output_path, report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run a bounded DeepSeek answer evaluation on synthetic v4 data"
    )
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--criteria", required=True, type=Path)
    parser.add_argument("--retrieval-run", required=True, type=Path)
    parser.add_argument("--credential-file", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--model", default=DEFAULT_MODEL_ID)
    args = parser.parse_args(argv)
    try:
        report = asyncio.run(
            evaluate(
                dataset_path=args.dataset,
                criteria_path=args.criteria,
                retrieval_path=args.retrieval_run,
                credential_file=args.credential_file,
                output_path=args.output,
                model_id=args.model,
            )
        )
    except (OSError, UnicodeError, ValueError, ValidationError, AgentRuntimeError):
        print(
            "Provider answer evaluation stopped; no sensitive details were recorded.",
            file=sys.stderr,
        )
        return 2
    metadata = report["provider_evaluation"]
    print(
        "Provider answer evaluation saved; "
        f"source={report['source']}, model={metadata['model_id']}, "
        f"calls={metadata['attempted_calls']}/{metadata['request_limit']}, "
        f"failures={metadata['failed_calls']}, model_approval=false."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
