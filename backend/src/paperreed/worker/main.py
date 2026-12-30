from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import socket
import time
from types import FrameType
from typing import Literal, cast
from uuid import UUID

from paperreed.api.container import ServiceContainer, build_container
from paperreed.core.config import get_settings
from paperreed.core.db import Actor
from paperreed.core.logging import configure_logging
from paperreed.core.storage import DomainError
from paperreed.modules.parsing.schemas import ParserChannel
from paperreed.modules.tasks.schemas import ClaimedTaskRef, TaskKind

logger = logging.getLogger("paperreed.worker")
_running = True

CPU_KINDS: list[TaskKind] = ["parse_l0", "build_chunks", "publish_revision"]
IO_KINDS: list[TaskKind] = [
    "arxiv_fetch",
    "parse_l1",
    "embed_chunks",
    "generate_summary",
    "generate_brief",
    "translate_full",
]
LEASE_RENEW_INTERVAL_SEC = 20.0
RECOVER_INTERVAL_SEC = 60.0


def _handle_stop(_signum: int, _frame: FrameType | None) -> None:
    global _running
    _running = False


class WorkerRunner:
    """PostgreSQL FOR UPDATE SKIP LOCKED task worker with lease renewal and fence checks."""

    def __init__(self, container: ServiceContainer, *, worker_id: str | None = None) -> None:
        self._container = container
        self._worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}"

    async def execute_claimed(self, ref: ClaimedTaskRef) -> None:
        actor = self._container.identity.build_actor_for_worker(ref.user_id)
        if actor is None:
            logger.warning(
                "Skipping task %s for inactive/missing user %s", ref.task_id, ref.user_id
            )
            return

        if not self._container.tasks.enforce_user_concurrency(actor, ref):
            logger.info("Deferred task %s due to per-user concurrency cap", ref.task_id)
            return

        task = self._container.tasks.get_task(actor, ref.task_id)
        renew_stop = asyncio.Event()
        renew_task = asyncio.create_task(self._lease_heartbeat(actor, ref, renew_stop))
        try:
            await self._dispatch(actor, task.kind, task.doc_id, task.target, ref)
        except DomainError as exc:
            logger.warning(
                "Task %s (%s) failed with DomainError %s", ref.task_id, task.kind, exc.code
            )
            self._container.tasks.fail_task(
                actor,
                task_id=ref.task_id,
                fence=ref.fence,
                error_code=exc.code,
                error_safe_msg=exc.message,
                retryable=exc.retryable,
            )
        except Exception as exc:
            logger.exception("Task %s (%s) crashed unexpectedly", ref.task_id, task.kind)
            self._container.tasks.fail_task(
                actor,
                task_id=ref.task_id,
                fence=ref.fence,
                error_code="INTERNAL_ERROR",
                error_safe_msg=f"Unexpected worker error: {type(exc).__name__}",
                retryable=True,
            )
        finally:
            renew_stop.set()
            renew_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await renew_task

    async def _lease_heartbeat(
        self, actor: Actor, ref: ClaimedTaskRef, stop_event: asyncio.Event
    ) -> None:
        while not stop_event.is_set():
            await asyncio.sleep(LEASE_RENEW_INTERVAL_SEC)
            if stop_event.is_set():
                break
            ok = self._container.tasks.renew_lease(actor, task_id=ref.task_id, fence=ref.fence)
            if not ok:
                break

    async def _dispatch(
        self,
        actor: Actor,
        kind: TaskKind,
        doc_id: UUID | None,
        target: dict[str, object],
        ref: ClaimedTaskRef,
    ) -> None:
        if kind == "parse_l0":
            if doc_id is None:
                raise DomainError("INVALID_TASK", "parse_l0 missing doc_id")
            await asyncio.to_thread(
                self._container.parsing.execute_parse_l0,
                actor,
                doc_id=doc_id,
                task_id=ref.task_id,
                fence=ref.fence,
            )
            return

        if kind == "parse_l1":
            raw_channel = target.get("channel")
            raw_req = target.get("requested_by", "auto")
            if doc_id is None or raw_channel not in ("l1_mineru_vlm", "l1_paddle_vl"):
                raise DomainError("INVALID_TASK", "parse_l1 missing doc_id or valid channel")
            req_by: Literal["auto", "user", "failover", "eval"]
            if raw_req == "user":
                req_by = "user"
            elif raw_req == "failover":
                req_by = "failover"
            elif raw_req == "eval":
                req_by = "eval"
            else:
                req_by = "auto"
            await self._container.parsing.execute_parse_l1(
                actor,
                doc_id=doc_id,
                channel=cast(ParserChannel, raw_channel),
                requested_by=req_by,
                task_id=ref.task_id,
                fence=ref.fence,
            )
            return

        if kind == "build_chunks":
            raw_rev = target.get("revision_id")
            if doc_id is None or not isinstance(raw_rev, str):
                raise DomainError("INVALID_TASK", "build_chunks missing doc_id or revision_id")
            await asyncio.to_thread(
                self._container.indexing.execute_build_chunks,
                actor,
                doc_id=doc_id,
                revision_id=UUID(raw_rev),
                is_online=bool(target.get("is_online", True)),
                auto_publish=bool(target.get("auto_publish", True)),
                wait_for_embed=bool(target.get("wait_for_embed", False)),
                task_id=ref.task_id,
                fence=ref.fence,
            )
            return

        if kind == "embed_chunks":
            raw_cs = target.get("chunk_set_id")
            raw_rev = target.get("revision_id")
            if doc_id is None or not isinstance(raw_cs, str):
                raise DomainError("INVALID_TASK", "embed_chunks missing doc_id or chunk_set_id")
            await self._container.indexing.execute_embed_chunks(
                actor,
                doc_id=doc_id,
                chunk_set_id=UUID(raw_cs),
                revision_id=UUID(raw_rev) if isinstance(raw_rev, str) else None,
                publish_after=bool(target.get("publish_after", False)),
                task_id=ref.task_id,
                fence=ref.fence,
            )
            return

        if kind == "publish_revision":
            raw_rev = target.get("revision_id")
            if doc_id is None or not isinstance(raw_rev, str):
                raise DomainError("INVALID_TASK", "publish_revision missing doc_id or revision_id")
            raw_vs = target.get("vector_status")
            await asyncio.to_thread(
                self._container.parsing.execute_publish_revision,
                actor,
                doc_id=doc_id,
                revision_id=UUID(raw_rev),
                task_id=ref.task_id,
                fence=ref.fence,
                bm25_ready=bool(target.get("bm25_ready", True)),
                vector_status=raw_vs if isinstance(raw_vs, str) else None,
            )
            return

        if kind == "arxiv_fetch":
            if doc_id is None:
                raise DomainError("INVALID_TASK", "arxiv_fetch missing doc_id")
            await self._container.ingestion.execute_arxiv_fetch(
                actor,
                doc_id=doc_id,
                task_id=ref.task_id,
                fence=ref.fence,
            )
            return

        if kind == "generate_summary":
            if doc_id is None:
                raise DomainError("INVALID_TASK", "generate_summary missing doc_id")
            raw_sections = target.get("sections")
            sections_list = (
                [str(s) for s in cast(list[object], raw_sections)]
                if isinstance(raw_sections, list)
                else None
            )
            raw_base_rev = target.get("base_revision", 0)
            base_rev = int(raw_base_rev) if isinstance(raw_base_rev, (int, float, str)) else 0
            await self._container.summary.execute_generate_summary(
                actor,
                doc_id=doc_id,
                task_id=ref.task_id,
                fence=ref.fence,
                base_revision=base_rev,
                sections=sections_list,
                force_overwrite=bool(target.get("force_overwrite", False)),
            )
            return

        if kind == "generate_brief":
            if doc_id is None:
                raise DomainError("INVALID_TASK", "generate_brief missing doc_id")
            await self._container.summary.execute_generate_brief(
                actor,
                doc_id=doc_id,
                task_id=ref.task_id,
                fence=ref.fence,
            )
            return

        if kind == "translate_full":
            raw_art = target.get("artifact_id")
            raw_rev = target.get("revision_id")
            if doc_id is None or not isinstance(raw_art, str) or not isinstance(raw_rev, str):
                raise DomainError(
                    "INVALID_TASK", "translate_full missing doc_id, artifact_id, or revision_id"
                )
            await self._container.translation.execute_translate_full(
                actor,
                doc_id=doc_id,
                artifact_id=UUID(raw_art),
                revision_id=UUID(raw_rev),
                task_id=ref.task_id,
                fence=ref.fence,
            )
            return

        raise DomainError(
            "UNSUPPORTED_TASK_KIND",
            f"Task kind {kind!r} is not handled by Slice 1 worker",
            retryable=False,
        )

    async def run_once(self, *, kinds: list[TaskKind] | None = None, limit: int = 4) -> int:
        if self._container.is_maintenance_read_only():
            return 0
        target_kinds = kinds or [*CPU_KINDS, *IO_KINDS]
        claimed = self._container.tasks.claim_batch(
            worker_id=self._worker_id,
            kinds=target_kinds,
            limit=limit,
        )
        if not claimed:
            return 0
        for ref in claimed:
            await self.execute_claimed(ref)
        return len(claimed)

    async def drain(self, *, max_rounds: int = 50) -> int:
        """Process queued tasks sequentially until empty (for deterministic tests)."""
        total = 0
        for _ in range(max_rounds):
            count = await self.run_once(limit=1)
            if count == 0:
                break
            total += count
        return total

    async def run_forever(self) -> None:
        logger.info("Worker %s started (CPU=%s, IO=%s)", self._worker_id, CPU_KINDS, IO_KINDS)
        last_recover = 0.0
        while _running:
            now = time.monotonic()
            if now - last_recover >= RECOVER_INTERVAL_SEC:
                try:
                    recovered = self._container.tasks.recover_expired_leases()
                    if recovered:
                        logger.info("Recovered %d expired task lease(s)", recovered)
                except Exception:
                    logger.exception("Error recovering expired leases")
                last_recover = now

            did_work = 0
            did_work += await self.run_once(kinds=CPU_KINDS, limit=1)
            did_work += await self.run_once(kinds=IO_KINDS, limit=4)
            if did_work == 0:
                await asyncio.sleep(1.0)
        logger.info("Worker %s stopped cleanly.", self._worker_id)


def run() -> None:
    configure_logging()
    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)
    container = build_container(get_settings())
    try:
        runner = WorkerRunner(container)
        asyncio.run(runner.run_forever())
    finally:
        container.dispose()


if __name__ == "__main__":
    run()
