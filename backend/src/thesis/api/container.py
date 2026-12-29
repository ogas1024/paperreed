from __future__ import annotations

from dataclasses import dataclass

import httpx
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from thesis.core.config import Settings
from thesis.core.db import build_engine, build_session_factory
from thesis.core.storage import TenantStorage
from thesis.modules.identity.service import IdentityService
from thesis.modules.library.service import IngestionService, LibraryService
from thesis.modules.parsing.service import ParsingService
from thesis.modules.tasks.service import TaskService


@dataclass(slots=True)
class ServiceContainer:
    settings: Settings
    engine: Engine
    session_factory: sessionmaker[Session]
    storage: TenantStorage
    identity: IdentityService
    tasks: TaskService
    ingestion: IngestionService
    library: LibraryService
    parsing: ParsingService

    def check_database(self) -> bool:
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except Exception:
            return False

    def dispose(self) -> None:
        self.engine.dispose()


def build_container(
    settings: Settings,
    *,
    model_http_transport: httpx.AsyncBaseTransport | None = None,
    arxiv_http_transport: httpx.AsyncBaseTransport | None = None,
    arxiv_throttle_seconds: float = 3.0,
) -> ServiceContainer:
    engine = build_engine(settings.database_url)
    session_factory = build_session_factory(engine)
    storage = TenantStorage(settings.data_dir)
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
    parsing = ParsingService(
        session_factory=session_factory,
        storage=storage,
        identity_service=identity,
        library_service=library,
        task_service=tasks,
    )
    return ServiceContainer(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        storage=storage,
        identity=identity,
        tasks=tasks,
        ingestion=ingestion,
        library=library,
        parsing=parsing,
    )
