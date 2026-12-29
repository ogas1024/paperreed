import { useEffect, useRef, useState, type FormEvent, type PointerEvent as ReactPointerEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUpRight, GripHorizontal, Minus, Send, Square, X } from "lucide-react";
import { consumeTurnEventStream } from "@/features/chat/sse";
import type { QuickChatWindow } from "@/features/quick-chat/state";
import { apiClient } from "@/shared/api/client";
import { Button } from "@/shared/ui";

interface QuickChatPopoverProps {
  win: QuickChatWindow;
  aiReady: boolean;
  onMove: (x: number, y: number) => void;
  onMinimize: () => void;
  onDiscard: () => void;
  onPromote: (promotedSessionId: string) => void;
}

export function QuickChatPopover({
  win,
  aiReady,
  onMove,
  onMinimize,
  onDiscard,
  onPromote,
}: QuickChatPopoverProps) {
  const queryClient = useQueryClient();
  const [question, setQuestion] = useState("");
  const [streamingTurnId, setStreamingTurnId] = useState<string | null>(null);
  const [streamingText, setStreamingText] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [promoting, setPromoting] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const dragOriginRef = useRef<{ startX: number; startY: number; winX: number; winY: number } | null>(
    null,
  );

  // 60s heartbeat to renew ephemeral lease while popover is alive (Architecture §5.6)
  useEffect(() => {
    const timer = window.setInterval(() => {
      void apiClient.POST("/api/v1/sessions/{session_id}/heartbeat", {
        params: { path: { session_id: win.sessionId } },
      });
    }, 60_000);
    return () => window.clearInterval(timer);
  }, [win.sessionId]);

  const detailQuery = useQuery({
    queryKey: ["session-detail", win.sessionId],
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/sessions/{session_id}", {
        params: { path: { session_id: win.sessionId } },
      });
      if (error || !data) return null;
      return data;
    },
  });

  function handlePointerDown(e: ReactPointerEvent<HTMLDivElement>) {
    dragOriginRef.current = {
      startX: e.clientX,
      startY: e.clientY,
      winX: win.x,
      winY: win.y,
    };
    e.currentTarget.setPointerCapture(e.pointerId);
  }

  function handlePointerMove(e: ReactPointerEvent<HTMLDivElement>) {
    const orig = dragOriginRef.current;
    if (!orig) return;
    onMove(orig.winX + (e.clientX - orig.startX), orig.winY + (e.clientY - orig.startY));
  }

  function handlePointerUp(e: ReactPointerEvent<HTMLDivElement>) {
    if (dragOriginRef.current) {
      dragOriginRef.current = null;
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
  }

  async function handleAsk(e: FormEvent) {
    e.preventDefault();
    const q = question.trim();
    if (!q || streamingTurnId) return;
    setErrorMsg(null);
    setQuestion("");

    const { data, error } = await apiClient.POST("/api/v1/sessions/{session_id}/turns", {
      params: { path: { session_id: win.sessionId } },
      body: {
        question: q,
        retrieval_method: "hybrid",
        top_k: 6,
        selected_anchor_ids: [win.anchorId],
        viewport: { page_no: win.pageNo },
        library_recommend_grant: false,
      },
    });
    if (error || !data) {
      setErrorMsg("发送失败，请检查模型配置。");
      return;
    }

    const turnId = data.turn_id;
    setStreamingTurnId(turnId);
    setStreamingText("");
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    try {
      await consumeTurnEventStream(turnId, {
        signal: ctrl.signal,
        onEvent: (ev) => {
          if (ev.type === "text_delta") {
            setStreamingText((prev) => prev + ev.payload.delta);
          } else if (ev.type === "message_replace") {
            setStreamingText(ev.payload.content_md);
          } else if (ev.type === "turn_failed") {
            setErrorMsg(ev.payload.error_code ?? "生成失败");
          }
        },
      });
    } catch {
      // Aborted or network closed
    } finally {
      setStreamingTurnId(null);
      setStreamingText("");
      abortRef.current = null;
      await queryClient.invalidateQueries({ queryKey: ["session-detail", win.sessionId] });
    }
  }

  async function handleStop() {
    if (!streamingTurnId) return;
    abortRef.current?.abort();
    await apiClient.POST("/api/v1/turns/{turn_id}/stop", {
      params: { path: { turn_id: streamingTurnId } },
    });
  }

  async function handlePromote() {
    if (promoting) return;
    setPromoting(true);
    try {
      const { data, error } = await apiClient.POST("/api/v1/sessions/{session_id}/promote", {
        params: { path: { session_id: win.sessionId } },
      });
      if (!error && data) {
        await queryClient.invalidateQueries({ queryKey: ["sessions"] });
        onPromote(data.id);
      }
    } finally {
      setPromoting(false);
    }
  }

  if (!win.expanded) return null;

  const messages = detailQuery.data?.messages ?? [];

  return (
    <div
      style={{
        left: `${win.x}px`,
        top: `${win.y}px`,
        width: `${win.width}px`,
        height: `${win.height}px`,
      }}
      className="fixed z-40 flex flex-col overflow-hidden rounded-lg border border-border-strong bg-card shadow-popover resize"
      data-testid="quick-chat-popover"
    >
      {/* Draggable header */}
      <div
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        className="flex h-9 shrink-0 cursor-move select-none items-center justify-between border-b border-border bg-surface px-2.5"
      >
        <div className="flex items-center gap-1.5 text-[12px] font-medium text-foreground">
          <GripHorizontal className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
          <span>Quick Chat</span>
          <span className="font-mono text-[11px] text-muted-foreground">p.{win.pageNo}</span>
        </div>
        <div className="flex items-center gap-1">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-6 px-1.5 text-[11px] text-primary"
            disabled={promoting}
            onClick={() => void handlePromote()}
            title="转入完整 Chat"
          >
            <ArrowUpRight className="size-3" />
            转入完整 Chat
          </Button>
          <button
            type="button"
            onClick={onMinimize}
            className="rounded-sm p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
            title="最小化为气泡"
          >
            <Minus className="size-3.5" />
          </button>
          <button
            type="button"
            onClick={onDiscard}
            className="rounded-sm p-1 text-muted-foreground hover:bg-muted hover:text-destructive"
            title="关闭并丢弃临时对话"
          >
            <X className="size-3.5" />
          </button>
        </div>
      </div>

      {/* Selected quote banner */}
      <div className="border-b border-border bg-highlight-soft/60 px-3 py-1.5 text-[11px] text-foreground">
        <span className="line-clamp-2 italic">“{win.textQuote}”</span>
      </div>

      {/* Messages */}
      <div className="flex-1 space-y-2.5 overflow-y-auto px-3 py-2.5 text-[13px]">
        {messages.length === 0 && !streamingTurnId && (
          <p className="text-[12px] text-muted-foreground">
            已钉住选区浮窗：滚动或点击论文正文核对图表时浮窗不会自动关闭。
          </p>
        )}
        {messages.map((m) => (
          <div
            key={m.id}
            className={
              m.role === "user"
                ? "ml-6 rounded-md bg-surface px-2.5 py-1.5 text-foreground"
                : "mr-3 rounded-md border border-border bg-background px-2.5 py-1.5 text-foreground whitespace-pre-wrap"
            }
          >
            {m.content_md}
          </div>
        ))}
        {streamingTurnId && (
          <div className="mr-3 rounded-md border border-border bg-background px-2.5 py-1.5 text-foreground whitespace-pre-wrap">
            {streamingText || "正在查证中..."}
          </div>
        )}
        {errorMsg && <p className="text-[12px] text-destructive">{errorMsg}</p>}
      </div>

      {/* Input */}
      <form
        onSubmit={(e) => void handleAsk(e)}
        className="flex items-center gap-1.5 border-t border-border bg-surface p-2"
      >
        <input
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder={aiReady ? "针对该选区追问..." : "模型未就绪"}
          disabled={!aiReady || Boolean(streamingTurnId)}
          className="h-7 flex-1 rounded-md border border-border bg-card px-2 text-[12px] focus:border-primary focus:outline-none"
        />
        {streamingTurnId ? (
          <Button type="button" variant="secondary" size="sm" className="h-7 px-2" onClick={() => void handleStop()}>
            <Square className="size-3" />
          </Button>
        ) : (
          <Button type="submit" size="sm" className="h-7 px-2" disabled={!aiReady || !question.trim()}>
            <Send className="size-3" />
          </Button>
        )}
      </form>
    </div>
  );
}
