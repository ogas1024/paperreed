from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import String, cast, or_, select

from thesis.core.db import TenantSession
from thesis.modules.library.models import DocumentModel, ImportItemModel


class LibraryRepo:
    def get_document(self, ts: TenantSession, doc_id: UUID) -> DocumentModel | None:
        stmt = select(DocumentModel).where(
            DocumentModel.user_id == ts.actor.user_id,
            DocumentModel.id == doc_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def list_documents_by_ids(self, ts: TenantSession, doc_ids: list[UUID]) -> list[DocumentModel]:
        if not doc_ids:
            return []
        stmt = select(DocumentModel).where(
            DocumentModel.user_id == ts.actor.user_id,
            DocumentModel.id.in_(doc_ids),
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def list_all_active_documents(self, ts: TenantSession) -> list[DocumentModel]:
        stmt = (
            select(DocumentModel)
            .where(
                DocumentModel.user_id == ts.actor.user_id,
                DocumentModel.lifecycle == "active",
                DocumentModel.trashed_at.is_(None),
            )
            .order_by(DocumentModel.created_at.asc(), DocumentModel.id.asc())
        )
        return list(ts.raw.execute(stmt).scalars().all())

    def get_document_for_update(self, ts: TenantSession, doc_id: UUID) -> DocumentModel | None:
        stmt = (
            select(DocumentModel)
            .where(DocumentModel.user_id == ts.actor.user_id, DocumentModel.id == doc_id)
            .with_for_update()
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def find_by_sha256(self, ts: TenantSession, sha256: bytes) -> DocumentModel | None:
        stmt = select(DocumentModel).where(
            DocumentModel.user_id == ts.actor.user_id,
            DocumentModel.file_sha256 == sha256,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def find_by_arxiv_id(self, ts: TenantSession, arxiv_id: str) -> DocumentModel | None:
        stmt = select(DocumentModel).where(
            DocumentModel.user_id == ts.actor.user_id,
            DocumentModel.arxiv_id == arxiv_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def list_citation_keys(self, ts: TenantSession) -> set[str]:
        rows = ts.raw.execute(
            select(DocumentModel.citation_key).where(DocumentModel.user_id == ts.actor.user_id)
        ).scalars()
        return set(rows.all())

    def insert_document(self, ts: TenantSession, doc: DocumentModel) -> DocumentModel:
        ts.raw.add(doc)
        ts.raw.flush()
        return doc

    def get_import_item_by_request_key(
        self, ts: TenantSession, request_key: str
    ) -> ImportItemModel | None:
        stmt = select(ImportItemModel).where(
            ImportItemModel.user_id == ts.actor.user_id,
            ImportItemModel.request_key == request_key,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def insert_import_item(self, ts: TenantSession, item: ImportItemModel) -> ImportItemModel:
        ts.raw.add(item)
        ts.raw.flush()
        return item

    def list_documents(
        self,
        ts: TenantSession,
        *,
        q: str | None = None,
        read_status: str | None = None,
        is_starred: bool | None = None,
        is_archived: bool = False,
        trashed: bool = False,
        cursor_updated_at: datetime | None = None,
        limit: int = 50,
    ) -> list[DocumentModel]:
        stmt = select(DocumentModel).where(
            DocumentModel.user_id == ts.actor.user_id,
            DocumentModel.lifecycle == "active",
        )
        if trashed:
            stmt = stmt.where(DocumentModel.trashed_at.is_not(None))
        else:
            stmt = stmt.where(
                DocumentModel.trashed_at.is_(None),
                DocumentModel.is_archived.is_(is_archived),
            )
        if read_status is not None:
            stmt = stmt.where(DocumentModel.read_status == read_status)
        if is_starred is not None:
            stmt = stmt.where(DocumentModel.is_starred.is_(is_starred))
        if cursor_updated_at is not None:
            stmt = stmt.where(DocumentModel.updated_at < cursor_updated_at)
        if q and q.strip():
            like = f"%{q.strip()}%"
            stmt = stmt.where(
                or_(
                    DocumentModel.title.ilike(like),
                    DocumentModel.title_zh.ilike(like),
                    cast(DocumentModel.authors_json, String).ilike(like),
                    cast(DocumentModel.year, String).ilike(like),
                    DocumentModel.venue.ilike(like),
                    DocumentModel.doi.ilike(like),
                    DocumentModel.arxiv_id.ilike(like),
                    DocumentModel.citation_key.ilike(like),
                    DocumentModel.quick_note.ilike(like),
                    cast(DocumentModel.links_json, String).ilike(like),
                )
            )
        stmt = stmt.order_by(DocumentModel.updated_at.desc(), DocumentModel.id.desc()).limit(
            limit + 1
        )
        return list(ts.raw.execute(stmt).scalars().all())
