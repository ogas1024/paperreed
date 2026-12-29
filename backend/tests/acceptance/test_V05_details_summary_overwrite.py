from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path

from tests.acceptance.conftest import (
    FakeModelGateway,
    build_live_env,
    login_client,
    make_sample_pdf_bytes,
    open_client,
)


def test_V05_details_summary_overwrite_and_isolation(tmp_path: Path) -> None:
    """V05: 5-section AI summary + ai_brief_zh, manual edit overwrite protection (409),
    forced regenerate, Markdown export, offline/no-model graceful error, and UserA/UserB isolation.
    """
    fake_gw = FakeModelGateway()
    gen = build_live_env(tmp_path, model_gateway=fake_gw)
    env = next(gen)
    try:
        r = env.client.post(
            "/api/v1/setup/init-admin",
            json={"username": "admin_v05", "password": "AdminPassword123!"},
        )
        assert r.status_code == 201
        admin_csrf = login_client(env.client, "admin_v05", "AdminPassword123!")
        for uname in ("alice_v05", "bob_v05"):
            cr = env.client.post(
                "/api/v1/admin/users",
                headers={"X-CSRF-Token": admin_csrf},
                json={"username": uname, "password": "UserPassword123!", "role": "user"},
            )
            assert cr.status_code == 201

        with open_client(env.app) as alice, open_client(env.app) as bob:
            a_csrf = login_client(alice, "alice_v05", "UserPassword123!")
            b_csrf = login_client(bob, "bob_v05", "UserPassword123!")

            pdf_bytes = make_sample_pdf_bytes(
                "FRBNet Frequency Paper",
                "We introduce a 2D-DFT frequency decomposition module. "
                "Experiments on LOL achieve 24.15 dB PSNR (+0.83 dB ablation gain).",
            )
            up = alice.post(
                "/api/v1/imports/upload",
                headers={"X-CSRF-Token": a_csrf},
                files=[("files", ("frbnet.pdf", pdf_bytes, "application/pdf"))],
            )
            assert up.status_code == 201
            doc_id = up.json()["items"][0]["doc_id"]
            asyncio.run(env.worker.drain())

            # 1. Offline / no LLM configured -> clean 400 MODEL_NOT_CONFIGURED (no 500)
            no_llm = alice.post(
                f"/api/v1/documents/{doc_id}/summary/regenerate",
                headers={"X-CSRF-Token": a_csrf},
                json={"force_overwrite": False},
            )
            assert no_llm.status_code == 400
            assert no_llm.json()["code"] == "MODEL_NOT_CONFIGURED"

            # 2. Configure fast_llm and generate 5-section summary + ai_brief_zh
            put_fast = alice.put(
                "/api/v1/settings/models/fast_llm",
                headers={"X-CSRF-Token": a_csrf},
                json={
                    "base_url": "https://api.example.com/v1",
                    "model_name": "fake-fast-llm",
                    "api_key": "sk-v05-secret-sentinel",
                },
            )
            assert put_fast.status_code == 200

            gen_resp = alice.post(
                f"/api/v1/documents/{doc_id}/summary/regenerate",
                headers={"X-CSRF-Token": a_csrf},
                json={"force_overwrite": False},
            )
            assert gen_resp.status_code == 202
            asyncio.run(env.worker.drain())

            s1 = alice.get(f"/api/v1/documents/{doc_id}/summary")
            assert s1.status_code == 200
            s1_data = s1.json()
            assert s1_data["exists"] is True
            assert s1_data["is_manually_edited"] is False
            assert "FRBNet" in s1_data["abstract_md"]
            assert len(s1_data["keywords"]) >= 2
            assert "2D-DFT" in s1_data["contributions_md"]
            assert "DFT" in s1_data["method_md"]
            assert "24.15" in s1_data["experiments_md"]
            assert s1_data["takeaways_md"]
            assert len(s1_data["citations"]) >= 1

            # Verify 1-2 sentence ai_brief_zh populated on document
            doc_resp = alice.get(f"/api/v1/documents/{doc_id}")
            assert doc_resp.status_code == 200
            assert doc_resp.json()["ai_brief_zh"]
            assert "2D-DFT" in doc_resp.json()["ai_brief_zh"]

            # 3. Manually edit experiments_md -> sets is_manually_edited = True
            edited_exp = "人工核对修正：在 LOL-v1 上 PSNR 为 24.88 dB（非 24.15 dB）。"
            ed_resp = alice.put(
                f"/api/v1/documents/{doc_id}/summary",
                headers={"X-CSRF-Token": a_csrf, "If-Match": str(s1_data["revision"])},
                json={"experiments_md": edited_exp},
            )
            assert ed_resp.status_code == 200
            ed_data = ed_resp.json()
            assert ed_data["is_manually_edited"] is True
            assert ed_data["experiments_md"] == edited_exp

            # 4. Regenerate without force_overwrite=True MUST return 409 SUMMARY_MANUALLY_EDITED
            blocked = alice.post(
                f"/api/v1/documents/{doc_id}/summary/regenerate",
                headers={"X-CSRF-Token": a_csrf, "If-Match": str(ed_data["revision"])},
                json={"force_overwrite": False},
            )
            assert blocked.status_code == 409
            assert blocked.json()["code"] == "SUMMARY_MANUALLY_EDITED"

            # Manual edit remains intact and exports cleanly without leaking API key
            still_intact = alice.get(f"/api/v1/documents/{doc_id}/summary").json()
            assert still_intact["experiments_md"] == edited_exp

            exp_resp = alice.get(f"/api/v1/documents/{doc_id}/summary/export")
            assert exp_resp.status_code == 200
            assert "24.88 dB" in exp_resp.text
            assert "sk-v05-secret-sentinel" not in exp_resp.text

            # 5. Regenerate WITH force_overwrite=True succeeds
            forced = alice.post(
                f"/api/v1/documents/{doc_id}/summary/regenerate",
                headers={"X-CSRF-Token": a_csrf, "If-Match": str(ed_data["revision"])},
                json={"force_overwrite": True},
            )
            assert forced.status_code == 202
            asyncio.run(env.worker.drain())

            after_force = alice.get(f"/api/v1/documents/{doc_id}/summary").json()
            assert after_force["is_manually_edited"] is False
            assert "24.15" in after_force["experiments_md"]

            # 6. Cross-tenant Bob isolation -> 404 on every summary endpoint
            assert bob.get(f"/api/v1/documents/{doc_id}/summary").status_code == 404
            assert (
                bob.put(
                    f"/api/v1/documents/{doc_id}/summary",
                    headers={"X-CSRF-Token": b_csrf},
                    json={"abstract_md": "hijack"},
                ).status_code
                == 404
            )
            assert (
                bob.post(
                    f"/api/v1/documents/{doc_id}/summary/regenerate",
                    headers={"X-CSRF-Token": b_csrf},
                    json={"force_overwrite": True},
                ).status_code
                == 404
            )
            assert bob.get(f"/api/v1/documents/{doc_id}/summary/export").status_code == 404
    finally:
        with contextlib.suppress(StopIteration):
            next(gen)
