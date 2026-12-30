import { useCallback, useEffect, useRef, useState, type MouseEvent as ReactMouseEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, BookOpen, Minus, Plus } from "lucide-react";
import { Link, useParams } from "react-router";
import { PaperInspectorPanel } from "@/features/details/PaperInspectorPanel";
import { PdfCanvasViewer } from "@/features/reader/PdfCanvasViewer";
import { apiClient } from "@/shared/api/client";
import { cn } from "@/shared/lib/utils";
import { Button } from "@/shared/ui";
import { useWorkspaceStore } from "@/shared/workspace/store";

export function DetailsPage() {
  const { docId } = useParams<{ docId: string }>();
  const openTab = useWorkspaceStore((s) => s.openTab);
  const inspectorRef = useRef<HTMLElement | null>(null);

  const [inspectorWidth, setInspectorWidth] = useState(460);
  const [resizing, setResizing] = useState(false);
  const [scale, setScale] = useState(1.1);
  const [pageCount, setPageCount] = useState(0);
  const [visiblePage, setVisiblePage] = useState(1);

  const docQuery = useQuery({
    queryKey: ["document", docId],
    enabled: Boolean(docId),
    queryFn: async () => {
      if (!docId) throw new Error("Missing docId");
      const { data, error } = await apiClient.GET("/api/v1/documents/{doc_id}", {
        params: { path: { doc_id: docId } },
      });
      if (error || !data) throw new Error("文献不存在或无权访问");
      return data;
    },
  });

  useEffect(() => {
    if (docId && docQuery.data) {
      openTab({
        tabId: `paper:${docId}`,
        route: `/papers/${docId}`,
        title: docQuery.data.title,
        kind: "paper",
      });
    }
  }, [docId, docQuery.data, openTab]);

  const startResize = useCallback(
    (e: ReactMouseEvent) => {
      e.preventDefault();
      const startX = e.clientX;
      const startWidth = inspectorWidth;
      const targetEl = inspectorRef.current;
      let latestWidth = startWidth;
      let rafId: number | null = null;

      setResizing(true);
      document.body.style.cursor = "col-resize";
      document.body.style.userSelect = "none";

      const onMove = (ev: MouseEvent) => {
        const delta = ev.clientX - startX;
        latestWidth = Math.min(680, Math.max(360, startWidth - delta));
        if (rafId === null) {
          rafId = window.requestAnimationFrame(() => {
            rafId = null;
            if (targetEl) {
              targetEl.style.width = `${latestWidth}px`;
            }
          });
        }
      };

      const onUp = () => {
        if (rafId !== null) {
          window.cancelAnimationFrame(rafId);
          rafId = null;
        }
        setInspectorWidth(latestWidth);
        setResizing(false);
        document.body.style.cursor = "";
        document.body.style.userSelect = "";
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
      };

      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    },
    [inspectorWidth],
  );

  if (!docId) {
    return (
      <main className="mx-auto max-w-3xl p-8 text-[13px] text-muted-foreground">
        未指定文献。
      </main>
    );
  }

  const doc = docQuery.data;

  return (
    <div className="flex h-[calc(100vh-36px)] flex-col overflow-hidden bg-background">
      {/* Compact 40px Top Bar */}
      <header className="flex h-10 shrink-0 items-center justify-between gap-3 border-b border-border bg-surface px-4">
        <div className="flex min-w-0 items-center gap-3">
          <Link
            to="/library"
            className="inline-flex shrink-0 items-center gap-1.5 rounded-md px-1.5 py-1 text-[12px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <ArrowLeft className="size-3.5" strokeWidth={1.75} />
            文献库
          </Link>
          <span className="h-3.5 w-px bg-border" aria-hidden="true" />
          <span className="truncate text-[13px] font-medium text-foreground">
            {doc?.title ?? "加载中..."}
          </span>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          {doc?.pdf_url && (
            <>
              <span className="tabular-nums font-mono text-[11px] text-subtle-foreground">
                p.{visiblePage}
                {pageCount > 0 ? ` / ${pageCount}` : ""}
              </span>
              <div className="flex items-center gap-0.5 rounded-md bg-background/80 p-0.5">
                <Button
                  variant="ghost"
                  size="icon-sm"
                  className="size-6"
                  onClick={() => setScale((s) => Math.max(0.6, Number((s - 0.15).toFixed(2))))}
                  aria-label="缩小"
                >
                  <Minus className="size-3" strokeWidth={1.75} />
                </Button>
                <span className="tabular-nums w-10 text-center text-[11px] text-muted-foreground">
                  {Math.round(scale * 100)}%
                </span>
                <Button
                  variant="ghost"
                  size="icon-sm"
                  className="size-6"
                  onClick={() => setScale((s) => Math.min(2.2, Number((s + 0.15).toFixed(2))))}
                  aria-label="放大"
                >
                  <Plus className="size-3" strokeWidth={1.75} />
                </Button>
              </div>
              <Link to={`/reader/${doc.id}`}>
                <Button variant="secondary" size="sm" className="h-7 text-[12px]">
                  <BookOpen className="size-3.5" strokeWidth={1.75} />
                  进入精读
                </Button>
              </Link>
            </>
          )}
        </div>
      </header>

      {/* Split Workbench: Left PDF Preview + Right Inspector */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <section className="flex min-w-0 flex-1 flex-col overflow-hidden bg-surface/50">
          {docQuery.isPending ? (
            <div className="flex flex-1 items-center justify-center text-[13px] text-subtle-foreground">
              正在加载原文预览...
            </div>
          ) : doc?.pdf_url ? (
            <PdfCanvasViewer
              pdfUrl={doc.pdf_url}
              scale={scale}
              currentPage={1}
              onPageCountReady={setPageCount}
              onVisiblePageChange={setVisiblePage}
            />
          ) : (
            <div className="flex flex-1 flex-col items-center justify-center gap-2 p-8 text-center">
              <p className="text-[13px] text-muted-foreground">
                该文献尚未关联 PDF 原件，可在右侧补传 PDF 后对照核对元数据。
              </p>
            </div>
          )}
        </section>

        {/* Zero-Layout-Shift Resize Handle */}
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label="调节右侧详情栏宽度"
          onMouseDown={startResize}
          className="group relative w-px shrink-0 cursor-col-resize bg-border before:absolute before:inset-y-0 before:-right-1.5 before:-left-1.5 before:z-10 before:content-['']"
        >
          <span
            aria-hidden="true"
            className={cn(
              "pointer-events-none absolute top-1/2 left-1/2 z-20 h-9 w-[5px] -translate-x-1/2 -translate-y-1/2 rounded-full transition-opacity duration-150",
              resizing
                ? "bg-foreground/55 opacity-100"
                : "bg-border-strong opacity-0 group-hover:opacity-100",
            )}
          />
        </div>

        <aside
          ref={inspectorRef}
          style={{ width: `${inspectorWidth}px` }}
          className="flex shrink-0 flex-col bg-card"
        >
          <PaperInspectorPanel docId={docId} mode="page" />
        </aside>
      </div>
    </div>
  );
}
