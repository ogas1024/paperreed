from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from paperreed.api.container import ServiceContainer
from paperreed.api.deps import (
    SESSION_COOKIE_NAME,
    get_container,
    parse_if_match_revision,
    require_actor,
    require_admin,
    require_auth,
)
from paperreed.api.schemas import SetupStatusResponse
from paperreed.core.config import ModelSlot
from paperreed.core.db import Actor
from paperreed.core.storage import DomainError
from paperreed.modules.identity.schemas import (
    AdminDiagnosticsResponse,
    AuthMeResponse,
    CreateUserRequest,
    InitAdminRequest,
    LoginRequest,
    ModelConfigDTO,
    ModelConfigUpsertRequest,
    ModelConfigUpsertResponse,
    ModelTestResponse,
    UpdateUserRequest,
    UserDTO,
)
from paperreed.modules.identity.service import AuthenticatedSession

router = APIRouter(prefix="/api/v1")


def _set_session_cookie(response: Response, token: str, container: ServiceContainer) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=container.settings.effective_cookie_secure,
        max_age=container.settings.session_ttl_days * 86400,
        path="/",
    )


@router.get("/setup/status", response_model=SetupStatusResponse, tags=["auth"])
def setup_status(container: ServiceContainer = Depends(get_container)) -> SetupStatusResponse:
    return SetupStatusResponse(
        initialized=container.identity.is_initialized(),
        web_setup_enabled=container.settings.web_setup_enabled,
    )


@router.post("/setup/init-admin", response_model=UserDTO, status_code=201, tags=["auth"])
def init_admin(
    body: InitAdminRequest,
    container: ServiceContainer = Depends(get_container),
) -> UserDTO:
    if not container.settings.web_setup_enabled:
        raise DomainError("WEB_SETUP_DISABLED", "Use the local admin bootstrap command", 403)
    return container.identity.init_admin(username=body.username, password=body.password)


@router.post("/auth/login", response_model=AuthMeResponse, tags=["auth"])
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    container: ServiceContainer = Depends(get_container),
) -> AuthMeResponse:
    client_ip = request.client.host if request.client else "unknown"
    raw_token, _csrf, _user = container.identity.login(
        username=body.username,
        password=body.password,
        client_ip=client_ip,
        user_agent=request.headers.get("user-agent"),
    )
    _set_session_cookie(response, raw_token, container)
    auth = container.identity.authenticate(raw_token)
    return container.identity.get_auth_me(auth)


@router.post("/auth/logout", status_code=204, tags=["auth"])
def logout(
    response: Response,
    auth: AuthenticatedSession = Depends(require_auth),
    container: ServiceContainer = Depends(get_container),
) -> Response:
    container.identity.logout(auth.actor, auth.session_id)
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    response.status_code = 204
    return response


@router.get("/auth/me", response_model=AuthMeResponse, tags=["auth"])
def auth_me(
    auth: AuthenticatedSession = Depends(require_auth),
    container: ServiceContainer = Depends(get_container),
) -> AuthMeResponse:
    return container.identity.get_auth_me(auth)


# --- Admin endpoints (zero-privilege over tenant content) ---


@router.get("/admin/users", response_model=list[UserDTO], tags=["admin"])
def admin_list_users(
    actor: Actor = Depends(require_admin),
    container: ServiceContainer = Depends(get_container),
) -> list[UserDTO]:
    return container.identity.list_users(actor)


@router.post("/admin/users", response_model=UserDTO, status_code=201, tags=["admin"])
def admin_create_user(
    body: CreateUserRequest,
    actor: Actor = Depends(require_admin),
    container: ServiceContainer = Depends(get_container),
) -> UserDTO:
    return container.identity.create_user(actor, body)


@router.patch("/admin/users/{user_id}", response_model=UserDTO, tags=["admin"])
def admin_update_user(
    user_id: UUID,
    body: UpdateUserRequest,
    actor: Actor = Depends(require_admin),
    container: ServiceContainer = Depends(get_container),
) -> UserDTO:
    return container.identity.update_user(actor, user_id, body)


@router.get("/admin/diagnostics", response_model=AdminDiagnosticsResponse, tags=["admin"])
def admin_diagnostics(
    actor: Actor = Depends(require_admin),
    container: ServiceContainer = Depends(get_container),
) -> AdminDiagnosticsResponse:
    return container.identity.get_diagnostics(actor)


# --- 6-Slot Model Settings (ACC-002) ---


@router.get("/settings/models", response_model=list[ModelConfigDTO], tags=["settings"])
def list_model_configs(
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> list[ModelConfigDTO]:
    return container.identity.list_model_configs(actor)


@router.get("/settings/models/{slot}", response_model=ModelConfigDTO, tags=["settings"])
def get_model_config(
    slot: ModelSlot,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> ModelConfigDTO:
    return container.identity.get_model_config(actor, slot)


@router.put("/settings/models/{slot}", response_model=ModelConfigUpsertResponse, tags=["settings"])
def upsert_model_config(
    slot: ModelSlot,
    body: ModelConfigUpsertRequest,
    actor: Actor = Depends(require_actor),
    if_match: int | None = Depends(parse_if_match_revision),
    container: ServiceContainer = Depends(get_container),
) -> ModelConfigUpsertResponse:
    return container.identity.upsert_model_config(actor, slot, body, if_match=if_match)


@router.post("/settings/models/{slot}/test", response_model=ModelTestResponse, tags=["settings"])
async def test_model_config(
    slot: ModelSlot,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> ModelTestResponse:
    return await container.identity.test_model_config(actor, slot)
