import { describe, expect, it } from "vitest";
import {
  expandQuickChatWindow,
  minimizeQuickChatWindow,
  moveQuickChatWindow,
  openQuickChatWindow,
  removeQuickChatWindow,
  removeQuickChatsForDoc,
  type QuickChatWindow,
} from "@/features/quick-chat/state";

describe("QuickChat pinned popover state machine (V07 / CHT-002)", () => {
  it("keeps at most one window expanded when opening a second selection Quick Chat", () => {
    let wins: QuickChatWindow[] = [];
    wins = openQuickChatWindow(wins, {
      sessionId: "s1",
      docId: "d1",
      anchorId: "a1",
      textQuote: "frequency decomposition",
      pageNo: 2,
    });
    expect(wins).toHaveLength(1);
    expect(wins[0]?.expanded).toBe(true);

    wins = openQuickChatWindow(wins, {
      sessionId: "s2",
      docId: "d1",
      anchorId: "a2",
      textQuote: "PSNR ablation table",
      pageNo: 4,
    });
    expect(wins).toHaveLength(2);
    expect(wins.filter((w) => w.expanded).map((w) => w.sessionId)).toEqual(["s2"]);
    expect(wins.find((w) => w.sessionId === "s1")?.expanded).toBe(false);

    // Re-expand s1 from bubble collapses s2
    wins = expandQuickChatWindow(wins, "s1");
    expect(wins.filter((w) => w.expanded).map((w) => w.sessionId)).toEqual(["s1"]);
  });

  it("supports minimize, drag move, promote/discard removal, and tab close cleanup", () => {
    let wins = openQuickChatWindow([], {
      sessionId: "s1",
      docId: "d1",
      anchorId: "a1",
      textQuote: "quote 1",
      pageNo: 2,
    });
    wins = moveQuickChatWindow(wins, "s1", 240, 180);
    expect(wins[0]?.x).toBe(240);
    expect(wins[0]?.y).toBe(180);

    wins = minimizeQuickChatWindow(wins, "s1");
    expect(wins[0]?.expanded).toBe(false);

    wins = openQuickChatWindow(wins, {
      sessionId: "s2",
      docId: "d2",
      anchorId: "a2",
      textQuote: "quote 2",
      pageNo: 1,
    });
    wins = removeQuickChatWindow(wins, "s1");
    expect(wins.map((w) => w.sessionId)).toEqual(["s2"]);

    wins = removeQuickChatsForDoc(wins, "d2");
    expect(wins).toHaveLength(0);
  });
});
