from __future__ import annotations

from uuid import UUID

from sqlalchemy import select, text

from paperreed.core.db import TenantSession
from paperreed.modules.notes.models import AiSummaryModel, MarkdownNoteModel, NoteProposalModel


class NotesRepo:
    # --- Summaries ---

    def get_summary(self, ts: TenantSession, doc_id: UUID) -> AiSummaryModel | None:
        stmt = select(AiSummaryModel).where(
            AiSummaryModel.user_id == ts.actor.user_id,
            AiSummaryModel.doc_id == doc_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def create_summary(self, ts: TenantSession, row: AiSummaryModel) -> AiSummaryModel:
        ts.raw.add(row)
        ts.raw.flush()
        return row

    # --- Markdown Notes ---

    def create_note(self, ts: TenantSession, row: MarkdownNoteModel) -> MarkdownNoteModel:
        ts.raw.add(row)
        ts.raw.flush()
        return row

    def get_note(self, ts: TenantSession, note_id: UUID) -> MarkdownNoteModel | None:
        stmt = select(MarkdownNoteModel).where(
            MarkdownNoteModel.user_id == ts.actor.user_id,
            MarkdownNoteModel.id == note_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def list_notes(
        self,
        ts: TenantSession,
        *,
        doc_id: UUID | None = None,
        project_id: UUID | None = None,
    ) -> list[MarkdownNoteModel]:
        stmt = select(MarkdownNoteModel).where(MarkdownNoteModel.user_id == ts.actor.user_id)
        if doc_id is not None:
            stmt = stmt.where(
                MarkdownNoteModel.scope_type == "document",
                MarkdownNoteModel.doc_id == doc_id,
            )
        if project_id is not None:
            stmt = stmt.where(
                MarkdownNoteModel.scope_type == "project",
                MarkdownNoteModel.project_id == project_id,
            )
        stmt = stmt.order_by(MarkdownNoteModel.updated_at.desc())
        return list(ts.raw.execute(stmt).scalars().all())

    def delete_note(self, ts: TenantSession, row: MarkdownNoteModel) -> None:
        ts.raw.delete(row)
        ts.raw.flush()

    def get_project_storage_slug(self, ts: TenantSession, project_id: UUID) -> str | None:
        """Minimal lookup for project storage_slug."""
        row = ts.raw.execute(
            text("SELECT storage_slug FROM projects WHERE user_id = :uid AND id = :pid"),
            {"uid": ts.actor.user_id, "pid": project_id},
        ).first()
        return str(row[0]) if row is not None else None

    # --- Note Proposals ---

    def create_proposal(self, ts: TenantSession, row: NoteProposalModel) -> NoteProposalModel:
        ts.raw.add(row)
        ts.raw.flush()
        return row

    def get_proposal(self, ts: TenantSession, proposal_id: UUID) -> NoteProposalModel | None:
        stmt = select(NoteProposalModel).where(
            NoteProposalModel.user_id == ts.actor.user_id,
            NoteProposalModel.id == proposal_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def get_proposal_for_update(
        self, ts: TenantSession, proposal_id: UUID
    ) -> NoteProposalModel | None:
        stmt = (
            select(NoteProposalModel)
            .where(
                NoteProposalModel.user_id == ts.actor.user_id,
                NoteProposalModel.id == proposal_id,
            )
            .with_for_update()
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def list_proposals_for_turn(self, ts: TenantSession, turn_id: UUID) -> list[NoteProposalModel]:
        stmt = (
            select(NoteProposalModel)
            .where(
                NoteProposalModel.user_id == ts.actor.user_id,
                NoteProposalModel.turn_id == turn_id,
            )
            .order_by(NoteProposalModel.created_at.asc())
        )
        return list(ts.raw.execute(stmt).scalars().all())
