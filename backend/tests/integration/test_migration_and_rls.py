from __future__ import annotations

import os
import subprocess
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from paperreed.core.db import Actor, open_tenant_session

BACKEND_DIR = Path(__file__).resolve().parents[2]


def _get_test_db_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL", "")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set; skipping live PostgreSQL migration & RLS test.")
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


def test_alembic_initial_migration_and_rls_isolation() -> None:
    """Runs real `alembic upgrade head` against PostgreSQL + pgvector and verifies RLS & FKs."""
    super_uri = _get_test_db_url()
    super_engine = create_engine(super_uri, isolation_level="AUTOCOMMIT")

    with super_engine.connect() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        for role_sql in (
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'paperreed_owner') "
            "THEN CREATE ROLE paperreed_owner LOGIN PASSWORD 'owner'; END IF; END $$",
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'paperreed_ops') "
            "THEN CREATE ROLE paperreed_ops NOLOGIN BYPASSRLS; END IF; END $$",
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'paperreed_app') "
            "THEN CREATE ROLE paperreed_app LOGIN PASSWORD 'app'; END IF; END $$",
        ):
            conn.execute(text(role_sql))
        conn.execute(text("GRANT CREATE, USAGE ON SCHEMA public TO paperreed_owner"))
        conn.execute(text("GRANT USAGE ON SCHEMA public TO paperreed_ops, paperreed_app"))

    env = os.environ.copy()
    env["DATABASE_MIGRATION_URL"] = super_uri
    for args in (["upgrade", "head"], ["check"]):
        res = subprocess.run(
            ["alembic", "-c", str(BACKEND_DIR / "alembic.ini"), *args],
            cwd=str(BACKEND_DIR),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, f"alembic {args} failed:\n{res.stdout}\n{res.stderr}"

    user_a = UUID("00000000-0000-0000-0000-00000000000a")
    user_b = UUID("00000000-0000-0000-0000-00000000000b")
    doc_a = UUID("00000000-0000-0000-0000-0000000000d1")
    task_a = UUID("00000000-0000-0000-0000-0000000000f1")
    tag_b = UUID("00000000-0000-0000-0000-0000000000e1")

    with super_engine.connect() as conn:
        rls_count = conn.execute(
            text("SELECT count(*) FROM pg_class WHERE relrowsecurity AND relforcerowsecurity")
        ).scalar_one()
        assert rls_count == 38

        conn.execute(
            text(
                "INSERT INTO users(id, username, password_hash, storage_dir_name) VALUES "
                "(:ua, 'alice', 'hash', 'alice--a'), (:ub, 'bob', 'hash', 'bob--b') "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"ua": user_a, "ub": user_b},
        )

    app_engine = create_engine(super_uri)
    with app_engine.connect() as conn:
        conn.execute(text("SET ROLE paperreed_app"))
        no_id_count = conn.execute(text("SELECT count(*) FROM documents")).scalar_one()
        assert no_id_count == 0
        conn.rollback()

    factory = sessionmaker(bind=app_engine, future=True)

    actor_a = Actor(user_id=user_a, role="user", session_epoch=0)
    with open_tenant_session(factory, actor_a) as ts:
        ts.raw.execute(text("SET LOCAL ROLE paperreed_app"))
        ts.raw.execute(
            text(
                "INSERT INTO documents(id, user_id, storage_slug, source_type, "
                "citation_key, title) VALUES "
                "(:d, :u, '2025-FRBNet--d1', 'upload', 'frbnet2025', 'FRBNet') "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"d": doc_a, "u": user_a},
        )
        ts.raw.execute(
            text(
                "INSERT INTO background_tasks(id, user_id, kind, doc_id, dedupe_key) "
                "VALUES (:t, :u, 'parse_l0', :d, 'k1') "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"t": task_a, "u": user_a, "d": doc_a},
        )

    actor_b = Actor(user_id=user_b, role="user", session_epoch=0)
    with open_tenant_session(factory, actor_b) as ts:
        ts.raw.execute(text("SET LOCAL ROLE paperreed_app"))
        bob_docs = ts.raw.execute(text("SELECT count(*) FROM documents")).scalar_one()
        assert bob_docs == 0
        ts.raw.execute(
            text(
                "INSERT INTO tags(id, user_id, name) VALUES (:tid, :u, 'mine') "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"tid": tag_b, "u": user_b},
        )

    with pytest.raises(IntegrityError), open_tenant_session(factory, actor_b) as ts:
        ts.raw.execute(text("SET LOCAL ROLE paperreed_app"))
        ts.raw.execute(
            text("INSERT INTO document_tags(user_id, doc_id, tag_id) VALUES (:u, :d, :tid)"),
            {"u": user_b, "d": doc_a, "tid": tag_b},
        )

    with app_engine.begin() as conn:
        conn.execute(text("SET LOCAL ROLE paperreed_app"))
        claimed = conn.execute(
            text("SELECT task_id, user_id, fence FROM claim_tasks('w1', ARRAY['parse_l0'], 5)")
        ).fetchall()
        assert len(claimed) == 1
        assert claimed[0][0] == task_a
        assert claimed[0][1] == user_a
        assert claimed[0][2] == 1

    app_engine.dispose()
    super_engine.dispose()
