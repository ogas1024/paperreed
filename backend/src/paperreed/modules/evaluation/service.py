from __future__ import annotations

import csv
import hashlib
import json
import platform
import random
import subprocess
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Literal, cast
from uuid import UUID

import numpy as np
from sqlalchemy.orm import Session, sessionmaker

from paperreed.core.db import open_tenant_session
from paperreed.core.model_gateway import ModelGatewayProtocol
from paperreed.core.storage import DomainError, new_id, utc_now
from paperreed.modules.anchoring.service import AnchoringService
from paperreed.modules.chat.answer import AnswerService
from paperreed.modules.chat.prompt_assembler import STANDARD_INSUFFICIENT_PREFIX
from paperreed.modules.chat.schemas import TurnExecutionContext
from paperreed.modules.evaluation.gold import resolve_question_gold
from paperreed.modules.evaluation.metrics import (
    aggregate_variant_metrics,
    score_question_retrieval,
    verify_sha256sums,
    write_sha256sums,
)
from paperreed.modules.evaluation.models import EvalSnapshotMemberModel, EvalSnapshotModel
from paperreed.modules.evaluation.repo import EvaluationRepo
from paperreed.modules.evaluation.schemas import (
    CorpusFreezeConfig,
    EvalQuestionCard,
    EvalRunConfig,
    FreezeResultDTO,
    GoldQuestionResolution,
    ReplayResultDTO,
    RescoreResultDTO,
    RescoreSampleItem,
)
from paperreed.modules.identity.service import IdentityService
from paperreed.modules.indexing.analyzer import analyzer_fingerprint
from paperreed.modules.indexing.bm25_cache import build_cached_chunk_set
from paperreed.modules.indexing.chunker import TOKENIZER_ID, ChunkSpec, count_tokens
from paperreed.modules.indexing.schemas import ChunkBlockMappingRecord
from paperreed.modules.indexing.service import IndexService
from paperreed.modules.library.schemas import UploadSource
from paperreed.modules.library.service import IngestionService, LibraryService
from paperreed.modules.parsing.schemas import DocumentBlockDTO
from paperreed.modules.parsing.service import ParsingService
from paperreed.modules.retrieval.bm25 import Bm25Hit, score_bm25_scoped
from paperreed.modules.retrieval.schemas import (
    EvidenceScope,
    QueryPlan,
    RankedChunkHit,
    ScopedDocument,
    VectorScanHit,
)
from paperreed.modules.retrieval.service import (
    RetrievalService,
    fuse_rrf,
    project_chunks_to_deduped_blocks,
)

EvalLayer = Literal["retrieval", "fixed_rag", "agent", "all"]


def _git_head_sha(root_dir: Path) -> str:
    try:
        res = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(root_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except Exception:
        pass
    return "unknown"


def _file_sha256_or_empty(path: Path) -> str:
    if not path.is_file():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _resolve_repo_path(base_dir: Path, raw: str) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else (base_dir / p).resolve()


def _load_questions(path: Path, *, split: Literal["dev", "test", "all"]) -> list[EvalQuestionCard]:
    cards: list[EvalQuestionCard] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s:
            continue
        card = EvalQuestionCard.model_validate_json(s)
        if split == "all" or card.split == split:
            cards.append(card)
    return cards


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s:
            out.append(cast(dict[str, Any], json.loads(s)))
    return out


class _ZeroGenerationGuardGateway:
    """Wraps ModelGateway during Layer 1 pure retrieval to assert zero LLM generation calls."""

    def __init__(self, inner: ModelGatewayProtocol) -> None:
        self._inner = inner
        self.generation_calls = 0

    async def embed(self, creds: Any, texts: list[str]) -> list[list[float]]:
        return await self._inner.embed(creds, texts)

    async def chat_complete(self, creds: Any, prompt: Any) -> Any:
        self.generation_calls += 1
        raise DomainError(
            "EVAL_LAYER1_LLM_FORBIDDEN",
            "Layer 1 pure retrieval must never invoke LLM generation",
            status_code=500,
        )

    def chat_stream(self, creds: Any, prompt: Any) -> Any:
        self.generation_calls += 1
        raise DomainError(
            "EVAL_LAYER1_LLM_FORBIDDEN",
            "Layer 1 pure retrieval must never invoke LLM generation",
            status_code=500,
        )

    async def rerank(self, creds: Any, *, query: str, documents: list[str], top_n: int) -> Any:
        return await self._inner.rerank(creds, query=query, documents=documents, top_n=top_n)


class EvaluationService:
    """EXP-001 reproducible evaluation service sharing core retrieval & RAG services (I10)."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        identity_service: IdentityService,
        ingestion_service: IngestionService,
        library_service: LibraryService,
        parsing_service: ParsingService,
        indexing_service: IndexService,
        retrieval_service: RetrievalService,
        answer_service: AnswerService,
        anchoring_service: AnchoringService,
        model_gateway: ModelGatewayProtocol,
    ) -> None:
        self._factory = session_factory
        self._identity = identity_service
        self._ingestion = ingestion_service
        self._library = library_service
        self._parsing = parsing_service
        self._indexing = indexing_service
        self._retrieval = retrieval_service
        self._answer = answer_service
        self._anchoring = anchoring_service
        self._gateway = model_gateway
        self._repo = EvaluationRepo()

    # --- 1. Freeze corpus snapshot ---

    async def freeze_corpus(
        self,
        cfg: CorpusFreezeConfig,
        *,
        base_dir: Path,
        worker_drain: Any | None = None,
    ) -> FreezeResultDTO:
        actor = self._identity.ensure_eval_actor(cfg.eval_username)

        # Build paper list from explicit papers or datasets/manifest.json (NEVER my_references/)
        paper_specs: list[tuple[str, Path]] = []
        if cfg.papers:
            for item in cfg.papers:
                p = _resolve_repo_path(base_dir, item.pdf_path)
                paper_specs.append((item.slug, p))
        elif cfg.dataset_manifest:
            manifest_path = _resolve_repo_path(base_dir, cfg.dataset_manifest)
            raw_m = cast(dict[str, Any], json.loads(manifest_path.read_text(encoding="utf-8")))
            allowed_slugs = set(cfg.include_slugs)
            for p_entry in cast(list[dict[str, Any]], raw_m.get("papers") or []):
                slug = str(p_entry["slug"])
                if allowed_slugs and slug not in allowed_slugs:
                    continue
                rel = str(p_entry["pdf_rel_path"])
                if "my_references" in rel:
                    raise DomainError(
                        "EVAL_FORBIDDEN_CORPUS",
                        f"Refusing to index reference notes path: {rel}",
                    )
                paper_specs.append((slug, (manifest_path.parent / rel).resolve()))

        if not paper_specs:
            raise DomainError("EVAL_EMPTY_CORPUS", "No papers configured to freeze")

        slug_to_doc: dict[str, tuple[UUID, UUID, str]] = {}
        for slug, pdf_path in paper_specs:
            if not pdf_path.is_file():
                raise DomainError("EVAL_MISSING_PDF", f"PDF not found for {slug}: {pdf_path}")
            pdf_bytes = pdf_path.read_bytes()
            pdf_sha_hex = hashlib.sha256(pdf_bytes).hexdigest()
            batch = self._ingestion.upload(
                actor,
                [UploadSource(filename=f"{slug}.pdf", chunks=[pdf_bytes])],
                idempotency_key=f"eval-freeze:{cfg.snapshot_name}:{slug}:{pdf_sha_hex[:12]}",
            )
            doc_id = batch.items[0].doc_id
            if doc_id is None:
                raise DomainError("EVAL_IMPORT_FAILED", f"Failed to import {slug}")

            if worker_drain is not None:
                await worker_drain()

            doc = self._library.get_document(actor, doc_id)
            if doc.active_revision_id is None:
                # Directly parse synchronously if no worker drained
                # (keeps CLI standalone even without running separate worker process)
                raise DomainError(
                    "EVAL_PARSE_NOT_READY",
                    f"Document {slug} ({doc_id}) has no active parse revision; run worker drain.",
                )
            slug_to_doc[slug] = (doc_id, doc.active_revision_id, pdf_sha_hex)

        # Build immutable snapshot manifest
        members_meta: dict[str, dict[str, Any]] = {}
        member_rows: list[EvalSnapshotMemberModel] = []
        snapshot_id = new_id()
        for slug, (doc_id, rev_id, pdf_sha_hex) in sorted(slug_to_doc.items()):
            rev = self._parsing.get_revision_info(actor, rev_id)
            members_meta[slug] = {
                "doc_id": str(doc_id),
                "revision_id": str(rev_id),
                "pdf_sha256": pdf_sha_hex,
                "channel": rev.channel,
                "provider_model": rev.provider_model,
                "adapter_version": rev.adapter_version,
                "page_count": rev.page_count,
                "block_count": rev.block_count,
            }
            member_rows.append(
                EvalSnapshotMemberModel(
                    user_id=actor.user_id,
                    snapshot_id=snapshot_id,
                    doc_id=doc_id,
                    revision_id=rev_id,
                )
            )

        active_space = self._identity.get_active_embedding_space(actor)
        manifest: dict[str, Any] = {
            "schema_version": 1,
            "snapshot_name": cfg.snapshot_name,
            "eval_username": cfg.eval_username,
            "git_commit": _git_head_sha(base_dir),
            "uv_lock_sha256": _file_sha256_or_empty(base_dir / "backend" / "uv.lock"),
            "tokenizer_id": TOKENIZER_ID,
            **analyzer_fingerprint(),
            "embedding_space": (
                {
                    "space_id": str(active_space.id),
                    "provider_fingerprint": active_space.provider_fingerprint,
                    "model_name": active_space.model_name,
                    "dim": active_space.dim,
                }
                if active_space is not None
                else None
            ),
            "members": members_meta,
        }
        canonical = json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode("utf-8")
        manifest_sha = hashlib.sha256(canonical).digest()

        with open_tenant_session(self._factory, actor) as ts:
            existing = self._repo.get_snapshot_by_name(ts, cfg.snapshot_name)
            if existing is not None:
                return FreezeResultDTO(
                    snapshot_id=existing.id,
                    snapshot_name=existing.name,
                    manifest_sha256=existing.manifest_sha256.hex(),
                    member_count=len(self._repo.list_snapshot_members(ts, existing.id)),
                    manifest=dict(existing.manifest_json or {}),
                )
            self._repo.create_snapshot(
                ts,
                EvalSnapshotModel(
                    id=snapshot_id,
                    user_id=actor.user_id,
                    name=cfg.snapshot_name,
                    manifest_json=manifest,
                    manifest_sha256=manifest_sha,
                    created_at=utc_now(),
                ),
                member_rows,
            )

        return FreezeResultDTO(
            snapshot_id=snapshot_id,
            snapshot_name=cfg.snapshot_name,
            manifest_sha256=manifest_sha.hex(),
            member_count=len(member_rows),
            manifest=manifest,
        )

    # --- 2. Run Layer 1 (pure retrieval) and/or Layer 2 (fixed RAG) ---

    async def run_evaluation(
        self,
        cfg: EvalRunConfig,
        *,
        layer: EvalLayer = "retrieval",
        base_dir: Path,
        run_id: str | None = None,
    ) -> Path:
        actor = self._identity.ensure_eval_actor(cfg.eval_username)
        with open_tenant_session(self._factory, actor) as ts:
            snap = self._repo.get_snapshot_by_name(ts, cfg.snapshot_name)
            if snap is None:
                raise DomainError(
                    "EVAL_SNAPSHOT_NOT_FOUND",
                    f"Eval snapshot {cfg.snapshot_name!r} not found; run `paperreed eval freeze`.",
                )
            snap_id = snap.id
            snap_manifest = dict(snap.manifest_json or {})
            snap_sha = snap.manifest_sha256.hex()

        members_map = cast(dict[str, dict[str, Any]], snap_manifest.get("members") or {})
        slug_to_doc_id: dict[str, UUID] = {}
        doc_id_to_rev_id: dict[UUID, UUID] = {}
        doc_id_to_slug: dict[UUID, str] = {}
        for slug, info in members_map.items():
            did = UUID(str(info["doc_id"]))
            rid = UUID(str(info["revision_id"]))
            slug_to_doc_id[slug] = did
            doc_id_to_rev_id[did] = rid
            doc_id_to_slug[did] = slug

        q_path = _resolve_repo_path(base_dir, cfg.questions_path)
        if not q_path.is_file():
            raise DomainError("EVAL_QUESTIONS_NOT_FOUND", f"Questions file not found: {q_path}")
        questions_sha = hashlib.sha256(q_path.read_bytes()).hexdigest()
        questions = _load_questions(q_path, split=cfg.split)
        if not questions:
            raise DomainError("EVAL_EMPTY_QUESTIONS", "No questions matched split filter")

        # Load blocks for all pinned revisions & resolve revision-decoupled gold refs
        blocks_by_doc_id: dict[UUID, list[DocumentBlockDTO]] = {}
        doc_titles: dict[UUID, str] = {}
        docs_by_id = {
            d.id: d
            for d in self._library.get_documents_by_ids(actor, list(doc_id_to_rev_id.keys()))
        }
        for did, rid in doc_id_to_rev_id.items():
            blocks_by_doc_id[did] = self._parsing.get_blocks_for_revision(actor, rid)
            doc_titles[did] = docs_by_id[did].title if did in docs_by_id else doc_id_to_slug[did]

        gold_resolutions: dict[str, GoldQuestionResolution] = {}
        for q in questions:
            gold_resolutions[q.qid] = resolve_question_gold(
                q,
                slug_to_doc_id=slug_to_doc_id,
                blocks_by_doc_id=blocks_by_doc_id,
                anchoring_service=self._anchoring,
            )

        # Prepare run output directory
        eff_run_id = run_id or f"{cfg.run_name}-{time.strftime('%Y%m%d-%H%M%S')}"
        run_root = _resolve_repo_path(base_dir, cfg.output_dir) / eff_run_id
        corpus_dir = run_root / "corpus"
        corpus_dir.mkdir(parents=True, exist_ok=True)

        # Dump blocks snapshot
        all_block_rows: list[dict[str, Any]] = []
        for did, blks in blocks_by_doc_id.items():
            for b in blks:
                all_block_rows.append(
                    {
                        "block_id": str(b.id),
                        "doc_id": str(did),
                        "doc_slug": doc_id_to_slug[did],
                        "revision_id": str(b.revision_id),
                        "page_no": b.page_no,
                        "order_index": b.order_index,
                        "block_type": b.block_type,
                        "bbox": b.bbox,
                        "section_path": b.section_path,
                        "text_en": b.text_en,
                    }
                )
        _write_jsonl(corpus_dir / "blocks.jsonl", all_block_rows)
        _write_jsonl(
            run_root / "gold_resolution.jsonl",
            [gold_resolutions[q.qid].model_dump(mode="json") for q in questions],
        )

        # Build chunk_sets (and embeddings when needed) per unique ChunkSpec across variants
        chunk_sets_by_spec_doc: dict[tuple[str, UUID], UUID] = {}
        space_by_spec_doc: dict[tuple[str, UUID], UUID | None] = {}
        chunk_rows_dump: list[dict[str, Any]] = []
        chunk_blocks_dump: list[dict[str, Any]] = []
        lex_terms_dump: list[dict[str, Any]] = []
        vec_chunk_ids: list[str] = []
        vec_rows: list[list[float]] = []

        specs_seen: dict[str, tuple[ChunkSpec, bool]] = {}
        for v in cfg.variants:
            spec = ChunkSpec(
                mode=v.chunk_mode, chunk_size=v.chunk_size, overlap_ratio=v.overlap_ratio
            )
            sh = spec.config_hash()
            needs_vec = v.method in ("vector", "hybrid")
            prev = specs_seen.get(sh)
            specs_seen[sh] = (spec, needs_vec or (prev[1] if prev else False))

        for sh, (spec, needs_vec) in specs_seen.items():
            for did, rid in doc_id_to_rev_id.items():
                cs = self._indexing.build(actor, revision_id=rid, spec=spec, is_online=False)
                chunk_sets_by_spec_doc[(sh, did)] = cs.id
                space_id: UUID | None = None
                if needs_vec:
                    space_id, _written = await self._indexing.embed(actor, chunk_set_id=cs.id)
                    emb_pairs = self._indexing.list_chunk_set_embeddings(
                        actor, chunk_set_id=cs.id, space_id=space_id
                    )
                    for cid, vec in emb_pairs:
                        vec_chunk_ids.append(str(cid))
                        vec_rows.append(vec)
                space_by_spec_doc[(sh, did)] = space_id

                chunks = self._indexing.list_chunk_set_chunks(actor, cs.id)
                cb_map = self._indexing.get_chunk_blocks_map(actor, [c.chunk_id for c in chunks])
                for c in chunks:
                    chunk_rows_dump.append(
                        {
                            "chunk_id": str(c.chunk_id),
                            "chunk_set_id": str(cs.id),
                            "config_hash": sh,
                            "doc_id": str(c.doc_id),
                            "ordinal": c.ordinal,
                            "page_start": c.page_start,
                            "page_end": c.page_end,
                            "token_count": c.token_count,
                        }
                    )
                    lex_terms_dump.append(
                        {
                            "chunk_id": str(c.chunk_id),
                            "chunk_set_id": str(cs.id),
                            "doc_id": str(c.doc_id),
                            "ordinal": c.ordinal,
                            "lex_len": c.lex_len,
                            "lex_terms": c.lex_terms,
                        }
                    )
                    for sp in cb_map.get(c.chunk_id, []):
                        chunk_blocks_dump.append(
                            {
                                "chunk_id": str(sp.chunk_id),
                                "seq": sp.seq,
                                "block_id": str(sp.block_id),
                                "block_char_start": sp.block_char_start,
                                "block_char_end": sp.block_char_end,
                            }
                        )

        _write_jsonl(corpus_dir / "chunks.jsonl", chunk_rows_dump)
        _write_jsonl(corpus_dir / "chunk_blocks.jsonl", chunk_blocks_dump)
        _write_jsonl(corpus_dir / "lex_terms.jsonl", lex_terms_dump)
        if vec_rows:
            arr = np.asarray(vec_rows, dtype=np.float32)
            np.save(corpus_dir / "embeddings.npy", arr)
            (corpus_dir / "embeddings_index.json").write_text(
                json.dumps(
                    {"chunk_ids": vec_chunk_ids, "dim": int(arr.shape[1])},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

        # Layer 1 uses a zero-generation guard RetrievalService; Layer 2 uses AnswerService
        guard_gateway = _ZeroGenerationGuardGateway(self._gateway)
        guarded_retrieval = RetrievalService(
            session_factory=self._factory,
            identity_service=self._identity,
            index_service=self._indexing,
            parsing_service=self._parsing,
            model_gateway=guard_gateway,
        )

        queries_dump: list[dict[str, Any]] = []
        rankings_dump: list[dict[str, Any]] = []
        answers_dump: list[dict[str, Any]] = []
        per_question_rows: list[dict[str, Any]] = []
        summary_by_variant: dict[str, dict[str, Any]] = {}

        for variant in cfg.variants:
            spec = ChunkSpec(
                mode=variant.chunk_mode,
                chunk_size=variant.chunk_size,
                overlap_ratio=variant.overlap_ratio,
            )
            sh = spec.config_hash()
            variant_rows: list[dict[str, Any]] = []

            for q in questions:
                scoped_docs: list[ScopedDocument] = []
                for slug in q.allowed_docs:
                    did = slug_to_doc_id.get(slug)
                    if did is None:
                        raise DomainError(
                            "EVAL_UNKNOWN_DOC_SLUG",
                            f"Question {q.qid} references unknown doc slug {slug!r}",
                        )
                    scoped_docs.append(
                        ScopedDocument(
                            doc_id=did,
                            revision_id=doc_id_to_rev_id[did],
                            chunk_set_id=chunk_sets_by_spec_doc[(sh, did)],
                            space_id=space_by_spec_doc[(sh, did)],
                            title=doc_titles[did],
                        )
                    )
                scope = EvidenceScope(user_id=actor.user_id, docs=tuple(scoped_docs))

                # Layer 1 enforces expansion=off & rerank=off per Architecture §7.2
                eff_expansion = "off" if layer == "retrieval" else variant.expansion
                eff_rerank = False if layer == "retrieval" else variant.rerank

                if layer in ("retrieval", "all"):
                    plan = QueryPlan(
                        query=q.question,
                        method=variant.method,
                        top_k=max(max(cfg.ks), variant.top_k),
                        expansion=eff_expansion if layer == "retrieval" else "off",
                        rerank=False,
                        rrf_k=variant.rrf_k,
                        candidate_k=100,
                        allow_degrade=False,
                    )
                    res = await guarded_retrieval.search(actor, scope=scope, plan=plan)
                    assert guard_gateway.generation_calls == 0
                else:
                    plan = QueryPlan(
                        query=q.question,
                        method=variant.method,
                        top_k=max(max(cfg.ks), variant.top_k),
                        expansion=eff_expansion,
                        rerank=eff_rerank,
                        rrf_k=variant.rrf_k,
                        candidate_k=100,
                        allow_degrade=False,
                    )
                    res = await self._retrieval.search(actor, scope=scope, plan=plan)

                queries_dump.append(
                    {
                        "variant": variant.name,
                        "qid": q.qid,
                        "question": q.question,
                        "bm25_query": res.trace.bm25_query,
                        "expanded_terms": res.trace.expanded_terms,
                        "chunk_set_ids": [str(csid) for csid in scope.chunk_set_ids],
                        "query_vector": res.trace.query_vector,
                    }
                )

                ranked_blocks_json = [
                    {
                        "rank": b.rank,
                        "block_id": str(b.block_id),
                        "doc_id": str(b.doc_id),
                        "doc_slug": doc_id_to_slug.get(b.doc_id, ""),
                        "page_no": b.page_no,
                        "source_chunk_id": str(b.source_chunk_id),
                        "bm25_score": b.bm25_score,
                        "bm25_rank": b.bm25_rank,
                        "vector_score": b.vector_score,
                        "vector_rank": b.vector_rank,
                        "rrf_score": b.rrf_score,
                        "rrf_rank": b.rrf_rank,
                    }
                    for b in res.blocks
                ]
                ranked_chunks_json = [
                    {
                        "final_rank": c.final_rank,
                        "chunk_id": str(c.chunk_id),
                        "doc_id": str(c.doc_id),
                        "ordinal": c.ordinal,
                        "token_count": c.token_count,
                        "bm25_score": c.bm25_score,
                        "bm25_rank": c.bm25_rank,
                        "vector_score": c.vector_score,
                        "vector_rank": c.vector_rank,
                        "rrf_score": c.rrf_score,
                        "rrf_rank": c.rrf_rank,
                    }
                    for c in res.chunks
                ]
                rankings_dump.append(
                    {
                        "variant": variant.name,
                        "qid": q.qid,
                        "method": variant.method,
                        "mode_actual": res.mode_actual,
                        "rrf_k": variant.rrf_k,
                        "chunk_set_ids": [str(csid) for csid in scope.chunk_set_ids],
                        "chunks": ranked_chunks_json,
                        "blocks": ranked_blocks_json,
                    }
                )

                # Group resolved gold refs by group_index
                gold_res = gold_resolutions[q.qid]
                groups_map: dict[int, list[dict[str, Any]]] = defaultdict(list)
                for gr in gold_res.refs:
                    groups_map[gr.group_index].append(
                        {
                            "doc_id": str(gr.doc_id),
                            "page_no": gr.page_no,
                            "block_id": str(gr.block_id) if gr.block_id else None,
                        }
                    )
                gold_groups = [groups_map[idx] for idx in sorted(groups_map.keys())]

                q_metrics: dict[str, Any] = {
                    "variant": variant.name,
                    "qid": q.qid,
                    "split": q.split,
                    "category": q.category,
                    "language": q.language,
                    "answerable": q.answerable,
                    "mode_actual": res.mode_actual,
                    "context_tokens": sum(
                        count_tokens(b.text_en) for b in res.blocks[: variant.top_k]
                    ),
                    "bm25_latency_ms": res.trace.bm25_latency_ms,
                    "vector_latency_ms": res.trace.vector_latency_ms,
                    "total_latency_ms": res.trace.total_latency_ms,
                    "has_answer": False,
                }
                if q.answerable:
                    q_metrics.update(
                        score_question_retrieval(
                            ranked_blocks=ranked_blocks_json,
                            gold_groups=gold_groups,
                            ks=cfg.ks,
                        )
                    )

                # Layer 2 (Fixed RAG) and/or Layer 3 (Agent) via shared AnswerService
                if layer in ("fixed_rag", "agent", "all"):
                    modes_to_run: list[Literal["fixed_rag", "agent"]] = (
                        ["fixed_rag", "agent"]
                        if layer == "all"
                        else (["agent"] if layer == "agent" else ["fixed_rag"])
                    )
                    for ans_mode in modes_to_run:
                        ctx = TurnExecutionContext(
                            turn_id=new_id(),
                            session_id=new_id(),
                            question=q.question,
                            scope=scope,
                            model_slot=cfg.model_slot,
                            scope_type="library",
                            work_depth="deep" if ans_mode == "agent" else "fast",
                            retrieval_method=variant.method,
                            top_k=variant.top_k,
                            expansion=variant.expansion,
                            rerank=variant.rerank,
                            allow_degrade=False,
                            temperature=0.0,
                            history=(),
                        )
                        ans_res = await self._answer.run(
                            actor, ctx, mode=ans_mode, purpose="eval_answer", stream=False
                        )
                        started_insuff = ans_res.answer_md.strip().startswith(
                            STANDARD_INSUFFICIENT_PREFIX
                        )
                        q_metrics["has_answer"] = True
                        q_metrics["started_with_insufficient"] = started_insuff
                        q_metrics["valid_citation_count"] = len(ans_res.validation.valid_refs)
                        q_metrics["invalid_citation_count"] = len(ans_res.validation.invalid_refs)
                        if ans_mode == "agent":
                            q_metrics["agent_tool_calls"] = len(ans_res.tool_calls)
                        answers_dump.append(
                            {
                                "variant": variant.name,
                                "answer_mode": ans_mode,
                                "qid": q.qid,
                                "answerable": q.answerable,
                                "status": ans_res.status,
                                "model_used": ans_res.model_used,
                                "retrieval_mode_actual": ans_res.retrieval_mode_actual,
                                "answer_md": ans_res.answer_md,
                                "valid_refs": ans_res.validation.valid_refs,
                                "invalid_refs": ans_res.validation.invalid_refs,
                                "honesty_flags": ans_res.honesty_flags,
                                "usage": ans_res.usage,
                                "tool_steps": [
                                    {
                                        "seq": tc.seq,
                                        "tool_name": tc.tool_name,
                                        "status": tc.status,
                                        "duration_ms": tc.duration_ms,
                                    }
                                    for tc in ans_res.tool_calls
                                ],
                                "evidence": [
                                    {
                                        "ref_number": e.ref_number,
                                        "doc_id": str(e.doc_id) if e.doc_id else None,
                                        "block_id": str(e.block_id) if e.block_id else None,
                                        "page_no": e.page_no,
                                        "snippet": e.snippet,
                                    }
                                    for e in ans_res.evidence
                                ],
                                "raw_model_response": ans_res.raw_model_response,
                            }
                        )

                variant_rows.append(q_metrics)
                per_question_rows.append(q_metrics)

            summary_by_variant[variant.name] = aggregate_variant_metrics(variant_rows, ks=cfg.ks)

        _write_jsonl(run_root / "queries.jsonl", queries_dump)
        _write_jsonl(run_root / "rankings.jsonl", rankings_dump)
        if answers_dump:
            _write_jsonl(run_root / "answers.jsonl", answers_dump)

        # Write per_question.csv
        self._write_per_question_csv(run_root / "per_question.csv", per_question_rows, ks=cfg.ks)

        # Write summary.json and summary.csv
        summary_doc: dict[str, Any] = {
            "run_id": eff_run_id,
            "layer": layer,
            "snapshot_id": str(snap_id),
            "snapshot_name": cfg.snapshot_name,
            "ks": sorted(set(cfg.ks)),
            "layer1_generation_calls": guard_gateway.generation_calls,
            "variants": summary_by_variant,
        }
        (run_root / "summary.json").write_text(
            json.dumps(summary_doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        self._write_summary_csv(run_root / "summary.csv", summary_by_variant, ks=cfg.ks)

        # Write run manifest.json
        run_manifest: dict[str, Any] = {
            "run_id": eff_run_id,
            "layer": layer,
            "snapshot_id": str(snap_id),
            "snapshot_name": cfg.snapshot_name,
            "snapshot_manifest_sha256": snap_sha,
            "questions_path": str(cfg.questions_path),
            "questions_sha256": questions_sha,
            "config": cfg.model_dump(mode="json"),
            "config_sha256": hashlib.sha256(cfg.model_dump_json().encode("utf-8")).hexdigest(),
            "git_commit": _git_head_sha(base_dir),
            "hardware": {
                "platform": platform.platform(),
                "python": platform.python_version(),
                "machine": platform.machine(),
            },
            "seed": cfg.seed,
            "created_at": utc_now().isoformat(),
        }
        (run_root / "manifest.json").write_text(
            json.dumps(run_manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        write_sha256sums(run_root)
        return run_root

    @staticmethod
    def _write_per_question_csv(path: Path, rows: list[dict[str, Any]], *, ks: list[int]) -> None:
        sorted_ks = sorted(set(ks))
        fieldnames = [
            "variant",
            "qid",
            "split",
            "category",
            "language",
            "answerable",
            "mode_actual",
            "mrr",
            "context_tokens",
            "bm25_latency_ms",
            "vector_latency_ms",
            "total_latency_ms",
        ]
        for k in sorted_ks:
            fieldnames.extend(
                [
                    f"hit@{k}",
                    f"recall@{k}",
                    f"precision@{k}",
                    f"block_hit@{k}",
                    f"page_hit@{k}",
                    f"doc_hit@{k}",
                ]
            )
        with path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            for r in rows:
                writer.writerow(r)

    @staticmethod
    def _write_summary_csv(
        path: Path, summary_by_variant: dict[str, dict[str, Any]], *, ks: list[int]
    ) -> None:
        sorted_ks = sorted(set(ks))
        fieldnames = [
            "variant",
            "total_questions",
            "answerable_questions",
            "unanswerable_questions",
            "mrr",
            "avg_context_tokens",
        ]
        for k in sorted_ks:
            fieldnames.extend(
                [
                    f"hit@{k}",
                    f"recall@{k}",
                    f"precision@{k}",
                    f"block_hit@{k}",
                    f"page_hit@{k}",
                    f"doc_hit@{k}",
                ]
            )
        with path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            for vname, stats in summary_by_variant.items():
                row = {"variant": vname, **stats}
                writer.writerow(row)

    # --- 3. Offline Replay (zero network, zero DB) ---

    @staticmethod
    def replay_offline(run_dir: Path) -> ReplayResultDTO:
        """Recompute BM25, cosine vector similarity, RRF, and block projection purely from disk."""
        corpus_dir = run_dir / "corpus"
        lex_rows = _read_jsonl(corpus_dir / "lex_terms.jsonl")
        cb_rows = _read_jsonl(corpus_dir / "chunk_blocks.jsonl")
        query_rows = _read_jsonl(run_dir / "queries.jsonl")
        ranking_rows = _read_jsonl(run_dir / "rankings.jsonl")

        # Rebuild CachedChunkSets purely from frozen lex_terms.jsonl
        grouped_lex: dict[UUID, tuple[UUID, list[tuple[UUID, int, dict[str, int], int]]]] = {}
        chunk_meta: dict[UUID, tuple[UUID, int]] = {}
        for r in lex_rows:
            csid = UUID(str(r["chunk_set_id"]))
            did = UUID(str(r["doc_id"]))
            cid = UUID(str(r["chunk_id"]))
            ordinal = int(r["ordinal"])
            lex_len = int(r["lex_len"])
            lex_terms = {str(k): int(v) for k, v in cast(dict[str, Any], r["lex_terms"]).items()}
            chunk_meta[cid] = (did, ordinal)
            if csid not in grouped_lex:
                grouped_lex[csid] = (did, [])
            grouped_lex[csid][1].append((cid, ordinal, lex_terms, lex_len))

        cached_by_csid = {
            csid: build_cached_chunk_set(chunk_set_id=csid, doc_id=did, rows=rows)
            for csid, (did, rows) in grouped_lex.items()
        }

        cb_map: dict[UUID, list[ChunkBlockMappingRecord]] = defaultdict(list)
        for r in cb_rows:
            cid = UUID(str(r["chunk_id"]))
            cb_map[cid].append(
                ChunkBlockMappingRecord(
                    chunk_id=cid,
                    seq=int(r["seq"]),
                    block_id=UUID(str(r["block_id"])),
                    block_char_start=int(r["block_char_start"]),
                    block_char_end=int(r["block_char_end"]),
                )
            )

        # Load frozen embedding matrix if present
        emb_matrix: np.ndarray[Any, Any] | None = None
        emb_idx_by_cid: dict[UUID, int] = {}
        emb_npy = corpus_dir / "embeddings.npy"
        emb_idx = corpus_dir / "embeddings_index.json"
        if emb_npy.is_file() and emb_idx.is_file():
            emb_matrix = np.load(emb_npy)
            idx_data = cast(dict[str, Any], json.loads(emb_idx.read_text(encoding="utf-8")))
            for i, cid_s in enumerate(cast(list[str], idx_data.get("chunk_ids") or [])):
                emb_idx_by_cid[UUID(cid_s)] = i

        queries_by_key = {(str(q["variant"]), str(q["qid"])): q for q in query_rows}
        mismatches: list[str] = []

        for rrow in ranking_rows:
            vname = str(rrow["variant"])
            qid = str(rrow["qid"])
            qrec = queries_by_key.get((vname, qid))
            if qrec is None:
                mismatches.append(f"{vname}/{qid}: missing query record")
                continue

            csids = [UUID(str(s)) for s in cast(list[str], rrow["chunk_set_ids"])]
            mode_actual = str(rrow["mode_actual"])
            rrf_k = int(rrow.get("rrf_k", 60))

            bm25_hits: list[Bm25Hit] = []
            if mode_actual in ("bm25_only", "hybrid"):
                sets = [cached_by_csid[csid] for csid in csids if csid in cached_by_csid]
                bm25_hits = score_bm25_scoped(sets, str(qrec["bm25_query"]), top_k=100)

            vec_hits: list[VectorScanHit] = []
            if mode_actual in ("vector_only", "hybrid"):
                qvec_raw = qrec.get("query_vector")
                if emb_matrix is None or not isinstance(qvec_raw, list):
                    mismatches.append(f"{vname}/{qid}: missing frozen embeddings or query vector")
                    continue
                qvec_list = cast(list[float], qvec_raw)
                qvec = np.asarray(qvec_list, dtype=np.float32)
                scope_cids: list[UUID] = []
                scope_rows: list[int] = []
                for csid in csids:
                    cs_obj = cached_by_csid.get(csid)
                    if cs_obj is None:
                        continue
                    for cid in cs_obj.chunk_ids:
                        if cid in emb_idx_by_cid:
                            scope_cids.append(cid)
                            scope_rows.append(emb_idx_by_cid[cid])
                if scope_rows:
                    sub = emb_matrix[scope_rows]
                    # Cosine similarity on L2-normalized vectors = dot product
                    norms = np.linalg.norm(sub, axis=1) * max(float(np.linalg.norm(qvec)), 1e-12)
                    sims = (sub @ qvec) / np.maximum(norms, 1e-12)
                    scored = sorted(
                        (
                            (
                                float(sims[i]),
                                chunk_meta[scope_cids[i]][0],
                                chunk_meta[scope_cids[i]][1],
                                scope_cids[i],
                            )
                            for i in range(len(scope_cids))
                        ),
                        key=lambda x: (-x[0], str(x[1]), x[2]),
                    )[:100]
                    vec_hits = [
                        VectorScanHit(
                            chunk_id=cid, doc_id=did, ordinal=ord_, score=sc, rank=idx + 1
                        )
                        for idx, (sc, did, ord_, cid) in enumerate(scored)
                    ]

            if mode_actual == "hybrid":
                fused = fuse_rrf(bm25_hits, vec_hits, rrf_k=rrf_k)[:100]
                replayed_cids = [cid for cid, _d, _o, _s in fused]
            elif mode_actual == "vector_only":
                replayed_cids = [h.chunk_id for h in vec_hits]
            else:
                replayed_cids = [h.chunk_id for h in bm25_hits]

            recorded_chunks = cast(list[dict[str, Any]], rrow.get("chunks") or [])
            recorded_cids = [UUID(str(c["chunk_id"])) for c in recorded_chunks]
            if replayed_cids != recorded_cids:
                mismatches.append(
                    f"{vname}/{qid}: chunk ranking mismatch "
                    f"(expected {len(recorded_cids)} chunks, got {len(replayed_cids)})"
                )
                continue

            # Also verify deduped block projection order
            dummy_ranked = [
                RankedChunkHit(
                    chunk_id=cid,
                    doc_id=chunk_meta[cid][0],
                    ordinal=chunk_meta[cid][1],
                    page_start=1,
                    page_end=1,
                    section_path=None,
                    content="",
                    token_count=0,
                    final_rank=i + 1,
                )
                for i, cid in enumerate(replayed_cids)
            ]
            replayed_blocks = [
                str(bid) for bid, _ in project_chunks_to_deduped_blocks(dummy_ranked, cb_map)
            ]
            recorded_blocks = [
                str(b["block_id"]) for b in cast(list[dict[str, Any]], rrow.get("blocks") or [])
            ]
            if replayed_blocks != recorded_blocks:
                mismatches.append(f"{vname}/{qid}: deduped block projection mismatch")

        return ReplayResultDTO(
            run_dir=str(run_dir),
            checked_rows=len(ranking_rows),
            mismatches=mismatches,
            verified=len(mismatches) == 0,
        )

    # --- 4. Rescore & Verify (V14) ---

    @staticmethod
    def rescore_and_verify(
        run_dir: Path,
        *,
        sample: int = 3,
        seed: int = 42,
    ) -> RescoreResultDTO:
        """Verify SHA256SUMS, recompute all metrics from rankings + gold_resolution, sample N."""
        sha_ok, sha_errs = verify_sha256sums(run_dir)
        mismatches: list[str] = list(sha_errs)

        summary_path = run_dir / "summary.json"
        if not summary_path.is_file():
            return RescoreResultDTO(
                run_dir=str(run_dir),
                sha256_verified=sha_ok,
                summary_matches=False,
                mismatches=[*mismatches, "Missing summary.json"],
            )
        stored_summary = cast(dict[str, Any], json.loads(summary_path.read_text(encoding="utf-8")))
        ks = [int(k) for k in cast(list[int], stored_summary.get("ks") or [1, 3, 5, 10])]

        gold_rows = _read_jsonl(run_dir / "gold_resolution.jsonl")
        ranking_rows = _read_jsonl(run_dir / "rankings.jsonl")
        answer_rows = _read_jsonl(run_dir / "answers.jsonl")
        answers_by_key = {(str(a["variant"]), str(a["qid"])): a for a in answer_rows}

        gold_by_qid: dict[str, tuple[bool, list[list[dict[str, Any]]]]] = {}
        for gr in gold_rows:
            qid = str(gr["qid"])
            ans = bool(gr["answerable"])
            groups_map: dict[int, list[dict[str, Any]]] = defaultdict(list)
            for ref in cast(list[dict[str, Any]], gr.get("refs") or []):
                groups_map[int(ref["group_index"])].append(ref)
            gold_by_qid[qid] = (ans, [groups_map[i] for i in sorted(groups_map.keys())])

        recomputed_by_variant: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for rrow in ranking_rows:
            vname = str(rrow["variant"])
            qid = str(rrow["qid"])
            answerable, gold_groups = gold_by_qid.get(qid, (True, []))
            blocks = cast(list[dict[str, Any]], rrow.get("blocks") or [])
            rec: dict[str, Any] = {
                "variant": vname,
                "qid": qid,
                "answerable": answerable,
                "blocks": blocks,
                "has_answer": False,
            }
            if answerable:
                rec.update(
                    score_question_retrieval(ranked_blocks=blocks, gold_groups=gold_groups, ks=ks)
                )
            ans_obj = answers_by_key.get((vname, qid))
            if ans_obj is not None:
                rec["has_answer"] = True
                rec["started_with_insufficient"] = (
                    str(ans_obj.get("answer_md") or "")
                    .strip()
                    .startswith(STANDARD_INSUFFICIENT_PREFIX)
                )
                rec["valid_citation_count"] = len(cast(list[Any], ans_obj.get("valid_refs") or []))
                rec["invalid_citation_count"] = len(
                    cast(list[Any], ans_obj.get("invalid_refs") or [])
                )
            recomputed_by_variant[vname].append(rec)

        stored_variants = cast(dict[str, dict[str, Any]], stored_summary.get("variants") or {})
        for vname, rows in recomputed_by_variant.items():
            re_agg = aggregate_variant_metrics(rows, ks=ks)
            st_agg = stored_variants.get(vname)
            if st_agg is None:
                mismatches.append(f"Variant {vname} missing in stored summary.json")
                continue
            check_keys = ["mrr", "answerable_questions", "unanswerable_questions"]
            for k in ks:
                for m in ("hit", "recall", "precision", "block_hit", "page_hit", "doc_hit"):
                    check_keys.append(f"{m}@{k}")
            for ck in check_keys:
                if abs(float(re_agg.get(ck, 0.0)) - float(st_agg.get(ck, 0.0))) > 1e-6:
                    mismatches.append(
                        f"Variant {vname} metric {ck} mismatch: "
                        f"stored={st_agg.get(ck)} vs recomputed={re_agg.get(ck)}"
                    )

        # Deterministic sample audit of N questions (V14)
        all_items = [r for rows in recomputed_by_variant.values() for r in rows]
        rng = random.Random(seed)
        chosen = rng.sample(all_items, min(sample, len(all_items))) if sample > 0 else []
        samples = [
            RescoreSampleItem(
                variant=str(item["variant"]),
                qid=str(item["qid"]),
                top_blocks=[
                    {
                        "rank": b["rank"],
                        "doc_slug": b.get("doc_slug"),
                        "page_no": b["page_no"],
                        "block_id": b["block_id"],
                    }
                    for b in cast(list[dict[str, Any]], item["blocks"])[:5]
                ],
                metrics={
                    k: v
                    for k, v in item.items()
                    if k not in ("variant", "qid", "blocks", "has_answer")
                },
            )
            for item in chosen
        ]

        return RescoreResultDTO(
            run_dir=str(run_dir),
            sha256_verified=sha_ok,
            summary_matches=len(mismatches) == 0,
            mismatches=mismatches,
            samples=samples,
        )
