import { useEffect, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import { registerPdfDocument, unregisterPdfDocument } from "@/shared/pdf/pdfRegistry";

pdfjsLib.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url,
).toString();

export interface PdfHighlightTarget {
  pageNo: number;
  bbox?: number[] | null;
  nonce: number;
}

interface PdfCanvasViewerProps {
  pdfUrl: string;
  scale: number;
  currentPage: number;
  highlightTarget?: PdfHighlightTarget | null;
  onPageCountReady: (count: number) => void;
  onVisiblePageChange: (pageNo: number) => void;
}

interface PageCanvasProps {
  pdfDoc: pdfjsLib.PDFDocumentProxy;
  pageNumber: number;
  scale: number;
  shouldRender: boolean;
  highlightBbox?: number[] | null;
}

function PdfPageCanvas({
  pdfDoc,
  pageNumber,
  scale,
  shouldRender,
  highlightBbox,
}: PageCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [size, setSize] = useState<{ w: number; h: number }>({ w: 680, h: 900 });

  useEffect(() => {
    if (!shouldRender) return;
    let cancelled = false;
    let renderTask: pdfjsLib.RenderTask | null = null;

    async function render() {
      const page = await pdfDoc.getPage(pageNumber);
      if (cancelled) return;
      const viewport = page.getViewport({ scale });
      setSize({ w: viewport.width, h: viewport.height });
      const canvas = canvasRef.current;
      if (!canvas) return;
      const dpr = window.devicePixelRatio || 1;
      canvas.width = Math.floor(viewport.width * dpr);
      canvas.height = Math.floor(viewport.height * dpr);
      canvas.style.width = `${viewport.width}px`;
      canvas.style.height = `${viewport.height}px`;

      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      renderTask = page.render({ canvas, canvasContext: ctx, viewport });
      try {
        await renderTask.promise;
      } catch {
        // Ignore cancellation errors on rapid scroll/zoom
      }
    }

    void render();
    return () => {
      cancelled = true;
      renderTask?.cancel();
    };
  }, [pdfDoc, pageNumber, scale, shouldRender]);

  return (
    <div
      data-page-number={pageNumber}
      style={{ minWidth: size.w, minHeight: size.h }}
      className="relative mx-auto mb-4 flex items-center justify-center rounded-sm border border-border bg-card"
    >
      {shouldRender ? (
        <div className="relative" style={{ width: size.w, height: size.h }}>
          <canvas ref={canvasRef} className="block" />
          {highlightBbox && highlightBbox.length === 4 && (() => {
            const [x0 = 0, y0 = 0, x1 = 0, y1 = 0] = highlightBbox;
            return (
              <div
                data-testid="pdf-citation-highlight"
                style={{
                  left: `${x0 * 100}%`,
                  top: `${y0 * 100}%`,
                  width: `${Math.max((x1 - x0) * 100, 1)}%`,
                  height: `${Math.max((y1 - y0) * 100, 1)}%`,
                }}
                className="pointer-events-none absolute rounded-sm border-2 border-highlight bg-highlight/20 transition-opacity"
              />
            );
          })()}
        </div>
      ) : (
        <span className="font-mono text-[12px] text-subtle-foreground">Page {pageNumber}</span>
      )}
    </div>
  );
}

export function PdfCanvasViewer({
  pdfUrl,
  scale,
  currentPage,
  highlightTarget,
  onPageCountReady,
  onVisiblePageChange,
}: PdfCanvasViewerProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [pdfDoc, setPdfDoc] = useState<pdfjsLib.PDFDocumentProxy | null>(null);
  const [numPages, setNumPages] = useState(0);
  const [visiblePage, setVisiblePage] = useState(currentPage);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setError(null);
    setPdfDoc(null);

    const loadingTask = pdfjsLib.getDocument({
      url: pdfUrl,
      withCredentials: true,
      rangeChunkSize: 65536,
    });
    registerPdfDocument(loadingTask);

    loadingTask.promise
      .then((doc) => {
        if (cancelled) {
          void loadingTask.destroy();
          return;
        }
        setPdfDoc(doc);
        setNumPages(doc.numPages);
        onPageCountReady(doc.numPages);
      })
      .catch(() => {
        if (!cancelled) {
          setError("无法渲染该 PDF 文件（文件可能已损坏或尚未就绪）。");
        }
      });

    return () => {
      cancelled = true;
      unregisterPdfDocument(loadingTask);
      void loadingTask.destroy();
    };
  }, [pdfUrl, onPageCountReady]);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || numPages === 0) return;
    const target = el.querySelector<HTMLElement>(`[data-page-number="${currentPage}"]`);
    if (target) {
      target.scrollIntoView({ behavior: "smooth", block: "start" });
      setVisiblePage(currentPage);
    }
  }, [currentPage, numPages, highlightTarget?.nonce]);

  function handleScroll() {
    const el = containerRef.current;
    if (!el) return;
    const nodes = el.querySelectorAll<HTMLElement>("[data-page-number]");
    const topEdge = el.scrollTop + 80;
    for (const node of nodes) {
      if (node.offsetTop + node.offsetHeight >= topEdge) {
        const pg = Number(node.dataset.pageNumber);
        if (pg && pg !== visiblePage) {
          setVisiblePage(pg);
          onVisiblePageChange(pg);
        }
        break;
      }
    }
  }

  if (error) {
    return (
      <div className="mx-auto my-12 max-w-md rounded-lg border border-destructive/30 bg-card p-6 text-center text-[13px] text-destructive">
        {error}
      </div>
    );
  }

  if (!pdfDoc) {
    return (
      <div className="py-16 text-center text-[13px] text-muted-foreground">
        正在按需流式加载原始 PDF...
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      onScroll={handleScroll}
      className="h-[calc(100vh-80px)] overflow-y-auto px-4 py-5"
    >
      {Array.from({ length: numPages }, (_, idx) => {
        const pageNo = idx + 1;
        // Virtualize: only render viewport +/- 2 pages per Architecture §9
        const shouldRender = Math.abs(pageNo - visiblePage) <= 2;
        return (
          <PdfPageCanvas
            key={pageNo}
            pdfDoc={pdfDoc}
            pageNumber={pageNo}
            scale={scale}
            shouldRender={shouldRender}
            highlightBbox={
              highlightTarget && highlightTarget.pageNo === pageNo
                ? (highlightTarget.bbox ?? null)
                : null
            }
          />
        );
      })}
    </div>
  );
}
