"""Owner-scoped source collection HTTP contracts; no fetch or parsing in the API."""

import re
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Request
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, Field, ValidationError, field_validator, model_validator
from starlette.concurrency import run_in_threadpool
from vka_core import source_jobs
from vka_core.queue import QueueError
from vka_core.vector_store import TopicPurged

from vka_api.import_routes import (
    ID_PATTERN,
    UUID_PATTERN,
    Digest,
    Identifier,
    ImportInputReceipt,
    ImportJobReceipt,
    TaskPath,
    TopicPath,
    _check_json,
    _identifier,
    _inline_schema,
    _parse_json,
    _query_pairs,
    _StrictModel,
    _task_id,
)
from vka_api.local_http import problem

MAX_UPLOAD_BYTES = 20 * 1024**2
Media = Literal["text/plain", "text/markdown", "text/html", "application/pdf"]
Host = Annotated[str, Field(min_length=1, max_length=253)]
IdentifierPath = Annotated[
    str, Path(json_schema_extra={"minLength": 1, "maxLength": 128, "pattern": ID_PATTERN})
]
DIGEST_PATTERN = r"^[0-9a-fA-F]{64}$"


class CollectionPolicyRequest(_StrictModel):
    mode: Literal["local_only", "progressive"]
    allowed_hosts: list[Host] = Field(max_length=20, description="Exact hosts; no wildcards.")
    ttl_seconds: int = Field(ge=0, le=86400)

    model_config = {
        "json_schema_extra": {
            "oneOf": [
                {
                    "properties": {
                        "mode": {"const": "local_only"},
                        "allowed_hosts": {"maxItems": 0},
                        "ttl_seconds": {"const": 0},
                    }
                },
                {
                    "properties": {
                        "mode": {"const": "progressive"},
                        "allowed_hosts": {"minItems": 1},
                        "ttl_seconds": {"minimum": 1},
                    }
                },
            ]
        }
    }

    @model_validator(mode="after")
    def valid_authorization(self):
        if self.mode == "local_only":
            if self.allowed_hosts or self.ttl_seconds != 0:
                raise ValueError("invalid local policy")
        else:
            source_jobs._hosts(self.allowed_hosts)
            if self.ttl_seconds < 1:
                raise ValueError("invalid authorization duration")
        return self


class URLSource(_StrictModel):
    source_id: Identifier
    url: str = Field(min_length=1, max_length=2048)

    @field_validator("source_id")
    @classmethod
    def valid_source(cls, value):
        return _identifier(value)


class SubmitCollectionRequest(_StrictModel):
    key: Identifier
    sources: list[URLSource] = Field(min_length=1, max_length=5)

    @field_validator("key")
    @classmethod
    def valid_key(cls, value):
        return _identifier(value)

    @model_validator(mode="after")
    def unique_sources(self):
        if len({item.source_id for item in self.sources}) != len(self.sources):
            raise ValueError("duplicate source")
        return self


class SupplementInfo(_StrictModel):
    question: str = Field(min_length=1, max_length=2000)
    gap_kind: Literal["missing_evidence", "stale_evidence", "conflicting_evidence"]
    request_limit: int = Field(ge=1, le=20)
    run_seconds: int = Field(ge=30, le=600)

    @field_validator("question")
    @classmethod
    def valid_question(cls, value):
        if value != value.strip() or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in value):
            raise ValueError("invalid supplement question")
        if len(value.encode("utf-8")) > 8192:
            raise ValueError("invalid supplement question")
        return value


class SubmitSupplementRequest(SupplementInfo):
    key: Identifier
    urls: list[Annotated[str, Field(min_length=1, max_length=2048)]] = Field(
        min_length=1, max_length=5
    )

    @field_validator("question", mode="before")
    @classmethod
    def trim_question(cls, value):
        if isinstance(value, str) and any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in value):
            raise ValueError("invalid supplement question")
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def valid_plan(self):
        _identifier(self.key)
        source_jobs.supplement_spec(
            self.urls,
            question=self.question,
            gap_kind=self.gap_kind,
            request_limit=self.request_limit,
            run_seconds=self.run_seconds,
        )
        return self


class CollectionPolicy(_StrictModel):
    mode: Literal["local_only", "progressive"]
    allowed_hosts: list[Host] = Field(max_length=20)
    revision: int = Field(ge=1)
    expires_at: str | None = Field(json_schema_extra={"format": "date-time"})
    network_authorized: bool
    max_sources: Literal[5]
    max_requests: Literal[20]
    run_seconds: Literal[600]
    search_provider: Literal["not_configured"]

    @field_validator("expires_at")
    @classmethod
    def valid_expiry(cls, value):
        if (
            value is not None
            and datetime.fromisoformat(value.replace("Z", "+00:00")).tzinfo is None
        ):
            raise ValueError("invalid expiry")
        return value

    @model_validator(mode="after")
    def valid_hosts(self):
        if self.mode == "progressive":
            source_jobs._hosts(self.allowed_hosts)
            if self.expires_at is None:
                raise ValueError("missing expiry")
        elif self.allowed_hosts or self.expires_at is not None or self.network_authorized:
            raise ValueError("invalid local policy")
        return self


class PolicyResponse(_StrictModel):
    policy: CollectionPolicy


class SourceReceipt(_StrictModel):
    task_id: str = Field(pattern=UUID_PATTERN, json_schema_extra={"format": "uuid"})
    state: Literal["queued", "running", "succeeded", "cancelled", "failed"]
    phase: Literal[
        "queued",
        "running",
        "succeeded",
        "cancelled",
        "failed",
        "complete",
        "index_stale",
        "index_queued",
        "index_running",
        "index_cancelled",
        "index_failed",
        "no_new_information",
    ]
    request_count: int = Field(ge=0, le=20)
    error_code: (
        Literal[
            "cancelled",
            "lease_expired",
            "invalid_source",
            "unsupported_media",
            "no_text",
            "encrypted_pdf",
            "page_limit",
            "content_limit",
            "parse_failed",
            "invalid_url",
            "host_denied",
            "address_denied",
            "redirect_limit",
            "attempt_limit",
            "byte_limit",
            "timeout",
            "fetch_failed",
            "resource_limit",
            "monitor_failed",
            "snapshot_stale",
            "authorization_required",
        ]
        | None
    )
    source_ids: list[Identifier] = Field(min_length=1, max_length=5)
    index: ImportJobReceipt | None
    supplement: SupplementInfo | None = None

    @model_validator(mode="after")
    def valid_supplement(self):
        if self.supplement is not None and (
            self.request_count > self.supplement.request_limit
            or len(self.source_ids) > self.supplement.request_limit
        ):
            raise ValueError("supplement limit exceeded")
        if self.phase == "no_new_information" or (
            self.phase == "index_stale" and self.index is None
        ):
            if (
                self.supplement is None
                or self.index is not None
                or self.state != "succeeded"
                or self.error_code is not None
            ):
                raise ValueError("invalid unchanged supplement")
        elif self.supplement is not None:
            if self.index is None:
                if self.state == "succeeded" or self.phase != self.state:
                    raise ValueError("invalid supplement phase")
            else:
                phase = (
                    ("complete" if self.index.result_current else "index_stale")
                    if self.index.state == "succeeded"
                    else "index_" + self.index.state
                )
                if self.state != "succeeded" or self.phase != phase:
                    raise ValueError("invalid supplement index")
                if not set(self.source_ids) <= {i.source_id for i in self.index.inputs}:
                    raise ValueError("incomplete supplement index")
        return self

    @field_validator("task_id")
    @classmethod
    def valid_task(cls, value):
        _task_id(value)
        return value

    @field_validator("source_ids")
    @classmethod
    def valid_sources(cls, value):
        for item in value:
            _identifier(item)
        if len(set(value)) != len(value):
            raise ValueError("duplicate source")
        return value


class SourceResponse(_StrictModel):
    job: SourceReceipt


class CancelSourceResponse(_StrictModel):
    cancelled: bool


class Provenance(_StrictModel):
    raw_sha256: Digest
    raw_size: int = Field(ge=1, le=MAX_UPLOAD_BYTES)
    media_type: Media
    original_uri: str = Field(min_length=1, max_length=2048)
    resolved_uri: str = Field(min_length=1, max_length=2048)
    fetched_at: AwareDatetime
    title: str = Field(max_length=200)
    page_count: Annotated[int, Field(ge=1, le=200)] | None
    parser_version: str = Field(min_length=1, max_length=128, pattern=r"^[!-~]+$")
    version_sha256: Digest


class ProvenanceResponse(_StrictModel):
    provenance: Provenance


class _Error(_StrictModel):
    code: str


class SourceErrorResponse(_StrictModel):
    error: _Error


_ERROR_CODES = {
    "not_found": 404,
    "idempotency_conflict": 409,
    "snapshot_stale": 409,
    "authorization_required": 403,
    "host_denied": 403,
    "pending_limit": 429,
    "content_limit": 413,
    "invalid_source": 422,
    "invalid_url": 422,
    "unsupported_media": 422,
}
_ERROR_RESPONSES = {
    code: {"model": SourceErrorResponse, "description": description}
    for code, description in {
        400: "Malformed JSON, query, or unexpected body",
        401: "Local bearer token required",
        403: "Authorization or host denied",
        404: "Resource not found in this topic",
        408: "Body deadline exceeded",
        409: "Idempotency or snapshot conflict",
        413: "Content limit exceeded",
        415: "Transport media type or encoding rejected",
        422: "Invalid source input",
        429: "Pending collection limit reached",
        500: "Operation failed",
        503: "Storage or request capacity unavailable",
    }.items()
}
_SECURITY = {"security": [{"LocalBearer": []}]}
router = APIRouter(prefix="/v1/topics", tags=["sources"], responses=_ERROR_RESPONSES)


def _json_body(model):
    return {
        **_SECURITY,
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": _inline_schema(model)},
            },
        },
    }


async def _body(request, model):
    try:
        value = _parse_json(await request.body())
    except (ValueError, UnicodeError, RecursionError):
        return problem(400, "invalid_json")
    try:
        return model.model_validate(value)
    except (ValidationError, ValueError, UnicodeError):
        return problem(422, "invalid_body")


async def _guard(request, topic_id, *identifiers, task_id=None, empty=False, query=False):
    if not query and request.scope.get("query_string"):
        return problem(400, "invalid_query")
    try:
        for value in (topic_id, *identifiers):
            _identifier(value)
        if task_id is not None:
            _task_id(task_id)
    except ValueError:
        return problem(422, "invalid_identifier")
    if empty and await request.body():
        return problem(400, "body_not_allowed")
    return None


async def _call(request, method, topic_id, *args, mutation=False, **kwargs):
    try:
        repository = request.app.state.source_repository
        if repository is None:
            return problem(503, "storage_unavailable")
        return await run_in_threadpool(
            getattr(repository, method),
            request.app.state.settings.api_owner_id,
            topic_id,
            *args,
            **kwargs,
        )
    except TopicPurged:
        return problem(410, "topic_purged")
    except source_jobs.SourceJobError as exc:
        # SourceJobError derives from QueueError: classify it before storage errors.
        status = _ERROR_CODES.get(exc.code) if isinstance(exc.code, str) else None
        return problem(status, exc.code) if status else problem(500, "operation_failed")
    except QueueError:
        return problem(503, "storage_outcome_unknown" if mutation else "storage_unavailable")
    except Exception:
        return problem(500, "operation_failed")


def _project(model, result):
    return {name: result[name] for name in model.model_fields if name in result}


def _response(result, model, field, item_model, status=200):
    if isinstance(result, JSONResponse):
        return result
    if result is None:
        return problem(404, "not_found")
    try:
        public = _project(item_model, result)
        if item_model is SourceReceipt and public["index"] is not None:
            child = _project(ImportJobReceipt, public["index"])
            child["inputs"] = [_project(ImportInputReceipt, item) for item in child["inputs"]]
            _task_id(child["task_id"])
            _identifier(child["owner_id"])
            _identifier(child["scope_id"])
            if child["result_generation_id"] is not None:
                _task_id(child["result_generation_id"])
            for item in child["inputs"]:
                _identifier(item["source_id"])
            public["index"] = child
        _check_json(public)
        receipt = model.model_validate({field: public})
        content = receipt.model_dump(mode="json")
        if item_model is SourceReceipt and content[field]["supplement"] is None:
            del content[field]["supplement"]
        return JSONResponse(
            status_code=status,
            content=content,
            headers={"Cache-Control": "no-store"},
        )
    except Exception:
        return problem(500, "operation_failed")


@router.get("/{topic_id}/collection-policy", response_model=PolicyResponse, openapi_extra=_SECURITY)
async def get_policy(request: Request, topic_id: TopicPath):
    if error := await _guard(request, topic_id, empty=True):
        return error
    return _response(
        await _call(request, "get_policy", topic_id), PolicyResponse, "policy", CollectionPolicy
    )


@router.post(
    "/{topic_id}/collection-policy",
    response_model=PolicyResponse,
    openapi_extra=_json_body(CollectionPolicyRequest),
)
async def set_policy(request: Request, topic_id: TopicPath):
    if error := await _guard(request, topic_id):
        return error
    body = await _body(request, CollectionPolicyRequest)
    if isinstance(body, JSONResponse):
        return body
    result = await _call(request, "set_policy", topic_id, mutation=True, **body.model_dump())
    return _response(result, PolicyResponse, "policy", CollectionPolicy)


@router.post(
    "/{topic_id}/collections",
    status_code=202,
    response_model=SourceResponse,
    openapi_extra=_json_body(SubmitCollectionRequest),
)
async def submit_urls(request: Request, topic_id: TopicPath):
    if error := await _guard(request, topic_id):
        return error
    body = await _body(request, SubmitCollectionRequest)
    if isinstance(body, JSONResponse):
        return body
    result = await _call(
        request,
        "submit_urls",
        topic_id,
        [item.model_dump() for item in body.sources],
        body.key,
        mutation=True,
    )
    return _response(result, SourceResponse, "job", SourceReceipt, 202)


@router.post(
    "/{topic_id}/supplements",
    status_code=202,
    response_model=SourceResponse,
    openapi_extra=_json_body(SubmitSupplementRequest),
)
async def submit_supplement(request: Request, topic_id: TopicPath):
    if error := await _guard(request, topic_id):
        return error
    body = await _body(request, SubmitSupplementRequest)
    if isinstance(body, JSONResponse):
        return body
    result = await _call(request, "submit_supplement", topic_id, mutation=True, **body.model_dump())
    # A successful submit must not silently degrade to an ordinary collection.
    if not isinstance(result, JSONResponse) and (not result or not result.get("supplement")):
        return problem(500, "operation_failed")
    return _response(result, SourceResponse, "job", SourceReceipt, 202)


# HTTP token / quoted-string grammar. Reject garbage after a valid MIME prefix,
# empty parameters, duplicate names and control/non-ASCII header characters.
_TOKEN = r"[!#$%&'*+.^_`|~0-9A-Za-z-]+"
_PARAMETER = re.compile(rf'[ \t]*;[ \t]*({_TOKEN})=({_TOKEN}|"(?:[\t !#-\[\]-~]|\\[\t -~])*")')


def _media_type(request):
    values = request.headers.getlist("content-type")
    if len(values) != 1:
        raise ValueError("invalid media")
    value = values[0]
    if any((ord(char) < 32 and char != "\t") or ord(char) >= 127 for char in value):
        raise ValueError("invalid media")
    media, _, _ = value.partition(";")
    media = media.strip().lower()
    if media not in ("text/plain", "text/markdown", "text/html", "application/pdf"):
        raise ValueError("invalid media")
    offset = value.find(";")
    if offset == -1:
        return media
    seen = set()
    while offset < len(value):
        if not value[offset:].strip(" \t"):
            break
        match = _PARAMETER.match(value, offset)
        if not match or match[1].lower() in seen:
            raise ValueError("invalid media parameter")
        seen.add(match[1].lower())
        offset = match.end()
    return media


@router.post(
    "/{topic_id}/source-uploads/{source_id}/{key}",
    status_code=202,
    response_model=SourceResponse,
    openapi_extra={
        **_SECURITY,
        "requestBody": {
            "required": True,
            "content": {
                media: {
                    "schema": {
                        "type": "string",
                        "format": "binary",
                        "minLength": 1,
                        "maxLength": MAX_UPLOAD_BYTES,
                    }
                }
                for media in ("text/plain", "text/markdown", "text/html", "application/pdf")
            },
        },
    },
)
async def submit_upload(
    request: Request, topic_id: TopicPath, source_id: IdentifierPath, key: IdentifierPath
):
    if error := await _guard(request, topic_id, source_id, key):
        return error
    try:
        media = _media_type(request)
    except ValueError:
        return problem(422, "unsupported_media")
    raw = await request.body()
    if len(raw) > MAX_UPLOAD_BYTES:
        return problem(413, "content_limit")
    if not raw:
        return problem(422, "invalid_source")
    result = await _call(
        request, "submit_upload", topic_id, source_id, raw, media, key, mutation=True
    )
    return _response(result, SourceResponse, "job", SourceReceipt, 202)


@router.get(
    "/{topic_id}/collections/by-key/{key}", response_model=SourceResponse, openapi_extra=_SECURITY
)
async def get_source_by_key(request: Request, topic_id: TopicPath, key: IdentifierPath):
    if error := await _guard(request, topic_id, key, empty=True):
        return error
    return _response(
        await _call(request, "get_source_by_key", topic_id, key),
        SourceResponse,
        "job",
        SourceReceipt,
    )


@router.get(
    "/{topic_id}/collections/{task_id}", response_model=SourceResponse, openapi_extra=_SECURITY
)
async def get_source(request: Request, topic_id: TopicPath, task_id: TaskPath):
    if error := await _guard(request, topic_id, task_id=task_id, empty=True):
        return error
    return _response(
        await _call(request, "get_source", topic_id, _task_id(task_id)),
        SourceResponse,
        "job",
        SourceReceipt,
    )


@router.post(
    "/{topic_id}/collections/{task_id}/cancel",
    response_model=CancelSourceResponse,
    openapi_extra=_SECURITY,
)
async def cancel_source(request: Request, topic_id: TopicPath, task_id: TaskPath):
    if error := await _guard(request, topic_id, task_id=task_id, empty=True):
        return error
    result = await _call(request, "cancel_source", topic_id, _task_id(task_id), mutation=True)
    if isinstance(result, JSONResponse):
        return result
    try:
        receipt = CancelSourceResponse.model_validate({"cancelled": result})
        return JSONResponse(content=receipt.model_dump(), headers={"Cache-Control": "no-store"})
    except ValidationError:
        return problem(500, "operation_failed")


@router.get(
    "/{topic_id}/sources/{source_id}/provenance",
    response_model=ProvenanceResponse,
    openapi_extra={
        **_SECURITY,
        "parameters": [
            {
                "name": "version_sha256",
                "in": "query",
                "required": True,
                "schema": {
                    "type": "string",
                    "pattern": DIGEST_PATTERN,
                    "minLength": 64,
                    "maxLength": 64,
                },
            }
        ],
    },
)
async def provenance(request: Request, topic_id: TopicPath, source_id: IdentifierPath):
    if error := await _guard(request, topic_id, source_id, empty=True, query=True):
        return error
    try:
        pairs = _query_pairs(request)
    except (ValueError, UnicodeError):
        return problem(400, "invalid_query")
    if len(pairs) != 1 or pairs[0][0] != "version_sha256":
        return problem(400, "invalid_query")
    if re.fullmatch(DIGEST_PATTERN, pairs[0][1]) is None:
        return problem(422, "invalid_identifier")
    result = await _call(request, "provenance", topic_id, source_id, pairs[0][1].lower())
    return _response(result, ProvenanceResponse, "provenance", Provenance)
