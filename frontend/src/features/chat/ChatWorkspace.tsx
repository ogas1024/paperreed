import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AtSign,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Download,
  FilePlus2,
  Plus,
  Search,
  Send,
  Square,
  Trash2,
  Wrench,
  X,
} from "lucide-react";
import { consumeTurnEventStream, parseCitationSegments } from "@/features/chat/sse";
import type { CitationJumpTarget } from "@/features/chat/ReaderChatSidebar";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/generated/schema";
import { MarkdownRenderer } from "@/shared/markdown/MarkdownRenderer";
import { Badge, Button } from "@/shared/ui";
import type { PendingAnchorDraft } from "@/shared/workspace/store";

type ScopeType = "document" | "project" | "library";
type ChatModelSlot = "fast_llm" | "reasoning_llm";
type WorkDepth = "auto" | "fast" | "deep";
type NoteProposalDTO = components["schemas"]["NoteProposalDTO"];
type ToolEventDTO = components["schemas"]["ToolEventDTO"];

interface ChatWorkspaceProps {
  scopeType: ScopeType;
  docId?: string;
  projectId?: string;
  defaultAllowedDocIds?: string[];
  externalSessionId?: string | null;
  aiReady: boolean;
  pendingAnchors?: PendingAnchorDraft[];
  onRemovePendingAnchor?: (anchorId: string) => void;
  onClearPendingAnchors?: () => void;
  onJumpToCitation?: (target: CitationJumpTarget) => void;
  onNoteApplied?: (noteId: string) => void;
}

export function ChatWorkspace({
  scopeType,
  docId,
  projectId,
  defaultAllowedDocIds,
  externalSessionId,
  aiReady,
  pendingAnchors = [],
  onRemovePendingAnchor,
  onClearPendingAnchors,
  onJumpToCitation,
  onNoteApplied,
}: ChatWorkspaceProps) {
  const queryClient = useQueryClient();
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [modelSlot, setModelSlot] = useState<ChatModelSlot>("reasoning_llm");
  const [workDepth, setWorkDepth] = useState<WorkDepth>("auto");
  const [customDocIds, setCustomDocIds] = useState<string[] | null>(null);
  const [mentionOpen, setMentionOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [streamingTurnId, setStreamingTurnId] = useState<string | null>(null);
  const [streamingText, setStreamingText] = useState("");
  const [liveTools, setLiveTools] = useState<
    Array<{ name: string; status: "running" | "ok" | "denied" | "error"; durationMs?: number }>
  >([]);
  const [streamError, setStreamError] = useState<string | null>(null);
  const [expandedToolsTurn, setExpandedToolsTurn] = useState<Record<string, boolean>>({});
  const [expandedEvidenceTurn, setExpandedEvidenceTurn] = useState<string | null>(null);
  const [copiedMsgId, setCopiedMsgId] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (externalSessionId) {
      setSessionId(externalSessionId);
    }
  }, [externalSessionId]);

  const sessionsQuery = useQuery({
    queryKey: ["sessions", scopeType, docId ?? "", projectId ?? ""],
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/sessions", {
        params: {
          query: {
            scope_type: scopeType,
            doc_id: scopeType === "document" ? docId : undefined,
            project_id: scopeType === "project" ? projectId : undefined,
            limit: 30,
          },
        },
      });
      if (error || !data) return [];
      return data.items;
    },
  });

  const allDocsQuery = useQuery({
    queryKey: ["documents-mention-list"],
    enabled: mentionOpen || customDocIds !== null,
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/documents", {
        params: { query: { limit: 100 } },
      });
      if (error || !data) return [];
      return data.items;
    },
  });

  const searchQueryResult = useQuery({
    queryKey: ["sessions-search", searchQuery],
    enabled: searchOpen && searchQuery.trim().length > 0,
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/sessions/search", {
        params: { query: { q: searchQuery.trim(), limit: 20 } },
      });
      if (error || !data) return [];
      return data.items;
    },
  });

  useEffect(() => {
    if (!sessionId && sessionsQuery.data && sessionsQuery.data.length > 0) {
      const first = sessionsQuery.data[0];
      if (first) {
        setSessionId(first.id);
        setModelSlot(first.model_slot);
        setWorkDepth(first.work_depth);
      }
    }
  }, [sessionId, sessionsQuery.data]);

  const detailQuery = useQuery({
    queryKey: ["session-detail", sessionId],
    enabled: Boolean(sessionId),
    queryFn: async () => {
      if (!sessionId) return null;
      const { data, error } = await apiClient.GET("/api/v1/sessions/{session_id}", {
        params: { path: { session_id: sessionId } },
      });
      if (error || !data) return null;
      return data;
    },
  });

  const createSessionMutation = useMutation({
    mutationFn: async () => {
      const { data, error } = await apiClient.POST("/api/v1/sessions", {
        body: {
          scope_type: scopeType,
          doc_id: scopeType === "document" ? docId : undefined,
          project_id: scopeType === "project" ? projectId : undefined,
          is_ephemeral: false,
          model_slot: modelSlot,
          work_depth: workDepth,
        },
      });
      if (error || !data) throw new Error("创建会话失败");
      return data;
    },
    onSuccess: (created) => {
      setSessionId(created.id);
      void queryClient.invalidateQueries({ queryKey: ["sessions"] });
    },
  });

  const deleteSessionMutation = useMutation({
    mutationFn: async (sid: string) => {
      await apiClient.DELETE("/api/v1/sessions/{session_id}", {
        params: { path: { session_id: sid } },
      });
    },
    onSuccess: () => {
      setSessionId(null);
      void queryClient.invalidateQueries({ queryKey: ["sessions"] });
    },
  });

  const applyProposalMutation = useMutation({
    mutationFn: async (proposalId: string) => {
      const { data, error } = await apiClient.POST("/api/v1/note-proposals/{proposal_id}/apply", {
        params: { path: { proposal_id: proposalId } },
      });
      if (error || !data) throw new Error("写入笔记失败");
      return data;
    },
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ["session-detail", sessionId] });
      void queryClient.invalidateQueries({ queryKey: ["notes"] });
      onNoteApplied?.(res.note.id);
    },
  });

  const rejectProposalMutation = useMutation({
    mutationFn: async (proposalId: string) => {
      const { data, error } = await apiClient.POST("/api/v1/note-proposals/{proposal_id}/reject", {
        params: { path: { proposal_id: proposalId } },
      });
      if (error || !data) throw new Error("取消提案失败");
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["session-detail", sessionId] });
    },
  });

  const effectiveDocIds = useMemo(() => {
    if (customDocIds !== null) return customDocIds;
    if (defaultAllowedDocIds && defaultAllowedDocIds.length > 0) return defaultAllowedDocIds;
    if (scopeType === "document" && docId) return [docId];
    return undefined;
  }, [customDocIds, defaultAllowedDocIds, scopeType, docId]);

  const docTitleById = useMemo(() => {
    const map = new Map<string, string>();
    for (const d of allDocsQuery.data ?? []) {
      map.set(d.id, d.title);
    }
    return map;
  }, [allDocsQuery.data]);

  async function ensureSessionId(): Promise<string> {
    if (sessionId) return sessionId;
    const created = await createSessionMutation.mutateAsync();
    return created.id;
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const q = question.trim();
    if (!q || streamingTurnId) return;
    setStreamError(null);
    setQuestion("");

    let sid: string;
    try {
      sid = await ensureSessionId();
    } catch {
      setStreamError("创建会话失败");
      return;
    }

    const anchorIds = pendingAnchors.map((a) => a.anchorId);
    const { data, error } = await apiClient.POST("/api/v1/sessions/{session_id}/turns", {
      params: { path: { session_id: sid } },
      body: {
        question: q,
        doc_ids: effectiveDocIds,
        model_slot: modelSlot,
        work_depth: workDepth,
        retrieval_method: "hybrid",
        top_k: 6,
        selected_anchor_ids: anchorIds,
        library_recommend_grant: false,
      },
    });
    if (error || !data) {
      setStreamError("当前范围内无可用文献或请求失败。");
      return;
    }
    if (anchorIds.length > 0) {
      onClearPendingAnchors?.();
    }

    const turnId = data.turn_id;
    setStreamingTurnId(turnId);
    setStreamingText("");
    setLiveTools([]);
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    try {
      await consumeTurnEventStream(turnId, {
        signal: ctrl.signal,
        onEvent: (ev) => {
          if (ev.type === "tool_call_started") {
            setLiveTools((prev) => [...prev, { name: ev.payload.tool_name, status: "running" }]);
          } else if (ev.type === "tool_call_finished") {
            setLiveTools((prev) => {
              const next = [...prev];
              for (let i = next.length - 1; i >= 0; i -= 1) {
                const item = next[i];
                if (item && item.name === ev.payload.tool_name && item.status === "running") {
                  next[i] = {
                    name: item.name,
                    status: ev.payload.status,
                    durationMs: ev.payload.duration_ms,
                  };
                  break;
                }
              }
              return next;
            });
          } else if (ev.type === "text_delta") {
            setStreamingText((prev) => prev + ev.payload.delta);
          } else if (ev.type === "message_replace") {
            setStreamingText(ev.payload.content_md);
          } else if (ev.type === "turn_failed") {
            setStreamError(ev.payload.error_code ?? "生成失败");
          }
        },
      });
    } catch {
      // Aborted
    } finally {
      setStreamingTurnId(null);
      setStreamingText("");
      setLiveTools([]);
      abortRef.current = null;
      await queryClient.invalidateQueries({ queryKey: ["session-detail", sid] });
      await queryClient.invalidateQueries({ queryKey: ["sessions"] });
    }
  }

  async function handleStop() {
    if (!streamingTurnId) return;
    abortRef.current?.abort();
    await apiClient.POST("/api/v1/turns/{turn_id}/stop", {
      params: { path: { turn_id: streamingTurnId } },
    });
  }

  async function handleCopyMarkdown(msgId: string, md: string) {
    try {
      await navigator.clipboard.writeText(md);
      setCopiedMsgId(msgId);
      window.setTimeout(() => setCopiedMsgId(null), 1500);
    } catch {
      // Clipboard unavailable
    }
  }

  const turnsById = useMemo(() => {
    const m = new Map<string, components["schemas"]["ChatTurnSummaryDTO"]>();
    for (const t of detailQuery.data?.turns ?? []) {
      m.set(t.id, t);
    }
    return m;
  }, [detailQuery.data]);

  const messages = detailQuery.data?.messages ?? [];

  function renderToolTimeline(turnId: string, tools: ToolEventDTO[]) {
    if (tools.length === 0) return null;
    const isOpen = Boolean(expandedToolsTurn[turnId]);
    return (
      <div className="mb-2 rounded-md border border-border bg-surface/70 px-2.5 py-1.5 text-[11px]">
        <button
          type="button"
          onClick={() =>
            setExpandedToolsTurn((prev) => ({ ...prev, [turnId]: !prev[turnId] }))
          }
          className="flex w-full items-center justify-between text-left font-medium text-muted-foreground hover:text-foreground"
        >
          <span className="inline-flex items-center gap-1.5">
            {isOpen ? <ChevronDown className="size-3" /> : <ChevronRight className="size-3" />}
            <Wrench className="size-3 text-primary" />
            已执行 {tools.length} 步研究工具调用
          </span>
          <span className="font-mono text-[10px]">
            {tools.reduce((acc, t) => acc + (t.duration_ms ?? 0), 0)} ms
          </span>
        </button>
        {isOpen && (
          <ul className="mt-1.5 space-y-1 border-t border-border pt-1.5">
            {tools.map((te) => (
              <li
                key={`${turnId}-${te.seq}`}
                className="flex items-center justify-between gap-2 font-mono text-[11px]"
              >
                <span className="truncate text-foreground">
                  {te.seq}. {te.tool_name}
                </span>
                <span className="flex shrink-0 items-center gap-1.5">
                  <Badge
                    variant={
                      te.status === "ok"
                        ? "success"
                        : te.status === "denied"
                          ? "warning"
                          : "destructive"
                    }
                    className="px-1 py-0 text-[10px]"
                  >
                    {te.status}
                  </Badge>
                  <span className="text-muted-foreground">{te.duration_ms ?? 0}ms</span>
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    );
  }

  function renderProposalCard(prop: NoteProposalDTO) {
    return (
      <div
        key={prop.id}
        className="mt-2 rounded-md border border-highlight bg-highlight-soft/40 p-2.5 text-[12px]"
      >
        <div className="mb-1.5 flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 font-medium text-foreground">
            <FilePlus2 className="size-3.5 text-highlight" />
            <span>
              笔记写入提案（{prop.write_mode === "append" ? "追加写入" : "新建笔记"}）：
              {prop.proposed_title}
            </span>
          </div>
          <Badge
            variant={
              prop.status === "applied"
                ? "success"
                : prop.status === "rejected"
                  ? "neutral"
                  : "warning"
            }
            className="text-[10px]"
          >
            {prop.status === "pending"
              ? "待确认"
              : prop.status === "applied"
                ? "已写入磁盘"
                : prop.status === "rejected"
                  ? "已取消"
                  : prop.status}
          </Badge>
        </div>
        <div className="max-h-40 overflow-y-auto rounded border border-border bg-card p-2 text-[12px]">
          <MarkdownRenderer content={prop.draft_md} />
        </div>
        {prop.status === "pending" && (
          <div className="mt-2 flex items-center justify-end gap-1.5">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              className="h-7 text-[11px]"
              disabled={rejectProposalMutation.isPending}
              onClick={() => rejectProposalMutation.mutate(prop.id)}
            >
              取消
            </Button>
            <Button
              type="button"
              size="sm"
              className="h-7 text-[11px]"
              disabled={applyProposalMutation.isPending}
              onClick={() => applyProposalMutation.mutate(prop.id)}
            >
              确认写入笔记
            </Button>
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col bg-card">
      {/* Header: Session switcher + Search + Controls */}
      <div className="flex flex-wrap items-center justify-between gap-1.5 border-b border-border bg-surface px-2.5 py-1.5">
        <div className="flex min-w-0 flex-1 items-center gap-1">
          <select
            value={sessionId ?? ""}
            onChange={(e) => setSessionId(e.target.value || null)}
            className="h-7 max-w-[170px] truncate rounded-md border border-border bg-card px-2 text-[12px]"
            aria-label="选择会话"
          >
            <option value="">新对话</option>
            {(sessionsQuery.data ?? []).map((s) => (
              <option key={s.id} value={s.id}>
                {s.title}
              </option>
            ))}
          </select>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 px-1.5"
            title="新建对话"
            onClick={() => createSessionMutation.mutate()}
          >
            <Plus className="size-3.5" />
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 px-1.5"
            title="搜索历史会话"
            onClick={() => setSearchOpen((v) => !v)}
          >
            <Search className="size-3.5" />
          </Button>
          {sessionId && (
            <>
              <a
                href={`/api/v1/sessions/${sessionId}/export`}
                className="inline-flex h-7 items-center rounded-md px-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                title="导出会话 Markdown（含文献题名与页码出处）"
              >
                <Download className="size-3.5" />
              </a>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-7 px-1.5 text-muted-foreground hover:text-destructive"
                title="删除当前会话"
                onClick={() => deleteSessionMutation.mutate(sessionId)}
              >
                <Trash2 className="size-3.5" />
              </Button>
            </>
          )}
        </div>

        <div className="flex items-center gap-1">
          <select
            value={modelSlot}
            onChange={(e) => setModelSlot(e.target.value as ChatModelSlot)}
            className="h-7 rounded-md border border-border bg-card px-1.5 text-[11px]"
            aria-label="模型档位"
          >
            <option value="reasoning_llm">强档 LLM</option>
            <option value="fast_llm">快档 LLM</option>
          </select>
          <select
            value={workDepth}
            onChange={(e) => setWorkDepth(e.target.value as WorkDepth)}
            className="h-7 rounded-md border border-border bg-card px-1.5 text-[11px]"
            aria-label="工作深度"
          >
            <option value="auto">自动深度</option>
            <option value="fast">快速 RAG</option>
            <option value="deep">深入 Agent</option>
          </select>
        </div>
      </div>

      {/* History Search Panel */}
      {searchOpen && (
        <div className="border-b border-border bg-background px-2.5 py-2">
          <div className="flex items-center gap-1.5">
            <input
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="按标题或消息正文搜索历史会话..."
              className="h-7 flex-1 rounded-md border border-border bg-card px-2 text-[12px]"
            />
            <button
              type="button"
              onClick={() => setSearchOpen(false)}
              className="rounded p-1 text-muted-foreground hover:bg-muted"
            >
              <X className="size-3.5" />
            </button>
          </div>
          {searchQueryResult.data && searchQueryResult.data.length > 0 && (
            <ul className="mt-1.5 max-h-36 space-y-1 overflow-y-auto text-[11px]">
              {searchQueryResult.data.map((hit) => (
                <li key={hit.session.id}>
                  <button
                    type="button"
                    onClick={() => {
                      setSessionId(hit.session.id);
                      setSearchOpen(false);
                    }}
                    className="w-full rounded border border-border bg-card px-2 py-1 text-left hover:border-primary"
                  >
                    <div className="font-medium text-foreground">{hit.session.title}</div>
                    <div className="truncate text-muted-foreground">{hit.matched_snippet}</div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {/* Messages area */}
      <div className="flex-1 space-y-3 overflow-y-auto px-3 py-3 text-[13px]">
        {messages.length === 0 && !streamingTurnId && (
          <div className="rounded-md border border-border bg-background p-3 text-[12px] text-muted-foreground">
            基于当前授权范围进行学术查证。支持使用下方 `@` 动态增减参考论文，或要求 Agent
            将讨论要点整理为待确认的 Markdown 笔记。
          </div>
        )}

        {messages.map((m) => {
          const turn = turnsById.get(m.turn_id);
          if (m.role === "user") {
            return (
              <div
                key={m.id}
                className="ml-8 rounded-lg bg-surface px-3 py-2 text-[13px] text-foreground"
              >
                {m.content_md}
              </div>
            );
          }

          const segments = parseCitationSegments(m.content_md);
          const citeMap = new Map((m.citations ?? []).map((c) => [c.ref_number, c]));

          return (
            <div key={m.id} className="rounded-lg border border-border bg-background p-3">
              {turn && renderToolTimeline(turn.id, turn.tool_events ?? [])}

              <div className="leading-relaxed text-foreground whitespace-pre-wrap">
                {segments.map((seg, idx) => {
                  if (seg.kind === "text") return <span key={idx}>{seg.text}</span>;
                  const refNo = seg.refNumber ?? 0;
                  const cite = citeMap.get(refNo);
                  const isValid = cite?.status === "valid" && cite.page_no != null;
                  if (!isValid) {
                    return (
                      <span
                        key={idx}
                        className="mx-0.5 inline-flex items-center rounded bg-muted px-1 font-mono text-[11px] text-muted-foreground line-through"
                        title="无效引用（不在本轮证据账本内）"
                      >
                        {seg.text}
                      </span>
                    );
                  }
                  return (
                    <button
                      key={idx}
                      type="button"
                      onClick={() =>
                        onJumpToCitation?.({
                          pageNo: cite.page_no ?? 1,
                          bbox: cite.bbox,
                          blockId: cite.block_id,
                          precision: "block",
                        })
                      }
                      title={`${cite.doc_title ?? ""} p.${cite.page_no}: ${(cite.snippet ?? "").slice(0, 120)}`}
                      className="mx-0.5 inline-flex items-center rounded bg-highlight-soft px-1 font-mono text-[11px] font-medium text-primary hover:bg-primary hover:text-primary-foreground"
                    >
                      {seg.text}
                    </button>
                  );
                })}
              </div>

              {(turn?.note_proposals ?? []).map((prop) => renderProposalCard(prop))}

              <div className="mt-2 flex items-center justify-between border-t border-border pt-1.5 text-[11px] text-muted-foreground">
                <div className="flex items-center gap-2">
                  {turn && (turn.evidence ?? []).length > 0 && (
                    <button
                      type="button"
                      onClick={() =>
                        setExpandedEvidenceTurn((cur) => (cur === turn.id ? null : turn.id))
                      }
                      className="text-primary hover:underline"
                    >
                      查看本轮证据 ({(turn.evidence ?? []).length})
                    </button>
                  )}
                  {turn?.retrieval_mode_actual && (
                    <span className="font-mono text-[10px]">{turn.retrieval_mode_actual}</span>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => void handleCopyMarkdown(m.id, m.content_md)}
                  className="inline-flex items-center gap-1 hover:text-foreground"
                >
                  {copiedMsgId === m.id ? <Check className="size-3" /> : <Copy className="size-3" />}
                  {copiedMsgId === m.id ? "已复制" : "复制 Markdown"}
                </button>
              </div>

              {turn && expandedEvidenceTurn === turn.id && (
                <div className="mt-2 space-y-1.5 border-t border-border pt-2 text-[11px]">
                  {(turn.evidence ?? []).map((ev) => (
                    <div key={ev.ref_number} className="rounded border border-border bg-card p-2">
                      <div className="mb-0.5 flex items-center justify-between font-mono text-[10px] text-muted-foreground">
                        <span>
                          [{ev.ref_number}] {ev.doc_title ?? ev.source_kind}
                          {ev.page_no ? ` · p.${ev.page_no}` : ""}
                        </span>
                        <span>{ev.source_tool}</span>
                      </div>
                      <p className="line-clamp-3 text-foreground">{ev.snippet}</p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          );
        })}

        {streamingTurnId && (
          <div className="rounded-lg border border-border bg-background p-3">
            {liveTools.length > 0 && (
              <div className="mb-2 space-y-1 rounded border border-border bg-surface px-2 py-1.5 font-mono text-[11px]">
                {liveTools.map((lt, idx) => (
                  <div key={idx} className="flex items-center justify-between">
                    <span>
                      {idx + 1}. {lt.name}
                    </span>
                    <span className="text-muted-foreground">
                      {lt.status === "running" ? "执行中..." : `${lt.status} · ${lt.durationMs ?? 0}ms`}
                    </span>
                  </div>
                ))}
              </div>
            )}
            <div className="whitespace-pre-wrap text-foreground">
              {streamingText || "正在检索与思考..."}
            </div>
          </div>
        )}

        {streamError && (
          <div className="rounded-md border border-destructive/40 bg-destructive/5 px-2.5 py-1.5 text-[12px] text-destructive">
            {streamError}
          </div>
        )}
      </div>

      {/* Pending anchors + @ dynamic scope chips */}
      <div className="border-t border-border bg-surface px-2.5 py-2">
        {(pendingAnchors.length > 0 || (customDocIds && customDocIds.length > 0)) && (
          <div className="mb-1.5 flex flex-wrap items-center gap-1">
            {pendingAnchors.map((a) => (
              <span
                key={a.anchorId}
                className="inline-flex max-w-[180px] items-center gap-1 rounded bg-highlight-soft px-1.5 py-0.5 text-[11px] text-foreground"
              >
                <span className="truncate">p.{a.pageNo}: {a.textQuote}</span>
                {onRemovePendingAnchor && (
                  <button type="button" onClick={() => onRemovePendingAnchor(a.anchorId)}>
                    <X className="size-3" />
                  </button>
                )}
              </span>
            ))}
            {customDocIds?.map((did) => (
              <span
                key={did}
                className="inline-flex max-w-[180px] items-center gap-1 rounded bg-primary/10 px-1.5 py-0.5 text-[11px] text-primary"
              >
                <span className="truncate">@{docTitleById.get(did) ?? did.slice(0, 8)}</span>
                <button
                  type="button"
                  onClick={() =>
                    setCustomDocIds((prev) => {
                      const next = (prev ?? []).filter((id) => id !== did);
                      return next.length > 0 ? next : null;
                    })
                  }
                >
                  <X className="size-3" />
                </button>
              </span>
            ))}
          </div>
        )}

        {mentionOpen && (
          <div className="mb-1.5 max-h-36 overflow-y-auto rounded-md border border-border bg-card p-1.5 shadow-popover">
            <div className="mb-1 flex items-center justify-between px-1 text-[11px] text-muted-foreground">
              <span>选择本轮 @ 参考论文范围</span>
              <button
                type="button"
                onClick={() => setMentionOpen(false)}
                className="hover:text-foreground"
              >
                <X className="size-3" />
              </button>
            </div>
            {(allDocsQuery.data ?? []).map((d) => {
              const activeSet = new Set(effectiveDocIds ?? []);
              const checked = activeSet.has(d.id);
              return (
                <label
                  key={d.id}
                  className="flex cursor-pointer items-center gap-2 rounded px-1.5 py-1 text-[12px] hover:bg-muted"
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={(e) => {
                      const base = new Set(effectiveDocIds ?? []);
                      if (e.target.checked) base.add(d.id);
                      else base.delete(d.id);
                      setCustomDocIds(Array.from(base));
                    }}
                  />
                  <span className="truncate">{d.title}</span>
                </label>
              );
            })}
          </div>
        )}

        <form onSubmit={(e) => void handleSubmit(e)} className="flex items-center gap-1.5">
          <Button
            type="button"
            variant="secondary"
            size="sm"
            className="h-8 px-2"
            title="@ 动态增减参考论文"
            onClick={() => setMentionOpen((v) => !v)}
          >
            <AtSign className="size-3.5" />
          </Button>
          <input
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder={aiReady ? "输入研究问题（支持 @ 调范围、要求整理笔记）..." : "模型未就绪"}
            disabled={!aiReady || Boolean(streamingTurnId)}
            className="h-8 flex-1 rounded-md border border-border bg-card px-2.5 text-[13px] focus:border-primary focus:outline-none"
          />
          {streamingTurnId ? (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              className="h-8 px-2.5"
              onClick={() => void handleStop()}
            >
              <Square className="size-3.5" />
            </Button>
          ) : (
            <Button
              type="submit"
              size="sm"
              className="h-8 px-2.5"
              disabled={!aiReady || !question.trim()}
            >
              <Send className="size-3.5" />
            </Button>
          )}
        </form>
      </div>
    </div>
  );
}
