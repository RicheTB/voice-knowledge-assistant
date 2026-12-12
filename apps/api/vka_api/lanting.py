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
from vka_core.authorized_chat import AuthorizedChatRepository, AuthorizedChatService
from vka_core.chat_contracts import display_answer_text
from vka_core.chat_store import _identifier

from vka_api.main import create_app


def guild_answer(result):
    if result.get("status") == "insufficient_evidence":
        return "这点我还没查到可靠说法，先不乱猜。"
    text = display_answer_text(result)
    if result.get("status") != "answered" or "\n" in text or len(text) <= 64:
        return text
    # Preserve all facts and qualifiers. Avoid splitting decimals, URLs and quoted text.
    return re.sub(r"([。！？])(?=[^”’」』）])", r"\1\n\n", text)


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
        except Exception:
            return reply(503)
        return reply(
            200,
            dict(
                status="completed",
                request_id=str(q.request_id),
                conversation_id=str(q.conversation_id),
                answer=answer,
            ),
        )

    return app


class GuildRepository(AuthorizedChatRepository):
    @staticmethod
    def _memories(conn, owner, scope):
        # Only the current conversation may contribute personal context.
        return []


def factory():
    core = create_app()
    cfg = core.state.settings
    app = service(core, os.environ["LANTING_YANYUN_TOPIC_ID"], os.environ["ZHIXU_CHAT_TOKEN"])
    repo = GuildRepository(cfg.database_url.get_secret_value())
    repo.auto_research_enabled = False
    core.state.chat_repository = repo
    core.state.chat_service = AuthorizedChatService(
        repo, core.state.search_service, core.state.chat_service.runtime
    )
    return app
