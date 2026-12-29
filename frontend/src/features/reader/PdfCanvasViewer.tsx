import { useEffect, useRef, useState, type MouseEvent } from "react";
import * as pdfjsLib from "pdfjs-dist";
import type { SelectionDraft } from "@/features/reader/SelectionToolbar";
import type { components } from "@/shared/api/generated/schema";
import { registerPdfDocument, unregisterPdfDocument } from "@/shared/pdf/pdfRegistry";
import { cssRectToNormalizedBbox } from "@/shared/reader/offsets";

pdfjsLib.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url,
).toString();

type AnnotationDTO = components["schemas"]["AnnotationDTO"];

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
  annotations?: AnnotationDTO[];
  regionSelectMode?: boolean;
  onRegionSelected?: (draft: SelectionDraft) => void;
  onPageCountReady: (count: number) => void;
  onVisiblePageChange: (pageNo: number) => void;
}

interface PageCanvasProps {
  pdfDoc: pdfjsLib.PDFDocumentProxy;
  pageNumber: number;
  scale: number;
  shouldRender: boolean;
  highlightBbox?: number[] | null;
  pageAnnotations: AnnotationDTO[];
  regionSelectMode: boolean;
  onRegionSelected?: (draft: SelectionDraft) => void;
}

function PdfPageCanvas({
  pdfDoc,
  pageNumber,
  scale,
  shouldRender,
  highlightBbox,
  pageAnnotations,
  regionSelectMode,
  onRegionSelected,
}: PageCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const overlayRef = useRef<HTMLDivElement | null>(null);
  const [size, setSize] = useState<{ w: number; h: number }>({ w: 680, h: 900 });
  const [dragRect, setDragRect] = useState<{
    startX: number;
    startY: number;
    curX: number;
    curY: number;
  } | null>(null);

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

  function handleMouseDown(e: MouseEvent<HTMLDivElement>) {
    if (!regionSelectMode || !overlayRef.current) return;
    const rect = overlayRef.current.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;
    setDragRect({ startX: x, startY: y, curX: x, curY: y });
  }

  function handleMouseMove(e: MouseEvent<HTMLDivElement>) {
    if (!dragRect || !overlayRef.current) return;
    const rect = overlayRef.current.getBoundingClientRect();
    setDragRect({
      ...dragRect,
      curX: Math.max(0, Math.min(rect.width, e.clientX - rect.left)),
      curY: Math.max(0, Math.min(rect.height, e.clientY - rect.top)),
    });
  }

  function handleMouseUp(e: MouseEvent<HTMLDivElement>) {
    if (!dragRect || !overlayRef.current) return;
    const left = Math.min(dragRect.startX, dragRect.curX);
    const top = Math.min(dragRect.startY, dragRect.curY);
    const width = Math.abs(dragRect.curX - dragRect.startX);
    const height = Math.abs(dragRect.curY - dragRect.startY);
    setDragRect(null);

    const bbox = cssRectToNormalizedBbox({ left, top, width, height }, size.w, size.h);
    if (!bbox || !onRegionSelected) return;
    onRegionSelected({
      carrier: "pdf_region",
      pageNo: pageNumber,
      bboxList: [bbox],
      textQuote: `[图表/公式框选 p.${pageNumber}]`,
      x: e.clientX,
      y: e.clientY,
    });
  }

  return (
    <div
      data-page-number={pageNumber}
      style={{ minWidth: size.w, minHeight: size.h }}
      className="relative mx-auto mb-4 flex items-center justify-center rounded-sm border border-border bg-card"
    >
      {shouldRender ? (
        <div
          ref={overlayRef}
          onMouseDown={handleMouseDown}
          onMouseMove={handleMouseMove}
          onMouseUp={handleMouseUp}
          className={`relative select-none ${regionSelectMode ? "cursor-crosshair" : ""}`}
          style={{ width: size.w, height: size.h }}
        >
          <canvas ref={canvasRef} className="block" />

          {/* Permanent annotation BBox overlays (never degrade in PDF view) */}
          {pageAnnotations.map((ann) =>
            (ann.anchor.bbox_list ?? []).map((box, bIdx) => {
              if (box.length !== 4) return null;
              const [x0 = 0, y0 = 0, x1 = 0, y1 = 0] = box;
              return (
                <div
                  key={`${ann.id}-${bIdx}`}
                  title={ann.comment_md || ann.anchor.text_quote}
                  style={{
                    left: `${x0 * 100}%`,
                    top: `${y0 * 100}%`,
                    width: `${Math.max((x1 - x0) * 100, 1)}%`,
                    height: `${Math.max((y1 - y0) * 100, 1)}%`,
                  }}
                  className="pointer-events-none absolute rounded-xs border border-highlight/80 bg-highlight/15"
                />
              );
            }),
          )}

          {/* Active citation/jump pulse BBox overlay */}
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
                className="pointer-events-none absolute animate-pulse rounded-sm border-2 border-highlight bg-highlight/25"
              />
            );
          })()}

          {/* Live region box selection rectangle */}
          {dragRect && (
            <div
              style={{
                left: Math.min(dragRect.startX, dragRect.curX),
                top: Math.min(dragRect.startY, dragRect.curY),
                width: Math.abs(dragRect.curX - dragRect.startX),
                height: Math.abs(dragRect.curY - dragRect.startY),
              }}
              className="pointer-events-none absolute rounded-xs border-2 border-primary bg-primary/15"
            />
          )}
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
  annotations = [],
  regionSelectMode = false,
  onRegionSelected,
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
        const shouldRender = Math.abs(pageNo - visiblePage) <= 2;
        const pageAnnotations = annotations.filter((a) => a.anchor.page_no === pageNo);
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
            pageAnnotations={pageAnnotations}
            regionSelectMode={regionSelectMode}
            onRegionSelected={onRegionSelected}
          />
        );
      })}
    </div>
  );
}
