"""Local import resources; transport/authentication limits live in local_http."""

import base64
import binascii
import json
import math
import re
from typing import Annotated, Literal
from urllib.parse import parse_qsl
from uuid import UUID

from fastapi import APIRouter, Path, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from starlette.concurrency import run_in_threadpool
from vka_core import import_jobs
from vka_core.queue import QueueError
from vka_core.vector_store import TopicPurged

from vka_api.local_http import problem

ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"
UUID_PATTERN = r"^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$"
Identifier = Annotated[str, Field(min_length=1, max_length=128, pattern=ID_PATTERN)]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
TopicPath = Annotated[
    str,
    Path(json_schema_extra={"minLength": 1, "maxLength": 128, "pattern": ID_PATTERN}),
]
TaskPath = Annotated[str, Path(json_schema_extra={"format": "uuid", "pattern": UUID_PATTERN})]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ImportDocumentUpload(_StrictModel):
    source_id: Identifier
    filename: str = Field(
        min_length=1,
        max_length=255,
        pattern=r"(?i)^[^/\\\x00-\x1f\x7f-\x9f]+\.(?:txt|md|markdown)$",
    )
    content_base64: str = Field(
        min_length=4,
        max_length=87384,
        pattern=r"^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$",
        description=(
            "Canonical standard base64 of nonempty UTF-8 TXT or Markdown bytes "
            "(at most 64 KiB per batch)."
        ),
    )

    @field_validator("source_id")
    @classmethod
    def valid_source(cls, value):
        return _identifier(value)

    @field_validator("filename")
    @classmethod
    def valid_filename(cls, value):
        has_path_separator = any(c in value for c in ("/", "\\"))
        has_control_character = any(ord(c) < 32 or 0x7F <= ord(c) <= 0x9F for c in value)
        supported_text_extension = value.lower().endswith((".txt", ".md", ".markdown"))
        if has_path_separator or has_control_character or not supported_text_extension:
            raise ValueError("invalid TXT or Markdown filename")
        value.encode("utf-8")
        return value


class SubmitImportRequest(_StrictModel):
    key: Identifier
    documents: list[ImportDocumentUpload] = Field(min_length=1, max_length=16)

    @field_validator("key")
    @classmethod
    def valid_key(cls, value):
        return _identifier(value)


class ImportInputReceipt(_StrictModel):
    source_id: Identifier
    raw_sha256: Digest
    raw_size: int = Field(ge=1, le=65536)
    version_sha256: Digest


class ImportJobReceipt(_StrictModel):
    task_id: str = Field(pattern=UUID_PATTERN, json_schema_extra={"format": "uuid"})
    state: Literal["queued", "running", "succeeded", "cancelled", "failed"]
    attempts: int = Field(ge=0)
    owner_id: Identifier
    scope_id: Identifier
    profile_id: str = Field(min_length=1, max_length=512)
    base_data_revision: int = Field(ge=0)
    base_index_revision: int = Field(ge=0)
    result_generation_id: Annotated[str, Field(pattern=UUID_PATTERN)] | None
    result_index_revision: Annotated[int, Field(ge=0)] | None
    result_current: bool
    error_code: (
        Literal[
            "encoding_failed",
            "resource_limit",
            "monitor_failed",
            "snapshot_stale",
            "input_invalid",
            "index_failed",
            "cancelled",
            "retry_exhausted",
        ]
        | None
    )
    inputs: list[ImportInputReceipt] = Field(min_length=1, max_length=16)


class ImportJobResponse(_StrictModel):
    job: ImportJobReceipt


class CancelImportResponse(_StrictModel):
    cancelled: bool


class _ErrorDetail(_StrictModel):
    code: str


class ImportErrorResponse(_StrictModel):
    error: _ErrorDetail


def _inline_schema(model):
    """Inline request definitions because raw-body parsing bypasses FastAPI's Body."""
    schema = model.model_json_schema()
    definitions = schema.pop("$defs", {})

    def expand(value):
        if isinstance(value, dict):
            if "$ref" in value:
                return expand(definitions[value["$ref"].rsplit("/", 1)[-1]])
            return {key: expand(item) for key, item in value.items()}
        if isinstance(value, list):
            return [expand(item) for item in value]
        return value

    return expand(schema)


_ERROR_RESPONSES = {
    status: {"model": ImportErrorResponse, "description": description}
    for status, description in {
        400: "Malformed JSON, query, or unexpected body",
        401: "Local bearer token required",
        403: "Local request origin rejected",
        404: "Import not found in this topic",
        408: "Request body deadline exceeded",
        409: "Snapshot or idempotency conflict",
        413: "Request body too large",
        415: "Unsupported media type or encoding",
        422: "Invalid import input",
        429: "Topic pending import limit reached",
        500: "Operation failed",
        503: "Storage or request capacity unavailable",
    }.items()
}
router = APIRouter(prefix="/v1/topics", tags=["imports"], responses=_ERROR_RESPONSES)
_SECURITY = {"security": [{"LocalBearer": []}]}


def _identifier(value):
    if not isinstance(value, str) or re.fullmatch(ID_PATTERN, value) is None:
        raise ValueError("invalid identifier")
    return value


def _task_id(value):
    if re.fullmatch(UUID_PATTERN, value) is None:
        raise ValueError("invalid task identifier")
    return str(UUID(value))


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(_value):
    raise ValueError("nonfinite JSON number")


def _check_json(value):
    if isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("nonfinite JSON number")
    elif isinstance(value, dict):
        for key, item in value.items():
            _check_json(key)
            _check_json(item)
    elif isinstance(value, list):
        for item in value:
            _check_json(item)


def _parse_json(raw):
    value = json.loads(
        raw.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_reject_constant
    )
    _check_json(value)
    return value


def _query_pairs(request):
    raw = request.scope.get("query_string", b"").decode("ascii")
    if re.search(r"%(?![0-9a-fA-F]{2})", raw):
        raise ValueError("malformed query escape")
    return parse_qsl(raw, keep_blank_values=True, strict_parsing=True, errors="strict")


def _documents(body):
    entries, total = [], 0
    for document in body.documents:
        encoded = document.content_base64
        raw = base64.b64decode(encoded, validate=True)
        # validate=True alone accepts excess padding and nonzero unused pad bits.
        if base64.b64encode(raw).decode("ascii") != encoded:
            raise ValueError("noncanonical base64")
        total += len(raw)
        if not raw or total > import_jobs.MAX_IMPORT_BYTES:
            raise ValueError("invalid import size")
        entries.append({"source_id": document.source_id, "raw": raw})
    return import_jobs.documents_from_bytes(entries)


async def _call(request, method, topic_id, *args, mutation=False, conflict=False):
    try:
        repository = request.app.state.import_repository
        if repository is None:
            return problem(503, "storage_unavailable")
        return await run_in_threadpool(
            getattr(repository, method),
            request.app.state.settings.api_owner_id,
            topic_id,
            *args,
        )
    except TopicPurged:
        return problem(410, "topic_purged")
    except import_jobs.ImportJobError as exc:
        if exc.code == "snapshot_stale":
            return problem(409, "snapshot_stale")
        if exc.code == "pending_limit":
            return problem(429, "pending_limit")
        return problem(500, "operation_failed")
    except QueueError:
        return problem(503, "storage_outcome_unknown" if mutation else "storage_unavailable")
    except ValueError:
        return (
            problem(409, "idempotency_conflict") if conflict else problem(500, "operation_failed")
        )
    except Exception:
        return problem(500, "operation_failed")


def _job_response(result, status=200):
    if isinstance(result, JSONResponse):
        return result
    if result is None:
        return problem(404, "not_found")
    try:
        # Project both levels before validating: private payload/lease additions can never leak.
        public = {name: result[name] for name in ImportJobReceipt.model_fields}
        public["inputs"] = [
            {name: item[name] for name in ImportInputReceipt.model_fields}
            for item in public["inputs"]
        ]
        receipt = ImportJobResponse.model_validate({"job": public})
        return JSONResponse(
            status_code=status,
            content=receipt.model_dump(mode="json"),
            headers={"Cache-Control": "no-store"},
        )
    except Exception:
        return problem(500, "operation_failed")


@router.post(
    "/{topic_id}/imports",
    status_code=202,
    response_model=ImportJobResponse,
    openapi_extra={
        **_SECURITY,
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": _inline_schema(SubmitImportRequest)}},
        },
    },
)
async def submit_import(request: Request, topic_id: TopicPath):
    if request.scope.get("query_string"):
        return problem(400, "invalid_query")
    try:
        _identifier(topic_id)
    except ValueError:
        return problem(422, "invalid_identifier")
    try:
        value = _parse_json(await request.body())
    except (ValueError, UnicodeError, RecursionError):
        return problem(400, "invalid_json")
    try:
        body = SubmitImportRequest.model_validate(value)
        documents = _documents(body)
    except (ValidationError, ValueError, UnicodeError, binascii.Error):
        return problem(422, "invalid_body")
    result = await _call(
        request, "submit", topic_id, documents, body.key, mutation=True, conflict=True
    )
    return _job_response(result, 202)


@router.get(
    "/{topic_id}/imports",
    response_model=ImportJobResponse,
    openapi_extra={
        **_SECURITY,
        "parameters": [
            {
                "name": "key",
                "in": "query",
                "required": True,
                "schema": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                    "pattern": ID_PATTERN,
                },
            }
        ],
    },
)
async def get_import_by_key(request: Request, topic_id: TopicPath):
    if await request.body():
        return problem(400, "body_not_allowed")
    try:
        pairs = _query_pairs(request)
    except (ValueError, UnicodeError):
        return problem(400, "invalid_query")
    if len(pairs) != 1 or pairs[0][0] != "key":
        return problem(400, "invalid_query")
    try:
        _identifier(topic_id)
        key = _identifier(pairs[0][1])
    except ValueError:
        return problem(422, "invalid_identifier")
    return _job_response(await _call(request, "get_import_by_key", topic_id, key))


@router.get(
    "/{topic_id}/imports/{task_id}", response_model=ImportJobResponse, openapi_extra=_SECURITY
)
async def get_import(request: Request, topic_id: TopicPath, task_id: TaskPath):
    if request.scope.get("query_string"):
        return problem(400, "invalid_query")
    if await request.body():
        return problem(400, "body_not_allowed")
    try:
        _identifier(topic_id)
        task_id = _task_id(task_id)
    except ValueError:
        return problem(422, "invalid_identifier")
    return _job_response(await _call(request, "get_import", topic_id, task_id))


@router.post(
    "/{topic_id}/imports/{task_id}/cancel",
    response_model=CancelImportResponse,
    openapi_extra=_SECURITY,
)
async def cancel_import(request: Request, topic_id: TopicPath, task_id: TaskPath):
    if request.scope.get("query_string"):
        return problem(400, "invalid_query")
    if await request.body():
        return problem(400, "body_not_allowed")
    try:
        _identifier(topic_id)
        task_id = _task_id(task_id)
    except ValueError:
        return problem(422, "invalid_identifier")
    result = await _call(request, "cancel_import", topic_id, task_id, mutation=True)
    if isinstance(result, JSONResponse):
        return result
    try:
        response = CancelImportResponse.model_validate({"cancelled": result})
        return JSONResponse(content=response.model_dump(), headers={"Cache-Control": "no-store"})
    except ValidationError:
        return problem(500, "operation_failed")
