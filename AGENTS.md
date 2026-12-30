# AGENTS.md

Use **PaperReed** for the product and `paperreed` for the Python package, CLI, and Compose project.

## Context Pointers

- **System Architecture (`docs/architecture.md`)**: Authoritative baseline for the 10 architectural invariants, PostgreSQL `FORCE RLS` tenant isolation, module boundaries (`import-linter`), deployment topology, and CI quality gates.
- **Architecture Decisions (`docs/decisions.md`)**: Read before changing PDF parsers, `DocumentBlock` IR / anchoring, retrieval indexing, translation pipelines, or scope boundaries.
- **Product Roadmap (`docs/roadmap.md`)**: Current v0.1 baseline and v0.2+ extension seams (`AGENTS.md` hierarchy, `SKILL.md`, MCP server, external Harness, code repo alignment, LaTeX workspace).
- **Frontend Design System (`DESIGN.md`)**: Read before creating or styling UI screens, components, or theme tokens (paired with `frontend/src/shared/styles/theme.css` and `frontend/src/shared/ui/`).
- **Parser Benchmark (`spikes/pdf_parser_benchmark/REPORT.md`)**: Empirical comparison behind the L0/L1 parser choices.

## Architectural Invariants

- **Tenant boundary**: Enforce `user_id` scoping inside every query, file stream, BM25/vector index filter, Agent tool, citation resolver, and background task. Admin privileges manage accounts and diagnostics only.
- **Scope & history sanitization**: Restrict retrieval and page reads to the turn's explicit `allowed_doc_ids`. When `allowed_doc_ids` shrinks mid-session, strip or mask evidence from out-of-scope documents in prior turns before prompting the model; expand to the user's full library only inside explicit `recommend_library_papers` calls.
- **Zero-wait ingestion**: Persist raw PDFs (`FILE_SAVED`) for immediate reading and metadata editing; run L0/L1 parsing, indexing, AI summary, and full-text translation as independent retryable background tasks.
- **Dual-grounded `DocumentBlock` IR**: Anchor selections, citations, translations, and annotations on structured `DocumentBlock` nodes paired with physical PDF `(page_no, bbox)` coordinates and cropped region image fallbacks; render PDF locates via Canvas bounding-box overlays.
- **Decoupled core services**: Expose ingestion, parsing, hybrid retrieval, citation resolution, and note persistence as standalone service interfaces callable identically by Web UI, Agent tools, and the `EXP-001` evaluation CLI on a CPU-only Docker Compose stack.

## Git & Delivery Workflow

- **Agent-managed Git**: The agent owns local git operations (staging and committing with clear conventional commit messages after passing all quality gates). Never push to remote unless explicitly requested.
- **Ephemeral UAT Sandbox**: Run `mise run sandbox` (or `./scripts/sandbox.sh`, with `--scenario empty`, `--offline`, `--open`, or `clean`) for zero-side-effect manual testing against live local code and an in-memory tmpfs PostgreSQL container. Whenever you add or modify core domain models, APIs, or workflows, update `backend/src/paperreed/cli/sandbox.py` and keep `backend/tests/acceptance/test_sandbox_seed.py` green so the manual testing fixture never drifts.
