from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

DocType = Literal["paper", "preprint", "survey", "thesis", "book_chapter", "other"]
ReadStatus = Literal["unread", "to_read", "reading", "read"]
LinkKind = Literal[
    "official_code",
    "third_party_code",
    "project_page",
    "dataset",
    "other",
]
ImportOutcome = Literal["created", "duplicate", "pending_download", "failed"]


class StrictDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DocumentLinkDTO(StrictDTO):
    kind: LinkKind = "other"
    label: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=1, max_length=1024)


class IndexStatusDTO(StrictDTO):
    bm25_ready: bool
    vector_ready: bool


class DocumentDTO(StrictDTO):
    id: UUID
    storage_slug: str
    source_type: Literal["upload", "arxiv"]
    file_size_bytes: int | None = None
    page_count: int | None = None
    arxiv_id: str | None = None
    doi: str | None = None
    citation_key: str
    doc_type: DocType
    title: str
    title_zh: str | None = None
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    ccf_rank: str | None = None
    abstract: str | None = None
    ai_brief_zh: str | None = None
    quick_note: str | None = None
    links: list[DocumentLinkDTO] = Field(default_factory=list[DocumentLinkDTO])
    user_edited_fields: list[str] = Field(default_factory=list)
    read_status: ReadStatus
    is_starred: bool
    is_archived: bool
    trashed_at: datetime | None = None
    active_revision_id: UUID | None = None
    file_status: str
    parse_status: str
    bm25_status: str
    vector_status: str
    summary_status: str
    translation_status: str
    index_status: IndexStatusDTO
    status_detail: dict[str, Any] = Field(default_factory=dict)
    pdf_url: str | None = None
    folder_ids: list[UUID] = Field(default_factory=list[UUID])
    tag_ids: list[UUID] = Field(default_factory=list[UUID])
    revision: int
    created_at: datetime
    updated_at: datetime


class DocumentListResponse(StrictDTO):
    items: list[DocumentDTO]
    next_cursor: str | None = None


class DocumentStatusDTO(StrictDTO):
    id: UUID
    active_revision_id: UUID | None = None
    file_status: str
    parse_status: str
    bm25_status: str
    vector_status: str
    summary_status: str
    translation_status: str
    index_status: IndexStatusDTO
    status_detail: dict[str, Any] = Field(default_factory=dict)
    page_count: int | None = None
    updated_at: datetime


class MetadataPatchRequest(StrictDTO):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    title_zh: str | None = Field(default=None, max_length=500)
    authors: list[str] | None = None
    year: int | None = Field(default=None, ge=1900, le=2100)
    venue: str | None = Field(default=None, max_length=256)
    ccf_rank: str | None = Field(default=None, max_length=32)
    doi: str | None = Field(default=None, max_length=256)
    arxiv_id: str | None = Field(default=None, max_length=64)
    citation_key: str | None = Field(default=None, min_length=1, max_length=128)
    doc_type: DocType | None = None
    abstract: str | None = None
    quick_note: str | None = None
    links: list[DocumentLinkDTO] | None = None
    read_status: ReadStatus | None = None
    is_starred: bool | None = None


class ImportReceiptDTO(StrictDTO):
    id: UUID
    batch_id: UUID
    source_kind: Literal["upload", "arxiv"]
    source_ref: str
    doc_id: UUID | None = None
    title: str | None = None
    pdf_url: str | None = None
    outcome: ImportOutcome
    error_code: str | None = None


class ImportBatchResponse(StrictDTO):
    batch_id: UUID
    items: list[ImportReceiptDTO]


class ArxivCollectRequest(StrictDTO):
    refs: list[str] = Field(min_length=1, max_length=50)


@dataclass(slots=True)
class UploadSource:
    filename: str
    chunks: Iterable[bytes]


@dataclass(frozen=True, slots=True)
class DocumentFileInfo:
    doc_id: UUID
    storage_slug: str
    pdf_rel_path: str | None
    file_sha256: bytes | None
    lifecycle: str
    trashed_at: datetime | None
    active_revision_id: UUID | None
    title: str = ""
    arxiv_id: str | None = None


# --- Organization, Lifecycle & Citation Export (Slice 4) ---

LifecycleOp = Literal["archive", "unarchive", "trash", "restore"]
CitationFormat = Literal["bibtex", "citation_key", "latex_cite", "gbt7714", "ieee"]
LibrarySearchScope = Literal[
    "all", "metadata", "fulltext", "summary", "notes", "annotations", "sessions"
]


class FolderCreateRequest(StrictDTO):
    name: str = Field(min_length=1, max_length=120)
    parent_id: UUID | None = None
    sort_order: int = 0


class FolderUpdateRequest(StrictDTO):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    sort_order: int | None = None


class FolderMoveRequest(StrictDTO):
    parent_id: UUID | None = None


class FolderDTO(StrictDTO):
    id: UUID
    parent_id: UUID | None = None
    name: str
    sort_order: int
    document_count: int = 0
    created_at: datetime


class FolderListResponse(StrictDTO):
    items: list[FolderDTO]


class TagCreateRequest(StrictDTO):
    name: str = Field(min_length=1, max_length=64)
    color: str = Field(default="slate", min_length=1, max_length=32)


class TagDTO(StrictDTO):
    id: UUID
    name: str
    color: str
    document_count: int = 0
    created_at: datetime


class TagListResponse(StrictDTO):
    items: list[TagDTO]


class DocumentFoldersPutRequest(StrictDTO):
    folder_ids: list[UUID] = Field(default_factory=list[UUID], max_length=100)


class DocumentTagsPutRequest(StrictDTO):
    tag_ids: list[UUID] = Field(default_factory=list[UUID], max_length=100)


class DocumentLifecycleRequest(StrictDTO):
    op: LifecycleOp


class DeleteImpactResponse(StrictDTO):
    doc_id: UUID
    title: str
    note_count: int
    annotation_count: int
    session_count: int
    project_count: int
    project_names: list[str] = Field(default_factory=list)
    impact_token: str


class PurgeDocumentResponse(StrictDTO):
    doc_id: UUID
    purged: bool = True


class CitationExportRequest(StrictDTO):
    doc_ids: list[UUID] | None = Field(default=None, max_length=500)
    project_id: UUID | None = None
    format: CitationFormat = "bibtex"


class CitationExportResponse(StrictDTO):
    format: CitationFormat
    count: int
    content: str
