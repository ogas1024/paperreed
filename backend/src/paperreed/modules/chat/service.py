from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Literal, cast
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from paperreed.core.db import Actor, open_tenant_session
from paperreed.core.events import (
    CitationsVerifiedEvent,
    CitationsVerifiedPayload,
    EvidenceAddedEvent,
    EvidenceAddedPayload,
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
from paperreed.core.logging import redact_sensitive_text
from paperreed.core.naming import sanitize_filename_prefix
from paperreed.core.storage import DomainError, new_id, utc_now
from paperreed.modules.agent.service import should_use_agent_mode
from paperreed.modules.anchoring.service import AnchoringService
from paperreed.modules.chat.answer import AnswerService
from paperreed.modules.chat.models import (
    ChatMessageModel,
    ChatSessionModel,
    ChatTurnModel,
    CitationModel,
    MessageAnchorModel,
    ToolEventModel,
    TurnDocumentModel,
    TurnEvidenceModel,
)
from paperreed.modules.chat.repo import ChatRepo
from paperreed.modules.chat.schemas import (
    ChatMessageDTO,
    ChatModelSlot,
    ChatTurnSummaryDTO,
    CitationDTO,
    CitationLocateResponse,
    CreateSessionRequest,
    HistoricalTurnRecord,
    ScopeType,
    SessionDetailResponse,
    SessionDTO,
    SessionListResponse,
    SessionSearchHitDTO,
    SessionSearchResponse,
    ToolEventDTO,
    TurnCreatedResponse,
    TurnCreateRequest,
    TurnEvidenceDTO,
    TurnEvidenceListResponse,
    TurnExecutionContext,
    TurnStatus,
    UpdateSessionRequest,
    WorkDepth,
)
from paperreed.modules.chat.scope import ScopeResolver
from paperreed.modules.library.service import LibraryService
from paperreed.modules.notes.schemas import NoteProposalDTO
from paperreed.modules.notes.service import NoteService
from paperreed.modules.projects.service import ProjectService
from paperreed.modules.retrieval.schemas import RetrievalModeActual

EPHEMERAL_LEASE_MINUTES = 10


def _to_session_dto(row: ChatSessionModel) -> SessionDTO:
    return SessionDTO(
        id=row.id,
        is_ephemeral=row.is_ephemeral,
        ephemeral_lease_until=row.ephemeral_lease_until,
        scope_type=cast(ScopeType, row.scope_type),
        doc_id=row.doc_id,
        project_id=row.project_id,
        origin_anchor_id=row.origin_anchor_id,
        title=row.title,
        title_is_auto=row.title_is_auto,
        model_slot=cast(ChatModelSlot, row.model_slot),
        work_depth=cast(WorkDepth, row.work_depth),
        revision=row.revision,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@dataclass
class _ActiveTurnState:
    turn_id: UUID
    user_id: UUID
    ctx: TurnExecutionContext
    events: list[TurnEvent] = field(default_factory=list[TurnEvent])
    done: asyncio.Event = field(default_factory=asyncio.Event)
    notify: asyncio.Condition = field(default_factory=asyncio.Condition)
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    started: bool = False
    bg_task: asyncio.Task[None] | None = None


class ChatService:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        library_service: LibraryService,
        scope_resolver: ScopeResolver,
        answer_service: AnswerService,
        anchoring_service: AnchoringService | None = None,
        project_service: ProjectService | None = None,
        note_service: NoteService | None = None,
    ) -> None:
        self._factory = session_factory
        self._library = library_service
        self._scope_resolver = scope_resolver
        self._answer = answer_service
        self._anchoring = anchoring_service
        self._projects = project_service
        self._notes = note_service
        self._repo = ChatRepo()
        self._active_turns: dict[UUID, _ActiveTurnState] = {}

    # --- Sessions ---

    def create_session(self, actor: Actor, req: CreateSessionRequest) -> SessionDTO:
        if req.scope_type == "document":
            if req.doc_id is None:
                raise DomainError("INVALID_SCOPE", "doc_id is required for document session")
            doc = self._library.get_document(actor, req.doc_id)
            default_title = req.title or f"{doc.title[:48]}"
        elif req.scope_type == "library":
            default_title = req.title or "个人文献库问答"
        else:
            if req.project_id is None:
                raise DomainError("INVALID_SCOPE", "project_id is required for project session")
            if self._projects is not None:
                proj = self._projects.get_project(actor, req.project_id)
                default_title = req.title or f"{proj.name[:48]}"
            else:
                default_title = req.title or "项目对话"

        if req.origin_anchor_id is not None and self._anchoring is not None:
            found_anchors = self._anchoring.get_anchors_by_ids(actor, [req.origin_anchor_id])
            if not found_anchors:
                raise DomainError("NOT_FOUND", "Origin anchor not found", status_code=404)

        now = utc_now()
        lease_until = now + timedelta(minutes=EPHEMERAL_LEASE_MINUTES) if req.is_ephemeral else None
        row = ChatSessionModel(
            id=new_id(),
            user_id=actor.user_id,
            is_ephemeral=req.is_ephemeral,
            ephemeral_lease_until=lease_until,
            scope_type=req.scope_type,
            doc_id=req.doc_id if req.scope_type == "document" else None,
            project_id=req.project_id if req.scope_type == "project" else None,
            origin_anchor_id=req.origin_anchor_id,
            title=default_title,
            title_is_auto=req.title is None,
            model_slot=req.model_slot,
            work_depth=req.work_depth,
            revision=1,
            created_at=now,
            updated_at=now,
        )
        with open_tenant_session(self._factory, actor) as ts:
            self._repo.create_session(ts, row)
            return _to_session_dto(row)

    def list_sessions(
        self,
        actor: Actor,
        *,
        doc_id: UUID | None = None,
        project_id: UUID | None = None,
        scope_type: ScopeType | None = None,
        limit: int = 50,
    ) -> SessionListResponse:
        with open_tenant_session(self._factory, actor) as ts:
            rows = self._repo.list_sessions(
                ts,
                doc_id=doc_id,
                project_id=project_id,
                scope_type=scope_type,
                limit=max(1, min(limit, 100)),
            )
            return SessionListResponse(items=[_to_session_dto(r) for r in rows])

    def update_session(
        self, actor: Actor, session_id: UUID, req: UpdateSessionRequest
    ) -> SessionDTO:
        """Rename, switch model_slot/work_depth, or re-scope session preserving turn history."""
        if req.scope_type == "document":
            if req.doc_id is None:
                raise DomainError("INVALID_SCOPE", "doc_id is required for document scope", 400)
            self._library.get_document(actor, req.doc_id)
        elif req.scope_type == "project":
            if req.project_id is None:
                raise DomainError("INVALID_SCOPE", "project_id is required for project scope", 400)
            if self._projects is not None:
                self._projects.get_project(actor, req.project_id)

        now = utc_now()
        with open_tenant_session(self._factory, actor) as ts:
            sess = self._repo.get_session(ts, session_id)
            if sess is None:
                raise DomainError("NOT_FOUND", "Chat session not found", status_code=404)
            if req.title is not None:
                sess.title = req.title.strip()
                sess.title_is_auto = False
            if req.model_slot is not None:
                sess.model_slot = req.model_slot
            if req.work_depth is not None:
                sess.work_depth = req.work_depth
            if req.scope_type is not None:
                sess.scope_type = req.scope_type
                if req.scope_type == "document":
                    sess.doc_id = req.doc_id
                    sess.project_id = None
                elif req.scope_type == "project":
                    sess.doc_id = None
                    sess.project_id = req.project_id
                else:
                    sess.doc_id = None
                    sess.project_id = None
            sess.revision += 1
            sess.updated_at = now
            ts.raw.flush()
            return _to_session_dto(sess)

    def heartbeat_ephemeral(self, actor: Actor, session_id: UUID) -> SessionDTO:
        """Renew Quick Chat ephemeral lease by 10 minutes (Architecture §5.6)."""
        now = utc_now()
        with open_tenant_session(self._factory, actor) as ts:
            sess = self._repo.get_session(ts, session_id)
            if sess is None:
                raise DomainError("NOT_FOUND", "Chat session not found", status_code=404)
            if sess.is_ephemeral:
                sess.ephemeral_lease_until = now + timedelta(minutes=EPHEMERAL_LEASE_MINUTES)
                sess.updated_at = now
                ts.raw.flush()
            return _to_session_dto(sess)

    def promote_ephemeral(self, actor: Actor, session_id: UUID) -> SessionDTO:
        """Atomic idempotent promotion of Quick Chat to full Chat (Architecture §5.6, V07)."""
        now = utc_now()
        with open_tenant_session(self._factory, actor) as ts:
            sess = self._repo.promote_session_atomic(ts, session_id, now)
            if sess is None:
                raise DomainError("NOT_FOUND", "Chat session not found", status_code=404)
            return _to_session_dto(sess)

    def search_sessions(self, actor: Actor, *, q: str, limit: int = 30) -> SessionSearchResponse:
        query = q.strip()
        if not query:
            return SessionSearchResponse(items=[])
        with open_tenant_session(self._factory, actor) as ts:
            hits = self._repo.search_sessions(ts, query=query, limit=max(1, min(limit, 100)))
            return SessionSearchResponse(
                items=[
                    SessionSearchHitDTO(
                        session=_to_session_dto(s),
                        matched_snippet=snippet[:240],
                    )
                    for s, snippet in hits
                ]
            )

    def gc_expired_ephemeral(self, actor: Actor) -> int:
        with open_tenant_session(self._factory, actor) as ts:
            return self._repo.delete_expired_ephemeral(ts, utc_now())

    def export_markdown(self, actor: Actor, session_id: UUID) -> tuple[str, str]:
        """Export full chat session with paper titles, pages, and excerpts; zero API keys (V13)."""
        detail = self.get_session_detail(actor, session_id)
        sess = detail.session
        lines: list[str] = [
            f"# {sess.title}",
            "",
            f"- 范围类型: `{sess.scope_type}`",
            f"- 创建时间: {sess.created_at.isoformat()}",
            f"- 模型档位: `{sess.model_slot}` / 工作深度: `{sess.work_depth}`",
            "",
            "---",
            "",
        ]
        ev_by_turn = {t.id: {e.ref_number: e for e in t.evidence} for t in detail.turns}
        msgs_by_turn: dict[UUID, list[ChatMessageDTO]] = {}
        for m in detail.messages:
            msgs_by_turn.setdefault(m.turn_id, []).append(m)

        for turn in detail.turns:
            lines.append(f"## Turn {turn.seq}")
            lines.append("")
            turn_msgs = msgs_by_turn.get(turn.id, [])
            ev_map = ev_by_turn.get(turn.id, {})
            for m in turn_msgs:
                role_label = "用户提问" if m.role == "user" else "AI 回答"
                lines.append(f"### {role_label}")
                lines.append("")
                lines.append(redact_sensitive_text(m.content_md.strip()))
                lines.append("")
                if m.role == "assistant" and m.citations:
                    lines.append("#### 引用出处")
                    lines.append("")
                    for c in m.citations:
                        ev = ev_map.get(c.ref_number)
                        doc_title = (
                            (ev.doc_title if ev and ev.doc_title else None)
                            or c.doc_title
                            or "未知文献"
                        )
                        page_no = c.page_no or (ev.page_no if ev else None)
                        page_str = f"p.{page_no}" if page_no else "p.?"
                        raw_snippet = c.snippet or (ev.snippet if ev else "")
                        snippet = raw_snippet.replace("\n", " ").strip()
                        lines.append(
                            f"- `[{c.ref_number}]` **{doc_title}** ({page_str}): "
                            f"{redact_sensitive_text(snippet[:300])}"
                        )
                    lines.append("")
            lines.append("---")
            lines.append("")

        filename = f"{sanitize_filename_prefix(sess.title, max_bytes=64)}--chat.md"
        return filename, "\n".join(lines).strip() + "\n"

    def get_session_detail(self, actor: Actor, session_id: UUID) -> SessionDetailResponse:
        with open_tenant_session(self._factory, actor) as ts:
            sess = self._repo.get_session(ts, session_id)
            if sess is None:
                raise DomainError("NOT_FOUND", "Chat session not found", status_code=404)
            turns = self._repo.list_turns(ts, session_id)
            messages = self._repo.list_messages(ts, session_id)

            all_doc_ids: set[UUID] = set()
            ev_by_turn: dict[UUID, list[TurnEvidenceModel]] = {}
            tools_by_turn: dict[UUID, list[ToolEventModel]] = {}
            cites_by_msg: dict[UUID, list[CitationModel]] = {}

            for t in turns:
                evs = self._repo.list_evidence(ts, t.id)
                ev_by_turn[t.id] = evs
                tools_by_turn[t.id] = self._repo.list_tool_events(ts, t.id)
                for ev in evs:
                    if ev.doc_id is not None:
                        all_doc_ids.add(ev.doc_id)

            for m in messages:
                cites_by_msg[m.id] = self._repo.list_citations_for_message(ts, m.id)

            session_dto = _to_session_dto(sess)

        doc_titles: dict[UUID, str] = {}
        if all_doc_ids:
            for d in self._library.get_documents_by_ids(actor, list(all_doc_ids)):
                doc_titles[d.id] = d.title

        turn_dtos: list[ChatTurnSummaryDTO] = []
        ev_lookup_by_turn: dict[UUID, dict[int, TurnEvidenceModel]] = {}
        for t in turns:
            ev_rows = ev_by_turn.get(t.id, [])
            ev_lookup_by_turn[t.id] = {e.ref_number: e for e in ev_rows}
            proposals: list[NoteProposalDTO] = (
                self._notes.list_proposals_for_turn(actor, t.id) if self._notes is not None else []
            )
            turn_dtos.append(
                ChatTurnSummaryDTO(
                    id=t.id,
                    seq=t.seq,
                    status=cast(TurnStatus, t.status),
                    answer_mode=cast(Literal["agent", "fixed_rag", "none"], t.answer_mode),
                    model_slot=cast(ChatModelSlot, t.model_slot),
                    model_used=t.model_used,
                    retrieval_mode_actual=cast(RetrievalModeActual | None, t.retrieval_mode_actual),
                    allowed_doc_ids=list(t.allowed_doc_ids or []),
                    honesty_flags=dict(t.honesty_flags_json or {}),
                    usage=dict(t.usage_json or {}),
                    tool_events=[
                        ToolEventDTO(
                            seq=te.seq,
                            tool_name=te.tool_name,
                            args=dict(te.args_json or {}),
                            result_digest=dict(te.result_digest_json or {}),
                            source_doc_ids=list(te.source_doc_ids or []),
                            status=cast(Literal["ok", "denied", "error"], te.status),
                            duration_ms=te.duration_ms,
                        )
                        for te in tools_by_turn.get(t.id, [])
                    ],
                    evidence=[
                        TurnEvidenceDTO(
                            ref_number=e.ref_number,
                            source_kind=cast(
                                Literal["paper_block", "user_note", "annotation"], e.source_kind
                            ),
                            doc_id=e.doc_id,
                            doc_title=doc_titles.get(e.doc_id) if e.doc_id else None,
                            revision_id=e.revision_id,
                            block_id=e.block_id,
                            page_no=e.page_no,
                            bbox=list(e.bbox_json) if e.bbox_json else None,
                            snippet=e.snippet,
                            source_tool=e.source_tool,
                            rank=dict(e.rank_json or {}),
                        )
                        for e in ev_rows
                    ],
                    note_proposals=proposals,
                    created_at=t.created_at,
                    finished_at=t.finished_at,
                )
            )

        msg_dtos: list[ChatMessageDTO] = []
        for m in messages:
            ev_map = ev_lookup_by_turn.get(m.turn_id, {})
            cite_dtos: list[CitationDTO] = []
            for c in cites_by_msg.get(m.id, []):
                ev_item = ev_map.get(c.ref_number)
                cite_dtos.append(
                    CitationDTO(
                        ref_number=c.ref_number,
                        status=cast(Literal["valid", "invalid"], c.status),
                        doc_id=ev_item.doc_id if ev_item else None,
                        doc_title=(
                            doc_titles.get(ev_item.doc_id) if (ev_item and ev_item.doc_id) else None
                        ),
                        page_no=ev_item.page_no if ev_item else None,
                        bbox=(list(ev_item.bbox_json) if (ev_item and ev_item.bbox_json) else None),
                        block_id=ev_item.block_id if ev_item else None,
                        snippet=ev_item.snippet if ev_item else None,
                    )
                )
            msg_dtos.append(
                ChatMessageDTO(
                    id=m.id,
                    turn_id=m.turn_id,
                    seq=m.seq,
                    role=cast(Literal["user", "assistant"], m.role),
                    content_md=m.content_md,
                    citations=cite_dtos,
                    created_at=m.created_at,
                )
            )

        return SessionDetailResponse(session=session_dto, turns=turn_dtos, messages=msg_dtos)

    def delete_session(self, actor: Actor, session_id: UUID) -> None:
        with open_tenant_session(self._factory, actor) as ts:
            sess = self._repo.get_session(ts, session_id)
            if sess is None:
                raise DomainError("NOT_FOUND", "Chat session not found", status_code=404)
            self._repo.delete_session(ts, sess)

    # --- Turns, Execution & Replayable SSE ---

    def _load_history(self, actor: Actor, session_id: UUID) -> tuple[HistoricalTurnRecord, ...]:
        with open_tenant_session(self._factory, actor) as ts:
            turns = self._repo.list_turns(ts, session_id)
            records: list[HistoricalTurnRecord] = []
            for t in turns:
                if t.status != "completed":
                    continue
                msgs = self._repo.list_messages_for_turn(ts, t.id)
                user_row = next((m for m in msgs if m.role == "user"), None)
                asst_row = next((m for m in msgs if m.role == "assistant"), None)
                if user_row is None or asst_row is None:
                    continue
                evs = self._repo.list_evidence(ts, t.id)
                tools = self._repo.list_tool_events(ts, t.id)
                msg_anchors = self._repo.list_message_anchors(ts, user_row.id)
                ev_docs = frozenset(e.doc_id for e in evs if e.doc_id is not None)
                tool_docs = frozenset(did for te in tools for did in (te.source_doc_ids or []))
                anchor_doc_ids: set[UUID] = set()
                anchor_quotes_list: list[tuple[UUID, str]] = []
                if msg_anchors and self._anchoring is not None:
                    a_dtos = self._anchoring.get_anchors_by_ids(
                        actor, [ma.anchor_id for ma in msg_anchors]
                    )
                    by_id = {a.id: a for a in a_dtos}
                    for ma in msg_anchors:
                        a = by_id.get(ma.anchor_id)
                        if a is not None:
                            anchor_doc_ids.add(a.doc_id)
                            if a.text_quote:
                                anchor_quotes_list.append((a.doc_id, a.text_quote))
                records.append(
                    HistoricalTurnRecord(
                        turn_id=t.id,
                        seq=t.seq,
                        allowed_doc_ids=frozenset(t.allowed_doc_ids or []),
                        evidence_doc_ids=ev_docs,
                        tool_source_doc_ids=tool_docs,
                        anchor_doc_ids=frozenset(anchor_doc_ids),
                        user_question=user_row.content_md,
                        assistant_answer=asst_row.content_md,
                        anchor_quotes=tuple(anchor_quotes_list),
                    )
                )
            return tuple(records)

    def create_turn(
        self, actor: Actor, session_id: UUID, req: TurnCreateRequest
    ) -> TurnCreatedResponse:
        with open_tenant_session(self._factory, actor) as ts:
            sess = self._repo.get_session(ts, session_id)
            if sess is None:
                raise DomainError("NOT_FOUND", "Chat session not found", status_code=404)
            scope_type = cast(ScopeType, sess.scope_type)
            session_doc_id = sess.doc_id
            session_project_id = sess.project_id
            default_slot = cast(ChatModelSlot, sess.model_slot)
            default_depth = cast(WorkDepth, sess.work_depth)

        # Server-side ScopeResolver (Architecture §5.4, I5)
        resolved = self._scope_resolver.resolve(
            actor,
            scope_type=scope_type,
            session_doc_id=session_doc_id,
            session_project_id=session_project_id,
            requested_doc_ids=req.doc_ids,
            retrieval_method=req.retrieval_method,
        )

        history = self._load_history(actor, session_id)
        selected_anchor_quotes: list[tuple[UUID, str]] = []
        valid_anchor_ids: list[UUID] = []
        if req.selected_anchor_ids:
            if self._anchoring is None:
                raise DomainError("SERVICE_NOT_CONFIGURED", "AnchoringService unavailable", 500)
            allowed_set = set(resolved.scope.allowed_doc_ids)
            anchors = self._anchoring.get_anchors_by_ids(actor, req.selected_anchor_ids)
            by_id = {a.id: a for a in anchors}
            for aid in req.selected_anchor_ids:
                a = by_id.get(aid)
                if a is None:
                    raise DomainError("NOT_FOUND", "Selected anchor not found", status_code=404)
                if allowed_set and a.doc_id not in allowed_set:
                    raise DomainError(
                        "ANCHOR_OUT_OF_SCOPE",
                        "Selected anchor belongs to a document outside current turn scope",
                        status_code=400,
                    )
                valid_anchor_ids.append(a.id)
                if a.text_quote:
                    selected_anchor_quotes.append((a.doc_id, a.text_quote))

        now = utc_now()
        turn_id = new_id()
        user_msg_id = new_id()
        model_slot = req.model_slot or default_slot
        work_depth = req.work_depth or default_depth
        use_agent = should_use_agent_mode(
            work_depth=work_depth,
            scope_doc_count=len(resolved.scope.allowed_doc_ids),
            question=req.question.strip(),
            recommend_grant=req.library_recommend_grant,
        )
        answer_mode: Literal["agent", "fixed_rag"] = "agent" if use_agent else "fixed_rag"

        with open_tenant_session(self._factory, actor) as ts:
            sess = self._repo.get_session(ts, session_id)
            if sess is None:
                raise DomainError("NOT_FOUND", "Chat session not found", status_code=404)
            t_seq = self._repo.next_turn_seq(ts, session_id)
            m_seq = self._repo.next_message_seq(ts, session_id)

            self._repo.create_turn(
                ts,
                ChatTurnModel(
                    id=turn_id,
                    user_id=actor.user_id,
                    session_id=session_id,
                    seq=t_seq,
                    status="running",
                    answer_mode=answer_mode,
                    work_depth=work_depth,
                    model_slot=model_slot,
                    model_used=None,
                    retrieval_mode_actual=None,
                    allowed_doc_ids=resolved.scope.allowed_doc_ids,
                    scope_hash=resolved.scope_hash,
                    library_recommend_grant=req.library_recommend_grant,
                    viewport_json=req.viewport,
                    honesty_flags_json={},
                    usage_json={},
                    created_at=now,
                ),
            )
            self._repo.insert_turn_documents(
                ts,
                [
                    TurnDocumentModel(
                        user_id=actor.user_id,
                        turn_id=turn_id,
                        doc_id=d.doc_id,
                        revision_id=d.revision_id,
                        chunk_set_id=d.chunk_set_id,
                        space_id=d.space_id,
                    )
                    for d in resolved.scope.docs
                ],
            )
            self._repo.create_message(
                ts,
                ChatMessageModel(
                    id=user_msg_id,
                    user_id=actor.user_id,
                    session_id=session_id,
                    turn_id=turn_id,
                    seq=m_seq,
                    role="user",
                    content_md=req.question.strip(),
                    created_at=now,
                ),
            )
            if valid_anchor_ids:
                self._repo.insert_message_anchors(
                    ts,
                    [
                        MessageAnchorModel(
                            user_id=actor.user_id,
                            message_id=user_msg_id,
                            seq=idx + 1,
                            anchor_id=aid,
                        )
                        for idx, aid in enumerate(valid_anchor_ids)
                    ],
                )
            sess.updated_at = now
            if sess.title_is_auto and t_seq == 1:
                sess.title = req.question.strip()[:48]
            ts.raw.flush()

        ctx = TurnExecutionContext(
            turn_id=turn_id,
            session_id=session_id,
            question=req.question.strip(),
            scope=resolved.scope,
            model_slot=model_slot,
            scope_type=scope_type,
            session_doc_id=session_doc_id,
            session_project_id=session_project_id,
            work_depth=work_depth,
            recommend_grant=req.library_recommend_grant,
            viewport_json=req.viewport,
            retrieval_method=req.retrieval_method,
            top_k=req.top_k,
            expansion="live",
            rerank=False,
            allow_degrade=True,
            temperature=0.0,
            history=history,
            selected_anchor_quotes=tuple(selected_anchor_quotes),
        )
        self._active_turns[turn_id] = _ActiveTurnState(
            turn_id=turn_id, user_id=actor.user_id, ctx=ctx
        )

        return TurnCreatedResponse(
            turn_id=turn_id,
            session_id=session_id,
            seq=t_seq,
            allowed_doc_ids=resolved.scope.allowed_doc_ids,
            excluded_doc_ids=resolved.excluded_doc_ids,
            missing_vector_doc_ids=resolved.missing_vector_doc_ids,
            retrieval_mode_planned=resolved.retrieval_mode_planned,
        )

    async def _run_turn_background(self, actor: Actor, state: _ActiveTurnState) -> None:
        async def record_event(ev: TurnEvent) -> None:
            async with state.notify:
                state.events.append(ev)
                state.notify.notify_all()

        try:
            use_agent = should_use_agent_mode(
                work_depth=state.ctx.work_depth,
                scope_doc_count=len(state.ctx.scope.allowed_doc_ids),
                question=state.ctx.question,
                recommend_grant=state.ctx.recommend_grant,
            )
            res = await self._answer.run(
                actor,
                state.ctx,
                mode="agent" if use_agent else "fixed_rag",
                on_event=record_event,
                cancel_event=state.cancel,
                purpose="chat_answer",
                stream=True,
            )
            now = utc_now()
            with open_tenant_session(self._factory, actor) as ts:
                turn_row = self._repo.get_turn(ts, state.turn_id)
                if turn_row is not None:
                    turn_row.status = res.status
                    turn_row.model_used = res.model_used
                    turn_row.retrieval_mode_actual = res.retrieval_mode_actual
                    turn_row.honesty_flags_json = dict(res.honesty_flags)
                    turn_row.usage_json = dict(res.usage)
                    turn_row.finished_at = now

                    self._repo.insert_tool_events(
                        ts,
                        [
                            ToolEventModel(
                                user_id=actor.user_id,
                                turn_id=state.turn_id,
                                seq=tc.seq,
                                tool_name=tc.tool_name,
                                args_json=tc.args,
                                result_digest_json=tc.result_digest,
                                source_doc_ids=tc.source_doc_ids,
                                status=tc.status,
                                duration_ms=tc.duration_ms,
                            )
                            for tc in res.tool_calls
                        ],
                    )
                    self._repo.insert_evidence(
                        ts,
                        [
                            TurnEvidenceModel(
                                user_id=actor.user_id,
                                turn_id=state.turn_id,
                                ref_number=ev.ref_number,
                                source_kind=ev.source_kind,
                                doc_id=ev.doc_id,
                                revision_id=ev.revision_id,
                                block_id=ev.block_id,
                                page_no=ev.page_no,
                                bbox_json=ev.bbox,
                                snippet=ev.snippet,
                                source_tool=ev.source_tool,
                                rank_json=ev.rank_json,
                                sent_to_model=True,
                            )
                            for ev in res.evidence
                        ],
                    )
                    if res.answer_md or res.status in ("completed", "stopped"):
                        m_seq = self._repo.next_message_seq(ts, state.ctx.session_id)
                        msg_id = new_id()
                        self._repo.create_message(
                            ts,
                            ChatMessageModel(
                                id=msg_id,
                                user_id=actor.user_id,
                                session_id=state.ctx.session_id,
                                turn_id=state.turn_id,
                                seq=m_seq,
                                role="assistant",
                                content_md=res.answer_md,
                                created_at=now,
                            ),
                        )
                        cite_rows: list[CitationModel] = []
                        for ref_no in res.validation.valid_refs:
                            cite_rows.append(
                                CitationModel(
                                    id=new_id(),
                                    user_id=actor.user_id,
                                    message_id=msg_id,
                                    turn_id=state.turn_id,
                                    ref_number=ref_no,
                                    status="valid",
                                    anchor_id=None,
                                )
                            )
                        for ref_no in res.validation.invalid_refs:
                            cite_rows.append(
                                CitationModel(
                                    id=new_id(),
                                    user_id=actor.user_id,
                                    message_id=msg_id,
                                    turn_id=state.turn_id,
                                    ref_number=ref_no,
                                    status="invalid",
                                    anchor_id=None,
                                )
                            )
                        self._repo.insert_citations(ts, cite_rows)
                    ts.raw.flush()
        finally:
            async with state.notify:
                state.done.set()
                state.notify.notify_all()

    def _reconstruct_persisted_events(self, actor: Actor, turn_id: UUID) -> list[TurnEvent]:
        """Reconstruct deterministic TurnEvents from DB for Last-Event-ID replay."""
        with open_tenant_session(self._factory, actor) as ts:
            turn = self._repo.get_turn(ts, turn_id)
            if turn is None:
                raise DomainError("NOT_FOUND", "Turn not found", status_code=404)
            tools = self._repo.list_tool_events(ts, turn_id)
            evs = self._repo.list_evidence(ts, turn_id)
            msgs = self._repo.list_messages_for_turn(ts, turn_id)
            cites = self._repo.list_citations_for_turn(ts, turn_id)

        out: list[TurnEvent] = []
        seq = 0

        def next_seq() -> int:
            nonlocal seq
            seq += 1
            return seq

        mode_actual = cast(RetrievalModeActual | None, turn.retrieval_mode_actual)
        out.append(
            ScopeSnapshotEvent(
                turn_id=turn.id,
                seq=next_seq(),
                payload=ScopeSnapshotPayload(
                    allowed_doc_ids=list(turn.allowed_doc_ids or []),
                    retrieval_mode_planned=mode_actual or "none",
                    retrieval_mode_actual=mode_actual,
                ),
            )
        )
        for te in tools:
            out.append(
                ToolCallStartedEvent(
                    turn_id=turn.id,
                    seq=next_seq(),
                    payload=ToolCallStartedPayload(tool_name=te.tool_name),
                )
            )
            out.append(
                ToolCallFinishedEvent(
                    turn_id=turn.id,
                    seq=next_seq(),
                    payload=ToolCallFinishedPayload(
                        tool_name=te.tool_name,
                        status=cast(Literal["ok", "denied", "error"], te.status),
                        duration_ms=te.duration_ms or 0,
                    ),
                )
            )
        for ev in evs:
            out.append(
                EvidenceAddedEvent(
                    turn_id=turn.id,
                    seq=next_seq(),
                    payload=EvidenceAddedPayload(
                        ref_number=ev.ref_number,
                        source_kind=cast(
                            Literal["paper_block", "user_note", "annotation"], ev.source_kind
                        ),
                        doc_id=ev.doc_id,
                        page_no=ev.page_no,
                        snippet=ev.snippet[:280],
                    ),
                )
            )
        asst = next((m for m in msgs if m.role == "assistant"), None)
        if asst is not None and asst.content_md:
            out.append(
                TextDeltaEvent(
                    turn_id=turn.id,
                    seq=next_seq(),
                    payload=TextDeltaPayload(delta=asst.content_md),
                )
            )
        valid_refs = [c.ref_number for c in cites if c.status == "valid"]
        invalid_refs = [c.ref_number for c in cites if c.status == "invalid"]
        out.append(
            CitationsVerifiedEvent(
                turn_id=turn.id,
                seq=next_seq(),
                payload=CitationsVerifiedPayload(valid_refs=valid_refs, invalid_refs=invalid_refs),
            )
        )
        status = cast(Literal["completed", "stopped", "failed"], turn.status)
        if status == "stopped":
            term_type: Literal["turn_completed", "turn_stopped", "turn_failed"] = "turn_stopped"
        elif status == "failed":
            term_type = "turn_failed"
        else:
            term_type = "turn_completed"
        out.append(
            TurnTerminalEvent(
                turn_id=turn.id,
                seq=next_seq(),
                type=term_type,
                payload=TurnTerminalPayload(status=status, retrieval_mode_actual=mode_actual),
            )
        )
        return out

    async def stream_turn_events(
        self,
        actor: Actor,
        turn_id: UUID,
        *,
        last_event_id: int | None = None,
    ) -> AsyncIterator[TurnEvent]:
        # Verify tenant ownership via RLS first
        with open_tenant_session(self._factory, actor) as ts:
            turn = self._repo.get_turn(ts, turn_id)
            if turn is None:
                raise DomainError("NOT_FOUND", "Turn not found", status_code=404)
            turn_status = turn.status

        state = self._active_turns.get(turn_id)
        if state is None or state.user_id != actor.user_id:
            if turn_status == "running":
                # Interrupted before completion; mark failed cleanly
                events = self._reconstruct_persisted_events(actor, turn_id)
            else:
                events = self._reconstruct_persisted_events(actor, turn_id)
            for ev in events:
                if last_event_id is None or ev.seq > last_event_id:
                    yield ev
            return

        if not state.started:
            state.started = True
            state.bg_task = asyncio.create_task(self._run_turn_background(actor, state))

        cursor = 0
        while True:
            async with state.notify:
                while cursor >= len(state.events) and not state.done.is_set():
                    await state.notify.wait()
                batch = state.events[cursor:]
                cursor = len(state.events)
                is_done = state.done.is_set()

            for ev in batch:
                if last_event_id is None or ev.seq > last_event_id:
                    yield ev

            if is_done and cursor >= len(state.events):
                break

    def stop_turn(self, actor: Actor, turn_id: UUID) -> None:
        with open_tenant_session(self._factory, actor) as ts:
            turn = self._repo.get_turn(ts, turn_id)
            if turn is None:
                raise DomainError("NOT_FOUND", "Turn not found", status_code=404)
        state = self._active_turns.get(turn_id)
        if state is not None and state.user_id == actor.user_id:
            state.cancel.set()

    def get_turn_evidence(self, actor: Actor, turn_id: UUID) -> TurnEvidenceListResponse:
        with open_tenant_session(self._factory, actor) as ts:
            turn = self._repo.get_turn(ts, turn_id)
            if turn is None:
                raise DomainError("NOT_FOUND", "Turn not found", status_code=404)
            rows = self._repo.list_evidence(ts, turn_id)
            mode_actual = cast(RetrievalModeActual | None, turn.retrieval_mode_actual)

        doc_ids = list({r.doc_id for r in rows if r.doc_id is not None})
        titles = (
            {d.id: d.title for d in self._library.get_documents_by_ids(actor, doc_ids)}
            if doc_ids
            else {}
        )
        return TurnEvidenceListResponse(
            turn_id=turn_id,
            retrieval_mode_actual=mode_actual,
            items=[
                TurnEvidenceDTO(
                    ref_number=r.ref_number,
                    source_kind=cast(
                        Literal["paper_block", "user_note", "annotation"], r.source_kind
                    ),
                    doc_id=r.doc_id,
                    doc_title=titles.get(r.doc_id) if r.doc_id else None,
                    revision_id=r.revision_id,
                    block_id=r.block_id,
                    page_no=r.page_no,
                    bbox=list(r.bbox_json) if r.bbox_json else None,
                    snippet=r.snippet,
                    source_tool=r.source_tool,
                    rank=dict(r.rank_json or {}),
                )
                for r in rows
            ],
        )

    def locate_citation(
        self, actor: Actor, turn_id: UUID, ref_number: int
    ) -> CitationLocateResponse:
        with open_tenant_session(self._factory, actor) as ts:
            turn = self._repo.get_turn(ts, turn_id)
            if turn is None:
                raise DomainError("NOT_FOUND", "Turn not found", status_code=404)
            ev = self._repo.get_evidence_item(ts, turn_id=turn_id, ref_number=ref_number)
            cites = self._repo.list_citations_for_turn(ts, turn_id)
            cite_row = next((c for c in cites if c.ref_number == ref_number), None)

        if ev is None:
            if cite_row is not None and cite_row.status == "valid":
                return CitationLocateResponse(
                    turn_id=turn_id,
                    ref_number=ref_number,
                    status="source_deleted",
                )
            return CitationLocateResponse(
                turn_id=turn_id,
                ref_number=ref_number,
                status="invalid",
            )

        doc_title: str | None = None
        if ev.doc_id is not None:
            docs = self._library.get_documents_by_ids(actor, [ev.doc_id])
            if docs:
                doc_title = docs[0].title

        precision: Literal["exact", "block", "page", "unresolved"] = (
            "block" if ev.block_id is not None else "page"
        )
        return CitationLocateResponse(
            turn_id=turn_id,
            ref_number=ref_number,
            status="valid",
            doc_id=ev.doc_id,
            doc_title=doc_title,
            revision_id=ev.revision_id,
            block_id=ev.block_id,
            page_no=ev.page_no,
            bbox=list(ev.bbox_json) if ev.bbox_json else None,
            snippet=ev.snippet,
            precision=precision,
        )
