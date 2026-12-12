"""Private single-topic service. Never mount the desktop application."""

import asyncio
import os
import re
from contextlib import asynccontextmanager
from secrets import compare_digest
from uuid import UUID, uuid5

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import UUID4, BaseModel, ConfigDict, Field
from vka_core.agent_runtime import AgentRuntime
from vka_core.authorized_chat import AuthorizedChatRepository, AuthorizedChatService
from vka_core.chat_contracts import display_answer_text
from vka_core.chat_store import _identifier

from vka_api.main import create_app


def guild_answer(result):
    if result.get("status") == "insufficient_evidence":
        return "这点我还没找到能核实的资料，暂时没法给你准话。"
    text = display_answer_text(result)
    if result.get("status") != "answered" or "\n" in text or len(text) <= 64:
        return text
    # Preserve all facts and qualifiers. Avoid splitting decimals, URLs and quoted text.
    return re.sub(r"([。！？])(?=[^”’」』）])", r"\1\n\n", text)


# A reviewed fragment identifies the subject, not the validity of an old rule.
# Captions travel with diagrams. A quotation may be historical or contradicted.
_DIAGRAMS = (
    (
        "gear-slots",
        "主副武器、环、佩通常合称左四件。头盔、胸甲、胫甲、腕甲为右四件",
        ("左四", "右四"),
    ),
    ("pawn-flow", "可收购的消耗品，在销金窟点「典当」换宝钱", ("销金窟", "典当", "宝钱")),
    (
        "sale-prices",
        "进「交易」选「出售道具」，点一种菜，先看销金窟朝奉的单价",
        ("交易", "出售道具", "收购"),
    ),
)
_OBSOLETE = re.compile(
    r"移除|失效|过时|无效|旧版|旧攻略|废止|已删|取消|下架|已改|停止|关闭|不再|不了|过期|作废"
)


# Broader, qualified or conflicting citations may still provide useful
# illustrations, but never get a plain caption.
_PLAIN_REFERENCES = frozenset(
    {
        "主副武器、环、佩通常合称左四件。头盔、胸甲、胫甲、腕甲为右四件。",
        "卖药、食物等可收购的消耗品，在销金窟点「典当」换宝钱。",
        "进「交易」选「出售道具」，点一种菜，先看销金窟朝奉的单价，再点下方的收购方。",
    }
)


def guild_illustration(result, question):
    """Return local art and a mandatory reference label, never provider markup."""
    status = result.get("status")
    if status not in ("answered", "partially_answered", "conflicting_evidence"):
        return {}
    if re.search(
        r"纯文[字本]|[只仅](?:要|用|看|发|需|给)?文字|(?:不要|不用|别|无需|勿)(?:配|发|附|给)?图",
        "".join(question.split()),
    ):
        return {}
    quotes = [c["quote"] for c in result.get("citations", ())]
    answer = result.get("answer", "")
    context = "\n".join([answer, *quotes])
    for kind, anchor, words in _DIAGRAMS:
        if not any(anchor in quote for quote in quotes):
            continue
        if not all(word in answer or word in question for word in words):
            continue
        if status == "conflicting_evidence":
            scope = "conflict"
        elif _OBSOLETE.search(context):
            scope = "historical"
        elif (
            status == "partially_answered"
            or len(quotes) != 1
            or quotes[0].strip() not in _PLAIN_REFERENCES
            or re.search(
                r"未|待确认|待核实|不|没|无法|可能|存疑|仅供参考|据说|似乎|历史",
                context,
            )
        ):
            scope = "unverified"
        else:
            scope = "reference"
        return {"diagram": kind, "diagram_scope": scope}
    return {}


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = Field(pattern="^[a-f0-9]{64}$")
    conversation_id: UUID4
    request_id: UUID4
    message: str = Field(min_length=1, max_length=2000)


def service(core, topic, token):
    cfg = core.state.settings
    owner = cfg.api_owner_id
    if (
        not cfg.api_chat_enabled
        or not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token)
        or compare_digest(token, cfg.api_token.get_secret_value())
    ):
        raise ValueError("invalid private service configuration")
    _identifier(topic)
    if core.state.chat_service.runtime is not None:
        core.state.chat_service.runtime.use_guild_style()

    @asynccontextmanager
    async def lifespan(app):
        async with core.router.lifespan_context(core):
            yield

    app = FastAPI(
        openapi_url=None, docs_url=None, redoc_url=None, redirect_slashes=False, lifespan=lifespan
    )

    def reply(code, data=None):
        return JSONResponse(
            data or {"error": "unavailable"},
            status_code=code,
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/v1/chat")
    async def chat(request: Request):
        auth = request.headers.getlist("authorization")
        if len(auth) != 1 or not compare_digest(auth[0].encode(), ("Bearer " + token).encode()):
            return reply(401)
        if (
            request.url.query
            or request.headers.get("content-type", "").split(";")[0] != "application/json"
        ):
            return reply(400)
        raw = bytearray()
        try:
            async for chunk in request.stream():
                if len(raw) + len(chunk) > 16384:
                    return reply(413)
                raw.extend(chunk)
            q = Question.model_validate_json(raw)
            if not q.message.strip():
                return reply(400)
        except ValueError:
            return reply(400)
        cid = str(
            uuid5(
                UUID("096ac378-27a8-44e6-b040-7693b9b946d8"),
                f"{topic}:{q.user_id}:{q.conversation_id}",
            )
        )
        key = "lanting:" + str(uuid5(UUID(cid), str(q.request_id)))
        try:
            await asyncio.to_thread(
                core.state.chat_repository.create_conversation, owner, topic, cid, "兰亭问道"
            )
            row = await core.state.chat_service.answer(owner, topic, cid, key, q.message.strip())
            if (
                row["topic_id"] != topic
                or str(row["conversation_id"]) != cid
                or row["state"] != "succeeded"
            ):
                return reply(503)
            answer = guild_answer(row["result"])
            if not isinstance(answer, str) or not answer.strip() or len(answer) > 16000:
                return reply(503)
            illustration = guild_illustration(row["result"], q.message)
        except Exception:
            return reply(503)
        return reply(
            200,
            dict(
                status="completed",
                request_id=str(q.request_id),
                conversation_id=str(q.conversation_id),
                answer=answer,
                **illustration,
            ),
        )

    return app


class GuildRepository(AuthorizedChatRepository):
    @staticmethod
    def _memories(conn, owner, scope):
        # Only the current conversation may contribute personal context.
        return []


def private_service(core, topic, token):
    """Keep the private site on the same metered provider path as the application."""
    cfg = core.state.settings
    runtime = core.state.chat_service.runtime
    if not isinstance(runtime, AgentRuntime) or runtime.model_id != cfg.text_model_id:
        raise ValueError("a configured DeepSeek runtime is required")
    repo = GuildRepository(cfg.database_url.get_secret_value())
    repo.auto_research_enabled = False
    core.state.chat_repository = repo
    core.state.chat_service = AuthorizedChatService(repo, core.state.search_service, runtime)
    return service(core, topic, token)


def factory():
    return private_service(
        create_app(), os.environ["LANTING_YANYUN_TOPIC_ID"], os.environ["ZHIXU_CHAT_TOKEN"]
    )
