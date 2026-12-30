import { type Extension, type Range, StateField } from "@codemirror/state";
import { Decoration, type DecorationSet, EditorView, WidgetType } from "@codemirror/view";
import katex from "katex";

class MathWidget extends WidgetType {
  constructor(
    readonly latex: string,
    readonly displayMode: boolean,
    readonly from: number,
  ) {
    super();
  }

  eq(other: MathWidget): boolean {
    return (
      other.latex === this.latex &&
      other.displayMode === this.displayMode &&
      other.from === this.from
    );
  }

  toDOM(view: EditorView): HTMLElement {
    const el = document.createElement(this.displayMode ? "div" : "span");
    el.className = this.displayMode ? "cm-live-math-block" : "cm-live-math-inline";
    try {
      el.innerHTML = katex.renderToString(this.latex.trim(), {
        displayMode: this.displayMode,
        throwOnError: false,
        strict: false,
      });
    } catch {
      el.textContent = this.latex;
    }
    el.addEventListener("mousedown", (e) => {
      e.preventDefault();
      view.dispatch({
        selection: { anchor: this.from + (this.displayMode ? 2 : 1) },
      });
      view.focus();
    });
    return el;
  }

  ignoreEvent(): boolean {
    return false;
  }
}

class CheckboxWidget extends WidgetType {
  constructor(
    readonly checked: boolean,
    readonly from: number,
    readonly to: number,
  ) {
    super();
  }

  eq(other: CheckboxWidget): boolean {
    return other.checked === this.checked && other.from === this.from;
  }

  toDOM(view: EditorView): HTMLElement {
    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = this.checked;
    input.className = "cm-live-checkbox";
    input.addEventListener("mousedown", (e) => {
      e.preventDefault();
      view.dispatch({
        changes: {
          from: this.from,
          to: this.to,
          insert: this.checked ? "[ ]" : "[x]",
        },
      });
    });
    return input;
  }

  ignoreEvent(): boolean {
    return true;
  }
}

class BulletWidget extends WidgetType {
  toDOM(): HTMLElement {
    const span = document.createElement("span");
    span.className = "cm-live-bullet";
    span.textContent = "•";
    return span;
  }
}

class HrWidget extends WidgetType {
  toDOM(): HTMLElement {
    const hr = document.createElement("div");
    hr.className = "cm-live-hr";
    return hr;
  }
}

function rangeTouchesSelection(
  from: number,
  to: number,
  selection: readonly { from: number; to: number }[],
): boolean {
  for (const r of selection) {
    if (r.from <= to && r.to >= from) {
      return true;
    }
  }
  return false;
}

interface DocLike {
  doc: {
    toString(): string;
    lines: number;
    line(n: number): { from: number; to: number; text: string; number: number };
  };
  selection: { ranges: readonly { from: number; to: number }[] };
}

function buildLiveDecorations(state: DocLike): DecorationSet {
  const ranges = state.selection.ranges;
  const text = state.doc.toString();
  const decos: Range<Decoration>[] = [];
  const blockMathSpans: Array<{ from: number; to: number }> = [];

  // 1. Block math: $$...$$ (single-line or multi-line)
  const blockMathRe = /\$\$([\s\S]+?)\$\$/g;
  let m: RegExpExecArray | null;
  while ((m = blockMathRe.exec(text)) !== null) {
    const from = m.index;
    const to = from + m[0].length;
    const latex = m[1] ?? "";
    if (!latex.trim()) continue;
    blockMathSpans.push({ from, to });
    if (!rangeTouchesSelection(from, to, ranges)) {
      decos.push(
        Decoration.replace({
          widget: new MathWidget(latex, true, from),
          block: text.slice(from, to).includes("\n"),
        }).range(from, to),
      );
    }
  }

  const insideBlockMath = (pos: number) =>
    blockMathSpans.some((s) => pos >= s.from && pos < s.to);

  // 2. Line-level & inline Markdown decorations
  let inCodeFence = false;
  for (let lineNo = 1; lineNo <= state.doc.lines; lineNo++) {
    const line = state.doc.line(lineNo);
    const lineText = line.text;
    const lineActive = rangeTouchesSelection(line.from, line.to, ranges);

    if (/^\s*```/.test(lineText)) {
      const opening: boolean = !inCodeFence;
      inCodeFence = opening;
      decos.push(
        Decoration.line({
          class: opening
            ? "cm-live-code-fence cm-live-code-fence-start"
            : "cm-live-code-fence cm-live-code-fence-end",
        }).range(line.from),
      );
      continue;
    }

    if (inCodeFence) {
      decos.push(Decoration.line({ class: "cm-live-code-line" }).range(line.from));
      continue;
    }

    if (insideBlockMath(line.from)) {
      decos.push(Decoration.line({ class: "cm-live-math-source" }).range(line.from));
      continue;
    }

    // Horizontal rule
    if (/^\s*(?:---+|\*\*\*+|___+)\s*$/.test(lineText)) {
      if (!lineActive) {
        decos.push(Decoration.replace({ widget: new HrWidget() }).range(line.from, line.to));
      } else {
        decos.push(Decoration.mark({ class: "cm-live-syntax" }).range(line.from, line.to));
      }
      continue;
    }

    // Headings (# .. ####)
    const headingMatch = /^(#{1,4})\s+/.exec(lineText);
    if (headingMatch) {
      const level = headingMatch[1]?.length ?? 1;
      decos.push(Decoration.line({ class: `cm-live-h${level}` }).range(line.from));
      if (!lineActive) {
        decos.push(
          Decoration.replace({}).range(line.from, line.from + headingMatch[0].length),
        );
      } else {
        decos.push(
          Decoration.mark({ class: "cm-live-heading-marker" }).range(
            line.from,
            line.from + headingMatch[0].length,
          ),
        );
      }
    }

    // Blockquote
    const quoteMatch = /^>\s?/.exec(lineText);
    if (quoteMatch) {
      decos.push(Decoration.line({ class: "cm-live-quote" }).range(line.from));
      if (!lineActive) {
        decos.push(Decoration.replace({}).range(line.from, line.from + quoteMatch[0].length));
      } else {
        decos.push(
          Decoration.mark({ class: "cm-live-syntax" }).range(
            line.from,
            line.from + quoteMatch[0].length,
          ),
        );
      }
    }

    // Task list (- [ ] or - [x])
    const taskMatch = /^(\s*[-*+]\s+)(\[([ xX])\])(\s+)/.exec(lineText);
    if (taskMatch) {
      const prefixLen = taskMatch[1]?.length ?? 0;
      const boxStr = taskMatch[2] ?? "[ ]";
      const checked = (taskMatch[3] ?? " ").toLowerCase() === "x";
      const boxFrom = line.from + prefixLen;
      const boxTo = boxFrom + boxStr.length;
      if (!lineActive) {
        decos.push(Decoration.replace({}).range(line.from, boxFrom));
      } else {
        decos.push(Decoration.mark({ class: "cm-live-syntax" }).range(line.from, boxFrom));
      }
      decos.push(
        Decoration.replace({
          widget: new CheckboxWidget(checked, boxFrom, boxTo),
        }).range(boxFrom, boxTo),
      );
      if (checked) {
        decos.push(Decoration.line({ class: "cm-live-task-done" }).range(line.from));
      }
    } else {
      // Plain unordered list bullet
      const bulletMatch = /^(\s*)([-*+])(\s+)/.exec(lineText);
      if (bulletMatch) {
        const bulletFrom = line.from + (bulletMatch[1]?.length ?? 0);
        const bulletTo = bulletFrom + (bulletMatch[2]?.length ?? 1);
        if (!lineActive) {
          decos.push(
            Decoration.replace({ widget: new BulletWidget() }).range(bulletFrom, bulletTo),
          );
        } else {
          decos.push(Decoration.mark({ class: "cm-live-syntax" }).range(bulletFrom, bulletTo));
        }
      }
    }

    // Inline code (`...`)
    const codeSpans: Array<{ from: number; to: number }> = [];
    const inlineCodeRe = /`([^`\n]+)`/g;
    let cm: RegExpExecArray | null;
    while ((cm = inlineCodeRe.exec(lineText)) !== null) {
      const from = line.from + cm.index;
      const to = from + cm[0].length;
      codeSpans.push({ from, to });
      decos.push(Decoration.mark({ class: "cm-live-inline-code" }).range(from, to));
      if (!rangeTouchesSelection(from, to, ranges)) {
        decos.push(Decoration.replace({}).range(from, from + 1));
        decos.push(Decoration.replace({}).range(to - 1, to));
      } else {
        decos.push(Decoration.mark({ class: "cm-live-syntax" }).range(from, from + 1));
        decos.push(Decoration.mark({ class: "cm-live-syntax" }).range(to - 1, to));
      }
    }

    const insideInlineCode = (pos: number) =>
      codeSpans.some((s) => pos >= s.from && pos < s.to);

    // Inline math ($...$)
    const inlineMathRe = /(?<!\$)\$(?!\$)([^$\n]+?)(?<!\$)\$(?!\$)/g;
    let im: RegExpExecArray | null;
    while ((im = inlineMathRe.exec(lineText)) !== null) {
      const from = line.from + im.index;
      const to = from + im[0].length;
      if (insideInlineCode(from) || insideBlockMath(from)) continue;
      const latex = im[1] ?? "";
      if (!latex.trim()) continue;
      if (!rangeTouchesSelection(from, to, ranges)) {
        decos.push(
          Decoration.replace({
            widget: new MathWidget(latex, false, from),
          }).range(from, to),
        );
      } else {
        decos.push(Decoration.mark({ class: "cm-live-math-source-inline" }).range(from, to));
      }
    }

    // Bold (**...**)
    const boldRe = /\*\*([^*\n]+)\*\*/g;
    let bm: RegExpExecArray | null;
    while ((bm = boldRe.exec(lineText)) !== null) {
      const from = line.from + bm.index;
      const to = from + bm[0].length;
      if (insideInlineCode(from)) continue;
      decos.push(Decoration.mark({ class: "cm-live-bold" }).range(from + 2, to - 2));
      if (!rangeTouchesSelection(from, to, ranges)) {
        decos.push(Decoration.replace({}).range(from, from + 2));
        decos.push(Decoration.replace({}).range(to - 2, to));
      } else {
        decos.push(Decoration.mark({ class: "cm-live-syntax" }).range(from, from + 2));
        decos.push(Decoration.mark({ class: "cm-live-syntax" }).range(to - 2, to));
      }
    }

    // Italic (*...*)
    const italicRe = /(?<!\*)\*([^*\n]+)\*(?!\*)/g;
    let itm: RegExpExecArray | null;
    while ((itm = italicRe.exec(lineText)) !== null) {
      const from = line.from + itm.index;
      const to = from + itm[0].length;
      if (insideInlineCode(from)) continue;
      decos.push(Decoration.mark({ class: "cm-live-italic" }).range(from + 1, to - 1));
      if (!rangeTouchesSelection(from, to, ranges)) {
        decos.push(Decoration.replace({}).range(from, from + 1));
        decos.push(Decoration.replace({}).range(to - 1, to));
      } else {
        decos.push(Decoration.mark({ class: "cm-live-syntax" }).range(from, from + 1));
        decos.push(Decoration.mark({ class: "cm-live-syntax" }).range(to - 1, to));
      }
    }

    // Strikethrough (~~...~~)
    const strikeRe = /~~([^~\n]+)~~/g;
    let sm: RegExpExecArray | null;
    while ((sm = strikeRe.exec(lineText)) !== null) {
      const from = line.from + sm.index;
      const to = from + sm[0].length;
      if (insideInlineCode(from)) continue;
      decos.push(Decoration.mark({ class: "cm-live-strike" }).range(from + 2, to - 2));
      if (!rangeTouchesSelection(from, to, ranges)) {
        decos.push(Decoration.replace({}).range(from, from + 2));
        decos.push(Decoration.replace({}).range(to - 2, to));
      } else {
        decos.push(Decoration.mark({ class: "cm-live-syntax" }).range(from, from + 2));
        decos.push(Decoration.mark({ class: "cm-live-syntax" }).range(to - 2, to));
      }
    }
  }

  return Decoration.set(decos, true);
}

// Quiet warm-ivory syntax tinting for Source mode (zero harsh blues/reds/underlines)
function buildSourceDecorations(state: DocLike): DecorationSet {
  const decos: Range<Decoration>[] = [];
  let inCodeFence = false;

  for (let lineNo = 1; lineNo <= state.doc.lines; lineNo++) {
    const line = state.doc.line(lineNo);
    const lineText = line.text;

    if (/^\s*```/.test(lineText)) {
      inCodeFence = !inCodeFence;
      decos.push(Decoration.line({ class: "cm-src-muted" }).range(line.from));
      continue;
    }

    if (inCodeFence) {
      decos.push(Decoration.line({ class: "cm-src-code" }).range(line.from));
      continue;
    }

    const headingMatch = /^(#{1,6})(\s+)/.exec(lineText);
    if (headingMatch) {
      decos.push(Decoration.line({ class: "cm-src-heading" }).range(line.from));
      decos.push(
        Decoration.mark({ class: "cm-src-muted" }).range(
          line.from,
          line.from + headingMatch[0].length,
        ),
      );
      continue;
    }

    const quoteMatch = /^>\s?/.exec(lineText);
    if (quoteMatch) {
      decos.push(Decoration.line({ class: "cm-src-quote" }).range(line.from));
      decos.push(
        Decoration.mark({ class: "cm-src-muted" }).range(
          line.from,
          line.from + quoteMatch[0].length,
        ),
      );
    }
  }

  return Decoration.set(decos, true);
}

const livePreviewField = StateField.define<DecorationSet>({
  create(state) {
    return buildLiveDecorations(state);
  },
  update(value, tr) {
    if (tr.docChanged || tr.selection) {
      return buildLiveDecorations(tr.state);
    }
    return value;
  },
  provide: (f) => EditorView.decorations.from(f),
});

const sourceDecorationsField = StateField.define<DecorationSet>({
  create(state) {
    return buildSourceDecorations(state);
  },
  update(value, tr) {
    if (tr.docChanged) {
      return buildSourceDecorations(tr.state);
    }
    return value;
  },
  provide: (f) => EditorView.decorations.from(f),
});

const livePreviewTheme = EditorView.theme({
  "&": {
    fontFamily: "var(--font-sans)",
    fontSize: "14px",
  },
  ".cm-content": {
    padding: "18px 22px 48px",
    lineHeight: "1.75",
    maxWidth: "70ch",
    caretColor: "var(--color-foreground)",
  },
  ".cm-line": {
    paddingLeft: "0",
    paddingRight: "0",
  },
  ".cm-live-syntax": {
    color: "var(--color-subtle-foreground)",
    fontWeight: "400",
  },
  ".cm-live-heading-marker": {
    color: "var(--color-subtle-foreground)",
    fontFamily: "var(--font-mono)",
    fontSize: "0.72em",
    fontWeight: "400",
  },
  ".cm-live-h1": {
    fontFamily: "var(--font-serif)",
    fontSize: "1.45em",
    fontWeight: "600",
    lineHeight: "1.35",
    paddingTop: "8px",
    paddingBottom: "4px",
    color: "var(--color-foreground)",
    textDecoration: "none",
  },
  ".cm-live-h2": {
    fontFamily: "var(--font-serif)",
    fontSize: "1.22em",
    fontWeight: "600",
    lineHeight: "1.4",
    paddingTop: "12px",
    paddingBottom: "3px",
    color: "var(--color-foreground)",
    textDecoration: "none",
  },
  ".cm-live-h3": {
    fontFamily: "var(--font-serif)",
    fontSize: "1.08em",
    fontWeight: "600",
    lineHeight: "1.45",
    paddingTop: "8px",
    paddingBottom: "2px",
    color: "var(--color-foreground)",
    textDecoration: "none",
  },
  ".cm-live-h4": {
    fontWeight: "600",
    paddingTop: "6px",
    color: "var(--color-foreground)",
    textDecoration: "none",
  },
  ".cm-live-h1 .katex, .cm-live-h2 .katex, .cm-live-h3 .katex": {
    fontSize: "0.95em",
    lineHeight: "1",
  },
  ".cm-live-bold": {
    fontWeight: "700",
    color: "var(--color-foreground)",
  },
  ".cm-live-italic": {
    fontStyle: "italic",
  },
  ".cm-live-strike": {
    textDecoration: "line-through",
    color: "var(--color-subtle-foreground)",
  },
  ".cm-live-inline-code": {
    fontFamily: "var(--font-mono)",
    fontSize: "0.86em",
    backgroundColor: "var(--color-surface)",
    borderRadius: "4px",
    padding: "1px 5px",
    color: "var(--color-foreground)",
  },
  ".cm-live-quote": {
    borderLeft: "2px solid var(--color-border-strong)",
    paddingLeft: "12px !important",
    color: "var(--color-muted-foreground)",
  },
  ".cm-live-code-fence": {
    fontFamily: "var(--font-mono)",
    fontSize: "11.5px",
    lineHeight: "1.5",
    color: "var(--color-subtle-foreground)",
    backgroundColor: "var(--color-surface)",
    paddingLeft: "12px !important",
    paddingRight: "12px !important",
  },
  ".cm-live-code-fence-start": {
    marginTop: "6px",
    paddingTop: "6px",
    paddingBottom: "2px",
    borderTopLeftRadius: "6px",
    borderTopRightRadius: "6px",
    borderTop: "1px solid var(--color-border)",
    borderLeft: "1px solid var(--color-border)",
    borderRight: "1px solid var(--color-border)",
  },
  ".cm-live-code-fence-end": {
    marginBottom: "6px",
    paddingTop: "2px",
    paddingBottom: "6px",
    borderBottomLeftRadius: "6px",
    borderBottomRightRadius: "6px",
    borderBottom: "1px solid var(--color-border)",
    borderLeft: "1px solid var(--color-border)",
    borderRight: "1px solid var(--color-border)",
  },
  ".cm-live-code-line": {
    fontFamily: "var(--font-mono)",
    fontSize: "12.5px",
    lineHeight: "1.65",
    backgroundColor: "var(--color-surface)",
    color: "var(--color-foreground)",
    paddingLeft: "12px !important",
    paddingRight: "12px !important",
    borderLeft: "1px solid var(--color-border)",
    borderRight: "1px solid var(--color-border)",
  },
  ".cm-live-bullet": {
    color: "var(--color-subtle-foreground)",
    fontWeight: "600",
    marginRight: "3px",
  },
  ".cm-live-checkbox": {
    cursor: "pointer",
    accentColor: "var(--color-primary)",
    verticalAlign: "middle",
    marginRight: "6px",
  },
  ".cm-live-task-done": {
    color: "var(--color-subtle-foreground)",
    textDecoration: "line-through",
  },
  ".cm-live-hr": {
    height: "1px",
    backgroundColor: "var(--color-border)",
    margin: "14px 0",
  },
  ".cm-live-math-block": {
    padding: "10px 6px",
    overflowX: "auto",
    cursor: "pointer",
    borderRadius: "6px",
    transition: "background-color 150ms ease",
  },
  ".cm-live-math-block:hover": {
    backgroundColor: "var(--color-background)",
  },
  ".cm-live-math-inline": {
    cursor: "pointer",
    padding: "0 2px",
    borderRadius: "3px",
    transition: "background-color 150ms ease",
  },
  ".cm-live-math-inline:hover": {
    backgroundColor: "var(--color-highlight-soft)",
  },
  ".cm-live-math-source": {
    fontFamily: "var(--font-mono)",
    fontSize: "12.5px",
    color: "var(--color-muted-foreground)",
    backgroundColor: "var(--color-background)",
    paddingLeft: "8px !important",
    paddingRight: "8px !important",
  },
  ".cm-live-math-source-inline": {
    fontFamily: "var(--font-mono)",
    fontSize: "0.9em",
    color: "var(--color-muted-foreground)",
    backgroundColor: "var(--color-highlight-soft)",
    borderRadius: "3px",
    padding: "0 3px",
  },
});

const sourceModeTheme = EditorView.theme({
  "&": {
    fontSize: "13px",
    fontFamily: "var(--font-mono)",
  },
  ".cm-content": {
    padding: "16px 20px 48px",
    lineHeight: "1.75",
    caretColor: "var(--color-foreground)",
  },
  ".cm-activeLine": {
    backgroundColor: "var(--color-background)",
  },
  ".cm-src-heading": {
    fontWeight: "600",
    color: "var(--color-foreground)",
  },
  ".cm-src-muted": {
    color: "var(--color-subtle-foreground)",
  },
  ".cm-src-quote": {
    color: "var(--color-muted-foreground)",
  },
  ".cm-src-code": {
    color: "var(--color-muted-foreground)",
  },
});

export function livePreviewExtension(): Extension {
  return [livePreviewField, livePreviewTheme];
}

export function sourceModeExtension(): Extension {
  return [sourceDecorationsField, sourceModeTheme];
}
