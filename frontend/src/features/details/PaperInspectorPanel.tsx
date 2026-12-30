import { useEffect, useLayoutEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookOpen,
  Check,
  Copy,
  ExternalLink,
  FileText,
  Maximize2,
  MoreHorizontal,
  Plus,
  RefreshCw,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { Link } from "react-router";
import { SummaryCard } from "@/features/details/SummaryCard";
import { InlineMarkdownText } from "@/features/notes/InlineMarkdownText";
import { NoteEditorPane } from "@/features/notes/NoteEditorPane";
import { apiClient, attachDocumentPdf } from "@/shared/api/client";
import type { components } from "@/shared/api/generated/schema";
import { cn } from "@/shared/lib/utils";
import { Button, Select } from "@/shared/ui";

type LinkItem = components["schemas"]["DocumentLinkDTO"];
type InspectorTab = "info" | "summary" | "notes";

interface PaperInspectorPanelProps {
  docId: string;
  mode?: "inspector" | "page";
  onClose?: () => void;
  onExportCitation?: (docId: string) => void;
}

const PROPERTY_INPUT_CLASS =
  "w-full rounded-md border border-transparent bg-transparent px-2 py-1 text-[13px] text-foreground placeholder:text-subtle-foreground transition-colors duration-150 hover:bg-surface/80 focus:border-border-strong focus:bg-card focus:outline-none";

function suggestAcademicCitationKey(authorsText: string, year: string, title: string): string {
  const firstAuthor = authorsText
    .split(/[,，]/)
    .map((a) => a.trim())
    .find(Boolean);
  let authorToken = "paper";
  if (firstAuthor) {
    const parts = firstAuthor.split(/\s+/);
    const surname = parts[parts.length - 1] ?? firstAuthor;
    const ascii = surname.replace(/[^a-zA-Z0-9]/g, "").toLowerCase();
    if (ascii) authorToken = ascii.slice(0, 20);
  }
  const yearToken = /^\d{4}$/.test(year.trim()) ? year.trim() : "nd";
  const stop = new Set(["the", "and", "for", "with", "from", "into", "using", "via", "based"]);
  const words = (title.match(/[A-Za-z0-9]+/g) ?? [])
    .map((w) => w.toLowerCase())
    .filter((w) => w.length >= 3);
  const titleToken = (words.find((w) => !stop.has(w)) ?? "doc").slice(0, 16);
  return `${authorToken}${yearToken}${titleToken}`;
}

export function PaperInspectorPanel({
  docId,
  mode = "inspector",
  onClose,
  onExportCitation,
}: PaperInspectorPanelProps) {
  const queryClient = useQueryClient();
  const attachInputRef = useRef<HTMLInputElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const titleRef = useRef<HTMLTextAreaElement | null>(null);
  const noteRef = useRef<HTMLTextAreaElement | null>(null);

  const [activeTab, setActiveTab] = useState<InspectorTab>("info");
  const [activeNoteId, setActiveNoteId] = useState<string | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [copiedKey, setCopiedKey] = useState(false);
  const [toastMsg, setToastMsg] = useState<string | null>(null);

  const [title, setTitle] = useState("");
  const [titleZh, setTitleZh] = useState("");
  const [authorsText, setAuthorsText] = useState("");
  const [year, setYear] = useState("");
  const [venue, setVenue] = useState("");
  const [ccfRank, setCcfRank] = useState("");
  const [doi, setDoi] = useState("");
  const [arxivId, setArxivId] = useState("");
  const [citationKey, setCitationKey] = useState("");
  const [quickNote, setQuickNote] = useState("");
  const [links, setLinks] = useState<LinkItem[]>([]);

  const docQuery = useQuery({
    queryKey: ["document", docId],
    enabled: Boolean(docId),
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/documents/{doc_id}", {
        params: { path: { doc_id: docId } },
      });
      if (error || !data) throw new Error("文献不存在或无权访问");
      return data;
    },
  });

  const notesQuery = useQuery({
    queryKey: ["notes", "doc", docId],
    enabled: Boolean(docId),
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/notes", {
        params: { query: { doc_id: docId } },
      });
      if (error || !data) return [];
      return data.items;
    },
  });

  useEffect(() => {
    setMenuOpen(false);
    setToastMsg(null);
    setActiveNoteId(null);
  }, [docId]);

  useEffect(() => {
    function handleOutsideClick(e: MouseEvent) {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
      }
    }
    if (menuOpen) {
      document.addEventListener("mousedown", handleOutsideClick);
      return () => document.removeEventListener("mousedown", handleOutsideClick);
    }
  }, [menuOpen]);

  function resetFieldsFromDoc(d: components["schemas"]["DocumentDTO"]) {
    setTitle(d.title);
    setTitleZh(d.title_zh ?? "");
    setAuthorsText((d.authors ?? []).join(", "));
    setYear(d.year ? String(d.year) : "");
    setVenue(d.venue ?? "");
    setCcfRank(d.ccf_rank ?? "");
    setDoi(d.doi ?? "");
    setArxivId(d.arxiv_id ?? "");
    setCitationKey(d.citation_key ?? "");
    setQuickNote(d.quick_note ?? "");
    setLinks(d.links ?? []);
  }

  useEffect(() => {
    if (docQuery.data) {
      resetFieldsFromDoc(docQuery.data);
    }
  }, [docQuery.data]);

  // Auto-resize title and quickNote textareas to eliminate scrollbars
  useLayoutEffect(() => {
    if (titleRef.current) {
      titleRef.current.style.height = "0px";
      titleRef.current.style.height = `${titleRef.current.scrollHeight}px`;
    }
  }, [title, activeTab, docId]);

  useLayoutEffect(() => {
    if (noteRef.current) {
      noteRef.current.style.height = "0px";
      noteRef.current.style.height = `${noteRef.current.scrollHeight}px`;
    }
  }, [quickNote, activeTab, docId]);

  const isDirty = useMemo(() => {
    const d = docQuery.data;
    if (!d) return false;
    const origAuthors = (d.authors ?? []).join(", ");
    const origYear = d.year ? String(d.year) : "";
    const origLinks = JSON.stringify(d.links ?? []);
    return (
      title !== d.title ||
      titleZh !== (d.title_zh ?? "") ||
      authorsText !== origAuthors ||
      year !== origYear ||
      venue !== (d.venue ?? "") ||
      ccfRank !== (d.ccf_rank ?? "") ||
      doi !== (d.doi ?? "") ||
      arxivId !== (d.arxiv_id ?? "") ||
      citationKey !== (d.citation_key ?? "") ||
      quickNote !== (d.quick_note ?? "") ||
      JSON.stringify(links) !== origLinks
    );
  }, [
    docQuery.data,
    title,
    titleZh,
    authorsText,
    year,
    venue,
    ccfRank,
    doi,
    arxivId,
    citationKey,
    quickNote,
    links,
  ]);

  const saveMutation = useMutation({
    mutationFn: async () => {
      if (!docQuery.data) throw new Error("Missing doc");
      const parsedYear = year.trim() ? Number(year.trim()) : null;
      const { data, error } = await apiClient.PATCH("/api/v1/documents/{doc_id}", {
        params: {
          path: { doc_id: docId },
          header: { "if-match": String(docQuery.data.revision) },
        },
        body: {
          title: title.trim(),
          title_zh: titleZh.trim() || null,
          authors: authorsText
            .split(/[,，]/)
            .map((a) => a.trim())
            .filter(Boolean),
          year: Number.isFinite(parsedYear) ? parsedYear : null,
          venue: venue.trim() || null,
          ccf_rank: ccfRank.trim() || null,
          doi: doi.trim() || null,
          arxiv_id: arxivId.trim() || null,
          ...(citationKey.trim() && citationKey.trim() !== docQuery.data.citation_key
            ? { citation_key: citationKey.trim() }
            : {}),
          quick_note: quickNote.trim() || null,
          links: links.filter((l) => l.label.trim() && l.url.trim()),
        },
      });
      if (error || !data) throw new Error("保存失败，请检查输入格式");
      return data;
    },
    onSuccess: () => {
      setToastMsg("已保存");
      void queryClient.invalidateQueries({ queryKey: ["document", docId] });
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
      window.setTimeout(() => setToastMsg(null), 2200);
    },
    onError: (err: Error) => setToastMsg(err.message),
  });

  const createNoteMutation = useMutation({
    mutationFn: async () => {
      const { data, error } = await apiClient.POST("/api/v1/notes", {
        body: {
          scope_type: "document",
          doc_id: docId,
          title: "精读笔记",
          body_md: `# ${docQuery.data?.title ?? "精读笔记"}\n\n`,
        },
      });
      if (error || !data) throw new Error("创建笔记失败");
      return data;
    },
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey: ["notes", "doc", docId] });
      setActiveNoteId(created.id);
    },
  });

  const reparseMutation = useMutation({
    mutationFn: async (channel: "l0_pymupdf" | "l1_mineru_vlm" | "l1_paddle_vl") => {
      const { error } = await apiClient.POST("/api/v1/documents/{doc_id}/reparse", {
        params: { path: { doc_id: docId } },
        body: { channel },
      });
      if (error) throw new Error("发起解析失败");
    },
    onSuccess: () => {
      setMenuOpen(false);
      setToastMsg("已提交解析任务");
      void queryClient.invalidateQueries({ queryKey: ["document", docId] });
      void queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
    onError: (err: Error) => setToastMsg(err.message),
  });

  const reindexMutation = useMutation({
    mutationFn: async () => {
      const { data, error } = await apiClient.POST("/api/v1/documents/{doc_id}/reindex", {
        params: { path: { doc_id: docId } },
        body: { rebuild_chunks: false, rebuild_vectors: true },
      });
      if (error || !data) throw new Error("发起索引重建失败");
      return data;
    },
    onSuccess: (res) => {
      setMenuOpen(false);
      setToastMsg(
        res.status === "model_not_configured"
          ? "尚未配置向量模型"
          : "已提交索引重建任务",
      );
      void queryClient.invalidateQueries({ queryKey: ["document", docId] });
      void queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
    onError: (err: Error) => setToastMsg(err.message),
  });

  const attachMutation = useMutation({
    mutationFn: async (file: File) => attachDocumentPdf(docId, file),
    onSuccess: () => {
      setToastMsg("已关联 PDF 原件");
      void queryClient.invalidateQueries({ queryKey: ["document", docId] });
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
  });

  function handleSave(e: FormEvent) {
    e.preventDefault();
    setToastMsg(null);
    saveMutation.mutate();
  }

  if (docQuery.isPending) {
    return (
      <div className="flex h-full flex-col gap-4 p-5">
        <div className="animate-pulse space-y-3">
          <div className="h-5 w-4/5 rounded bg-muted" />
          <div className="h-3.5 w-2/3 rounded bg-muted/70" />
          <div className="mt-6 space-y-2.5">
            <div className="h-7 w-full rounded bg-muted/60" />
            <div className="h-7 w-full rounded bg-muted/60" />
            <div className="h-7 w-full rounded bg-muted/60" />
          </div>
        </div>
      </div>
    );
  }

  if (docQuery.isError || !docQuery.data) {
    return (
      <div className="p-6 text-[13px] text-muted-foreground">
        未找到该文献或无权限查看。
      </div>
    );
  }

  const doc = docQuery.data;
  const notes = notesQuery.data ?? [];
  const showingInlineNote = activeTab === "notes" && activeNoteId !== null;

  return (
    <div className="relative flex h-full flex-col bg-card">
      <input
        ref={attachInputRef}
        type="file"
        accept=".pdf,application/pdf"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) attachMutation.mutate(f);
          e.target.value = "";
        }}
      />

      {/* Top Toolbar: Tabs on Left, Primary Read + Overflow Menu on Right */}
      <div className="flex h-11 shrink-0 items-center justify-between gap-2 border-b border-border px-4">
        <div className="flex items-center gap-0.5 rounded-md bg-surface p-0.5" role="tablist">
          {(
            [
              { id: "info", label: "信息" },
              { id: "summary", label: "速览" },
              { id: "notes", label: notes.length > 0 ? `笔记 ${notes.length}` : "笔记" },
            ] as const
          ).map((tab) => (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={activeTab === tab.id}
              onClick={() => setActiveTab(tab.id)}
              className={cn(
                "cursor-pointer rounded-sm px-2.5 py-1 text-[12px] transition-colors duration-150",
                activeTab === tab.id
                  ? "bg-card font-medium text-foreground shadow-[inset_0_0_0_1px_var(--color-border)]"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              {tab.label}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-1">
          {doc.pdf_url ? (
            <Link to={`/reader/${doc.id}`}>
              <Button variant="primary" size="sm">
                <BookOpen className="size-3.5" strokeWidth={1.75} />
                阅读
              </Button>
            </Link>
          ) : (
            <Button
              variant="primary"
              size="sm"
              disabled={attachMutation.isPending}
              onClick={() => attachInputRef.current?.click()}
            >
              <Upload className="size-3.5" strokeWidth={1.75} />
              补传 PDF
            </Button>
          )}

          {/* Overflow Menu — Maintenance & Secondary Actions */}
          <div className="relative" ref={menuRef}>
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={() => setMenuOpen((v) => !v)}
              aria-label="更多操作"
              title="更多操作"
            >
              <MoreHorizontal className="size-4" strokeWidth={1.75} />
            </Button>
            {menuOpen && (
              <div className="absolute right-0 z-40 mt-1 w-44 rounded-lg border border-border bg-card p-1 shadow-popover">
                {mode === "inspector" && (
                  <Link
                    to={`/papers/${doc.id}`}
                    onClick={() => setMenuOpen(false)}
                    className="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-[12px] text-foreground transition-colors hover:bg-muted"
                  >
                    <Maximize2 className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
                    对照 PDF 编辑
                  </Link>
                )}
                {onExportCitation && (
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      onExportCitation(doc.id);
                    }}
                    className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-[12px] text-foreground transition-colors hover:bg-muted"
                  >
                    <Copy className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
                    导出引用
                  </button>
                )}
                {(mode === "inspector" || onExportCitation) && (
                  <div className="my-1 h-px bg-border" />
                )}
                <button
                  type="button"
                  disabled={!doc.pdf_url || reparseMutation.isPending}
                  onClick={() => reparseMutation.mutate("l0_pymupdf")}
                  className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-[12px] text-foreground transition-colors hover:bg-muted disabled:opacity-40"
                >
                  <RefreshCw className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
                  重新解析原文
                </button>
                <button
                  type="button"
                  disabled={!doc.pdf_url || reparseMutation.isPending}
                  onClick={() => reparseMutation.mutate("l1_mineru_vlm")}
                  className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-[12px] text-foreground transition-colors hover:bg-muted disabled:opacity-40"
                >
                  <RefreshCw className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
                  高精度解析
                </button>
                <button
                  type="button"
                  disabled={!doc.active_revision_id || reindexMutation.isPending}
                  onClick={() => reindexMutation.mutate()}
                  className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-[12px] text-foreground transition-colors hover:bg-muted disabled:opacity-40"
                >
                  <RefreshCw className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
                  重建语义索引
                </button>
              </div>
            )}
          </div>

          {onClose && (
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={onClose}
              aria-label="关闭详情面板"
              title="关闭"
            >
              <X className="size-4" strokeWidth={1.75} />
            </Button>
          )}
        </div>
      </div>

      {/* Inline Note Editor occupies full height when a note is opened inside the Notes tab */}
      {showingInlineNote ? (
        <div className="min-h-0 flex-1 overflow-hidden">
          <NoteEditorPane
            key={activeNoteId}
            scopeType="document"
            docId={doc.id}
            initialNoteId={activeNoteId}
            embedded
            onBack={() => setActiveNoteId(null)}
            onDeleted={() => setActiveNoteId(null)}
          />
        </div>
      ) : (
        <div className="flex-1 overflow-y-auto px-5 py-5">
          {/* Title Header — Auto-resizing full title, zero scrollbar */}
          <div className="mb-5 space-y-1">
            {activeTab === "info" ? (
              <>
                <textarea
                  ref={titleRef}
                  rows={1}
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="文献标题"
                  className="-mx-2 w-[calc(100%+16px)] resize-none overflow-hidden rounded-md border border-transparent bg-transparent px-2 py-1 font-serif text-[18px] font-semibold leading-snug text-foreground transition-colors duration-150 hover:bg-surface/80 focus:border-border-strong focus:bg-card focus:outline-none"
                />
                <input
                  value={titleZh}
                  onChange={(e) => setTitleZh(e.target.value)}
                  placeholder="添加中文标题"
                  className="-mx-2 w-[calc(100%+16px)] rounded-md border border-transparent bg-transparent px-2 py-1 text-[13px] text-muted-foreground placeholder:text-subtle-foreground transition-colors duration-150 hover:bg-surface/80 focus:border-border-strong focus:bg-card focus:text-foreground focus:outline-none"
                />
              </>
            ) : (
              <>
                <h2 className="font-serif text-[18px] font-semibold leading-snug text-foreground">
                  {doc.title}
                </h2>
                {doc.title_zh && (
                  <p className="text-[13px] text-muted-foreground">{doc.title_zh}</p>
                )}
              </>
            )}
          </div>

          {/* Tab 1: Info — Notion / Zotero-style Inline Property Table */}
          {activeTab === "info" && (
            <form onSubmit={handleSave} className="space-y-5">
              <div className="space-y-1 border-t border-border pt-4">
                <div className="grid grid-cols-[72px_1fr] items-center gap-2">
                  <span className="text-[12px] text-subtle-foreground">作者</span>
                  <input
                    value={authorsText}
                    onChange={(e) => setAuthorsText(e.target.value)}
                    placeholder="添加作者"
                    className={PROPERTY_INPUT_CLASS}
                  />
                </div>
                <div className="grid grid-cols-[72px_1fr] items-center gap-2">
                  <span className="text-[12px] text-subtle-foreground">年份</span>
                  <input
                    type="text"
                    inputMode="numeric"
                    maxLength={4}
                    value={year}
                    onChange={(e) => setYear(e.target.value.replace(/\D/g, "").slice(0, 4))}
                    placeholder="—"
                    className={cn(PROPERTY_INPUT_CLASS, "tabular-nums")}
                  />
                </div>
                <div className="grid grid-cols-[72px_1fr] items-center gap-2">
                  <span className="text-[12px] text-subtle-foreground">期刊会议</span>
                  <input
                    value={venue}
                    onChange={(e) => setVenue(e.target.value)}
                    placeholder="—"
                    className={PROPERTY_INPUT_CLASS}
                  />
                </div>
                <div className="grid grid-cols-[72px_1fr] items-center gap-2">
                  <span className="text-[12px] text-subtle-foreground">分级</span>
                  <input
                    value={ccfRank}
                    onChange={(e) => setCcfRank(e.target.value)}
                    placeholder="—"
                    className={PROPERTY_INPUT_CLASS}
                  />
                </div>
                <div className="grid grid-cols-[72px_1fr] items-center gap-2">
                  <span className="text-[12px] text-subtle-foreground">arXiv</span>
                  <input
                    value={arxivId}
                    onChange={(e) => setArxivId(e.target.value)}
                    placeholder="—"
                    className={cn(PROPERTY_INPUT_CLASS, "font-mono text-[12px]")}
                  />
                </div>
                <div className="grid grid-cols-[72px_1fr] items-center gap-2">
                  <span className="text-[12px] text-subtle-foreground">DOI</span>
                  <input
                    value={doi}
                    onChange={(e) => setDoi(e.target.value)}
                    placeholder="—"
                    className={cn(PROPERTY_INPUT_CLASS, "font-mono text-[12px]")}
                  />
                </div>
                <div className="grid grid-cols-[72px_1fr] items-center gap-2">
                  <span
                    className="text-[12px] text-subtle-foreground"
                    title="用于 BibTeX 与 LaTeX \cite{...} 的唯一引用标识"
                  >
                    引用键
                  </span>
                  <div className="flex min-w-0 items-center gap-1">
                    <input
                      value={citationKey}
                      onChange={(e) => setCitationKey(e.target.value.replace(/\s+/g, ""))}
                      placeholder="例如 cai2023retinexformer"
                      className={cn(PROPERTY_INPUT_CLASS, "min-w-0 flex-1 font-mono text-[12px]")}
                    />
                    <button
                      type="button"
                      onClick={() =>
                        setCitationKey(suggestAcademicCitationKey(authorsText, year, title))
                      }
                      className="shrink-0 cursor-pointer rounded p-1 text-subtle-foreground transition-colors hover:bg-surface hover:text-foreground"
                      title="按作者、年份和标题重新生成标准 BibTeX 引用键"
                      aria-label="按当前元数据生成引用键"
                    >
                      <RefreshCw className="size-3.5" strokeWidth={1.75} />
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        void navigator.clipboard?.writeText(citationKey || doc.citation_key);
                        setCopiedKey(true);
                        window.setTimeout(() => setCopiedKey(false), 1500);
                      }}
                      className="shrink-0 cursor-pointer rounded p-1 text-subtle-foreground transition-colors hover:bg-surface hover:text-foreground"
                      title="复制引用键"
                      aria-label="复制引用键"
                    >
                      {copiedKey ? (
                        <Check className="size-3.5 text-success" strokeWidth={1.75} />
                      ) : (
                        <Copy className="size-3.5" strokeWidth={1.75} />
                      )}
                    </button>
                  </div>
                </div>
                <div className="grid grid-cols-[72px_1fr] items-start gap-2 pt-0.5">
                  <span className="pt-1.5 text-[12px] text-subtle-foreground">备注</span>
                  <textarea
                    ref={noteRef}
                    rows={1}
                    value={quickNote}
                    onChange={(e) => setQuickNote(e.target.value)}
                    placeholder="写一句简短备注..."
                    className={cn(PROPERTY_INPUT_CLASS, "resize-none overflow-hidden leading-relaxed")}
                  />
                </div>
              </div>

              {/* Links Section */}
              <div className="space-y-2 border-t border-border pt-4">
                <div className="flex items-center justify-between">
                  <span className="text-[12px] font-medium text-muted-foreground">关联链接</span>
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    className="h-6 px-1.5 text-[12px]"
                    onClick={() =>
                      setLinks((prev) => [
                        ...prev,
                        { kind: "official_code", label: "GitHub", url: "" },
                      ])
                    }
                  >
                    <Plus className="size-3.5" strokeWidth={1.75} />
                    添加
                  </Button>
                </div>

                {links.length === 0 ? (
                  <p className="text-[12px] text-subtle-foreground">暂无外部链接</p>
                ) : (
                  <div className="space-y-2">
                    {links.map((lnk, idx) => (
                      <div key={idx} className="group space-y-1.5 rounded-md bg-surface/60 p-2">
                        <div className="flex items-center gap-1.5">
                          <Select
                            uiSize="sm"
                            value={lnk.kind}
                            onChange={(e) =>
                              setLinks((prev) =>
                                prev.map((item, i) =>
                                  i === idx
                                    ? { ...item, kind: e.target.value as LinkItem["kind"] }
                                    : item,
                                ),
                              )
                            }
                          >
                            <option value="official_code">官方代码</option>
                            <option value="third_party_code">第三方代码</option>
                            <option value="project_page">项目主页</option>
                            <option value="dataset">数据集</option>
                            <option value="other">其他</option>
                          </Select>
                          <input
                            value={lnk.label}
                            placeholder="名称"
                            className="h-7 min-w-0 flex-1 rounded-md border border-transparent bg-transparent px-2 text-[12px] font-medium text-foreground hover:bg-card focus:border-border-strong focus:bg-card focus:outline-none"
                            onChange={(e) =>
                              setLinks((prev) =>
                                prev.map((item, i) =>
                                  i === idx ? { ...item, label: e.target.value } : item,
                                ),
                              )
                            }
                          />
                          {lnk.url && (
                            <a
                              href={lnk.url}
                              target="_blank"
                              rel="noreferrer"
                              className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
                              title="打开链接"
                            >
                              <ExternalLink className="size-3.5" strokeWidth={1.75} />
                            </a>
                          )}
                          <button
                            type="button"
                            className="cursor-pointer rounded p-1 text-subtle-foreground hover:bg-muted hover:text-destructive"
                            onClick={() => setLinks((prev) => prev.filter((_, i) => i !== idx))}
                            aria-label="删除链接"
                          >
                            <Trash2 className="size-3.5" strokeWidth={1.75} />
                          </button>
                        </div>
                        <input
                          value={lnk.url}
                          placeholder="https://..."
                          className="h-7 w-full rounded-md border border-transparent bg-transparent px-2 font-mono text-[11px] text-muted-foreground hover:bg-card focus:border-border-strong focus:bg-card focus:text-foreground focus:outline-none"
                          onChange={(e) =>
                            setLinks((prev) =>
                              prev.map((item, i) =>
                                i === idx ? { ...item, url: e.target.value } : item,
                              ),
                            )
                          }
                        />
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Save Bar — Only visible when dirty */}
              {isDirty && (
                <div className="sticky bottom-0 flex items-center justify-between rounded-lg border border-border bg-background/95 px-3 py-2 backdrop-blur-xs">
                  <span className="text-[12px] text-muted-foreground">有未保存的更改</span>
                  <div className="flex items-center gap-1.5">
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      onClick={() => resetFieldsFromDoc(doc)}
                    >
                      还原
                    </Button>
                    <Button
                      type="submit"
                      size="sm"
                      variant="primary"
                      disabled={saveMutation.isPending}
                    >
                      {saveMutation.isPending ? "保存中..." : "保存"}
                    </Button>
                  </div>
                </div>
              )}
            </form>
          )}

          {/* Tab 2: AI Summary */}
          {activeTab === "summary" && (
            <div className="border-t border-border pt-4">
              <SummaryCard docId={doc.id} canGenerate={Boolean(doc.active_revision_id)} />
            </div>
          )}

          {/* Tab 3: Document Notes List (click any note to open inline inside this column) */}
          {activeTab === "notes" && (
            <div className="space-y-3 border-t border-border pt-4">
              <div className="flex items-center justify-between">
                <span className="text-[12px] font-medium text-muted-foreground">关联笔记</span>
                <Button
                  size="sm"
                  variant={notes.length === 0 ? "primary" : "secondary"}
                  disabled={createNoteMutation.isPending}
                  onClick={() => createNoteMutation.mutate()}
                >
                  <Plus className="size-3.5" strokeWidth={1.75} />
                  新建笔记
                </Button>
              </div>
              {notes.length === 0 ? (
                <p className="py-10 text-center text-[13px] text-muted-foreground">还没有笔记</p>
              ) : (
                <ul className="divide-y divide-border">
                  {notes.map((n) => (
                    <li key={n.id}>
                      <button
                        type="button"
                        onClick={() => {
                          setActiveNoteId(n.id);
                        }}
                        className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2 py-2.5 text-left text-[13px] font-medium text-foreground transition-colors hover:bg-surface"
                      >
                        <FileText
                          className="size-3.5 shrink-0 text-muted-foreground"
                          strokeWidth={1.75}
                        />
                        <InlineMarkdownText text={n.title} className="truncate" />
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      )}

      {/* Floating Status Toast — Zero Layout Shift */}
      {toastMsg && (
        <div
          role="status"
          aria-live="polite"
          className="animate-popover-in pointer-events-none absolute bottom-4 left-1/2 z-30 -translate-x-1/2 rounded-full bg-primary px-3.5 py-1 text-[12px] font-medium text-primary-foreground shadow-popover"
        >
          {toastMsg}
        </div>
      )}
    </div>
  );
}
