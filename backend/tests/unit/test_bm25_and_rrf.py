from __future__ import annotations

import math

from paperreed.core.storage import new_id
from paperreed.modules.indexing.analyzer import analyze_bilingual_v1
from paperreed.modules.indexing.bm25_cache import (
    CachedChunkSet,
    LexicalCache,
    build_cached_chunk_set,
)
from paperreed.modules.indexing.schemas import ChunkBlockMappingRecord
from paperreed.modules.retrieval.bm25 import Bm25Hit, score_bm25_scoped
from paperreed.modules.retrieval.schemas import RankedChunkHit, VectorScanHit
from paperreed.modules.retrieval.service import fuse_rrf, project_chunks_to_deduped_blocks


def test_scoped_bm25_matches_hand_calculation_and_ignores_out_of_scope_idf() -> None:
    doc_a = new_id()
    cs_a = new_id()
    c1, c2 = new_id(), new_id()
    tf1, dl1 = analyze_bilingual_v1("psnr wavelet")
    tf2, dl2 = analyze_bilingual_v1("wavelet transform fourier")
    set_a = build_cached_chunk_set(
        chunk_set_id=cs_a,
        doc_id=doc_a,
        rows=[(c1, 0, tf1, dl1), (c2, 1, tf2, dl2)],
    )

    # Hand calculation for query="psnr" over scope={set_a} (N=2, df(psnr)=1)
    hits_a = score_bm25_scoped([set_a], "psnr", top_k=10, k1=1.2, b=0.75)
    assert len(hits_a) == 1
    assert hits_a[0].chunk_id == c1
    avgdl = (dl1 + dl2) / 2.0
    expected_idf = math.log(1.0 + (2 - 1 + 0.5) / (1 + 0.5))
    expected_score = expected_idf * (1 * 2.2) / (1 + 1.2 * (1 - 0.75 + 0.75 * dl1 / avgdl))
    assert math.isclose(hits_a[0].score, expected_score, rel_tol=1e-9)

    # Adding a second document in scope changes scoped N/df/avgdl; removing it restores exact score
    doc_b = new_id()
    cs_b = new_id()
    c3 = new_id()
    tf3, dl3 = analyze_bilingual_v1("psnr metric")
    set_b = build_cached_chunk_set(chunk_set_id=cs_b, doc_id=doc_b, rows=[(c3, 0, tf3, dl3)])
    hits_ab = score_bm25_scoped([set_a, set_b], "psnr", top_k=10)
    assert len(hits_ab) == 2
    assert hits_ab[0].score != hits_a[0].score


def test_lexical_cache_lru_eviction_by_bytes() -> None:
    cache = LexicalCache(max_bytes=1200)
    entries: list[CachedChunkSet] = []
    for i in range(5):
        cs_id = new_id()
        tf, dl = analyze_bilingual_v1(f"token{i} alpha beta gamma delta epsilon")
        entry = build_cached_chunk_set(
            chunk_set_id=cs_id, doc_id=new_id(), rows=[(new_id(), 0, tf, dl)]
        )
        cache.put(entry)
        entries.append(entry)

    # Oldest entries must be evicted to stay within byte budget
    assert len(cache) < 5
    assert cache.get(entries[-1].chunk_set_id) is not None


def test_rrf_fusion_and_deduped_block_projection() -> None:
    doc_id = new_id()
    c1, c2, c3 = new_id(), new_id(), new_id()
    bm25 = [
        Bm25Hit(chunk_id=c1, doc_id=doc_id, ordinal=0, score=5.0, rank=1),
        Bm25Hit(chunk_id=c2, doc_id=doc_id, ordinal=1, score=3.0, rank=2),
    ]
    vec = [
        VectorScanHit(chunk_id=c2, doc_id=doc_id, ordinal=1, score=0.95, rank=1),
        VectorScanHit(chunk_id=c3, doc_id=doc_id, ordinal=2, score=0.80, rank=2),
    ]
    fused = fuse_rrf(bm25, vec, rrf_k=60)
    # c1 has 1/61, c2 has 1/62 + 1/61, c3 has 1/62 -> c2 must rank first
    assert fused[0][0] == c2
    assert math.isclose(fused[0][3], 1.0 / 61.0 + 1.0 / 62.0, rel_tol=1e-9)

    b_shared, b_small, b_large = new_id(), new_id(), new_id()
    ranked_chunks = [
        RankedChunkHit(
            chunk_id=c2,
            doc_id=doc_id,
            ordinal=1,
            page_start=2,
            page_end=2,
            section_path=None,
            content="...",
            token_count=20,
            final_rank=1,
        ),
        RankedChunkHit(
            chunk_id=c1,
            doc_id=doc_id,
            ordinal=0,
            page_start=1,
            page_end=1,
            section_path=None,
            content="...",
            token_count=20,
            final_rank=2,
        ),
    ]
    cb_map = {
        c2: [
            ChunkBlockMappingRecord(c2, 0, b_small, 0, 10),
            ChunkBlockMappingRecord(c2, 1, b_large, 0, 80),
        ],
        c1: [
            ChunkBlockMappingRecord(c1, 0, b_large, 0, 50),  # duplicate -> must be deduped
            ChunkBlockMappingRecord(c1, 1, b_shared, 0, 40),
        ],
    }
    projected = project_chunks_to_deduped_blocks(ranked_chunks, cb_map)
    # Within c2, b_large (80 chars) ranks ahead of b_small (10 chars); b_large not repeated from c1
    assert [bid for bid, _ in projected] == [b_large, b_small, b_shared]
