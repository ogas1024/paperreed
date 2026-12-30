from __future__ import annotations

import json
import math
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, cast

import httpx

from paperreed.core.logging import redact_sensitive_text
from paperreed.core.network import validate_outbound_url
from paperreed.core.storage import DomainError


@dataclass(frozen=True, slots=True)
class GatewayCredentials:
    slot: str
    base_url: str
    model_name: str
    api_key: str
    extra_params: dict[str, object] = field(default_factory=dict[str, object])


@dataclass(frozen=True, slots=True)
class ToolCallSpec:
    id: str
    name: str
    arguments_json: str


@dataclass(frozen=True, slots=True)
class ModelPromptMessage:
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_calls: tuple[ToolCallSpec, ...] = ()
    tool_call_id: str | None = None
    name: str | None = None


@dataclass(frozen=True, slots=True)
class ModelPromptRequest:
    """Typed prompt payload constructed exclusively by PromptAssembler (I6)."""

    purpose: Literal[
        "chat_answer",
        "agent_step",
        "query_expansion",
        "eval_answer",
        "summary",
        "brief",
        "title",
        "translation",
        "selection_translation",
    ]
    messages: tuple[ModelPromptMessage, ...]
    temperature: float = 0.0
    max_tokens: int | None = None
    tools: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class ChatCompletionResult:
    content: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    ttft_ms: int = 0
    duration_ms: int = 0
    raw_response: dict[str, Any] = field(default_factory=dict[str, Any])
    tool_calls: tuple[ToolCallSpec, ...] = ()


@dataclass(frozen=True, slots=True)
class RerankHit:
    index: int
    score: float


def l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 1e-12:
        return [0.0 for _ in vec]
    return [v / norm for v in vec]


class ModelGatewayProtocol(Protocol):
    async def embed(self, creds: GatewayCredentials, texts: list[str]) -> list[list[float]]: ...

    async def chat_complete(
        self, creds: GatewayCredentials, prompt: ModelPromptRequest
    ) -> ChatCompletionResult: ...

    def chat_stream(
        self, creds: GatewayCredentials, prompt: ModelPromptRequest
    ) -> AsyncIterator[str]: ...

    async def rerank(
        self,
        creds: GatewayCredentials,
        *,
        query: str,
        documents: list[str],
        top_n: int,
    ) -> list[RerankHit]: ...


class HttpModelGateway:
    """Thin stateless OpenAI-Compatible HTTP gateway (no provider-side session state)."""

    def __init__(
        self,
        *,
        allow_private: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_sec: float = 90.0,
    ) -> None:
        self._allow_private = allow_private
        self._transport = transport
        self._timeout = timeout_sec

    def _headers(self, creds: GatewayCredentials) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if creds.api_key:
            headers["Authorization"] = f"Bearer {creds.api_key}"
        return headers

    def _endpoint(self, creds: GatewayCredentials, suffix: str) -> str:
        base = validate_outbound_url(creds.base_url, allow_private=self._allow_private)
        return f"{base.rstrip('/')}/{suffix.lstrip('/')}"

    async def embed(self, creds: GatewayCredentials, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        url = self._endpoint(creds, "/embeddings")
        payload: dict[str, Any] = {
            "model": creds.model_name,
            "input": texts,
        }
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                transport=self._transport,
                follow_redirects=False,
            ) as client:
                resp = await client.post(url, headers=self._headers(creds), json=payload)
        except httpx.HTTPError as exc:
            raise DomainError(
                "EMBEDDING_UPSTREAM_ERROR",
                redact_sensitive_text(f"Embedding request failed: {type(exc).__name__}"),
                status_code=502,
                retryable=True,
            ) from None

        if resp.status_code >= 400:
            retryable = resp.status_code in (429, 500, 502, 503, 504)
            raise DomainError(
                "EMBEDDING_UPSTREAM_ERROR",
                f"Embedding upstream returned HTTP {resp.status_code}",
                status_code=502,
                retryable=retryable,
            )

        body = cast(dict[str, Any], resp.json())
        raw_items = cast(list[dict[str, Any]], body.get("data") or [])
        raw_items.sort(key=lambda item: int(item.get("index", 0)))
        if len(raw_items) != len(texts):
            raise DomainError(
                "EMBEDDING_RESPONSE_INVALID",
                f"Expected {len(texts)} embeddings, received {len(raw_items)}",
                status_code=502,
                retryable=True,
            )
        vectors: list[list[float]] = []
        expected_dim: int | None = None
        for item in raw_items:
            raw_vec = item.get("embedding")
            if not isinstance(raw_vec, list) or not raw_vec:
                raise DomainError(
                    "EMBEDDING_RESPONSE_INVALID",
                    "Missing embedding vector in upstream response",
                    status_code=502,
                )
            vec = [float(x) for x in cast(list[int | float], raw_vec)]
            if expected_dim is None:
                expected_dim = len(vec)
            elif len(vec) != expected_dim:
                raise DomainError(
                    "EMBEDDING_DIM_MISMATCH",
                    "Inconsistent embedding dimensions in batch",
                    status_code=502,
                )
            vectors.append(l2_normalize(vec))
        return vectors

    @staticmethod
    def _serialize_message(m: ModelPromptMessage) -> dict[str, Any]:
        out: dict[str, Any] = {"role": m.role, "content": m.content}
        if m.tool_calls:
            out["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.name, "arguments": tc.arguments_json},
                }
                for tc in m.tool_calls
            ]
        if m.tool_call_id is not None:
            out["tool_call_id"] = m.tool_call_id
        if m.name is not None:
            out["name"] = m.name
        return out

    async def chat_complete(
        self, creds: GatewayCredentials, prompt: ModelPromptRequest
    ) -> ChatCompletionResult:
        url = self._endpoint(creds, "/chat/completions")
        payload: dict[str, Any] = {
            "model": creds.model_name,
            "messages": [self._serialize_message(m) for m in prompt.messages],
            "temperature": prompt.temperature,
            "stream": False,
        }
        if prompt.max_tokens is not None:
            payload["max_tokens"] = prompt.max_tokens
        if prompt.tools:
            payload["tools"] = list(prompt.tools)
            payload["tool_choice"] = "auto"

        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                transport=self._transport,
                follow_redirects=False,
            ) as client:
                resp = await client.post(url, headers=self._headers(creds), json=payload)
        except httpx.HTTPError as exc:
            raise DomainError(
                "LLM_UPSTREAM_ERROR",
                redact_sensitive_text(f"LLM request failed: {type(exc).__name__}"),
                status_code=502,
                retryable=True,
            ) from None

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        if resp.status_code >= 400:
            retryable = resp.status_code in (429, 500, 502, 503, 504)
            raise DomainError(
                "LLM_UPSTREAM_ERROR",
                f"LLM upstream returned HTTP {resp.status_code}",
                status_code=502,
                retryable=retryable,
            )

        body = cast(dict[str, Any], resp.json())
        choices = cast(list[dict[str, Any]], body.get("choices") or [])
        if not choices:
            raise DomainError(
                "LLM_RESPONSE_INVALID", "Empty choices from LLM upstream", status_code=502
            )
        msg = cast(dict[str, Any], choices[0].get("message") or {})
        content = str(msg.get("content") or "")
        raw_tcs = cast(list[dict[str, Any]], msg.get("tool_calls") or [])
        parsed_tcs: list[ToolCallSpec] = []
        for idx, tc in enumerate(raw_tcs):
            fn = cast(dict[str, Any], tc.get("function") or {})
            fn_name = str(fn.get("name") or "").strip()
            if not fn_name:
                continue
            raw_args = fn.get("arguments")
            args_str = raw_args if isinstance(raw_args, str) else json.dumps(raw_args or {})
            parsed_tcs.append(
                ToolCallSpec(
                    id=str(tc.get("id") or f"call_{idx + 1}"),
                    name=fn_name,
                    arguments_json=args_str,
                )
            )
        usage = cast(dict[str, Any], body.get("usage") or {})
        return ChatCompletionResult(
            content=content,
            model=str(body.get("model") or creds.model_name),
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            ttft_ms=elapsed_ms,
            duration_ms=elapsed_ms,
            raw_response=body,
            tool_calls=tuple(parsed_tcs),
        )

    async def chat_stream(
        self, creds: GatewayCredentials, prompt: ModelPromptRequest
    ) -> AsyncIterator[str]:
        url = self._endpoint(creds, "/chat/completions")
        payload: dict[str, Any] = {
            "model": creds.model_name,
            "messages": [{"role": m.role, "content": m.content} for m in prompt.messages],
            "temperature": prompt.temperature,
            "stream": True,
        }
        if prompt.max_tokens is not None:
            payload["max_tokens"] = prompt.max_tokens

        try:
            async with (
                httpx.AsyncClient(
                    timeout=self._timeout,
                    transport=self._transport,
                    follow_redirects=False,
                ) as client,
                client.stream("POST", url, headers=self._headers(creds), json=payload) as resp,
            ):
                if resp.status_code >= 400:
                    retryable = resp.status_code in (429, 500, 502, 503, 504)
                    raise DomainError(
                        "LLM_UPSTREAM_ERROR",
                        f"LLM upstream returned HTTP {resp.status_code}",
                        status_code=502,
                        retryable=retryable,
                    )

                content_type = resp.headers.get("content-type", "")
                if "text/event-stream" not in content_type.lower():
                    raw_body = await resp.aread()
                    body = cast(dict[str, Any], json.loads(raw_body.decode("utf-8")))
                    choices = cast(list[dict[str, Any]], body.get("choices") or [])
                    if choices:
                        msg = cast(dict[str, Any], choices[0].get("message") or {})
                        text_content = str(msg.get("content") or "")
                        if text_content:
                            yield text_content
                    return

                async for line in resp.aiter_lines():
                    stripped = line.strip()
                    if not stripped or not stripped.startswith("data:"):
                        continue
                    data_part = stripped[5:].strip()
                    if data_part == "[DONE]":
                        break
                    try:
                        chunk = cast(dict[str, Any], json.loads(data_part))
                    except json.JSONDecodeError:
                        continue
                    choices = cast(list[dict[str, Any]], chunk.get("choices") or [])
                    if not choices:
                        continue
                    delta = cast(dict[str, Any], choices[0].get("delta") or {})
                    piece = delta.get("content")
                    if isinstance(piece, str) and piece:
                        yield piece
        except DomainError:
            raise
        except httpx.HTTPError as exc:
            raise DomainError(
                "LLM_UPSTREAM_ERROR",
                redact_sensitive_text(f"LLM stream failed: {type(exc).__name__}"),
                status_code=502,
                retryable=True,
            ) from None

    async def rerank(
        self,
        creds: GatewayCredentials,
        *,
        query: str,
        documents: list[str],
        top_n: int,
    ) -> list[RerankHit]:
        if not documents:
            return []
        url = self._endpoint(creds, "/rerank")
        payload: dict[str, Any] = {
            "model": creds.model_name,
            "query": query,
            "documents": documents,
            "top_n": min(top_n, len(documents)),
        }
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                transport=self._transport,
                follow_redirects=False,
            ) as client:
                resp = await client.post(url, headers=self._headers(creds), json=payload)
        except httpx.HTTPError as exc:
            raise DomainError(
                "RERANK_UPSTREAM_ERROR",
                redact_sensitive_text(f"Rerank request failed: {type(exc).__name__}"),
                status_code=502,
                retryable=True,
            ) from None

        if resp.status_code >= 400:
            raise DomainError(
                "RERANK_UPSTREAM_ERROR",
                f"Rerank upstream returned HTTP {resp.status_code}",
                status_code=502,
                retryable=resp.status_code in (429, 500, 502, 503, 504),
            )

        body = cast(dict[str, Any], resp.json())
        raw_results = cast(list[dict[str, Any]], body.get("results") or body.get("data") or [])
        hits: list[RerankHit] = []
        for item in raw_results:
            idx = int(item.get("index", -1))
            score = float(item.get("relevance_score", item.get("score", 0.0)))
            if 0 <= idx < len(documents):
                hits.append(RerankHit(index=idx, score=score))
        hits.sort(key=lambda h: (-h.score, h.index))
        return hits
