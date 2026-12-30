from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from paperreed.modules.indexing.chunker import ChunkMode
from paperreed.modules.retrieval.schemas import ExpansionMode, RetrievalMethod


class StrictEvalDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GoldEvidenceRef(StrictEvalDTO):
    doc: str
    page_no: int = Field(ge=1)
    quote: str = Field(min_length=1)


class EvalQuestionCard(StrictEvalDTO):
    qid: str = Field(min_length=1)
    split: Literal["dev", "test"]
    category: str
    language: Literal["zh", "en", "mixed"] = "zh"
    question: str = Field(min_length=1)
    allowed_docs: list[str] = Field(min_length=1)
    answerable: bool = True
    evidence_groups: list[list[GoldEvidenceRef]] = Field(
        default_factory=list[list[GoldEvidenceRef]]
    )


class CorpusPaperEntry(StrictEvalDTO):
    slug: str
    pdf_path: str


class CorpusFreezeConfig(StrictEvalDTO):
    snapshot_name: str
    eval_username: str = "eval"
    dataset_manifest: str | None = None
    include_slugs: list[str] = Field(default_factory=list)
    papers: list[CorpusPaperEntry] = Field(default_factory=list[CorpusPaperEntry])
    channel: Literal["l0_pymupdf", "l1_mineru_vlm", "l1_paddle_vl"] = "l0_pymupdf"


class EvalVariantConfig(StrictEvalDTO):
    name: str
    method: RetrievalMethod = "hybrid"
    chunk_mode: ChunkMode = "paragraph"
    chunk_size: int = 512
    overlap_ratio: float = 0.10
    top_k: int = 5
    expansion: ExpansionMode = "off"
    rerank: bool = False
    rrf_k: int = 60


class EvalRunConfig(StrictEvalDTO):
    run_name: str
    snapshot_name: str
    eval_username: str = "eval"
    questions_path: str
    split: Literal["dev", "test", "all"] = "all"
    output_dir: str = "experiments/runs"
    ks: list[int] = Field(default_factory=lambda: [1, 3, 5, 10])
    seed: int = 42
    model_slot: Literal["fast_llm", "reasoning_llm"] = "reasoning_llm"
    variants: list[EvalVariantConfig] = Field(min_length=1)


class GoldResolvedRef(StrictEvalDTO):
    group_index: int
    doc_slug: str
    doc_id: UUID
    page_no: int
    quote: str
    precision: Literal["exact", "block", "page", "unresolved"]
    block_id: UUID | None = None
    start_offset: int | None = None
    end_offset: int | None = None
    score: float = 0.0


class GoldQuestionResolution(StrictEvalDTO):
    qid: str
    answerable: bool
    refs: list[GoldResolvedRef] = Field(default_factory=list[GoldResolvedRef])


class FreezeResultDTO(StrictEvalDTO):
    snapshot_id: UUID
    snapshot_name: str
    manifest_sha256: str
    member_count: int
    manifest: dict[str, Any] = Field(default_factory=dict)


class ReplayResultDTO(StrictEvalDTO):
    run_dir: str
    checked_rows: int
    mismatches: list[str] = Field(default_factory=list)
    verified: bool


class RescoreSampleItem(StrictEvalDTO):
    variant: str
    qid: str
    top_blocks: list[dict[str, Any]]
    metrics: dict[str, Any]


class RescoreResultDTO(StrictEvalDTO):
    run_dir: str
    sha256_verified: bool
    summary_matches: bool
    mismatches: list[str] = Field(default_factory=list)
    samples: list[RescoreSampleItem] = Field(default_factory=list[RescoreSampleItem])
