"""Exact public chat shapes. Internal tokens/owner/payloads are never serialized."""

from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator, model_serializer, model_validator
from vka_core.chat_contracts import AnswerError, validate_evidence_assessment
from vka_core.chat_store import _key, _text, _uuid

from vka_api.import_routes import UUID_PATTERN, Identifier, _StrictModel
from vka_api.search_routes import ResolveSnapshot


class Empty(_StrictModel):
    pass


class CreateConversation(_StrictModel):
    conversation_id: str
    title: str

    @field_validator("conversation_id")
    @classmethod
    def identifier(cls, value):
        return str(_uuid(value))

    @field_validator("title")
    @classmethod
    def title_text(cls, value):
        return _text(value, 128, 512)


class Conversation(CreateConversation):
    topic_id: Identifier
    created_at: str
    updated_at: str


class Conversations(_StrictModel):
    conversations: list[Conversation] = Field(max_length=50)
    next_after: str | None


class Message(_StrictModel):
    seq: int = Field(ge=1)
    role: Literal["user", "assistant"]
    text: str
    response_id: str


class History(_StrictModel):
    conversation: Conversation
    messages: list[Message] = Field(max_length=100)
    next_after: int | None


class Ask(_StrictModel):
    key: str
    question: str

    _key = field_validator("key")(_key)
    _question = field_validator("question")(_text)


class Citation(_StrictModel):
    chunk_id: str
    quote: str
    source_id: str
    version_sha256: str
    start: int
    end: int


class Usage(_StrictModel):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)


class EvidenceAssessment(_StrictModel):
    outcome: Literal[
        "no_candidates",
        "model_abstained",
        "location_unverified",
        "time_unverified",
        "citations_validated",
        "possible_conflict",
    ]
    provided_count: int = Field(ge=0, le=5)


class Answer(_StrictModel):
    status: Literal[
        "answered", "partially_answered", "insufficient_evidence", "conflicting_evidence"
    ]
    answer: str
    citations: list[Citation] = Field(max_length=10)
    unanswered_questions: list[str] | None = Field(default=None, max_length=5)
    snapshot: ResolveSnapshot | None
    context_revision: int = Field(ge=0)
    context_limited: bool
    usage: Usage
    model_id: str | None
    evidence_assessment: EvidenceAssessment | None = None

    @model_validator(mode="after")
    def assessment_matches_answer(self):
        if (self.status != "insufficient_evidence") != bool(self.citations):
            raise ValueError("invalid_answer")
        if self.status == "partially_answered":
            if not self.unanswered_questions:
                raise ValueError("invalid_answer")
        elif self.unanswered_questions not in (None, []):
            raise ValueError("invalid_answer")
        try:
            validate_evidence_assessment(self.model_dump())
        except AnswerError:
            raise ValueError("invalid_answer") from None
        return self

    @model_serializer(mode="wrap")
    def keep_legacy_wire_shape(self, handler):
        data = handler(self)
        if self.status != "partially_answered":
            data.pop("unanswered_questions", None)
        return data


class Response(_StrictModel):
    response_id: str
    conversation_id: str
    topic_id: Identifier
    state: Literal["running", "succeeded", "failed", "cancelled"]
    question: str
    result: Answer | None
    error_code: str | None
    created_at: str
    updated_at: str

    @model_validator(mode="after")
    def unanswered_questions_belong_to_question(self):
        if self.result is not None and self.result.status == "partially_answered":
            if any(item not in self.question for item in self.result.unanswered_questions or []):
                raise ValueError("invalid_answer")
        return self


class PlanStep(_StrictModel):
    kind: Literal["effective_date", "applicability", "missing_evidence"]
    question: str


class SupplementPlan(_StrictModel):
    response: Response
    steps: list[PlanStep] = Field(min_length=1, max_length=5)


class Snapshot(_StrictModel):
    response: Response
    text: str
    batch_seq: int = Field(ge=0, le=512)
    cursor: str


class Event(_StrictModel):
    stream_id: str
    generation: Literal[1]
    stream_seq: int = Field(ge=1, le=512)
    kind: Literal["started", "text", "terminal"]
    batch_seq: int | None
    text: str | None
    state: Literal["running", "succeeded", "failed", "cancelled"] | None


class MemoryWrite(_StrictModel):
    topic_id: Identifier | None
    key: str
    value: str
    expected_version: int = Field(ge=0, le=2**53 - 1)


class MemoryDelete(_StrictModel):
    topic_id: Identifier | None
    key: str
    expected_version: int = Field(ge=0, le=2**53 - 1)


class Memory(_StrictModel):
    scope: Literal["profile", "topic"]
    topic_id: Identifier | None
    key: str
    value: str
    version: int = Field(ge=1)


def _datetime_input(value):
    if value is None or isinstance(value, datetime):
        return value
    if (
        not isinstance(value, str)
        or not value.endswith(("Z", "+00:00"))
        and not (len(value) >= 6 and value[-6] in ("+", "-") and value[-3] == ":")
    ):
        raise ValueError("timezone required")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("invalid datetime") from None


class KnowledgeProposal(_StrictModel):
    proposal_id: str = Field(min_length=36, max_length=36, pattern=UUID_PATTERN)
    topic_id: Identifier
    generation_id: str = Field(min_length=36, max_length=36, pattern=UUID_PATTERN)
    source_id: Identifier
    version_sha256: str = Field(min_length=64, max_length=64, pattern="^[0-9a-f]{64}$")
    chunk_id: str = Field(min_length=64, max_length=64, pattern="^[0-9a-f]{64}$")
    start: int = Field(ge=0, le=250000)
    end: int = Field(gt=0, le=250000)
    subject: str = Field(min_length=1, max_length=64)
    predicate: str = Field(min_length=1, max_length=32)
    object: str = Field(min_length=1, max_length=64)
    quote: str = Field(min_length=1, max_length=200)
    valid_from: datetime | None
    valid_until: datetime | None
    status: Literal["pending", "accepted", "rejected"]
    version: int = Field(ge=1, le=2**53 - 1)
    evidence_current: bool
    conflicts_with: list[str] = Field(max_length=500)
    created_at: datetime
    reviewed_at: datetime | None

    @field_validator("valid_from", "valid_until", "created_at", "reviewed_at", mode="before")
    @classmethod
    def parse_datetime(cls, value):
        return _datetime_input(value)

    @field_validator("valid_from", "valid_until", "created_at", "reviewed_at")
    @classmethod
    def aware_datetime(cls, value):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("timezone required")
        return value

    @model_validator(mode="after")
    def exact_quote_span(self):
        if self.end - self.start != len(self.quote):
            raise ValueError("invalid evidence span")
        if self.valid_from is not None and self.valid_until is not None:
            if self.valid_from >= self.valid_until:
                raise ValueError("invalid validity interval")
        if self.status == "pending" and self.reviewed_at is not None:
            raise ValueError("invalid review state")
        if self.status != "pending" and self.reviewed_at is None:
            raise ValueError("invalid review state")
        return self


class KnowledgeProposals(_StrictModel):
    topic_id: Identifier
    proposals: list[KnowledgeProposal] = Field(max_length=500)


class KnowledgeImportResult(_StrictModel):
    created_count: int = Field(ge=0, le=500)
    existing_count: int = Field(ge=0, le=500)


class KnowledgeReview(_StrictModel):
    decision: Literal["accepted", "rejected"]
    expected_version: int = Field(ge=1, le=2**53 - 1)
    valid_from: datetime | None = None
    valid_until: datetime | None = None

    @field_validator("valid_from", "valid_until", mode="before")
    @classmethod
    def parse_datetime(cls, value):
        return _datetime_input(value)

    @field_validator("valid_from", "valid_until")
    @classmethod
    def aware_datetime(cls, value):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("timezone required")
        return value

    @model_validator(mode="after")
    def valid_interval(self):
        if self.valid_from is not None and self.valid_until is not None:
            if self.valid_from >= self.valid_until:
                raise ValueError("invalid validity interval")
        return self


class KnowledgeReviewReceipt(_StrictModel):
    proposal_id: str = Field(min_length=36, max_length=36, pattern=UUID_PATTERN)
    status: Literal["accepted", "rejected"]
    version: int = Field(ge=2, le=2**53 - 1)


class Spec(_StrictModel):
    provider: Literal["deepseek"]
    model_id: str
    endpoint: Literal["https://api.deepseek.com"]
    price_version: str
    input_price_microusd_per_million: int = Field(gt=0, le=10**12)
    output_price_microusd_per_million: int = Field(gt=0, le=10**12)
    monthly_limit_microusd: int = Field(gt=0, le=10**12)
    topic_limit_microusd: int = Field(gt=0, le=10**12)
    call_limit_microusd: int = Field(gt=0, le=10**12)
    input_token_limit: int = Field(ge=1, le=1048576)
    output_token_limit: int = Field(ge=1, le=8192)
    allowed_data: list[
        Literal["question", "evidence", "history", "topic_memory", "profile_memory"]
    ] = Field(min_length=1, max_length=5)
    expires_at: str


class PolicyWrite(_StrictModel):
    spec: Spec
    expected_owner_version: int = Field(ge=0, le=2**53 - 1)
    expected_grant_version: int = Field(ge=0, le=2**53 - 1)


class Revoke(_StrictModel):
    expected_grant_version: int = Field(ge=0, le=2**53 - 1)


class Grant(_StrictModel):
    version: int
    active: bool
    spec: Spec


class Summary(_StrictModel):
    month: str
    owner_version: int
    monthly_limit_microusd: int | None
    spent: int
    reserved: int
    frozen: bool
    grant: Grant | None
    topic_spent: int
    topic_reserved: int


class Operation(_StrictModel):
    operation_id: str
    response_id: str
    topic_id: Identifier
    month: str
    grant_version: int
    spec: Spec
    data_kinds: list[str]
    snapshot: ResolveSnapshot | None
    context_revision: int
    input_tokens_bound: int
    output_tokens_bound: int
    state: Literal["dispatching", "unknown", "settled", "released"]
    input_tokens: int | None
    output_tokens: int | None
    overrun: bool
    reserved_microusd: int
    actual_microusd: int | None
    created_at: str
    updated_at: str
    deadline_at: str


class Operations(_StrictModel):
    operations: list[Operation] = Field(max_length=100)
    next_after: str | None


class Reconcile(_StrictModel):
    receipt_key: str
    action: Literal["settle_usage", "release_proven_unbilled"]
    input_tokens: int | None = Field(ge=0, le=2**53 - 1)
    output_tokens: int | None = Field(ge=0, le=2**53 - 1)
    reason: str
    actor: str
