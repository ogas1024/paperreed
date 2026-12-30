from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import UUID

from paperreed.modules.chat.prompt_assembler import STANDARD_INSUFFICIENT_PREFIX
from paperreed.modules.chat.schemas import EvidenceItem
from paperreed.modules.retrieval.schemas import RankedBlockHit

# Match [1], [12] but NOT markdown links like [1](https://...)
_CITATION_REF_RE = re.compile(r"\[(\d+)\](?!\()")
_CODE_FENCE_RE = re.compile(r"```.*?```", re.S)


class EvidenceRegistry:
    """Turn-scoped evidence ledger assigning sequential [1..n] numbers (I7)."""

    def __init__(self) -> None:
        self._items: list[EvidenceItem] = []
        self._block_to_ref: dict[UUID, int] = {}

    def register_paper_block(
        self,
        block: RankedBlockHit,
        *,
        source_tool: str = "search_passages",
    ) -> tuple[EvidenceItem, bool]:
        """Register a paper block deduplicating by block_id. Returns (item, is_new)."""
        existing_ref = self._block_to_ref.get(block.block_id)
        if existing_ref is not None:
            return self._items[existing_ref - 1], False

        ref_no = len(self._items) + 1
        rank_json = {
            "deduped_block_rank": block.rank,
            "source_chunk_id": str(block.source_chunk_id),
            "bm25_score": block.bm25_score,
            "bm25_rank": block.bm25_rank,
            "vector_score": block.vector_score,
            "vector_rank": block.vector_rank,
            "rrf_score": block.rrf_score,
            "rrf_rank": block.rrf_rank,
            "rerank_score": block.rerank_score,
        }
        item = EvidenceItem(
            ref_number=ref_no,
            source_kind="paper_block",
            doc_id=block.doc_id,
            revision_id=block.revision_id,
            block_id=block.block_id,
            doc_title=block.doc_title,
            page_no=block.page_no,
            bbox=list(block.bbox),
            section_path=block.section_path,
            snippet=block.text_en,
            source_tool=source_tool,
            rank_json=rank_json,
        )
        self._items.append(item)
        self._block_to_ref[block.block_id] = ref_no
        return item, True

    def register_direct_block(
        self,
        *,
        doc_id: UUID,
        revision_id: UUID,
        block_id: UUID,
        doc_title: str,
        page_no: int,
        bbox: list[float],
        section_path: str | None,
        snippet: str,
        source_tool: str,
    ) -> tuple[EvidenceItem, bool]:
        """Register a directly read DocumentBlock (deduped by block_id)."""
        existing_ref = self._block_to_ref.get(block_id)
        if existing_ref is not None:
            return self._items[existing_ref - 1], False
        ref_no = len(self._items) + 1
        item = EvidenceItem(
            ref_number=ref_no,
            source_kind="paper_block",
            doc_id=doc_id,
            revision_id=revision_id,
            block_id=block_id,
            doc_title=doc_title,
            page_no=page_no,
            bbox=list(bbox),
            section_path=section_path,
            snippet=snippet,
            source_tool=source_tool,
            rank_json={},
        )
        self._items.append(item)
        self._block_to_ref[block_id] = ref_no
        return item, True

    def register_user_material(
        self,
        *,
        source_kind: str,
        doc_id: UUID | None,
        doc_title: str,
        page_no: int | None,
        snippet: str,
        source_tool: str = "read_notes_and_annotations",
        note_id: UUID | None = None,
        annotation_id: UUID | None = None,
    ) -> tuple[EvidenceItem, bool]:
        """Register user note or annotation (non-paper fact) into the turn ledger."""
        ref_no = len(self._items) + 1
        kind = "user_note" if source_kind == "user_note" else "annotation"
        meta: dict[str, str] = {}
        if note_id is not None:
            meta["note_id"] = str(note_id)
        if annotation_id is not None:
            meta["annotation_id"] = str(annotation_id)
        item = EvidenceItem(
            ref_number=ref_no,
            source_kind=kind,
            doc_id=doc_id,
            revision_id=None,
            block_id=None,
            doc_title=doc_title,
            page_no=page_no,
            bbox=None,
            section_path=None,
            snippet=snippet,
            source_tool=source_tool,
            rank_json=meta,
        )
        self._items.append(item)
        return item, True

    @property
    def items(self) -> list[EvidenceItem]:
        return list(self._items)

    @property
    def paper_ref_numbers(self) -> set[int]:
        return {it.ref_number for it in self._items if it.source_kind == "paper_block"}

    def all_ref_numbers(self) -> set[int]:
        return {it.ref_number for it in self._items}


@dataclass(frozen=True, slots=True)
class CitationValidationResult:
    valid_refs: list[int]
    invalid_refs: list[int]
    valid_paper_refs: list[int]


def validate_citations(
    content_md: str,
    *,
    registry: EvidenceRegistry,
) -> CitationValidationResult:
    """Extract [n] citation numbers outside fenced code blocks and validate against turn ledger."""
    stripped = _CODE_FENCE_RE.sub("", content_md)
    seen: list[int] = []
    for m in _CITATION_REF_RE.finditer(stripped):
        num = int(m.group(1))
        if num >= 1 and num not in seen:
            seen.append(num)

    all_valid = registry.all_ref_numbers()
    paper_valid = registry.paper_ref_numbers
    valid_refs = [n for n in seen if n in all_valid]
    invalid_refs = [n for n in seen if n not in all_valid]
    valid_paper_refs = [n for n in valid_refs if n in paper_valid]
    return CitationValidationResult(
        valid_refs=valid_refs,
        invalid_refs=invalid_refs,
        valid_paper_refs=valid_paper_refs,
    )


@dataclass(frozen=True, slots=True)
class HonestyCheckResult:
    enforced: bool
    reason: str | None
    final_content_md: str


def enforce_first_sentence_honesty(
    content_md: str,
    *,
    registry: EvidenceRegistry,
    validation: CitationValidationResult,
) -> HonestyCheckResult:
    """Enforce Architecture §5.4 first-sentence honesty rule.

    If the ledger has zero paper evidence, OR if the answer has zero valid paper citations
    and does not already begin with the standard insufficiency declaration, prepend it.
    """
    trimmed = content_md.strip()
    already_honest = trimmed.startswith(STANDARD_INSUFFICIENT_PREFIX)

    if not registry.paper_ref_numbers:
        if already_honest:
            return HonestyCheckResult(enforced=False, reason=None, final_content_md=trimmed)
        merged = (
            f"{STANDARD_INSUFFICIENT_PREFIX}\n\n{trimmed}"
            if trimmed
            else STANDARD_INSUFFICIENT_PREFIX
        )
        return HonestyCheckResult(
            enforced=True,
            reason="no_paper_evidence",
            final_content_md=merged,
        )

    if not validation.valid_paper_refs and not already_honest:
        merged = (
            f"{STANDARD_INSUFFICIENT_PREFIX}\n\n{trimmed}"
            if trimmed
            else STANDARD_INSUFFICIENT_PREFIX
        )
        return HonestyCheckResult(
            enforced=True,
            reason="zero_valid_paper_citations",
            final_content_md=merged,
        )

    return HonestyCheckResult(enforced=False, reason=None, final_content_md=content_md)
