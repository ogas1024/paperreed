from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from paperreed.core.db import TenantSession
from paperreed.modules.parsing.models import DocumentBlockModel, ParseRevisionModel, PdfPageModel


class ParsingRepo:
    def upsert_pdf_pages(self, ts: TenantSession, pages: list[PdfPageModel]) -> None:
        for p in pages:
            stmt = (
                pg_insert(PdfPageModel)
                .values(
                    user_id=p.user_id,
                    doc_id=p.doc_id,
                    page_no=p.page_no,
                    width_pt=p.width_pt,
                    height_pt=p.height_pt,
                    rotation=p.rotation,
                    cropbox_json=p.cropbox_json,
                    has_text_layer=p.has_text_layer,
                )
                .on_conflict_do_update(
                    index_elements=["user_id", "doc_id", "page_no"],
                    set_={
                        "width_pt": p.width_pt,
                        "height_pt": p.height_pt,
                        "rotation": p.rotation,
                        "cropbox_json": p.cropbox_json,
                        "has_text_layer": p.has_text_layer,
                    },
                )
            )
            ts.raw.execute(stmt)

    def create_revision(self, ts: TenantSession, rev: ParseRevisionModel) -> ParseRevisionModel:
        ts.raw.add(rev)
        ts.raw.flush()
        return rev

    def insert_blocks(self, ts: TenantSession, blocks: list[DocumentBlockModel]) -> None:
        ts.raw.add_all(blocks)
        ts.raw.flush()

    def get_revision(self, ts: TenantSession, revision_id: UUID) -> ParseRevisionModel | None:
        stmt = select(ParseRevisionModel).where(
            ParseRevisionModel.user_id == ts.actor.user_id,
            ParseRevisionModel.id == revision_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def list_revisions(self, ts: TenantSession, doc_id: UUID) -> list[ParseRevisionModel]:
        stmt = (
            select(ParseRevisionModel)
            .where(
                ParseRevisionModel.user_id == ts.actor.user_id,
                ParseRevisionModel.doc_id == doc_id,
            )
            .order_by(ParseRevisionModel.created_at.desc())
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def list_blocks(
        self, ts: TenantSession, *, doc_id: UUID, revision_id: UUID
    ) -> list[DocumentBlockModel]:
        stmt = (
            select(DocumentBlockModel)
            .where(
                DocumentBlockModel.user_id == ts.actor.user_id,
                DocumentBlockModel.doc_id == doc_id,
                DocumentBlockModel.revision_id == revision_id,
            )
            .order_by(DocumentBlockModel.order_index.asc())
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def list_blocks_by_ids(
        self, ts: TenantSession, block_ids: list[UUID]
    ) -> list[DocumentBlockModel]:
        if not block_ids:
            return []
        stmt = select(DocumentBlockModel).where(
            DocumentBlockModel.user_id == ts.actor.user_id,
            DocumentBlockModel.id.in_(block_ids),
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def list_pdf_pages(self, ts: TenantSession, doc_id: UUID) -> list[PdfPageModel]:
        stmt = (
            select(PdfPageModel)
            .where(
                PdfPageModel.user_id == ts.actor.user_id,
                PdfPageModel.doc_id == doc_id,
            )
            .order_by(PdfPageModel.page_no.asc())
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def get_block(
        self, ts: TenantSession, *, doc_id: UUID, block_id: UUID
    ) -> DocumentBlockModel | None:
        stmt = select(DocumentBlockModel).where(
            DocumentBlockModel.user_id == ts.actor.user_id,
            DocumentBlockModel.doc_id == doc_id,
            DocumentBlockModel.id == block_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def lock_document_for_publish(self, ts: TenantSession, doc_id: UUID) -> dict[str, Any] | None:
        row = (
            ts.raw.execute(
                text(
                    "SELECT d.id, d.lifecycle, d.trashed_at, d.file_sha256, d.active_revision_id, "
                    "r.channel AS active_channel "
                    "FROM documents d "
                    "LEFT JOIN parse_revisions r "
                    "  ON r.user_id = d.user_id AND r.id = d.active_revision_id "
                    "WHERE d.user_id = :uid AND d.id = :did "
                    "FOR UPDATE OF d"
                ),
                {"uid": ts.actor.user_id, "did": doc_id},
            )
            .mappings()
            .first()
        )
        return dict(row) if row is not None else None

    def set_active_revision(
        self, ts: TenantSession, *, doc_id: UUID, revision_id: UUID, page_count: int | None
    ) -> None:
        ts.raw.execute(
            text(
                "UPDATE documents "
                "SET active_revision_id = :rev, page_count = COALESCE(:pc, page_count), "
                "    updated_at = now() "
                "WHERE user_id = :uid AND id = :did"
            ),
            {
                "uid": ts.actor.user_id,
                "did": doc_id,
                "rev": revision_id,
                "pc": page_count,
            },
        )
