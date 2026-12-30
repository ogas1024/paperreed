from __future__ import annotations

import math

from paperreed.core.storage import new_id
from paperreed.modules.anchoring.resolver import ResolvableBlock, resolve_quote_in_blocks
from paperreed.modules.evaluation.metrics import (
    aggregate_variant_metrics,
    score_question_retrieval,
)


def test_deduped_block_metrics_and_unanswerable_exclusion() -> None:
    d1, d2 = str(new_id()), str(new_id())
    b1, b2, b3, b4 = str(new_id()), str(new_id()), str(new_id()), str(new_id())

    ranked = [
        {"rank": 1, "block_id": b3, "doc_id": d1, "page_no": 2},
        {"rank": 2, "block_id": b1, "doc_id": d1, "page_no": 5},
        {"rank": 3, "block_id": b4, "doc_id": d2, "page_no": 1},
        {"rank": 4, "block_id": b2, "doc_id": d2, "page_no": 8},
    ]
    gold_groups = [
        [{"doc_id": d1, "page_no": 5, "block_id": b1}],
        [{"doc_id": d2, "page_no": 8, "block_id": b2}],
    ]

    m = score_question_retrieval(ranked_blocks=ranked, gold_groups=gold_groups, ks=[1, 3, 5])
    assert math.isclose(m["mrr"], 0.5)  # first hit at rank 2
    assert m["hit@1"] == 0.0
    assert m["recall@1"] == 0.0
    assert m["hit@3"] == 1.0
    assert math.isclose(m["recall@3"], 0.5)  # 1 of 2 groups satisfied
    assert math.isclose(m["precision@3"], 1.0 / 3.0, rel_tol=1e-5)
    assert math.isclose(m["recall@5"], 1.0)  # both groups satisfied by rank 4
    assert m["doc_hit@1"] == 1.0  # b3 is in d1

    # Unanswerable row must NOT enter retrieval denominator
    agg = aggregate_variant_metrics(
        [
            {"answerable": True, **m},
            {"answerable": False},
        ],
        ks=[1, 3, 5],
    )
    assert agg["answerable_questions"] == 1
    assert agg["unanswerable_questions"] == 1
    assert math.isclose(agg["mrr"], 0.5)
    assert math.isclose(agg["recall@5"], 1.0)


def test_quote_resolution_handles_hyphenation_and_latex() -> None:
    b1 = ResolvableBlock(
        block_id=new_id(),
        page_no=3,
        order_index=10,
        bbox=[0.1, 0.1, 0.9, 0.3],
        text_en="We introduce a fre-\nquency decomposition with \\textbf{2D-DFT} to boost PSNR.",
    )
    res = resolve_quote_in_blocks(
        [b1],
        page_no=3,
        quote="frequency decomposition with 2D-DFT",
    )
    assert res.precision == "exact"
    assert res.block_id == b1.block_id
    assert res.start_offset is not None and res.end_offset is not None
