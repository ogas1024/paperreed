from __future__ import annotations

from uuid import uuid4

from paperreed.modules.anchoring.resolver import ResolvableBlock, resolve_quote_in_blocks


def _blk(
    page_no: int,
    order_index: int,
    text: str,
    bbox: list[float] | None = None,
) -> ResolvableBlock:
    return ResolvableBlock(
        block_id=uuid4(),
        page_no=page_no,
        order_index=order_index,
        bbox=bbox or [0.1, 0.1, 0.9, 0.25],
        text_en=text,
    )


def test_exact_match_handles_hyphenation_latex_and_codepoints() -> None:
    b1 = _blk(
        1,
        0,
        "We propose a fre-\nquency decomposition module using \\mathbf{DFT} for low-light images.",
    )
    res = resolve_quote_in_blocks(
        [b1],
        page_no=1,
        quote="frequency decomposition module using DFT",
    )
    assert res.precision == "exact"
    assert res.block_id == b1.block_id
    assert res.start_offset is not None and res.end_offset is not None
    assert 0 <= res.start_offset < res.end_offset <= len(b1.text_en)


def test_exact_disambiguation_with_prefix_and_suffix() -> None:
    b1 = _blk(
        2,
        0,
        "First section: PSNR improves by 0.83 dB on LOL-v1 dataset.",
        bbox=[0.1, 0.1, 0.9, 0.2],
    )
    b2 = _blk(
        2,
        1,
        "Second section: PSNR improves by 0.83 dB on LOL-v2 dataset.",
        bbox=[0.1, 0.3, 0.9, 0.4],
    )
    res = resolve_quote_in_blocks(
        [b1, b2],
        page_no=2,
        quote="PSNR improves by 0.83 dB",
        prefix="Second section:",
        suffix="on LOL-v2",
    )
    assert res.precision == "exact"
    assert res.block_id == b2.block_id


def test_block_fallback_requires_80pct_and_20pct_lead() -> None:
    b1 = _blk(
        3,
        0,
        "Alpha beta gamma delta epsilon zeta eta theta iota kappa.",
        bbox=[0.1, 0.1, 0.9, 0.25],
    )
    b2 = _blk(
        3,
        1,
        "Completely unrelated paragraph discussing optimization schedules.",
        bbox=[0.1, 0.3, 0.9, 0.45],
    )
    # Reordered/paraphrased quote (no exact substring) with >= 80% token overlap with b1
    res = resolve_quote_in_blocks(
        [b1, b2],
        page_no=3,
        quote="alpha gamma beta delta epsilon zeta eta theta",
    )
    assert res.precision == "block"
    assert res.block_id == b1.block_id
    assert res.start_offset is None


def test_region_anchor_uses_bbox_coverage_or_degrades_to_page() -> None:
    b_fig = _blk(4, 0, "", bbox=[0.1, 0.2, 0.9, 0.6])
    b_other = _blk(4, 1, "Caption text", bbox=[0.1, 0.65, 0.9, 0.72])
    res_block = resolve_quote_in_blocks(
        [b_fig, b_other],
        page_no=4,
        quote="",
        bbox_list=[[0.15, 0.25, 0.85, 0.55]],
    )
    assert res_block.precision == "block"
    assert res_block.block_id == b_fig.block_id

    # Missing page -> unresolved
    res_unresolved = resolve_quote_in_blocks(
        [b_fig],
        page_no=99,
        quote="anything",
    )
    assert res_unresolved.precision == "unresolved"
    assert res_unresolved.block_id is None
