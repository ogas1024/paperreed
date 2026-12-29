import { useCallback, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, MessageSquare, ZoomIn, ZoomOut } from "lucide-react";
import { Link, useParams } from "react-router";
import { useAuthMe } from "@/features/auth/useAuth";
import { ReaderChatSidebar } from "@/features/chat/ReaderChatSidebar";
import { PdfCanvasViewer, type PdfHighlightTarget } from "@/features/reader/PdfCanvasViewer";
import { apiClient } from "@/shared/api/client";
import { Badge, Button } from "@/shared/ui";

export function ReaderPage() {
  const { docId } = useParams<{ docId: string }>();
  const { data: auth } = useAuthMe();
  const [scale, setScale] = useState(1.2);
  const [pageCount, setPageCount] = useState(0);
  const [jumpPage, setJumpPage] = useState(1);
  const [visiblePage, setVisiblePage] = useState(1);
  const [chatOpen, setChatOpen] = useState(true);
  const [highlightTarget, setHighlightTarget] = useState<PdfHighlightTarget | null>(null);

  const docQuery = useQuery({
    queryKey: ["document", docId],
    enabled: Boolean(docId),
    queryFn: async () => {
      if (!docId) throw new Error("Missing docId");
      const { data, error } = await apiClient.GET("/api/v1/documents/{doc_id}", {
        params: { path: { doc_id: docId } },
      });
      if (error || !data) throw new Error("无法加载文献");
      return data;
    },
  });

  const handlePageCount = useCallback((count: number) => {
    setPageCount(count);
  }, []);

  const handleVisibleChange = useCallback((pg: number) => {
    setVisiblePage(pg);
  }, []);

  const handleJumpToCitation = useCallback((pageNo: number, bbox?: number[] | null) => {
    setJumpPage(pageNo);
    setVisiblePage(pageNo);
    setHighlightTarget({ pageNo, bbox: bbox ?? null, nonce: Date.now() });
  }, []);

  if (docQuery.isPending) {
    return <p className="p-8 text-center text-[13px] text-muted-foreground">正在打开阅读器...</p>;
  }
  if (docQuery.isError || !docQuery.data) {
    return (
      <main className="mx-auto max-w-3xl p-8">
        <p className="text-[14px] text-destructive">文献不存在或无权查看。</p>
        <Link to="/library" className="mt-3 inline-block text-[13px] text-primary hover:underline">
          返回文献库
        </Link>
      </main>
    );
  }

  const doc = docQuery.data;

  return (
    <div className="flex flex-col bg-background">
      {/* 44px Reader Secondary Toolbar per DESIGN.md §5 */}
      <div className="flex h-11 items-center justify-between border-b border-border bg-card px-4">
        <div className="flex min-w-0 items-center gap-3">
          <Link
            to={`/papers/${doc.id}`}
            className="inline-flex shrink-0 items-center gap-1 text-[12px] text-muted-foreground hover:text-foreground"
          >
            <ArrowLeft className="size-3.5" />
            详情
          </Link>
          <span className="truncate font-serif text-[14px] font-semibold text-foreground">
            {doc.title}
          </span>
          {doc.parse_status === "degraded" && (
            <Badge variant="warning" className="shrink-0 text-[11px]">
              <AlertTriangle className="size-3" />
              含无文本页（已保留原件与裁图兜底）
            </Badge>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-2">
          <div className="flex items-center gap-1 font-mono text-[12px] text-muted-foreground">
            <Button
              size="sm"
              variant="ghost"
              className="h-7 px-2"
              disabled={visiblePage <= 1}
              onClick={() => setJumpPage(Math.max(1, visiblePage - 1))}
            >
              上一页
            </Button>
            <span>
              p.{visiblePage} / {pageCount || doc.page_count || "–"}
            </span>
            <Button
              size="sm"
              variant="ghost"
              className="h-7 px-2"
              disabled={pageCount > 0 && visiblePage >= pageCount}
              onClick={() => setJumpPage(Math.min(pageCount || visiblePage + 1, visiblePage + 1))}
            >
              下一页
            </Button>
          </div>
          <Button
            size="sm"
            variant="secondary"
            className="h-7 w-7 p-0"
            onClick={() => setScale((s) => Math.max(0.6, Number((s - 0.15).toFixed(2))))}
            aria-label="缩小"
          >
            <ZoomOut className="size-3.5" />
          </Button>
          <span className="w-11 text-center font-mono text-[11px] text-muted-foreground">
            {Math.round(scale * 100)}%
          </span>
          <Button
            size="sm"
            variant="secondary"
            className="h-7 w-7 p-0"
            onClick={() => setScale((s) => Math.min(2.5, Number((s + 0.15).toFixed(2))))}
            aria-label="放大"
          >
            <ZoomIn className="size-3.5" />
          </Button>
          <Button
            size="sm"
            variant={chatOpen ? "primary" : "secondary"}
            className="h-7 px-2 text-[12px]"
            onClick={() => setChatOpen((o) => !o)}
          >
            <MessageSquare className="size-3.5" />
            问答
          </Button>
        </div>
      </div>

      <div className="flex min-w-0 flex-1">
        <div className="min-w-0 flex-1">
          {doc.pdf_url ? (
            <PdfCanvasViewer
              pdfUrl={doc.pdf_url}
              scale={scale}
              currentPage={jumpPage}
              highlightTarget={highlightTarget}
              onPageCountReady={handlePageCount}
              onVisiblePageChange={handleVisibleChange}
            />
          ) : (
            <div className="mx-auto my-12 max-w-md rounded-lg border border-border bg-card p-6 text-center text-[13px] text-muted-foreground">
              PDF 原件尚未下载完成（状态：{doc.file_status}）。可返回详情页补传 PDF。
            </div>
          )}
        </div>
        {chatOpen && (
          <ReaderChatSidebar
            docId={doc.id}
            aiReady={Boolean(auth?.ai_ready)}
            embeddingReady={Boolean(auth?.embedding_ready)}
            vectorStatus={doc.vector_status}
            onJumpToCitation={handleJumpToCitation}
          />
        )}
      </div>
    </div>
  );
}
