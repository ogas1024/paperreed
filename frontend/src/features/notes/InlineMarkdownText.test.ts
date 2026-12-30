import { describe, expect, it } from "vitest";
import { tokenizeInlineMarkdown } from "@/features/notes/InlineMarkdownText";

describe("tokenizeInlineMarkdown", () => {
  it("returns plain text token for simple titles", () => {
    expect(tokenizeInlineMarkdown("精读笔记")).toEqual([{ type: "text", value: "精读笔记" }]);
  });

  it("parses inline math, code, bold, italic, and strikethrough", () => {
    const tokens = tokenizeInlineMarkdown(
      "关于 $\\mathcal{L}_1$ 与 `FFT` 的 **核心** *推导* ~~旧版~~",
    );
    expect(tokens).toEqual([
      { type: "text", value: "关于 " },
      { type: "math", value: "\\mathcal{L}_1" },
      { type: "text", value: " 与 " },
      { type: "code", value: "FFT" },
      { type: "text", value: " 的 " },
      { type: "bold", value: "核心" },
      { type: "text", value: " " },
      { type: "italic", value: "推导" },
      { type: "text", value: " " },
      { type: "strike", value: "旧版" },
    ]);
  });

  it("preserves math-like delimiters inside inline code", () => {
    expect(tokenizeInlineMarkdown("用 `$x$` 表示变量")).toEqual([
      { type: "text", value: "用 " },
      { type: "code", value: "$x$" },
      { type: "text", value: " 表示变量" },
    ]);
  });
});
