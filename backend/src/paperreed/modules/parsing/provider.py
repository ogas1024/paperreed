from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from paperreed.modules.parsing.schemas import BlockType, ParserChannel


@dataclass(frozen=True, slots=True)
class PageGeometry:
    page_no: int
    width_pt: float
    height_pt: float
    rotation: int
    cropbox: dict[str, float]
    has_text_layer: bool


@dataclass(frozen=True, slots=True)
class NormalizedBlock:
    page_no: int
    order_index: int
    block_type: BlockType
    heading_level: int | None
    bbox: list[float]  # [x0, y0, x1, y1] normalized in [0, 1]
    section_path: str | None
    text_en: str
    source_lang: str
    latex: str | None
    table_html: str | None
    quality: Literal["ok", "low", "fallback"]
    content_sha256: bytes
    region_image_bytes: bytes | None = None
    region_image_ext: str = "webp"


@dataclass(frozen=True, slots=True)
class NormalizedDocument:
    channel: ParserChannel
    adapter_version: str
    provider_model: str | None
    pages: list[PageGeometry]
    blocks: list[NormalizedBlock]
    quality: dict[str, Any] = field(default_factory=dict[str, Any])


@dataclass(frozen=True, slots=True)
class RemoteJob:
    job_id: str
    mode: Literal["batch", "task", "paddle"] = "batch"
    extra: dict[str, str] = field(default_factory=dict[str, str])


@dataclass(frozen=True, slots=True)
class PollResult:
    state: Literal["pending", "running", "done", "failed"]
    artifact_url: str | None = None
    total_pages: int | None = None
    extracted_pages: int | None = None
    error_message: str | None = None
    retryable: bool = True


class DocumentParserProvider(Protocol):
    channel: ParserChannel
    adapter_version: str

    def parse_local(self, pdf_path: Path) -> NormalizedDocument: ...


def clamp_and_unrotate_bbox(bbox: list[float], *, rotation: int = 0) -> list[float]:
    """Normalize [x0, y0, x1, y1] into [0, 1] with x0 < x1, y0 < y1 and inverse rotation."""
    x0, y0, x1, y1 = (
        max(0.0, min(1.0, float(bbox[0]))),
        max(0.0, min(1.0, float(bbox[1]))),
        max(0.0, min(1.0, float(bbox[2]))),
        max(0.0, min(1.0, float(bbox[3]))),
    )
    if x1 <= x0:
        x1 = min(1.0, x0 + 0.002)
        if x1 <= x0:
            x0 = max(0.0, x1 - 0.002)
    if y1 <= y0:
        y1 = min(1.0, y0 + 0.002)
        if y1 <= y0:
            y0 = max(0.0, y1 - 0.002)

    rot = rotation % 360
    if rot == 90:
        # Inverse of 90 deg CW: (x, y) -> (y, 1 - x)
        nx0, ny0, nx1, ny1 = y0, 1.0 - x1, y1, 1.0 - x0
    elif rot == 180:
        nx0, ny0, nx1, ny1 = 1.0 - x1, 1.0 - y1, 1.0 - x0, 1.0 - y0
    elif rot == 270:
        nx0, ny0, nx1, ny1 = 1.0 - y1, x0, 1.0 - y0, x1
    else:
        nx0, ny0, nx1, ny1 = x0, y0, x1, y1

    return [
        round(max(0.0, min(1.0, nx0)), 4),
        round(max(0.0, min(1.0, ny0)), 4),
        round(max(0.0, min(1.0, nx1)), 4),
        round(max(0.0, min(1.0, ny1)), 4),
    ]


def compute_page_coverage_quality(
    pages: list[PageGeometry],
    blocks: list[NormalizedBlock],
) -> dict[str, Any]:
    total_pages = len(pages)
    covered = sorted({b.page_no for b in blocks if 1 <= b.page_no <= total_pages})
    missing = [p for p in range(1, total_pages + 1) if p not in set(covered)]
    coverage_ratio = (len(covered) / total_pages) if total_pages > 0 else 0.0
    formula_count = sum(1 for b in blocks if b.block_type == "math")
    table_count = sum(1 for b in blocks if b.block_type == "table")
    figure_count = sum(1 for b in blocks if b.block_type == "figure")
    fallback_pages = len({b.page_no for b in blocks if b.quality == "fallback"})
    return {
        "total_pages": total_pages,
        "covered_pages": len(covered),
        "missing_pages": missing,
        "page_coverage_ratio": round(coverage_ratio, 4),
        "formula_count": formula_count,
        "table_count": table_count,
        "figure_count": figure_count,
        "fallback_pages": fallback_pages,
        "has_degraded_pages": fallback_pages > 0 or bool(missing),
    }
