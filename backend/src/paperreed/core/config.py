from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

ModelSlot = Literal[
    "fast_llm",
    "reasoning_llm",
    "embedding",
    "reranker",
    "parser_mineru",
    "parser_paddle",
]

ALL_MODEL_SLOTS: tuple[ModelSlot, ...] = (
    "fast_llm",
    "reasoning_llm",
    "embedding",
    "reranker",
    "parser_mineru",
    "parser_paddle",
)


@dataclass(frozen=True, slots=True)
class InstanceModelTemplate:
    slot: ModelSlot
    base_url: str
    model_name: str
    api_key: str
    extra_params: dict[str, str]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_env: Literal["development", "test", "production"] = Field(
        default="development", alias="APP_ENV"
    )
    database_url: str = Field(
        default="postgresql+psycopg://paperreed_app@localhost:5432/paperreed",
        alias="DATABASE_URL",
        repr=False,
    )
    database_password: str = Field(default="", alias="PAPERREED_DB_PASSWORD", repr=False)
    database_migration_url: str | None = Field(
        default=None,
        alias="DATABASE_MIGRATION_URL",
    )
    data_dir: Path = Field(default=Path("/data"), alias="DATA_DIR")
    static_dir: Path | None = Field(default=None, alias="STATIC_DIR")
    app_master_key: str = Field(default="", alias="APP_MASTER_KEY", repr=False)
    app_session_secret: str = Field(default="", alias="APP_SESSION_SECRET", repr=False)
    outbound_allow_private: bool = Field(default=False, alias="OUTBOUND_ALLOW_PRIVATE")
    allow_instance_model_templates: bool = Field(
        default=True, alias="ALLOW_INSTANCE_MODEL_TEMPLATES"
    )
    tiktoken_cache_dir: Path | None = Field(default=None, alias="TIKTOKEN_CACHE_DIR")
    max_upload_size_mb: int = Field(default=100, alias="MAX_UPLOAD_SIZE_MB")
    session_ttl_days: int = Field(default=14, alias="SESSION_TTL_DAYS")
    cookie_secure: bool | None = Field(default=None, alias="COOKIE_SECURE")

    # Instance .env model templates (read at runtime, never persisted to DB)
    fast_llm_base_url: str = Field(default="", alias="FAST_LLM_BASE_URL")
    fast_llm_api_key: str = Field(default="", alias="FAST_LLM_API_KEY")
    fast_llm_model: str = Field(default="", alias="FAST_LLM_MODEL")

    reasoning_llm_base_url: str = Field(default="", alias="REASONING_LLM_BASE_URL")
    reasoning_llm_api_key: str = Field(default="", alias="REASONING_LLM_API_KEY")
    reasoning_llm_model: str = Field(default="", alias="REASONING_LLM_MODEL")

    embedding_base_url: str = Field(default="", alias="EMBEDDING_BASE_URL")
    embedding_api_key: str = Field(default="", alias="EMBEDDING_API_KEY")
    embedding_model: str = Field(default="", alias="EMBEDDING_MODEL")

    reranker_base_url: str = Field(default="", alias="RERANKER_BASE_URL")
    reranker_api_key: str = Field(default="", alias="RERANKER_API_KEY")
    reranker_model: str = Field(default="", alias="RERANKER_MODEL")

    mineru_base_url: str = Field(default="", alias="MINERU_BASE_URL")
    mineru_api_key: str = Field(default="", alias="MINERU_API_KEY")
    mineru_model_version: str = Field(default="vlm", alias="MINERU_MODEL_VERSION")

    paddle_job_url: str = Field(default="", alias="PADDLE_JOB_URL")
    paddle_api_token: str = Field(default="", alias="PADDLE_API_TOKEN")
    paddle_model: str = Field(default="PaddleOCR-VL-1.8", alias="PADDLE_MODEL")

    @model_validator(mode="after")
    def check_deployment(self) -> Self:
        url = make_url(self.database_url)
        if self.database_password:
            # Encode special characters once, outside Compose's URL interpolation.
            url = url.set(password=self.database_password)
            self.database_url = url.render_as_string(hide_password=False)
        if self.app_env == "production":
            values = {
                "APP_MASTER_KEY": self.app_master_key,
                "APP_SESSION_SECRET": self.app_session_secret,
                "PAPERREED_DB_PASSWORD": url.password or "",
            }
            for name, value in values.items():
                if (
                    len(value.strip()) < 32
                    or len(set(value)) < 8
                    or value.lower().startswith(("change-me", "change_me", "replace-me"))
                ):
                    raise ValueError(f"{name} must be a random secret of at least 32 characters")
            if len(set(values.values())) != len(values):
                raise ValueError("Use independent application and database secrets")
            if self.cookie_secure is False:
                raise ValueError("Production requires secure cookies")
        return self

    @property
    def web_setup_enabled(self) -> bool:
        return self.app_env != "production"

    @property
    def effective_cookie_secure(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.app_env.lower() == "production"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    def get_instance_template(self, slot: ModelSlot) -> InstanceModelTemplate | None:
        if not self.allow_instance_model_templates:
            return None
        if slot == "fast_llm":
            if self.fast_llm_base_url and self.fast_llm_model:
                return InstanceModelTemplate(
                    slot=slot,
                    base_url=self.fast_llm_base_url.strip(),
                    model_name=self.fast_llm_model.strip(),
                    api_key=self.fast_llm_api_key.strip(),
                    extra_params={},
                )
            return None
        if slot == "reasoning_llm":
            base = self.reasoning_llm_base_url.strip() or self.fast_llm_base_url.strip()
            model = self.reasoning_llm_model.strip() or self.fast_llm_model.strip()
            key = self.reasoning_llm_api_key.strip() or self.fast_llm_api_key.strip()
            if base and model:
                return InstanceModelTemplate(
                    slot=slot,
                    base_url=base,
                    model_name=model,
                    api_key=key,
                    extra_params={},
                )
            return None
        if slot == "embedding":
            if self.embedding_base_url and self.embedding_model:
                return InstanceModelTemplate(
                    slot=slot,
                    base_url=self.embedding_base_url.strip(),
                    model_name=self.embedding_model.strip(),
                    api_key=self.embedding_api_key.strip(),
                    extra_params={},
                )
            return None
        if slot == "reranker":
            if self.reranker_base_url and self.reranker_model:
                return InstanceModelTemplate(
                    slot=slot,
                    base_url=self.reranker_base_url.strip(),
                    model_name=self.reranker_model.strip(),
                    api_key=self.reranker_api_key.strip(),
                    extra_params={},
                )
            return None
        if slot == "parser_mineru":
            if self.mineru_base_url and self.mineru_api_key:
                return InstanceModelTemplate(
                    slot=slot,
                    base_url=self.mineru_base_url.strip(),
                    model_name=self.mineru_model_version.strip() or "vlm",
                    api_key=self.mineru_api_key.strip(),
                    extra_params={"model_version": self.mineru_model_version.strip() or "vlm"},
                )
            return None
        if slot == "parser_paddle":
            if self.paddle_job_url and self.paddle_api_token:
                return InstanceModelTemplate(
                    slot=slot,
                    base_url=self.paddle_job_url.strip(),
                    model_name=self.paddle_model.strip() or "PaddleOCR-VL-1.8",
                    api_key=self.paddle_api_token.strip(),
                    extra_params={"model": self.paddle_model.strip() or "PaddleOCR-VL-1.8"},
                )
            return None
        return None


def get_settings() -> Settings:
    return Settings()
