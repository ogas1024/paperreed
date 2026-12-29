import { create } from "zustand";

export interface WorkspaceTab {
  tabId: string;
  route: string;
  title: string;
}

interface WorkspaceState {
  sessionEpoch: number;
  tabs: WorkspaceTab[];
  activeTabId: string | null;
  openTab: (tab: WorkspaceTab) => void;
  closeTab: (tabId: string) => void;
  resetAll: () => void;
}

const initialState = {
  sessionEpoch: 0,
  tabs: [] as WorkspaceTab[],
  activeTabId: null as string | null,
};

export const useWorkspaceStore = create<WorkspaceState>((set) => ({
  ...initialState,
  openTab: (tab) =>
    set((state) => {
      const exists = state.tabs.some((t) => t.tabId === tab.tabId);
      return {
        tabs: exists ? state.tabs : [...state.tabs, tab],
        activeTabId: tab.tabId,
      };
    }),
  closeTab: (tabId) =>
    set((state) => {
      const next = state.tabs.filter((t) => t.tabId !== tabId);
      const nextActive =
        state.activeTabId === tabId ? (next[next.length - 1]?.tabId ?? null) : state.activeTabId;
      return { tabs: next, activeTabId: nextActive };
    }),
  resetAll: () =>
    set((state) => ({
      ...initialState,
      sessionEpoch: state.sessionEpoch + 1,
    })),
}));
