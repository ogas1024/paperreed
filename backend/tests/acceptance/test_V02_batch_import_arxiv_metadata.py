from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
from tests.acceptance.conftest import (
    build_live_env,
    login_client,
    make_no_text_pdf_bytes,
    make_sample_pdf_bytes,
)

_ARXIV_XML_OK = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/2401.11111v1</id>
    <published>2024-01-15T00:00:00Z</published>
    <title>Mocked ArXiv Low-Light Paper</title>
    <summary>A mocked abstract for acceptance test V02.</summary>
    <author><name>Alice Zhang</name></author>
    <author><name>Bob Li</name></author>
    <arxiv:doi>10.1000/mock.2401</arxiv:doi>
  </entry>
</feed>
"""

_ARXIV_XML_DL_FAIL = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2401.22222v1</id>
    <published>2024-02-20T00:00:00Z</published>
    <title>ArXiv Paper With Failed PDF Download</title>
    <summary>Metadata succeeds while PDF download fails.</summary>
    <author><name>Carol Wang</name></author>
  </entry>
</feed>
"""


def test_V02_mixed_upload_dedupe_arxiv_and_metadata_edit(tmp_path: Path) -> None:
    """V02: Mixed batch upload + SHA-256 dedupe + batch arXiv + metadata edit & search."""
    arxiv_pdf_bytes = make_sample_pdf_bytes(
        "Mocked ArXiv Low-Light Paper",
        "Downloaded from mocked arXiv endpoint.",
    )

    def _arxiv_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "id_list=2401.11111" in url:
            return httpx.Response(200, text=_ARXIV_XML_OK)
        if "id_list=2401.22222" in url:
            return httpx.Response(200, text=_ARXIV_XML_DL_FAIL)
        if url.endswith("/2401.11111.pdf"):
            return httpx.Response(200, content=arxiv_pdf_bytes)
        if url.endswith("/2401.22222.pdf"):
            return httpx.Response(404, text="Not Found")
        return httpx.Response(404)

    gen = build_live_env(tmp_path, arxiv_transport=httpx.MockTransport(_arxiv_handler))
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

        # 1. Seed one existing PDF and edit its title/note
        existing_pdf = make_sample_pdf_bytes("Original Paper", "Body content for seed paper.")
        r_seed = client.post(
            "/api/v1/imports/upload",
            headers={"X-CSRF-Token": csrf},
            files=[("files", ("seed.pdf", existing_pdf, "application/pdf"))],
        )
        assert r_seed.status_code == 201
        seed_doc_id = r_seed.json()["items"][0]["doc_id"]
        assert (
            client.patch(
                f"/api/v1/documents/{seed_doc_id}",
                headers={"X-CSRF-Token": csrf, "If-Match": "1"},
                json={"title": "Keep My Edited Title", "quick_note": "Important note"},
            ).status_code
            == 200
        )

        # 2. Mixed batch upload: valid new PDF + duplicate + invalid non-PDF + no-text PDF
        valid_new = make_sample_pdf_bytes("Brand New Paper", "Fresh text paragraph.")
        no_text = make_no_text_pdf_bytes()
        r_batch = client.post(
            "/api/v1/imports/upload",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "batch-v02-1"},
            files=[
                ("files", ("new.pdf", valid_new, "application/pdf")),
                ("files", ("dup.pdf", existing_pdf, "application/pdf")),
                ("files", ("bad.pdf", b"not-a-pdf-at-all", "application/pdf")),
                ("files", ("scanned.pdf", no_text, "application/pdf")),
            ],
        )
        assert r_batch.status_code == 201
        outcomes = [item["outcome"] for item in r_batch.json()["items"]]
        assert outcomes == ["created", "duplicate", "failed", "created"]
        new_doc_id = r_batch.json()["items"][0]["doc_id"]
        scanned_doc_id = r_batch.json()["items"][3]["doc_id"]

        # Duplicate did NOT overwrite existing user-edited title
        seed_doc = client.get(f"/api/v1/documents/{seed_doc_id}").json()
        assert seed_doc["title"] == "Keep My Edited Title"
        assert seed_doc["quick_note"] == "Important note"

        # 3. Batch arXiv collect (2 valid + 1 invalid)
        r_arxiv = client.post(
            "/api/v1/imports/arxiv",
            headers={"X-CSRF-Token": csrf},
            json={
                "refs": [
                    "https://arxiv.org/abs/2401.11111v2",
                    "2401.22222",
                    "not-an-arxiv-link",
                ]
            },
        )
        assert r_arxiv.status_code == 201
        arxiv_items = r_arxiv.json()["items"]
        assert [i["outcome"] for i in arxiv_items] == [
            "pending_download",
            "pending_download",
            "failed",
        ]
        arxiv_ok_id = arxiv_items[0]["doc_id"]
        arxiv_fail_id = arxiv_items[1]["doc_id"]

        # Pre-edit title on arxiv_ok_id to prove user_edited_fields protects against late fetch
        assert (
            client.patch(
                f"/api/v1/documents/{arxiv_ok_id}",
                headers={"X-CSRF-Token": csrf, "If-Match": "1"},
                json={"title": "Manually Named Before Fetch"},
            ).status_code
            == 200
        )

        # Drive worker to completion
        asyncio.run(env.worker.drain())

        # Verify scanned PDF marked degraded with fallback crop, yet original PDF readable
        scanned_doc = client.get(f"/api/v1/documents/{scanned_doc_id}").json()
        assert scanned_doc["parse_status"] == "degraded"
        assert client.get(f"/api/v1/documents/{scanned_doc_id}/pdf").status_code == 200
        scanned_blocks = client.get(f"/api/v1/documents/{scanned_doc_id}/blocks").json()["items"]
        assert len(scanned_blocks) == 1
        assert scanned_blocks[0]["block_type"] == "fallback"
        assert scanned_blocks[0]["asset_url"] is not None
        assert client.get(scanned_blocks[0]["asset_url"]).status_code == 200

        # Verify arXiv #1 succeeded while respecting user_edited_fields on title
        ok_doc = client.get(f"/api/v1/documents/{arxiv_ok_id}").json()
        assert ok_doc["title"] == "Manually Named Before Fetch"
        assert ok_doc["authors"] == ["Alice Zhang", "Bob Li"]
        assert ok_doc["year"] == 2024
        assert ok_doc["file_status"] == "file_saved"
        assert ok_doc["parse_status"] == "ready"

        # Verify arXiv #2 preserved entry with download_failed and allows manual PDF attach
        fail_doc = client.get(f"/api/v1/documents/{arxiv_fail_id}").json()
        assert fail_doc["title"] == "ArXiv Paper With Failed PDF Download"
        assert fail_doc["file_status"] == "download_failed"
        manual_pdf = make_sample_pdf_bytes("Manual Fallback PDF", "Manually uploaded PDF.")
        r_attach = client.post(
            f"/api/v1/documents/{arxiv_fail_id}/pdf",
            headers={"X-CSRF-Token": csrf},
            files={"file": ("manual.pdf", manual_pdf, "application/pdf")},
        )
        assert r_attach.status_code == 200
        assert r_attach.json()["file_status"] == "file_saved"

        # 4. Edit year & GitHub link on new_doc_id and search by updated values
        r_upd = client.patch(
            f"/api/v1/documents/{new_doc_id}",
            headers={"X-CSRF-Token": csrf, "If-Match": "1"},
            json={
                "year": 2026,
                "links": [
                    {
                        "kind": "official_code",
                        "label": "Official Repo",
                        "url": "https://github.com/my-lab/frbnet-v2",
                    }
                ],
            },
        )
        assert r_upd.status_code == 200
        assert "year" in r_upd.json()["user_edited_fields"]
        assert "links" in r_upd.json()["user_edited_fields"]

        # Stale If-Match must return 409
        assert (
            client.patch(
                f"/api/v1/documents/{new_doc_id}",
                headers={"X-CSRF-Token": csrf, "If-Match": "1"},
                json={"year": 2025},
            ).status_code
            == 409
        )

        # Search by updated year and GitHub link
        by_year = client.get("/api/v1/documents", params={"q": "2026"}).json()["items"]
        assert any(d["id"] == new_doc_id for d in by_year)
        by_link = client.get("/api/v1/documents", params={"q": "frbnet-v2"}).json()["items"]
        assert any(d["id"] == new_doc_id for d in by_link)
    finally:
        gen.close()
