from __future__ import annotations

import asyncio
from pathlib import Path

from tests.acceptance.conftest import (
    FakeModelGateway,
    build_live_env,
    login_client,
    make_multipage_pdf_bytes,
)


def test_V06_cross_lingual_zh_query_retrieves_english_block_and_locates_pdf_page(
    tmp_path: Path,
) -> None:
    """V06: Query an untranslated English paper in Chinese -> retrieve target English block
    via cross-lingual expansion + hybrid retrieval, cite [1], and locate PDF physical page."""
    fake_gw = FakeModelGateway(
        dim=16,
        expansion_map={"频域分解": ["frequency decomposition", "2D-DFT", "PSNR", "ablation"]},
        answer_text=(
            "作者采用 2D-DFT 频域分解模块分离幅值与相位，并在消融实验中将 PSNR 提升了 0.83 dB [1]。"
        ),
    )
    gen = build_live_env(tmp_path, model_gateway=fake_gw)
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

        for slot, model in (
            ("fast_llm", "gpt-4o-mini"),
            ("reasoning_llm", "gpt-4o"),
            ("embedding", "text-embedding-3-small"),
        ):
            assert (
                client.put(
                    f"/api/v1/settings/models/{slot}",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "source": "user",
                        "base_url": "https://api.openai.com/v1",
                        "model_name": model,
                        "api_key": f"sk-v06-{slot}",
                        "extra_params": {"dim": 16} if slot == "embedding" else {},
                        "is_enabled": True,
                    },
                ).status_code
                == 200
            )

        # Pure English 3-page paper (no translation generated!)
        pdf = make_multipage_pdf_bytes(
            "FRBNet: Frequency-Domain Radial Basis Network",
            [
                "Abstract: We study low-light vision adaptation for downstream perception tasks.",
                "Section 2 Related Work: Prior methods rely on synthetic Dark ISP pipelines.",
                (
                    "Section 3 Method and Ablation: We design a 2D-DFT frequency decomposition "
                    "module that decouples amplitude and phase. In our ablation study, adding "
                    "this frequency decomposition module improves PSNR by 0.83 dB on LOL-v2."
                ),
            ],
        )
        r_up = client.post(
            "/api/v1/imports/upload",
            headers={"X-CSRF-Token": csrf},
            files=[("files", ("frbnet_en.pdf", pdf, "application/pdf"))],
        )
        assert r_up.status_code == 201
        doc_id = r_up.json()["items"][0]["doc_id"]

        asyncio.run(env.worker.drain())
        doc = client.get(f"/api/v1/documents/{doc_id}").json()
        assert doc["translation_status"] == "idle"
        assert doc["bm25_status"] == "ready"
        assert doc["vector_status"] == "ready"

        sess_id = client.post(
            "/api/v1/sessions",
            headers={"X-CSRF-Token": csrf},
            json={"scope_type": "document", "doc_id": doc_id},
        ).json()["id"]

        turn_created = client.post(
            f"/api/v1/sessions/{sess_id}/turns",
            headers={"X-CSRF-Token": csrf},
            json={"question": "作者是如何设计频域分解模块的？消融实验提升了多少 PSNR？"},
        ).json()
        assert turn_created["retrieval_mode_planned"] == "hybrid"
        turn_id = turn_created["turn_id"]

        sse = client.get(f"/api/v1/turns/{turn_id}/events")
        assert sse.status_code == 200
        assert "turn_completed" in sse.text
        assert "citations_verified" in sse.text

        # Verify evidence ledger has English block on page 3 and citation [1] resolves to page 3
        ev = client.get(f"/api/v1/turns/{turn_id}/evidence").json()
        assert ev["retrieval_mode_actual"] == "hybrid"
        assert len(ev["items"]) >= 1
        assert ev["items"][0]["page_no"] == 3
        assert "0.83 dB" in ev["items"][0]["snippet"]

        cite1 = client.get(f"/api/v1/turns/{turn_id}/citations/1").json()
        assert cite1["status"] == "valid"
        assert cite1["doc_id"] == doc_id
        assert cite1["page_no"] == 3
        assert cite1["block_id"] is not None
        assert len(cite1["bbox"]) == 4

        # Invalid fabricated citation [9] must resolve as invalid
        cite9 = client.get(f"/api/v1/turns/{turn_id}/citations/9").json()
        assert cite9["status"] == "invalid"

        # Replay via Last-Event-ID must NOT invoke LLM a second time
        calls_before_replay = len(fake_gw.chat_calls)
        sse_replay = client.get(
            f"/api/v1/turns/{turn_id}/events",
            headers={"Last-Event-ID": "1"},
        )
        assert sse_replay.status_code == 200
        assert len(fake_gw.chat_calls) == calls_before_replay
    finally:
        gen.close()
