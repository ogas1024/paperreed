from __future__ import annotations

import asyncio
import json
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


class _ProposalAgentGateway(FakeModelGateway):
    """Calls search_passages then propose_note_write, then outputs final answer."""

    def __init__(self, *, target_note_id: str | None = None, write_mode: str = "append") -> None:
        super().__init__()
        self.target_note_id = target_note_id
        self.write_mode = write_mode
        self.step = 0

    async def chat_complete(
        self, creds: GatewayCredentials, prompt: ModelPromptRequest
    ) -> ChatCompletionResult:
        self.chat_calls.append(prompt)
        if prompt.purpose == "agent_step" and prompt.tools:
            if self.step == 0:
                self.step += 1
                return ChatCompletionResult(
                    content="",
                    model=creds.model_name,
                    tool_calls=(
                        ToolCallSpec(
                            id="call_search_1",
                            name="search_passages",
                            arguments_json='{"query": "PSNR", "top_k": 3}',
                        ),
                    ),
                )
            if self.step == 1:
                self.step += 1
                args: dict[str, Any] = {
                    "title": "AI 整理要点",
                    "write_mode": self.write_mode,
                    "draft_md": "## 消融结论\n\n- PSNR 提升 $0.83\\text{ dB}$ [1]。",
                }
                if self.target_note_id is not None:
                    args["target_note_id"] = self.target_note_id
                return ChatCompletionResult(
                    content="",
                    model=creds.model_name,
                    tool_calls=(
                        ToolCallSpec(
                            id="call_prop_1",
                            name="propose_note_write",
                            arguments_json=json.dumps(args, ensure_ascii=False),
                        ),
                    ),
                )
        return ChatCompletionResult(
            content="已根据原文 [1] 生成笔记追加提案，请点击确认写入。",
            model=creds.model_name,
        )


def test_V11_part2_agent_note_proposal_reject_apply_idempotent_and_isolation(
    tmp_path: Path,
) -> None:
    gw = _ProposalAgentGateway()
    gen = build_live_env(tmp_path, model_gateway=gw)
    env = next(gen)
    try:
        # Verify all 10 tools are registered on ToolRegistry
        assert len(env.container.agent.registry.tool_names) == 10
        assert set(env.container.agent.registry.tool_names) == {
            "search_passages",
            "search_documents",
            "read_document_blocks",
            "read_pages",
            "view_page_image",
            "read_full_document",
            "get_document_metadata",
            "read_notes_and_annotations",
            "propose_note_write",
            "recommend_library_papers",
        }

        c = env.client
        r = c.post(
            "/api/v1/setup/init-admin",
            json={"username": "user_a_v11", "password": "Password123!"},
        )
        assert r.status_code == 201
        csrf_a = login_client(c, "user_a_v11", "Password123!")
        ha = {"X-CSRF-Token": csrf_a}

        assert (
            c.post(
                "/api/v1/admin/users",
                json={"username": "user_b_v11", "password": "Password123!", "role": "user"},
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
                    "api_key": "sk-test-v11-1234",
                },
                headers=ha,
            ).status_code
            == 200
        )

        pdf = make_sample_pdf_bytes(
            "V11 Note Proposal Paper",
            "Our ablation study shows PSNR improves by 0.83 dB on LOL benchmark.",
        )
        up = c.post(
            "/api/v1/imports/upload",
            files=[("files", ("v11.pdf", pdf, "application/pdf"))],
            headers=ha,
        )
        doc_id = str(up.json()["items"][0]["doc_id"])
        _drain_worker(env)

        # Create initial note on disk
        note_resp = c.post(
            "/api/v1/notes",
            json={
                "scope_type": "document",
                "doc_id": doc_id,
                "title": "精读笔记",
                "body_md": "# 精读笔记\n\n原始笔记内容。",
            },
            headers=ha,
        )
        assert note_resp.status_code == 201
        note_id = str(note_resp.json()["id"])
        initial_body = str(note_resp.json()["body_md"])

        # Start deep Agent session
        sess = c.post(
            "/api/v1/sessions",
            json={"scope_type": "document", "doc_id": doc_id, "work_depth": "deep"},
            headers=ha,
        )
        sess_id = str(sess.json()["id"])

        # 1. Agent proposes append -> ZERO disk side effects before confirmation
        gw.target_note_id = note_id
        gw.step = 0
        t1 = c.post(
            f"/api/v1/sessions/{sess_id}/turns",
            json={"question": "请把消融结论追加到我的精读笔记", "retrieval_method": "bm25"},
            headers=ha,
        )
        assert t1.status_code == 201
        sse1 = c.get(f"/api/v1/turns/{t1.json()['turn_id']}/events")
        assert "note_proposal" in sse1.text

        # Disk note must be untouched!
        assert c.get(f"/api/v1/notes/{note_id}").json()["body_md"] == initial_body

        detail1 = cast(dict[str, Any], c.get(f"/api/v1/sessions/{sess_id}").json())
        prop1_id = str(detail1["turns"][0]["note_proposals"][0]["id"])

        # Cross-tenant isolation: UserB cannot apply or reject UserA's proposal
        with open_client(env.app) as cb:
            csrf_b = login_client(cb, "user_b_v11", "Password123!")
            hb = {"X-CSRF-Token": csrf_b}
            assert (
                cb.post(f"/api/v1/note-proposals/{prop1_id}/apply", headers=hb).status_code == 404
            )
            assert (
                cb.post(f"/api/v1/note-proposals/{prop1_id}/reject", headers=hb).status_code == 404
            )

        # Reject proposal 1 -> ZERO disk side effects
        rej = c.post(f"/api/v1/note-proposals/{prop1_id}/reject", headers=ha)
        assert rej.status_code == 200
        assert rej.json()["status"] == "rejected"
        assert c.get(f"/api/v1/notes/{note_id}").json()["body_md"] == initial_body

        # 2. Second proposal -> Confirm apply -> written to disk, replay is idempotent!
        gw.step = 0
        t2 = c.post(
            f"/api/v1/sessions/{sess_id}/turns",
            json={"question": "再次生成追加笔记提案", "retrieval_method": "bm25"},
            headers=ha,
        )
        assert t2.status_code == 201
        c.get(f"/api/v1/turns/{t2.json()['turn_id']}/events")

        detail2 = cast(dict[str, Any], c.get(f"/api/v1/sessions/{sess_id}").json())
        prop2_id = str(detail2["turns"][1]["note_proposals"][0]["id"])

        app1 = c.post(f"/api/v1/note-proposals/{prop2_id}/apply", headers=ha)
        assert app1.status_code == 200, app1.text
        assert app1.json()["proposal"]["status"] == "applied"
        applied_body = str(app1.json()["note"]["body_md"])
        assert "原始笔记内容。" in applied_body
        assert "## 消融结论" in applied_body

        # Replay apply must be idempotent (no duplicate append!)
        app2 = c.post(f"/api/v1/note-proposals/{prop2_id}/apply", headers=ha)
        assert app2.status_code == 200
        assert app2.json()["note"]["body_md"] == applied_body
        assert applied_body.count("## 消融结论") == 1
    finally:
        gen.close()
