import type { QueryClient } from "@tanstack/react-query";
import { setCsrfToken } from "@/shared/api/csrf";
import { destroyAllPdfResources } from "@/shared/pdf/pdfRegistry";
import { useWorkspaceStore } from "@/shared/workspace/store";

/**
 * Clears all in-memory query caches, workspace tabs, PDF.js documents/Blob URLs,
 * CSRF token, and session layout state on logout or account switch (ACC-001 / V01).
 *
 * Uses selective removal + setQueryData(["auth", "me"], null) instead of
 * queryClient.clear() so App's live useSetupStatus / useAuthMe observers stay
 * attached and react immediately to logout/login transitions.
 */
export function resetAuthBoundary(queryClient: QueryClient): void {
  setCsrfToken(null);
  destroyAllPdfResources();
  queryClient.removeQueries({
    predicate: (query) => {
      const root = query.queryKey[0];
      return root !== "setup" && root !== "auth";
    },
  });
  queryClient.setQueryData(["auth", "me"], null);
  useWorkspaceStore.getState().resetAll();
  if (typeof window !== "undefined") {
    window.sessionStorage.clear();
  }
}
