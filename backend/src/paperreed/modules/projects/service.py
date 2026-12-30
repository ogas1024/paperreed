from __future__ import annotations

import re
import shutil
from typing import cast
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from paperreed.core.db import Actor, open_tenant_session
from paperreed.core.naming import sanitize_filename_prefix
from paperreed.core.storage import DomainError, TenantStorage, new_id, utc_now
from paperreed.modules.identity.service import IdentityService
from paperreed.modules.library.schemas import DocumentDTO
from paperreed.modules.library.service import LibraryService
from paperreed.modules.projects.models import ProjectModel
from paperreed.modules.projects.repo import ProjectsRepo
from paperreed.modules.projects.schemas import (
    CitationRole,
    ProjectCreateRequest,
    ProjectDetailResponse,
    ProjectDocumentsPutRequest,
    ProjectDTO,
    ProjectListResponse,
    ProjectMemberDTO,
    ProjectRecommendationResponse,
    ProjectUpdateRequest,
    RecommendedPaperCandidateDTO,
)

_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]{1,2}")


def _make_project_slug(name: str, project_id: UUID) -> str:
    prefix = sanitize_filename_prefix(name, max_bytes=48)
    return f"{prefix}--{str(project_id)[:8]}"


def _to_project_dto(row: ProjectModel, *, doc_count: int = 0) -> ProjectDTO:
    return ProjectDTO(
        id=row.id,
        storage_slug=row.storage_slug,
        name=row.name,
        instructions_md=row.instructions_md,
        is_archived=row.is_archived,
        document_count=doc_count,
        revision=row.revision,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _score_candidate(query: str, doc: DocumentDTO) -> tuple[float, list[str]]:
    tokens = {t.lower() for t in _TOKEN_RE.findall(query) if len(t) >= 2}
    if not tokens:
        return 0.1, ["位于个人文献库且尚未加入当前项目"]
    haystack_title = f"{doc.title} {doc.title_zh or ''}".lower()
    haystack_meta = (
        f"{doc.abstract or ''} {doc.ai_brief_zh or ''} {doc.venue or ''} {doc.quick_note or ''}"
    ).lower()
    title_hits = [t for t in tokens if t in haystack_title]
    meta_hits = [t for t in tokens if t in haystack_meta and t not in title_hits]
    score = len(title_hits) * 2.5 + len(meta_hits) * 1.0
    if score <= 0:
        return 0.0, []
    reasons: list[str] = []
    if title_hits:
        reasons.append(f"标题匹配关键词：{', '.join(sorted(title_hits)[:4])}")
    if meta_hits:
        reasons.append(f"摘要/速览匹配：{', '.join(sorted(meta_hits)[:4])}")
    return round(score / max(len(tokens), 1), 4), reasons


class ProjectService:
    """PRJ-001 Research Project workspace & explicit candidate recommendation."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        storage: TenantStorage,
        identity_service: IdentityService,
        library_service: LibraryService,
    ) -> None:
        self._factory = session_factory
        self._storage = storage
        self._identity = identity_service
        self._library = library_service
        self._repo = ProjectsRepo()

    def list_projects(self, actor: Actor, *, include_archived: bool = False) -> ProjectListResponse:
        with open_tenant_session(self._factory, actor) as ts:
            rows = self._repo.list_projects(ts, include_archived=include_archived)
            return ProjectListResponse(items=[_to_project_dto(p, doc_count=cnt) for p, cnt in rows])

    def create_project(self, actor: Actor, req: ProjectCreateRequest) -> ProjectDetailResponse:
        name = req.name.strip()
        if not name:
            raise DomainError("INVALID_NAME", "项目名称不能为空", status_code=400)
        now = utc_now()
        pid = new_id()
        slug = _make_project_slug(name, pid)

        unique_doc_ids = list(dict.fromkeys(req.doc_ids))
        if unique_doc_ids:
            found = self._library.get_documents_by_ids(actor, unique_doc_ids)
            found_ids = {d.id for d in found if d.trashed_at is None}
            missing = [did for did in unique_doc_ids if did not in found_ids]
            if missing:
                raise DomainError("NOT_FOUND", f"文献不存在或已移入回收站: {missing[0]}", 404)

        with open_tenant_session(self._factory, actor) as ts:
            row = ProjectModel(
                id=pid,
                user_id=actor.user_id,
                storage_slug=slug,
                name=name,
                instructions_md=req.instructions_md,
                is_archived=False,
                revision=1,
                created_at=now,
                updated_at=now,
            )
            self._repo.insert_project(ts, row)
            if unique_doc_ids:
                self._repo.replace_members(
                    ts,
                    project_id=pid,
                    members=[(did, "research_material") for did in unique_doc_ids],
                    now=now,
                )
        return self.get_project_detail(actor, pid)

    def get_project(self, actor: Actor, project_id: UUID) -> ProjectDTO:
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_project(ts, project_id)
            if row is None:
                raise DomainError("NOT_FOUND", "Project not found", status_code=404)
            members = self._repo.list_members(ts, project_id)
            return _to_project_dto(row, doc_count=len(members))

    def get_project_detail(self, actor: Actor, project_id: UUID) -> ProjectDetailResponse:
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_project(ts, project_id)
            if row is None:
                raise DomainError("NOT_FOUND", "Project not found", status_code=404)
            member_rows = self._repo.list_members(ts, project_id)
            proj_dto = _to_project_dto(row, doc_count=len(member_rows))

        doc_ids = [m.doc_id for m in member_rows]
        docs = self._library.get_documents_by_ids(actor, doc_ids)
        by_id = {d.id: d for d in docs}

        members: list[ProjectMemberDTO] = []
        for m in member_rows:
            d = by_id.get(m.doc_id)
            if d is None:
                continue
            members.append(
                ProjectMemberDTO(
                    doc_id=d.id,
                    citation_role=cast(CitationRole, m.citation_role),
                    added_at=m.added_at,
                    title=d.title,
                    title_zh=d.title_zh,
                    authors=list(d.authors),
                    year=d.year,
                    venue=d.venue,
                    citation_key=d.citation_key,
                    ai_brief_zh=d.ai_brief_zh,
                    read_status=d.read_status,
                    is_trashed=d.trashed_at is not None,
                    is_archived=d.is_archived,
                )
            )
        return ProjectDetailResponse(project=proj_dto, members=members)

    def update_project(
        self,
        actor: Actor,
        project_id: UUID,
        req: ProjectUpdateRequest,
        *,
        if_match: int | None = None,
    ) -> ProjectDTO:
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_project_for_update(ts, project_id)
            if row is None:
                raise DomainError("NOT_FOUND", "Project not found", status_code=404)
            if if_match is not None and row.revision != if_match:
                raise DomainError("REVISION_CONFLICT", "Project was modified concurrently", 409)
            if req.name is not None:
                name = req.name.strip()
                if not name:
                    raise DomainError("INVALID_NAME", "项目名称不能为空", status_code=400)
                row.name = name
            if req.instructions_md is not None:
                row.instructions_md = req.instructions_md
            if req.is_archived is not None:
                row.is_archived = req.is_archived
            row.revision += 1
            row.updated_at = utc_now()
            ts.raw.flush()
            members = self._repo.list_members(ts, project_id)
            return _to_project_dto(row, doc_count=len(members))

    def delete_project(self, actor: Actor, project_id: UUID) -> None:
        """Delete project, its project-scoped notes & sessions; NEVER delete library documents."""
        storage_dir = self._identity.get_user_storage_dir(actor.user_id)
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_project_for_update(ts, project_id)
            if row is None:
                raise DomainError("NOT_FOUND", "Project not found", status_code=404)
            slug = row.storage_slug
            self._repo.delete_project(ts, row)
        try:
            proj_dir = self._storage.resolve_safe_path(storage_dir, f"projects/{slug}")
            if proj_dir.is_dir():
                shutil.rmtree(proj_dir, ignore_errors=True)
        except DomainError:
            pass

    def set_project_documents(
        self, actor: Actor, project_id: UUID, req: ProjectDocumentsPutRequest
    ) -> ProjectDetailResponse:
        seen: set[UUID] = set()
        deduped: list[tuple[UUID, str]] = []
        for item in req.members:
            if item.doc_id not in seen:
                seen.add(item.doc_id)
                deduped.append((item.doc_id, item.citation_role))

        if deduped:
            doc_ids = [did for did, _ in deduped]
            found = self._library.get_documents_by_ids(actor, doc_ids)
            found_ids = {d.id for d in found}
            for did in doc_ids:
                if did not in found_ids:
                    raise DomainError("NOT_FOUND", f"Document not found: {did}", status_code=404)

        now = utc_now()
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_project_for_update(ts, project_id)
            if row is None:
                raise DomainError("NOT_FOUND", "Project not found", status_code=404)
            self._repo.replace_members(ts, project_id=project_id, members=deduped, now=now)
            row.revision += 1
            row.updated_at = now
            ts.raw.flush()
        return self.get_project_detail(actor, project_id)

    def get_project_member_doc_ids(self, actor: Actor, project_id: UUID) -> list[UUID]:
        """Cross-module helper used by ScopeResolver and Agent tools."""
        with open_tenant_session(self._factory, actor) as ts:
            row = self._repo.get_project(ts, project_id)
            if row is None:
                raise DomainError("NOT_FOUND", "Project not found", status_code=404)
            members = self._repo.list_members(ts, project_id)
            return [m.doc_id for m in members]

    def recommend_library_papers(
        self,
        actor: Actor,
        *,
        project_id: UUID | None = None,
        topic: str | None = None,
        top_k: int = 5,
    ) -> ProjectRecommendationResponse:
        """Explicit user-authorized library candidate recommendation (PRJ-001 / V10)."""
        exclude_ids: set[UUID] = set()
        query_parts: list[str] = []
        effective_project_id = project_id

        if project_id is not None:
            proj = self.get_project(actor, project_id)
            member_ids = self.get_project_member_doc_ids(actor, project_id)
            exclude_ids.update(member_ids)
            if topic and topic.strip():
                query_parts.append(topic.strip())
            else:
                query_parts.append(proj.name)
                if proj.instructions_md.strip():
                    query_parts.append(proj.instructions_md.strip()[:400])
        elif topic and topic.strip():
            query_parts.append(topic.strip())
        else:
            raise DomainError("INVALID_REQUEST", "请提供推荐主题或项目 ID", status_code=400)

        query_used = " ".join(query_parts).strip()
        all_docs = self._library.list_all_active_documents(actor)

        scored: list[tuple[float, DocumentDTO, str]] = []
        for doc in all_docs:
            if doc.id in exclude_ids or doc.trashed_at is not None:
                continue
            sc, reasons = _score_candidate(query_used, doc)
            if sc > 0:
                rationale = "；".join(reasons) if reasons else "与当前研究主题相关"
                scored.append((sc, doc, rationale))

        scored.sort(key=lambda x: (-x[0], -(x[1].year or 0), x[1].title))
        top_items = scored[: max(1, min(top_k, 20))]

        return ProjectRecommendationResponse(
            project_id=effective_project_id or new_id(),
            query_used=query_used,
            candidates=[
                RecommendedPaperCandidateDTO(
                    doc_id=d.id,
                    title=d.title,
                    title_zh=d.title_zh,
                    authors=list(d.authors),
                    year=d.year,
                    venue=d.venue,
                    ai_brief_zh=d.ai_brief_zh,
                    score=sc,
                    rationale=rationale,
                )
                for sc, d, rationale in top_items
            ],
        )
