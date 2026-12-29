from __future__ import annotations

import os
import subprocess
from collections.abc import Generator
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

from thesis.api.app import create_app
from thesis.api.container import ServiceContainer
from thesis.core.config import Settings
from thesis.worker.main import WorkerRunner

BACKEND_DIR = Path(__file__).resolve().parents[2]


def _super_db_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL", "")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set; skipping live PostgreSQL acceptance test.")
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


def _thesis_app_url(super_url: str) -> str:
    parsed = urlparse(super_url)
    host_port = f"{parsed.hostname}:{parsed.port or 5432}"
    return urlunparse(parsed._replace(netloc=f"thesis_app:thesis_app@{host_port}"))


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


def _ensure_migrated_and_clean(super_url: str) -> None:
    super_engine = create_engine(super_url, isolation_level="AUTOCOMMIT")
    with super_engine.connect() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        for role_sql in (
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'thesis_owner') "
            "THEN CREATE ROLE thesis_owner LOGIN PASSWORD 'owner'; END IF; END $$",
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'thesis_ops') "
            "THEN CREATE ROLE thesis_ops NOLOGIN BYPASSRLS; END IF; END $$",
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'thesis_app') "
            "THEN CREATE ROLE thesis_app LOGIN PASSWORD 'thesis_app'; "
            "ELSE ALTER ROLE thesis_app WITH LOGIN PASSWORD 'thesis_app'; END IF; END $$",
        ):
            conn.execute(text(role_sql))
        conn.execute(text("GRANT CREATE, USAGE ON SCHEMA public TO thesis_owner"))
        conn.execute(text("GRANT USAGE ON SCHEMA public TO thesis_ops, thesis_app"))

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


def build_live_env(
    tmp_path: Path,
    *,
    model_transport: httpx.AsyncBaseTransport | None = None,
    arxiv_transport: httpx.AsyncBaseTransport | None = None,
) -> Generator[LiveEnv]:
    super_url = _super_db_url()
    _ensure_migrated_and_clean(super_url)
    app_url = _thesis_app_url(super_url)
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
        arxiv_throttle_seconds=0.0,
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
    return str(resp.json()["csrf_token"])
