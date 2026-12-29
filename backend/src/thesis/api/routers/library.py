from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID

import pymupdf as fitz  # type: ignore[import-untyped]
from fastapi import APIRouter, Depends, File, Header, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from thesis.api.container import ServiceContainer
from thesis.api.deps import get_container, parse_if_match_revision, require_actor
from thesis.core.db import Actor
from thesis.core.storage import DomainError
from thesis.modules.library.schemas import (
    ArxivCollectRequest,
    DocumentDTO,
    DocumentListResponse,
    DocumentStatusDTO,
    ImportBatchResponse,
    MetadataPatchRequest,
    ReadStatus,
    UploadSource,
)

router = APIRouter(prefix="/api/v1")

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_CHUNK_SIZE = 65536


def _iter_upload_file(upload: UploadFile) -> Iterator[bytes]:
    while True:
        chunk = upload.file.read(_CHUNK_SIZE)
        if not chunk:
            break
        yield chunk


def _iter_file_range(path: Path, start: int, end: int) -> Iterator[bytes]:
    remaining = end - start + 1
    with path.open("rb") as fh:
        fh.seek(start)
        while remaining > 0:
            chunk = fh.read(min(_CHUNK_SIZE, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


@router.post(
    "/imports/upload", response_model=ImportBatchResponse, status_code=201, tags=["imports"]
)
def upload_pdfs(
    files: list[UploadFile] = File(...),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> ImportBatchResponse:
    sources = [
        UploadSource(
            filename=f.filename or "upload.pdf",
            chunks=_iter_upload_file(f),
        )
        for f in files
    ]
    return container.ingestion.upload(actor, sources, idempotency_key=idempotency_key)


@router.post(
    "/imports/arxiv", response_model=ImportBatchResponse, status_code=201, tags=["imports"]
)
def collect_arxiv(
    body: ArxivCollectRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> ImportBatchResponse:
    return container.ingestion.collect_arxiv(actor, body.refs, idempotency_key=idempotency_key)


@router.get("/documents", response_model=DocumentListResponse, tags=["library"])
def list_documents(
    q: str | None = Query(default=None),
    read_status: ReadStatus | None = Query(default=None),
    is_starred: bool | None = Query(default=None),
    is_archived: bool = Query(default=False),
    trashed: bool = Query(default=False),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> DocumentListResponse:
    return container.library.list_documents(
        actor,
        q=q,
        read_status=read_status,
        is_starred=is_starred,
        is_archived=is_archived,
        trashed=trashed,
        cursor=cursor,
        limit=limit,
    )


@router.get("/documents/{doc_id}", response_model=DocumentDTO, tags=["library"])
def get_document(
    doc_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> DocumentDTO:
    return container.library.get_document(actor, doc_id)


@router.patch("/documents/{doc_id}", response_model=DocumentDTO, tags=["library"])
def update_document(
    doc_id: UUID,
    body: MetadataPatchRequest,
    actor: Actor = Depends(require_actor),
    if_match: int | None = Depends(parse_if_match_revision),
    container: ServiceContainer = Depends(get_container),
) -> DocumentDTO:
    return container.library.update_metadata(actor, doc_id, body, if_match=if_match)


@router.get("/documents/{doc_id}/status", response_model=DocumentStatusDTO, tags=["library"])
def get_document_status(
    doc_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> DocumentStatusDTO:
    return container.library.get_document_status(actor, doc_id)


@router.post("/documents/{doc_id}/pdf", response_model=DocumentDTO, tags=["library"])
def attach_document_pdf(
    doc_id: UUID,
    file: UploadFile = File(...),
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> DocumentDTO:
    src = UploadSource(filename=file.filename or "upload.pdf", chunks=_iter_upload_file(file))
    return container.ingestion.attach_pdf(actor, doc_id, src)


@router.get("/documents/{doc_id}/pdf", tags=["files"])
def stream_document_pdf(
    doc_id: UUID,
    request: Request,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> Response:
    pdf_path = container.library.resolve_pdf_path(actor, doc_id)
    file_size = pdf_path.stat().st_size
    base_headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }

    range_header = request.headers.get("range")
    if not range_header:
        return FileResponse(
            path=pdf_path,
            media_type="application/pdf",
            headers=base_headers,
        )

    match = _RANGE_RE.match(range_header.strip())
    if not match or file_size == 0:
        return Response(
            status_code=416,
            headers={**base_headers, "Content-Range": f"bytes */{file_size}"},
        )

    start_str, end_str = match.group(1), match.group(2)
    if not start_str and not end_str:
        return Response(
            status_code=416,
            headers={**base_headers, "Content-Range": f"bytes */{file_size}"},
        )

    if not start_str:
        suffix_len = int(end_str)
        if suffix_len <= 0:
            return Response(
                status_code=416,
                headers={**base_headers, "Content-Range": f"bytes */{file_size}"},
            )
        start = max(file_size - suffix_len, 0)
        end = file_size - 1
    else:
        start = int(start_str)
        end = int(end_str) if end_str else file_size - 1

    if start >= file_size or end < start:
        return Response(
            status_code=416,
            headers={**base_headers, "Content-Range": f"bytes */{file_size}"},
        )

    end = min(end, file_size - 1)
    content_length = end - start + 1
    headers = {
        **base_headers,
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Content-Length": str(content_length),
    }
    return StreamingResponse(
        _iter_file_range(pdf_path, start, end),
        status_code=206,
        media_type="application/pdf",
        headers=headers,
    )


@router.get("/documents/{doc_id}/assets/{asset_id}", tags=["files"])
def get_document_asset(
    doc_id: UUID,
    asset_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> FileResponse:
    asset_path = container.parsing.resolve_block_asset_path(actor, doc_id, asset_id)
    media_type = "image/webp" if asset_path.suffix.lower() == ".webp" else "image/png"
    return FileResponse(
        path=asset_path,
        media_type=media_type,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/documents/{doc_id}/pages/{page_no}/image", tags=["files"])
def get_document_page_image(
    doc_id: UUID,
    page_no: int,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> Response:
    if page_no < 1:
        raise DomainError("INVALID_PAGE", "page_no must be >= 1", status_code=400)
    pdf_path = container.library.resolve_pdf_path(actor, doc_id)
    try:
        doc: Any = fitz.open(str(pdf_path))
    except Exception:
        raise DomainError("CORRUPT_PDF", "Cannot render corrupt PDF", status_code=422) from None
    try:
        if page_no > len(doc):
            raise DomainError("NOT_FOUND", "Page out of range", status_code=404)
        page: Any = doc[page_no - 1]
        pix = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False)
        try:
            data = bytes(pix.tobytes("webp"))
            media = "image/webp"
        except Exception:
            data = bytes(pix.tobytes("png"))
            media = "image/png"
        return Response(
            content=data,
            media_type=media,
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )
    finally:
        doc.close()
