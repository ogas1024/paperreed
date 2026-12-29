from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ErrorResponse(StrictModel):
    code: str
    message: str
    retryable: bool = False
    request_id: str


class HealthResponse(StrictModel):
    status: Literal["ok", "degraded"]
    version: str
    database: Literal["ok", "unavailable", "not_checked"]


class SetupStatusResponse(StrictModel):
    initialized: bool


class ScopeSnapshotPayload(StrictModel):
    allowed_doc_ids: list[UUID]
    retrieval_mode_planned: Literal["hybrid", "bm25_only", "vector_only", "none"]


class ToolCallStartedPayload(StrictModel):
    tool_name: str


class ToolCallFinishedPayload(StrictModel):
    tool_name: str
    status: Literal["ok", "denied", "error"]
    duration_ms: int


class EvidenceAddedPayload(StrictModel):
    ref_number: int
    source_kind: Literal["paper_block", "user_note", "annotation"]


class TextDeltaPayload(StrictModel):
    delta: str


class CitationsVerifiedPayload(StrictModel):
    valid_refs: list[int]
    invalid_refs: list[int]


class MessageReplacePayload(StrictModel):
    content_md: str
    reason: str


class TurnTerminalPayload(StrictModel):
    status: Literal["completed", "stopped", "failed"]
    error_code: str | None = None


class ScopeSnapshotEvent(StrictModel):
    turn_id: UUID
    seq: int
    type: Literal["scope_snapshot"] = "scope_snapshot"
    payload: ScopeSnapshotPayload


class ToolCallStartedEvent(StrictModel):
    turn_id: UUID
    seq: int
    type: Literal["tool_call_started"] = "tool_call_started"
    payload: ToolCallStartedPayload


class ToolCallFinishedEvent(StrictModel):
    turn_id: UUID
    seq: int
    type: Literal["tool_call_finished"] = "tool_call_finished"
    payload: ToolCallFinishedPayload


class EvidenceAddedEvent(StrictModel):
    turn_id: UUID
    seq: int
    type: Literal["evidence_added"] = "evidence_added"
    payload: EvidenceAddedPayload


class TextDeltaEvent(StrictModel):
    turn_id: UUID
    seq: int
    type: Literal["text_delta"] = "text_delta"
    payload: TextDeltaPayload


class CitationsVerifiedEvent(StrictModel):
    turn_id: UUID
    seq: int
    type: Literal["citations_verified"] = "citations_verified"
    payload: CitationsVerifiedPayload


class MessageReplaceEvent(StrictModel):
    turn_id: UUID
    seq: int
    type: Literal["message_replace"] = "message_replace"
    payload: MessageReplacePayload


class TurnTerminalEvent(StrictModel):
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
    | CitationsVerifiedEvent
    | MessageReplaceEvent
    | TurnTerminalEvent,
    Field(discriminator="type"),
]
