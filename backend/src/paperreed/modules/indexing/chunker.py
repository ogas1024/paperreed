from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

import tiktoken

from paperreed.modules.indexing.analyzer import ANALYZER_VERSION, analyze_bilingual_v1
from paperreed.modules.parsing.schemas import DocumentBlockDTO

TOKENIZER_ID = "tiktoken:cl100k_base"
ChunkMode = Literal["paragraph", "fixed_window", "section_aware"]

_cached_encoding: tiktoken.Encoding | None = None


def get_cl100k_encoding() -> tiktoken.Encoding:
    global _cached_encoding
    if _cached_encoding is None:
        _cached_encoding = tiktoken.get_encoding("cl100k_base")
    return _cached_encoding


def count_tokens(text: str) -> int:
    if not text:
        return 0
    return len(get_cl100k_encoding().encode(text, disallowed_special=()))


@dataclass(frozen=True, slots=True)
class ChunkSpec:
    mode: ChunkMode = "paragraph"
    chunk_size: int = 512
    overlap_ratio: float = 0.10
    tokenizer_id: str = TOKENIZER_ID
    analyzer_version: str = ANALYZER_VERSION

    @property
    def overlap_tokens(self) -> int:
        return max(0, round(self.chunk_size * self.overlap_ratio))

    def to_config_dict(self) -> dict[str, object]:
        return {
            "mode": self.mode,
            "chunk_size": self.chunk_size,
            "overlap_ratio": round(self.overlap_ratio, 4),
            "tokenizer_id": self.tokenizer_id,
            "analyzer_version": self.analyzer_version,
            "math_merge": True,
            "figure_table_text": True,
        }

    def config_hash(self) -> str:
        canonical = json.dumps(self.to_config_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class ChunkBlockSpan:
    block_id: UUID
    page_no: int
    section_path: str | None
    block_char_start: int
    block_char_end: int
    text: str


@dataclass(frozen=True, slots=True)
class BuiltChunk:
    ordinal: int
    page_start: int
    page_end: int
    section_path: str | None
    content: str
    token_count: int
    content_sha256: bytes
    lex_terms: dict[str, int]
    lex_len: int
    spans: list[ChunkBlockSpan]


@dataclass(frozen=True, slots=True)
class _PreparedUnit:
    block_id: UUID
    page_no: int
    section_path: str | None
    block_type: str
    text: str
    char_start: int
    char_end: int
    token_count: int


def _block_indexable_text(blk: DocumentBlockDTO) -> str:
    if blk.block_type == "math":
        return (blk.latex or blk.text_en or "").strip()
    return (blk.text_en or "").strip()


def _split_long_block(
    blk: DocumentBlockDTO, text: str, *, max_tokens: int, overlap_tokens: int
) -> list[_PreparedUnit]:
    enc = get_cl100k_encoding()
    toks = enc.encode(text, disallowed_special=())
    if len(toks) <= max_tokens:
        return [
            _PreparedUnit(
                block_id=blk.id,
                page_no=blk.page_no,
                section_path=blk.section_path,
                block_type=blk.block_type,
                text=text,
                char_start=0,
                char_end=len(text),
                token_count=len(toks),
            )
        ]

    # Map each token index to an approximate/exact char offset via incremental decode
    # Decode each token chunk cleanly to keep exact code-point boundaries within text
    stride = max(1, max_tokens - min(overlap_tokens, max_tokens // 2))
    units: list[_PreparedUnit] = []
    # Precompute cumulative char offsets by decoding prefixes in steps
    token_char_starts: list[int] = [0]
    decoded_so_far = ""
    for i in range(len(toks)):
        piece = enc.decode(toks[i : i + 1])
        decoded_so_far += piece
        token_char_starts.append(min(len(decoded_so_far), len(text)))

    pos = 0
    while pos < len(toks):
        end = min(len(toks), pos + max_tokens)
        c_start = token_char_starts[pos]
        c_end = token_char_starts[end]
        if c_end <= c_start:
            c_end = min(len(text), c_start + 1)
        sub_text = text[c_start:c_end].strip()
        if sub_text:
            # Refine exact char boundaries after strip
            lead = len(text[c_start:c_end]) - len(text[c_start:c_end].lstrip())
            exact_start = c_start + lead
            exact_end = exact_start + len(sub_text)
            units.append(
                _PreparedUnit(
                    block_id=blk.id,
                    page_no=blk.page_no,
                    section_path=blk.section_path,
                    block_type=blk.block_type,
                    text=sub_text,
                    char_start=exact_start,
                    char_end=exact_end,
                    token_count=end - pos,
                )
            )
        if end >= len(toks):
            break
        pos += stride
    return units


def _finalize_chunk(ordinal: int, units: list[_PreparedUnit]) -> BuiltChunk:
    content = "\n\n".join(u.text for u in units)
    tok_count = count_tokens(content)
    lex_terms, lex_len = analyze_bilingual_v1(content)
    pages = [u.page_no for u in units]
    section_path = next((u.section_path for u in units if u.section_path), None)
    spans = [
        ChunkBlockSpan(
            block_id=u.block_id,
            page_no=u.page_no,
            section_path=u.section_path,
            block_char_start=u.char_start,
            block_char_end=u.char_end,
            text=u.text,
        )
        for u in units
    ]
    return BuiltChunk(
        ordinal=ordinal,
        page_start=min(pages),
        page_end=max(pages),
        section_path=section_path,
        content=content,
        token_count=tok_count,
        content_sha256=hashlib.sha256(content.encode("utf-8")).digest(),
        lex_terms=lex_terms,
        lex_len=lex_len,
        spans=spans,
    )


def _build_fixed_window_chunks(blocks: list[DocumentBlockDTO], spec: ChunkSpec) -> list[BuiltChunk]:
    """Slide a fixed token window over the concatenated block stream, tracking exact block spans."""
    enc = get_cl100k_encoding()
    parts: list[str] = []
    # (global_start, global_end, block)
    block_ranges: list[tuple[int, int, DocumentBlockDTO]] = []
    cursor = 0
    for blk in blocks:
        txt = _block_indexable_text(blk)
        if not txt:
            continue
        if parts:
            parts.append("\n\n")
            cursor += 2
        start = cursor
        parts.append(txt)
        cursor += len(txt)
        block_ranges.append((start, cursor, blk))

    if not parts:
        return []

    full_text = "".join(parts)
    toks = enc.encode(full_text, disallowed_special=())
    if not toks:
        return []

    token_char_starts: list[int] = [0]
    acc = 0
    for i in range(len(toks)):
        acc += len(enc.decode(toks[i : i + 1]))
        token_char_starts.append(min(acc, len(full_text)))

    stride = max(1, spec.chunk_size - min(spec.overlap_tokens, spec.chunk_size // 2))
    chunks: list[BuiltChunk] = []
    pos = 0
    ordinal = 0
    while pos < len(toks):
        end = min(len(toks), pos + spec.chunk_size)
        g_start = token_char_starts[pos]
        g_end = token_char_starts[end]
        raw_slice = full_text[g_start:g_end].strip()
        if raw_slice:
            spans: list[ChunkBlockSpan] = []
            for b_start, b_end, blk in block_ranges:
                ov_start = max(g_start, b_start)
                ov_end = min(g_end, b_end)
                if ov_end > ov_start:
                    local_start = ov_start - b_start
                    local_end = ov_end - b_start
                    blk_text = _block_indexable_text(blk)
                    spans.append(
                        ChunkBlockSpan(
                            block_id=blk.id,
                            page_no=blk.page_no,
                            section_path=blk.section_path,
                            block_char_start=local_start,
                            block_char_end=min(local_end, len(blk_text)),
                            text=blk_text[local_start:local_end],
                        )
                    )
            if spans:
                lex_terms, lex_len = analyze_bilingual_v1(raw_slice)
                pages = [s.page_no for s in spans]
                section_path = next((s.section_path for s in spans if s.section_path), None)
                chunks.append(
                    BuiltChunk(
                        ordinal=ordinal,
                        page_start=min(pages),
                        page_end=max(pages),
                        section_path=section_path,
                        content=raw_slice,
                        token_count=end - pos,
                        content_sha256=hashlib.sha256(raw_slice.encode("utf-8")).digest(),
                        lex_terms=lex_terms,
                        lex_len=lex_len,
                        spans=spans,
                    )
                )
                ordinal += 1
        if end >= len(toks):
            break
        pos += stride
    return chunks


def build_chunks_from_blocks(
    blocks: list[DocumentBlockDTO], spec: ChunkSpec | None = None
) -> list[BuiltChunk]:
    """Build chunks + exact `chunk_blocks` spans from ordered DocumentBlockDTOs.

    Follows Architecture §5.3:
    - `paragraph` (default): 512 tokens / 10% overlap, natural paragraphs & captions as boundaries,
      `math` blocks stay attached to adjacent paragraphs, `figure`/`table` use caption + table text.
    - `section_aware`: same as `paragraph` but never merges across `section_path` changes.
    - `fixed_window`: sliding token window across full document text.
    """
    cfg = spec or ChunkSpec()
    ordered = sorted(blocks, key=lambda b: b.order_index)
    if not ordered:
        return []

    if cfg.mode == "fixed_window":
        return _build_fixed_window_chunks(ordered, cfg)

    # Prepare atomic units (splitting oversized single blocks with overlap)
    units: list[_PreparedUnit] = []
    for blk in ordered:
        txt = _block_indexable_text(blk)
        if not txt:
            continue
        units.extend(
            _split_long_block(
                blk, txt, max_tokens=cfg.chunk_size, overlap_tokens=cfg.overlap_tokens
            )
        )

    if not units:
        return []

    chunks: list[BuiltChunk] = []
    current: list[_PreparedUnit] = []
    current_tokens = 0
    overlap_budget = cfg.overlap_tokens

    def _flush() -> None:
        nonlocal current, current_tokens
        if not current:
            return
        chunks.append(_finalize_chunk(len(chunks), current))
        # Carry trailing units up to overlap_budget (skip if last unit was already a split slice)
        if overlap_budget <= 0 or len(current) == 1:
            current = []
            current_tokens = 0
            return
        carried: list[_PreparedUnit] = []
        carried_toks = 0
        for u in reversed(current):
            if carried_toks + u.token_count > overlap_budget:
                break
            carried.append(u)
            carried_toks += u.token_count
        carried.reverse()
        current = carried
        current_tokens = carried_toks

    for unit in units:
        if current:
            # section_aware never crosses section_path or a new heading
            if cfg.mode == "section_aware":
                prev_sec = current[-1].section_path
                if unit.block_type == "heading" or (
                    prev_sec is not None and unit.section_path != prev_sec
                ):
                    chunks.append(_finalize_chunk(len(chunks), current))
                    current = [unit]
                    current_tokens = unit.token_count
                    continue

            # Keep math attached to current paragraph if within small overflow tolerance (+64 tok)
            limit = cfg.chunk_size + (64 if unit.block_type == "math" else 0)
            if current_tokens + unit.token_count > limit:
                _flush()
                # If carried overlap + new unit still exceeds chunk_size, drop overlap for this unit
                if current and current_tokens + unit.token_count > cfg.chunk_size:
                    current = []
                    current_tokens = 0

        current.append(unit)
        current_tokens += unit.token_count

    if current and (
        not chunks
        or [u.block_id for u in current] != [s.block_id for s in chunks[-1].spans[-len(current) :]]
    ):
        chunks.append(_finalize_chunk(len(chunks), current))

    return chunks
