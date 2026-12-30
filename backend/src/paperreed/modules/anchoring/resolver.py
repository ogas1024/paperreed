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
_BBOX_EXPAND_MARGIN = 0.03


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
    max_orig = max(len(text) - 1, 0)
    pairs: list[tuple[str, int]] = []
    scale = (len(text) / len(nfkc)) if nfkc else 1.0
    for idx, ch in enumerate(nfkc):
        orig_idx = idx if len(nfkc) == len(text) else min(int(idx * scale), max_orig)
        pairs.append((ch, orig_idx))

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


def _union_bbox(bbox_list: list[list[float]] | None) -> list[float] | None:
    if not bbox_list:
        return None
    valid = [b for b in bbox_list if len(b) == 4 and b[0] < b[2] and b[1] < b[3]]
    if not valid:
        return None
    return [
        min(b[0] for b in valid),
        min(b[1] for b in valid),
        max(b[2] for b in valid),
        max(b[3] for b in valid),
    ]


def _bboxes_intersect_expanded(a: list[float], b: list[float], margin: float) -> bool:
    if len(a) != 4 or len(b) != 4:
        return False
    ax0 = max(0.0, a[0] - margin)
    ay0 = max(0.0, a[1] - margin)
    ax1 = min(1.0, a[2] + margin)
    ay1 = min(1.0, a[3] + margin)
    return ax0 < b[2] and b[0] < ax1 and ay0 < b[3] and b[1] < ay1


def _bbox_coverage_ratio(anchor_box: list[float], block_box: list[float]) -> float:
    """Fraction of anchor_box area covered by block_box."""
    if len(anchor_box) != 4 or len(block_box) != 4:
        return 0.0
    a_area = max(0.0, anchor_box[2] - anchor_box[0]) * max(0.0, anchor_box[3] - anchor_box[1])
    if a_area <= 1e-9:
        return 0.0
    ix0 = max(anchor_box[0], block_box[0])
    iy0 = max(anchor_box[1], block_box[1])
    ix1 = min(anchor_box[2], block_box[2])
    iy1 = min(anchor_box[3], block_box[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    return min(1.0, inter / a_area)


def _select_candidates(
    blocks: list[ResolvableBlock],
    *,
    page_no: int,
    anchor_bbox: list[float] | None,
) -> tuple[list[ResolvableBlock], list[ResolvableBlock]]:
    """Select candidate blocks per Architecture §5.2:
    same-page blocks intersecting 3%-expanded bbox + +-2 reading-order neighbors.
    Falls back to all same-page blocks (+ +-2 neighbors) if no bbox or no intersection.
    """
    page_blocks = [b for b in blocks if b.page_no == page_no]
    if not page_blocks:
        return [], []

    seed_blocks: list[ResolvableBlock] = []
    if anchor_bbox is not None:
        seed_blocks = [
            b
            for b in page_blocks
            if _bboxes_intersect_expanded(anchor_bbox, b.bbox, _BBOX_EXPAND_MARGIN)
        ]

    if not seed_blocks:
        seed_blocks = page_blocks

    order_indices = {b.order_index for b in seed_blocks}
    expanded_orders: set[int] = set()
    for oi in order_indices:
        for delta in (-2, -1, 0, 1, 2):
            expanded_orders.add(oi + delta)

    candidates = [
        b
        for b in blocks
        if b.order_index in expanded_orders or (anchor_bbox is None and b.page_no == page_no)
    ]
    return page_blocks, candidates


def resolve_quote_in_blocks(
    blocks: list[ResolvableBlock],
    *,
    page_no: int,
    quote: str,
    prefix: str = "",
    suffix: str = "",
    bbox_list: list[list[float]] | None = None,
) -> QuoteResolution:
    """Resolve an anchor or (page_no, quote) gold reference onto a target revision's blocks.

    Follows Architecture §5.2 & §7.1:
    1. Filter candidates: same-page blocks intersecting 3%-expanded bbox + +-2 reading-order blocks.
    2. Exact normalized substring match (disambiguated with prefix/suffix) -> exact.
    3. High coverage match (>= 0.80 and >= 0.20 ahead of runner-up, via token overlap or
       bbox area coverage when quote is empty e.g. pdf_region) -> block.
    4. Target page exists -> page (original bbox preserved).
    5. Otherwise -> unresolved.
    """
    anchor_bbox = _union_bbox(bbox_list)
    page_blocks, candidates = _select_candidates(blocks, page_no=page_no, anchor_bbox=anchor_bbox)
    if not page_blocks:
        return QuoteResolution(
            precision="unresolved", block_id=None, start_offset=None, end_offset=None, score=0.0
        )

    norm_quote = _normalize_plain(quote)
    if norm_quote:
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
                if norm_prefix and norm_text[
                    max(0, pos - len(norm_prefix) - 4) : pos
                ].rstrip().endswith(norm_prefix):
                    ctx_bonus += 0.5
                if norm_suffix and norm_text[end : end + len(norm_suffix) + 4].lstrip().startswith(
                    norm_suffix
                ):
                    ctx_bonus += 0.5
                if blk.page_no == page_no:
                    ctx_bonus += 0.2
                if anchor_bbox is not None:
                    ctx_bonus += 0.1 * _bbox_coverage_ratio(anchor_bbox, blk.bbox)
                orig_start = idx_map[pos] if pos < len(idx_map) else 0
                orig_end = (
                    (idx_map[end - 1] + 1)
                    if end > 0 and (end - 1) < len(idx_map)
                    else len(blk.text_en)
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

        # Text token-overlap fallback (prefer blocks on exact target page)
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
                score=round(top_score, 4),
            )

    # Region/image anchor (empty quote): bbox coverage fallback (>= 0.80 and >= 0.20 ahead)
    if anchor_bbox is not None:
        bbox_scored: list[tuple[ResolvableBlock, float]] = []
        for blk in page_blocks:
            cov = _bbox_coverage_ratio(anchor_bbox, blk.bbox)
            if cov > 0.0:
                bbox_scored.append((blk, cov))
        bbox_scored.sort(key=lambda x: x[1], reverse=True)
        if bbox_scored:
            top_blk, top_cov = bbox_scored[0]
            runner_up = bbox_scored[1][1] if len(bbox_scored) > 1 else 0.0
            if top_cov >= 0.80 and (top_cov - runner_up) >= 0.20:
                return QuoteResolution(
                    precision="block",
                    block_id=top_blk.block_id,
                    start_offset=None,
                    end_offset=None,
                    score=round(top_cov, 4),
                )
            return QuoteResolution(
                precision="page",
                block_id=None,
                start_offset=None,
                end_offset=None,
                score=round(top_cov, 4),
            )

    return QuoteResolution(
        precision="page",
        block_id=None,
        start_offset=None,
        end_offset=None,
        score=0.0,
    )
