from __future__ import annotations

from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from paperreed.core.db import TenantSession
from paperreed.modules.anchoring.models import (
    AnchorModel,
    AnchorProjectionModel,
    AnnotationModel,
)


class AnchoringRepo:
    def create_anchor(self, ts: TenantSession, row: AnchorModel) -> AnchorModel:
        ts.raw.add(row)
        ts.raw.flush()
        return row

    def get_anchor(self, ts: TenantSession, anchor_id: UUID) -> AnchorModel | None:
        stmt = select(AnchorModel).where(
            AnchorModel.user_id == ts.actor.user_id,
            AnchorModel.id == anchor_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def list_anchors_by_ids(self, ts: TenantSession, anchor_ids: list[UUID]) -> list[AnchorModel]:
        if not anchor_ids:
            return []
        stmt = select(AnchorModel).where(
            AnchorModel.user_id == ts.actor.user_id,
            AnchorModel.id.in_(anchor_ids),
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def list_referenced_anchors_for_doc(self, ts: TenantSession, doc_id: UUID) -> list[AnchorModel]:
        """Collect all referenced anchors for a document."""
        sql = text(
            """
            SELECT DISTINCT a.id
            FROM anchors a
            WHERE a.user_id = :uid AND a.doc_id = :doc_id
              AND (
                EXISTS (
                    SELECT 1 FROM annotations an
                    WHERE an.user_id = :uid AND an.anchor_id = a.id
                )
                OR EXISTS (
                    SELECT 1 FROM message_anchors ma
                    WHERE ma.user_id = :uid AND ma.anchor_id = a.id
                )
                OR EXISTS (
                    SELECT 1 FROM citations c
                    WHERE c.user_id = :uid AND c.anchor_id = a.id
                )
                OR EXISTS (
                    SELECT 1 FROM chat_sessions cs
                    WHERE cs.user_id = :uid AND cs.origin_anchor_id = a.id
                )
                OR EXISTS (
                    SELECT 1 FROM ai_summaries s,
                         jsonb_array_elements(s.citations_json) AS elem
                    WHERE s.user_id = :uid
                      AND s.doc_id = :doc_id
                      AND elem->>'anchor_id' = a.id::text
                )
              )
            """
        )
        ids = [
            UUID(str(row[0]))
            for row in ts.raw.execute(sql, {"uid": ts.actor.user_id, "doc_id": doc_id}).all()
        ]
        if not ids:
            return []
        return self.list_anchors_by_ids(ts, ids)

    def get_projection(
        self,
        ts: TenantSession,
        *,
        anchor_id: UUID,
        revision_id: UUID,
        resolver_version: str,
        part_no: int = 0,
    ) -> AnchorProjectionModel | None:
        stmt = select(AnchorProjectionModel).where(
            AnchorProjectionModel.user_id == ts.actor.user_id,
            AnchorProjectionModel.anchor_id == anchor_id,
            AnchorProjectionModel.revision_id == revision_id,
            AnchorProjectionModel.part_no == part_no,
            AnchorProjectionModel.resolver_version == resolver_version,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def upsert_projection(self, ts: TenantSession, row: AnchorProjectionModel) -> None:
        stmt = (
            pg_insert(AnchorProjectionModel)
            .values(
                user_id=row.user_id,
                anchor_id=row.anchor_id,
                revision_id=row.revision_id,
                part_no=row.part_no,
                block_id=row.block_id,
                start_offset=row.start_offset,
                end_offset=row.end_offset,
                precision=row.precision,
                score=row.score,
                resolver_version=row.resolver_version,
                created_at=row.created_at,
            )
            .on_conflict_do_update(
                index_elements=["user_id", "anchor_id", "revision_id", "part_no"],
                set_={
                    "block_id": row.block_id,
                    "start_offset": row.start_offset,
                    "end_offset": row.end_offset,
                    "precision": row.precision,
                    "score": row.score,
                    "resolver_version": row.resolver_version,
                    "created_at": row.created_at,
                },
            )
        )
        ts.raw.execute(stmt)
        ts.raw.flush()

    def create_annotation(self, ts: TenantSession, row: AnnotationModel) -> AnnotationModel:
        ts.raw.add(row)
        ts.raw.flush()
        return row

    def get_annotation(self, ts: TenantSession, annotation_id: UUID) -> AnnotationModel | None:
        stmt = select(AnnotationModel).where(
            AnnotationModel.user_id == ts.actor.user_id,
            AnnotationModel.id == annotation_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def get_annotation_by_anchor(
        self, ts: TenantSession, anchor_id: UUID
    ) -> AnnotationModel | None:
        stmt = select(AnnotationModel).where(
            AnnotationModel.user_id == ts.actor.user_id,
            AnnotationModel.anchor_id == anchor_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def list_annotations_for_doc(
        self, ts: TenantSession, doc_id: UUID
    ) -> list[tuple[AnnotationModel, AnchorModel]]:
        stmt = (
            select(AnnotationModel, AnchorModel)
            .join(
                AnchorModel,
                (AnchorModel.user_id == AnnotationModel.user_id)
                & (AnchorModel.id == AnnotationModel.anchor_id),
            )
            .where(
                AnnotationModel.user_id == ts.actor.user_id,
                AnnotationModel.doc_id == doc_id,
            )
        )
        rows = list(ts.raw.execute(stmt).all())
        return [(r[0], r[1]) for r in rows]

    def delete_annotation(self, ts: TenantSession, row: AnnotationModel) -> None:
        ts.raw.delete(row)
        ts.raw.flush()
