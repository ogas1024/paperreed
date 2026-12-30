from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, LargeBinary, SmallInteger, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from paperreed.core.db import Base


class ChatSessionModel(Base):
    __tablename__ = "chat_sessions"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    is_ephemeral: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ephemeral_lease_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    scope_type: Mapped[str] = mapped_column(Text, nullable=False)
    doc_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    project_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    origin_anchor_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False, default="新对话")
    title_is_auto: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    model_slot: Mapped[str] = mapped_column(Text, nullable=False, default="reasoning_llm")
    work_depth: Mapped[str] = mapped_column(Text, nullable=False, default="fast")
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ChatTurnModel(Base):
    __tablename__ = "chat_turns"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    session_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="running")
    answer_mode: Mapped[str] = mapped_column(Text, nullable=False, default="fixed_rag")
    work_depth: Mapped[str] = mapped_column(Text, nullable=False, default="fast")
    model_slot: Mapped[str] = mapped_column(Text, nullable=False, default="reasoning_llm")
    model_used: Mapped[str | None] = mapped_column(Text, nullable=True)
    retrieval_mode_actual: Mapped[str | None] = mapped_column(Text, nullable=True)
    allowed_doc_ids: Mapped[list[UUID]] = mapped_column(
        ARRAY(PG_UUID(as_uuid=True)), nullable=False
    )
    scope_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    library_recommend_grant: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    viewport_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    honesty_flags_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    usage_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TurnDocumentModel(Base):
    __tablename__ = "turn_documents"

    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    turn_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    doc_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    revision_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    chunk_set_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    space_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)


class ChatMessageModel(Base):
    __tablename__ = "chat_messages"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    session_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    turn_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    content_md: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MessageAnchorModel(Base):
    __tablename__ = "message_anchors"

    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    message_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    seq: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    anchor_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)


class ToolEventModel(Base):
    __tablename__ = "tool_events"

    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    turn_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    seq: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    tool_name: Mapped[str] = mapped_column(Text, nullable=False)
    args_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    result_digest_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    source_doc_ids: Mapped[list[UUID]] = mapped_column(
        ARRAY(PG_UUID(as_uuid=True)), nullable=False, default=list
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)


class TurnEvidenceModel(Base):
    __tablename__ = "turn_evidence"

    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    turn_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    ref_number: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_kind: Mapped[str] = mapped_column(Text, nullable=False)
    doc_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    revision_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    block_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    note_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    annotation_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    page_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bbox_json: Mapped[list[float] | None] = mapped_column(JSONB, nullable=True)
    snippet: Mapped[str] = mapped_column(Text, nullable=False)
    source_tool: Mapped[str] = mapped_column(Text, nullable=False)
    rank_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    sent_to_model: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class CitationModel(Base):
    __tablename__ = "citations"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    message_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    turn_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    ref_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    anchor_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
