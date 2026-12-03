"""Strict local search resources; authentication and capacity live in local_http."""

import re
import unicodedata
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import Field, ValidationError, field_validator, model_validator
from starlette.concurrency import run_in_threadpool
from vka_core.evidence_relations import MAX_EDGES, MAX_PATHS, relation_view
from vka_core.local_search import SearchError, normalize_query

from vka_api.import_routes import (
    UUID_PATTERN,
    Digest,
    Identifier,
    TopicPath,
    _identifier,
    _inline_schema,
    _parse_json,
    _StrictModel,
)
from vka_api.local_http import problem

Revision = Annotated[int, Field(ge=0, le=9_223_372_036_854_775_807)]
Generation = Annotated[
    str,
    Field(min_length=36, max_length=36, pattern=UUID_PATTERN, json_schema_extra={"format": "uuid"}),
]
EvidenceDigest = Annotated[Digest, Field(min_length=64, max_length=64)]


def _generation(value):
    if re.fullmatch(UUID_PATTERN, value) is None:
        raise ValueError("invalid generation identifier")
    return str(UUID(value))


def _digest(value):
    # Full matching also rejects the final newline accepted by a regex '$' anchor.
    if re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("invalid digest")
    return value


def _public_identifier(value):
    if not value.strip() or "\0" in value or len(value.encode("utf-8")) > 512:
        raise ValueError("invalid public identifier")
    return value


class SearchRequest(_StrictModel):
    query: str = Field(
        min_length=1,
        max_length=256,
        description="NFC/LF/strip normalized query, 1–256 characters; raw UTF-8 ≤4096 bytes. "
        "NUL and surrogate characters are forbidden. Normalization precedes character limits.",
    )
    k: int = Field(default=5, ge=1, le=10)

    _query = field_validator("query", mode="before")(normalize_query)


class ResolveSnapshot(_StrictModel):
    generation_id: Generation
    index_revision: Revision
    data_revision: Revision

    _generation = field_validator("generation_id")(_generation)


class ResolveEvidenceRequest(_StrictModel):
    snapshot: ResolveSnapshot
    chunk_ids: list[EvidenceDigest] = Field(
        min_length=1, max_length=10, json_schema_extra={"uniqueItems": True}
    )

    @field_validator("chunk_ids")
    @classmethod
    def unique_chunk_ids(cls, value):
        for item in value:
            _digest(item)
        if len(set(value)) != len(value):
            raise ValueError("duplicate chunk identifier")
        return value


class SearchSnapshot(ResolveSnapshot):
    profile_id: str = Field(min_length=1, max_length=512)

    _profile = field_validator("profile_id")(_public_identifier)


class Evidence(_StrictModel):
    chunk_id: EvidenceDigest
    source_id: Identifier
    version_sha256: EvidenceDigest
    chunker: str = Field(min_length=1, max_length=512)
    ordinal: int = Field(ge=0, le=2_147_483_647)
    start: int = Field(ge=0, le=250_000)
    end: int = Field(ge=1, le=250_000)
    text: str = Field(min_length=1, max_length=8000)

    _digests = field_validator("chunk_id", "version_sha256")(_digest)
    _source = field_validator("source_id")(_identifier)
    _chunker = field_validator("chunker")(_public_identifier)

    @model_validator(mode="after")
    def valid_span(self):
        self.text.encode("utf-8")
        if "\0" in self.text or self.end - self.start != len(self.text):
            raise ValueError("invalid evidence span")
        return self


class PDFPageRange(_StrictModel):
    page: int = Field(ge=1, le=200)
    start: int = Field(ge=0, le=250_000)
    end: int = Field(ge=0, le=250_000)

    @model_validator(mode="after")
    def valid_range(self):
        if self.end < self.start:
            raise ValueError("invalid PDF page range")
        return self


class PDFPageMap(_StrictModel):
    page_count: int | None = Field(ge=1, le=200)
    ranges: list[PDFPageRange] | None = Field(max_length=200)

    @model_validator(mode="after")
    def valid_map(self):
        if self.ranges is not None:
            if self.page_count is None or len(self.ranges) != self.page_count:
                raise ValueError("incomplete PDF page map")
            previous_end = 0
            for page, item in enumerate(self.ranges, 1):
                if item.page != page or item.start < previous_end:
                    raise ValueError("unordered PDF page map")
                previous_end = item.end
        return self


class ResolvedEvidence(Evidence):
    pdf_page_map: PDFPageMap | None = None


class ScoredEvidence(Evidence):
    score: float = Field(ge=-1, le=1, allow_inf_nan=False)


class _VersionedResponse(_StrictModel):
    schema_version: Literal[1]
    snapshot: SearchSnapshot

    @field_validator("schema_version", mode="before")
    @classmethod
    def strict_version(cls, value):
        if type(value) is not int:
            raise ValueError("invalid schema version")
        return value


class SearchResponse(_VersionedResponse):
    result_kind: Literal["evidence_candidates"]
    retrieval_mode: Literal["dense", "hybrid"]
    evidence: list[ScoredEvidence] = Field(max_length=10)


class ResolveEvidenceResponse(_VersionedResponse):
    evidence: list[ResolvedEvidence] = Field(max_length=10)
    missing_chunk_ids: list[EvidenceDigest] = Field(max_length=10)

    @field_validator("missing_chunk_ids")
    @classmethod
    def valid_missing_ids(cls, value):
        for item in value:
            _digest(item)
        return value


class RelationEdge(_StrictModel):
    subject: str = Field(min_length=1, max_length=64)
    predicate: str = Field(min_length=1, max_length=32)
    object: str = Field(min_length=1, max_length=64)
    chunk_id: EvidenceDigest
    source_id: Identifier
    version_sha256: EvidenceDigest
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    quote: str = Field(min_length=1, max_length=170)


class RelationResponse(_VersionedResponse):
    topic_id: Identifier
    edges: list[RelationEdge] = Field(max_length=MAX_EDGES)
    paths: list[list[int]] = Field(max_length=MAX_PATHS)
    truncated: bool


class EntityQuery(_StrictModel):
    entity: str = Field(min_length=1, max_length=64)
    direction: Literal["outgoing", "incoming"]

    @field_validator("entity", mode="before")
    @classmethod
    def entity_name(cls, value):
        if not isinstance(value, str) or any(
            c in "【】｜" or unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
            for c in value
        ):
            raise ValueError("invalid entity")
        return value.strip()


class _TopicEvidence(_VersionedResponse):
    evidence: list[Evidence] = Field(max_length=64)


class EntityRelations(RelationResponse):
    entity: str
    direction: Literal["outgoing", "incoming"]
    evidence: list[Evidence] = Field(max_length=MAX_EDGES)


class _ErrorDetail(_StrictModel):
    code: str


class SearchErrorResponse(_StrictModel):
    error: _ErrorDetail


_ERROR_STATUS = {
    "topic_purged": 410,
    "relation_scope_limit": 422,
    "relation_index_not_ready": 409,
    "invalid_request": 422,
    "index_not_ready": 409,
    "snapshot_changed": 409,
    "profile_mismatch": 409,
    "lexical_index_not_ready": 409,
    "search_busy": 429,
    "retrieval_unavailable": 503,
    "encoding_unavailable": 503,
    "lexical_unavailable": 503,
}
router = APIRouter(
    prefix="/v1/topics",
    tags=["search"],
    responses={
        status: {"model": SearchErrorResponse, "description": description}
        for status, description in {
            400: "Malformed JSON or forbidden query parameters",
            401: "Local bearer token required",
            403: "Local request origin rejected",
            408: "Request body deadline exceeded",
            409: "Index, snapshot, or profile unavailable",
            410: "Topic permanently purged",
            413: "Request body too large",
            415: "Unsupported media type or encoding",
            422: "Invalid search input",
            429: "Search already in progress",
            500: "Operation failed",
            503: "Retrieval, encoding, or request capacity unavailable",
        }.items()
    },
)


def _request_schema(model):
    return {
        "security": [{"LocalBearer": []}],
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": _inline_schema(model)}},
        },
    }


async def _body(request, topic_id, model):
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
        return model.model_validate(value)
    except (ValidationError, ValueError, UnicodeError):
        return problem(422, "invalid_body")


async def _call(request, topic_id, method, model, evidence_model, *args, project=None):
    try:
        service = request.app.state.search_service
        if service is None:
            return problem(503, "retrieval_unavailable")
        result = await run_in_threadpool(
            getattr(service, method), request.app.state.settings.api_owner_id, topic_id, *args
        )
        if not isinstance(result, dict):
            raise ValueError("invalid result object")
        # Whitelist all three levels before validation; internal lease/owner/path fields
        # must stay private even when the service adds fields in future versions.
        public = {name: result[name] for name in model.model_fields}
        if not isinstance(public["snapshot"], dict) or not isinstance(public["evidence"], list):
            raise ValueError("invalid result containers")
        if any(not isinstance(item, dict) for item in public["evidence"]):
            raise ValueError("invalid evidence object")
        public["snapshot"] = {
            name: public["snapshot"][name] for name in SearchSnapshot.model_fields
        }
        public["evidence"] = [
            {
                name: item[name] if name in item else field.default
                for name, field in evidence_model.model_fields.items()
                if name in item or not field.is_required()
            }
            for item in public["evidence"]
        ]
        response = model.model_validate(public)
        if project:
            response = await run_in_threadpool(project, response)
        return JSONResponse(
            content=response.model_dump(mode="json"),
            headers={"Cache-Control": "no-store"},
        )
    except SearchError as exc:
        status = _ERROR_STATUS.get(exc.code) if isinstance(exc.code, str) else None
        return problem(status, exc.code) if status else problem(500, "operation_failed")
    except Exception:
        return problem(500, "operation_failed")


@router.post(
    "/{topic_id}/search",
    response_model=SearchResponse,
    openapi_extra=_request_schema(SearchRequest),
)
async def search(request: Request, topic_id: TopicPath):
    body = await _body(request, topic_id, SearchRequest)
    if isinstance(body, JSONResponse):
        return body
    return await _call(
        request, topic_id, "search", SearchResponse, ScoredEvidence, body.query, body.k
    )


@router.post(
    "/{topic_id}/evidence/resolve",
    response_model=ResolveEvidenceResponse,
    openapi_extra=_request_schema(ResolveEvidenceRequest),
)
async def resolve_evidence(request: Request, topic_id: TopicPath):
    body = await _body(request, topic_id, ResolveEvidenceRequest)
    if isinstance(body, JSONResponse):
        return body
    return await _call(
        request,
        topic_id,
        "resolve",
        ResolveEvidenceResponse,
        ResolvedEvidence,
        body.snapshot.model_dump(),
        body.chunk_ids,
    )


@router.post(
    "/{topic_id}/evidence/relations",
    response_model=RelationResponse,
    openapi_extra=_request_schema(ResolveEvidenceRequest),
)
async def relations(request: Request, topic_id: TopicPath):
    body = await _body(request, topic_id, ResolveEvidenceRequest)
    if isinstance(body, JSONResponse):
        return body
    snapshot = body.snapshot.model_dump()

    def project(result: ResolveEvidenceResponse):
        if any(getattr(result.snapshot, key) != value for key, value in snapshot.items()):
            raise SearchError("snapshot_changed")
        ids = [item.chunk_id for item in result.evidence]
        if (
            result.missing_chunk_ids
            or len(ids) != len(body.chunk_ids)
            or set(ids) != set(body.chunk_ids)
        ):
            raise SearchError("snapshot_changed")
        edges, paths, truncated = relation_view([item.model_dump() for item in result.evidence])
        return RelationResponse(
            schema_version=1,
            snapshot=result.snapshot,
            topic_id=topic_id,
            edges=edges,
            paths=paths,
            truncated=truncated,
        )

    return await _call(
        request,
        topic_id,
        "resolve",
        ResolveEvidenceResponse,
        Evidence,
        snapshot,
        body.chunk_ids,
        project=project,
    )


@router.post(
    "/{topic_id}/relations/explore",
    response_model=EntityRelations,
    openapi_extra=_request_schema(EntityQuery),
)
async def explore_entity(request: Request, topic_id: TopicPath):
    body = await _body(request, topic_id, EntityQuery)
    if isinstance(body, JSONResponse):
        return body

    return await _call(
        request,
        topic_id,
        "explore_entity",
        EntityRelations,
        Evidence,
        body.entity,
        body.direction,
    )
