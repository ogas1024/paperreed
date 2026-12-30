from __future__ import annotations

from uuid import UUID

from paperreed.modules.anchoring.resolver import ResolvableBlock
from paperreed.modules.anchoring.service import AnchoringService
from paperreed.modules.evaluation.schemas import (
    EvalQuestionCard,
    GoldQuestionResolution,
    GoldResolvedRef,
)
from paperreed.modules.parsing.schemas import DocumentBlockDTO


def resolve_question_gold(
    question: EvalQuestionCard,
    *,
    slug_to_doc_id: dict[str, UUID],
    blocks_by_doc_id: dict[UUID, list[DocumentBlockDTO]],
    anchoring_service: AnchoringService,
) -> GoldQuestionResolution:
    """Resolve revision-decoupled (doc, page_no, quote) gold references onto pinned blocks."""
    resolved_refs: list[GoldResolvedRef] = []
    for g_idx, group in enumerate(question.evidence_groups):
        for ref in group:
            doc_id = slug_to_doc_id.get(ref.doc)
            if doc_id is None:
                continue
            doc_blocks = blocks_by_doc_id.get(doc_id, [])
            resolvable = [
                ResolvableBlock(
                    block_id=b.id,
                    page_no=b.page_no,
                    order_index=b.order_index,
                    bbox=b.bbox,
                    text_en=b.text_en,
                )
                for b in doc_blocks
            ]
            match = anchoring_service.resolve_quote(
                resolvable, page_no=ref.page_no, quote=ref.quote
            )
            resolved_refs.append(
                GoldResolvedRef(
                    group_index=g_idx,
                    doc_slug=ref.doc,
                    doc_id=doc_id,
                    page_no=ref.page_no,
                    quote=ref.quote,
                    precision=match.precision,
                    block_id=match.block_id,
                    start_offset=match.start_offset,
                    end_offset=match.end_offset,
                    score=match.score,
                )
            )
    return GoldQuestionResolution(
        qid=question.qid,
        answerable=question.answerable,
        refs=resolved_refs,
    )
