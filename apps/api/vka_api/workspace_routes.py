"""Owner-scoped workspace directory, backed by existing durable stores."""

from typing import Annotated, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, RootModel, ValidationError, field_validator
from starlette.concurrency import run_in_threadpool
from vka_core.queue import QueueError
from vka_core.source_jobs import _hosts
from vka_core.vector_store import TopicPurged
from vka_core.workspace import WorkspaceError, topic_name

from vka_api.import_routes import (
    _ERROR_RESPONSES,
    Digest,
    Identifier,
    ImportJobReceipt,
    TopicPath,
    _identifier,
    _inline_schema,
    _parse_json,
    _query_pairs,
)
from vka_api.local_http import problem


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Topic(Strict):
    topic_id: Identifier
    name: str = Field(min_length=1, max_length=128)
    source_count: int = Field(ge=0)
    indexed: bool


class Topics(Strict):
    topics: list[Topic] = Field(max_length=50)
    next_after: Identifier | None


class TopicResponse(Strict):
    topic: Topic


class TopicIdentity(Strict):
    topic_id: Identifier
    name: str = Field(min_length=1, max_length=256)

    @field_validator("name")
    @classmethod
    def valid_name(cls, value):
        return topic_name(value)

    @field_validator("consent", mode="before", check_fields=False)
    @classmethod
    def strict_consent(cls, value):
        # Literal[True] and Literal[False] also compare equal to the integers 1 and 0.
        if type(value) is not bool:
            raise ValueError("consent must be a boolean")
        return value


class LocalTopic(TopicIdentity):
    collection_mode: Literal["local_only"] = "local_only"
    consent: Literal[False] = False


class ProgressiveTopic(TopicIdentity):
    collection_mode: Literal["progressive"]
    allowed_hosts: list[Annotated[str, Field(min_length=1, max_length=253)]] = Field(
        min_length=1, max_length=20
    )
    ttl_seconds: int = Field(ge=1, le=86400)
    consent: Literal[True]

    @field_validator("allowed_hosts")
    @classmethod
    def normalize_hosts(cls, value):
        return _hosts(value)


class CreateTopic(RootModel[LocalTopic | ProgressiveTopic]):
    pass


class Source(Strict):
    source_id: Identifier
    version_sha256: Digest
    char_count: int = Field(ge=1)


class Sources(Strict):
    sources: list[Source] = Field(max_length=50)
    has_more: bool


class Jobs(Strict):
    jobs: list[ImportJobReceipt] = Field(max_length=20)
    has_more: bool


class RemoveSource(Strict):
    expected_version_sha256: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")


class SourceRemoval(Strict):
    source_id: Identifier
    version_sha256: Digest
    removed: bool
    retention: Literal["audit_retained"]
    index_state: Literal[
        "unchanged",
        "empty",
        "rebuilding",
        "ready",
        "failed",
        "cancelled",
        "stale",
        "rebuild_required",
    ]
    index: ImportJobReceipt | None


router = APIRouter(prefix="/v1/topics", tags=["workspace"], responses=_ERROR_RESPONSES)


async def _call(request, method, model, *args, mutation=False, **kwargs):
    try:
        result = await run_in_threadpool(
            getattr(request.app.state.workspace_repository, method),
            request.app.state.settings.api_owner_id,
            *args,
            **kwargs,
        )
        # Strict whitelist rejects unexpected private fields instead of leaking them.
        return JSONResponse(model.model_validate(result).model_dump(mode="json"))
    except TopicPurged:
        return problem(410, "topic_purged")
    except WorkspaceError as exc:
        return problem(404 if exc.code == "not_found" else 409, exc.code)
    except QueueError:
        return problem(503, "storage_outcome_unknown" if mutation else "storage_unavailable")
    except Exception:
        return problem(500, "operation_failed")


@router.get("", response_model=Topics)
async def topics(request: Request):
    if await request.body():
        return problem(400, "unexpected_body")
    try:
        pairs = _query_pairs(request)
        if len(pairs) > 1 or (pairs and pairs[0][0] != "after"):
            raise ValueError("invalid query")
        after = _identifier(pairs[0][1]) if pairs else None
    except (ValueError, UnicodeError):
        return problem(400, "invalid_query")
    return await _call(request, "topics", Topics, after)


@router.post(
    "",
    response_model=TopicResponse,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": _inline_schema(CreateTopic)},
            },
        },
    },
)
async def create_topic(request: Request):
    if request.scope.get("query_string"):
        return problem(400, "invalid_query")
    try:
        value = _parse_json(await request.body())
    except (ValueError, UnicodeError, RecursionError):
        return problem(400, "invalid_json")
    try:
        body = CreateTopic.model_validate(value).root
        _identifier(body.topic_id)
    except (ValueError, ValidationError):
        return problem(422, "invalid_body")
    policy = {}
    if isinstance(body, ProgressiveTopic):
        if not request.app.state.settings.api_sources_enabled:
            return problem(404, "not_found")
        policy = body.model_dump(exclude={"topic_id", "name"})
    return await _call(
        request, "create_topic", TopicResponse, body.topic_id, body.name, mutation=True, **policy
    )


async def _listing(request, topic_id, method, model):
    if request.scope.get("query_string"):
        return problem(400, "invalid_query")
    if await request.body():
        return problem(400, "unexpected_body")
    try:
        _identifier(topic_id)
    except ValueError:
        return problem(422, "invalid_identifier")
    return await _call(request, method, model, topic_id)


@router.get("/{topic_id}/sources", response_model=Sources)
async def sources(request: Request, topic_id: TopicPath):
    return await _listing(request, topic_id, "sources", Sources)


@router.get("/{topic_id}/jobs", response_model=Jobs)
async def jobs(request: Request, topic_id: TopicPath):
    return await _listing(request, topic_id, "jobs", Jobs)


@router.post(
    "/{topic_id}/sources/{source_id}/remove",
    response_model=SourceRemoval,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": _inline_schema(RemoveSource)},
            },
        }
    },
)
async def remove_source(request: Request, topic_id: TopicPath, source_id: TopicPath):
    if request.scope.get("query_string"):
        return problem(400, "invalid_query")
    try:
        _identifier(topic_id)
        _identifier(source_id)
    except ValueError:
        return problem(422, "invalid_identifier")
    try:
        value = _parse_json(await request.body())
    except (ValueError, UnicodeError, RecursionError):
        return problem(400, "invalid_json")
    try:
        body = RemoveSource.model_validate(value)
    except ValidationError:
        return problem(422, "invalid_body")
    return await _call(
        request,
        "remove_source",
        SourceRemoval,
        topic_id,
        source_id,
        body.expected_version_sha256,
        mutation=True,
    )


@router.get("/{topic_id}/sources/{source_id}/removal", response_model=SourceRemoval)
async def source_removal(request: Request, topic_id: TopicPath, source_id: TopicPath):
    if await request.body():
        return problem(400, "unexpected_body")
    try:
        _identifier(topic_id)
        _identifier(source_id)
    except ValueError:
        return problem(422, "invalid_identifier")
    try:
        pairs = _query_pairs(request)
        if len(pairs) != 1 or pairs[0][0] != "version_sha256":
            raise ValueError
        body = RemoveSource.model_validate({"expected_version_sha256": pairs[0][1]})
    except (ValueError, UnicodeError):
        return problem(400, "invalid_query")
    return await _call(
        request, "source_removal", SourceRemoval, topic_id, source_id, body.expected_version_sha256
    )
