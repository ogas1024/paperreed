from __future__ import annotations

import hashlib
import json
import re
from typing import Any, cast

from sqlalchemy.orm import Session, sessionmaker

from paperreed.core.db import Actor, open_tenant_session
from paperreed.core.model_gateway import (
    ModelGatewayProtocol,
    ModelPromptMessage,
    ModelPromptRequest,
)
from paperreed.core.storage import DomainError, utc_now
from paperreed.modules.identity.service import IdentityService
from paperreed.modules.retrieval.repo import RetrievalRepo
from paperreed.modules.retrieval.schemas import ExpansionMode

EXPANSION_PROMPT_VERSION = "xling_expand_v1"
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_NUMBER_ONLY_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?%?$")


def contains_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text))


def build_expansion_prompt(query: str) -> ModelPromptRequest:
    return ModelPromptRequest(
        purpose="query_expansion",
        temperature=0.0,
        max_tokens=160,
        messages=(
            ModelPromptMessage(
                role="system",
                content=(
                    "You extract concise English academic search terms and acronyms corresponding "
                    "to a Chinese research query for BM25 keyword retrieval. "
                    'Return ONLY a JSON object {"terms": ["..."]} with 3 to 8 short English '
                    "technical terms or preserved acronyms. NEVER generate answer values, "
                    "experimental numbers, or fabricated claims."
                ),
            ),
            ModelPromptMessage(role="user", content=query.strip()),
        ),
    )


def parse_expansion_terms(raw_text: str) -> list[str]:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.S).strip()
    terms: list[str] = []
    try:
        obj: Any = json.loads(cleaned)
        if isinstance(obj, dict):
            raw_list: Any = cast(dict[str, Any], obj).get("terms")
            if isinstance(raw_list, list):
                terms = [str(x).strip() for x in cast(list[Any], raw_list) if str(x).strip()]
        elif isinstance(obj, list):
            terms = [str(x).strip() for x in cast(list[Any], obj) if str(x).strip()]
    except json.JSONDecodeError:
        # Fallback: split by comma/newline if model didn't wrap strict JSON
        for part in re.split(r"[,;\n]+", cleaned):
            p = part.strip(" -•\"'[]")
            if p and len(p) <= 64:
                terms.append(p)

    # Filter out bare numbers so expansion never injects numeric answers
    filtered: list[str] = []
    seen: set[str] = set()
    for t in terms:
        if _NUMBER_ONLY_RE.match(t):
            continue
        key = t.lower()
        if key not in seen:
            seen.add(key)
            filtered.append(t)
    return filtered[:10]


class QueryExpander:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        identity_service: IdentityService,
        model_gateway: ModelGatewayProtocol,
        repo: RetrievalRepo,
    ) -> None:
        self._factory = session_factory
        self._identity = identity_service
        self._gateway = model_gateway
        self._repo = repo

    async def expand(
        self,
        actor: Actor,
        *,
        query: str,
        mode: ExpansionMode,
    ) -> tuple[list[str], bool]:
        """Return (expanded_english_terms, expansion_failed).

        - `mode="off"`: always returns ([], False) without any DB or LLM calls.
        - `mode="cached"`: reads `query_expansions` cache only; never calls LLM.
        - `mode="live"`: reads cache, calls `fast_llm` (fallback `reasoning_llm`) on miss,
          caches result; on failure returns ([], True).
        """
        if mode == "off" or not contains_cjk(query):
            return [], False

        gw_creds = None
        for slot in ("fast_llm", "reasoning_llm"):
            try:
                gw_creds = self._identity.resolve_gateway_credentials(actor, slot)
                break
            except DomainError:
                continue

        if gw_creds is None:
            return [], mode == "live"

        fp = self._identity.compute_model_fingerprint(gw_creds.base_url, gw_creds.model_name)
        q_sha = hashlib.sha256(query.strip().encode("utf-8")).digest()

        with open_tenant_session(self._factory, actor) as ts:
            cached = self._repo.get_cached_expansion(
                ts,
                query_sha256=q_sha,
                model_fingerprint=fp,
                prompt_version=EXPANSION_PROMPT_VERSION,
            )
        if cached is not None:
            return cached, False

        if mode == "cached":
            return [], False

        prompt = build_expansion_prompt(query)
        try:
            res = await self._gateway.chat_complete(gw_creds, prompt)
            terms = parse_expansion_terms(res.content)
        except Exception:
            return [], True

        with open_tenant_session(self._factory, actor) as ts:
            self._repo.upsert_cached_expansion(
                ts,
                query_sha256=q_sha,
                model_fingerprint=fp,
                prompt_version=EXPANSION_PROMPT_VERSION,
                terms=terms,
                now=utc_now(),
            )
        return terms, False
