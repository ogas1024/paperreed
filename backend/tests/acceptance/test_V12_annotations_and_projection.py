from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path
from uuid import UUID

from tests.acceptance.conftest import (
    build_live_env,
    login_client,
    make_multipage_pdf_bytes,
    open_client,
)


def test_V12_annotations_order_revision_projection_and_isolation(tmp_path: Path) -> None:
    """V12①: Permanent highlights/annotations with LaTeX, page-ordered listing,
    update/delete with If-Match, AnchorResolver v1 projection across revision publish
    (PDF view never degrades; structured view reports explicit precision), and isolation.
    """
    gen = build_live_env(tmp_path)
    env = next(gen)
    try:
        r = env.client.post(
            "/api/v1/setup/init-admin",
            json={"username": "admin_v12", "password": "AdminPassword123!"},
        )
        assert r.status_code == 201
        admin_csrf = login_client(env.client, "admin_v12", "AdminPassword123!")
        for uname in ("alice_v12", "bob_v12"):
            cr = env.client.post(
                "/api/v1/admin/users",
                headers={"X-CSRF-Token": admin_csrf},
                json={"username": uname, "password": "UserPassword123!", "role": "user"},
            )
            assert cr.status_code == 201

        with open_client(env.app) as alice, open_client(env.app) as bob:
            a_csrf = login_client(alice, "alice_v12", "UserPassword123!")
            b_csrf = login_client(bob, "bob_v12", "UserPassword123!")

            pdf_bytes = make_multipage_pdf_bytes(
                "Dual-Column Low-Light Survey",
                [
                    "Page 1 explains illumination decomposition and Retinex theory.",
                    "Page 2 presents the frequency loss function and PSNR ablation results.",
                ],
            )
            up = alice.post(
                "/api/v1/imports/upload",
                headers={"X-CSRF-Token": a_csrf},
                files=[("files", ("survey.pdf", pdf_bytes, "application/pdf"))],
            )
            assert up.status_code == 201
            doc_id = up.json()["items"][0]["doc_id"]
            asyncio.run(env.worker.drain())

            blocks_v1 = alice.get(f"/api/v1/documents/{doc_id}/blocks").json()["items"]
            p1_blk = next(b for b in blocks_v1 if b["page_no"] == 1 and "Retinex" in b["text_en"])
            p2_blk = next(b for b in blocks_v1 if b["page_no"] == 2 and "PSNR" in b["text_en"])

            # Create page-2 annotation first, then page-1 annotation -> list must sort by page_no!
            ann2 = alice.post(
                f"/api/v1/documents/{doc_id}/annotations",
                headers={"X-CSRF-Token": a_csrf},
                json={
                    "color": "blue",
                    "comment_md": "关键损失函数：$\\mathcal{L}_{freq} = \\|F(x)-F(y)\\|_1$",
                    "anchor": {
                        "doc_id": doc_id,
                        "carrier": "structured_en",
                        "origin_revision_id": p2_blk["revision_id"],
                        "origin_block_id": p2_blk["id"],
                        "page_no": 2,
                        "bbox_list": [p2_blk["bbox"]],
                        "text_quote": "PSNR ablation results",
                    },
                },
            )
            assert ann2.status_code == 201
            ann1 = alice.post(
                f"/api/v1/documents/{doc_id}/annotations",
                headers={"X-CSRF-Token": a_csrf},
                json={
                    "color": "amber",
                    "comment_md": "Retinex 理论基础：$I = R \\odot L$",
                    "anchor": {
                        "doc_id": doc_id,
                        "carrier": "structured_en",
                        "origin_revision_id": p1_blk["revision_id"],
                        "origin_block_id": p1_blk["id"],
                        "page_no": 1,
                        "bbox_list": [p1_blk["bbox"]],
                        "text_quote": "Retinex theory",
                    },
                },
            )
            assert ann1.status_code == 201

            listed = alice.get(f"/api/v1/documents/{doc_id}/annotations")
            assert listed.status_code == 200
            items = listed.json()["items"]
            assert len(items) == 2
            assert [it["anchor"]["page_no"] for it in items] == [1, 2]
            assert items[0]["projection"]["precision"] == "exact"

            # Trigger re-parse L0 -> publishes a brand-new revision_id with new block UUIDs
            reparse = alice.post(
                f"/api/v1/documents/{doc_id}/reparse",
                headers={"X-CSRF-Token": a_csrf},
                json={"channel": "l0_pymupdf"},
            )
            assert reparse.status_code == 202
            asyncio.run(env.worker.drain())

            revs = alice.get(f"/api/v1/documents/{doc_id}/revisions").json()
            new_active_rev = revs["active_revision_id"]
            assert new_active_rev != p1_blk["revision_id"]

            # Locate in PDF view (never degrades) and structured view (projected onto new rev)
            a1_id = items[0]["anchor_id"]
            loc_pdf = alice.get(f"/api/v1/anchors/{a1_id}/locate?view=pdf")
            assert loc_pdf.status_code == 200
            assert loc_pdf.json()["precision"] == "exact"
            assert loc_pdf.json()["page_no"] == 1
            assert loc_pdf.json()["bbox_list"] == [p1_blk["bbox"]]

            loc_struct = alice.get(f"/api/v1/anchors/{a1_id}/locate?view=structured")
            assert loc_struct.status_code == 200
            assert loc_struct.json()["revision_id"] == new_active_rev
            assert loc_struct.json()["precision"] == "exact"
            assert loc_struct.json()["block_id"] != p1_blk["id"]
            assert UUID(loc_struct.json()["block_id"])

            # Update annotation with If-Match (and verify stale revision -> 409)
            ann1_id = items[0]["id"]
            stale_patch = alice.patch(
                f"/api/v1/annotations/{ann1_id}",
                headers={"X-CSRF-Token": a_csrf, "If-Match": "999"},
                json={"comment_md": "stale"},
            )
            assert stale_patch.status_code == 409
            ok_patch = alice.patch(
                f"/api/v1/annotations/{ann1_id}",
                headers={"X-CSRF-Token": a_csrf, "If-Match": str(items[0]["revision"])},
                json={"comment_md": "更新后的批注：$I = R \\cdot L$"},
            )
            assert ok_patch.status_code == 200
            assert ok_patch.json()["revision"] == items[0]["revision"] + 1

            # Cross-tenant Bob isolation
            assert bob.get(f"/api/v1/documents/{doc_id}/annotations").status_code == 404
            assert (
                bob.patch(
                    f"/api/v1/annotations/{ann1_id}",
                    headers={"X-CSRF-Token": b_csrf},
                    json={"comment_md": "hijack"},
                ).status_code
                == 404
            )
            assert (
                bob.delete(
                    f"/api/v1/annotations/{ann1_id}",
                    headers={"X-CSRF-Token": b_csrf},
                ).status_code
                == 404
            )

            # Delete annotation
            del_r = alice.delete(f"/api/v1/annotations/{ann1_id}", headers={"X-CSRF-Token": a_csrf})
            assert del_r.status_code == 204
            assert len(alice.get(f"/api/v1/documents/{doc_id}/annotations").json()["items"]) == 1
    finally:
        with contextlib.suppress(StopIteration):
            next(gen)
