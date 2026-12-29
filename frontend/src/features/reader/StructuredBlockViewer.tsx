import { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, Maximize2, X } from "lucide-react";
import type { SelectionDraft } from "@/features/reader/SelectionToolbar";
import type { components } from "@/shared/api/generated/schema";
import { renderKatexSafe } from "@/shared/markdown/MarkdownRenderer";
import {
  domPointToCodePointOffset,
  sliceByCodePoints,
  splitTextWithHighlights,
  type HighlightSpan,
} from "@/shared/reader/offsets";
import { Badge } from "@/shared/ui";

type DocumentBlockDTO = components["schemas"]["DocumentBlockDTO"];
type AnnotationDTO = components["schemas"]["AnnotationDTO"];

export interface StructuredHighlightTarget {
  blockId?: string | null;
  pageNo: number;
  startOffset?: number | null;
  endOffset?: number | null;
  precision?: "exact" | "block" | "page" | "unresolved";
  nonce: number;
}

interface StructuredBlockViewerProps {
  blocks: DocumentBlockDTO[];
  channel?: string | null;
  mode?: "en" | "zh";
  annotations: AnnotationDTO[];
  highlightTarget?: StructuredHighlightTarget | null;
  onVisiblePageChange?: (pageNo: number) => void;
  onSelectDraft: (draft: SelectionDraft) => void;
}

export function StructuredBlockViewer({
  blocks,
  channel,
  mode = "en",
  annotations,
  highlightTarget,
  onVisiblePageChange,
  onSelectDraft,
}: StructuredBlockViewerProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [previewImageUrl, setPreviewImageUrl] = useState<string | null>(null);
  const [expandedEnIds, setExpandedEnIds] = useState<Record<string, boolean>>({});

  // Map permanent annotations onto blocks by their active-revision projection
  const spansByBlock = useMemo(() => {
    const map = new Map<string, HighlightSpan[]>();
    const blockOnlySet = new Set<string>();
    for (const ann of annotations) {
      const proj = ann.projection;
      if (!proj?.block_id) continue;
      if (
        proj.precision === "exact" &&
        proj.start_offset !== null &&
        proj.start_offset !== undefined &&
        proj.end_offset !== null &&
        proj.end_offset !== undefined
      ) {
        const list = map.get(proj.block_id) ?? [];
        list.push({
          start: proj.start_offset,
          end: proj.end_offset,
          color: ann.color,
          annotationId: ann.id,
        });
        map.set(proj.block_id, list);
      } else if (proj.precision === "block") {
        blockOnlySet.add(proj.block_id);
      }
    }
    return { map, blockOnlySet };
  }, [annotations]);

  useEffect(() => {
    if (!highlightTarget || !containerRef.current) return;
    const el = containerRef.current;
    const targetNode = highlightTarget.blockId
      ? el.querySelector<HTMLElement>(`[data-block-id="${highlightTarget.blockId}"]`)
      : el.querySelector<HTMLElement>(`[data-page-no="${highlightTarget.pageNo}"]`);
    if (targetNode) {
      targetNode.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [highlightTarget]);

  function handleMouseUp() {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) return;
    const range = sel.getRangeAt(0);
    const quote = sel.toString().trim();
    if (!quote) return;

    const startEl =
      range.startContainer instanceof HTMLElement
        ? range.startContainer
        : range.startContainer.parentElement;
    const blockEl = startEl?.closest<HTMLElement>("[data-block-id]");
    if (!blockEl) return;

    const blockId = blockEl.dataset.blockId;
    const blk = blocks.find((b) => b.id === blockId);
    if (!blk) return;

    const rect = range.getBoundingClientRect();

    if (mode === "zh") {
      onSelectDraft({
        carrier: "structured_zh",
        pageNo: blk.page_no,
        bboxList: blk.bbox.length === 4 ? [blk.bbox] : [[0.05, 0.05, 0.95, 0.2]],
        originRevisionId: blk.revision_id,
        originBlockId: blk.id,
        startOffset: null,
        endOffset: null,
        textQuote: blk.text_en,
        zhQuote: quote,
        x: rect.left + rect.width / 2,
        y: rect.top,
      });
      return;
    }

    const textHost = blockEl.querySelector<HTMLElement>("[data-block-text]") ?? blockEl;
    const startCp = domPointToCodePointOffset(textHost, range.startContainer, range.startOffset, false);
    const endCp = domPointToCodePointOffset(textHost, range.endContainer, range.endOffset, true);
    const s = Math.min(startCp, endCp);
    const e = Math.max(startCp, endCp);
    const prefix = s > 0 ? sliceByCodePoints(blk.text_en, Math.max(0, s - 32), s) : "";
    const suffix = sliceByCodePoints(blk.text_en, e, e + 32);

    onSelectDraft({
      carrier: "structured_en",
      pageNo: blk.page_no,
      bboxList: blk.bbox.length === 4 ? [blk.bbox] : [[0.05, 0.05, 0.95, 0.2]],
      originRevisionId: blk.revision_id,
      originBlockId: blk.id,
      startOffset: e > s ? s : null,
      endOffset: e > s ? e : null,
      textQuote: e > s ? sliceByCodePoints(blk.text_en, s, e) || quote : quote,
      prefix,
      suffix,
      x: rect.left + rect.width / 2,
      y: rect.top,
    });
  }

  function handleScroll() {
    const el = containerRef.current;
    if (!el || !onVisiblePageChange) return;
    const nodes = el.querySelectorAll<HTMLElement>("[data-page-no]");
    const topEdge = el.scrollTop + 96;
    for (const node of nodes) {
      if (node.offsetTop + node.offsetHeight >= topEdge) {
        const pg = Number(node.dataset.pageNo);
        if (pg) onVisiblePageChange(pg);
        break;
      }
    }
  }

  if (blocks.length === 0) {
    return (
      <div className="mx-auto my-12 max-w-md rounded-lg border border-border bg-card p-6 text-center text-[13px] text-muted-foreground">
        当前文献暂无结构化块（解析可能正在进行中），可切回「原始 PDF」立即阅读。
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      onMouseUp={handleMouseUp}
      onScroll={handleScroll}
      className="h-[calc(100vh-80px)] overflow-y-auto px-6 py-5"
    >
      <div className="mx-auto max-w-3xl space-y-3">
        {channel === "l0_pymupdf" && (
          <div className="flex items-center gap-2 rounded-md border border-border bg-surface px-3 py-2 text-[12px] text-muted-foreground">
            <AlertTriangle className="size-3.5 text-warning" />
            <span>当前为本地 L0 粗解析视图；配置 MinerU / Paddle 后可在详情页升级高保真 L1 视图。</span>
          </div>
        )}

        {highlightTarget && (highlightTarget.precision === "page" || highlightTarget.precision === "unresolved") && (
          <div
            data-testid="structured-degraded-notice"
            className="flex items-center gap-2 rounded-md border border-highlight bg-highlight-soft px-3 py-2 text-[12px] text-foreground"
          >
            <AlertTriangle className="size-3.5 text-highlight" />
            <span>
              {highlightTarget.precision === "page"
                ? `结构化视图已降级为页级定位（p.${highlightTarget.pageNo}）；切换至「原始 PDF」可查看精确 BBox 框。`
                : "当前解析版本无法匹配该锚点（unresolved），建议切换至「原始 PDF」核对原件。"}
            </span>
          </div>
        )}

        {blocks.map((blk, idx) => {
          const prevPage = idx > 0 ? blocks[idx - 1]?.page_no : null;
          const showPageDivider = prevPage !== blk.page_no;
          const isTargetBlock = Boolean(highlightTarget?.blockId && highlightTarget.blockId === blk.id);
          const spans: HighlightSpan[] = [...(spansByBlock.map.get(blk.id) ?? [])];
          if (
            isTargetBlock &&
            highlightTarget?.startOffset !== null &&
            highlightTarget?.startOffset !== undefined &&
            highlightTarget?.endOffset !== null &&
            highlightTarget?.endOffset !== undefined
          ) {
            spans.push({
              start: highlightTarget.startOffset,
              end: highlightTarget.endOffset,
              color: "amber",
            });
          }
          const isBlockHighlighted = isTargetBlock || spansByBlock.blockOnlySet.has(blk.id);

          return (
            <div key={blk.id}>
              {showPageDivider && (
                <div className="my-3 flex items-center gap-2 text-[11px] font-mono text-subtle-foreground">
                  <div className="h-px flex-1 bg-border" />
                  <span>Page {blk.page_no}</span>
                  <div className="h-px flex-1 bg-border" />
                </div>
              )}

              <article
                data-block-id={blk.id}
                data-page-no={blk.page_no}
                className={`rounded-md border px-4 py-3 transition-colors ${
                  isTargetBlock
                    ? "border-highlight bg-highlight-soft/70"
                    : isBlockHighlighted
                      ? "border-highlight/60 bg-highlight-soft/35"
                      : "border-transparent bg-card hover:border-border"
                }`}
              >
                {blk.block_type === "heading" ? (
                  <div className="space-y-1">
                    <h2
                      data-block-text
                      className="font-serif text-[17px] font-semibold leading-snug text-foreground"
                    >
                      {mode === "zh" && blk.text_zh ? blk.text_zh : blk.text_en}
                    </h2>
                    {mode === "zh" && blk.text_zh && (
                      <p className="text-[12px] text-muted-foreground">{blk.text_en}</p>
                    )}
                  </div>
                ) : blk.block_type === "math" ? (
                  <div className="overflow-x-auto py-1">
                    {blk.latex || blk.text_en ? (
                      <div
                        data-block-text
                        data-source-start="0"
                        data-source-end={String((blk.text_en || blk.latex || "").length)}
                        className="text-center"
                        dangerouslySetInnerHTML={{
                          __html: renderKatexSafe(blk.latex || blk.text_en, true),
                        }}
                      />
                    ) : null}
                    {blk.asset_url && (
                      <img
                        src={blk.asset_url}
                        alt={`Formula p.${blk.page_no}`}
                        className="mx-auto mt-2 max-h-40 rounded-sm border border-border"
                      />
                    )}
                  </div>
                ) : blk.block_type === "figure" || blk.block_type === "fallback" ? (
                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <Badge variant="neutral" className="font-mono text-[10px]">
                        {blk.block_type === "fallback" ? "原页裁图兜底" : "图表"} · p.{blk.page_no}
                      </Badge>
                      {blk.asset_url && (
                        <button
                          type="button"
                          onClick={() => setPreviewImageUrl(blk.asset_url ?? null)}
                          className="inline-flex items-center gap-1 text-[11px] text-primary hover:underline"
                        >
                          <Maximize2 className="size-3" />
                          高清大图
                        </button>
                      )}
                    </div>
                    {blk.asset_url && (
                      <img
                        src={blk.asset_url}
                        alt={blk.text_en || `Figure p.${blk.page_no}`}
                        onClick={() => setPreviewImageUrl(blk.asset_url ?? null)}
                        className="mx-auto max-h-72 cursor-zoom-in rounded-sm border border-border"
                      />
                    )}
                    {blk.text_en && (
                      <p data-block-text className="text-[12.5px] text-muted-foreground">
                        {blk.text_en}
                      </p>
                    )}
                  </div>
                ) : blk.block_type === "code" ? (
                  <pre
                    data-block-text
                    className="overflow-x-auto rounded-md border border-border bg-surface p-3 font-mono text-[12px] text-foreground"
                  >
                    {blk.text_en}
                  </pre>
                ) : mode === "zh" ? (
                  <div className="space-y-1.5">
                    {blk.text_zh && blk.translation_status !== "failed" ? (
                      <>
                        <p data-block-text className="text-[14px] leading-[1.75] text-foreground">
                          {blk.text_zh}
                        </p>
                        <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedEnIds((prev) => ({ ...prev, [blk.id]: !prev[blk.id] }))
                            }
                            className="text-primary hover:underline"
                          >
                            {expandedEnIds[blk.id] ? "收起英文原句" : "查看英文原句"}
                          </button>
                          {blk.translation_status === "flagged" && (
                            <Badge
                              variant="warning"
                              className="text-[10px]"
                              title={(blk.translation_flags ?? []).join(", ")}
                            >
                              需复核
                            </Badge>
                          )}
                        </div>
                        {expandedEnIds[blk.id] && (
                          <p className="rounded-sm border border-border bg-surface px-3 py-2 text-[12.5px] leading-relaxed text-muted-foreground">
                            {blk.text_en}
                          </p>
                        )}
                      </>
                    ) : (
                      <div className="space-y-1.5">
                        {blk.translation_status === "failed" && (
                          <Badge variant="warning" className="text-[10px]">
                            该段翻译失败 · 显示原文兜底
                          </Badge>
                        )}
                        {blk.asset_url && (
                          <img
                            src={blk.asset_url}
                            alt={`Fallback p.${blk.page_no}`}
                            className="max-h-48 rounded-sm border border-border"
                          />
                        )}
                        <p data-block-text className="text-[13.5px] leading-[1.7] text-muted-foreground">
                          {blk.text_en}
                        </p>
                      </div>
                    )}
                  </div>
                ) : (
                  <p
                    data-block-text
                    className="text-[14px] leading-[1.7] text-foreground"
                  >
                    {splitTextWithHighlights(blk.text_en, spans).map((seg, sIdx) =>
                      seg.highlighted ? (
                        <mark
                          key={sIdx}
                          className="rounded-xs bg-highlight-soft px-0.5 text-foreground underline decoration-highlight decoration-2"
                        >
                          {seg.text}
                        </mark>
                      ) : (
                        <span key={sIdx}>{seg.text}</span>
                      ),
                    )}
                  </p>
                )}
              </article>
            </div>
          );
        })}
      </div>

      {/* High-resolution figure lightbox modal (Q70) */}
      {previewImageUrl && (
        <div
          role="dialog"
          aria-modal="true"
          onClick={() => setPreviewImageUrl(null)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-foreground/40 p-6"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="relative max-h-[90vh] max-w-[90vw] overflow-auto rounded-lg border border-border bg-card p-3 shadow-popover"
          >
            <button
              type="button"
              onClick={() => setPreviewImageUrl(null)}
              className="absolute right-3 top-3 rounded-md border border-border bg-card p-1 text-foreground hover:bg-muted"
              aria-label="关闭大图预览"
            >
              <X className="size-4" />
            </button>
            <img src={previewImageUrl} alt="高清图表预览" className="max-h-[82vh] w-auto" />
          </div>
        </div>
      )}
    </div>
  );
}
