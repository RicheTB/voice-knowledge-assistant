"""Response classification is an execution receipt, not a semantic evaluator."""

import copy

import pytest
from pydantic import ValidationError
from test_grounded_chat import Repository, Runtime, Search, model_answer, run
from vka_api.chat_models import Answer
from vka_core.chat_contracts import (
    INSUFFICIENT_ANSWERS,
    AnswerError,
    validate_evidence_assessment,
)
from vka_core.chat_store import ChatError, _result
from vka_core.grounded_chat import GroundedChatService


class AbstainingRuntime(Runtime):
    async def generate(self, payload):
        output = await super().generate(payload)
        output["text"] = model_answer(
            status="insufficient_evidence", answer="错误断言：资料位于火星。", citations=[]
        )
        return output


def generated(mode="answered"):
    repo, search = Repository(), Search()
    model = AbstainingRuntime() if mode == "model_abstained" else Runtime()
    if mode == "no_candidates":
        search.evidence = []
    service = GroundedChatService(repo, search, model)
    response = run(service)
    return response, repo, search, model, service


@pytest.mark.parametrize("mode", ["answered", "model_abstained", "no_candidates"])
def test_classification_and_replay_preserve_actual_usage(mode):
    response, repo, search, model, service = generated(mode)
    result = response["result"]
    assert response["state"] == "succeeded"
    count = 0 if mode == "no_candidates" else 1
    outcome = "citations_validated" if mode == "answered" else mode
    assert result["evidence_assessment"] == {"outcome": outcome, "provided_count": count}
    assert result["usage"] == {
        "input_tokens": 80 if count else 0,
        "output_tokens": 30 if count else 0,
    }
    if mode != "answered":
        assert result["answer"] == INSUFFICIENT_ANSWERS[mode]
        assert result["citations"] == []
        assert "火星" not in str(repo.rows)
    assert len(model.calls) == count
    assert run(service) == response
    assert len(model.calls) == count and len(search.calls) == 1 and repo.finished == 1
    Answer.model_validate(result)


@pytest.mark.parametrize("value", [None, "absent"])
def test_legacy_response_is_read_without_classification_or_rewrite(value):
    response, repo, _, model, service = generated("model_abstained")
    saved = repo.rows[response["response_id"]]["result"]
    saved["answer"] = "历史模型拒答正文，不追溯改写。"
    if value == "absent":
        del saved["evidence_assessment"]
    else:
        saved["evidence_assessment"] = value
    before = copy.deepcopy(saved)
    assert run(service)["result"] == before
    assert repo.rows[response["response_id"]]["result"] == before
    assert Answer.model_validate(before).evidence_assessment is None
    assert len(model.calls) == 1


@pytest.mark.parametrize(
    "assessment",
    [
        {},
        [],
        "no_candidates",
        {"outcome": "trusted", "provided_count": 1},
        {"outcome": [], "provided_count": 1},
        {"outcome": "citations_validated", "provided_count": True},
        {"outcome": "citations_validated", "provided_count": 1.0},
        {"outcome": "citations_validated", "provided_count": 6},
        {"outcome": "citations_validated", "provided_count": 0},
        {"outcome": "model_abstained", "provided_count": 1},
        {"outcome": "citations_validated", "provided_count": 1, "confidence": 1},
    ],
)
def test_invalid_classification_is_rejected_on_persistence_api_and_replay(assessment):
    response, repo, _, model, service = generated()
    result = repo.rows[response["response_id"]]["result"]
    result["evidence_assessment"] = assessment
    with pytest.raises(AnswerError):
        validate_evidence_assessment(result)
    with pytest.raises(ChatError, match="invalid_request"):
        _result(result, result["snapshot"], result["context_revision"])
    with pytest.raises(ValidationError):
        Answer.model_validate(result)
    with pytest.raises(AnswerError):
        run(service)
    assert len(model.calls) == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"model_id": "claimed-model"},
        {"usage": {"input_tokens": 1, "output_tokens": 0}},
        {"usage": {"input_tokens": False, "output_tokens": 0}},
        {"answer": "伪造的零候选正文"},
        {"evidence_assessment": {"outcome": "no_candidates", "provided_count": 1}},
    ],
)
def test_no_candidates_cannot_hide_model_usage_or_contradictory_text(changes):
    response, *_ = generated("no_candidates")
    result = {**response["result"], **changes}
    with pytest.raises(AnswerError):
        validate_evidence_assessment(result)
    with pytest.raises(ValidationError):
        Answer.model_validate(result)


def test_metadata_is_derived_from_prompt_not_model_and_invalid_refusal_still_fails():
    class Invalid(Runtime):
        async def generate(self, payload):
            output = await super().generate(payload)
            output["text"] = model_answer(status="insufficient_evidence")  # cites contradict it
            return output

    repo, model = Repository(), Invalid()
    response = run(GroundedChatService(repo, Search(), model))
    assert response["state"] == "failed" and response["error_code"] == "invalid_model_answer"
    assert response["result"] is None and repo.finished == 0 and len(model.calls) == 1


def test_metadata_cannot_claim_fewer_provided_chunks_than_distinct_citations():
    response, *_ = generated()
    result = copy.deepcopy(response["result"])
    result["citations"].append({**result["citations"][0], "chunk_id": "other"})
    with pytest.raises(AnswerError):
        validate_evidence_assessment(result)
