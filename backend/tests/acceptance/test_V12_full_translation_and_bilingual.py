from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, cast

import pytest
from tests.acceptance.conftest import (
    FakeModelGateway,
    LiveEnv,
    _ensure_migrated_and_clean,
    _paperreed_app_url,
    _super_db_url,
    make_multipage_pdf_bytes,
    open_client,
)

from paperreed.api.app import create_app
from paperreed.core.config import Settings
from paperreed.core.model_gateway import (
    ChatCompletionResult,
    GatewayCredentials,
    ModelPromptRequest,
)
from paperreed.worker.main import WorkerRunner


class TranslationFakeGateway(FakeModelGateway):
    """FakeModelGateway for partial failure, resume, hedging flags, and selection translation."""

    def __init__(self) -> None:
        super().__init__()
        self.fail_last_block_once = True
        self.translation_calls = 0

    async def chat_complete(
        self, creds: GatewayCredentials, prompt: ModelPromptRequest
    ) -> ChatCompletionResult:
        if prompt.purpose == "translation":
            self.translation_calls += 1
            self.chat_calls.append(prompt)
            raw_user = prompt.messages[-1].content
            start = raw_user.find('{"blocks"')
            payload = cast(dict[str, Any], json.loads(raw_user[start:]))
            blocks = cast(list[dict[str, Any]], payload.get("blocks", []))
            out: dict[str, str] = {}
            for idx, blk in enumerate(blocks):
                bid = str(blk["block_id"])
                text = str(blk["text"])
                if self.fail_last_block_once and idx == len(blocks) - 1 and len(blocks) > 1:
                    # Simulate transient missing block on first run -> partial status
                    continue
                if "may improve" in text.lower():
                    # Deliberately omit hedging marker to trigger 'flagged'
                    out[bid] = f"译文：{text}（直接提升）"
                else:
                    # Preserve placeholders & numbers faithfully
                    nums = " ".join(re.findall(r"\d+(?:\.\d+)?%?", text))
                    phs = " ".join(re.findall(r"__PH_\d+__", text))
                    out[bid] = f"中文学术译文：{phs} {nums} 低光图像频域分解模块。".strip()
            self.fail_last_block_once = False
            return ChatCompletionResult(
                content=json.dumps(out, ensure_ascii=False),
                model=creds.model_name,
                prompt_tokens=120,
                completion_tokens=90,
            )
        if prompt.purpose == "selection_translation":
            self.chat_calls.append(prompt)
            src = prompt.messages[-1].content
            return ChatCompletionResult(
                content=f"选区中文译文：{src}",
                model=creds.model_name,
                prompt_tokens=40,
                completion_tokens=20,
            )
        return await super().chat_complete(creds, prompt)


def _login(client: Any, username: str, password: str = "password123") -> None:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200
    client.headers["X-CSRF-Token"] = r.json()["csrf_token"]


def _setup_two_users(env: LiveEnv) -> None:
    r = env.client.post(
        "/api/v1/setup/init-admin", json={"username": "admin", "password": "password123"}
    )
    assert r.status_code == 201
    _login(env.client, "admin")
    for uname in ("usera", "userb"):
        r = env.client.post(
            "/api/v1/admin/users",
            json={"username": uname, "password": "password123", "role": "user"},
        )
        assert r.status_code == 201
    env.client.post("/api/v1/auth/logout")
    env.client.headers.pop("X-CSRF-Token", None)


@pytest.mark.asyncio
async def test_V12_full_translation_resume_reuse_zh_anchor_export_and_isolation(
    tmp_path: Path,
) -> None:
    super_url = _super_db_url()
    _ensure_migrated_and_clean(super_url)
    gateway = TranslationFakeGateway()
    settings = Settings(
        APP_ENV="test",
        DATABASE_URL=_paperreed_app_url(super_url),
        DATA_DIR=tmp_path / "data",
        APP_MASTER_KEY="slice5-v12-master-key",
        APP_SESSION_SECRET="slice5-v12-session-secret",
        OUTBOUND_ALLOW_PRIVATE=True,
    )
    app = create_app(settings=settings, model_gateway=gateway)
    worker = WorkerRunner(app.state.container, worker_id="v12-worker")

    with open_client(app) as client:
        env = LiveEnv(
            app=app,
            client=client,
            container=app.state.container,
            worker=worker,
            data_dir=tmp_path / "data",
            super_url=super_url,
        )
        _setup_two_users(env)

        # Login as UserA
        _login(client, "usera")

        pdf_bytes = make_multipage_pdf_bytes(
            "FRBNet Frequency Decomposition",
            [
                (
                    "1. Introduction\n\n"
                    "Our frequency module $F(u,v)$ may improve PSNR by 0.83 dB [1].\n\n"
                    "Experiments on LOL dataset reach 24.15 dB PSNR with low computational cost."
                ),
                (
                    "2. Ablation Study\n\n"
                    "Removing the 2D-DFT branch drops PSNR by 0.83 dB on LOL-v1 benchmark."
                ),
            ],
        )
        up = client.post(
            "/api/v1/imports/upload",
            files=[("files", ("frbnet.pdf", pdf_bytes, "application/pdf"))],
        )
        assert up.status_code == 201
        doc_id = up.json()["items"][0]["doc_id"]
        assert doc_id is not None

        # Drain L0 parsing + chunking
        await worker.drain()

        # 1. Offline degradation: starting translation without LLM configured returns 503 cleanly
        r_off = client.post(f"/api/v1/documents/{doc_id}/translation", json={})
        assert r_off.status_code == 503
        assert r_off.json()["code"] == "MODEL_NOT_CONFIGURED"

        # 2. Configure fast_llm & reasoning_llm for UserA
        for slot in ("fast_llm", "reasoning_llm"):
            cfg = client.put(
                f"/api/v1/settings/models/{slot}",
                json={
                    "source": "user",
                    "base_url": "http://127.0.0.1:9999/v1",
                    "model_name": "fake-llm",
                    "api_key": "sk-v12-fake-key",
                },
            )
            assert cfg.status_code == 200

        # 3. Start full-text translation -> first pass leaves 1 block failed => status='partial'
        r_start = client.post(
            f"/api/v1/documents/{doc_id}/translation",
            json={"glossary": {"PSNR": "峰值信噪比"}},
        )
        assert r_start.status_code == 202
        await worker.drain()

        r_art = client.get(f"/api/v1/documents/{doc_id}/translation")
        assert r_art.status_code == 200
        art = r_art.json()
        assert art["exists"] is True
        assert art["status"] == "partial"
        assert art["failed_blocks"] == 1
        assert art["done_blocks"] >= 1
        assert art["flagged_blocks"] >= 1  # hedging_drift detected

        # 4. Resume translation -> translates ONLY failed block, reaches 'ready'
        calls_before_resume = gateway.translation_calls
        r_resume = client.post(
            f"/api/v1/documents/{doc_id}/translation",
            json={"glossary": {"PSNR": "峰值信噪比"}},
        )
        assert r_resume.status_code == 202
        await worker.drain()
        assert gateway.translation_calls == calls_before_resume + 1

        art_ready = client.get(f"/api/v1/documents/{doc_id}/translation").json()
        assert art_ready["status"] == "ready"
        assert art_ready["failed_blocks"] == 0
        assert art_ready["done_blocks"] == art_ready["total_blocks"]

        # 5. Blocks endpoint overlays text_zh & translation_status
        blocks_resp = client.get(f"/api/v1/documents/{doc_id}/blocks").json()
        zh_blocks = [b for b in blocks_resp["items"] if b.get("text_zh")]
        assert len(zh_blocks) == art_ready["total_blocks"]
        target_blk = zh_blocks[0]

        # 6. Selection on Chinese translation (structured_zh) anchors back to English + PDF
        r_anc = client.post(
            "/api/v1/anchors",
            json={
                "doc_id": doc_id,
                "carrier": "structured_zh",
                "origin_revision_id": target_blk["revision_id"],
                "origin_block_id": target_blk["id"],
                "page_no": target_blk["page_no"],
                "bbox_list": [target_blk["bbox"]],
                "text_quote": "中文学术译文",
                "zh_quote": "中文学术译文",
            },
        )
        assert r_anc.status_code == 201
        anc = r_anc.json()
        assert anc["carrier"] == "structured_zh"
        assert anc["text_quote"] == target_blk["text_en"]
        assert anc["zh_quote"] == "中文学术译文"

        # Locate anchor in PDF view -> resolves back to original PDF page & bbox
        r_loc = client.get(f"/api/v1/anchors/{anc['id']}/locate?view=pdf")
        assert r_loc.status_code == 200
        assert r_loc.json()["page_no"] == target_blk["page_no"]

        # Selection translation endpoint
        r_sel_tr = client.post(f"/api/v1/anchors/{anc['id']}/translate")
        assert r_sel_tr.status_code == 200
        assert "选区中文译文" in r_sel_tr.json()["text_zh"]

        # 7. Exports: md, bilingual, and self-contained offline html
        for fmt, expected_ct in (
            ("md", "text/markdown"),
            ("bilingual", "text/markdown"),
            ("html", "text/html"),
        ):
            r_exp = client.get(f"/api/v1/documents/{doc_id}/translation/export?fmt={fmt}")
            assert r_exp.status_code == 200
            assert expected_ct in r_exp.headers["content-type"]
            assert "中文学术译文" in r_exp.text
            if fmt == "bilingual":
                assert "EN (p." in r_exp.text
            if fmt == "html":
                assert "@media print" in r_exp.text

        # 8. Revision-switch reuse: re-parse L0 -> reuses by source_sha256 without LLM
        calls_before_reparse = gateway.translation_calls
        r_rep = client.post(f"/api/v1/documents/{doc_id}/reparse", json={"channel": "l0_pymupdf"})
        assert r_rep.status_code == 202
        await worker.drain()
        assert gateway.translation_calls == calls_before_reparse  # Zero automatic paid calls!
        art_after_reparse = client.get(f"/api/v1/documents/{doc_id}/translation").json()
        assert art_after_reparse["done_blocks"] == art_ready["total_blocks"]

        # 9. Cross-tenant isolation: UserB gets 404 on UserA's translation & anchor endpoints
        client.post("/api/v1/auth/logout")
        client.headers.pop("X-CSRF-Token", None)
        _login(client, "userb")
        assert client.get(f"/api/v1/documents/{doc_id}/translation").status_code == 404
        assert client.post(f"/api/v1/documents/{doc_id}/translation", json={}).status_code == 404
        assert (
            client.get(f"/api/v1/documents/{doc_id}/translation/export?fmt=md").status_code == 404
        )
        assert client.post(f"/api/v1/anchors/{anc['id']}/translate").status_code == 404
