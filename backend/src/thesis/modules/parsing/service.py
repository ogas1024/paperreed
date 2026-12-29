from __future__ import annotations

from pathlib import Path
from typing import Literal, cast
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from thesis.core.db import Actor, open_tenant_session
from thesis.core.storage import DomainError, TenantStorage, new_id, utc_now
from thesis.modules.identity.service import IdentityService
from thesis.modules.library.service import LibraryService
from thesis.modules.parsing.l0_pymupdf import L0PyMuPdfParser
from thesis.modules.parsing.models import DocumentBlockModel, ParseRevisionModel, PdfPageModel
from thesis.modules.parsing.repo import ParsingRepo
from thesis.modules.parsing.schemas import (
    BlockListResponse,
    BlockType,
    DocumentBlockDTO,
    ParserChannel,
    ParseRevisionDTO,
    ReparseResponse,
    RevisionListResponse,
)
from thesis.modules.tasks.schemas import DocumentStatusProjection
from thesis.modules.tasks.service import TaskService


def _channel_rank(channel: str | None) -> int:
    if channel in ("l1_mineru_vlm", "l1_paddle_vl"):
        return 2
    if channel == "l0_pymupdf":
        return 1
    return 0


def _to_revision_dto(row: ParseRevisionModel) -> ParseRevisionDTO:
    return ParseRevisionDTO(
        id=row.id,
        doc_id=row.doc_id,
        channel=cast(ParserChannel, row.channel),
        provider_model=row.provider_model,
        adapter_version=row.adapter_version,
        status=cast(Literal["pending", "running", "succeeded", "failed", "rejected"], row.status),
        quality=dict(row.quality_json or {}),
        page_count=row.page_count,
        block_count=row.block_count,
        error_code=row.error_code,
        requested_by=row.requested_by,
        created_at=row.created_at,
        finished_at=row.finished_at,
    )


class ParsingService:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        storage: TenantStorage,
        identity_service: IdentityService,
        library_service: LibraryService,
        task_service: TaskService,
    ) -> None:
        self._factory = session_factory
        self._storage = storage
        self._identity = identity_service
        self._library = library_service
        self._tasks = task_service
        self._repo = ParsingRepo()
        self._l0_parser = L0PyMuPdfParser()

    def execute_parse_l0(
        self, actor: Actor, *, doc_id: UUID, task_id: UUID, fence: int
    ) -> UUID | None:
        """Run local PyMuPDF L0 parse, persist immutable revision + blocks, enqueue publish."""
        info = self._library.get_document_file_info(actor, doc_id)
        if not info.pdf_rel_path or not info.file_sha256:
            self._tasks.fail_task(
                actor,
                task_id=task_id,
                fence=fence,
                error_code="PDF_NOT_AVAILABLE",
                error_safe_msg="PDF file not yet saved",
                retryable=False,
                projection=DocumentStatusProjection(parse_status="failed"),
            )
            return None

        pdf_path = self._library.resolve_pdf_path(actor, doc_id)
        storage_dir = self._identity.get_user_storage_dir(actor.user_id)
        now = utc_now()
        revision_id = new_id()

        with open_tenant_session(self._factory, actor) as ts:
            if not self._tasks.check_fence_in_tx(ts, task_id=task_id, fence=fence):
                return None
            self._tasks.project_document_status_in_tx(
                ts,
                doc_id=doc_id,
                projection=DocumentStatusProjection(parse_status="running"),
            )

        try:
            parsed = self._l0_parser.parse_local(pdf_path)
        except DomainError as exc:
            with open_tenant_session(self._factory, actor) as ts:
                self._repo.create_revision(
                    ts,
                    ParseRevisionModel(
                        id=revision_id,
                        user_id=actor.user_id,
                        doc_id=doc_id,
                        channel=self._l0_parser.channel,
                        provider_model="pymupdf",
                        adapter_version=self._l0_parser.adapter_version,
                        pdf_sha256=info.file_sha256,
                        status="failed",
                        quality_json={},
                        error_code=exc.code,
                        requested_by="auto",
                        created_at=now,
                        finished_at=utc_now(),
                    ),
                )
            self._tasks.fail_task(
                actor,
                task_id=task_id,
                fence=fence,
                error_code=exc.code,
                error_safe_msg=exc.message,
                retryable=False,
                projection=DocumentStatusProjection(
                    file_status="corrupt" if exc.code == "CORRUPT_PDF" else None,
                    parse_status="failed",
                    status_detail_patch={"parse_error": exc.code},
                ),
            )
            return None

        # Write region / fallback images to tenant storage under revision directory
        block_models: list[DocumentBlockModel] = []
        for nb in parsed.blocks:
            block_id = new_id()
            rel_img: str | None = None
            if nb.region_image_bytes is not None:
                rel_img = (
                    f"papers/{info.storage_slug}/assets/{revision_id}/"
                    f"regions/{block_id}.{nb.region_image_ext}"
                )
                self._storage.atomic_write_bytes(storage_dir, rel_img, nb.region_image_bytes)
            block_models.append(
                DocumentBlockModel(
                    id=block_id,
                    user_id=actor.user_id,
                    doc_id=doc_id,
                    revision_id=revision_id,
                    page_no=nb.page_no,
                    order_index=nb.order_index,
                    block_type=nb.block_type,
                    heading_level=nb.heading_level,
                    bbox_json=nb.bbox,
                    section_path=nb.section_path,
                    text_en=nb.text_en,
                    source_lang=nb.source_lang,
                    latex=nb.latex,
                    table_html=nb.table_html,
                    region_image_rel_path=rel_img,
                    continuation_group=None,
                    content_sha256=nb.content_sha256,
                    quality=nb.quality,
                )
            )

        page_models = [
            PdfPageModel(
                user_id=actor.user_id,
                doc_id=doc_id,
                page_no=pg.page_no,
                width_pt=pg.width_pt,
                height_pt=pg.height_pt,
                rotation=pg.rotation,
                cropbox_json=pg.cropbox,
                has_text_layer=pg.has_text_layer,
            )
            for pg in parsed.pages
        ]

        with open_tenant_session(self._factory, actor) as ts:
            if not self._tasks.check_fence_in_tx(ts, task_id=task_id, fence=fence):
                return None
            self._repo.upsert_pdf_pages(ts, page_models)
            self._repo.create_revision(
                ts,
                ParseRevisionModel(
                    id=revision_id,
                    user_id=actor.user_id,
                    doc_id=doc_id,
                    channel=parsed.channel,
                    provider_model=parsed.provider_model,
                    adapter_version=parsed.adapter_version,
                    pdf_sha256=info.file_sha256,
                    status="succeeded",
                    quality_json=parsed.quality,
                    page_count=len(parsed.pages),
                    block_count=len(block_models),
                    error_code=None,
                    requested_by="auto",
                    created_at=now,
                    finished_at=utc_now(),
                ),
            )
            self._repo.insert_blocks(ts, block_models)
            self._tasks.enqueue_in_tx(
                ts,
                kind="publish_revision",
                doc_id=doc_id,
                target_json={"revision_id": str(revision_id)},
                dedupe_key=f"publish_revision:{doc_id}:{revision_id}",
                priority=15,
                parent_task_id=task_id,
            )

        self._tasks.complete_task(actor, task_id=task_id, fence=fence)
        return revision_id

    def execute_publish_revision(
        self,
        actor: Actor,
        *,
        doc_id: UUID,
        revision_id: UUID,
        task_id: UUID,
        fence: int,
    ) -> bool:
        """Atomically switch documents.active_revision_id under FOR UPDATE + fence check (I3)."""
        published = False
        with open_tenant_session(self._factory, actor) as ts:
            doc_row = self._repo.lock_document_for_publish(ts, doc_id)
            if doc_row is None:
                return False
            if not self._tasks.check_fence_in_tx(ts, task_id=task_id, fence=fence):
                return False
            if doc_row["lifecycle"] != "active" or doc_row["trashed_at"] is not None:
                return False

            rev = self._repo.get_revision(ts, revision_id)
            if rev is None or rev.doc_id != doc_id or rev.status != "succeeded":
                return False
            if doc_row["file_sha256"] != rev.pdf_sha256:
                return False

            # Priority rule: L0 never overwrites an already-published L1
            active_channel = cast(str | None, doc_row["active_channel"])
            if rev.requested_by != "user" and _channel_rank(rev.channel) < _channel_rank(
                active_channel
            ):
                published = False
            else:
                self._repo.set_active_revision(
                    ts,
                    doc_id=doc_id,
                    revision_id=revision_id,
                    page_count=rev.page_count,
                )
                has_degraded = bool((rev.quality_json or {}).get("has_degraded_pages", False))
                self._tasks.project_document_status_in_tx(
                    ts,
                    doc_id=doc_id,
                    projection=DocumentStatusProjection(
                        parse_status="degraded" if has_degraded else "ready",
                        status_detail_patch={
                            "active_channel": rev.channel,
                            "fallback_pages": int(
                                (rev.quality_json or {}).get("fallback_pages", 0)
                            ),
                        },
                    ),
                )
                published = True

        self._tasks.complete_task(actor, task_id=task_id, fence=fence)
        return published

    # --- Read & Reparse APIs ---

    def list_revisions(self, actor: Actor, doc_id: UUID) -> RevisionListResponse:
        info = self._library.get_document_file_info(actor, doc_id)
        with open_tenant_session(self._factory, actor) as ts:
            revs = self._repo.list_revisions(ts, doc_id)
        return RevisionListResponse(
            active_revision_id=info.active_revision_id,
            items=[_to_revision_dto(r) for r in revs],
        )

    def get_blocks(
        self, actor: Actor, doc_id: UUID, *, revision_id: UUID | None = None
    ) -> BlockListResponse:
        info = self._library.get_document_file_info(actor, doc_id)
        target_rev_id = revision_id or info.active_revision_id
        if target_rev_id is None:
            return BlockListResponse(revision_id=None, channel=None, items=[])
        with open_tenant_session(self._factory, actor) as ts:
            rev = self._repo.get_revision(ts, target_rev_id)
            if rev is None or rev.doc_id != doc_id:
                raise DomainError("NOT_FOUND", "Parse revision not found", status_code=404)
            rows = self._repo.list_blocks(ts, doc_id=doc_id, revision_id=rev.id)
            channel = cast(ParserChannel, rev.channel)
            items = [
                DocumentBlockDTO(
                    id=b.id,
                    doc_id=b.doc_id,
                    revision_id=b.revision_id,
                    page_no=b.page_no,
                    order_index=b.order_index,
                    block_type=cast(BlockType, b.block_type),
                    heading_level=b.heading_level,
                    bbox=list(b.bbox_json or []),
                    section_path=b.section_path,
                    text_en=b.text_en,
                    text_zh=None,
                    source_lang=b.source_lang,
                    latex=b.latex,
                    table_html=b.table_html,
                    asset_url=(
                        f"/api/v1/documents/{doc_id}/assets/{b.id}"
                        if b.region_image_rel_path
                        else None
                    ),
                    quality=cast(Literal["ok", "low", "fallback"], b.quality),
                    source_channel=channel,
                )
                for b in rows
            ]
            return BlockListResponse(revision_id=rev.id, channel=channel, items=items)

    def request_reparse(
        self, actor: Actor, doc_id: UUID, *, channel: ParserChannel = "l0_pymupdf"
    ) -> ReparseResponse:
        if channel != "l0_pymupdf":
            raise DomainError(
                "CHANNEL_NOT_IMPLEMENTED",
                "L1 cloud parsers are enabled in Slice 2",
                status_code=501,
            )
        info = self._library.get_document_file_info(actor, doc_id)
        if not info.pdf_rel_path or not info.file_sha256:
            raise DomainError("PDF_NOT_AVAILABLE", "PDF file is not available", status_code=400)
        intent = new_id()
        with open_tenant_session(self._factory, actor) as ts:
            task = self._tasks.enqueue_in_tx(
                ts,
                kind="parse_l0",
                doc_id=doc_id,
                dedupe_key=f"parse_l0:{doc_id}:{intent}",
                priority=10,
                projection=DocumentStatusProjection(parse_status="pending"),
            )
        return ReparseResponse(task_id=task.id, channel=channel, status=task.status)

    def resolve_block_asset_path(self, actor: Actor, doc_id: UUID, block_id: UUID) -> Path:
        with open_tenant_session(self._factory, actor) as ts:
            blk = self._repo.get_block(ts, doc_id=doc_id, block_id=block_id)
            if blk is None or not blk.region_image_rel_path:
                raise DomainError("NOT_FOUND", "Block asset not found", status_code=404)
            rel_path = blk.region_image_rel_path
        return self._library.resolve_region_image_path(actor, doc_id, rel_path)
