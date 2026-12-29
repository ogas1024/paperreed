from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from thesis.modules.parsing.schemas import BlockType, ParserChannel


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


class DocumentParserProvider(Protocol):
    channel: ParserChannel
    adapter_version: str

    def parse_local(self, pdf_path: Path) -> NormalizedDocument: ...
