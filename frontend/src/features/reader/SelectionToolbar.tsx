import { useState } from "react";
import {
  Copy,
  FilePlus2,
  Highlighter,
  Languages,
  MessageCircle,
  MessageSquarePlus,
  StickyNote,
  X,
} from "lucide-react";
import { Button } from "@/shared/ui";

export interface SelectionDraft {
  carrier: "structured_en" | "structured_zh" | "pdf_text" | "pdf_region";
  pageNo: number;
  bboxList: number[][];
  originRevisionId?: string | null;
  originBlockId?: string | null;
  startOffset?: number | null;
  endOffset?: number | null;
  textQuote: string;
  zhQuote?: string;
  prefix?: string;
  suffix?: string;
  x: number;
  y: number;
}

interface SelectionToolbarProps {
  selection: SelectionDraft;
  busy?: boolean;
  translatedText?: string | null;
  translating?: boolean;
  onCopy: () => void;
  onTranslate?: () => void;
  onHighlight: () => void;
  onAddAnnotation: (commentMd: string, color: "amber" | "blue" | "green" | "rose" | "purple") => void;
  onQuickChat?: () => void;
  onQuoteToChat: () => void;
  onExcerptToNote: () => void;
  onDismiss: () => void;
}

export function SelectionToolbar({
  selection,
  busy = false,
  translatedText = null,
  translating = false,
  onCopy,
  onTranslate,
  onHighlight,
  onAddAnnotation,
  onQuickChat,
  onQuoteToChat,
  onExcerptToNote,
  onDismiss,
}: SelectionToolbarProps) {
  const [commentOpen, setCommentOpen] = useState(false);
  const [commentMd, setCommentMd] = useState("");
  const [color, setColor] = useState<"amber" | "blue" | "green" | "rose" | "purple">("amber");

  const top = Math.max(52, selection.y - 48);
  const left = Math.max(16, Math.min(selection.x, window.innerWidth - 460));

  return (
    <div
      data-testid="selection-toolbar"
      style={{ top, left }}
      className="fixed z-40 rounded-lg border border-border-strong bg-card p-1.5 shadow-popover"
    >
      <div className="flex flex-wrap items-center gap-1">
        {selection.textQuote && (
          <Button
            size="sm"
            variant="ghost"
            className="h-7 px-2 text-[12px]"
            disabled={busy}
            onClick={onCopy}
          >
            <Copy className="size-3.5" />
            复制
          </Button>
        )}
        {onTranslate && selection.textQuote && selection.carrier !== "structured_zh" && (
          <Button
            size="sm"
            variant="ghost"
            className="h-7 px-2 text-[12px]"
            disabled={busy || translating}
            onClick={onTranslate}
          >
            <Languages className="size-3.5 text-primary" />
            {translating ? "翻译中..." : "选区翻译"}
          </Button>
        )}
        <Button
          size="sm"
          variant="ghost"
          className="h-7 px-2 text-[12px]"
          disabled={busy}
          onClick={onHighlight}
        >
          <Highlighter className="size-3.5 text-highlight" />
          高亮
        </Button>
        <Button
          size="sm"
          variant={commentOpen ? "secondary" : "ghost"}
          className="h-7 px-2 text-[12px]"
          disabled={busy}
          onClick={() => setCommentOpen((v) => !v)}
        >
          <StickyNote className="size-3.5 text-primary" />
          添加批注
        </Button>
        {onQuickChat && (
          <Button
            size="sm"
            variant="ghost"
            className="h-7 px-2 text-[12px]"
            disabled={busy}
            onClick={onQuickChat}
            title="打开可拖动钉住的 Quick Chat 浮窗"
          >
            <MessageCircle className="size-3.5 text-primary" />
            Quick Chat
          </Button>
        )}
        <Button
          size="sm"
          variant="ghost"
          className="h-7 px-2 text-[12px]"
          disabled={busy}
          onClick={onQuoteToChat}
          title="仅创建临时选区引用，不会留下永久高亮"
        >
          <MessageSquarePlus className="size-3.5 text-primary" />
          + 引用到 Chat
        </Button>
        <Button
          size="sm"
          variant="ghost"
          className="h-7 px-2 text-[12px]"
          disabled={busy}
          onClick={onExcerptToNote}
        >
          <FilePlus2 className="size-3.5" />
          摘录至笔记
        </Button>
        <button
          type="button"
          onClick={onDismiss}
          className="ml-0.5 rounded-sm p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
          aria-label="关闭选区工具栏"
        >
          <X className="size-3.5" />
        </button>
      </div>

      {translatedText && (
        <div
          data-testid="selection-translation-result"
          className="mt-2 max-w-[420px] rounded-md border border-border bg-surface p-2 text-[12.5px] leading-relaxed text-foreground"
        >
          <div className="mb-1 text-[11px] font-medium text-muted-foreground">选区译文</div>
          <p>{translatedText}</p>
        </div>
      )}

      {commentOpen && (
        <div className="mt-2 w-[360px] space-y-2 border-t border-border pt-2">
          <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
            <span>高亮色：</span>
            {(["amber", "blue", "green", "rose", "purple"] as const).map((c) => (
              <button
                key={c}
                type="button"
                onClick={() => setColor(c)}
                className={`h-4 w-4 rounded-full border ${
                  color === c ? "ring-2 ring-primary ring-offset-1" : "border-border-strong"
                } ${
                  c === "amber"
                    ? "bg-highlight"
                    : c === "blue"
                      ? "bg-primary"
                      : c === "green"
                        ? "bg-success"
                        : c === "rose"
                          ? "bg-destructive"
                          : "bg-muted-foreground"
                }`}
                aria-label={`选择颜色 ${c}`}
              />
            ))}
          </div>
          <textarea
            value={commentMd}
            onChange={(e) => setCommentMd(e.target.value)}
            rows={3}
            placeholder="输入 Markdown 批注（支持 $...$ KaTeX 公式）..."
            className="w-full rounded-md border border-border bg-background p-2 font-mono text-[12px] text-foreground focus:border-primary focus:outline-none"
          />
          <div className="flex justify-end gap-1.5">
            <Button size="sm" variant="ghost" className="h-7 text-[12px]" onClick={() => setCommentOpen(false)}>
              取消
            </Button>
            <Button
              size="sm"
              className="h-7 text-[12px]"
              disabled={busy}
              onClick={() => onAddAnnotation(commentMd, color)}
            >
              保存批注
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
