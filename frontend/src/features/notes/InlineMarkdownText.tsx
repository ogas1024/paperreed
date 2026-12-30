import { useMemo } from "react";
import katex from "katex";
import { cn } from "@/shared/lib/utils";

export type InlineToken =
  | { type: "text"; value: string }
  | { type: "math"; value: string }
  | { type: "code"; value: string }
  | { type: "bold"; value: string }
  | { type: "italic"; value: string }
  | { type: "strike"; value: string };

// Order matters: inline code and math take precedence over emphasis delimiters.
const INLINE_TOKEN_RE =
  /`([^`\n]+)`|(?<!\$)\$(?!\$)([^$\n]+?)(?<!\$)\$(?!\$)|\*\*([^*\n]+)\*\*|(?<!\*)\*([^*\n]+)\*(?!\*)|~~([^~\n]+)~~/g;

export function tokenizeInlineMarkdown(input: string): InlineToken[] {
  if (!input) return [];
  const tokens: InlineToken[] = [];
  let lastIndex = 0;

  INLINE_TOKEN_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = INLINE_TOKEN_RE.exec(input)) !== null) {
    if (match.index > lastIndex) {
      tokens.push({ type: "text", value: input.slice(lastIndex, match.index) });
    }

    if (match[1] !== undefined) {
      tokens.push({ type: "code", value: match[1] });
    } else if (match[2] !== undefined && match[2].trim()) {
      tokens.push({ type: "math", value: match[2] });
    } else if (match[3] !== undefined) {
      tokens.push({ type: "bold", value: match[3] });
    } else if (match[4] !== undefined) {
      tokens.push({ type: "italic", value: match[4] });
    } else if (match[5] !== undefined) {
      tokens.push({ type: "strike", value: match[5] });
    } else {
      tokens.push({ type: "text", value: match[0] });
    }

    lastIndex = match.index + match[0].length;
  }

  if (lastIndex < input.length) {
    tokens.push({ type: "text", value: input.slice(lastIndex) });
  }

  return tokens;
}

interface InlineMarkdownTextProps {
  text: string;
  className?: string;
}

export function InlineMarkdownText({ text, className }: InlineMarkdownTextProps) {
  const tokens = useMemo(() => tokenizeInlineMarkdown(text), [text]);

  return (
    <span className={cn("[&_.katex]:text-[0.95em] [&_.katex]:leading-none", className)}>
      {tokens.map((tok, idx) => {
        switch (tok.type) {
          case "math": {
            let html = "";
            try {
              html = katex.renderToString(tok.value.trim(), {
                displayMode: false,
                throwOnError: false,
                strict: false,
              });
            } catch {
              return <span key={idx}>{`$${tok.value}$`}</span>;
            }
            return (
              <span
                key={idx}
                className="inline-block align-baseline"
                dangerouslySetInnerHTML={{ __html: html }}
              />
            );
          }
          case "code":
            return (
              <code
                key={idx}
                className="rounded-sm bg-muted/80 px-1 py-px font-mono text-[0.88em] font-normal"
              >
                {tok.value}
              </code>
            );
          case "bold":
            return (
              <strong key={idx} className="font-semibold">
                {tok.value}
              </strong>
            );
          case "italic":
            return (
              <em key={idx} className="italic">
                {tok.value}
              </em>
            );
          case "strike":
            return (
              <del key={idx} className="text-subtle-foreground line-through">
                {tok.value}
              </del>
            );
          case "text":
          default:
            return <span key={idx}>{tok.value}</span>;
        }
      })}
    </span>
  );
}
