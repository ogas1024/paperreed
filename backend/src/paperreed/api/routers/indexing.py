from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends

from paperreed.api.container import ServiceContainer
from paperreed.api.deps import get_container, require_actor
from paperreed.core.db import Actor
from paperreed.modules.indexing.schemas import (
    RebuildVectorsRequest,
    RebuildVectorsResponse,
    ReindexRequest,
    ReindexResponse,
)

router = APIRouter(prefix="/api/v1")


@router.post(
    "/documents/{doc_id}/reindex",
    response_model=ReindexResponse,
    status_code=202,
    tags=["indexing"],
)
def reindex_document(
    doc_id: UUID,
    body: ReindexRequest | None = None,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> ReindexResponse:
    req = body or ReindexRequest()
    return container.indexing.request_reindex_document(
        actor,
        doc_id,
        rebuild_chunks=req.rebuild_chunks,
        rebuild_vectors=req.rebuild_vectors,
    )


@router.post(
    "/indexing/rebuild-vectors",
    response_model=RebuildVectorsResponse,
    status_code=202,
    tags=["indexing"],
)
def rebuild_vectors(
    body: RebuildVectorsRequest | None = None,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> RebuildVectorsResponse:
    req = body or RebuildVectorsRequest()
    return container.indexing.request_rebuild_vectors(actor, doc_ids=req.doc_ids)
