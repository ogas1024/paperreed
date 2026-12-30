from __future__ import annotations

from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from paperreed.api.container import ServiceContainer
from paperreed.api.deps import get_container, require_actor
from paperreed.core.db import Actor
from paperreed.modules.translation.schemas import (
    SelectionTranslationDTO,
    TranslationArtifactDTO,
    TranslationExportFormat,
    TranslationStartRequest,
    TranslationStartResponse,
)

router = APIRouter(prefix="/api/v1")


@router.post(
    "/documents/{doc_id}/translation",
    response_model=TranslationStartResponse,
    status_code=202,
    tags=["translation"],
)
def start_translation(
    doc_id: UUID,
    body: TranslationStartRequest | None = None,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> TranslationStartResponse:
    req = body or TranslationStartRequest()
    return container.translation.start(actor, doc_id, req)


@router.get(
    "/documents/{doc_id}/translation",
    response_model=TranslationArtifactDTO,
    tags=["translation"],
)
def get_translation(
    doc_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> TranslationArtifactDTO:
    return container.translation.get_artifact(actor, doc_id)


@router.get("/documents/{doc_id}/translation/export", tags=["translation"])
def export_translation(
    doc_id: UUID,
    fmt: TranslationExportFormat = Query(default="md"),
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> Response:
    filename, media_type, content = container.translation.export_translation(actor, doc_id, fmt)
    encoded = quote(filename)
    return Response(
        content=content.encode("utf-8"),
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded}",
            "Cache-Control": "private, no-store",
        },
    )


@router.post(
    "/anchors/{anchor_id}/translate",
    response_model=SelectionTranslationDTO,
    tags=["translation"],
)
async def translate_selection(
    anchor_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> SelectionTranslationDTO:
    return await container.translation.translate_selection(actor, anchor_id)
