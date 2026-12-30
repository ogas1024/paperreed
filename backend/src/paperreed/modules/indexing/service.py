from __future__ import annotations

from collections import defaultdict
from typing import Literal, cast
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from paperreed.core.db import Actor, open_tenant_session
from paperreed.core.model_gateway import GatewayCredentials, ModelGatewayProtocol
from paperreed.core.storage import DomainError, new_id, utc_now
from paperreed.modules.identity.service import IdentityService
from paperreed.modules.indexing.bm25_cache import (
    CachedChunkSet,
    LexicalCache,
    build_cached_chunk_set,
)
from paperreed.modules.indexing.chunker import ChunkSpec, build_chunks_from_blocks
from paperreed.modules.indexing.models import ChunkBlockModel, ChunkModel, ChunkSetModel
from paperreed.modules.indexing.repo import IndexingRepo
from paperreed.modules.indexing.schemas import (
    ChunkBlockMappingRecord,
    ChunkDetailRecord,
    ChunkSetDTO,
    RebuildVectorsResponse,
    ReindexResponse,
)
from paperreed.modules.library.service import LibraryService
from paperreed.modules.parsing.service import ParsingService
from paperreed.modules.tasks.schemas import DocumentStatusProjection
from paperreed.modules.tasks.service import TaskService

_EMBED_BATCH_SIZE = 32


def _to_chunk_set_dto(row: ChunkSetModel) -> ChunkSetDTO:
    return ChunkSetDTO(
        id=row.id,
        doc_id=row.doc_id,
        revision_id=row.revision_id,
        config_hash=row.config_hash,
        config=dict(row.config_json or {}),
        tokenizer_id=row.tokenizer_id,
        analyzer_version=row.analyzer_version,
        is_online=row.is_online,
        status=cast(Literal["building", "ready", "failed"], row.status),
        chunk_count=row.chunk_count,
        created_at=row.created_at,
    )


class IndexService:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        identity_service: IdentityService,
        library_service: LibraryService,
        parsing_service: ParsingService,
        task_service: TaskService,
        model_gateway: ModelGatewayProtocol,
        lexical_cache: LexicalCache | None = None,
    ) -> None:
        self._factory = session_factory
        self._identity = identity_service
        self._library = library_service
        self._parsing = parsing_service
        self._tasks = task_service
        self._gateway = model_gateway
        self._repo = IndexingRepo()
        self.lexical_cache = lexical_cache or LexicalCache()

    # --- Synchronous / Service APIs (shared by Worker, Web, and EXP-001 CLI) ---

    def build(
        self,
        actor: Actor,
        *,
        revision_id: UUID,
        spec: ChunkSpec | None = None,
        is_online: bool = False,
    ) -> ChunkSetDTO:
        """Build an immutable chunk_set + chunks + chunk_blocks for a revision (idempotent)."""
        cfg = spec or ChunkSpec()
        cfg_hash = cfg.config_hash()
        rev = self._parsing.get_revision_info(actor, revision_id)

        with open_tenant_session(self._factory, actor) as ts:
            existing = self._repo.get_chunk_set_by_config(
                ts, revision_id=revision_id, config_hash=cfg_hash
            )
            if existing is not None and existing.status == "ready":
                if is_online and not existing.is_online:
                    self._repo.clear_online_flag(ts, revision_id=revision_id)
                    existing.is_online = True
                    ts.raw.flush()
                return _to_chunk_set_dto(existing)

        blocks = self._parsing.get_blocks_for_revision(actor, revision_id)
        built_chunks = build_chunks_from_blocks(blocks, cfg)
        now = utc_now()
        chunk_set_id = new_id()

        with open_tenant_session(self._factory, actor) as ts:
            existing = self._repo.get_chunk_set_by_config(
                ts, revision_id=revision_id, config_hash=cfg_hash
            )
            if existing is not None and existing.status == "ready":
                if is_online and not existing.is_online:
                    self._repo.clear_online_flag(ts, revision_id=revision_id)
                    existing.is_online = True
                    ts.raw.flush()
                return _to_chunk_set_dto(existing)

            if is_online:
                self._repo.clear_online_flag(ts, revision_id=revision_id)

            cs_row = self._repo.create_chunk_set(
                ts,
                ChunkSetModel(
                    id=chunk_set_id,
                    user_id=actor.user_id,
                    doc_id=rev.doc_id,
                    revision_id=revision_id,
                    config_hash=cfg_hash,
                    config_json=cfg.to_config_dict(),
                    tokenizer_id=cfg.tokenizer_id,
                    analyzer_version=cfg.analyzer_version,
                    is_online=is_online,
                    status="building",
                    chunk_count=0,
                    created_at=now,
                ),
            )

            chunk_rows: list[ChunkModel] = []
            mapping_rows: list[ChunkBlockModel] = []
            for bc in built_chunks:
                cid = new_id()
                chunk_rows.append(
                    ChunkModel(
                        id=cid,
                        user_id=actor.user_id,
                        doc_id=rev.doc_id,
                        chunk_set_id=chunk_set_id,
                        ordinal=bc.ordinal,
                        page_start=bc.page_start,
                        page_end=bc.page_end,
                        section_path=bc.section_path,
                        content=bc.content,
                        token_count=bc.token_count,
                        content_sha256=bc.content_sha256,
                        lex_terms=bc.lex_terms,
                        lex_len=bc.lex_len,
                    )
                )
                for seq_idx, span in enumerate(bc.spans):
                    mapping_rows.append(
                        ChunkBlockModel(
                            user_id=actor.user_id,
                            chunk_id=cid,
                            seq=seq_idx,
                            block_id=span.block_id,
                            block_char_start=span.block_char_start,
                            block_char_end=span.block_char_end,
                        )
                    )

            self._repo.insert_chunks(ts, chunk_rows)
            self._repo.insert_chunk_blocks(ts, mapping_rows)
            cs_row.status = "ready"
            cs_row.chunk_count = len(chunk_rows)
            ts.raw.flush()
            return _to_chunk_set_dto(cs_row)

    async def embed(
        self, actor: Actor, *, chunk_set_id: UUID, space_id: UUID | None = None
    ) -> tuple[UUID, int]:
        """Compute & persist normalized embeddings for all chunks in chunk_set_id.

        Returns (effective_space_id, embedded_chunk_count).
        """
        creds = self._identity.resolve_credentials(actor, "embedding")
        gw_creds = GatewayCredentials(
            slot=creds.slot,
            base_url=creds.base_url,
            model_name=creds.model_name,
            api_key=creds.api_key,
            extra_params=dict(creds.extra_params),
        )

        with open_tenant_session(self._factory, actor) as ts:
            cs = self._repo.get_chunk_set_by_id(ts, chunk_set_id)
            if cs is None:
                raise DomainError("NOT_FOUND", "ChunkSet not found", status_code=404)
            chunks = self._repo.list_chunks_for_set(ts, chunk_set_id)

        if not chunks:
            active_space = self._identity.get_active_embedding_space(actor)
            if active_space is not None:
                return active_space.id, 0
            ensured = self._identity.ensure_embedding_space(actor, creds=creds, observed_dim=1536)
            return ensured.id, 0

        all_pairs: list[tuple[UUID, list[float]]] = []
        observed_dim: int | None = None
        for i in range(0, len(chunks), _EMBED_BATCH_SIZE):
            batch = chunks[i : i + _EMBED_BATCH_SIZE]
            texts = [c.content for c in batch]
            vecs = await self._gateway.embed(gw_creds, texts)
            for chunk_row, vec in zip(batch, vecs, strict=True):
                if observed_dim is None:
                    observed_dim = len(vec)
                elif len(vec) != observed_dim:
                    raise DomainError("EMBEDDING_DIM_MISMATCH", "Inconsistent embedding dims")
                all_pairs.append((chunk_row.id, vec))

        assert observed_dim is not None
        space = self._identity.ensure_embedding_space(actor, creds=creds, observed_dim=observed_dim)
        eff_space_id = space_id or space.id
        if space_id is not None and space_id != space.id:
            eff_space_id = space.id

        now = utc_now()
        with open_tenant_session(self._factory, actor) as ts:
            written = self._repo.upsert_embeddings(
                ts, space_id=eff_space_id, dim=observed_dim, items=all_pairs, now=now
            )
        return eff_space_id, written

    # --- Worker Task Handlers ---

    def execute_build_chunks(
        self,
        actor: Actor,
        *,
        doc_id: UUID,
        revision_id: UUID,
        is_online: bool,
        auto_publish: bool,
        wait_for_embed: bool,
        task_id: UUID,
        fence: int,
    ) -> UUID | None:
        with open_tenant_session(self._factory, actor) as ts:
            if not self._tasks.check_fence_in_tx(ts, task_id=task_id, fence=fence):
                return None
            if is_online:
                self._tasks.project_document_status_in_tx(
                    ts,
                    doc_id=doc_id,
                    projection=DocumentStatusProjection(bm25_status="running"),
                )

        cs = self.build(actor, revision_id=revision_id, spec=ChunkSpec(), is_online=is_online)
        has_embedding = self._identity.has_model_configured(actor, "embedding")

        with open_tenant_session(self._factory, actor) as ts:
            if not self._tasks.check_fence_in_tx(ts, task_id=task_id, fence=fence):
                return None
            if auto_publish:
                if wait_for_embed and has_embedding:
                    self._tasks.enqueue_in_tx(
                        ts,
                        kind="embed_chunks",
                        doc_id=doc_id,
                        target_json={
                            "chunk_set_id": str(cs.id),
                            "revision_id": str(revision_id),
                            "publish_after": True,
                        },
                        dedupe_key=f"embed_chunks:{doc_id}:{cs.id}",
                        priority=53,
                        parent_task_id=task_id,
                        projection=DocumentStatusProjection(vector_status="pending"),
                    )
                else:
                    self._tasks.enqueue_in_tx(
                        ts,
                        kind="publish_revision",
                        doc_id=doc_id,
                        target_json={"revision_id": str(revision_id), "bm25_ready": True},
                        dedupe_key=f"publish_revision:{doc_id}:{revision_id}",
                        priority=15,
                        parent_task_id=task_id,
                    )
                    if has_embedding:
                        self._tasks.enqueue_in_tx(
                            ts,
                            kind="embed_chunks",
                            doc_id=doc_id,
                            target_json={
                                "chunk_set_id": str(cs.id),
                                "revision_id": str(revision_id),
                                "publish_after": False,
                            },
                            dedupe_key=f"embed_chunks:{doc_id}:{cs.id}",
                            priority=30,
                            parent_task_id=task_id,
                            projection=DocumentStatusProjection(vector_status="pending"),
                        )

        self._tasks.complete_task(actor, task_id=task_id, fence=fence)
        return cs.id

    async def execute_embed_chunks(
        self,
        actor: Actor,
        *,
        doc_id: UUID,
        chunk_set_id: UUID,
        revision_id: UUID | None,
        publish_after: bool,
        task_id: UUID,
        fence: int,
    ) -> int:
        with open_tenant_session(self._factory, actor) as ts:
            if not self._tasks.check_fence_in_tx(ts, task_id=task_id, fence=fence):
                return 0
            self._tasks.project_document_status_in_tx(
                ts,
                doc_id=doc_id,
                projection=DocumentStatusProjection(vector_status="running"),
            )

        try:
            _space_id, count = await self.embed(actor, chunk_set_id=chunk_set_id)
        except DomainError as exc:
            blocked = exc.code in ("MODEL_NOT_CONFIGURED", "TEMPLATE_UNAVAILABLE")
            # Per Architecture §5.2: embedding failure must NOT block L1 revision publish
            if publish_after and revision_id is not None:
                with open_tenant_session(self._factory, actor) as ts:
                    self._tasks.enqueue_in_tx(
                        ts,
                        kind="publish_revision",
                        doc_id=doc_id,
                        target_json={
                            "revision_id": str(revision_id),
                            "bm25_ready": True,
                            "vector_status": "failed",
                        },
                        dedupe_key=f"publish_revision:{doc_id}:{revision_id}",
                        priority=55,
                        parent_task_id=task_id,
                    )
            self._tasks.fail_task(
                actor,
                task_id=task_id,
                fence=fence,
                error_code=exc.code,
                error_safe_msg=exc.message,
                retryable=exc.retryable and not blocked,
                blocked=blocked,
                projection=DocumentStatusProjection(
                    vector_status="idle" if blocked else "failed",
                    status_detail_patch={"vector_error": exc.code},
                ),
            )
            return 0

        with open_tenant_session(self._factory, actor) as ts:
            if not self._tasks.check_fence_in_tx(ts, task_id=task_id, fence=fence):
                return 0
            if publish_after and revision_id is not None:
                self._tasks.enqueue_in_tx(
                    ts,
                    kind="publish_revision",
                    doc_id=doc_id,
                    target_json={
                        "revision_id": str(revision_id),
                        "bm25_ready": True,
                        "vector_status": "ready",
                    },
                    dedupe_key=f"publish_revision:{doc_id}:{revision_id}",
                    priority=55,
                    parent_task_id=task_id,
                )

        self._tasks.complete_task(
            actor,
            task_id=task_id,
            fence=fence,
            projection=DocumentStatusProjection(
                vector_status="ready",
                status_detail_patch={"vector_error": None},
            ),
        )
        return count

    # --- User-facing Reindex / Vector Rebuild APIs (V03) ---

    def request_reindex_document(
        self,
        actor: Actor,
        doc_id: UUID,
        *,
        rebuild_chunks: bool = False,
        rebuild_vectors: bool = True,
    ) -> ReindexResponse:
        info = self._library.get_document_file_info(actor, doc_id)
        if info.active_revision_id is None:
            raise DomainError(
                "REVISION_NOT_READY",
                "Document has no active parse revision yet",
                status_code=409,
            )
        if (
            rebuild_vectors
            and not rebuild_chunks
            and not self._identity.has_model_configured(actor, "embedding")
        ):
            return ReindexResponse(
                doc_id=doc_id,
                enqueued_task_ids=[],
                status="model_not_configured",
            )

        online_cs = self.get_online_chunk_set(actor, info.active_revision_id)
        task_ids: list[UUID] = []
        intent = new_id()

        with open_tenant_session(self._factory, actor) as ts:
            if rebuild_chunks or online_cs is None:
                t = self._tasks.enqueue_in_tx(
                    ts,
                    kind="build_chunks",
                    doc_id=doc_id,
                    target_json={
                        "revision_id": str(info.active_revision_id),
                        "is_online": True,
                        "auto_publish": True,
                        "wait_for_embed": False,
                    },
                    dedupe_key=f"build_chunks:{doc_id}:{info.active_revision_id}:{intent}",
                    priority=20,
                    projection=DocumentStatusProjection(bm25_status="pending"),
                )
                task_ids.append(t.id)
            elif rebuild_vectors:
                t = self._tasks.enqueue_in_tx(
                    ts,
                    kind="embed_chunks",
                    doc_id=doc_id,
                    target_json={
                        "chunk_set_id": str(online_cs.id),
                        "revision_id": str(info.active_revision_id),
                        "publish_after": False,
                    },
                    dedupe_key=f"embed_chunks:{doc_id}:{online_cs.id}:{intent}",
                    priority=25,
                    projection=DocumentStatusProjection(vector_status="pending"),
                )
                task_ids.append(t.id)

        return ReindexResponse(
            doc_id=doc_id,
            enqueued_task_ids=task_ids,
            status="enqueued" if task_ids else "already_ready",
        )

    def request_rebuild_vectors(
        self, actor: Actor, *, doc_ids: list[UUID] | None = None
    ) -> RebuildVectorsResponse:
        if not self._identity.has_model_configured(actor, "embedding"):
            raise DomainError(
                "MODEL_NOT_CONFIGURED",
                "Embedding model is not configured or enabled",
                status_code=400,
            )
        docs = (
            self._library.get_documents_by_ids(actor, doc_ids)
            if doc_ids is not None
            else self._library.list_all_active_documents(actor)
        )
        enqueued_docs: list[UUID] = []
        enqueued_tasks: list[UUID] = []
        for doc in docs:
            if doc.active_revision_id is None:
                continue
            res = self.request_reindex_document(
                actor, doc.id, rebuild_chunks=False, rebuild_vectors=True
            )
            if res.enqueued_task_ids:
                enqueued_docs.append(doc.id)
                enqueued_tasks.extend(res.enqueued_task_ids)
        return RebuildVectorsResponse(
            enqueued_doc_ids=enqueued_docs,
            enqueued_task_ids=enqueued_tasks,
        )

    # --- Cross-module read helpers for Retrieval / Chat / Evaluation ---

    def get_online_chunk_set(self, actor: Actor, revision_id: UUID) -> ChunkSetDTO | None:
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_online_chunk_set(ts, revision_id=revision_id)
            return _to_chunk_set_dto(row) if row is not None else None

    def has_complete_embeddings(self, actor: Actor, *, chunk_set_id: UUID, space_id: UUID) -> bool:
        with open_tenant_session(self._factory, actor) as ts:
            embedded, total = self._repo.count_embeddings_for_set(
                ts, chunk_set_id=chunk_set_id, space_id=space_id
            )
            return total > 0 and embedded >= total

    def load_cached_chunk_sets(
        self, actor: Actor, chunk_set_ids: list[UUID]
    ) -> tuple[list[CachedChunkSet], bool]:
        """Return (CachedChunkSet list, was_warm_hit) for the requested immutable chunk_set_ids."""
        cached: dict[UUID, CachedChunkSet] = {}
        missing: list[UUID] = []
        for csid in chunk_set_ids:
            entry = self.lexical_cache.get(csid)
            if entry is not None:
                cached[csid] = entry
            else:
                missing.append(csid)

        was_warm = len(missing) == 0
        if missing:
            with open_tenant_session(self._factory, actor) as ts:
                raw_rows = self._repo.list_chunks_for_sets_lexical(ts, missing)
            grouped: dict[UUID, tuple[UUID, list[tuple[UUID, int, dict[str, int], int]]]] = {}
            for csid, doc_id, cid, ordinal, lex_terms, lex_len in raw_rows:
                if csid not in grouped:
                    grouped[csid] = (doc_id, [])
                grouped[csid][1].append((cid, ordinal, lex_terms, lex_len))

            for csid in missing:
                if csid in grouped:
                    doc_id, rows = grouped[csid]
                    built = build_cached_chunk_set(chunk_set_id=csid, doc_id=doc_id, rows=rows)
                    self.lexical_cache.put(built)
                    cached[csid] = built

        ordered = [cached[csid] for csid in chunk_set_ids if csid in cached]
        return ordered, was_warm

    def get_chunks_by_ids(
        self, actor: Actor, chunk_ids: list[UUID]
    ) -> dict[UUID, ChunkDetailRecord]:
        if not chunk_ids:
            return {}
        with open_tenant_session(self._factory, actor) as ts:
            rows = self._repo.list_chunks_by_ids(ts, chunk_ids)
        return {
            r.id: ChunkDetailRecord(
                chunk_id=r.id,
                doc_id=r.doc_id,
                chunk_set_id=r.chunk_set_id,
                ordinal=r.ordinal,
                page_start=r.page_start,
                page_end=r.page_end,
                section_path=r.section_path,
                content=r.content,
                token_count=r.token_count,
                lex_terms=dict(r.lex_terms or {}),
                lex_len=r.lex_len,
            )
            for r in rows
        }

    def get_chunk_blocks_map(
        self, actor: Actor, chunk_ids: list[UUID]
    ) -> dict[UUID, list[ChunkBlockMappingRecord]]:
        if not chunk_ids:
            return {}
        with open_tenant_session(self._factory, actor) as ts:
            rows = self._repo.list_chunk_blocks_by_chunk_ids(ts, chunk_ids)
        out: dict[UUID, list[ChunkBlockMappingRecord]] = defaultdict(list)
        for r in rows:
            out[r.chunk_id].append(
                ChunkBlockMappingRecord(
                    chunk_id=r.chunk_id,
                    seq=r.seq,
                    block_id=r.block_id,
                    block_char_start=r.block_char_start,
                    block_char_end=r.block_char_end,
                )
            )
        return dict(out)

    def list_chunk_set_chunks(self, actor: Actor, chunk_set_id: UUID) -> list[ChunkDetailRecord]:
        with open_tenant_session(self._factory, actor) as ts:
            rows = self._repo.list_chunks_for_set(ts, chunk_set_id)
        return [
            ChunkDetailRecord(
                chunk_id=r.id,
                doc_id=r.doc_id,
                chunk_set_id=r.chunk_set_id,
                ordinal=r.ordinal,
                page_start=r.page_start,
                page_end=r.page_end,
                section_path=r.section_path,
                content=r.content,
                token_count=r.token_count,
                lex_terms=dict(r.lex_terms or {}),
                lex_len=r.lex_len,
            )
            for r in rows
        ]

    def list_chunk_set_embeddings(
        self, actor: Actor, *, chunk_set_id: UUID, space_id: UUID
    ) -> list[tuple[UUID, list[float]]]:
        with open_tenant_session(self._factory, actor) as ts:
            return self._repo.list_embeddings_for_set(
                ts, chunk_set_id=chunk_set_id, space_id=space_id
            )
