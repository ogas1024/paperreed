from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select

from thesis.core.db import TenantSession
from thesis.modules.chat.models import (
    ChatMessageModel,
    ChatSessionModel,
    ChatTurnModel,
    CitationModel,
    MessageAnchorModel,
    ToolEventModel,
    TurnDocumentModel,
    TurnEvidenceModel,
)


class ChatRepo:
    def create_session(self, ts: TenantSession, row: ChatSessionModel) -> ChatSessionModel:
        ts.raw.add(row)
        ts.raw.flush()
        return row

    def get_session(self, ts: TenantSession, session_id: UUID) -> ChatSessionModel | None:
        stmt = select(ChatSessionModel).where(
            ChatSessionModel.user_id == ts.actor.user_id,
            ChatSessionModel.id == session_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def list_sessions(
        self,
        ts: TenantSession,
        *,
        doc_id: UUID | None = None,
        scope_type: str | None = None,
        limit: int = 50,
    ) -> list[ChatSessionModel]:
        stmt = select(ChatSessionModel).where(
            ChatSessionModel.user_id == ts.actor.user_id,
            ChatSessionModel.is_ephemeral.is_(False),
        )
        if doc_id is not None:
            stmt = stmt.where(ChatSessionModel.doc_id == doc_id)
        if scope_type is not None:
            stmt = stmt.where(ChatSessionModel.scope_type == scope_type)
        stmt = stmt.order_by(ChatSessionModel.updated_at.desc()).limit(limit)
        return list(ts.raw.execute(stmt).scalars().all())

    def delete_session(self, ts: TenantSession, row: ChatSessionModel) -> None:
        ts.raw.delete(row)
        ts.raw.flush()

    def next_turn_seq(self, ts: TenantSession, session_id: UUID) -> int:
        val = ts.raw.execute(
            select(func.coalesce(func.max(ChatTurnModel.seq), 0)).where(
                ChatTurnModel.user_id == ts.actor.user_id,
                ChatTurnModel.session_id == session_id,
            )
        ).scalar_one()
        return int(val) + 1

    def next_message_seq(self, ts: TenantSession, session_id: UUID) -> int:
        val = ts.raw.execute(
            select(func.coalesce(func.max(ChatMessageModel.seq), 0)).where(
                ChatMessageModel.user_id == ts.actor.user_id,
                ChatMessageModel.session_id == session_id,
            )
        ).scalar_one()
        return int(val) + 1

    def create_turn(self, ts: TenantSession, row: ChatTurnModel) -> ChatTurnModel:
        ts.raw.add(row)
        ts.raw.flush()
        return row

    def get_turn(self, ts: TenantSession, turn_id: UUID) -> ChatTurnModel | None:
        stmt = select(ChatTurnModel).where(
            ChatTurnModel.user_id == ts.actor.user_id,
            ChatTurnModel.id == turn_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def list_turns(self, ts: TenantSession, session_id: UUID) -> list[ChatTurnModel]:
        stmt = (
            select(ChatTurnModel)
            .where(
                ChatTurnModel.user_id == ts.actor.user_id,
                ChatTurnModel.session_id == session_id,
            )
            .order_by(ChatTurnModel.seq.asc())
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def insert_turn_documents(self, ts: TenantSession, rows: list[TurnDocumentModel]) -> None:
        if rows:
            ts.raw.add_all(rows)
            ts.raw.flush()

    def list_turn_documents(self, ts: TenantSession, turn_id: UUID) -> list[TurnDocumentModel]:
        stmt = select(TurnDocumentModel).where(
            TurnDocumentModel.user_id == ts.actor.user_id,
            TurnDocumentModel.turn_id == turn_id,
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def create_message(self, ts: TenantSession, row: ChatMessageModel) -> ChatMessageModel:
        ts.raw.add(row)
        ts.raw.flush()
        return row

    def list_messages(self, ts: TenantSession, session_id: UUID) -> list[ChatMessageModel]:
        stmt = (
            select(ChatMessageModel)
            .where(
                ChatMessageModel.user_id == ts.actor.user_id,
                ChatMessageModel.session_id == session_id,
            )
            .order_by(ChatMessageModel.seq.asc())
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def list_messages_for_turn(self, ts: TenantSession, turn_id: UUID) -> list[ChatMessageModel]:
        stmt = (
            select(ChatMessageModel)
            .where(
                ChatMessageModel.user_id == ts.actor.user_id,
                ChatMessageModel.turn_id == turn_id,
            )
            .order_by(ChatMessageModel.seq.asc())
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def insert_tool_events(self, ts: TenantSession, rows: list[ToolEventModel]) -> None:
        if rows:
            ts.raw.add_all(rows)
            ts.raw.flush()

    def list_tool_events(self, ts: TenantSession, turn_id: UUID) -> list[ToolEventModel]:
        stmt = (
            select(ToolEventModel)
            .where(
                ToolEventModel.user_id == ts.actor.user_id,
                ToolEventModel.turn_id == turn_id,
            )
            .order_by(ToolEventModel.seq.asc())
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def insert_evidence(self, ts: TenantSession, rows: list[TurnEvidenceModel]) -> None:
        if rows:
            ts.raw.add_all(rows)
            ts.raw.flush()

    def list_evidence(self, ts: TenantSession, turn_id: UUID) -> list[TurnEvidenceModel]:
        stmt = (
            select(TurnEvidenceModel)
            .where(
                TurnEvidenceModel.user_id == ts.actor.user_id,
                TurnEvidenceModel.turn_id == turn_id,
            )
            .order_by(TurnEvidenceModel.ref_number.asc())
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def get_evidence_item(
        self, ts: TenantSession, *, turn_id: UUID, ref_number: int
    ) -> TurnEvidenceModel | None:
        stmt = select(TurnEvidenceModel).where(
            TurnEvidenceModel.user_id == ts.actor.user_id,
            TurnEvidenceModel.turn_id == turn_id,
            TurnEvidenceModel.ref_number == ref_number,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def insert_citations(self, ts: TenantSession, rows: list[CitationModel]) -> None:
        if rows:
            ts.raw.add_all(rows)
            ts.raw.flush()

    def list_citations_for_message(
        self, ts: TenantSession, message_id: UUID
    ) -> list[CitationModel]:
        stmt = (
            select(CitationModel)
            .where(
                CitationModel.user_id == ts.actor.user_id,
                CitationModel.message_id == message_id,
            )
            .order_by(CitationModel.ref_number.asc())
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def list_citations_for_turn(self, ts: TenantSession, turn_id: UUID) -> list[CitationModel]:
        stmt = (
            select(CitationModel)
            .where(
                CitationModel.user_id == ts.actor.user_id,
                CitationModel.turn_id == turn_id,
            )
            .order_by(CitationModel.ref_number.asc())
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def insert_message_anchors(self, ts: TenantSession, rows: list[MessageAnchorModel]) -> None:
        if rows:
            ts.raw.add_all(rows)
            ts.raw.flush()

    def list_message_anchors(self, ts: TenantSession, message_id: UUID) -> list[MessageAnchorModel]:
        stmt = (
            select(MessageAnchorModel)
            .where(
                MessageAnchorModel.user_id == ts.actor.user_id,
                MessageAnchorModel.message_id == message_id,
            )
            .order_by(MessageAnchorModel.seq.asc())
        )
        return list(ts.raw.execute(stmt).scalars().all())
