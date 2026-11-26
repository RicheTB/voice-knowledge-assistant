"""Authenticated local chat; explicit grants, no automatic dispatch or migration."""

import asyncio
import json
from functools import wraps
from types import SimpleNamespace

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from vka_core.chat_contracts import AnswerError
from vka_core.chat_store import ChatError, _identifier, _uuid
from vka_core.provider_profiles import provider_profile, verify_policy_profile
from vka_core.supplement_plan import conflict_steps, missing_evidence_steps
from vka_core.vector_store import TopicPurged

from vka_api import chat_models as m
from vka_api.import_routes import _inline_schema, _parse_json, _query_pairs
from vka_api.local_http import problem

router = APIRouter(prefix="/v1", tags=["chat"])
STREAM_SECONDS = 30
POLL_SECONDS = 0.25
_STATUS = {
    "not_found": 404,
    "invalid_request": 422,
    "operation_failed": 503,
    "chat_busy": 429,
    "provider_not_configured": 409,
    "invalid_cursor": 409,
    "context_changed": 409,
    "snapshot_changed": 409,
    "evidence_changed": 409,
    "authorization_changed": 409,
    "authorization_denied": 403,
    "budget_exceeded": 409,
    "account_frozen": 409,
    "operation_conflict": 409,
    "idempotency_conflict": 409,
    "version_conflict": 409,
    "conversation_busy": 409,
    "conversation_conflict": 409,
    "memory_deleted": 409,
    "memory_limit": 409,
    "index_not_ready": 409,
    "knowledge_proposal_limit": 409,
    "stale_evidence": 409,
    "provider_profile_unverified": 409,
    "provider_policy_mismatch": 422,
}


class RequestError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code


def guarded(fn):
    @wraps(fn)
    async def run(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except TopicPurged:
            return problem(410, "topic_purged")
        except RequestError as exc:
            return problem(exc.status, exc.code)
        except (ChatError, AnswerError) as exc:
            return problem(
                _STATUS.get(exc.code, 503), exc.code if exc.code in _STATUS else "operation_failed"
            )
        except Exception:
            return problem(500, "operation_failed")

    return run


def owner(request):
    return request.app.state.settings.api_owner_id


async def db(request, method, *args):
    return await asyncio.to_thread(
        getattr(request.app.state.chat_repository, method), owner(request), *args
    )


async def knowledge_db(request, method, *args):
    return await asyncio.to_thread(
        getattr(request.app.state.knowledge_repository, method), owner(request), *args
    )


def path(topic=None, *ids):
    if topic is not None:
        _identifier(topic)
    for value in ids:
        _uuid(value)


async def query(request, allowed=()):
    if await request.body():
        raise RequestError(400, "unexpected_body")
    try:
        pairs = _query_pairs(request)
        if any(k not in allowed for k, _ in pairs) or len({k for k, _ in pairs}) != len(pairs):
            raise ValueError
        return dict(pairs)
    except (ValueError, UnicodeError):
        raise RequestError(400, "invalid_query") from None


async def body(request, model):
    if request.scope.get("query_string"):
        raise RequestError(400, "invalid_query")
    try:
        data = _parse_json(await request.body())
    except (ValueError, UnicodeError, RecursionError):
        raise RequestError(400, "invalid_json") from None
    try:
        return model.model_validate(data)
    except (ValidationError, ChatError, ValueError, UnicodeError):
        raise RequestError(422, "invalid_body") from None


def reply(model, value, envelope=None):
    data = model.model_validate(value).model_dump(mode="json")
    return JSONResponse({envelope: data} if envelope else data)


def request_schema(model):
    return {
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": _inline_schema(model)},
            },
        }
    }


async def current(request, topic, row):
    if row is None:
        raise RequestError(404, "not_found")
    return await request.app.state.chat_service._validated_response(owner(request), topic, row)


@router.get("/chat/config")
@guarded
async def config(request: Request):
    await query(request)
    settings = request.app.state.settings
    profile = None
    if settings.text_model_id is not None:
        p = provider_profile(settings.text_model_id)
        profile = {
            "price_version": p.price_version,
            "input_price_microusd_per_million": p.input_price,
            "output_price_microusd_per_million": p.output_price,
            "input_token_limit": p.context_tokens_bound,
            "endpoint": p.endpoint,
        }
    return {
        "enabled": True,
        "provider": "deepseek",
        "configured": request.app.state.chat_service.runtime is not None,
        "model_id": settings.text_model_id,
        "profile": profile,
        "max_output_tokens": settings.text_max_output_tokens,
    }


@router.get("/topics/{topic_id}/conversations", response_model=m.Conversations)
@guarded
async def conversations(request: Request, topic_id: str):
    path(topic_id)
    q = await query(request, ("after",))
    return reply(m.Conversations, await db(request, "list_conversations", topic_id, q.get("after")))


@router.post("/topics/{topic_id}/conversations", openapi_extra=request_schema(m.CreateConversation))
@guarded
async def create_conversation(request: Request, topic_id: str):
    path(topic_id)
    b = await body(request, m.CreateConversation)
    return reply(
        m.Conversation,
        await db(request, "create_conversation", topic_id, b.conversation_id, b.title),
        "conversation",
    )


@router.get("/topics/{topic_id}/conversations/{conversation_id}/history", response_model=m.History)
@guarded
async def history(request: Request, topic_id: str, conversation_id: str):
    path(topic_id, conversation_id)
    q = await query(request, ("after",))
    after = q.get("after", "0")
    if not after.isascii() or not after.isdigit() or len(after) > 16:
        raise RequestError(400, "invalid_query")
    return reply(m.History, await db(request, "history", topic_id, conversation_id, int(after)))


@router.post(
    "/topics/{topic_id}/conversations/{conversation_id}/delete",
    openapi_extra=request_schema(m.Empty),
)
@guarded
async def delete_conversation(request: Request, topic_id: str, conversation_id: str):
    path(topic_id, conversation_id)
    await body(request, m.Empty)
    return {"deleted": await db(request, "delete_conversation", topic_id, conversation_id)}


@router.post(
    "/topics/{topic_id}/conversations/{conversation_id}/responses",
    openapi_extra=request_schema(m.Ask),
)
@guarded
async def answer(request: Request, topic_id: str, conversation_id: str):
    path(topic_id, conversation_id)
    b = await body(request, m.Ask)
    result = await request.app.state.chat_service.answer(
        owner(request), topic_id, conversation_id, b.key, b.question
    )
    return reply(m.Response, result, "response")


@router.get("/topics/{topic_id}/conversations/{conversation_id}/responses/by-key")
@guarded
async def response_by_key(request: Request, topic_id: str, conversation_id: str):
    path(topic_id, conversation_id)
    q = await query(request, ("key",))
    if "key" not in q:
        raise RequestError(400, "invalid_query")
    row = await db(request, "get_by_key", topic_id, conversation_id, q["key"])
    return reply(m.Response, await current(request, topic_id, row), "response")


@router.get("/topics/{topic_id}/responses/{response_id}")
@guarded
async def response(request: Request, topic_id: str, response_id: str):
    path(topic_id, response_id)
    await query(request)
    row = await db(request, "get_response", topic_id, response_id)
    return reply(m.Response, await current(request, topic_id, row), "response")


@router.post(
    "/topics/{topic_id}/responses/{response_id}/cancel", openapi_extra=request_schema(m.Empty)
)
@guarded
async def cancel(request: Request, topic_id: str, response_id: str):
    path(topic_id, response_id)
    await body(request, m.Empty)
    await db(request, "cancel", topic_id, response_id)
    row = await db(request, "get_response", topic_id, response_id)
    return reply(m.Response, await current(request, topic_id, row), "response")


async def current_snapshot(request, topic_id, response_id):
    path(topic_id, response_id)
    await query(request)
    return await asyncio.to_thread(
        request.app.state.chat_streams.snapshot, owner(request), topic_id, response_id
    )


@router.get(
    "/topics/{topic_id}/responses/{response_id}/supplement-plan", response_model=m.SupplementPlan
)
@guarded
async def supplement_plan(request: Request, topic_id: str, response_id: str):
    snapshot = await current_snapshot(request, topic_id, response_id)
    response = m.Response.model_validate(snapshot["response"])
    if response.topic_id != topic_id or response.response_id != str(_uuid(response_id)):
        raise RequestError(500, "operation_failed")
    if response.state != "succeeded" or response.result is None:
        raise RequestError(409, "plan_unavailable")
    if response.result.status == "conflicting_evidence":
        first, second = response.result.citations
        steps = conflict_steps(response.question, first.source_id, second.source_id)
    elif response.result.status == "partially_answered":
        steps = missing_evidence_steps(response.result.unanswered_questions or [])
    else:
        raise RequestError(409, "plan_unavailable")
    return reply(m.SupplementPlan, {"response": response, "steps": steps})


@router.get("/topics/{topic_id}/responses/{response_id}/snapshot", response_model=m.Snapshot)
@guarded
async def snapshot(request: Request, topic_id: str, response_id: str):
    return reply(m.Snapshot, await current_snapshot(request, topic_id, response_id))


@router.get("/topics/{topic_id}/responses/{response_id}/events")
@guarded
async def events(request: Request, topic_id: str, response_id: str):
    path(topic_id, response_id)
    q = await query(request, ("after",))
    if "after" not in q:
        raise RequestError(400, "invalid_query")

    async def page(after):
        return await asyncio.to_thread(
            request.app.state.chat_streams.events, owner(request), topic_id, response_id, after, 1
        )

    await page(q["after"])  # Preflight HTTP status only; never reuse it after sending headers.

    async def stream():
        end = asyncio.get_running_loop().time() + STREAM_SECONDS
        after = q["after"]
        while asyncio.get_running_loop().time() < end:
            try:
                # Sending headers or a previous event can block. Read exactly one
                # event under a fresh guard after that boundary, with no DB lock
                # held across network IO and no cached page to leak after revocation.
                result = await page(after)
                event = (
                    m.Event.model_validate(result["events"][0]).model_dump(mode="json")
                    if result["events"]
                    else None
                )
                encoded = (
                    json.dumps(event, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                    if event is not None
                    else None
                )
            except Exception:
                # No provider/DB text on a stream whose headers were already sent.
                # Reconnect must validate a fresh snapshot; do not advance its cursor.
                yield ": resnapshot required\n\n"
                return
            if event is not None:
                after = f"{event['stream_id']}:1:{event['stream_seq']}"
                yield f"id: {after}\ndata: {encoded}\n\n"
            if result["done"]:
                return
            if event is None:
                yield ": waiting for persisted output\n\n"
                await asyncio.sleep(POLL_SECONDS)

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )


@router.get("/memories")
@guarded
async def memories(request: Request):
    q = await query(request, ("topic_id",))
    values = await db(request, "list_memories", q.get("topic_id"))
    return {"memories": [m.Memory.model_validate(v).model_dump(mode="json") for v in values]}


@router.post("/memories", openapi_extra=request_schema(m.MemoryWrite))
@guarded
async def memory_write(request: Request):
    b = await body(request, m.MemoryWrite)
    return reply(
        m.Memory,
        await db(request, "put_memory", b.topic_id, b.key, b.value, b.expected_version),
        "memory",
    )


@router.post("/memories/delete", openapi_extra=request_schema(m.MemoryDelete))
@guarded
async def memory_delete(request: Request):
    b = await body(request, m.MemoryDelete)
    return {"deleted": await db(request, "delete_memory", b.topic_id, b.key, b.expected_version)}


@router.get("/topics/{topic_id}/knowledge-proposals", response_model=m.KnowledgeProposals)
@guarded
async def knowledge_proposals(request: Request, topic_id: str):
    path(topic_id)
    await query(request)
    return reply(
        m.KnowledgeProposals,
        await knowledge_db(request, "list_proposals", topic_id),
    )


@router.post(
    "/topics/{topic_id}/knowledge-proposals/import",
    response_model=m.KnowledgeImportResult,
    openapi_extra=request_schema(m.Empty),
)
@guarded
async def import_knowledge_proposals(request: Request, topic_id: str):
    path(topic_id)
    await body(request, m.Empty)
    return reply(
        m.KnowledgeImportResult,
        await knowledge_db(request, "import_current_relations", topic_id),
    )


@router.post(
    "/topics/{topic_id}/knowledge-proposals/{proposal_id}/review",
    response_model=m.KnowledgeReviewReceipt,
    openapi_extra=request_schema(m.KnowledgeReview),
)
@guarded
async def review_knowledge_proposal(request: Request, topic_id: str, proposal_id: str):
    path(topic_id, proposal_id)
    b = await body(request, m.KnowledgeReview)
    return reply(
        m.KnowledgeReviewReceipt,
        await knowledge_db(
            request,
            "review_proposal",
            topic_id,
            proposal_id,
            b.decision,
            b.expected_version,
            b.valid_from,
            b.valid_until,
        ),
    )


@router.get("/topics/{topic_id}/model-policy", response_model=m.Summary)
@guarded
async def policy(request: Request, topic_id: str):
    path(topic_id)
    await query(request)
    return reply(m.Summary, await db(request, "summary", topic_id))


@router.post("/topics/{topic_id}/model-policy", openapi_extra=request_schema(m.PolicyWrite))
@guarded
async def policy_write(request: Request, topic_id: str):
    path(topic_id)
    b = await body(request, m.PolicyWrite)
    config = request.app.state.settings
    verify_policy_profile(
        b.spec.model_dump(),
        SimpleNamespace(
            model_id=config.text_model_id, max_output_tokens=config.text_max_output_tokens
        ),
    )
    return reply(
        m.Summary,
        await db(
            request,
            "put_policy",
            topic_id,
            b.spec.model_dump(),
            b.expected_owner_version,
            b.expected_grant_version,
        ),
    )


@router.post("/topics/{topic_id}/model-policy/revoke", openapi_extra=request_schema(m.Revoke))
@guarded
async def revoke(request: Request, topic_id: str):
    path(topic_id)
    b = await body(request, m.Revoke)
    return reply(m.Summary, await db(request, "revoke", topic_id, b.expected_grant_version))


@router.get("/topics/{topic_id}/model-operations", response_model=m.Operations)
@guarded
async def operations(request: Request, topic_id: str):
    path(topic_id)
    q = await query(request, ("after",))
    return reply(m.Operations, await db(request, "operations", topic_id, q.get("after")))


@router.post(
    "/model-operations/{operation_id}/reconcile", openapi_extra=request_schema(m.Reconcile)
)
@guarded
async def reconcile(request: Request, operation_id: str):
    path(None, operation_id)
    b = await body(request, m.Reconcile)
    value = await db(
        request,
        "reconcile",
        operation_id,
        b.receipt_key,
        b.action,
        b.input_tokens,
        b.output_tokens,
        b.reason,
        b.actor,
    )
    return reply(m.Operation, value, "operation")
