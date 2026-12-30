from __future__ import annotations

from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from paperreed.core.db import TenantSession
from paperreed.modules.translation.models import TranslatedBlockModel, TranslationArtifactModel


class TranslationRepo:
    def get_artifact_by_doc(
        self, ts: TenantSession, doc_id: UUID
    ) -> TranslationArtifactModel | None:
        stmt = select(TranslationArtifactModel).where(
            TranslationArtifactModel.user_id == ts.actor.user_id,
            TranslationArtifactModel.doc_id == doc_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def get_artifact(self, ts: TenantSession, artifact_id: UUID) -> TranslationArtifactModel | None:
        stmt = select(TranslationArtifactModel).where(
            TranslationArtifactModel.user_id == ts.actor.user_id,
            TranslationArtifactModel.id == artifact_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def save_artifact(
        self, ts: TenantSession, row: TranslationArtifactModel
    ) -> TranslationArtifactModel:
        ts.raw.add(row)
        ts.raw.flush()
        return row

    def list_blocks(self, ts: TenantSession, artifact_id: UUID) -> list[TranslatedBlockModel]:
        stmt = select(TranslatedBlockModel).where(
            TranslatedBlockModel.user_id == ts.actor.user_id,
            TranslatedBlockModel.artifact_id == artifact_id,
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def upsert_block(self, ts: TenantSession, row: TranslatedBlockModel) -> None:
        stmt = pg_insert(TranslatedBlockModel).values(
            user_id=row.user_id,
            artifact_id=row.artifact_id,
            block_id=row.block_id,
            source_sha256=row.source_sha256,
            text_zh=row.text_zh,
            status=row.status,
            flags_json=row.flags_json,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["user_id", "artifact_id", "block_id"],
            set_={
                "source_sha256": stmt.excluded.source_sha256,
                "text_zh": stmt.excluded.text_zh,
                "status": stmt.excluded.status,
                "flags_json": stmt.excluded.flags_json,
            },
        )
        ts.raw.execute(stmt)

    def clear_blocks(self, ts: TenantSession, artifact_id: UUID) -> None:
        stmt = delete(TranslatedBlockModel).where(
            TranslatedBlockModel.user_id == ts.actor.user_id,
            TranslatedBlockModel.artifact_id == artifact_id,
        )
        ts.raw.execute(stmt)
