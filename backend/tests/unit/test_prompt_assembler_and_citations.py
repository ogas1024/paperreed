from __future__ import annotations

from paperreed.core.storage import new_id
from paperreed.modules.chat.evidence import (
    EvidenceRegistry,
    enforce_first_sentence_honesty,
    validate_citations,
)
from paperreed.modules.chat.prompt_assembler import (
    OUT_OF_SCOPE_PLACEHOLDER,
    STANDARD_INSUFFICIENT_PREFIX,
    PromptAssembler,
)
from paperreed.modules.chat.schemas import HistoricalTurnRecord
from paperreed.modules.retrieval.schemas import RankedBlockHit


def _make_block_hit(text: str = "PSNR improved by 0.83 dB.") -> RankedBlockHit:
    return RankedBlockHit(
        block_id=new_id(),
        doc_id=new_id(),
        revision_id=new_id(),
        doc_title="FRBNet",
        page_no=5,
        bbox=[0.1, 0.2, 0.8, 0.3],
        section_path="4 Experiments",
        text_en=text,
        block_type="paragraph",
        source_chunk_id=new_id(),
        rank=1,
        bm25_score=3.2,
        bm25_rank=1,
    )


def test_prompt_assembler_turn_subset_masking_on_scope_shrink_and_expand() -> None:
    doc_a, doc_b, doc_c = new_id(), new_id(), new_id()
    sentinel = "SENTINEL_SECRET_VALUE_98765"

    turn1 = HistoricalTurnRecord(
        turn_id=new_id(),
        seq=1,
        allowed_doc_ids=frozenset({doc_a, doc_b}),
        evidence_doc_ids=frozenset({doc_a}),
        tool_source_doc_ids=frozenset({doc_a}),
        anchor_doc_ids=frozenset(),
        user_question="A 的架构是什么？",
        assistant_answer="论文 A 采用双分支架构 [1]。",
    )
    turn2 = HistoricalTurnRecord(
        turn_id=new_id(),
        seq=2,
        allowed_doc_ids=frozenset({doc_a, doc_b, doc_c}),
        evidence_doc_ids=frozenset({doc_c}),
        tool_source_doc_ids=frozenset({doc_c}),
        anchor_doc_ids=frozenset({doc_c}),
        user_question="C 的实验数值是多少？",
        assistant_answer=f"论文 C 取得了 {sentinel} [1]。",
        anchor_quotes=((doc_c, f"quote containing {sentinel}"),),
    )

    assembler = PromptAssembler()

    # Scope shrinks back to {A, B}: turn1 kept (with [1] -> [历史]), turn2 masked completely
    prompt_shrunk = assembler.build_fixed_rag_prompt(
        question="再确认一次该数值细节",
        allowed_doc_ids={doc_a, doc_b},
        history=(turn1, turn2),
        evidence=[],
    )
    joined_shrunk = "\n".join(m.content for m in prompt_shrunk.messages)
    assert sentinel not in joined_shrunk
    assert OUT_OF_SCOPE_PLACEHOLDER in joined_shrunk
    assert "[历史]" in joined_shrunk
    assert "采用双分支架构 [1]" not in joined_shrunk

    # Scope expands to {A, B, C}: both turn1 and turn2 are subsets -> both preserved
    prompt_expanded = assembler.build_fixed_rag_prompt(
        question="继续对比",
        allowed_doc_ids={doc_a, doc_b, doc_c},
        history=(turn1, turn2),
        evidence=[],
    )
    joined_expanded = "\n".join(m.content for m in prompt_expanded.messages)
    assert sentinel in joined_expanded
    assert OUT_OF_SCOPE_PLACEHOLDER not in joined_expanded


def test_citation_validator_and_first_sentence_honesty_check() -> None:
    reg = EvidenceRegistry()
    blk = _make_block_hit()
    item, is_new = reg.register_paper_block(blk)
    assert is_new and item.ref_number == 1
    # Duplicate block registration returns same ref_number
    item2, is_new2 = reg.register_paper_block(blk)
    assert not is_new2 and item2.ref_number == 1

    # Model cites valid [1] and fabricated [7]
    val = validate_citations("实验提升了 0.83 dB [1]，另见 [7]。", registry=reg)
    assert val.valid_refs == [1]
    assert val.invalid_refs == [7]
    honest = enforce_first_sentence_honesty(
        "实验提升了 0.83 dB [1]。", registry=reg, validation=val
    )
    assert not honest.enforced

    # Model fabricates answer with zero valid citations -> first-sentence honesty enforced
    val_bad = validate_citations("模型直接编造了结果 [7]。", registry=reg)
    assert val_bad.valid_paper_refs == []
    assert val_bad.invalid_refs == [7]
    honest_bad = enforce_first_sentence_honesty(
        "模型直接编造了结果 [7]。", registry=reg, validation=val_bad
    )
    assert honest_bad.enforced
    assert honest_bad.final_content_md.startswith(STANDARD_INSUFFICIENT_PREFIX)

    # Empty ledger always enforces standard prefix unless already present
    empty_reg = EvidenceRegistry()
    val_empty = validate_citations("随意回答", registry=empty_reg)
    honest_empty = enforce_first_sentence_honesty(
        "随意回答", registry=empty_reg, validation=val_empty
    )
    assert honest_empty.enforced
    assert honest_empty.final_content_md.startswith(STANDARD_INSUFFICIENT_PREFIX)
