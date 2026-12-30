from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, func, select

from paperreed.core.db import TenantSession
from paperreed.modules.projects.models import ProjectDocumentModel, ProjectModel


class ProjectsRepo:
    def list_projects(
        self, ts: TenantSession, *, include_archived: bool = False
    ) -> list[tuple[ProjectModel, int]]:
        count_sub = (
            select(
                ProjectDocumentModel.project_id.label("project_id"),
                func.count(ProjectDocumentModel.doc_id).label("cnt"),
            )
            .where(ProjectDocumentModel.user_id == ts.actor.user_id)
            .group_by(ProjectDocumentModel.project_id)
            .subquery()
        )
        stmt = (
            select(ProjectModel, func.coalesce(count_sub.c.cnt, 0))
            .outerjoin(count_sub, ProjectModel.id == count_sub.c.project_id)
            .where(ProjectModel.user_id == ts.actor.user_id)
        )
        if not include_archived:
            stmt = stmt.where(ProjectModel.is_archived.is_(False))
        stmt = stmt.order_by(ProjectModel.updated_at.desc(), ProjectModel.id.desc())
        return [(row[0], int(row[1])) for row in ts.raw.execute(stmt).all()]

    def get_project(self, ts: TenantSession, project_id: UUID) -> ProjectModel | None:
        stmt = select(ProjectModel).where(
            ProjectModel.user_id == ts.actor.user_id,
            ProjectModel.id == project_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def get_project_for_update(self, ts: TenantSession, project_id: UUID) -> ProjectModel | None:
        stmt = (
            select(ProjectModel)
            .where(
                ProjectModel.user_id == ts.actor.user_id,
                ProjectModel.id == project_id,
            )
            .with_for_update()
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def insert_project(self, ts: TenantSession, row: ProjectModel) -> ProjectModel:
        ts.raw.add(row)
        ts.raw.flush()
        return row

    def delete_project(self, ts: TenantSession, row: ProjectModel) -> None:
        ts.raw.delete(row)
        ts.raw.flush()

    def list_members(self, ts: TenantSession, project_id: UUID) -> list[ProjectDocumentModel]:
        stmt = (
            select(ProjectDocumentModel)
            .where(
                ProjectDocumentModel.user_id == ts.actor.user_id,
                ProjectDocumentModel.project_id == project_id,
            )
            .order_by(ProjectDocumentModel.added_at.asc(), ProjectDocumentModel.doc_id.asc())
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def replace_members(
        self,
        ts: TenantSession,
        *,
        project_id: UUID,
        members: list[tuple[UUID, str]],
        now: datetime,
    ) -> list[ProjectDocumentModel]:
        existing = {m.doc_id: m for m in self.list_members(ts, project_id)}
        ts.raw.execute(
            delete(ProjectDocumentModel).where(
                ProjectDocumentModel.user_id == ts.actor.user_id,
                ProjectDocumentModel.project_id == project_id,
            )
        )
        inserted: list[ProjectDocumentModel] = []
        for doc_id, role in members:
            prev = existing.get(doc_id)
            row = ProjectDocumentModel(
                user_id=ts.actor.user_id,
                project_id=project_id,
                doc_id=doc_id,
                citation_role=role,
                added_at=prev.added_at if prev is not None else now,
            )
            ts.raw.add(row)
            inserted.append(row)
        ts.raw.flush()
        return inserted
