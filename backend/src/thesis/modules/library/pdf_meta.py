from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pymupdf as fitz  # type: ignore[import-untyped]

_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_GENERIC_TITLES = frozenset({"untitled", "microsoft word", "document", "slide 1", "paper"})


@dataclass(frozen=True, slots=True)
class FastPdfMetadata:
    title: str
    authors: list[str]
    year: int | None
    page_count: int | None
    corrupt: bool


def _clean_filename_title(filename: str) -> str:
    stem = Path(filename).stem
    cleaned = re.sub(r"[_\-]+", " ", stem).strip()
    return cleaned or "Untitled Paper"


def _parse_authors(raw: str) -> list[str]:
    if not raw.strip():
        return []
    parts = re.split(r"\s*(?:;|,| and |&)\s*", raw.strip())
    return [p.strip() for p in parts if p.strip()][:20]


def _extract_year(raw: str) -> int | None:
    m = _YEAR_RE.search(raw)
    if not m:
        return None
    yr = int(m.group(1))
    return yr if 1900 <= yr <= 2100 else None


def _guess_first_page_title(page: Any) -> str | None:
    try:
        raw_dict = cast(dict[str, Any], page.get_text("dict"))
    except Exception:
        return None
    blocks = cast(list[dict[str, Any]], raw_dict.get("blocks", []))
    best_size = 0.0
    candidates: list[tuple[float, float, str]] = []
    for block in blocks:
        if block.get("type") != 0:
            continue
        for line in cast(list[dict[str, Any]], block.get("lines", [])):
            spans = cast(list[dict[str, Any]], line.get("spans", []))
            if not spans:
                continue
            text = "".join(str(s.get("text", "")) for s in spans).strip()
            if len(text) < 4 or text.lower().startswith("arxiv:"):
                continue
            max_span_size = max(float(s.get("size", 0.0)) for s in spans)
            y0 = float(cast(list[float], line.get("bbox", [0, 0, 0, 0]))[1])
            candidates.append((max_span_size, y0, text))
            if max_span_size > best_size:
                best_size = max_span_size
    if best_size <= 0.0:
        return None
    threshold = best_size * 0.92
    top_lines = [c for c in candidates if c[0] >= threshold]
    top_lines.sort(key=lambda item: item[1])
    joined = " ".join(item[2] for item in top_lines[:3]).strip()
    return joined[:300] if len(joined) >= 4 else None


def extract_fast_pdf_metadata(pdf_path: Path, *, fallback_filename: str) -> FastPdfMetadata:
    """Quick (<200ms) metadata extraction at upload time without blocking reading."""
    fallback_title = _clean_filename_title(fallback_filename)
    try:
        doc: Any = fitz.open(str(pdf_path))
    except Exception:
        return FastPdfMetadata(
            title=fallback_title,
            authors=[],
            year=None,
            page_count=None,
            corrupt=True,
        )

    try:
        page_count = len(doc)
        meta = cast(dict[str, Any], doc.metadata or {})
        meta_title = str(meta.get("title") or "").strip()
        meta_author = str(meta.get("author") or "").strip()
        meta_date = str(meta.get("creationDate") or meta.get("modDate") or "")

        title = meta_title
        if not title or title.lower() in _GENERIC_TITLES or title.lower().endswith(".pdf"):
            if page_count > 0:
                guessed = _guess_first_page_title(doc[0])
                title = guessed or fallback_title
            else:
                title = fallback_title

        authors = _parse_authors(meta_author)
        year = _extract_year(meta_date) or _extract_year(fallback_filename)
        return FastPdfMetadata(
            title=title[:500],
            authors=authors,
            year=year,
            page_count=page_count,
            corrupt=False,
        )
    except Exception:
        return FastPdfMetadata(
            title=fallback_title,
            authors=[],
            year=None,
            page_count=None,
            corrupt=True,
        )
    finally:
        doc.close()
