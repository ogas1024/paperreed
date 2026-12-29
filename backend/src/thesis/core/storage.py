from __future__ import annotations

import hashlib
import os
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from uuid6 import uuid7


def new_id() -> UUID:
    return uuid7()


def utc_now() -> datetime:
    return datetime.now(UTC)


class DomainError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class StagedPdf:
    temp_path: Path
    sha256: bytes
    size_bytes: int


class TenantStorage:
    """Single gateway for all tenant filesystem access (rejects traversal & symlinks)."""

    def __init__(self, data_root: Path) -> None:
        self._root = data_root.resolve()

    def user_root(self, storage_dir_name: str) -> Path:
        if "/" in storage_dir_name or "\\" in storage_dir_name or ".." in storage_dir_name:
            raise DomainError("INVALID_PATH", "Invalid storage directory name", status_code=400)
        return (self._root / "users" / storage_dir_name).resolve()

    def ensure_user_root(self, storage_dir_name: str) -> Path:
        root = self.user_root(storage_dir_name)
        root.mkdir(parents=True, exist_ok=True)
        return root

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

    def atomic_write_bytes(self, storage_dir_name: str, rel_path: str, data: bytes) -> Path:
        target = self.resolve_safe_path(storage_dir_name, rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.parent / f".{target.name}.{new_id()}.tmp"
        try:
            with tmp.open("wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, target)
            return target
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

    def stage_pdf_stream(
        self,
        storage_dir_name: str,
        chunks: Iterable[bytes],
        *,
        max_bytes: int,
    ) -> StagedPdf:
        """Stream bytes to same-volume temp file, compute SHA-256, verify %PDF- header."""
        tmp_dir = self.resolve_safe_path(storage_dir_name, ".staging")
        tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = tmp_dir / f"upload-{new_id()}.pdf.tmp"
        hasher = hashlib.sha256()
        total = 0
        header_buf = bytearray()
        try:
            with tmp_path.open("wb") as fh:
                for chunk in chunks:
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        raise DomainError(
                            "FILE_TOO_LARGE",
                            f"File exceeds size limit ({max_bytes} bytes)",
                            status_code=413,
                        )
                    if len(header_buf) < 8:
                        header_buf.extend(chunk[: 8 - len(header_buf)])
                    hasher.update(chunk)
                    fh.write(chunk)
                fh.flush()
                os.fsync(fh.fileno())
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

        if total == 0 or not bytes(header_buf).startswith(b"%PDF-"):
            tmp_path.unlink(missing_ok=True)
            raise DomainError(
                "INVALID_PDF",
                "File does not have a valid %PDF- header",
                status_code=400,
            )

        return StagedPdf(temp_path=tmp_path, sha256=hasher.digest(), size_bytes=total)

    def commit_staged_file(
        self,
        temp_path: Path,
        storage_dir_name: str,
        target_rel_path: str,
    ) -> Path:
        target = self.resolve_safe_path(storage_dir_name, target_rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(temp_path, target)
        return target
