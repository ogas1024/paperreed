from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response
from fastapi.responses import FileResponse

from paperreed.api.container import ServiceContainer
from paperreed.api.deps import get_container, require_actor
from paperreed.core.db import Actor
from paperreed.core.storage import DomainError
from paperreed.modules.anchoring.schemas import (
    AnchorCreateRequest,
    AnchorDTO,
    AnchorLocateResponse,
    AnnotationCreateRequest,
    AnnotationDTO,
    AnnotationListResponse,
    AnnotationUpdateRequest,
    LocateView,
)

router = APIRouter(prefix="/api/v1")


def _parse_int_if_match(raw: str | None) -> int | None:
    if raw is None or not raw.strip():
        return None
    cleaned = raw.strip().strip('"')
    try:
        return int(cleaned)
    except ValueError:
        raise DomainError("INVALID_IF_MATCH", "If-Match must be an integer revision", 400) from None


@router.post("/anchors", response_model=AnchorDTO, status_code=201, tags=["anchoring"])
def create_anchor(
    body: AnchorCreateRequest,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> AnchorDTO:
    return container.anchoring.create(actor, body)


@router.get("/anchors/{anchor_id}/locate", response_model=AnchorLocateResponse, tags=["anchoring"])
def locate_anchor(
    anchor_id: UUID,
    view: LocateView = Query(default="pdf"),
    revision: UUID | None = Query(default=None),
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> AnchorLocateResponse:
    return container.anchoring.locate(actor, anchor_id, view=view, revision_id=revision)


@router.get("/anchors/{anchor_id}/image", tags=["anchoring"])
def get_anchor_image(
    anchor_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> FileResponse:
    path = container.anchoring.resolve_anchor_image_path(actor, anchor_id)
    return FileResponse(
        path=path,
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


@router.get(
    "/documents/{doc_id}/annotations",
    response_model=AnnotationListResponse,
    tags=["annotations"],
)
def list_annotations(
    doc_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> AnnotationListResponse:
    return container.anchoring.list_annotations(actor, doc_id)


@router.post(
    "/documents/{doc_id}/annotations",
    response_model=AnnotationDTO,
    status_code=201,
    tags=["annotations"],
)
def create_annotation(
    doc_id: UUID,
    body: AnnotationCreateRequest,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> AnnotationDTO:
    return container.anchoring.create_annotation(actor, doc_id, body)


@router.patch(
    "/annotations/{annotation_id}",
    response_model=AnnotationDTO,
    tags=["annotations"],
)
def update_annotation(
    annotation_id: UUID,
    body: AnnotationUpdateRequest,
    if_match: str | None = Header(default=None, alias="If-Match"),
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> AnnotationDTO:
    return container.anchoring.update_annotation(
        actor,
        annotation_id,
        body,
        if_match=_parse_int_if_match(if_match),
    )


@router.delete(
    "/annotations/{annotation_id}",
    status_code=204,
    response_class=Response,
    tags=["annotations"],
)
def delete_annotation(
    annotation_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> Response:
    container.anchoring.delete_annotation(actor, annotation_id)
    return Response(status_code=204)
