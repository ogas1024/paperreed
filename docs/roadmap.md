# Product Capabilities & Roadmap

PaperReed is an academic literature workbench centered around source-grounded reading, bilingual alignment, research projects, and verifiable Agent assistance.

## Core Principles

1. **User data ownership**: PDFs, Markdown notes, translations, and exports stay in open, portable formats.
2. **Primary-source grounding**: Claims about paper content always anchor back to the original paper rather than translations, personal hypotheses, or unverified model memory.
3. **Offline-first baseline**: Without any external LLM or parser configured, PaperReed remains a complete PDF library, reader, and Markdown note workspace.
4. **Lightweight CPU self-hosting**: Single Docker Compose stack, no GPU, no Redis, strict multi-tenant isolation.
5. **Swappable components**: LLM, Embedding, Reranker, PDF parsers, and Agent runtime sit behind narrow service interfaces.

---

## Current Baseline (v0.1)

- **Identity & Multi-Tenant Isolation**: Admin/user roles, Argon2id + HttpOnly cookies + CSRF, PostgreSQL `FORCE RLS`, per-user encrypted model credentials (two-tier LLM + Embedding + optional Reranker).
- **Library & Zero-Wait Ingestion**: Batch PDF upload and arXiv link import, immediate reading upon `FILE_SAVED`, nested collections, tags, reading statuses, stars, archive/trash lifecycle, BibTeX export.
- **Details & Structured Reader**: 5-section AI summary with manual-edit overwrite guard, L0 (`PyMuPDF`) + L1 (`MinerU v4` / `PaddleOCR-VL-1.8`) `DocumentBlock` parsing, PDF.js Canvas with BBox locate overlay, synchronized bilingual view, full-text block translation, and highlights/annotations.
- **Chat, Quick Chat & Agent Runtime**: Pinned Quick Chat with one-click promotion, 10-tool Agent runtime, turn-level `ScopeResolver` + history sanitization, verifiable `[n]` evidence ledger, and citation locate jumps.
- **Research Projects & Notes**: Project instructions, live paper references, explicit library recommendation tool, disk-backed Obsidian-compatible Markdown notes with external-edit hash reconciliation and Agent write proposals.
- **Operations & Evaluation**: Task center, sanitized `.tar.zst` backup/restore CLI, `/api/v1/health` diagnostics, and reproducible `EXP-001` retrieval/RAG/Agent evaluation CLI.

---

## Planned Extensions (v0.2+ / Milestone 2)

The current service layer is intentionally decoupled to support these planned extensions without rewriting core schemas:

- **External Agent Ecosystem**:
  - Expose PaperReed's library, block reader, citations, and notes as an **MCP Server** for external IDEs and coding agents.
  - Optional delegation to external Agent harnesses alongside the built-in runtime.
  - Hierarchical `AGENTS.md` (`User` / `Library` / `Project`) and file-based `SKILL.md` workflows.
- **Code Repository Alignment (L2–L4)**:
  - Attach paper GitHub repositories, index directory/symbol structure, and align paper architecture diagrams/equations against `forward()` implementations with tensor-shape verification.
- **Academic Writing & LaTeX Workspace**:
  - Link a Project to a local LaTeX workspace (`main.tex`, `refs.bib`, `figures/`), distinguish candidate materials from formal citations, and run sentence-level citation verification on drafts.
- **Reader & Knowledge Enhancements**:
  - High-resolution cross-reference popovers (`Fig.`, `Table`, `Eq.`, references), multi-version PDF attachments per entry, session branching/forking, Live Preview Markdown editor with backlinks, and Zotero/browser clipper importers.
