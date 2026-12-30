from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol
from uuid import UUID

from paperreed.core.db import Actor
from paperreed.core.events import (
    CitationsVerifiedEvent,
    CitationsVerifiedPayload,
    EvidenceAddedEvent,
    EvidenceAddedPayload,
    MessageReplaceEvent,
    MessageReplacePayload,
    ScopeSnapshotEvent,
    ScopeSnapshotPayload,
    TextDeltaEvent,
    TextDeltaPayload,
    ToolCallFinishedEvent,
    ToolCallFinishedPayload,
    ToolCallStartedEvent,
    ToolCallStartedPayload,
    TurnEvent,
    TurnTerminalEvent,
    TurnTerminalPayload,
)
from paperreed.core.model_gateway import GatewayCredentials, ModelGatewayProtocol
from paperreed.core.storage import DomainError
from paperreed.modules.chat.evidence import (
    CitationValidationResult,
    EvidenceRegistry,
    enforce_first_sentence_honesty,
    validate_citations,
)
from paperreed.modules.chat.prompt_assembler import (
    STANDARD_INSUFFICIENT_PREFIX,
    PromptAssembler,
)
from paperreed.modules.chat.schemas import EvidenceItem, TurnExecutionContext
from paperreed.modules.identity.service import IdentityService
from paperreed.modules.indexing.chunker import count_tokens
from paperreed.modules.retrieval.schemas import QueryPlan, RetrievalModeActual, RetrievalResult
from paperreed.modules.retrieval.service import RetrievalService

EventCallback = Callable[[TurnEvent], Awaitable[None]]


@dataclass(slots=True)
class ToolCallRecord:
    seq: int
    tool_name: str
    args: dict[str, Any]
    result_digest: dict[str, Any]
    source_doc_ids: list[UUID]
    status: Literal["ok", "denied", "error"]
    duration_ms: int


@dataclass(slots=True)
class FixedRagAnswerResult:
    status: Literal["completed", "stopped", "failed"]
    answer_md: str
    model_used: str | None
    retrieval_mode_actual: RetrievalModeActual
    retrieval: RetrievalResult | None
    evidence: list[EvidenceItem]
    validation: CitationValidationResult
    tool_calls: list[ToolCallRecord]
    honesty_flags: dict[str, Any] = field(default_factory=dict[str, Any])
    usage: dict[str, Any] = field(default_factory=dict[str, Any])
    raw_model_response: dict[str, Any] = field(default_factory=dict[str, Any])
    error_code: str | None = None
    error_message: str | None = None


class _AgentRunnerProtocol(Protocol):
    async def run_agent(
        self,
        actor: Actor,
        *,
        turn_id: UUID,
        session_id: UUID,
        scope_type: Literal["document", "project", "library"],
        session_doc_id: UUID | None,
        session_project_id: UUID | None,
        scope: Any,
        question: str,
        model_slot: Literal["fast_llm", "reasoning_llm"],
        retrieval_method: Literal["bm25", "vector", "hybrid"] = "hybrid",
        allow_degrade: bool = True,
        recommend_grant: bool = False,
        history: tuple[Any, ...] = (),
        selected_anchor_quotes: tuple[tuple[UUID, str], ...] = (),
        viewport_json: dict[str, Any] | None = None,
        on_event: EventCallback | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> Any: ...


class AnswerService:
    """Shared Fixed-RAG & Agent kernel for ChatService and EXP-001 CLI (I10)."""

    def __init__(
        self,
        *,
        identity_service: IdentityService,
        retrieval_service: RetrievalService,
        model_gateway: ModelGatewayProtocol,
        prompt_assembler: PromptAssembler | None = None,
        agent_service: _AgentRunnerProtocol | None = None,
    ) -> None:
        self._identity = identity_service
        self._retrieval = retrieval_service
        self._gateway = model_gateway
        self._assembler = prompt_assembler or PromptAssembler()
        self._agent = agent_service

    def set_agent_service(self, agent_service: _AgentRunnerProtocol) -> None:
        self._agent = agent_service

    async def run(
        self,
        actor: Actor,
        ctx: TurnExecutionContext,
        *,
        mode: Literal["fixed_rag", "agent"] = "fixed_rag",
        on_event: EventCallback | None = None,
        cancel_event: asyncio.Event | None = None,
        purpose: Literal["chat_answer", "eval_answer"] = "chat_answer",
        stream: bool = True,
    ) -> FixedRagAnswerResult:
        if mode == "agent" and self._agent is not None:
            agent_res = await self._agent.run_agent(
                actor,
                turn_id=ctx.turn_id,
                session_id=ctx.session_id,
                scope_type=ctx.scope_type,
                session_doc_id=ctx.session_doc_id,
                session_project_id=ctx.session_project_id,
                scope=ctx.scope,
                question=ctx.question,
                model_slot=ctx.model_slot,
                retrieval_method=ctx.retrieval_method,
                allow_degrade=ctx.allow_degrade,
                recommend_grant=ctx.recommend_grant,
                history=ctx.history,
                selected_anchor_quotes=ctx.selected_anchor_quotes,
                viewport_json=ctx.viewport_json,
                on_event=on_event,
                cancel_event=cancel_event,
            )
            return FixedRagAnswerResult(
                status=agent_res.status,
                answer_md=agent_res.answer_md,
                model_used=agent_res.model_used,
                retrieval_mode_actual=agent_res.retrieval_mode_actual,
                retrieval=None,
                evidence=list(agent_res.evidence),
                validation=agent_res.validation,
                tool_calls=[
                    ToolCallRecord(
                        seq=tc.seq,
                        tool_name=tc.tool_name,
                        args=tc.args,
                        result_digest=tc.result_digest,
                        source_doc_ids=tc.source_doc_ids,
                        status=tc.status,
                        duration_ms=tc.duration_ms,
                    )
                    for tc in agent_res.tool_calls
                ],
                honesty_flags=dict(agent_res.honesty_flags),
                usage=dict(agent_res.usage),
                raw_model_response=dict(agent_res.raw_model_response),
                error_code=agent_res.error_code,
                error_message=agent_res.error_message,
            )
        return await self.run_fixed_rag(
            actor,
            ctx,
            on_event=on_event,
            cancel_event=cancel_event,
            purpose=purpose,
            stream=stream,
        )

    def _resolve_llm(
        self, actor: Actor, preferred_slot: Literal["fast_llm", "reasoning_llm"]
    ) -> GatewayCredentials:
        fallback: Literal["fast_llm", "reasoning_llm"] = (
            "fast_llm" if preferred_slot == "reasoning_llm" else "reasoning_llm"
        )
        for slot in (preferred_slot, fallback):
            try:
                return self._identity.resolve_gateway_credentials(actor, slot)
            except DomainError:
                continue
        raise DomainError(
            "MODEL_NOT_CONFIGURED",
            "尚未配置可用的对话大模型，请先在模型设置中配置快档或强档 LLM。",
            status_code=400,
        )

    async def run_fixed_rag(
        self,
        actor: Actor,
        ctx: TurnExecutionContext,
        *,
        on_event: EventCallback | None = None,
        cancel_event: asyncio.Event | None = None,
        purpose: Literal["chat_answer", "eval_answer"] = "chat_answer",
        stream: bool = True,
    ) -> FixedRagAnswerResult:
        seq = 0

        async def emit(ev: TurnEvent) -> None:
            if on_event is not None:
                await on_event(ev)

        def next_seq() -> int:
            nonlocal seq
            seq += 1
            return seq

        t_turn_start = time.perf_counter()
        registry = EvidenceRegistry()
        tool_calls: list[ToolCallRecord] = []

        # 1. Resolve LLM credentials early so offline mode fails gracefully without 500
        try:
            llm_creds = self._resolve_llm(actor, ctx.model_slot)
        except DomainError as exc:
            await emit(
                TurnTerminalEvent(
                    turn_id=ctx.turn_id,
                    seq=next_seq(),
                    type="turn_failed",
                    payload=TurnTerminalPayload(status="failed", error_code=exc.code),
                )
            )
            return FixedRagAnswerResult(
                status="failed",
                answer_md="",
                model_used=None,
                retrieval_mode_actual="none",
                retrieval=None,
                evidence=[],
                validation=CitationValidationResult([], [], []),
                tool_calls=[],
                error_code=exc.code,
                error_message=exc.message,
            )

        planned_mode: RetrievalModeActual = (
            "bm25_only"
            if (ctx.retrieval_method == "bm25" or ctx.scope.missing_vector_doc_ids)
            else ("vector_only" if ctx.retrieval_method == "vector" else "hybrid")
        )

        # 2. Execute single search_passages call
        await emit(
            ToolCallStartedEvent(
                turn_id=ctx.turn_id,
                seq=next_seq(),
                payload=ToolCallStartedPayload(tool_name="search_passages"),
            )
        )
        t_search = time.perf_counter()
        plan = QueryPlan(
            query=ctx.question,
            method=ctx.retrieval_method,
            top_k=ctx.top_k,
            expansion=ctx.expansion,
            rerank=ctx.rerank,
            allow_degrade=ctx.allow_degrade,
        )
        try:
            retrieval = await self._retrieval.search(actor, scope=ctx.scope, plan=plan)
        except DomainError as exc:
            dur_ms = int((time.perf_counter() - t_search) * 1000)
            tool_calls.append(
                ToolCallRecord(
                    seq=1,
                    tool_name="search_passages",
                    args={
                        "query": ctx.question,
                        "method": ctx.retrieval_method,
                        "top_k": ctx.top_k,
                    },
                    result_digest={"error_code": exc.code},
                    source_doc_ids=[],
                    status="error",
                    duration_ms=dur_ms,
                )
            )
            await emit(
                ToolCallFinishedEvent(
                    turn_id=ctx.turn_id,
                    seq=next_seq(),
                    payload=ToolCallFinishedPayload(
                        tool_name="search_passages", status="error", duration_ms=dur_ms
                    ),
                )
            )
            await emit(
                TurnTerminalEvent(
                    turn_id=ctx.turn_id,
                    seq=next_seq(),
                    type="turn_failed",
                    payload=TurnTerminalPayload(status="failed", error_code=exc.code),
                )
            )
            return FixedRagAnswerResult(
                status="failed",
                answer_md="",
                model_used=llm_creds.model_name,
                retrieval_mode_actual="none",
                retrieval=None,
                evidence=[],
                validation=CitationValidationResult([], [], []),
                tool_calls=tool_calls,
                error_code=exc.code,
                error_message=exc.message,
            )

        search_dur_ms = int((time.perf_counter() - t_search) * 1000)

        # Emit scope snapshot with actual retrieval mode & degradation details
        await emit(
            ScopeSnapshotEvent(
                turn_id=ctx.turn_id,
                seq=next_seq(),
                payload=ScopeSnapshotPayload(
                    allowed_doc_ids=ctx.scope.allowed_doc_ids,
                    retrieval_mode_planned=planned_mode,
                    retrieval_mode_actual=retrieval.mode_actual,
                    missing_vector_doc_ids=list(retrieval.trace.missing_vector_doc_ids),
                    degradation_reason=retrieval.trace.degradation_reason,
                ),
            )
        )

        # Register top-K deduped paper blocks into EvidenceRegistry
        selected_blocks = retrieval.blocks[: ctx.top_k]
        source_doc_ids: list[UUID] = []
        hit_block_ids: list[str] = []
        for blk in selected_blocks:
            ev_item, is_new = registry.register_paper_block(blk, source_tool="search_passages")
            if is_new:
                if blk.doc_id not in source_doc_ids:
                    source_doc_ids.append(blk.doc_id)
                hit_block_ids.append(str(blk.block_id))
                await emit(
                    EvidenceAddedEvent(
                        turn_id=ctx.turn_id,
                        seq=next_seq(),
                        payload=EvidenceAddedPayload(
                            ref_number=ev_item.ref_number,
                            source_kind=ev_item.source_kind,
                            doc_id=ev_item.doc_id,
                            page_no=ev_item.page_no,
                            snippet=ev_item.snippet[:280],
                        ),
                    )
                )

        tool_calls.append(
            ToolCallRecord(
                seq=1,
                tool_name="search_passages",
                args={"query": ctx.question, "method": ctx.retrieval_method, "top_k": ctx.top_k},
                result_digest={
                    "mode_actual": retrieval.mode_actual,
                    "degradation_reason": retrieval.trace.degradation_reason,
                    "expanded_terms": retrieval.trace.expanded_terms,
                    "expansion_failed": retrieval.trace.expansion_failed,
                    "hit_block_ids": hit_block_ids,
                    "hit_count": len(registry.items),
                },
                source_doc_ids=source_doc_ids,
                status="ok",
                duration_ms=search_dur_ms,
            )
        )
        await emit(
            ToolCallFinishedEvent(
                turn_id=ctx.turn_id,
                seq=next_seq(),
                payload=ToolCallFinishedPayload(
                    tool_name="search_passages", status="ok", duration_ms=search_dur_ms
                ),
            )
        )

        # 3. Fixed-RAG pre-check: if zero paper evidence, emit standard honest response directly
        if not registry.paper_ref_numbers:
            honest_msg = STANDARD_INSUFFICIENT_PREFIX
            await emit(
                TextDeltaEvent(
                    turn_id=ctx.turn_id,
                    seq=next_seq(),
                    payload=TextDeltaPayload(delta=honest_msg),
                )
            )
            validation = CitationValidationResult(
                valid_refs=[], invalid_refs=[], valid_paper_refs=[]
            )
            await emit(
                CitationsVerifiedEvent(
                    turn_id=ctx.turn_id,
                    seq=next_seq(),
                    payload=CitationsVerifiedPayload(valid_refs=[], invalid_refs=[]),
                )
            )
            await emit(
                TurnTerminalEvent(
                    turn_id=ctx.turn_id,
                    seq=next_seq(),
                    type="turn_completed",
                    payload=TurnTerminalPayload(
                        status="completed", retrieval_mode_actual=retrieval.mode_actual
                    ),
                )
            )
            total_ms = int((time.perf_counter() - t_turn_start) * 1000)
            return FixedRagAnswerResult(
                status="completed",
                answer_md=honest_msg,
                model_used=llm_creds.model_name,
                retrieval_mode_actual=retrieval.mode_actual,
                retrieval=retrieval,
                evidence=[],
                validation=validation,
                tool_calls=tool_calls,
                honesty_flags={
                    "honesty_enforced": True,
                    "reason": "no_paper_evidence_precheck",
                    "invalid_citation_count": 0,
                },
                usage={
                    "ttft_ms": total_ms,
                    "total_ms": total_ms,
                    "context_tokens": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": count_tokens(honest_msg),
                },
            )

        # 4. Assemble prompt via PromptAssembler (sole LLM prompt constructor, I6)
        prompt = self._assembler.build_fixed_rag_prompt(
            question=ctx.question,
            allowed_doc_ids=frozenset(ctx.scope.allowed_doc_ids),
            history=ctx.history,
            evidence=registry.items,
            selected_anchor_quotes=ctx.selected_anchor_quotes,
            temperature=ctx.temperature,
            purpose=purpose,
        )
        context_tokens = sum(count_tokens(ev.snippet) for ev in registry.items)

        # 5. Invoke LLM (streaming for Web Chat, completion for eval/non-stream)
        t_llm = time.perf_counter()
        ttft_ms: int | None = None
        parts: list[str] = []
        stopped = False
        prompt_tokens = sum(count_tokens(m.content) for m in prompt.messages)
        completion_tokens = 0
        raw_model_resp: dict[str, Any] = {}
        model_used = llm_creds.model_name

        try:
            if stream:
                async for delta in self._gateway.chat_stream(llm_creds, prompt):
                    if cancel_event is not None and cancel_event.is_set():
                        stopped = True
                        break
                    if ttft_ms is None:
                        ttft_ms = int((time.perf_counter() - t_llm) * 1000)
                    parts.append(delta)
                    await emit(
                        TextDeltaEvent(
                            turn_id=ctx.turn_id,
                            seq=next_seq(),
                            payload=TextDeltaPayload(delta=delta),
                        )
                    )
                answer_md = "".join(parts)
                completion_tokens = count_tokens(answer_md)
                raw_model_resp = {"model": model_used, "content": answer_md, "streamed": True}
            else:
                comp = await self._gateway.chat_complete(llm_creds, prompt)
                ttft_ms = comp.ttft_ms
                answer_md = comp.content
                model_used = comp.model
                prompt_tokens = comp.prompt_tokens or prompt_tokens
                completion_tokens = comp.completion_tokens or count_tokens(answer_md)
                raw_model_resp = comp.raw_response
                if answer_md:
                    await emit(
                        TextDeltaEvent(
                            turn_id=ctx.turn_id,
                            seq=next_seq(),
                            payload=TextDeltaPayload(delta=answer_md),
                        )
                    )
        except DomainError as exc:
            await emit(
                TurnTerminalEvent(
                    turn_id=ctx.turn_id,
                    seq=next_seq(),
                    type="turn_failed",
                    payload=TurnTerminalPayload(
                        status="failed",
                        error_code=exc.code,
                        retrieval_mode_actual=retrieval.mode_actual,
                    ),
                )
            )
            return FixedRagAnswerResult(
                status="failed",
                answer_md="".join(parts),
                model_used=model_used,
                retrieval_mode_actual=retrieval.mode_actual,
                retrieval=retrieval,
                evidence=registry.items,
                validation=CitationValidationResult([], [], []),
                tool_calls=tool_calls,
                error_code=exc.code,
                error_message=exc.message,
            )

        # 6. Validate citations against current turn's ledger (I7)
        validation = validate_citations(answer_md, registry=registry)
        await emit(
            CitationsVerifiedEvent(
                turn_id=ctx.turn_id,
                seq=next_seq(),
                payload=CitationsVerifiedPayload(
                    valid_refs=validation.valid_refs,
                    invalid_refs=validation.invalid_refs,
                ),
            )
        )

        # 7. First-sentence honesty enforcement (§5.4)
        honesty_flags: dict[str, Any] = {
            "honesty_enforced": False,
            "reason": None,
            "invalid_citation_count": len(validation.invalid_refs),
        }
        final_md = answer_md
        if not stopped:
            h_res = enforce_first_sentence_honesty(
                answer_md, registry=registry, validation=validation
            )
            if h_res.enforced:
                final_md = h_res.final_content_md
                honesty_flags["honesty_enforced"] = True
                honesty_flags["reason"] = h_res.reason
                await emit(
                    MessageReplaceEvent(
                        turn_id=ctx.turn_id,
                        seq=next_seq(),
                        payload=MessageReplacePayload(
                            content_md=final_md,
                            reason=h_res.reason or "honesty_enforced",
                        ),
                    )
                )

        terminal_status: Literal["completed", "stopped"] = "stopped" if stopped else "completed"
        await emit(
            TurnTerminalEvent(
                turn_id=ctx.turn_id,
                seq=next_seq(),
                type="turn_stopped" if stopped else "turn_completed",
                payload=TurnTerminalPayload(
                    status=terminal_status,
                    retrieval_mode_actual=retrieval.mode_actual,
                ),
            )
        )
        total_ms = int((time.perf_counter() - t_turn_start) * 1000)
        return FixedRagAnswerResult(
            status=terminal_status,
            answer_md=final_md,
            model_used=model_used,
            retrieval_mode_actual=retrieval.mode_actual,
            retrieval=retrieval,
            evidence=registry.items,
            validation=validation,
            tool_calls=tool_calls,
            honesty_flags=honesty_flags,
            usage={
                "ttft_ms": ttft_ms if ttft_ms is not None else total_ms,
                "total_ms": total_ms,
                "context_tokens": context_tokens,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "bm25_latency_ms": retrieval.trace.bm25_latency_ms,
                "vector_latency_ms": retrieval.trace.vector_latency_ms,
                "bm25_cache_warm": retrieval.trace.bm25_cache_warm,
            },
            raw_model_response=raw_model_resp,
        )
