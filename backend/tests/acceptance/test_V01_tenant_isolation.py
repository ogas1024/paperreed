from __future__ import annotations

import asyncio
from pathlib import Path

from tests.acceptance.conftest import LiveEnv, login_client, make_sample_pdf_bytes, open_client


def test_V01_cross_tenant_isolation_api_files_tasks_and_admin(live_env: LiveEnv) -> None:
    """V01: Strict UserA/UserB isolation across APIs, PDF Range stream, assets, tasks & RLS."""
    c_admin = live_env.client

    # 1. Empty instance -> bootstrap initial admin (only allowed once)
    assert c_admin.get("/api/v1/setup/status").json() == {
        "initialized": False,
        "web_setup_enabled": True,
    }
    r_init = c_admin.post(
        "/api/v1/setup/init-admin",
        json={"username": "admin", "password": "AdminPassword123"},
    )
    assert r_init.status_code == 201
    assert c_admin.get("/api/v1/setup/status").json() == {
        "initialized": True,
        "web_setup_enabled": True,
    }
    assert (
        c_admin.post(
            "/api/v1/setup/init-admin",
            json={"username": "admin2", "password": "AdminPassword123"},
        ).status_code
        == 409
    )

    admin_csrf = login_client(c_admin, "admin", "AdminPassword123")
    # Admin creates UserA and UserB
    for uname in ("user_a", "user_b"):
        r_u = c_admin.post(
            "/api/v1/admin/users",
            headers={"X-CSRF-Token": admin_csrf},
            json={"username": uname, "password": "UserPassword123", "role": "user"},
        )
        assert r_u.status_code == 201

    shared_pdf = make_sample_pdf_bytes(
        "FRBNet Low-Light Paper",
        "UserA unique sentinel phrase: ALPHA-OMEGA-9911 for frequency decomposition.",
    )

    # 2. UserA logs in, uploads PDF, edits title, saves secret model key, runs L0 parse
    with open_client(live_env.app) as c_a:
        csrf_a = login_client(c_a, "user_a", "UserPassword123")
        r_up_a = c_a.post(
            "/api/v1/imports/upload",
            headers={"X-CSRF-Token": csrf_a},
            files=[("files", ("frbnet.pdf", shared_pdf, "application/pdf"))],
        )
        assert r_up_a.status_code == 201
        doc_a_id = r_up_a.json()["items"][0]["doc_id"]

        r_patch_a = c_a.patch(
            f"/api/v1/documents/{doc_a_id}",
            headers={"X-CSRF-Token": csrf_a, "If-Match": "1"},
            json={"title": "UserA Custom Title", "quick_note": "Private A note"},
        )
        assert r_patch_a.status_code == 200

        # Save encrypted model config and verify only hint is returned
        r_mod_a = c_a.put(
            "/api/v1/settings/models/fast_llm",
            headers={"X-CSRF-Token": csrf_a},
            json={
                "source": "user",
                "base_url": "https://api.openai.com/v1",
                "model_name": "gpt-4o-mini",
                "api_key": "sk-usera-secret-key-9999",
                "is_enabled": True,
            },
        )
        assert r_mod_a.status_code == 200
        assert r_mod_a.json()["config"]["api_key_hint"] == "sk-…9999"
        assert "sk-usera-secret-key-9999" not in r_mod_a.text

        # Run worker to finish L0 parse + publish
        asyncio.run(live_env.worker.drain())

        tasks_a = c_a.get("/api/v1/tasks").json()["items"]
        assert len(tasks_a) >= 1
        task_a_id = tasks_a[0]["id"]

        # Verify UserA can read own PDF Range stream
        r_pdf_a = c_a.get(
            f"/api/v1/documents/{doc_a_id}/pdf",
            headers={"Range": "bytes=0-127"},
        )
        assert r_pdf_a.status_code == 206
        assert r_pdf_a.headers["cache-control"] == "private, no-store"
        assert r_pdf_a.content.startswith(b"%PDF-")

        # Logout UserA and verify cookie immediately invalidated
        assert c_a.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_a}).status_code == 204
        assert c_a.get("/api/v1/auth/me").status_code == 401

    # 3. UserB logs in, uploads the SAME PDF independently, and probes all of UserA's endpoints
    with open_client(live_env.app) as c_b:
        csrf_b = login_client(c_b, "user_b", "UserPassword123")

        # UserB uploads identical PDF -> must succeed independently with its own doc_id
        r_up_b = c_b.post(
            "/api/v1/imports/upload",
            headers={"X-CSRF-Token": csrf_b},
            files=[("files", ("frbnet.pdf", shared_pdf, "application/pdf"))],
        )
        assert r_up_b.status_code == 201
        assert r_up_b.json()["items"][0]["outcome"] == "created"
        doc_b_id = r_up_b.json()["items"][0]["doc_id"]
        assert doc_b_id != doc_a_id

        assert (
            c_b.patch(
                f"/api/v1/documents/{doc_b_id}",
                headers={"X-CSRF-Token": csrf_b, "If-Match": "1"},
                json={"title": "UserB Independent Title"},
            ).status_code
            == 200
        )

        # Cross-tenant probes MUST all return 404 (and 403 for admin endpoints)
        assert c_b.get(f"/api/v1/documents/{doc_a_id}").status_code == 404
        assert c_b.get(f"/api/v1/documents/{doc_a_id}/status").status_code == 404
        assert c_b.get(f"/api/v1/documents/{doc_a_id}/pdf").status_code == 404
        assert c_b.get(f"/api/v1/documents/{doc_a_id}/revisions").status_code == 404
        assert c_b.get(f"/api/v1/documents/{doc_a_id}/blocks").status_code == 404
        assert (
            c_b.patch(
                f"/api/v1/documents/{doc_a_id}",
                headers={"X-CSRF-Token": csrf_b},
                json={"title": "Hacked"},
            ).status_code
            == 404
        )
        assert (
            c_b.post(
                f"/api/v1/tasks/{task_a_id}/retry",
                headers={"X-CSRF-Token": csrf_b},
            ).status_code
            == 404
        )
        assert (
            c_b.post(
                f"/api/v1/tasks/{task_a_id}/cancel",
                headers={"X-CSRF-Token": csrf_b},
            ).status_code
            == 404
        )
        assert c_b.get("/api/v1/admin/users").status_code == 403

        # UserB's list & model settings must have zero leakage of UserA
        b_docs = c_b.get("/api/v1/documents").json()["items"]
        assert len(b_docs) == 1
        assert b_docs[0]["title"] == "UserB Independent Title"
        assert "UserA Custom Title" not in c_b.get("/api/v1/documents").text

        b_models = c_b.get("/api/v1/settings/models/fast_llm").json()
        assert b_models["configured"] is False
        assert b_models["api_key_hint"] is None

    # 4. Admin diagnostics must contain only aggregate counts and zero tenant content
    r_diag = c_admin.get("/api/v1/admin/diagnostics")
    assert r_diag.status_code == 200
    assert "UserA Custom Title" not in r_diag.text
    assert "ALPHA-OMEGA-9911" not in r_diag.text
    assert r_diag.json()["total_users"] == 3


def test_V01_retrieval_and_chat_tenant_isolation(tmp_path: Path) -> None:
    """V01 (Retrieval & Chat layer): UserB cannot retrieve UserA's chunks, sessions, or turns."""
    from tests.acceptance.conftest import FakeModelGateway, build_live_env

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
        for uname in ("user_a_rag", "user_b_rag"):
            assert (
                c_admin.post(
                    "/api/v1/admin/users",
                    headers={"X-CSRF-Token": admin_csrf},
                    json={"username": uname, "password": "UserPassword123", "role": "user"},
                ).status_code
                == 201
            )

        pdf_a_secret = make_sample_pdf_bytes(
            "UserA Secret Paper",
            "Exclusive UserA discovery: HYPERION-7742 achieves 31.42 dB PSNR.",
        )
        pdf_b_clean = make_sample_pdf_bytes(
            "UserB Benign Paper",
            "UserB studies standard bicubic upsampling on ImageNet.",
        )

        with open_client(env.app) as c_a:
            csrf_a = login_client(c_a, "user_a_rag", "UserPassword123")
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
                            "api_key": "sk-a-key-1111",
                            "extra_params": {"dim": 16} if slot == "embedding" else {},
                            "is_enabled": True,
                        },
                    ).status_code
                    == 200
                )
            doc_a_id = c_a.post(
                "/api/v1/imports/upload",
                headers={"X-CSRF-Token": csrf_a},
                files=[("files", ("secret_a.pdf", pdf_a_secret, "application/pdf"))],
            ).json()["items"][0]["doc_id"]
            asyncio.run(env.worker.drain())

            sess_a_id = c_a.post(
                "/api/v1/sessions",
                headers={"X-CSRF-Token": csrf_a},
                json={"scope_type": "document", "doc_id": doc_a_id},
            ).json()["id"]
            turn_a_id = c_a.post(
                f"/api/v1/sessions/{sess_a_id}/turns",
                headers={"X-CSRF-Token": csrf_a},
                json={"question": "HYPERION-7742 PSNR"},
            ).json()["turn_id"]
            assert c_a.get(f"/api/v1/turns/{turn_a_id}/events").status_code == 200

        with open_client(env.app) as c_b:
            csrf_b = login_client(c_b, "user_b_rag", "UserPassword123")
            for slot, model in (
                ("embedding", "text-embedding-3-small"),
                ("reasoning_llm", "gpt-4o"),
            ):
                assert (
                    c_b.put(
                        f"/api/v1/settings/models/{slot}",
                        headers={"X-CSRF-Token": csrf_b},
                        json={
                            "source": "user",
                            "base_url": "https://api.openai.com/v1",
                            "model_name": model,
                            "api_key": "sk-b-key-2222",
                            "extra_params": {"dim": 16} if slot == "embedding" else {},
                            "is_enabled": True,
                        },
                    ).status_code
                    == 200
                )
            doc_b_id = c_b.post(
                "/api/v1/imports/upload",
                headers={"X-CSRF-Token": csrf_b},
                files=[("files", ("benign_b.pdf", pdf_b_clean, "application/pdf"))],
            ).json()["items"][0]["doc_id"]
            asyncio.run(env.worker.drain())

            # Direct cross-tenant session / turn / evidence / citation / reindex probes -> 404
            assert c_b.get(f"/api/v1/sessions/{sess_a_id}").status_code == 404
            assert c_b.get(f"/api/v1/turns/{turn_a_id}/events").status_code == 404
            assert c_b.get(f"/api/v1/turns/{turn_a_id}/evidence").status_code == 404
            assert c_b.get(f"/api/v1/turns/{turn_a_id}/citations/1").status_code == 404
            assert (
                c_b.post(
                    f"/api/v1/documents/{doc_a_id}/reindex",
                    headers={"X-CSRF-Token": csrf_b},
                ).status_code
                == 404
            )

            # UserB asks library-wide about UserA's unique sentinel -> zero UserA evidence returned
            sess_b_id = c_b.post(
                "/api/v1/sessions",
                headers={"X-CSRF-Token": csrf_b},
                json={"scope_type": "library"},
            ).json()["id"]
            # Attempting to spoof UserA's doc_id in doc_ids is rejected as SCOPE_EMPTY
            r_spoof = c_b.post(
                f"/api/v1/sessions/{sess_b_id}/turns",
                headers={"X-CSRF-Token": csrf_b},
                json={"question": "HYPERION-7742", "doc_ids": [doc_a_id]},
            )
            assert r_spoof.status_code == 400
            assert r_spoof.json()["code"] == "SCOPE_EMPTY"

            # Querying in UserB's own scope never leaks HYPERION-7742
            t_b = c_b.post(
                f"/api/v1/sessions/{sess_b_id}/turns",
                headers={"X-CSRF-Token": csrf_b},
                json={"question": "HYPERION-7742", "doc_ids": [doc_b_id]},
            ).json()
            assert doc_a_id not in t_b["allowed_doc_ids"]
            assert c_b.get(f"/api/v1/turns/{t_b['turn_id']}/events").status_code == 200
            ev_b = c_b.get(f"/api/v1/turns/{t_b['turn_id']}/evidence").json()
            assert "HYPERION-7742" not in str(ev_b)
    finally:
        gen.close()


def test_production_requires_local_bootstrap_and_invalidates_rotated_sessions(
    live_env: LiveEnv,
) -> None:
    client = live_env.client
    settings = live_env.container.settings
    settings.app_env = "production"
    settings.cookie_secure = None  # Clear the HTTP-only override from the test fixture.
    assert client.get("/api/v1/setup/status").json() == {
        "initialized": False,
        "web_setup_enabled": False,
    }
    credentials = {"username": "operator", "password": "TestPassword123!"}
    response = client.post("/api/v1/setup/init-admin", json=credentials)
    assert response.status_code == 403
    assert response.json()["code"] == "WEB_SETUP_DISABLED"
    assert not live_env.container.identity.is_initialized()
    live_env.container.identity.init_admin(**credentials)
    login = client.post("/api/v1/auth/login", json=credentials)
    assert login.status_code == 200
    assert "Secure" in login.headers["set-cookie"]
    # TestClient uses HTTP. Forward the test session explicitly, like an HTTPS browser.
    headers = {"Cookie": f"paperreed_session={login.cookies['paperreed_session']}"}
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200
    settings.app_session_secret = "rotated-session-secret-for-test-only"
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
