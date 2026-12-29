from __future__ import annotations

import asyncio
import time
from pathlib import Path

from tests.acceptance.conftest import LiveEnv, login_client, make_sample_pdf_bytes


def test_V03_offline_zero_wait_reading_and_degradation(live_env: LiveEnv) -> None:
    """V03: With zero external models configured, PDF is readable within 2s and L0 works offline."""
    client = live_env.client
    assert (
        client.post(
            "/api/v1/setup/init-admin",
            json={"username": "admin", "password": "AdminPassword123"},
        ).status_code
        == 201
    )
    csrf = login_client(client, "admin", "AdminPassword123")

    # Confirm explicit offline/unconfigured flags with zero 500s
    me = client.get("/api/v1/auth/me").json()
    assert me["ai_ready"] is False
    assert me["embedding_ready"] is False

    models = client.get("/api/v1/settings/models").json()
    assert len(models) == 6
    assert all(m["configured"] is False for m in models)

    # Upload PDF and verify immediate FILE_SAVED + Range streaming in <= 2.0 seconds
    pdf_bytes = make_sample_pdf_bytes(
        "Offline Reading Verification Paper",
        "This paper must be readable immediately without any LLM or Embedding key.",
    )
    started = time.perf_counter()
    r_up = client.post(
        "/api/v1/imports/upload",
        headers={"X-CSRF-Token": csrf},
        files=[("files", ("offline.pdf", pdf_bytes, "application/pdf"))],
    )
    assert r_up.status_code == 201
    receipt = r_up.json()["items"][0]
    doc_id = receipt["doc_id"]
    pdf_url = receipt["pdf_url"]
    assert pdf_url == f"/api/v1/documents/{doc_id}/pdf"

    # Immediately stream first 512 bytes via HTTP Range (no worker needed yet!)
    r_range = client.get(pdf_url, headers={"Range": "bytes=0-511"})
    elapsed = time.perf_counter() - started
    assert r_range.status_code == 206
    assert r_range.content.startswith(b"%PDF-")
    assert elapsed < 2.0, f"Zero-wait reading took {elapsed:.3f}s (> 2.0s budget)"

    # Verify status is FILE_SAVED while parse is still pending
    st_before = client.get(f"/api/v1/documents/{doc_id}/status").json()
    assert st_before["file_status"] == "file_saved"
    assert st_before["parse_status"] == "pending"
    assert st_before["index_status"]["vector_ready"] is False

    # Run local L0 parse offline -> active_revision_id atomically published
    asyncio.run(live_env.worker.drain())
    st_after = client.get(f"/api/v1/documents/{doc_id}/status").json()
    assert st_after["parse_status"] == "ready"
    assert st_after["active_revision_id"] is not None

    blocks = client.get(f"/api/v1/documents/{doc_id}/blocks").json()["items"]
    assert len(blocks) >= 1
    assert any("Offline Reading Verification Paper" in b["text_en"] for b in blocks)


def test_V03_bm25_degradation_and_vector_rebuild(tmp_path: Path) -> None:
    """V03 (BM25 degradation & rebuild): Missing embedding degrades explicitly to bm25_only,
    then recovers to hybrid once embedding is configured and vectors are rebuilt."""
    from tests.acceptance.conftest import FakeModelGateway, build_live_env

    fake_gw = FakeModelGateway(dim=16)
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

        # Configure LLM only (NO Embedding configured yet)
        assert (
            client.put(
                "/api/v1/settings/models/reasoning_llm",
                headers={"X-CSRF-Token": csrf},
                json={
                    "source": "user",
                    "base_url": "https://api.openai.com/v1",
                    "model_name": "gpt-4o",
                    "api_key": "sk-llm-only-1234",
                    "is_enabled": True,
                },
            ).status_code
            == 200
        )

        pdf = make_sample_pdf_bytes(
            "BM25 Fallback Paper",
            "Wavelet decomposition improves offline low-light visibility by 1.2 dB PSNR.",
        )
        r_up = client.post(
            "/api/v1/imports/upload",
            headers={"X-CSRF-Token": csrf},
            files=[("files", ("bm25_only.pdf", pdf, "application/pdf"))],
        )
        assert r_up.status_code == 201
        doc_id = r_up.json()["items"][0]["doc_id"]

        # Drain worker -> L0 + chunks ready, vector stays idle
        asyncio.run(env.worker.drain())
        st1 = client.get(f"/api/v1/documents/{doc_id}/status").json()
        assert st1["bm25_status"] == "ready"
        assert st1["vector_status"] == "idle"
        assert st1["index_status"] == {"bm25_ready": True, "vector_ready": False}

        # Ask in hybrid mode -> must explicitly degrade to bm25_only and list missing_vector_doc_ids
        sess_id = client.post(
            "/api/v1/sessions",
            headers={"X-CSRF-Token": csrf},
            json={"scope_type": "document", "doc_id": doc_id},
        ).json()["id"]
        t1 = client.post(
            f"/api/v1/sessions/{sess_id}/turns",
            headers={"X-CSRF-Token": csrf},
            json={"question": "wavelet decomposition PSNR", "retrieval_method": "hybrid"},
        ).json()
        assert t1["retrieval_mode_planned"] == "bm25_only"
        assert doc_id in t1["missing_vector_doc_ids"]

        sse1 = client.get(f"/api/v1/turns/{t1['turn_id']}/events")
        assert sse1.status_code == 200
        assert '"retrieval_mode_actual":"bm25_only"' in sse1.text
        assert "turn_completed" in sse1.text

        ev1 = client.get(f"/api/v1/turns/{t1['turn_id']}/evidence").json()
        assert ev1["retrieval_mode_actual"] == "bm25_only"
        assert len(ev1["items"]) >= 1

        # Now configure Embedding and trigger one-click vector rebuild
        assert (
            client.put(
                "/api/v1/settings/models/embedding",
                headers={"X-CSRF-Token": csrf},
                json={
                    "source": "user",
                    "base_url": "https://api.openai.com/v1",
                    "model_name": "text-embedding-3-small",
                    "api_key": "sk-emb-recovered-5678",
                    "extra_params": {"dim": 16},
                    "is_enabled": True,
                },
            ).status_code
            == 200
        )
        r_reidx = client.post(
            f"/api/v1/documents/{doc_id}/reindex",
            headers={"X-CSRF-Token": csrf},
            json={"rebuild_chunks": False, "rebuild_vectors": True},
        )
        assert r_reidx.status_code == 202
        assert r_reidx.json()["status"] == "enqueued"

        asyncio.run(env.worker.drain())
        st2 = client.get(f"/api/v1/documents/{doc_id}/status").json()
        assert st2["vector_status"] == "ready"
        assert st2["index_status"] == {"bm25_ready": True, "vector_ready": True}

        # Next turn now runs in true hybrid mode
        t2 = client.post(
            f"/api/v1/sessions/{sess_id}/turns",
            headers={"X-CSRF-Token": csrf},
            json={"question": "wavelet decomposition PSNR", "retrieval_method": "hybrid"},
        ).json()
        assert t2["retrieval_mode_planned"] == "hybrid"
        assert t2["missing_vector_doc_ids"] == []
        sse2 = client.get(f"/api/v1/turns/{t2['turn_id']}/events")
        assert sse2.status_code == 200
        assert '"retrieval_mode_actual":"hybrid"' in sse2.text
    finally:
        gen.close()
