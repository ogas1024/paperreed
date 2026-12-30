from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal, cast

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import TypeAdapter

from paperreed.api.container import build_container
from paperreed.api.routers.anchoring import router as anchoring_router
from paperreed.api.routers.chat import router as chat_router
from paperreed.api.routers.identity import router as identity_router
from paperreed.api.routers.indexing import router as indexing_router
from paperreed.api.routers.library import router as library_router
from paperreed.api.routers.notes import router as notes_router
from paperreed.api.routers.parsing import router as parsing_router
from paperreed.api.routers.projects import router as projects_router
from paperreed.api.routers.tasks import router as tasks_router
from paperreed.api.routers.translation import router as translation_router
from paperreed.api.schemas import ErrorResponse, HealthResponse, TurnEvent
from paperreed.core.config import Settings, get_settings
from paperreed.core.logging import configure_logging
from paperreed.core.model_gateway import ModelGatewayProtocol
from paperreed.core.storage import DomainError, new_id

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


def create_app(
    settings: Settings | None = None,
    *,
    model_http_transport: httpx.AsyncBaseTransport | None = None,
    arxiv_http_transport: httpx.AsyncBaseTransport | None = None,
    l1_http_transport: httpx.AsyncBaseTransport | None = None,
    model_gateway: ModelGatewayProtocol | None = None,
    arxiv_throttle_seconds: float = 3.0,
    l1_poll_interval_sec: float = 2.0,
) -> FastAPI:
    configure_logging()
    cfg = settings or get_settings()
    container = build_container(
        cfg,
        model_http_transport=model_http_transport,
        arxiv_http_transport=arxiv_http_transport,
        l1_http_transport=l1_http_transport,
        model_gateway=model_gateway,
        arxiv_throttle_seconds=arxiv_throttle_seconds,
        l1_poll_interval_sec=l1_poll_interval_sec,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        try:
            yield
        finally:
            container.dispose()

    is_prod = cfg.app_env == "production"
    app = FastAPI(
        title="PaperReed API",
        version=APP_VERSION,
        docs_url=None if is_prod else "/api/docs",
        redoc_url=None,
        openapi_url=None if is_prod else "/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.container = container

    @app.exception_handler(DomainError)
    async def handle_domain_error(_request: Request, exc: DomainError) -> JSONResponse:
        body = ErrorResponse(
            code=exc.code,
            message=exc.message,
            retryable=exc.retryable,
            request_id=str(new_id()),
        )
        return JSONResponse(status_code=exc.status_code, content=body.model_dump())

    @app.middleware("http")
    async def maintenance_guard(request: Request, call_next: Callable[[Request], Any]) -> Any:
        if (
            request.method in ("POST", "PUT", "PATCH", "DELETE")
            and request.url.path.startswith("/api/v1/")
            and container.is_maintenance_read_only()
        ):
            err = ErrorResponse(
                code="MAINTENANCE",
                message="系统正处于只读维护模式（备份进行中），请稍后重试。",
                retryable=True,
                request_id=str(new_id()),
            )
            return JSONResponse(status_code=503, content=err.model_dump())
        return await call_next(request)

    @app.get("/api/v1/health", response_model=HealthResponse, tags=["ops"])
    def health() -> HealthResponse:
        db_ok = container.check_database()
        storage_ok = container.check_storage_writable()
        maint = container.is_maintenance_read_only() if db_ok else False
        counts = container.get_ops_task_counts() if db_ok else {}
        if not db_ok or not storage_ok:
            status: Literal["ok", "degraded", "maintenance"] = "degraded"
        elif maint:
            status = "maintenance"
        else:
            status = "ok"
        return HealthResponse(
            status=status,
            version=APP_VERSION,
            database="ok" if db_ok else "unavailable",
            maintenance_mode="read_only" if maint else "normal",
            storage_writable=storage_ok,
            tasks_queued=counts.get("queued", 0),
            tasks_running=counts.get("running", 0),
            tasks_failed=counts.get("failed", 0),
            tasks_blocked=counts.get("blocked", 0),
        )

    app.include_router(identity_router)
    app.include_router(library_router)
    app.include_router(parsing_router)
    app.include_router(indexing_router)
    app.include_router(anchoring_router)
    app.include_router(notes_router)
    app.include_router(projects_router)
    app.include_router(chat_router)
    app.include_router(tasks_router)
    app.include_router(translation_router)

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
