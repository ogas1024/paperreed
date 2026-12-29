from __future__ import annotations

import asyncio
import time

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
