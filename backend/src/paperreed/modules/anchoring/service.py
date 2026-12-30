from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import fitz
from sqlalchemy.orm import Session, sessionmaker

from paperreed.core.db import Actor, TenantSession, open_tenant_session
from paperreed.core.storage import DomainError, TenantStorage, new_id, utc_now
from paperreed.modules.anchoring.models import (
    AnchorModel,
    AnchorProjectionModel,
    AnnotationModel,
)
from paperreed.modules.anchoring.repo import AnchoringRepo
from paperreed.modules.anchoring.resolver import (
    RESOLVER_VERSION,
    QuoteResolution,
    ResolvableBlock,
    resolve_quote_in_blocks,
)
from paperreed.modules.anchoring.schemas import (
    AnchorCarrier,
    AnchorCreateRequest,
    AnchorDTO,
    AnchorLocateResponse,
    AnchorPrecision,
    AnnotationColor,
    AnnotationCreateRequest,
    AnnotationDTO,
    AnnotationListResponse,
    AnnotationUpdateRequest,
    LocateView,
)
from paperreed.modules.identity.service import IdentityService
from paperreed.modules.library.service import LibraryService

BlockLoader = Callable[[Actor, UUID], list[ResolvableBlock]]


def _validate_bbox_list(bbox_list: list[list[float]]) -> list[list[float]]:
    if not bbox_list:
        raise DomainError("INVALID_BBOX", "bbox_list must contain at least one rectangle", 400)
    cleaned: list[list[float]] = []
    for box in bbox_list:
        if len(box) != 4:
            raise DomainError("INVALID_BBOX", "Each bbox must have 4 coordinates", 400)
        x0, y0, x1, y1 = (float(v) for v in box)
        if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
            raise DomainError(
                "INVALID_BBOX",
                "Normalized bbox coordinates must satisfy 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1",
                400,
            )
        cleaned.append([round(x0, 6), round(y0, 6), round(x1, 6), round(y1, 6)])
    return cleaned


def _to_anchor_dto(row: AnchorModel) -> AnchorDTO:
    return AnchorDTO(
        id=row.id,
        doc_id=row.doc_id,
        carrier=cast(AnchorCarrier, row.carrier),
        origin_revision_id=row.origin_revision_id,
        origin_block_id=row.origin_block_id,
        page_no=row.page_no,
        bbox_list=[list(b) for b in (row.bbox_list_json or [])],
        start_offset=row.start_offset,
        end_offset=row.end_offset,
        text_quote=row.text_quote,
        prefix=row.prefix,
        suffix=row.suffix,
        zh_quote=row.zh_quote,
        region_image_url=(f"/api/v1/anchors/{row.id}/image" if row.region_image_rel_path else None),
        created_at=row.created_at,
    )


def _first_y0(anchor: AnchorModel) -> float:
    boxes = anchor.bbox_list_json or []
    if boxes and len(boxes[0]) >= 2:
        return float(boxes[0][1])
    return 0.0


class AnchoringService:
    """Anchoring, AnchorResolver v1 revision projection, and permanent annotations service."""

    resolver_version: str = RESOLVER_VERSION

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session] | None = None,
        storage: TenantStorage | None = None,
        identity_service: IdentityService | None = None,
        library_service: LibraryService | None = None,
    ) -> None:
        self._factory = session_factory
        self._storage = storage
        self._identity = identity_service
        self._library = library_service
        self._repo = AnchoringRepo()
        self._block_loader: BlockLoader | None = None

    def set_block_loader(self, loader: BlockLoader) -> None:
        """Wire block loading from ParsingService without circular module dependency."""
        self._block_loader = loader

    def _require_factory(self) -> sessionmaker[Session]:
        if self._factory is None:
            raise DomainError("SERVICE_NOT_CONFIGURED", "AnchoringService missing session_factory")
        return self._factory

    def _require_library(self) -> LibraryService:
        if self._library is None:
            raise DomainError("SERVICE_NOT_CONFIGURED", "AnchoringService missing library_service")
        return self._library

    def resolve_quote(
        self,
        blocks: list[ResolvableBlock],
        *,
        page_no: int,
        quote: str,
        prefix: str = "",
        suffix: str = "",
        bbox_list: list[list[float]] | None = None,
    ) -> QuoteResolution:
        return resolve_quote_in_blocks(
            blocks,
            page_no=page_no,
            quote=quote,
            prefix=prefix,
            suffix=suffix,
            bbox_list=bbox_list,
        )

    def _render_region_crop(
        self,
        actor: Actor,
        *,
        doc_id: UUID,
        anchor_id: UUID,
        page_no: int,
        bbox_list: list[list[float]],
    ) -> str | None:
        if self._storage is None or self._identity is None or self._library is None:
            return None
        try:
            pdf_path = self._library.resolve_pdf_path(actor, doc_id)
        except DomainError:
            return None

        x0 = min(b[0] for b in bbox_list)
        y0 = min(b[1] for b in bbox_list)
        x1 = max(b[2] for b in bbox_list)
        y1 = max(b[3] for b in bbox_list)

        doc: Any = fitz.open(str(pdf_path))
        try:
            if page_no < 1 or page_no > len(doc):
                return None
            page: Any = doc[page_no - 1]
            rect = page.rect
            clip = fitz.Rect(
                rect.x0 + x0 * rect.width,
                rect.y0 + y0 * rect.height,
                rect.x0 + x1 * rect.width,
                rect.y0 + y1 * rect.height,
            )
            pix: Any = page.get_pixmap(matrix=fitz.Matrix(2.0, 2.0), clip=clip, alpha=False)
            data = bytes(pix.tobytes("png"))
        finally:
            doc.close()

        rel_path = f"anchors/{anchor_id}.png"
        storage_dir = self._identity.get_user_storage_dir(actor.user_id)
        self._storage.atomic_write_bytes(storage_dir, rel_path, data)
        return rel_path

    # --- Anchor CRUD & Projection ---

    def create(self, actor: Actor, req: AnchorCreateRequest) -> AnchorDTO:
        """Create a standalone (temporary) anchor; does NOT insert into annotations."""
        factory = self._require_factory()
        library = self._require_library()
        doc_info = library.get_document_file_info(actor, req.doc_id)
        cleaned_boxes = _validate_bbox_list(req.bbox_list)

        if (
            req.start_offset is not None
            and req.end_offset is not None
            and req.end_offset < req.start_offset
        ):
            raise DomainError("INVALID_OFFSET", "end_offset must be >= start_offset", 400)

        origin_rev_id = req.origin_revision_id or doc_info.active_revision_id
        origin_block_id = req.origin_block_id
        text_quote = req.text_quote
        zh_quote = req.zh_quote
        start_offset = req.start_offset
        end_offset = req.end_offset

        if (
            req.carrier in ("structured_en", "structured_zh")
            and origin_block_id is not None
            and origin_rev_id is not None
            and self._block_loader is not None
        ):
            blocks = self._block_loader(actor, origin_rev_id)
            blk = next((b for b in blocks if b.block_id == origin_block_id), None)
            if blk is None:
                raise DomainError(
                    "BLOCK_NOT_FOUND",
                    "origin_block_id does not belong to target revision",
                    400,
                )
            if req.carrier == "structured_zh":
                # §5.8: Chinese selection always anchors back to original English block & PDF page
                if not zh_quote and text_quote and text_quote not in blk.text_en:
                    zh_quote = text_quote
                text_quote = blk.text_en
                start_offset = None
                end_offset = None
            elif start_offset is not None and end_offset is not None:
                if end_offset > len(blk.text_en):
                    raise DomainError(
                        "INVALID_OFFSET",
                        "Anchor offsets exceed block text_en code-point length",
                        400,
                    )
                if not text_quote:
                    text_quote = blk.text_en[start_offset:end_offset]
            elif text_quote:
                resolved = self.resolve_quote(
                    [blk],
                    page_no=blk.page_no,
                    quote=text_quote,
                    prefix=req.prefix,
                    suffix=req.suffix,
                )
                if resolved.precision == "exact":
                    start_offset = resolved.start_offset
                    end_offset = resolved.end_offset

        anchor_id = new_id()
        region_rel_path: str | None = None
        if req.carrier == "pdf_region" and req.capture_region_image:
            region_rel_path = self._render_region_crop(
                actor,
                doc_id=req.doc_id,
                anchor_id=anchor_id,
                page_no=req.page_no,
                bbox_list=cleaned_boxes,
            )

        now = utc_now()
        row = AnchorModel(
            id=anchor_id,
            user_id=actor.user_id,
            doc_id=req.doc_id,
            carrier=req.carrier,
            origin_revision_id=origin_rev_id,
            origin_block_id=origin_block_id,
            page_no=req.page_no,
            bbox_list_json=cleaned_boxes,
            parts_json=[],
            start_offset=start_offset,
            end_offset=end_offset,
            text_quote=text_quote,
            prefix=req.prefix,
            suffix=req.suffix,
            zh_quote=zh_quote,
            region_image_rel_path=region_rel_path,
            created_at=now,
        )

        with open_tenant_session(factory, actor) as ts:
            self._repo.create_anchor(ts, row)
            # If created on a structured block with exact offsets, seed projection immediately
            if (
                origin_rev_id is not None
                and origin_block_id is not None
                and req.carrier in ("structured_en", "structured_zh")
            ):
                prec: AnchorPrecision = (
                    "exact" if (start_offset is not None and end_offset is not None) else "block"
                )
                self._repo.upsert_projection(
                    ts,
                    AnchorProjectionModel(
                        user_id=actor.user_id,
                        anchor_id=anchor_id,
                        revision_id=origin_rev_id,
                        part_no=0,
                        block_id=origin_block_id,
                        start_offset=start_offset,
                        end_offset=end_offset,
                        precision=prec,
                        score=1.0,
                        resolver_version=self.resolver_version,
                        created_at=now,
                    ),
                )
            dto = _to_anchor_dto(row)

        return dto

    def get_anchors_by_ids(self, actor: Actor, anchor_ids: list[UUID]) -> list[AnchorDTO]:
        factory = self._require_factory()
        with open_tenant_session(factory, actor) as ts:
            rows = self._repo.list_anchors_by_ids(ts, anchor_ids)
            return [_to_anchor_dto(r) for r in rows]

    def resolve_anchor_image_path(self, actor: Actor, anchor_id: UUID) -> Path:
        factory = self._require_factory()
        if self._storage is None or self._identity is None:
            raise DomainError("SERVICE_NOT_CONFIGURED", "Storage not configured", 500)
        with open_tenant_session(factory, actor) as ts:
            anchor = self._repo.get_anchor(ts, anchor_id)
            if anchor is None or not anchor.region_image_rel_path:
                raise DomainError("NOT_FOUND", "Anchor region image not found", 404)
            rel_path = anchor.region_image_rel_path
        storage_dir = self._identity.get_user_storage_dir(actor.user_id)
        path = self._storage.resolve_safe_path(storage_dir, rel_path)
        if not path.is_file():
            raise DomainError("NOT_FOUND", "Anchor region image missing on disk", 404)
        return path

    def project_anchors_for_revision(
        self,
        ts: TenantSession,
        *,
        doc_id: UUID,
        revision_id: UUID,
        blocks: list[ResolvableBlock] | None = None,
    ) -> int:
        """Project all referenced anchors for doc_id onto revision_id inside publish_revision tx."""
        anchors = self._repo.list_referenced_anchors_for_doc(ts, doc_id)
        if not anchors:
            return 0
        target_blocks = blocks or []
        now = utc_now()
        count = 0
        for anchor in anchors:
            res = self.resolve_quote(
                target_blocks,
                page_no=anchor.page_no,
                quote=anchor.text_quote,
                prefix=anchor.prefix,
                suffix=anchor.suffix,
                bbox_list=anchor.bbox_list_json or None,
            )
            self._repo.upsert_projection(
                ts,
                AnchorProjectionModel(
                    user_id=ts.actor.user_id,
                    anchor_id=anchor.id,
                    revision_id=revision_id,
                    part_no=0,
                    block_id=res.block_id,
                    start_offset=res.start_offset,
                    end_offset=res.end_offset,
                    precision=res.precision,
                    score=res.score,
                    resolver_version=self.resolver_version,
                    created_at=now,
                ),
            )
            count += 1
        return count

    def _locate_structured_in_session(
        self,
        actor: Actor,
        ts: TenantSession,
        anchor: AnchorModel,
        target_rev_id: UUID | None,
        blocks_cache: dict[UUID, list[ResolvableBlock]],
    ) -> AnchorLocateResponse:
        region_url = f"/api/v1/anchors/{anchor.id}/image" if anchor.region_image_rel_path else None
        if target_rev_id is None:
            return AnchorLocateResponse(
                anchor_id=anchor.id,
                doc_id=anchor.doc_id,
                view="structured",
                precision="page",
                revision_id=None,
                page_no=anchor.page_no,
                bbox_list=[list(b) for b in (anchor.bbox_list_json or [])],
                text_quote=anchor.text_quote,
                resolver_version=self.resolver_version,
                region_image_url=region_url,
            )

        proj = self._repo.get_projection(
            ts,
            anchor_id=anchor.id,
            revision_id=target_rev_id,
            resolver_version=self.resolver_version,
        )
        if proj is None:
            # Lazy resolution on read per Architecture §5.2
            if target_rev_id not in blocks_cache:
                blocks_cache[target_rev_id] = (
                    self._block_loader(actor, target_rev_id) if self._block_loader else []
                )
            res = self.resolve_quote(
                blocks_cache[target_rev_id],
                page_no=anchor.page_no,
                quote=anchor.text_quote,
                prefix=anchor.prefix,
                suffix=anchor.suffix,
                bbox_list=anchor.bbox_list_json or None,
            )
            proj = AnchorProjectionModel(
                user_id=actor.user_id,
                anchor_id=anchor.id,
                revision_id=target_rev_id,
                part_no=0,
                block_id=res.block_id,
                start_offset=res.start_offset,
                end_offset=res.end_offset,
                precision=res.precision,
                score=res.score,
                resolver_version=self.resolver_version,
                created_at=utc_now(),
            )
            self._repo.upsert_projection(ts, proj)

        return AnchorLocateResponse(
            anchor_id=anchor.id,
            doc_id=anchor.doc_id,
            view="structured",
            precision=cast(AnchorPrecision, proj.precision),
            revision_id=target_rev_id,
            page_no=anchor.page_no,
            bbox_list=[list(b) for b in (anchor.bbox_list_json or [])],
            block_id=proj.block_id,
            start_offset=proj.start_offset,
            end_offset=proj.end_offset,
            text_quote=anchor.text_quote,
            score=proj.score,
            resolver_version=proj.resolver_version,
            region_image_url=region_url,
        )

    def locate(
        self,
        actor: Actor,
        anchor_id: UUID,
        *,
        view: LocateView = "pdf",
        revision_id: UUID | None = None,
    ) -> AnchorLocateResponse:
        """Locate an anchor in PDF view (never degrades) or structured view (lazy projection)."""
        factory = self._require_factory()
        library = self._require_library()
        with open_tenant_session(factory, actor) as ts:
            anchor = self._repo.get_anchor(ts, anchor_id)
            if anchor is None:
                raise DomainError("NOT_FOUND", "Anchor not found", status_code=404)
            doc_id = anchor.doc_id

            if view == "pdf":
                return AnchorLocateResponse(
                    anchor_id=anchor.id,
                    doc_id=doc_id,
                    view="pdf",
                    precision="exact",
                    revision_id=anchor.origin_revision_id,
                    page_no=anchor.page_no,
                    bbox_list=[list(b) for b in (anchor.bbox_list_json or [])],
                    block_id=anchor.origin_block_id,
                    start_offset=anchor.start_offset,
                    end_offset=anchor.end_offset,
                    text_quote=anchor.text_quote,
                    score=1.0,
                    resolver_version=self.resolver_version,
                    region_image_url=(
                        f"/api/v1/anchors/{anchor.id}/image"
                        if anchor.region_image_rel_path
                        else None
                    ),
                )

            doc_info = library.get_document_file_info(actor, doc_id)
            target_rev_id = revision_id or doc_info.active_revision_id
            return self._locate_structured_in_session(
                actor, ts, anchor, target_rev_id, blocks_cache={}
            )

    # --- Annotations CRUD (ANN-001) ---

    def list_annotations(self, actor: Actor, doc_id: UUID) -> AnnotationListResponse:
        factory = self._require_factory()
        library = self._require_library()
        doc_info = library.get_document_file_info(actor, doc_id)
        blocks_cache: dict[UUID, list[ResolvableBlock]] = {}

        with open_tenant_session(factory, actor) as ts:
            pairs = self._repo.list_annotations_for_doc(ts, doc_id)
            pairs.sort(key=lambda pair: (pair[1].page_no, _first_y0(pair[1]), pair[0].created_at))
            items: list[AnnotationDTO] = []
            for ann, anchor in pairs:
                proj = self._locate_structured_in_session(
                    actor, ts, anchor, doc_info.active_revision_id, blocks_cache=blocks_cache
                )
                items.append(
                    AnnotationDTO(
                        id=ann.id,
                        doc_id=ann.doc_id,
                        anchor_id=ann.anchor_id,
                        color=cast(AnnotationColor, ann.color),
                        comment_md=ann.comment_md,
                        revision=ann.revision,
                        anchor=_to_anchor_dto(anchor),
                        projection=proj,
                        created_at=ann.created_at,
                        updated_at=ann.updated_at,
                    )
                )
        return AnnotationListResponse(items=items)

    def create_annotation(
        self, actor: Actor, doc_id: UUID, req: AnnotationCreateRequest
    ) -> AnnotationDTO:
        factory = self._require_factory()
        library = self._require_library()
        doc_info = library.get_document_file_info(actor, doc_id)

        if req.anchor_id is None and req.anchor is None:
            raise DomainError(
                "INVALID_ANNOTATION",
                "Either anchor_id or inline anchor payload must be provided",
                400,
            )

        anchor_id: UUID
        if req.anchor_id is not None:
            anchor_id = req.anchor_id
        else:
            assert req.anchor is not None
            if req.anchor.doc_id != doc_id:
                raise DomainError(
                    "DOC_MISMATCH",
                    "Inline anchor doc_id must match path doc_id",
                    400,
                )
            created_anchor = self.create(actor, req.anchor)
            anchor_id = created_anchor.id

        now = utc_now()
        with open_tenant_session(factory, actor) as ts:
            anchor = self._repo.get_anchor(ts, anchor_id)
            if anchor is None or anchor.doc_id != doc_id:
                raise DomainError("NOT_FOUND", "Anchor not found for document", 404)

            existing = self._repo.get_annotation_by_anchor(ts, anchor_id)
            if existing is not None:
                existing.color = req.color
                existing.comment_md = req.comment_md
                existing.revision += 1
                existing.updated_at = now
                ts.raw.flush()
                ann = existing
            else:
                ann = AnnotationModel(
                    id=new_id(),
                    user_id=actor.user_id,
                    doc_id=doc_id,
                    anchor_id=anchor_id,
                    color=req.color,
                    comment_md=req.comment_md,
                    revision=1,
                    created_at=now,
                    updated_at=now,
                )
                self._repo.create_annotation(ts, ann)

            proj = self._locate_structured_in_session(
                actor, ts, anchor, doc_info.active_revision_id, blocks_cache={}
            )
            return AnnotationDTO(
                id=ann.id,
                doc_id=ann.doc_id,
                anchor_id=ann.anchor_id,
                color=cast(AnnotationColor, ann.color),
                comment_md=ann.comment_md,
                revision=ann.revision,
                anchor=_to_anchor_dto(anchor),
                projection=proj,
                created_at=ann.created_at,
                updated_at=ann.updated_at,
            )

    def update_annotation(
        self,
        actor: Actor,
        annotation_id: UUID,
        req: AnnotationUpdateRequest,
        *,
        if_match: int | None = None,
    ) -> AnnotationDTO:
        factory = self._require_factory()
        library = self._require_library()
        with open_tenant_session(factory, actor) as ts:
            ann = self._repo.get_annotation(ts, annotation_id)
            if ann is None:
                raise DomainError("NOT_FOUND", "Annotation not found", 404)
            if if_match is not None and ann.revision != if_match:
                raise DomainError(
                    "REVISION_CONFLICT",
                    f"Annotation revision mismatch (expected {ann.revision})",
                    status_code=409,
                )
            if req.color is not None:
                ann.color = req.color
            if req.comment_md is not None:
                ann.comment_md = req.comment_md
            ann.revision += 1
            ann.updated_at = utc_now()
            ts.raw.flush()

            anchor = self._repo.get_anchor(ts, ann.anchor_id)
            if anchor is None:
                raise DomainError("NOT_FOUND", "Anchor not found", 404)
            doc_info = library.get_document_file_info(actor, ann.doc_id)
            proj = self._locate_structured_in_session(
                actor, ts, anchor, doc_info.active_revision_id, blocks_cache={}
            )
            return AnnotationDTO(
                id=ann.id,
                doc_id=ann.doc_id,
                anchor_id=ann.anchor_id,
                color=cast(AnnotationColor, ann.color),
                comment_md=ann.comment_md,
                revision=ann.revision,
                anchor=_to_anchor_dto(anchor),
                projection=proj,
                created_at=ann.created_at,
                updated_at=ann.updated_at,
            )

    def delete_annotation(self, actor: Actor, annotation_id: UUID) -> None:
        factory = self._require_factory()
        with open_tenant_session(factory, actor) as ts:
            ann = self._repo.get_annotation(ts, annotation_id)
            if ann is None:
                raise DomainError("NOT_FOUND", "Annotation not found", 404)
            self._repo.delete_annotation(ts, ann)
