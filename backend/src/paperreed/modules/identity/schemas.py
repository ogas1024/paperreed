from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from paperreed.core.config import ModelSlot


class StrictDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InitAdminRequest(StrictDTO):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(StrictDTO):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class UserDTO(StrictDTO):
    id: UUID
    username: str
    role: Literal["admin", "user"]
    is_active: bool
    session_epoch: int
    created_at: datetime
    updated_at: datetime


class AuthMeResponse(StrictDTO):
    user: UserDTO
    csrf_token: str
    ai_ready: bool
    embedding_ready: bool


class CreateUserRequest(StrictDTO):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=8, max_length=128)
    role: Literal["admin", "user"] = "user"


class UpdateUserRequest(StrictDTO):
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)


class TaskStatDTO(StrictDTO):
    kind: str
    status: str
    task_count: int
    oldest_queued_sec: float | None


class AdminDiagnosticsResponse(StrictDTO):
    total_users: int
    active_users: int
    task_stats: list[TaskStatDTO]
    allow_instance_model_templates: bool


class ModelConfigDTO(StrictDTO):
    slot: ModelSlot
    configured: bool
    source: Literal["user", "instance_template"] | None = None
    base_url: str | None = None
    model_name: str | None = None
    api_key_hint: str | None = None
    has_api_key: bool = False
    extra_params: dict[str, Any] = Field(default_factory=dict)
    is_enabled: bool = False
    last_test_at: datetime | None = None
    last_test_ok: bool | None = None
    revision: int = 0
    template_available: bool = False
    cloud_upload_disclosure: bool = False


class ModelConfigUpsertRequest(StrictDTO):
    source: Literal["user", "instance_template"] = "user"
    base_url: str | None = Field(default=None, max_length=512)
    model_name: str | None = Field(default=None, max_length=256)
    api_key: str | None = Field(default=None, max_length=512)
    extra_params: dict[str, Any] = Field(default_factory=dict)
    is_enabled: bool = True


class ModelConfigUpsertResponse(StrictDTO):
    config: ModelConfigDTO
    stale_embedding_docs: int = 0


class ModelTestResponse(StrictDTO):
    slot: ModelSlot
    ok: bool
    latency_ms: int
    detail: str
    tested_at: datetime
