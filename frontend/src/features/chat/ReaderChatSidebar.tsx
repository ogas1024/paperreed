import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ChevronDown, ChevronRight, RefreshCw, Send, Square } from "lucide-react";
import { consumeTurnEventStream, parseCitationSegments } from "@/features/chat/sse";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/generated/schema";
import { Badge, Button } from "@/shared/ui";

type CitationDTO = components["schemas"]["CitationDTO"];
type TurnEvidenceDTO = components["schemas"]["TurnEvidenceDTO"];

interface ReaderChatSidebarProps {
  docId: string;
  aiReady: boolean;
  embeddingReady: boolean;
  vectorStatus: string;
  onJumpToCitation: (pageNo: number, bbox?: number[] | null) => void;
}

export function ReaderChatSidebar({
  docId,
  aiReady,
  embeddingReady,
  vectorStatus,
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
      const { data: turnCreated, error } = await apiClient.POST(
        "/api/v1/sessions/{session_id}/turns",
        {
          params: { path: { session_id: sid } },
          body: { question: trimmed, retrieval_method: "hybrid", top_k: 6 },
        },
      );
      if (error || !turnCreated) {
        setStreamError("创建提问轮次失败，请确认文献已完成解析。");
        return;
      }

      setQuestion("");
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
      onJumpToCitation(citation.page_no, citation.bbox);
      return;
    }
    void apiClient
      .GET("/api/v1/turns/{turn_id}/citations/{ref_number}", {
        params: { path: { turn_id: turnId, ref_number: refNumber } },
      })
      .then(({ data }) => {
        if (data && data.status === "valid" && data.page_no) {
          onJumpToCitation(data.page_no, data.bbox);
        }
      });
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
    <aside className="flex h-[calc(100vh-80px)] w-[380px] shrink-0 flex-col border-l border-border bg-card">
      {/* Header */}
      <div className="flex items-center justify-between border-b border-border bg-surface px-3 py-2">
        <div className="flex items-center gap-2">
          <span className="text-[13px] font-semibold text-foreground">固定 RAG 问答</span>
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
            用中文或英文针对当前论文提问，点击回答中的 [1] 引文将直接跳转至对应 PDF 物理页。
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
                            title="无效引用（不在本轮证据账本内）"
                            className="mx-0.5 inline-flex items-center rounded bg-muted px-1 py-0.5 font-mono text-[11px] text-subtle-foreground line-through"
                          >
                            {seg.text} 无效引用
                          </span>
                        );
                      }
                      return (
                        <button
                          key={idx}
                          type="button"
                          title={
                            cite?.page_no
                              ? `跳转至 p.${cite.page_no}：${(cite.snippet ?? "").slice(0, 80)}`
                              : "跳转至原文"
                          }
                          onClick={() => handleCitationClick(msg.turn_id, refNo, cite)}
                          className="mx-0.5 inline-flex cursor-pointer items-center rounded bg-highlight-soft px-1.5 py-0.5 font-mono text-[11px] font-medium text-primary hover:bg-primary hover:text-primary-foreground"
                        >
                          {seg.text}
                          {cite?.page_no ? ` p.${cite.page_no}` : ""}
                        </button>
                      );
                    })}
                  </div>

                  {turn && evidenceList.length > 0 && (
                    <div className="mt-2 border-t border-border pt-2">
                      <button
                        type="button"
                        onClick={() =>
                          setExpandedEvidenceTurn(isExpanded ? null : msg.turn_id)
                        }
                        className="inline-flex items-center gap-1 text-[11px] font-medium text-muted-foreground hover:text-foreground"
                      >
                        {isExpanded ? (
                          <ChevronDown className="size-3" />
                        ) : (
                          <ChevronRight className="size-3" />
                        )}
                        本轮证据账本（{evidenceList.length} 条）
                      </button>
                      {isExpanded && (
                        <div className="mt-1.5 space-y-1.5">
                          {evidenceList.map((ev) => (
                            <button
                              key={ev.ref_number}
                              type="button"
                              onClick={() => {
                                if (ev.page_no) onJumpToCitation(ev.page_no, ev.bbox);
                              }}
                              className="block w-full rounded border border-border bg-card p-2 text-left text-[11px] hover:border-border-strong"
                            >
                              <div className="mb-0.5 flex items-center justify-between font-mono text-primary">
                                <span>[{ev.ref_number}]</span>
                                <span>{ev.page_no ? `p.${ev.page_no}` : ""}</span>
                              </div>
                              <p className="line-clamp-3 text-muted-foreground">{ev.snippet}</p>
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </>
              )}
            </div>
          );
        })}

        {streamingTurnId && (
          <div className="rounded-lg border border-border bg-background px-3 py-2.5 text-foreground">
            <p className="whitespace-pre-wrap leading-relaxed">
              {streamingText || "正在检索本篇原文并生成回答..."}
            </p>
          </div>
        )}

        {streamError && (
          <div className="rounded-md border border-destructive/30 bg-card px-3 py-2 text-[12px] text-destructive">
            {streamError}
          </div>
        )}
      </div>

      {/* Composer */}
      <form onSubmit={handleSubmit} className="border-t border-border bg-surface p-2.5">
        <div className="flex items-end gap-2">
          <textarea
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder={aiReady ? "针对当前论文提问（支持中问英）..." : "模型未配置..."}
            rows={2}
            disabled={!aiReady || Boolean(streamingTurnId)}
            className="flex-1 resize-none rounded-md border border-border bg-card px-2.5 py-1.5 text-[13px] text-foreground placeholder:text-subtle-foreground focus:border-primary focus:outline-none disabled:opacity-60"
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                void handleSubmit(e);
              }
            }}
          />
          {streamingTurnId ? (
            <Button type="button" size="sm" variant="secondary" onClick={() => void handleStop()}>
              <Square className="size-3.5" />
            </Button>
          ) : (
            <Button
              type="submit"
              size="sm"
              disabled={!aiReady || !question.trim()}
              aria-label="发送提问"
            >
              <Send className="size-3.5" />
            </Button>
          )}
        </div>
      </form>
    </aside>
  );
}
