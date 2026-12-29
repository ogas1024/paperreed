from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

AnchorCarrier = Literal["structured_en", "structured_zh", "pdf_text", "pdf_region"]
LocateView = Literal["pdf", "structured"]
AnchorPrecision = Literal["exact", "block", "page", "unresolved"]
AnnotationColor = Literal["amber", "blue", "green", "rose", "purple"]


class StrictDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AnchorCreateRequest(StrictDTO):
    doc_id: UUID
    carrier: AnchorCarrier = "structured_en"
    origin_revision_id: UUID | None = None
    origin_block_id: UUID | None = None
    page_no: int = Field(ge=1)
    bbox_list: list[list[float]] = Field(min_length=1, max_length=64)
    start_offset: int | None = Field(default=None, ge=0)
    end_offset: int | None = Field(default=None, ge=0)
    text_quote: str = Field(default="", max_length=4000)
    prefix: str = Field(default="", max_length=500)
    suffix: str = Field(default="", max_length=500)
    zh_quote: str | None = Field(default=None, max_length=4000)
    capture_region_image: bool = False


class AnchorDTO(StrictDTO):
    id: UUID
    doc_id: UUID
    carrier: AnchorCarrier
    origin_revision_id: UUID | None = None
    origin_block_id: UUID | None = None
    page_no: int
    bbox_list: list[list[float]] = Field(default_factory=list[list[float]])
    start_offset: int | None = None
    end_offset: int | None = None
    text_quote: str = ""
    prefix: str = ""
    suffix: str = ""
    zh_quote: str | None = None
    region_image_url: str | None = None
    created_at: datetime


class AnchorLocateResponse(StrictDTO):
    anchor_id: UUID
    doc_id: UUID
    view: LocateView
    precision: AnchorPrecision
    revision_id: UUID | None = None
    page_no: int
    bbox_list: list[list[float]] = Field(default_factory=list[list[float]])
    block_id: UUID | None = None
    start_offset: int | None = None
    end_offset: int | None = None
    text_quote: str = ""
    score: float | None = None
    resolver_version: str | None = None
    region_image_url: str | None = None


class AnnotationCreateRequest(StrictDTO):
    anchor_id: UUID | None = None
    anchor: AnchorCreateRequest | None = None
    color: AnnotationColor = "amber"
    comment_md: str = Field(default="", max_length=16000)


class AnnotationUpdateRequest(StrictDTO):
    color: AnnotationColor | None = None
    comment_md: str | None = Field(default=None, max_length=16000)


class AnnotationDTO(StrictDTO):
    id: UUID
    doc_id: UUID
    anchor_id: UUID
    color: AnnotationColor
    comment_md: str
    revision: int
    anchor: AnchorDTO
    projection: AnchorLocateResponse | None = None
    created_at: datetime
    updated_at: datetime


class AnnotationListResponse(StrictDTO):
    items: list[AnnotationDTO]
