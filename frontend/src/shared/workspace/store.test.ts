import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { resetAuthBoundary } from "@/app/authBoundary";
import { getCsrfToken, setCsrfToken } from "@/shared/api/csrf";
import { registerPdfDocument } from "@/shared/pdf/pdfRegistry";
import { useWorkspaceStore } from "./store";

describe("resetAuthBoundary and workspace store", () => {
  it("clears query cache, CSRF token, PDF resources, resets workspace tabs and reader UI, and increments sessionEpoch", () => {
    const qc = new QueryClient();
    qc.setQueryData(["documents"], [{ id: "doc-1" }]);
    setCsrfToken("csrf-secret-token");

    const destroyMock = vi.fn();
    registerPdfDocument({ destroy: destroyMock });

    const store = useWorkspaceStore.getState();
    const initialEpoch = store.sessionEpoch;
    store.openTab({ tabId: "reader:doc-1", route: "/reader/doc-1", title: "FRBNet", kind: "reader" });
    store.patchReaderUi("reader:doc-1", { notesOpen: true, chatOpen: true, viewMode: "structured" });
    store.addPendingAnchor("reader:doc-1", {
      anchorId: "a-1",
      docId: "doc-1",
      pageNo: 2,
      textQuote: "frequency decomposition",
      carrier: "structured_en",
    });
    expect(useWorkspaceStore.getState().tabs).toHaveLength(1);
    expect(useWorkspaceStore.getState().getReaderUi("reader:doc-1").pendingAnchors).toHaveLength(1);

    resetAuthBoundary(qc);

    expect(qc.getQueryData(["documents"])).toBeUndefined();
    expect(getCsrfToken()).toBeNull();
    expect(destroyMock).toHaveBeenCalledTimes(1);
    expect(useWorkspaceStore.getState().tabs).toHaveLength(0);
    expect(useWorkspaceStore.getState().activeTabId).toBeNull();
    expect(useWorkspaceStore.getState().getReaderUi("reader:doc-1").pendingAnchors).toHaveLength(0);
    expect(useWorkspaceStore.getState().sessionEpoch).toBe(initialEpoch + 1);
  });

  it("notifies active auth/me observers on logout and subsequent login", () => {
    const qc = new QueryClient();
    qc.setQueryData(["setup", "status"], { initialized: true, web_setup_enabled: true });
    qc.setQueryData(["auth", "me"], { user: { username: "demo" } });
    qc.setQueryData(["documents"], [{ id: "doc-1" }]);

    const observer = new QueryObserver(qc, {
      queryKey: ["auth", "me"],
      queryFn: async () => null,
    });
    const seen: unknown[] = [];
    const unsubscribe = observer.subscribe((res) => {
      seen.push(res.data);
    });

    resetAuthBoundary(qc);
    expect(qc.getQueryData(["documents"])).toBeUndefined();
    expect(qc.getQueryData(["setup", "status"])).toEqual({
      initialized: true,
      web_setup_enabled: true,
    });
    expect(observer.getCurrentResult().data).toBeNull();

    qc.setQueryData(["auth", "me"], { user: { username: "next-user" } });
    expect(observer.getCurrentResult().data).toEqual({ user: { username: "next-user" } });
    expect(seen).toContain(null);

    unsubscribe();
  });

  it("manages per-tab jump stack and temporary anchor drafts independently", () => {
    const store = useWorkspaceStore.getState();
    store.resetAll();
    store.pushReaderJump("reader:d1", { viewMode: "pdf", pageNo: 3, label: "p.3" });
    store.addPendingAnchor("reader:d1", {
      anchorId: "anc-1",
      docId: "d1",
      pageNo: 1,
      textQuote: "quote one",
      carrier: "structured_en",
    });
    store.addPendingAnchor("reader:d1", {
      anchorId: "anc-2",
      docId: "d1",
      pageNo: 2,
      textQuote: "quote two",
      carrier: "structured_en",
    });

    expect(useWorkspaceStore.getState().getReaderUi("reader:d1").pendingAnchors).toHaveLength(2);
    store.removePendingAnchor("reader:d1", "anc-1");
    expect(useWorkspaceStore.getState().getReaderUi("reader:d1").pendingAnchors).toHaveLength(1);

    const popped = store.popReaderJump("reader:d1");
    expect(popped?.pageNo).toBe(3);
    expect(useWorkspaceStore.getState().getReaderUi("reader:d1").jumpStack).toHaveLength(0);
  });
});
