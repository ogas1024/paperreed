import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  RefreshCw,
  Send,
  Square,
  X,
} from "lucide-react";
import { consumeTurnEventStream, parseCitationSegments } from "@/features/chat/sse";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/generated/schema";
import { Badge, Button } from "@/shared/ui";
import type { PendingAnchorDraft } from "@/shared/workspace/store";

type CitationDTO = components["schemas"]["CitationDTO"];
type TurnEvidenceDTO = components["schemas"]["TurnEvidenceDTO"];

export interface CitationJumpTarget {
  pageNo: number;
  bbox?: number[] | null;
  blockId?: string | null;
  precision?: "exact" | "block" | "page" | "unresolved";
}

interface ReaderChatSidebarProps {
  docId: string;
  aiReady: boolean;
  embeddingReady: boolean;
  vectorStatus: string;
  pendingAnchors?: PendingAnchorDraft[];
  onRemovePendingAnchor?: (anchorId: string) => void;
  onClearPendingAnchors?: () => void;
  onJumpToCitation: (target: CitationJumpTarget) => void;
}

export function ReaderChatSidebar({
  docId,
  aiReady,
  embeddingReady,
  vectorStatus,
  pendingAnchors = [],
  onRemovePendingAnchor,
  onClearPendingAnchors,
  onJumpToCitation,
}: ReaderChatSidebarProps) {
  const queryClient = useQueryClient();
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [streamingTurnId, setStreamingTurnId] = useState<string | null>(null);
  const [streamingText, setStreamingText] = useState("");
  const [streamModeActual, setStreamModeActual] = useState<string | null>(null);
  const [streamError, setStreamError] = useState<string | null>(null);
  const [expandedEvidenceTurn, setExpandedEvidenceTurn] = useState<string | null>(null);
  const [hoveredCitationKey, setHoveredCitationKey] = useState<string | null>(null);
  const [copiedMsgId, setCopiedMsgId] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const sessionsQuery = useQuery({
    queryKey: ["sessions", "document", docId],
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/sessions", {
        params: { query: { doc_id: docId, scope_type: "document", limit: 10 } },
      });
      if (error || !data) return [];
      return data.items;
    },
  });

  useEffect(() => {
    setSessionId(null);
    setStreamingTurnId(null);
    setStreamingText("");
    setStreamModeActual(null);
    setStreamError(null);
  }, [docId]);

  useEffect(() => {
    const first = sessionsQuery.data?.[0];
    if (!sessionId && first) {
      setSessionId(first.id);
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

  const reindexMutation = useMutation({
    mutationFn: async () => {
      const { data, error } = await apiClient.POST("/api/v1/documents/{doc_id}/reindex", {
        params: { path: { doc_id: docId } },
        body: { rebuild_chunks: false, rebuild_vectors: true },
      });
      if (error || !data) throw new Error("触发向量补建失败");
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["document", docId] });
      void queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
  });

  const latestTurn = useMemo(() => {
    const turns = detailQuery.data?.turns ?? [];
    return turns.length > 0 ? turns[turns.length - 1] : null;
  }, [detailQuery.data]);

  const effectiveMode = streamModeActual ?? latestTurn?.retrieval_mode_actual ?? null;
  const showBm25Notice =
    effectiveMode === "bm25_only" || (!embeddingReady && vectorStatus !== "ready");

  async function ensureSession(): Promise<string> {
    if (sessionId) return sessionId;
    const { data, error } = await apiClient.POST("/api/v1/sessions", {
      body: {
        scope_type: "document",
        doc_id: docId,
        model_slot: "reasoning_llm",
        work_depth: "fast",
      },
    });
    if (error || !data) {
      throw new Error("无法创建单篇问答会话");
    }
    setSessionId(data.id);
    void queryClient.invalidateQueries({ queryKey: ["sessions", "document", docId] });
    return data.id;
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const trimmed = question.trim();
    if (!trimmed || streamingTurnId) return;
    setStreamError(null);

    try {
      const sid = await ensureSession();
      const selectedIds = pendingAnchors.map((a) => a.anchorId);
      const { data: turnCreated, error } = await apiClient.POST(
        "/api/v1/sessions/{session_id}/turns",
        {
          params: { path: { session_id: sid } },
          body: {
            question: trimmed,
            retrieval_method: "hybrid",
            top_k: 6,
            selected_anchor_ids: selectedIds,
          },
        },
      );
      if (error || !turnCreated) {
        setStreamError("创建提问轮次失败，请确认文献已完成解析。");
        return;
      }

      setQuestion("");
      onClearPendingAnchors?.();
      setStreamingTurnId(turnCreated.turn_id);
      setStreamingText("");
      setStreamModeActual(turnCreated.retrieval_mode_planned);
      void queryClient.invalidateQueries({ queryKey: ["session-detail", sid] });

      const controller = new AbortController();
      abortRef.current = controller;

      await consumeTurnEventStream(turnCreated.turn_id, {
        signal: controller.signal,
        onEvent: (ev) => {
          if (ev.type === "scope_snapshot") {
            setStreamModeActual(ev.payload.retrieval_mode_actual ?? ev.payload.retrieval_mode_planned);
          } else if (ev.type === "text_delta") {
            setStreamingText((prev) => prev + ev.payload.delta);
          } else if (ev.type === "message_replace") {
            setStreamingText(ev.payload.content_md);
          } else if (ev.type === "turn_failed") {
            setStreamError(
              ev.payload.error_code === "MODEL_NOT_CONFIGURED"
                ? "模型未就绪：请先在模型设置中配置对话大模型。"
                : `问答失败（${ev.payload.error_code ?? "UNKNOWN"}）`,
            );
          }
        },
      });
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setStreamError((err as Error).message || "流式问答中断");
      }
    } finally {
      abortRef.current = null;
      setStreamingTurnId(null);
      setStreamingText("");
      if (sessionId) {
        void queryClient.invalidateQueries({ queryKey: ["session-detail", sessionId] });
      }
    }
  }

  async function handleStop() {
    if (!streamingTurnId) return;
    abortRef.current?.abort();
    await apiClient.POST("/api/v1/turns/{turn_id}/stop", {
      params: { path: { turn_id: streamingTurnId } },
    });
  }

  function handleCitationClick(turnId: string, refNumber: number, citation?: CitationDTO) {
    if (citation && citation.status === "valid" && citation.page_no) {
      onJumpToCitation({
        pageNo: citation.page_no,
        bbox: citation.bbox,
        blockId: citation.block_id,
        precision: citation.block_id ? "block" : "page",
      });
      return;
    }
    void apiClient
      .GET("/api/v1/turns/{turn_id}/citations/{ref_number}", {
        params: { path: { turn_id: turnId, ref_number: refNumber } },
      })
      .then(({ data }) => {
        if (data && data.status === "valid" && data.page_no) {
          onJumpToCitation({
            pageNo: data.page_no,
            bbox: data.bbox,
            blockId: data.block_id,
            precision: data.precision ?? undefined,
          });
        }
      });
  }

  async function handleCopyRawMarkdown(msgId: string, rawMarkdown: string) {
    try {
      await navigator.clipboard.writeText(rawMarkdown);
      setCopiedMsgId(msgId);
      setTimeout(() => setCopiedMsgId((cur) => (cur === msgId ? null : cur)), 1800);
    } catch {
      // Clipboard fallback ignored in non-secure test contexts
    }
  }

  const turnsById = useMemo(() => {
    const map = new Map<string, components["schemas"]["ChatTurnSummaryDTO"]>();
    for (const t of detailQuery.data?.turns ?? []) {
      map.set(t.id, t);
    }
    return map;
  }, [detailQuery.data]);

  const messages = detailQuery.data?.messages ?? [];

  return (
    <aside className="flex h-full min-w-0 flex-col bg-card">
      {/* Header */}
      <div className="flex items-center justify-between border-b border-border bg-surface px-3 py-2">
        <div className="flex items-center gap-2">
          <span className="text-[13px] font-semibold text-foreground">论文问答 Chat</span>
          <Badge variant="neutral" className="text-[11px]">
            仅当前论文
          </Badge>
        </div>
        {effectiveMode && (
          <Badge
            variant={effectiveMode === "hybrid" ? "success" : "warning"}
            className="font-mono text-[11px]"
          >
            {effectiveMode}
          </Badge>
        )}
      </div>

      {/* Explicit degradation / offline notices (Architecture §5.9, V03) */}
      {!aiReady && (
        <div className="flex items-start gap-2 border-b border-border bg-highlight-soft px-3 py-2 text-[12px] text-warning">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
          <span>模型未就绪：请先在「设置」中配置对话大模型，原始 PDF 阅读不受影响。</span>
        </div>
      )}

      {showBm25Notice && (
        <div className="flex items-center justify-between gap-2 border-b border-border bg-surface px-3 py-2 text-[12px] text-muted-foreground">
          <span className="truncate">本轮仅关键词检索（BM25 降级）</span>
          {embeddingReady && (
            <Button
              size="sm"
              variant="secondary"
              className="h-6 shrink-0 px-2 text-[11px]"
              disabled={reindexMutation.isPending}
              onClick={() => reindexMutation.mutate()}
            >
              <RefreshCw className="size-3" />
              补建向量
            </Button>
          )}
        </div>
      )}

      {/* Messages */}
      <div className="flex-1 space-y-3 overflow-y-auto px-3 py-3 text-[13px]">
        {messages.length === 0 && !streamingTurnId && (
          <p className="py-8 text-center text-[12px] text-subtle-foreground">
            用中文或英文针对当前论文提问，或划选多处段落点击「+ 引用到 Chat」组合提问；点击回答中的 [1] 引文可悬浮预览并精准回跳。
          </p>
        )}

        {messages.map((msg) => {
          const turn = turnsById.get(msg.turn_id);
          const citeMap = new Map<number, CitationDTO>();
          for (const c of msg.citations ?? []) {
            citeMap.set(c.ref_number, c);
          }
          const evidenceList: TurnEvidenceDTO[] = turn?.evidence ?? [];
          const isExpanded = expandedEvidenceTurn === msg.turn_id;

          return (
            <div
              key={msg.id}
              className={
                msg.role === "user"
                  ? "ml-6 rounded-lg border border-border bg-surface px-3 py-2 text-foreground"
                  : "rounded-lg border border-border bg-background px-3 py-2.5 text-foreground"
              }
            >
              {msg.role === "user" ? (
                <p className="whitespace-pre-wrap leading-relaxed">{msg.content_md}</p>
              ) : (
                <>
                  <div className="whitespace-pre-wrap leading-relaxed">
                    {parseCitationSegments(msg.content_md).map((seg, idx) => {
                      if (seg.kind === "text") {
                        return <span key={idx}>{seg.text}</span>;
                      }
                      const refNo = seg.refNumber ?? 0;
                      const cite = citeMap.get(refNo);
                      const isValid = cite ? cite.status === "valid" : false;
                      if (!isValid) {
                        return (
                          <span
                            key={idx}
                            data-testid="invalid-citation"
                            title="无效或越界引文编号（已禁用跳转）"
                            className="mx-0.5 inline-flex cursor-not-allowed items-center rounded-sm border border-destructive/40 bg-destructive/10 px-1 font-mono text-[11px] text-destructive"
                          >
                            [{refNo}]
                          </span>
                        );
                      }
                      const hoverKey = `${msg.id}-${refNo}-${idx}`;
                      return (
                        <span
                          key={idx}
                          className="relative inline-block"
                          onMouseEnter={() => setHoveredCitationKey(hoverKey)}
                          onMouseLeave={() =>
                            setHoveredCitationKey((cur) => (cur === hoverKey ? null : cur))
                          }
                        >
                          <button
                            type="button"
                            data-testid="valid-citation"
                            onClick={() => handleCitationClick(msg.turn_id, refNo, cite)}
                            className="mx-0.5 inline-flex items-center rounded-sm border border-primary/30 bg-highlight-soft px-1 font-mono text-[11px] font-medium text-primary hover:bg-primary hover:text-primary-foreground"
                          >
                            [{refNo}]
                          </button>
                          {hoveredCitationKey === hoverKey && cite && (
                            <div
                              role="tooltip"
                              className="absolute bottom-full left-0 z-30 mb-1.5 w-64 rounded-md border border-border-strong bg-card p-2.5 text-left text-[11.5px] shadow-popover"
                            >
                              <div className="mb-1 flex items-center justify-between font-mono text-[10.5px] text-primary">
                                <span className="truncate">{cite.doc_title ?? "当前论文"}</span>
                                <span className="shrink-0">p.{cite.page_no ?? "?"}</span>
                              </div>
                              <p className="line-clamp-4 leading-snug text-muted-foreground">
                                {cite.snippet ?? "点击跳转定位原文"}
                              </p>
                            </div>
                          )}
                        </span>
                      );
                    })}
                  </div>

                  {/* Message footer: Raw Markdown copy channel (V11①) + Evidence toggle */}
                  <div className="mt-2 flex items-center justify-between border-t border-border pt-1.5">
                    {evidenceList.length > 0 ? (
                      <button
                        type="button"
                        onClick={() =>
                          setExpandedEvidenceTurn(isExpanded ? null : msg.turn_id)
                        }
                        className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground"
                      >
                        {isExpanded ? (
                          <ChevronDown className="size-3" />
                        ) : (
                          <ChevronRight className="size-3" />
                        )}
                        查看本轮召回证据 ({evidenceList.length})
                      </button>
                    ) : (
                      <span />
                    )}

                    <button
                      type="button"
                      data-testid="copy-raw-markdown"
                      onClick={() => void handleCopyRawMarkdown(msg.id, msg.content_md)}
                      className="inline-flex items-center gap-1 rounded-sm px-1.5 py-0.5 text-[11px] text-muted-foreground hover:bg-muted hover:text-foreground"
                      title="复制包含 LaTeX 源码的原始 Markdown"
                    >
                      {copiedMsgId === msg.id ? (
                        <>
                          <Check className="size-3 text-success" />
                          已复制 MD
                        </>
                      ) : (
                        <>
                          <Copy className="size-3" />
                          复制 Markdown
                        </>
                      )}
                    </button>
                  </div>

                  {isExpanded && evidenceList.length > 0 && (
                    <div className="mt-1.5 space-y-1.5">
                      {evidenceList.map((ev) => (
                        <button
                          key={ev.ref_number}
                          type="button"
                          onClick={() => {
                            if (ev.page_no) {
                              onJumpToCitation({
                                pageNo: ev.page_no,
                                bbox: ev.bbox,
                                blockId: ev.block_id,
                                precision: ev.block_id ? "block" : "page",
                              });
                            }
                          }}
                          className="block w-full rounded-sm border border-border bg-card p-2 text-left text-[11px] hover:border-primary"
                        >
                          <div className="flex items-center justify-between font-mono text-primary">
                            <span>
                              [{ev.ref_number}] p.{ev.page_no ?? "?"}
                            </span>
                            <span className="text-subtle-foreground">{ev.source_tool}</span>
                          </div>
                          <p className="mt-1 line-clamp-3 text-muted-foreground">{ev.snippet}</p>
                        </button>
                      ))}
                    </div>
                  )}
                </>
              )}
            </div>
          );
        })}

        {streamingTurnId && (
          <div className="rounded-lg border border-primary/30 bg-background px-3 py-2.5 text-foreground">
            <p className="whitespace-pre-wrap leading-relaxed">
              {streamingText || "正在检索原文并生成回答..."}
            </p>
          </div>
        )}

        {streamError && (
          <div className="rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2 text-[12px] text-destructive">
            {streamError}
          </div>
        )}
      </div>

      {/* Pending temporary selection drafts (RDR-002 / V08, separate from permanent annotations) */}
      {pendingAnchors.length > 0 && (
        <div className="border-t border-border bg-surface px-3 py-2">
          <div className="mb-1 flex items-center justify-between text-[11px] text-muted-foreground">
            <span>已附带临时选区 ({pendingAnchors.length})</span>
            <button
              type="button"
              onClick={onClearPendingAnchors}
              className="text-primary hover:underline"
            >
              清空
            </button>
          </div>
          <div className="flex flex-wrap gap-1">
            {pendingAnchors.map((a) => (
              <span
                key={a.anchorId}
                className="inline-flex max-w-full items-center gap-1 rounded-sm border border-border bg-card px-2 py-0.5 text-[11px]"
              >
                <span className="font-mono text-primary">p.{a.pageNo}</span>
                <span className="max-w-[160px] truncate text-foreground">{a.textQuote}</span>
                <button
                  type="button"
                  onClick={() => onRemovePendingAnchor?.(a.anchorId)}
                  className="text-muted-foreground hover:text-foreground"
                  aria-label="移除选区引用"
                >
                  <X className="size-3" />
                </button>
              </span>
            ))}
          </div>
        </div>
      )}

      {/* Input form */}
      <form onSubmit={(e) => void handleSubmit(e)} className="border-t border-border bg-surface p-2.5">
        <div className="flex items-end gap-2">
          <textarea
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder={aiReady ? "针对本文提问（中英文均可）..." : "请先配置对话模型..."}
            rows={2}
            disabled={Boolean(streamingTurnId)}
            className="flex-1 resize-none rounded-md border border-border bg-card px-2.5 py-1.5 text-[13px] text-foreground placeholder:text-subtle-foreground focus:border-primary focus:outline-none"
          />
          {streamingTurnId ? (
            <Button
              type="button"
              size="sm"
              variant="destructive"
              className="h-8 shrink-0 px-2.5"
              onClick={() => void handleStop()}
            >
              <Square className="size-3.5" />
              停止
            </Button>
          ) : (
            <Button
              type="submit"
              size="sm"
              className="h-8 shrink-0 px-2.5"
              disabled={!question.trim()}
            >
              <Send className="size-3.5" />
              提问
            </Button>
          )}
        </div>
      </form>
    </aside>
  );
}
