from __future__ import annotations

import inspect
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal, cast
from uuid import UUID

from pydantic import BaseModel, ConfigDict, ValidationError

from paperreed.core.db import Actor
from paperreed.core.events import EvidenceAddedPayload, NoteProposalPayload
from paperreed.modules.chat.evidence import EvidenceRegistry
from paperreed.modules.retrieval.schemas import EvidenceScope


class StrictToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass(slots=True)
class ToolExecutionResult:
    status: Literal["ok", "denied", "error"]
    content_text: str
    digest: dict[str, Any] = field(default_factory=dict[str, Any])
    source_doc_ids: list[UUID] = field(default_factory=list[UUID])
    new_evidence: list[EvidenceAddedPayload] = field(default_factory=list[EvidenceAddedPayload])
    new_proposals: list[NoteProposalPayload] = field(default_factory=list[NoteProposalPayload])
    duration_ms: int = 0


@dataclass(slots=True)
class ToolContext:
    """Unforgeable runtime context injected by AgentRuntime; never exposed in model tool schemas."""

    actor: Actor
    turn_id: UUID
    session_id: UUID
    scope: EvidenceScope
    scope_type: Literal["document", "project", "library"]
    session_doc_id: UUID | None
    session_project_id: UUID | None
    recommend_grant: bool
    evidence_registry: EvidenceRegistry
    model_supports_vision: bool = False
    retrieval_method: Literal["bm25", "vector", "hybrid"] = "hybrid"
    allow_degrade: bool = True

    def intersect_doc_ids(self, requested: list[UUID] | None) -> list[UUID]:
        allowed = self.scope.allowed_doc_ids
        if requested is None:
            return list(allowed)
        allowed_set = set(allowed)
        return [did for did in dict.fromkeys(requested) if did in allowed_set]

    def has_doc(self, doc_id: UUID) -> bool:
        return any(d.doc_id == doc_id for d in self.scope.docs)


ToolHandler = Callable[
    [ToolContext, StrictToolArgs], Awaitable[ToolExecutionResult] | ToolExecutionResult
]


@dataclass(frozen=True, slots=True)
class RegisteredTool:
    name: str
    description: str
    args_model: type[StrictToolArgs]
    handler: ToolHandler

    def to_openai_tool(self) -> dict[str, Any]:
        schema = self.args_model.model_json_schema()
        schema.pop("title", None)
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": schema,
            },
        }


class ToolRegistry:
    """FastAPI-decoupled tool registry (M2 MCP adapter seam, Architecture §6.3/6.4)."""

    def __init__(self) -> None:
        self._tools: dict[str, RegisteredTool] = {}

    def register(
        self,
        *,
        name: str,
        description: str,
        args_model: type[StrictToolArgs],
        handler: ToolHandler,
    ) -> None:
        if "user_id" in args_model.model_fields:
            raise ValueError(f"Tool {name} must not expose user_id in model-visible parameters")
        self._tools[name] = RegisteredTool(
            name=name,
            description=description,
            args_model=args_model,
            handler=handler,
        )

    @property
    def tool_names(self) -> list[str]:
        return list(self._tools.keys())

    def openai_tools(self) -> tuple[dict[str, Any], ...]:
        return tuple(t.to_openai_tool() for t in self._tools.values())

    async def execute(
        self, ctx: ToolContext, tool_name: str, raw_arguments: str | dict[str, Any]
    ) -> tuple[dict[str, Any], ToolExecutionResult]:
        t0 = time.perf_counter()
        tool = self._tools.get(tool_name)
        if tool is None:
            return {}, ToolExecutionResult(
                status="error",
                content_text=f"Unknown tool: {tool_name}",
                digest={"error": "UNKNOWN_TOOL"},
                duration_ms=int((time.perf_counter() - t0) * 1000),
            )

        if isinstance(raw_arguments, str):
            try:
                parsed_dict: Any = json.loads(raw_arguments) if raw_arguments.strip() else {}
            except json.JSONDecodeError:
                return {}, ToolExecutionResult(
                    status="error",
                    content_text="Invalid JSON arguments for tool call.",
                    digest={"error": "INVALID_JSON"},
                    duration_ms=int((time.perf_counter() - t0) * 1000),
                )
        else:
            parsed_dict = raw_arguments

        if not isinstance(parsed_dict, dict):
            return {}, ToolExecutionResult(
                status="error",
                content_text="Tool arguments must be a JSON object.",
                digest={"error": "INVALID_ARGS_TYPE"},
                duration_ms=int((time.perf_counter() - t0) * 1000),
            )

        try:
            validated = tool.args_model.model_validate(parsed_dict)
        except ValidationError as exc:
            return dict(cast(dict[str, Any], parsed_dict)), ToolExecutionResult(
                status="error",
                content_text=f"Tool argument validation failed: {exc.error_count()} error(s).",
                digest={"error": "VALIDATION_ERROR", "details": exc.errors()[:3]},
                duration_ms=int((time.perf_counter() - t0) * 1000),
            )

        safe_args = validated.model_dump(mode="json")
        try:
            res_or_coro = tool.handler(ctx, validated)
            result = await res_or_coro if inspect.isawaitable(res_or_coro) else res_or_coro
            result.duration_ms = int((time.perf_counter() - t0) * 1000)
            return safe_args, result
        except Exception as exc:
            return safe_args, ToolExecutionResult(
                status="error",
                content_text=f"Tool execution failed: {type(exc).__name__}",
                digest={"error": type(exc).__name__},
                duration_ms=int((time.perf_counter() - t0) * 1000),
            )
