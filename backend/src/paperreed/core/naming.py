from __future__ import annotations

import re
import unicodedata
from uuid import UUID

from paperreed.core.storage import DomainError

_FORBIDDEN_CHARS_RE = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]+')
_WHITESPACE_RE = re.compile(r"\s+")
_WINDOWS_RESERVED = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
_NEW_ARXIV_RE = re.compile(r"^(?P<id>\d{4}\.\d{4,5})(?P<ver>v\d+)?$", re.IGNORECASE)
_OLD_ARXIV_RE = re.compile(
    r"^(?P<id>[a-z\-]+(?:\.[a-z\-]+)?/\d{7})(?P<ver>v\d+)?$",
    re.IGNORECASE,
)
_ARXIV_URL_RE = re.compile(
    r"^(?:https?://)?(?:www\.|export\.)?arxiv\.org/(?:abs|pdf|html)/(?P<rest>[^\s?#]+)",
    re.IGNORECASE,
)


def _truncate_utf8(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    truncated = encoded[:max_bytes]
    return truncated.decode("utf-8", errors="ignore").rstrip(" ._-")


def sanitize_filename_prefix(raw: str, *, max_bytes: int = 80) -> str:
    """Sanitize a human-friendly prefix per Architecture §8."""
    normalized = unicodedata.normalize("NFC", raw or "")
    cleaned = _FORBIDDEN_CHARS_RE.sub("-", normalized)
    cleaned = _WHITESPACE_RE.sub("-", cleaned).strip(" .-")
    cleaned = re.sub(r"-{2,}", "-", cleaned)
    cleaned = _truncate_utf8(cleaned, max_bytes)
    if not cleaned or cleaned.upper() in _WINDOWS_RESERVED:
        return "untitled"
    return cleaned


def make_storage_dir_name(username: str, user_id: UUID) -> str:
    prefix = sanitize_filename_prefix(username, max_bytes=40)
    return f"{prefix}--{user_id}"


def make_document_slug(year: int | None, title: str, doc_id: UUID) -> str:
    year_part = f"{year}-" if year else ""
    prefix = sanitize_filename_prefix(f"{year_part}{title}", max_bytes=80)
    return f"{prefix}--{doc_id}"


def generate_citation_key(
    *,
    authors: list[str],
    year: int | None,
    title: str,
    existing_keys: set[str],
    doc_id: UUID,
) -> str:
    """Generate a stable, human-readable citation key unique within the user's library."""
    author_token = "paper"
    if authors:
        first = authors[0].strip()
        if "," in first:
            surname = first.split(",", 1)[0].strip()
        else:
            parts = first.split()
            surname = parts[-1] if parts else first
        ascii_surname = re.sub(r"[^a-zA-Z0-9]", "", surname).lower()
        if ascii_surname:
            author_token = ascii_surname[:20]

    year_token = str(year) if year else "nd"
    words = [w.lower() for w in re.findall(r"[A-Za-z0-9]+", title) if len(w) >= 3]
    stop = {"the", "and", "for", "with", "from", "into", "using", "via", "based"}
    title_token = next((w for w in words if w not in stop), "doc")[:16]
    base = f"{author_token}{year_token}{title_token}"

    if base not in existing_keys:
        return base
    for idx in range(2, 100):
        candidate = f"{base}_{idx}"
        if candidate not in existing_keys:
            return candidate
    return f"{base}_{str(doc_id).split('-', 1)[0]}"


def canonicalize_arxiv_id(raw: str) -> str:
    """Accept an arXiv URL or bare ID and return canonical ID without version suffix."""
    text = raw.strip()
    if not text:
        raise DomainError("INVALID_ARXIV_ID", "Empty arXiv identifier", status_code=400)

    url_match = _ARXIV_URL_RE.match(text)
    if url_match:
        text = url_match.group("rest")
    if text.lower().startswith("arxiv:"):
        text = text[6:].strip()
    if text.lower().endswith(".pdf"):
        text = text[:-4]
    text = text.strip("/")

    new_match = _NEW_ARXIV_RE.match(text)
    if new_match:
        return new_match.group("id")

    old_match = _OLD_ARXIV_RE.match(text)
    if old_match:
        return old_match.group("id").lower()

    raise DomainError(
        "INVALID_ARXIV_ID",
        f"Unrecognized arXiv identifier: {raw!r}",
        status_code=400,
    )
