from __future__ import annotations

from pathlib import Path
from typing import Any

import pymupdf as fitz  # type: ignore[import-untyped]
import pytest

from paperreed.core.storage import DomainError
from paperreed.modules.parsing.l0_pymupdf import L0PyMuPdfParser


def _build_two_column_pdf(path: Path) -> None:
    doc: Any = fitz.open()
    page: Any = doc.new_page(width=612, height=792)
    # Full-width title
    page.insert_text((72, 64), "Frequency-Domain Low-Light Enhancement", fontsize=18)
    # Left column paragraphs
    page.insert_textbox(
        fitz.Rect(50, 120, 280, 260),
        "LEFT_COL_FIRST: We propose a frequency decomposition module for low-light images.",
        fontsize=11,
    )
    page.insert_textbox(
        fitz.Rect(50, 290, 280, 420),
        "LEFT_COL_SECOND: The amplitude and phase branches are processed separately.",
        fontsize=11,
    )
    # Right column paragraphs (placed at same y as left column!)
    page.insert_textbox(
        fitz.Rect(330, 120, 560, 260),
        "RIGHT_COL_FIRST: Experiments on LOL-v1 show 0.83 dB PSNR improvement.",
        fontsize=11,
    )
    page.insert_textbox(
        fitz.Rect(330, 290, 560, 420),
        "RIGHT_COL_SECOND: Ablation studies confirm the effectiveness of each component.",
        fontsize=11,
    )
    doc.save(str(path))
    doc.close()


def _build_no_text_pdf(path: Path) -> None:
    doc: Any = fitz.open()
    page: Any = doc.new_page(width=400, height=500)
    # Draw vector shape only — zero text layer
    page.draw_rect(fitz.Rect(40, 40, 360, 460), color=(0, 0, 1), fill=(0.9, 0.9, 0.95))
    doc.save(str(path))
    doc.close()


def test_l0_two_column_reading_order_and_normalized_bbox(tmp_path: Path) -> None:
    pdf_path = tmp_path / "two_col.pdf"
    _build_two_column_pdf(pdf_path)

    parser = L0PyMuPdfParser()
    result = parser.parse_local(pdf_path)

    assert len(result.pages) == 1
    assert result.pages[0].has_text_layer is True
    assert result.quality["has_degraded_pages"] is False

    texts = [b.text_en for b in result.blocks]
    idx_title = next(i for i, t in enumerate(texts) if "Frequency-Domain" in t)
    idx_l1 = next(i for i, t in enumerate(texts) if "LEFT_COL_FIRST" in t)
    idx_l2 = next(i for i, t in enumerate(texts) if "LEFT_COL_SECOND" in t)
    idx_r1 = next(i for i, t in enumerate(texts) if "RIGHT_COL_FIRST" in t)
    idx_r2 = next(i for i, t in enumerate(texts) if "RIGHT_COL_SECOND" in t)

    assert idx_title < idx_l1 < idx_l2 < idx_r1 < idx_r2
    for b in result.blocks:
        x0, y0, x1, y1 = b.bbox
        assert 0.0 <= x0 < x1 <= 1.0
        assert 0.0 <= y0 < y1 <= 1.0


def test_l0_no_text_page_generates_fallback_crop(tmp_path: Path) -> None:
    pdf_path = tmp_path / "scanned.pdf"
    _build_no_text_pdf(pdf_path)

    parser = L0PyMuPdfParser()
    result = parser.parse_local(pdf_path)

    assert len(result.pages) == 1
    assert result.pages[0].has_text_layer is False
    assert result.quality["has_degraded_pages"] is True
    assert len(result.blocks) == 1
    blk = result.blocks[0]
    assert blk.block_type == "fallback"
    assert blk.quality == "fallback"
    assert blk.region_image_bytes is not None
    assert len(blk.region_image_bytes) > 100


def test_l0_corrupt_pdf_raises_domain_error(tmp_path: Path) -> None:
    bad_path = tmp_path / "corrupt.pdf"
    bad_path.write_bytes(b"%PDF-1.7\nnot-a-valid-xref-stream")

    parser = L0PyMuPdfParser()
    with pytest.raises(DomainError) as exc_info:
        parser.parse_local(bad_path)
    assert exc_info.value.code == "CORRUPT_PDF"
