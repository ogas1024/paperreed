import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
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
import { MarkdownRenderer } from "@/shared/markdown/MarkdownRenderer";
import { Badge, Button, Input } from "@/shared/ui";

type EditorMode = "source" | "split" | "preview";

interface NoteEditorPaneProps {
  scopeType?: "document" | "project";
  docId?: string;
  projectId?: string;
  initialNoteId?: string;
  compact?: boolean;
  /** Optional text excerpt pushed from Reader selection toolbar to append into the active note. */
  pendingExcerpt?: { text: string; nonce: number } | null;
  onExcerptConsumed?: () => void;
}

export function NoteEditorPane({
  scopeType = "document",
  docId,
  projectId,
  initialNoteId,
  compact = false,
  pendingExcerpt,
  onExcerptConsumed,
}: NoteEditorPaneProps) {
  const queryClient = useQueryClient();
  const [activeNoteId, setActiveNoteId] = useState<string | null>(initialNoteId ?? null);
  const [mode, setMode] = useState<EditorMode>(compact ? "split" : "split");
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
    enabled: Boolean(scopeId),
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
    if (!activeNoteId && listQuery.data && listQuery.data.length > 0) {
      setActiveNoteId(listQuery.data[0]?.id ?? null);
    }
  }, [activeNoteId, listQuery.data]);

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
      setStatusMsg("已从磁盘自动对账最新内容");
    }
  }, [noteQuery.data]);

  // Append excerpt pushed from Reader selection toolbar
  useEffect(() => {
    if (!pendingExcerpt || !activeNoteId) return;
    setBody((prev) => (prev.trim() ? `${prev.trimEnd()}\n\n${pendingExcerpt.text}\n` : `${pendingExcerpt.text}\n`));
    setDirty(true);
    setStatusMsg("已摘录至当前笔记，请点击保存");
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
      setStatusMsg("已创建磁盘 .md 笔记");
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
      setStatusMsg("已原子写入磁盘 .md");
      void queryClient.invalidateQueries({ queryKey: ["note", activeNoteId] });
      if (docId) {
        void queryClient.invalidateQueries({ queryKey: ["notes", "doc", docId] });
      }
    },
    onError: (err: Error) => {
      if (err.message === "CONFLICT") {
        setConflictMsg("磁盘上的 .md 文件已被外部修改（ETag 冲突），请点击“重新加载”获取最新版本。");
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
      setStatusMsg("笔记已重命名");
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
    },
  });

  const notes = listQuery.data ?? [];
  const activeNote = noteQuery.data;

  return (
    <div className="flex h-full min-w-0 flex-col bg-card">
      {/* Header toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-surface px-3 py-2">
        <div className="flex min-w-0 items-center gap-1.5">
          <FileText className="size-3.5 shrink-0 text-primary" strokeWidth={1.75} />
          {docId ? (
            <select
              aria-label="选择笔记"
              value={activeNoteId ?? ""}
              onChange={(e) => setActiveNoteId(e.target.value || null)}
              className="h-7 max-w-[180px] rounded-md border border-border bg-card px-2 text-[12px] text-foreground"
            >
              {notes.length === 0 && <option value="">暂无论文笔记</option>}
              {notes.map((n) => (
                <option key={n.id} value={n.id}>
                  {n.title}
                </option>
              ))}
            </select>
          ) : (
            <span className="truncate text-[13px] font-semibold text-foreground">
              {activeNote?.title ?? "Markdown 笔记"}
            </span>
          )}
          {docId && (
            <Button
              size="sm"
              variant="secondary"
              className="h-7 px-2 text-[11px]"
              onClick={() => setCreating((v) => !v)}
              title="新建论文笔记"
            >
              <Plus className="size-3" />
              新建
            </Button>
          )}
        </div>

        <div className="flex items-center gap-1">
          <div className="inline-flex rounded-md border border-border bg-card p-0.5 text-[11px]">
            {(
              [
                ["source", "源码"],
                ["split", "分栏"],
                ["preview", "预览"],
              ] as const
            ).map(([k, label]) => (
              <button
                key={k}
                type="button"
                onClick={() => setMode(k)}
                className={
                  mode === k
                    ? "rounded-sm bg-muted px-2 py-0.5 font-medium text-foreground"
                    : "rounded-sm px-2 py-0.5 text-muted-foreground hover:text-foreground"
                }
              >
                {label}
              </button>
            ))}
          </div>

          {activeNoteId && (
            <>
              <Button
                size="sm"
                variant="primary"
                className="h-7 px-2 text-[11px]"
                disabled={!dirty || saveMutation.isPending}
                onClick={() => saveMutation.mutate()}
              >
                <Save className="size-3" />
                {saveMutation.isPending ? "保存中" : "保存"}
              </Button>
              <a
                href={`/api/v1/notes/${activeNoteId}/export`}
                className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-border bg-card text-muted-foreground hover:bg-muted hover:text-foreground"
                title="导出 .md"
              >
                <Download className="size-3" />
              </a>
              {compact && (
                <Link
                  to={`/notes/${activeNoteId}`}
                  className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-border bg-card text-muted-foreground hover:bg-muted hover:text-foreground"
                  title="全屏打开笔记"
                >
                  <ExternalLink className="size-3" />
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
            value={newTitle}
            onChange={(e) => setNewTitle(e.target.value)}
            placeholder="输入新笔记标题（如：公式推导与消融记录）"
            className="h-7 text-[12px]"
          />
          <Button
            size="sm"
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
            value={renameTitle}
            onChange={(e) => setRenameTitle(e.target.value)}
            className="h-7 text-[12px]"
          />
          <Button
            size="sm"
            className="h-7 shrink-0 px-2.5 text-[12px]"
            disabled={!renameTitle.trim() || renameMutation.isPending}
            onClick={() => renameMutation.mutate(renameTitle)}
          >
            确认改名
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
            <AlertTriangle className="size-3.5 shrink-0" />
            {conflictMsg}
          </span>
          <Button
            size="sm"
            variant="secondary"
            className="h-6 shrink-0 px-2 text-[11px]"
            onClick={() => void noteQuery.refetch()}
          >
            <RefreshCw className="size-3" />
            重新加载
          </Button>
        </div>
      )}

      {/* Main editor / preview body */}
      {!activeNoteId ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center text-[13px] text-muted-foreground">
          <p>当前论文尚无个人 Markdown 笔记。</p>
          {docId && (
            <Button size="sm" onClick={() => setCreating(true)}>
              <Plus className="size-3.5" />
              新建第一份笔记
            </Button>
          )}
        </div>
      ) : noteQuery.isPending ? (
        <p className="p-6 text-center text-[12px] text-muted-foreground">正在读取磁盘笔记...</p>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="flex min-h-0 flex-1 divide-x divide-border">
            {(mode === "source" || mode === "split") && (
              <div className={mode === "split" ? "min-w-0 flex-1 overflow-hidden" : "min-w-0 flex-1 overflow-hidden"}>
                <CodeMirrorEditor
                  value={body}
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
            )}
            {(mode === "preview" || mode === "split") && (
              <div className="min-w-0 flex-1 overflow-y-auto bg-background px-4 py-3">
                <MarkdownRenderer content={body || "_（空白笔记）_"} />
              </div>
            )}
          </div>

          {/* Footer status bar */}
          <div className="flex items-center justify-between gap-2 border-t border-border bg-surface px-3 py-1.5 text-[11px] text-muted-foreground">
            <div className="flex min-w-0 items-center gap-2">
              {activeNote && (
                <span className="truncate font-mono" title={activeNote.file_rel_path}>
                  {activeNote.file_rel_path}
                </span>
              )}
              {dirty && <Badge variant="warning" className="text-[10px]">未保存</Badge>}
              {statusMsg && <span className="text-foreground">{statusMsg}</span>}
            </div>
            {activeNote && (
              <div className="flex shrink-0 items-center gap-1">
                <button
                  type="button"
                  onClick={() => {
                    setRenameTitle(activeNote.title);
                    setRenaming(true);
                  }}
                  className="inline-flex items-center gap-0.5 rounded-sm px-1.5 py-0.5 hover:bg-muted hover:text-foreground"
                >
                  <Pencil className="size-3" />
                  重命名
                </button>
                <button
                  type="button"
                  onClick={() => {
                    if (window.confirm(`确定删除笔记「${activeNote.title}」吗？`)) {
                      deleteMutation.mutate(activeNote.id);
                    }
                  }}
                  className="inline-flex items-center gap-0.5 rounded-sm px-1.5 py-0.5 text-destructive hover:bg-muted"
                >
                  <Trash2 className="size-3" />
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
