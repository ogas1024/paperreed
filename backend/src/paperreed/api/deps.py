from __future__ import annotations

from typing import cast
from urllib.parse import urlparse

from fastapi import Depends, Header, Request

from paperreed.api.container import ServiceContainer
from paperreed.core.db import Actor
from paperreed.core.storage import DomainError
from paperreed.modules.identity.service import AuthenticatedSession, IdentityService

SESSION_COOKIE_NAME = "paperreed_session"
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def get_container(request: Request) -> ServiceContainer:
    return cast(ServiceContainer, request.app.state.container)


def _check_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if not origin:
        return
    parsed_origin = urlparse(origin)
    host_header = request.headers.get("host", "")
    if parsed_origin.netloc and host_header and parsed_origin.netloc != host_header:
        raise DomainError("ORIGIN_MISMATCH", "Cross-origin state-changing request blocked", 403)


def require_auth(
    request: Request,
    container: ServiceContainer = Depends(get_container),
) -> AuthenticatedSession:
    raw_token = request.cookies.get(SESSION_COOKIE_NAME, "")
    auth = container.identity.authenticate(raw_token)
    if request.method.upper() in _UNSAFE_METHODS:
        _check_origin(request)
        provided_csrf = request.headers.get("x-csrf-token")
        IdentityService.verify_csrf(auth.csrf_token, provided_csrf)
    return auth


def require_actor(auth: AuthenticatedSession = Depends(require_auth)) -> Actor:
    return auth.actor


def require_admin(actor: Actor = Depends(require_actor)) -> Actor:
    if actor.role != "admin":
        raise DomainError("FORBIDDEN", "Administrator role required", status_code=403)
    return actor


def parse_if_match_revision(if_match: str | None = Header(default=None)) -> int | None:
    if not if_match:
        return None
    cleaned = if_match.strip().strip('"').removeprefix("W/").strip('"')
    try:
        return int(cleaned)
    except ValueError:
        raise DomainError("INVALID_IF_MATCH", "If-Match must be an integer revision", 400) from None
