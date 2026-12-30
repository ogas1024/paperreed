from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class CachedChunkSet:
    """Immutable lexical inverted index for one immutable `chunk_set_id`."""

    chunk_set_id: UUID
    doc_id: UUID
    # Parallel arrays indexed by local slot (0..n-1)
    chunk_ids: tuple[UUID, ...]
    ordinals: tuple[int, ...]
    lens: tuple[int, ...]
    # term -> tuple of (local_slot, tf)
    postings: dict[str, tuple[tuple[int, int], ...]]
    approx_bytes: int


def build_cached_chunk_set(
    *,
    chunk_set_id: UUID,
    doc_id: UUID,
    rows: list[tuple[UUID, int, dict[str, int], int]],
) -> CachedChunkSet:
    """Construct an immutable CachedChunkSet from [(chunk_id, ordinal, lex_terms, lex_len)]."""
    ordered = sorted(rows, key=lambda r: r[1])
    chunk_ids = tuple(r[0] for r in ordered)
    ordinals = tuple(r[1] for r in ordered)
    lens = tuple(r[3] for r in ordered)

    raw_postings: dict[str, list[tuple[int, int]]] = {}
    approx_bytes = 256 + len(ordered) * 64
    for slot_idx, (_cid, _ord, lex_terms, _dl) in enumerate(ordered):
        for term, tf in lex_terms.items():
            if tf <= 0:
                continue
            raw_postings.setdefault(term, []).append((slot_idx, int(tf)))

    postings: dict[str, tuple[tuple[int, int], ...]] = {}
    for term, plist in raw_postings.items():
        postings[term] = tuple(plist)
        approx_bytes += 64 + len(term.encode("utf-8")) + len(plist) * 32

    return CachedChunkSet(
        chunk_set_id=chunk_set_id,
        doc_id=doc_id,
        chunk_ids=chunk_ids,
        ordinals=ordinals,
        lens=lens,
        postings=postings,
        approx_bytes=approx_bytes,
    )


class LexicalCache:
    """Thread-safe byte-bounded LRU cache keyed by immutable `chunk_set_id`.

    Because `chunk_sets` are immutable (Architecture §5.3), entries never need invalidation —
    only bounded-memory LRU eviction.
    """

    def __init__(self, max_bytes: int = 192 * 1024 * 1024) -> None:
        self._max_bytes = max(max_bytes, 1024)
        self._lock = threading.Lock()
        self._entries: OrderedDict[UUID, CachedChunkSet] = OrderedDict()
        self._current_bytes = 0
        self.hits = 0
        self.misses = 0

    @property
    def current_bytes(self) -> int:
        with self._lock:
            return self._current_bytes

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def get(self, chunk_set_id: UUID) -> CachedChunkSet | None:
        with self._lock:
            entry = self._entries.get(chunk_set_id)
            if entry is None:
                self.misses += 1
                return None
            self._entries.move_to_end(chunk_set_id)
            self.hits += 1
            return entry

    def put(self, entry: CachedChunkSet) -> None:
        with self._lock:
            existing = self._entries.pop(entry.chunk_set_id, None)
            if existing is not None:
                self._current_bytes -= existing.approx_bytes
            self._entries[entry.chunk_set_id] = entry
            self._current_bytes += entry.approx_bytes
            while self._current_bytes > self._max_bytes and len(self._entries) > 1:
                _evicted_id, evicted = self._entries.popitem(last=False)
                self._current_bytes -= evicted.approx_bytes

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._current_bytes = 0
