from __future__ import annotations

import time
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from paperreed.core.db import Actor, open_tenant_session
from paperreed.core.model_gateway import ModelGatewayProtocol
from paperreed.core.storage import DomainError
from paperreed.modules.identity.service import IdentityService
from paperreed.modules.indexing.schemas import ChunkBlockMappingRecord
from paperreed.modules.indexing.service import IndexService
from paperreed.modules.parsing.service import ParsingService
from paperreed.modules.retrieval.bm25 import Bm25Hit, score_bm25_scoped
from paperreed.modules.retrieval.expansion import QueryExpander
from paperreed.modules.retrieval.repo import RetrievalRepo
from paperreed.modules.retrieval.schemas import (
    EvidenceScope,
    QueryPlan,
    RankedBlockHit,
    RankedChunkHit,
    RetrievalModeActual,
    RetrievalResult,
    RetrievalTrace,
    VectorScanHit,
)

_RERANK_CANDIDATE_CAP = 30


def fuse_rrf(
    bm25_hits: list[Bm25Hit],
    vector_hits: list[VectorScanHit],
    *,
    rrf_k: int = 60,
) -> list[tuple[UUID, UUID, int, float]]:
    """Reciprocal Rank Fusion over two candidate lists (1-based rank, absent = 0)."""
    meta: dict[UUID, tuple[UUID, int]] = {}
    scores: dict[UUID, float] = {}

    for h in bm25_hits:
        meta[h.chunk_id] = (h.doc_id, h.ordinal)
        scores[h.chunk_id] = scores.get(h.chunk_id, 0.0) + 1.0 / (rrf_k + h.rank)

    for vh in vector_hits:
        meta[vh.chunk_id] = (vh.doc_id, vh.ordinal)
        scores[vh.chunk_id] = scores.get(vh.chunk_id, 0.0) + 1.0 / (rrf_k + vh.rank)

    ranked = sorted(
        ((sc, meta[cid][0], meta[cid][1], cid) for cid, sc in scores.items()),
        key=lambda item: (-item[0], str(item[1]), item[2]),
    )
    return [(cid, doc_id, ordinal, sc) for sc, doc_id, ordinal, cid in ranked]


def project_chunks_to_deduped_blocks(
    ranked_chunks: list[RankedChunkHit],
    chunk_blocks_map: dict[UUID, list[ChunkBlockMappingRecord]],
) -> list[tuple[UUID, RankedChunkHit]]:
    """Map ranked chunks to deduplicated block_ids in first-appearance order.

    Within each chunk, spans are ordered by covered code-point span length descending
    (matching Architecture §7.3 covered-ratio tie-breaking), then `seq` ascending.
    """
    seen: set[UUID] = set()
    projected: list[tuple[UUID, RankedChunkHit]] = []
    for ch in ranked_chunks:
        spans = chunk_blocks_map.get(ch.chunk_id, [])
        if not spans:
            continue
        ordered_spans = sorted(
            spans,
            key=lambda s: (-(s.block_char_end - s.block_char_start), s.seq),
        )
        for sp in ordered_spans:
            if sp.block_id in seen:
                continue
            seen.add(sp.block_id)
            projected.append((sp.block_id, ch))
    return projected


class RetrievalService:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        identity_service: IdentityService,
        index_service: IndexService,
        parsing_service: ParsingService,
        model_gateway: ModelGatewayProtocol,
    ) -> None:
        self._factory = session_factory
        self._identity = identity_service
        self._indexing = index_service
        self._parsing = parsing_service
        self._gateway = model_gateway
        self._repo = RetrievalRepo()
        self._expander = QueryExpander(
            session_factory=session_factory,
            identity_service=identity_service,
            model_gateway=model_gateway,
            repo=self._repo,
        )

    async def search(
        self,
        actor: Actor,
        *,
        scope: EvidenceScope,
        plan: QueryPlan,
    ) -> RetrievalResult:
        """Execute tenant-scoped BM25 / Vector / Hybrid search with explicit degradation (I9)."""
        if actor.user_id != scope.user_id:
            raise DomainError("FORBIDDEN", "Scope user mismatch", status_code=403)

        t_start = time.perf_counter()
        chunk_set_ids = scope.chunk_set_ids
        if not chunk_set_ids:
            return RetrievalResult(
                mode_actual="none",
                chunks=[],
                blocks=[],
                trace=RetrievalTrace(
                    bm25_query=plan.query,
                    degradation_reason="no_indexed_documents",
                    missing_vector_doc_ids=scope.missing_vector_doc_ids,
                ),
            )

        # 1. Cross-lingual expansion (BM25 only; vector ALWAYS uses original query)
        expanded_terms, expansion_failed = await self._expander.expand(
            actor, query=plan.query, mode=plan.expansion
        )
        bm25_query = f"{plan.query} {' '.join(expanded_terms)}" if expanded_terms else plan.query

        # 2. Decide vector eligibility and explicit degradation (I9)
        missing_vec_docs = scope.missing_vector_doc_ids
        space_ids = {d.space_id for d in scope.docs if d.chunk_set_id is not None and d.space_id}
        want_vector = plan.method in ("vector", "hybrid")
        degradation_reason: str | None = None
        query_vector: list[float] | None = None
        vector_hits: list[VectorScanHit] = []
        vector_ms = 0.0
        mode_actual: RetrievalModeActual

        if want_vector:
            can_vector = True
            if missing_vec_docs:
                can_vector = False
                degradation_reason = "missing_document_vectors"
            elif len(space_ids) != 1:
                can_vector = False
                degradation_reason = "inconsistent_embedding_spaces"

            if not can_vector:
                if not plan.allow_degrade:
                    raise DomainError(
                        "EVAL_VECTOR_UNAVAILABLE",
                        f"Vector retrieval unavailable ({degradation_reason}); "
                        f"missing docs: {[str(d) for d in missing_vec_docs]}",
                        status_code=400,
                    )
                mode_actual = "bm25_only"
            else:
                target_space_id = next(iter(space_ids))
                t_vec = time.perf_counter()
                try:
                    emb_creds = self._identity.resolve_gateway_credentials(actor, "embedding")
                    active_space = self._identity.get_active_embedding_space(actor)
                    vecs = await self._gateway.embed(emb_creds, [plan.query])
                    query_vector = vecs[0]
                    if active_space is not None and len(query_vector) != active_space.dim:
                        raise DomainError(
                            "EMBEDDING_DIM_MISMATCH",
                            f"Query dim {len(query_vector)} != space dim {active_space.dim}",
                        )
                    with open_tenant_session(self._factory, actor) as ts:
                        vector_hits = self._repo.exact_vector_scan(
                            ts,
                            space_id=target_space_id,
                            chunk_set_ids=chunk_set_ids,
                            query_vector=query_vector,
                            limit=plan.candidate_k,
                        )
                    vector_ms = (time.perf_counter() - t_vec) * 1000.0
                    mode_actual = "vector_only" if plan.method == "vector" else "hybrid"
                except DomainError as exc:
                    vector_ms = (time.perf_counter() - t_vec) * 1000.0
                    if not plan.allow_degrade:
                        raise
                    degradation_reason = exc.code.lower()
                    mode_actual = "bm25_only"
        else:
            mode_actual = "bm25_only"

        # 3. Scoped on-the-fly BM25 (run for bm25_only and hybrid)
        bm25_hits: list[Bm25Hit] = []
        bm25_warm = False
        bm25_ms = 0.0
        if mode_actual in ("bm25_only", "hybrid"):
            t_bm = time.perf_counter()
            cached_sets, bm25_warm = self._indexing.load_cached_chunk_sets(actor, chunk_set_ids)
            bm25_hits = score_bm25_scoped(
                cached_sets,
                bm25_query,
                top_k=plan.candidate_k,
                k1=plan.bm25_k1,
                b=plan.bm25_b,
            )
            bm25_ms = (time.perf_counter() - t_bm) * 1000.0

        # 4. Merge & rank candidates
        bm25_by_id = {h.chunk_id: h for h in bm25_hits}
        vec_by_id = {h.chunk_id: h for h in vector_hits}
        rrf_scores: dict[UUID, tuple[float, int]] = {}

        ordered_chunk_ids: list[UUID]
        if mode_actual == "hybrid":
            fused = fuse_rrf(bm25_hits, vector_hits, rrf_k=plan.rrf_k)[: plan.candidate_k]
            for idx, (cid, _did, _ord, sc) in enumerate(fused):
                rrf_scores[cid] = (sc, idx + 1)
            ordered_chunk_ids = [cid for cid, _did, _ord, _sc in fused]
        elif mode_actual == "vector_only":
            ordered_chunk_ids = [h.chunk_id for h in vector_hits[: plan.candidate_k]]
        else:
            ordered_chunk_ids = [h.chunk_id for h in bm25_hits[: plan.candidate_k]]

        chunk_details = self._indexing.get_chunks_by_ids(actor, ordered_chunk_ids)

        # 5. Optional Reranker (top 30 only per Architecture §5.3)
        rerank_scores: dict[UUID, float] = {}
        if plan.rerank and ordered_chunk_ids:
            try:
                rr_creds = self._identity.resolve_gateway_credentials(actor, "reranker")
                head_ids = ordered_chunk_ids[:_RERANK_CANDIDATE_CAP]
                tail_ids = ordered_chunk_ids[_RERANK_CANDIDATE_CAP:]
                head_texts = [
                    chunk_details[cid].content for cid in head_ids if cid in chunk_details
                ]
                valid_head_ids = [cid for cid in head_ids if cid in chunk_details]
                if head_texts:
                    rr_hits = await self._gateway.rerank(
                        rr_creds,
                        query=plan.query,
                        documents=head_texts,
                        top_n=len(head_texts),
                    )
                    reordered: list[UUID] = []
                    seen_rr: set[UUID] = set()
                    for hit in rr_hits:
                        cid = valid_head_ids[hit.index]
                        rerank_scores[cid] = hit.score
                        reordered.append(cid)
                        seen_rr.add(cid)
                    for cid in valid_head_ids:
                        if cid not in seen_rr:
                            reordered.append(cid)
                    ordered_chunk_ids = [*reordered, *tail_ids]
            except DomainError:
                # Reranker failure falls back gracefully to pre-rerank order
                pass

        ranked_chunks: list[RankedChunkHit] = []
        for idx, cid in enumerate(ordered_chunk_ids):
            detail = chunk_details.get(cid)
            if detail is None:
                continue
            bh = bm25_by_id.get(cid)
            vh = vec_by_id.get(cid)
            rrf_pair = rrf_scores.get(cid)
            ranked_chunks.append(
                RankedChunkHit(
                    chunk_id=cid,
                    doc_id=detail.doc_id,
                    ordinal=detail.ordinal,
                    page_start=detail.page_start,
                    page_end=detail.page_end,
                    section_path=detail.section_path,
                    content=detail.content,
                    token_count=detail.token_count,
                    bm25_score=bh.score if bh else None,
                    bm25_rank=bh.rank if bh else None,
                    vector_score=vh.score if vh else None,
                    vector_rank=vh.rank if vh else None,
                    rrf_score=rrf_pair[0] if rrf_pair else None,
                    rrf_rank=rrf_pair[1] if rrf_pair else None,
                    rerank_score=rerank_scores.get(cid),
                    final_rank=idx + 1,
                )
            )

        # 6. Project ranked chunks -> deduplicated DocumentBlocks
        chunk_blocks_map = self._indexing.get_chunk_blocks_map(
            actor, [c.chunk_id for c in ranked_chunks]
        )
        projected_pairs = project_chunks_to_deduped_blocks(ranked_chunks, chunk_blocks_map)
        block_ids = [bid for bid, _ in projected_pairs]
        block_dtos = self._parsing.get_blocks_by_ids(actor, block_ids)
        title_by_doc = {d.doc_id: d.title for d in scope.docs}

        ranked_blocks: list[RankedBlockHit] = []
        for bid, src_chunk in projected_pairs:
            b = block_dtos.get(bid)
            if b is None:
                continue
            ranked_blocks.append(
                RankedBlockHit(
                    block_id=b.id,
                    doc_id=b.doc_id,
                    revision_id=b.revision_id,
                    doc_title=title_by_doc.get(b.doc_id, ""),
                    page_no=b.page_no,
                    bbox=list(b.bbox),
                    section_path=b.section_path,
                    text_en=b.text_en,
                    block_type=b.block_type,
                    source_chunk_id=src_chunk.chunk_id,
                    rank=len(ranked_blocks) + 1,
                    bm25_score=src_chunk.bm25_score,
                    bm25_rank=src_chunk.bm25_rank,
                    vector_score=src_chunk.vector_score,
                    vector_rank=src_chunk.vector_rank,
                    rrf_score=src_chunk.rrf_score,
                    rrf_rank=src_chunk.rrf_rank,
                    rerank_score=src_chunk.rerank_score,
                )
            )

        total_ms = (time.perf_counter() - t_start) * 1000.0
        return RetrievalResult(
            mode_actual=mode_actual,
            chunks=ranked_chunks,
            blocks=ranked_blocks,
            trace=RetrievalTrace(
                bm25_query=bm25_query,
                expanded_terms=expanded_terms,
                expansion_failed=expansion_failed,
                degradation_reason=degradation_reason,
                missing_vector_doc_ids=list(missing_vec_docs),
                bm25_cache_warm=bm25_warm,
                bm25_latency_ms=round(bm25_ms, 3),
                vector_latency_ms=round(vector_ms, 3),
                total_latency_ms=round(total_ms, 3),
                query_vector=query_vector,
            ),
        )
