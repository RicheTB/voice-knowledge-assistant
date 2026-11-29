import asyncio
import copy
import json
import stat
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError
from vka_core.agent_runtime import AgentRuntime, AgentRuntimeError
from vka_core.answer_eval import AnswerRun, load_criteria
from vka_core.provider_answer_eval import (
    DEFAULT_MODEL_ID,
    MAX_OUTPUT_TOKENS,
    MAX_PROMPT_BYTES,
    MAX_PROVIDER_REQUEST_BYTES,
    REQUEST_LIMIT,
    TIMEOUT_SECONDS,
    _collect,
    _load_plan,
    _provider_runtime,
    _read_credential,
    evaluate,
)
from vka_core.retrieval_eval import load_dataset

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "evals/chinese-smoke-v4/dataset.json"
CRITERIA = ROOT / "evals/chinese-smoke-v4/answer-criteria-v2.json"
RETRIEVAL = ROOT / "evals/chinese-smoke-v4/bge-small-reranker-result.json"


def _private_key(path: Path, value="synthetic-test-key-never-real"):
    path.write_text(value + "\n", encoding="ascii")
    path.chmod(0o600)
    return path


class SuccessfulRuntime:
    def __init__(self, *, response=None, error=None):
        self.response = response or {
            "text": json.dumps(
                {
                    "status": "insufficient_evidence",
                    "answer": "现有资料不足以回答该问题。",
                    "citations": [],
                },
                ensure_ascii=False,
            ),
            "input_tokens": 100,
            "output_tokens": 20,
            "request_id": "synthetic-request-id",
        }
        self.error = error
        self.calls = []
        self.closed = False

    async def generate(self, payload):
        self.calls.append(payload)
        if self.error:
            raise self.error
        return self.response

    async def close(self):
        self.closed = True


def test_plan_is_bound_to_frozen_v4_top_five_and_excludes_q19():
    dataset, criteria, _, retrieval_sha, plan = _load_plan(DATASET, CRITERIA, RETRIEVAL)

    assert dataset.sha256
    assert retrieval_sha
    assert len(plan) == 20
    assert sum(item["invoke"] for item in plan) == REQUEST_LIMIT == 19
    assert next(item for item in plan if item["query_id"] == "v4-q19")["invoke"] is False
    assert all(len(item["evidence"]) == 5 for item in plan)
    assert all(
        len(json.dumps(item["prompt"], ensure_ascii=False)) <= MAX_PROMPT_BYTES
        for item in plan
    )


def test_provider_runtime_has_fixed_endpoint_retry_timeout_and_output_caps(monkeypatch):
    captured = {}

    def make_runtime(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("vka_core.provider_answer_eval.AgentRuntime", make_runtime)
    _provider_runtime(model_id=DEFAULT_MODEL_ID, api_key="synthetic-test-key")

    assert captured == {
        "model_id": DEFAULT_MODEL_ID,
        "base_url": "https://api.deepseek.com",
        "api_key": "synthetic-test-key",
        "timeout_seconds": TIMEOUT_SECONDS,
        "max_output_tokens": MAX_OUTPUT_TOKENS,
        "max_request_bytes": MAX_PROVIDER_REQUEST_BYTES,
    }
    assert TIMEOUT_SECONDS == 30
    assert MAX_OUTPUT_TOKENS == 384


def test_agents_sdk_full_requests_stay_under_preflight_byte_cap():
    _, _, _, _, plan = _load_plan(DATASET, CRITERIA, RETRIEVAL)
    request_sizes = []

    def handler(request):
        request_sizes.append(len(request.content))
        response = {
            "id": "synthetic-request",
            "object": "chat.completion",
            "created": 0,
            "model": DEFAULT_MODEL_ID,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "合成响应"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 20,
                "total_tokens": 120,
            },
        }
        return httpx.Response(200, json=response)

    async def scenario():
        runtime = AgentRuntime(
            model_id=DEFAULT_MODEL_ID,
            base_url="https://api.deepseek.com",
            api_key="synthetic-test-key",
            transport=httpx.MockTransport(handler),
            timeout_seconds=TIMEOUT_SECONDS,
            max_output_tokens=MAX_OUTPUT_TOKENS,
            max_request_bytes=MAX_PROVIDER_REQUEST_BYTES,
        )
        try:
            for item in plan:
                if item["invoke"]:
                    await runtime.generate(item["prompt"])
        finally:
            await runtime.close()

    asyncio.run(scenario())
    assert len(request_sizes) == REQUEST_LIMIT
    assert max(request_sizes) <= MAX_PROVIDER_REQUEST_BYTES


def test_successful_provider_run_is_private_and_skips_ambiguous_query(tmp_path):
    key = _private_key(tmp_path / "credential")
    output = tmp_path / "private" / "report.json"
    output.parent.mkdir(mode=0o700)
    runtime = SuccessfulRuntime()

    report = asyncio.run(
        evaluate(
            dataset_path=DATASET,
            criteria_path=CRITERIA,
            retrieval_path=RETRIEVAL,
            credential_file=key,
            output_path=output,
            runtime_factory=lambda **_: runtime,
        )
    )

    stored = output.read_text(encoding="utf-8")
    assert len(runtime.calls) == 19
    assert runtime.closed
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert "synthetic-test-key-never-real" not in stored
    assert report["source"] == "provider"
    assert report["provider_evaluation"]["provider"] == "deepseek"
    assert report["provider_evaluation"]["attempted_calls"] == 19
    assert report["provider_evaluation"]["failed_calls"] == 0
    assert report["provider_evaluation"]["estimated_cost_complete"] is True
    assert report["provider_evaluation"]["estimated_cost_ceiling_usd"] == 0.0554496
    assert report["provider_evaluation"]["cost_ceiling_is_hard_provider_cap"] is False
    assert "not_a_provider_billing_cap" in report["provider_evaluation"]["cost_ceiling_assumption"]
    assert report["provider_evaluation"]["estimated_cost_usd"] == 0.001026
    assert report["model_approval"] is False
    assert report["semantic_answer_quality"] == "not_measured"
    assert next(row for row in report["per_query"] if row["query_id"] == "v4-q19")[
        "run_marks_model_invoked"
    ] is False


def test_provider_run_v2_loads_legacy_budget_and_rejects_mismatched_pair():
    dataset, _, criteria_sha, retrieval_sha, plan = _load_plan(DATASET, CRITERIA, RETRIEVAL)
    runtime = SuccessfulRuntime()

    async def scenario():
        return await _collect(
            plan,
            api_key="synthetic-test-key-never-real",
            model_id=DEFAULT_MODEL_ID,
            dataset_sha256=dataset.sha256,
            criteria_sha256=criteria_sha,
            retrieval_sha256=retrieval_sha,
            runtime_factory=lambda **_: runtime,
        )

    latest = asyncio.run(scenario()).model_dump()
    legacy = copy.deepcopy(latest)
    legacy["provider_evaluation"]["max_output_tokens_per_call"] = 192
    legacy["provider_evaluation"]["estimated_cost_ceiling_usd"] = 0.051072
    assert AnswerRun.model_validate(legacy).provider_evaluation.max_output_tokens_per_call == 192

    mismatched = copy.deepcopy(legacy)
    mismatched["provider_evaluation"]["estimated_cost_ceiling_usd"] = 0.0554496
    with pytest.raises(ValidationError):
        AnswerRun.model_validate(mismatched)


def test_provider_failure_is_not_counted_as_correct_abstention(tmp_path):
    key = _private_key(tmp_path / "credential")
    output = tmp_path / "report.json"
    runtime = SuccessfulRuntime(error=AgentRuntimeError("provider_outcome_unknown"))

    report = asyncio.run(
        evaluate(
            dataset_path=DATASET,
            criteria_path=CRITERIA,
            retrieval_path=RETRIEVAL,
            credential_file=key,
            output_path=output,
            runtime_factory=lambda **_: runtime,
        )
    )
    failed = report["per_query"][0]

    assert len(runtime.calls) == 1
    assert failed["outcome"] == "call_failed"
    assert failed["final_status"] is None
    assert report["unanswerable_final_abstention"]["count"] == 0
    assert report["provider_evaluation"]["failed_calls"] == 1
    assert report["provider_evaluation"]["attempted_calls"] == 1
    assert report["provider_evaluation"]["estimated_cost_complete"] is False
    assert all(row["outcome"] == "not_called" for row in report["per_query"][1:])


def test_native_timeout_is_recorded_as_failure_without_abstention_credit(tmp_path):
    key = _private_key(tmp_path / "credential")
    output = tmp_path / "report.json"
    runtime = SuccessfulRuntime(error=TimeoutError())

    report = asyncio.run(
        evaluate(
            dataset_path=DATASET,
            criteria_path=CRITERIA,
            retrieval_path=RETRIEVAL,
            credential_file=key,
            output_path=output,
            runtime_factory=lambda **_: runtime,
        )
    )

    assert report["per_query"][0]["call_error"] == "timeout"
    assert report["per_query"][0]["final_status"] is None
    assert report["unanswerable_final_abstention"]["count"] == 0
    assert report["provider_evaluation"]["estimated_cost_complete"] is False


def test_reported_input_overage_is_included_then_stops_remaining_requests(tmp_path):
    key = _private_key(tmp_path / "credential")
    output = tmp_path / "report.json"
    runtime = SuccessfulRuntime(
        response={
            "text": json.dumps(
                {
                    "status": "insufficient_evidence",
                    "answer": "现有资料不足以回答该问题。",
                    "citations": [],
                },
                ensure_ascii=False,
            ),
            "input_tokens": 9_000,
            "output_tokens": 20,
            "request_id": "synthetic-request-id",
        }
    )

    report = asyncio.run(
        evaluate(
            dataset_path=DATASET,
            criteria_path=CRITERIA,
            retrieval_path=RETRIEVAL,
            credential_file=key,
            output_path=output,
            runtime_factory=lambda **_: runtime,
        )
    )

    assert len(runtime.calls) == 1
    assert report["provider_evaluation"]["input_tokens"] == 9_000
    assert report["provider_evaluation"]["estimated_cost_usd"] == 0.002724
    assert report["provider_evaluation"]["estimated_cost_complete"] is True
    assert report["per_query"][0]["call_error"] == "provider_error"
    assert report["per_query"][0]["outcome"] == "call_failed"


def test_usage_aggregate_can_record_overage_on_final_allowed_call(tmp_path):
    key = _private_key(tmp_path / "credential")
    output = tmp_path / "report.json"

    class FinalCallOverageRuntime(SuccessfulRuntime):
        async def generate(self, payload):
            self.calls.append(payload)
            input_tokens = 8_192 if len(self.calls) < REQUEST_LIMIT else 8_193
            return {
                "text": json.dumps(
                    {
                        "status": "insufficient_evidence",
                        "answer": "现有资料不足以回答该问题。",
                        "citations": [],
                    },
                    ensure_ascii=False,
                ),
                "input_tokens": input_tokens,
                "output_tokens": 20,
                "request_id": "synthetic-request-id",
            }

    runtime = FinalCallOverageRuntime()
    report = asyncio.run(
        evaluate(
            dataset_path=DATASET,
            criteria_path=CRITERIA,
            retrieval_path=RETRIEVAL,
            credential_file=key,
            output_path=output,
            runtime_factory=lambda **_: runtime,
        )
    )

    metadata = report["provider_evaluation"]
    assert len(runtime.calls) == REQUEST_LIMIT
    assert metadata["input_tokens"] == 18 * 8_192 + 8_193
    assert metadata["output_tokens"] == REQUEST_LIMIT * 20
    assert metadata["estimated_cost_usd"] == 0.0471507
    assert metadata["estimated_cost_complete"] is True
    assert metadata["failed_calls"] == 1
    assert report["per_query"][-1]["call_error"] == "provider_error"


def test_secret_echo_is_rejected_before_report_persistence(tmp_path):
    key_value = "synthetic-test-key-never-real"
    key = _private_key(tmp_path / "credential", key_value)
    output = tmp_path / "report.json"
    runtime = SuccessfulRuntime(response={
        "text": key_value,
        "input_tokens": 100,
        "output_tokens": 4,
        "request_id": "synthetic-request-id",
    })

    report = asyncio.run(
        evaluate(
            dataset_path=DATASET,
            criteria_path=CRITERIA,
            retrieval_path=RETRIEVAL,
            credential_file=key,
            output_path=output,
            runtime_factory=lambda **_: runtime,
        )
    )

    assert "sensitive_output_rejected" in output.read_text(encoding="utf-8")
    assert key_value not in output.read_text(encoding="utf-8")
    assert report["per_query"][0]["outcome"] == "call_failed"
    assert report["provider_evaluation"]["failed_calls"] == 1


def test_credential_file_requires_regular_0600_and_rejects_symlinks(tmp_path):
    insecure = tmp_path / "insecure"
    insecure.write_text("synthetic-test-key", encoding="ascii")
    insecure.chmod(0o644)
    with pytest.raises(ValueError, match="0600"):
        _read_credential(insecure)

    secret = _private_key(tmp_path / "secret")
    link = tmp_path / "link"
    link.symlink_to(secret)
    with pytest.raises(OSError):
        _read_credential(link)

    non_ascii = tmp_path / "non-ascii"
    non_ascii.write_bytes(b"synthetic-secret-prefix-\xff")
    non_ascii.chmod(0o600)
    with pytest.raises(ValueError, match="ASCII text") as caught:
        _read_credential(non_ascii)
    assert caught.value.__context__ is None
    assert caught.value.__cause__ is None


def test_no_key_file_means_no_provider_call(tmp_path):
    runtime = SuccessfulRuntime()
    with pytest.raises(FileNotFoundError):
        asyncio.run(
            evaluate(
                dataset_path=DATASET,
                criteria_path=CRITERIA,
                retrieval_path=RETRIEVAL,
                credential_file=tmp_path / "missing",
                output_path=tmp_path / "report.json",
                runtime_factory=lambda **_: runtime,
            )
        )
    assert runtime.calls == []


def test_existing_output_is_not_overwritten_or_sent_to_provider(tmp_path):
    key = _private_key(tmp_path / "credential")
    output = tmp_path / "report.json"
    output.write_text("preserve", encoding="utf-8")
    runtime = SuccessfulRuntime()

    with pytest.raises(ValueError, match="already exists"):
        asyncio.run(
            evaluate(
                dataset_path=DATASET,
                criteria_path=CRITERIA,
                retrieval_path=RETRIEVAL,
                credential_file=key,
                output_path=output,
                runtime_factory=lambda **_: runtime,
            )
        )
    assert output.read_text(encoding="utf-8") == "preserve"
    assert runtime.calls == []


def test_frozen_dataset_and_v2_criteria_load_for_provider_runner():
    dataset = load_dataset(DATASET)
    criteria, _ = load_criteria(CRITERIA)
    assert dataset.data.version == "chinese-smoke-v4"
    assert criteria.schema_version.endswith("-v2")
