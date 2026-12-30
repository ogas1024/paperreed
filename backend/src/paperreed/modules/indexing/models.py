from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pgvector.sqlalchemy import Vector  # type: ignore[import-untyped]
from sqlalchemy import (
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


class ChunkSetModel(Base):
    __tablename__ = "chunk_sets"
    __table_args__ = (
        UniqueConstraint("user_id", "id"),
        UniqueConstraint("revision_id", "config_hash"),
        ForeignKeyConstraint(
            ["user_id", "doc_id", "revision_id"],
            ["parse_revisions.user_id", "parse_revisions.doc_id", "parse_revisions.id"],
            ondelete="CASCADE",
        ),
        Index(
            "uq_chunk_sets_online", "revision_id", unique=True, postgresql_where=text("is_online")
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    doc_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    revision_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    config_hash: Mapped[str] = mapped_column(Text, nullable=False)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    tokenizer_id: Mapped[str] = mapped_column(Text, nullable=False)
    analyzer_version: Mapped[str] = mapped_column(Text, nullable=False)
    is_online: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="building")
    chunk_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ChunkModel(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("user_id", "id"),
        UniqueConstraint("chunk_set_id", "ordinal"),
        ForeignKeyConstraint(
            ["user_id", "chunk_set_id"], ["chunk_sets.user_id", "chunk_sets.id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["user_id", "doc_id"], ["documents.user_id", "documents.id"], ondelete="CASCADE"
        ),
        Index("idx_chunks_set", "user_id", "chunk_set_id", "ordinal"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    doc_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    chunk_set_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    page_start: Mapped[int] = mapped_column(Integer, nullable=False)
    page_end: Mapped[int] = mapped_column(Integer, nullable=False)
    section_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    content_sha256: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    lex_terms: Mapped[dict[str, int]] = mapped_column(JSONB, nullable=False)
    lex_len: Mapped[int] = mapped_column(Integer, nullable=False)


class ChunkBlockModel(Base):
    __tablename__ = "chunk_blocks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "chunk_id"], ["chunks.user_id", "chunks.id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["user_id", "block_id"],
            ["document_blocks.user_id", "document_blocks.id"],
            ondelete="CASCADE",
        ),
        Index("idx_chunk_blocks_block", "user_id", "block_id"),
    )

    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    chunk_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    seq: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    block_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    block_char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    block_char_end: Mapped[int] = mapped_column(Integer, nullable=False)


class ChunkEmbeddingModel(Base):
    __tablename__ = "chunk_embeddings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "chunk_id"], ["chunks.user_id", "chunks.id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["user_id", "space_id"],
            ["embedding_spaces.user_id", "embedding_spaces.id"],
            ondelete="CASCADE",
        ),
        Index("idx_chunk_embeddings_space", "user_id", "space_id"),
    )

    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    chunk_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    space_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    dim: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[Any] = mapped_column(Vector(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DocumentEmbeddingModel(Base):
    __tablename__ = "document_embeddings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "doc_id"], ["documents.user_id", "documents.id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["user_id", "space_id"],
            ["embedding_spaces.user_id", "embedding_spaces.id"],
            ondelete="CASCADE",
        ),
    )

    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    doc_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    space_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    dim: Mapped[int] = mapped_column(Integer, nullable=False)
    source_sha256: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    embedding: Mapped[Any] = mapped_column(Vector(), nullable=False)
