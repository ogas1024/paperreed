from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

RetrievalMethod = Literal["bm25", "vector", "hybrid"]
RetrievalModeActual = Literal["hybrid", "bm25_only", "vector_only", "none"]
ExpansionMode = Literal["off", "cached", "live"]


@dataclass(frozen=True, slots=True)
class ScopedDocument:
    doc_id: UUID
    revision_id: UUID | None
    chunk_set_id: UUID | None
    space_id: UUID | None
    title: str = ""


@dataclass(frozen=True, slots=True)
class EvidenceScope:
    """Authorized document scope constructed exclusively by ScopeResolver or EvalSnapshot."""

    user_id: UUID
    docs: tuple[ScopedDocument, ...]

    @property
    def allowed_doc_ids(self) -> list[UUID]:
        return [d.doc_id for d in self.docs]

    @property
    def chunk_set_ids(self) -> list[UUID]:
        return [d.chunk_set_id for d in self.docs if d.chunk_set_id is not None]

    @property
    def missing_vector_doc_ids(self) -> list[UUID]:
        return [d.doc_id for d in self.docs if d.chunk_set_id is not None and d.space_id is None]


@dataclass(frozen=True, slots=True)
class QueryPlan:
    query: str
    method: RetrievalMethod = "hybrid"
    top_k: int = 6
    expansion: ExpansionMode = "live"
    rerank: bool = False
    rrf_k: int = 60
    candidate_k: int = 100
    bm25_k1: float = 1.2
    bm25_b: float = 0.75
    allow_degrade: bool = True


@dataclass(frozen=True, slots=True)
class RankedChunkHit:
    chunk_id: UUID
    doc_id: UUID
    ordinal: int
    page_start: int
    page_end: int
    section_path: str | None
    content: str
    token_count: int
    bm25_score: float | None = None
    bm25_rank: int | None = None
    vector_score: float | None = None
    vector_rank: int | None = None
    rrf_score: float | None = None
    rrf_rank: int | None = None
    rerank_score: float | None = None
    final_rank: int = 0


@dataclass(frozen=True, slots=True)
class RankedBlockHit:
    block_id: UUID
    doc_id: UUID
    revision_id: UUID
    doc_title: str
    page_no: int
    bbox: list[float]
    section_path: str | None
    text_en: str
    block_type: str
    source_chunk_id: UUID
    rank: int  # 1-based deduped block rank
    bm25_score: float | None = None
    bm25_rank: int | None = None
    vector_score: float | None = None
    vector_rank: int | None = None
    rrf_score: float | None = None
    rrf_rank: int | None = None
    rerank_score: float | None = None


@dataclass(frozen=True, slots=True)
class VectorScanHit:
    chunk_id: UUID
    doc_id: UUID
    ordinal: int
    score: float
    rank: int  # 1-based


@dataclass(frozen=True, slots=True)
class RetrievalTrace:
    bm25_query: str
    expanded_terms: list[str] = field(default_factory=list[str])
    expansion_failed: bool = False
    degradation_reason: str | None = None
    missing_vector_doc_ids: list[UUID] = field(default_factory=list[UUID])
    bm25_cache_warm: bool = False
    bm25_latency_ms: float = 0.0
    vector_latency_ms: float = 0.0
    total_latency_ms: float = 0.0
    query_vector: list[float] | None = None


@dataclass(frozen=True, slots=True)
class RetrievalResult:
    mode_actual: RetrievalModeActual
    chunks: list[RankedChunkHit]
    blocks: list[RankedBlockHit]
    trace: RetrievalTrace
