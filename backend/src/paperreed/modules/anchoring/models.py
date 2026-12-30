from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    REAL,
    BigInteger,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from paperreed.core.db import Base


class AnchorModel(Base):
    __tablename__ = "anchors"
    __table_args__ = (
        UniqueConstraint("user_id", "id"),
        ForeignKeyConstraint(
            ["user_id", "doc_id"], ["documents.user_id", "documents.id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["user_id", "doc_id", "origin_revision_id"],
            ["parse_revisions.user_id", "parse_revisions.doc_id", "parse_revisions.id"],
        ),
        ForeignKeyConstraint(
            ["user_id", "origin_block_id"], ["document_blocks.user_id", "document_blocks.id"]
        ),
        Index("idx_anchors_doc", "user_id", "doc_id", "page_no"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    doc_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    carrier: Mapped[str] = mapped_column(Text, nullable=False)
    origin_revision_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    origin_block_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    page_no: Mapped[int] = mapped_column(Integer, nullable=False)
    bbox_list_json: Mapped[list[list[float]]] = mapped_column(JSONB, nullable=False, default=list)
    parts_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    start_offset: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_offset: Mapped[int | None] = mapped_column(Integer, nullable=True)
    text_quote: Mapped[str] = mapped_column(Text, nullable=False, default="")
    prefix: Mapped[str] = mapped_column(Text, nullable=False, default="")
    suffix: Mapped[str] = mapped_column(Text, nullable=False, default="")
    zh_quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    region_image_rel_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AnchorProjectionModel(Base):
    __tablename__ = "anchor_projections"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "anchor_id"], ["anchors.user_id", "anchors.id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["user_id", "revision_id"],
            ["parse_revisions.user_id", "parse_revisions.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["user_id", "block_id"],
            ["document_blocks.user_id", "document_blocks.id"],
            ondelete="CASCADE",
        ),
    )

    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    anchor_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    revision_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    part_no: Mapped[int] = mapped_column(SmallInteger, primary_key=True, default=0)
    block_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    start_offset: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_offset: Mapped[int | None] = mapped_column(Integer, nullable=True)
    precision: Mapped[str] = mapped_column(Text, nullable=False)
    score: Mapped[float | None] = mapped_column(REAL, nullable=True)
    resolver_version: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AnnotationModel(Base):
    __tablename__ = "annotations"
    __table_args__ = (
        UniqueConstraint("user_id", "id"),
        UniqueConstraint("user_id", "anchor_id"),
        ForeignKeyConstraint(
            ["user_id", "doc_id"], ["documents.user_id", "documents.id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(["user_id", "anchor_id"], ["anchors.user_id", "anchors.id"]),
        Index("idx_annotations_doc", "user_id", "doc_id"),
        Index(
            "idx_annotations_comment_trgm",
            "comment_md",
            postgresql_using="gin",
            postgresql_ops={"comment_md": "gin_trgm_ops"},
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    doc_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    anchor_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    color: Mapped[str] = mapped_column(Text, nullable=False, default="amber")
    comment_md: Mapped[str] = mapped_column(Text, nullable=False, default="")
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
