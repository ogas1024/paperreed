# PaperReed System Architecture

PaperReed is a self-hosted academic literature workbench designed for single-host CPU deployment (Docker Compose, no GPU, no Redis) with strict multi-tenant isolation, verifiable citation grounding, and reproducible retrieval evaluation.

---

## 1. Architectural Invariants

Every API endpoint, background worker, Agent tool, and CLI command must preserve these ten invariants:

| # | Invariant | Enforcement Mechanism |
|---|---|---|
| I1 | **Dual-layer tenant isolation** | Application queries run inside `TenantSession(actor)` setting `app.user_id`; business tables enforce `ENABLE + FORCE ROW LEVEL SECURITY` with composite `(user_id, parent_id)` foreign keys. |
| I2 | **Immutable source PDFs & zero-wait reading** | Raw PDFs are persisted read-only (`FILE_SAVED`) for immediate viewing and metadata editing; L0/L1 parsing, indexing, AI summary, and full-text translation run as retryable background tasks. |
| I3 | **Versioned immutable parse revisions** | `parse_revisions` + atomic `documents.active_revision_id` switching; blocks, chunks, and embeddings attach to a revision and are never mutated in place. |
| I4 | **Anchor identity decoupled from parse revisions** | `anchors` store original physical `(page_no, bbox)` and quote metadata; active-revision coordinates are recomputable `anchor_projections`, so PDF locate never degrades. |
| I5 | **Server-computed turn scope snapshot** | `ScopeResolver` snapshots `chat_turns.allowed_doc_ids` and pinned revisions (`turn_documents`); Agent tools intersect requested IDs with the turn scope. |
| I6 | **History sanitization on scope shrink** | `PromptAssembler` is the sole LLM request builder. If a prior turn's authorized set is not a subset of the current turn's set, its assistant output and tool results are masked before prompting. |
| I7 | **Turn-local evidence ledger** | `turn_evidence` assigns `[n]` citation indices per turn; `CitationValidator` strips fabricated or cross-turn indices outside the ledger. |
| I8 | **Disk `.md` files as note source of truth** | Reads reconcile file hashes automatically; writes use `If-Match` optimistic locking and atomic file replacement; Agent writes require explicit user approval of a draft proposal. |
| I9 | **Explicit degradation** | Each turn records `retrieval_mode_actual`; missing embeddings in any authorized document downgrade the turn to `bm25_only` with visible UI indication. |
| I10 | **Shared service core across Web, Agent, and CLI** | Web routes, Agent tools, and the `EXP-001` evaluation CLI invoke the same service interfaces under the same tenant boundary. |

---

## 2. Technology Stack

- **Backend**: Python 3.13 (`uv`), FastAPI, Pydantic v2, SQLAlchemy 2.0, `psycopg` 3, Alembic, `ruff`, `pyright` (strict), `import-linter`, `pytest`.
- **Database**: PostgreSQL 17 + `pgvector` (`pgvector/pgvector:pg17`, `C.UTF-8` locale for `pg_trgm`).
  - **Vector search**: Exact in-database scan scoped to authorized documents (`chunk_embeddings` + `embedding_spaces`), avoiding HNSW filtered-recall loss.
  - **Lexical search**: Pure-Python BM25 computed over the exact authorized chunk set (`chunks.lex_terms`), cached per immutable `chunk_set_id`, paired with a bilingual analyzer (`bilingual-v1`: NFKC + `jieba` + English/hyphen/Snowball stems + LaTeX cleanup).
  - **Tokenization**: `tiktoken` (`cl100k_base`) baked into the container image (`TIKTOKEN_CACHE_DIR`) for offline determinism.
- **PDF Parsing**: L0 local CPU fallback (`PyMuPDF`) + L1 pluggable remote structured parsers (`MinerU v4 vlm` primary, `PaddleOCR-VL-1.8` failover) behind `DocumentParserProvider`.
- **Background Queue**: PostgreSQL `background_tasks` table with `FOR UPDATE SKIP LOCKED`, 90s leases, fencing tokens, and an independent `worker` process.
- **Frontend**: React 19, TypeScript (strict), Vite, React Router, TanStack Query v5, Zustand, Tailwind v4, `pdfjs-dist` (Canvas + BBox overlay), CodeMirror 6, KaTeX.
- **API Contract**: FastAPI OpenAPI schema (`contracts/openapi.json`) → `openapi-typescript` (`frontend/src/shared/api/generated/schema.d.ts`), verified in CI for zero drift.

---

## 3. Deployment Topology

```mermaid
flowchart LR
    UI["Browser SPA<br/>(React / PDF.js / CodeMirror)"]
    subgraph Host["Single Host · Docker Compose"]
        API["api (FastAPI + static SPA)<br/>127.0.0.1:8000"]
        WK["worker (async jobs)"]
        MIG["migrate (one-shot alembic)"]
        DB[("db (PostgreSQL 17 + pgvector)")]
        VOL[("/data volume<br/>PDFs · crops · translations · .md notes")]
        OPS["ops (on-demand CLI)<br/>admin / backup / restore / eval"]
    end
    EXT["External APIs (user-configured)<br/>arXiv · MinerU · Paddle · LLM / Embedding / Reranker"]

    UI <-->|"HTTPS reverse proxy"| API
    API <--> DB
    WK <--> DB
    MIG --> DB
    API <--> VOL
    WK <--> VOL
    OPS <--> DB
    OPS <--> VOL
    API -.-> EXT
    WK -.-> EXT
```

- All runtime containers run as non-root (`paperreed`, UID `10001`).
- `db` is never exposed on the host network; `api` binds `127.0.0.1:8000` behind an HTTPS reverse proxy passing `Host`, `X-Forwarded-For`, and `X-Forwarded-Proto` with SSE buffering disabled.
- `APP_MASTER_KEY` (AES-256-GCM credential encryption) and `APP_SESSION_SECRET` (HMAC-SHA256 session token digests) are injected via `.env` and excluded from backups.

---

## 4. Backend Module Layout & Boundaries

```text
backend/src/paperreed/
  core/        config, db (TenantSession), storage (TenantStorage), crypto, network, backup, logging
  modules/
    identity/      auth, sessions, users, admin diagnostics, model credentials
    library/       documents, uploads, arXiv import, folders, tags, lifecycle, BibTeX export
    parsing/       DocumentParserProvider (L0/MinerU/Paddle), parse revisions, page crops
    anchoring/     anchors, projection resolver, annotations
    indexing/      chunking, bilingual analyzer, BM25 cache, embeddings
    retrieval/     BM25 / Vector / Hybrid retrieval, query expansion, reranking
    chat/          sessions, turns, ScopeResolver, PromptAssembler, evidence ledger, SSE
    agent/         ToolRegistry (10 tools), AgentRuntime, fixed-RAG runner
    projects/      research projects, memberships, library paper recommendations
    notes/         disk-backed Markdown notes, proposals, AI structured summaries
    translation/   full-text block translation, selection translation, exports
    tasks/         task queue, leases, retries, status projection
    evaluation/    EXP-001 corpus freeze, benchmark runner, offline metric recomputation
  api/         thin FastAPI routers & SSE endpoints
  worker/      background worker entrypoint
  cli/         `paperreed` management & evaluation CLI
```

Boundary rules (enforced by `import-linter` in CI):
1. `core/` never imports `modules/`, `api/`, `worker/`, or `cli/`.
2. Modules never import `api/`, `worker/`, or `cli/`.
3. Cross-module calls go through `modules.<name>.service` only — never another module's `repo.py` or `models.py`.

---

## 5. Security & Tenant Isolation

- **Database roles**: `paperreed_app` (non-owner, `NOBYPASSRLS`) serves `api` and `worker`; `paperreed_ops` (`NOLOGIN BYPASSRLS`) owns narrowly scoped `SECURITY DEFINER` functions (`claim_tasks`, `ops_task_stats`); schema migrations use the admin role during `migrate` only.
- **Auth & CSRF**: Argon2id password hashing, `HttpOnly; SameSite=Lax; Secure` session cookies, double-submit `X-CSRF-Token` + `Origin` check on mutating requests, per-(username, IP) login rate limiting, and `session_epoch` invalidation on logout/deactivation.
- **File storage**: `TenantStorage` derives paths from database records, enforces root confinement, rejects symlinks, and serves `Cache-Control: private, no-store` with `Range` support for PDFs.
- **Outbound SSRF guard**: User-supplied model/parser URLs reject loopback and private IP ranges by default (`OUTBOUND_ALLOW_PRIVATE=false`).

---

## 6. Quality Gates

Every PR and release runs the full check suite in [.github/workflows/ci.yml](../.github/workflows/ci.yml):

- **Backend**: `ruff check`, `pyright` (strict), `lint-imports`, `paperreed contracts export --check`, and `pytest` (unit, integration, and `V01`–`V14` acceptance tests against PostgreSQL 17 + `pgvector`).
- **Frontend**: `pnpm run api:check`, `typecheck`, `lint`, `test:unit`, and `build`.
- **Container**: Multi-stage Docker build smoke test.
