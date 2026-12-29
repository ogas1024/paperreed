from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = Field(default="development", alias="APP_ENV")
    database_url: str = Field(
        default="postgresql+psycopg://thesis_app:thesis_app@localhost:5432/thesis",
        alias="DATABASE_URL",
    )
    data_dir: Path = Field(default=Path("/data"), alias="DATA_DIR")
    static_dir: Path | None = Field(default=None, alias="STATIC_DIR")
    app_master_key: str = Field(default="", alias="APP_MASTER_KEY")
    app_session_secret: str = Field(default="", alias="APP_SESSION_SECRET")
    outbound_allow_private: bool = Field(default=False, alias="OUTBOUND_ALLOW_PRIVATE")
    allow_instance_model_templates: bool = Field(
        default=True, alias="ALLOW_INSTANCE_MODEL_TEMPLATES"
    )
    tiktoken_cache_dir: Path | None = Field(default=None, alias="TIKTOKEN_CACHE_DIR")


def get_settings() -> Settings:
    return Settings()
