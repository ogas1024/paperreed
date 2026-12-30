from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import String, cast, delete, exists, func, or_, select, text, update

from paperreed.core.db import TenantSession
from paperreed.modules.library.models import (
    DocumentFolderModel,
    DocumentModel,
    DocumentTagModel,
    FolderModel,
    ImportItemModel,
    TagModel,
)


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
        search_scope: str = "all",
        folder_id: UUID | None = None,
        tag_id: UUID | None = None,
        unclassified: bool = False,
        recent: bool = False,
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
        if folder_id is not None:
            stmt = stmt.where(
                exists(
                    select(1).where(
                        DocumentFolderModel.user_id == ts.actor.user_id,
                        DocumentFolderModel.folder_id == folder_id,
                        DocumentFolderModel.doc_id == DocumentModel.id,
                    )
                )
            )
        if tag_id is not None:
            stmt = stmt.where(
                exists(
                    select(1).where(
                        DocumentTagModel.user_id == ts.actor.user_id,
                        DocumentTagModel.tag_id == tag_id,
                        DocumentTagModel.doc_id == DocumentModel.id,
                    )
                )
            )
        if unclassified:
            stmt = stmt.where(
                ~exists(
                    select(1).where(
                        DocumentFolderModel.user_id == ts.actor.user_id,
                        DocumentFolderModel.doc_id == DocumentModel.id,
                    )
                )
            )
        if recent:
            stmt = stmt.where(
                or_(
                    DocumentModel.last_opened_at.is_not(None),
                    DocumentModel.read_status == "reading",
                )
            )
        if read_status is not None:
            stmt = stmt.where(DocumentModel.read_status == read_status)
        if is_starred is not None:
            stmt = stmt.where(DocumentModel.is_starred.is_(is_starred))
        if cursor_updated_at is not None:
            stmt = stmt.where(DocumentModel.updated_at < cursor_updated_at)
        if q and q.strip():
            like = f"%{q.strip()}%"
            meta_cond = or_(
                DocumentModel.title.ilike(like),
                DocumentModel.title_zh.ilike(like),
                cast(DocumentModel.authors_json, String).ilike(like),
                cast(DocumentModel.year, String).ilike(like),
                DocumentModel.venue.ilike(like),
                DocumentModel.doi.ilike(like),
                DocumentModel.arxiv_id.ilike(like),
                DocumentModel.citation_key.ilike(like),
                DocumentModel.abstract.ilike(like),
                DocumentModel.ai_brief_zh.ilike(like),
                DocumentModel.quick_note.ilike(like),
                cast(DocumentModel.links_json, String).ilike(like),
            )
            if search_scope == "metadata":
                stmt = stmt.where(meta_cond)
            elif search_scope == "summary":
                stmt = stmt.where(
                    or_(
                        DocumentModel.ai_brief_zh.ilike(like),
                        text(
                            "EXISTS (SELECT 1 FROM ai_summaries s "
                            "WHERE s.user_id = documents.user_id AND s.doc_id = documents.id "
                            "AND (s.abstract_md ILIKE :like OR s.contributions_md ILIKE :like "
                            "OR s.method_md ILIKE :like OR s.experiments_md ILIKE :like "
                            "OR s.takeaways_md ILIKE :like))"
                        ).bindparams(like=like),
                    )
                )
            elif search_scope == "notes":
                stmt = stmt.where(
                    text(
                        "EXISTS (SELECT 1 FROM markdown_notes n "
                        "WHERE n.user_id = documents.user_id AND n.doc_id = documents.id "
                        "AND (n.title ILIKE :like OR n.search_text ILIKE :like))"
                    ).bindparams(like=like)
                )
            elif search_scope == "annotations":
                stmt = stmt.where(
                    text(
                        "EXISTS (SELECT 1 FROM annotations a "
                        "JOIN anchors an ON an.user_id = a.user_id AND an.id = a.anchor_id "
                        "WHERE a.user_id = documents.user_id AND a.doc_id = documents.id "
                        "AND (a.comment_md ILIKE :like OR an.text_quote ILIKE :like))"
                    ).bindparams(like=like)
                )
            elif search_scope == "fulltext":
                stmt = stmt.where(
                    text(
                        "EXISTS (SELECT 1 FROM document_blocks b "
                        "WHERE b.user_id = documents.user_id AND b.doc_id = documents.id "
                        "AND b.revision_id = documents.active_revision_id "
                        "AND b.text_en ILIKE :like)"
                    ).bindparams(like=like)
                )
            elif search_scope == "sessions":
                stmt = stmt.where(
                    text(
                        "EXISTS (SELECT 1 FROM chat_sessions cs "
                        "JOIN chat_messages cm ON cm.user_id = cs.user_id "
                        "AND cm.session_id = cs.id "
                        "WHERE cs.user_id = documents.user_id AND cs.is_ephemeral = false "
                        "AND cs.doc_id = documents.id "
                        "AND (cs.title ILIKE :like OR cm.content_md ILIKE :like))"
                    ).bindparams(like=like)
                )
            else:
                stmt = stmt.where(
                    or_(
                        meta_cond,
                        text(
                            "EXISTS (SELECT 1 FROM markdown_notes n "
                            "WHERE n.user_id = documents.user_id AND n.doc_id = documents.id "
                            "AND (n.title ILIKE :like OR n.search_text ILIKE :like))"
                        ).bindparams(like=like),
                        text(
                            "EXISTS (SELECT 1 FROM annotations a "
                            "WHERE a.user_id = documents.user_id AND a.doc_id = documents.id "
                            "AND a.comment_md ILIKE :like)"
                        ).bindparams(like=like),
                        text(
                            "EXISTS (SELECT 1 FROM document_blocks b "
                            "WHERE b.user_id = documents.user_id AND b.doc_id = documents.id "
                            "AND b.revision_id = documents.active_revision_id "
                            "AND b.text_en ILIKE :like)"
                        ).bindparams(like=like),
                    )
                )
        if recent:
            stmt = stmt.order_by(
                DocumentModel.last_opened_at.desc().nullslast(),
                DocumentModel.updated_at.desc(),
                DocumentModel.id.desc(),
            )
        else:
            stmt = stmt.order_by(DocumentModel.updated_at.desc(), DocumentModel.id.desc())
        stmt = stmt.limit(limit + 1)
        return list(ts.raw.execute(stmt).scalars().all())

    # --- Folders & Tags ---

    def list_folders(self, ts: TenantSession) -> list[tuple[FolderModel, int]]:
        count_sub = (
            select(
                DocumentFolderModel.folder_id.label("folder_id"),
                func.count(DocumentFolderModel.doc_id).label("cnt"),
            )
            .join(
                DocumentModel,
                (DocumentModel.user_id == DocumentFolderModel.user_id)
                & (DocumentModel.id == DocumentFolderModel.doc_id),
            )
            .where(
                DocumentFolderModel.user_id == ts.actor.user_id,
                DocumentModel.lifecycle == "active",
                DocumentModel.trashed_at.is_(None),
            )
            .group_by(DocumentFolderModel.folder_id)
            .subquery()
        )
        stmt = (
            select(FolderModel, func.coalesce(count_sub.c.cnt, 0))
            .outerjoin(count_sub, FolderModel.id == count_sub.c.folder_id)
            .where(FolderModel.user_id == ts.actor.user_id)
            .order_by(FolderModel.sort_order.asc(), FolderModel.name.asc(), FolderModel.id.asc())
        )
        return [(row[0], int(row[1])) for row in ts.raw.execute(stmt).all()]

    def get_folder(self, ts: TenantSession, folder_id: UUID) -> FolderModel | None:
        stmt = select(FolderModel).where(
            FolderModel.user_id == ts.actor.user_id,
            FolderModel.id == folder_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def find_folder_by_parent_name(
        self, ts: TenantSession, parent_id: UUID | None, name: str
    ) -> FolderModel | None:
        stmt = select(FolderModel).where(
            FolderModel.user_id == ts.actor.user_id,
            FolderModel.name == name,
        )
        if parent_id is None:
            stmt = stmt.where(FolderModel.parent_id.is_(None))
        else:
            stmt = stmt.where(FolderModel.parent_id == parent_id)
        return ts.raw.execute(stmt).scalar_one_or_none()

    def insert_folder(self, ts: TenantSession, folder: FolderModel) -> FolderModel:
        ts.raw.add(folder)
        ts.raw.flush()
        return folder

    def reparent_child_folders(
        self, ts: TenantSession, *, old_parent_id: UUID, new_parent_id: UUID | None
    ) -> None:
        ts.raw.execute(
            update(FolderModel)
            .where(
                FolderModel.user_id == ts.actor.user_id,
                FolderModel.parent_id == old_parent_id,
            )
            .values(parent_id=new_parent_id)
        )

    def delete_folder(self, ts: TenantSession, folder: FolderModel) -> None:
        ts.raw.execute(
            delete(DocumentFolderModel).where(
                DocumentFolderModel.user_id == ts.actor.user_id,
                DocumentFolderModel.folder_id == folder.id,
            )
        )
        ts.raw.delete(folder)
        ts.raw.flush()

    def list_folder_ids_for_docs(
        self, ts: TenantSession, doc_ids: list[UUID]
    ) -> dict[UUID, list[UUID]]:
        if not doc_ids:
            return {}
        stmt = select(DocumentFolderModel.doc_id, DocumentFolderModel.folder_id).where(
            DocumentFolderModel.user_id == ts.actor.user_id,
            DocumentFolderModel.doc_id.in_(doc_ids),
        )
        out: dict[UUID, list[UUID]] = {}
        for did, fid in ts.raw.execute(stmt).all():
            out.setdefault(did, []).append(fid)
        return out

    def replace_document_folders(
        self, ts: TenantSession, *, doc_id: UUID, folder_ids: list[UUID], now: datetime
    ) -> None:
        ts.raw.execute(
            delete(DocumentFolderModel).where(
                DocumentFolderModel.user_id == ts.actor.user_id,
                DocumentFolderModel.doc_id == doc_id,
            )
        )
        for fid in folder_ids:
            ts.raw.add(
                DocumentFolderModel(
                    user_id=ts.actor.user_id,
                    folder_id=fid,
                    doc_id=doc_id,
                    created_at=now,
                )
            )
        ts.raw.flush()

    def list_tags(self, ts: TenantSession) -> list[tuple[TagModel, int]]:
        count_sub = (
            select(
                DocumentTagModel.tag_id.label("tag_id"),
                func.count(DocumentTagModel.doc_id).label("cnt"),
            )
            .join(
                DocumentModel,
                (DocumentModel.user_id == DocumentTagModel.user_id)
                & (DocumentModel.id == DocumentTagModel.doc_id),
            )
            .where(
                DocumentTagModel.user_id == ts.actor.user_id,
                DocumentModel.lifecycle == "active",
                DocumentModel.trashed_at.is_(None),
            )
            .group_by(DocumentTagModel.tag_id)
            .subquery()
        )
        stmt = (
            select(TagModel, func.coalesce(count_sub.c.cnt, 0))
            .outerjoin(count_sub, TagModel.id == count_sub.c.tag_id)
            .where(TagModel.user_id == ts.actor.user_id)
            .order_by(TagModel.name.asc(), TagModel.id.asc())
        )
        return [(row[0], int(row[1])) for row in ts.raw.execute(stmt).all()]

    def get_tag(self, ts: TenantSession, tag_id: UUID) -> TagModel | None:
        stmt = select(TagModel).where(
            TagModel.user_id == ts.actor.user_id,
            TagModel.id == tag_id,
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def find_tag_by_name_ci(self, ts: TenantSession, name: str) -> TagModel | None:
        stmt = select(TagModel).where(
            TagModel.user_id == ts.actor.user_id,
            func.lower(TagModel.name) == name.lower(),
        )
        return ts.raw.execute(stmt).scalar_one_or_none()

    def insert_tag(self, ts: TenantSession, tag: TagModel) -> TagModel:
        ts.raw.add(tag)
        ts.raw.flush()
        return tag

    def delete_tag(self, ts: TenantSession, tag: TagModel) -> None:
        ts.raw.execute(
            delete(DocumentTagModel).where(
                DocumentTagModel.user_id == ts.actor.user_id,
                DocumentTagModel.tag_id == tag.id,
            )
        )
        ts.raw.delete(tag)
        ts.raw.flush()

    def list_tag_ids_for_docs(
        self, ts: TenantSession, doc_ids: list[UUID]
    ) -> dict[UUID, list[UUID]]:
        if not doc_ids:
            return {}
        stmt = select(DocumentTagModel.doc_id, DocumentTagModel.tag_id).where(
            DocumentTagModel.user_id == ts.actor.user_id,
            DocumentTagModel.doc_id.in_(doc_ids),
        )
        out: dict[UUID, list[UUID]] = {}
        for did, tid in ts.raw.execute(stmt).all():
            out.setdefault(did, []).append(tid)
        return out

    def replace_document_tags(
        self, ts: TenantSession, *, doc_id: UUID, tag_ids: list[UUID]
    ) -> None:
        ts.raw.execute(
            delete(DocumentTagModel).where(
                DocumentTagModel.user_id == ts.actor.user_id,
                DocumentTagModel.doc_id == doc_id,
            )
        )
        for tid in tag_ids:
            ts.raw.add(
                DocumentTagModel(
                    user_id=ts.actor.user_id,
                    tag_id=tid,
                    doc_id=doc_id,
                )
            )
        ts.raw.flush()

    # --- Delete impact & purge ---

    def compute_delete_impact(
        self, ts: TenantSession, doc_id: UUID
    ) -> tuple[int, int, int, list[str]]:
        uid = ts.actor.user_id
        note_count = int(
            ts.raw.execute(
                text("SELECT count(*) FROM markdown_notes WHERE user_id = :uid AND doc_id = :did"),
                {"uid": uid, "did": doc_id},
            ).scalar_one()
        )
        annotation_count = int(
            ts.raw.execute(
                text("SELECT count(*) FROM annotations WHERE user_id = :uid AND doc_id = :did"),
                {"uid": uid, "did": doc_id},
            ).scalar_one()
        )
        session_count = int(
            ts.raw.execute(
                text(
                    "SELECT count(*) FROM chat_sessions "
                    "WHERE user_id = :uid AND doc_id = :did AND is_ephemeral = false"
                ),
                {"uid": uid, "did": doc_id},
            ).scalar_one()
        )
        project_rows = ts.raw.execute(
            text(
                "SELECT p.name FROM projects p "
                "JOIN project_documents pd ON pd.user_id = p.user_id AND pd.project_id = p.id "
                "WHERE pd.user_id = :uid AND pd.doc_id = :did ORDER BY p.name"
            ),
            {"uid": uid, "did": doc_id},
        ).scalars()
        return note_count, annotation_count, session_count, [str(n) for n in project_rows.all()]

    def list_project_doc_ids(self, ts: TenantSession, project_id: UUID) -> list[UUID]:
        rows = ts.raw.execute(
            text(
                "SELECT pd.doc_id FROM project_documents pd "
                "JOIN documents d ON d.user_id = pd.user_id AND d.id = pd.doc_id "
                "WHERE pd.user_id = :uid AND pd.project_id = :pid "
                "AND d.lifecycle = 'active' AND d.trashed_at IS NULL "
                "ORDER BY pd.added_at ASC"
            ),
            {"uid": ts.actor.user_id, "pid": project_id},
        ).scalars()
        return [UUID(str(r)) for r in rows.all()]

    def delete_document_row(self, ts: TenantSession, doc: DocumentModel) -> None:
        ts.raw.delete(doc)
        ts.raw.flush()
