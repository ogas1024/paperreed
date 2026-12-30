from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tarfile
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from sqlalchemy import Engine, text

from paperreed.core.storage import DomainError, new_id, utc_now

BACKUP_FORMAT_VERSION = "1.0"

# Ordered list of tables to back up (excludes auth_sessions, note_proposals, instance_state)
BACKUP_TABLES: tuple[str, ...] = (
    "users",
    "embedding_spaces",
    "model_configs",
    "documents",
    "import_items",
    "folders",
    "document_folders",
    "tags",
    "document_tags",
    "projects",
    "project_documents",
    "pdf_pages",
    "parse_revisions",
    "document_blocks",
    "chunk_sets",
    "chunks",
    "chunk_blocks",
    "chunk_embeddings",
    "document_embeddings",
    "anchors",
    "anchor_projections",
    "annotations",
    "ai_summaries",
    "translation_artifacts",
    "translated_blocks",
    "markdown_notes",
    "chat_sessions",
    "chat_turns",
    "turn_documents",
    "chat_messages",
    "message_anchors",
    "tool_events",
    "turn_evidence",
    "citations",
    "query_expansions",
    "background_tasks",
    "eval_snapshots",
    "eval_snapshot_members",
)


@dataclass(frozen=True, slots=True)
class BackupResult:
    output_path: str
    schema_revision: str
    table_counts: dict[str, int]
    file_count: int
    archive_bytes: int


@dataclass(frozen=True, slots=True)
class RestoreResult:
    schema_revision: str
    restored_tables: dict[str, int]
    restored_files: int
    blocked_tasks: int
    new_instance_id: str


def is_maintenance_read_only(engine: Engine) -> bool:
    """Check whether instance_state.maintenance is set to read_only."""
    try:
        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT value_json FROM instance_state WHERE key = 'maintenance'")
            ).fetchone()
            if row is None or not isinstance(row[0], dict):
                return False
            return cast(dict[str, Any], row[0]).get("mode") == "read_only"
    except Exception:
        return False


def set_maintenance_mode(engine: Engine, *, read_only: bool, reason: str = "backup") -> None:
    payload = json.dumps(
        {
            "mode": "read_only" if read_only else "normal",
            "reason": reason,
            "updated_at": utc_now().isoformat(),
        }
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO instance_state (key, value_json, updated_at) "
                "VALUES ('maintenance', CAST(:val AS jsonb), now()) "
                "ON CONFLICT (key) DO UPDATE SET value_json = EXCLUDED.value_json, "
                "updated_at = now()"
            ),
            {"val": payload},
        )


def wait_for_inflight_tasks(engine: Engine, *, timeout_sec: float = 30.0) -> bool:
    """Wait until no background_tasks are in 'running' state."""
    deadline = time.monotonic() + max(0.0, timeout_sec)
    while True:
        with engine.connect() as conn:
            cnt = conn.execute(
                text("SELECT count(*) FROM background_tasks WHERE status = 'running'")
            ).scalar_one()
        if int(cnt) == 0:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.25)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _compress_tar_zst(tar_path: Path, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    zstd_bin = shutil.which("zstd")
    if zstd_bin is not None:
        subprocess.run(
            [zstd_bin, "-q", "-f", "-o", str(out_path), str(tar_path)],
            check=True,
        )
        return
    try:
        import zstandard as zstd  # type: ignore[import-not-found]

        cctx = zstd.ZstdCompressor(level=3)
        with tar_path.open("rb") as src, out_path.open("wb") as dst:
            cctx.copy_stream(src, dst)
        return
    except ImportError as exc:
        raise DomainError(
            "ZSTD_UNAVAILABLE",
            "Neither 'zstd' CLI nor 'zstandard' Python package is installed.",
            status_code=500,
        ) from exc


def _decompress_tar_zst(in_path: Path, tar_path: Path) -> None:
    zstd_bin = shutil.which("zstd")
    if zstd_bin is not None:
        subprocess.run(
            [zstd_bin, "-q", "-d", "-f", "-o", str(tar_path), str(in_path)],
            check=True,
        )
        return
    try:
        import zstandard as zstd  # type: ignore[import-not-found]

        dctx = zstd.ZstdDecompressor()
        with in_path.open("rb") as src, tar_path.open("wb") as dst:
            dctx.copy_stream(src, dst)
        return
    except ImportError as exc:
        raise DomainError(
            "ZSTD_UNAVAILABLE",
            "Neither 'zstd' CLI nor 'zstandard' Python package is installed.",
            status_code=500,
        ) from exc


def _get_table_columns(conn: Any, table: str) -> list[str]:
    rows = conn.execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :tbl "
            "ORDER BY ordinal_position"
        ),
        {"tbl": table},
    ).fetchall()
    return [str(r[0]) for r in rows]


def _build_export_select(table: str, cols: list[str]) -> str:
    """Build sanitized SELECT query for COPY TO STDOUT."""
    if table == "model_configs":
        select_exprs: list[str] = []
        for col in cols:
            if col == "api_key_ciphertext":
                select_exprs.append("NULL::bytea AS api_key_ciphertext")
            elif col == "api_key_hint":
                select_exprs.append("NULL::text AS api_key_hint")
            elif col == "last_test_ok":
                select_exprs.append("NULL::boolean AS last_test_ok")
            elif col == "last_test_at":
                select_exprs.append("NULL::timestamptz AS last_test_at")
            else:
                select_exprs.append(f'"{col}"')
        return f'SELECT {", ".join(select_exprs)} FROM "model_configs"'

    col_list = ", ".join(f'"{c}"' for c in cols)
    if table == "chat_sessions":
        return f'SELECT {col_list} FROM "chat_sessions" WHERE is_ephemeral = false'
    if table == "chat_turns":
        return (
            f'SELECT {col_list} FROM "chat_turns" '
            "WHERE session_id IN (SELECT id FROM chat_sessions WHERE is_ephemeral = false)"
        )
    if table in ("turn_documents", "chat_messages", "tool_events", "turn_evidence", "citations"):
        return (
            f'SELECT {col_list} FROM "{table}" '
            "WHERE turn_id IN ("
            "SELECT t.id FROM chat_turns t "
            "JOIN chat_sessions s ON s.id = t.session_id "
            "WHERE s.is_ephemeral = false)"
        )
    if table == "message_anchors":
        return (
            f'SELECT {col_list} FROM "message_anchors" '
            "WHERE message_id IN ("
            "SELECT m.id FROM chat_messages m "
            "JOIN chat_turns t ON t.id = m.turn_id "
            "JOIN chat_sessions s ON s.id = t.session_id "
            "WHERE s.is_ephemeral = false)"
        )
    return f'SELECT {col_list} FROM "{table}"'


def _should_skip_user_file(rel: Path) -> bool:
    """Skip page render caches and temporary exports per Architecture §8."""
    parts = rel.parts
    # users/<user_dir>/exports/...
    if len(parts) >= 2 and parts[1] == "exports":
        return True
    # users/<user_dir>/papers/<slug>/assets/<rev>/pages/...
    return "assets" in parts and "pages" in parts


def create_backup(
    *,
    admin_engine: Engine,
    data_dir: Path,
    output_path: Path,
    timeout_sec: float = 30.0,
) -> BackupResult:
    """Create a consistent, secret-scrubbed .tar.zst backup archive (OPS-002 / V13)."""
    set_maintenance_mode(admin_engine, read_only=True, reason="backup")
    try:
        if not wait_for_inflight_tasks(admin_engine, timeout_sec=timeout_sec):
            raise DomainError(
                "BACKUP_TIMEOUT",
                "Timed out waiting for in-flight background tasks to reach checkpoint.",
                status_code=503,
                retryable=True,
            )

        with tempfile.TemporaryDirectory(prefix="paperreed-backup-") as tmp:
            stage = Path(tmp) / "bundle"
            db_dir = stage / "db"
            files_dir = stage / "data" / "users"
            db_dir.mkdir(parents=True, exist_ok=True)
            files_dir.mkdir(parents=True, exist_ok=True)

            with admin_engine.connect() as conn:
                rev_row = conn.execute(text("SELECT version_num FROM alembic_version")).fetchone()
                schema_rev = str(rev_row[0]) if rev_row else "unknown"

                table_counts: dict[str, int] = {}
                table_columns: dict[str, list[str]] = {}
                raw_conn = conn.connection.driver_connection
                assert raw_conn is not None

                for tbl in BACKUP_TABLES:
                    cols = _get_table_columns(conn, tbl)
                    if not cols:
                        continue
                    table_columns[tbl] = cols
                    select_sql = _build_export_select(tbl, cols)
                    copy_file = db_dir / f"{tbl}.copy"
                    row_count = 0
                    with (
                        raw_conn.cursor() as cur,
                        cur.copy(f"COPY ({select_sql}) TO STDOUT (FORMAT TEXT)") as copy,
                        copy_file.open("wb") as out_f,
                    ):
                        for chunk in copy:
                            data_bytes = bytes(chunk)
                            out_f.write(data_bytes)
                            row_count += data_bytes.count(b"\n")
                    table_counts[tbl] = row_count

            # Copy /data/users excluding caches & temporary exports
            src_users = data_dir / "users"
            copied_files = 0
            if src_users.is_dir():
                for src_path in sorted(src_users.rglob("*")):
                    if not src_path.is_file():
                        continue
                    rel = src_path.relative_to(src_users)
                    if _should_skip_user_file(rel):
                        continue
                    dst_path = files_dir / rel
                    dst_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_path, dst_path)
                    copied_files += 1

            # Build SHA-256 manifest for all staged files
            file_hashes: dict[str, str] = {}
            for p in sorted(stage.rglob("*")):
                if p.is_file():
                    rel_str = p.relative_to(stage).as_posix()
                    file_hashes[rel_str] = _sha256_file(p)

            manifest = {
                "format_version": BACKUP_FORMAT_VERSION,
                "created_at": utc_now().isoformat(),
                "schema_revision": schema_rev,
                "table_counts": table_counts,
                "table_columns": table_columns,
                "file_count": copied_files,
                "sha256": file_hashes,
            }
            (stage / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )

            tar_path = Path(tmp) / "backup.tar"
            with tarfile.open(tar_path, "w") as tf:
                tf.add(stage, arcname=".")
            _compress_tar_zst(tar_path, output_path)

            return BackupResult(
                output_path=str(output_path),
                schema_revision=schema_rev,
                table_counts=table_counts,
                file_count=copied_files,
                archive_bytes=output_path.stat().st_size,
            )
    finally:
        set_maintenance_mode(admin_engine, read_only=False, reason="backup_complete")


def restore_backup(
    *,
    admin_engine: Engine,
    data_dir: Path,
    input_path: Path,
    require_empty: bool = True,
) -> RestoreResult:
    """Restore a .tar.zst backup into an empty isolated database and data directory."""
    if not input_path.is_file():
        raise DomainError("BACKUP_NOT_FOUND", f"Backup file not found: {input_path}", 404)

    users_dir = data_dir / "users"
    if require_empty:
        with admin_engine.connect() as conn:
            user_cnt = int(conn.execute(text("SELECT count(*) FROM users")).scalar_one())
        if user_cnt > 0:
            raise DomainError(
                "TARGET_NOT_EMPTY",
                f"Target database already contains {user_cnt} user(s); refusing restore.",
                409,
            )
        if users_dir.exists() and any(users_dir.iterdir()):
            raise DomainError(
                "TARGET_NOT_EMPTY",
                f"Target data directory {users_dir} is not empty; refusing restore.",
                409,
            )

    with tempfile.TemporaryDirectory(prefix="paperreed-restore-") as tmp:
        tar_path = Path(tmp) / "backup.tar"
        extract_dir = Path(tmp) / "extracted"
        extract_dir.mkdir(parents=True, exist_ok=True)
        _decompress_tar_zst(input_path, tar_path)

        with tarfile.open(tar_path, "r") as tf:
            for member in tf.getmembers():
                # Prevent path traversal
                member_path = (extract_dir / member.name).resolve()
                if extract_dir.resolve() not in (member_path, *member_path.parents):
                    raise DomainError("INVALID_ARCHIVE", "Path traversal detected in backup", 400)
            tf.extractall(extract_dir, filter="data")

        manifest_path = extract_dir / "manifest.json"
        if not manifest_path.is_file():
            raise DomainError("INVALID_ARCHIVE", "Backup archive missing manifest.json", 400)
        manifest = cast(dict[str, Any], json.loads(manifest_path.read_text(encoding="utf-8")))

        # Verify schema revision
        with admin_engine.connect() as conn:
            rev_row = conn.execute(text("SELECT version_num FROM alembic_version")).fetchone()
            target_rev = str(rev_row[0]) if rev_row else "unknown"
        backup_rev = str(manifest.get("schema_revision", ""))
        if backup_rev != target_rev:
            raise DomainError(
                "SCHEMA_MISMATCH",
                f"Backup schema {backup_rev} does not match target DB {target_rev}.",
                409,
            )

        # Verify SHA-256 of every archived file
        expected_hashes = cast(dict[str, str], manifest.get("sha256", {}))
        for rel_str, expected_sha in expected_hashes.items():
            file_path = (extract_dir / rel_str).resolve()
            if not file_path.is_file():
                raise DomainError("CHECKSUM_FAILED", f"Missing file in archive: {rel_str}", 400)
            actual_sha = _sha256_file(file_path)
            if actual_sha != expected_sha:
                raise DomainError("CHECKSUM_FAILED", f"SHA-256 mismatch for {rel_str}", 400)

        table_columns = cast(dict[str, list[str]], manifest.get("table_columns", {}))
        restored_tables: dict[str, int] = {}

        with admin_engine.begin() as conn:
            raw_conn = conn.connection.driver_connection
            assert raw_conn is not None
            conn.execute(text("SET LOCAL session_replication_role = 'replica'"))

            for tbl in BACKUP_TABLES:
                copy_file = extract_dir / "db" / f"{tbl}.copy"
                cols = table_columns.get(tbl)
                if not copy_file.is_file() or not cols:
                    continue
                col_list = ", ".join(f'"{c}"' for c in cols)
                raw_bytes = copy_file.read_bytes()
                if raw_bytes:
                    with (
                        raw_conn.cursor() as cur,
                        cur.copy(f'COPY "{tbl}" ({col_list}) FROM STDIN (FORMAT TEXT)') as copy,
                    ):
                        copy.write(raw_bytes)
                restored_tables[tbl] = raw_bytes.count(b"\n")

            conn.execute(text("SET LOCAL session_replication_role = 'origin'"))

            # Mark all incomplete background tasks as blocked pending manual confirmation (§8)
            blocked_res = conn.execute(
                text(
                    "UPDATE background_tasks "
                    "SET status = 'blocked', "
                    "    error_code = 'RESTORE_CONFIRM_REQUIRED', "
                    "    error_safe_msg = 'Paused after restore; please retry manually', "
                    "    worker_id = NULL, "
                    "    lease_until = NULL "
                    "WHERE status IN ('queued', 'running', 'retry_wait')"
                )
            )
            blocked_tasks = int(blocked_res.rowcount or 0)

            # Rotate instance identity & ensure normal mode
            new_inst_id = str(new_id())
            conn.execute(
                text(
                    "INSERT INTO instance_state (key, value_json, updated_at) "
                    "VALUES ('instance_id', CAST(:val AS jsonb), now()) "
                    "ON CONFLICT (key) DO UPDATE SET value_json = EXCLUDED.value_json, "
                    "updated_at = now()"
                ),
                {
                    "val": json.dumps(
                        {"instance_id": new_inst_id, "restored_at": utc_now().isoformat()}
                    )
                },
            )
            conn.execute(
                text(
                    "INSERT INTO instance_state (key, value_json, updated_at) "
                    "VALUES ('maintenance', CAST(:val AS jsonb), now()) "
                    "ON CONFLICT (key) DO UPDATE SET value_json = EXCLUDED.value_json, "
                    "updated_at = now()"
                ),
                {"val": json.dumps({"mode": "normal", "reason": "restored"})},
            )

        # Restore /data/users files
        src_users = extract_dir / "data" / "users"
        restored_files = 0
        if src_users.is_dir():
            users_dir.mkdir(parents=True, exist_ok=True)
            for src_path in sorted(src_users.rglob("*")):
                if not src_path.is_file():
                    continue
                rel = src_path.relative_to(src_users)
                dst_path = users_dir / rel
                dst_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_path, dst_path)
                restored_files += 1

        return RestoreResult(
            schema_revision=backup_rev,
            restored_tables=restored_tables,
            restored_files=restored_files,
            blocked_tasks=blocked_tasks,
            new_instance_id=new_inst_id,
        )
