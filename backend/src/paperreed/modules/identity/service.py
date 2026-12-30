from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal, cast
from urllib.parse import urlparse
from uuid import UUID

import httpx
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from sqlalchemy.orm import Session, sessionmaker

from paperreed.core.config import ALL_MODEL_SLOTS, ModelSlot, Settings
from paperreed.core.crypto import CredentialVault
from paperreed.core.db import Actor, open_system_session, open_tenant_session
from paperreed.core.logging import redact_sensitive_text
from paperreed.core.model_gateway import GatewayCredentials
from paperreed.core.naming import make_storage_dir_name
from paperreed.core.network import validate_outbound_url
from paperreed.core.storage import DomainError, TenantStorage, new_id, utc_now
from paperreed.modules.identity.models import (
    AuthSessionModel,
    EmbeddingSpaceModel,
    ModelConfigModel,
    UserModel,
)
from paperreed.modules.identity.repo import IdentityRepo
from paperreed.modules.identity.schemas import (
    AdminDiagnosticsResponse,
    AuthMeResponse,
    CreateUserRequest,
    ModelConfigDTO,
    ModelConfigUpsertRequest,
    ModelConfigUpsertResponse,
    ModelTestResponse,
    TaskStatDTO,
    UpdateUserRequest,
    UserDTO,
)

_CLOUD_UPLOAD_SLOTS: frozenset[ModelSlot] = frozenset({"parser_mineru", "parser_paddle"})


@dataclass(frozen=True, slots=True)
class AuthenticatedSession:
    actor: Actor
    user: UserDTO
    session_id: UUID
    csrf_token: str
    storage_dir_name: str


@dataclass(frozen=True, slots=True)
class ResolvedModelCredentials:
    slot: ModelSlot
    source: Literal["user", "instance_template"]
    base_url: str
    model_name: str
    api_key: str
    extra_params: dict[str, object]


@dataclass(frozen=True, slots=True)
class EmbeddingSpaceInfo:
    id: UUID
    provider_fingerprint: str
    model_name: str
    dim: int
    is_normalized: bool


class _LoginRateLimiter:
    """Simple in-memory sliding window rate limiter keyed by (username, ip)."""

    def __init__(self, max_attempts: int = 10, window_seconds: float = 300.0) -> None:
        self._max_attempts = max_attempts
        self._window = window_seconds
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def check(self, username: str, ip: str) -> None:
        key = (username.lower(), ip)
        now = time.monotonic()
        bucket = self._hits[key]
        while bucket and now - bucket[0] > self._window:
            bucket.popleft()
        if len(bucket) >= self._max_attempts:
            raise DomainError(
                "RATE_LIMITED",
                "Too many failed login attempts; please try again later",
                status_code=429,
                retryable=True,
            )

    def record_failure(self, username: str, ip: str) -> None:
        key = (username.lower(), ip)
        self._hits[key].append(time.monotonic())

    def reset(self, username: str, ip: str) -> None:
        self._hits.pop((username.lower(), ip), None)


def _to_user_dto(model: UserModel) -> UserDTO:
    role: Literal["admin", "user"] = "admin" if model.role == "admin" else "user"
    return UserDTO(
        id=model.id,
        username=model.username,
        role=role,
        is_active=model.is_active,
        session_epoch=model.session_epoch,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


def _provider_fingerprint(base_url: str, model_name: str) -> str:
    parsed = urlparse(base_url.strip())
    host = (parsed.hostname or "").lower()
    raw = f"{host}|{model_name.strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class IdentityService:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        settings: Settings,
        storage: TenantStorage,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._factory = session_factory
        self._settings = settings
        self._storage = storage
        self._http_transport = http_transport
        self._repo = IdentityRepo()
        self._hasher = PasswordHasher()
        self._limiter = _LoginRateLimiter()

    def _vault(self) -> CredentialVault:
        return CredentialVault(self._settings.app_master_key)

    # --- Setup & Bootstrap ---

    def is_initialized(self) -> bool:
        with open_system_session(self._factory) as session:
            return self._repo.count_users(session) > 0

    def init_admin(self, *, username: str, password: str) -> UserDTO:
        now = utc_now()
        user_id = new_id()
        storage_dir = make_storage_dir_name(username, user_id)
        password_hash = self._hasher.hash(password)
        with open_system_session(self._factory) as session:
            self._repo.acquire_bootstrap_lock(session)
            if self._repo.count_users(session) > 0:
                raise DomainError(
                    "ALREADY_INITIALIZED",
                    "Instance already has an administrator account",
                    status_code=409,
                )
            user = UserModel(
                id=user_id,
                username=username,
                password_hash=password_hash,
                role="admin",
                is_active=True,
                session_epoch=0,
                storage_dir_name=storage_dir,
                preferences_json={"schema_version": 1},
                created_at=now,
                updated_at=now,
            )
            self._repo.create_user(session, user)
            dto = _to_user_dto(user)
        self._storage.ensure_user_root(storage_dir)
        return dto

    # --- Authentication ---

    def _session_digest(self, raw_token: str) -> bytes:
        return hmac.digest(self._settings.app_session_secret.encode(), raw_token.encode(), "sha256")

    def login(
        self,
        *,
        username: str,
        password: str,
        client_ip: str,
        user_agent: str | None = None,
    ) -> tuple[str, str, UserDTO]:
        self._limiter.check(username, client_ip)
        now = utc_now()
        with open_system_session(self._factory) as session:
            user = self._repo.get_user_by_username(session, username)
            if user is None or not user.is_active:
                self._limiter.record_failure(username, client_ip)
                raise DomainError(
                    "INVALID_CREDENTIALS",
                    "Invalid username or password",
                    status_code=401,
                )
            try:
                self._hasher.verify(user.password_hash, password)
            except (VerifyMismatchError, InvalidHashError):
                self._limiter.record_failure(username, client_ip)
                raise DomainError(
                    "INVALID_CREDENTIALS",
                    "Invalid username or password",
                    status_code=401,
                ) from None

            self._limiter.reset(username, client_ip)
            raw_token = secrets.token_urlsafe(32)
            csrf_token = secrets.token_urlsafe(24)
            token_hash = self._session_digest(raw_token)
            auth_session = AuthSessionModel(
                id=new_id(),
                user_id=user.id,
                token_sha256=token_hash,
                csrf_secret=csrf_token.encode("utf-8"),
                epoch=user.session_epoch,
                user_agent=(user_agent or "")[:256] or None,
                expires_at=now + timedelta(days=self._settings.session_ttl_days),
                revoked_at=None,
                created_at=now,
            )
            self._repo.create_session(session, auth_session)
            return raw_token, csrf_token, _to_user_dto(user)

    def authenticate(self, raw_token: str) -> AuthenticatedSession:
        if not raw_token:
            raise DomainError("UNAUTHENTICATED", "Authentication required", status_code=401)
        token_hash = self._session_digest(raw_token)
        now = utc_now()
        with open_system_session(self._factory) as session:
            auth_session = self._repo.get_session_by_token_hash(session, token_hash)
            if (
                auth_session is None
                or auth_session.revoked_at is not None
                or auth_session.expires_at <= now
            ):
                raise DomainError("UNAUTHENTICATED", "Session invalid or expired", status_code=401)
            user = self._repo.get_user_by_id(session, auth_session.user_id)
            if user is None or not user.is_active or user.session_epoch != auth_session.epoch:
                raise DomainError("UNAUTHENTICATED", "Session invalidated", status_code=401)
            role: Literal["admin", "user"] = "admin" if user.role == "admin" else "user"
            actor = Actor(user_id=user.id, role=role, session_epoch=user.session_epoch)
            return AuthenticatedSession(
                actor=actor,
                user=_to_user_dto(user),
                session_id=auth_session.id,
                csrf_token=auth_session.csrf_secret.decode("utf-8"),
                storage_dir_name=user.storage_dir_name,
            )

    @staticmethod
    def verify_csrf(expected_csrf: str, provided_csrf: str | None) -> None:
        if not provided_csrf or not hmac.compare_digest(expected_csrf, provided_csrf):
            raise DomainError("CSRF_INVALID", "Missing or invalid X-CSRF-Token", status_code=403)

    def logout(self, actor: Actor, session_id: UUID) -> None:
        now = utc_now()
        with open_system_session(self._factory) as session:
            self._repo.revoke_session_and_bump_epoch(
                session, user_id=actor.user_id, session_id=session_id, now=now
            )

    def is_actor_epoch_current(self, actor: Actor) -> bool:
        with open_system_session(self._factory) as session:
            epoch = self._repo.get_active_user_session_epoch(session, actor.user_id)
            return epoch is not None and epoch == actor.session_epoch

    # --- Cross-module service helpers ---

    def get_user_storage_dir(self, user_id: UUID) -> str:
        with open_system_session(self._factory) as session:
            user = self._repo.get_user_by_id(session, user_id)
            if user is None:
                raise DomainError("NOT_FOUND", "User not found", status_code=404)
            return user.storage_dir_name

    def build_actor_for_worker(self, user_id: UUID) -> Actor | None:
        with open_system_session(self._factory) as session:
            user = self._repo.get_user_by_id(session, user_id)
            if user is None or not user.is_active:
                return None
            role: Literal["admin", "user"] = "admin" if user.role == "admin" else "user"
            return Actor(user_id=user.id, role=role, session_epoch=user.session_epoch)

    def get_auth_me(self, auth: AuthenticatedSession) -> AuthMeResponse:
        configs = self.list_model_configs(auth.actor)
        by_slot = {c.slot: c for c in configs}
        ai_ready = any(
            by_slot[s].configured and by_slot[s].is_enabled for s in ("fast_llm", "reasoning_llm")
        )
        embedding_ready = by_slot["embedding"].configured and by_slot["embedding"].is_enabled
        return AuthMeResponse(
            user=auth.user,
            csrf_token=auth.csrf_token,
            ai_ready=ai_ready,
            embedding_ready=embedding_ready,
        )

    # --- Admin (zero-privilege over tenant content) ---

    @staticmethod
    def _require_admin(actor: Actor) -> None:
        if actor.role != "admin":
            raise DomainError("FORBIDDEN", "Administrator role required", status_code=403)

    def list_users(self, actor: Actor) -> list[UserDTO]:
        self._require_admin(actor)
        with open_system_session(self._factory) as session:
            return [_to_user_dto(u) for u in self._repo.list_users(session)]

    def create_user(self, actor: Actor, req: CreateUserRequest) -> UserDTO:
        self._require_admin(actor)
        now = utc_now()
        user_id = new_id()
        storage_dir = make_storage_dir_name(req.username, user_id)
        password_hash = self._hasher.hash(req.password)
        with open_system_session(self._factory) as session:
            if self._repo.get_user_by_username(session, req.username) is not None:
                raise DomainError(
                    "USERNAME_EXISTS",
                    f"Username {req.username!r} already exists",
                    status_code=409,
                )
            user = UserModel(
                id=user_id,
                username=req.username,
                password_hash=password_hash,
                role=req.role,
                is_active=True,
                session_epoch=0,
                storage_dir_name=storage_dir,
                preferences_json={"schema_version": 1},
                created_at=now,
                updated_at=now,
            )
            self._repo.create_user(session, user)
            dto = _to_user_dto(user)
        self._storage.ensure_user_root(storage_dir)
        return dto

    def update_user(self, actor: Actor, target_user_id: UUID, req: UpdateUserRequest) -> UserDTO:
        self._require_admin(actor)
        now = utc_now()
        with open_system_session(self._factory) as session:
            user = self._repo.get_user_by_id(session, target_user_id)
            if user is None:
                raise DomainError("NOT_FOUND", "User not found", status_code=404)
            if req.is_active is not None:
                if target_user_id == actor.user_id and not req.is_active:
                    raise DomainError(
                        "CANNOT_DEACTIVATE_SELF",
                        "Administrator cannot deactivate their own account",
                        status_code=400,
                    )
                user.is_active = req.is_active
                if not req.is_active:
                    self._repo.revoke_session_and_bump_epoch(
                        session, user_id=target_user_id, session_id=None, now=now
                    )
            if req.password is not None:
                user.password_hash = self._hasher.hash(req.password)
                self._repo.revoke_session_and_bump_epoch(
                    session, user_id=target_user_id, session_id=None, now=now
                )
            user.updated_at = now
            session.flush()
            return _to_user_dto(user)

    def get_diagnostics(self, actor: Actor) -> AdminDiagnosticsResponse:
        self._require_admin(actor)
        with open_system_session(self._factory) as session:
            total_users = self._repo.count_users(session)
            active_users = self._repo.count_active_users(session)
            raw_stats = self._repo.fetch_ops_task_stats(session)
        return AdminDiagnosticsResponse(
            total_users=total_users,
            active_users=active_users,
            task_stats=[
                TaskStatDTO(
                    kind=k,
                    status=st,
                    task_count=cnt,
                    oldest_queued_sec=oldest,
                )
                for k, st, cnt, oldest in raw_stats
            ],
            allow_instance_model_templates=self._settings.allow_instance_model_templates,
        )

    # --- 6-Slot Model Configurations (ACC-002) ---

    def _to_model_config_dto(self, slot: ModelSlot, row: ModelConfigModel | None) -> ModelConfigDTO:
        template = self._settings.get_instance_template(slot)
        cloud_disclosure = slot in _CLOUD_UPLOAD_SLOTS
        if row is None:
            return ModelConfigDTO(
                slot=slot,
                configured=False,
                template_available=template is not None,
                cloud_upload_disclosure=cloud_disclosure,
            )
        source = cast(Literal["user", "instance_template"], row.source)
        if source == "instance_template":
            return ModelConfigDTO(
                slot=slot,
                configured=template is not None,
                source=source,
                base_url=template.base_url if template else None,
                model_name=template.model_name if template else None,
                api_key_hint=CredentialVault.mask(template.api_key)
                if template and template.api_key
                else None,
                has_api_key=bool(template and template.api_key),
                extra_params=dict(template.extra_params) if template else {},
                is_enabled=row.is_enabled and (template is not None),
                last_test_at=row.last_test_at,
                last_test_ok=row.last_test_ok,
                revision=row.revision,
                template_available=template is not None,
                cloud_upload_disclosure=cloud_disclosure,
            )
        return ModelConfigDTO(
            slot=slot,
            configured=bool(row.base_url and row.model_name),
            source=source,
            base_url=row.base_url,
            model_name=row.model_name,
            api_key_hint=row.api_key_hint,
            has_api_key=row.api_key_ciphertext is not None,
            extra_params=self._repo.model_to_extra(row),
            is_enabled=row.is_enabled,
            last_test_at=row.last_test_at,
            last_test_ok=row.last_test_ok,
            revision=row.revision,
            template_available=template is not None,
            cloud_upload_disclosure=cloud_disclosure,
        )

    def list_model_configs(self, actor: Actor) -> list[ModelConfigDTO]:
        with open_tenant_session(self._factory, actor) as ts:
            rows = {r.slot: r for r in self._repo.list_model_configs(ts)}
        return [self._to_model_config_dto(slot, rows.get(slot)) for slot in ALL_MODEL_SLOTS]

    def get_model_config(self, actor: Actor, slot: ModelSlot) -> ModelConfigDTO:
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_model_config(ts, slot)
        return self._to_model_config_dto(slot, row)

    def upsert_model_config(
        self,
        actor: Actor,
        slot: ModelSlot,
        req: ModelConfigUpsertRequest,
        *,
        if_match: int | None = None,
    ) -> ModelConfigUpsertResponse:
        now = utc_now()
        stale_docs = 0

        with open_tenant_session(self._factory, actor) as ts:
            existing = self._repo.get_model_config(ts, slot)
            if if_match is not None and existing is not None and existing.revision != if_match:
                raise DomainError(
                    "REVISION_CONFLICT",
                    "Model config was modified concurrently",
                    status_code=409,
                )

            effective_base_url: str | None = None
            effective_model_name: str | None = None
            ciphertext: bytes | None = None
            key_hint: str | None = None

            if req.source == "instance_template":
                template = self._settings.get_instance_template(slot)
                if template is None:
                    raise DomainError(
                        "TEMPLATE_UNAVAILABLE",
                        f"Instance template is not available for slot {slot!r}",
                        status_code=400,
                    )
                effective_base_url = template.base_url
                effective_model_name = template.model_name
            else:
                if not req.base_url or not req.model_name:
                    raise DomainError(
                        "INVALID_MODEL_CONFIG",
                        "base_url and model_name are required for user model config",
                        status_code=400,
                    )
                effective_base_url = validate_outbound_url(
                    req.base_url, allow_private=self._settings.outbound_allow_private
                )
                effective_model_name = req.model_name.strip()
                if req.api_key is not None and req.api_key.strip():
                    clean_key = req.api_key.strip()
                    ciphertext = self._vault().encrypt(
                        user_id=str(actor.user_id), slot=slot, plaintext=clean_key
                    )
                    key_hint = CredentialVault.mask(clean_key)
                elif existing is not None and existing.source == "user":
                    ciphertext = existing.api_key_ciphertext
                    key_hint = existing.api_key_hint

            embedding_space_id: UUID | None = existing.embedding_space_id if existing else None
            if slot == "embedding" and effective_base_url and effective_model_name:
                fp = _provider_fingerprint(effective_base_url, effective_model_name)
                raw_dim = req.extra_params.get("dim", 1536)
                dim = int(raw_dim) if isinstance(raw_dim, int) else 1536
                if dim < 8 or dim > 8192:
                    raise DomainError("INVALID_DIM", "Embedding dim must be 8..8192")
                space = self._repo.get_embedding_space(ts, provider_fingerprint=fp, dim=dim)
                if space is None:
                    space = self._repo.create_embedding_space(
                        ts,
                        EmbeddingSpaceModel(
                            id=new_id(),
                            user_id=actor.user_id,
                            provider_fingerprint=fp,
                            model_name=effective_model_name,
                            dim=dim,
                            is_normalized=True,
                            retired_at=None,
                            created_at=now,
                        ),
                    )
                if embedding_space_id is not None and embedding_space_id != space.id:
                    self._repo.retire_other_embedding_spaces(ts, keep_id=space.id, now=now)
                    stale_docs = self._repo.mark_user_vectors_stale(ts)
                embedding_space_id = space.id

            if existing is None:
                row = ModelConfigModel(
                    id=new_id(),
                    user_id=actor.user_id,
                    slot=slot,
                    source=req.source,
                    base_url=effective_base_url if req.source == "user" else None,
                    model_name=effective_model_name if req.source == "user" else None,
                    api_key_ciphertext=ciphertext,
                    api_key_hint=key_hint,
                    extra_params_json=dict(req.extra_params),
                    embedding_space_id=embedding_space_id,
                    is_enabled=req.is_enabled,
                    last_test_at=None,
                    last_test_ok=None,
                    revision=1,
                    updated_at=now,
                )
                self._repo.save_model_config(ts, row)
            else:
                existing.source = req.source
                existing.base_url = effective_base_url if req.source == "user" else None
                existing.model_name = effective_model_name if req.source == "user" else None
                existing.api_key_ciphertext = ciphertext
                existing.api_key_hint = key_hint
                existing.extra_params_json = dict(req.extra_params)
                existing.embedding_space_id = embedding_space_id
                existing.is_enabled = req.is_enabled
                existing.revision += 1
                existing.updated_at = now
                ts.raw.flush()
                row = existing

            dto = self._to_model_config_dto(slot, row)

        return ModelConfigUpsertResponse(config=dto, stale_embedding_docs=stale_docs)

    def resolve_credentials(self, actor: Actor, slot: ModelSlot) -> ResolvedModelCredentials:
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_model_config(ts, slot)
        if row is None or not row.is_enabled:
            raise DomainError(
                "MODEL_NOT_CONFIGURED",
                f"Model slot {slot!r} is not configured or disabled",
                status_code=400,
            )
        if row.source == "instance_template":
            template = self._settings.get_instance_template(slot)
            if template is None:
                raise DomainError(
                    "TEMPLATE_UNAVAILABLE",
                    f"Instance template for {slot!r} is no longer available",
                    status_code=400,
                )
            return ResolvedModelCredentials(
                slot=slot,
                source="instance_template",
                base_url=template.base_url,
                model_name=template.model_name,
                api_key=template.api_key,
                extra_params=dict(template.extra_params),
            )
        if not row.base_url or not row.model_name:
            raise DomainError("MODEL_NOT_CONFIGURED", f"Incomplete config for {slot!r}")
        plaintext_key = ""
        if row.api_key_ciphertext is not None:
            plaintext_key = self._vault().decrypt(
                user_id=str(actor.user_id), slot=slot, blob=row.api_key_ciphertext
            )
        return ResolvedModelCredentials(
            slot=slot,
            source="user",
            base_url=row.base_url,
            model_name=row.model_name,
            api_key=plaintext_key,
            extra_params=dict(row.extra_params_json or {}),
        )

    async def test_model_config(self, actor: Actor, slot: ModelSlot) -> ModelTestResponse:
        creds = self.resolve_credentials(actor, slot)
        validate_outbound_url(creds.base_url, allow_private=self._settings.outbound_allow_private)
        headers: dict[str, str] = {"Accept": "application/json"}
        if creds.api_key:
            headers["Authorization"] = f"Bearer {creds.api_key}"

        base = creds.base_url.rstrip("/")
        if slot in ("fast_llm", "reasoning_llm", "embedding", "reranker"):
            probe_url = f"{base}/models"
        else:
            probe_url = base

        started = time.perf_counter()
        ok = False
        detail = ""
        try:
            async with httpx.AsyncClient(
                timeout=10.0,
                transport=self._http_transport,
                follow_redirects=False,
            ) as client:
                resp = await client.get(probe_url, headers=headers)
            if 200 <= resp.status_code < 400:
                ok = True
                detail = f"HTTP {resp.status_code} OK"
            elif slot in _CLOUD_UPLOAD_SLOTS and resp.status_code in (404, 405):
                # Parser endpoints may reject GET while confirming reachability & TLS
                ok = True
                detail = f"Endpoint reachable (HTTP {resp.status_code})"
            else:
                detail = f"Upstream returned HTTP {resp.status_code}"
        except httpx.HTTPError as exc:
            detail = redact_sensitive_text(f"Connection failed: {type(exc).__name__}")

        latency_ms = int((time.perf_counter() - started) * 1000)
        tested_at = utc_now()
        with open_tenant_session(self._factory, actor) as ts:
            self._repo.update_model_test_result(ts, slot=slot, tested_at=tested_at, ok=ok)

        return ModelTestResponse(
            slot=slot,
            ok=ok,
            latency_ms=latency_ms,
            detail=detail,
            tested_at=tested_at,
        )

    def has_model_configured(self, actor: Actor, slot: ModelSlot) -> bool:
        try:
            self.resolve_credentials(actor, slot)
            return True
        except DomainError:
            return False

    def resolve_gateway_credentials(self, actor: Actor, slot: ModelSlot) -> GatewayCredentials:
        creds = self.resolve_credentials(actor, slot)
        return GatewayCredentials(
            slot=creds.slot,
            base_url=creds.base_url,
            model_name=creds.model_name,
            api_key=creds.api_key,
            extra_params=dict(creds.extra_params),
        )

    @staticmethod
    def compute_model_fingerprint(base_url: str, model_name: str) -> str:
        return _provider_fingerprint(base_url, model_name)

    def get_active_embedding_space(self, actor: Actor) -> EmbeddingSpaceInfo | None:
        with open_tenant_session(self._factory, actor) as ts:
            cfg = self._repo.get_model_config(ts, "embedding")
            if cfg is None or not cfg.is_enabled or cfg.embedding_space_id is None:
                return None
            space = self._repo.get_embedding_space_by_id(ts, cfg.embedding_space_id)
            if space is None:
                return None
            return EmbeddingSpaceInfo(
                id=space.id,
                provider_fingerprint=space.provider_fingerprint,
                model_name=space.model_name,
                dim=space.dim,
                is_normalized=space.is_normalized,
            )

    def ensure_embedding_space(
        self, actor: Actor, *, creds: ResolvedModelCredentials, observed_dim: int
    ) -> EmbeddingSpaceInfo:
        if observed_dim < 8 or observed_dim > 8192:
            raise DomainError("INVALID_DIM", f"Invalid embedding dimension {observed_dim}")
        fp = _provider_fingerprint(creds.base_url, creds.model_name)
        now = utc_now()
        with open_tenant_session(self._factory, actor) as ts:
            space = self._repo.get_embedding_space(ts, provider_fingerprint=fp, dim=observed_dim)
            if space is None:
                space = self._repo.create_embedding_space(
                    ts,
                    EmbeddingSpaceModel(
                        id=new_id(),
                        user_id=actor.user_id,
                        provider_fingerprint=fp,
                        model_name=creds.model_name,
                        dim=observed_dim,
                        is_normalized=True,
                        retired_at=None,
                        created_at=now,
                    ),
                )
            cfg = self._repo.get_model_config(ts, "embedding")
            if cfg is not None and cfg.embedding_space_id != space.id:
                self._repo.retire_other_embedding_spaces(ts, keep_id=space.id, now=now)
                cfg.embedding_space_id = space.id
                cfg.updated_at = now
                ts.raw.flush()
            return EmbeddingSpaceInfo(
                id=space.id,
                provider_fingerprint=space.provider_fingerprint,
                model_name=space.model_name,
                dim=space.dim,
                is_normalized=space.is_normalized,
            )

    def ensure_eval_actor(self, username: str = "eval") -> Actor:
        """Create or load the dedicated EXP-001 evaluation tenant account."""
        now = utc_now()
        with open_system_session(self._factory) as session:
            existing = self._repo.get_user_by_username(session, username)
            if existing is not None:
                role: Literal["admin", "user"] = "admin" if existing.role == "admin" else "user"
                return Actor(user_id=existing.id, role=role, session_epoch=existing.session_epoch)
            user_id = new_id()
            storage_dir = make_storage_dir_name(username, user_id)
            user = UserModel(
                id=user_id,
                username=username,
                password_hash=self._hasher.hash(secrets.token_urlsafe(24)),
                role="user",
                is_active=True,
                session_epoch=0,
                storage_dir_name=storage_dir,
                preferences_json={"schema_version": 1, "eval_account": True},
                created_at=now,
                updated_at=now,
            )
            self._repo.create_user(session, user)
            actor = Actor(user_id=user.id, role="user", session_epoch=0)
        self._storage.ensure_user_root(storage_dir)
        return actor
