import { ChatWorkspace } from "@/features/chat/ChatWorkspace";
import type { PendingAnchorDraft } from "@/shared/workspace/store";

export interface CitationJumpTarget {
  pageNo: number;
  bbox?: number[] | null;
  blockId?: string | null;
  precision?: "exact" | "block" | "page" | "unresolved";
}

interface ReaderChatSidebarProps {
  docId: string;
  aiReady: boolean;
  embeddingReady: boolean;
  vectorStatus: string;
  externalSessionId?: string | null;
  pendingAnchors?: PendingAnchorDraft[];
  onRemovePendingAnchor?: (anchorId: string) => void;
  onClearPendingAnchors?: () => void;
  onJumpToCitation: (target: CitationJumpTarget) => void;
}

export function ReaderChatSidebar({
  docId,
  aiReady,
  externalSessionId,
  pendingAnchors = [],
  onRemovePendingAnchor,
  onClearPendingAnchors,
  onJumpToCitation,
}: ReaderChatSidebarProps) {
  return (
    <ChatWorkspace
      scopeType="document"
      docId={docId}
      externalSessionId={externalSessionId}
      aiReady={aiReady}
      pendingAnchors={pendingAnchors}
      onRemovePendingAnchor={onRemovePendingAnchor}
      onClearPendingAnchors={onClearPendingAnchors}
      onJumpToCitation={onJumpToCitation}
    />
  );
}
