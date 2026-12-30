from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

SummarySectionKey = Literal[
    "abstract_md",
    "keywords",
    "contributions_md",
    "method_md",
    "experiments_md",
    "takeaways_md",
]
NoteScopeType = Literal["document", "project"]


class StrictDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- AI Summary (DOC-002) ---


class SummaryCitationDTO(StrictDTO):
    section: str = ""
    label: str = ""
    anchor_id: UUID | None = None
    page_no: int | None = None
    block_id: UUID | None = None
    bbox: list[float] | None = None
    snippet: str = ""


class DocumentSummaryDTO(StrictDTO):
    id: UUID | None = None
    doc_id: UUID
    exists: bool = False
    template_key: str = "default_5"
    abstract_md: str = ""
    keywords: list[str] = Field(default_factory=list)
    contributions_md: str = ""
    method_md: str = ""
    experiments_md: str = ""
    takeaways_md: str = ""
    citations: list[SummaryCitationDTO] = Field(default_factory=list[SummaryCitationDTO])
    source_revision_id: UUID | None = None
    source_revision_stale: bool = False
    model_used: str | None = None
    is_manually_edited: bool = False
    revision: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None


class SummaryUpdateRequest(StrictDTO):
    abstract_md: str | None = Field(default=None, max_length=20000)
    keywords: list[str] | None = Field(default=None, max_length=30)
    contributions_md: str | None = Field(default=None, max_length=20000)
    method_md: str | None = Field(default=None, max_length=30000)
    experiments_md: str | None = Field(default=None, max_length=30000)
    takeaways_md: str | None = Field(default=None, max_length=20000)


class SummaryRegenerateRequest(StrictDTO):
    sections: list[SummarySectionKey] | None = None
    force_overwrite: bool = False


class SummaryRegenerateResponse(StrictDTO):
    task_id: UUID
    status: str


# --- Markdown Notes (NTE-001) ---


class NoteSummaryDTO(StrictDTO):
    id: UUID
    scope_type: NoteScopeType
    doc_id: UUID | None = None
    project_id: UUID | None = None
    title: str
    file_rel_path: str
    etag: str
    size_bytes: int
    created_at: datetime
    updated_at: datetime


class NoteContentDTO(NoteSummaryDTO):
    body_md: str
    reconciled: bool = False


class NoteListResponse(StrictDTO):
    items: list[NoteSummaryDTO]


class NoteCreateRequest(StrictDTO):
    scope_type: NoteScopeType = "document"
    doc_id: UUID | None = None
    project_id: UUID | None = None
    title: str = Field(min_length=1, max_length=200)
    body_md: str = Field(default="", max_length=500000)


class NoteWriteRequest(StrictDTO):
    body_md: str = Field(max_length=500000)


class NoteRenameRequest(StrictDTO):
    title: str = Field(min_length=1, max_length=200)


# --- Note Proposals (NTE-001 / V11②) ---

ProposalWriteMode = Literal["create_new", "append"]
ProposalStatus = Literal["pending", "applying", "applied", "rejected", "expired"]


class NoteProposalDTO(StrictDTO):
    id: UUID
    turn_id: UUID
    target_note_id: UUID | None = None
    scope_type: NoteScopeType
    doc_id: UUID | None = None
    project_id: UUID | None = None
    write_mode: ProposalWriteMode
    proposed_title: str
    draft_md: str
    status: ProposalStatus
    expires_at: datetime
    resolved_at: datetime | None = None
    created_at: datetime


class NoteProposalApplyResponse(StrictDTO):
    proposal: NoteProposalDTO
    note: NoteContentDTO
