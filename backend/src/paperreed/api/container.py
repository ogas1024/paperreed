from __future__ import annotations

from dataclasses import dataclass

import httpx
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from paperreed.core.backup import is_maintenance_read_only
from paperreed.core.config import Settings
from paperreed.core.db import build_engine, build_session_factory
from paperreed.core.model_gateway import HttpModelGateway, ModelGatewayProtocol
from paperreed.core.storage import TenantStorage
from paperreed.modules.agent.service import AgentService
from paperreed.modules.anchoring.resolver import ResolvableBlock
from paperreed.modules.anchoring.service import AnchoringService
from paperreed.modules.chat.answer import AnswerService
from paperreed.modules.chat.scope import ScopeResolver
from paperreed.modules.chat.service import ChatService
from paperreed.modules.evaluation.service import EvaluationService
from paperreed.modules.identity.service import IdentityService
from paperreed.modules.indexing.service import IndexService
from paperreed.modules.library.service import IngestionService, LibraryService
from paperreed.modules.notes.service import NoteService, SummaryService
from paperreed.modules.parsing.service import ParsingService
from paperreed.modules.projects.service import ProjectService
from paperreed.modules.retrieval.service import RetrievalService
from paperreed.modules.tasks.service import TaskService
from paperreed.modules.translation.service import TranslationService


@dataclass(slots=True)
class ServiceContainer:
    settings: Settings
    engine: Engine
    session_factory: sessionmaker[Session]
    storage: TenantStorage
    model_gateway: ModelGatewayProtocol
    identity: IdentityService
    tasks: TaskService
    anchoring: AnchoringService
    ingestion: IngestionService
    library: LibraryService
    projects: ProjectService
    parsing: ParsingService
    indexing: IndexService
    retrieval: RetrievalService
    agent: AgentService
    answer: AnswerService
    chat: ChatService
    summary: SummaryService
    notes: NoteService
    translation: TranslationService
    evaluation: EvaluationService

    def check_database(self) -> bool:
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except Exception:
            return False

    def is_maintenance_read_only(self) -> bool:
        return is_maintenance_read_only(self.engine)

    def check_storage_writable(self) -> bool:
        try:
            self.settings.data_dir.mkdir(parents=True, exist_ok=True)
            probe = self.settings.data_dir / ".health_probe"
            probe.write_bytes(b"ok")
            probe.unlink(missing_ok=True)
            return True
        except Exception:
            return False

    def get_ops_task_counts(self) -> dict[str, int]:
        try:
            with self.engine.connect() as conn:
                rows = conn.execute(text("SELECT status, cnt FROM ops_task_stats()")).fetchall()
            return {str(r[0]): int(r[1]) for r in rows}
        except Exception:
            return {}

    def dispose(self) -> None:
        self.engine.dispose()


def build_container(
    settings: Settings,
    *,
    model_http_transport: httpx.AsyncBaseTransport | None = None,
    arxiv_http_transport: httpx.AsyncBaseTransport | None = None,
    l1_http_transport: httpx.AsyncBaseTransport | None = None,
    model_gateway: ModelGatewayProtocol | None = None,
    arxiv_throttle_seconds: float = 3.0,
    l1_poll_interval_sec: float = 2.0,
) -> ServiceContainer:
    engine = build_engine(settings.database_url)
    session_factory = build_session_factory(engine)
    storage = TenantStorage(settings.data_dir)
    gateway: ModelGatewayProtocol = model_gateway or HttpModelGateway(
        allow_private=settings.outbound_allow_private,
        transport=model_http_transport,
    )
    identity = IdentityService(
        session_factory=session_factory,
        settings=settings,
        storage=storage,
        http_transport=model_http_transport,
    )
    tasks = TaskService(session_factory=session_factory)
    ingestion = IngestionService(
        session_factory=session_factory,
        settings=settings,
        storage=storage,
        identity_service=identity,
        task_service=tasks,
        arxiv_transport=arxiv_http_transport,
        arxiv_throttle_seconds=arxiv_throttle_seconds,
    )
    library = LibraryService(
        session_factory=session_factory,
        storage=storage,
        identity_service=identity,
    )
    projects = ProjectService(
        session_factory=session_factory,
        storage=storage,
        identity_service=identity,
        library_service=library,
    )
    anchoring = AnchoringService(
        session_factory=session_factory,
        storage=storage,
        identity_service=identity,
        library_service=library,
    )
    parsing = ParsingService(
        session_factory=session_factory,
        storage=storage,
        identity_service=identity,
        library_service=library,
        task_service=tasks,
        anchoring_service=anchoring,
        allow_private=settings.outbound_allow_private,
        l1_http_transport=l1_http_transport or model_http_transport,
        l1_poll_interval_sec=l1_poll_interval_sec,
    )
    anchoring.set_block_loader(
        lambda actor, rev_id: [
            ResolvableBlock(
                block_id=b.id,
                page_no=b.page_no,
                order_index=b.order_index,
                bbox=list(b.bbox),
                text_en=b.text_en,
            )
            for b in parsing.get_blocks_for_revision(actor, rev_id)
        ]
    )
    indexing = IndexService(
        session_factory=session_factory,
        identity_service=identity,
        library_service=library,
        parsing_service=parsing,
        task_service=tasks,
        model_gateway=gateway,
    )
    retrieval = RetrievalService(
        session_factory=session_factory,
        identity_service=identity,
        index_service=indexing,
        parsing_service=parsing,
        model_gateway=gateway,
    )
    scope_resolver = ScopeResolver(
        identity_service=identity,
        library_service=library,
        index_service=indexing,
        project_service=projects,
    )
    summary = SummaryService(
        session_factory=session_factory,
        identity_service=identity,
        library_service=library,
        parsing_service=parsing,
        anchoring_service=anchoring,
        task_service=tasks,
        model_gateway=gateway,
    )
    notes = NoteService(
        session_factory=session_factory,
        storage=storage,
        identity_service=identity,
        library_service=library,
    )
    translation = TranslationService(
        session_factory=session_factory,
        storage=storage,
        identity_service=identity,
        library_service=library,
        parsing_service=parsing,
        anchoring_service=anchoring,
        task_service=tasks,
        model_gateway=gateway,
    )
    parsing.set_on_revision_published(translation.on_revision_published)
    agent = AgentService(
        identity_service=identity,
        retrieval_service=retrieval,
        library_service=library,
        parsing_service=parsing,
        anchoring_service=anchoring,
        note_service=notes,
        summary_service=summary,
        project_service=projects,
        model_gateway=gateway,
    )
    answer = AnswerService(
        identity_service=identity,
        retrieval_service=retrieval,
        model_gateway=gateway,
        agent_service=agent,
    )
    chat = ChatService(
        session_factory=session_factory,
        library_service=library,
        scope_resolver=scope_resolver,
        answer_service=answer,
        anchoring_service=anchoring,
        project_service=projects,
        note_service=notes,
    )
    evaluation = EvaluationService(
        session_factory=session_factory,
        identity_service=identity,
        ingestion_service=ingestion,
        library_service=library,
        parsing_service=parsing,
        indexing_service=indexing,
        retrieval_service=retrieval,
        answer_service=answer,
        anchoring_service=anchoring,
        model_gateway=gateway,
    )
    return ServiceContainer(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        storage=storage,
        model_gateway=gateway,
        identity=identity,
        tasks=tasks,
        anchoring=anchoring,
        ingestion=ingestion,
        library=library,
        projects=projects,
        parsing=parsing,
        indexing=indexing,
        retrieval=retrieval,
        agent=agent,
        answer=answer,
        chat=chat,
        summary=summary,
        notes=notes,
        translation=translation,
        evaluation=evaluation,
    )
