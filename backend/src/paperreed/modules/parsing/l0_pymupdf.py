from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

import pymupdf as fitz  # type: ignore[import-untyped]

from paperreed.core.storage import DomainError
from paperreed.modules.parsing.provider import NormalizedBlock, NormalizedDocument, PageGeometry
from paperreed.modules.parsing.schemas import BlockType, ParserChannel

_MAX_RENDER_PX = 2400
_CAPTION_RE = re.compile(r"^(?:fig(?:ure)?|table|tab\.|algorithm)\s*\d+", re.IGNORECASE)
_LIST_RE = re.compile(r"^(?:[\u2022\-\*]|\d+[\.\)]|\([a-z0-9]+\))\s+")
_ZH_RE = re.compile(r"[\u4e00-\u9fff]")


@dataclass(slots=True)
class _RawBlock:
    page_no: int
    kind: Literal["text", "image"]
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    avg_font_size: float
    raw_rect: tuple[float, float, float, float]


def _clamp_bbox(x0: float, y0: float, x1: float, y1: float) -> list[float]:
    nx0 = max(0.0, min(0.999, round(x0, 5)))
    ny0 = max(0.0, min(0.999, round(y0, 5)))
    nx1 = max(nx0 + 0.001, min(1.0, round(x1, 5)))
    ny1 = max(ny0 + 0.001, min(1.0, round(y1, 5)))
    return [nx0, ny0, nx1, ny1]


def _detect_lang(text: str) -> str:
    zh_count = len(_ZH_RE.findall(text))
    if zh_count >= 4 and zh_count / max(len(text), 1) > 0.15:
        return "zh"
    return "en"


def _content_hash(text: str, page_no: int, block_type: str) -> bytes:
    normalized = " ".join(text.split()).lower()
    payload = normalized if normalized else f"{block_type}:p{page_no}"
    return hashlib.sha256(payload.encode("utf-8")).digest()


def _render_clip(page: Any, rect: tuple[float, float, float, float]) -> tuple[bytes, str]:
    clip: Any = fitz.Rect(*rect)
    width = max(float(clip.width), 1.0)
    height = max(float(clip.height), 1.0)
    scale = min(2.0, _MAX_RENDER_PX / max(width, height))
    scale = max(scale, 0.5)
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip, alpha=False)
    try:
        return bytes(pix.tobytes("webp")), "webp"
    except Exception:
        return bytes(pix.tobytes("png")), "png"


def _sort_reading_order(blocks: list[_RawBlock]) -> list[_RawBlock]:
    """Two-column aware reading order: top full-width -> left col -> right col -> bottom full."""
    if len(blocks) <= 1:
        return blocks

    full_width: list[_RawBlock] = []
    left_col: list[_RawBlock] = []
    right_col: list[_RawBlock] = []

    for b in blocks:
        w = b.x1 - b.x0
        cx = (b.x0 + b.x1) / 2.0
        if w > 0.55 or (b.x0 < 0.42 and b.x1 > 0.58):
            full_width.append(b)
        elif cx < 0.5:
            left_col.append(b)
        else:
            right_col.append(b)

    # Not a two-column page if one side is empty
    if not left_col or not right_col:
        return sorted(blocks, key=lambda b: (round(b.y0, 3), round(b.x0, 3)))

    col_top = min(min(b.y0 for b in left_col), min(b.y0 for b in right_col))
    col_bottom = max(max(b.y1 for b in left_col), max(b.y1 for b in right_col))

    top_full = sorted(
        [b for b in full_width if b.y1 <= col_top + 0.03],
        key=lambda b: (b.y0, b.x0),
    )
    bottom_full = sorted(
        [b for b in full_width if b.y0 >= col_bottom - 0.03],
        key=lambda b: (b.y0, b.x0),
    )
    mid_full = sorted(
        [b for b in full_width if b not in top_full and b not in bottom_full],
        key=lambda b: (b.y0, b.x0),
    )
    left_sorted = sorted(left_col, key=lambda b: (b.y0, b.x0))
    right_sorted = sorted(right_col, key=lambda b: (b.y0, b.x0))

    return [*top_full, *left_sorted, *mid_full, *right_sorted, *bottom_full]


class L0PyMuPdfParser:
    channel: ParserChannel = "l0_pymupdf"
    adapter_version: str = "l0-pymupdf-v1"

    def parse_local(self, pdf_path: Path) -> NormalizedDocument:
        try:
            doc: Any = fitz.open(str(pdf_path))
        except Exception as exc:
            raise DomainError(
                "CORRUPT_PDF",
                f"PyMuPDF failed to open PDF: {type(exc).__name__}",
                status_code=422,
            ) from exc

        try:
            page_count = len(doc)
            if page_count == 0:
                raise DomainError("EMPTY_PDF", "PDF has zero pages", status_code=422)

            pages: list[PageGeometry] = []
            per_page_raw: list[list[_RawBlock]] = []
            margin_counter: Counter[str] = Counter()
            all_font_sizes: list[float] = []

            for page_idx in range(page_count):
                page: Any = doc[page_idx]
                page_no = page_idx + 1
                rect = page.rect
                crop = page.cropbox
                width = max(float(rect.width), 1.0)
                height = max(float(rect.height), 1.0)
                rotation = int(page.rotation or 0) % 360
                if rotation not in (0, 90, 180, 270):
                    rotation = 0

                raw_dict = cast(dict[str, Any], page.get_text("dict"))
                raw_blocks: list[_RawBlock] = []
                text_chars = 0

                for blk in cast(list[dict[str, Any]], raw_dict.get("blocks", [])):
                    btype = blk.get("type")
                    bbox = cast(list[float], blk.get("bbox", [0, 0, width, height]))
                    rx0, ry0, rx1, ry1 = (
                        float(bbox[0]),
                        float(bbox[1]),
                        float(bbox[2]),
                        float(bbox[3]),
                    )
                    nx0, ny0, nx1, ny1 = rx0 / width, ry0 / height, rx1 / width, ry1 / height

                    if btype == 0:
                        lines_text: list[str] = []
                        sizes: list[float] = []
                        for line in cast(list[dict[str, Any]], blk.get("lines", [])):
                            spans = cast(list[dict[str, Any]], line.get("spans", []))
                            line_str = "".join(str(s.get("text", "")) for s in spans).strip()
                            if line_str:
                                lines_text.append(line_str)
                            for s in spans:
                                sz = float(s.get("size", 0.0))
                                if sz > 0:
                                    sizes.append(sz)
                        joined = " ".join(lines_text).strip()
                        if not joined:
                            continue
                        text_chars += len(joined)
                        avg_sz = sum(sizes) / len(sizes) if sizes else 10.0
                        all_font_sizes.append(avg_sz)
                        if (ny1 < 0.08 or ny0 > 0.92) and len(joined) <= 80:
                            margin_counter[joined.lower()] += 1
                        raw_blocks.append(
                            _RawBlock(
                                page_no=page_no,
                                kind="text",
                                x0=nx0,
                                y0=ny0,
                                x1=nx1,
                                y1=ny1,
                                text=joined,
                                avg_font_size=avg_sz,
                                raw_rect=(rx0, ry0, rx1, ry1),
                            )
                        )
                    elif btype == 1 and (nx1 - nx0) >= 0.06 and (ny1 - ny0) >= 0.04:
                        raw_blocks.append(
                            _RawBlock(
                                page_no=page_no,
                                kind="image",
                                x0=nx0,
                                y0=ny0,
                                x1=nx1,
                                y1=ny1,
                                text="",
                                avg_font_size=0.0,
                                raw_rect=(rx0, ry0, rx1, ry1),
                            )
                        )

                has_text = text_chars >= 10
                pages.append(
                    PageGeometry(
                        page_no=page_no,
                        width_pt=width,
                        height_pt=height,
                        rotation=rotation,
                        cropbox={
                            "x0": float(crop.x0),
                            "y0": float(crop.y0),
                            "x1": float(crop.x1),
                            "y1": float(crop.y1),
                        },
                        has_text_layer=has_text,
                    )
                )
                per_page_raw.append(raw_blocks)

            # Median body font size for heading detection
            body_font = 10.0
            if all_font_sizes:
                sorted_sz = sorted(all_font_sizes)
                body_font = sorted_sz[len(sorted_sz) // 2]

            repeated_margins: set[str] = set()
            if page_count >= 3:
                threshold = max(3, int(page_count * 0.5))
                repeated_margins = {k for k, cnt in margin_counter.items() if cnt >= threshold}

            blocks_out: list[NormalizedBlock] = []
            order_idx = 0
            fallback_pages = 0
            current_section: str | None = None

            for page_idx, page_geo in enumerate(pages):
                page_obj: Any = doc[page_idx]
                raw_list = per_page_raw[page_idx]

                if not page_geo.has_text_layer:
                    fallback_pages += 1
                    img_bytes, img_ext = _render_clip(
                        page_obj,
                        (0.0, 0.0, page_geo.width_pt, page_geo.height_pt),
                    )
                    blocks_out.append(
                        NormalizedBlock(
                            page_no=page_geo.page_no,
                            order_index=order_idx,
                            block_type="fallback",
                            heading_level=None,
                            bbox=[0.0, 0.0, 1.0, 1.0],
                            section_path=current_section,
                            text_en="",
                            source_lang="en",
                            latex=None,
                            table_html=None,
                            quality="fallback",
                            content_sha256=_content_hash("", page_geo.page_no, "fallback"),
                            region_image_bytes=img_bytes,
                            region_image_ext=img_ext,
                        )
                    )
                    order_idx += 1
                    continue

                filtered = [
                    b
                    for b in raw_list
                    if not (
                        b.kind == "text"
                        and (b.y1 < 0.08 or b.y0 > 0.92)
                        and b.text.lower() in repeated_margins
                    )
                ]
                ordered = _sort_reading_order(filtered)

                for b in ordered:
                    norm_bbox = _clamp_bbox(b.x0, b.y0, b.x1, b.y1)
                    if b.kind == "image":
                        img_bytes, img_ext = _render_clip(page_obj, b.raw_rect)
                        blocks_out.append(
                            NormalizedBlock(
                                page_no=page_geo.page_no,
                                order_index=order_idx,
                                block_type="figure",
                                heading_level=None,
                                bbox=norm_bbox,
                                section_path=current_section,
                                text_en="",
                                source_lang="en",
                                latex=None,
                                table_html=None,
                                quality="ok",
                                content_sha256=_content_hash("", page_geo.page_no, "figure"),
                                region_image_bytes=img_bytes,
                                region_image_ext=img_ext,
                            )
                        )
                        order_idx += 1
                        continue

                    block_type: BlockType = "paragraph"
                    heading_level: int | None = None
                    if _CAPTION_RE.match(b.text):
                        block_type = "caption"
                    elif _LIST_RE.match(b.text):
                        block_type = "list"
                    elif b.avg_font_size >= body_font * 1.18 and len(b.text) <= 180:
                        block_type = "heading"
                        heading_level = 1 if b.avg_font_size >= body_font * 1.45 else 2
                        current_section = b.text[:160]

                    blocks_out.append(
                        NormalizedBlock(
                            page_no=page_geo.page_no,
                            order_index=order_idx,
                            block_type=block_type,
                            heading_level=heading_level,
                            bbox=norm_bbox,
                            section_path=current_section,
                            text_en=b.text,
                            source_lang=_detect_lang(b.text),
                            latex=None,
                            table_html=None,
                            quality="ok",
                            content_sha256=_content_hash(b.text, page_geo.page_no, block_type),
                        )
                    )
                    order_idx += 1

            return NormalizedDocument(
                channel=self.channel,
                adapter_version=self.adapter_version,
                provider_model="pymupdf",
                pages=pages,
                blocks=blocks_out,
                quality={
                    "page_count": page_count,
                    "fallback_pages": fallback_pages,
                    "block_count": len(blocks_out),
                    "has_degraded_pages": fallback_pages > 0,
                },
            )
        finally:
            doc.close()
