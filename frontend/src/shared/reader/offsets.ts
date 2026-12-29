/**
 * Pure coordinate & Unicode code-point offset utilities (Architecture §9).
 *
 * All structured block anchor offsets in the backend are stored as half-open
 * Unicode code-point intervals `[start, end)` over `text_en`, whereas JS strings
 * and DOM Selection ranges use UTF-16 code units.
 */

export interface CodePointRange {
  start: number;
  end: number;
}

export interface HighlightSegment {
  text: string;
  highlighted: boolean;
  color?: string;
  annotationId?: string;
}

export interface HighlightSpan {
  start: number;
  end: number;
  color?: string;
  annotationId?: string;
}

export interface CssRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

export interface ReadingJumpPoint {
  viewMode: "pdf" | "structured" | "zh" | "bilingual";
  pageNo: number;
  blockId?: string | null;
  label?: string;
}

/** Convert a UTF-16 code-unit offset in `str` to its Unicode code-point offset. */
export function utf16ToCodePointOffset(str: string, utf16Offset: number): number {
  const clamped = Math.max(0, Math.min(utf16Offset, str.length));
  let cp = 0;
  let i = 0;
  while (i < clamped) {
    const code = str.codePointAt(i);
    if (code === undefined) break;
    const step = code > 0xffff ? 2 : 1;
    // If clamped lands in the middle of a surrogate pair, stop before advancing cp
    if (i + step > clamped) break;
    i += step;
    cp += 1;
  }
  return cp;
}

/** Convert a Unicode code-point offset in `str` to its UTF-16 code-unit offset. */
export function codePointToUtf16Offset(str: string, cpOffset: number): number {
  if (cpOffset <= 0) return 0;
  let cp = 0;
  let i = 0;
  while (i < str.length && cp < cpOffset) {
    const code = str.codePointAt(i);
    if (code === undefined) break;
    i += code > 0xffff ? 2 : 1;
    cp += 1;
  }
  return i;
}

/** Count total Unicode code points in `str`. */
export function codePointLength(str: string): number {
  return utf16ToCodePointOffset(str, str.length);
}

/** Slice `str` by half-open Unicode code-point offsets `[startCp, endCp)`. */
export function sliceByCodePoints(str: string, startCp: number, endCp: number): string {
  const s = codePointToUtf16Offset(str, Math.max(0, startCp));
  const e = codePointToUtf16Offset(str, Math.max(startCp, endCp));
  return str.slice(s, e);
}

/**
 * Split `text` into plain and highlighted segments according to code-point spans.
 * Overlapping spans are merged greedily in start order without losing text.
 */
export function splitTextWithHighlights(
  text: string,
  spans: HighlightSpan[],
): HighlightSegment[] {
  if (!text) return [];
  const totalCp = codePointLength(text);
  const valid = spans
    .map((s) => ({
      ...s,
      start: Math.max(0, Math.min(s.start, totalCp)),
      end: Math.max(0, Math.min(s.end, totalCp)),
    }))
    .filter((s) => s.end > s.start)
    .sort((a, b) => a.start - b.start || b.end - a.end);

  if (valid.length === 0) {
    return [{ text, highlighted: false }];
  }

  const out: HighlightSegment[] = [];
  let cursor = 0;
  for (const span of valid) {
    const s = Math.max(cursor, span.start);
    if (s >= span.end) continue;
    if (s > cursor) {
      out.push({ text: sliceByCodePoints(text, cursor, s), highlighted: false });
    }
    out.push({
      text: sliceByCodePoints(text, s, span.end),
      highlighted: true,
      color: span.color,
      annotationId: span.annotationId,
    });
    cursor = span.end;
  }
  if (cursor < totalCp) {
    out.push({ text: sliceByCodePoints(text, cursor, totalCp), highlighted: false });
  }
  return out;
}

/**
 * Resolve a DOM boundary (container node + UTF-16 offset) inside a block element
 * into a Unicode code-point offset over the block's canonical source text.
 * Supports KaTeX spans annotated with `data-source-start` / `data-source-end`.
 */
export function domPointToCodePointOffset(
  rootEl: HTMLElement,
  targetNode: Node,
  targetOffset: number,
  isEnd: boolean,
): number {
  // Check if targetNode sits inside a KaTeX math element with source-span attributes
  let cur: Node | null = targetNode;
  while (cur && cur !== rootEl) {
    if (cur instanceof HTMLElement && cur.dataset.sourceStart !== undefined) {
      const startAttr = Number(cur.dataset.sourceStart);
      const endAttr = Number(cur.dataset.sourceEnd ?? cur.dataset.sourceStart);
      if (Number.isFinite(startAttr) && Number.isFinite(endAttr)) {
        return isEnd ? endAttr : startAttr;
      }
    }
    cur = cur.parentNode;
  }

  let accCp = 0;
  const walker = document.createTreeWalker(rootEl, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
  let node: Node | null = walker.nextNode();
  while (node) {
    if (node instanceof HTMLElement && node.dataset.sourceStart !== undefined) {
      const s = Number(node.dataset.sourceStart);
      const e = Number(node.dataset.sourceEnd ?? s);
      if (node === targetNode) {
        return isEnd ? e : s;
      }
      if (Number.isFinite(s) && Number.isFinite(e)) {
        accCp = Math.max(accCp, e);
      }
      // Skip descendants of the KaTeX node
      let next: Node | null = walker.nextSibling();
      while (!next && walker.parentNode() && walker.currentNode !== rootEl) {
        next = walker.nextSibling();
      }
      node = next;
      continue;
    }

    if (node === targetNode) {
      if (node.nodeType === Node.TEXT_NODE) {
        return accCp + utf16ToCodePointOffset(node.textContent ?? "", targetOffset);
      }
      return accCp;
    }

    if (node.nodeType === Node.TEXT_NODE) {
      accCp += codePointLength(node.textContent ?? "");
    }
    node = walker.nextNode();
  }
  return accCp;
}

/** Convert normalized `[x0, y0, x1, y1]` (0..1) to CSS pixels in a page box. */
export function normalizedBboxToCssRect(
  bbox: readonly number[],
  pageWidth: number,
  pageHeight: number,
): CssRect {
  const [x0 = 0, y0 = 0, x1 = 0, y1 = 0] = bbox;
  const left = Math.max(0, Math.min(1, x0)) * pageWidth;
  const top = Math.max(0, Math.min(1, y0)) * pageHeight;
  const right = Math.max(0, Math.min(1, x1)) * pageWidth;
  const bottom = Math.max(0, Math.min(1, y1)) * pageHeight;
  return {
    left,
    top,
    width: Math.max(right - left, 2),
    height: Math.max(bottom - top, 2),
  };
}

/** Convert a CSS drag rectangle inside a page box into normalized `[x0, y0, x1, y1]`. */
export function cssRectToNormalizedBbox(
  rect: CssRect,
  pageWidth: number,
  pageHeight: number,
): [number, number, number, number] | null {
  if (pageWidth <= 0 || pageHeight <= 0) return null;
  const x0 = Math.max(0, Math.min(1, rect.left / pageWidth));
  const y0 = Math.max(0, Math.min(1, rect.top / pageHeight));
  const x1 = Math.max(0, Math.min(1, (rect.left + rect.width) / pageWidth));
  const y1 = Math.max(0, Math.min(1, (rect.top + rect.height) / pageHeight));
  if (x1 - x0 < 0.005 || y1 - y0 < 0.005) return null;
  return [
    Number(x0.toFixed(6)),
    Number(y0.toFixed(6)),
    Number(x1.toFixed(6)),
    Number(y1.toFixed(6)),
  ];
}

/** Push a reading jump point onto the return stack (capped at 20 entries). */
export function pushJumpPoint(
  stack: readonly ReadingJumpPoint[],
  point: ReadingJumpPoint,
  maxSize = 20,
): ReadingJumpPoint[] {
  const next = [...stack, point];
  return next.length > maxSize ? next.slice(next.length - maxSize) : next;
}

/** Pop the most recent reading jump point from the return stack. */
export function popJumpPoint(
  stack: readonly ReadingJumpPoint[],
): { point: ReadingJumpPoint | null; rest: ReadingJumpPoint[] } {
  if (stack.length === 0) return { point: null, rest: [] };
  const point = stack[stack.length - 1] ?? null;
  return { point, rest: stack.slice(0, -1) };
}
