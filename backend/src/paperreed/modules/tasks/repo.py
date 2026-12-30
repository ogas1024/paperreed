from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, cast
from uuid import UUID

from sqlalchemy import CursorResult, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from paperreed.core.db import TenantSession
from paperreed.modules.tasks.models import BackgroundTaskModel
from paperreed.modules.tasks.schemas import ClaimedTaskRef, DocumentStatusProjection


class TaskRepo:
    def insert_task_idempotent(
        self,
        ts: TenantSession,
        *,
        task_id: UUID,
        kind: str,
        doc_id: UUID | None,
        target_json: dict[str, Any],
        dedupe_key: str,
        priority: int,
        run_after: datetime,
        max_attempts: int,
        parent_task_id: UUID | None,
        now: datetime,
    ) -> BackgroundTaskModel:
        stmt = (
            pg_insert(BackgroundTaskModel)
            .values(
                id=task_id,
                user_id=ts.actor.user_id,
                kind=kind,
                doc_id=doc_id,
                target_json=target_json,
                dedupe_key=dedupe_key,
                status="queued",
                priority=priority,
                run_after=run_after,
                attempt=0,
                max_attempts=max_attempts,
                fence=0,
                checkpoint_json={},
                progress_pct=0,
                parent_task_id=parent_task_id,
                created_at=now,
            )
            .on_conflict_do_nothing(index_elements=["user_id", "dedupe_key"])
        )
        ts.raw.execute(stmt)
        existing = ts.raw.execute(
            select(BackgroundTaskModel).where(
                BackgroundTaskModel.user_id == ts.actor.user_id,
                BackgroundTaskModel.dedupe_key == dedupe_key,
            )
        ).scalar_one()
        return existing

    def get_task(self, ts: TenantSession, task_id: UUID) -> BackgroundTaskModel | None:
        stmt = select(BackgroundTaskModel).where(
            BackgroundTaskModel.user_id == ts.actor.user_id,
            BackgroundTaskModel.id == task_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def list_tasks(
        self,
        ts: TenantSession,
        *,
        doc_id: UUID | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[BackgroundTaskModel]:
        stmt = select(BackgroundTaskModel).where(BackgroundTaskModel.user_id == ts.actor.user_id)
        if doc_id is not None:
            stmt = stmt.where(BackgroundTaskModel.doc_id == doc_id)
        if status is not None:
            stmt = stmt.where(BackgroundTaskModel.status == status)
        stmt = stmt.order_by(BackgroundTaskModel.created_at.desc()).limit(limit)
        return list(ts.raw.execute(stmt).scalars().all())

    def project_document_status(
        self,
        ts: TenantSession,
        *,
        doc_id: UUID,
        projection: DocumentStatusProjection,
        now: datetime,
    ) -> None:
        sets: list[str] = ["updated_at = :now"]
        params: dict[str, Any] = {"uid": ts.actor.user_id, "did": doc_id, "now": now}
        if projection.file_status is not None:
            sets.append("file_status = :file_status")
            params["file_status"] = projection.file_status
        if projection.parse_status is not None:
            sets.append("parse_status = :parse_status")
            params["parse_status"] = projection.parse_status
        if projection.bm25_status is not None:
            sets.append("bm25_status = :bm25_status")
            params["bm25_status"] = projection.bm25_status
        if projection.vector_status is not None:
            sets.append("vector_status = :vector_status")
            params["vector_status"] = projection.vector_status
        if projection.summary_status is not None:
            sets.append("summary_status = :summary_status")
            params["summary_status"] = projection.summary_status
        if projection.translation_status is not None:
            sets.append("translation_status = :translation_status")
            params["translation_status"] = projection.translation_status
        if projection.status_detail_patch is not None:
            sets.append("status_detail_json = status_detail_json || CAST(:detail_patch AS jsonb)")
            import json

            params["detail_patch"] = json.dumps(projection.status_detail_patch, ensure_ascii=False)

        sql = f"UPDATE documents SET {', '.join(sets)} WHERE user_id = :uid AND id = :did"
        ts.raw.execute(text(sql), params)

    def renew_lease(
        self,
        ts: TenantSession,
        *,
        task_id: UUID,
        fence: int,
        lease_until: datetime,
        progress_pct: int | None = None,
    ) -> bool:
        values: dict[str, Any] = {"lease_until": lease_until}
        if progress_pct is not None:
            values["progress_pct"] = max(0, min(100, progress_pct))
        res = cast(
            CursorResult[Any],
            ts.raw.execute(
                update(BackgroundTaskModel)
                .where(
                    BackgroundTaskModel.user_id == ts.actor.user_id,
                    BackgroundTaskModel.id == task_id,
                    BackgroundTaskModel.fence == fence,
                    BackgroundTaskModel.status == "running",
                )
                .values(**values)
            ),
        )
        return bool(res.rowcount and res.rowcount > 0)

    def check_fence(self, ts: TenantSession, *, task_id: UUID, fence: int) -> bool:
        row = ts.raw.execute(
            select(BackgroundTaskModel.fence, BackgroundTaskModel.status).where(
                BackgroundTaskModel.user_id == ts.actor.user_id,
                BackgroundTaskModel.id == task_id,
            )
        ).first()
        return row is not None and int(row[0]) == fence and str(row[1]) == "running"

    def update_checkpoint(
        self,
        ts: TenantSession,
        *,
        task_id: UUID,
        fence: int,
        patch: dict[str, Any],
    ) -> bool:
        import json

        res = cast(
            CursorResult[Any],
            ts.raw.execute(
                text(
                    "UPDATE background_tasks "
                    "SET checkpoint_json = checkpoint_json || CAST(:patch AS jsonb) "
                    "WHERE user_id = :uid AND id = :tid AND fence = :fence AND status = 'running'"
                ),
                {
                    "uid": ts.actor.user_id,
                    "tid": task_id,
                    "fence": fence,
                    "patch": json.dumps(patch, ensure_ascii=False),
                },
            ),
        )
        return bool(res.rowcount and res.rowcount > 0)

    # --- System-level SECURITY DEFINER functions ---

    def claim_tasks(
        self, session: Session, *, worker_id: str, kinds: list[str], limit: int
    ) -> list[ClaimedTaskRef]:
        rows = session.execute(
            text("SELECT task_id, user_id, fence FROM claim_tasks(:w, :kinds, :lim)"),
            {"w": worker_id, "kinds": kinds, "lim": limit},
        ).fetchall()
        return [ClaimedTaskRef(task_id=r[0], user_id=r[1], fence=int(r[2])) for r in rows]

    def recover_expired_leases(self, session: Session) -> int:
        val = session.execute(text("SELECT recover_expired_leases()")).scalar_one()
        return int(val)

    def count_running_for_user(self, ts: TenantSession) -> int:
        rows = (
            ts.raw.execute(
                select(BackgroundTaskModel.id).where(
                    BackgroundTaskModel.user_id == ts.actor.user_id,
                    BackgroundTaskModel.status == "running",
                )
            )
            .scalars()
            .all()
        )
        return len(rows)

    def defer_claimed_task(
        self,
        ts: TenantSession,
        *,
        task_id: UUID,
        fence: int,
        delay_seconds: int,
        now: datetime,
    ) -> None:
        ts.raw.execute(
            update(BackgroundTaskModel)
            .where(
                BackgroundTaskModel.user_id == ts.actor.user_id,
                BackgroundTaskModel.id == task_id,
                BackgroundTaskModel.fence == fence,
                BackgroundTaskModel.status == "running",
            )
            .values(
                status="retry_wait",
                attempt=BackgroundTaskModel.attempt - 1,
                lease_until=None,
                run_after=now + timedelta(seconds=delay_seconds),
                worker_id=None,
            )
        )
