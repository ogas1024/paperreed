from __future__ import annotations

import asyncio
import io
import json
import zipfile
from pathlib import Path
from uuid import UUID

import httpx
from tests.acceptance.conftest import (
    FakeModelGateway,
    build_live_env,
    login_client,
    make_sample_pdf_bytes,
)


def _make_mineru_zip_bytes(text: str) -> bytes:
    buf = io.BytesIO()
    content_list = [
        {
            "type": "text",
            "text": text,
            "text_level": 1,
            "bbox": [100, 100, 900, 180],
            "page_idx": 0,
        },
        {
            "type": "equation",
            "text": "$$E = mc^2 \\tag{1}$$",
            "bbox": [200, 300, 800, 360],
            "page_idx": 0,
        },
    ]
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("paper_content_list.json", json.dumps(content_list))
    return buf.getvalue()


def _make_paddle_jsonl(text: str) -> str:
    payload = {
        "result": {
            "layoutParsingResults": [
                {
                    "prunedResult": {
                        "width": 1000,
                        "height": 1000,
                        "parsing_res_list": [
                            {
                                "block_label": "doc_title",
                                "block_bbox": [100, 100, 900, 180],
                                "block_content": text,
                            },
                            {
                                "block_label": "display_formula",
                                "block_bbox": [200, 300, 750, 360],
                                "block_content": "$$y = Wx + b$$",
                            },
                            {
                                "block_label": "formula_number",
                                "block_bbox": [820, 310, 900, 350],
                                "block_content": "(1)",
                            },
                        ],
                    }
                }
            ]
        }
    }
    return json.dumps(payload) + "\n"


def test_l1_mineru_failover_to_paddle_and_l0_never_overwrites_l1(tmp_path: Path) -> None:
    """MinerU failure triggers automatic Paddle failover; later L0 never overwrites L1."""
    paddle_submits = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal paddle_submits
        url = str(request.url)
        # MinerU returns terminal failed state on poll
        if "mineru.example.com" in url and url.endswith("/file-urls/batch"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "batch_id": "mineru-batch-1",
                        "file_urls": ["https://oss.example.com/upload/1"],
                    },
                },
            )
        if "oss.example.com" in url:
            return httpx.Response(200)
        if "mineru.example.com" in url and "/extract-results/batch/" in url:
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "extract_result": [{"state": "failed", "err_msg": "upstream GPU OOM"}]
                    },
                },
            )
        # Paddle succeeds cleanly
        if url == "paddle.example.com/jobs" or url.endswith("/jobs"):
            paddle_submits += 1
            return httpx.Response(200, json={"data": {"jobId": "paddle-job-42"}})
        if "paddle.example.com/jobs/paddle-job-42" in url:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "state": "done",
                        "extractProgress": {"extractedPages": 1},
                        "resultUrl": {"jsonUrl": "https://cdn.example.com/paddle-42.jsonl"},
                    }
                },
            )
        if "cdn.example.com/paddle-42.jsonl" in url:
            return httpx.Response(200, text=_make_paddle_jsonl("Paddle Failover Title"))
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    gen = build_live_env(
        tmp_path,
        l1_transport=transport,
        model_gateway=FakeModelGateway(),
        l1_poll_interval_sec=0.0,
    )
    env = next(gen)
    try:
        client = env.client
        assert (
            client.post(
                "/api/v1/setup/init-admin",
                json={"username": "admin", "password": "AdminPassword123"},
            ).status_code
            == 201
        )
        csrf = login_client(client, "admin", "AdminPassword123")

        # Configure both parser_mineru and parser_paddle
        assert (
            client.put(
                "/api/v1/settings/models/parser_mineru",
                headers={"X-CSRF-Token": csrf},
                json={
                    "source": "user",
                    "base_url": "https://mineru.example.com/api/v4",
                    "model_name": "vlm",
                    "api_key": "sk-mineru-test",
                    "is_enabled": True,
                },
            ).status_code
            == 200
        )
        assert (
            client.put(
                "/api/v1/settings/models/parser_paddle",
                headers={"X-CSRF-Token": csrf},
                json={
                    "source": "user",
                    "base_url": "https://paddle.example.com/jobs",
                    "model_name": "PaddleOCR-VL-1.8",
                    "api_key": "sk-paddle-test",
                    "is_enabled": True,
                },
            ).status_code
            == 200
        )

        pdf = make_sample_pdf_bytes("Failover Test Paper", "Original L0 body text.")
        r_up = client.post(
            "/api/v1/imports/upload",
            headers={"X-CSRF-Token": csrf},
            files=[("files", ("failover.pdf", pdf, "application/pdf"))],
        )
        assert r_up.status_code == 201
        doc_id = UUID(r_up.json()["items"][0]["doc_id"])

        asyncio.run(env.worker.drain())
        assert paddle_submits == 1

        revs = client.get(f"/api/v1/documents/{doc_id}/revisions").json()
        active_id = revs["active_revision_id"]
        active_rev = next(r for r in revs["items"] if r["id"] == active_id)
        assert active_rev["channel"] == "l1_paddle_vl"
        assert active_rev["requested_by"] == "failover"

        blocks = client.get(f"/api/v1/documents/{doc_id}/blocks").json()["items"]
        assert any(b["block_type"] == "math" and r"\tag{1}" in (b["latex"] or "") for b in blocks)
    finally:
        gen.close()


def test_l1_remote_job_id_resume_skips_duplicate_submit(tmp_path: Path) -> None:
    """If a MinerU task crashes after persisting remote_job_id, retry polls without resubmitting."""
    mineru_submits = 0
    poll_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal mineru_submits, poll_calls
        url = str(request.url)
        if url.endswith("/file-urls/batch"):
            mineru_submits += 1
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "batch_id": "mineru-resume-99",
                        "file_urls": ["https://oss.example.com/upload/99"],
                    },
                },
            )
        if "oss.example.com" in url:
            return httpx.Response(200)
        if "/extract-results/batch/mineru-resume-99" in url:
            poll_calls += 1
            if poll_calls == 1:
                return httpx.Response(503)  # transient failure on first attempt after submit
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "extract_result": [
                            {
                                "state": "done",
                                "full_zip_url": "https://cdn.example.com/mineru-99.zip",
                                "extract_progress": {"total_pages": 1},
                            }
                        ]
                    },
                },
            )
        if "cdn.example.com/mineru-99.zip" in url:
            return httpx.Response(200, content=_make_mineru_zip_bytes("MinerU Resumed Title"))
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    gen = build_live_env(
        tmp_path,
        l1_transport=transport,
        model_gateway=FakeModelGateway(),
        l1_poll_interval_sec=0.0,
    )
    env = next(gen)
    try:
        client = env.client
        assert (
            client.post(
                "/api/v1/setup/init-admin",
                json={"username": "admin", "password": "AdminPassword123"},
            ).status_code
            == 201
        )
        csrf = login_client(client, "admin", "AdminPassword123")
        assert (
            client.put(
                "/api/v1/settings/models/parser_mineru",
                headers={"X-CSRF-Token": csrf},
                json={
                    "source": "user",
                    "base_url": "https://mineru.example.com/api/v4",
                    "model_name": "vlm",
                    "api_key": "sk-mineru-test",
                    "is_enabled": True,
                },
            ).status_code
            == 200
        )

        pdf = make_sample_pdf_bytes("Resume Test Paper", "Body text for resume test.")
        r_up = client.post(
            "/api/v1/imports/upload",
            headers={"X-CSRF-Token": csrf},
            files=[("files", ("resume.pdf", pdf, "application/pdf"))],
        )
        doc_id = UUID(r_up.json()["items"][0]["doc_id"])

        # First drain: L0 succeeds, MinerU submits once and hits 503 on poll -> retry_wait
        asyncio.run(env.worker.drain())
        assert mineru_submits == 1

        # Make retry_wait task runnable immediately and drain again
        from datetime import timedelta

        from sqlalchemy import create_engine, text

        from paperreed.core.storage import utc_now

        super_engine = create_engine(env.super_url)
        with super_engine.begin() as conn:
            conn.execute(
                text("UPDATE background_tasks SET run_after = :now WHERE status = 'retry_wait'"),
                {"now": utc_now() - timedelta(seconds=1)},
            )
        super_engine.dispose()

        asyncio.run(env.worker.drain())
        # Must NOT have submitted a second time!
        assert mineru_submits == 1
        assert poll_calls >= 2

        revs = client.get(f"/api/v1/documents/{doc_id}/revisions").json()
        active_rev = next(r for r in revs["items"] if r["id"] == revs["active_revision_id"])
        assert active_rev["channel"] == "l1_mineru_vlm"
    finally:
        gen.close()
