from __future__ import annotations

import json
from typing import Literal, cast
from uuid import UUID

from pydantic import Field

from paperreed.core.events import EvidenceAddedPayload, NoteProposalPayload
from paperreed.modules.agent.registry import (
    StrictToolArgs,
    ToolContext,
    ToolExecutionResult,
    ToolRegistry,
)
from paperreed.modules.anchoring.service import AnchoringService
from paperreed.modules.library.service import LibraryService
from paperreed.modules.notes.service import NoteService, SummaryService
from paperreed.modules.parsing.service import ParsingService
from paperreed.modules.projects.service import ProjectService
from paperreed.modules.retrieval.schemas import EvidenceScope, QueryPlan
from paperreed.modules.retrieval.service import RetrievalService

# --- 10 Strict Tool Argument Models (extra="forbid", ZERO user_id) ---


class SearchPassagesArgs(StrictToolArgs):
    query: str = Field(min_length=1, max_length=1000)
    doc_ids: list[UUID] | None = Field(default=None, max_length=50)
    top_k: int = Field(default=6, ge=1, le=20)


class SearchDocumentsFilters(StrictToolArgs):
    year_min: int | None = Field(default=None, ge=1900, le=2100)
    venue: str | None = Field(default=None, max_length=128)
    tag: str | None = Field(default=None, max_length=64)


class SearchDocumentsArgs(StrictToolArgs):
    query: str = Field(min_length=1, max_length=500)
    filters: SearchDocumentsFilters | None = None


class ReadDocumentBlocksArgs(StrictToolArgs):
    doc_id: UUID
    center_block_id: UUID | None = None
    section_query: str | None = Field(default=None, max_length=200)
    window: int = Field(default=4, ge=1, le=12)


class ReadPagesArgs(StrictToolArgs):
    doc_id: UUID
    page_start: int = Field(ge=1, le=5000)
    page_end: int = Field(ge=1, le=5000)


class ViewPageImageArgs(StrictToolArgs):
    doc_id: UUID
    page_no: int = Field(ge=1, le=5000)
    block_id: UUID | None = None


class ReadFullDocumentArgs(StrictToolArgs):
    doc_id: UUID
    cursor: int = Field(default=0, ge=0)


class GetDocumentMetadataArgs(StrictToolArgs):
    doc_ids: list[UUID] = Field(min_length=1, max_length=30)


class ReadNotesAndAnnotationsArgs(StrictToolArgs):
    doc_ids: list[UUID] | None = Field(default=None, max_length=30)
    include_project_notes: bool = True


class ProposeNoteWriteArgs(StrictToolArgs):
    target_note_id: UUID | None = None
    title: str = Field(min_length=1, max_length=200)
    write_mode: Literal["create_new", "append"] = "create_new"
    draft_md: str = Field(min_length=1, max_length=100000)


class RecommendLibraryPapersArgs(StrictToolArgs):
    topic: str = Field(min_length=1, max_length=500)
    top_k: int = Field(default=5, ge=1, le=15)


def register_research_tools(
    registry: ToolRegistry,
    *,
    retrieval_service: RetrievalService,
    library_service: LibraryService,
    parsing_service: ParsingService,
    anchoring_service: AnchoringService,
    note_service: NoteService,
    summary_service: SummaryService,
    project_service: ProjectService,
) -> None:
    """Register all 10 SRS/Architecture §6.3 research tools onto ToolRegistry."""

    def _sub_scope(ctx: ToolContext, allowed_ids: list[UUID]) -> EvidenceScope:
        id_set = set(allowed_ids)
        docs = tuple(d for d in ctx.scope.docs if d.doc_id in id_set)
        return EvidenceScope(user_id=ctx.scope.user_id, docs=docs)

    def _doc_title_map(ctx: ToolContext) -> dict[UUID, str]:
        return {d.doc_id: d.title for d in ctx.scope.docs}

    # 1. search_passages
    async def handle_search_passages(
        ctx: ToolContext, raw_args: StrictToolArgs
    ) -> ToolExecutionResult:
        args = cast(SearchPassagesArgs, raw_args)
        target_ids = ctx.intersect_doc_ids(args.doc_ids)
        if not target_ids:
            return ToolExecutionResult(
                status="denied",
                content_text="所请求的文献不在本轮授权范围内，检索已被拒绝。",
                digest={"reason": "OUT_OF_SCOPE"},
            )
        sub = _sub_scope(ctx, target_ids)
        plan = QueryPlan(
            query=args.query,
            method=ctx.retrieval_method,
            top_k=args.top_k,
            expansion="live",
            rerank=False,
            allow_degrade=ctx.allow_degrade,
        )
        res = await retrieval_service.search(ctx.actor, scope=sub, plan=plan)
        lines: list[str] = []
        src_docs: list[UUID] = []
        new_evs: list[EvidenceAddedPayload] = []
        for blk in res.blocks[: args.top_k]:
            ev, is_new = ctx.evidence_registry.register_paper_block(
                blk, source_tool="search_passages"
            )
            if blk.doc_id not in src_docs:
                src_docs.append(blk.doc_id)
            if is_new:
                new_evs.append(
                    EvidenceAddedPayload(
                        ref_number=ev.ref_number,
                        source_kind="paper_block",
                        doc_id=ev.doc_id,
                        page_no=ev.page_no,
                        snippet=ev.snippet[:280],
                    )
                )
            sec = f" · {ev.section_path}" if ev.section_path else ""
            lines.append(
                f"[{ev.ref_number}] 《{ev.doc_title}》 p.{ev.page_no or '?'}{sec}\n{ev.snippet}"
            )
        content = "\n\n".join(lines) if lines else "未在授权文献中检索到匹配段落。"
        return ToolExecutionResult(
            status="ok",
            content_text=content,
            digest={
                "mode_actual": res.mode_actual,
                "hit_count": len(lines),
                "degradation_reason": res.trace.degradation_reason,
            },
            source_doc_ids=src_docs,
            new_evidence=new_evs,
        )

    # 2. search_documents (no evidence registered)
    def handle_search_documents(ctx: ToolContext, raw_args: StrictToolArgs) -> ToolExecutionResult:
        args = cast(SearchDocumentsArgs, raw_args)
        allowed_ids = ctx.scope.allowed_doc_ids
        if not allowed_ids:
            return ToolExecutionResult(
                status="denied",
                content_text="本轮无授权文献。",
                digest={"reason": "SCOPE_EMPTY"},
            )
        docs = library_service.get_documents_by_ids(ctx.actor, allowed_ids)
        q_low = args.query.lower().strip()
        flt = args.filters
        tags_by_id = {t.id: t.name.lower() for t in library_service.list_tags(ctx.actor).items}
        matched: list[dict[str, object]] = []
        src_docs: list[UUID] = []
        for d in docs:
            if flt is not None:
                if flt.year_min is not None and (d.year is None or d.year < flt.year_min):
                    continue
                if flt.venue and (not d.venue or flt.venue.lower() not in d.venue.lower()):
                    continue
                if flt.tag:
                    doc_tag_names = [tags_by_id.get(tid, "") for tid in d.tag_ids]
                    if not any(flt.tag.lower() in tn for tn in doc_tag_names):
                        continue
            blob = (
                f"{d.title} {d.title_zh or ''} {d.abstract or ''} "
                f"{d.ai_brief_zh or ''} {d.venue or ''}"
            ).lower()
            if q_low and q_low not in blob and not any(tok in blob for tok in q_low.split()):
                continue
            src_docs.append(d.id)
            matched.append(
                {
                    "doc_id": str(d.id),
                    "title": d.title,
                    "year": d.year,
                    "venue": d.venue,
                    "ai_brief_zh": d.ai_brief_zh,
                }
            )
        return ToolExecutionResult(
            status="ok",
            content_text=json.dumps(
                {
                    "matched_documents": matched,
                    "note": "仅元数据筛选结果，不可直接作为实验事实引文。",
                },
                ensure_ascii=False,
            ),
            digest={"matched_count": len(matched)},
            source_doc_ids=src_docs,
        )

    # 3. read_document_blocks
    def handle_read_document_blocks(
        ctx: ToolContext, raw_args: StrictToolArgs
    ) -> ToolExecutionResult:
        args = cast(ReadDocumentBlocksArgs, raw_args)
        if not ctx.has_doc(args.doc_id):
            return ToolExecutionResult(
                status="denied",
                content_text="目标文献不在本轮授权范围内，读取已拒绝。",
                digest={"reason": "OUT_OF_SCOPE"},
            )
        scoped_doc = next(d for d in ctx.scope.docs if d.doc_id == args.doc_id)
        if scoped_doc.revision_id is None:
            return ToolExecutionResult(
                status="ok",
                content_text="该文献尚未完成解析，暂无结构化块。",
                digest={"block_count": 0},
                source_doc_ids=[args.doc_id],
            )
        blocks = parsing_service.get_blocks_for_revision(ctx.actor, scoped_doc.revision_id)
        selected = blocks[: args.window * 2]
        if args.center_block_id is not None:
            idx = next((i for i, b in enumerate(blocks) if b.id == args.center_block_id), None)
            if idx is not None:
                lo = max(0, idx - args.window)
                hi = min(len(blocks), idx + args.window + 1)
                selected = blocks[lo:hi]
        elif args.section_query:
            sq = args.section_query.lower().strip()
            hits = [
                b
                for b in blocks
                if (b.section_path and sq in b.section_path.lower())
                or (b.block_type == "heading" and sq in b.text_en.lower())
            ]
            if hits:
                first_idx = next(i for i, b in enumerate(blocks) if b.id == hits[0].id)
                selected = blocks[first_idx : min(len(blocks), first_idx + args.window * 2)]

        lines: list[str] = []
        new_evs: list[EvidenceAddedPayload] = []
        for b in selected:
            if not b.text_en.strip():
                continue
            ev, is_new = ctx.evidence_registry.register_direct_block(
                doc_id=args.doc_id,
                revision_id=scoped_doc.revision_id,
                block_id=b.id,
                doc_title=scoped_doc.title,
                page_no=b.page_no,
                bbox=list(b.bbox),
                section_path=b.section_path,
                snippet=b.text_en,
                source_tool="read_document_blocks",
            )
            if is_new:
                new_evs.append(
                    EvidenceAddedPayload(
                        ref_number=ev.ref_number,
                        source_kind="paper_block",
                        doc_id=ev.doc_id,
                        page_no=ev.page_no,
                        snippet=ev.snippet[:280],
                    )
                )
            lines.append(f"[{ev.ref_number}] 《{scoped_doc.title}》 p.{b.page_no}\n{b.text_en}")

        return ToolExecutionResult(
            status="ok",
            content_text="\n\n".join(lines) if lines else "未找到匹配块。",
            digest={"block_count": len(lines)},
            source_doc_ids=[args.doc_id],
            new_evidence=new_evs,
        )

    # 4. read_pages (<= 5 pages)
    def handle_read_pages(ctx: ToolContext, raw_args: StrictToolArgs) -> ToolExecutionResult:
        args = cast(ReadPagesArgs, raw_args)
        if not ctx.has_doc(args.doc_id):
            return ToolExecutionResult(
                status="denied",
                content_text="目标文献不在本轮授权范围内，读取页面已拒绝。",
                digest={"reason": "OUT_OF_SCOPE"},
            )
        if args.page_end < args.page_start or (args.page_end - args.page_start + 1) > 5:
            return ToolExecutionResult(
                status="error",
                content_text="read_pages 单次最多读取连续 5 页且 page_end >= page_start。",
                digest={"reason": "PAGE_RANGE_INVALID"},
            )
        scoped_doc = next(d for d in ctx.scope.docs if d.doc_id == args.doc_id)
        if scoped_doc.revision_id is None:
            return ToolExecutionResult(
                status="ok",
                content_text="该文献尚未完成解析。",
                digest={"block_count": 0},
                source_doc_ids=[args.doc_id],
            )
        blocks = [
            b
            for b in parsing_service.get_blocks_for_revision(ctx.actor, scoped_doc.revision_id)
            if args.page_start <= b.page_no <= args.page_end and b.text_en.strip()
        ]
        lines: list[str] = []
        new_evs: list[EvidenceAddedPayload] = []
        for b in blocks[:24]:
            ev, is_new = ctx.evidence_registry.register_direct_block(
                doc_id=args.doc_id,
                revision_id=scoped_doc.revision_id,
                block_id=b.id,
                doc_title=scoped_doc.title,
                page_no=b.page_no,
                bbox=list(b.bbox),
                section_path=b.section_path,
                snippet=b.text_en,
                source_tool="read_pages",
            )
            if is_new:
                new_evs.append(
                    EvidenceAddedPayload(
                        ref_number=ev.ref_number,
                        source_kind="paper_block",
                        doc_id=ev.doc_id,
                        page_no=ev.page_no,
                        snippet=ev.snippet[:280],
                    )
                )
            lines.append(f"[{ev.ref_number}] 《{scoped_doc.title}》 p.{b.page_no}\n{b.text_en}")
        return ToolExecutionResult(
            status="ok",
            content_text="\n\n".join(lines) if lines else "指定页码范围内无文本块。",
            digest={
                "page_start": args.page_start,
                "page_end": args.page_end,
                "block_count": len(lines),
            },
            source_doc_ids=[args.doc_id],
            new_evidence=new_evs,
        )

    # 5. view_page_image
    def handle_view_page_image(ctx: ToolContext, raw_args: StrictToolArgs) -> ToolExecutionResult:
        args = cast(ViewPageImageArgs, raw_args)
        if not ctx.has_doc(args.doc_id):
            return ToolExecutionResult(
                status="denied",
                content_text="目标文献不在本轮授权范围内，查看原页图已拒绝。",
                digest={"reason": "OUT_OF_SCOPE"},
            )
        image_url = f"/api/v1/documents/{args.doc_id}/pages/{args.page_no}/image"
        if args.block_id is not None:
            image_url = f"/api/v1/documents/{args.doc_id}/assets/{args.block_id}"
        if not ctx.model_supports_vision:
            return ToolExecutionResult(
                status="ok",
                content_text=(
                    f"当前对话模型未启用视觉图像输入能力，已降级为文本提示。"
                    f"已将第 {args.page_no} 页原图/裁图链接（{image_url}）展示给用户直接核对。"
                ),
                digest={
                    "vision_degraded": True,
                    "page_no": args.page_no,
                    "image_url": image_url,
                },
                source_doc_ids=[args.doc_id],
            )
        return ToolExecutionResult(
            status="ok",
            content_text=f"已加载第 {args.page_no} 页视觉图像（{image_url}）。",
            digest={"vision_degraded": False, "page_no": args.page_no, "image_url": image_url},
            source_doc_ids=[args.doc_id],
        )

    # 6. read_full_document
    def handle_read_full_document(
        ctx: ToolContext, raw_args: StrictToolArgs
    ) -> ToolExecutionResult:
        args = cast(ReadFullDocumentArgs, raw_args)
        if not ctx.has_doc(args.doc_id):
            return ToolExecutionResult(
                status="denied",
                content_text="目标文献不在本轮授权范围内，全文分段读取已拒绝。",
                digest={"reason": "OUT_OF_SCOPE"},
            )
        scoped_doc = next(d for d in ctx.scope.docs if d.doc_id == args.doc_id)
        if scoped_doc.revision_id is None:
            return ToolExecutionResult(
                status="ok",
                content_text="该文献尚未完成解析。",
                digest={"covered_blocks": 0, "has_more": False},
                source_doc_ids=[args.doc_id],
            )
        all_blocks = [
            b
            for b in parsing_service.get_blocks_for_revision(ctx.actor, scoped_doc.revision_id)
            if b.text_en.strip()
        ]
        page_size = 12
        start = min(args.cursor, len(all_blocks))
        batch = all_blocks[start : start + page_size]
        next_cursor = start + len(batch) if (start + len(batch)) < len(all_blocks) else None
        lines: list[str] = []
        new_evs: list[EvidenceAddedPayload] = []
        for b in batch:
            ev, is_new = ctx.evidence_registry.register_direct_block(
                doc_id=args.doc_id,
                revision_id=scoped_doc.revision_id,
                block_id=b.id,
                doc_title=scoped_doc.title,
                page_no=b.page_no,
                bbox=list(b.bbox),
                section_path=b.section_path,
                snippet=b.text_en,
                source_tool="read_full_document",
            )
            if is_new:
                new_evs.append(
                    EvidenceAddedPayload(
                        ref_number=ev.ref_number,
                        source_kind="paper_block",
                        doc_id=ev.doc_id,
                        page_no=ev.page_no,
                        snippet=ev.snippet[:280],
                    )
                )
            lines.append(f"[{ev.ref_number}] p.{b.page_no}: {b.text_en}")
        tail_msg = (
            f"next_cursor={next_cursor}，未读部分严禁宣称已读完"
            if next_cursor is not None
            else "已读完全部块"
        )
        footer = (
            f"\n\n[分段进度: 已读块 {start + 1}..{start + len(batch)} / 共 {len(all_blocks)} 块；"
            f"{tail_msg}]"
        )
        return ToolExecutionResult(
            status="ok",
            content_text=("\n\n".join(lines) if lines else "无更多内容。") + footer,
            digest={
                "start": start,
                "end": start + len(batch),
                "total_blocks": len(all_blocks),
                "next_cursor": next_cursor,
            },
            source_doc_ids=[args.doc_id],
            new_evidence=new_evs,
        )

    # 7. get_document_metadata (no paper evidence registered)
    def handle_get_document_metadata(
        ctx: ToolContext, raw_args: StrictToolArgs
    ) -> ToolExecutionResult:
        args = cast(GetDocumentMetadataArgs, raw_args)
        target_ids = ctx.intersect_doc_ids(args.doc_ids)
        if not target_ids:
            return ToolExecutionResult(
                status="denied",
                content_text="所请求的文献均不在本轮授权范围内，读取元数据已拒绝。",
                digest={"reason": "OUT_OF_SCOPE"},
            )
        docs = library_service.get_documents_by_ids(ctx.actor, target_ids)
        items: list[dict[str, object]] = []
        for d in docs:
            summary_dto = summary_service.get_summary(ctx.actor, d.id)
            items.append(
                {
                    "doc_id": str(d.id),
                    "title": d.title,
                    "title_zh": d.title_zh,
                    "authors": d.authors,
                    "year": d.year,
                    "venue": d.venue,
                    "doi": d.doi,
                    "arxiv_id": d.arxiv_id,
                    "citation_key": d.citation_key,
                    "links": [lk.model_dump() for lk in d.links],
                    "ai_brief_zh": d.ai_brief_zh,
                    "summary": (
                        {
                            "abstract_md": summary_dto.abstract_md,
                            "contributions_md": summary_dto.contributions_md,
                            "method_md": summary_dto.method_md,
                            "experiments_md": summary_dto.experiments_md,
                        }
                        if summary_dto.exists
                        else None
                    ),
                }
            )
        return ToolExecutionResult(
            status="ok",
            content_text=json.dumps(items, ensure_ascii=False),
            digest={"doc_count": len(items)},
            source_doc_ids=target_ids,
        )

    # 8. read_notes_and_annotations (registered as user_note/annotation, non-paper fact)
    def handle_read_notes_and_annotations(
        ctx: ToolContext, raw_args: StrictToolArgs
    ) -> ToolExecutionResult:
        args = cast(ReadNotesAndAnnotationsArgs, raw_args)
        target_ids = ctx.intersect_doc_ids(args.doc_ids)
        if args.doc_ids is not None and not target_ids:
            return ToolExecutionResult(
                status="denied",
                content_text="请求的文献不在本轮授权范围内，读取笔记/批注已拒绝。",
                digest={"reason": "OUT_OF_SCOPE"},
            )
        titles = _doc_title_map(ctx)
        lines: list[str] = []
        new_evs: list[EvidenceAddedPayload] = []
        src_docs: list[UUID] = []

        for did in target_ids:
            anns = anchoring_service.list_annotations(ctx.actor, did).items
            for idx_ann, ann in enumerate(anns[:15], start=1):
                ann_code = f"ANN-{idx_ann:03d}"
                ann_page = ann.anchor.page_no
                ann_quote = ann.anchor.text_quote
                snippet = f"[批注 {ann_code}] {ann.comment_md or ann_quote}"
                ev, is_new = ctx.evidence_registry.register_user_material(
                    source_kind="annotation",
                    doc_id=did,
                    doc_title=titles.get(did, ""),
                    page_no=ann_page,
                    snippet=snippet,
                    annotation_id=ann.id,
                )
                if did not in src_docs:
                    src_docs.append(did)
                if is_new:
                    new_evs.append(
                        EvidenceAddedPayload(
                            ref_number=ev.ref_number,
                            source_kind="annotation",
                            doc_id=did,
                            page_no=ann_page,
                            snippet=snippet[:280],
                        )
                    )
                lines.append(
                    f"[{ev.ref_number}] (用户批注·非论文事实, "
                    f"《{titles.get(did, '')}》 p.{ann_page}) {snippet}"
                )

            notes_resp = note_service.list_notes(ctx.actor, doc_id=did)
            for ns in notes_resp.items[:10]:
                content = note_service.read(ctx.actor, ns.id)
                snippet = f"[论文笔记: {content.title}] {content.body_md[:1200]}"
                ev, is_new = ctx.evidence_registry.register_user_material(
                    source_kind="user_note",
                    doc_id=did,
                    doc_title=titles.get(did, ""),
                    page_no=None,
                    snippet=snippet,
                    note_id=content.id,
                )
                if did not in src_docs:
                    src_docs.append(did)
                if is_new:
                    new_evs.append(
                        EvidenceAddedPayload(
                            ref_number=ev.ref_number,
                            source_kind="user_note",
                            doc_id=did,
                            page_no=None,
                            snippet=snippet[:280],
                        )
                    )
                lines.append(f"[{ev.ref_number}] (用户论文笔记·非论文事实) {snippet}")

        if args.include_project_notes and ctx.session_project_id is not None:
            pnotes = note_service.list_notes(ctx.actor, project_id=ctx.session_project_id)
            for ns in pnotes.items[:10]:
                content = note_service.read(ctx.actor, ns.id)
                snippet = f"[项目笔记: {content.title}] {content.body_md[:1200]}"
                ev, is_new = ctx.evidence_registry.register_user_material(
                    source_kind="user_note",
                    doc_id=None,
                    doc_title="",
                    page_no=None,
                    snippet=snippet,
                    note_id=content.id,
                )
                if is_new:
                    new_evs.append(
                        EvidenceAddedPayload(
                            ref_number=ev.ref_number,
                            source_kind="user_note",
                            doc_id=None,
                            page_no=None,
                            snippet=snippet[:280],
                        )
                    )
                lines.append(f"[{ev.ref_number}] (用户项目笔记·非论文事实) {snippet}")

        return ToolExecutionResult(
            status="ok",
            content_text="\n\n".join(lines) if lines else "授权范围内暂无用户笔记或批注。",
            digest={"item_count": len(lines)},
            source_doc_ids=src_docs,
            new_evidence=new_evs,
        )

    # 9. propose_note_write (ZERO disk side effects)
    def handle_propose_note_write(
        ctx: ToolContext, raw_args: StrictToolArgs
    ) -> ToolExecutionResult:
        args = cast(ProposeNoteWriteArgs, raw_args)
        scope_type: Literal["document", "project"] = (
            "project" if ctx.session_project_id is not None else "document"
        )
        doc_id = (
            ctx.session_doc_id
            if ctx.session_doc_id is not None
            else (ctx.scope.allowed_doc_ids[0] if ctx.scope.allowed_doc_ids else None)
        )
        project_id = ctx.session_project_id
        if scope_type == "document" and doc_id is None and args.target_note_id is None:
            return ToolExecutionResult(
                status="error",
                content_text="无法确定笔记归属文献或项目。",
                digest={"reason": "NO_NOTE_SCOPE"},
            )
        prop = note_service.create_proposal(
            ctx.actor,
            turn_id=ctx.turn_id,
            scope_type=scope_type,
            doc_id=doc_id if scope_type == "document" else None,
            project_id=project_id if scope_type == "project" else None,
            target_note_id=args.target_note_id,
            write_mode=args.write_mode,
            proposed_title=args.title,
            draft_md=args.draft_md,
        )
        ev_payload = NoteProposalPayload(
            proposal_id=prop.id,
            scope_type=prop.scope_type,
            doc_id=prop.doc_id,
            project_id=prop.project_id,
            target_note_id=prop.target_note_id,
            write_mode=prop.write_mode,
            proposed_title=prop.proposed_title,
            draft_md=prop.draft_md,
            status=prop.status,
        )
        return ToolExecutionResult(
            status="ok",
            content_text=(
                f"已生成待确认笔记提案（proposal_id={prop.id}，模式={prop.write_mode}，"
                f"标题={prop.proposed_title}）。尚未写入磁盘，等待用户点击确认。"
            ),
            digest={
                "proposal_id": str(prop.id),
                "write_mode": prop.write_mode,
                "status": prop.status,
            },
            new_proposals=[ev_payload],
        )

    # 10. recommend_library_papers (SOLE privilege-escalation tool, requires recommend_grant=True)
    def handle_recommend_library_papers(
        ctx: ToolContext, raw_args: StrictToolArgs
    ) -> ToolExecutionResult:
        args = cast(RecommendLibraryPapersArgs, raw_args)
        if not ctx.recommend_grant:
            return ToolExecutionResult(
                status="denied",
                content_text=(
                    "未获得个人文献库扩权推荐许可（recommend_grant=false）。"
                    "请提示用户点击“从个人库推荐候选论文”按钮授权后再试。"
                ),
                digest={"reason": "RECOMMEND_GRANT_REQUIRED"},
            )
        resp = project_service.recommend_library_papers(
            ctx.actor,
            project_id=ctx.session_project_id,
            topic=args.topic,
            top_k=args.top_k,
        )
        candidates = [
            {
                "doc_id": str(c.doc_id),
                "title": c.title,
                "year": c.year,
                "venue": c.venue,
                "score": c.score,
                "rationale": c.rationale,
            }
            for c in resp.candidates
        ]
        # Do NOT register as turn evidence or leak into ordinary scope source_doc_ids
        return ToolExecutionResult(
            status="ok",
            content_text=json.dumps(
                {
                    "candidates": candidates,
                    "notice": "候选论文仅作推荐展示，未加入项目前不可作为本项目事实依据。",
                },
                ensure_ascii=False,
            ),
            digest={"candidate_count": len(candidates), "candidates": candidates},
            source_doc_ids=[],
        )

    registry.register(
        name="search_passages",
        description="在当前授权文献范围内执行混合/关键词检索，返回编号原文块证据 [n]。",
        args_model=SearchPassagesArgs,
        handler=handle_search_passages,
    )
    registry.register(
        name="search_documents",
        description="仅在当前授权文献范围内按标题/元数据/速览筛选文献（不登记论文事实证据）。",
        args_model=SearchDocumentsArgs,
        handler=handle_search_documents,
    )
    registry.register(
        name="read_document_blocks",
        description="按中心块或章节关键词补读授权文献的相邻原文块，登记证据。",
        args_model=ReadDocumentBlocksArgs,
        handler=handle_read_document_blocks,
    )
    registry.register(
        name="read_pages",
        description="按连续页码（单次不超过 5 页）读取授权文献原文块，登记证据。",
        args_model=ReadPagesArgs,
        handler=handle_read_pages,
    )
    registry.register(
        name="view_page_image",
        description="查看授权文献指定页或图表/公式块的原页渲染图或高清裁图。",
        args_model=ViewPageImageArgs,
        handler=handle_view_page_image,
    )
    registry.register(
        name="read_full_document",
        description="按游标分段顺序读取整篇授权文献，返回实际覆盖范围与下一游标。",
        args_model=ReadFullDocumentArgs,
        handler=handle_read_full_document,
    )
    registry.register(
        name="get_document_metadata",
        description="获取授权文献的作者、年份、会议、代码链接与 AI 速览（不登记论文事实证据）。",
        args_model=GetDocumentMetadataArgs,
        handler=handle_get_document_metadata,
    )
    registry.register(
        name="read_notes_and_annotations",
        description="读取授权文献的批注、论文笔记与当前项目笔记（标记为非论文事实）。",
        args_model=ReadNotesAndAnnotationsArgs,
        handler=handle_read_notes_and_annotations,
    )
    registry.register(
        name="propose_note_write",
        description="生成待用户确认的新建或追加 Markdown 笔记提案（零磁盘副作用）。",
        args_model=ProposeNoteWriteArgs,
        handler=handle_propose_note_write,
    )
    registry.register(
        name="recommend_library_papers",
        description="唯一扩权工具：仅在用户显式授权时从本人全库推荐未入项候选论文。",
        args_model=RecommendLibraryPapersArgs,
        handler=handle_recommend_library_papers,
    )
