export interface QuickChatWindow {
  sessionId: string;
  docId: string;
  anchorId: string;
  textQuote: string;
  pageNo: number;
  x: number;
  y: number;
  width: number;
  height: number;
  expanded: boolean;
}

export interface QuickChatStoreSlice {
  windows: QuickChatWindow[];
}

export function openQuickChatWindow(
  windows: QuickChatWindow[],
  next: Omit<QuickChatWindow, "expanded" | "x" | "y" | "width" | "height"> & {
    x?: number;
    y?: number;
  },
): QuickChatWindow[] {
  const collapsed = windows.map((w) => ({ ...w, expanded: false }));
  const existingIdx = collapsed.findIndex((w) => w.sessionId === next.sessionId);
  if (existingIdx >= 0) {
    return collapsed.map((w, i) => (i === existingIdx ? { ...w, expanded: true } : w));
  }
  const offset = (collapsed.length % 4) * 24;
  return [
    ...collapsed,
    {
      sessionId: next.sessionId,
      docId: next.docId,
      anchorId: next.anchorId,
      textQuote: next.textQuote,
      pageNo: next.pageNo,
      x: next.x ?? 96 + offset,
      y: next.y ?? 96 + offset,
      width: 380,
      height: 440,
      expanded: true,
    },
  ];
}

export function expandQuickChatWindow(
  windows: QuickChatWindow[],
  sessionId: string,
): QuickChatWindow[] {
  return windows.map((w) => ({
    ...w,
    expanded: w.sessionId === sessionId,
  }));
}

export function minimizeQuickChatWindow(
  windows: QuickChatWindow[],
  sessionId: string,
): QuickChatWindow[] {
  return windows.map((w) => (w.sessionId === sessionId ? { ...w, expanded: false } : w));
}

export function moveQuickChatWindow(
  windows: QuickChatWindow[],
  sessionId: string,
  x: number,
  y: number,
): QuickChatWindow[] {
  return windows.map((w) =>
    w.sessionId === sessionId ? { ...w, x: Math.max(16, x), y: Math.max(48, y) } : w,
  );
}

export function removeQuickChatWindow(
  windows: QuickChatWindow[],
  sessionId: string,
): QuickChatWindow[] {
  return windows.filter((w) => w.sessionId !== sessionId);
}

export function removeQuickChatsForDoc(
  windows: QuickChatWindow[],
  docId: string,
): QuickChatWindow[] {
  return windows.filter((w) => w.docId !== docId);
}
