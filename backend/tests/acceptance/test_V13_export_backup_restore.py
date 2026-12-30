from __future__ import annotations

import tarfile
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import pytest
import zstandard
from sqlalchemy import create_engine, text
from tests.acceptance.conftest import (
    FakeModelGateway,
    ensure_migrated_and_clean,
    login_with_csrf,
    make_sample_pdf_bytes,
    open_client,
    paperreed_app_url,
    super_db_url,
)
from tests.acceptance.test_V12_full_translation_and_bilingual import (
    TranslationFakeGateway,
)

from paperreed.api.app import create_app
from paperreed.core.backup import (
    create_backup,
    restore_backup,
    set_maintenance_mode,
)
from paperreed.core.config import Settings
from paperreed.core.storage import DomainError
from paperreed.worker.main import WorkerRunner

SENTINEL_API_KEY = "sk-SENTINEL-V13-NEVER-LEAK-987654321"
SENTINEL_HINT = "987654321"


def _replace_db_name(db_url: str, new_db: str) -> str:
    parsed = urlparse(db_url)
    return urlunparse(parsed._replace(path=f"/{new_db}"))


def _create_empty_database(super_url: str, db_name: str) -> str:
    admin_url = _replace_db_name(super_url, "postgres")
    eng = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with eng.connect() as conn:
        conn.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = :db AND pid <> pg_backend_pid()"
            ),
            {"db": db_name},
        )
        conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
        conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    eng.dispose()
    target_url = _replace_db_name(super_url, db_name)
    ensure_migrated_and_clean(target_url)
    return target_url


@pytest.mark.asyncio
async def test_V13_session_export_sanitized_backup_and_isolated_restore(tmp_path: Path) -> None:
    super_url = super_db_url()
    ensure_migrated_and_clean(super_url)

    src_data_dir = tmp_path / "src_data"
    restore_data_dir = tmp_path / "restore_data"
    backup_file = tmp_path / "backup.tar.zst"

    gateway = TranslationFakeGateway()
    gateway.fail_last_block_once = False
    settings = Settings(
        APP_ENV="test",
        DATABASE_URL=paperreed_app_url(super_url),
        DATABASE_MIGRATION_URL=super_url,
        DATA_DIR=src_data_dir,
        APP_MASTER_KEY="slice5-v13-src-master-key",
        APP_SESSION_SECRET="slice5-v13-src-session-secret",
        OUTBOUND_ALLOW_PRIVATE=True,
    )
    app = create_app(settings=settings, model_gateway=gateway)
    worker = WorkerRunner(app.state.container, worker_id="v13-worker")

    with open_client(app) as client:
        # 1. Setup admin + UserA + UserB
        assert (
            client.post(
                "/api/v1/setup/init-admin", json={"username": "admin", "password": "password123"}
            ).status_code
            == 201
        )
        login_with_csrf(client, "admin")
        for uname in ("usera", "userb"):
            assert (
                client.post(
                    "/api/v1/admin/users",
                    json={"username": uname, "password": "password123", "role": "user"},
                ).status_code
                == 201
            )
        client.post("/api/v1/auth/logout")
        client.headers.pop("X-CSRF-Token", None)

        # 2. Login as UserA and configure sentinel API keys across slots
        login_with_csrf(client, "usera")
        for slot in ("fast_llm", "reasoning_llm", "embedding"):
            r_cfg = client.put(
                f"/api/v1/settings/models/{slot}",
                json={
                    "source": "user",
                    "base_url": "http://127.0.0.1:9999/v1",
                    "model_name": f"fake-{slot}",
                    "api_key": SENTINEL_API_KEY,
                },
            )
            assert r_cfg.status_code == 200

        # 3. Upload PDF, parse, translate, create note, annotation, project, and chat session
        pdf_bytes = make_sample_pdf_bytes(
            "FRBNet Low-Light Enhancement",
            "Our 2D-DFT frequency decomposition improves PSNR by 0.83 dB on LOL benchmark.",
        )
        up = client.post(
            "/api/v1/imports/upload",
            files=[("files", ("frbnet-v13.pdf", pdf_bytes, "application/pdf"))],
        )
        assert up.status_code == 201
        doc_id = up.json()["items"][0]["doc_id"]
        await worker.drain()

        # Full translation
        assert client.post(f"/api/v1/documents/{doc_id}/translation", json={}).status_code == 202
        await worker.drain()

        # Annotation
        blocks = client.get(f"/api/v1/documents/{doc_id}/blocks").json()["items"]
        blk = blocks[0]
        r_ann = client.post(
            f"/api/v1/documents/{doc_id}/annotations",
            json={
                "anchor": {
                    "doc_id": doc_id,
                    "carrier": "structured_en",
                    "origin_revision_id": blk["revision_id"],
                    "origin_block_id": blk["id"],
                    "page_no": blk["page_no"],
                    "bbox_list": [blk["bbox"]],
                    "text_quote": blk["text_en"][:40],
                },
                "color": "amber",
                "comment_md": "关键消融结论：$+0.83$ dB",
            },
        )
        assert r_ann.status_code == 201
        ann_id = r_ann.json()["id"]

        # Markdown note
        r_note = client.post(
            "/api/v1/notes",
            json={
                "scope_type": "document",
                "doc_id": doc_id,
                "title": "FRBNet 精读笔记",
                "body_md": "# 频域分解\n\n核心公式 $F(u,v)$。",
            },
        )
        assert r_note.status_code == 201
        note_id = r_note.json()["id"]

        # Project
        r_proj = client.post(
            "/api/v1/projects",
            json={
                "name": "低光增强组会",
                "instructions_md": "聚焦频域方法。",
                "doc_ids": [doc_id],
            },
        )
        assert r_proj.status_code == 201
        proj_id = r_proj.json()["project"]["id"]

        # Chat session + turn + SSE stream
        r_sess = client.post(
            "/api/v1/sessions",
            json={
                "scope_type": "document",
                "doc_id": doc_id,
                "title": "FRBNet 频域消融核对",
                "model_slot": "reasoning_llm",
                "work_depth": "fast",
            },
        )
        assert r_sess.status_code == 201
        sess_id = r_sess.json()["id"]

        r_turn = client.post(
            f"/api/v1/sessions/{sess_id}/turns",
            json={"question": "频域分解消融提升了多少 PSNR？"},
        )
        assert r_turn.status_code == 201
        turn_id = r_turn.json()["turn_id"]
        r_sse = client.get(f"/api/v1/turns/{turn_id}/events")
        assert r_sse.status_code == 200

        # Also create an ephemeral Quick Chat (must NOT be backed up)
        r_qc = client.post(
            "/api/v1/sessions",
            json={"scope_type": "document", "doc_id": doc_id, "is_ephemeral": True},
        )
        assert r_qc.status_code == 201
        qc_id = r_qc.json()["id"]

        # Queue a pending reparse task (do NOT drain) so restore must mark it 'blocked'
        r_pending = client.post(
            f"/api/v1/documents/{doc_id}/reparse", json={"channel": "l0_pymupdf"}
        )
        assert r_pending.status_code == 202
        pending_task_id = r_pending.json()["task_id"]

        # 4. V13: Session keyword search & sanitized Markdown export
        r_search = client.get("/api/v1/sessions/search?q=PSNR")
        assert r_search.status_code == 200
        assert any(hit["session"]["id"] == sess_id for hit in r_search.json()["items"])

        r_exp = client.get(f"/api/v1/sessions/{sess_id}/export")
        assert r_exp.status_code == 200
        exp_md = r_exp.text
        assert "FRBNet 频域消融核对" in exp_md
        assert "FRBNet Low-Light Enhancement" in exp_md
        assert "p.1" in exp_md
        assert SENTINEL_API_KEY not in exp_md
        assert SENTINEL_HINT not in exp_md

        # 5. Cross-tenant check on session export
        client.post("/api/v1/auth/logout")
        client.headers.pop("X-CSRF-Token", None)
        login_with_csrf(client, "userb")
        assert client.get(f"/api/v1/sessions/{sess_id}/export").status_code == 404

        # 6. Maintenance mode guard (503 on writes, health reports read_only, worker pauses)
        src_admin_engine = create_engine(super_url)
        set_maintenance_mode(src_admin_engine, read_only=True, reason="test")
        try:
            r_health_m = client.get("/api/v1/health")
            assert r_health_m.status_code == 200
            assert r_health_m.json()["maintenance_mode"] == "read_only"
            assert r_health_m.json()["status"] == "maintenance"

            r_blocked = client.post("/api/v1/projects", json={"name": "blocked-during-maint"})
            assert r_blocked.status_code == 503
            assert r_blocked.json()["code"] == "MAINTENANCE"
            assert await worker.run_once() == 0
        finally:
            set_maintenance_mode(src_admin_engine, read_only=False, reason="test_done")

        # 7. Create sanitized backup archive
        bk = create_backup(
            admin_engine=src_admin_engine,
            data_dir=src_data_dir,
            output_path=backup_file,
            timeout_sec=10.0,
        )
        src_admin_engine.dispose()
        assert backup_file.is_file()
        assert bk.file_count >= 2  # PDF + note + translation files

        # Verify health is back to normal after backup
        r_health_ok = client.get("/api/v1/health")
        assert r_health_ok.status_code == 200
        assert r_health_ok.json()["status"] == "ok"
        assert r_health_ok.json()["maintenance_mode"] == "normal"

    # 8. Sentinel secret scan: ZERO occurrences in compressed archive OR any extracted file!
    assert SENTINEL_API_KEY.encode("utf-8") not in backup_file.read_bytes()
    inspect_dir = tmp_path / "inspect"
    inspect_dir.mkdir()
    raw_tar = tmp_path / "inspect.tar"
    with backup_file.open("rb") as src, raw_tar.open("wb") as dst:
        zstandard.ZstdDecompressor().copy_stream(src, dst)
    with tarfile.open(raw_tar, "r") as tf:
        tf.extractall(inspect_dir, filter="data")
    for p in inspect_dir.rglob("*"):
        if p.is_file():
            data = p.read_bytes()
            assert SENTINEL_API_KEY.encode("utf-8") not in data, f"Sentinel key leaked in {p}"
            assert SENTINEL_HINT.encode("utf-8") not in data, f"Sentinel hint leaked in {p}"

    # 9. Isolated restore into a brand-new empty PostgreSQL 17 DB + fresh data dir
    restore_super_url = _create_empty_database(super_url, "paperreed_v13_restore")
    restore_admin_engine = create_engine(restore_super_url)
    try:
        res = restore_backup(
            admin_engine=restore_admin_engine,
            data_dir=restore_data_dir,
            input_path=backup_file,
            require_empty=True,
        )
        assert res.restored_files >= 2
        assert res.blocked_tasks >= 1

        # Second restore into non-empty target MUST be refused
        with pytest.raises(DomainError) as exc_info:
            restore_backup(
                admin_engine=restore_admin_engine,
                data_dir=restore_data_dir,
                input_path=backup_file,
                require_empty=True,
            )
        assert exc_info.value.code == "TARGET_NOT_EMPTY"
    finally:
        restore_admin_engine.dispose()

    # 10. Boot fresh app on restored DB & data dir with NEW instance secrets
    restored_settings = Settings(
        APP_ENV="test",
        DATABASE_URL=paperreed_app_url(restore_super_url),
        DATABASE_MIGRATION_URL=restore_super_url,
        DATA_DIR=restore_data_dir,
        APP_MASTER_KEY="brand-new-restored-master-key",
        APP_SESSION_SECRET="brand-new-restored-session-secret",
        OUTBOUND_ALLOW_PRIVATE=True,
    )
    restored_app = create_app(settings=restored_settings, model_gateway=FakeModelGateway())

    with open_client(restored_app) as rclient:
        # UserA logs in cleanly on restored instance
        login_with_csrf(rclient, "usera")

        # Model keys were scrubbed (must be re-entered)
        models = rclient.get("/api/v1/settings/models").json()
        for m in models:
            assert m["has_api_key"] is False
            assert m["api_key_hint"] is None

        # PDF, translation, note, annotation, project, session, citation all intact
        r_pdf = rclient.get(f"/api/v1/documents/{doc_id}/pdf")
        assert r_pdf.status_code == 200
        assert r_pdf.content == pdf_bytes

        r_tr = rclient.get(f"/api/v1/documents/{doc_id}/translation")
        assert r_tr.status_code == 200
        assert r_tr.json()["status"] == "ready"

        r_n = rclient.get(f"/api/v1/notes/{note_id}")
        assert r_n.status_code == 200
        assert "核心公式 $F(u,v)$" in r_n.json()["body_md"]

        r_anns = rclient.get(f"/api/v1/documents/{doc_id}/annotations")
        assert r_anns.status_code == 200
        assert any(a["id"] == ann_id for a in r_anns.json()["items"])

        r_p = rclient.get(f"/api/v1/projects/{proj_id}")
        assert r_p.status_code == 200
        assert r_p.json()["project"]["name"] == "低光增强组会"

        r_s = rclient.get(f"/api/v1/sessions/{sess_id}")
        assert r_s.status_code == 200
        assert len(r_s.json()["turns"]) == 1

        # Ephemeral Quick Chat was excluded from backup
        assert rclient.get(f"/api/v1/sessions/{qc_id}").status_code == 404

        # Pending task was marked 'blocked' awaiting manual confirmation
        tasks = rclient.get("/api/v1/tasks").json()["items"]
        restored_task = next(t for t in tasks if t["id"] == pending_task_id)
        assert restored_task["status"] == "blocked"
        assert restored_task["error_code"] == "RESTORE_CONFIRM_REQUIRED"

        # Cross-tenant isolation holds on restored instance
        rclient.post("/api/v1/auth/logout")
        rclient.headers.pop("X-CSRF-Token", None)
        login_with_csrf(rclient, "userb")
        assert rclient.get(f"/api/v1/documents/{doc_id}").status_code == 404
        assert rclient.get(f"/api/v1/sessions/{sess_id}/export").status_code == 404

    # Clean up temporary restore database
    admin_eng = create_engine(_replace_db_name(super_url, "postgres"), isolation_level="AUTOCOMMIT")
    with admin_eng.connect() as conn:
        conn.execute(text('DROP DATABASE IF EXISTS "paperreed_v13_restore"'))
    admin_eng.dispose()
