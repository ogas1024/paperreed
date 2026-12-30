from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query

from paperreed.api.container import ServiceContainer
from paperreed.api.deps import get_container, require_actor
from paperreed.core.db import Actor
from paperreed.modules.parsing.schemas import (
    BlockListResponse,
    ReparseRequest,
    ReparseResponse,
    RevisionListResponse,
)

router = APIRouter(prefix="/api/v1")


@router.get("/documents/{doc_id}/revisions", response_model=RevisionListResponse, tags=["parsing"])
def list_revisions(
    doc_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> RevisionListResponse:
    return container.parsing.list_revisions(actor, doc_id)


@router.post(
    "/documents/{doc_id}/reparse",
    response_model=ReparseResponse,
    status_code=202,
    tags=["parsing"],
)
def request_reparse(
    doc_id: UUID,
    body: ReparseRequest,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> ReparseResponse:
    return container.parsing.request_reparse(actor, doc_id, channel=body.channel)


@router.get("/documents/{doc_id}/blocks", response_model=BlockListResponse, tags=["parsing"])
def get_blocks(
    doc_id: UUID,
    revision: UUID | None = Query(default=None),
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> BlockListResponse:
    resp = container.parsing.get_blocks(actor, doc_id, revision_id=revision)
    return container.translation.overlay_blocks(actor, doc_id, resp)
