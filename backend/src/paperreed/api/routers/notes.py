from __future__ import annotations

from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response

from paperreed.api.container import ServiceContainer
from paperreed.api.deps import get_container, require_actor
from paperreed.core.db import Actor
from paperreed.core.storage import DomainError
from paperreed.modules.notes.schemas import (
    DocumentSummaryDTO,
    NoteContentDTO,
    NoteCreateRequest,
    NoteListResponse,
    NoteProposalApplyResponse,
    NoteProposalDTO,
    NoteRenameRequest,
    NoteSummaryDTO,
    NoteWriteRequest,
    SummaryRegenerateRequest,
    SummaryRegenerateResponse,
    SummaryUpdateRequest,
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


# --- AI Summary (DOC-002) ---


@router.get("/documents/{doc_id}/summary", response_model=DocumentSummaryDTO, tags=["summary"])
def get_summary(
    doc_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> DocumentSummaryDTO:
    return container.summary.get_summary(actor, doc_id)


@router.put("/documents/{doc_id}/summary", response_model=DocumentSummaryDTO, tags=["summary"])
def update_summary(
    doc_id: UUID,
    body: SummaryUpdateRequest,
    if_match: str | None = Header(default=None, alias="If-Match"),
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> DocumentSummaryDTO:
    return container.summary.update_summary(
        actor,
        doc_id,
        body,
        if_match=_parse_int_if_match(if_match),
    )


@router.post(
    "/documents/{doc_id}/summary/regenerate",
    response_model=SummaryRegenerateResponse,
    status_code=202,
    tags=["summary"],
)
def regenerate_summary(
    doc_id: UUID,
    body: SummaryRegenerateRequest,
    if_match: str | None = Header(default=None, alias="If-Match"),
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> SummaryRegenerateResponse:
    return container.summary.regenerate(
        actor,
        doc_id,
        body,
        if_match=_parse_int_if_match(if_match),
    )


@router.get("/documents/{doc_id}/summary/export", tags=["summary"])
def export_summary(
    doc_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> Response:
    fname, md = container.summary.export_markdown(actor, doc_id)
    disp = f"attachment; filename*=UTF-8''{quote(fname)}"
    return Response(
        content=md.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": disp, "Cache-Control": "no-store"},
    )


# --- Markdown Notes (NTE-001) ---


@router.get("/notes", response_model=NoteListResponse, tags=["notes"])
def list_notes(
    doc_id: UUID | None = Query(default=None),
    project_id: UUID | None = Query(default=None),
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> NoteListResponse:
    return container.notes.list_notes(actor, doc_id=doc_id, project_id=project_id)


@router.post("/notes", response_model=NoteContentDTO, status_code=201, tags=["notes"])
def create_note(
    body: NoteCreateRequest,
    response: Response,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> NoteContentDTO:
    dto = container.notes.create_note(actor, body)
    response.headers["ETag"] = f'"{dto.etag}"'
    return dto


@router.get("/notes/{note_id}", response_model=NoteContentDTO, tags=["notes"])
def get_note(
    note_id: UUID,
    response: Response,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> NoteContentDTO:
    dto = container.notes.read(actor, note_id)
    response.headers["ETag"] = f'"{dto.etag}"'
    return dto


@router.put("/notes/{note_id}", response_model=NoteContentDTO, tags=["notes"])
def write_note(
    note_id: UUID,
    body: NoteWriteRequest,
    response: Response,
    if_match: str = Header(..., alias="If-Match"),
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> NoteContentDTO:
    dto = container.notes.write(actor, note_id, body, if_match=if_match)
    response.headers["ETag"] = f'"{dto.etag}"'
    return dto


@router.patch("/notes/{note_id}", response_model=NoteSummaryDTO, tags=["notes"])
def rename_note(
    note_id: UUID,
    body: NoteRenameRequest,
    if_match: str | None = Header(default=None, alias="If-Match"),
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> NoteSummaryDTO:
    return container.notes.rename(actor, note_id, body, if_match=if_match)


@router.delete(
    "/notes/{note_id}",
    status_code=204,
    response_class=Response,
    tags=["notes"],
)
def delete_note(
    note_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> Response:
    container.notes.delete(actor, note_id)
    return Response(status_code=204)


@router.get("/notes/{note_id}/export", tags=["notes"])
def export_note(
    note_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> Response:
    fname, body = container.notes.export_markdown(actor, note_id)
    disp = f"attachment; filename*=UTF-8''{quote(fname)}"
    return Response(
        content=body.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": disp, "Cache-Control": "no-store"},
    )


# --- Note Proposals (NTE-001 / V11②) ---


@router.post(
    "/note-proposals/{proposal_id}/apply",
    response_model=NoteProposalApplyResponse,
    tags=["notes"],
)
def apply_note_proposal(
    proposal_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> NoteProposalApplyResponse:
    return container.notes.apply_proposal(actor, proposal_id)


@router.post(
    "/note-proposals/{proposal_id}/reject",
    response_model=NoteProposalDTO,
    tags=["notes"],
)
def reject_note_proposal(
    proposal_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> NoteProposalDTO:
    return container.notes.reject_proposal(actor, proposal_id)
