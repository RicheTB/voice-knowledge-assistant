"""Offline API foundation; no database, provider or queue is contacted."""

import sys
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import ValidationError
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

    app = FastAPI(title="Voice Knowledge Assistant", version="0.2.0", lifespan=lifespan)
    app.state.settings = config
    app.state.started = False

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
                "scope": "offline_foundation",
                "product_ready": False,
                "dependencies": {
                    "database": "not_configured",
                    "redis": "not_configured",
                    "queue": "not_configured",
                    "models": "not_configured",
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
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
