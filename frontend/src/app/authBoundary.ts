import type { QueryClient } from "@tanstack/react-query";
import { setCsrfToken } from "@/shared/api/csrf";
import { destroyAllPdfResources } from "@/shared/pdf/pdfRegistry";
import { useWorkspaceStore } from "@/shared/workspace/store";

/**
 * Clears all in-memory query caches, workspace tabs, PDF.js documents/Blob URLs,
 * CSRF token, and session layout state on logout or account switch (ACC-001 / V01).
 */
export function resetAuthBoundary(queryClient: QueryClient): void {
  setCsrfToken(null);
  destroyAllPdfResources();
  queryClient.clear();
  useWorkspaceStore.getState().resetAll();
  if (typeof window !== "undefined") {
    window.sessionStorage.clear();
  }
}
