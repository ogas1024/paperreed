from __future__ import annotations

import contextlib
from pathlib import Path

from tests.acceptance.conftest import (
    build_live_env,
    login_client,
    make_sample_pdf_bytes,
    open_client,
)


def test_V11_manual_markdown_notes_reconcile_and_isolation(tmp_path: Path) -> None:
    """V11①: Real disk .md notes with LaTeX formulas, If-Match optimistic lock & 409 conflict,
    external disk edit read-time SHA-256 reconciliation, rename, export, delete, and isolation.
    """
    gen = build_live_env(tmp_path)
    env = next(gen)
    try:
        r = env.client.post(
            "/api/v1/setup/init-admin",
            json={"username": "admin_v11", "password": "AdminPassword123!"},
        )
        assert r.status_code == 201
        admin_csrf = login_client(env.client, "admin_v11", "AdminPassword123!")
        for uname in ("alice_v11", "bob_v11"):
            cr = env.client.post(
                "/api/v1/admin/users",
                headers={"X-CSRF-Token": admin_csrf},
                json={"username": uname, "password": "UserPassword123!", "role": "user"},
            )
            assert cr.status_code == 201

        with open_client(env.app) as alice, open_client(env.app) as bob:
            a_csrf = login_client(alice, "alice_v11", "UserPassword123!")
            b_csrf = login_client(bob, "bob_v11", "UserPassword123!")

            pdf_bytes = make_sample_pdf_bytes("Wavelet Paper", "Wavelet low-light content.")
            up = alice.post(
                "/api/v1/imports/upload",
                headers={"X-CSRF-Token": a_csrf},
                files=[("files", ("wavelet.pdf", pdf_bytes, "application/pdf"))],
            )
            assert up.status_code == 201
            doc_id = up.json()["items"][0]["doc_id"]

            # Create note with inline and block LaTeX
            latex_body = (
                "# 频域推导\n\n行内公式 $E=mc^2$ 与块级公式：\n\n"
                "$$\\mathcal{L}_{freq} = \\|F(x)-F(y)\\|_1$$\n"
            )
            c_resp = alice.post(
                "/api/v1/notes",
                headers={"X-CSRF-Token": a_csrf},
                json={
                    "scope_type": "document",
                    "doc_id": doc_id,
                    "title": "频域公式推导",
                    "body_md": latex_body,
                },
            )
            assert c_resp.status_code == 201
            note = c_resp.json()
            note_id = note["id"]
            etag1 = note["etag"]
            assert note["file_rel_path"].endswith(".md")

            # Verify human-readable .md file exists on disk
            user_dirs = list((env.data_dir / "users").glob("alice_v11--*"))
            assert len(user_dirs) == 1
            disk_file = user_dirs[0] / note["file_rel_path"]
            assert disk_file.is_file()
            assert "$$\\mathcal{L}_{freq}" in disk_file.read_text(encoding="utf-8")

            # Optimistic-locked update with valid If-Match
            updated_body = latex_body + "\n补充消融记录：+0.83 dB。\n"
            w_resp = alice.put(
                f"/api/v1/notes/{note_id}",
                headers={"X-CSRF-Token": a_csrf, "If-Match": etag1},
                json={"body_md": updated_body},
            )
            assert w_resp.status_code == 200
            etag2 = w_resp.json()["etag"]
            assert etag2 != etag1

            # Simulate external editor (e.g. Obsidian) modifying the .md file on disk
            external_text = updated_body + "\n<!-- external obsidian edit -->\n"
            disk_file.write_text(external_text, encoding="utf-8")

            # Stale If-Match must be rejected with 409 NOTE_CONFLICT
            conflict = alice.put(
                f"/api/v1/notes/{note_id}",
                headers={"X-CSRF-Token": a_csrf, "If-Match": etag2},
                json={"body_md": "overwrite attempt"},
            )
            assert conflict.status_code == 409
            assert conflict.json()["code"] == "NOTE_CONFLICT"

            # Read reconciles DB hash with disk source of truth
            re_read = alice.get(f"/api/v1/notes/{note_id}")
            assert re_read.status_code == 200
            assert "external obsidian edit" in re_read.json()["body_md"]
            etag3 = re_read.json()["etag"]
            assert etag3 != etag2

            # Rename & Export
            ren = alice.patch(
                f"/api/v1/notes/{note_id}",
                headers={"X-CSRF-Token": a_csrf, "If-Match": etag3},
                json={"title": "频域推导-终版"},
            )
            assert ren.status_code == 200
            assert ren.json()["title"] == "频域推导-终版"
            new_disk_file = user_dirs[0] / ren.json()["file_rel_path"]
            assert new_disk_file.is_file()
            assert not disk_file.exists()

            exp = alice.get(f"/api/v1/notes/{note_id}/export")
            assert exp.status_code == 200
            assert "text/markdown" in exp.headers["content-type"]
            assert "external obsidian edit" in exp.text

            # Cross-tenant Bob isolation (404 on every endpoint)
            assert bob.get(f"/api/v1/notes/{note_id}").status_code == 404
            assert (
                bob.put(
                    f"/api/v1/notes/{note_id}",
                    headers={"X-CSRF-Token": b_csrf, "If-Match": etag3},
                    json={"body_md": "hijack"},
                ).status_code
                == 404
            )
            assert (
                bob.patch(
                    f"/api/v1/notes/{note_id}",
                    headers={"X-CSRF-Token": b_csrf},
                    json={"title": "hijack"},
                ).status_code
                == 404
            )
            assert bob.get(f"/api/v1/notes/{note_id}/export").status_code == 404
            assert (
                bob.delete(
                    f"/api/v1/notes/{note_id}",
                    headers={"X-CSRF-Token": b_csrf},
                ).status_code
                == 404
            )

            # Delete removes both DB row and disk file
            del_resp = alice.delete(f"/api/v1/notes/{note_id}", headers={"X-CSRF-Token": a_csrf})
            assert del_resp.status_code == 204
            assert not new_disk_file.exists()
    finally:
        with contextlib.suppress(StopIteration):
            next(gen)
