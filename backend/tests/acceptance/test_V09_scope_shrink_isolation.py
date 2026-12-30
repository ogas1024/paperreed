from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, cast

from tests.acceptance.conftest import (
    FakeModelGateway,
    LiveEnv,
    build_live_env,
    login_client,
    make_sample_pdf_bytes,
)

from paperreed.core.model_gateway import (
    ChatCompletionResult,
    GatewayCredentials,
    ModelPromptRequest,
)
from paperreed.modules.chat.prompt_assembler import STANDARD_INSUFFICIENT_PREFIX


def _drain_worker(env: LiveEnv) -> None:
    asyncio.run(env.worker.drain(max_rounds=60))


def _parse_sse(raw: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for block in raw.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload:
                    events.append(cast(dict[str, Any], json.loads(payload)))
    return events


class _V09RecordingGateway(FakeModelGateway):
    """Records every outbound ModelPromptRequest and supports scripted responses per call."""

    def __init__(self, *, sentinel_phrase: str, sentinel_metric: str) -> None:
        super().__init__()
        self.sentinel_phrase = sentinel_phrase
        self.sentinel_metric = sentinel_metric
        self.turn_responses: list[str] = []
        self.recorded_requests: list[ModelPromptRequest] = []

    def _next_reply(self, prompt: ModelPromptRequest) -> str:
        self.recorded_requests.append(prompt)
        if prompt.purpose == "query_expansion":
            return '{"terms": ["quantum-flux", "ablation", "metric"]}'
        if self.turn_responses:
            return self.turn_responses.pop(0)
        return super()._build_reply(prompt)

    async def chat_complete(
        self, creds: GatewayCredentials, prompt: ModelPromptRequest
    ) -> ChatCompletionResult:
        self.chat_calls.append(prompt)
        content = self._next_reply(prompt)
        return ChatCompletionResult(
            content=content,
            model=creds.model_name,
            prompt_tokens=64,
            completion_tokens=24,
            ttft_ms=4,
            duration_ms=8,
            raw_response={"model": creds.model_name, "content": content},
        )

    async def chat_stream(
        self, creds: GatewayCredentials, prompt: ModelPromptRequest
    ) -> AsyncIterator[str]:
        _ = creds
        self.chat_calls.append(prompt)
        content = self._next_reply(prompt)
        yield content


def _configure_models(client: Any, csrf: str) -> None:
    headers = {"X-CSRF-Token": csrf}
    for slot, model_name in (
        ("fast_llm", "fake-fast"),
        ("reasoning_llm", "fake-reasoner"),
        ("embedding", "fake-embed"),
    ):
        r = client.put(
            f"/api/v1/settings/models/{slot}",
            json={
                "source": "user",
                "base_url": "https://fake.example.com/v1",
                "model_name": model_name,
                "api_key": "sk-test-v09-key-9999",
            },
            headers=headers,
        )
        assert r.status_code == 200, r.text


def _upload_doc(client: Any, csrf: str, filename: str, title: str, body: str) -> str:
    pdf_bytes = make_sample_pdf_bytes(title, body)
    r = client.post(
        "/api/v1/imports/upload",
        files=[("files", (filename, pdf_bytes, "application/pdf"))],
        headers={"X-CSRF-Token": csrf},
    )
    assert r.status_code == 201, r.text
    doc_id = r.json()["items"][0]["doc_id"]
    assert doc_id
    return str(doc_id)


def _all_prompt_text(requests: list[ModelPromptRequest]) -> str:
    parts: list[str] = []
    for req in requests:
        for m in req.messages:
            parts.append(m.content)
    return "\n".join(parts)


def test_V09_scope_shrink_sentinel_isolation_and_promotion_rescope(tmp_path: Path) -> None:
    sentinel_phrase = f"ZEBRA-SENTINEL-{secrets.token_hex(4)}"
    sentinel_metric = f"99.{secrets.randbelow(89) + 10} dB"
    gw = _V09RecordingGateway(
        sentinel_phrase=sentinel_phrase,
        sentinel_metric=sentinel_metric,
    )

    gen = build_live_env(tmp_path, model_gateway=gw)
    env = next(gen)
    try:
        c = env.client
        r = c.post(
            "/api/v1/setup/init-admin",
            json={"username": "admin_v09", "password": "Password123!"},
        )
        assert r.status_code == 201, r.text
        csrf = login_client(c, "admin_v09", "Password123!")
        headers = {"X-CSRF-Token": csrf}
        _configure_models(c, csrf)

        # Upload A, B, C (sentinel phrase & metric exist ONLY in C)
        doc_a = _upload_doc(
            c,
            csrf,
            "paper_a.pdf",
            "Paper A: Spatial Illumination Estimation",
            "Paper A studies basic gamma correction and spatial illumination on dark scenes.",
        )
        doc_b = _upload_doc(
            c,
            csrf,
            "paper_b.pdf",
            "Paper B: Histogram Contrast Enhancement",
            "Paper B proposes local histogram equalization without any frequency branch.",
        )
        doc_c = _upload_doc(
            c,
            csrf,
            "paper_c.pdf",
            "Paper C: Secret Sentinel Frequency Module",
            f"Paper C introduces {sentinel_phrase} module achieving {sentinel_metric} on LOL.",
        )
        _drain_worker(env)

        # Create Project with A, B, C
        proj_resp = c.post(
            "/api/v1/projects",
            json={
                "name": "V09 Isolation Project",
                "instructions_md": "严格依据授权文献回答。",
                "doc_ids": [doc_a, doc_b, doc_c],
            },
            headers=headers,
        )
        assert proj_resp.status_code == 201, proj_resp.text
        project_id = str(proj_resp.json()["project"]["id"])

        # Create project chat session
        sess_resp = c.post(
            "/api/v1/sessions",
            json={
                "scope_type": "project",
                "project_id": project_id,
                "work_depth": "fast",
            },
            headers=headers,
        )
        assert sess_resp.status_code == 201, sess_resp.text
        session_id = str(sess_resp.json()["id"])

        # Step ①: Query with only {A, B} -> no C, standard insufficient first sentence
        gw.turn_responses = [f"{STANDARD_INSUFFICIENT_PREFIX} 所选文献 A 和 B 未提及该模块。"]
        t1 = c.post(
            f"/api/v1/sessions/{session_id}/turns",
            json={
                "question": "请说明频域秘密模块（Secret Frequency Module）取得了多少 dB？",
                "doc_ids": [doc_a, doc_b],
                "retrieval_method": "bm25",
            },
            headers=headers,
        )
        assert t1.status_code == 201, t1.text
        t1_id = str(t1.json()["turn_id"])
        assert set(cast(list[str], t1.json()["allowed_doc_ids"])) == {doc_a, doc_b}
        sse1 = c.get(f"/api/v1/turns/{t1_id}/events")
        assert sse1.status_code == 200
        ev1 = _parse_sse(sse1.text)
        assert any(e["type"] == "turn_completed" for e in ev1)

        # Step ②: Expand scope to {A, B, C} -> hits & cites C (contains sentinel_phrase & metric)
        gw.turn_responses = [f"论文 C 提出的 {sentinel_phrase} 模块达到了 {sentinel_metric} [1]。"]
        t2 = c.post(
            f"/api/v1/sessions/{session_id}/turns",
            json={
                "question": "现在加入论文 C，请问 Secret Frequency Module 取得了多少 dB？",
                "doc_ids": [doc_a, doc_b, doc_c],
                "retrieval_method": "bm25",
            },
            headers=headers,
        )
        assert t2.status_code == 201, t2.text
        t2_id = str(t2.json()["turn_id"])
        sse2 = c.get(f"/api/v1/turns/{t2_id}/events")
        assert sse2.status_code == 200
        detail_after_t2 = cast(dict[str, Any], c.get(f"/api/v1/sessions/{session_id}").json())
        t2_turns = cast(list[dict[str, Any]], detail_after_t2["turns"])
        t2_summary = next(t for t in t2_turns if t["id"] == t2_id)
        t2_evs = cast(list[dict[str, Any]], t2_summary["evidence"])
        assert any(ev["doc_id"] == doc_c for ev in t2_evs)

        # Step ③: Shrink scope back to {A, B} -> ZERO sentinel in outbound requests!
        # Ask a question matching Paper A's gamma correction so chat_answer LLM IS invoked
        # with history, proving PromptAssembler masks Turn 2 with [Out-of-Scope Historical Message]
        # while never leaking sentinel_phrase or sentinel_metric into ANY outbound request.
        req_count_before_t3 = len(gw.recorded_requests)
        gw.turn_responses = ["之前论文提到该模块指标很高 [99]。"]
        t3 = c.post(
            f"/api/v1/sessions/{session_id}/turns",
            json={
                "question": "请结合 gamma correction 解释该模块的实验数值细节。",
                "doc_ids": [doc_a, doc_b],
                "retrieval_method": "bm25",
            },
            headers=headers,
        )
        assert t3.status_code == 201, t3.text
        t3_id = str(t3.json()["turn_id"])
        sse3 = c.get(f"/api/v1/turns/{t3_id}/events")
        assert sse3.status_code == 200
        ev3 = _parse_sse(sse3.text)
        assert any(e["type"] == "turn_completed" for e in ev3)

        # Assert zero sentinel phrase or metric leaked into ANY outbound request during Turn 3
        t3_requests = gw.recorded_requests[req_count_before_t3:]
        assert t3_requests, "Expected at least one outbound model request for Turn 3"
        t3_prompt_blob = _all_prompt_text(t3_requests)
        assert sentinel_phrase not in t3_prompt_blob
        assert sentinel_metric not in t3_prompt_blob
        assert "[Out-of-Scope Historical Message]" in t3_prompt_blob

        detail = cast(dict[str, Any], c.get(f"/api/v1/sessions/{session_id}").json())
        msgs = cast(list[dict[str, Any]], detail["messages"])
        turns = cast(list[dict[str, Any]], detail["turns"])
        t3_assistant = next(m for m in msgs if m["turn_id"] == t3_id and m["role"] == "assistant")
        assert str(t3_assistant["content_md"]).startswith(STANDARD_INSUFFICIENT_PREFIX)
        t3_summary = next(t for t in turns if t["id"] == t3_id)
        t3_evs = cast(list[dict[str, Any]], t3_summary["evidence"])
        assert not any(ev["doc_id"] == doc_c for ev in t3_evs)
        assert any(
            ci["ref_number"] == 99 and ci["status"] == "invalid"
            for ci in cast(list[dict[str, Any]], t3_assistant["citations"])
        )

        t2_assistant = next(m for m in msgs if m["turn_id"] == t2_id and m["role"] == "assistant")
        assert sentinel_phrase in str(t2_assistant["content_md"])
        t2_row = next(t for t in turns if t["id"] == t2_id)
        assert set(cast(list[str], t2_row["allowed_doc_ids"])) == {doc_a, doc_b, doc_c}

        # --- Path 2: Quick Chat on C -> promote -> re-scope to A -> zero sentinel leak ---
        qc_resp = c.post(
            "/api/v1/sessions",
            json={
                "scope_type": "document",
                "doc_id": doc_c,
                "is_ephemeral": True,
                "work_depth": "fast",
            },
            headers=headers,
        )
        assert qc_resp.status_code == 201, qc_resp.text
        qc_id = str(qc_resp.json()["id"])

        gw.turn_responses = [f"Quick Chat 看到 {sentinel_phrase} 指标 {sentinel_metric} [1]。"]
        qt1 = c.post(
            f"/api/v1/sessions/{qc_id}/turns",
            json={"question": "Secret Frequency Module 是什么？", "retrieval_method": "bm25"},
            headers=headers,
        )
        assert qt1.status_code == 201, qt1.text
        c.get(f"/api/v1/turns/{qt1.json()['turn_id']}/events")

        prom = c.post(f"/api/v1/sessions/{qc_id}/promote", headers=headers)
        assert prom.status_code == 200, prom.text
        assert prom.json()["is_ephemeral"] is False

        rescope = c.patch(
            f"/api/v1/sessions/{qc_id}",
            json={"scope_type": "document", "doc_id": doc_a},
            headers=headers,
        )
        assert rescope.status_code == 200, rescope.text
        assert rescope.json()["doc_id"] == doc_a

        req_count_before_rescope = len(gw.recorded_requests)
        gw.turn_responses = [f"{STANDARD_INSUFFICIENT_PREFIX} 论文 A 仅讨论 gamma correction。"]
        qt2 = c.post(
            f"/api/v1/sessions/{qc_id}/turns",
            json={
                "question": "请结合 gamma correction 重复刚刚提到的指标细节。",
                "retrieval_method": "bm25",
            },
            headers=headers,
        )
        assert qt2.status_code == 201, qt2.text
        c.get(f"/api/v1/turns/{qt2.json()['turn_id']}/events")

        rescope_blob = _all_prompt_text(gw.recorded_requests[req_count_before_rescope:])
        assert sentinel_phrase not in rescope_blob
        assert sentinel_metric not in rescope_blob
        assert "[Out-of-Scope Historical Message]" in rescope_blob
    finally:
        gen.close()
