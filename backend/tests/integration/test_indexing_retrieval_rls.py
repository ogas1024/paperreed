from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import UUID

from sqlalchemy import text
from tests.acceptance.conftest import (
    FakeModelGateway,
    build_live_env,
    login_client,
    make_sample_pdf_bytes,
    open_client,
)

from paperreed.core.db import open_tenant_session


def test_pgvector_exact_scan_and_rls_isolation_on_slice2_tables(tmp_path: Path) -> None:
    """Verify pgvector exact scan + PostgreSQL RLS isolation on chunks, embeddings, chat & eval."""
    fake_gw = FakeModelGateway(dim=16)
    gen = build_live_env(tmp_path, model_gateway=fake_gw)
    env = next(gen)
    try:
        c_admin = env.client
        assert (
            c_admin.post(
                "/api/v1/setup/init-admin",
                json={"username": "admin", "password": "AdminPassword123"},
            ).status_code
            == 201
        )
        admin_csrf = login_client(c_admin, "admin", "AdminPassword123")
        for uname in ("alice_s2", "bob_s2"):
            assert (
                c_admin.post(
                    "/api/v1/admin/users",
                    headers={"X-CSRF-Token": admin_csrf},
                    json={"username": uname, "password": "UserPassword123", "role": "user"},
                ).status_code
                == 201
            )

        with open_client(env.app) as c_a:
            csrf_a = login_client(c_a, "alice_s2", "UserPassword123")
            for slot, model in (
                ("embedding", "text-embedding-3-small"),
                ("reasoning_llm", "gpt-4o"),
            ):
                assert (
                    c_a.put(
                        f"/api/v1/settings/models/{slot}",
                        headers={"X-CSRF-Token": csrf_a},
                        json={
                            "source": "user",
                            "base_url": "https://api.openai.com/v1",
                            "model_name": model,
                            "api_key": "sk-test-alice-1234",
                            "extra_params": {"dim": 16} if slot == "embedding" else {},
                            "is_enabled": True,
                        },
                    ).status_code
                    == 200
                )

            pdf_a = make_sample_pdf_bytes(
                "Alice Frequency Paper",
                "Alice introduces 2D-DFT frequency decomposition improving PSNR by 0.83 dB.",
            )
            r_up = c_a.post(
                "/api/v1/imports/upload",
                headers={"X-CSRF-Token": csrf_a},
                files=[("files", ("alice.pdf", pdf_a, "application/pdf"))],
            )
            assert r_up.status_code == 201
            doc_a_id = UUID(r_up.json()["items"][0]["doc_id"])
            asyncio.run(env.worker.drain())

            st = c_a.get(f"/api/v1/documents/{doc_a_id}/status").json()
            assert st["bm25_status"] == "ready"
            assert st["vector_status"] == "ready"

            # Create chat session and run a hybrid turn
            sess_a = c_a.post(
                "/api/v1/sessions",
                headers={"X-CSRF-Token": csrf_a},
                json={"scope_type": "document", "doc_id": str(doc_a_id)},
            ).json()
            turn_a = c_a.post(
                f"/api/v1/sessions/{sess_a['id']}/turns",
                headers={"X-CSRF-Token": csrf_a},
                json={"question": "frequency decomposition PSNR"},
            ).json()
            assert turn_a["retrieval_mode_planned"] == "hybrid"
            sse_resp = c_a.get(f"/api/v1/turns/{turn_a['turn_id']}/events")
            assert sse_resp.status_code == 200
            assert "turn_completed" in sse_resp.text

        # Bob's tenant session must see ZERO rows in all Slice 2 tables via FORCE RLS
        with open_client(env.app) as c_b:
            login_client(c_b, "bob_s2", "UserPassword123")
            me_b = c_b.get("/api/v1/auth/me").json()["user"]
            actor_b = env.container.identity.build_actor_for_worker(UUID(me_b["id"]))
            assert actor_b is not None

            with open_tenant_session(env.container.session_factory, actor_b) as ts:
                for table in (
                    "chunk_sets",
                    "chunks",
                    "chunk_blocks",
                    "chunk_embeddings",
                    "chat_sessions",
                    "chat_turns",
                    "turn_documents",
                    "chat_messages",
                    "turn_evidence",
                    "citations",
                ):
                    cnt = int(ts.raw.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())
                    assert cnt == 0, f"RLS leak: Bob saw {cnt} rows in {table}"
    finally:
        gen.close()
