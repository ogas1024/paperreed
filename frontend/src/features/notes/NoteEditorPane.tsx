import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeft,
  Download,
  ExternalLink,
  FileText,
  Pencil,
  Plus,
  RefreshCw,
  Save,
  Trash2,
} from "lucide-react";
import { Link } from "react-router";
import { CodeMirrorEditor } from "@/features/notes/CodeMirrorEditor";
import { apiClient } from "@/shared/api/client";
import { cn } from "@/shared/lib/utils";
import { Badge, Button, Input, Select } from "@/shared/ui";

type EditorMode = "live" | "source";

interface NoteEditorPaneProps {
  scopeType?: "document" | "project";
  docId?: string;
  projectId?: string;
  initialNoteId?: string;
  initialMode?: EditorMode;
  compact?: boolean;
  embedded?: boolean;
  onBack?: () => void;
  onDeleted?: () => void;
  /** Optional text excerpt pushed from Reader selection toolbar to append into the active note. */
  pendingExcerpt?: { text: string; nonce: number } | null;
  onExcerptConsumed?: () => void;
}

export function NoteEditorPane({
  scopeType = "document",
  docId,
  projectId,
  initialNoteId,
  initialMode = "live",
  compact = false,
  embedded = false,
  onBack,
  onDeleted,
  pendingExcerpt,
  onExcerptConsumed,
}: NoteEditorPaneProps) {
  const queryClient = useQueryClient();
  const [activeNoteId, setActiveNoteId] = useState<string | null>(initialNoteId ?? null);
  const [mode, setMode] = useState<EditorMode>(initialMode);
  const [body, setBody] = useState("");
  const [etag, setEtag] = useState("");
  const [dirty, setDirty] = useState(false);
  const [conflictMsg, setConflictMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [renaming, setRenaming] = useState(false);
  const [renameTitle, setRenameTitle] = useState("");

  useEffect(() => {
    if (initialNoteId) {
      setActiveNoteId(initialNoteId);
    }
  }, [initialNoteId]);

  const scopeId = scopeType === "project" ? projectId : docId;

  const listQuery = useQuery({
    queryKey: ["notes", scopeType, scopeId],
    enabled: Boolean(scopeId) && !embedded,
    queryFn: async () => {
      if (!scopeId) return [];
      const { data, error } = await apiClient.GET("/api/v1/notes", {
        params: {
          query:
            scopeType === "project" ? { project_id: projectId } : { doc_id: docId },
        },
      });
      if (error || !data) return [];
      return data.items;
    },
  });

  useEffect(() => {
    if (!embedded && !activeNoteId && listQuery.data && listQuery.data.length > 0) {
      setActiveNoteId(listQuery.data[0]?.id ?? null);
    }
  }, [embedded, activeNoteId, listQuery.data]);

  const noteQuery = useQuery({
    queryKey: ["note", activeNoteId],
    enabled: Boolean(activeNoteId),
    queryFn: async () => {
      if (!activeNoteId) return null;
      const { data, error } = await apiClient.GET("/api/v1/notes/{note_id}", {
        params: { path: { note_id: activeNoteId } },
      });
      if (error || !data) throw new Error("无法加载笔记");
      return data;
    },
  });

  useEffect(() => {
    const n = noteQuery.data;
    if (!n) return;
    setBody(n.body_md);
    setEtag(n.etag);
    setDirty(false);
    setConflictMsg(null);
    if (n.reconciled) {
      setStatusMsg("已同步最新内容");
    }
  }, [noteQuery.data]);

  // Append excerpt pushed from Reader selection toolbar
  useEffect(() => {
    if (!pendingExcerpt || !activeNoteId) return;
    setBody((prev) =>
      prev.trim() ? `${prev.trimEnd()}\n\n${pendingExcerpt.text}\n` : `${pendingExcerpt.text}\n`,
    );
    setDirty(true);
    setStatusMsg("已插入摘录");
    onExcerptConsumed?.();
  }, [pendingExcerpt, activeNoteId, onExcerptConsumed]);

  const createMutation = useMutation({
    mutationFn: async (title: string) => {
      if (!scopeId) throw new Error("缺少归属 ID");
      const { data, error } = await apiClient.POST("/api/v1/notes", {
        body: {
          scope_type: scopeType,
          doc_id: scopeType === "document" ? docId : undefined,
          project_id: scopeType === "project" ? projectId : undefined,
          title: title.trim() || (scopeType === "project" ? "项目笔记" : "阅读笔记"),
          body_md: `# ${title.trim() || (scopeType === "project" ? "项目笔记" : "阅读笔记")}\n\n`,
        },
      });
      if (error || !data) throw new Error("新建笔记失败");
      return data;
    },
    onSuccess: (created) => {
      setCreating(false);
      setNewTitle("");
      setActiveNoteId(created.id);
      setBody(created.body_md);
      setEtag(created.etag);
      setDirty(false);
      setMode("live");
      setStatusMsg("已创建");
      void queryClient.invalidateQueries({ queryKey: ["notes", scopeType, scopeId] });
    },
  });

  const saveMutation = useMutation({
    mutationFn: async () => {
      if (!activeNoteId) throw new Error("未选择笔记");
      const { data, error, response } = await apiClient.PUT("/api/v1/notes/{note_id}", {
        params: {
          path: { note_id: activeNoteId },
          header: { "If-Match": etag },
        },
        body: { body_md: body },
      });
      if (response.status === 409) {
        throw new Error("CONFLICT");
      }
      if (error || !data) throw new Error("保存失败");
      return data;
    },
    onSuccess: (saved) => {
      setEtag(saved.etag);
      setDirty(false);
      setConflictMsg(null);
      setStatusMsg("已保存");
      void queryClient.invalidateQueries({ queryKey: ["note", activeNoteId] });
      if (docId) {
        void queryClient.invalidateQueries({ queryKey: ["notes", "doc", docId] });
      }
      window.setTimeout(() => setStatusMsg(null), 1800);
    },
    onError: (err: Error) => {
      if (err.message === "CONFLICT") {
        setConflictMsg("笔记已在外部更新，请重新加载后再编辑。");
      } else {
        setStatusMsg(err.message);
      }
    },
  });

  const renameMutation = useMutation({
    mutationFn: async (title: string) => {
      if (!activeNoteId) throw new Error("未选择笔记");
      const { data, error } = await apiClient.PATCH("/api/v1/notes/{note_id}", {
        params: {
          path: { note_id: activeNoteId },
          header: { "If-Match": etag },
        },
        body: { title: title.trim() },
      });
      if (error || !data) throw new Error("重命名失败");
      return data;
    },
    onSuccess: () => {
      setRenaming(false);
      setStatusMsg("已重命名");
      void queryClient.invalidateQueries({ queryKey: ["note", activeNoteId] });
      if (docId) {
        void queryClient.invalidateQueries({ queryKey: ["notes", "doc", docId] });
      }
    },
  });

  const deleteMutation = useMutation({
    mutationFn: async (id: string) => {
      const { error } = await apiClient.DELETE("/api/v1/notes/{note_id}", {
        params: { path: { note_id: id } },
      });
      if (error) throw new Error("删除笔记失败");
    },
    onSuccess: () => {
      setActiveNoteId(null);
      setBody("");
      setEtag("");
      setDirty(false);
      if (docId) {
        void queryClient.invalidateQueries({ queryKey: ["notes", "doc", docId] });
      }
      onDeleted?.();
    },
  });

  const notes = listQuery.data ?? [];
  const activeNote = noteQuery.data;

  return (
    <div className="flex h-full min-w-0 flex-col bg-card">
      {/* Header toolbar */}
      <div className="flex items-center justify-between gap-2 border-b border-border bg-surface/60 px-3 py-2">
        <div className="flex min-w-0 items-center gap-1.5">
          {embedded && onBack ? (
            <button
              type="button"
              onClick={onBack}
              className="inline-flex h-7 shrink-0 cursor-pointer items-center gap-1 rounded-md px-1.5 text-[12px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            >
              <ArrowLeft className="size-3.5" strokeWidth={1.75} />
              返回
            </button>
          ) : (
            <FileText className="size-3.5 shrink-0 text-muted-foreground" strokeWidth={1.75} />
          )}

          {!embedded && docId ? (
            <Select
              uiSize="sm"
              variant="ghost"
              aria-label="选择笔记"
              value={activeNoteId ?? ""}
              onChange={(e) => setActiveNoteId(e.target.value || null)}
              className="max-w-[180px] font-medium text-foreground"
            >
              {notes.length === 0 && <option value="">暂无笔记</option>}
              {notes.map((n) => (
                <option key={n.id} value={n.id}>
                  {n.title}
                </option>
              ))}
            </Select>
          ) : (
            <span className="truncate text-[13px] font-medium text-foreground">
              {activeNote?.title ?? "笔记"}
            </span>
          )}

          {!embedded && docId && (
            <Button
              size="sm"
              variant="ghost"
              className="h-7 px-1.5 text-[12px]"
              onClick={() => setCreating((v) => !v)}
              title="新建笔记"
            >
              <Plus className="size-3.5" strokeWidth={1.75} />
            </Button>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {/* Typora-style 2-mode toggle: Live WYSIWYG vs Source */}
          <div className="inline-flex rounded-md bg-muted/80 p-0.5 text-[11px]">
            {(
              [
                ["live", "实时"],
                ["source", "源码"],
              ] as const
            ).map(([k, label]) => (
              <button
                key={k}
                type="button"
                onClick={() => setMode(k)}
                className={cn(
                  "cursor-pointer rounded-sm px-2 py-0.5 transition-colors duration-150",
                  mode === k
                    ? "bg-card font-medium text-foreground shadow-[inset_0_0_0_1px_var(--color-border)]"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {label}
              </button>
            ))}
          </div>

          {activeNoteId && (
            <>
              {dirty && (
                <Button
                  size="sm"
                  variant="primary"
                  className="h-7 px-2 text-[11px]"
                  disabled={saveMutation.isPending}
                  onClick={() => saveMutation.mutate()}
                >
                  <Save className="size-3" strokeWidth={1.75} />
                  {saveMutation.isPending ? "保存中" : "保存"}
                </Button>
              )}
              <a
                href={`/api/v1/notes/${activeNoteId}/export`}
                className="inline-flex size-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                title="导出 Markdown"
                aria-label="导出 Markdown"
              >
                <Download className="size-3.5" strokeWidth={1.75} />
              </a>
              {(compact || embedded) && (
                <Link
                  to={`/notes/${activeNoteId}`}
                  className="inline-flex size-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                  title="独立标签页打开"
                  aria-label="独立标签页打开"
                >
                  <ExternalLink className="size-3.5" strokeWidth={1.75} />
                </Link>
              )}
            </>
          )}
        </div>
      </div>

      {/* Create note inline bar */}
      {creating && (
        <div className="flex items-center gap-2 border-b border-border bg-background px-3 py-2">
          <Input
            autoFocus
            value={newTitle}
            onChange={(e) => setNewTitle(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") createMutation.mutate(newTitle);
              if (e.key === "Escape") setCreating(false);
            }}
            placeholder="新笔记标题"
            className="h-7 text-[12px]"
          />
          <Button
            size="sm"
            variant="primary"
            className="h-7 shrink-0 px-2.5 text-[12px]"
            disabled={createMutation.isPending}
            onClick={() => createMutation.mutate(newTitle)}
          >
            创建
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className="h-7 shrink-0 px-2 text-[12px]"
            onClick={() => setCreating(false)}
          >
            取消
          </Button>
        </div>
      )}

      {/* Rename bar */}
      {renaming && activeNote && (
        <div className="flex items-center gap-2 border-b border-border bg-background px-3 py-2">
          <Input
            autoFocus
            value={renameTitle}
            onChange={(e) => setRenameTitle(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && renameTitle.trim()) renameMutation.mutate(renameTitle);
              if (e.key === "Escape") setRenaming(false);
            }}
            className="h-7 text-[12px]"
          />
          <Button
            size="sm"
            variant="primary"
            className="h-7 shrink-0 px-2.5 text-[12px]"
            disabled={!renameTitle.trim() || renameMutation.isPending}
            onClick={() => renameMutation.mutate(renameTitle)}
          >
            确认
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className="h-7 shrink-0 px-2 text-[12px]"
            onClick={() => setRenaming(false)}
          >
            取消
          </Button>
        </div>
      )}

      {/* Conflict alert */}
      {conflictMsg && (
        <div className="flex items-center justify-between gap-2 border-b border-border bg-highlight-soft px-3 py-2 text-[12px] text-warning">
          <span className="flex items-center gap-1.5">
            <AlertTriangle className="size-3.5 shrink-0" strokeWidth={1.75} />
            {conflictMsg}
          </span>
          <Button
            size="sm"
            variant="secondary"
            className="h-6 shrink-0 px-2 text-[11px]"
            onClick={() => void noteQuery.refetch()}
          >
            <RefreshCw className="size-3" strokeWidth={1.75} />
            重新加载
          </Button>
        </div>
      )}

      {/* Main single-pane body */}
      {!activeNoteId ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center text-[13px] text-muted-foreground">
          <p>还没有笔记</p>
          {docId && (
            <Button size="sm" variant="primary" onClick={() => setCreating(true)}>
              <Plus className="size-3.5" strokeWidth={1.75} />
              新建笔记
            </Button>
          )}
        </div>
      ) : noteQuery.isPending ? (
        <div className="animate-pulse space-y-3 p-5">
          <div className="h-4 w-1/2 rounded bg-muted" />
          <div className="h-3 w-full rounded bg-muted/70" />
          <div className="h-3 w-5/6 rounded bg-muted/70" />
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="min-h-0 flex-1 overflow-hidden">
            <CodeMirrorEditor
              value={body}
              livePreview={mode === "live"}
              onChange={(val) => {
                setBody(val);
                setDirty(true);
                setStatusMsg(null);
              }}
              onSaveShortcut={() => {
                if (dirty && !saveMutation.isPending) saveMutation.mutate();
              }}
            />
          </div>

          {/* Clean footer status bar — no internal file paths */}
          <div className="flex items-center justify-between gap-2 border-t border-border bg-surface/60 px-3 py-1.5 text-[11px] text-muted-foreground">
            <div className="flex min-w-0 items-center gap-2">
              {dirty ? (
                <Badge variant="warning" className="text-[10px]">
                  未保存
                </Badge>
              ) : statusMsg ? (
                <span className="text-foreground">{statusMsg}</span>
              ) : (
                <span className="text-subtle-foreground">⌘S / Ctrl+S 保存</span>
              )}
            </div>
            {activeNote && (
              <div className="flex shrink-0 items-center gap-1">
                <button
                  type="button"
                  onClick={() => {
                    setRenameTitle(activeNote.title);
                    setRenaming(true);
                  }}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-sm px-1.5 py-0.5 transition-colors hover:bg-muted hover:text-foreground"
                >
                  <Pencil className="size-3" strokeWidth={1.75} />
                  重命名
                </button>
                <button
                  type="button"
                  onClick={() => {
                    if (window.confirm(`确定删除笔记「${activeNote.title}」吗？`)) {
                      deleteMutation.mutate(activeNote.id);
                    }
                  }}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-sm px-1.5 py-0.5 text-muted-foreground transition-colors hover:bg-muted hover:text-destructive"
                >
                  <Trash2 className="size-3" strokeWidth={1.75} />
                  删除
                </button>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
