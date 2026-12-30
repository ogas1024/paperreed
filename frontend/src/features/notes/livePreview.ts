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

function buildLiveDecorations(state: {
  doc: { toString(): string; lines: number; line(n: number): { from: number; to: number; text: string; number: number } };
  selection: { ranges: readonly { from: number; to: number }[] };
}): DecorationSet {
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
      inCodeFence = !inCodeFence;
      decos.push(Decoration.line({ class: "cm-live-code-fence" }).range(line.from));
      continue;
    }

    if (inCodeFence) {
      decos.push(Decoration.line({ class: "cm-live-code-line" }).range(line.from));
      continue;
    }

    if (insideBlockMath(line.from)) {
      continue;
    }

    // Horizontal rule
    if (/^\s*(?:---+|\*\*\*+|___+)\s*$/.test(lineText)) {
      if (!lineActive) {
        decos.push(Decoration.replace({ widget: new HrWidget() }).range(line.from, line.to));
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
      }
    }

    // Blockquote
    const quoteMatch = /^>\s?/.exec(lineText);
    if (quoteMatch) {
      decos.push(Decoration.line({ class: "cm-live-quote" }).range(line.from));
      if (!lineActive) {
        decos.push(Decoration.replace({}).range(line.from, line.from + quoteMatch[0].length));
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
      if (bulletMatch && !lineActive) {
        const bulletFrom = line.from + (bulletMatch[1]?.length ?? 0);
        const bulletTo = bulletFrom + (bulletMatch[2]?.length ?? 1);
        decos.push(
          Decoration.replace({ widget: new BulletWidget() }).range(bulletFrom, bulletTo),
        );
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
      }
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

const livePreviewTheme = EditorView.theme({
  "&": {
    fontFamily: '"Inter", "PingFang SC", "Noto Sans SC", system-ui, -apple-system, sans-serif',
    fontSize: "14px",
  },
  ".cm-content": {
    padding: "16px 20px",
    lineHeight: "1.75",
    maxWidth: "70ch",
  },
  ".cm-live-h1": {
    fontFamily: '"Source Serif 4", "Noto Serif SC", Georgia, "Songti SC", serif',
    fontSize: "1.45em",
    fontWeight: "600",
    lineHeight: "1.35",
    paddingTop: "8px",
    paddingBottom: "4px",
    color: "#141413",
  },
  ".cm-live-h2": {
    fontFamily: '"Source Serif 4", "Noto Serif SC", Georgia, "Songti SC", serif',
    fontSize: "1.2em",
    fontWeight: "600",
    lineHeight: "1.4",
    paddingTop: "10px",
    paddingBottom: "2px",
    color: "#141413",
  },
  ".cm-live-h3": {
    fontFamily: '"Source Serif 4", "Noto Serif SC", Georgia, "Songti SC", serif',
    fontSize: "1.06em",
    fontWeight: "600",
    lineHeight: "1.45",
    paddingTop: "6px",
    color: "#141413",
  },
  ".cm-live-h4": {
    fontWeight: "600",
    color: "#141413",
  },
  ".cm-live-bold": {
    fontWeight: "600",
    color: "#141413",
  },
  ".cm-live-italic": {
    fontStyle: "italic",
  },
  ".cm-live-strike": {
    textDecoration: "line-through",
    color: "#8A8881",
  },
  ".cm-live-inline-code": {
    fontFamily: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace',
    fontSize: "0.88em",
    backgroundColor: "#F4F2EC",
    borderRadius: "4px",
    padding: "1px 4px",
    color: "#141413",
  },
  ".cm-live-quote": {
    borderLeft: "2px solid #D1CDC2",
    paddingLeft: "12px !important",
    color: "#5E5D59",
  },
  ".cm-live-code-fence": {
    fontFamily: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace',
    fontSize: "12px",
    color: "#8A8881",
  },
  ".cm-live-code-line": {
    fontFamily: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace',
    fontSize: "12.5px",
    backgroundColor: "#F4F2EC",
  },
  ".cm-live-bullet": {
    color: "#8A8881",
    fontWeight: "600",
    marginRight: "2px",
  },
  ".cm-live-checkbox": {
    cursor: "pointer",
    accentColor: "#141413",
    verticalAlign: "middle",
    marginRight: "4px",
  },
  ".cm-live-task-done": {
    color: "#8A8881",
    textDecoration: "line-through",
  },
  ".cm-live-hr": {
    height: "1px",
    backgroundColor: "#E5E2D9",
    margin: "12px 0",
  },
  ".cm-live-math-block": {
    padding: "8px 4px",
    overflowX: "auto",
    cursor: "pointer",
    borderRadius: "6px",
  },
  ".cm-live-math-block:hover": {
    backgroundColor: "#FAF9F5",
  },
  ".cm-live-math-inline": {
    cursor: "pointer",
    padding: "0 2px",
    borderRadius: "3px",
  },
  ".cm-live-math-inline:hover": {
    backgroundColor: "#FBF0DF",
  },
});

export function livePreviewExtension(): Extension {
  return [livePreviewField, livePreviewTheme];
}
