from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, cast
from uuid import UUID

import httpx
import pymupdf as fitz  # type: ignore[import-untyped]
from sqlalchemy.orm import Session, sessionmaker

from paperreed.core.config import ModelSlot
from paperreed.core.db import Actor, open_tenant_session
from paperreed.core.storage import DomainError, TenantStorage, new_id, utc_now
from paperreed.modules.anchoring.resolver import ResolvableBlock
from paperreed.modules.anchoring.service import AnchoringService
from paperreed.modules.identity.service import IdentityService
from paperreed.modules.library.service import LibraryService
from paperreed.modules.parsing.l0_pymupdf import L0PyMuPdfParser
from paperreed.modules.parsing.l1_mineru import MinerUV4Parser
from paperreed.modules.parsing.l1_paddle import PaddleOcrVlParser
from paperreed.modules.parsing.models import DocumentBlockModel, ParseRevisionModel, PdfPageModel
from paperreed.modules.parsing.provider import (
    NormalizedDocument,
    PageGeometry,
    RemoteJob,
)
from paperreed.modules.parsing.repo import ParsingRepo
from paperreed.modules.parsing.schemas import (
    BlockListResponse,
    BlockType,
    DocumentBlockDTO,
    ParserChannel,
    ParseRevisionDTO,
    ReparseResponse,
    RevisionListResponse,
)
from paperreed.modules.tasks.schemas import DocumentStatusProjection
from paperreed.modules.tasks.service import TaskService

_MIN_L1_PAGE_COVERAGE = 0.90


def _channel_rank(channel: str | None) -> int:
    if channel in ("l1_mineru_vlm", "l1_paddle_vl"):
        return 2
    if channel == "l0_pymupdf":
        return 1
    return 0


def _slot_for_channel(channel: ParserChannel) -> ModelSlot | None:
    if channel == "l1_mineru_vlm":
        return "parser_mineru"
    if channel == "l1_paddle_vl":
        return "parser_paddle"
    return None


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


def _to_block_dto(b: DocumentBlockModel, channel: ParserChannel) -> DocumentBlockDTO:
    return DocumentBlockDTO(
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
            f"/api/v1/documents/{b.doc_id}/assets/{b.id}" if b.region_image_rel_path else None
        ),
        quality=cast(Literal["ok", "low", "fallback"], b.quality),
        source_channel=channel,
    )


def _extract_pdf_geometries(pdf_path: Path) -> list[PageGeometry]:
    doc: Any = fitz.open(str(pdf_path))
    try:
        pages: list[PageGeometry] = []
        for idx in range(len(doc)):
            page: Any = doc[idx]
            cb = page.cropbox
            text = str(page.get_text("text") or "").strip()
            pages.append(
                PageGeometry(
                    page_no=idx + 1,
                    width_pt=float(cb.width),
                    height_pt=float(cb.height),
                    rotation=int(page.rotation) % 360,
                    cropbox={
                        "x0": float(cb.x0),
                        "y0": float(cb.y0),
                        "x1": float(cb.x1),
                        "y1": float(cb.y1),
                    },
                    has_text_layer=bool(text),
                )
            )
        return pages
    finally:
        doc.close()


class ParsingService:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        storage: TenantStorage,
        identity_service: IdentityService,
        library_service: LibraryService,
        task_service: TaskService,
        anchoring_service: AnchoringService,
        allow_private: bool = False,
        l1_http_transport: httpx.AsyncBaseTransport | None = None,
        l1_poll_interval_sec: float = 2.0,
        l1_max_polls: int = 180,
    ) -> None:
        self._factory = session_factory
        self._storage = storage
        self._identity = identity_service
        self._library = library_service
        self._tasks = task_service
        self._anchoring = anchoring_service
        self._repo = ParsingRepo()
        self._l0_parser = L0PyMuPdfParser()
        self._mineru_parser = MinerUV4Parser(
            allow_private=allow_private, transport=l1_http_transport
        )
        self._paddle_parser = PaddleOcrVlParser(
            allow_private=allow_private, transport=l1_http_transport
        )
        self._l1_poll_interval = l1_poll_interval_sec
        self._l1_max_polls = l1_max_polls
        self._on_revision_published: Callable[[Actor, UUID, UUID], None] | None = None

    def set_on_revision_published(self, callback: Callable[[Actor, UUID, UUID], None]) -> None:
        self._on_revision_published = callback

    def _persist_parsed_blocks(
        self,
        *,
        actor: Actor,
        doc_id: UUID,
        revision_id: UUID,
        storage_slug: str,
        storage_dir: str,
        parsed: NormalizedDocument,
    ) -> tuple[list[DocumentBlockModel], list[PdfPageModel]]:
        block_models: list[DocumentBlockModel] = []
        for nb in parsed.blocks:
            block_id = new_id()
            rel_img: str | None = None
            if nb.region_image_bytes is not None:
                rel_img = (
                    f"papers/{storage_slug}/assets/{revision_id}/"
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
        return block_models, page_models

    def execute_parse_l0(
        self, actor: Actor, *, doc_id: UUID, task_id: UUID, fence: int
    ) -> UUID | None:
        """Run local PyMuPDF L0 parse, persist immutable revision + blocks, enqueue build_chunks."""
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

        block_models, page_models = self._persist_parsed_blocks(
            actor=actor,
            doc_id=doc_id,
            revision_id=revision_id,
            storage_slug=info.storage_slug,
            storage_dir=storage_dir,
            parsed=parsed,
        )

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
                kind="build_chunks",
                doc_id=doc_id,
                target_json={
                    "revision_id": str(revision_id),
                    "is_online": True,
                    "auto_publish": True,
                    "wait_for_embed": False,
                },
                dedupe_key=f"build_chunks:{doc_id}:{revision_id}:online",
                priority=12,
                parent_task_id=task_id,
            )

        self._tasks.complete_task(actor, task_id=task_id, fence=fence)
        return revision_id

    async def execute_parse_l1(
        self,
        actor: Actor,
        *,
        doc_id: UUID,
        channel: ParserChannel,
        requested_by: Literal["auto", "user", "failover", "eval"],
        task_id: UUID,
        fence: int,
    ) -> UUID | None:
        """Run L1 cloud parse (MinerU v4 primary / PaddleOCR-VL-1.8 failover) with resume."""
        slot = _slot_for_channel(channel)
        if slot is None:
            raise DomainError("INVALID_CHANNEL", f"Not an L1 channel: {channel}", retryable=False)

        info = self._library.get_document_file_info(actor, doc_id)
        if not info.pdf_rel_path or not info.file_sha256:
            self._tasks.fail_task(
                actor,
                task_id=task_id,
                fence=fence,
                error_code="PDF_NOT_AVAILABLE",
                error_safe_msg="PDF file not yet saved",
                retryable=False,
            )
            return None

        try:
            creds = self._identity.resolve_credentials(actor, slot)
        except DomainError as exc:
            self._tasks.fail_task(
                actor,
                task_id=task_id,
                fence=fence,
                error_code=exc.code,
                error_safe_msg=exc.message,
                blocked=True,
                projection=DocumentStatusProjection(
                    status_detail_patch={"l1_status": "blocked", "l1_error": exc.code}
                ),
            )
            return None

        pdf_path = self._library.resolve_pdf_path(actor, doc_id)
        storage_dir = self._identity.get_user_storage_dir(actor.user_id)

        # Load page geometries (from DB if L0 already ran, else extract via fitz)
        with open_tenant_session(self._factory, actor) as ts:
            if not self._tasks.check_fence_in_tx(ts, task_id=task_id, fence=fence):
                return None
            db_pages = self._repo.list_pdf_pages(ts, doc_id)
        if db_pages:
            pages = [
                PageGeometry(
                    page_no=p.page_no,
                    width_pt=p.width_pt,
                    height_pt=p.height_pt,
                    rotation=p.rotation,
                    cropbox=dict(p.cropbox_json or {}),
                    has_text_layer=p.has_text_layer,
                )
                for p in db_pages
            ]
        else:
            pages = _extract_pdf_geometries(pdf_path)

        checkpoint = self._tasks.get_checkpoint(actor, task_id)
        existing_rev_str = checkpoint.get("revision_id")
        revision_id = UUID(existing_rev_str) if isinstance(existing_rev_str, str) else new_id()
        existing_job_id = checkpoint.get("remote_job_id")
        existing_job_mode = str(checkpoint.get("remote_job_mode") or "batch")

        adapter_version = (
            self._mineru_parser.adapter_version
            if channel == "l1_mineru_vlm"
            else self._paddle_parser.adapter_version
        )
        now = utc_now()

        # Ensure a ParseRevisionModel exists for this L1 attempt
        with open_tenant_session(self._factory, actor) as ts:
            if not self._tasks.check_fence_in_tx(ts, task_id=task_id, fence=fence):
                return None
            rev_row = self._repo.get_revision(ts, revision_id)
            if rev_row is None:
                self._repo.create_revision(
                    ts,
                    ParseRevisionModel(
                        id=revision_id,
                        user_id=actor.user_id,
                        doc_id=doc_id,
                        channel=channel,
                        provider_model=creds.model_name,
                        adapter_version=adapter_version,
                        pdf_sha256=info.file_sha256,
                        status="running",
                        remote_job_id=str(existing_job_id) if existing_job_id else None,
                        quality_json={},
                        requested_by=requested_by,
                        created_at=now,
                    ),
                )

        try:
            # 1. Submit or resume from checkpoint remote_job_id (Architecture §5.1)
            if isinstance(existing_job_id, str) and existing_job_id:
                mode_lit: Literal["batch", "task", "paddle"]
                if existing_job_mode == "task":
                    mode_lit = "task"
                elif existing_job_mode == "paddle":
                    mode_lit = "paddle"
                else:
                    mode_lit = "batch"
                remote_job = RemoteJob(job_id=existing_job_id, mode=mode_lit)
            else:
                self._tasks.update_checkpoint(
                    actor,
                    task_id=task_id,
                    fence=fence,
                    patch={
                        "phase": "dispatching",
                        "channel": channel,
                        "revision_id": str(revision_id),
                    },
                )
                if channel == "l1_mineru_vlm":
                    remote_job = await self._mineru_parser.submit(
                        pdf_path=pdf_path,
                        filename=f"{info.storage_slug}.pdf",
                        data_id=str(doc_id),
                        creds=creds,
                        arxiv_id=info.arxiv_id,
                    )
                else:
                    remote_job = await self._paddle_parser.submit(
                        pdf_path=pdf_path,
                        filename=f"{info.storage_slug}.pdf",
                        creds=creds,
                    )
                with open_tenant_session(self._factory, actor) as ts:
                    rev_row = self._repo.get_revision(ts, revision_id)
                    if rev_row is not None:
                        rev_row.remote_job_id = remote_job.job_id
                        ts.raw.flush()
                self._tasks.update_checkpoint(
                    actor,
                    task_id=task_id,
                    fence=fence,
                    patch={
                        "phase": "polling",
                        "remote_job_id": remote_job.job_id,
                        "remote_job_mode": remote_job.mode,
                    },
                )

            # 2. Poll until terminal
            artifact_url = ""
            for _ in range(self._l1_max_polls):
                poll_res = (
                    await self._mineru_parser.poll(remote_job, creds)
                    if channel == "l1_mineru_vlm"
                    else await self._paddle_parser.poll(remote_job, creds)
                )
                if poll_res.state == "done":
                    artifact_url = poll_res.artifact_url or ""
                    break
                if poll_res.state == "failed":
                    raise DomainError(
                        "L1_PROVIDER_FAILED",
                        poll_res.error_message or f"{channel} remote job failed",
                        retryable=False,
                    )
                if self._l1_poll_interval > 0:
                    await asyncio.sleep(self._l1_poll_interval)
            else:
                raise DomainError(
                    "L1_POLL_TIMEOUT", f"{channel} remote job timed out", retryable=True
                )

            if not artifact_url:
                raise DomainError(
                    "L1_MISSING_ARTIFACT", f"{channel} returned empty artifact URL", retryable=False
                )

            # 3. Download and normalize
            parsed = (
                await self._mineru_parser.download_and_normalize(
                    artifact_url=artifact_url, pages=pages, creds=creds
                )
                if channel == "l1_mineru_vlm"
                else await self._paddle_parser.download_and_normalize(
                    artifact_url=artifact_url, pages=pages, creds=creds
                )
            )
        except DomainError as exc:
            self._handle_l1_failure(
                actor=actor,
                doc_id=doc_id,
                revision_id=revision_id,
                channel=channel,
                requested_by=requested_by,
                sha_hex=info.file_sha256.hex(),
                task_id=task_id,
                fence=fence,
                error_code=exc.code,
                error_msg=exc.message,
                retryable=exc.retryable,
            )
            return None

        # 4. Quality gate: reject whole-page missing or coverage < 90% (Architecture §5.2)
        coverage = float(parsed.quality.get("page_coverage_ratio", 0.0))
        missing_pages = list(parsed.quality.get("missing_pages") or [])
        if missing_pages or coverage < _MIN_L1_PAGE_COVERAGE or not parsed.blocks:
            with open_tenant_session(self._factory, actor) as ts:
                rev_row = self._repo.get_revision(ts, revision_id)
                if rev_row is not None:
                    rev_row.status = "rejected"
                    rev_row.quality_json = parsed.quality
                    rev_row.page_count = len(parsed.pages)
                    rev_row.block_count = len(parsed.blocks)
                    rev_row.error_code = "LOW_PAGE_COVERAGE"
                    rev_row.finished_at = utc_now()
                    ts.raw.flush()
            self._handle_l1_failure(
                actor=actor,
                doc_id=doc_id,
                revision_id=revision_id,
                channel=channel,
                requested_by=requested_by,
                sha_hex=info.file_sha256.hex(),
                task_id=task_id,
                fence=fence,
                error_code="LOW_PAGE_COVERAGE",
                error_msg=f"L1 coverage {coverage:.2%} rejected (missing pages: {missing_pages})",
                retryable=False,
                already_marked_status=True,
            )
            return None

        # 5. Persist blocks & enqueue build_chunks -> embed -> publish
        block_models, page_models = self._persist_parsed_blocks(
            actor=actor,
            doc_id=doc_id,
            revision_id=revision_id,
            storage_slug=info.storage_slug,
            storage_dir=storage_dir,
            parsed=parsed,
        )
        with open_tenant_session(self._factory, actor) as ts:
            if not self._tasks.check_fence_in_tx(ts, task_id=task_id, fence=fence):
                return None
            self._repo.upsert_pdf_pages(ts, page_models)
            rev_row = self._repo.get_revision(ts, revision_id)
            if rev_row is not None:
                rev_row.status = "succeeded"
                rev_row.provider_model = parsed.provider_model
                rev_row.quality_json = parsed.quality
                rev_row.page_count = len(parsed.pages)
                rev_row.block_count = len(block_models)
                rev_row.error_code = None
                rev_row.finished_at = utc_now()
                ts.raw.flush()
            self._repo.insert_blocks(ts, block_models)
            self._tasks.enqueue_in_tx(
                ts,
                kind="build_chunks",
                doc_id=doc_id,
                target_json={
                    "revision_id": str(revision_id),
                    "is_online": True,
                    "auto_publish": True,
                    "wait_for_embed": True,
                },
                dedupe_key=f"build_chunks:{doc_id}:{revision_id}:online",
                priority=52,
                parent_task_id=task_id,
            )

        self._tasks.complete_task(actor, task_id=task_id, fence=fence)
        return revision_id

    def _handle_l1_failure(
        self,
        *,
        actor: Actor,
        doc_id: UUID,
        revision_id: UUID,
        channel: ParserChannel,
        requested_by: str,
        sha_hex: str,
        task_id: UUID,
        fence: int,
        error_code: str,
        error_msg: str,
        retryable: bool,
        already_marked_status: bool = False,
    ) -> None:
        if not already_marked_status and not retryable:
            with open_tenant_session(self._factory, actor) as ts:
                rev_row = self._repo.get_revision(ts, revision_id)
                if rev_row is not None and rev_row.status == "running":
                    rev_row.status = "failed"
                    rev_row.error_code = error_code
                    rev_row.finished_at = utc_now()
                    ts.raw.flush()

        # Automatic failover: MinerU -> PaddleOCR-VL-1.8 when not retryable (or exhausted)
        should_failover = (
            channel == "l1_mineru_vlm"
            and requested_by == "auto"
            and not retryable
            and self._identity.has_model_configured(actor, "parser_paddle")
        )
        if should_failover:
            with open_tenant_session(self._factory, actor) as ts:
                self._tasks.enqueue_in_tx(
                    ts,
                    kind="parse_l1",
                    doc_id=doc_id,
                    target_json={"channel": "l1_paddle_vl", "requested_by": "failover"},
                    dedupe_key=f"parse_l1:{doc_id}:l1_paddle_vl:failover:{sha_hex}",
                    priority=50,
                    parent_task_id=task_id,
                )

        self._tasks.fail_task(
            actor,
            task_id=task_id,
            fence=fence,
            error_code=error_code,
            error_safe_msg=error_msg,
            retryable=retryable,
            projection=DocumentStatusProjection(
                status_detail_patch={
                    "l1_last_channel": channel,
                    "l1_error": error_code,
                    "l1_failover_triggered": should_failover,
                }
            ),
        )

    def execute_publish_revision(
        self,
        actor: Actor,
        *,
        doc_id: UUID,
        revision_id: UUID,
        task_id: UUID,
        fence: int,
        bm25_ready: bool = True,
        vector_status: str | None = None,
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

            # Priority rule: L0 never overwrites an already-published L1;
            # MinerU & Paddle race keeps first published unless user explicitly requested reparse.
            active_channel = cast(str | None, doc_row["active_channel"])
            active_rank = _channel_rank(active_channel)
            new_rank = _channel_rank(rev.channel)
            if rev.requested_by != "user" and (
                new_rank < active_rank
                or (new_rank == active_rank == 2 and doc_row["active_revision_id"] != revision_id)
            ):
                published = False
            else:
                # Anchor projection inside publish_revision transaction (Architecture §5.2, I4)
                rev_blocks = self._repo.list_blocks(ts, doc_id=doc_id, revision_id=revision_id)
                resolvable = [
                    ResolvableBlock(
                        block_id=b.id,
                        page_no=b.page_no,
                        order_index=b.order_index,
                        bbox=list(b.bbox_json or []),
                        text_en=b.text_en,
                    )
                    for b in rev_blocks
                ]
                self._anchoring.project_anchors_for_revision(
                    ts, doc_id=doc_id, revision_id=revision_id, blocks=resolvable
                )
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
                        bm25_status="ready" if bm25_ready else None,
                        vector_status=vector_status,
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
        if published and self._on_revision_published is not None:
            self._on_revision_published(actor, doc_id, revision_id)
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

    def get_revision_info(self, actor: Actor, revision_id: UUID) -> ParseRevisionDTO:
        with open_tenant_session(self._factory, actor) as ts:
            rev = self._repo.get_revision(ts, revision_id)
            if rev is None:
                raise DomainError("NOT_FOUND", "Parse revision not found", status_code=404)
            return _to_revision_dto(rev)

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
            items = [_to_block_dto(b, channel) for b in rows]
            return BlockListResponse(revision_id=rev.id, channel=channel, items=items)

    def get_blocks_for_revision(self, actor: Actor, revision_id: UUID) -> list[DocumentBlockDTO]:
        with open_tenant_session(self._factory, actor) as ts:
            rev = self._repo.get_revision(ts, revision_id)
            if rev is None:
                raise DomainError("NOT_FOUND", "Parse revision not found", status_code=404)
            rows = self._repo.list_blocks(ts, doc_id=rev.doc_id, revision_id=rev.id)
            channel = cast(ParserChannel, rev.channel)
            return [_to_block_dto(b, channel) for b in rows]

    def get_blocks_by_ids(
        self, actor: Actor, block_ids: list[UUID]
    ) -> dict[UUID, DocumentBlockDTO]:
        if not block_ids:
            return {}
        with open_tenant_session(self._factory, actor) as ts:
            rows = self._repo.list_blocks_by_ids(ts, block_ids)
            rev_ids = {r.revision_id for r in rows}
            channels: dict[UUID, ParserChannel] = {}
            for rid in rev_ids:
                rev = self._repo.get_revision(ts, rid)
                if rev is not None:
                    channels[rid] = cast(ParserChannel, rev.channel)
            return {r.id: _to_block_dto(r, channels.get(r.revision_id, "l0_pymupdf")) for r in rows}

    def request_reparse(
        self, actor: Actor, doc_id: UUID, *, channel: ParserChannel = "l0_pymupdf"
    ) -> ReparseResponse:
        info = self._library.get_document_file_info(actor, doc_id)
        if not info.pdf_rel_path or not info.file_sha256:
            raise DomainError("PDF_NOT_AVAILABLE", "PDF file is not available", status_code=400)
        slot = _slot_for_channel(channel)
        if slot is not None and not self._identity.has_model_configured(actor, slot):
            raise DomainError(
                "MODEL_NOT_CONFIGURED",
                f"Parser slot {slot!r} is not configured or disabled",
                status_code=400,
            )
        intent = new_id()
        with open_tenant_session(self._factory, actor) as ts:
            if channel == "l0_pymupdf":
                task = self._tasks.enqueue_in_tx(
                    ts,
                    kind="parse_l0",
                    doc_id=doc_id,
                    dedupe_key=f"parse_l0:{doc_id}:{intent}",
                    priority=10,
                    projection=DocumentStatusProjection(parse_status="pending"),
                )
            else:
                task = self._tasks.enqueue_in_tx(
                    ts,
                    kind="parse_l1",
                    doc_id=doc_id,
                    target_json={"channel": channel, "requested_by": "user"},
                    dedupe_key=f"parse_l1:{doc_id}:{channel}:{intent}",
                    priority=40,
                )
        return ReparseResponse(task_id=task.id, channel=channel, status=task.status)

    def resolve_block_asset_path(self, actor: Actor, doc_id: UUID, block_id: UUID) -> Path:
        with open_tenant_session(self._factory, actor) as ts:
            blk = self._repo.get_block(ts, doc_id=doc_id, block_id=block_id)
            if blk is None or not blk.region_image_rel_path:
                raise DomainError("NOT_FOUND", "Block asset not found", status_code=404)
            rel_path = blk.region_image_rel_path
        return self._library.resolve_region_image_path(actor, doc_id, rel_path)
