from __future__ import annotations

from uuid import UUID

from paperreed.core.storage import new_id
from paperreed.modules.indexing.analyzer import analyze_bilingual_v1, tokenize_bilingual_v1
from paperreed.modules.indexing.chunker import ChunkSpec, build_chunks_from_blocks
from paperreed.modules.parsing.schemas import DocumentBlockDTO


def _make_block(
    *,
    doc_id: UUID,
    rev_id: UUID,
    order_index: int,
    page_no: int,
    text: str,
    block_type: str = "paragraph",
    section_path: str | None = "1 Introduction",
    latex: str | None = None,
) -> DocumentBlockDTO:
    return DocumentBlockDTO(
        id=new_id(),
        doc_id=doc_id,
        revision_id=rev_id,
        page_no=page_no,
        order_index=order_index,
        block_type=block_type,  # type: ignore[arg-type]
        heading_level=1 if block_type == "heading" else None,
        bbox=[0.1, 0.1, 0.9, 0.2],
        section_path=section_path,
        text_en=text,
        text_zh=None,
        source_lang="en",
        latex=latex,
        table_html=None,
        asset_url=None,
        quality="ok",
        source_channel="l1_mineru_vlm",
    )


def test_bilingual_v1_handles_mixed_zh_en_hyphens_stems_and_latex() -> None:
    text = r"我们提出 \textbf{2D-DFT} 频域分解模块，提升 PSNR 指标并改进 enhancements。"
    tokens = tokenize_bilingual_v1(text)
    assert "2d-dft" in tokens
    assert "2d" in tokens
    assert "dft" in tokens
    assert "psnr" in tokens
    assert "enhancements" in tokens
    assert "enhanc" in tokens  # Snowball stem
    assert "频域" in tokens or "分解" in tokens
    assert "textbf" not in tokens

    tf, lex_len = analyze_bilingual_v1(text)
    assert lex_len == len(tokens)
    assert tf["2d-dft"] == 1


def test_chunker_paragraph_math_merge_and_exact_chunk_blocks() -> None:
    doc_id = new_id()
    rev_id = new_id()
    blocks = [
        _make_block(
            doc_id=doc_id,
            rev_id=rev_id,
            order_index=0,
            page_no=1,
            text="Low-light image enhancement improves visibility in dark scenes. " * 20,
            section_path="1 Introduction",
        ),
        _make_block(
            doc_id=doc_id,
            rev_id=rev_id,
            order_index=1,
            page_no=1,
            block_type="math",
            text=r"I = R \odot L \tag{1}",
            latex=r"I = R \odot L \tag{1}",
            section_path="1 Introduction",
        ),
        _make_block(
            doc_id=doc_id,
            rev_id=rev_id,
            order_index=2,
            page_no=2,
            text="Frequency decomposition separates amplitude and phase components cleanly. " * 30,
            section_path="2 Method",
        ),
    ]

    spec = ChunkSpec(mode="paragraph", chunk_size=256, overlap_ratio=0.10)
    chunks = build_chunks_from_blocks(blocks, spec)
    assert len(chunks) >= 2
    assert (
        spec.config_hash()
        == ChunkSpec(mode="paragraph", chunk_size=256, overlap_ratio=0.10).config_hash()
    )

    # Math block should stay attached to block 0 in chunk 0
    chunk0_block_ids = [sp.block_id for sp in chunks[0].spans]
    assert blocks[0].id in chunk0_block_ids
    assert blocks[1].id in chunk0_block_ids

    # Every chunk_block span must satisfy 0 <= start < end <= len(block_text)
    text_by_id = {
        b.id: (b.latex if b.block_type == "math" and b.latex else b.text_en) for b in blocks
    }
    for ch in chunks:
        assert ch.lex_len > 0
        assert ch.page_start <= ch.page_end
        for sp in ch.spans:
            full = text_by_id[sp.block_id]
            assert 0 <= sp.block_char_start < sp.block_char_end <= len(full)


def test_chunker_section_aware_and_fixed_window_modes() -> None:
    doc_id = new_id()
    rev_id = new_id()
    blocks = [
        _make_block(
            doc_id=doc_id,
            rev_id=rev_id,
            order_index=0,
            page_no=1,
            block_type="heading",
            text="1 Introduction",
            section_path="1 Introduction",
        ),
        _make_block(
            doc_id=doc_id,
            rev_id=rev_id,
            order_index=1,
            page_no=1,
            text="Introduction paragraph on Retinex theory.",
            section_path="1 Introduction",
        ),
        _make_block(
            doc_id=doc_id,
            rev_id=rev_id,
            order_index=2,
            page_no=2,
            block_type="heading",
            text="2 Experiments",
            section_path="2 Experiments",
        ),
        _make_block(
            doc_id=doc_id,
            rev_id=rev_id,
            order_index=3,
            page_no=2,
            text="Experiments report 25.4 dB PSNR on LOL-v2-Real.",
            section_path="2 Experiments",
        ),
    ]

    sec_chunks = build_chunks_from_blocks(blocks, ChunkSpec(mode="section_aware", chunk_size=512))
    assert len(sec_chunks) == 2
    assert {sp.block_id for sp in sec_chunks[0].spans} == {blocks[0].id, blocks[1].id}
    assert {sp.block_id for sp in sec_chunks[1].spans} == {blocks[2].id, blocks[3].id}

    fixed_chunks = build_chunks_from_blocks(
        blocks, ChunkSpec(mode="fixed_window", chunk_size=24, overlap_ratio=0.10)
    )
    assert len(fixed_chunks) >= 2
    assert all(len(c.spans) >= 1 for c in fixed_chunks)
