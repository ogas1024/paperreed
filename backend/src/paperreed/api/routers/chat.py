from __future__ import annotations

from collections.abc import AsyncIterator
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response
from fastapi.responses import StreamingResponse

from paperreed.api.container import ServiceContainer
from paperreed.api.deps import get_container, require_actor
from paperreed.core.db import Actor
from paperreed.modules.chat.schemas import (
    CitationLocateResponse,
    CreateSessionRequest,
    ScopeType,
    SessionDetailResponse,
    SessionDTO,
    SessionListResponse,
    SessionSearchResponse,
    TurnCreatedResponse,
    TurnCreateRequest,
    TurnEvidenceListResponse,
    UpdateSessionRequest,
)

router = APIRouter(prefix="/api/v1")


@router.get("/sessions", response_model=SessionListResponse, tags=["chat"])
def list_sessions(
    doc_id: UUID | None = Query(default=None),
    project_id: UUID | None = Query(default=None),
    scope_type: ScopeType | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> SessionListResponse:
    return container.chat.list_sessions(
        actor, doc_id=doc_id, project_id=project_id, scope_type=scope_type, limit=limit
    )


@router.get("/sessions/search", response_model=SessionSearchResponse, tags=["chat"])
def search_sessions(
    q: str = Query(..., min_length=1, max_length=200),
    limit: int = Query(default=30, ge=1, le=100),
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> SessionSearchResponse:
    return container.chat.search_sessions(actor, q=q, limit=limit)


@router.post("/sessions", response_model=SessionDTO, status_code=201, tags=["chat"])
def create_session(
    body: CreateSessionRequest,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> SessionDTO:
    return container.chat.create_session(actor, body)


@router.get("/sessions/{session_id}", response_model=SessionDetailResponse, tags=["chat"])
def get_session(
    session_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> SessionDetailResponse:
    return container.chat.get_session_detail(actor, session_id)


@router.patch("/sessions/{session_id}", response_model=SessionDTO, tags=["chat"])
def update_session(
    session_id: UUID,
    body: UpdateSessionRequest,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> SessionDTO:
    return container.chat.update_session(actor, session_id, body)


@router.post("/sessions/{session_id}/heartbeat", response_model=SessionDTO, tags=["chat"])
def heartbeat_session(
    session_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> SessionDTO:
    return container.chat.heartbeat_ephemeral(actor, session_id)


@router.post("/sessions/{session_id}/promote", response_model=SessionDTO, tags=["chat"])
def promote_session(
    session_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> SessionDTO:
    return container.chat.promote_ephemeral(actor, session_id)


@router.delete("/sessions/{session_id}", status_code=204, tags=["chat"])
def delete_session(
    session_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> Response:
    container.chat.delete_session(actor, session_id)
    return Response(status_code=204)


@router.get("/sessions/{session_id}/export", tags=["chat"])
def export_session(
    session_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> Response:
    filename, md = container.chat.export_markdown(actor, session_id)
    encoded = quote(filename)
    return Response(
        content=md.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded}",
            "Cache-Control": "private, no-store",
        },
    )


@router.post(
    "/sessions/{session_id}/turns",
    response_model=TurnCreatedResponse,
    status_code=201,
    tags=["chat"],
)
def create_turn(
    session_id: UUID,
    body: TurnCreateRequest,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> TurnCreatedResponse:
    return container.chat.create_turn(actor, session_id, body)


@router.get("/turns/{turn_id}/events", tags=["chat"])
async def stream_turn_events(
    turn_id: UUID,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> StreamingResponse:
    parsed_last_id: int | None = None
    if last_event_id is not None and last_event_id.strip().isdigit():
        parsed_last_id = int(last_event_id.strip())

    # Validate ownership synchronously before streaming headers
    container.chat.get_turn_evidence(actor, turn_id)

    async def event_generator() -> AsyncIterator[str]:
        async for ev in container.chat.stream_turn_events(
            actor, turn_id, last_event_id=parsed_last_id
        ):
            data = ev.model_dump_json()
            yield f"id: {ev.seq}\nevent: {ev.type}\ndata: {data}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "private, no-store, no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/turns/{turn_id}/stop", status_code=204, tags=["chat"])
def stop_turn(
    turn_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> Response:
    container.chat.stop_turn(actor, turn_id)
    return Response(status_code=204)


@router.get("/turns/{turn_id}/evidence", response_model=TurnEvidenceListResponse, tags=["chat"])
def get_turn_evidence(
    turn_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> TurnEvidenceListResponse:
    return container.chat.get_turn_evidence(actor, turn_id)


@router.get(
    "/turns/{turn_id}/citations/{ref_number}",
    response_model=CitationLocateResponse,
    tags=["chat"],
)
def locate_citation(
    turn_id: UUID,
    ref_number: int,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> CitationLocateResponse:
    return container.chat.locate_citation(actor, turn_id, ref_number)
