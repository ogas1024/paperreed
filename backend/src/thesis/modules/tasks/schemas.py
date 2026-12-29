from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

TaskKind = Literal[
    "arxiv_fetch",
    "parse_l0",
    "parse_l1",
    "publish_revision",
    "build_chunks",
    "embed_chunks",
    "embed_document",
    "generate_summary",
    "generate_brief",
    "translate_full",
    "purge_document",
    "gc",
]

TaskStatus = Literal[
    "queued",
    "running",
    "retry_wait",
    "succeeded",
    "failed",
    "blocked",
    "cancelled",
    "superseded",
]


class StrictDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TaskDTO(StrictDTO):
    id: UUID
    kind: TaskKind
    doc_id: UUID | None = None
    status: TaskStatus
    priority: int
    attempt: int
    max_attempts: int
    progress_pct: int
    error_code: str | None = None
    error_safe_msg: str | None = None
    target: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class TaskListResponse(StrictDTO):
    items: list[TaskDTO]


@dataclass(frozen=True, slots=True)
class ClaimedTaskRef:
    task_id: UUID
    user_id: UUID
    fence: int


@dataclass(frozen=True, slots=True)
class DocumentStatusProjection:
    file_status: str | None = None
    parse_status: str | None = None
    bm25_status: str | None = None
    vector_status: str | None = None
    summary_status: str | None = None
    translation_status: str | None = None
    status_detail_patch: dict[str, Any] | None = None
