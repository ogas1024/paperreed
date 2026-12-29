from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

RESOLVER_VERSION = "anchor_resolver_v1"

_LATEX_CMD_RE = re.compile(r"\\[a-zA-Z]+(?:\*?)\s*")
_HYPHEN_BREAK_RE = re.compile(r"-\s*\n\s*")
_WHITESPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class ResolvableBlock:
    block_id: UUID
    page_no: int
    order_index: int
    bbox: list[float]
    text_en: str


@dataclass(frozen=True, slots=True)
class QuoteResolution:
    precision: Literal["exact", "block", "page", "unresolved"]
    block_id: UUID | None
    start_offset: int | None
    end_offset: int | None
    score: float


def normalize_for_match(text: str) -> tuple[str, list[int]]:
    """Normalize text (NFKC, de-hyphenate, strip simple LaTeX commands, collapse spaces)
    while tracking a mapping from each normalized char index back to the original code-point index.
    """
    nfkc = unicodedata.normalize("NFKC", text)
    # Build (char, orig_idx) pairs; approximate orig_idx safely within len(text)
    max_orig = max(len(text) - 1, 0)
    # Fast path: when NFKC preserves length, exact 1:1 mapping; else clamp proportionally
    pairs: list[tuple[str, int]] = []
    scale = (len(text) / len(nfkc)) if nfkc else 1.0
    for idx, ch in enumerate(nfkc):
        orig_idx = idx if len(nfkc) == len(text) else min(int(idx * scale), max_orig)
        pairs.append((ch, orig_idx))

    # Strip end-of-line hyphenation & LaTeX formatting tokens on string view while preserving map
    raw_str = "".join(ch for ch, _ in pairs)
    masked = [True] * len(pairs)
    for m in _HYPHEN_BREAK_RE.finditer(raw_str):
        for i in range(m.start(), m.end()):
            masked[i] = False
    for m in _LATEX_CMD_RE.finditer(raw_str):
        for i in range(m.start(), m.end()):
            masked[i] = False

    out_chars: list[str] = []
    out_map: list[int] = []
    in_space = False
    for i, (ch, orig_idx) in enumerate(pairs):
        if not masked[i]:
            continue
        if ch in ("{", "}", "$"):
            continue
        if ch.isspace():
            if not out_chars or in_space:
                continue
            out_chars.append(" ")
            out_map.append(orig_idx)
            in_space = True
        else:
            out_chars.append(ch.casefold())
            out_map.append(orig_idx)
            in_space = False

    if out_chars and out_chars[-1] == " ":
        out_chars.pop()
        out_map.pop()

    return "".join(out_chars), out_map


def _normalize_plain(text: str) -> str:
    norm, _ = normalize_for_match(text)
    return norm


def _token_overlap_score(needle: str, haystack: str) -> float:
    n_toks = {t for t in _WHITESPACE_RE.split(needle) if len(t) >= 2}
    if not n_toks:
        return 0.0
    h_toks = {t for t in _WHITESPACE_RE.split(haystack) if len(t) >= 2}
    if not h_toks:
        return 0.0
    return len(n_toks & h_toks) / len(n_toks)


def resolve_quote_in_blocks(
    blocks: list[ResolvableBlock],
    *,
    page_no: int,
    quote: str,
    prefix: str = "",
    suffix: str = "",
) -> QuoteResolution:
    """Resolve a (page_no, quote) gold reference or anchor onto a target revision's blocks.

    Follows Architecture §5.2 & §7.1:
    - Filter candidates on target page (plus adjacent +-2 blocks in reading order).
    - Exact normalized substring match (disambiguated with prefix/suffix if repeated) -> exact.
    - High token-overlap match (>= 0.80 and >= 0.20 ahead of runner-up) -> block.
    - Target page exists -> page.
    - Otherwise -> unresolved.
    """
    page_blocks = [b for b in blocks if b.page_no == page_no]
    if not page_blocks:
        return QuoteResolution(
            precision="unresolved", block_id=None, start_offset=None, end_offset=None, score=0.0
        )

    order_indices = {b.order_index for b in page_blocks}
    min_ord = min(order_indices) - 2
    max_ord = max(order_indices) + 2
    candidates = [
        b for b in blocks if b.page_no == page_no or (min_ord <= b.order_index <= max_ord)
    ]

    norm_quote = _normalize_plain(quote)
    if not norm_quote:
        return QuoteResolution(
            precision="page", block_id=None, start_offset=None, end_offset=None, score=0.0
        )

    norm_prefix = _normalize_plain(prefix)
    norm_suffix = _normalize_plain(suffix)

    exact_hits: list[tuple[ResolvableBlock, int, int, float]] = []
    for blk in candidates:
        norm_text, idx_map = normalize_for_match(blk.text_en)
        if not norm_text:
            continue
        start = 0
        while True:
            pos = norm_text.find(norm_quote, start)
            if pos == -1:
                break
            end = pos + len(norm_quote)
            ctx_bonus = 0.0
            if norm_prefix and norm_text[max(0, pos - len(norm_prefix) - 4) : pos].endswith(
                norm_prefix
            ):
                ctx_bonus += 0.5
            if norm_suffix and norm_text[end : end + len(norm_suffix) + 4].startswith(norm_suffix):
                ctx_bonus += 0.5
            if blk.page_no == page_no:
                ctx_bonus += 0.2
            orig_start = idx_map[pos] if pos < len(idx_map) else 0
            orig_end = (
                (idx_map[end - 1] + 1) if end > 0 and (end - 1) < len(idx_map) else len(blk.text_en)
            )
            exact_hits.append((blk, orig_start, orig_end, 1.0 + ctx_bonus))
            start = pos + 1

    if len(exact_hits) == 1:
        blk, s_off, e_off, _ = exact_hits[0]
        return QuoteResolution(
            precision="exact",
            block_id=blk.block_id,
            start_offset=s_off,
            end_offset=e_off,
            score=1.0,
        )
    if len(exact_hits) > 1:
        exact_hits.sort(key=lambda x: x[3], reverse=True)
        if exact_hits[0][3] > exact_hits[1][3]:
            blk, s_off, e_off, _ = exact_hits[0]
            return QuoteResolution(
                precision="exact",
                block_id=blk.block_id,
                start_offset=s_off,
                end_offset=e_off,
                score=1.0,
            )

    # Overlap fallback (prefer blocks on exact target page)
    scored: list[tuple[ResolvableBlock, float]] = []
    for blk in page_blocks:
        norm_text = _normalize_plain(blk.text_en)
        if not norm_text:
            continue
        ov = _token_overlap_score(norm_quote, norm_text)
        if ov > 0.0:
            scored.append((blk, ov))
    scored.sort(key=lambda x: x[1], reverse=True)
    if scored:
        top_blk, top_score = scored[0]
        runner_up = scored[1][1] if len(scored) > 1 else 0.0
        if top_score >= 0.80 and (top_score - runner_up) >= 0.20:
            return QuoteResolution(
                precision="block",
                block_id=top_blk.block_id,
                start_offset=None,
                end_offset=None,
                score=round(top_score, 4),
            )

    return QuoteResolution(
        precision="page",
        block_id=None,
        start_offset=None,
        end_offset=None,
        score=round(scored[0][1], 4) if scored else 0.0,
    )
