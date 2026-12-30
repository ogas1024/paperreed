# AGENTS.md

Use **PaperReed** for the product and `paperreed` for the Python package, CLI and Compose project.

## Context Pointers

- **Milestone-1 SRS (`docs/需求分析/毕设需求规格说明书.md`)**: Authoritative contract when designing schemas, APIs, UI state machines, Agent tools, acceptance tests (`V01`–`V14`), or evaluation CLI (`EXP-001`).
- **System Architecture & Data Model (`docs/架构与选型/系统架构与数据模型设计.md`)**: Finalized implementation baseline (10 invariants §0, RLS §3, 38-table DDL §4, protocols §5–§6, EXP-001 §7, quality gates §10, and S1–S5 slice plan §11).
- **Architecture Decisions (`docs/需求分析/需求决策与演进记录.md`)**: Read before choosing PDF parsers, translation pipelines, chunk-to-block mappings, or scope boundaries.
- **Long-Term PRD (`docs/需求分析/完整产品需求.md`)**: Consult only when designing extension seams for Milestone 2 (`AGENTS.md` hierarchy, `SKILL.md`, MCP server, external Harness, code repo L4, LaTeX workspace).
- **Frontend Design System (`DESIGN.md`)**: Read before creating or styling UI screens, components, or theme tokens (paired with `frontend/src/shared/styles/theme.css` and `frontend/src/shared/ui/`).

Treat local research notes, original interviews and archived drafts as read-only. Follow the SRS when requirements conflict.

## Architectural Invariants

- **Tenant boundary**: Enforce `user_id` scoping inside every query, file stream, BM25/vector index filter, Agent tool, citation resolver, and background task. Admin privileges manage accounts and diagnostics only.
- **Scope & history sanitization**: Restrict retrieval and page reads to the turn's explicit `allowed_doc_ids`. When `allowed_doc_ids` shrinks mid-session, strip or mask evidence from out-of-scope documents in prior turns before prompting the model; expand to the user's full library only inside explicit `recommend_library_papers` calls.
- **Zero-wait ingestion**: Persist raw PDFs (`FILE_SAVED`) for immediate reading and metadata editing; run L0/L1 parsing, indexing, AI summary, and full-text translation as independent retryable background tasks.
- **Dual-grounded `DocumentBlock` IR**: Anchor selections, citations, translations, and annotations on structured `DocumentBlock` nodes paired with physical PDF `(page_no, bbox)` coordinates and cropped region image fallbacks; render PDF locates via Canvas bounding-box overlays.
- **Decoupled core services**: Expose ingestion, parsing, hybrid retrieval, citation resolution, and note persistence as standalone service interfaces callable identically by Web UI, Agent tools, and the `EXP-001` evaluation CLI on a CPU-only Docker Compose stack.

## Git & Delivery Workflow

- **Agent-managed Git**: The agent owns all local git operations (staging, committing with clear conventional commit messages after each verified slice passes all §10 quality gates); the user only steers slice cadence. Never push to remote unless explicitly requested.
