import type { QueryClient } from "@tanstack/react-query";
import { useWorkspaceStore } from "@/shared/workspace/store";

/**
 * Clears all in-memory query caches, workspace tabs, and session layout state
 * on logout or account switch (ACC-001 / V01).
 */
export function resetAuthBoundary(queryClient: QueryClient): void {
  queryClient.clear();
  useWorkspaceStore.getState().resetAll();
  if (typeof window !== "undefined") {
    window.sessionStorage.clear();
  }
}
