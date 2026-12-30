from __future__ import annotations

import io
import json
import stat
import zipfile
from pathlib import Path
from typing import Any

import pytest

from paperreed.core.storage import DomainError
from paperreed.modules.parsing.l1_mineru import (
    normalize_mineru_content_list,
    safe_extract_mineru_zip,
)
from paperreed.modules.parsing.l1_paddle import normalize_paddle_jsonl
from paperreed.modules.parsing.provider import PageGeometry

SPIKE_ROOT = Path(__file__).resolve().parents[3] / "spikes" / "pdf_parser_benchmark" / "outputs"


def _make_pages(count: int) -> list[PageGeometry]:
    return [
        PageGeometry(
            page_no=i + 1,
            width_pt=612.0,
            height_pt=792.0,
            rotation=0,
            cropbox={"x0": 0.0, "y0": 0.0, "x1": 612.0, "y1": 792.0},
            has_text_layer=True,
        )
        for i in range(count)
    ]


@pytest.mark.parametrize("paper_slug", ["FRBNet", "MDMS"])
def test_mineru_v4_golden_normalization_from_spike(paper_slug: str) -> None:
    zip_path = SPIKE_ROOT / paper_slug / "mineru_vlm" / "result.zip"
    if not zip_path.is_file():
        pytest.skip(f"Spike artifact missing: {zip_path}")

    raw_items, images = safe_extract_mineru_zip(zip_path.read_bytes())
    assert len(raw_items) > 20
    assert len(images) > 0

    max_page = max(int(b.get("page_idx", 0)) for b in raw_items) + 1
    doc = normalize_mineru_content_list(raw_items, _make_pages(max_page), images=images)

    assert doc.channel == "l1_mineru_vlm"
    assert len(doc.blocks) > 20
    assert doc.quality["page_coverage_ratio"] >= 0.90
    assert doc.quality["formula_count"] > 0
    assert doc.quality["table_count"] > 0

    seen_orders: set[int] = set()
    for blk in doc.blocks:
        assert blk.order_index not in seen_orders
        seen_orders.add(blk.order_index)
        assert 1 <= blk.page_no <= max_page
        x0, y0, x1, y1 = blk.bbox
        assert 0.0 <= x0 < x1 <= 1.0
        assert 0.0 <= y0 < y1 <= 1.0


@pytest.mark.parametrize("paper_slug", ["FRBNet", "MDMS"])
def test_paddle_vl_1_8_golden_normalization_from_spike(paper_slug: str) -> None:
    jsonl_path = SPIKE_ROOT / paper_slug / "paddle_vl_1_8" / "raw_result.jsonl"
    if not jsonl_path.is_file():
        pytest.skip(f"Spike artifact missing: {jsonl_path}")

    raw_text = jsonl_path.read_text(encoding="utf-8")
    doc = normalize_paddle_jsonl(raw_text, pages=[])

    assert doc.channel == "l1_paddle_vl"
    assert len(doc.blocks) > 20
    assert doc.quality["page_coverage_ratio"] >= 0.90
    assert doc.quality["formula_count"] > 0

    # Verify formula_number merging produced at least one \tag{...} in math blocks
    math_blocks = [b for b in doc.blocks if b.block_type == "math" and b.latex]
    assert any(r"\tag{" in (b.latex or "") for b in math_blocks)

    for blk in doc.blocks:
        x0, y0, x1, y1 = blk.bbox
        assert 0.0 <= x0 < x1 <= 1.0
        assert 0.0 <= y0 < y1 <= 1.0


def test_paddle_ambiguous_formula_number_not_force_merged() -> None:
    """Two display formulas overlapping the same formula_number must NOT force-merge."""
    payload: dict[str, Any] = {
        "result": {
            "layoutParsingResults": [
                {
                    "prunedResult": {
                        "width": 1000,
                        "height": 1000,
                        "parsing_res_list": [
                            {
                                "block_label": "display_formula",
                                "block_bbox": [100, 200, 450, 260],
                                "block_content": "$$a = b$$",
                            },
                            {
                                "block_label": "display_formula",
                                "block_bbox": [480, 205, 800, 265],
                                "block_content": "$$c = d$$",
                            },
                            {
                                "block_label": "formula_number",
                                "block_bbox": [850, 215, 920, 250],
                                "block_content": "(1)",
                            },
                        ],
                    }
                }
            ]
        }
    }
    doc = normalize_paddle_jsonl(json.dumps(payload), _make_pages(1))
    math_blocks = [b for b in doc.blocks if b.block_type == "math"]
    assert all(r"\tag{1}" not in (b.latex or "") for b in math_blocks)


def test_mineru_zip_rejects_traversal_and_symlinks() -> None:
    # 1. Path traversal
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../evil.txt", "boom")
    with pytest.raises(DomainError) as exc_info:
        safe_extract_mineru_zip(buf.getvalue())
    assert exc_info.value.code == "UNSAFE_ARCHIVE"

    # 2. Symlink entry
    buf2 = io.BytesIO()
    with zipfile.ZipFile(buf2, "w") as zf:
        zi = zipfile.ZipInfo("link_to_etc")
        zi.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(zi, "/etc/passwd")
    with pytest.raises(DomainError) as exc_info2:
        safe_extract_mineru_zip(buf2.getvalue())
    assert exc_info2.value.code == "UNSAFE_ARCHIVE"


def test_mineru_coverage_quality_detects_missing_pages() -> None:
    items = [
        {"type": "text", "text": "Only page 1 text", "bbox": [100, 100, 800, 200], "page_idx": 0}
    ]
    doc = normalize_mineru_content_list(items, _make_pages(4))
    assert doc.quality["missing_pages"] == [2, 3, 4]
    assert doc.quality["page_coverage_ratio"] == 0.25
