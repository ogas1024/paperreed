from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class StrictDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChunkSetDTO(StrictDTO):
    id: UUID
    doc_id: UUID
    revision_id: UUID
    config_hash: str
    config: dict[str, Any] = Field(default_factory=dict)
    tokenizer_id: str
    analyzer_version: str
    is_online: bool
    status: Literal["building", "ready", "failed"]
    chunk_count: int | None = None
    created_at: datetime


class ReindexRequest(StrictDTO):
    rebuild_chunks: bool = False
    rebuild_vectors: bool = True


class ReindexResponse(StrictDTO):
    doc_id: UUID
    enqueued_task_ids: list[UUID] = Field(default_factory=list[UUID])
    status: Literal["enqueued", "already_ready", "model_not_configured"]


class RebuildVectorsRequest(StrictDTO):
    doc_ids: list[UUID] | None = None


class RebuildVectorsResponse(StrictDTO):
    enqueued_doc_ids: list[UUID] = Field(default_factory=list[UUID])
    enqueued_task_ids: list[UUID] = Field(default_factory=list[UUID])


@dataclass(frozen=True, slots=True)
class ChunkDetailRecord:
    chunk_id: UUID
    doc_id: UUID
    chunk_set_id: UUID
    ordinal: int
    page_start: int
    page_end: int
    section_path: str | None
    content: str
    token_count: int
    lex_terms: dict[str, int]
    lex_len: int


@dataclass(frozen=True, slots=True)
class ChunkBlockMappingRecord:
    chunk_id: UUID
    seq: int
    block_id: UUID
    block_char_start: int
    block_char_end: int
