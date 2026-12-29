from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import TypeAdapter

from thesis.api.schemas import (
    ErrorResponse,
    HealthResponse,
    SetupStatusResponse,
    TurnEvent,
)
from thesis.core.config import Settings, get_settings
from thesis.core.storage import DomainError, new_id

APP_VERSION = "0.1.0"


def _attach_turn_event_schema(app: FastAPI) -> None:
    """Register SSE TurnEvent discriminated union into OpenAPI components."""
    original_openapi: Callable[[], dict[str, Any]] = app.openapi

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema
        schema: dict[str, Any] = original_openapi()
        components = cast(dict[str, Any], schema.setdefault("components", {}))
        schemas = cast(dict[str, Any], components.setdefault("schemas", {}))
        event_schema = TypeAdapter(TurnEvent).json_schema(
            ref_template="#/components/schemas/{model}"
        )
        defs = cast(dict[str, Any], event_schema.pop("$defs", {}))
        schemas.update(defs)
        schemas["TurnEvent"] = event_schema
        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    app = FastAPI(
        title="Academic Literature Reading Assistant API",
        version=APP_VERSION,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )

    @app.exception_handler(DomainError)
    async def handle_domain_error(_request: Request, exc: DomainError) -> JSONResponse:
        body = ErrorResponse(
            code=exc.code,
            message=exc.message,
            retryable=exc.retryable,
            request_id=str(new_id()),
        )
        return JSONResponse(status_code=exc.status_code, content=body.model_dump())

    @app.get("/api/v1/health", response_model=HealthResponse, tags=["ops"])
    async def health() -> HealthResponse:
        return HealthResponse(status="ok", version=APP_VERSION, database="not_checked")

    @app.get("/api/v1/setup/status", response_model=SetupStatusResponse, tags=["auth"])
    async def setup_status() -> SetupStatusResponse:
        return SetupStatusResponse(initialized=False)

    _attach_turn_event_schema(app)

    if cfg.static_dir and cfg.static_dir.is_dir():
        static_root = cfg.static_dir.resolve()
        assets_dir = static_root / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa_fallback(full_path: str) -> Any:
            if full_path.startswith("api/"):
                err = ErrorResponse(
                    code="NOT_FOUND",
                    message="API route not found",
                    retryable=False,
                    request_id=str(new_id()),
                )
                return JSONResponse(status_code=404, content=err.model_dump())
            index_file = Path(static_root / "index.html")
            return FileResponse(index_file)

    return app


app = create_app()
