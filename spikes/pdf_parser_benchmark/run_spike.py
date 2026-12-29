"""Spike benchmark comparing local PyMuPDF (L0), PaddleOCR-VL-1.8, PP-StructureV3, and MinerU v4."""

from __future__ import annotations

import asyncio
import json
import os
import time
import zipfile
from collections.abc import Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import fitz  # type: ignore[import-untyped]
import httpx
from dotenv import load_dotenv
from pydantic import BaseModel

ROOT_DIR = Path(__file__).resolve().parents[2]
DATASETS_DIR = ROOT_DIR / "datasets"
OUT_ROOT = Path(__file__).resolve().parent / "outputs"


class ParserRunSummary(BaseModel):
    paper: str
    provider: str
    status: str
    elapsed_sec: float
    pages: int = 0
    block_count: int = 0
    has_bbox: bool = False
    bbox_sample: list[float] | None = None
    markdown_chars: int = 0
    extracted_images: int = 0
    formula_block_count: int = 0
    table_block_count: int = 0
    output_dir: str
    error: str | None = None


@dataclass(frozen=True)
class PaperSpec:
    slug: str
    pdf_path: Path


def load_selected_papers(slugs: list[str]) -> list[PaperSpec]:
    manifest = json.loads((DATASETS_DIR / "manifest.json").read_text(encoding="utf-8"))
    by_slug: dict[str, dict[str, Any]] = {p["slug"]: p for p in manifest["papers"]}
    specs: list[PaperSpec] = []
    for slug in slugs:
        entry = by_slug[slug]
        specs.append(PaperSpec(slug=slug, pdf_path=DATASETS_DIR / entry["pdf_rel_path"]))
    return specs


def run_pymupdf_l0(paper: PaperSpec, out_dir: Path) -> ParserRunSummary:
    t0 = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)
    blocks_out: list[dict[str, Any]] = []
    md_parts: list[str] = []
    img_count = 0

    try:
        doc: Any = fitz.open(str(paper.pdf_path))
        page_count: int = len(doc)
        for page_idx in range(page_count):
            page: Any = doc[page_idx]
            rect: Any = page.rect
            pw, ph = float(rect.width), float(rect.height)
            raw_blocks: list[tuple[Any, ...]] = page.get_text("blocks", sort=True)
            img_list: list[Any] = page.get_images(full=True)
            img_count += len(img_list)
            for b_idx, blk in enumerate(raw_blocks):
                x0, y0, x1, y1, text, _blk_no, blk_type = blk[:7]
                text_str = str(text).strip()
                if not text_str and blk_type == 0:
                    continue
                norm_bbox = [
                    round(float(x0) / pw, 4),
                    round(float(y0) / ph, 4),
                    round(float(x1) / pw, 4),
                    round(float(y1) / ph, 4),
                ]
                blocks_out.append(
                    {
                        "page_no": page_idx + 1,
                        "order_index": b_idx,
                        "block_type": "text" if blk_type == 0 else "image",
                        "bbox_norm": norm_bbox,
                        "text": text_str,
                    }
                )
                if text_str:
                    md_parts.append(text_str)
        doc.close()

        full_md = "\n\n".join(md_parts)
        (out_dir / "blocks.json").write_text(
            json.dumps(blocks_out, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (out_dir / "full.md").write_text(full_md, encoding="utf-8")
        sample = blocks_out[0]["bbox_norm"] if blocks_out else None
        return ParserRunSummary(
            paper=paper.slug,
            provider="pymupdf_l0",
            status="ok",
            elapsed_sec=round(time.perf_counter() - t0, 2),
            pages=page_count,
            block_count=len(blocks_out),
            has_bbox=sample is not None,
            bbox_sample=sample,
            markdown_chars=len(full_md),
            extracted_images=img_count,
            output_dir=str(out_dir),
        )
    except Exception as exc:  # noqa: BLE001
        return ParserRunSummary(
            paper=paper.slug,
            provider="pymupdf_l0",
            status="error",
            elapsed_sec=round(time.perf_counter() - t0, 2),
            output_dir=str(out_dir),
            error=str(exc),
        )


async def run_paddle_api(
    client: httpx.AsyncClient,
    paper: PaperSpec,
    model: str,
    job_url: str,
    token: str,
    out_dir: Path,
) -> ParserRunSummary:
    t0 = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)
    headers = {"Authorization": f"bearer {token}"}
    optional_payload = {
        "useDocOrientationClassify": False,
        "useDocUnwarping": False,
        "useChartRecognition": False,
    }
    try:
        pdf_bytes = paper.pdf_path.read_bytes()
        resp = await client.post(
            job_url,
            headers=headers,
            data={"model": model, "optionalPayload": json.dumps(optional_payload)},
            files={"file": (paper.pdf_path.name, pdf_bytes, "application/pdf")},
            timeout=120.0,
        )
        resp.raise_for_status()
        submit_json = resp.json()
        job_id = str(submit_json["data"]["jobId"])
        print(f"[{paper.slug}][{model}] submitted jobId={job_id}", flush=True)

        jsonl_url = ""
        pages = 0
        for _ in range(180):
            await asyncio.sleep(4.0)
            poll = await client.get(f"{job_url}/{job_id}", headers=headers, timeout=30.0)
            poll.raise_for_status()
            pdata = poll.json()["data"]
            state = str(pdata["state"])
            if state == "done":
                pages = int(pdata.get("extractProgress", {}).get("extractedPages", 0))
                jsonl_url = str(pdata["resultUrl"]["jsonUrl"])
                break
            if state == "failed":
                raise RuntimeError(f"Paddle job failed: {pdata.get('errorMsg')}")
        else:
            raise TimeoutError(f"Paddle job {job_id} timed out")

        jsonl_resp = await client.get(jsonl_url, timeout=120.0)
        jsonl_resp.raise_for_status()
        (out_dir / "raw_result.jsonl").write_text(jsonl_resp.text, encoding="utf-8")

        md_pages: list[str] = []
        all_blocks: list[dict[str, Any]] = []
        formula_cnt = 0
        table_cnt = 0
        img_cnt = 0
        page_no = 0
        bbox_sample: list[float] | None = None

        for raw_line in jsonl_resp.text.splitlines():
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            row = json.loads(raw_line)
            for page_res in row.get("result", {}).get("layoutParsingResults", []):
                page_no += 1
                md_obj = page_res.get("markdown", {})
                md_text = str(md_obj.get("text", ""))
                md_pages.append(f"<!-- Page {page_no} -->\n{md_text}")
                img_cnt += len(md_obj.get("images", {}))

                pruned = page_res.get("prunedResult", {})
                parsing_list = pruned.get("parsing_res_list", [])
                for b_idx, blk in enumerate(parsing_list):
                    label = str(blk.get("block_label", ""))
                    bbox = blk.get("block_bbox")
                    if bbox and bbox_sample is None and isinstance(bbox, list):
                        bbox_vals = cast(list[float | int], bbox[:4])
                        bbox_sample = [float(x) for x in bbox_vals]
                    if "formula" in label.lower() or "equation" in label.lower():
                        formula_cnt += 1
                    if "table" in label.lower():
                        table_cnt += 1
                    all_blocks.append(
                        {
                            "page_no": page_no,
                            "order_index": b_idx,
                            "block_label": label,
                            "block_bbox": bbox,
                            "block_content": blk.get("block_content", ""),
                        }
                    )

        full_md = "\n\n".join(md_pages)
        (out_dir / "full.md").write_text(full_md, encoding="utf-8")
        (out_dir / "blocks.json").write_text(
            json.dumps(all_blocks, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return ParserRunSummary(
            paper=paper.slug,
            provider=f"paddle:{model}",
            status="ok",
            elapsed_sec=round(time.perf_counter() - t0, 2),
            pages=pages or page_no,
            block_count=len(all_blocks),
            has_bbox=bbox_sample is not None,
            bbox_sample=bbox_sample,
            markdown_chars=len(full_md),
            extracted_images=img_cnt,
            formula_block_count=formula_cnt,
            table_block_count=table_cnt,
            output_dir=str(out_dir),
        )
    except Exception as exc:  # noqa: BLE001
        return ParserRunSummary(
            paper=paper.slug,
            provider=f"paddle:{model}",
            status="error",
            elapsed_sec=round(time.perf_counter() - t0, 2),
            output_dir=str(out_dir),
            error=str(exc),
        )


async def run_mineru_api(
    client: httpx.AsyncClient,
    paper: PaperSpec,
    base_url: str,
    api_key: str,
    model_version: str,
    out_dir: Path,
) -> ParserRunSummary:
    t0 = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    try:
        # Step 1: Request presigned upload URL (batch endpoint)
        init_payload = {
            "enable_formula": True,
            "enable_table": True,
            "model_version": model_version,
            "files": [{"name": paper.pdf_path.name, "data_id": paper.slug, "is_ocr": False}],
        }
        init_resp = await client.post(
            f"{base_url.rstrip('/')}/file-urls/batch",
            headers=headers,
            json=init_payload,
            timeout=30.0,
        )
        init_resp.raise_for_status()
        init_json = init_resp.json()
        if init_json.get("code") != 0:
            raise RuntimeError(f"MinerU init failed: {init_json}")
        batch_id = str(init_json["data"]["batch_id"])
        upload_url = str(init_json["data"]["file_urls"][0])
        print(f"[{paper.slug}][mineru:{model_version}] batch_id={batch_id}", flush=True)

        # Step 2: PUT binary PDF with NO extra headers (presigned OSS requirement)
        pdf_bytes = paper.pdf_path.read_bytes()
        put_resp = await client.put(upload_url, content=pdf_bytes, timeout=180.0)
        put_resp.raise_for_status()

        # Step 3: Poll batch results
        full_zip_url = ""
        pages = 0
        for _ in range(180):
            await asyncio.sleep(4.0)
            poll = await client.get(
                f"{base_url.rstrip('/')}/extract-results/batch/{batch_id}",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=30.0,
            )
            poll.raise_for_status()
            poll_json = poll.json()
            if poll_json.get("code") != 0:
                raise RuntimeError(f"MinerU poll error: {poll_json}")
            results = poll_json["data"].get("extract_result", [])
            if not results:
                continue
            item = results[0]
            state = str(item.get("state", ""))
            if state == "done":
                full_zip_url = str(item["full_zip_url"])
                pages = int(item.get("extract_progress", {}).get("total_pages", 0))
                break
            if state == "failed":
                raise RuntimeError(f"MinerU failed: {item.get('err_msg')}")
        else:
            raise TimeoutError(f"MinerU batch {batch_id} timed out")

        # Step 4: Download & unzip
        zip_resp = await client.get(full_zip_url, timeout=180.0)
        zip_resp.raise_for_status()
        zip_path = out_dir / "result.zip"
        zip_path.write_bytes(zip_resp.content)
        extract_dir = out_dir / "extracted"
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_dir)

        md_files = list(extract_dir.rglob("*.md"))
        full_md = md_files[0].read_text(encoding="utf-8") if md_files else ""
        if full_md:
            (out_dir / "full.md").write_text(full_md, encoding="utf-8")

        content_lists = list(extract_dir.rglob("*_content_list.json"))
        blocks: list[dict[str, Any]] = []
        formula_cnt = 0
        table_cnt = 0
        bbox_sample: list[float] | None = None
        max_page = 0

        if content_lists:
            blocks = json.loads(content_lists[0].read_text(encoding="utf-8"))
            for blk in blocks:
                pidx = int(blk.get("page_idx", 0))
                max_page = max(max_page, pidx + 1)
                btype = str(blk.get("type", ""))
                if btype == "equation":
                    formula_cnt += 1
                elif btype == "table":
                    table_cnt += 1
                bbox = blk.get("bbox")
                if bbox and bbox_sample is None and isinstance(bbox, list):
                    bbox_vals = cast(list[float | int], bbox[:4])
                    bbox_sample = [float(x) for x in bbox_vals]

        img_cnt = len(list((extract_dir / "images").glob("*"))) if (extract_dir / "images").exists() else len(list(extract_dir.rglob("images/*")))

        return ParserRunSummary(
            paper=paper.slug,
            provider=f"mineru:{model_version}",
            status="ok",
            elapsed_sec=round(time.perf_counter() - t0, 2),
            pages=pages or max_page,
            block_count=len(blocks),
            has_bbox=bbox_sample is not None,
            bbox_sample=bbox_sample,
            markdown_chars=len(full_md),
            extracted_images=img_cnt,
            formula_block_count=formula_cnt,
            table_block_count=table_cnt,
            output_dir=str(out_dir),
        )
    except Exception as exc:  # noqa: BLE001
        return ParserRunSummary(
            paper=paper.slug,
            provider=f"mineru:{model_version}",
            status="error",
            elapsed_sec=round(time.perf_counter() - t0, 2),
            output_dir=str(out_dir),
            error=str(exc),
        )


async def main() -> None:
    load_dotenv(ROOT_DIR / ".env")
    paddle_url = os.environ["PADDLE_JOB_URL"]
    paddle_token = os.environ["PADDLE_API_TOKEN"]
    mineru_url = os.environ.get("MINERU_BASE_URL", "https://mineru.net/api/v4")
    mineru_key = os.environ["MINERU_API_KEY"]
    mineru_model = os.environ.get("MINERU_MODEL_VERSION", "vlm")

    papers = load_selected_papers(["FRBNet", "MDMS"])
    summaries: list[ParserRunSummary] = []

    # Run fast L0 locally first
    for paper in papers:
        res = run_pymupdf_l0(paper, OUT_ROOT / paper.slug / "pymupdf_l0")
        summaries.append(res)
        print(f"DONE {res.paper} | {res.provider} | {res.status} | {res.elapsed_sec}s | blocks={res.block_count}", flush=True)

    # Run all 3 cloud providers concurrently across both papers
    async with httpx.AsyncClient(follow_redirects=True) as client:
        tasks: list[Coroutine[Any, Any, ParserRunSummary]] = []
        for paper in papers:
            tasks.append(
                run_paddle_api(
                    client, paper, "PaddleOCR-VL-1.8", paddle_url, paddle_token,
                    OUT_ROOT / paper.slug / "paddle_vl_1_8",
                )
            )
            tasks.append(
                run_paddle_api(
                    client, paper, "PP-StructureV3", paddle_url, paddle_token,
                    OUT_ROOT / paper.slug / "paddle_structure_v3",
                )
            )
            tasks.append(
                run_mineru_api(
                    client, paper, mineru_url, mineru_key, mineru_model,
                    OUT_ROOT / paper.slug / f"mineru_{mineru_model}",
                )
            )
        cloud_results = await asyncio.gather(*tasks)
        for res in cloud_results:
            summaries.append(res)
            print(
                f"DONE {res.paper} | {res.provider} | {res.status} | {res.elapsed_sec}s "
                f"| pages={res.pages} blocks={res.block_count} bbox={res.has_bbox} "
                f"formulas={res.formula_block_count} tables={res.table_block_count} err={res.error}",
                flush=True,
            )

    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    report_path = OUT_ROOT / "benchmark_summary.json"
    report_path.write_text(
        json.dumps([s.model_dump() for s in summaries], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\nSaved benchmark summary to {report_path}")


if __name__ == "__main__":
    asyncio.run(main())
