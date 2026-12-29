from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from uuid6 import uuid7


def new_id() -> UUID:
    return uuid7()


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class DomainError(Exception):
    code: str
    message: str
    status_code: int = 400
    retryable: bool = False


class TenantStorage:
    """Single gateway for all tenant filesystem access (rejects traversal & symlinks)."""

    def __init__(self, data_root: Path) -> None:
        self._root = data_root.resolve()

    def user_root(self, storage_dir_name: str) -> Path:
        if "/" in storage_dir_name or "\\" in storage_dir_name or ".." in storage_dir_name:
            raise DomainError("INVALID_PATH", "Invalid storage directory name", status_code=400)
        return (self._root / "users" / storage_dir_name).resolve()

    def resolve_safe_path(self, storage_dir_name: str, rel_path: str) -> Path:
        base = self.user_root(storage_dir_name)
        candidate = base / rel_path
        current = base
        for part in Path(rel_path).parts:
            if part in ("", ".", ".."):
                raise DomainError("INVALID_PATH", "Path traversal rejected", status_code=400)
            current = current / part
            if current.is_symlink():
                raise DomainError("INVALID_PATH", "Symlinks are forbidden", status_code=400)
        resolved = candidate.resolve()
        if not resolved.is_relative_to(base):
            raise DomainError("INVALID_PATH", "Path escapes tenant root", status_code=400)
        return resolved
