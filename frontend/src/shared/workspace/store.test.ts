import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { resetAuthBoundary } from "@/app/authBoundary";
import { getCsrfToken, setCsrfToken } from "@/shared/api/csrf";
import { registerPdfDocument } from "@/shared/pdf/pdfRegistry";
import { useWorkspaceStore } from "./store";

describe("resetAuthBoundary", () => {
  it("clears query cache, CSRF token, PDF resources, resets workspace tabs, and increments sessionEpoch", () => {
    const qc = new QueryClient();
    qc.setQueryData(["documents"], [{ id: "doc-1" }]);
    setCsrfToken("csrf-secret-token");

    const destroyMock = vi.fn();
    registerPdfDocument({ destroy: destroyMock });

    const store = useWorkspaceStore.getState();
    const initialEpoch = store.sessionEpoch;
    store.openTab({ tabId: "t1", route: "/reader/doc-1", title: "FRBNet" });
    expect(useWorkspaceStore.getState().tabs).toHaveLength(1);

    resetAuthBoundary(qc);

    expect(qc.getQueryData(["documents"])).toBeUndefined();
    expect(getCsrfToken()).toBeNull();
    expect(destroyMock).toHaveBeenCalledTimes(1);
    expect(useWorkspaceStore.getState().tabs).toHaveLength(0);
    expect(useWorkspaceStore.getState().activeTabId).toBeNull();
    expect(useWorkspaceStore.getState().sessionEpoch).toBe(initialEpoch + 1);
  });
});
