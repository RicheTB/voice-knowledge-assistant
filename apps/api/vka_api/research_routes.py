"""Explicit automatic collection grants and read-only response bindings."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import Field, field_validator, model_validator
from starlette.concurrency import run_in_threadpool
from vka_core.queue import QueueError
from vka_core.research import policy_spec
from vka_core.source_jobs import SourceJobError
from vka_core.vector_store import TopicPurged

from vka_api.import_routes import TaskPath, TopicPath, _task_id
from vka_api.local_http import problem
from vka_api.source_routes import SourceReceipt, _body, _guard, _json_body
from vka_api.workspace_routes import Strict


class Grant(Strict):
    enabled: bool
    partial_answers_enabled: bool = False
    expected_revision: int = Field(ge=0, le=2147483647)
    urls: list[str] = Field(max_length=5)
    max_runs: int
    per_run_request_limit: int
    total_request_limit: int
    run_seconds: int
    ttl_seconds: int

    @model_validator(mode="after")
    def valid_spec(self):
        policy_spec(**self.model_dump(exclude={"expected_revision"}))
        return self


class Policy(Strict):
    enabled: bool
    live: bool
    revision: int = Field(ge=0)
    urls: list[str] = Field(max_length=5)
    max_runs: int = Field(ge=0, le=5)
    per_run_request_limit: int = Field(ge=0, le=20)
    total_request_limit: int = Field(ge=0, le=20)
    run_seconds: int
    expires_at: str | None
    started_runs: int = Field(ge=0)
    allocated_requests: int = Field(ge=0)
    trigger: Literal["no_candidates", "no_candidates_or_partially_answered"]
    discovery: Literal["registered_urls"]
    max_rounds: Literal[1]
    model_calls: Literal[0]

    @model_validator(mode="after")
    def coherent(self):
        if type(self.max_rounds) is not int or type(self.model_calls) is not int:
            raise ValueError("invalid constants")
        spec = policy_spec(
            self.enabled,
            self.urls,
            self.max_runs,
            self.per_run_request_limit,
            self.total_request_limit,
            self.run_seconds,
            1 if self.enabled else 0,
            self.trigger == "no_candidates_or_partially_answered",
        )
        if self.urls != spec["urls"] or (self.revision == 0 and self.enabled):
            raise ValueError("invalid policy")
        if self.live and not self.enabled:
            raise ValueError("invalid live policy")
        if self.enabled != (self.expires_at is not None):
            raise ValueError("invalid expiry")
        if self.trigger != (
            "no_candidates_or_partially_answered"
            if self.trigger == "no_candidates_or_partially_answered"
            else "no_candidates"
        ):
            raise ValueError("invalid trigger")
        if self.expires_at is not None and datetime.fromisoformat(self.expires_at).tzinfo is None:
            raise ValueError("missing timezone")
        if self.started_runs > self.max_runs or self.allocated_requests > self.total_request_limit:
            raise ValueError("invalid allocation")
        if self.allocated_requests != self.started_runs * self.per_run_request_limit:
            raise ValueError("invalid allocation")
        return self


class Run(Strict):
    run_id: str
    response_id: str
    policy_revision: int = Field(ge=1)
    decision: Literal["queued", "stopped"]
    reason: (
        Literal[
            "duplicate_question",
            "budget_exhausted",
            "policy_expired",
            "authorization_required",
            "pending_limit",
            "source_rejected",
            "key_conflict",
        ]
        | None
    )
    created_at: str
    collection: SourceReceipt | None

    @field_validator("run_id", "response_id")
    @classmethod
    def valid_uuid(cls, value):
        return _task_id(value)

    @field_validator("created_at")
    @classmethod
    def valid_date(cls, value):
        if datetime.fromisoformat(value).tzinfo is None:
            raise ValueError("missing timezone")
        return value

    @model_validator(mode="after")
    def coherent(self):
        if (self.decision == "queued") != (self.collection is not None):
            raise ValueError("invalid collection")
        if (self.decision == "stopped") != (self.reason is not None):
            raise ValueError("invalid stop")
        if self.collection is not None and self.collection.supplement is None:
            raise ValueError("missing bounded supplement")
        return self


class Outcome(Strict):
    run: Run | None


class Runs(Strict):
    runs: list[Run] = Field(max_length=20)
    has_more: bool


class Empty(Strict):
    pass


router = APIRouter(prefix="/v1/topics", tags=["automatic-research"])


async def _call(request, topic, method, schema, *args, mutation=False, **kwargs):
    try:
        value = await run_in_threadpool(
            getattr(request.app.state.research_repository, method),
            request.app.state.settings.api_owner_id,
            topic,
            *args,
            **kwargs,
        )
        public = schema.model_validate(value).model_dump(mode="json")
        runs = public.get("runs", [public["run"]] if public.get("run") else [])
        for run in runs:
            child = run["collection"]["index"] if run["collection"] else None
            if child and (
                child["owner_id"] != request.app.state.settings.api_owner_id
                or child["scope_id"] != topic
            ):
                raise ValueError("cross-scope index")
        if (
            method == "response_run"
            and public["run"]
            and public["run"]["response_id"] != _task_id(args[0])
        ):
            raise ValueError("incorrect response binding")
        if method == "cancel_run" and (
            not public["run"] or public["run"]["run_id"] != _task_id(args[0])
        ):
            raise ValueError("incorrect run binding")
        return JSONResponse(public, headers={"Cache-Control": "no-store"})
    except TopicPurged:
        return problem(410, "topic_purged")
    except SourceJobError as exc:
        codes = {"version_conflict": 409, "authorization_required": 403, "not_found": 404}
        return (
            problem(codes[exc.code], exc.code)
            if exc.code in codes
            else problem(500, "operation_failed")
        )
    except QueueError:
        return problem(503, "storage_outcome_unknown" if mutation else "storage_unavailable")
    except Exception:
        return problem(500, "operation_failed")


@router.get("/{topic_id}/research-policy", response_model=Policy)
async def policy(request: Request, topic_id: TopicPath):
    error = await _guard(request, topic_id, empty=True)
    return (
        error
        if error is not None
        else await _call(request, topic_id, "get_research_policy", Policy)
    )


@router.put("/{topic_id}/research-policy", response_model=Policy, openapi_extra=_json_body(Grant))
async def grant(request: Request, topic_id: TopicPath):
    error = await _guard(request, topic_id)
    if error is not None:
        return error
    value = await _body(request, Grant)
    if isinstance(value, JSONResponse):
        return value
    return await _call(
        request, topic_id, "set_research_policy", Policy, mutation=True, **value.model_dump()
    )


@router.get("/{topic_id}/research-runs", response_model=Runs)
async def runs(request: Request, topic_id: TopicPath):
    error = await _guard(request, topic_id, empty=True)
    return error if error is not None else await _call(request, topic_id, "runs", Runs)


@router.get("/{topic_id}/responses/{response_id}/research", response_model=Outcome)
async def outcome(request: Request, topic_id: TopicPath, response_id: TaskPath):
    error = await _guard(request, topic_id, task_id=response_id, empty=True)
    return (
        error
        if error is not None
        else await _call(request, topic_id, "response_run", Outcome, response_id)
    )


@router.post(
    "/{topic_id}/research-runs/{run_id}/cancel",
    response_model=Outcome,
    openapi_extra=_json_body(Empty),
)
async def cancel(request: Request, topic_id: TopicPath, run_id: TaskPath):
    error = await _guard(request, topic_id, task_id=run_id)
    if error is not None:
        return error
    value = await _body(request, Empty)
    if isinstance(value, JSONResponse):
        return value
    return await _call(request, topic_id, "cancel_run", Outcome, run_id, mutation=True)
