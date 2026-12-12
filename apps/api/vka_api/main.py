"""Offline by default; explicitly enabled local import API uses the durable queue."""

import sys
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException
from vka_core.config import Settings, load_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings if settings is not None else load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.started = True
        try:
            yield
        finally:
            if config.api_chat_enabled and app.state.chat_service.runtime is not None:
                await app.state.chat_service.runtime.close()
            if config.api_search_enabled:
                app.state.search_service.close()
            app.state.started = False

    app = FastAPI(title="Voice Knowledge Assistant", version="0.38.0", lifespan=lifespan)
    app.state.settings = config
    app.state.started = False

    if config.api_imports_enabled:
        from vka_core.import_jobs import ImportRepository

        from vka_api.import_routes import router

        app.state.import_repository = ImportRepository(config.database_url.get_secret_value())
        app.include_router(router)

    if config.api_sources_enabled:
        from vka_core.research import ResearchRepository
        from vka_core.source_jobs import SourceRepository

        from vka_api.research_routes import router as research_router
        from vka_api.source_routes import router as source_router

        app.state.source_repository = SourceRepository(config.database_url.get_secret_value())
        app.state.research_repository = ResearchRepository(config.database_url.get_secret_value())
        import os

        from vka_api.discovery import install

        key = os.environ.pop("VKA_SESSION_DISCOVERY_KEY", None)
        limit = os.environ.pop("VKA_SESSION_DISCOVERY_LIMIT", "")
        install(app, key, int(limit) if limit in {str(i) for i in range(1, 11)} else 0)
        app.include_router(source_router)
        app.include_router(research_router)

    if config.api_search_enabled:
        from vka_core.index_lifecycle import IndexRepository
        from vka_core.local_search import SearchService

        from vka_api.search_routes import router as search_router

        cache = None
        if config.search_cache_enabled:
            from vka_core.candidate_cache import CandidateCache

            cache = CandidateCache(
                config.search_cache_socket,
                config.api_token.get_secret_value(),
                ttl_seconds=config.search_cache_ttl_seconds,
                timeout_seconds=config.search_cache_timeout_seconds,
                maxmemory_bytes=config.search_cache_maxmemory_bytes,
            )
        app.state.search_service = SearchService(
            IndexRepository(config.database_url.get_secret_value()),
            config.search_model_root,
            config.search_assets,
            mode=config.search_retrieval_mode,
            cache=cache,
        )
        app.include_router(search_router)

    if config.api_workspace_enabled:
        from vka_core.privacy import PrivacyRepository
        from vka_core.workspace import WorkspaceRepository

        from vka_api.privacy_routes import router as privacy_router
        from vka_api.web_routes import router as web_router
        from vka_api.workspace_routes import router as workspace_router

        app.state.workspace_repository = WorkspaceRepository(config.database_url.get_secret_value())
        app.state.privacy_repository = PrivacyRepository(config.database_url.get_secret_value())
        app.include_router(privacy_router)
        app.include_router(workspace_router)
        app.include_router(web_router)

    if config.api_chat_enabled:
        from vka_core.agent_runtime import AgentRuntime
        from vka_core.authorized_chat import AuthorizedChatRepository, AuthorizedChatService
        from vka_core.chat_stream import ChatStreamRepository
        from vka_core.knowledge import KnowledgeProposalRepository

        from vka_api.chat_routes import router as chat_router

        dsn = config.database_url.get_secret_value()
        runtime = None
        if config.text_api_key is not None:
            runtime = AgentRuntime(
                model_id=config.text_model_id,
                base_url=config.text_base_url,
                api_key=config.text_api_key.get_secret_value(),
                timeout_seconds=config.text_timeout_seconds,
                max_output_tokens=config.text_max_output_tokens,
            )
        app.state.chat_repository = AuthorizedChatRepository(dsn)
        app.state.knowledge_repository = KnowledgeProposalRepository(dsn)
        app.state.chat_repository.auto_research_enabled = config.api_sources_enabled
        app.state.chat_streams = ChatStreamRepository(
            dsn, result_guard=app.state.chat_repository._finish_guard
        )
        app.state.chat_service = AuthorizedChatService(
            app.state.chat_repository, app.state.search_service, runtime
        )
        app.include_router(chat_router)

    if config.api_imports_enabled or config.api_search_enabled:
        from vka_api.local_http import LocalHTTP, problem

        app.add_middleware(LocalHTTP, config=config)

        @app.exception_handler(RequestValidationError)
        async def invalid_request(request, exc):
            return problem(422, "invalid_request")

        @app.exception_handler(HTTPException)
        async def http_error(request, exc):
            codes = {404: "not_found", 405: "method_not_allowed"}
            response = problem(exc.status_code, codes.get(exc.status_code, "request_failed"))
            if exc.status_code == 405:
                for key, value in (exc.headers or {}).items():
                    if key.lower() == "allow":
                        response.headers["Allow"] = value
            return response

        original_openapi = app.openapi

        def local_openapi():
            schema = original_openapi()
            schema.setdefault("components", {}).setdefault("securitySchemes", {})["LocalBearer"] = {
                "type": "http",
                "scheme": "bearer",
                "description": "Explicitly configured single-user loopback token",
            }
            for path, methods in schema["paths"].items():
                if path.startswith("/v1/"):
                    for operation in methods.values():
                        operation["security"] = [{"LocalBearer": []}]
            return schema

        app.openapi = local_openapi

    @app.get("/health/live", tags=["health"])
    async def live() -> dict[str, str]:
        return {"status": "alive", "service": "api"}

    @app.get("/health/ready", tags=["health"])
    async def ready() -> JSONResponse:
        # This endpoint only gates this offline skeleton, never product readiness.
        return JSONResponse(
            status_code=200 if app.state.started else 503,
            content={
                "status": "ready" if app.state.started else "not_ready",
                "scope": "local_knowledge_api_process"
                if config.api_search_enabled
                else "local_import_api_process"
                if config.api_imports_enabled
                else "offline_foundation",
                "product_ready": False,
                "dependencies": {
                    "database": "configured_unverified"
                    if config.api_imports_enabled or config.api_search_enabled
                    else "not_configured",
                    "redis": "configured_unverified"
                    if config.search_cache_enabled
                    else "not_configured",
                    "queue": "configured_unverified"
                    if config.api_imports_enabled
                    else "not_configured",
                    "models": "local_query_configured_unverified"
                    if config.api_search_enabled
                    else "worker_managed"
                    if config.api_imports_enabled
                    else "not_configured",
                },
            },
        )

    return app


def main() -> int:
    try:
        settings = load_settings()
    except (ValidationError, OSError, ValueError):
        # Pydantic .errors() and exception repr may include secrets from invalid .env values.
        print("Invalid configuration. Check VKA_ settings and .env.", file=sys.stderr)
        return 2
    uvicorn.run(
        create_app(settings),
        host=settings.api_host,
        port=settings.api_port,
        log_level=settings.log_level.lower(),
        proxy_headers=False,
        access_log=not (settings.api_imports_enabled or settings.api_search_enabled),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
