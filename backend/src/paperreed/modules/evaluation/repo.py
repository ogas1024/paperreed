from __future__ import annotations

from uuid import UUID

from sqlalchemy import select

from paperreed.core.db import TenantSession
from paperreed.modules.evaluation.models import EvalSnapshotMemberModel, EvalSnapshotModel


class EvaluationRepo:
    def get_snapshot_by_name(self, ts: TenantSession, name: str) -> EvalSnapshotModel | None:
        stmt = select(EvalSnapshotModel).where(
            EvalSnapshotModel.user_id == ts.actor.user_id,
            EvalSnapshotModel.name == name,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def get_snapshot_by_id(self, ts: TenantSession, snapshot_id: UUID) -> EvalSnapshotModel | None:
        stmt = select(EvalSnapshotModel).where(
            EvalSnapshotModel.user_id == ts.actor.user_id,
            EvalSnapshotModel.id == snapshot_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def create_snapshot(
        self,
        ts: TenantSession,
        snapshot: EvalSnapshotModel,
        members: list[EvalSnapshotMemberModel],
    ) -> EvalSnapshotModel:
        ts.raw.add(snapshot)
        ts.raw.flush()
        if members:
            ts.raw.add_all(members)
            ts.raw.flush()
        return snapshot

    def list_snapshot_members(
        self, ts: TenantSession, snapshot_id: UUID
    ) -> list[EvalSnapshotMemberModel]:
        stmt = select(EvalSnapshotMemberModel).where(
            EvalSnapshotMemberModel.user_id == ts.actor.user_id,
            EvalSnapshotMemberModel.snapshot_id == snapshot_id,
        )
        return list(ts.raw.execute(stmt).scalars().all())
