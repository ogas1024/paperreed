from __future__ import annotations

import hashlib
from dataclasses import dataclass
from uuid import UUID

from paperreed.core.db import Actor
from paperreed.core.storage import DomainError
from paperreed.modules.identity.service import IdentityService
from paperreed.modules.indexing.service import IndexService
from paperreed.modules.library.schemas import DocumentDTO
from paperreed.modules.library.service import LibraryService
from paperreed.modules.projects.service import ProjectService
from paperreed.modules.retrieval.schemas import (
    EvidenceScope,
    RetrievalMethod,
    RetrievalModeActual,
    ScopedDocument,
)


@dataclass(frozen=True, slots=True)
class ResolvedScope:
    scope: EvidenceScope
    scope_hash: bytes
    excluded_doc_ids: list[UUID]
    missing_vector_doc_ids: list[UUID]
    retrieval_mode_planned: RetrievalModeActual


class ScopeResolver:
    """Server-side authoritative scope resolver (Architecture §5.4, I5)."""

    def __init__(
        self,
        *,
        identity_service: IdentityService,
        library_service: LibraryService,
        index_service: IndexService,
        project_service: ProjectService | None = None,
    ) -> None:
        self._identity = identity_service
        self._library = library_service
        self._indexing = index_service
        self._projects = project_service

    def resolve(
        self,
        actor: Actor,
        *,
        scope_type: str,
        session_doc_id: UUID | None,
        session_project_id: UUID | None = None,
        requested_doc_ids: list[UUID] | None,
        retrieval_method: RetrievalMethod = "hybrid",
    ) -> ResolvedScope:
        candidate_ids: list[UUID]
        if requested_doc_ids is not None:
            # Deduplicate preserving order
            candidate_ids = list(dict.fromkeys(requested_doc_ids))
        elif scope_type == "document":
            candidate_ids = [session_doc_id] if session_doc_id is not None else []
        elif scope_type == "project":
            if session_project_id is not None and self._projects is not None:
                candidate_ids = self._projects.get_project_member_doc_ids(actor, session_project_id)
            else:
                candidate_ids = []
        elif scope_type == "library":
            candidate_ids = [d.id for d in self._library.list_all_active_documents(actor)]
        else:
            candidate_ids = [session_doc_id] if session_doc_id is not None else []

        if not candidate_ids:
            raise DomainError(
                "SCOPE_EMPTY",
                "当前未选择可用文献，请至少选择一篇有效文献后再提问。",
                status_code=400,
            )

        found_docs = self._library.get_documents_by_ids(actor, candidate_ids)
        by_id = {d.id: d for d in found_docs}

        valid_docs: list[DocumentDTO] = []
        excluded: list[UUID] = []
        for did in candidate_ids:
            doc = by_id.get(did)
            if doc is None or doc.trashed_at is not None:
                excluded.append(did)
                continue
            valid_docs.append(doc)

        if not valid_docs:
            raise DomainError(
                "SCOPE_EMPTY",
                "所选文献均不可用（不存在或已移入回收站），请重新选择文献。",
                status_code=400,
            )

        active_space = self._identity.get_active_embedding_space(actor)
        embedding_enabled = self._identity.has_model_configured(actor, "embedding")
        scoped_docs: list[ScopedDocument] = []
        missing_vec_ids: list[UUID] = []

        for doc in valid_docs:
            rev_id = doc.active_revision_id
            cs_id: UUID | None = None
            space_id: UUID | None = None
            if rev_id is not None:
                cs = self._indexing.get_online_chunk_set(actor, rev_id)
                if cs is not None:
                    cs_id = cs.id
                    if (
                        embedding_enabled
                        and active_space is not None
                        and self._indexing.has_complete_embeddings(
                            actor, chunk_set_id=cs.id, space_id=active_space.id
                        )
                    ):
                        space_id = active_space.id
                    else:
                        missing_vec_ids.append(doc.id)
            scoped_docs.append(
                ScopedDocument(
                    doc_id=doc.id,
                    revision_id=rev_id,
                    chunk_set_id=cs_id,
                    space_id=space_id,
                    title=doc.title,
                )
            )

        scope = EvidenceScope(user_id=actor.user_id, docs=tuple(scoped_docs))
        sorted_ids = ",".join(sorted(str(d.doc_id) for d in scoped_docs))
        scope_hash = hashlib.sha256(sorted_ids.encode("utf-8")).digest()

        has_any_chunks = any(d.chunk_set_id is not None for d in scoped_docs)
        mode_planned: RetrievalModeActual
        if not has_any_chunks:
            mode_planned = "none"
        elif (
            retrieval_method == "bm25"
            or missing_vec_ids
            or not embedding_enabled
            or active_space is None
        ):
            mode_planned = "bm25_only"
        elif retrieval_method == "vector":
            mode_planned = "vector_only"
        else:
            mode_planned = "hybrid"

        return ResolvedScope(
            scope=scope,
            scope_hash=scope_hash,
            excluded_doc_ids=excluded,
            missing_vector_doc_ids=missing_vec_ids,
            retrieval_mode_planned=mode_planned,
        )
