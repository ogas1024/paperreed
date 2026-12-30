from __future__ import annotations

from secrets import token_hex

import pytest
from pydantic import ValidationError
from sqlalchemy.engine import make_url

from paperreed.core.config import Settings


def production(**overrides: str) -> Settings:
    values = {
        "APP_ENV": "production",
        "DATABASE_URL": "postgresql+psycopg://paperreed_app@db/paperreed",
        "APP_MASTER_KEY": token_hex(32),
        "APP_SESSION_SECRET": token_hex(32),
        "PAPERREED_DB_PASSWORD": token_hex(32),
    }
    return Settings.model_validate(values | overrides)


@pytest.mark.parametrize("name", ["APP_MASTER_KEY", "APP_SESSION_SECRET", "PAPERREED_DB_PASSWORD"])
@pytest.mark.parametrize("invalid", ["", "change-me-in-production", " " * 64, "x" * 64])
def test_production_rejects_insecure_secrets(name: str, invalid: str) -> None:
    with pytest.raises(ValidationError, match=name):
        production(**{name: invalid})


def test_production_rejects_reuse_without_logging_credentials() -> None:
    value = token_hex(32)
    with pytest.raises(ValidationError, match="independent") as error:
        production(APP_MASTER_KEY=value, APP_SESSION_SECRET=value)
    assert value not in str(error.value)


def test_production_escapes_credentials_and_requires_secure_cookies() -> None:
    password = token_hex(32) + ":@/%#?'"
    settings = production(PAPERREED_DB_PASSWORD=password)
    assert make_url(settings.database_url).password == password
    assert settings.effective_cookie_secure
    assert not settings.web_setup_enabled
    with pytest.raises(ValidationError):
        production(COOKIE_SECURE="false")
    with pytest.raises(ValidationError):
        production(APP_ENV="prodution")


def test_production_disables_interactive_api_docs() -> None:
    from paperreed.api.app import create_app

    app = create_app(production())
    assert app.docs_url is None
    assert app.redoc_url is None
    assert app.openapi_url is None
