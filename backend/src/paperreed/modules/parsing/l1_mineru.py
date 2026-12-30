from __future__ import annotations

import hashlib
import html
import io
import json
import re
import stat
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Literal, cast

import httpx

from paperreed.core.logging import redact_sensitive_text
from paperreed.core.network import validate_outbound_url
from paperreed.core.storage import DomainError
from paperreed.modules.identity.service import ResolvedModelCredentials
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

_MAX_ZIP_EXPANSION_RATIO = 20
_MAX_ZIP_UNCOMPRESSED_BYTES = 500 * 1024 * 1024
_SKIP_TYPES = frozenset({"header", "footer", "page_number", "aside_text", "discarded"})
_ZH_RE = re.compile(r"[\u4e00-\u9fff]")
_SCRIPT_STYLE_RE = re.compile(
    r"<(?:script|style|iframe)[^>]*>.*?</(?:script|style|iframe)>", re.I | re.S
)
_EVENT_ATTR_RE = re.compile(r"\s+on[a-z]+\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+)", re.I)
_TAG_RE = re.compile(r"<[^>]+>")


def _detect_lang(text: str) -> str:
    zh_count = len(_ZH_RE.findall(text))
    if zh_count >= 4 and zh_count / max(len(text), 1) > 0.15:
        return "zh"
    return "en"


def _content_hash(text: str, page_no: int, block_type: str) -> bytes:
    normalized = " ".join(text.split()).lower()
    payload = normalized if normalized else f"{block_type}:p{page_no}"
    return hashlib.sha256(payload.encode("utf-8")).digest()


def sanitize_table_html(raw_html: str) -> str:
    cleaned = _SCRIPT_STYLE_RE.sub("", raw_html)
    cleaned = _EVENT_ATTR_RE.sub("", cleaned)
    return cleaned.strip()


def table_html_to_plain_text(raw_html: str) -> str:
    text = re.sub(r"</(?:tr|p|div|li|br)>", "\n", raw_html, flags=re.I)
    text = re.sub(r"</(?:td|th)>", " | ", text, flags=re.I)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _strip_math_delimiters(text: str) -> str:
    s = text.strip()
    if s.startswith("$$") and s.endswith("$$") and len(s) >= 4:
        return s[2:-2].strip()
    if s.startswith(r"\[") and s.endswith(r"\]") and len(s) >= 4:
        return s[2:-2].strip()
    return s


def safe_extract_mineru_zip(
    zip_bytes: bytes,
) -> tuple[list[dict[str, Any]], dict[str, tuple[bytes, str]]]:
    """Safely inspect and extract content_list.json and images from a MinerU ZIP archive.

    Rejects absolute paths, path traversal (`..`), symlinks, and decompression bombs (>20x).
    """
    compressed_size = max(len(zip_bytes), 1)
    max_allowed = min(
        max(compressed_size * _MAX_ZIP_EXPANSION_RATIO, 20 * 1024 * 1024),
        _MAX_ZIP_UNCOMPRESSED_BYTES,
    )
    total_uncompressed = 0

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile:
        raise DomainError("MINERU_BAD_ZIP", "MinerU returned a corrupt ZIP archive") from None

    content_list_member: zipfile.ZipInfo | None = None
    image_members: list[tuple[str, zipfile.ZipInfo]] = []

    with zf:
        for info in zf.infolist():
            name = info.filename
            if not name or name.startswith(("/", "\\")) or ":" in name.split("/")[0]:
                raise DomainError("UNSAFE_ARCHIVE", f"Rejected absolute ZIP path: {name!r}")
            posix = PurePosixPath(name)
            if ".." in posix.parts:
                raise DomainError("UNSAFE_ARCHIVE", f"Rejected path traversal in ZIP: {name!r}")
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise DomainError("UNSAFE_ARCHIVE", f"Rejected symlink in ZIP: {name!r}")

            if info.is_dir():
                continue

            total_uncompressed += info.file_size
            if total_uncompressed > max_allowed:
                raise DomainError(
                    "UNSAFE_ARCHIVE",
                    "ZIP archive exceeded safe decompression expansion limit",
                )

            if name.endswith("_content_list.json") and content_list_member is None:
                content_list_member = info
            elif posix.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
                # Store by relative path from images/ or basename
                rel_key = name
                if "images/" in name:
                    rel_key = "images/" + name.split("images/", 1)[1]
                image_members.append((rel_key, info))

        if content_list_member is None:
            raise DomainError(
                "MINERU_MISSING_CONTENT_LIST",
                "MinerU archive did not contain *_content_list.json",
            )

        raw_json = zf.read(content_list_member)
        parsed = json.loads(raw_json.decode("utf-8"))
        if not isinstance(parsed, list):
            raise DomainError("MINERU_INVALID_FORMAT", "content_list.json must be a JSON array")

        images: dict[str, tuple[bytes, str]] = {}
        for rel_key, info in image_members:
            ext = PurePosixPath(info.filename).suffix.lstrip(".").lower()
            if ext == "jpeg":
                ext = "jpg"
            images[rel_key] = (zf.read(info), ext or "jpg")

        return cast(list[dict[str, Any]], parsed), images


def normalize_mineru_content_list(
    raw_items: list[dict[str, Any]],
    pages: list[PageGeometry],
    *,
    images: dict[str, tuple[bytes, str]] | None = None,
    provider_model: str = "vlm",
    adapter_version: str = "mineru_v4_vlm_v1",
) -> NormalizedDocument:
    """Pure function normalizing MinerU v4 content_list.json into NormalizedDocument."""
    img_map = images or {}
    rot_by_page = {p.page_no: p.rotation for p in pages}
    max_known_page = max((p.page_no for p in pages), default=0)

    blocks: list[NormalizedBlock] = []
    heading_stack: list[tuple[int, str]] = []
    order_index = 0

    for item in raw_items:
        raw_type = str(item.get("type") or "").strip().lower()
        if raw_type in _SKIP_TYPES:
            continue

        raw_page_idx = item.get("page_idx")
        if not isinstance(raw_page_idx, int) or raw_page_idx < 0:
            continue
        page_no = raw_page_idx + 1
        if max_known_page > 0 and page_no > max_known_page:
            continue

        raw_bbox: Any = item.get("bbox")
        if isinstance(raw_bbox, list) and len(cast(list[Any], raw_bbox)) >= 4:
            vals = cast(list[int | float], raw_bbox[:4])
            norm_bbox = [float(v) / 1000.0 for v in vals]
        else:
            norm_bbox = [0.0, 0.0, 1.0, 1.0]
        bbox = clamp_and_unrotate_bbox(norm_bbox, rotation=rot_by_page.get(page_no, 0))

        block_type: BlockType = "paragraph"
        heading_level: int | None = None
        text_en = ""
        latex: str | None = None
        table_html: str | None = None
        region_bytes: bytes | None = None
        region_ext = "jpg"
        quality: Literal["ok", "low", "fallback"] = "ok"

        if raw_type == "text":
            text_en = str(item.get("text") or "").strip()
            if not text_en:
                continue
            lvl = item.get("text_level")
            if isinstance(lvl, int) and 1 <= lvl <= 6:
                block_type = "heading"
                heading_level = lvl
                while heading_stack and heading_stack[-1][0] >= lvl:
                    heading_stack.pop()
                heading_stack.append((lvl, text_en[:120]))
            else:
                block_type = "paragraph"

        elif raw_type == "equation":
            raw_eq = str(item.get("text") or "").strip()
            if not raw_eq:
                continue
            block_type = "math"
            latex = _strip_math_delimiters(raw_eq)
            text_en = latex

        elif raw_type == "image":
            block_type = "figure"
            raw_caps = cast(list[Any], item.get("image_caption") or [])
            raw_fns = cast(list[Any], item.get("image_footnote") or [])
            captions = [str(c).strip() for c in raw_caps if str(c).strip()]
            footnotes = [str(f).strip() for f in raw_fns if str(f).strip()]
            text_en = "\n".join([*captions, *footnotes]).strip()
            img_path = str(item.get("img_path") or "").strip()
            if img_path and img_path in img_map:
                region_bytes, region_ext = img_map[img_path]
            elif not text_en:
                quality = "low"

        elif raw_type == "table":
            block_type = "table"
            raw_caps = cast(list[Any], item.get("table_caption") or [])
            raw_fns = cast(list[Any], item.get("table_footnote") or [])
            captions = [str(c).strip() for c in raw_caps if str(c).strip()]
            footnotes = [str(f).strip() for f in raw_fns if str(f).strip()]
            raw_html = str(item.get("table_body") or "").strip()
            plain_table = ""
            if raw_html:
                table_html = sanitize_table_html(raw_html)
                plain_table = table_html_to_plain_text(table_html)
            parts = [*captions, plain_table, *footnotes]
            text_en = "\n".join(p for p in parts if p).strip()
            img_path = str(item.get("img_path") or "").strip()
            if img_path and img_path in img_map:
                region_bytes, region_ext = img_map[img_path]

        elif raw_type == "ref_text":
            text_en = str(item.get("text") or "").strip()
            if not text_en:
                continue
            block_type = "reference"

        elif raw_type == "code":
            text_en = str(item.get("text") or item.get("code_body") or "").strip()
            if not text_en:
                continue
            block_type = "code"

        elif raw_type == "list":
            text_en = str(item.get("text") or "").strip()
            if not text_en:
                continue
            block_type = "list"

        else:
            # e.g. page_footnote or unknown textual type
            text_en = str(item.get("text") or "").strip()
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
                region_image_bytes=region_bytes,
                region_image_ext=region_ext,
            )
        )
        order_index += 1

    eff_pages = pages
    if not eff_pages and blocks:
        max_p = max(b.page_no for b in blocks)
        eff_pages = [
            PageGeometry(
                page_no=p,
                width_pt=612.0,
                height_pt=792.0,
                rotation=0,
                cropbox={"x0": 0.0, "y0": 0.0, "x1": 612.0, "y1": 792.0},
                has_text_layer=True,
            )
            for p in range(1, max_p + 1)
        ]

    quality_meta = compute_page_coverage_quality(eff_pages, blocks)
    return NormalizedDocument(
        channel="l1_mineru_vlm",
        adapter_version=adapter_version,
        provider_model=provider_model,
        pages=eff_pages,
        blocks=blocks,
        quality=quality_meta,
    )


class MinerUV4Parser:
    channel: ParserChannel = "l1_mineru_vlm"
    adapter_version: str = "mineru_v4_vlm_v1"

    def __init__(
        self,
        *,
        allow_private: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._allow_private = allow_private
        self._transport = transport

    def _base_url(self, creds: ResolvedModelCredentials) -> str:
        return validate_outbound_url(creds.base_url, allow_private=self._allow_private).rstrip("/")

    async def submit(
        self,
        *,
        pdf_path: Path,
        filename: str,
        data_id: str,
        creds: ResolvedModelCredentials,
        arxiv_id: str | None = None,
    ) -> RemoteJob:
        base = self._base_url(creds)
        model_version = str(creds.extra_params.get("model_version") or creds.model_name or "vlm")
        headers = {
            "Authorization": f"Bearer {creds.api_key}",
            "Content-Type": "application/json",
        }
        use_arxiv_url = bool(arxiv_id and creds.extra_params.get("prefer_arxiv_url", False))

        try:
            async with httpx.AsyncClient(
                timeout=120.0, transport=self._transport, follow_redirects=False
            ) as client:
                if use_arxiv_url and arxiv_id:
                    resp = await client.post(
                        f"{base}/extract/task",
                        headers=headers,
                        json={
                            "url": f"https://arxiv.org/pdf/{arxiv_id}.pdf",
                            "enable_formula": True,
                            "enable_table": True,
                            "model_version": model_version,
                            "data_id": data_id,
                        },
                    )
                    resp.raise_for_status()
                    body = cast(dict[str, Any], resp.json())
                    if body.get("code") != 0:
                        raise DomainError(
                            "MINERU_SUBMIT_FAILED",
                            f"MinerU rejected task: {body.get('msg', 'unknown')}",
                            retryable=True,
                        )
                    task_id = str(cast(dict[str, Any], body["data"])["task_id"])
                    return RemoteJob(job_id=task_id, mode="task")

                init_resp = await client.post(
                    f"{base}/file-urls/batch",
                    headers=headers,
                    json={
                        "enable_formula": True,
                        "enable_table": True,
                        "model_version": model_version,
                        "files": [{"name": filename, "data_id": data_id, "is_ocr": False}],
                    },
                )
                init_resp.raise_for_status()
                init_json = cast(dict[str, Any], init_resp.json())
                if init_json.get("code") != 0:
                    raise DomainError(
                        "MINERU_SUBMIT_FAILED",
                        f"MinerU batch init failed: {init_json.get('msg', 'unknown')}",
                        retryable=True,
                    )
                data_obj = cast(dict[str, Any], init_json["data"])
                batch_id = str(data_obj["batch_id"])
                file_urls = cast(list[str], data_obj["file_urls"])
                if not file_urls:
                    raise DomainError("MINERU_SUBMIT_FAILED", "MinerU returned no upload URL")
                upload_url = validate_outbound_url(file_urls[0], allow_private=self._allow_private)
                pdf_bytes = pdf_path.read_bytes()
                # Presigned OSS upload requires NO extra auth headers
                put_resp = await client.put(upload_url, content=pdf_bytes, timeout=180.0)
                put_resp.raise_for_status()
                return RemoteJob(job_id=batch_id, mode="batch")
        except DomainError:
            raise
        except httpx.HTTPError as exc:
            raise DomainError(
                "MINERU_HTTP_ERROR",
                redact_sensitive_text(f"MinerU submit failed: {type(exc).__name__}"),
                retryable=True,
            ) from None

    async def poll(self, job: RemoteJob, creds: ResolvedModelCredentials) -> PollResult:
        base = self._base_url(creds)
        headers = {"Authorization": f"Bearer {creds.api_key}"}
        url = (
            f"{base}/extract/task/{job.job_id}"
            if job.mode == "task"
            else f"{base}/extract-results/batch/{job.job_id}"
        )
        try:
            async with httpx.AsyncClient(
                timeout=30.0, transport=self._transport, follow_redirects=False
            ) as client:
                resp = await client.get(url, headers=headers)
                resp.raise_for_status()
                body = cast(dict[str, Any], resp.json())
        except httpx.HTTPError as exc:
            raise DomainError(
                "MINERU_POLL_ERROR",
                redact_sensitive_text(f"MinerU poll failed: {type(exc).__name__}"),
                retryable=True,
            ) from None

        if body.get("code") != 0:
            return PollResult(
                state="failed",
                error_message=str(body.get("msg") or "MinerU poll returned error"),
                retryable=True,
            )

        data = cast(dict[str, Any], body.get("data") or {})
        item: dict[str, Any]
        if job.mode == "task":
            item = data
        else:
            results = cast(list[dict[str, Any]], data.get("extract_result") or [])
            if not results:
                return PollResult(state="pending")
            item = results[0]

        state = str(item.get("state") or "pending").lower()
        progress = cast(dict[str, Any], item.get("extract_progress") or {})
        total_pages = int(progress["total_pages"]) if "total_pages" in progress else None
        extracted = int(progress["extracted_pages"]) if "extracted_pages" in progress else None

        if state == "done":
            return PollResult(
                state="done",
                artifact_url=str(item.get("full_zip_url") or ""),
                total_pages=total_pages,
                extracted_pages=extracted,
            )
        if state == "failed":
            return PollResult(
                state="failed",
                error_message=str(item.get("err_msg") or "MinerU extraction failed"),
                retryable=True,
            )
        return PollResult(
            state="running" if state == "running" else "pending",
            total_pages=total_pages,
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
                timeout=180.0, transport=self._transport, follow_redirects=True
            ) as client:
                resp = await client.get(safe_url)
                resp.raise_for_status()
                zip_bytes = resp.content
        except httpx.HTTPError as exc:
            raise DomainError(
                "MINERU_DOWNLOAD_ERROR",
                redact_sensitive_text(f"MinerU ZIP download failed: {type(exc).__name__}"),
                retryable=True,
            ) from None

        raw_items, images = safe_extract_mineru_zip(zip_bytes)
        model_version = str(creds.extra_params.get("model_version") or creds.model_name or "vlm")
        return normalize_mineru_content_list(
            raw_items,
            pages,
            images=images,
            provider_model=model_version,
            adapter_version=self.adapter_version,
        )
