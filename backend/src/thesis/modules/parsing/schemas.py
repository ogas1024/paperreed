from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

ParserChannel = Literal["l0_pymupdf", "l1_mineru_vlm", "l1_paddle_vl"]
BlockType = Literal[
    "heading",
    "paragraph",
    "list",
    "math",
    "figure",
    "table",
    "caption",
    "code",
    "reference",
    "fallback",
]


class StrictDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ParseRevisionDTO(StrictDTO):
    id: UUID
    doc_id: UUID
    channel: ParserChannel
    provider_model: str | None = None
    adapter_version: str
    status: Literal["pending", "running", "succeeded", "failed", "rejected"]
    quality: dict[str, Any] = Field(default_factory=dict)
    page_count: int | None = None
    block_count: int | None = None
    error_code: str | None = None
    requested_by: str
    created_at: datetime
    finished_at: datetime | None = None


class RevisionListResponse(StrictDTO):
    active_revision_id: UUID | None = None
    items: list[ParseRevisionDTO]


class DocumentBlockDTO(StrictDTO):
    id: UUID
    doc_id: UUID
    revision_id: UUID
    page_no: int
    order_index: int
    block_type: BlockType
    heading_level: int | None = None
    bbox: list[float]
    section_path: str | None = None
    text_en: str
    text_zh: str | None = None
    translation_status: Literal["ok", "flagged", "failed"] | None = None
    translation_flags: list[str] = Field(default_factory=list)
    source_lang: str
    latex: str | None = None
    table_html: str | None = None
    asset_url: str | None = None
    quality: Literal["ok", "low", "fallback"]
    source_channel: ParserChannel


class BlockListResponse(StrictDTO):
    revision_id: UUID | None = None
    channel: ParserChannel | None = None
    items: list[DocumentBlockDTO]


class ReparseRequest(StrictDTO):
    channel: ParserChannel = "l0_pymupdf"


class ReparseResponse(StrictDTO):
    task_id: UUID
    channel: ParserChannel
    status: str
