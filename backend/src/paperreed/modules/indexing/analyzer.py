from __future__ import annotations

import re
import unicodedata
from collections import Counter
from typing import Any, cast

import snowballstemmer  # type: ignore[import-untyped]

from paperreed.core.text import cut_zh_exact, jieba_dict_sha256

ANALYZER_VERSION = "bilingual-v1"

# Strip LaTeX formatting/layout macros while preserving inner mathematical identifiers
_LATEX_FORMAT_MACRO_RE = re.compile(
    r"\\(?:textbf|textit|textrm|text|mathrm|mathbf|mathcal|mathbb|boldsymbol|emph|underline|operatorname|hat|tilde|bar|vec|overline)\s*"
)
_LATEX_TAG_RE = re.compile(r"\\tag\{[^}]*\}")
_LATEX_BACKSLASH_CMD_RE = re.compile(r"\\[a-zA-Z]+\*?")
_CJK_SPAN_RE = re.compile(r"[\u4e00-\u9fff]+")
# Matches English/alphanumeric tokens incl. hyphenated/slashed terms (2D-DFT, L1, ResNet-50)
_LATIN_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-/_][a-z0-9]+)*")
_SPLIT_DELIM_RE = re.compile(r"[-/_]+")

_STEMMER: Any = cast(Any, snowballstemmer).stemmer("english")


def _stem_english(word: str) -> str:
    if len(word) <= 2 or not word.isalpha():
        return word
    return str(_STEMMER.stemWord(word))


def clean_latex_for_indexing(text: str) -> str:
    cleaned = _LATEX_TAG_RE.sub(" ", text)
    cleaned = _LATEX_FORMAT_MACRO_RE.sub(" ", cleaned)
    cleaned = _LATEX_BACKSLASH_CMD_RE.sub(" ", cleaned)
    cleaned = cleaned.replace("$$", " ").replace("$", " ")
    cleaned = cleaned.replace("{", " ").replace("}", " ").replace("\\", " ")
    return cleaned


def tokenize_bilingual_v1(text: str) -> list[str]:
    """Tokenize mixed Chinese/English academic text with `bilingual-v1`.

    Specification (Architecture §1.1):
    - NFKC + casefold
    - LaTeX formatting macro cleanup
    - Chinese spans: jieba exact mode (HMM=False, locked dict SHA-256)
    - English tokens: 3-track emission (original token, hyphen/slash parts, Snowball stem)
    """
    if not text:
        return []
    normalized = unicodedata.normalize("NFKC", text).casefold()
    cleaned = clean_latex_for_indexing(normalized)

    tokens: list[str] = []

    # 1. Chinese spans via jieba exact mode
    for m in _CJK_SPAN_RE.finditer(cleaned):
        span = m.group(0)
        for seg in cut_zh_exact(span):
            s = seg.strip()
            if s:
                tokens.append(s)

    # 2. English / alphanumeric tokens (3 tracks: whole, sub-parts, Snowball stem)
    for m in _LATIN_TOKEN_RE.finditer(cleaned):
        whole = m.group(0)
        if not whole:
            continue
        emitted: list[str] = [whole]
        parts = _SPLIT_DELIM_RE.split(whole)
        if len(parts) > 1:
            for part in parts:
                if part and part not in emitted:
                    emitted.append(part)
                    stem = _stem_english(part)
                    if stem and stem not in emitted:
                        emitted.append(stem)
        else:
            stem = _stem_english(whole)
            if stem and stem not in emitted:
                emitted.append(stem)
        tokens.extend(emitted)

    return tokens


def analyze_bilingual_v1(text: str) -> tuple[dict[str, int], int]:
    """Return (term_freq_dict, lex_len) for BM25 persistence on `chunks`."""
    tokens = tokenize_bilingual_v1(text)
    if not tokens:
        return {}, 0
    counts = Counter(tokens)
    return dict(counts), len(tokens)


def analyzer_fingerprint() -> dict[str, str]:
    return {
        "analyzer_version": ANALYZER_VERSION,
        "jieba_dict_sha256": jieba_dict_sha256(),
    }
