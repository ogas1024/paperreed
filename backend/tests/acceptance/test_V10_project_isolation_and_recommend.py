from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, cast

from tests.acceptance.conftest import (
    FakeModelGateway,
    LiveEnv,
    build_live_env,
    login_client,
    make_sample_pdf_bytes,
    open_client,
)

from paperreed.core.model_gateway import (
    ChatCompletionResult,
    GatewayCredentials,
    ModelPromptRequest,
    ToolCallSpec,
)


def _drain_worker(env: LiveEnv, max_steps: int = 30) -> None:
    async def _run() -> None:
        for _ in range(max_steps):
            ran = await env.worker.run_once()
            if not ran:
                break

    asyncio.run(_run())


class _RecommendToolGateway(FakeModelGateway):
    """Issues a recommend_library_papers tool call on step 1, then summarizes on step 2."""

    def __init__(self) -> None:
        super().__init__()
        self.step = 0

    async def chat_complete(
        self, creds: GatewayCredentials, prompt: ModelPromptRequest
    ) -> ChatCompletionResult:
        self.chat_calls.append(prompt)
        if prompt.purpose == "agent_step" and prompt.tools and self.step == 0:
            self.step += 1
            return ChatCompletionResult(
                content="",
                model=creds.model_name,
                tool_calls=(
                    ToolCallSpec(
                        id="call_rec_1",
                        name="recommend_library_papers",
                        arguments_json='{"topic": "wavelet low-light", "top_k": 5}',
                    ),
                ),
            )
        return ChatCompletionResult(
            content="已检索候选论文供确认入项。",
            model=creds.model_name,
        )


def test_V10_project_isolation_recommendations_and_tenant_boundary(tmp_path: Path) -> None:
    gw = _RecommendToolGateway()
    gen = build_live_env(tmp_path, model_gateway=gw)
    env = next(gen)
    try:
        c = env.client
        r = c.post(
            "/api/v1/setup/init-admin",
            json={"username": "user_a_v10", "password": "Password123!"},
        )
        assert r.status_code == 201, r.text
        csrf_a = login_client(c, "user_a_v10", "Password123!")
        ha = {"X-CSRF-Token": csrf_a}

        assert (
            c.post(
                "/api/v1/admin/users",
                json={"username": "user_b_v10", "password": "Password123!", "role": "user"},
                headers=ha,
            ).status_code
            == 201
        )
        assert (
            c.put(
                "/api/v1/settings/models/reasoning_llm",
                json={
                    "source": "user",
                    "base_url": "https://fake.example.com/v1",
                    "model_name": "fake-reasoner",
                    "api_key": "sk-test-v10-1234",
                },
                headers=ha,
            ).status_code
            == 200
        )

        # Upload Paper A (shared) and Paper B (unadded candidate about wavelet low-light)
        up_a = c.post(
            "/api/v1/imports/upload",
            files=[
                (
                    "files",
                    (
                        "paper_a.pdf",
                        make_sample_pdf_bytes("Paper A Shared", "Retinex illumination core."),
                        "application/pdf",
                    ),
                )
            ],
            headers=ha,
        )
        doc_a = str(up_a.json()["items"][0]["doc_id"])

        up_b = c.post(
            "/api/v1/imports/upload",
            files=[
                (
                    "files",
                    (
                        "paper_b.pdf",
                        make_sample_pdf_bytes(
                            "Wavelet Low-Light Enhancement Network",
                            "Wavelet subband decomposition for low-light enhancement.",
                        ),
                        "application/pdf",
                    ),
                )
            ],
            headers=ha,
        )
        doc_b = str(up_b.json()["items"][0]["doc_id"])
        _drain_worker(env)

        # Create Paper A document-level note
        doc_note = c.post(
            "/api/v1/notes",
            json={
                "scope_type": "document",
                "doc_id": doc_a,
                "title": "A 精读笔记",
                "body_md": "初始记录：Retinex 基准。",
            },
            headers=ha,
        )
        assert doc_note.status_code == 201
        doc_note_id = str(doc_note.json()["id"])
        etag_a = str(doc_note.json()["etag"])

        # Create two projects sharing Paper A
        p1 = c.post(
            "/api/v1/projects",
            json={
                "name": "Proj1 Wavelet Low-Light",
                "instructions_md": "聚焦小波与低光增强对比。",
                "doc_ids": [doc_a],
            },
            headers=ha,
        ).json()["project"]
        p1_id = str(p1["id"])

        p2 = c.post(
            "/api/v1/projects",
            json={
                "name": "Proj2 Survey",
                "instructions_md": "综述写法。",
                "doc_ids": [doc_a],
            },
            headers=ha,
        ).json()["project"]
        p2_id = str(p2["id"])

        # Project-scoped notes are isolated between Proj1 and Proj2
        n_p1 = c.post(
            "/api/v1/notes",
            json={
                "scope_type": "project",
                "project_id": p1_id,
                "title": "Proj1 组会讲稿",
                "body_md": "# Proj1 Talk\n",
            },
            headers=ha,
        )
        assert n_p1.status_code == 201
        n_p2 = c.post(
            "/api/v1/notes",
            json={
                "scope_type": "project",
                "project_id": p2_id,
                "title": "Proj2 综述草稿",
                "body_md": "# Proj2 Draft\n",
            },
            headers=ha,
        )
        assert n_p2.status_code == 201
        assert len(c.get(f"/api/v1/notes?project_id={p1_id}").json()["items"]) == 1
        assert (
            c.get(f"/api/v1/notes?project_id={p1_id}").json()["items"][0]["title"]
            == "Proj1 组会讲稿"
        )

        # Update Paper A note -> visible in live reads
        upd = c.put(
            f"/api/v1/notes/{doc_note_id}",
            json={"body_md": "更新记录：新增消融数据。"},
            headers={**ha, "If-Match": etag_a},
        )
        assert upd.status_code == 200
        assert "新增消融数据" in c.get(f"/api/v1/notes/{doc_note_id}").json()["body_md"]

        # Explicit recommendation endpoint returns Paper B (not Paper A) without auto-adding
        rec = c.post(
            f"/api/v1/projects/{p1_id}/recommendations",
            json={"topic": "wavelet low-light", "top_k": 5},
            headers=ha,
        )
        assert rec.status_code == 200
        cand_ids = [str(x["doc_id"]) for x in rec.json()["candidates"]]
        assert doc_b in cand_ids
        assert doc_a not in cand_ids
        # Still only Paper A in Proj1
        assert len(c.get(f"/api/v1/projects/{p1_id}").json()["members"]) == 1

        # Agent tool gate: without library_recommend_grant -> DENIED
        s1 = c.post(
            "/api/v1/sessions",
            json={"scope_type": "project", "project_id": p1_id, "work_depth": "deep"},
            headers=ha,
        )
        s1_id = str(s1.json()["id"])
        gw.step = 0
        t_denied = c.post(
            f"/api/v1/sessions/{s1_id}/turns",
            json={"question": "请推荐候选论文", "library_recommend_grant": False},
            headers=ha,
        )
        assert t_denied.status_code == 201
        c.get(f"/api/v1/turns/{t_denied.json()['turn_id']}/events")
        det_denied = cast(dict[str, Any], c.get(f"/api/v1/sessions/{s1_id}").json())
        t_denied_row = det_denied["turns"][0]
        assert t_denied_row["tool_events"][0]["tool_name"] == "recommend_library_papers"
        assert t_denied_row["tool_events"][0]["status"] == "denied"

        # With library_recommend_grant=True -> ALLOWED, does NOT register evidence
        gw.step = 0
        t_ok = c.post(
            f"/api/v1/sessions/{s1_id}/turns",
            json={"question": "请从个人库推荐小波论文", "library_recommend_grant": True},
            headers=ha,
        )
        assert t_ok.status_code == 201
        c.get(f"/api/v1/turns/{t_ok.json()['turn_id']}/events")
        det_ok = cast(dict[str, Any], c.get(f"/api/v1/sessions/{s1_id}").json())
        t_ok_row = det_ok["turns"][1]
        assert t_ok_row["tool_events"][0]["status"] == "ok"
        assert t_ok_row["evidence"] == []

        # Delete Proj2 -> Paper A in library & Proj1 remain intact!
        assert c.delete(f"/api/v1/projects/{p2_id}", headers=ha).status_code == 204
        assert c.get(f"/api/v1/documents/{doc_a}").status_code == 200
        assert len(c.get(f"/api/v1/projects/{p1_id}").json()["members"]) == 1

        # Cross-tenant isolation: UserB cannot read/update/recommend/delete UserA's Proj1
        with open_client(env.app) as cb:
            csrf_b = login_client(cb, "user_b_v10", "Password123!")
            hb = {"X-CSRF-Token": csrf_b}
            assert cb.get("/api/v1/projects").json()["items"] == []
            assert cb.get(f"/api/v1/projects/{p1_id}").status_code == 404
            assert (
                cb.patch(f"/api/v1/projects/{p1_id}", json={"name": "Hack"}, headers=hb).status_code
                == 404
            )
            assert (
                cb.post(
                    f"/api/v1/projects/{p1_id}/recommendations",
                    json={"topic": "wavelet"},
                    headers=hb,
                ).status_code
                == 404
            )
            assert cb.delete(f"/api/v1/projects/{p1_id}", headers=hb).status_code == 404
    finally:
        gen.close()
