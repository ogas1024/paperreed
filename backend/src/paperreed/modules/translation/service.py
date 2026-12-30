from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import cast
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
from paperreed.modules.anchoring.service import AnchoringService
from paperreed.modules.identity.service import IdentityService
from paperreed.modules.library.service import LibraryService
from paperreed.modules.parsing.schemas import BlockListResponse, DocumentBlockDTO
from paperreed.modules.parsing.service import ParsingService
from paperreed.modules.tasks.schemas import DocumentStatusProjection
from paperreed.modules.tasks.service import TaskService
from paperreed.modules.translation.export import (
    render_bilingual_markdown,
    render_offline_html,
    render_zh_markdown,
)
from paperreed.modules.translation.models import TranslatedBlockModel, TranslationArtifactModel
from paperreed.modules.translation.repo import TranslationRepo
from paperreed.modules.translation.schemas import (
    SelectionTranslationDTO,
    TranslatedBlockDTO,
    TranslatedBlockStatus,
    TranslationArtifactDTO,
    TranslationExportFormat,
    TranslationStartRequest,
    TranslationStartResponse,
    TranslationStatus,
)
from paperreed.modules.translation.translator import (
    TRANSLATABLE_BLOCK_TYPES,
    build_batch_translation_messages,
    parse_batch_translation_json,
    protect_placeholders,
    restore_and_verify,
)

BATCH_SIZE = 20


def _source_sha256(text_en: str) -> bytes:
    return hashlib.sha256(text_en.encode("utf-8")).digest()


def _profile_hash(glossary: dict[str, str], style_instructions: str | None) -> str:
    payload = json.dumps(
        {"glossary": dict(sorted(glossary.items())), "style": (style_instructions or "").strip()},
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


class TranslationService:
    """Full-text academic translation, selection translation, revision reuse, and exports."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        storage: TenantStorage,
        identity_service: IdentityService,
        library_service: LibraryService,
        parsing_service: ParsingService,
        anchoring_service: AnchoringService,
        task_service: TaskService,
        model_gateway: ModelGatewayProtocol,
    ) -> None:
        self._factory = session_factory
        self._storage = storage
        self._identity = identity_service
        self._library = library_service
        self._parsing = parsing_service
        self._anchoring = anchoring_service
        self._tasks = task_service
        self._gateway = model_gateway
        self._repo = TranslationRepo()

    def _resolve_llm_creds(self, actor: Actor) -> GatewayCredentials:
        for slot in ("fast_llm", "reasoning_llm"):
            try:
                return self._identity.resolve_gateway_credentials(actor, slot)
            except DomainError:
                continue
        raise DomainError(
            "MODEL_NOT_CONFIGURED",
            "未配置可用的快档/强档大语言模型，请先在模型设置中配置后再发起翻译。",
            status_code=503,
            retryable=False,
        )

    def start(
        self,
        actor: Actor,
        doc_id: UUID,
        req: TranslationStartRequest,
    ) -> TranslationStartResponse:
        info = self._library.get_document_file_info(actor, doc_id)
        if info.active_revision_id is None:
            raise DomainError(
                "DOCUMENT_NOT_PARSED",
                "文献尚未完成解析，请等待解析完成后再发起全文翻译。",
                status_code=409,
                retryable=True,
            )
        # Verify LLM is configured before queuing so offline mode gives immediate clear feedback
        self._resolve_llm_creds(actor)

        rev_id = info.active_revision_id
        blocks = self._parsing.get_blocks_for_revision(actor, rev_id)
        translatable = [
            b for b in blocks if b.block_type in TRANSLATABLE_BLOCK_TYPES and b.text_en.strip()
        ]
        phash = _profile_hash(req.glossary, req.style_instructions)
        now = utc_now()

        with open_tenant_session(self._factory, actor) as ts:
            art = self._repo.get_artifact_by_doc(ts, doc_id)
            if art is None:
                art = TranslationArtifactModel(
                    id=new_id(),
                    user_id=actor.user_id,
                    doc_id=doc_id,
                    revision_id=rev_id,
                    profile_hash=phash,
                    glossary_json=dict(req.glossary),
                    style_instructions=req.style_instructions,
                    status="running",
                    total_blocks=len(translatable),
                    done_blocks=0,
                    failed_blocks=0,
                    updated_at=now,
                )
                self._repo.save_artifact(ts, art)
            else:
                if req.force or art.profile_hash != phash:
                    self._repo.clear_blocks(ts, art.id)
                    art.done_blocks = 0
                    art.failed_blocks = 0
                art.revision_id = rev_id
                art.profile_hash = phash
                art.glossary_json = dict(req.glossary)
                art.style_instructions = req.style_instructions
                art.total_blocks = len(translatable)
                art.status = "running"
                art.updated_at = now
                ts.raw.flush()
            artifact_id = art.id

            task = self._tasks.enqueue_in_tx(
                ts,
                kind="translate_full",
                doc_id=doc_id,
                target_json={
                    "artifact_id": str(artifact_id),
                    "revision_id": str(rev_id),
                    "profile_hash": phash,
                },
                dedupe_key=f"translate:{doc_id}:{rev_id}:{phash}:{new_id()}",
                priority=50,
                max_attempts=2,
                projection=DocumentStatusProjection(translation_status="running"),
            )
        return TranslationStartResponse(
            task_id=task.id,
            artifact_id=artifact_id,
            revision_id=rev_id,
            status="running",
        )

    def get_artifact(self, actor: Actor, doc_id: UUID) -> TranslationArtifactDTO:
        info = self._library.get_document_file_info(actor, doc_id)
        with open_tenant_session(self._factory, actor) as ts:
            art = self._repo.get_artifact_by_doc(ts, doc_id)
            if art is None:
                return TranslationArtifactDTO(doc_id=doc_id, exists=False)
            rows = self._repo.list_blocks(ts, art.id)

        block_dtos = [
            TranslatedBlockDTO(
                block_id=r.block_id,
                text_zh=r.text_zh,
                status=cast(TranslatedBlockStatus, r.status),
                flags=[str(f) for f in (r.flags_json or [])],
            )
            for r in rows
        ]
        flagged_count = sum(1 for b in block_dtos if b.status == "flagged")
        stale = bool(
            info.active_revision_id is not None and art.revision_id != info.active_revision_id
        )
        return TranslationArtifactDTO(
            doc_id=doc_id,
            exists=True,
            artifact_id=art.id,
            revision_id=art.revision_id,
            profile_hash=art.profile_hash,
            glossary={str(k): str(v) for k, v in (art.glossary_json or {}).items()},
            style_instructions=art.style_instructions,
            model_used=art.model_used,
            status=cast(TranslationStatus, art.status),
            total_blocks=art.total_blocks,
            done_blocks=art.done_blocks,
            failed_blocks=art.failed_blocks,
            flagged_blocks=flagged_count,
            stale=stale or art.status == "stale",
            blocks=block_dtos,
            updated_at=art.updated_at,
        )

    def overlay_blocks(
        self, actor: Actor, doc_id: UUID, resp: BlockListResponse
    ) -> BlockListResponse:
        """Overlay active translation text/status onto BlockListResponse items."""
        if not resp.items or resp.revision_id is None:
            return resp
        with open_tenant_session(self._factory, actor) as ts:
            art = self._repo.get_artifact_by_doc(ts, doc_id)
            if art is None:
                return resp
            rows = self._repo.list_blocks(ts, art.id)
        by_block = {r.block_id: r for r in rows}
        enriched: list[DocumentBlockDTO] = []
        for item in resp.items:
            tb = by_block.get(item.id)
            if tb is not None:
                enriched.append(
                    item.model_copy(
                        update={
                            "text_zh": tb.text_zh,
                            "translation_status": cast(TranslatedBlockStatus, tb.status),
                            "translation_flags": [str(f) for f in (tb.flags_json or [])],
                        }
                    )
                )
            else:
                enriched.append(item)
        return resp.model_copy(update={"items": enriched})

    async def execute_translate_full(
        self,
        actor: Actor,
        *,
        doc_id: UUID,
        artifact_id: UUID,
        revision_id: UUID,
        task_id: UUID,
        fence: int,
    ) -> None:
        creds = self._resolve_llm_creds(actor)
        doc_info = self._library.get_document_file_info(actor, doc_id)
        blocks = self._parsing.get_blocks_for_revision(actor, revision_id)
        translatable = [
            b for b in blocks if b.block_type in TRANSLATABLE_BLOCK_TYPES and b.text_en.strip()
        ]

        with open_tenant_session(self._factory, actor) as ts:
            art = self._repo.get_artifact(ts, artifact_id)
            if art is None:
                raise DomainError("NOT_FOUND", "Translation artifact not found", status_code=404)
            glossary = {str(k): str(v) for k, v in (art.glossary_json or {}).items()}
            style_instructions = art.style_instructions
            existing_rows = self._repo.list_blocks(ts, artifact_id)

        # Resume support: reuse already-succeeded/flagged blocks whose source_sha256 matches
        already_done: dict[UUID, TranslatedBlockModel] = {}
        for row in existing_rows:
            if row.status in ("ok", "flagged") and row.text_zh:
                already_done[row.block_id] = row

        pending: list[DocumentBlockDTO] = []
        for b in translatable:
            prev = already_done.get(b.id)
            if prev is not None and bytes(prev.source_sha256) == _source_sha256(b.text_en):
                continue
            pending.append(b)

        total = len(translatable)
        model_used = creds.model_name

        # Process in batches of BATCH_SIZE (~20 blocks)
        for offset in range(0, len(pending), BATCH_SIZE):
            batch = pending[offset : offset + BATCH_SIZE]
            protected_map = {b.id: protect_placeholders(b.text_en) for b in batch}
            batch_items = [(str(b.id), b.block_type, protected_map[b.id].masked) for b in batch]
            sys_prompt, usr_prompt = build_batch_translation_messages(
                batch_items, glossary=glossary, style_instructions=style_instructions
            )
            parsed_map: dict[str, str] = {}
            try:
                res = await self._gateway.chat_complete(
                    creds,
                    ModelPromptRequest(
                        purpose="translation",
                        messages=(
                            ModelPromptMessage(role="system", content=sys_prompt),
                            ModelPromptMessage(role="user", content=usr_prompt),
                        ),
                        temperature=0.0,
                    ),
                )
                model_used = res.model or creds.model_name
                parsed_map = parse_batch_translation_json(res.content)
            except DomainError:
                parsed_map = {}

            with open_tenant_session(self._factory, actor) as ts:
                for b in batch:
                    raw_zh = parsed_map.get(str(b.id))
                    sha = _source_sha256(b.text_en)
                    if not raw_zh:
                        self._repo.upsert_block(
                            ts,
                            TranslatedBlockModel(
                                user_id=actor.user_id,
                                artifact_id=artifact_id,
                                block_id=b.id,
                                source_sha256=sha,
                                text_zh=None,
                                status="failed",
                                flags_json=["translation_missing"],
                            ),
                        )
                    else:
                        restored, flags = restore_and_verify(b.text_en, raw_zh, protected_map[b.id])
                        blk_status = "flagged" if flags else "ok"
                        self._repo.upsert_block(
                            ts,
                            TranslatedBlockModel(
                                user_id=actor.user_id,
                                artifact_id=artifact_id,
                                block_id=b.id,
                                source_sha256=sha,
                                text_zh=restored,
                                status=blk_status,
                                flags_json=flags,
                            ),
                        )

            pct = min(95, int(((offset + len(batch)) / max(1, len(pending))) * 95))
            self._tasks.update_checkpoint(
                actor,
                task_id=task_id,
                fence=fence,
                patch={"done_offset": offset + len(batch), "progress_pct": pct},
            )

        # Finalize counts, persist disk artifacts, and update status
        with open_tenant_session(self._factory, actor) as ts:
            all_rows = self._repo.list_blocks(ts, artifact_id)
            done_cnt = sum(1 for r in all_rows if r.status in ("ok", "flagged"))
            fail_cnt = sum(1 for r in all_rows if r.status == "failed")
            if total == 0 or (done_cnt >= total and fail_cnt == 0):
                final_status: TranslationStatus = "ready"
            elif done_cnt > 0:
                final_status = "partial"
            else:
                final_status = "failed"

            translated_map = {
                r.block_id: TranslatedBlockDTO(
                    block_id=r.block_id,
                    text_zh=r.text_zh,
                    status=cast(TranslatedBlockStatus, r.status),
                    flags=[str(f) for f in (r.flags_json or [])],
                )
                for r in all_rows
            }

            zh_md = render_zh_markdown(
                doc_title=doc_info.title, blocks=blocks, translated_map=translated_map
            )
            bilingual_md = render_bilingual_markdown(
                doc_title=doc_info.title, blocks=blocks, translated_map=translated_map
            )
            region_paths = self._collect_region_image_paths(actor, doc_info.storage_slug, blocks)
            zh_html = render_offline_html(
                doc_title=doc_info.title,
                blocks=blocks,
                translated_map=translated_map,
                region_image_paths=region_paths,
            )

            storage_dir = self._identity.get_user_storage_dir(actor.user_id)
            zh_rel = f"papers/{doc_info.storage_slug}/translation/zh.md"
            bi_rel = f"papers/{doc_info.storage_slug}/translation/bilingual.md"
            html_rel = f"papers/{doc_info.storage_slug}/translation/zh.html"
            self._storage.atomic_write_bytes(storage_dir, zh_rel, zh_md.encode("utf-8"))
            self._storage.atomic_write_bytes(storage_dir, bi_rel, bilingual_md.encode("utf-8"))
            self._storage.atomic_write_bytes(storage_dir, html_rel, zh_html.encode("utf-8"))

            art = self._repo.get_artifact(ts, artifact_id)
            if art is not None:
                art.status = final_status
                art.model_used = model_used
                art.total_blocks = total
                art.done_blocks = done_cnt
                art.failed_blocks = fail_cnt
                art.zh_md_rel_path = zh_rel
                art.bilingual_md_rel_path = bi_rel
                art.html_rel_path = html_rel
                art.updated_at = utc_now()
                ts.raw.flush()

        self._tasks.complete_task(
            actor,
            task_id=task_id,
            fence=fence,
            projection=DocumentStatusProjection(translation_status=final_status),
        )

    def _collect_region_image_paths(
        self, actor: Actor, storage_slug: str, blocks: list[DocumentBlockDTO]
    ) -> dict[UUID, Path]:
        storage_dir = self._identity.get_user_storage_dir(actor.user_id)
        paths: dict[UUID, Path] = {}
        for b in blocks:
            rel = f"papers/{storage_slug}/assets/{b.revision_id}/regions/{b.id}.webp"
            candidate = self._storage.resolve_safe_path(storage_dir, rel)
            if candidate.is_file():
                paths[b.id] = candidate
        return paths

    def on_revision_published(self, actor: Actor, doc_id: UUID, new_revision_id: UUID) -> None:
        """Reuse matching translated_blocks by source_sha256 on revision switch; never auto-run."""
        new_blocks = self._parsing.get_blocks_for_revision(actor, new_revision_id)
        translatable = [
            b for b in new_blocks if b.block_type in TRANSLATABLE_BLOCK_TYPES and b.text_en.strip()
        ]
        with open_tenant_session(self._factory, actor) as ts:
            art = self._repo.get_artifact_by_doc(ts, doc_id)
            if art is None or art.revision_id == new_revision_id:
                return
            old_rows = self._repo.list_blocks(ts, art.id)
            by_sha: dict[bytes, TranslatedBlockModel] = {}
            for r in old_rows:
                if r.status in ("ok", "flagged") and r.text_zh:
                    by_sha[bytes(r.source_sha256)] = r

            self._repo.clear_blocks(ts, art.id)
            reused = 0
            for b in translatable:
                sha = _source_sha256(b.text_en)
                old = by_sha.get(sha)
                if old is not None:
                    self._repo.upsert_block(
                        ts,
                        TranslatedBlockModel(
                            user_id=actor.user_id,
                            artifact_id=art.id,
                            block_id=b.id,
                            source_sha256=sha,
                            text_zh=old.text_zh,
                            status=old.status,
                            flags_json=list(old.flags_json or []),
                        ),
                    )
                    reused += 1

            art.revision_id = new_revision_id
            art.total_blocks = len(translatable)
            art.done_blocks = reused
            art.failed_blocks = 0
            art.status = (
                "ready" if (reused == len(translatable) and len(translatable) > 0) else "stale"
            )
            art.updated_at = utc_now()
            ts.raw.flush()
            self._tasks.project_document_status_in_tx(
                ts,
                doc_id=doc_id,
                projection=DocumentStatusProjection(translation_status=art.status),
            )

    def export_translation(
        self, actor: Actor, doc_id: UUID, fmt: TranslationExportFormat
    ) -> tuple[str, str, str]:
        """Return (filename, media_type, content) for md | bilingual | html."""
        doc_info = self._library.get_document_file_info(actor, doc_id)
        art_dto = self.get_artifact(actor, doc_id)
        if not art_dto.exists or art_dto.revision_id is None:
            raise DomainError(
                "TRANSLATION_NOT_FOUND",
                "该文献尚未生成全文译文，请先发起全文翻译。",
                status_code=404,
            )
        blocks = self._parsing.get_blocks_for_revision(actor, art_dto.revision_id)
        translated_map = {b.block_id: b for b in art_dto.blocks}
        slug = sanitize_filename_prefix(doc_info.title, max_bytes=64)

        if fmt == "md":
            content = render_zh_markdown(
                doc_title=doc_info.title, blocks=blocks, translated_map=translated_map
            )
            return f"{slug}-zh.md", "text/markdown; charset=utf-8", content
        if fmt == "bilingual":
            content = render_bilingual_markdown(
                doc_title=doc_info.title, blocks=blocks, translated_map=translated_map
            )
            return f"{slug}-bilingual.md", "text/markdown; charset=utf-8", content
        region_paths = self._collect_region_image_paths(actor, doc_info.storage_slug, blocks)
        content = render_offline_html(
            doc_title=doc_info.title,
            blocks=blocks,
            translated_map=translated_map,
            region_image_paths=region_paths,
        )
        return f"{slug}-zh.html", "text/html; charset=utf-8", content

    async def translate_selection(self, actor: Actor, anchor_id: UUID) -> SelectionTranslationDTO:
        anchors = self._anchoring.get_anchors_by_ids(actor, [anchor_id])
        if not anchors:
            raise DomainError("NOT_FOUND", "Anchor not found", status_code=404)
        anchor = anchors[0]
        source_en = anchor.text_quote.strip()
        if not source_en:
            raise DomainError("EMPTY_SELECTION", "选区不包含可翻译的英文文本。", status_code=400)
        creds = self._resolve_llm_creds(actor)
        protected = protect_placeholders(source_en)
        sys_prompt = (
            "你是严谨的学术论文翻译助手。请将用户提供的英文片段准确翻译为中文，"
            "严格保留 __PH_N__ 占位符、数字及限定语气，只输出译文正文。"
        )
        res = await self._gateway.chat_complete(
            creds,
            ModelPromptRequest(
                purpose="selection_translation",
                messages=(
                    ModelPromptMessage(role="system", content=sys_prompt),
                    ModelPromptMessage(role="user", content=protected.masked),
                ),
                temperature=0.0,
            ),
        )
        restored, flags = restore_and_verify(source_en, res.content.strip(), protected)
        return SelectionTranslationDTO(
            anchor_id=anchor.id,
            doc_id=anchor.doc_id,
            text_en=source_en,
            text_zh=restored,
            model_used=res.model or creds.model_name,
            flags=flags,
        )
