from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from paperreed.core.db import TenantSession
from paperreed.modules.indexing.models import (
    ChunkBlockModel,
    ChunkEmbeddingModel,
    ChunkModel,
    ChunkSetModel,
)


class IndexingRepo:
    def get_chunk_set_by_id(self, ts: TenantSession, chunk_set_id: UUID) -> ChunkSetModel | None:
        stmt = select(ChunkSetModel).where(
            ChunkSetModel.user_id == ts.actor.user_id,
            ChunkSetModel.id == chunk_set_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def get_chunk_set_by_config(
        self, ts: TenantSession, *, revision_id: UUID, config_hash: str
    ) -> ChunkSetModel | None:
        stmt = select(ChunkSetModel).where(
            ChunkSetModel.user_id == ts.actor.user_id,
            ChunkSetModel.revision_id == revision_id,
            ChunkSetModel.config_hash == config_hash,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def get_online_chunk_set(self, ts: TenantSession, *, revision_id: UUID) -> ChunkSetModel | None:
        stmt = select(ChunkSetModel).where(
            ChunkSetModel.user_id == ts.actor.user_id,
            ChunkSetModel.revision_id == revision_id,
            ChunkSetModel.is_online.is_(True),
            ChunkSetModel.status == "ready",
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def clear_online_flag(self, ts: TenantSession, *, revision_id: UUID) -> None:
        ts.raw.execute(
            update(ChunkSetModel)
            .where(
                ChunkSetModel.user_id == ts.actor.user_id,
                ChunkSetModel.revision_id == revision_id,
                ChunkSetModel.is_online.is_(True),
            )
            .values(is_online=False)
        )

    def create_chunk_set(self, ts: TenantSession, row: ChunkSetModel) -> ChunkSetModel:
        ts.raw.add(row)
        ts.raw.flush()
        return row

    def insert_chunks(self, ts: TenantSession, chunks: list[ChunkModel]) -> None:
        if chunks:
            ts.raw.add_all(chunks)
            ts.raw.flush()

    def insert_chunk_blocks(self, ts: TenantSession, mappings: list[ChunkBlockModel]) -> None:
        if mappings:
            ts.raw.add_all(mappings)
            ts.raw.flush()

    def list_chunks_for_set(self, ts: TenantSession, chunk_set_id: UUID) -> list[ChunkModel]:
        stmt = (
            select(ChunkModel)
            .where(
                ChunkModel.user_id == ts.actor.user_id,
                ChunkModel.chunk_set_id == chunk_set_id,
            )
            .order_by(ChunkModel.ordinal.asc())
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def list_chunks_for_sets_lexical(
        self, ts: TenantSession, chunk_set_ids: list[UUID]
    ) -> list[tuple[UUID, UUID, UUID, int, dict[str, int], int]]:
        """Single SQL fetch of (chunk_set_id, doc_id, chunk_id, ordinal, lex_terms, lex_len)."""
        if not chunk_set_ids:
            return []
        stmt = (
            select(
                ChunkModel.chunk_set_id,
                ChunkModel.doc_id,
                ChunkModel.id,
                ChunkModel.ordinal,
                ChunkModel.lex_terms,
                ChunkModel.lex_len,
            )
            .where(
                ChunkModel.user_id == ts.actor.user_id,
                ChunkModel.chunk_set_id.in_(chunk_set_ids),
            )
            .order_by(ChunkModel.chunk_set_id.asc(), ChunkModel.ordinal.asc())
        )
        rows = ts.raw.execute(stmt).all()
        return [(r[0], r[1], r[2], int(r[3]), dict(r[4] or {}), int(r[5])) for r in rows]

    def list_chunks_by_ids(self, ts: TenantSession, chunk_ids: list[UUID]) -> list[ChunkModel]:
        if not chunk_ids:
            return []
        stmt = select(ChunkModel).where(
            ChunkModel.user_id == ts.actor.user_id,
            ChunkModel.id.in_(chunk_ids),
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def list_chunk_blocks_by_chunk_ids(
        self, ts: TenantSession, chunk_ids: list[UUID]
    ) -> list[ChunkBlockModel]:
        if not chunk_ids:
            return []
        stmt = (
            select(ChunkBlockModel)
            .where(
                ChunkBlockModel.user_id == ts.actor.user_id,
                ChunkBlockModel.chunk_id.in_(chunk_ids),
            )
            .order_by(ChunkBlockModel.chunk_id.asc(), ChunkBlockModel.seq.asc())
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def upsert_embeddings(
        self,
        ts: TenantSession,
        *,
        space_id: UUID,
        dim: int,
        items: list[tuple[UUID, list[float]]],
        now: datetime,
    ) -> int:
        if not items:
            return 0
        for chunk_id, vec in items:
            stmt = (
                pg_insert(ChunkEmbeddingModel)
                .values(
                    user_id=ts.actor.user_id,
                    chunk_id=chunk_id,
                    space_id=space_id,
                    dim=dim,
                    embedding=vec,
                    created_at=now,
                )
                .on_conflict_do_update(
                    index_elements=["user_id", "chunk_id", "space_id"],
                    set_={"dim": dim, "embedding": vec, "created_at": now},
                )
            )
            ts.raw.execute(stmt)
        ts.raw.flush()
        return len(items)

    def count_embeddings_for_set(
        self, ts: TenantSession, *, chunk_set_id: UUID, space_id: UUID
    ) -> tuple[int, int]:
        """Return (embedded_count, total_chunks_in_set)."""
        total = int(
            ts.raw.execute(
                select(func.count())
                .select_from(ChunkModel)
                .where(
                    ChunkModel.user_id == ts.actor.user_id,
                    ChunkModel.chunk_set_id == chunk_set_id,
                )
            ).scalar_one()
        )
        if total == 0:
            return 0, 0
        embedded = int(
            ts.raw.execute(
                select(func.count())
                .select_from(ChunkEmbeddingModel)
                .join(
                    ChunkModel,
                    (ChunkModel.user_id == ChunkEmbeddingModel.user_id)
                    & (ChunkModel.id == ChunkEmbeddingModel.chunk_id),
                )
                .where(
                    ChunkEmbeddingModel.user_id == ts.actor.user_id,
                    ChunkEmbeddingModel.space_id == space_id,
                    ChunkModel.chunk_set_id == chunk_set_id,
                )
            ).scalar_one()
        )
        return embedded, total

    def list_embeddings_for_set(
        self, ts: TenantSession, *, chunk_set_id: UUID, space_id: UUID
    ) -> list[tuple[UUID, list[float]]]:
        rows = ts.raw.execute(
            text(
                "SELECT c.id, e.embedding::text "
                "FROM chunk_embeddings e "
                "JOIN chunks c ON c.user_id = e.user_id AND c.id = e.chunk_id "
                "WHERE e.user_id = :uid AND e.space_id = :sid AND c.chunk_set_id = :csid "
                "ORDER BY c.ordinal ASC"
            ),
            {"uid": ts.actor.user_id, "sid": space_id, "csid": chunk_set_id},
        ).fetchall()
        out: list[tuple[UUID, list[float]]] = []
        for r in rows:
            cid: Any = r[0]
            vec_str = str(r[1]).strip("[]")
            vec = [float(x) for x in vec_str.split(",")] if vec_str else []
            out.append((cid if isinstance(cid, UUID) else UUID(str(cid)), vec))
        return out
