from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from thesis.core.events import (
    CitationsVerifiedEvent,
    CitationsVerifiedPayload,
    EvidenceAddedEvent,
    EvidenceAddedPayload,
    MessageReplaceEvent,
    MessageReplacePayload,
    ScopeSnapshotEvent,
    ScopeSnapshotPayload,
    TextDeltaEvent,
    TextDeltaPayload,
    ToolCallFinishedEvent,
    ToolCallFinishedPayload,
    ToolCallStartedEvent,
    ToolCallStartedPayload,
    TurnEvent,
    TurnTerminalEvent,
    TurnTerminalPayload,
)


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


__all__ = [
    "CitationsVerifiedEvent",
    "CitationsVerifiedPayload",
    "ErrorResponse",
    "EvidenceAddedEvent",
    "EvidenceAddedPayload",
    "HealthResponse",
    "MessageReplaceEvent",
    "MessageReplacePayload",
    "ScopeSnapshotEvent",
    "ScopeSnapshotPayload",
    "SetupStatusResponse",
    "StrictModel",
    "TextDeltaEvent",
    "TextDeltaPayload",
    "ToolCallFinishedEvent",
    "ToolCallFinishedPayload",
    "ToolCallStartedEvent",
    "ToolCallStartedPayload",
    "TurnEvent",
    "TurnTerminalEvent",
    "TurnTerminalPayload",
]
