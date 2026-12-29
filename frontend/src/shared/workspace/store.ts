import { create } from "zustand";
import {
  expandQuickChatWindow,
  minimizeQuickChatWindow,
  moveQuickChatWindow,
  openQuickChatWindow,
  removeQuickChatsForDoc,
  removeQuickChatWindow,
  type QuickChatWindow,
} from "@/features/quick-chat/state";
import {
  popJumpPoint,
  pushJumpPoint,
  type ReadingJumpPoint,
} from "@/shared/reader/offsets";

export type WorkspaceTabKind = "paper" | "reader" | "note" | "project";
export type ReaderViewMode = "pdf" | "structured" | "zh" | "bilingual";
export type LeftDrawerTab = "outline" | "annotations";

export interface PendingAnchorDraft {
  anchorId: string;
  docId: string;
  pageNo: number;
  textQuote: string;
  carrier: "structured_en" | "structured_zh" | "pdf_text" | "pdf_region";
}

export interface ReaderTabUiState {
  viewMode: ReaderViewMode;
  pageNo: number;
  scale: number;
  leftDrawerOpen: boolean;
  leftDrawerTab: LeftDrawerTab;
  notesOpen: boolean;
  chatOpen: boolean;
  focusMode: boolean;
  jumpStack: ReadingJumpPoint[];
  pendingAnchors: PendingAnchorDraft[];
}

export interface WorkspaceTab {
  tabId: string;
  route: string;
  title: string;
  kind?: WorkspaceTabKind;
}

const DEFAULT_READER_UI: ReaderTabUiState = {
  viewMode: "pdf",
  pageNo: 1,
  scale: 1.15,
  leftDrawerOpen: false,
  leftDrawerTab: "annotations",
  notesOpen: false,
  chatOpen: true,
  focusMode: false,
  jumpStack: [],
  pendingAnchors: [],
};

interface WorkspaceState {
  sessionEpoch: number;
  tabs: WorkspaceTab[];
  activeTabId: string | null;
  readerUiByTab: Record<string, ReaderTabUiState>;
  quickChats: QuickChatWindow[];
  openTab: (tab: WorkspaceTab) => void;
  closeTab: (tabId: string) => void;
  updateTabTitle: (tabId: string, title: string) => void;
  getReaderUi: (tabId: string) => ReaderTabUiState;
  patchReaderUi: (tabId: string, patch: Partial<ReaderTabUiState>) => void;
  pushReaderJump: (tabId: string, point: ReadingJumpPoint) => void;
  popReaderJump: (tabId: string) => ReadingJumpPoint | null;
  addPendingAnchor: (tabId: string, draft: PendingAnchorDraft) => void;
  removePendingAnchor: (tabId: string, anchorId: string) => void;
  clearPendingAnchors: (tabId: string) => void;
  openQuickChat: (
    next: Omit<QuickChatWindow, "expanded" | "x" | "y" | "width" | "height"> & {
      x?: number;
      y?: number;
    },
  ) => void;
  expandQuickChat: (sessionId: string) => void;
  minimizeQuickChat: (sessionId: string) => void;
  moveQuickChat: (sessionId: string, x: number, y: number) => void;
  removeQuickChat: (sessionId: string) => void;
  removeQuickChatsByDoc: (docId: string) => void;
  resetAll: () => void;
}

const initialState = {
  sessionEpoch: 0,
  tabs: [] as WorkspaceTab[],
  activeTabId: null as string | null,
  readerUiByTab: {} as Record<string, ReaderTabUiState>,
  quickChats: [] as QuickChatWindow[],
};

export const useWorkspaceStore = create<WorkspaceState>((set, get) => ({
  ...initialState,
  openTab: (tab) =>
    set((state) => {
      const idx = state.tabs.findIndex((t) => t.tabId === tab.tabId);
      const tabs =
        idx >= 0
          ? state.tabs.map((t, i) => (i === idx ? { ...t, ...tab } : t))
          : [...state.tabs, tab];
      return {
        tabs,
        activeTabId: tab.tabId,
      };
    }),
  closeTab: (tabId) =>
    set((state) => {
      const next = state.tabs.filter((t) => t.tabId !== tabId);
      const nextActive =
        state.activeTabId === tabId ? (next[next.length - 1]?.tabId ?? null) : state.activeTabId;
      const nextReaderUi = { ...state.readerUiByTab };
      delete nextReaderUi[tabId];
      return { tabs: next, activeTabId: nextActive, readerUiByTab: nextReaderUi };
    }),
  updateTabTitle: (tabId, title) =>
    set((state) => ({
      tabs: state.tabs.map((t) => (t.tabId === tabId ? { ...t, title } : t)),
    })),
  getReaderUi: (tabId) => get().readerUiByTab[tabId] ?? DEFAULT_READER_UI,
  patchReaderUi: (tabId, patch) =>
    set((state) => {
      const current = state.readerUiByTab[tabId] ?? DEFAULT_READER_UI;
      return {
        readerUiByTab: {
          ...state.readerUiByTab,
          [tabId]: { ...current, ...patch },
        },
      };
    }),
  pushReaderJump: (tabId, point) =>
    set((state) => {
      const current = state.readerUiByTab[tabId] ?? DEFAULT_READER_UI;
      return {
        readerUiByTab: {
          ...state.readerUiByTab,
          [tabId]: {
            ...current,
            jumpStack: pushJumpPoint(current.jumpStack, point),
          },
        },
      };
    }),
  popReaderJump: (tabId) => {
    const current = get().readerUiByTab[tabId] ?? DEFAULT_READER_UI;
    const { point, rest } = popJumpPoint(current.jumpStack);
    set((state) => ({
      readerUiByTab: {
        ...state.readerUiByTab,
        [tabId]: { ...current, jumpStack: rest },
      },
    }));
    return point;
  },
  addPendingAnchor: (tabId, draft) =>
    set((state) => {
      const current = state.readerUiByTab[tabId] ?? DEFAULT_READER_UI;
      if (current.pendingAnchors.some((a) => a.anchorId === draft.anchorId)) {
        return state;
      }
      return {
        readerUiByTab: {
          ...state.readerUiByTab,
          [tabId]: {
            ...current,
            pendingAnchors: [...current.pendingAnchors, draft],
          },
        },
      };
    }),
  removePendingAnchor: (tabId, anchorId) =>
    set((state) => {
      const current = state.readerUiByTab[tabId] ?? DEFAULT_READER_UI;
      return {
        readerUiByTab: {
          ...state.readerUiByTab,
          [tabId]: {
            ...current,
            pendingAnchors: current.pendingAnchors.filter((a) => a.anchorId !== anchorId),
          },
        },
      };
    }),
  clearPendingAnchors: (tabId) =>
    set((state) => {
      const current = state.readerUiByTab[tabId] ?? DEFAULT_READER_UI;
      return {
        readerUiByTab: {
          ...state.readerUiByTab,
          [tabId]: {
            ...current,
            pendingAnchors: [],
          },
        },
      };
    }),
  openQuickChat: (next) =>
    set((state) => ({ quickChats: openQuickChatWindow(state.quickChats, next) })),
  expandQuickChat: (sessionId) =>
    set((state) => ({ quickChats: expandQuickChatWindow(state.quickChats, sessionId) })),
  minimizeQuickChat: (sessionId) =>
    set((state) => ({ quickChats: minimizeQuickChatWindow(state.quickChats, sessionId) })),
  moveQuickChat: (sessionId, x, y) =>
    set((state) => ({ quickChats: moveQuickChatWindow(state.quickChats, sessionId, x, y) })),
  removeQuickChat: (sessionId) =>
    set((state) => ({ quickChats: removeQuickChatWindow(state.quickChats, sessionId) })),
  removeQuickChatsByDoc: (docId) =>
    set((state) => ({ quickChats: removeQuickChatsForDoc(state.quickChats, docId) })),
  resetAll: () =>
    set((state) => ({
      ...initialState,
      sessionEpoch: state.sessionEpoch + 1,
    })),
}));
