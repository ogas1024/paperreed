import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  Download,
  ExternalLink,
  FileText,
  MoreHorizontal,
  Pencil,
  Plus,
  RefreshCw,
  Trash2,
} from "lucide-react";
import { Link } from "react-router";
import { CodeMirrorEditor } from "@/features/notes/CodeMirrorEditor";
import { InlineMarkdownText } from "@/features/notes/InlineMarkdownText";
import { apiClient } from "@/shared/api/client";
import { cn } from "@/shared/lib/utils";
import { Button, Select } from "@/shared/ui";

type EditorMode = "live" | "source";
type SaveState = "idle" | "dirty" | "saving" | "saved" | "error";

const AUTOSAVE_DELAY_MS = 1200;

function countCharacters(markdown: string): number {
  return markdown.replace(/\s+/g, "").length;
}

function countLines(markdown: string): number {
  if (!markdown) return 0;
  return markdown.split("\n").length;
}

interface NoteEditorPaneProps {
  scopeType?: "document" | "project";
  docId?: string;
  projectId?: string;
  initialNoteId?: string;
  initialMode?: EditorMode;
  compact?: boolean;
  embedded?: boolean;
  centered?: boolean;
  expandedActions?: boolean;
  headerExtra?: ReactNode;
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
  centered = false,
  expandedActions = false,
  headerExtra,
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
  const [saveState, setSaveState] = useState<SaveState>("idle");
  const [statusHint, setStatusHint] = useState<string | null>(null);
  const [conflictMsg, setConflictMsg] = useState<string | null>(null);

  const [creating, setCreating] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [renaming, setRenaming] = useState(false);
  const [renameTitle, setRenameTitle] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);

  const menuRef = useRef<HTMLDivElement | null>(null);
  const renameInputRef = useRef<HTMLInputElement | null>(null);
  const createInputRef = useRef<HTMLInputElement | null>(null);

  // Refs for race-free auto-save & Cmd+S
  const loadedNoteIdRef = useRef<string | null>(null);
  const activeNoteIdRef = useRef<string | null>(activeNoteId);
  const bodyRef = useRef(body);
  const etagRef = useRef(etag);
  const dirtyRef = useRef(false);
  const savingRef = useRef(false);
  const pendingResaveRef = useRef(false);
  const autosaveTimerRef = useRef<number | null>(null);

  activeNoteIdRef.current = activeNoteId;
  bodyRef.current = body;
  etagRef.current = etag;

  useEffect(() => {
    if (initialNoteId) {
      setActiveNoteId(initialNoteId);
    }
  }, [initialNoteId]);

  const scopeId = scopeType === "project" ? projectId : docId;

  const invalidateNoteLists = useCallback(() => {
    if (scopeId) {
      void queryClient.invalidateQueries({ queryKey: ["notes", scopeType, scopeId] });
    }
    if (docId) {
      void queryClient.invalidateQueries({ queryKey: ["notes", "doc", docId] });
    }
  }, [queryClient, scopeType, scopeId, docId]);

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

  // Sync fetched note into editor only when switching notes or when no local edits are pending
  useEffect(() => {
    const n = noteQuery.data;
    if (!n) return;
    const isDifferentNote = loadedNoteIdRef.current !== n.id;
    if (isDifferentNote || !dirtyRef.current) {
      loadedNoteIdRef.current = n.id;
      setBody(n.body_md);
      bodyRef.current = n.body_md;
      setEtag(n.etag);
      etagRef.current = n.etag;
      dirtyRef.current = false;
      pendingResaveRef.current = false;
      setConflictMsg(null);
      setSaveState("idle");
      setStatusHint(n.reconciled ? "已同步最新内容" : null);
    }
  }, [noteQuery.data]);

  // Clear timer on unmount
  useEffect(() => {
    return () => {
      if (autosaveTimerRef.current !== null) {
        window.clearTimeout(autosaveTimerRef.current);
      }
    };
  }, []);

  // Close overflow menu or delete confirmation popover on outside click or Escape
  useEffect(() => {
    if (!menuOpen && !confirmingDelete) return;
    const handlePointerDown = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
        setConfirmingDelete(false);
      }
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setMenuOpen(false);
        setConfirmingDelete(false);
      }
    };
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [menuOpen, confirmingDelete]);

  useEffect(() => {
    if (renaming) {
      renameInputRef.current?.focus();
      renameInputRef.current?.select();
    }
  }, [renaming]);

  useEffect(() => {
    if (creating) {
      createInputRef.current?.focus();
    }
  }, [creating]);

  const flushSave = useCallback(async () => {
    const noteId = activeNoteIdRef.current;
    if (!noteId || !dirtyRef.current) return;

    if (autosaveTimerRef.current !== null) {
      window.clearTimeout(autosaveTimerRef.current);
      autosaveTimerRef.current = null;
    }

    if (savingRef.current) {
      pendingResaveRef.current = true;
      return;
    }

    savingRef.current = true;
    const snapshotBody = bodyRef.current;
    const snapshotEtag = etagRef.current;
    setSaveState("saving");
    setStatusHint(null);

    try {
      const { data, error, response } = await apiClient.PUT("/api/v1/notes/{note_id}", {
        params: {
          path: { note_id: noteId },
          header: { "If-Match": snapshotEtag },
        },
        body: { body_md: snapshotBody },
      });

      if (response.status === 409) {
        setSaveState("error");
        setConflictMsg("笔记已在外部更新，请重新加载后再编辑。");
        pendingResaveRef.current = false;
        return;
      }

      if (error || !data) {
        setSaveState("error");
        setStatusHint("保存失败");
        pendingResaveRef.current = false;
        return;
      }

      // Only apply to current note if user hasn't switched away
      if (activeNoteIdRef.current === noteId) {
        setEtag(data.etag);
        etagRef.current = data.etag;
        setConflictMsg(null);
        const unchangedSinceSnapshot = bodyRef.current === snapshotBody;
        if (unchangedSinceSnapshot) {
          dirtyRef.current = false;
          setSaveState("saved");
        } else {
          pendingResaveRef.current = true;
        }
      }

      void queryClient.invalidateQueries({ queryKey: ["note", noteId] });
      invalidateNoteLists();
    } catch {
      setSaveState("error");
      setStatusHint("保存失败");
      pendingResaveRef.current = false;
    } finally {
      savingRef.current = false;
      if (pendingResaveRef.current && activeNoteIdRef.current === noteId && dirtyRef.current) {
        pendingResaveRef.current = false;
        void flushSave();
      }
    }
  }, [invalidateNoteLists, queryClient]);

  const scheduleAutosave = useCallback(() => {
    if (autosaveTimerRef.current !== null) {
      window.clearTimeout(autosaveTimerRef.current);
    }
    autosaveTimerRef.current = window.setTimeout(() => {
      autosaveTimerRef.current = null;
      void flushSave();
    }, AUTOSAVE_DELAY_MS);
  }, [flushSave]);

  const handleSaveShortcut = useCallback(() => {
    if (!activeNoteIdRef.current) return;
    if (dirtyRef.current) {
      void flushSave();
    } else {
      setSaveState("saved");
      setStatusHint(null);
    }
  }, [flushSave]);

  // Override browser Cmd+S / Ctrl+S while NoteEditorPane is mounted
  useEffect(() => {
    const onWindowKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        handleSaveShortcut();
      }
    };
    window.addEventListener("keydown", onWindowKeyDown);
    return () => window.removeEventListener("keydown", onWindowKeyDown);
  }, [handleSaveShortcut]);

  // Append excerpt pushed from Reader selection toolbar
  useEffect(() => {
    if (!pendingExcerpt || !activeNoteId) return;
    setBody((prev) => {
      const next = prev.trim()
        ? `${prev.trimEnd()}\n\n${pendingExcerpt.text}\n`
        : `${pendingExcerpt.text}\n`;
      bodyRef.current = next;
      return next;
    });
    dirtyRef.current = true;
    setSaveState("dirty");
    setStatusHint("已插入摘录");
    scheduleAutosave();
    onExcerptConsumed?.();
  }, [pendingExcerpt, activeNoteId, onExcerptConsumed, scheduleAutosave]);

  const createMutation = useMutation({
    mutationFn: async (title: string) => {
      if (!scopeId) throw new Error("缺少归属 ID");
      const trimmed = title.trim() || (scopeType === "project" ? "项目笔记" : "阅读笔记");
      const { data, error } = await apiClient.POST("/api/v1/notes", {
        body: {
          scope_type: scopeType,
          doc_id: scopeType === "document" ? docId : undefined,
          project_id: scopeType === "project" ? projectId : undefined,
          title: trimmed,
          body_md: "",
        },
      });
      if (error || !data) throw new Error("新建笔记失败");
      return data;
    },
    onSuccess: (created) => {
      setCreating(false);
      setNewTitle("");
      loadedNoteIdRef.current = created.id;
      setActiveNoteId(created.id);
      setBody(created.body_md);
      bodyRef.current = created.body_md;
      setEtag(created.etag);
      etagRef.current = created.etag;
      dirtyRef.current = false;
      setMode("live");
      setSaveState("saved");
      setStatusHint("已创建");
      invalidateNoteLists();
    },
  });

  const renameMutation = useMutation({
    mutationFn: async (title: string) => {
      if (!activeNoteId) throw new Error("未选择笔记");
      const { data, error } = await apiClient.PATCH("/api/v1/notes/{note_id}", {
        params: {
          path: { note_id: activeNoteId },
          header: { "If-Match": etagRef.current },
        },
        body: { title: title.trim() },
      });
      if (error || !data) throw new Error("重命名失败");
      return data;
    },
    onSuccess: (updated) => {
      setRenaming(false);
      setEtag(updated.etag);
      etagRef.current = updated.etag;
      setStatusHint("已重命名");
      void queryClient.invalidateQueries({ queryKey: ["note", activeNoteId] });
      invalidateNoteLists();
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
      setMenuOpen(false);
      setConfirmingDelete(false);
      loadedNoteIdRef.current = null;
      setActiveNoteId(null);
      setBody("");
      bodyRef.current = "";
      setEtag("");
      etagRef.current = "";
      dirtyRef.current = false;
      setSaveState("idle");
      invalidateNoteLists();
      onDeleted?.();
    },
  });

  const notes = listQuery.data ?? [];
  const activeNote = noteQuery.data;

  const charCount = useMemo(() => countCharacters(body), [body]);
  const lineCount = useMemo(() => countLines(body), [body]);

  const startRename = () => {
    if (!activeNote) return;
    setMenuOpen(false);
    setConfirmingDelete(false);
    setRenameTitle(activeNote.title);
    setRenaming(true);
  };

  const commitRename = () => {
    const trimmed = renameTitle.trim();
    if (!activeNote || !trimmed || trimmed === activeNote.title) {
      setRenaming(false);
      return;
    }
    renameMutation.mutate(trimmed);
  };

  const handleBack = () => {
    if (dirtyRef.current) {
      void flushSave();
    }
    onBack?.();
  };

  const handleSwitchNote = (nextId: string | null) => {
    if (dirtyRef.current) {
      void flushSave();
    }
    setActiveNoteId(nextId);
  };

  const handleReloadConflict = () => {
    dirtyRef.current = false;
    pendingResaveRef.current = false;
    setConflictMsg(null);
    void noteQuery.refetch();
  };

  return (
    <div className="flex h-full min-w-0 flex-col bg-card">
      {/* Header toolbar — fixed h-10, zero layout shift */}
      <div className="flex h-10 shrink-0 items-center justify-between gap-2 border-b border-border bg-surface/60 px-3">
        <div className="flex min-w-0 flex-1 items-center gap-1.5">
          {onBack ? (
            <>
              <button
                type="button"
                onClick={handleBack}
                className="inline-flex h-7 shrink-0 cursor-pointer items-center gap-1 rounded-md px-1.5 text-[12px] text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground active:scale-[0.98]"
              >
                <ArrowLeft className="size-3.5" strokeWidth={1.75} />
                返回
              </button>
              <span className="h-3.5 w-px shrink-0 bg-border" aria-hidden="true" />
            </>
          ) : (
            <FileText className="size-3.5 shrink-0 text-muted-foreground" strokeWidth={1.75} />
          )}

          {creating ? (
            <input
              ref={createInputRef}
              value={newTitle}
              onChange={(e) => setNewTitle(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  createMutation.mutate(newTitle);
                }
                if (e.key === "Escape") {
                  setCreating(false);
                  setNewTitle("");
                }
              }}
              onBlur={() => {
                if (newTitle.trim()) {
                  createMutation.mutate(newTitle);
                } else {
                  setCreating(false);
                }
              }}
              placeholder="输入笔记标题，回车创建"
              className="h-7 min-w-0 flex-1 rounded-md border border-border-strong bg-card px-2 text-[13px] font-medium text-foreground placeholder:font-normal placeholder:text-subtle-foreground focus:outline-none"
            />
          ) : renaming && activeNote ? (
            <input
              ref={renameInputRef}
              value={renameTitle}
              onChange={(e) => setRenameTitle(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  commitRename();
                }
                if (e.key === "Escape") {
                  setRenaming(false);
                }
              }}
              onBlur={commitRename}
              aria-label="笔记标题"
              className="h-7 min-w-0 flex-1 rounded-md border border-border-strong bg-card px-2 text-[13px] font-medium text-foreground focus:outline-none"
            />
          ) : !embedded && scopeId ? (
            <>
              <Select
                uiSize="sm"
                variant="ghost"
                aria-label="选择笔记"
                value={activeNoteId ?? ""}
                onChange={(e) => handleSwitchNote(e.target.value || null)}
                className="max-w-[180px] font-medium text-foreground"
              >
                {notes.length === 0 && <option value="">暂无笔记</option>}
                {notes.map((n) => (
                  <option key={n.id} value={n.id}>
                    {n.title}
                  </option>
                ))}
              </Select>
              <Button
                size="icon-sm"
                variant="ghost"
                onClick={() => {
                  setNewTitle("");
                  setCreating(true);
                }}
                title="新建笔记"
                aria-label="新建笔记"
              >
                <Plus className="size-3.5" strokeWidth={1.75} />
              </Button>
            </>
          ) : (
            <button
              type="button"
              onClick={startRename}
              disabled={!activeNote}
              title="点击重命名"
              className="min-w-0 truncate rounded-md px-1.5 py-0.5 text-left text-[13px] font-medium text-foreground transition-colors duration-150 hover:bg-muted disabled:pointer-events-none"
            >
              <InlineMarkdownText text={activeNote?.title ?? "笔记"} />
            </button>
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

          {activeNoteId && (compact || embedded) && (
            <Link
              to={`/notes/${activeNoteId}`}
              className="inline-flex size-7 items-center justify-center rounded-md text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground active:scale-[0.98]"
              title="独立标签页打开"
              aria-label="独立标签页打开"
            >
              <ExternalLink className="size-3.5" strokeWidth={1.75} />
            </Link>
          )}

          {activeNoteId && expandedActions ? (
            <>
              <span className="mx-0.5 h-3.5 w-px bg-border" aria-hidden="true" />
              <button
                type="button"
                onClick={startRename}
                disabled={!activeNote}
                className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-md px-2 text-[12px] text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground active:scale-[0.98] disabled:pointer-events-none disabled:opacity-40"
              >
                <Pencil className="size-3.5" strokeWidth={1.75} />
                重命名
              </button>
              <a
                href={`/api/v1/notes/${encodeURIComponent(activeNoteId)}/export`}
                className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-[12px] text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground active:scale-[0.98]"
              >
                <Download className="size-3.5" strokeWidth={1.75} />
                导出
              </a>
              <div ref={menuRef} className="relative">
                <button
                  type="button"
                  onClick={() => setConfirmingDelete((v) => !v)}
                  className={cn(
                    "inline-flex h-7 cursor-pointer items-center gap-1 rounded-md px-2 text-[12px] text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-destructive active:scale-[0.98]",
                    confirmingDelete && "bg-muted text-destructive",
                  )}
                >
                  <Trash2 className="size-3.5" strokeWidth={1.75} />
                  删除
                </button>
                {confirmingDelete && (
                  <div className="animate-popover-in absolute right-0 top-full z-30 mt-1 flex w-44 items-center justify-between gap-1 rounded-lg border border-border bg-card p-1.5 shadow-popover">
                    <button
                      type="button"
                      disabled={deleteMutation.isPending}
                      onClick={() => deleteMutation.mutate(activeNoteId)}
                      className="flex-1 cursor-pointer rounded-md bg-destructive px-2 py-1 text-center text-[11px] font-medium text-destructive-foreground transition-opacity hover:opacity-90 disabled:opacity-50"
                    >
                      {deleteMutation.isPending ? "删除中…" : "确认删除"}
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmingDelete(false)}
                      className="cursor-pointer rounded-md px-2 py-1 text-[11px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                    >
                      取消
                    </button>
                  </div>
                )}
              </div>
            </>
          ) : activeNoteId ? (
            <div ref={menuRef} className="relative">
              <button
                type="button"
                onClick={() => {
                  setMenuOpen((v) => !v);
                  setConfirmingDelete(false);
                }}
                aria-label="更多笔记操作"
                aria-expanded={menuOpen}
                title="更多操作"
                className={cn(
                  "inline-flex size-7 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground active:scale-[0.98]",
                  menuOpen && "bg-muted text-foreground",
                )}
              >
                <MoreHorizontal className="size-4" strokeWidth={1.75} />
              </button>

              {menuOpen && (
                <div className="animate-popover-in absolute right-0 top-full z-30 mt-1 w-44 rounded-lg border border-border bg-card p-1 shadow-popover">
                  <button
                    type="button"
                    onClick={startRename}
                    className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-[12px] text-foreground transition-colors hover:bg-muted"
                  >
                    <Pencil className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
                    重命名
                  </button>
                  <a
                    href={`/api/v1/notes/${encodeURIComponent(activeNoteId)}/export`}
                    onClick={() => setMenuOpen(false)}
                    className="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-[12px] text-foreground transition-colors hover:bg-muted"
                  >
                    <Download className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
                    导出 Markdown
                  </a>

                  <div className="my-1 border-t border-border" />

                  {confirmingDelete ? (
                    <div className="flex items-center justify-between gap-1 px-1.5 py-1">
                      <button
                        type="button"
                        disabled={deleteMutation.isPending}
                        onClick={() => deleteMutation.mutate(activeNoteId)}
                        className="flex-1 cursor-pointer rounded-md bg-destructive px-2 py-1 text-center text-[11px] font-medium text-destructive-foreground transition-opacity hover:opacity-90 disabled:opacity-50"
                      >
                        {deleteMutation.isPending ? "删除中…" : "确认删除"}
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmingDelete(false)}
                        className="cursor-pointer rounded-md px-2 py-1 text-[11px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                      >
                        取消
                      </button>
                    </div>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setConfirmingDelete(true)}
                      className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-[12px] text-destructive transition-colors hover:bg-muted"
                    >
                      <Trash2 className="size-3.5" strokeWidth={1.75} />
                      删除笔记
                    </button>
                  )}
                </div>
              )}
            </div>
          ) : null}

          {headerExtra}
        </div>
      </div>

      {/* Main single-pane body */}
      {!activeNoteId ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center text-[13px] text-muted-foreground">
          <p>还没有笔记</p>
          {scopeId && (
            <Button
              size="sm"
              variant="secondary"
              onClick={() => {
                setNewTitle("");
                setCreating(true);
              }}
            >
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
        <div className="relative flex min-h-0 flex-1 flex-col">
          {/* Floating conflict overlay — zero layout shift */}
          {conflictMsg && (
            <div className="animate-popover-in absolute inset-x-3 top-2 z-20 flex items-center justify-between gap-2 rounded-md border border-border bg-highlight-soft px-3 py-2 text-[12px] text-warning shadow-popover">
              <span className="flex min-w-0 items-center gap-1.5 truncate">
                <AlertTriangle className="size-3.5 shrink-0" strokeWidth={1.75} />
                <span className="truncate">{conflictMsg}</span>
              </span>
              <Button
                size="sm"
                variant="secondary"
                className="h-6 shrink-0 px-2 text-[11px]"
                onClick={handleReloadConflict}
              >
                <RefreshCw className="size-3" strokeWidth={1.75} />
                重新加载
              </Button>
            </div>
          )}

          <div className="min-h-0 flex-1 overflow-hidden">
            <CodeMirrorEditor
              value={body}
              livePreview={mode === "live"}
              centered={centered}
              onChange={(val) => {
                setBody(val);
                bodyRef.current = val;
                dirtyRef.current = true;
                setSaveState("dirty");
                setStatusHint(null);
                scheduleAutosave();
              }}
              onSaveShortcut={handleSaveShortcut}
            />
          </div>

          {/* Quiet footer status bar — fixed h-7, save status + tabular word count */}
          <div className="flex h-7 shrink-0 items-center justify-between gap-2 border-t border-border bg-surface/50 px-3 text-[11px] text-muted-foreground">
            <div className="flex min-w-0 items-center gap-1.5">
              {saveState === "saving" ? (
                <span className="inline-flex items-center gap-1.5 text-muted-foreground">
                  <span className="size-1.5 animate-pulse rounded-full bg-highlight" />
                  正在保存…
                </span>
              ) : saveState === "error" ? (
                <span className="inline-flex items-center gap-1.5 text-destructive">
                  <span>{statusHint ?? "保存失败"}</span>
                  <button
                    type="button"
                    onClick={() => void flushSave()}
                    className="cursor-pointer underline underline-offset-2 hover:opacity-80"
                  >
                    重试
                  </button>
                </span>
              ) : saveState === "dirty" ? (
                <button
                  type="button"
                  onClick={() => void flushSave()}
                  title="停止输入后将自动保存，点击或按 ⌘S 立即保存"
                  className="inline-flex cursor-pointer items-center gap-1.5 text-muted-foreground transition-colors hover:text-foreground"
                >
                  <span className="size-1.5 rounded-full bg-highlight" />
                  <span>{statusHint ? `${statusHint} · 未保存` : "未保存"}</span>
                </button>
              ) : saveState === "saved" ? (
                <span className="inline-flex items-center gap-1 text-subtle-foreground">
                  <Check className="size-3 text-success" strokeWidth={2} />
                  <span>{statusHint ?? "已保存"}</span>
                </span>
              ) : (
                <span className="text-subtle-foreground">{statusHint ?? "自动保存 · ⌘S"}</span>
              )}
            </div>

            <div className="shrink-0 tabular-nums text-subtle-foreground">
              {charCount} 字 · {lineCount} 行
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
