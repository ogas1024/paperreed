from __future__ import annotations

from typing import cast

import httpx
from fastapi.testclient import TestClient

from paperreed.api.app import create_app


def test_health_endpoint_responds_without_500() -> None:
    client = cast(httpx.Client, TestClient(create_app()))
    r1 = client.get("/api/v1/health")
    assert r1.status_code == 200
    assert r1.json()["status"] in ("ok", "degraded")


def test_openapi_registers_turn_event_union() -> None:
    schema = create_app().openapi()
    assert schema["info"]["title"] == "PaperReed API"
    schemas = schema["components"]["schemas"]
    assert "TurnEvent" in schemas
    assert schemas["TurnEvent"]["discriminator"]["propertyName"] == "type"
