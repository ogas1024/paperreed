from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from paperreed.core.db import Base


class ProjectModel(Base):
    __tablename__ = "projects"
    __table_args__ = (
        UniqueConstraint("user_id", "id"),
        UniqueConstraint("user_id", "storage_slug"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    storage_slug: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    instructions_md: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProjectDocumentModel(Base):
    __tablename__ = "project_documents"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "project_id"], ["projects.user_id", "projects.id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["user_id", "doc_id"], ["documents.user_id", "documents.id"], ondelete="CASCADE"
        ),
        Index("idx_project_documents_doc", "user_id", "doc_id"),
    )

    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    doc_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    citation_role: Mapped[str] = mapped_column(Text, nullable=False, default="research_material")
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
