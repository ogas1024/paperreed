from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    DateTime,
    ForeignKeyConstraint,
    Integer,
    LargeBinary,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from paperreed.core.db import Base


class TranslationArtifactModel(Base):
    __tablename__ = "translation_artifacts"
    __table_args__ = (
        UniqueConstraint("user_id", "id"),
        UniqueConstraint("user_id", "doc_id"),
        ForeignKeyConstraint(
            ["user_id", "doc_id", "revision_id"],
            ["parse_revisions.user_id", "parse_revisions.doc_id", "parse_revisions.id"],
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    doc_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    revision_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    profile_hash: Mapped[str] = mapped_column(Text, nullable=False)
    glossary_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    style_instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    model_used: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="running")
    total_blocks: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    done_blocks: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_blocks: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    zh_md_rel_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    bilingual_md_rel_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    html_rel_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class TranslatedBlockModel(Base):
    __tablename__ = "translated_blocks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "artifact_id"],
            ["translation_artifacts.user_id", "translation_artifacts.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["user_id", "block_id"],
            ["document_blocks.user_id", "document_blocks.id"],
            ondelete="CASCADE",
        ),
    )

    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    artifact_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    block_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    source_sha256: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    text_zh: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    flags_json: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
