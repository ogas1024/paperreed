from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

TranslationStatus = Literal["running", "ready", "partial", "failed", "stale"]
TranslatedBlockStatus = Literal["ok", "flagged", "failed"]
TranslationExportFormat = Literal["md", "bilingual", "html"]


class StrictDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TranslationStartRequest(StrictDTO):
    glossary: dict[str, str] = Field(default_factory=dict)
    style_instructions: str | None = Field(default=None, max_length=2000)
    force: bool = False


class TranslationStartResponse(StrictDTO):
    task_id: UUID
    artifact_id: UUID
    revision_id: UUID
    status: TranslationStatus


class TranslatedBlockDTO(StrictDTO):
    block_id: UUID
    text_zh: str | None = None
    status: TranslatedBlockStatus
    flags: list[str] = Field(default_factory=list)


class TranslationArtifactDTO(StrictDTO):
    doc_id: UUID
    exists: bool = False
    artifact_id: UUID | None = None
    revision_id: UUID | None = None
    profile_hash: str | None = None
    glossary: dict[str, str] = Field(default_factory=dict)
    style_instructions: str | None = None
    model_used: str | None = None
    status: TranslationStatus | None = None
    total_blocks: int = 0
    done_blocks: int = 0
    failed_blocks: int = 0
    flagged_blocks: int = 0
    stale: bool = False
    blocks: list[TranslatedBlockDTO] = Field(default_factory=list[TranslatedBlockDTO])
    updated_at: datetime | None = None


class SelectionTranslationDTO(StrictDTO):
    anchor_id: UUID
    doc_id: UUID
    text_en: str
    text_zh: str
    model_used: str
    flags: list[str] = Field(default_factory=list)
