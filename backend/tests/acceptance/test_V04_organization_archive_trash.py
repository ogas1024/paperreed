from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from tests.acceptance.conftest import (
    FakeModelGateway,
    LiveEnv,
    build_live_env,
    login_client,
    make_sample_pdf_bytes,
    open_client,
)


def _drain_worker(env: LiveEnv, max_steps: int = 30) -> None:
    async def _run() -> None:
        for _ in range(max_steps):
            ran = await env.worker.run_once()
            if not ran:
                break

    asyncio.run(_run())


def test_V04_organization_archive_trash_citations_and_isolation(tmp_path: Path) -> None:
    gw = FakeModelGateway()
    gen = build_live_env(tmp_path, model_gateway=gw)
    env = next(gen)
    try:
        c = env.client
        r = c.post(
            "/api/v1/setup/init-admin",
            json={"username": "user_a_v04", "password": "Password123!"},
        )
        assert r.status_code == 201, r.text
        csrf_a = login_client(c, "user_a_v04", "Password123!")
        ha = {"X-CSRF-Token": csrf_a}

        # Create UserB for cross-tenant probing
        rb = c.post(
            "/api/v1/admin/users",
            json={"username": "user_b_v04", "password": "Password123!", "role": "user"},
            headers=ha,
        )
        assert rb.status_code == 201, rb.text

        # Upload P1
        pdf = make_sample_pdf_bytes(
            "FRBNet Low-Light Enhancement",
            "FRBNet uses 2D-DFT frequency decomposition to improve PSNR by 0.83 dB.",
        )
        up = c.post(
            "/api/v1/imports/upload",
            files=[("files", ("frbnet.pdf", pdf, "application/pdf"))],
            headers=ha,
        )
        assert up.status_code == 201, up.text
        p1_id = str(up.json()["items"][0]["doc_id"])
        _drain_worker(env)

        # Update metadata for clean citation export
        patch = c.patch(
            f"/api/v1/documents/{p1_id}",
            json={
                "title": "FRBNet: Frequency Residual Block Network",
                "authors": ["Alice Zhang", "Bob Li"],
                "year": 2024,
                "venue": "CVPR",
                "doi": "10.1109/CVPR.2024.0001",
                "read_status": "reading",
                "is_starred": True,
            },
            headers=ha,
        )
        assert patch.status_code == 200, patch.text
        assert patch.json()["is_starred"] is True
        assert patch.json()["read_status"] == "reading"

        # Create nested folders: Root -> Child1, Child2 + cycle prevention
        f_root = c.post("/api/v1/folders", json={"name": "LowLight"}, headers=ha)
        assert f_root.status_code == 201, f_root.text
        f_root_id = str(f_root.json()["id"])

        f_c1 = c.post(
            "/api/v1/folders",
            json={"name": "Frequency", "parent_id": f_root_id},
            headers=ha,
        )
        assert f_c1.status_code == 201, f_c1.text
        f_c1_id = str(f_c1.json()["id"])

        f_c2 = c.post(
            "/api/v1/folders",
            json={"name": "CVPR2024", "parent_id": f_root_id},
            headers=ha,
        )
        assert f_c2.status_code == 201, f_c2.text
        f_c2_id = str(f_c2.json()["id"])

        # Cycle check: moving Root into its own child must fail 400
        cyc = c.post(
            f"/api/v1/folders/{f_root_id}/move",
            json={"parent_id": f_c1_id},
            headers=ha,
        )
        assert cyc.status_code == 400
        assert cyc.json()["code"] == "FOLDER_CYCLE"

        # Assign P1 to both nested folders (many-to-many, no duplicate document)
        put_f = c.put(
            f"/api/v1/documents/{p1_id}/folders",
            json={"folder_ids": [f_c1_id, f_c2_id]},
            headers=ha,
        )
        assert put_f.status_code == 200
        assert set(put_f.json()["folder_ids"]) == {f_c1_id, f_c2_id}

        # Tag assignment
        t1 = c.post("/api/v1/tags", json={"name": "Fourier"}, headers=ha)
        assert t1.status_code == 201
        tag_id = str(t1.json()["id"])
        assert (
            c.put(
                f"/api/v1/documents/{p1_id}/tags",
                json={"tag_ids": [tag_id]},
                headers=ha,
            ).status_code
            == 200
        )

        # Create Proj1 with P1
        proj = c.post(
            "/api/v1/projects",
            json={"name": "Proj1", "doc_ids": [p1_id]},
            headers=ha,
        )
        assert proj.status_code == 201
        proj_id = str(proj.json()["project"]["id"])

        # Remove P1 from f_c2 -> still in f_c1 and library
        assert (
            c.put(
                f"/api/v1/documents/{p1_id}/folders",
                json={"folder_ids": [f_c1_id]},
                headers=ha,
            ).status_code
            == 200
        )
        assert len(c.get(f"/api/v1/documents?folder_id={f_c1_id}").json()["items"]) == 1
        assert len(c.get(f"/api/v1/documents?folder_id={f_c2_id}").json()["items"]) == 0

        # Archive -> hidden from default list, visible in archived, still usable in Proj1
        arch = c.post(
            f"/api/v1/documents/{p1_id}/lifecycle",
            json={"op": "archive"},
            headers=ha,
        )
        assert arch.status_code == 200
        assert len(c.get("/api/v1/documents").json()["items"]) == 0
        assert len(c.get("/api/v1/documents?is_archived=true").json()["items"]) == 1

        # Unarchive
        assert (
            c.post(
                f"/api/v1/documents/{p1_id}/lifecycle",
                json={"op": "unarchive"},
                headers=ha,
            ).status_code
            == 200
        )
        assert len(c.get("/api/v1/documents").json()["items"]) == 1

        # Trash P1 -> hidden from default list, marked is_trashed in Proj1, scope_empty in Proj1
        assert (
            c.post(
                f"/api/v1/documents/{p1_id}/lifecycle",
                json={"op": "trash"},
                headers=ha,
            ).status_code
            == 200
        )
        assert len(c.get("/api/v1/documents").json()["items"]) == 0
        assert len(c.get("/api/v1/documents?trashed=true").json()["items"]) == 1
        proj_detail = c.get(f"/api/v1/projects/{proj_id}").json()
        assert proj_detail["members"][0]["is_trashed"] is True

        sess = c.post(
            "/api/v1/sessions",
            json={"scope_type": "project", "project_id": proj_id, "work_depth": "fast"},
            headers=ha,
        )
        assert sess.status_code == 201
        sess_id = str(sess.json()["id"])
        blocked_turn = c.post(
            f"/api/v1/sessions/{sess_id}/turns",
            json={"question": "FRBNet PSNR?"},
            headers=ha,
        )
        assert blocked_turn.status_code == 400
        assert blocked_turn.json()["code"] == "SCOPE_EMPTY"

        # Restore P1 -> folder, project, and list all recovered
        assert (
            c.post(
                f"/api/v1/documents/{p1_id}/lifecycle",
                json={"op": "restore"},
                headers=ha,
            ).status_code
            == 200
        )
        assert len(c.get(f"/api/v1/documents?folder_id={f_c1_id}").json()["items"]) == 1
        assert c.get(f"/api/v1/projects/{proj_id}").json()["members"][0]["is_trashed"] is False

        # Citation exports: BibTeX, Citation Key (stable per Q184), LaTeX \cite, GB/T 7714, IEEE
        stable_key = str(patch.json()["citation_key"])
        for fmt, expected_sub in (
            ("bibtex", "@inproceedings{"),
            ("citation_key", stable_key),
            ("latex_cite", f"\\cite{{{stable_key}}}"),
            ("gbt7714", "[1] Alice Zhang, Bob Li."),
            ("ieee", '[1] Alice Zhang and Bob Li, "FRBNet:'),
        ):
            exp = c.post(
                "/api/v1/citations/export",
                json={"doc_ids": [p1_id], "format": fmt},
                headers=ha,
            )
            assert exp.status_code == 200, exp.text
            assert expected_sub.lower() in exp.json()["content"].lower()

        # Cross-tenant isolation: UserB cannot see/modify UserA's folder, tag, doc, or export
        with open_client(env.app) as cb:
            csrf_b = login_client(cb, "user_b_v04", "Password123!")
            hb = {"X-CSRF-Token": csrf_b}
            assert cb.get("/api/v1/folders").json()["items"] == []
            assert cb.get("/api/v1/tags").json()["items"] == []
            assert (
                cb.patch(
                    f"/api/v1/folders/{f_c1_id}", json={"name": "Hijack"}, headers=hb
                ).status_code
                == 404
            )
            assert (
                cb.post(
                    f"/api/v1/documents/{p1_id}/lifecycle",
                    json={"op": "trash"},
                    headers=hb,
                ).status_code
                == 404
            )
            assert cb.get(f"/api/v1/documents/{p1_id}/delete-impact").status_code == 404
            exp_b = cb.post(
                "/api/v1/citations/export",
                json={"doc_ids": [p1_id], "format": "bibtex"},
                headers=hb,
            )
            assert exp_b.status_code == 200
            assert exp_b.json()["count"] == 0

        # Delete impact preview & purge
        impact = c.get(f"/api/v1/documents/{p1_id}/delete-impact")
        assert impact.status_code == 200
        impact_data: dict[str, Any] = impact.json()
        assert impact_data["project_count"] == 1
        assert impact_data["project_names"] == ["Proj1"]

        bad_purge = c.delete(
            f"/api/v1/documents/{p1_id}?impact_token=wrong-token",
            headers=ha,
        )
        assert bad_purge.status_code == 409

        ok_purge = c.delete(
            f"/api/v1/documents/{p1_id}?impact_token={impact_data['impact_token']}",
            headers=ha,
        )
        assert ok_purge.status_code == 200
        assert c.get(f"/api/v1/documents/{p1_id}").status_code == 404
    finally:
        gen.close()
