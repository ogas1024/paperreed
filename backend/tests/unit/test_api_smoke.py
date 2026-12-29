from __future__ import annotations

from typing import cast

import httpx
from fastapi.testclient import TestClient

from thesis.api.app import create_app


def test_health_and_setup_status() -> None:
    client = cast(httpx.Client, TestClient(create_app()))
    r1 = client.get("/api/v1/health")
    assert r1.status_code == 200
    assert r1.json()["status"] == "ok"

    r2 = client.get("/api/v1/setup/status")
    assert r2.status_code == 200
    assert r2.json() == {"initialized": False}


def test_openapi_registers_turn_event_union() -> None:
    schema = create_app().openapi()
    schemas = schema["components"]["schemas"]
    assert "TurnEvent" in schemas
    assert schemas["TurnEvent"]["discriminator"]["propertyName"] == "type"
