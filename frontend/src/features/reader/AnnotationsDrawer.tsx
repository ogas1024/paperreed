import { useState } from "react";
import { BookMarked, ListTree, Pencil, Save, Trash2, X } from "lucide-react";
import type { components } from "@/shared/api/generated/schema";
import { MarkdownRenderer } from "@/shared/markdown/MarkdownRenderer";
import { Badge, Button } from "@/shared/ui";
import type { LeftDrawerTab } from "@/shared/workspace/store";

type AnnotationDTO = components["schemas"]["AnnotationDTO"];
type DocumentBlockDTO = components["schemas"]["DocumentBlockDTO"];

interface AnnotationsDrawerProps {
  activeTab: LeftDrawerTab;
  onTabChange: (tab: LeftDrawerTab) => void;
  annotations: AnnotationDTO[];
  headings: DocumentBlockDTO[];
  onJumpToAnnotation: (ann: AnnotationDTO) => void;
  onJumpToHeading: (blk: DocumentBlockDTO) => void;
  onUpdateAnnotation: (id: string, revision: number, commentMd: string) => void;
  onDeleteAnnotation: (id: string) => void;
}

export function AnnotationsDrawer({
  activeTab,
  onTabChange,
  annotations,
  headings,
  onJumpToAnnotation,
  onJumpToHeading,
  onUpdateAnnotation,
  onDeleteAnnotation,
}: AnnotationsDrawerProps) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState("");

  return (
    <aside className="flex h-[calc(100vh-80px)] w-[270px] shrink-0 flex-col border-r border-border bg-surface">
      <div className="flex items-center border-b border-border px-2 py-1.5">
        <button
          type="button"
          onClick={() => onTabChange("annotations")}
          className={`flex flex-1 items-center justify-center gap-1 rounded-sm py-1 text-[12px] font-medium ${
            activeTab === "annotations"
              ? "bg-card text-foreground border border-border"
              : "text-muted-foreground hover:text-foreground"
          }`}
        >
          <BookMarked className="size-3.5 text-highlight" />
          批注 ({annotations.length})
        </button>
        <button
          type="button"
          onClick={() => onTabChange("outline")}
          className={`flex flex-1 items-center justify-center gap-1 rounded-sm py-1 text-[12px] font-medium ${
            activeTab === "outline"
              ? "bg-card text-foreground border border-border"
              : "text-muted-foreground hover:text-foreground"
          }`}
        >
          <ListTree className="size-3.5 text-primary" />
          大纲 ({headings.length})
        </button>
      </div>

      <div className="flex-1 overflow-y-auto p-2.5">
        {activeTab === "outline" ? (
          headings.length === 0 ? (
            <p className="py-8 text-center text-[12px] text-subtle-foreground">
              暂无提取到的章节目录。
            </p>
          ) : (
            <ul className="space-y-1">
              {headings.map((h) => (
                <li key={h.id}>
                  <button
                    type="button"
                    onClick={() => onJumpToHeading(h)}
                    className="flex w-full items-baseline justify-between gap-2 rounded-sm px-2 py-1.5 text-left text-[12.5px] text-foreground hover:bg-muted"
                  >
                    <span className="truncate">{h.text_en}</span>
                    <span className="shrink-0 font-mono text-[11px] text-subtle-foreground">
                      p.{h.page_no}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )
        ) : annotations.length === 0 ? (
          <p className="py-8 text-center text-[12px] text-subtle-foreground">
            划选正文或框选图表后点击「高亮 / 添加批注」，批注将按页序展示于此。
          </p>
        ) : (
          <div className="space-y-2.5">
            {annotations.map((ann) => {
              const isEditing = editingId === ann.id;
              return (
                <div
                  key={ann.id}
                  data-testid="annotation-item"
                  className="rounded-md border border-border bg-card p-2.5"
                >
                  <div className="mb-1.5 flex items-center justify-between gap-1">
                    <button
                      type="button"
                      onClick={() => onJumpToAnnotation(ann)}
                      className="inline-flex items-center gap-1.5 font-mono text-[11px] text-primary hover:underline"
                    >
                      <span>p.{ann.anchor.page_no}</span>
                      {ann.projection && (
                        <Badge variant="neutral" className="text-[10px]">
                          {ann.projection.precision}
                        </Badge>
                      )}
                    </button>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => {
                          setEditingId(ann.id);
                          setEditDraft(ann.comment_md);
                        }}
                        className="rounded-sm p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                        aria-label="编辑批注"
                      >
                        <Pencil className="size-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() => onDeleteAnnotation(ann.id)}
                        className="rounded-sm p-0.5 text-muted-foreground hover:bg-muted hover:text-destructive"
                        aria-label="删除批注"
                      >
                        <Trash2 className="size-3" />
                      </button>
                    </div>
                  </div>

                  {ann.anchor.text_quote && (
                    <button
                      type="button"
                      onClick={() => onJumpToAnnotation(ann)}
                      className="mb-1.5 block w-full border-l-2 border-highlight pl-2 text-left text-[12px] text-muted-foreground line-clamp-3 hover:text-foreground"
                    >
                      {ann.anchor.text_quote}
                    </button>
                  )}

                  {isEditing ? (
                    <div className="space-y-1.5">
                      <textarea
                        value={editDraft}
                        onChange={(e) => setEditDraft(e.target.value)}
                        rows={3}
                        className="w-full rounded-sm border border-border bg-background p-1.5 font-mono text-[12px]"
                      />
                      <div className="flex justify-end gap-1">
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-6 px-2 text-[11px]"
                          onClick={() => setEditingId(null)}
                        >
                          <X className="size-3" />
                        </Button>
                        <Button
                          size="sm"
                          className="h-6 px-2 text-[11px]"
                          onClick={() => {
                            onUpdateAnnotation(ann.id, ann.revision, editDraft);
                            setEditingId(null);
                          }}
                        >
                          <Save className="size-3" />
                          保存
                        </Button>
                      </div>
                    </div>
                  ) : ann.comment_md ? (
                    <MarkdownRenderer content={ann.comment_md} className="text-[12.5px]" />
                  ) : (
                    <p className="text-[11px] text-subtle-foreground">仅高亮（无批注）</p>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </aside>
  );
}
