from __future__ import annotations

import hashlib
from collections.abc import Iterable
from pathlib import Path
from typing import Any, cast

import jieba


def cut_zh_exact(text: str) -> list[str]:
    """Typed boundary around untyped jieba.cut (HMM disabled for deterministic dict output)."""
    raw = cast(Iterable[Any], jieba.cut(text, HMM=False))  # pyright: ignore[reportUnknownMemberType]
    return [str(tok) for tok in raw]


def jieba_dict_sha256() -> str:
    dict_path = Path(str(jieba.__file__)).resolve().parent / "dict.txt"
    return hashlib.sha256(dict_path.read_bytes()).hexdigest()
