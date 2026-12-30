from __future__ import annotations

import time
from uuid import UUID, uuid4

from paperreed.modules.indexing.analyzer import analyze_bilingual_v1
from paperreed.modules.indexing.bm25_cache import CachedChunkSet, build_cached_chunk_set
from paperreed.modules.retrieval.bm25 import score_bm25_scoped


def test_scale_bm25_100_and_500_papers_under_1s() -> None:
    """Verify §6.1 / §12 Risk 4: BM25 retrieval over 100 and 500 papers stays < 1s on CPU."""
    # 500 papers x 40 chunks/paper = 20,000 chunks (realistic academic paper scale)
    sets_500: list[CachedChunkSet] = []
    target_chunk_id = uuid4()
    generic_tf, generic_dl = analyze_bilingual_v1(
        "convolutional transformer blocks for low-light image enhancement "
        "with Retinex illumination reflectance maps and ablation evaluation"
    )
    target_tf, target_dl = analyze_bilingual_v1(
        "2D-DFT frequency decomposition module improves PSNR by 0.83 dB on LOL-v1 "
        "low-light image enhancement benchmark with minimal latency."
    )

    for doc_idx in range(500):
        doc_id = uuid4()
        cs_id = uuid4()
        rows: list[tuple[UUID, int, dict[str, int], int]] = []
        for c_idx in range(40):
            if doc_idx == 42 and c_idx == 7:
                rows.append((target_chunk_id, c_idx, target_tf, target_dl))
            else:
                rows.append((uuid4(), c_idx, generic_tf, generic_dl))
        sets_500.append(build_cached_chunk_set(chunk_set_id=cs_id, doc_id=doc_id, rows=rows))

    query = "2D-DFT frequency decomposition PSNR 0.83"

    # 100-paper tier (4,000 chunks)
    t0 = time.perf_counter()
    hits_100 = score_bm25_scoped(sets_500[:100], query, top_k=20)
    elapsed_100 = time.perf_counter() - t0
    assert hits_100
    assert hits_100[0].chunk_id == target_chunk_id
    assert elapsed_100 < 1.0, f"100-paper BM25 took {elapsed_100:.3f}s (> 1.0s budget)"

    # 500-paper tier (20,000 chunks)
    t1 = time.perf_counter()
    hits_500 = score_bm25_scoped(sets_500, query, top_k=20)
    elapsed_500 = time.perf_counter() - t1
    assert hits_500
    assert hits_500[0].chunk_id == target_chunk_id
    assert elapsed_500 < 1.0, f"500-paper BM25 took {elapsed_500:.3f}s (> 1.0s budget)"
