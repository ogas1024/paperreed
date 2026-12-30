from __future__ import annotations

from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import CursorResult, func, select, text, update
from sqlalchemy.orm import Session

from paperreed.core.db import TenantSession
from paperreed.modules.identity.models import (
    AuthSessionModel,
    EmbeddingSpaceModel,
    ModelConfigModel,
    UserModel,
)


class IdentityRepo:
    """Data access for users, sessions, diagnostics, and tenant-scoped model configs."""

    # --- System-level tables (no RLS; identity module only) ---

    def count_users(self, session: Session) -> int:
        return int(session.execute(select(func.count()).select_from(UserModel)).scalar_one())

    def count_active_users(self, session: Session) -> int:
        stmt = select(func.count()).select_from(UserModel).where(UserModel.is_active.is_(True))
        return int(session.execute(stmt).scalar_one())

    def acquire_bootstrap_lock(self, session: Session) -> None:
        session.execute(text("SELECT pg_advisory_xact_lock(73918273)"))

    def get_user_by_id(self, session: Session, user_id: UUID) -> UserModel | None:
        return session.get(UserModel, user_id)

    def get_user_by_username(self, session: Session, username: str) -> UserModel | None:
        stmt = select(UserModel).where(func.lower(UserModel.username) == username.lower())
        return session.execute(stmt).scalar_one_or_none()

    def list_users(self, session: Session) -> list[UserModel]:
        stmt = select(UserModel).order_by(UserModel.created_at.asc())
        return list(session.execute(stmt).scalars().all())

    def create_user(self, session: Session, user: UserModel) -> UserModel:
        session.add(user)
        session.flush()
        return user

    def create_session(self, session: Session, auth_session: AuthSessionModel) -> AuthSessionModel:
        session.add(auth_session)
        session.flush()
        return auth_session

    def get_session_by_token_hash(
        self, session: Session, token_sha256: bytes
    ) -> AuthSessionModel | None:
        stmt = select(AuthSessionModel).where(AuthSessionModel.token_sha256 == token_sha256)
        return session.execute(stmt).scalar_one_or_none()

    def revoke_session_and_bump_epoch(
        self, session: Session, *, user_id: UUID, session_id: UUID | None, now: datetime
    ) -> None:
        if session_id is not None:
            session.execute(
                update(AuthSessionModel)
                .where(AuthSessionModel.id == session_id, AuthSessionModel.user_id == user_id)
                .values(revoked_at=now)
            )
        else:
            session.execute(
                update(AuthSessionModel)
                .where(AuthSessionModel.user_id == user_id, AuthSessionModel.revoked_at.is_(None))
                .values(revoked_at=now)
            )
        session.execute(
            update(UserModel)
            .where(UserModel.id == user_id)
            .values(session_epoch=UserModel.session_epoch + 1, updated_at=now)
        )

    def fetch_ops_task_stats(self, session: Session) -> list[tuple[str, str, int, float | None]]:
        rows = session.execute(
            text("SELECT kind, status, task_count, oldest_queued_sec FROM ops_task_stats()")
        ).fetchall()
        return [
            (str(r[0]), str(r[1]), int(r[2]), float(r[3]) if r[3] is not None else None)
            for r in rows
        ]

    # --- Tenant-scoped tables (RLS enforced via TenantSession) ---

    def list_model_configs(self, ts: TenantSession) -> list[ModelConfigModel]:
        stmt = select(ModelConfigModel).where(ModelConfigModel.user_id == ts.actor.user_id)
        return list(ts.raw.execute(stmt).scalars().all())

    def get_model_config(self, ts: TenantSession, slot: str) -> ModelConfigModel | None:
        stmt = select(ModelConfigModel).where(
            ModelConfigModel.user_id == ts.actor.user_id,
            ModelConfigModel.slot == slot,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def save_model_config(self, ts: TenantSession, cfg: ModelConfigModel) -> ModelConfigModel:
        ts.raw.add(cfg)
        ts.raw.flush()
        return cfg

    def get_embedding_space(
        self, ts: TenantSession, *, provider_fingerprint: str, dim: int
    ) -> EmbeddingSpaceModel | None:
        stmt = select(EmbeddingSpaceModel).where(
            EmbeddingSpaceModel.user_id == ts.actor.user_id,
            EmbeddingSpaceModel.provider_fingerprint == provider_fingerprint,
            EmbeddingSpaceModel.dim == dim,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def get_embedding_space_by_id(
        self, ts: TenantSession, space_id: UUID
    ) -> EmbeddingSpaceModel | None:
        stmt = select(EmbeddingSpaceModel).where(
            EmbeddingSpaceModel.user_id == ts.actor.user_id,
            EmbeddingSpaceModel.id == space_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def create_embedding_space(
        self, ts: TenantSession, space: EmbeddingSpaceModel
    ) -> EmbeddingSpaceModel:
        ts.raw.add(space)
        ts.raw.flush()
        return space

    def retire_other_embedding_spaces(
        self, ts: TenantSession, *, keep_id: UUID, now: datetime
    ) -> None:
        ts.raw.execute(
            update(EmbeddingSpaceModel)
            .where(
                EmbeddingSpaceModel.user_id == ts.actor.user_id,
                EmbeddingSpaceModel.id != keep_id,
                EmbeddingSpaceModel.retired_at.is_(None),
            )
            .values(retired_at=now)
        )

    def mark_user_vectors_stale(self, ts: TenantSession) -> int:
        res = cast(
            CursorResult[Any],
            ts.raw.execute(
                text(
                    "UPDATE documents SET vector_status = 'stale' "
                    "WHERE user_id = :uid AND vector_status = 'ready'"
                ),
                {"uid": ts.actor.user_id},
            ),
        )
        return int(res.rowcount or 0)

    def update_model_test_result(
        self,
        ts: TenantSession,
        *,
        slot: str,
        tested_at: datetime,
        ok: bool,
    ) -> None:
        ts.raw.execute(
            update(ModelConfigModel)
            .where(ModelConfigModel.user_id == ts.actor.user_id, ModelConfigModel.slot == slot)
            .values(last_test_at=tested_at, last_test_ok=ok, updated_at=tested_at)
        )

    def get_active_user_session_epoch(self, session: Session, user_id: UUID) -> int | None:
        row = session.execute(
            select(UserModel.session_epoch, UserModel.is_active).where(UserModel.id == user_id)
        ).first()
        if row is None or not bool(row[1]):
            return None
        return int(row[0])

    @staticmethod
    def model_to_extra(cfg: ModelConfigModel) -> dict[str, Any]:
        return dict(cfg.extra_params_json or {})
