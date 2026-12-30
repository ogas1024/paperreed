# Architecture Decision Records (ADR)

This document summarizes the key technical and product-boundary decisions that shape PaperReed.

---

## ADR-001: Dual-Grounded `DocumentBlock` IR Instead of PDF Text-Layer Manipulation

- **Context**: Raw PDFs are glyph-coordinate streams without reliable paragraph, column, table, or math semantics. Building bilingual alignment, LaTeX copy, selection anchoring, and annotations directly on `PDF.js` text `<span>` layers breaks across columns, pages, and formulas.
- **Decision**: Parse papers into an ordered `DocumentBlock` intermediate representation (headings, paragraphs, LaTeX equations, figures/tables, captions) where every block carries physical `(page_no, bbox)` coordinates and optional cropped region images.
  - **Structured Reader**: Handles reading, bilingual toggle, LaTeX copy, selection quotes, annotations, and Quick Chat anchors.
  - **PDF Reader**: Stays clean — renders pages via `PDF.js` Canvas and draws rectangular BBox highlight overlays for locate jumps.
  - **Dual-Grounded Anchors**: Every anchor stores both `(block_id, start_offset, end_offset, text_quote)` and `(page_no, bbox)` so citations and annotations remain resolvable across parse revisions.
- **Trade-off**: Requires maintaining a projection solver (`anchor_projections`) when L1 replaces L0 blocks, but keeps PDF rendering 100% faithful and avoids fragile DOM hacking.

---

## ADR-002: Two-Tier Pluggable PDF Parsing (L0 Local CPU + L1 Remote Structured APIs)

- **Context**: PaperReed targets lightweight CPU-only self-hosting (no GPU). Running heavy vision-language layout/OCR models locally on CPU causes minutes-long latency and OOM failures, while relying exclusively on remote APIs breaks offline readability.
- **Decision**: Split parsing behind `DocumentParserProvider`:
  - **L0 (`PyMuPDF`)**: Runs locally in ~1–3s with zero external dependencies, immediately unlocking structured blocks, cropped figures, and BM25/vector indexing.
  - **L1 (`MinerU v4 vlm` primary, `PaddleOCR-VL-1.8` failover)**: Runs asynchronously via remote APIs when user credentials are configured, upgrading formulas, tables, and reading order atomically via `parse_revisions`. (See [spikes/pdf_parser_benchmark/REPORT.md](../spikes/pdf_parser_benchmark/REPORT.md).)
- **Trade-off**: L1 uploads PDFs to the user-configured remote parser; users are explicitly informed in Settings and can stay fully local on L0.

---

## ADR-003: Exact pgvector Scan + Per-Scope Pure-Python BM25

- **Context**: Academic libraries per user typically contain tens to thousands of papers (at most ~25k chunks in an authorized scope). Static global BM25 matrices leak IDF statistics from out-of-scope or trashed papers; HNSW approximate indexes suffer recall drops under strict `user_id` + `allowed_doc_ids` filtering.
- **Decision**:
  - Store normalized term frequencies in `chunks.lex_terms` and compute exact BM25 (`N`, `df`, `avgdl`) dynamically over the turn's authorized chunk set, caching immutable `chunk_set_id` inverted maps in memory.
  - Run exact pgvector cosine similarity scans within the authorized subset, namespaced by `embedding_spaces` to support arbitrary embedding dimensions and clean model migrations.
- **Trade-off**: Memory cache is bounded (192 MiB) and tailored to single-user / small-team scale; very large multi-million-chunk corpora would require a dedicated search engine.

---

## ADR-004: PostgreSQL Task Queue with Dedicated `worker` Process

- **Context**: PDF cropping, tokenization, chunking, and remote L1 polling are CPU-heavy or long-running. Running them inside FastAPI `lifespan` coroutines stalls interactive reading and lacks crash recovery; adding Redis/Celery bloats single-host deployment.
- **Decision**: Use a PostgreSQL `background_tasks` table consumed by a separate `worker` process via `FOR UPDATE SKIP LOCKED`, 90s leases, heartbeats, and fencing tokens.
- **Trade-off**: Slightly higher polling overhead than an in-memory broker, in exchange for single-transaction enqueueing, zero extra infrastructure, and single-command `pg_dump` backups.

---

## ADR-005: Separate AI Structured Summaries from Free-Form Markdown Notes

- **Context**: Merging AI-generated reading summaries with personal research notes forces users into rigid forms and risks overwriting manual edits when regenerating summaries.
- **Decision**: Keep two distinct artifacts per paper:
  - **AI Summary (`DOC-002`)**: Structured 5-section overview on the Details page for fast triage, with overwrite guards protecting user edits.
  - **Markdown Notes (`NTE-001`)**: Real `.md` files on disk (Obsidian-compatible Markdown + LaTeX) owned by the paper or project; Agent changes always go through an explicit draft proposal and user confirmation.

---

## ADR-006: Pinned Quick Chat, Project Isolation, and Scope-Shrink History Sanitization

- **Context**: In-context paper reading requires fast side-by-side Q&A without polluting permanent chat history, while multi-paper research needs persistent project instructions and strict evidence boundaries.
- **Decision**:
  - **Quick Chat**: Shares the full backend Agent & evidence ledger, stays pinned while scrolling/checking formulas, and can be promoted to a full session on demand.
  - **Projects**: Reference library papers live (never duplicating PDFs), isolate project sessions/notes, and only expand to the user's full library on explicit `recommend_library_papers` calls.
  - **Scope Shrink**: Whenever `allowed_doc_ids` narrows mid-session, `PromptAssembler` masks prior turns whose authorized set is not a subset of the new scope, preventing cross-turn leakage from removed papers.

---

## ADR-007: AGPL-3.0-or-Later Licensing

- **Context**: The L0 parser directly depends on `PyMuPDF` (`AGPL-3.0-or-later`).
- **Decision**: Release PaperReed under `AGPL-3.0-or-later` ([LICENSE](../LICENSE)) for clean license compatibility while keeping `DocumentParserProvider` decoupled so alternative permissive PDF backends can be swapped in if needed later.
