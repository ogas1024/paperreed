from __future__ import annotations

from uuid import uuid4

from paperreed.modules.parsing.schemas import DocumentBlockDTO
from paperreed.modules.translation.export import (
    render_bilingual_markdown,
    render_offline_html,
    render_zh_markdown,
)
from paperreed.modules.translation.schemas import TranslatedBlockDTO
from paperreed.modules.translation.translator import (
    parse_batch_translation_json,
    protect_placeholders,
    restore_and_verify,
)


def test_placeholder_protection_and_fidelity_checks() -> None:
    src = (
        "The frequency module $F(u,v) = \\text{DFT}(I)$ may improve PSNR by 0.83 dB [1, 2] "
        "using `frb_block`."
    )
    prot = protect_placeholders(src)
    assert "$F(u,v) = \\text{DFT}(I)$" not in prot.masked
    assert "[1, 2]" not in prot.masked
    assert "`frb_block`" not in prot.masked
    assert len(prot.placeholders) == 3

    good_zh = (
        f"频域模块 {next(iter(prot.placeholders))} 可能使 PSNR 提升 0.83 dB "
        f"{list(prot.placeholders)[1]}，并采用 {list(prot.placeholders)[2]}。"
    )
    restored, flags = restore_and_verify(src, good_zh, prot)
    assert flags == []
    assert "$F(u,v) = \\text{DFT}(I)$" in restored
    assert "[1, 2]" in restored
    assert "`frb_block`" in restored

    # Missing hedging + wrong number + missing placeholder -> all 3 flags caught
    bad_zh = "频域模块使 PSNR 提升了 9.99 dB。"
    _, bad_flags = restore_and_verify(src, bad_zh, prot)
    assert "placeholder_mismatch" in bad_flags
    assert "number_mismatch" in bad_flags
    assert "hedging_drift" in bad_flags


def test_parse_batch_translation_json_handles_fences() -> None:
    raw = '```json\n{"b1": "第一段中文译文。", "b2": "第二段中文译文。"}\n```'
    parsed = parse_batch_translation_json(raw)
    assert parsed == {"b1": "第一段中文译文。", "b2": "第二段中文译文。"}


def test_translation_exports_md_bilingual_and_html() -> None:
    doc_id = uuid4()
    rev_id = uuid4()
    b1 = DocumentBlockDTO(
        id=uuid4(),
        doc_id=doc_id,
        revision_id=rev_id,
        page_no=1,
        order_index=0,
        block_type="heading",
        heading_level=1,
        bbox=[0.1, 0.1, 0.9, 0.15],
        text_en="1. Introduction",
        source_lang="en",
        quality="ok",
        source_channel="l0_pymupdf",
    )
    b2 = DocumentBlockDTO(
        id=uuid4(),
        doc_id=doc_id,
        revision_id=rev_id,
        page_no=1,
        order_index=1,
        block_type="paragraph",
        bbox=[0.1, 0.2, 0.9, 0.4],
        text_en="Low-light image enhancement improves visibility.",
        source_lang="en",
        quality="ok",
        source_channel="l0_pymupdf",
    )
    b3 = DocumentBlockDTO(
        id=uuid4(),
        doc_id=doc_id,
        revision_id=rev_id,
        page_no=1,
        order_index=2,
        block_type="math",
        bbox=[0.1, 0.45, 0.9, 0.55],
        text_en="E = mc^2",
        latex="E = mc^2",
        source_lang="en",
        quality="ok",
        source_channel="l0_pymupdf",
    )
    tmap = {
        b1.id: TranslatedBlockDTO(block_id=b1.id, text_zh="1. 引言", status="ok", flags=[]),
        b2.id: TranslatedBlockDTO(
            block_id=b2.id, text_zh="低光图像增强可改善能见度。", status="ok", flags=[]
        ),
    }
    zh_md = render_zh_markdown(doc_title="FRBNet", blocks=[b1, b2, b3], translated_map=tmap)
    assert "1. 引言" in zh_md
    assert "低光图像增强可改善能见度。" in zh_md
    assert "E = mc^2" in zh_md

    bi_md = render_bilingual_markdown(doc_title="FRBNet", blocks=[b1, b2, b3], translated_map=tmap)
    assert "低光图像增强可改善能见度。" in bi_md
    assert "Low-light image enhancement improves visibility." in bi_md

    html_doc = render_offline_html(
        doc_title="FRBNet", blocks=[b1, b2, b3], translated_map=tmap, region_image_paths={}
    )
    assert "@media print" in html_doc
    assert "低光图像增强可改善能见度。" in html_doc
    assert "http://" not in html_doc and "https://" not in html_doc
