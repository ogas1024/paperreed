from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from paperreed.modules.notes.schemas import NoteProposalDTO
from paperreed.modules.retrieval.schemas import (
    EvidenceScope,
    ExpansionMode,
    RetrievalMethod,
    RetrievalModeActual,
)

ScopeType = Literal["document", "project", "library"]
ChatModelSlot = Literal["fast_llm", "reasoning_llm"]
WorkDepth = Literal["auto", "fast", "deep"]
TurnStatus = Literal["running", "completed", "stopped", "failed"]


class StrictDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateSessionRequest(StrictDTO):
    scope_type: ScopeType = "document"
    doc_id: UUID | None = None
    project_id: UUID | None = None
    origin_anchor_id: UUID | None = None
    is_ephemeral: bool = False
    title: str | None = Field(default=None, max_length=200)
    model_slot: ChatModelSlot = "reasoning_llm"
    work_depth: WorkDepth = "auto"


class UpdateSessionRequest(StrictDTO):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    model_slot: ChatModelSlot | None = None
    work_depth: WorkDepth | None = None
    scope_type: ScopeType | None = None
    doc_id: UUID | None = None
    project_id: UUID | None = None


class SessionDTO(StrictDTO):
    id: UUID
    is_ephemeral: bool
    ephemeral_lease_until: datetime | None = None
    scope_type: ScopeType
    doc_id: UUID | None = None
    project_id: UUID | None = None
    origin_anchor_id: UUID | None = None
    title: str
    title_is_auto: bool
    model_slot: ChatModelSlot
    work_depth: WorkDepth
    revision: int
    created_at: datetime
    updated_at: datetime


class SessionListResponse(StrictDTO):
    items: list[SessionDTO]


class SessionSearchHitDTO(StrictDTO):
    session: SessionDTO
    matched_snippet: str


class SessionSearchResponse(StrictDTO):
    items: list[SessionSearchHitDTO]


class CitationDTO(StrictDTO):
    ref_number: int
    status: Literal["valid", "invalid"]
    doc_id: UUID | None = None
    doc_title: str | None = None
    page_no: int | None = None
    bbox: list[float] | None = None
    block_id: UUID | None = None
    snippet: str | None = None


class TurnEvidenceDTO(StrictDTO):
    ref_number: int
    source_kind: Literal["paper_block", "user_note", "annotation"]
    doc_id: UUID | None = None
    doc_title: str | None = None
    revision_id: UUID | None = None
    block_id: UUID | None = None
    page_no: int | None = None
    bbox: list[float] | None = None
    snippet: str
    source_tool: str
    rank: dict[str, Any] = Field(default_factory=dict)


class ToolEventDTO(StrictDTO):
    seq: int
    tool_name: str
    args: dict[str, Any] = Field(default_factory=dict)
    result_digest: dict[str, Any] = Field(default_factory=dict)
    source_doc_ids: list[UUID] = Field(default_factory=list[UUID])
    status: Literal["ok", "denied", "error"]
    duration_ms: int | None = None


class ChatMessageDTO(StrictDTO):
    id: UUID
    turn_id: UUID
    seq: int
    role: Literal["user", "assistant"]
    content_md: str
    citations: list[CitationDTO] = Field(default_factory=list[CitationDTO])
    created_at: datetime


class ChatTurnSummaryDTO(StrictDTO):
    id: UUID
    seq: int
    status: TurnStatus
    answer_mode: Literal["agent", "fixed_rag", "none"]
    model_slot: ChatModelSlot
    model_used: str | None = None
    retrieval_mode_actual: RetrievalModeActual | None = None
    allowed_doc_ids: list[UUID] = Field(default_factory=list[UUID])
    honesty_flags: dict[str, Any] = Field(default_factory=dict)
    usage: dict[str, Any] = Field(default_factory=dict)
    tool_events: list[ToolEventDTO] = Field(default_factory=list[ToolEventDTO])
    evidence: list[TurnEvidenceDTO] = Field(default_factory=list[TurnEvidenceDTO])
    note_proposals: list[NoteProposalDTO] = Field(default_factory=list[NoteProposalDTO])
    created_at: datetime
    finished_at: datetime | None = None


class SessionDetailResponse(StrictDTO):
    """UI-only history view; structurally distinct from ModelPromptRequest (I6)."""

    session: SessionDTO
    turns: list[ChatTurnSummaryDTO] = Field(default_factory=list[ChatTurnSummaryDTO])
    messages: list[ChatMessageDTO] = Field(default_factory=list[ChatMessageDTO])


class TurnCreateRequest(StrictDTO):
    question: str = Field(min_length=1, max_length=8000)
    doc_ids: list[UUID] | None = None
    model_slot: ChatModelSlot | None = None
    work_depth: WorkDepth | None = None
    retrieval_method: RetrievalMethod = "hybrid"
    top_k: int = Field(default=6, ge=1, le=20)
    selected_anchor_ids: list[UUID] = Field(default_factory=list[UUID], max_length=20)
    viewport: dict[str, Any] | None = None
    library_recommend_grant: bool = False


class TurnCreatedResponse(StrictDTO):
    turn_id: UUID
    session_id: UUID
    seq: int
    allowed_doc_ids: list[UUID]
    excluded_doc_ids: list[UUID] = Field(default_factory=list[UUID])
    missing_vector_doc_ids: list[UUID] = Field(default_factory=list[UUID])
    retrieval_mode_planned: RetrievalModeActual


class TurnEvidenceListResponse(StrictDTO):
    turn_id: UUID
    retrieval_mode_actual: RetrievalModeActual | None = None
    items: list[TurnEvidenceDTO] = Field(default_factory=list[TurnEvidenceDTO])


class CitationLocateResponse(StrictDTO):
    turn_id: UUID
    ref_number: int
    status: Literal["valid", "invalid", "source_deleted"]
    doc_id: UUID | None = None
    doc_title: str | None = None
    revision_id: UUID | None = None
    block_id: UUID | None = None
    page_no: int | None = None
    bbox: list[float] | None = None
    snippet: str | None = None
    precision: Literal["exact", "block", "page", "unresolved"] | None = None


@dataclass(frozen=True, slots=True)
class HistoricalTurnRecord:
    """Internal snapshot of a completed prior turn fed into PromptAssembler."""

    turn_id: UUID
    seq: int
    allowed_doc_ids: frozenset[UUID]
    evidence_doc_ids: frozenset[UUID]
    tool_source_doc_ids: frozenset[UUID]
    anchor_doc_ids: frozenset[UUID]
    user_question: str
    assistant_answer: str
    anchor_quotes: tuple[tuple[UUID, str], ...] = ()


@dataclass(frozen=True, slots=True)
class EvidenceItem:
    ref_number: int
    source_kind: Literal["paper_block", "user_note", "annotation"]
    doc_id: UUID | None
    revision_id: UUID | None
    block_id: UUID | None
    doc_title: str
    page_no: int | None
    bbox: list[float] | None
    section_path: str | None
    snippet: str
    source_tool: str
    rank_json: dict[str, Any] = field(default_factory=dict[str, Any])


@dataclass(frozen=True, slots=True)
class TurnExecutionContext:
    turn_id: UUID
    session_id: UUID
    question: str
    scope: EvidenceScope
    model_slot: ChatModelSlot
    scope_type: ScopeType = "document"
    session_doc_id: UUID | None = None
    session_project_id: UUID | None = None
    work_depth: WorkDepth = "fast"
    recommend_grant: bool = False
    viewport_json: dict[str, Any] | None = None
    retrieval_method: RetrievalMethod = "hybrid"
    top_k: int = 6
    expansion: ExpansionMode = "live"
    rerank: bool = False
    allow_degrade: bool = True
    temperature: float = 0.0
    history: tuple[HistoricalTurnRecord, ...] = ()
    selected_anchor_quotes: tuple[tuple[UUID, str], ...] = ()
