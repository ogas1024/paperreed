from __future__ import annotations

import math
from dataclasses import dataclass
from uuid import UUID

from paperreed.modules.indexing.analyzer import tokenize_bilingual_v1
from paperreed.modules.indexing.bm25_cache import CachedChunkSet


@dataclass(frozen=True, slots=True)
class Bm25Hit:
    chunk_id: UUID
    doc_id: UUID
    ordinal: int
    score: float
    rank: int  # 1-based


def score_bm25_scoped(
    chunk_sets: list[CachedChunkSet],
    query_text: str,
    *,
    top_k: int = 100,
    k1: float = 1.2,
    b: float = 0.75,
) -> list[Bm25Hit]:
    """Pure-Python exact scoped BM25 (Architecture §5.3).

    Computes N, avgdl, and df(t) strictly over the turn's authorized chunk_sets so out-of-scope
    and trashed documents never pollute IDF or avgdl statistics.
    """
    if not chunk_sets or top_k <= 0:
        return []

    query_terms = list(dict.fromkeys(tokenize_bilingual_v1(query_text)))
    if not query_terms:
        return []

    total_n = sum(len(cs.lens) for cs in chunk_sets)
    if total_n == 0:
        return []
    total_len = sum(sum(cs.lens) for cs in chunk_sets)
    avgdl = (total_len / total_n) if total_len > 0 else 1.0

    # 1. Exact scoped df(t) and IDF(t)
    idfs: dict[str, float] = {}
    for term in query_terms:
        df = sum(len(cs.postings.get(term, ())) for cs in chunk_sets)
        if df <= 0:
            continue
        idfs[term] = math.log(1.0 + (total_n - df + 0.5) / (df + 0.5))

    if not idfs:
        return []

    # 2. Accumulate scores over matching postings
    scores: dict[tuple[UUID, int, UUID], float] = {}
    for cs in chunk_sets:
        for term, idf in idfs.items():
            posting = cs.postings.get(term)
            if not posting:
                continue
            for slot_idx, tf in posting:
                dl = cs.lens[slot_idx]
                denom = tf + k1 * (1.0 - b + b * (dl / avgdl))
                contrib = idf * (tf * (k1 + 1.0)) / denom
                key = (cs.doc_id, cs.ordinals[slot_idx], cs.chunk_ids[slot_idx])
                scores[key] = scores.get(key, 0.0) + contrib

    # 3. Deterministic tie-breaking: (-score, str(doc_id), ordinal); strictly score > 0
    ranked = sorted(
        ((sc, doc_id, ordinal, cid) for (doc_id, ordinal, cid), sc in scores.items() if sc > 0.0),
        key=lambda item: (-item[0], str(item[1]), item[2]),
    )[:top_k]

    return [
        Bm25Hit(
            chunk_id=cid,
            doc_id=doc_id,
            ordinal=ordinal,
            score=sc,
            rank=idx + 1,
        )
        for idx, (sc, doc_id, ordinal, cid) in enumerate(ranked)
    ]
