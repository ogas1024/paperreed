from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class StrictEventModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ScopeSnapshotPayload(StrictEventModel):
    allowed_doc_ids: list[UUID]
    retrieval_mode_planned: Literal["hybrid", "bm25_only", "vector_only", "none"]
    retrieval_mode_actual: Literal["hybrid", "bm25_only", "vector_only", "none"] | None = None
    missing_vector_doc_ids: list[UUID] = Field(default_factory=list[UUID])
    degradation_reason: str | None = None


class ToolCallStartedPayload(StrictEventModel):
    tool_name: str


class ToolCallFinishedPayload(StrictEventModel):
    tool_name: str
    status: Literal["ok", "denied", "error"]
    duration_ms: int


class EvidenceAddedPayload(StrictEventModel):
    ref_number: int
    source_kind: Literal["paper_block", "user_note", "annotation"]
    doc_id: UUID | None = None
    page_no: int | None = None
    snippet: str | None = None


class TextDeltaPayload(StrictEventModel):
    delta: str


class NoteProposalPayload(StrictEventModel):
    proposal_id: UUID
    scope_type: Literal["document", "project"]
    doc_id: UUID | None = None
    project_id: UUID | None = None
    target_note_id: UUID | None = None
    write_mode: Literal["create_new", "append"]
    proposed_title: str
    draft_md: str
    status: Literal["pending", "applying", "applied", "rejected", "expired"] = "pending"


class CitationsVerifiedPayload(StrictEventModel):
    valid_refs: list[int]
    invalid_refs: list[int]


class MessageReplacePayload(StrictEventModel):
    content_md: str
    reason: str


class TurnTerminalPayload(StrictEventModel):
    status: Literal["completed", "stopped", "failed"]
    error_code: str | None = None
    retrieval_mode_actual: Literal["hybrid", "bm25_only", "vector_only", "none"] | None = None


class ScopeSnapshotEvent(StrictEventModel):
    turn_id: UUID
    seq: int
    type: Literal["scope_snapshot"] = "scope_snapshot"
    payload: ScopeSnapshotPayload


class ToolCallStartedEvent(StrictEventModel):
    turn_id: UUID
    seq: int
    type: Literal["tool_call_started"] = "tool_call_started"
    payload: ToolCallStartedPayload


class ToolCallFinishedEvent(StrictEventModel):
    turn_id: UUID
    seq: int
    type: Literal["tool_call_finished"] = "tool_call_finished"
    payload: ToolCallFinishedPayload


class EvidenceAddedEvent(StrictEventModel):
    turn_id: UUID
    seq: int
    type: Literal["evidence_added"] = "evidence_added"
    payload: EvidenceAddedPayload


class TextDeltaEvent(StrictEventModel):
    turn_id: UUID
    seq: int
    type: Literal["text_delta"] = "text_delta"
    payload: TextDeltaPayload


class NoteProposalEvent(StrictEventModel):
    turn_id: UUID
    seq: int
    type: Literal["note_proposal"] = "note_proposal"
    payload: NoteProposalPayload


class CitationsVerifiedEvent(StrictEventModel):
    turn_id: UUID
    seq: int
    type: Literal["citations_verified"] = "citations_verified"
    payload: CitationsVerifiedPayload


class MessageReplaceEvent(StrictEventModel):
    turn_id: UUID
    seq: int
    type: Literal["message_replace"] = "message_replace"
    payload: MessageReplacePayload


class TurnTerminalEvent(StrictEventModel):
    turn_id: UUID
    seq: int
    type: Literal["turn_completed", "turn_stopped", "turn_failed"]
    payload: TurnTerminalPayload


TurnEvent = Annotated[
    ScopeSnapshotEvent
    | ToolCallStartedEvent
    | ToolCallFinishedEvent
    | EvidenceAddedEvent
    | TextDeltaEvent
    | NoteProposalEvent
    | CitationsVerifiedEvent
    | MessageReplaceEvent
    | TurnTerminalEvent,
    Field(discriminator="type"),
]
