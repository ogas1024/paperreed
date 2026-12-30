from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Literal, cast

import httpx

from paperreed.core.logging import redact_sensitive_text
from paperreed.core.network import validate_outbound_url
from paperreed.core.storage import DomainError
from paperreed.modules.identity.service import ResolvedModelCredentials
from paperreed.modules.parsing.l1_mineru import sanitize_table_html, table_html_to_plain_text
from paperreed.modules.parsing.provider import (
    NormalizedBlock,
    NormalizedDocument,
    PageGeometry,
    PollResult,
    RemoteJob,
    clamp_and_unrotate_bbox,
    compute_page_coverage_quality,
)
from paperreed.modules.parsing.schemas import BlockType, ParserChannel

_SKIP_LABELS = frozenset({"header", "footer", "number", "aside_text", "page_number"})
_ZH_RE = re.compile(r"[\u4e00-\u9fff]")
_TAG_NUM_RE = re.compile(r"^\s*\(?([0-9]+(?:\.[0-9]+)?[a-zA-Z]?)\)?\s*$")


def _detect_lang(text: str) -> str:
    zh_count = len(_ZH_RE.findall(text))
    if zh_count >= 4 and zh_count / max(len(text), 1) > 0.15:
        return "zh"
    return "en"


def _content_hash(text: str, page_no: int, block_type: str) -> bytes:
    normalized = " ".join(text.split()).lower()
    payload = normalized if normalized else f"{block_type}:p{page_no}"
    return hashlib.sha256(payload.encode("utf-8")).digest()


def _strip_math_delimiters(text: str) -> str:
    s = text.strip()
    if s.startswith("$$") and s.endswith("$$") and len(s) >= 4:
        return s[2:-2].strip()
    if s.startswith(r"\[") and s.endswith(r"\]") and len(s) >= 4:
        return s[2:-2].strip()
    return s


def _vertical_overlap(a: list[float], b: list[float], tol: float = 0.012) -> float:
    top = max(a[1] - tol, b[1] - tol)
    bottom = min(a[3] + tol, b[3] + tol)
    return max(0.0, bottom - top)


def _merge_formula_numbers(
    page_items: list[tuple[int, str, list[float], str]],
) -> tuple[dict[int, str], set[int]]:
    """Match each formula_number on a page to a unique vertically overlapping display_formula.

    Per Architecture §5.2: only merge when the vertical overlap match is unique; ambiguous
    formula numbers are not force-merged.
    """
    formula_indices: list[tuple[int, list[float]]] = []
    number_items: list[tuple[int, list[float], str]] = []
    for idx, label, bbox, content in page_items:
        if label == "display_formula":
            formula_indices.append((idx, bbox))
        elif label == "formula_number":
            number_items.append((idx, bbox, content))

    candidates_for_formula: dict[int, list[tuple[int, str]]] = {}
    matched_numbers: set[int] = set()

    for n_idx, n_bbox, n_text in number_items:
        m = _TAG_NUM_RE.match(n_text.strip())
        tag_val = m.group(1) if m else n_text.strip().strip("()")
        if not tag_val:
            continue
        overlapping = [
            f_idx for f_idx, f_bbox in formula_indices if _vertical_overlap(n_bbox, f_bbox) > 0.0
        ]
        if len(overlapping) == 1:
            f_idx = overlapping[0]
            candidates_for_formula.setdefault(f_idx, []).append((n_idx, tag_val))

    merged_tags: dict[int, str] = {}
    for f_idx, claims in candidates_for_formula.items():
        if len(claims) == 1:
            n_idx, tag_val = claims[0]
            merged_tags[f_idx] = tag_val
            matched_numbers.add(n_idx)

    return merged_tags, matched_numbers


def normalize_paddle_jsonl(
    raw_jsonl_text: str,
    pages: list[PageGeometry],
    *,
    provider_model: str = "PaddleOCR-VL-1.8",
    adapter_version: str = "paddle_vl_1_8_v1",
) -> NormalizedDocument:
    """Pure function normalizing PaddleOCR-VL-1.8 JSONL output into NormalizedDocument."""
    page_geom_map = {p.page_no: p for p in pages}
    blocks: list[NormalizedBlock] = []
    heading_stack: list[tuple[int, str]] = []
    order_index = 0
    page_no = 0

    for raw_line in raw_jsonl_text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        row = cast(dict[str, Any], json.loads(stripped))
        res_obj = cast(dict[str, Any], row.get("result") or {})
        layout_pages = cast(list[dict[str, Any]], res_obj.get("layoutParsingResults") or [])

        for page_res in layout_pages:
            page_no += 1
            pruned = cast(dict[str, Any], page_res.get("prunedResult") or {})
            geom = page_geom_map.get(page_no)
            pw = float(pruned.get("width") or (geom.width_pt if geom else 1.0))
            ph = float(pruned.get("height") or (geom.height_pt if geom else 1.0))
            pw = max(pw, 1.0)
            ph = max(ph, 1.0)
            rotation = geom.rotation if geom else 0

            parsing_list = cast(list[dict[str, Any]], pruned.get("parsing_res_list") or [])
            prepared: list[tuple[int, str, list[float], str]] = []
            for local_idx, blk in enumerate(parsing_list):
                label = str(blk.get("block_label") or "").strip().lower()
                raw_bbox: Any = blk.get("block_bbox")
                if isinstance(raw_bbox, list) and len(cast(list[Any], raw_bbox)) >= 4:
                    bvals = cast(list[int | float], raw_bbox[:4])
                    norm = [
                        float(bvals[0]) / pw,
                        float(bvals[1]) / ph,
                        float(bvals[2]) / pw,
                        float(bvals[3]) / ph,
                    ]
                else:
                    norm = [0.0, 0.0, 1.0, 1.0]
                bbox = clamp_and_unrotate_bbox(norm, rotation=rotation)
                content = str(blk.get("block_content") or "").strip()
                prepared.append((local_idx, label, bbox, content))

            merged_tags, consumed_numbers = _merge_formula_numbers(prepared)

            for local_idx, label, bbox, content in prepared:
                if label in _SKIP_LABELS or local_idx in consumed_numbers:
                    continue

                block_type: BlockType = "paragraph"
                heading_level: int | None = None
                text_en = content
                latex: str | None = None
                table_html: str | None = None
                quality: Literal["ok", "low", "fallback"] = "ok"

                if label == "doc_title":
                    if not text_en:
                        continue
                    block_type = "heading"
                    heading_level = 1
                    heading_stack = [(1, text_en[:120])]
                elif label == "paragraph_title":
                    if not text_en:
                        continue
                    block_type = "heading"
                    heading_level = 2
                    while heading_stack and heading_stack[-1][0] >= 2:
                        heading_stack.pop()
                    heading_stack.append((2, text_en[:120]))
                elif label == "display_formula":
                    if not text_en:
                        continue
                    block_type = "math"
                    latex = _strip_math_delimiters(text_en)
                    tag_val = merged_tags.get(local_idx)
                    if tag_val and r"\tag{" not in latex:
                        latex = f"{latex} \\tag{{{tag_val}}}"
                    text_en = latex
                elif label == "formula_number":
                    # Ambiguous formula number not uniquely matched; keep as low-quality math
                    if not text_en:
                        continue
                    block_type = "math"
                    latex = text_en
                    quality = "low"
                elif label in ("figure_title", "table_title"):
                    if not text_en:
                        continue
                    block_type = "caption"
                elif label in ("image", "chart"):
                    block_type = "figure"
                    if not text_en:
                        quality = "low"
                elif label == "table":
                    block_type = "table"
                    if "<table" in content.lower():
                        table_html = sanitize_table_html(content)
                        text_en = table_html_to_plain_text(table_html)
                    else:
                        text_en = content
                elif label == "reference_content":
                    if not text_en:
                        continue
                    block_type = "reference"
                elif label in ("algorithm", "code"):
                    if not text_en:
                        continue
                    block_type = "code"
                else:
                    if not text_en:
                        continue
                    block_type = "paragraph"

                section_path = " > ".join(h[1] for h in heading_stack) if heading_stack else None
                blocks.append(
                    NormalizedBlock(
                        page_no=page_no,
                        order_index=order_index,
                        block_type=block_type,
                        heading_level=heading_level,
                        bbox=bbox,
                        section_path=section_path,
                        text_en=text_en,
                        source_lang=_detect_lang(text_en),
                        latex=latex,
                        table_html=table_html,
                        quality=quality,
                        content_sha256=_content_hash(text_en, page_no, block_type),
                    )
                )
                order_index += 1

    eff_pages = pages
    if not eff_pages and page_no > 0:
        eff_pages = [
            PageGeometry(
                page_no=p,
                width_pt=612.0,
                height_pt=792.0,
                rotation=0,
                cropbox={"x0": 0.0, "y0": 0.0, "x1": 612.0, "y1": 792.0},
                has_text_layer=True,
            )
            for p in range(1, page_no + 1)
        ]

    quality_meta = compute_page_coverage_quality(eff_pages, blocks)
    return NormalizedDocument(
        channel="l1_paddle_vl",
        adapter_version=adapter_version,
        provider_model=provider_model,
        pages=eff_pages,
        blocks=blocks,
        quality=quality_meta,
    )


class PaddleOcrVlParser:
    channel: ParserChannel = "l1_paddle_vl"
    adapter_version: str = "paddle_vl_1_8_v1"

    def __init__(
        self,
        *,
        allow_private: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._allow_private = allow_private
        self._transport = transport

    def _job_url(self, creds: ResolvedModelCredentials) -> str:
        return validate_outbound_url(creds.base_url, allow_private=self._allow_private).rstrip("/")

    async def submit(
        self,
        *,
        pdf_path: Path,
        filename: str,
        creds: ResolvedModelCredentials,
    ) -> RemoteJob:
        url = self._job_url(creds)
        model = str(creds.extra_params.get("model") or creds.model_name or "PaddleOCR-VL-1.8")
        headers = {"Authorization": f"bearer {creds.api_key}"}
        optional_payload = {
            "useDocOrientationClassify": False,
            "useDocUnwarping": False,
            "useChartRecognition": False,
        }
        try:
            pdf_bytes = pdf_path.read_bytes()
            async with httpx.AsyncClient(
                timeout=120.0, transport=self._transport, follow_redirects=False
            ) as client:
                resp = await client.post(
                    url,
                    headers=headers,
                    data={"model": model, "optionalPayload": json.dumps(optional_payload)},
                    files={"file": (filename, pdf_bytes, "application/pdf")},
                )
                resp.raise_for_status()
                body = cast(dict[str, Any], resp.json())
        except httpx.HTTPError as exc:
            raise DomainError(
                "PADDLE_SUBMIT_ERROR",
                redact_sensitive_text(f"Paddle submit failed: {type(exc).__name__}"),
                retryable=True,
            ) from None

        data = cast(dict[str, Any], body.get("data") or {})
        job_id = str(data.get("jobId") or "")
        if not job_id:
            raise DomainError("PADDLE_SUBMIT_ERROR", "Paddle returned empty jobId", retryable=True)
        return RemoteJob(job_id=job_id, mode="paddle")

    async def poll(self, job: RemoteJob, creds: ResolvedModelCredentials) -> PollResult:
        url = f"{self._job_url(creds)}/{job.job_id}"
        headers = {"Authorization": f"bearer {creds.api_key}"}
        try:
            async with httpx.AsyncClient(
                timeout=30.0, transport=self._transport, follow_redirects=False
            ) as client:
                resp = await client.get(url, headers=headers)
                resp.raise_for_status()
                body = cast(dict[str, Any], resp.json())
        except httpx.HTTPError as exc:
            raise DomainError(
                "PADDLE_POLL_ERROR",
                redact_sensitive_text(f"Paddle poll failed: {type(exc).__name__}"),
                retryable=True,
            ) from None

        pdata = cast(dict[str, Any], body.get("data") or {})
        state = str(pdata.get("state") or "pending").lower()
        progress = cast(dict[str, Any], pdata.get("extractProgress") or {})
        extracted = int(progress["extractedPages"]) if "extractedPages" in progress else None

        if state == "done":
            result_url = cast(dict[str, Any], pdata.get("resultUrl") or {})
            return PollResult(
                state="done",
                artifact_url=str(result_url.get("jsonUrl") or ""),
                extracted_pages=extracted,
            )
        if state == "failed":
            return PollResult(
                state="failed",
                error_message=str(pdata.get("errorMsg") or "Paddle job failed"),
                retryable=True,
            )
        return PollResult(
            state="running" if state == "running" else "pending",
            extracted_pages=extracted,
        )

    async def download_and_normalize(
        self,
        *,
        artifact_url: str,
        pages: list[PageGeometry],
        creds: ResolvedModelCredentials,
    ) -> NormalizedDocument:
        safe_url = validate_outbound_url(artifact_url, allow_private=self._allow_private)
        try:
            async with httpx.AsyncClient(
                timeout=120.0, transport=self._transport, follow_redirects=True
            ) as client:
                resp = await client.get(safe_url)
                resp.raise_for_status()
                jsonl_text = resp.text
        except httpx.HTTPError as exc:
            raise DomainError(
                "PADDLE_DOWNLOAD_ERROR",
                redact_sensitive_text(f"Paddle result download failed: {type(exc).__name__}"),
                retryable=True,
            ) from None

        model = str(creds.extra_params.get("model") or creds.model_name or "PaddleOCR-VL-1.8")
        return normalize_paddle_jsonl(
            jsonl_text,
            pages,
            provider_model=model,
            adapter_version=self.adapter_version,
        )
