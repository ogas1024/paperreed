from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from paperreed.api.container import ServiceContainer
from paperreed.api.deps import get_container, require_actor
from paperreed.core.db import Actor
from paperreed.modules.tasks.schemas import TaskDTO, TaskListResponse, TaskStatus

router = APIRouter(prefix="/api/v1")


@router.get("/tasks", response_model=TaskListResponse, tags=["tasks"])
def list_tasks(
    doc_id: UUID | None = Query(default=None),
    status: TaskStatus | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> TaskListResponse:
    return container.tasks.list_tasks(actor, doc_id=doc_id, status=status, limit=limit)


@router.post("/tasks/{task_id}/retry", response_model=TaskDTO, tags=["tasks"])
def retry_task(
    task_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> TaskDTO:
    return container.tasks.retry_task(actor, task_id)


@router.post("/tasks/{task_id}/cancel", response_model=TaskDTO, tags=["tasks"])
def cancel_task(
    task_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> TaskDTO:
    return container.tasks.cancel_task(actor, task_id)


@router.get("/events", tags=["ops"])
async def user_events_sse(
    request: Request,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> StreamingResponse:
    async def event_stream() -> AsyncIterator[str]:
        last_fingerprint = ""
        seq = 0
        while True:
            if await request.is_disconnected():
                break
            if not container.identity.is_actor_epoch_current(actor):
                yield "event: session_revoked\ndata: {}\n\n"
                break
            tasks_resp = container.tasks.list_tasks(actor, limit=30)
            payload = [
                {
                    "id": str(t.id),
                    "kind": t.kind,
                    "doc_id": str(t.doc_id) if t.doc_id else None,
                    "status": t.status,
                    "progress_pct": t.progress_pct,
                    "error_code": t.error_code,
                }
                for t in tasks_resp.items
            ]
            fp = json.dumps(payload, sort_keys=True)
            if fp != last_fingerprint:
                last_fingerprint = fp
                seq += 1
                yield f"id: {seq}\nevent: tasks_snapshot\ndata: {fp}\n\n"
            else:
                yield ": keepalive\n\n"
            await asyncio.sleep(2.0)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
