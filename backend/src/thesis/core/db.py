from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    """Shared SQLAlchemy declarative base for all ORM models."""


@dataclass(frozen=True, slots=True)
class Actor:
    """Authenticated tenant identity; only constructed by auth middleware or task scheduler."""

    user_id: UUID
    role: Literal["admin", "user"]
    session_epoch: int


class TenantSession:
    """Wrapper ensuring every DB transaction sets app.user_id for PostgreSQL RLS."""

    def __init__(self, session: Session, actor: Actor) -> None:
        self._session = session
        self._actor = actor

    @property
    def actor(self) -> Actor:
        return self._actor

    @property
    def raw(self) -> Session:
        return self._session


def build_engine(database_url: str) -> Engine:
    return create_engine(database_url, pool_pre_ping=True, future=True)


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


@contextmanager
def open_tenant_session(
    factory: sessionmaker[Session],
    actor: Actor,
) -> Generator[TenantSession]:
    with factory() as session, session.begin():
        session.execute(
            text("SELECT set_config('app.user_id', :uid, true)"),
            {"uid": str(actor.user_id)},
        )
        yield TenantSession(session=session, actor=actor)


@contextmanager
def open_system_session(factory: sessionmaker[Session]) -> Generator[Session]:
    """Session without tenant context: ONLY for identity tables and SECURITY DEFINER ops."""
    with factory() as session, session.begin():
        yield session
