from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import timedelta
from typing import Any, Literal, cast
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from paperreed.core.db import Actor, open_tenant_session
from paperreed.core.model_gateway import (
    GatewayCredentials,
    ModelGatewayProtocol,
    ModelPromptMessage,
    ModelPromptRequest,
)
from paperreed.core.naming import sanitize_filename_prefix
from paperreed.core.storage import DomainError, TenantStorage, new_id, utc_now
from paperreed.modules.anchoring.schemas import AnchorCreateRequest
from paperreed.modules.anchoring.service import AnchoringService
from paperreed.modules.identity.service import IdentityService
from paperreed.modules.library.service import LibraryService
from paperreed.modules.notes.models import AiSummaryModel, MarkdownNoteModel, NoteProposalModel
from paperreed.modules.notes.repo import NotesRepo
from paperreed.modules.notes.schemas import (
    DocumentSummaryDTO,
    NoteContentDTO,
    NoteCreateRequest,
    NoteListResponse,
    NoteProposalApplyResponse,
    NoteProposalDTO,
    NoteRenameRequest,
    NoteScopeType,
    NoteSummaryDTO,
    NoteWriteRequest,
    ProposalStatus,
    ProposalWriteMode,
    SummaryCitationDTO,
    SummaryRegenerateRequest,
    SummaryRegenerateResponse,
    SummaryUpdateRequest,
)
from paperreed.modules.parsing.schemas import DocumentBlockDTO
from paperreed.modules.parsing.service import ParsingService
from paperreed.modules.tasks.schemas import DocumentStatusProjection
from paperreed.modules.tasks.service import TaskService

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def _sha256_bytes(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def _normalize_etag(raw: str | None) -> str:
    if not raw:
        return ""
    val = raw.strip()
    if val.startswith("W/"):
        val = val[2:].strip()
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        val = val[1:-1]
    return val.strip().lower()


def _make_note_filename(title: str, note_id: UUID) -> str:
    prefix = sanitize_filename_prefix(title, max_bytes=80)
    return f"{prefix}--{note_id}.md"


def _to_note_summary(row: MarkdownNoteModel) -> NoteSummaryDTO:
    return NoteSummaryDTO(
        id=row.id,
        scope_type=cast(NoteScopeType, row.scope_type),
        doc_id=row.doc_id,
        project_id=row.project_id,
        title=row.title,
        file_rel_path=row.file_rel_path,
        etag=bytes(row.content_sha256).hex(),
        size_bytes=row.size_bytes,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _parse_summary_json(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    m = _JSON_BLOCK_RE.search(text)
    if m:
        text = m.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return cast(dict[str, Any], parsed)
    except json.JSONDecodeError:
        pass
    return {"abstract_md": raw_text.strip()}


def format_summary_markdown(doc_title: str, dto: DocumentSummaryDTO) -> str:
    lines: list[str] = [f"# {doc_title} — AI 结构化阅读速览", ""]
    if dto.keywords:
        lines.append(f"**关键词**: {', '.join(dto.keywords)}")
        lines.append("")
    sections: list[tuple[str, str]] = [
        ("## 1. 摘要", dto.abstract_md),
        ("## 2. 核心贡献", dto.contributions_md),
        ("## 3. 方法概述", dto.method_md),
        ("## 4. 实验结果", dto.experiments_md),
        ("## 5. 个性化借鉴与思考（Takeaways）", dto.takeaways_md),
    ]
    for heading, body in sections:
        lines.append(heading)
        lines.append("")
        lines.append(body.strip() or "（暂无内容）")
        lines.append("")

    if dto.citations:
        lines.append("## 原文出处定位")
        lines.append("")
        for idx, c in enumerate(dto.citations, start=1):
            page_part = f"p.{c.page_no}" if c.page_no else "p.?"
            sec_part = f"[{c.section}] " if c.section else ""
            snippet = c.snippet.replace("\n", " ").strip()[:200]
            lines.append(f"- ({idx}) {sec_part}{page_part}: {snippet}")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def _to_summary_dto(
    row: AiSummaryModel | None,
    *,
    doc_id: UUID,
    active_revision_id: UUID | None,
) -> DocumentSummaryDTO:
    if row is None:
        return DocumentSummaryDTO(doc_id=doc_id, exists=False)
    cites: list[SummaryCitationDTO] = []
    for raw in row.citations_json or []:
        raw_aid = raw.get("anchor_id")
        raw_bid = raw.get("block_id")
        raw_bbox = raw.get("bbox")
        bbox_vals: list[float] | None = None
        if isinstance(raw_bbox, list):
            bbox_vals = [float(v) for v in cast(list[Any], raw_bbox)]
        cites.append(
            SummaryCitationDTO(
                section=str(raw.get("section", "")),
                label=str(raw.get("label", "")),
                anchor_id=UUID(str(raw_aid)) if raw_aid else None,
                page_no=int(raw["page_no"]) if raw.get("page_no") is not None else None,
                block_id=UUID(str(raw_bid)) if raw_bid else None,
                bbox=bbox_vals,
                snippet=str(raw.get("snippet", "")),
            )
        )
    stale = bool(
        active_revision_id is not None
        and row.source_revision_id is not None
        and row.source_revision_id != active_revision_id
    )
    return DocumentSummaryDTO(
        id=row.id,
        doc_id=row.doc_id,
        exists=True,
        template_key=row.template_key,
        abstract_md=row.abstract_md,
        keywords=[str(k) for k in (row.keywords_json or [])],
        contributions_md=row.contributions_md,
        method_md=row.method_md,
        experiments_md=row.experiments_md,
        takeaways_md=row.takeaways_md,
        citations=cites,
        source_revision_id=row.source_revision_id,
        source_revision_stale=stale,
        model_used=row.model_used,
        is_manually_edited=row.is_manually_edited,
        revision=row.revision,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class SummaryService:
    """DOC-002 AI 5-section structured summary + ai_brief_zh with overwrite protection."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        identity_service: IdentityService,
        library_service: LibraryService,
        parsing_service: ParsingService,
        anchoring_service: AnchoringService,
        task_service: TaskService,
        model_gateway: ModelGatewayProtocol,
    ) -> None:
        self._factory = session_factory
        self._identity = identity_service
        self._library = library_service
        self._parsing = parsing_service
        self._anchoring = anchoring_service
        self._tasks = task_service
        self._gateway = model_gateway
        self._repo = NotesRepo()

    def _resolve_fast_llm(self, actor: Actor) -> GatewayCredentials:
        slots: tuple[Literal["fast_llm", "reasoning_llm"], ...] = ("fast_llm", "reasoning_llm")
        for slot in slots:
            try:
                return self._identity.resolve_gateway_credentials(actor, slot)
            except DomainError:
                continue
        raise DomainError(
            "MODEL_NOT_CONFIGURED",
            "尚未配置可用的快档或强档大模型，无法生成速览。",
            status_code=400,
            retryable=False,
        )

    def get_summary(self, actor: Actor, doc_id: UUID) -> DocumentSummaryDTO:
        doc_info = self._library.get_document_file_info(actor, doc_id)
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_summary(ts, doc_id)
            return _to_summary_dto(
                row, doc_id=doc_id, active_revision_id=doc_info.active_revision_id
            )

    def update_summary(
        self,
        actor: Actor,
        doc_id: UUID,
        req: SummaryUpdateRequest,
        *,
        if_match: int | None = None,
    ) -> DocumentSummaryDTO:
        doc_info = self._library.get_document_file_info(actor, doc_id)
        now = utc_now()
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_summary(ts, doc_id)
            if row is None:
                if if_match is not None and if_match != 0:
                    raise DomainError("REVISION_CONFLICT", "Summary revision mismatch", 409)
                row = AiSummaryModel(
                    id=new_id(),
                    user_id=actor.user_id,
                    doc_id=doc_id,
                    template_key="default_5",
                    abstract_md=req.abstract_md or "",
                    keywords_json=list(req.keywords) if req.keywords is not None else [],
                    contributions_md=req.contributions_md or "",
                    method_md=req.method_md or "",
                    experiments_md=req.experiments_md or "",
                    takeaways_md=req.takeaways_md or "",
                    citations_json=[],
                    source_revision_id=doc_info.active_revision_id,
                    model_used=None,
                    is_manually_edited=True,
                    revision=1,
                    created_at=now,
                    updated_at=now,
                )
                self._repo.create_summary(ts, row)
            else:
                if if_match is not None and row.revision != if_match:
                    raise DomainError(
                        "REVISION_CONFLICT",
                        f"Summary revision mismatch (expected {row.revision})",
                        409,
                    )
                if req.abstract_md is not None:
                    row.abstract_md = req.abstract_md
                if req.keywords is not None:
                    row.keywords_json = [k.strip() for k in req.keywords if k.strip()]
                if req.contributions_md is not None:
                    row.contributions_md = req.contributions_md
                if req.method_md is not None:
                    row.method_md = req.method_md
                if req.experiments_md is not None:
                    row.experiments_md = req.experiments_md
                if req.takeaways_md is not None:
                    row.takeaways_md = req.takeaways_md
                row.is_manually_edited = True
                row.revision += 1
                row.updated_at = now
                ts.raw.flush()
            return _to_summary_dto(
                row, doc_id=doc_id, active_revision_id=doc_info.active_revision_id
            )

    def regenerate(
        self,
        actor: Actor,
        doc_id: UUID,
        req: SummaryRegenerateRequest,
        *,
        if_match: int | None = None,
    ) -> SummaryRegenerateResponse:
        doc_info = self._library.get_document_file_info(actor, doc_id)
        if doc_info.active_revision_id is None:
            raise DomainError(
                "DOCUMENT_NOT_PARSED",
                "文献尚未完成解析，请稍后再生成速览。",
                status_code=409,
                retryable=True,
            )
        # Ensure at least one LLM is configured before enqueueing
        self._resolve_fast_llm(actor)

        with open_tenant_session(self._factory, actor) as ts:
            existing = self._repo.get_summary(ts, doc_id)
            current_rev = existing.revision if existing is not None else 0
            if if_match is not None and current_rev != if_match:
                raise DomainError(
                    "REVISION_CONFLICT",
                    f"Summary revision mismatch (expected {current_rev})",
                    status_code=409,
                )
            if existing is not None and existing.is_manually_edited and not req.force_overwrite:
                raise DomainError(
                    "SUMMARY_MANUALLY_EDITED",
                    "当前速览包含人工修订，请确认覆盖（force_overwrite=true）后再重新生成。",
                    status_code=409,
                    retryable=False,
                )
            task = self._tasks.enqueue_in_tx(
                ts,
                kind="generate_summary",
                doc_id=doc_id,
                dedupe_key=f"generate_summary:{doc_id}:rev{current_rev}:{int(req.force_overwrite)}",
                target_json={
                    "base_revision": current_rev,
                    "sections": list(req.sections) if req.sections else None,
                    "force_overwrite": req.force_overwrite,
                },
                priority=50,
            )
            self._tasks.project_document_status_in_tx(
                ts,
                doc_id=doc_id,
                projection=DocumentStatusProjection(summary_status="running"),
            )
            return SummaryRegenerateResponse(task_id=task.id, status="queued")

    def export_markdown(self, actor: Actor, doc_id: UUID) -> tuple[str, str]:
        doc = self._library.get_document(actor, doc_id)
        dto = self.get_summary(actor, doc_id)
        if not dto.exists:
            raise DomainError("NOT_FOUND", "AI summary not yet generated", status_code=404)
        md = format_summary_markdown(doc.title, dto)
        fname = f"{sanitize_filename_prefix(doc.title, max_bytes=60)}-summary.md"
        return fname, md

    def _build_block_context(self, blocks: list[DocumentBlockDTO], max_chars: int = 16000) -> str:
        parts: list[str] = []
        used = 0
        for idx, b in enumerate(blocks, start=1):
            txt = (b.text_en or b.latex or "").strip()
            if not txt:
                continue
            line = f"[B{idx} | p.{b.page_no} | {b.block_type}] {txt}"
            if used + len(line) > max_chars:
                break
            parts.append(line)
            used += len(line)
        return "\n".join(parts)

    async def execute_generate_summary(
        self,
        actor: Actor,
        *,
        doc_id: UUID,
        task_id: UUID,
        fence: int,
        base_revision: int = 0,
        sections: list[str] | None = None,
        force_overwrite: bool = False,
    ) -> None:
        doc_info = self._library.get_document_file_info(actor, doc_id)
        if doc_info.active_revision_id is None:
            raise DomainError("DOCUMENT_NOT_PARSED", "Document has no active revision", 409)
        creds = self._resolve_fast_llm(actor)
        block_page = self._parsing.get_blocks(
            actor, doc_id, revision_id=doc_info.active_revision_id
        )
        blocks = block_page.items
        context_text = self._build_block_context(blocks)

        system_prompt = (
            "你是严谨的学术论文速览整理助手。"
            "严格基于给定论文段落块生成结构化 JSON，禁止编造论文未提及的数值。\n"
            "必须输出纯 JSON 对象，字段如下：\n"
            '{"abstract_md": "...", "keywords": ["..."], "contributions_md": "...", '
            '"method_md": "...", "experiments_md": "...", "takeaways_md": "...", '
            '"ai_brief_zh": "1~2句中文概括，聚焦具体方法与核心创新，禁写空泛背景", '
            '"citations": [{"section": "method_md", "block_index": 1, '
            '"label": "核心模块", "quote": "原文短句"}]}'
        )
        section_desc = (
            ", ".join(sections) if sections else "全部 5 模块 + takeaways_md + ai_brief_zh"
        )
        user_prompt = (
            f"论文标题：{doc_info.title}\n"
            f"需要生成的模块：{section_desc}\n\n"
            f"论文结构化块：\n{context_text}"
        )

        res = await self._gateway.chat_complete(
            creds,
            ModelPromptRequest(
                purpose="summary",
                messages=(
                    ModelPromptMessage(role="system", content=system_prompt),
                    ModelPromptMessage(role="user", content=user_prompt),
                ),
                temperature=0.0,
            ),
        )
        parsed = _parse_summary_json(res.content)

        # Build anchored citations from block_index references
        citations_out: list[dict[str, Any]] = []
        raw_cites = parsed.get("citations")
        if isinstance(raw_cites, list):
            for raw_item in cast(list[Any], raw_cites)[:12]:
                if not isinstance(raw_item, dict):
                    continue
                item = cast(dict[str, Any], raw_item)
                b_idx = item.get("block_index")
                if not isinstance(b_idx, int) or b_idx < 1 or b_idx > len(blocks):
                    continue
                blk = blocks[b_idx - 1]
                quote = str(item.get("quote") or blk.text_en[:160]).strip()
                bbox = blk.bbox if len(blk.bbox) == 4 else [0.05, 0.05, 0.95, 0.2]
                anchor_dto = self._anchoring.create(
                    actor,
                    AnchorCreateRequest(
                        doc_id=doc_id,
                        carrier="structured_en",
                        origin_revision_id=blk.revision_id,
                        origin_block_id=blk.id,
                        page_no=blk.page_no,
                        bbox_list=[bbox],
                        text_quote=quote[:400],
                    ),
                )
                citations_out.append(
                    {
                        "section": str(item.get("section", "")),
                        "label": str(item.get("label", "")),
                        "anchor_id": str(anchor_dto.id),
                        "page_no": blk.page_no,
                        "block_id": str(blk.id),
                        "bbox": bbox,
                        "snippet": quote[:240],
                    }
                )

        # Fallback: attach first 2 content blocks as citations if LLM omitted citations
        if not citations_out and blocks:
            for blk in blocks[:2]:
                bbox = blk.bbox if len(blk.bbox) == 4 else [0.05, 0.05, 0.95, 0.2]
                quote = (blk.text_en or blk.latex or "")[:200].strip()
                anchor_dto = self._anchoring.create(
                    actor,
                    AnchorCreateRequest(
                        doc_id=doc_id,
                        carrier="structured_en",
                        origin_revision_id=blk.revision_id,
                        origin_block_id=blk.id,
                        page_no=blk.page_no,
                        bbox_list=[bbox],
                        text_quote=quote,
                    ),
                )
                citations_out.append(
                    {
                        "section": "abstract_md",
                        "label": f"p.{blk.page_no}",
                        "anchor_id": str(anchor_dto.id),
                        "page_no": blk.page_no,
                        "block_id": str(blk.id),
                        "bbox": bbox,
                        "snippet": quote,
                    }
                )

        now = utc_now()
        target_sections = set(sections) if sections else None
        raw_kw = parsed.get("keywords")
        kw_list = (
            [str(k).strip() for k in cast(list[Any], raw_kw) if str(k).strip()]
            if isinstance(raw_kw, list)
            else []
        )

        # Re-check revision before writing so concurrent manual edits are never clobbered (§5.8)
        with open_tenant_session(self._factory, actor) as ts:
            if not self._tasks.check_fence_in_tx(ts, task_id=task_id, fence=fence):
                return
            row = self._repo.get_summary(ts, doc_id)
            if (
                row is not None
                and row.revision != base_revision
                and row.is_manually_edited
                and not force_overwrite
            ):
                self._tasks.project_document_status_in_tx(
                    ts,
                    doc_id=doc_id,
                    projection=DocumentStatusProjection(summary_status="ready"),
                )
                raise DomainError(
                    "SUMMARY_MODIFIED_CONCURRENTLY",
                    "速览在生成期间已被人工修改，已取消自动覆盖，请重新确认。",
                    status_code=409,
                    retryable=False,
                )

            if row is None:
                row = AiSummaryModel(
                    id=new_id(),
                    user_id=actor.user_id,
                    doc_id=doc_id,
                    template_key="default_5",
                    abstract_md=str(parsed.get("abstract_md", "")).strip(),
                    keywords_json=kw_list,
                    contributions_md=str(parsed.get("contributions_md", "")).strip(),
                    method_md=str(parsed.get("method_md", "")).strip(),
                    experiments_md=str(parsed.get("experiments_md", "")).strip(),
                    takeaways_md=str(parsed.get("takeaways_md", "")).strip(),
                    citations_json=citations_out,
                    source_revision_id=doc_info.active_revision_id,
                    model_used=res.model,
                    is_manually_edited=False,
                    revision=1,
                    created_at=now,
                    updated_at=now,
                )
                self._repo.create_summary(ts, row)
            else:
                if target_sections is None or "abstract_md" in target_sections:
                    row.abstract_md = str(parsed.get("abstract_md", row.abstract_md)).strip()
                if target_sections is None or "keywords" in target_sections:
                    row.keywords_json = kw_list or row.keywords_json
                if target_sections is None or "contributions_md" in target_sections:
                    row.contributions_md = str(
                        parsed.get("contributions_md", row.contributions_md)
                    ).strip()
                if target_sections is None or "method_md" in target_sections:
                    row.method_md = str(parsed.get("method_md", row.method_md)).strip()
                if target_sections is None or "experiments_md" in target_sections:
                    row.experiments_md = str(
                        parsed.get("experiments_md", row.experiments_md)
                    ).strip()
                if target_sections is None or "takeaways_md" in target_sections:
                    row.takeaways_md = str(parsed.get("takeaways_md", row.takeaways_md)).strip()
                row.citations_json = citations_out or row.citations_json
                row.source_revision_id = doc_info.active_revision_id
                row.model_used = res.model
                if target_sections is None:
                    row.is_manually_edited = False
                row.revision += 1
                row.updated_at = now
                ts.raw.flush()

            self._tasks.project_document_status_in_tx(
                ts,
                doc_id=doc_id,
                projection=DocumentStatusProjection(summary_status="ready"),
            )

        ai_brief = str(parsed.get("ai_brief_zh", "")).strip()
        if not ai_brief and parsed.get("abstract_md"):
            ai_brief = str(parsed["abstract_md"]).strip().split("\n", 1)[0][:220]
        if ai_brief:
            self._library.set_ai_brief_zh(actor, doc_id, ai_brief)

        self._tasks.complete_task(actor, task_id=task_id, fence=fence)

    async def execute_generate_brief(
        self,
        actor: Actor,
        *,
        doc_id: UUID,
        task_id: UUID,
        fence: int,
    ) -> None:
        doc_info = self._library.get_document_file_info(actor, doc_id)
        if doc_info.active_revision_id is None:
            raise DomainError("DOCUMENT_NOT_PARSED", "Document has no active revision", 409)
        creds = self._resolve_fast_llm(actor)
        block_page = self._parsing.get_blocks(
            actor, doc_id, revision_id=doc_info.active_revision_id
        )
        context_text = self._build_block_context(block_page.items, max_chars=6000)
        res = await self._gateway.chat_complete(
            creds,
            ModelPromptRequest(
                purpose="brief",
                messages=(
                    ModelPromptMessage(
                        role="system",
                        content=(
                            "用1~2句中文概括该论文的具体方法与核心创新，禁止空泛背景介绍，"
                            "直接输出纯文本。"
                        ),
                    ),
                    ModelPromptMessage(
                        role="user",
                        content=f"标题：{doc_info.title}\n\n{context_text}",
                    ),
                ),
                temperature=0.0,
            ),
        )
        brief = res.content.strip()
        if brief:
            self._library.set_ai_brief_zh(actor, doc_id, brief)
        self._tasks.complete_task(actor, task_id=task_id, fence=fence)


class NoteService:
    """NTE-001 Markdown notes with disk reconciliation and If-Match atomic writes."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        storage: TenantStorage,
        identity_service: IdentityService,
        library_service: LibraryService,
    ) -> None:
        self._factory = session_factory
        self._storage = storage
        self._identity = identity_service
        self._library = library_service
        self._repo = NotesRepo()

    def _note_dir_rel(
        self, actor: Actor, scope_type: NoteScopeType, doc_id: UUID | None, project_id: UUID | None
    ) -> str:
        if scope_type == "document":
            if doc_id is None or project_id is not None:
                raise DomainError("INVALID_NOTE_SCOPE", "Document note requires doc_id only", 400)
            info = self._library.get_document_file_info(actor, doc_id)
            return f"papers/{info.storage_slug}/notes"
        if project_id is None or doc_id is not None:
            raise DomainError("INVALID_NOTE_SCOPE", "Project note requires project_id only", 400)
        with open_tenant_session(self._factory, actor) as ts:
            slug = self._repo.get_project_storage_slug(ts, project_id)
            if slug is None:
                raise DomainError("NOT_FOUND", "Project not found", status_code=404)
        return f"projects/{slug}/notes"

    def list_notes(
        self,
        actor: Actor,
        *,
        doc_id: UUID | None = None,
        project_id: UUID | None = None,
    ) -> NoteListResponse:
        if doc_id is not None:
            self._library.get_document_file_info(actor, doc_id)
        with open_tenant_session(self._factory, actor) as ts:
            rows = self._repo.list_notes(ts, doc_id=doc_id, project_id=project_id)
            return NoteListResponse(items=[_to_note_summary(r) for r in rows])

    def create_note(self, actor: Actor, req: NoteCreateRequest) -> NoteContentDTO:
        dir_rel = self._note_dir_rel(actor, req.scope_type, req.doc_id, req.project_id)
        note_id = new_id()
        title = req.title.strip()
        rel_path = f"{dir_rel}/{_make_note_filename(title, note_id)}"
        raw_bytes = req.body_md.encode("utf-8")
        digest = _sha256_bytes(raw_bytes)
        storage_dir = self._identity.get_user_storage_dir(actor.user_id)
        self._storage.atomic_write_bytes(storage_dir, rel_path, raw_bytes)

        now = utc_now()
        row = MarkdownNoteModel(
            id=note_id,
            user_id=actor.user_id,
            scope_type=req.scope_type,
            doc_id=req.doc_id if req.scope_type == "document" else None,
            project_id=req.project_id if req.scope_type == "project" else None,
            title=title,
            file_rel_path=rel_path,
            content_sha256=digest,
            size_bytes=len(raw_bytes),
            search_text=req.body_md[:20000],
            created_at=now,
            updated_at=now,
        )
        with open_tenant_session(self._factory, actor) as ts:
            self._repo.create_note(ts, row)
            summary = _to_note_summary(row)
        return NoteContentDTO(**summary.model_dump(), body_md=req.body_md, reconciled=False)

    def read(self, actor: Actor, note_id: UUID) -> NoteContentDTO:
        """Read note from disk source-of-truth and reconcile DB metadata if disk hash diverged."""
        storage_dir = self._identity.get_user_storage_dir(actor.user_id)
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_note(ts, note_id)
            if row is None:
                raise DomainError("NOT_FOUND", "Note not found", status_code=404)
            disk_path = self._storage.resolve_safe_path(storage_dir, row.file_rel_path)
            if not disk_path.is_file():
                raise DomainError("NOTE_FILE_MISSING", "Note file missing on disk", status_code=404)
            raw_bytes = disk_path.read_bytes()
            disk_sha = _sha256_bytes(raw_bytes)
            body_md = raw_bytes.decode("utf-8", errors="replace")
            reconciled = False
            if bytes(row.content_sha256) != disk_sha or row.size_bytes != len(raw_bytes):
                row.content_sha256 = disk_sha
                row.size_bytes = len(raw_bytes)
                row.search_text = body_md[:20000]
                row.updated_at = utc_now()
                ts.raw.flush()
                reconciled = True
            summary = _to_note_summary(row)
        return NoteContentDTO(**summary.model_dump(), body_md=body_md, reconciled=reconciled)

    def write(
        self,
        actor: Actor,
        note_id: UUID,
        req: NoteWriteRequest,
        *,
        if_match: str,
    ) -> NoteContentDTO:
        """Optimistic-locked atomic write to disk + DB update (Architecture §5.7, I8)."""
        expected_sha = _normalize_etag(if_match)
        if not expected_sha:
            raise DomainError("IF_MATCH_REQUIRED", "If-Match header is required", status_code=428)

        storage_dir = self._identity.get_user_storage_dir(actor.user_id)
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_note(ts, note_id)
            if row is None:
                raise DomainError("NOT_FOUND", "Note not found", status_code=404)
            disk_path = self._storage.resolve_safe_path(storage_dir, row.file_rel_path)
            current_bytes = disk_path.read_bytes() if disk_path.is_file() else b""
            current_sha = _sha256_bytes(current_bytes)
            current_hex = current_sha.hex()

            if current_hex != expected_sha:
                # Reconcile DB with latest disk content before reporting 409 conflict
                if bytes(row.content_sha256) != current_sha:
                    row.content_sha256 = current_sha
                    row.size_bytes = len(current_bytes)
                    row.search_text = current_bytes.decode("utf-8", errors="replace")[:20000]
                    row.updated_at = utc_now()
                    ts.raw.flush()
                raise DomainError(
                    "NOTE_CONFLICT",
                    f"Note changed on disk (current etag: {current_hex}); please reload and merge.",
                    status_code=409,
                    retryable=False,
                )

            new_bytes = req.body_md.encode("utf-8")
            new_sha = _sha256_bytes(new_bytes)
            self._storage.atomic_write_bytes(storage_dir, row.file_rel_path, new_bytes)

            row.content_sha256 = new_sha
            row.size_bytes = len(new_bytes)
            row.search_text = req.body_md[:20000]
            row.updated_at = utc_now()
            ts.raw.flush()
            summary = _to_note_summary(row)

        return NoteContentDTO(**summary.model_dump(), body_md=req.body_md, reconciled=False)

    def rename(
        self,
        actor: Actor,
        note_id: UUID,
        req: NoteRenameRequest,
        *,
        if_match: str | None = None,
    ) -> NoteSummaryDTO:
        storage_dir = self._identity.get_user_storage_dir(actor.user_id)
        new_title = req.title.strip()
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_note(ts, note_id)
            if row is None:
                raise DomainError("NOT_FOUND", "Note not found", status_code=404)
            old_path = self._storage.resolve_safe_path(storage_dir, row.file_rel_path)
            if if_match is not None:
                expected_sha = _normalize_etag(if_match)
                current_hex = (
                    _sha256_bytes(old_path.read_bytes()).hex()
                    if old_path.is_file()
                    else bytes(row.content_sha256).hex()
                )
                if expected_sha and current_hex != expected_sha:
                    raise DomainError("NOTE_CONFLICT", "Note etag mismatch", status_code=409)

            parent_rel = str(os.path.dirname(row.file_rel_path)).replace("\\", "/")
            new_rel = f"{parent_rel}/{_make_note_filename(new_title, row.id)}"
            new_path = self._storage.resolve_safe_path(storage_dir, new_rel)
            if old_path.is_file() and new_path != old_path:
                new_path.parent.mkdir(parents=True, exist_ok=True)
                os.replace(old_path, new_path)

            row.title = new_title
            row.file_rel_path = new_rel
            row.updated_at = utc_now()
            ts.raw.flush()
            return _to_note_summary(row)

    def delete(self, actor: Actor, note_id: UUID) -> None:
        storage_dir = self._identity.get_user_storage_dir(actor.user_id)
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_note(ts, note_id)
            if row is None:
                raise DomainError("NOT_FOUND", "Note not found", status_code=404)
            disk_path = self._storage.resolve_safe_path(storage_dir, row.file_rel_path)
            self._repo.delete_note(ts, row)
        disk_path.unlink(missing_ok=True)

    def export_markdown(self, actor: Actor, note_id: UUID) -> tuple[str, str]:
        dto = self.read(actor, note_id)
        fname = f"{sanitize_filename_prefix(dto.title, max_bytes=60)}.md"
        return fname, dto.body_md

    # --- Note Proposals (NTE-001 / V11②, Architecture §5.7) ---

    @staticmethod
    def _to_proposal_dto(row: NoteProposalModel) -> NoteProposalDTO:
        return NoteProposalDTO(
            id=row.id,
            turn_id=row.turn_id,
            target_note_id=row.target_note_id,
            scope_type=cast(NoteScopeType, row.scope_type),
            doc_id=row.doc_id,
            project_id=row.project_id,
            write_mode=cast(ProposalWriteMode, row.write_mode),
            proposed_title=row.proposed_title,
            draft_md=row.draft_md,
            status=cast(ProposalStatus, row.status),
            expires_at=row.expires_at,
            resolved_at=row.resolved_at,
            created_at=row.created_at,
        )

    def create_proposal(
        self,
        actor: Actor,
        *,
        turn_id: UUID,
        scope_type: NoteScopeType,
        doc_id: UUID | None,
        project_id: UUID | None,
        target_note_id: UUID | None,
        write_mode: ProposalWriteMode,
        proposed_title: str,
        draft_md: str,
    ) -> NoteProposalDTO:
        """Persist a pending note proposal with ZERO disk side effects."""
        # Validate target scope / note ownership upfront
        if target_note_id is not None:
            with open_tenant_session(self._factory, actor) as ts:
                target = self._repo.get_note(ts, target_note_id)
                if target is None:
                    raise DomainError("NOT_FOUND", "Target note not found", status_code=404)
                scope_type = cast(NoteScopeType, target.scope_type)
                doc_id = target.doc_id
                project_id = target.project_id
        else:
            self._note_dir_rel(actor, scope_type, doc_id, project_id)

        now = utc_now()
        row = NoteProposalModel(
            id=new_id(),
            user_id=actor.user_id,
            turn_id=turn_id,
            target_note_id=target_note_id,
            scope_type=scope_type,
            doc_id=doc_id if scope_type == "document" else None,
            project_id=project_id if scope_type == "project" else None,
            write_mode=write_mode,
            proposed_title=proposed_title.strip() or "AI 整理笔记",
            draft_md=draft_md,
            status="pending",
            expected_result_sha256=None,
            expires_at=now + timedelta(hours=24),
            resolved_at=None,
            created_at=now,
        )
        with open_tenant_session(self._factory, actor) as ts:
            self._repo.create_proposal(ts, row)
            return self._to_proposal_dto(row)

    def list_proposals_for_turn(self, actor: Actor, turn_id: UUID) -> list[NoteProposalDTO]:
        with open_tenant_session(self._factory, actor) as ts:
            rows = self._repo.list_proposals_for_turn(ts, turn_id)
            return [self._to_proposal_dto(r) for r in rows]

    def apply_proposal(self, actor: Actor, proposal_id: UUID) -> NoteProposalApplyResponse:
        """Idempotent confirmation write of a note proposal (Architecture §5.7)."""
        now = utc_now()
        storage_dir = self._identity.get_user_storage_dir(actor.user_id)

        with open_tenant_session(self._factory, actor) as ts:
            prop = self._repo.get_proposal_for_update(ts, proposal_id)
            if prop is None:
                raise DomainError("NOT_FOUND", "Note proposal not found", status_code=404)

            if prop.status == "rejected":
                raise DomainError("PROPOSAL_REJECTED", "该笔记提案已取消，无法写入", 409)
            if prop.status == "expired" or (prop.status == "pending" and prop.expires_at <= now):
                prop.status = "expired"
                prop.resolved_at = now
                ts.raw.flush()
                raise DomainError("PROPOSAL_EXPIRED", "该笔记提案已过期（超过 24 小时）", 410)

            # Already applied: idempotent return of target note
            if prop.status == "applied" and prop.target_note_id is not None:
                prop_dto = self._to_proposal_dto(prop)
                target_id = prop.target_note_id
                note_row = self._repo.get_note(ts, target_id)
                if note_row is None:
                    raise DomainError("NOT_FOUND", "Applied note no longer exists", 404)
                disk_path = self._storage.resolve_safe_path(storage_dir, note_row.file_rel_path)
                body = (
                    disk_path.read_text(encoding="utf-8", errors="replace")
                    if disk_path.is_file()
                    else ""
                )
                summary = _to_note_summary(note_row)
                return NoteProposalApplyResponse(
                    proposal=prop_dto,
                    note=NoteContentDTO(**summary.model_dump(), body_md=body, reconciled=False),
                )

            if prop.write_mode == "append" and prop.target_note_id is not None:
                note_row = self._repo.get_note(ts, prop.target_note_id)
                if note_row is None:
                    raise DomainError("NOT_FOUND", "Target note not found", status_code=404)
                disk_path = self._storage.resolve_safe_path(storage_dir, note_row.file_rel_path)
                current_bytes = disk_path.read_bytes() if disk_path.is_file() else b""
                current_sha = _sha256_bytes(current_bytes)

                # Replay recovery: disk already matches expected_result_sha256 -> mark applied
                if (
                    prop.expected_result_sha256 is not None
                    and bytes(prop.expected_result_sha256) == current_sha
                ):
                    prop.status = "applied"
                    prop.resolved_at = now
                    ts.raw.flush()
                    body = current_bytes.decode("utf-8", errors="replace")
                    summary = _to_note_summary(note_row)
                    return NoteProposalApplyResponse(
                        proposal=self._to_proposal_dto(prop),
                        note=NoteContentDTO(**summary.model_dump(), body_md=body, reconciled=False),
                    )

                current_text = current_bytes.decode("utf-8", errors="replace")
                sep = "\n\n" if current_text.strip() else ""
                new_body = f"{current_text.rstrip()}{sep}{prop.draft_md.strip()}\n"
                new_bytes = new_body.encode("utf-8")
                expected_sha = _sha256_bytes(new_bytes)

                prop.status = "applying"
                prop.expected_result_sha256 = expected_sha
                ts.raw.flush()

                self._storage.atomic_write_bytes(storage_dir, note_row.file_rel_path, new_bytes)
                note_row.content_sha256 = expected_sha
                note_row.size_bytes = len(new_bytes)
                note_row.search_text = new_body[:20000]
                note_row.updated_at = now
                prop.status = "applied"
                prop.resolved_at = now
                ts.raw.flush()

                summary = _to_note_summary(note_row)
                return NoteProposalApplyResponse(
                    proposal=self._to_proposal_dto(prop),
                    note=NoteContentDTO(**summary.model_dump(), body_md=new_body, reconciled=False),
                )

            # create_new mode
            dir_rel = self._note_dir_rel(
                actor,
                cast(NoteScopeType, prop.scope_type),
                prop.doc_id,
                prop.project_id,
            )
            note_id = new_id()
            title = prop.proposed_title.strip() or "AI 整理笔记"
            rel_path = f"{dir_rel}/{_make_note_filename(title, note_id)}"
            new_body = prop.draft_md.rstrip() + "\n"
            new_bytes = new_body.encode("utf-8")
            expected_sha = _sha256_bytes(new_bytes)

            prop.status = "applying"
            prop.expected_result_sha256 = expected_sha
            ts.raw.flush()

            self._storage.atomic_write_bytes(storage_dir, rel_path, new_bytes)
            note_row = MarkdownNoteModel(
                id=note_id,
                user_id=actor.user_id,
                scope_type=prop.scope_type,
                doc_id=prop.doc_id if prop.scope_type == "document" else None,
                project_id=prop.project_id if prop.scope_type == "project" else None,
                title=title,
                file_rel_path=rel_path,
                content_sha256=expected_sha,
                size_bytes=len(new_bytes),
                search_text=new_body[:20000],
                created_at=now,
                updated_at=now,
            )
            self._repo.create_note(ts, note_row)
            prop.target_note_id = note_id
            prop.status = "applied"
            prop.resolved_at = now
            ts.raw.flush()

            summary = _to_note_summary(note_row)
            return NoteProposalApplyResponse(
                proposal=self._to_proposal_dto(prop),
                note=NoteContentDTO(**summary.model_dump(), body_md=new_body, reconciled=False),
            )

    def reject_proposal(self, actor: Actor, proposal_id: UUID) -> NoteProposalDTO:
        """Reject a pending note proposal with ZERO disk side effects."""
        now = utc_now()
        with open_tenant_session(self._factory, actor) as ts:
            prop = self._repo.get_proposal_for_update(ts, proposal_id)
            if prop is None:
                raise DomainError("NOT_FOUND", "Note proposal not found", status_code=404)
            if prop.status == "applied":
                raise DomainError("PROPOSAL_ALREADY_APPLIED", "该笔记提案已写入，无法取消", 409)
            prop.status = "rejected"
            prop.resolved_at = now
            ts.raw.flush()
            return self._to_proposal_dto(prop)
