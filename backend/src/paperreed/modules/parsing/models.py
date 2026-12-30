from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    REAL,
    Boolean,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from paperreed.core.db import Base


class PdfPageModel(Base):
    __tablename__ = "pdf_pages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "doc_id"], ["documents.user_id", "documents.id"], ondelete="CASCADE"
        ),
    )

    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    doc_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    page_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    width_pt: Mapped[float] = mapped_column(REAL, nullable=False)
    height_pt: Mapped[float] = mapped_column(REAL, nullable=False)
    rotation: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    cropbox_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    has_text_layer: Mapped[bool] = mapped_column(Boolean, nullable=False)


class ParseRevisionModel(Base):
    __tablename__ = "parse_revisions"
    __table_args__ = (
        UniqueConstraint("user_id", "id"),
        UniqueConstraint("user_id", "doc_id", "id"),
        ForeignKeyConstraint(
            ["user_id", "doc_id"], ["documents.user_id", "documents.id"], ondelete="CASCADE"
        ),
        Index("idx_parse_revisions_doc", "user_id", "doc_id", text("created_at DESC")),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    doc_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    provider_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    adapter_version: Mapped[str] = mapped_column(Text, nullable=False)
    pdf_sha256: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    remote_job_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    quality_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    block_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_by: Mapped[str] = mapped_column(Text, nullable=False, default="auto")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DocumentBlockModel(Base):
    __tablename__ = "document_blocks"
    __table_args__ = (
        UniqueConstraint("user_id", "id"),
        UniqueConstraint("user_id", "doc_id", "revision_id", "id"),
        UniqueConstraint("revision_id", "order_index"),
        ForeignKeyConstraint(
            ["user_id", "doc_id", "revision_id"],
            ["parse_revisions.user_id", "parse_revisions.doc_id", "parse_revisions.id"],
            ondelete="CASCADE",
        ),
        Index("idx_blocks_page", "user_id", "revision_id", "page_no"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    doc_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    revision_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    page_no: Mapped[int] = mapped_column(Integer, nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    block_type: Mapped[str] = mapped_column(Text, nullable=False)
    heading_level: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    bbox_json: Mapped[list[float]] = mapped_column(JSONB, nullable=False)
    section_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    text_en: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_lang: Mapped[str] = mapped_column(Text, nullable=False, default="en")
    latex: Mapped[str | None] = mapped_column(Text, nullable=True)
    table_html: Mapped[str | None] = mapped_column(Text, nullable=True)
    region_image_rel_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    continuation_group: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_sha256: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    quality: Mapped[str] = mapped_column(Text, nullable=False, default="ok")
