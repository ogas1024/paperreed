from __future__ import annotations

import random
from datetime import timedelta
from typing import Any, cast
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from paperreed.core.db import Actor, TenantSession, open_system_session, open_tenant_session
from paperreed.core.logging import redact_sensitive_text
from paperreed.core.storage import DomainError, new_id, utc_now
from paperreed.modules.tasks.models import BackgroundTaskModel
from paperreed.modules.tasks.repo import TaskRepo
from paperreed.modules.tasks.schemas import (
    ClaimedTaskRef,
    DocumentStatusProjection,
    TaskDTO,
    TaskKind,
    TaskListResponse,
    TaskStatus,
)

_RETRY_BACKOFF_SECONDS: tuple[int, ...] = (5, 30, 120)
_LEASE_DURATION_SECONDS = 90
_MAX_CONCURRENT_PER_USER = 2


def _to_task_dto(row: BackgroundTaskModel) -> TaskDTO:
    return TaskDTO(
        id=row.id,
        kind=cast(TaskKind, row.kind),
        doc_id=row.doc_id,
        status=cast(TaskStatus, row.status),
        priority=row.priority,
        attempt=row.attempt,
        max_attempts=row.max_attempts,
        progress_pct=row.progress_pct,
        error_code=row.error_code,
        error_safe_msg=row.error_safe_msg,
        target=dict(row.target_json or {}),
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


class TaskService:
    def __init__(self, *, session_factory: sessionmaker[Session]) -> None:
        self._factory = session_factory
        self._repo = TaskRepo()

    # --- In-transaction helpers called by library/parsing services ---

    def enqueue_in_tx(
        self,
        ts: TenantSession,
        *,
        kind: TaskKind,
        doc_id: UUID | None,
        dedupe_key: str,
        target_json: dict[str, Any] | None = None,
        priority: int = 100,
        max_attempts: int = 4,
        parent_task_id: UUID | None = None,
        projection: DocumentStatusProjection | None = None,
    ) -> TaskDTO:
        now = utc_now()
        row = self._repo.insert_task_idempotent(
            ts,
            task_id=new_id(),
            kind=kind,
            doc_id=doc_id,
            target_json=target_json or {},
            dedupe_key=dedupe_key,
            priority=priority,
            run_after=now,
            max_attempts=max_attempts,
            parent_task_id=parent_task_id,
            now=now,
        )
        if doc_id is not None and projection is not None:
            self._repo.project_document_status(ts, doc_id=doc_id, projection=projection, now=now)
        return _to_task_dto(row)

    def project_document_status_in_tx(
        self,
        ts: TenantSession,
        *,
        doc_id: UUID,
        projection: DocumentStatusProjection,
    ) -> None:
        self._repo.project_document_status(ts, doc_id=doc_id, projection=projection, now=utc_now())

    def check_fence_in_tx(self, ts: TenantSession, *, task_id: UUID, fence: int) -> bool:
        return self._repo.check_fence(ts, task_id=task_id, fence=fence)

    # --- User-facing Task Center APIs ---

    def list_tasks(
        self,
        actor: Actor,
        *,
        doc_id: UUID | None = None,
        status: TaskStatus | None = None,
        limit: int = 50,
    ) -> TaskListResponse:
        with open_tenant_session(self._factory, actor) as ts:
            rows = self._repo.list_tasks(ts, doc_id=doc_id, status=status, limit=limit)
            return TaskListResponse(items=[_to_task_dto(r) for r in rows])

    def get_task(self, actor: Actor, task_id: UUID) -> TaskDTO:
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_task(ts, task_id)
            if row is None:
                raise DomainError("NOT_FOUND", "Task not found", status_code=404)
            return _to_task_dto(row)

    def retry_task(self, actor: Actor, task_id: UUID) -> TaskDTO:
        now = utc_now()
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_task(ts, task_id)
            if row is None:
                raise DomainError("NOT_FOUND", "Task not found", status_code=404)
            if row.status not in ("failed", "blocked", "cancelled"):
                raise DomainError(
                    "TASK_NOT_RETRYABLE",
                    f"Task in status {row.status!r} cannot be retried",
                    status_code=409,
                )
            row.status = "queued"
            row.attempt = 0
            row.run_after = now
            row.lease_until = None
            row.worker_id = None
            row.progress_pct = 0
            row.error_code = None
            row.error_safe_msg = None
            row.finished_at = None
            if row.doc_id is not None:
                proj = self._projection_for_requeue(row.kind)
                if proj is not None:
                    self._repo.project_document_status(
                        ts, doc_id=row.doc_id, projection=proj, now=now
                    )
            ts.raw.flush()
            return _to_task_dto(row)

    def cancel_task(self, actor: Actor, task_id: UUID) -> TaskDTO:
        now = utc_now()
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_task(ts, task_id)
            if row is None:
                raise DomainError("NOT_FOUND", "Task not found", status_code=404)
            if row.status in ("succeeded", "failed", "cancelled", "superseded"):
                raise DomainError(
                    "TASK_ALREADY_TERMINAL",
                    f"Task in status {row.status!r} cannot be cancelled",
                    status_code=409,
                )
            row.status = "cancelled"
            row.lease_until = None
            row.finished_at = now
            ts.raw.flush()
            return _to_task_dto(row)

    @staticmethod
    def _projection_for_requeue(kind: str) -> DocumentStatusProjection | None:
        if kind in ("parse_l0", "parse_l1", "publish_revision"):
            return DocumentStatusProjection(parse_status="pending")
        if kind == "build_chunks":
            return DocumentStatusProjection(bm25_status="pending")
        if kind == "embed_chunks":
            return DocumentStatusProjection(vector_status="pending")
        if kind == "arxiv_fetch":
            return DocumentStatusProjection(file_status="pending")
        return None

    def update_checkpoint(
        self, actor: Actor, *, task_id: UUID, fence: int, patch: dict[str, Any]
    ) -> bool:
        with open_tenant_session(self._factory, actor) as ts:
            return self._repo.update_checkpoint(ts, task_id=task_id, fence=fence, patch=patch)

    def get_checkpoint(self, actor: Actor, task_id: UUID) -> dict[str, Any]:
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_task(ts, task_id)
            if row is None:
                return {}
            return dict(row.checkpoint_json or {})

    # --- Worker coordination ---

    def claim_batch(
        self,
        *,
        worker_id: str,
        kinds: list[TaskKind],
        limit: int,
    ) -> list[ClaimedTaskRef]:
        with open_system_session(self._factory) as session:
            return self._repo.claim_tasks(
                session, worker_id=worker_id, kinds=list(kinds), limit=limit
            )

    def enforce_user_concurrency(self, actor: Actor, ref: ClaimedTaskRef) -> bool:
        """Return True if task may run; False if deferred due to per-user concurrency limit."""
        with open_tenant_session(self._factory, actor) as ts:
            running = self._repo.count_running_for_user(ts)
            if running > _MAX_CONCURRENT_PER_USER:
                self._repo.defer_claimed_task(
                    ts,
                    task_id=ref.task_id,
                    fence=ref.fence,
                    delay_seconds=5,
                    now=utc_now(),
                )
                return False
            return True

    def renew_lease(
        self, actor: Actor, *, task_id: UUID, fence: int, progress_pct: int | None = None
    ) -> bool:
        lease_until = utc_now() + timedelta(seconds=_LEASE_DURATION_SECONDS)
        with open_tenant_session(self._factory, actor) as ts:
            return self._repo.renew_lease(
                ts, task_id=task_id, fence=fence, lease_until=lease_until, progress_pct=progress_pct
            )

    def complete_task(
        self,
        actor: Actor,
        *,
        task_id: UUID,
        fence: int,
        projection: DocumentStatusProjection | None = None,
    ) -> None:
        now = utc_now()
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_task(ts, task_id)
            if row is None or row.fence != fence or row.status != "running":
                return
            row.status = "succeeded"
            row.progress_pct = 100
            row.lease_until = None
            row.finished_at = now
            if row.doc_id is not None and projection is not None:
                self._repo.project_document_status(
                    ts, doc_id=row.doc_id, projection=projection, now=now
                )
            ts.raw.flush()

    def fail_task(
        self,
        actor: Actor,
        *,
        task_id: UUID,
        fence: int,
        error_code: str,
        error_safe_msg: str,
        retryable: bool = True,
        retry_after_sec: int | None = None,
        blocked: bool = False,
        projection: DocumentStatusProjection | None = None,
    ) -> None:
        now = utc_now()
        safe_msg = redact_sensitive_text(error_safe_msg)[:500]
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_task(ts, task_id)
            if row is None or row.fence != fence or row.status != "running":
                return
            row.error_code = error_code[:64]
            row.error_safe_msg = safe_msg
            row.lease_until = None
            if blocked:
                row.status = "blocked"
                row.finished_at = now
            elif retryable and row.attempt < row.max_attempts:
                idx = min(max(row.attempt - 1, 0), len(_RETRY_BACKOFF_SECONDS) - 1)
                base_delay = (
                    retry_after_sec if retry_after_sec is not None else _RETRY_BACKOFF_SECONDS[idx]
                )
                jitter = random.uniform(0.0, 2.0)
                row.status = "retry_wait"
                row.run_after = now + timedelta(seconds=base_delay + jitter)
            else:
                row.status = "failed"
                row.finished_at = now

            if row.doc_id is not None and projection is not None:
                self._repo.project_document_status(
                    ts, doc_id=row.doc_id, projection=projection, now=now
                )
            ts.raw.flush()

    def recover_expired_leases(self) -> int:
        with open_system_session(self._factory) as session:
            return self._repo.recover_expired_leases(session)
