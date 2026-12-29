from __future__ import annotations

import asyncio
from pathlib import Path

from tests.acceptance.conftest import (
    FakeModelGateway,
    LiveEnv,
    build_live_env,
    login_client,
    make_multipage_pdf_bytes,
    open_client,
)


def _drain_worker(env: LiveEnv, max_steps: int = 30) -> None:
    async def _run() -> None:
        for _ in range(max_steps):
            ran = await env.worker.run_once()
            if not ran:
                break

    asyncio.run(_run())


def test_V07_quick_chat_lifecycle_promote_discard_and_isolation(tmp_path: Path) -> None:
    gw = FakeModelGateway()
    gen = build_live_env(tmp_path, model_gateway=gw)
    env = next(gen)
    try:
        c = env.client
        r = c.post(
            "/api/v1/setup/init-admin",
            json={"username": "user_a_v07", "password": "Password123!"},
        )
        assert r.status_code == 201, r.text
        csrf_a = login_client(c, "user_a_v07", "Password123!")
        ha = {"X-CSRF-Token": csrf_a}

        assert (
            c.post(
                "/api/v1/admin/users",
                json={"username": "user_b_v07", "password": "Password123!", "role": "user"},
                headers=ha,
            ).status_code
            == 201
        )
        assert (
            c.put(
                "/api/v1/settings/models/reasoning_llm",
                json={
                    "source": "user",
                    "base_url": "https://fake.example.com/v1",
                    "model_name": "fake-reasoner",
                    "api_key": "sk-test-v07-1234",
                },
                headers=ha,
            ).status_code
            == 200
        )

        pdf = make_multipage_pdf_bytes(
            "V07 Multi-Page Paper",
            [
                "Page 1 introduction to illumination.",
                "Page 2 introduces the Frequency Decomposition Term.",
                "Page 3 describes datasets.",
                "Page 4 presents Table 2 PSNR ablation results of 24.5 dB.",
            ],
        )
        up = c.post(
            "/api/v1/imports/upload",
            files=[("files", ("v07.pdf", pdf, "application/pdf"))],
            headers=ha,
        )
        assert up.status_code == 201
        doc_id = str(up.json()["items"][0]["doc_id"])
        _drain_worker(env)

        # Create 2 temporary anchors on page 2 and page 4
        a1 = c.post(
            "/api/v1/anchors",
            json={
                "doc_id": doc_id,
                "carrier": "pdf_text",
                "page_no": 2,
                "bbox_list": [[0.1, 0.2, 0.8, 0.25]],
                "text_quote": "Frequency Decomposition Term",
            },
            headers=ha,
        )
        assert a1.status_code == 201
        a1_id = str(a1.json()["id"])

        a2 = c.post(
            "/api/v1/anchors",
            json={
                "doc_id": doc_id,
                "carrier": "pdf_text",
                "page_no": 4,
                "bbox_list": [[0.1, 0.2, 0.8, 0.25]],
                "text_quote": "Table 2 PSNR ablation results",
            },
            headers=ha,
        )
        assert a2.status_code == 201
        a2_id = str(a2.json()["id"])

        # Open two Quick Chats (ephemeral)
        qc1 = c.post(
            "/api/v1/sessions",
            json={
                "scope_type": "document",
                "doc_id": doc_id,
                "origin_anchor_id": a1_id,
                "is_ephemeral": True,
                "work_depth": "fast",
            },
            headers=ha,
        )
        assert qc1.status_code == 201
        qc1_id = str(qc1.json()["id"])
        assert qc1.json()["is_ephemeral"] is True
        assert qc1.json()["ephemeral_lease_until"] is not None

        qc2 = c.post(
            "/api/v1/sessions",
            json={
                "scope_type": "document",
                "doc_id": doc_id,
                "origin_anchor_id": a2_id,
                "is_ephemeral": True,
                "work_depth": "fast",
            },
            headers=ha,
        )
        assert qc2.status_code == 201
        qc2_id = str(qc2.json()["id"])

        # Heartbeat renews lease
        hb = c.post(f"/api/v1/sessions/{qc1_id}/heartbeat", headers=ha)
        assert hb.status_code == 200
        assert hb.json()["ephemeral_lease_until"] is not None

        # Ask in qc2
        t2 = c.post(
            f"/api/v1/sessions/{qc2_id}/turns",
            json={
                "question": "解释 Table 2 的 PSNR 消融结果",
                "selected_anchor_ids": [a2_id],
                "retrieval_method": "bm25",
            },
            headers=ha,
        )
        assert t2.status_code == 201
        c.get(f"/api/v1/turns/{t2.json()['turn_id']}/events")

        # Ephemeral sessions MUST NOT appear in /sessions list or /sessions/search
        assert c.get("/api/v1/sessions").json()["items"] == []
        assert c.get("/api/v1/sessions/search?q=PSNR").json()["items"] == []

        # Temporary selections MUST NOT pollute permanent annotations list
        assert c.get(f"/api/v1/documents/{doc_id}/annotations").json()["items"] == []

        # Discard qc1
        assert c.delete(f"/api/v1/sessions/{qc1_id}", headers=ha).status_code == 204
        assert c.get(f"/api/v1/sessions/{qc1_id}").status_code == 404

        # Promote qc2 -> atomic & idempotent, preserves turns & messages, now searchable
        p1 = c.post(f"/api/v1/sessions/{qc2_id}/promote", headers=ha)
        assert p1.status_code == 200
        assert p1.json()["is_ephemeral"] is False
        assert p1.json()["ephemeral_lease_until"] is None
        # Idempotent second promote
        p2 = c.post(f"/api/v1/sessions/{qc2_id}/promote", headers=ha)
        assert p2.status_code == 200
        assert p2.json()["is_ephemeral"] is False

        assert len(c.get("/api/v1/sessions").json()["items"]) == 1
        hits = c.get("/api/v1/sessions/search?q=PSNR").json()["items"]
        assert len(hits) == 1
        assert hits[0]["session"]["id"] == qc2_id

        detail = c.get(f"/api/v1/sessions/{qc2_id}").json()
        assert len(detail["turns"]) == 1
        assert len(detail["messages"]) == 2

        # Cross-tenant isolation: UserB cannot heartbeat, promote, search, or view UserA's session
        with open_client(env.app) as cb:
            csrf_b = login_client(cb, "user_b_v07", "Password123!")
            hb_headers = {"X-CSRF-Token": csrf_b}
            assert cb.get(f"/api/v1/sessions/{qc2_id}").status_code == 404
            assert (
                cb.post(f"/api/v1/sessions/{qc2_id}/promote", headers=hb_headers).status_code == 404
            )
            assert (
                cb.post(f"/api/v1/sessions/{qc2_id}/heartbeat", headers=hb_headers).status_code
                == 404
            )
            assert cb.get("/api/v1/sessions/search?q=PSNR").json()["items"] == []
    finally:
        gen.close()
