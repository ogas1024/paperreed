from __future__ import annotations

import hashlib
import hmac
import shutil
from datetime import datetime
from pathlib import Path
from typing import Literal, cast
from uuid import UUID

import httpx
from sqlalchemy.orm import Session, sessionmaker

from paperreed.core.config import Settings
from paperreed.core.db import Actor, TenantSession, open_tenant_session
from paperreed.core.naming import canonicalize_arxiv_id, generate_citation_key, make_document_slug
from paperreed.core.storage import DomainError, TenantStorage, new_id, utc_now
from paperreed.modules.identity.service import IdentityService
from paperreed.modules.library.arxiv import ArxivClient
from paperreed.modules.library.citations import export_citations_text
from paperreed.modules.library.models import DocumentModel, FolderModel, ImportItemModel, TagModel
from paperreed.modules.library.pdf_meta import extract_fast_pdf_metadata
from paperreed.modules.library.repo import LibraryRepo
from paperreed.modules.library.schemas import (
    CitationExportRequest,
    CitationExportResponse,
    DeleteImpactResponse,
    DocType,
    DocumentDTO,
    DocumentFileInfo,
    DocumentLinkDTO,
    DocumentListResponse,
    DocumentStatusDTO,
    FolderCreateRequest,
    FolderDTO,
    FolderListResponse,
    FolderMoveRequest,
    FolderUpdateRequest,
    ImportBatchResponse,
    ImportOutcome,
    ImportReceiptDTO,
    IndexStatusDTO,
    LibrarySearchScope,
    LifecycleOp,
    MetadataPatchRequest,
    PurgeDocumentResponse,
    ReadStatus,
    TagCreateRequest,
    TagDTO,
    TagListResponse,
    UploadSource,
)
from paperreed.modules.tasks.schemas import DocumentStatusProjection
from paperreed.modules.tasks.service import TaskService

_PROTECTED_META_FIELDS = frozenset(
    {
        "title",
        "title_zh",
        "authors",
        "year",
        "venue",
        "ccf_rank",
        "doi",
        "arxiv_id",
        "citation_key",
        "doc_type",
        "abstract",
        "quick_note",
        "links",
    }
)


def _pdf_url(doc: DocumentModel) -> str | None:
    if doc.pdf_rel_path is None:
        return None
    return f"/api/v1/documents/{doc.id}/pdf"


def _to_document_dto(
    doc: DocumentModel,
    *,
    folder_ids: list[UUID] | None = None,
    tag_ids: list[UUID] | None = None,
) -> DocumentDTO:
    links = [DocumentLinkDTO.model_validate(item) for item in (doc.links_json or [])]
    return DocumentDTO(
        id=doc.id,
        storage_slug=doc.storage_slug,
        source_type=cast(Literal["upload", "arxiv"], doc.source_type),
        file_size_bytes=doc.file_size_bytes,
        page_count=doc.page_count,
        arxiv_id=doc.arxiv_id,
        doi=doc.doi,
        citation_key=doc.citation_key,
        doc_type=cast(DocType, doc.doc_type),
        title=doc.title,
        title_zh=doc.title_zh,
        authors=list(doc.authors_json or []),
        year=doc.year,
        venue=doc.venue,
        ccf_rank=doc.ccf_rank,
        abstract=doc.abstract,
        ai_brief_zh=doc.ai_brief_zh,
        quick_note=doc.quick_note,
        links=links,
        user_edited_fields=list(doc.user_edited_fields or []),
        read_status=cast(ReadStatus, doc.read_status),
        is_starred=doc.is_starred,
        is_archived=doc.is_archived,
        trashed_at=doc.trashed_at,
        active_revision_id=doc.active_revision_id,
        file_status=doc.file_status,
        parse_status=doc.parse_status,
        bm25_status=doc.bm25_status,
        vector_status=doc.vector_status,
        summary_status=doc.summary_status,
        translation_status=doc.translation_status,
        index_status=IndexStatusDTO(
            bm25_ready=doc.bm25_status == "ready",
            vector_ready=doc.vector_status == "ready",
        ),
        status_detail=dict(doc.status_detail_json or {}),
        pdf_url=_pdf_url(doc),
        folder_ids=list(folder_ids or []),
        tag_ids=list(tag_ids or []),
        revision=doc.revision,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


class IngestionService:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        settings: Settings,
        storage: TenantStorage,
        identity_service: IdentityService,
        task_service: TaskService,
        arxiv_transport: httpx.AsyncBaseTransport | None = None,
        arxiv_throttle_seconds: float = 3.0,
    ) -> None:
        self._factory = session_factory
        self._settings = settings
        self._storage = storage
        self._identity = identity_service
        self._tasks = task_service
        self._repo = LibraryRepo()
        self._arxiv = ArxivClient(
            transport=arxiv_transport,
            throttle_seconds=arxiv_throttle_seconds,
        )

    def upload(
        self,
        actor: Actor,
        files: list[UploadSource],
        *,
        idempotency_key: str | None = None,
    ) -> ImportBatchResponse:
        if not files:
            raise DomainError("EMPTY_UPLOAD", "At least one PDF file is required", status_code=400)
        storage_dir = self._identity.get_user_storage_dir(actor.user_id)
        self._storage.ensure_user_root(storage_dir)

        batch_id = new_id()
        key_prefix = idempotency_key.strip() if idempotency_key else str(batch_id)
        receipts: list[ImportReceiptDTO] = []

        for idx, src in enumerate(files):
            req_key = f"{key_prefix}:{idx}"
            receipt = self._upload_single(
                actor=actor,
                storage_dir=storage_dir,
                batch_id=batch_id,
                req_key=req_key,
                src=src,
            )
            receipts.append(receipt)

        return ImportBatchResponse(batch_id=batch_id, items=receipts)

    def _upload_single(
        self,
        *,
        actor: Actor,
        storage_dir: str,
        batch_id: UUID,
        req_key: str,
        src: UploadSource,
    ) -> ImportReceiptDTO:
        now = utc_now()
        # Check idempotency first
        with open_tenant_session(self._factory, actor) as ts:
            existing_item = self._repo.get_import_item_by_request_key(ts, req_key)
            if existing_item is not None:
                doc = (
                    self._repo.get_document(ts, existing_item.doc_id)
                    if existing_item.doc_id
                    else None
                )
                return ImportReceiptDTO(
                    id=existing_item.id,
                    batch_id=existing_item.batch_id,
                    source_kind="upload",
                    source_ref=existing_item.source_ref,
                    doc_id=existing_item.doc_id,
                    title=doc.title if doc else None,
                    pdf_url=_pdf_url(doc) if doc else None,
                    outcome=cast(ImportOutcome, existing_item.outcome),
                    error_code=existing_item.error_code,
                )

        # Stage PDF to disk, validate %PDF- header and size
        try:
            staged = self._storage.stage_pdf_stream(
                storage_dir,
                src.chunks,
                max_bytes=self._settings.max_upload_bytes,
            )
        except DomainError as exc:
            with open_tenant_session(self._factory, actor) as ts:
                item = self._repo.insert_import_item(
                    ts,
                    ImportItemModel(
                        id=new_id(),
                        user_id=actor.user_id,
                        batch_id=batch_id,
                        request_key=req_key,
                        source_kind="upload",
                        source_ref=src.filename,
                        doc_id=None,
                        outcome="failed",
                        error_code=exc.code,
                        created_at=now,
                    ),
                )
                return ImportReceiptDTO(
                    id=item.id,
                    batch_id=batch_id,
                    source_kind="upload",
                    source_ref=src.filename,
                    doc_id=None,
                    title=None,
                    pdf_url=None,
                    outcome="failed",
                    error_code=exc.code,
                )

        try:
            # Check duplicate by (user_id, file_sha256)
            with open_tenant_session(self._factory, actor) as ts:
                dup = self._repo.find_by_sha256(ts, staged.sha256)
                if dup is not None:
                    staged.temp_path.unlink(missing_ok=True)
                    item = self._repo.insert_import_item(
                        ts,
                        ImportItemModel(
                            id=new_id(),
                            user_id=actor.user_id,
                            batch_id=batch_id,
                            request_key=req_key,
                            source_kind="upload",
                            source_ref=src.filename,
                            doc_id=dup.id,
                            outcome="duplicate",
                            error_code=None,
                            created_at=now,
                        ),
                    )
                    return ImportReceiptDTO(
                        id=item.id,
                        batch_id=batch_id,
                        source_kind="upload",
                        source_ref=src.filename,
                        doc_id=dup.id,
                        title=dup.title,
                        pdf_url=_pdf_url(dup),
                        outcome="duplicate",
                        error_code=None,
                    )

            # Fast (<200ms) metadata extraction before committing file
            fast_meta = extract_fast_pdf_metadata(staged.temp_path, fallback_filename=src.filename)
            doc_id = new_id()
            slug = make_document_slug(fast_meta.year, fast_meta.title, doc_id)
            pdf_rel = f"papers/{slug}/original.pdf"
            self._storage.commit_staged_file(staged.temp_path, storage_dir, pdf_rel)

            file_status = "corrupt" if fast_meta.corrupt else "file_saved"
            parse_status = "failed" if fast_meta.corrupt else "pending"

            with open_tenant_session(self._factory, actor) as ts:
                existing_keys = self._repo.list_citation_keys(ts)
                ckey = generate_citation_key(
                    authors=fast_meta.authors,
                    year=fast_meta.year,
                    title=fast_meta.title,
                    existing_keys=existing_keys,
                    doc_id=doc_id,
                )
                doc = DocumentModel(
                    id=doc_id,
                    user_id=actor.user_id,
                    storage_slug=slug,
                    source_type="upload",
                    file_sha256=staged.sha256,
                    pdf_rel_path=pdf_rel,
                    file_size_bytes=staged.size_bytes,
                    page_count=fast_meta.page_count,
                    citation_key=ckey,
                    doc_type="paper",
                    title=fast_meta.title,
                    authors_json=fast_meta.authors,
                    year=fast_meta.year,
                    links_json=[],
                    user_edited_fields=[],
                    read_status="unread",
                    is_starred=False,
                    last_read_state_json={},
                    is_archived=False,
                    lifecycle="active",
                    file_status=file_status,
                    parse_status=parse_status,
                    bm25_status="pending",
                    vector_status="idle",
                    summary_status="idle",
                    translation_status="idle",
                    status_detail_json={"corrupt_pdf": True} if fast_meta.corrupt else {},
                    revision=1,
                    created_at=now,
                    updated_at=now,
                )
                self._repo.insert_document(ts, doc)
                item = self._repo.insert_import_item(
                    ts,
                    ImportItemModel(
                        id=new_id(),
                        user_id=actor.user_id,
                        batch_id=batch_id,
                        request_key=req_key,
                        source_kind="upload",
                        source_ref=src.filename,
                        doc_id=doc.id,
                        outcome="created",
                        error_code="CORRUPT_PDF" if fast_meta.corrupt else None,
                        created_at=now,
                    ),
                )
                if not fast_meta.corrupt:
                    self._tasks.enqueue_in_tx(
                        ts,
                        kind="parse_l0",
                        doc_id=doc.id,
                        dedupe_key=f"parse_l0:{doc.id}:{staged.sha256.hex()}",
                        priority=10,
                    )
                    self._enqueue_auto_l1_in_tx(
                        ts, actor=actor, doc_id=doc.id, sha_hex=staged.sha256.hex()
                    )
                return ImportReceiptDTO(
                    id=item.id,
                    batch_id=batch_id,
                    source_kind="upload",
                    source_ref=src.filename,
                    doc_id=doc.id,
                    title=doc.title,
                    pdf_url=_pdf_url(doc),
                    outcome="created",
                    error_code=item.error_code,
                )
        except Exception:
            staged.temp_path.unlink(missing_ok=True)
            raise

    def collect_arxiv(
        self,
        actor: Actor,
        refs: list[str],
        *,
        idempotency_key: str | None = None,
    ) -> ImportBatchResponse:
        batch_id = new_id()
        key_prefix = idempotency_key.strip() if idempotency_key else str(batch_id)
        now = utc_now()
        receipts: list[ImportReceiptDTO] = []

        with open_tenant_session(self._factory, actor) as ts:
            existing_keys = self._repo.list_citation_keys(ts)
            for idx, raw_ref in enumerate(refs):
                req_key = f"{key_prefix}:{idx}"
                existing_item = self._repo.get_import_item_by_request_key(ts, req_key)
                if existing_item is not None:
                    doc = (
                        self._repo.get_document(ts, existing_item.doc_id)
                        if existing_item.doc_id
                        else None
                    )
                    receipts.append(
                        ImportReceiptDTO(
                            id=existing_item.id,
                            batch_id=existing_item.batch_id,
                            source_kind="arxiv",
                            source_ref=existing_item.source_ref,
                            doc_id=existing_item.doc_id,
                            title=doc.title if doc else None,
                            pdf_url=_pdf_url(doc) if doc else None,
                            outcome=cast(ImportOutcome, existing_item.outcome),
                            error_code=existing_item.error_code,
                        )
                    )
                    continue

                try:
                    arxiv_id = canonicalize_arxiv_id(raw_ref)
                except DomainError as exc:
                    item = self._repo.insert_import_item(
                        ts,
                        ImportItemModel(
                            id=new_id(),
                            user_id=actor.user_id,
                            batch_id=batch_id,
                            request_key=req_key,
                            source_kind="arxiv",
                            source_ref=raw_ref.strip()[:200],
                            doc_id=None,
                            outcome="failed",
                            error_code=exc.code,
                            created_at=now,
                        ),
                    )
                    receipts.append(
                        ImportReceiptDTO(
                            id=item.id,
                            batch_id=batch_id,
                            source_kind="arxiv",
                            source_ref=item.source_ref,
                            doc_id=None,
                            title=None,
                            pdf_url=None,
                            outcome="failed",
                            error_code=exc.code,
                        )
                    )
                    continue

                dup = self._repo.find_by_arxiv_id(ts, arxiv_id)
                if dup is not None:
                    item = self._repo.insert_import_item(
                        ts,
                        ImportItemModel(
                            id=new_id(),
                            user_id=actor.user_id,
                            batch_id=batch_id,
                            request_key=req_key,
                            source_kind="arxiv",
                            source_ref=arxiv_id,
                            doc_id=dup.id,
                            outcome="duplicate",
                            error_code=None,
                            created_at=now,
                        ),
                    )
                    receipts.append(
                        ImportReceiptDTO(
                            id=item.id,
                            batch_id=batch_id,
                            source_kind="arxiv",
                            source_ref=arxiv_id,
                            doc_id=dup.id,
                            title=dup.title,
                            pdf_url=_pdf_url(dup),
                            outcome="duplicate",
                            error_code=None,
                        )
                    )
                    continue

                doc_id = new_id()
                placeholder_title = f"arXiv:{arxiv_id}"
                slug = make_document_slug(None, f"arxiv-{arxiv_id}", doc_id)
                ckey = generate_citation_key(
                    authors=[],
                    year=None,
                    title=f"arxiv {arxiv_id}",
                    existing_keys=existing_keys,
                    doc_id=doc_id,
                )
                existing_keys.add(ckey)

                doc = DocumentModel(
                    id=doc_id,
                    user_id=actor.user_id,
                    storage_slug=slug,
                    source_type="arxiv",
                    arxiv_id=arxiv_id,
                    citation_key=ckey,
                    doc_type="preprint",
                    title=placeholder_title,
                    authors_json=[],
                    links_json=[],
                    user_edited_fields=[],
                    read_status="unread",
                    is_starred=False,
                    last_read_state_json={},
                    is_archived=False,
                    lifecycle="active",
                    file_status="pending",
                    parse_status="pending",
                    bm25_status="pending",
                    vector_status="idle",
                    summary_status="idle",
                    translation_status="idle",
                    status_detail_json={},
                    revision=1,
                    created_at=now,
                    updated_at=now,
                )
                self._repo.insert_document(ts, doc)
                item = self._repo.insert_import_item(
                    ts,
                    ImportItemModel(
                        id=new_id(),
                        user_id=actor.user_id,
                        batch_id=batch_id,
                        request_key=req_key,
                        source_kind="arxiv",
                        source_ref=arxiv_id,
                        doc_id=doc.id,
                        outcome="pending_download",
                        error_code=None,
                        created_at=now,
                    ),
                )
                self._tasks.enqueue_in_tx(
                    ts,
                    kind="arxiv_fetch",
                    doc_id=doc.id,
                    target_json={"arxiv_id": arxiv_id},
                    dedupe_key=f"arxiv_fetch:{doc.id}:{arxiv_id}",
                    priority=20,
                )
                receipts.append(
                    ImportReceiptDTO(
                        id=item.id,
                        batch_id=batch_id,
                        source_kind="arxiv",
                        source_ref=arxiv_id,
                        doc_id=doc.id,
                        title=doc.title,
                        pdf_url=None,
                        outcome="pending_download",
                        error_code=None,
                    )
                )

        return ImportBatchResponse(batch_id=batch_id, items=receipts)

    async def execute_arxiv_fetch(
        self, actor: Actor, *, doc_id: UUID, task_id: UUID, fence: int
    ) -> None:
        with open_tenant_session(self._factory, actor) as ts:
            doc = self._repo.get_document(ts, doc_id)
            if doc is None or not doc.arxiv_id:
                raise DomainError("NOT_FOUND", "arXiv document not found", status_code=404)
            arxiv_id = doc.arxiv_id
            storage_slug = doc.storage_slug

        meta = await self._arxiv.fetch_metadata(arxiv_id)
        now = utc_now()

        # Apply fetched metadata only to fields NOT in user_edited_fields
        with open_tenant_session(self._factory, actor) as ts:
            doc = self._repo.get_document_for_update(ts, doc_id)
            if doc is None or not self._tasks.check_fence_in_tx(ts, task_id=task_id, fence=fence):
                return
            edited = set(doc.user_edited_fields or [])
            if "title" not in edited and meta.title:
                doc.title = meta.title
            if "authors" not in edited and meta.authors:
                doc.authors_json = meta.authors
            if "year" not in edited and meta.year is not None:
                doc.year = meta.year
            if "abstract" not in edited and meta.abstract:
                doc.abstract = meta.abstract
            if "doi" not in edited and meta.doi:
                doc.doi = meta.doi
            doc.updated_at = now
            ts.raw.flush()

        # Download PDF; on failure keep entry & mark download_failed for manual upload
        try:
            pdf_bytes = await self._arxiv.download_pdf(
                arxiv_id, max_bytes=self._settings.max_upload_bytes
            )
        except DomainError as exc:
            self._tasks.fail_task(
                actor,
                task_id=task_id,
                fence=fence,
                error_code=exc.code,
                error_safe_msg=exc.message,
                retryable=exc.retryable,
                projection=DocumentStatusProjection(
                    file_status="download_failed",
                    status_detail_patch={"arxiv_error": exc.code},
                ),
            )
            return

        storage_dir = self._identity.get_user_storage_dir(actor.user_id)
        staged = self._storage.stage_pdf_stream(
            storage_dir, [pdf_bytes], max_bytes=self._settings.max_upload_bytes
        )
        try:
            fast_meta = extract_fast_pdf_metadata(
                staged.temp_path, fallback_filename=f"{arxiv_id}.pdf"
            )
            pdf_rel = f"papers/{storage_slug}/original.pdf"
            self._storage.commit_staged_file(staged.temp_path, storage_dir, pdf_rel)

            with open_tenant_session(self._factory, actor) as ts:
                doc = self._repo.get_document_for_update(ts, doc_id)
                if doc is None or not self._tasks.check_fence_in_tx(
                    ts, task_id=task_id, fence=fence
                ):
                    return
                dup = self._repo.find_by_sha256(ts, staged.sha256)
                if dup is not None and dup.id != doc.id:
                    self._tasks.project_document_status_in_tx(
                        ts,
                        doc_id=doc.id,
                        projection=DocumentStatusProjection(
                            file_status="download_failed",
                            status_detail_patch={"duplicate_of": str(dup.id)},
                        ),
                    )
                    return
                doc.file_sha256 = staged.sha256
                doc.pdf_rel_path = pdf_rel
                doc.file_size_bytes = staged.size_bytes
                doc.page_count = fast_meta.page_count
                doc.updated_at = utc_now()
                ts.raw.flush()

                self._tasks.enqueue_in_tx(
                    ts,
                    kind="parse_l0",
                    doc_id=doc.id,
                    dedupe_key=f"parse_l0:{doc.id}:{staged.sha256.hex()}",
                    priority=10,
                    parent_task_id=task_id,
                    projection=DocumentStatusProjection(
                        file_status="file_saved",
                        parse_status="pending",
                    ),
                )
                self._enqueue_auto_l1_in_tx(
                    ts, actor=actor, doc_id=doc.id, sha_hex=staged.sha256.hex()
                )
        finally:
            staged.temp_path.unlink(missing_ok=True)

        self._tasks.complete_task(actor, task_id=task_id, fence=fence)

    def attach_pdf(self, actor: Actor, doc_id: UUID, src: UploadSource) -> DocumentDTO:
        """Allow manual PDF upload for an arXiv document whose download failed."""
        storage_dir = self._identity.get_user_storage_dir(actor.user_id)
        staged = self._storage.stage_pdf_stream(
            storage_dir, src.chunks, max_bytes=self._settings.max_upload_bytes
        )
        try:
            fast_meta = extract_fast_pdf_metadata(staged.temp_path, fallback_filename=src.filename)
            with open_tenant_session(self._factory, actor) as ts:
                doc = self._repo.get_document_for_update(ts, doc_id)
                if doc is None:
                    raise DomainError("NOT_FOUND", "Document not found", status_code=404)
                dup = self._repo.find_by_sha256(ts, staged.sha256)
                if dup is not None and dup.id != doc.id:
                    raise DomainError(
                        "DUPLICATE_FILE",
                        "An identical PDF already exists in your library",
                        status_code=409,
                    )
                pdf_rel = f"papers/{doc.storage_slug}/original.pdf"
                self._storage.commit_staged_file(staged.temp_path, storage_dir, pdf_rel)
                doc.file_sha256 = staged.sha256
                doc.pdf_rel_path = pdf_rel
                doc.file_size_bytes = staged.size_bytes
                doc.page_count = fast_meta.page_count
                doc.revision += 1
                doc.updated_at = utc_now()
                ts.raw.flush()
                self._tasks.enqueue_in_tx(
                    ts,
                    kind="parse_l0",
                    doc_id=doc.id,
                    dedupe_key=f"parse_l0:{doc.id}:{staged.sha256.hex()}",
                    priority=10,
                    projection=DocumentStatusProjection(
                        file_status="corrupt" if fast_meta.corrupt else "file_saved",
                        parse_status="failed" if fast_meta.corrupt else "pending",
                    ),
                )
                if not fast_meta.corrupt:
                    self._enqueue_auto_l1_in_tx(
                        ts, actor=actor, doc_id=doc.id, sha_hex=staged.sha256.hex()
                    )
                ts.raw.refresh(doc)
                return _to_document_dto(doc)
        finally:
            staged.temp_path.unlink(missing_ok=True)

    def _enqueue_auto_l1_in_tx(
        self, ts: TenantSession, *, actor: Actor, doc_id: UUID, sha_hex: str
    ) -> None:
        channel: str | None = None
        if self._identity.has_model_configured(actor, "parser_mineru"):
            channel = "l1_mineru_vlm"
        elif self._identity.has_model_configured(actor, "parser_paddle"):
            channel = "l1_paddle_vl"
        if channel is not None:
            self._tasks.enqueue_in_tx(
                ts,
                kind="parse_l1",
                doc_id=doc_id,
                target_json={"channel": channel, "requested_by": "auto"},
                dedupe_key=f"parse_l1:{doc_id}:{channel}:{sha_hex}",
                priority=50,
            )


class LibraryService:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        storage: TenantStorage,
        identity_service: IdentityService,
    ) -> None:
        self._factory = session_factory
        self._storage = storage
        self._identity = identity_service
        self._repo = LibraryRepo()

    def list_documents(
        self,
        actor: Actor,
        *,
        q: str | None = None,
        search_scope: LibrarySearchScope = "all",
        folder_id: UUID | None = None,
        tag_id: UUID | None = None,
        unclassified: bool = False,
        recent: bool = False,
        read_status: ReadStatus | None = None,
        is_starred: bool | None = None,
        is_archived: bool = False,
        trashed: bool = False,
        cursor: str | None = None,
        limit: int = 50,
    ) -> DocumentListResponse:
        cursor_dt: datetime | None = None
        if cursor:
            try:
                cursor_dt = datetime.fromisoformat(cursor)
            except ValueError:
                raise DomainError("INVALID_CURSOR", "Invalid pagination cursor") from None

        safe_limit = max(1, min(limit, 100))
        with open_tenant_session(self._factory, actor) as ts:
            rows = self._repo.list_documents(
                ts,
                q=q,
                search_scope=search_scope,
                folder_id=folder_id,
                tag_id=tag_id,
                unclassified=unclassified,
                recent=recent,
                read_status=read_status,
                is_starred=is_starred,
                is_archived=is_archived,
                trashed=trashed,
                cursor_updated_at=cursor_dt,
                limit=safe_limit,
            )
            has_more = len(rows) > safe_limit
            page_rows = rows[:safe_limit]
            doc_ids = [r.id for r in page_rows]
            folders_map = self._repo.list_folder_ids_for_docs(ts, doc_ids)
            tags_map = self._repo.list_tag_ids_for_docs(ts, doc_ids)
            next_cursor = page_rows[-1].updated_at.isoformat() if has_more and page_rows else None
            return DocumentListResponse(
                items=[
                    _to_document_dto(
                        r,
                        folder_ids=folders_map.get(r.id, []),
                        tag_ids=tags_map.get(r.id, []),
                    )
                    for r in page_rows
                ],
                next_cursor=next_cursor,
            )

    def get_document(self, actor: Actor, doc_id: UUID) -> DocumentDTO:
        with open_tenant_session(self._factory, actor) as ts:
            doc = self._repo.get_document(ts, doc_id)
            if doc is None:
                raise DomainError("NOT_FOUND", "Document not found", status_code=404)
            fmap = self._repo.list_folder_ids_for_docs(ts, [doc.id])
            tmap = self._repo.list_tag_ids_for_docs(ts, [doc.id])
            return _to_document_dto(
                doc, folder_ids=fmap.get(doc.id, []), tag_ids=tmap.get(doc.id, [])
            )

    def get_document_status(self, actor: Actor, doc_id: UUID) -> DocumentStatusDTO:
        with open_tenant_session(self._factory, actor) as ts:
            doc = self._repo.get_document(ts, doc_id)
            if doc is None:
                raise DomainError("NOT_FOUND", "Document not found", status_code=404)
            return DocumentStatusDTO(
                id=doc.id,
                active_revision_id=doc.active_revision_id,
                file_status=doc.file_status,
                parse_status=doc.parse_status,
                bm25_status=doc.bm25_status,
                vector_status=doc.vector_status,
                summary_status=doc.summary_status,
                translation_status=doc.translation_status,
                index_status=IndexStatusDTO(
                    bm25_ready=doc.bm25_status == "ready",
                    vector_ready=doc.vector_status == "ready",
                ),
                status_detail=dict(doc.status_detail_json or {}),
                page_count=doc.page_count,
                updated_at=doc.updated_at,
            )

    def update_metadata(
        self,
        actor: Actor,
        doc_id: UUID,
        patch: MetadataPatchRequest,
        *,
        if_match: int | None = None,
    ) -> DocumentDTO:
        fields_set = patch.model_fields_set
        with open_tenant_session(self._factory, actor) as ts:
            doc = self._repo.get_document_for_update(ts, doc_id)
            if doc is None:
                raise DomainError("NOT_FOUND", "Document not found", status_code=404)
            if if_match is not None and doc.revision != if_match:
                raise DomainError(
                    "REVISION_CONFLICT",
                    "Document was modified concurrently",
                    status_code=409,
                )

            edited = set(doc.user_edited_fields or [])
            if "title" in fields_set and patch.title is not None:
                doc.title = patch.title.strip()
            if "title_zh" in fields_set:
                doc.title_zh = patch.title_zh.strip() if patch.title_zh else None
            if "authors" in fields_set and patch.authors is not None:
                doc.authors_json = [a.strip() for a in patch.authors if a.strip()]
            if "year" in fields_set:
                doc.year = patch.year
            if "venue" in fields_set:
                doc.venue = patch.venue.strip() if patch.venue else None
            if "ccf_rank" in fields_set:
                doc.ccf_rank = patch.ccf_rank.strip() if patch.ccf_rank else None
            if "doi" in fields_set:
                doc.doi = patch.doi.strip() if patch.doi else None
            if "arxiv_id" in fields_set:
                doc.arxiv_id = canonicalize_arxiv_id(patch.arxiv_id) if patch.arxiv_id else None
            if "citation_key" in fields_set and patch.citation_key is not None:
                doc.citation_key = patch.citation_key.strip()
            elif (
                "citation_key" not in edited
                and fields_set & {"authors", "year", "title"}
                and (doc.authors_json or doc.year)
                and (doc.citation_key.startswith("paper") or "nd" in doc.citation_key)
            ):
                existing_keys = self._repo.list_citation_keys(ts)
                existing_keys.discard(doc.citation_key)
                doc.citation_key = generate_citation_key(
                    authors=list(doc.authors_json or []),
                    year=doc.year,
                    title=doc.title,
                    existing_keys=existing_keys,
                    doc_id=doc.id,
                )
            if "doc_type" in fields_set and patch.doc_type is not None:
                doc.doc_type = patch.doc_type
            if "abstract" in fields_set:
                doc.abstract = patch.abstract
            if "quick_note" in fields_set:
                doc.quick_note = patch.quick_note
            if "links" in fields_set and patch.links is not None:
                doc.links_json = [item.model_dump() for item in patch.links]
            if "read_status" in fields_set and patch.read_status is not None:
                doc.read_status = patch.read_status
            if "is_starred" in fields_set and patch.is_starred is not None:
                doc.is_starred = patch.is_starred

            for f in fields_set:
                if f in _PROTECTED_META_FIELDS:
                    edited.add(f)

            doc.user_edited_fields = sorted(edited)
            doc.revision += 1
            doc.updated_at = utc_now()
            ts.raw.flush()
            return _to_document_dto(doc)

    # --- Cross-module helpers & file access ---

    def get_document_file_info(self, actor: Actor, doc_id: UUID) -> DocumentFileInfo:
        with open_tenant_session(self._factory, actor) as ts:
            doc = self._repo.get_document(ts, doc_id)
            if doc is None:
                raise DomainError("NOT_FOUND", "Document not found", status_code=404)
            return DocumentFileInfo(
                doc_id=doc.id,
                storage_slug=doc.storage_slug,
                pdf_rel_path=doc.pdf_rel_path,
                file_sha256=doc.file_sha256,
                lifecycle=doc.lifecycle,
                trashed_at=doc.trashed_at,
                active_revision_id=doc.active_revision_id,
                title=doc.title,
                arxiv_id=doc.arxiv_id,
            )

    def get_documents_by_ids(self, actor: Actor, doc_ids: list[UUID]) -> list[DocumentDTO]:
        with open_tenant_session(self._factory, actor) as ts:
            rows = self._repo.list_documents_by_ids(ts, doc_ids)
            return [_to_document_dto(r) for r in rows]

    def list_all_active_documents(self, actor: Actor) -> list[DocumentDTO]:
        with open_tenant_session(self._factory, actor) as ts:
            rows = self._repo.list_all_active_documents(ts)
            return [_to_document_dto(r) for r in rows]

    def set_ai_brief_zh(self, actor: Actor, doc_id: UUID, brief_zh: str) -> None:
        with open_tenant_session(self._factory, actor) as ts:
            doc = self._repo.get_document(ts, doc_id)
            if doc is None:
                raise DomainError("NOT_FOUND", "Document not found", status_code=404)
            doc.ai_brief_zh = brief_zh.strip()[:600]
            doc.updated_at = utc_now()
            ts.raw.flush()

    def resolve_pdf_path(self, actor: Actor, doc_id: UUID) -> Path:
        info = self.get_document_file_info(actor, doc_id)
        if not info.pdf_rel_path:
            raise DomainError("PDF_NOT_AVAILABLE", "PDF file is not yet available", status_code=404)
        storage_dir = self._identity.get_user_storage_dir(actor.user_id)
        path = self._storage.resolve_safe_path(storage_dir, info.pdf_rel_path)
        if not path.is_file():
            raise DomainError("PDF_NOT_AVAILABLE", "PDF file missing on disk", status_code=404)
        return path

    def resolve_region_image_path(self, actor: Actor, doc_id: UUID, rel_path: str) -> Path:
        # Confirm document ownership first
        info = self.get_document_file_info(actor, doc_id)
        expected_prefix = f"papers/{info.storage_slug}/"
        if not rel_path.startswith(expected_prefix):
            raise DomainError("NOT_FOUND", "Asset not found", status_code=404)
        storage_dir = self._identity.get_user_storage_dir(actor.user_id)
        path = self._storage.resolve_safe_path(storage_dir, rel_path)
        if not path.is_file():
            raise DomainError("NOT_FOUND", "Asset file not found", status_code=404)
        return path

    # --- Folders (LIB-002) ---

    def list_folders(self, actor: Actor) -> FolderListResponse:
        with open_tenant_session(self._factory, actor) as ts:
            rows = self._repo.list_folders(ts)
            return FolderListResponse(
                items=[
                    FolderDTO(
                        id=f.id,
                        parent_id=f.parent_id,
                        name=f.name,
                        sort_order=f.sort_order,
                        document_count=cnt,
                        created_at=f.created_at,
                    )
                    for f, cnt in rows
                ]
            )

    def create_folder(self, actor: Actor, req: FolderCreateRequest) -> FolderDTO:
        name = req.name.strip()
        if not name:
            raise DomainError("INVALID_NAME", "文件夹名称不能为空", status_code=400)
        now = utc_now()
        with open_tenant_session(self._factory, actor) as ts:
            if req.parent_id is not None:
                parent = self._repo.get_folder(ts, req.parent_id)
                if parent is None:
                    raise DomainError("NOT_FOUND", "父文件夹不存在", status_code=404)
            dup = self._repo.find_folder_by_parent_name(ts, req.parent_id, name)
            if dup is not None:
                raise DomainError("FOLDER_EXISTS", "同级目录下已存在同名文件夹", status_code=409)
            folder = FolderModel(
                id=new_id(),
                user_id=actor.user_id,
                parent_id=req.parent_id,
                name=name,
                sort_order=req.sort_order,
                created_at=now,
            )
            self._repo.insert_folder(ts, folder)
            return FolderDTO(
                id=folder.id,
                parent_id=folder.parent_id,
                name=folder.name,
                sort_order=folder.sort_order,
                document_count=0,
                created_at=folder.created_at,
            )

    def update_folder(self, actor: Actor, folder_id: UUID, req: FolderUpdateRequest) -> FolderDTO:
        with open_tenant_session(self._factory, actor) as ts:
            folder = self._repo.get_folder(ts, folder_id)
            if folder is None:
                raise DomainError("NOT_FOUND", "Folder not found", status_code=404)
            if req.name is not None:
                name = req.name.strip()
                if not name:
                    raise DomainError("INVALID_NAME", "文件夹名称不能为空", status_code=400)
                dup = self._repo.find_folder_by_parent_name(ts, folder.parent_id, name)
                if dup is not None and dup.id != folder.id:
                    raise DomainError(
                        "FOLDER_EXISTS", "同级目录下已存在同名文件夹", status_code=409
                    )
                folder.name = name
            if req.sort_order is not None:
                folder.sort_order = req.sort_order
            ts.raw.flush()
            return FolderDTO(
                id=folder.id,
                parent_id=folder.parent_id,
                name=folder.name,
                sort_order=folder.sort_order,
                document_count=0,
                created_at=folder.created_at,
            )

    def move_folder(self, actor: Actor, folder_id: UUID, req: FolderMoveRequest) -> FolderDTO:
        with open_tenant_session(self._factory, actor) as ts:
            folder = self._repo.get_folder(ts, folder_id)
            if folder is None:
                raise DomainError("NOT_FOUND", "Folder not found", status_code=404)
            new_parent_id = req.parent_id
            if new_parent_id == folder.id:
                raise DomainError("FOLDER_CYCLE", "不能将文件夹移动到自身下", status_code=400)
            if new_parent_id is not None:
                # Ancestor chain cycle detection
                cursor_id: UUID | None = new_parent_id
                visited: set[UUID] = set()
                while cursor_id is not None:
                    if cursor_id == folder.id:
                        raise DomainError(
                            "FOLDER_CYCLE", "不能将文件夹移动到其子文件夹下", status_code=400
                        )
                    if cursor_id in visited:
                        raise DomainError("FOLDER_CYCLE", "检测到文件夹循环引用", status_code=400)
                    visited.add(cursor_id)
                    ancestor = self._repo.get_folder(ts, cursor_id)
                    if ancestor is None:
                        raise DomainError("NOT_FOUND", "目标父文件夹不存在", status_code=404)
                    cursor_id = ancestor.parent_id
            dup = self._repo.find_folder_by_parent_name(ts, new_parent_id, folder.name)
            if dup is not None and dup.id != folder.id:
                raise DomainError("FOLDER_EXISTS", "目标目录下已存在同名文件夹", status_code=409)
            folder.parent_id = new_parent_id
            ts.raw.flush()
            return FolderDTO(
                id=folder.id,
                parent_id=folder.parent_id,
                name=folder.name,
                sort_order=folder.sort_order,
                document_count=0,
                created_at=folder.created_at,
            )

    def delete_folder(self, actor: Actor, folder_id: UUID) -> None:
        with open_tenant_session(self._factory, actor) as ts:
            folder = self._repo.get_folder(ts, folder_id)
            if folder is None:
                raise DomainError("NOT_FOUND", "Folder not found", status_code=404)
            # Re-parent direct children to folder.parent_id to satisfy ON DELETE RESTRICT
            self._repo.reparent_child_folders(
                ts, old_parent_id=folder.id, new_parent_id=folder.parent_id
            )
            self._repo.delete_folder(ts, folder)

    def set_document_folders(
        self, actor: Actor, doc_id: UUID, folder_ids: list[UUID]
    ) -> DocumentDTO:
        unique_ids = list(dict.fromkeys(folder_ids))
        now = utc_now()
        with open_tenant_session(self._factory, actor) as ts:
            doc = self._repo.get_document(ts, doc_id)
            if doc is None:
                raise DomainError("NOT_FOUND", "Document not found", status_code=404)
            for fid in unique_ids:
                if self._repo.get_folder(ts, fid) is None:
                    raise DomainError("NOT_FOUND", f"Folder not found: {fid}", status_code=404)
            self._repo.replace_document_folders(ts, doc_id=doc.id, folder_ids=unique_ids, now=now)
            tmap = self._repo.list_tag_ids_for_docs(ts, [doc.id])
            return _to_document_dto(doc, folder_ids=unique_ids, tag_ids=tmap.get(doc.id, []))

    # --- Tags (LIB-002) ---

    def list_tags(self, actor: Actor) -> TagListResponse:
        with open_tenant_session(self._factory, actor) as ts:
            rows = self._repo.list_tags(ts)
            return TagListResponse(
                items=[
                    TagDTO(
                        id=t.id,
                        name=t.name,
                        color=t.color,
                        document_count=cnt,
                        created_at=t.created_at,
                    )
                    for t, cnt in rows
                ]
            )

    def create_tag(self, actor: Actor, req: TagCreateRequest) -> TagDTO:
        name = req.name.strip()
        if not name:
            raise DomainError("INVALID_NAME", "标签名称不能为空", status_code=400)
        now = utc_now()
        with open_tenant_session(self._factory, actor) as ts:
            existing = self._repo.find_tag_by_name_ci(ts, name)
            if existing is not None:
                return TagDTO(
                    id=existing.id,
                    name=existing.name,
                    color=existing.color,
                    document_count=0,
                    created_at=existing.created_at,
                )
            tag = TagModel(
                id=new_id(),
                user_id=actor.user_id,
                name=name,
                color=req.color.strip() or "slate",
                created_at=now,
            )
            self._repo.insert_tag(ts, tag)
            return TagDTO(
                id=tag.id,
                name=tag.name,
                color=tag.color,
                document_count=0,
                created_at=tag.created_at,
            )

    def delete_tag(self, actor: Actor, tag_id: UUID) -> None:
        with open_tenant_session(self._factory, actor) as ts:
            tag = self._repo.get_tag(ts, tag_id)
            if tag is None:
                raise DomainError("NOT_FOUND", "Tag not found", status_code=404)
            self._repo.delete_tag(ts, tag)

    def set_document_tags(self, actor: Actor, doc_id: UUID, tag_ids: list[UUID]) -> DocumentDTO:
        unique_ids = list(dict.fromkeys(tag_ids))
        with open_tenant_session(self._factory, actor) as ts:
            doc = self._repo.get_document(ts, doc_id)
            if doc is None:
                raise DomainError("NOT_FOUND", "Document not found", status_code=404)
            for tid in unique_ids:
                if self._repo.get_tag(ts, tid) is None:
                    raise DomainError("NOT_FOUND", f"Tag not found: {tid}", status_code=404)
            self._repo.replace_document_tags(ts, doc_id=doc.id, tag_ids=unique_ids)
            fmap = self._repo.list_folder_ids_for_docs(ts, [doc.id])
            return _to_document_dto(doc, folder_ids=fmap.get(doc.id, []), tag_ids=unique_ids)

    # --- Lifecycle, Delete Impact & Purge (LIB-003) ---

    def _compute_impact_token(self, user_id: UUID, doc_id: UUID, revision: int) -> str:
        msg = f"purge:{user_id}:{doc_id}:{revision}".encode()
        return hmac.new(b"paperreed-purge-impact-v1", msg, hashlib.sha256).hexdigest()[:32]

    def set_lifecycle(self, actor: Actor, doc_id: UUID, op: LifecycleOp) -> DocumentDTO:
        now = utc_now()
        with open_tenant_session(self._factory, actor) as ts:
            doc = self._repo.get_document_for_update(ts, doc_id)
            if doc is None or doc.lifecycle != "active":
                raise DomainError("NOT_FOUND", "Document not found", status_code=404)
            if op == "archive":
                doc.is_archived = True
            elif op == "unarchive":
                doc.is_archived = False
            elif op == "trash":
                doc.trashed_at = now
            elif op == "restore":
                doc.trashed_at = None
            doc.revision += 1
            doc.updated_at = now
            ts.raw.flush()
            fmap = self._repo.list_folder_ids_for_docs(ts, [doc.id])
            tmap = self._repo.list_tag_ids_for_docs(ts, [doc.id])
            return _to_document_dto(
                doc, folder_ids=fmap.get(doc.id, []), tag_ids=tmap.get(doc.id, [])
            )

    def delete_impact(self, actor: Actor, doc_id: UUID) -> DeleteImpactResponse:
        with open_tenant_session(self._factory, actor) as ts:
            doc = self._repo.get_document(ts, doc_id)
            if doc is None or doc.lifecycle != "active":
                raise DomainError("NOT_FOUND", "Document not found", status_code=404)
            note_cnt, ann_cnt, sess_cnt, proj_names = self._repo.compute_delete_impact(ts, doc.id)
            token = self._compute_impact_token(actor.user_id, doc.id, doc.revision)
            return DeleteImpactResponse(
                doc_id=doc.id,
                title=doc.title,
                note_count=note_cnt,
                annotation_count=ann_cnt,
                session_count=sess_cnt,
                project_count=len(proj_names),
                project_names=proj_names,
                impact_token=token,
            )

    def purge_document(
        self, actor: Actor, doc_id: UUID, *, impact_token: str
    ) -> PurgeDocumentResponse:
        storage_dir = self._identity.get_user_storage_dir(actor.user_id)
        with open_tenant_session(self._factory, actor) as ts:
            doc = self._repo.get_document_for_update(ts, doc_id)
            if doc is None:
                raise DomainError("NOT_FOUND", "Document not found", status_code=404)
            expected = self._compute_impact_token(actor.user_id, doc.id, doc.revision)
            if not hmac.compare_digest(impact_token.strip(), expected):
                raise DomainError(
                    "INVALID_IMPACT_TOKEN",
                    "请先预览删除影响范围并使用最新确认令牌彻底删除。",
                    status_code=409,
                )
            storage_slug = doc.storage_slug
            self._repo.delete_document_row(ts, doc)

        # Clean up physical paper directory (best-effort after DB commit)
        try:
            paper_dir = self._storage.resolve_safe_path(storage_dir, f"papers/{storage_slug}")
            if paper_dir.is_dir():
                shutil.rmtree(paper_dir, ignore_errors=True)
        except DomainError:
            pass
        return PurgeDocumentResponse(doc_id=doc_id, purged=True)

    # --- Citation Export (LIB-001③) ---

    def export_citations(self, actor: Actor, req: CitationExportRequest) -> CitationExportResponse:
        with open_tenant_session(self._factory, actor) as ts:
            target_ids: list[UUID] = []
            if req.doc_ids is not None:
                target_ids = list(dict.fromkeys(req.doc_ids))
            elif req.project_id is not None:
                target_ids = self._repo.list_project_doc_ids(ts, req.project_id)
            else:
                raise DomainError(
                    "INVALID_REQUEST", "必须提供 doc_ids 或 project_id", status_code=400
                )
            rows = self._repo.list_documents_by_ids(ts, target_ids)
            by_id = {r.id: r for r in rows}
            ordered = [by_id[did] for did in target_ids if did in by_id]
            dtos = [_to_document_dto(r) for r in ordered]
        content = export_citations_text(dtos, req.format)
        return CitationExportResponse(format=req.format, count=len(dtos), content=content)
