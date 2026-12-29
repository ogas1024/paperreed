from __future__ import annotations

from uuid import UUID

from thesis.core.db import TenantSession
from thesis.modules.anchoring.resolver import (
    RESOLVER_VERSION,
    QuoteResolution,
    ResolvableBlock,
    resolve_quote_in_blocks,
)


class AnchoringService:
    """Anchoring & projection service.

    In Slice 2, `project_anchors_for_revision` is an explicit no-op hook called during
    atomic revision publish (per Architecture §11 S2); full anchor projection persistence
    activates in Slice 3. Pure quote resolution is already active for EXP-001 gold matching.
    """

    resolver_version: str = RESOLVER_VERSION

    def project_anchors_for_revision(
        self,
        ts: TenantSession,
        *,
        doc_id: UUID,
        revision_id: UUID,
    ) -> int:
        """No-op hook in Slice 2; Slice 3 projects referenced anchors into anchor_projections."""
        _ = (ts, doc_id, revision_id)
        return 0

    def resolve_quote(
        self,
        blocks: list[ResolvableBlock],
        *,
        page_no: int,
        quote: str,
        prefix: str = "",
        suffix: str = "",
    ) -> QuoteResolution:
        return resolve_quote_in_blocks(
            blocks, page_no=page_no, quote=quote, prefix=prefix, suffix=suffix
        )
