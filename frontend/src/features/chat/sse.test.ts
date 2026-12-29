import { describe, expect, it } from "vitest";
import { parseCitationSegments, parseSseFrames } from "@/features/chat/sse";

describe("parseCitationSegments", () => {
  it("extracts valid numeric citation tokens and preserves markdown links", () => {
    const segs = parseCitationSegments(
      "作者提出了频域分解模块 [1]，在 LOL 上提升 0.83 dB [2]，参见 [1](https://example.com)。",
    );
    expect(segs).toEqual([
      { kind: "text", text: "作者提出了频域分解模块 " },
      { kind: "citation", text: "[1]", refNumber: 1 },
      { kind: "text", text: "，在 LOL 上提升 0.83 dB " },
      { kind: "citation", text: "[2]", refNumber: 2 },
      { kind: "text", text: "，参见 [1](https://example.com)。" },
    ]);
  });
});

describe("parseSseFrames", () => {
  it("parses complete TurnEvent SSE frames and retains partial remainder", () => {
    const chunk =
      'id: 1\nevent: text_delta\ndata: {"turn_id":"00000000-0000-0000-0000-000000000001","seq":1,"type":"text_delta","payload":{"delta":"Hello"}}\n\n' +
      'id: 2\nevent: text_delta\ndata: {"turn_id":"00000000-0000-0000-0000-000000000001"';
    const { events, remainder } = parseSseFrames(chunk);
    expect(events).toHaveLength(1);
    expect(events[0]?.type).toBe("text_delta");
    if (events[0]?.type === "text_delta") {
      expect(events[0].payload.delta).toBe("Hello");
    }
    expect(remainder).toContain("id: 2");
  });
});
