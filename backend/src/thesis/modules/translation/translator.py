from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, cast

TRANSLATABLE_BLOCK_TYPES: frozenset[str] = frozenset({"heading", "paragraph", "list", "caption"})

# Protect display math, inline math, inline code, and numeric citation markers
_PROTECT_RE = re.compile(
    r"(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$(?!\s)[^$\n]+?(?<!\s)\$|`[^`\n]+`|\[\d+(?:\s*[-,–]\s*\d+)*\])"
)
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])(\d+(?:\.\d+)?%?)(?![A-Za-z0-9_])")
_HEDGING_EN_RE = re.compile(
    r"\b(may|might|suggests?|indicates?|could|appears?|likely|potentially|possibly)\b",
    re.IGNORECASE,
)
_HEDGING_ZH_MARKERS = (
    "可能",
    "或许",
    "表明",
    "提示",
    "暗示",
    "似乎",
    "倾向",
    "有望",
    "潜在",
    "也许",
    "大约",
    "推测",
)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", re.DOTALL)


@dataclass(frozen=True, slots=True)
class ProtectedText:
    masked: str
    placeholders: dict[str, str]


def protect_placeholders(text: str) -> ProtectedText:
    """Replace inline LaTeX, code spans, and citation markers with stable placeholders."""
    placeholders: dict[str, str] = {}

    def _repl(match: re.Match[str]) -> str:
        token = f"__PH_{len(placeholders)}__"
        placeholders[token] = match.group(0)
        return token

    masked = _PROTECT_RE.sub(_repl, text)
    return ProtectedText(masked=masked, placeholders=placeholders)


def restore_and_verify(
    source_en: str,
    translated_masked: str,
    protected: ProtectedText,
) -> tuple[str, list[str]]:
    """Restore placeholders and verify academic fidelity (placeholders, numbers, hedging)."""
    flags: list[str] = []
    restored = translated_masked

    missing_ph = False
    for token, original in protected.placeholders.items():
        if token not in restored:
            missing_ph = True
        else:
            restored = restored.replace(token, original)
    if missing_ph:
        flags.append("placeholder_mismatch")

    # Compare numeric tokens outside protected spans
    src_nums = sorted(_NUMBER_RE.findall(protected.masked))
    tgt_nums = sorted(_NUMBER_RE.findall(translated_masked))
    if src_nums != tgt_nums:
        flags.append("number_mismatch")

    # Verify speculative/hedging qualifiers are not silently turned into absolute assertions
    if _HEDGING_EN_RE.search(protected.masked) and not any(
        marker in restored for marker in _HEDGING_ZH_MARKERS
    ):
        flags.append("hedging_drift")

    return restored, flags


def build_batch_translation_messages(
    batch_items: list[tuple[str, str, str]],
    *,
    glossary: dict[str, str],
    style_instructions: str | None,
) -> tuple[str, str]:
    """Build system and user prompts for batch block translation (strict JSON keyed by block_id)."""
    glossary_lines = (
        "\n".join(f"- {k} => {v}" for k, v in sorted(glossary.items()))
        if glossary
        else "（无自定义术语表，请采用计算机/学术界标准译名并保留知名专有缩写）"
    )
    extra_style = f"\n补充风格要求：{style_instructions.strip()}" if style_instructions else ""
    system_prompt = (
        "你是一位严谨的学术论文翻译专家，负责将英文学术论文段落准确翻译为流畅、忠实的中文。\n"
        "硬性规则：\n"
        "1. 严格保留输入中的所有占位符（如 __PH_0__、__PH_1__），不得修改、删除或翻译占位符内部。\n"
        "2. 严格保留所有章节编号、数字、百分比、实验指标与变量符号。\n"
        "3. 忠实保留原文的推测与限定语气（如 may/might/suggest/indicate 译为“可能/表明/提示”等），"
        "禁止将推测句夸大为绝对结论。\n"
        "4. 不要添加原文没有的解释或评论，不要翻译代码标识符与专有算法缩写。\n"
        "5. 必须仅输出一个合法的 JSON 对象，键为输入中的 block_id，值为对应的中文译文字符串。\n"
        f"术语表：\n{glossary_lines}{extra_style}"
    )
    payload = {
        "blocks": [
            {"block_id": bid, "type": btype, "text": masked} for bid, btype, masked in batch_items
        ]
    }
    user_prompt = (
        "请翻译以下 JSON 中的每个块，返回严格 JSON 对象 "
        '{"<block_id>": "<中文译文>", ...}：\n' + json.dumps(payload, ensure_ascii=False)
    )
    return system_prompt, user_prompt


def parse_batch_translation_json(raw_text: str) -> dict[str, str]:
    """Extract {block_id: translated_text} from LLM response."""
    text = raw_text.strip()
    m = _JSON_FENCE_RE.search(text)
    if m:
        text = m.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    result: dict[str, str] = {}
    for k, v in cast(dict[str, Any], parsed).items():
        if isinstance(v, str) and v.strip():
            result[str(k)] = v.strip()
    return result
