import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import { resetAuthBoundary } from "@/app/authBoundary";
import { useWorkspaceStore } from "@/shared/workspace/store";

describe("resetAuthBoundary", () => {
  it("clears query cache, resets workspace tabs, and increments sessionEpoch", () => {
    const qc = new QueryClient();
    qc.setQueryData(["documents"], [{ id: "doc-1" }]);

    useWorkspaceStore.getState().openTab({
      tabId: "paper-1",
      route: "/reader/doc-1",
      title: "FRBNet",
    });
    const beforeEpoch = useWorkspaceStore.getState().sessionEpoch;
    expect(useWorkspaceStore.getState().tabs).toHaveLength(1);

    resetAuthBoundary(qc);

    expect(qc.getQueryData(["documents"])).toBeUndefined();
    expect(useWorkspaceStore.getState().tabs).toHaveLength(0);
    expect(useWorkspaceStore.getState().activeTabId).toBeNull();
    expect(useWorkspaceStore.getState().sessionEpoch).toBe(beforeEpoch + 1);
  });
});
