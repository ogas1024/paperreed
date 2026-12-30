from __future__ import annotations

from tests.acceptance.conftest import LiveEnv, login_client

from paperreed.cli.sandbox import seed_sandbox


def test_sandbox_seed_demo_scenario(live_env: LiveEnv) -> None:
    """Verify the demo sandbox seed stays in sync with current schemas and services."""
    res = seed_sandbox(
        live_env.container,
        username="demo",
        password="demo123456",
        scenario="demo",
        papers_dir=None,
    )
    assert res.scenario == "demo"
    assert res.paper_count == 3
    assert res.folder_count == 3
    assert res.tag_count == 5
    assert res.annotation_count == 1
    assert res.note_count == 2
    assert res.project_count == 1

    client = live_env.client
    login_client(client, "demo", "demo123456")

    docs = client.get("/api/v1/documents").json()
    assert len(docs["items"]) == 3

    # Verify L0 parsing & publish completed so blocks and summary are immediately readable
    first_doc = next(d for d in docs["items"] if "Retinexformer" in d["title"])
    blocks = client.get(f"/api/v1/documents/{first_doc['id']}/blocks").json()
    assert len(blocks["items"]) > 0

    summary = client.get(f"/api/v1/documents/{first_doc['id']}/summary").json()
    assert summary["abstract_md"]

    projects = client.get("/api/v1/projects").json()
    assert len(projects["items"]) == 1


def test_sandbox_seed_empty_scenario(live_env: LiveEnv) -> None:
    """Verify the empty sandbox scenario creates only the admin account."""
    res = seed_sandbox(
        live_env.container,
        username="demo",
        password="demo123456",
        scenario="empty",
        papers_dir=None,
    )
    assert res.scenario == "empty"
    assert res.paper_count == 0
    assert res.project_count == 0

    client = live_env.client
    login_client(client, "demo", "demo123456")
    docs = client.get("/api/v1/documents").json()
    assert docs["items"] == []
