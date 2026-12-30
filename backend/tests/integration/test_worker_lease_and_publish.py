from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy import create_engine, text
from tests.acceptance.conftest import build_live_env, login_client, make_sample_pdf_bytes

from paperreed.core.storage import utc_now


def test_worker_expired_lease_recovery_and_stale_fence_publish(tmp_path: Path) -> None:
    """Verify expired lease recovery and stale fence rejection during atomic publish."""
    gen = build_live_env(tmp_path)
    env = next(gen)
    try:
        client = env.client
        assert (
            client.post(
                "/api/v1/setup/init-admin",
                json={"username": "admin", "password": "AdminPassword123"},
            ).status_code
            == 201
        )
        csrf = login_client(client, "admin", "AdminPassword123")
        pdf = make_sample_pdf_bytes("Lease Fence Paper", "Testing lease recovery and fence check.")
        r_up = client.post(
            "/api/v1/imports/upload",
            headers={"X-CSRF-Token": csrf},
            files=[("files", ("lease.pdf", pdf, "application/pdf"))],
        )
        assert r_up.status_code == 201
        doc_id = UUID(r_up.json()["items"][0]["doc_id"])

        # Claim the parse_l0 task, then simulate worker crash by expiring its lease
        claimed = env.container.tasks.claim_batch(
            worker_id="crashed-worker", kinds=["parse_l0"], limit=1
        )
        assert len(claimed) == 1
        ref = claimed[0]

        super_engine = create_engine(env.super_url)
        with super_engine.begin() as conn:
            conn.execute(
                text("UPDATE background_tasks SET lease_until = :past WHERE id = :tid"),
                {"past": utc_now() - timedelta(seconds=120), "tid": ref.task_id},
            )
        super_engine.dispose()

        recovered = env.container.tasks.recover_expired_leases()
        assert recovered == 1

        # Now stale fence (ref.fence) must NOT be able to publish or parse
        actor = env.container.identity.build_actor_for_worker(ref.user_id)
        assert actor is not None
        rev_from_stale = env.container.parsing.execute_parse_l0(
            actor, doc_id=doc_id, task_id=ref.task_id, fence=ref.fence
        )
        assert rev_from_stale is None

        # Make retry_wait task immediately runnable and drain via healthy worker
        super_engine = create_engine(env.super_url)
        with super_engine.begin() as conn:
            conn.execute(
                text("UPDATE background_tasks SET run_after = :now WHERE id = :tid"),
                {"now": utc_now() - timedelta(seconds=1), "tid": ref.task_id},
            )
        super_engine.dispose()

        asyncio.run(env.worker.drain())
        doc = client.get(f"/api/v1/documents/{doc_id}").json()
        assert doc["parse_status"] == "ready"
        assert doc["active_revision_id"] is not None
    finally:
        gen.close()
