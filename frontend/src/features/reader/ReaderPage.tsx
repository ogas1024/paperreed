import { useCallback, useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeft,
  BookMarked,
  BoxSelect,
  Download,
  FileText,
  Languages,
  Maximize2,
  MessageSquare,
  Minimize2,
  Undo2,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { Group, Panel, Separator } from "react-resizable-panels";
import { Link, useParams, useSearchParams } from "react-router";
import { useAuthMe } from "@/features/auth/useAuth";
import {
  ReaderChatSidebar,
  type CitationJumpTarget,
} from "@/features/chat/ReaderChatSidebar";
import { NoteEditorPane } from "@/features/notes/NoteEditorPane";
import { QuickChatPopover } from "@/features/quick-chat/QuickChatPopover";
import { AnnotationsDrawer } from "@/features/reader/AnnotationsDrawer";
import { PdfCanvasViewer, type PdfHighlightTarget } from "@/features/reader/PdfCanvasViewer";
import { SelectionToolbar, type SelectionDraft } from "@/features/reader/SelectionToolbar";
import {
  StructuredBlockViewer,
  type StructuredHighlightTarget,
} from "@/features/reader/StructuredBlockViewer";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/generated/schema";
import { Badge, Button } from "@/shared/ui";
import { useWorkspaceStore } from "@/shared/workspace/store";

type AnnotationDTO = components["schemas"]["AnnotationDTO"];
type DocumentBlockDTO = components["schemas"]["DocumentBlockDTO"];

export function ReaderPage() {
  const { docId } = useParams<{ docId: string }>();
  const [searchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const { data: auth } = useAuthMe();

  const tabId = docId ? `reader:${docId}` : "reader:unknown";
  const openTab = useWorkspaceStore((s) => s.openTab);
  const ui = useWorkspaceStore((s) => s.readerUiByTab[tabId]) ?? useWorkspaceStore.getState().getReaderUi(tabId);
  const patchUi = useWorkspaceStore((s) => s.patchReaderUi);
  const pushJump = useWorkspaceStore((s) => s.pushReaderJump);
  const popJump = useWorkspaceStore((s) => s.popReaderJump);
  const addPendingAnchor = useWorkspaceStore((s) => s.addPendingAnchor);
  const removePendingAnchor = useWorkspaceStore((s) => s.removePendingAnchor);
  const clearPendingAnchors = useWorkspaceStore((s) => s.clearPendingAnchors);
  const quickChats = useWorkspaceStore((s) => s.quickChats);
  const openQuickChat = useWorkspaceStore((s) => s.openQuickChat);
  const expandQuickChat = useWorkspaceStore((s) => s.expandQuickChat);
  const minimizeQuickChat = useWorkspaceStore((s) => s.minimizeQuickChat);
  const moveQuickChat = useWorkspaceStore((s) => s.moveQuickChat);
  const removeQuickChat = useWorkspaceStore((s) => s.removeQuickChat);

  const [promotedSessionId, setPromotedSessionId] = useState<string | null>(null);
  const [pageCount, setPageCount] = useState(0);
  const [jumpPage, setJumpPage] = useState(() => {
    const raw = Number(searchParams.get("page"));
    return Number.isFinite(raw) && raw >= 1 ? raw : ui.pageNo;
  });
  const [regionSelectMode, setRegionSelectMode] = useState(false);
  const [selection, setSelection] = useState<SelectionDraft | null>(null);
  const [pdfHighlight, setPdfHighlight] = useState<PdfHighlightTarget | null>(null);
  const [structuredHighlight, setStructuredHighlight] =
    useState<StructuredHighlightTarget | null>(null);
  const [pendingExcerpt, setPendingExcerpt] = useState<{ text: string; nonce: number } | null>(
    null,
  );
  const [selectionTranslation, setSelectionTranslation] = useState<string | null>(null);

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

  const blocksQuery = useQuery({
    queryKey: ["document", docId, "blocks"],
    enabled: Boolean(docId),
    queryFn: async () => {
      if (!docId) return null;
      const { data, error } = await apiClient.GET("/api/v1/documents/{doc_id}/blocks", {
        params: { path: { doc_id: docId } },
      });
      if (error || !data) return null;
      return data;
    },
  });

  const annotationsQuery = useQuery({
    queryKey: ["document", docId, "annotations"],
    enabled: Boolean(docId),
    queryFn: async () => {
      if (!docId) return [];
      const { data, error } = await apiClient.GET("/api/v1/documents/{doc_id}/annotations", {
        params: { path: { doc_id: docId } },
      });
      if (error || !data) return [];
      return data.items;
    },
  });

  const translationQuery = useQuery({
    queryKey: ["document", docId, "translation"],
    enabled: Boolean(docId),
    refetchInterval: (q) => (q.state.data?.status === "running" ? 3000 : false),
    queryFn: async () => {
      if (!docId) return null;
      const { data, error } = await apiClient.GET("/api/v1/documents/{doc_id}/translation", {
        params: { path: { doc_id: docId } },
      });
      if (error || !data) return null;
      return data;
    },
  });

  const startTranslationMutation = useMutation({
    mutationFn: async () => {
      if (!docId) throw new Error("Missing docId");
      const { data, error } = await apiClient.POST("/api/v1/documents/{doc_id}/translation", {
        params: { path: { doc_id: docId } },
        body: { force: false },
      });
      if (error || !data) throw new Error("发起全文翻译失败（请确认已配置快档/强档模型）");
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["document", docId, "translation"] });
      void queryClient.invalidateQueries({ queryKey: ["document", docId, "blocks"] });
    },
  });

  const translateSelectionMutation = useMutation({
    mutationFn: async (draft: SelectionDraft) => {
      const anchor = await createTempAnchorMutation.mutateAsync(draft);
      const { data, error } = await apiClient.POST("/api/v1/anchors/{anchor_id}/translate", {
        params: { path: { anchor_id: anchor.id } },
      });
      if (error || !data) throw new Error("选区翻译失败（模型可能未配置）");
      return data.text_zh;
    },
    onSuccess: (zh) => setSelectionTranslation(zh),
  });

  useEffect(() => {
    if (translationQuery.data?.status === "ready" || translationQuery.data?.status === "partial") {
      void queryClient.invalidateQueries({ queryKey: ["document", docId, "blocks"] });
    }
  }, [docId, queryClient, translationQuery.data?.status]);

  useEffect(() => {
    if (docId && docQuery.data) {
      openTab({
        tabId,
        route: `/reader/${docId}`,
        title: docQuery.data.title,
        kind: "reader",
      });
    }
  }, [docId, docQuery.data, openTab, tabId]);

  const createTempAnchorMutation = useMutation({
    mutationFn: async (draft: SelectionDraft) => {
      if (!docId) throw new Error("Missing docId");
      const { data, error } = await apiClient.POST("/api/v1/anchors", {
        body: {
          doc_id: docId,
          carrier: draft.carrier,
          origin_revision_id: draft.originRevisionId ?? null,
          origin_block_id: draft.originBlockId ?? null,
          page_no: draft.pageNo,
          bbox_list: draft.bboxList,
          start_offset: draft.startOffset ?? null,
          end_offset: draft.endOffset ?? null,
          text_quote: draft.textQuote,
          zh_quote: draft.zhQuote ?? null,
          prefix: draft.prefix ?? "",
          suffix: draft.suffix ?? "",
          capture_region_image: draft.carrier === "pdf_region",
        },
      });
      if (error || !data) throw new Error("创建临时选区锚点失败");
      return data;
    },
  });

  const createAnnotationMutation = useMutation({
    mutationFn: async (vars: {
      draft: SelectionDraft;
      commentMd: string;
      color: "amber" | "blue" | "green" | "rose" | "purple";
    }) => {
      if (!docId) throw new Error("Missing docId");
      const { data, error } = await apiClient.POST("/api/v1/documents/{doc_id}/annotations", {
        params: { path: { doc_id: docId } },
        body: {
          color: vars.color,
          comment_md: vars.commentMd,
          anchor: {
            doc_id: docId,
            carrier: vars.draft.carrier,
            origin_revision_id: vars.draft.originRevisionId ?? null,
            origin_block_id: vars.draft.originBlockId ?? null,
            page_no: vars.draft.pageNo,
            bbox_list: vars.draft.bboxList,
            start_offset: vars.draft.startOffset ?? null,
            end_offset: vars.draft.endOffset ?? null,
            text_quote: vars.draft.textQuote,
            prefix: vars.draft.prefix ?? "",
            suffix: vars.draft.suffix ?? "",
            capture_region_image: vars.draft.carrier === "pdf_region",
          },
        },
      });
      if (error || !data) throw new Error("保存批注失败");
      return data;
    },
    onSuccess: () => {
      setSelection(null);
      setRegionSelectMode(false);
      void queryClient.invalidateQueries({ queryKey: ["document", docId, "annotations"] });
    },
  });

  const updateAnnotationMutation = useMutation({
    mutationFn: async (vars: { id: string; revision: number; commentMd: string }) => {
      const { error } = await apiClient.PATCH("/api/v1/annotations/{annotation_id}", {
        params: {
          path: { annotation_id: vars.id },
          header: { "If-Match": String(vars.revision) },
        },
        body: { comment_md: vars.commentMd },
      });
      if (error) throw new Error("更新批注失败");
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["document", docId, "annotations"] });
    },
  });

  const deleteAnnotationMutation = useMutation({
    mutationFn: async (id: string) => {
      const { error } = await apiClient.DELETE("/api/v1/annotations/{annotation_id}", {
        params: { path: { annotation_id: id } },
      });
      if (error) throw new Error("删除批注失败");
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["document", docId, "annotations"] });
    },
  });

  const handlePageCount = useCallback((count: number) => setPageCount(count), []);

  const handleVisibleChange = useCallback(
    (pg: number) => {
      patchUi(tabId, { pageNo: pg });
    },
    [patchUi, tabId],
  );

  const performJump = useCallback(
    (target: CitationJumpTarget, recordReturnPoint = true) => {
      if (recordReturnPoint) {
        pushJump(tabId, {
          viewMode: ui.viewMode,
          pageNo: ui.pageNo,
          label: `p.${ui.pageNo}`,
        });
      }
      setJumpPage(target.pageNo);
      patchUi(tabId, { pageNo: target.pageNo });
      setPdfHighlight({ pageNo: target.pageNo, bbox: target.bbox ?? null, nonce: Date.now() });
      setStructuredHighlight({
        blockId: target.blockId ?? null,
        pageNo: target.pageNo,
        precision: target.precision ?? (target.blockId ? "block" : "page"),
        nonce: Date.now(),
      });
    },
    [patchUi, pushJump, tabId, ui.pageNo, ui.viewMode],
  );

  const handleReturnJump = useCallback(() => {
    const prev = popJump(tabId);
    if (!prev) return;
    patchUi(tabId, { viewMode: prev.viewMode, pageNo: prev.pageNo });
    setJumpPage(prev.pageNo);
    setPdfHighlight({ pageNo: prev.pageNo, bbox: null, nonce: Date.now() });
    setStructuredHighlight({
      blockId: prev.blockId ?? null,
      pageNo: prev.pageNo,
      nonce: Date.now(),
    });
  }, [patchUi, popJump, tabId]);

  const handleJumpToAnnotation = useCallback(
    (ann: AnnotationDTO) => {
      const box = ann.anchor.bbox_list?.[0] ?? null;
      const proj = ann.projection;
      performJump(
        {
          pageNo: ann.anchor.page_no,
          bbox: box,
          blockId: proj?.block_id ?? ann.anchor.origin_block_id ?? null,
          precision: proj?.precision ?? "page",
        },
        true,
      );
      if (proj) {
        setStructuredHighlight({
          blockId: proj.block_id ?? null,
          pageNo: ann.anchor.page_no,
          startOffset: proj.start_offset ?? null,
          endOffset: proj.end_offset ?? null,
          precision: proj.precision,
          nonce: Date.now(),
        });
      }
    },
    [performJump],
  );

  const handleJumpToHeading = useCallback(
    (blk: DocumentBlockDTO) => {
      performJump(
        {
          pageNo: blk.page_no,
          bbox: blk.bbox.length === 4 ? blk.bbox : null,
          blockId: blk.id,
          precision: "block",
        },
        true,
      );
    },
    [performJump],
  );

  const blocks = useMemo(() => blocksQuery.data?.items ?? [], [blocksQuery.data]);
  const headings = useMemo(() => blocks.filter((b) => b.block_type === "heading"), [blocks]);
  const annotations = annotationsQuery.data ?? [];

  if (docQuery.isPending) {
    return <p className="p-8 text-center text-[13px] text-muted-foreground">正在打开精读工作台...</p>;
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
  const showNotes = !ui.focusMode && ui.notesOpen;
  const showChat = !ui.focusMode && ui.chatOpen;

  return (
    <div className="flex h-[calc(100vh-36px)] flex-col bg-background">
      {/* 44px Reader Secondary Toolbar per DESIGN.md §5 */}
      <div className="flex h-11 shrink-0 items-center justify-between gap-2 border-b border-border bg-card px-3">
        <div className="flex min-w-0 items-center gap-2">
          <Link
            to={`/papers/${doc.id}`}
            className="inline-flex shrink-0 items-center gap-1 text-[12px] text-muted-foreground hover:text-foreground"
          >
            <ArrowLeft className="size-3.5" />
            详情
          </Link>
          <Button
            size="sm"
            variant={ui.leftDrawerOpen ? "secondary" : "ghost"}
            className="h-7 px-2 text-[12px]"
            onClick={() => patchUi(tabId, { leftDrawerOpen: !ui.leftDrawerOpen })}
          >
            <BookMarked className="size-3.5 text-highlight" />
            大纲 / 批注
          </Button>
          <span className="truncate font-serif text-[14px] font-semibold text-foreground">
            {doc.title}
          </span>
          {doc.parse_status === "degraded" && (
            <Badge variant="warning" className="hidden shrink-0 text-[11px] xl:inline-flex">
              <AlertTriangle className="size-3" />
              含降级页
            </Badge>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {/* Carrier switcher: Original PDF | Structured Blocks */}
          <div className="inline-flex rounded-md border border-border bg-surface p-0.5 text-[11.5px]">
            <button
              type="button"
              onClick={() => patchUi(tabId, { viewMode: "pdf" })}
              className={
                ui.viewMode === "pdf"
                  ? "rounded-sm bg-card px-2 py-0.5 font-medium text-foreground shadow-xs"
                  : "rounded-sm px-2 py-0.5 text-muted-foreground hover:text-foreground"
              }
            >
              原始 PDF
            </button>
            <button
              type="button"
              onClick={() => patchUi(tabId, { viewMode: "structured" })}
              className={
                ui.viewMode === "structured"
                  ? "rounded-sm bg-card px-2 py-0.5 font-medium text-foreground shadow-xs"
                  : "rounded-sm px-2 py-0.5 text-muted-foreground hover:text-foreground"
              }
            >
              结构化块
            </button>
            <button
              type="button"
              onClick={() => patchUi(tabId, { viewMode: "zh" })}
              className={
                ui.viewMode === "zh"
                  ? "rounded-sm bg-card px-2 py-0.5 font-medium text-foreground shadow-xs"
                  : "rounded-sm px-2 py-0.5 text-muted-foreground hover:text-foreground"
              }
            >
              中文译文
            </button>
            <button
              type="button"
              onClick={() => patchUi(tabId, { viewMode: "bilingual" })}
              className={
                ui.viewMode === "bilingual"
                  ? "rounded-sm bg-card px-2 py-0.5 font-medium text-foreground shadow-xs"
                  : "rounded-sm px-2 py-0.5 text-muted-foreground hover:text-foreground"
              }
            >
              双语对照
            </button>
          </div>

          {(ui.viewMode === "zh" || ui.viewMode === "bilingual") && (
            <div className="flex items-center gap-1">
              <Button
                size="sm"
                variant="secondary"
                className="h-7 px-2 text-[11.5px]"
                disabled={
                  !auth?.ai_ready ||
                  startTranslationMutation.isPending ||
                  translationQuery.data?.status === "running"
                }
                title={auth?.ai_ready ? "后台触发或续跑全文翻译" : "请先配置模型"}
                onClick={() => startTranslationMutation.mutate()}
              >
                <Languages className="size-3.5 text-primary" />
                {translationQuery.data?.status === "running"
                  ? "翻译中..."
                  : translationQuery.data?.status === "partial" ||
                      translationQuery.data?.status === "stale"
                    ? "续跑翻译"
                    : translationQuery.data?.exists
                      ? "重译"
                      : "全文翻译"}
              </Button>
              {translationQuery.data?.exists && (
                <>
                  <a
                    href={`/api/v1/documents/${doc.id}/translation/export?fmt=md`}
                    className="inline-flex h-7 items-center gap-1 rounded-md border border-border bg-card px-2 text-[11px] text-foreground hover:bg-muted"
                    title="导出中文 Markdown"
                  >
                    <Download className="size-3" />
                    MD
                  </a>
                  <a
                    href={`/api/v1/documents/${doc.id}/translation/export?fmt=bilingual`}
                    className="inline-flex h-7 items-center gap-1 rounded-md border border-border bg-card px-2 text-[11px] text-foreground hover:bg-muted"
                    title="导出双语对照 Markdown"
                  >
                    双语
                  </a>
                  <a
                    href={`/api/v1/documents/${doc.id}/translation/export?fmt=html`}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex h-7 items-center gap-1 rounded-md border border-border bg-card px-2 text-[11px] text-foreground hover:bg-muted"
                    title="离线 HTML（浏览器打印可生成中文重排 PDF）"
                  >
                    HTML/PDF
                  </a>
                </>
              )}
            </div>
          )}

          {ui.viewMode === "pdf" && (
            <>
              <Button
                size="sm"
                variant={regionSelectMode ? "primary" : "secondary"}
                className="h-7 px-2 text-[11.5px]"
                onClick={() => setRegionSelectMode((v) => !v)}
                title="拖拽矩形框选图表或公式区域"
              >
                <BoxSelect className="size-3.5" />
                框选
              </Button>
              <Button
                size="sm"
                variant="secondary"
                className="h-7 w-7 p-0"
                onClick={() =>
                  patchUi(tabId, { scale: Math.max(0.6, Number((ui.scale - 0.15).toFixed(2))) })
                }
                aria-label="缩小"
              >
                <ZoomOut className="size-3.5" />
              </Button>
              <span className="w-10 text-center font-mono text-[11px] text-muted-foreground">
                {Math.round(ui.scale * 100)}%
              </span>
              <Button
                size="sm"
                variant="secondary"
                className="h-7 w-7 p-0"
                onClick={() =>
                  patchUi(tabId, { scale: Math.min(2.4, Number((ui.scale + 0.15).toFixed(2))) })
                }
                aria-label="放大"
              >
                <ZoomIn className="size-3.5" />
              </Button>
            </>
          )}

          <span className="px-1 font-mono text-[11.5px] text-muted-foreground">
            p.{ui.pageNo}/{pageCount || doc.page_count || "–"}
          </span>

          {/* Independent 3-pane toggles: Notes + Chat + Focus mode */}
          <Button
            size="sm"
            variant={showNotes ? "primary" : "secondary"}
            className="h-7 px-2 text-[12px]"
            onClick={() => patchUi(tabId, { focusMode: false, notesOpen: !ui.notesOpen })}
          >
            <FileText className="size-3.5" />
            笔记
          </Button>
          <Button
            size="sm"
            variant={showChat ? "primary" : "secondary"}
            className="h-7 px-2 text-[12px]"
            onClick={() => patchUi(tabId, { focusMode: false, chatOpen: !ui.chatOpen })}
          >
            <MessageSquare className="size-3.5" />
            Chat
          </Button>
          <Button
            size="sm"
            variant={ui.focusMode ? "primary" : "ghost"}
            className="h-7 w-7 p-0"
            onClick={() => patchUi(tabId, { focusMode: !ui.focusMode })}
            title={ui.focusMode ? "退出专注模式" : "一键专注阅读"}
            aria-label="切换专注阅读模式"
          >
            {ui.focusMode ? <Minimize2 className="size-3.5" /> : <Maximize2 className="size-3.5" />}
          </Button>
        </div>
      </div>

      {/* Main workspace body: optional Left Drawer + 1/2/3-pane resizable Group */}
      <div className="relative flex min-h-0 flex-1">
        {!ui.focusMode && ui.leftDrawerOpen && (
          <AnnotationsDrawer
            activeTab={ui.leftDrawerTab}
            onTabChange={(t) => patchUi(tabId, { leftDrawerTab: t })}
            annotations={annotations}
            headings={headings}
            onJumpToAnnotation={handleJumpToAnnotation}
            onJumpToHeading={handleJumpToHeading}
            onUpdateAnnotation={(id, revision, commentMd) =>
              updateAnnotationMutation.mutate({ id, revision, commentMd })
            }
            onDeleteAnnotation={(id) => deleteAnnotationMutation.mutate(id)}
          />
        )}

        <Group orientation="horizontal" className="min-w-0 flex-1">
          <Panel defaultSize={showNotes && showChat ? 46 : showNotes || showChat ? 62 : 100} minSize={30}>
            <div className="relative h-full min-w-0">
              {ui.viewMode === "pdf" ? (
                doc.pdf_url ? (
                  <PdfCanvasViewer
                    pdfUrl={doc.pdf_url}
                    scale={ui.scale}
                    currentPage={jumpPage}
                    highlightTarget={pdfHighlight}
                    annotations={annotations}
                    regionSelectMode={regionSelectMode}
                    onRegionSelected={(draft) => {
                      setSelectionTranslation(null);
                      setSelection(draft);
                    }}
                    onPageCountReady={handlePageCount}
                    onVisiblePageChange={handleVisibleChange}
                  />
                ) : (
                  <div className="mx-auto my-12 max-w-md rounded-lg border border-border bg-card p-6 text-center text-[13px] text-muted-foreground">
                    PDF 原件尚未下载完成（状态：{doc.file_status}）。可返回详情页补传 PDF。
                  </div>
                )
              ) : ui.viewMode === "bilingual" ? (
                <div className="grid h-full grid-cols-2 divide-x divide-border">
                  <div className="min-w-0">
                    <StructuredBlockViewer
                      blocks={blocks}
                      channel={blocksQuery.data?.channel}
                      mode="zh"
                      annotations={annotations}
                      highlightTarget={structuredHighlight}
                      onVisiblePageChange={(pg) => {
                        handleVisibleChange(pg);
                        setJumpPage(pg);
                      }}
                      onSelectDraft={(draft) => {
                        setSelectionTranslation(null);
                        setSelection(draft);
                      }}
                    />
                  </div>
                  <div className="min-w-0">
                    {doc.pdf_url ? (
                      <PdfCanvasViewer
                        pdfUrl={doc.pdf_url}
                        scale={Math.min(ui.scale, 1.05)}
                        currentPage={jumpPage}
                        highlightTarget={pdfHighlight}
                        annotations={annotations}
                        regionSelectMode={false}
                        onRegionSelected={(draft) => {
                          setSelectionTranslation(null);
                          setSelection(draft);
                        }}
                        onPageCountReady={handlePageCount}
                        onVisiblePageChange={handleVisibleChange}
                      />
                    ) : (
                      <div className="p-6 text-[13px] text-muted-foreground">PDF 原件未就绪</div>
                    )}
                  </div>
                </div>
              ) : (
                <StructuredBlockViewer
                  blocks={blocks}
                  channel={blocksQuery.data?.channel}
                  mode={ui.viewMode === "zh" ? "zh" : "en"}
                  annotations={annotations}
                  highlightTarget={structuredHighlight}
                  onVisiblePageChange={handleVisibleChange}
                  onSelectDraft={(draft) => {
                    setSelectionTranslation(null);
                    setSelection(draft);
                  }}
                />
              )}

              {/* Floating "Return to previous reading position" capsule (V08) */}
              {ui.jumpStack.length > 0 && (
                <button
                  type="button"
                  data-testid="return-reading-position"
                  onClick={handleReturnJump}
                  className="absolute bottom-5 left-1/2 z-30 inline-flex -translate-x-1/2 items-center gap-1.5 rounded-full border border-border-strong bg-card px-3.5 py-1.5 text-[12px] font-medium text-primary shadow-popover hover:bg-highlight-soft"
                >
                  <Undo2 className="size-3.5" />
                  返回原阅读位置 ({ui.jumpStack[ui.jumpStack.length - 1]?.label ?? "先前位置"})
                </button>
              )}
            </div>
          </Panel>

          {showNotes && (
            <>
              <Separator className="w-px bg-border transition-colors hover:w-1 hover:bg-border-strong" />
              <Panel defaultSize={showChat ? 27 : 38} minSize={20}>
                <NoteEditorPane
                  docId={doc.id}
                  compact
                  pendingExcerpt={pendingExcerpt}
                  onExcerptConsumed={() => setPendingExcerpt(null)}
                />
              </Panel>
            </>
          )}

          {showChat && (
            <>
              <Separator className="w-px bg-border transition-colors hover:w-1 hover:bg-border-strong" />
              <Panel defaultSize={showNotes ? 27 : 38} minSize={22}>
                <ReaderChatSidebar
                  docId={doc.id}
                  aiReady={Boolean(auth?.ai_ready)}
                  embeddingReady={Boolean(auth?.embedding_ready)}
                  vectorStatus={doc.vector_status}
                  externalSessionId={promotedSessionId}
                  pendingAnchors={ui.pendingAnchors}
                  onRemovePendingAnchor={(aid) => removePendingAnchor(tabId, aid)}
                  onClearPendingAnchors={() => clearPendingAnchors(tabId)}
                  onJumpToCitation={(target) => performJump(target, true)}
                />
              </Panel>
            </>
          )}
        </Group>

        {/* Floating Selection Toolbar (temporary selection vs permanent annotation) */}
        {selection && (
          <SelectionToolbar
            selection={selection}
            busy={createTempAnchorMutation.isPending || createAnnotationMutation.isPending}
            translatedText={selectionTranslation}
            translating={translateSelectionMutation.isPending}
            onCopy={() => {
              void navigator.clipboard?.writeText(selection.zhQuote || selection.textQuote);
              setSelection(null);
              setSelectionTranslation(null);
            }}
            onTranslate={
              auth?.ai_ready ? () => translateSelectionMutation.mutate(selection) : undefined
            }
            onHighlight={() =>
              createAnnotationMutation.mutate({
                draft: selection,
                commentMd: "",
                color: "amber",
              })
            }
            onAddAnnotation={(commentMd, color) =>
              createAnnotationMutation.mutate({
                draft: selection,
                commentMd,
                color,
              })
            }
            onQuickChat={() => {
              void createTempAnchorMutation.mutateAsync(selection).then(async (anchor) => {
                const { data, error } = await apiClient.POST("/api/v1/sessions", {
                  body: {
                    scope_type: "document",
                    doc_id: doc.id,
                    origin_anchor_id: anchor.id,
                    is_ephemeral: true,
                    model_slot: "reasoning_llm",
                    work_depth: "auto",
                  },
                });
                if (!error && data) {
                  openQuickChat({
                    sessionId: data.id,
                    docId: doc.id,
                    anchorId: anchor.id,
                    textQuote: anchor.text_quote || `p.${anchor.page_no}`,
                    pageNo: anchor.page_no,
                    x: Math.min(selection.x + 24, window.innerWidth - 410),
                    y: Math.min(selection.y + 16, window.innerHeight - 470),
                  });
                }
                setSelection(null);
                setRegionSelectMode(false);
              });
            }}
            onQuoteToChat={() => {
              void createTempAnchorMutation.mutateAsync(selection).then((anchor) => {
                addPendingAnchor(tabId, {
                  anchorId: anchor.id,
                  docId: anchor.doc_id,
                  pageNo: anchor.page_no,
                  textQuote: anchor.text_quote || `p.${anchor.page_no}`,
                  carrier: anchor.carrier,
                });
                patchUi(tabId, { focusMode: false, chatOpen: true });
                setSelection(null);
                setRegionSelectMode(false);
              });
            }}
            onExcerptToNote={() => {
              const excerpt = `> ${selection.textQuote} *(p.${selection.pageNo})*`;
              setPendingExcerpt({ text: excerpt, nonce: Date.now() });
              patchUi(tabId, { focusMode: false, notesOpen: true });
              setSelection(null);
            }}
            onDismiss={() => setSelection(null)}
          />
        )}

        {/* Minimized Quick Chat bubbles for current document */}
        {quickChats.filter((w) => w.docId === doc.id && !w.expanded).length > 0 && (
          <div className="fixed bottom-4 left-4 z-30 flex flex-wrap gap-1.5">
            {quickChats
              .filter((w) => w.docId === doc.id && !w.expanded)
              .map((w) => (
                <button
                  key={w.sessionId}
                  type="button"
                  onClick={() => expandQuickChat(w.sessionId)}
                  className="inline-flex max-w-[220px] items-center gap-1.5 rounded-full border border-border-strong bg-card px-3 py-1 text-[11px] font-medium text-primary shadow-popover hover:bg-highlight-soft"
                >
                  <span className="font-mono">p.{w.pageNo}</span>
                  <span className="truncate">{w.textQuote}</span>
                </button>
              ))}
          </div>
        )}

        {/* Active Pinned Quick Chat Popover (never closes on scroll/click) */}
        {quickChats
          .filter((w) => w.docId === doc.id && w.expanded)
          .map((w) => (
            <QuickChatPopover
              key={w.sessionId}
              win={w}
              aiReady={Boolean(auth?.ai_ready)}
              onMove={(x, y) => moveQuickChat(w.sessionId, x, y)}
              onMinimize={() => minimizeQuickChat(w.sessionId)}
              onDiscard={() => {
                removeQuickChat(w.sessionId);
                void apiClient.DELETE("/api/v1/sessions/{session_id}", {
                  params: { path: { session_id: w.sessionId } },
                });
              }}
              onPromote={(sid) => {
                removeQuickChat(w.sessionId);
                setPromotedSessionId(sid);
                patchUi(tabId, { focusMode: false, chatOpen: true });
              }}
            />
          ))}
      </div>
    </div>
  );
}
