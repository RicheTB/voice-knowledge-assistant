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
            app.state.started = False

    app = FastAPI(title="Voice Knowledge Assistant", version="0.9.0", lifespan=lifespan)
    app.state.settings = config
    app.state.started = False

    if config.api_imports_enabled:
        from vka_core.import_jobs import ImportRepository

        from vka_api.import_routes import router
        from vka_api.local_http import LocalHTTP, problem

        app.state.import_repository = ImportRepository(config.database_url.get_secret_value())
        app.include_router(router)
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
                "scope": "local_import_api_process"
                if config.api_imports_enabled
                else "offline_foundation",
                "product_ready": False,
                "dependencies": {
                    "database": "configured_unverified"
                    if config.api_imports_enabled
                    else "not_configured",
                    "redis": "not_configured",
                    "queue": "configured_unverified"
                    if config.api_imports_enabled
                    else "not_configured",
                    "models": "worker_managed" if config.api_imports_enabled else "not_configured",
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
        access_log=not settings.api_imports_enabled,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
