import { describe, expect, it } from "vitest";
import {
  codePointLength,
  codePointToUtf16Offset,
  cssRectToNormalizedBbox,
  normalizedBboxToCssRect,
  popJumpPoint,
  pushJumpPoint,
  sliceByCodePoints,
  splitTextWithHighlights,
  utf16ToCodePointOffset,
} from "./offsets";

describe("Unicode code-point <-> UTF-16 offset conversion", () => {
  it("handles ASCII, CJK, and emoji surrogate pairs accurately", () => {
    // '🔬' is a surrogate pair (2 UTF-16 code units, 1 Unicode code point)
    const sample = "A🔬中B";
    expect(sample.length).toBe(5); // UTF-16 length
    expect(codePointLength(sample)).toBe(4); // Unicode code-point length

    expect(utf16ToCodePointOffset(sample, 0)).toBe(0);
    expect(utf16ToCodePointOffset(sample, 1)).toBe(1);
    expect(utf16ToCodePointOffset(sample, 3)).toBe(2);
    expect(utf16ToCodePointOffset(sample, 4)).toBe(3);
    expect(utf16ToCodePointOffset(sample, 5)).toBe(4);

    expect(codePointToUtf16Offset(sample, 0)).toBe(0);
    expect(codePointToUtf16Offset(sample, 1)).toBe(1);
    expect(codePointToUtf16Offset(sample, 2)).toBe(3);
    expect(codePointToUtf16Offset(sample, 3)).toBe(4);
    expect(codePointToUtf16Offset(sample, 4)).toBe(5);

    expect(sliceByCodePoints(sample, 1, 3)).toBe("🔬中");
  });

  it("splits text with multiple and overlapping code-point highlight spans", () => {
    const text = "Hello 🔬 world!";
    const segs = splitTextWithHighlights(text, [
      { start: 6, end: 7, color: "amber" },
      { start: 8, end: 13, color: "blue" },
    ]);
    expect(segs).toEqual([
      { text: "Hello ", highlighted: false },
      { text: "🔬", highlighted: true, color: "amber", annotationId: undefined },
      { text: " ", highlighted: false },
      { text: "world", highlighted: true, color: "blue", annotationId: undefined },
      { text: "!", highlighted: false },
    ]);
  });
});

describe("PDF normalized bbox <-> CSS rect conversion", () => {
  it("converts normalized coordinates to CSS pixels and back", () => {
    const rect = normalizedBboxToCssRect([0.1, 0.2, 0.5, 0.6], 800, 1000);
    expect(rect).toEqual({ left: 80, top: 200, width: 320, height: 400 });

    const back = cssRectToNormalizedBbox(rect, 800, 1000);
    expect(back).toEqual([0.1, 0.2, 0.5, 0.6]);
  });

  it("rejects tiny accidental click rectangles", () => {
    expect(cssRectToNormalizedBbox({ left: 10, top: 10, width: 1, height: 1 }, 800, 1000)).toBeNull();
  });
});

describe("Reading jump position stack", () => {
  it("pushes and pops jump points in LIFO order", () => {
    let stack = pushJumpPoint([], { viewMode: "pdf", pageNo: 2, label: "p.2" });
    stack = pushJumpPoint(stack, { viewMode: "structured", pageNo: 5, label: "p.5" });

    const first = popJumpPoint(stack);
    expect(first.point?.pageNo).toBe(5);
    const second = popJumpPoint(first.rest);
    expect(second.point?.pageNo).toBe(2);
    expect(popJumpPoint(second.rest).point).toBeNull();
  });
});
