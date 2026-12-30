from __future__ import annotations

import os
import subprocess
from collections.abc import AsyncIterator, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlparse, urlunparse

import httpx
import pymupdf as fitz  # type: ignore[import-untyped]
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from paperreed.api.app import create_app
from paperreed.api.container import ServiceContainer
from paperreed.core.config import Settings
from paperreed.core.model_gateway import (
    ChatCompletionResult,
    GatewayCredentials,
    ModelGatewayProtocol,
    ModelPromptRequest,
    RerankHit,
    l2_normalize,
)
from paperreed.worker.main import WorkerRunner

BACKEND_DIR = Path(__file__).resolve().parents[2]


def super_db_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL", "")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set; skipping live PostgreSQL acceptance test.")
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


def paperreed_app_url(super_url: str) -> str:
    parsed = urlparse(super_url)
    host_port = f"{parsed.hostname}:{parsed.port or 5432}"
    return urlunparse(parsed._replace(netloc=f"paperreed_app:paperreed_app@{host_port}"))


def make_sample_pdf_bytes(title: str, body: str) -> bytes:
    doc: Any = fitz.open()
    page: Any = doc.new_page(width=612, height=792)
    page.insert_text((72, 72), title, fontsize=18)
    page.insert_textbox(fitz.Rect(72, 130, 540, 350), body, fontsize=11)
    data = bytes(doc.tobytes())
    doc.close()
    return data


def make_no_text_pdf_bytes() -> bytes:
    doc: Any = fitz.open()
    page: Any = doc.new_page(width=400, height=500)
    page.draw_rect(fitz.Rect(30, 30, 370, 470), color=(0.2, 0.2, 0.5), fill=(0.92, 0.92, 0.96))
    data = bytes(doc.tobytes())
    doc.close()
    return data


@dataclass
class LiveEnv:
    app: FastAPI
    client: httpx.Client
    container: ServiceContainer
    worker: WorkerRunner
    data_dir: Path
    super_url: str


@contextmanager
def open_client(app: FastAPI) -> Generator[httpx.Client]:
    with TestClient(app) as tc:
        yield cast(httpx.Client, tc)


def ensure_migrated_and_clean(super_url: str) -> None:
    super_engine = create_engine(super_url, isolation_level="AUTOCOMMIT")
    with super_engine.connect() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        for role_sql in (
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'paperreed_owner') "
            "THEN CREATE ROLE paperreed_owner LOGIN PASSWORD 'owner'; END IF; END $$",
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'paperreed_ops') "
            "THEN CREATE ROLE paperreed_ops NOLOGIN BYPASSRLS; END IF; END $$",
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'paperreed_app') "
            "THEN CREATE ROLE paperreed_app LOGIN PASSWORD 'paperreed_app'; "
            "ELSE ALTER ROLE paperreed_app WITH LOGIN PASSWORD 'paperreed_app'; END IF; END $$",
        ):
            conn.execute(text(role_sql))
        conn.execute(text("GRANT CREATE, USAGE ON SCHEMA public TO paperreed_owner"))
        conn.execute(text("GRANT USAGE ON SCHEMA public TO paperreed_ops, paperreed_app"))

    env = os.environ.copy()
    env["DATABASE_MIGRATION_URL"] = super_url
    res = subprocess.run(
        ["alembic", "-c", str(BACKEND_DIR / "alembic.ini"), "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"alembic failed:\n{res.stdout}\n{res.stderr}"

    with super_engine.connect() as conn:
        conn.execute(text("TRUNCATE TABLE users, instance_state RESTART IDENTITY CASCADE"))
    super_engine.dispose()


def make_multipage_pdf_bytes(title: str, pages_body: list[str]) -> bytes:
    doc: Any = fitz.open()
    for idx, body in enumerate(pages_body):
        page: Any = doc.new_page(width=612, height=792)
        if idx == 0:
            page.insert_text((72, 72), title, fontsize=18)
            page.insert_textbox(fitz.Rect(72, 130, 540, 720), body, fontsize=11)
        else:
            page.insert_textbox(fitz.Rect(72, 72, 540, 720), body, fontsize=11)
    data = bytes(doc.tobytes())
    doc.close()
    return data


class FakeModelGateway:
    """Deterministic test double for embeddings, cross-lingual expansion, and RAG answers."""

    _SEMANTIC_CONCEPTS: tuple[tuple[str, ...], ...] = (
        ("frequency", "fourier", "dft", "2d-dft", "频域", "傅里叶", "分解", "decomposition"),
        ("wavelet", "dwt", "subband", "sub-band", "小波", "子带", "causal"),
        ("psnr", "ssim", "ablation", "消融", "db", "0.83", "metric", "提升"),
        ("retinex", "illumination", "reflectance", "transformer", "光照", "反射"),
        ("diffusion", "checkerboard", "denoising", "扩散", "采样", "伪影"),
        ("hvi", "srgb", "hsv", "color", "颜色空间", "亮度"),
        ("sentinel", "alpha-omega", "secret", "private"),
        ("offline", "zero-wait", "reading", "fallback"),
    )

    def __init__(
        self,
        *,
        dim: int = 16,
        answer_text: str | None = None,
        expansion_map: dict[str, list[str]] | None = None,
    ) -> None:
        self.dim = dim
        self.answer_text = answer_text
        self.expansion_map = expansion_map or {}
        self.embed_calls: list[list[str]] = []
        self.chat_calls: list[ModelPromptRequest] = []

    def _encode_one(self, text: str) -> list[float]:
        low = text.lower()
        vec = [0.01] * self.dim
        for idx, kws in enumerate(self._SEMANTIC_CONCEPTS):
            if idx >= self.dim:
                break
            hits = sum(1 for kw in kws if kw in low)
            if hits > 0:
                vec[idx] += float(hits) * 2.0
        # Add deterministic hash features in remaining dims
        for tok in low.split():
            h = sum(ord(ch) for ch in tok) % self.dim
            vec[h] += 0.15
        return l2_normalize(vec)

    async def embed(self, creds: GatewayCredentials, texts: list[str]) -> list[list[float]]:
        _ = creds
        self.embed_calls.append(list(texts))
        return [self._encode_one(t) for t in texts]

    def _build_reply(self, prompt: ModelPromptRequest) -> str:
        if prompt.purpose == "query_expansion":
            q = prompt.messages[-1].content
            for key, terms in self.expansion_map.items():
                if key in q:
                    return f'{{"terms": {terms!r}}}'.replace("'", '"')
            return '{"terms": ["frequency decomposition", "PSNR", "ablation"]}'
        if prompt.purpose == "summary":
            return (
                '{"abstract_md": "本文提出频域分解网络 FRBNet 用于低光图像增强。", '
                '"keywords": ["低光增强", "频域分解", "2D-DFT"], '
                '"contributions_md": "- 提出 2D-DFT 频域分解模块\\n'
                '- 消融实验证明 PSNR 提升 0.83 dB", '
                '"method_md": "核心采用 $F(u,v) = \\\\text{DFT}(I)$ 进行高低频分离重建。", '
                '"experiments_md": "在 LOL 数据集上 PSNR 达到 24.15 dB，消融提升 +0.83 dB。", '
                '"takeaways_md": "可将频域高低频解耦思路迁移至医学低照度影像任务。", '
                '"ai_brief_zh": "提出基于 2D-DFT 频域分解的低光增强网络 FRBNet，'
                '在 LOL 上实现 +0.83 dB 消融增益。", '
                '"citations": [{"section": "experiments_md", "block_index": 1, '
                '"label": "消融结果", "quote": "PSNR"}]}'
            )
        if prompt.purpose == "brief":
            return "提出基于 2D-DFT 频域分解的低光增强网络，在 LOL 基准上显著提升 PSNR。"
        if self.answer_text is not None:
            return self.answer_text
        user_content = prompt.messages[-1].content
        if "[1]" in user_content:
            return "根据授权原文，所问方法与实验结论均有明确说明 [1]。"
        return "当前所选材料未提供充分依据。"

    async def chat_complete(
        self, creds: GatewayCredentials, prompt: ModelPromptRequest
    ) -> ChatCompletionResult:
        self.chat_calls.append(prompt)
        content = self._build_reply(prompt)
        return ChatCompletionResult(
            content=content,
            model=creds.model_name,
            prompt_tokens=64,
            completion_tokens=24,
            ttft_ms=5,
            duration_ms=10,
            raw_response={"model": creds.model_name, "content": content},
        )

    async def chat_stream(
        self, creds: GatewayCredentials, prompt: ModelPromptRequest
    ) -> AsyncIterator[str]:
        _ = creds
        self.chat_calls.append(prompt)
        content = self._build_reply(prompt)
        mid = max(1, len(content) // 2)
        yield content[:mid]
        if content[mid:]:
            yield content[mid:]

    async def rerank(
        self,
        creds: GatewayCredentials,
        *,
        query: str,
        documents: list[str],
        top_n: int,
    ) -> list[RerankHit]:
        _ = (creds, query)
        return [
            RerankHit(index=i, score=float(len(documents) - i))
            for i in range(min(top_n, len(documents)))
        ]


def build_live_env(
    tmp_path: Path,
    *,
    model_transport: httpx.AsyncBaseTransport | None = None,
    arxiv_transport: httpx.AsyncBaseTransport | None = None,
    l1_transport: httpx.AsyncBaseTransport | None = None,
    model_gateway: ModelGatewayProtocol | None = None,
    l1_poll_interval_sec: float = 0.0,
) -> Generator[LiveEnv]:
    super_url = super_db_url()
    ensure_migrated_and_clean(super_url)
    app_url = paperreed_app_url(super_url)
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    settings = Settings(
        APP_ENV="test",
        DATABASE_URL=app_url,
        DATA_DIR=data_dir,
        APP_MASTER_KEY="test-master-key-32-bytes-minimum",
        APP_SESSION_SECRET="test-session-secret-32-bytes-min",
        COOKIE_SECURE=False,
        OUTBOUND_ALLOW_PRIVATE=False,
    )
    app = create_app(
        settings,
        model_http_transport=model_transport,
        arxiv_http_transport=arxiv_transport,
        l1_http_transport=l1_transport,
        model_gateway=model_gateway,
        arxiv_throttle_seconds=0.0,
        l1_poll_interval_sec=l1_poll_interval_sec,
    )
    container: ServiceContainer = app.state.container
    worker = WorkerRunner(container, worker_id="test-worker")
    with open_client(app) as client:
        yield LiveEnv(
            app=app,
            client=client,
            container=container,
            worker=worker,
            data_dir=data_dir,
            super_url=super_url,
        )


@pytest.fixture
def live_env(tmp_path: Path) -> Generator[LiveEnv]:
    yield from build_live_env(tmp_path)


def login_client(client: httpx.Client, username: str, password: str) -> str:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    assert "paperreed_session" in resp.cookies
    return str(resp.json()["csrf_token"])


def login_with_csrf(client: httpx.Client, username: str, password: str = "password123") -> None:
    client.headers["X-CSRF-Token"] = login_client(client, username, password)
