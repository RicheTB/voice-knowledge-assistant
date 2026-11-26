"""Explicit privacy operations behind the existing local workspace boundary."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import Field, field_validator
from starlette.concurrency import run_in_threadpool
from vka_core.privacy import RETAINED, canonical_hash, request_key
from vka_core.queue import QueueError
from vka_core.workspace import WorkspaceError

from vka_api.import_routes import Identifier, TopicPath, _identifier, _parse_json, _query_pairs
from vka_api.local_http import problem
from vka_api.workspace_routes import Strict


class Counts(Strict):
    sources: int = Field(ge=0)
    conversations: int = Field(ge=0)
    messages: int = Field(ge=0)
    memory_versions: int = Field(ge=0)
    knowledge_proposals: int = Field(ge=0)
    raw_bytes: int = Field(ge=0)
    pending_tasks: int = Field(ge=0)


class Retention(Strict):
    retained: list[str]

    @field_validator("retained")
    @classmethod
    def exact_retention(cls, value):
        if value != RETAINED:
            raise ValueError("invalid retained data")
        return value


class Preview(Retention):
    topic_id: Identifier
    purged: bool
    confirmation_sha256: str = Field(min_length=64, max_length=64, pattern="^[0-9a-f]{64}$")
    counts: Counts


class Purge(Strict):
    key: str
    expected_sha256: str = Field(min_length=64, max_length=64, pattern="^[0-9a-f]{64}$")
    confirm_topic_id: Identifier
    acknowledge_backups: Literal[True]

    @field_validator("key")
    @classmethod
    def valid_key(cls, value):
        return request_key(value)

    @field_validator("acknowledge_backups", mode="before")
    @classmethod
    def exact_true(cls, value):
        if value is not True:
            raise ValueError("explicit confirmation required")
        return value


class Receipt(Retention):
    topic_id: Identifier
    key: str
    state: Literal["purged"]
    purged_at: str
    backup_cleanup_required: Literal[True]

    @field_validator("key")
    @classmethod
    def valid_key(cls, value):
        return request_key(value)

    @field_validator("purged_at")
    @classmethod
    def valid_date(cls, value):
        if datetime.fromisoformat(value).tzinfo is None:
            raise ValueError("timezone required")
        return value


class Manifest(Strict):
    schema_version: Literal[1]
    instance_id: str
    owner_id: Identifier
    topic_id: Identifier
    key: str
    purged_at: str
    manifest_sha256: str = Field(min_length=64, max_length=64, pattern="^[0-9a-f]{64}$")


router = APIRouter(prefix="/v1/topics", tags=["privacy"])


async def _call(request, topic, method, model, *args, mutation=False):
    try:
        result = await run_in_threadpool(
            getattr(request.app.state.privacy_repository, method),
            request.app.state.settings.api_owner_id,
            topic,
            *args,
        )
        value = model.model_validate(result).model_dump(mode="json")
        if value.get("topic_id") != topic:
            raise ValueError("invalid returned topic")
        if method in {"purge", "get_purge"} and value["key"] != args[0]:
            raise ValueError("invalid returned key")
        if method == "manifest":
            if value["owner_id"] != request.app.state.settings.api_owner_id or value[
                "manifest_sha256"
            ] != canonical_hash({k: v for k, v in value.items() if k != "manifest_sha256"}):
                raise ValueError("invalid manifest identity")
            request_key(value["key"])
            request_key(value["instance_id"])
            Receipt.valid_date(value["purged_at"])
        return JSONResponse(value, headers={"Cache-Control": "no-store"})
    except WorkspaceError as exc:
        return problem(404 if exc.code == "not_found" else 409, exc.code)
    except QueueError:
        return problem(503, "storage_outcome_unknown" if mutation else "storage_unavailable")
    except Exception:
        return problem(500, "operation_failed")


async def _read_guard(request, topic):
    if await request.body():
        return problem(400, "unexpected_body")
    try:
        _identifier(topic)
    except ValueError:
        return problem(422, "invalid_identifier")
    return None


@router.get("/{topic_id}/privacy-preview", response_model=Preview)
async def preview(request: Request, topic_id: TopicPath):
    error = await _read_guard(request, topic_id)
    if error is not None:
        return error
    if request.scope.get("query_string"):
        return problem(400, "invalid_query")
    return await _call(request, topic_id, "preview", Preview)


@router.post("/{topic_id}/privacy-purge", response_model=Receipt)
async def purge(request: Request, topic_id: TopicPath):
    if request.scope.get("query_string"):
        return problem(400, "invalid_query")
    try:
        _identifier(topic_id)
        body = Purge.model_validate(_parse_json(await request.body()))
        if body.confirm_topic_id != topic_id:
            raise ValueError("topic confirmation mismatch")
    except (ValueError, UnicodeError, RecursionError):
        return problem(422, "invalid_request")
    return await _call(
        request,
        topic_id,
        "purge",
        Receipt,
        body.key,
        body.expected_sha256,
        body.confirm_topic_id,
        body.acknowledge_backups,
        mutation=True,
    )


@router.get("/{topic_id}/privacy-purge", response_model=Receipt)
async def get_purge(request: Request, topic_id: TopicPath):
    error = await _read_guard(request, topic_id)
    if error is not None:
        return error
    try:
        pairs = _query_pairs(request)
        if len(pairs) != 1 or pairs[0][0] != "key":
            raise ValueError("invalid key query")
        key = request_key(pairs[0][1])
    except (ValueError, UnicodeError):
        return problem(400, "invalid_query")
    return await _call(request, topic_id, "get_purge", Receipt, key)


@router.get("/{topic_id}/privacy-manifest", response_model=Manifest)
async def manifest(request: Request, topic_id: TopicPath):
    error = await _read_guard(request, topic_id)
    if error is not None:
        return error
    if request.scope.get("query_string"):
        return problem(400, "invalid_query")
    return await _call(request, topic_id, "manifest", Manifest)
