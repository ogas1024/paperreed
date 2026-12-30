from __future__ import annotations

import json
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import text

from paperreed.core.db import TenantSession
from paperreed.modules.retrieval.schemas import VectorScanHit


class RetrievalRepo:
    def exact_vector_scan(
        self,
        ts: TenantSession,
        *,
        space_id: UUID,
        chunk_set_ids: list[UUID],
        query_vector: list[float],
        limit: int = 100,
    ) -> list[VectorScanHit]:
        """Exact pgvector cosine scan within authorized chunk_set_ids (Architecture §5.3)."""
        if not chunk_set_ids or not query_vector:
            return []
        vec_literal = "[" + ",".join(f"{v:.8f}" for v in query_vector) + "]"
        rows = ts.raw.execute(
            text(
                "SELECT c.id, c.doc_id, c.ordinal, "
                "       1 - (e.embedding <=> CAST(:q AS vector)) AS score "
                "FROM chunk_embeddings e "
                "JOIN chunks c ON c.user_id = e.user_id AND c.id = e.chunk_id "
                "WHERE e.user_id = :uid "
                "  AND e.space_id = :space "
                "  AND c.chunk_set_id = ANY(:csids) "
                "ORDER BY e.embedding <=> CAST(:q AS vector), c.doc_id, c.ordinal "
                "LIMIT :lim"
            ),
            {
                "uid": ts.actor.user_id,
                "space": space_id,
                "csids": chunk_set_ids,
                "q": vec_literal,
                "lim": limit,
            },
        ).fetchall()

        hits: list[VectorScanHit] = []
        for idx, r in enumerate(rows):
            cid: Any = r[0]
            did: Any = r[1]
            hits.append(
                VectorScanHit(
                    chunk_id=cid if isinstance(cid, UUID) else UUID(str(cid)),
                    doc_id=did if isinstance(did, UUID) else UUID(str(did)),
                    ordinal=int(r[2]),
                    score=float(r[3]),
                    rank=idx + 1,
                )
            )
        return hits

    def get_cached_expansion(
        self,
        ts: TenantSession,
        *,
        query_sha256: bytes,
        model_fingerprint: str,
        prompt_version: str,
    ) -> list[str] | None:
        row = ts.raw.execute(
            text(
                "SELECT terms_json FROM query_expansions "
                "WHERE user_id = :uid AND query_sha256 = :qsha "
                "  AND model_fingerprint = :fp AND prompt_version = :pv"
            ),
            {
                "uid": ts.actor.user_id,
                "qsha": query_sha256,
                "fp": model_fingerprint,
                "pv": prompt_version,
            },
        ).first()
        if row is None:
            return None
        raw: Any = row[0]
        if isinstance(raw, list):
            return [str(x) for x in cast(list[Any], raw) if str(x).strip()]
        return []

    def upsert_cached_expansion(
        self,
        ts: TenantSession,
        *,
        query_sha256: bytes,
        model_fingerprint: str,
        prompt_version: str,
        terms: list[str],
        now: datetime,
    ) -> None:
        ts.raw.execute(
            text(
                "INSERT INTO query_expansions "
                "(user_id, query_sha256, model_fingerprint, "
                " prompt_version, terms_json, created_at) "
                "VALUES (:uid, :qsha, :fp, :pv, CAST(:terms AS jsonb), :now) "
                "ON CONFLICT (user_id, query_sha256, model_fingerprint, prompt_version) "
                "DO UPDATE SET terms_json = EXCLUDED.terms_json"
            ),
            {
                "uid": ts.actor.user_id,
                "qsha": query_sha256,
                "fp": model_fingerprint,
                "pv": prompt_version,
                "terms": json.dumps(terms, ensure_ascii=False),
                "now": now,
            },
        )
