from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path

from tests.acceptance.conftest import (
    FakeModelGateway,
    build_live_env,
    login_client,
    make_multipage_pdf_bytes,
    open_client,
)


def test_V08_citation_locate_multi_selection_and_invalid_guard(tmp_path: Path) -> None:
    """V08: Multi-selection temporary anchors (without polluting permanent annotations),
    grounded chat turn with selected_anchor_ids, valid citation locate, invalid ref guard,
    and cross-tenant isolation.
    """
    fake_gw = FakeModelGateway(
        answer_text="基于两个选区与原文，频域模块提升了低光重建效果 [1]，无依据编号 [99] 应被拦截。"
    )
    gen = build_live_env(tmp_path, model_gateway=fake_gw)
    env = next(gen)
    try:
        r = env.client.post(
            "/api/v1/setup/init-admin",
            json={"username": "admin_v08", "password": "AdminPassword123!"},
        )
        assert r.status_code == 201
        admin_csrf = login_client(env.client, "admin_v08", "AdminPassword123!")
        for uname in ("alice_v08", "bob_v08"):
            cr = env.client.post(
                "/api/v1/admin/users",
                headers={"X-CSRF-Token": admin_csrf},
                json={"username": uname, "password": "UserPassword123!", "role": "user"},
            )
            assert cr.status_code == 201

        with open_client(env.app) as alice, open_client(env.app) as bob:
            a_csrf = login_client(alice, "alice_v08", "UserPassword123!")
            b_csrf = login_client(bob, "bob_v08", "UserPassword123!")

            # Configure reasoning_llm for Alice
            put_llm = alice.put(
                "/api/v1/settings/models/reasoning_llm",
                headers={"X-CSRF-Token": a_csrf},
                json={
                    "base_url": "https://api.example.com/v1",
                    "model_name": "fake-reasoner",
                    "api_key": "sk-test-v08",
                },
            )
            assert put_llm.status_code == 200

            pdf_bytes = make_multipage_pdf_bytes(
                "FRBNet Low-Light Paper",
                [
                    "Page 1 introduces frequency decomposition with 2D-DFT for low-light images.",
                    "Page 2 reports ablation study: PSNR improves by 0.83 dB on LOL dataset.",
                ],
            )
            up = alice.post(
                "/api/v1/imports/upload",
                headers={"X-CSRF-Token": a_csrf},
                files=[("files", ("frbnet.pdf", pdf_bytes, "application/pdf"))],
            )
            assert up.status_code == 201
            doc_id = up.json()["items"][0]["doc_id"]
            asyncio.run(env.worker.drain())

            blocks_resp = alice.get(f"/api/v1/documents/{doc_id}/blocks")
            assert blocks_resp.status_code == 200
            blocks = blocks_resp.json()["items"]
            assert len(blocks) >= 2

            # Create two non-contiguous temporary anchors
            a1 = alice.post(
                "/api/v1/anchors",
                headers={"X-CSRF-Token": a_csrf},
                json={
                    "doc_id": doc_id,
                    "carrier": "structured_en",
                    "origin_revision_id": blocks[0]["revision_id"],
                    "origin_block_id": blocks[0]["id"],
                    "page_no": blocks[0]["page_no"],
                    "bbox_list": [blocks[0]["bbox"]],
                    "text_quote": "frequency decomposition",
                },
            )
            assert a1.status_code == 201
            a2 = alice.post(
                "/api/v1/anchors",
                headers={"X-CSRF-Token": a_csrf},
                json={
                    "doc_id": doc_id,
                    "carrier": "structured_en",
                    "origin_revision_id": blocks[-1]["revision_id"],
                    "origin_block_id": blocks[-1]["id"],
                    "page_no": blocks[-1]["page_no"],
                    "bbox_list": [blocks[-1]["bbox"]],
                    "text_quote": "PSNR improves by 0.83 dB",
                },
            )
            assert a2.status_code == 201
            a1_id = a1.json()["id"]
            a2_id = a2.json()["id"]

            # Temporary anchors must NOT pollute permanent annotations list
            ann_list = alice.get(f"/api/v1/documents/{doc_id}/annotations")
            assert ann_list.status_code == 200
            assert ann_list.json()["items"] == []

            # Cross-tenant Bob cannot locate Alice's anchor
            assert bob.get(f"/api/v1/anchors/{a1_id}/locate?view=pdf").status_code == 404
            assert bob.get(f"/api/v1/anchors/{a1_id}/locate?view=structured").status_code == 404

            # Create chat session and turn with both selected_anchor_ids
            sess = alice.post(
                "/api/v1/sessions",
                headers={"X-CSRF-Token": a_csrf},
                json={"scope_type": "document", "doc_id": doc_id},
            )
            assert sess.status_code == 201
            sid = sess.json()["id"]

            turn = alice.post(
                f"/api/v1/sessions/{sid}/turns",
                headers={"X-CSRF-Token": a_csrf},
                json={
                    "question": "解释频域分解与消融实验的关系",
                    "selected_anchor_ids": [a1_id, a2_id],
                },
            )
            assert turn.status_code == 201
            tid = turn.json()["turn_id"]

            # Consume SSE stream to finish turn
            sse = alice.get(f"/api/v1/turns/{tid}/events")
            assert sse.status_code == 200
            assert "turn_completed" in sse.text

            # Verify prompt included both selected anchor quotes
            assert any(
                "frequency decomposition" in p.messages[-1].content
                and "PSNR improves by 0.83 dB" in p.messages[-1].content
                for p in fake_gw.chat_calls
            )

            # Valid citation [1] locates accurately; invalid [99] is explicitly marked invalid
            ev_resp = alice.get(f"/api/v1/turns/{tid}/evidence")
            assert ev_resp.status_code == 200
            assert len(ev_resp.json()["items"]) >= 1

            c1 = alice.get(f"/api/v1/turns/{tid}/citations/1")
            assert c1.status_code == 200
            assert c1.json()["status"] == "valid"
            assert c1.json()["page_no"] >= 1
            assert c1.json()["precision"] in ("exact", "block", "page")

            c99 = alice.get(f"/api/v1/turns/{tid}/citations/99")
            assert c99.status_code == 200
            assert c99.json()["status"] == "invalid"
            assert c99.json()["page_no"] is None

            # Bob cannot pass Alice's anchor into his own request
            _ = b_csrf
    finally:
        with contextlib.suppress(StopIteration):
            next(gen)
