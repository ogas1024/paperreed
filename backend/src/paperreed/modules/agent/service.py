from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from paperreed.core.db import Actor
from paperreed.core.events import (
    CitationsVerifiedEvent,
    CitationsVerifiedPayload,
    EvidenceAddedEvent,
    MessageReplaceEvent,
    MessageReplacePayload,
    NoteProposalEvent,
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
from paperreed.core.model_gateway import (
    GatewayCredentials,
    ModelGatewayProtocol,
    ModelPromptMessage,
)
from paperreed.core.storage import DomainError
from paperreed.modules.agent.instructions import InstructionAssembler, InstructionContext
from paperreed.modules.agent.registry import ToolContext, ToolRegistry
from paperreed.modules.agent.tools import register_research_tools
from paperreed.modules.anchoring.service import AnchoringService
from paperreed.modules.chat.evidence import (
    CitationValidationResult,
    EvidenceRegistry,
    enforce_first_sentence_honesty,
    validate_citations,
)
from paperreed.modules.chat.prompt_assembler import PromptAssembler
from paperreed.modules.chat.schemas import EvidenceItem, HistoricalTurnRecord, WorkDepth
from paperreed.modules.identity.service import IdentityService
from paperreed.modules.library.service import LibraryService
from paperreed.modules.notes.service import NoteService, SummaryService
from paperreed.modules.parsing.service import ParsingService
from paperreed.modules.projects.service import ProjectService
from paperreed.modules.retrieval.schemas import EvidenceScope, RetrievalMethod, RetrievalModeActual
from paperreed.modules.retrieval.service import RetrievalService

EventCallback = Callable[[TurnEvent], Awaitable[None]]

MAX_AGENT_TOOL_CALLS = 8
MAX_AGENT_SECONDS = 90.0


@dataclass(slots=True)
class AgentToolCallRecord:
    seq: int
    tool_name: str
    args: dict[str, Any]
    result_digest: dict[str, Any]
    source_doc_ids: list[UUID]
    status: Literal["ok", "denied", "error"]
    duration_ms: int


@dataclass(slots=True)
class AgentRunResult:
    status: Literal["completed", "stopped", "failed"]
    answer_md: str
    model_used: str | None
    retrieval_mode_actual: RetrievalModeActual
    evidence: list[EvidenceItem]
    validation: CitationValidationResult
    tool_calls: list[AgentToolCallRecord]
    honesty_flags: dict[str, Any] = field(default_factory=dict[str, Any])
    usage: dict[str, Any] = field(default_factory=dict[str, Any])
    raw_model_response: dict[str, Any] = field(default_factory=dict[str, Any])
    error_code: str | None = None
    error_message: str | None = None


def should_use_agent_mode(
    *,
    work_depth: WorkDepth,
    scope_doc_count: int,
    question: str,
    recommend_grant: bool,
) -> bool:
    """Route work_depth: fast -> fixed_rag, deep -> agent, auto -> heuristic."""
    if work_depth == "fast":
        return False
    if work_depth == "deep":
        return True
    if recommend_grant or scope_doc_count > 1:
        return True
    q = question.lower()
    agent_cues = (
        "对比",
        "比较",
        "整理笔记",
        "写入笔记",
        "记到笔记",
        "推荐",
        "全文",
        "批注",
        "图表",
        "compare",
        "note",
        "recommend",
        "across",
    )
    return any(cue in q for cue in agent_cues)


class AgentService:
    """Bounded function-calling Agent Runtime with 10 research tools (AGT-001, §5.5)."""

    def __init__(
        self,
        *,
        identity_service: IdentityService,
        retrieval_service: RetrievalService,
        library_service: LibraryService,
        parsing_service: ParsingService,
        anchoring_service: AnchoringService,
        note_service: NoteService,
        summary_service: SummaryService,
        project_service: ProjectService,
        model_gateway: ModelGatewayProtocol,
        prompt_assembler: PromptAssembler | None = None,
        instruction_assembler: InstructionAssembler | None = None,
    ) -> None:
        self._identity = identity_service
        self._projects = project_service
        self._gateway = model_gateway
        self._assembler = prompt_assembler or PromptAssembler()
        self._instructions = instruction_assembler or InstructionAssembler()
        self._registry = ToolRegistry()
        register_research_tools(
            self._registry,
            retrieval_service=retrieval_service,
            library_service=library_service,
            parsing_service=parsing_service,
            anchoring_service=anchoring_service,
            note_service=note_service,
            summary_service=summary_service,
            project_service=project_service,
        )

    @property
    def registry(self) -> ToolRegistry:
        return self._registry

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

    async def run_agent(
        self,
        actor: Actor,
        *,
        turn_id: UUID,
        session_id: UUID,
        scope_type: Literal["document", "project", "library"],
        session_doc_id: UUID | None,
        session_project_id: UUID | None,
        scope: EvidenceScope,
        question: str,
        model_slot: Literal["fast_llm", "reasoning_llm"],
        retrieval_method: RetrievalMethod = "hybrid",
        allow_degrade: bool = True,
        recommend_grant: bool = False,
        history: tuple[HistoricalTurnRecord, ...] = (),
        selected_anchor_quotes: tuple[tuple[UUID, str], ...] = (),
        viewport_json: dict[str, Any] | None = None,
        on_event: EventCallback | None = None,
        cancel_event: asyncio.Event | None = None,
        max_tool_calls: int = MAX_AGENT_TOOL_CALLS,
    ) -> AgentRunResult:
        seq = 0

        async def emit(ev: TurnEvent) -> None:
            if on_event is not None:
                await on_event(ev)

        def next_seq() -> int:
            nonlocal seq
            seq += 1
            return seq

        t_start = time.perf_counter()
        registry = EvidenceRegistry()
        tool_calls: list[AgentToolCallRecord] = []

        try:
            llm_creds = self._resolve_llm(actor, model_slot)
        except DomainError as exc:
            await emit(
                TurnTerminalEvent(
                    turn_id=turn_id,
                    seq=next_seq(),
                    type="turn_failed",
                    payload=TurnTerminalPayload(status="failed", error_code=exc.code),
                )
            )
            return AgentRunResult(
                status="failed",
                answer_md="",
                model_used=None,
                retrieval_mode_actual="none",
                evidence=[],
                validation=CitationValidationResult([], [], []),
                tool_calls=[],
                error_code=exc.code,
                error_message=exc.message,
            )

        planned_mode: RetrievalModeActual = (
            "bm25_only"
            if (retrieval_method == "bm25" or scope.missing_vector_doc_ids)
            else ("vector_only" if retrieval_method == "vector" else "hybrid")
        )
        actual_mode: RetrievalModeActual = planned_mode

        await emit(
            ScopeSnapshotEvent(
                turn_id=turn_id,
                seq=next_seq(),
                payload=ScopeSnapshotPayload(
                    allowed_doc_ids=scope.allowed_doc_ids,
                    retrieval_mode_planned=planned_mode,
                    retrieval_mode_actual=planned_mode,
                    missing_vector_doc_ids=list(scope.missing_vector_doc_ids),
                    degradation_reason=None,
                ),
            )
        )

        # Assemble instructions via InstructionAssembler seam
        proj_name: str | None = None
        proj_instr = ""
        if session_project_id is not None:
            try:
                proj_dto = self._projects.get_project(actor, session_project_id)
                proj_name = proj_dto.name
                proj_instr = proj_dto.instructions_md
            except DomainError:
                pass

        system_prompt = self._instructions.assemble_system_prompt(
            InstructionContext(
                project_name=proj_name,
                project_instructions_md=proj_instr,
                viewport_json=viewport_json,
                recommend_grant=recommend_grant,
            ),
            is_agent=True,
        )

        supports_vision = bool(llm_creds.extra_params.get("supports_vision", False))
        tool_ctx = ToolContext(
            actor=actor,
            turn_id=turn_id,
            session_id=session_id,
            scope=scope,
            scope_type=scope_type,
            session_doc_id=session_doc_id,
            session_project_id=session_project_id,
            recommend_grant=recommend_grant,
            evidence_registry=registry,
            model_supports_vision=supports_vision,
            retrieval_method=retrieval_method,
            allow_degrade=allow_degrade,
        )

        step_messages: list[ModelPromptMessage] = []
        allowed_doc_titles = [(d.doc_id, d.title) for d in scope.docs]
        allowed_set = frozenset(scope.allowed_doc_ids)
        openai_tools = self._registry.openai_tools()

        total_prompt_tokens = 0
        total_completion_tokens = 0
        raw_responses: list[dict[str, Any]] = []
        final_text = ""
        stopped = False
        tool_calls_used = 0
        has_note_proposal = False

        # Bounded Agent Loop (max_tool_calls + time budget)
        for _step in range(max_tool_calls + 2):
            if cancel_event is not None and cancel_event.is_set():
                stopped = True
                break
            if (time.perf_counter() - t_start) > MAX_AGENT_SECONDS:
                break

            offer_tools = openai_tools if tool_calls_used < max_tool_calls else ()
            prompt_req = self._assembler.build_agent_prompt(
                system_prompt=system_prompt,
                question=question,
                allowed_doc_ids=allowed_set,
                allowed_doc_titles=allowed_doc_titles,
                history=history,
                selected_anchor_quotes=selected_anchor_quotes,
                step_messages=tuple(step_messages),
                tools=offer_tools,
                temperature=0.0,
            )

            try:
                res = await self._gateway.chat_complete(llm_creds, prompt_req)
            except DomainError as exc:
                await emit(
                    TurnTerminalEvent(
                        turn_id=turn_id,
                        seq=next_seq(),
                        type="turn_failed",
                        payload=TurnTerminalPayload(
                            status="failed",
                            error_code=exc.code,
                            retrieval_mode_actual=actual_mode,
                        ),
                    )
                )
                return AgentRunResult(
                    status="failed",
                    answer_md=final_text,
                    model_used=llm_creds.model_name,
                    retrieval_mode_actual=actual_mode,
                    evidence=registry.items,
                    validation=CitationValidationResult([], [], []),
                    tool_calls=tool_calls,
                    error_code=exc.code,
                    error_message=exc.message,
                )

            total_prompt_tokens += res.prompt_tokens
            total_completion_tokens += res.completion_tokens
            raw_responses.append(res.raw_response)

            if not res.tool_calls or tool_calls_used >= max_tool_calls:
                final_text = res.content
                if final_text:
                    await emit(
                        TextDeltaEvent(
                            turn_id=turn_id,
                            seq=next_seq(),
                            payload=TextDeltaPayload(delta=final_text),
                        )
                    )
                break

            # Execute requested tool calls sequentially up to budget
            step_messages.append(
                ModelPromptMessage(
                    role="assistant",
                    content=res.content,
                    tool_calls=res.tool_calls,
                )
            )
            for tc in res.tool_calls:
                if cancel_event is not None and cancel_event.is_set():
                    stopped = True
                    break
                if tool_calls_used >= max_tool_calls:
                    step_messages.append(
                        ModelPromptMessage(
                            role="tool",
                            tool_call_id=tc.id,
                            name=tc.name,
                            content="已达到本轮最大工具调用步数上限，请基于已有证据总结回答。",
                        )
                    )
                    continue

                tool_calls_used += 1
                await emit(
                    ToolCallStartedEvent(
                        turn_id=turn_id,
                        seq=next_seq(),
                        payload=ToolCallStartedPayload(tool_name=tc.name),
                    )
                )
                safe_args, exec_res = await self._registry.execute(
                    tool_ctx, tc.name, tc.arguments_json
                )
                if tc.name == "search_passages" and "mode_actual" in exec_res.digest:
                    raw_mode = exec_res.digest["mode_actual"]
                    if raw_mode in ("hybrid", "bm25_only", "vector_only", "none"):
                        actual_mode = raw_mode

                for ev_payload in exec_res.new_evidence:
                    await emit(
                        EvidenceAddedEvent(
                            turn_id=turn_id,
                            seq=next_seq(),
                            payload=ev_payload,
                        )
                    )
                for prop_payload in exec_res.new_proposals:
                    has_note_proposal = True
                    await emit(
                        NoteProposalEvent(
                            turn_id=turn_id,
                            seq=next_seq(),
                            payload=prop_payload,
                        )
                    )

                tool_calls.append(
                    AgentToolCallRecord(
                        seq=len(tool_calls) + 1,
                        tool_name=tc.name,
                        args=safe_args,
                        result_digest=exec_res.digest,
                        source_doc_ids=exec_res.source_doc_ids,
                        status=exec_res.status,
                        duration_ms=exec_res.duration_ms,
                    )
                )
                await emit(
                    ToolCallFinishedEvent(
                        turn_id=turn_id,
                        seq=next_seq(),
                        payload=ToolCallFinishedPayload(
                            tool_name=tc.name,
                            status=exec_res.status,
                            duration_ms=exec_res.duration_ms,
                        ),
                    )
                )
                step_messages.append(
                    ModelPromptMessage(
                        role="tool",
                        tool_call_id=tc.id,
                        name=tc.name,
                        content=exec_res.content_text,
                    )
                )

            if stopped:
                break

        # Validate citations & enforce first-sentence honesty
        validation = validate_citations(final_text, registry=registry)
        honesty_flags: dict[str, Any] = {
            "enforced": False,
            "reason": None,
            "valid_citations": len(validation.valid_refs),
            "invalid_citations": len(validation.invalid_refs),
        }

        # Skip insufficient-evidence rewrite only when the turn solely performed an authorized
        # library recommendation or note proposal without making paper factual claims
        skip_honesty = stopped or (
            (recommend_grant or has_note_proposal)
            and not validation.invalid_refs
            and not final_text
        )
        if not skip_honesty and not (
            recommend_grant
            and any(
                t.tool_name == "recommend_library_papers" and t.status == "ok" for t in tool_calls
            )
            and not registry.paper_ref_numbers
        ):
            honesty = enforce_first_sentence_honesty(
                final_text, registry=registry, validation=validation
            )
            if honesty.enforced:
                final_text = honesty.final_content_md
                honesty_flags["enforced"] = True
                honesty_flags["reason"] = honesty.reason
                await emit(
                    MessageReplaceEvent(
                        turn_id=turn_id,
                        seq=next_seq(),
                        payload=MessageReplacePayload(
                            content_md=final_text,
                            reason=honesty.reason or "honesty_enforced",
                        ),
                    )
                )

        await emit(
            CitationsVerifiedEvent(
                turn_id=turn_id,
                seq=next_seq(),
                payload=CitationsVerifiedPayload(
                    valid_refs=validation.valid_refs,
                    invalid_refs=validation.invalid_refs,
                ),
            )
        )

        total_dur_ms = int((time.perf_counter() - t_start) * 1000)
        terminal_status: Literal["completed", "stopped"] = "stopped" if stopped else "completed"
        await emit(
            TurnTerminalEvent(
                turn_id=turn_id,
                seq=next_seq(),
                type="turn_stopped" if stopped else "turn_completed",
                payload=TurnTerminalPayload(
                    status=terminal_status,
                    retrieval_mode_actual=actual_mode,
                ),
            )
        )

        return AgentRunResult(
            status=terminal_status,
            answer_md=final_text,
            model_used=llm_creds.model_name,
            retrieval_mode_actual=actual_mode,
            evidence=registry.items,
            validation=validation,
            tool_calls=tool_calls,
            honesty_flags=honesty_flags,
            usage={
                "prompt_tokens": total_prompt_tokens,
                "completion_tokens": total_completion_tokens,
                "tool_calls": len(tool_calls),
                "duration_ms": total_dur_ms,
            },
            raw_model_response={"steps": raw_responses},
        )
