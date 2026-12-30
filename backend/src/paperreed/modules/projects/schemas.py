from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

CitationRole = Literal["research_material", "formal_citation"]


class StrictDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProjectCreateRequest(StrictDTO):
    name: str = Field(min_length=1, max_length=200)
    instructions_md: str = Field(default="", max_length=20000)
    doc_ids: list[UUID] = Field(default_factory=list[UUID], max_length=200)


class ProjectUpdateRequest(StrictDTO):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    instructions_md: str | None = Field(default=None, max_length=20000)
    is_archived: bool | None = None


class ProjectMemberInput(StrictDTO):
    doc_id: UUID
    citation_role: CitationRole = "research_material"


class ProjectDocumentsPutRequest(StrictDTO):
    members: list[ProjectMemberInput] = Field(
        default_factory=list[ProjectMemberInput], max_length=500
    )


class ProjectMemberDTO(StrictDTO):
    doc_id: UUID
    citation_role: CitationRole
    added_at: datetime
    title: str
    title_zh: str | None = None
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    citation_key: str
    ai_brief_zh: str | None = None
    read_status: str
    is_trashed: bool = False
    is_archived: bool = False


class ProjectDTO(StrictDTO):
    id: UUID
    storage_slug: str
    name: str
    instructions_md: str
    is_archived: bool
    document_count: int = 0
    revision: int
    created_at: datetime
    updated_at: datetime


class ProjectDetailResponse(StrictDTO):
    project: ProjectDTO
    members: list[ProjectMemberDTO] = Field(default_factory=list[ProjectMemberDTO])


class ProjectListResponse(StrictDTO):
    items: list[ProjectDTO]


class ProjectRecommendationRequest(StrictDTO):
    topic: str | None = Field(default=None, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=20)


class RecommendedPaperCandidateDTO(StrictDTO):
    doc_id: UUID
    title: str
    title_zh: str | None = None
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    ai_brief_zh: str | None = None
    score: float
    rationale: str


class ProjectRecommendationResponse(StrictDTO):
    project_id: UUID
    query_used: str
    candidates: list[RecommendedPaperCandidateDTO] = Field(
        default_factory=list[RecommendedPaperCandidateDTO]
    )
