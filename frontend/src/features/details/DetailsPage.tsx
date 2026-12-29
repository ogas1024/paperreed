import { useEffect, useRef, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  BookOpen,
  ExternalLink,
  FileText,
  Plus,
  RefreshCw,
  Save,
  Trash2,
  Upload,
} from "lucide-react";
import { Link, useNavigate, useParams } from "react-router";
import { SummaryCard } from "@/features/details/SummaryCard";
import { apiClient, attachDocumentPdf } from "@/shared/api/client";
import type { components } from "@/shared/api/generated/schema";
import { useWorkspaceStore } from "@/shared/workspace/store";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Input,
} from "@/shared/ui";

type LinkItem = components["schemas"]["DocumentLinkDTO"];

export function DetailsPage() {
  const { docId } = useParams<{ docId: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const openTab = useWorkspaceStore((s) => s.openTab);
  const attachInputRef = useRef<HTMLInputElement | null>(null);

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

  const revisionsQuery = useQuery({
    queryKey: ["document", docId, "revisions"],
    enabled: Boolean(docId),
    queryFn: async () => {
      if (!docId) return null;
      const { data, error } = await apiClient.GET("/api/v1/documents/{doc_id}/revisions", {
        params: { path: { doc_id: docId } },
      });
      if (error || !data) return null;
      return data;
    },
  });

  const notesQuery = useQuery({
    queryKey: ["notes", "doc", docId],
    enabled: Boolean(docId),
    queryFn: async () => {
      if (!docId) return [];
      const { data, error } = await apiClient.GET("/api/v1/notes", {
        params: { query: { doc_id: docId } },
      });
      if (error || !data) return [];
      return data.items;
    },
  });

  const createNoteMutation = useMutation({
    mutationFn: async () => {
      if (!docId) throw new Error("Missing docId");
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
      void navigate(`/notes/${created.id}`);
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

  const [title, setTitle] = useState("");
  const [titleZh, setTitleZh] = useState("");
  const [authorsText, setAuthorsText] = useState("");
  const [year, setYear] = useState("");
  const [venue, setVenue] = useState("");
  const [ccfRank, setCcfRank] = useState("");
  const [doi, setDoi] = useState("");
  const [arxivId, setArxivId] = useState("");
  const [quickNote, setQuickNote] = useState("");
  const [links, setLinks] = useState<LinkItem[]>([]);
  const [saveMsg, setSaveMsg] = useState<string | null>(null);

  useEffect(() => {
    const d = docQuery.data;
    if (!d) return;
    setTitle(d.title);
    setTitleZh(d.title_zh ?? "");
    setAuthorsText((d.authors ?? []).join(", "));
    setYear(d.year ? String(d.year) : "");
    setVenue(d.venue ?? "");
    setCcfRank(d.ccf_rank ?? "");
    setDoi(d.doi ?? "");
    setArxivId(d.arxiv_id ?? "");
    setQuickNote(d.quick_note ?? "");
    setLinks(d.links ?? []);
  }, [docQuery.data]);

  const saveMutation = useMutation({
    mutationFn: async () => {
      if (!docId || !docQuery.data) throw new Error("Missing doc");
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
            .split(",")
            .map((a) => a.trim())
            .filter(Boolean),
          year: Number.isFinite(parsedYear) ? parsedYear : null,
          venue: venue.trim() || null,
          ccf_rank: ccfRank.trim() || null,
          doi: doi.trim() || null,
          arxiv_id: arxivId.trim() || null,
          quick_note: quickNote.trim() || null,
          links: links.filter((l) => l.label.trim() && l.url.trim()),
        },
      });
      if (error || !data) throw new Error("保存失败，请检查字段格式或刷新重试。");
      return data;
    },
    onSuccess: () => {
      setSaveMsg("元数据已保存（已加入防自动覆盖保护）");
      void queryClient.invalidateQueries({ queryKey: ["document", docId] });
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
    onError: (err: Error) => setSaveMsg(err.message),
  });

  const reparseMutation = useMutation({
    mutationFn: async (channel: "l0_pymupdf" | "l1_mineru_vlm" | "l1_paddle_vl") => {
      if (!docId) throw new Error("Missing docId");
      const { error } = await apiClient.POST("/api/v1/documents/{doc_id}/reparse", {
        params: { path: { doc_id: docId } },
        body: { channel },
      });
      if (error) throw new Error("发起重新解析失败（请确认对应解析服务已配置）");
    },
    onSuccess: () => {
      setSaveMsg("已提交解析任务，可在任务中心查看进度。");
      void queryClient.invalidateQueries({ queryKey: ["document", docId] });
      void queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
    onError: (err: Error) => setSaveMsg(err.message),
  });

  const reindexMutation = useMutation({
    mutationFn: async () => {
      if (!docId) throw new Error("Missing docId");
      const { data, error } = await apiClient.POST("/api/v1/documents/{doc_id}/reindex", {
        params: { path: { doc_id: docId } },
        body: { rebuild_chunks: false, rebuild_vectors: true },
      });
      if (error || !data) throw new Error("发起向量补建失败");
      return data;
    },
    onSuccess: (res) => {
      setSaveMsg(
        res.status === "model_not_configured"
          ? "尚未配置 Embedding 模型，无法补建向量索引。"
          : "已提交向量索引补建任务。",
      );
      void queryClient.invalidateQueries({ queryKey: ["document", docId] });
      void queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
    onError: (err: Error) => setSaveMsg(err.message),
  });

  const attachMutation = useMutation({
    mutationFn: async (file: File) => {
      if (!docId) throw new Error("Missing docId");
      return attachDocumentPdf(docId, file);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["document", docId] });
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
  });

  function handleSave(e: FormEvent) {
    e.preventDefault();
    setSaveMsg(null);
    saveMutation.mutate();
  }

  if (docQuery.isPending) {
    return <p className="p-8 text-center text-[13px] text-muted-foreground">正在加载论文详情...</p>;
  }
  if (docQuery.isError || !docQuery.data) {
    return (
      <main className="mx-auto max-w-4xl p-8">
        <p className="text-[14px] text-destructive">未找到该文献或无权限查看。</p>
        <Link to="/library" className="mt-3 inline-block text-[13px] text-primary hover:underline">
          返回文献库
        </Link>
      </main>
    );
  }

  const doc = docQuery.data;

  return (
    <main className="mx-auto flex max-w-5xl flex-col gap-5 px-6 py-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Link
          to="/library"
          className="inline-flex items-center gap-1.5 text-[13px] text-muted-foreground hover:text-foreground"
        >
          <ArrowLeft className="size-3.5" />
          返回文献库
        </Link>
        <div className="flex items-center gap-2">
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
          {!doc.pdf_url && (
            <Button
              variant="secondary"
              size="sm"
              disabled={attachMutation.isPending}
              onClick={() => attachInputRef.current?.click()}
            >
              <Upload className="size-3.5" />
              补传 PDF 原件
            </Button>
          )}
          <Button
            variant="secondary"
            size="sm"
            disabled={!doc.pdf_url || reparseMutation.isPending}
            onClick={() => reparseMutation.mutate("l0_pymupdf")}
          >
            <RefreshCw className="size-3.5" />
            重新 L0 解析
          </Button>
          <Button
            variant="secondary"
            size="sm"
            disabled={!doc.pdf_url || reparseMutation.isPending}
            onClick={() => reparseMutation.mutate("l1_mineru_vlm")}
          >
            L1 MinerU 解析
          </Button>
          <Button
            variant="secondary"
            size="sm"
            disabled={!doc.active_revision_id || reindexMutation.isPending}
            onClick={() => reindexMutation.mutate()}
          >
            补建向量索引
          </Button>
          {doc.pdf_url && (
            <Link to={`/reader/${doc.id}`}>
              <Button size="sm">
                <BookOpen className="size-3.5" />
                进入 Reader 阅读
              </Button>
            </Link>
          )}
        </div>
      </div>

      {/* Status banner */}
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant={doc.file_status === "file_saved" ? "success" : "warning"} className="font-mono">
          file: {doc.file_status}
        </Badge>
        <Badge variant={doc.parse_status === "ready" ? "success" : "warning"} className="font-mono">
          parse: {doc.parse_status}
        </Badge>
        <Badge variant={doc.bm25_status === "ready" ? "success" : "neutral"} className="font-mono">
          bm25: {doc.bm25_status}
        </Badge>
        <Badge variant={doc.vector_status === "ready" ? "success" : "neutral"} className="font-mono">
          vector: {doc.vector_status}
        </Badge>
        <Badge variant="neutral" className="font-mono">
          @{doc.citation_key}
        </Badge>
        {(doc.user_edited_fields ?? []).length > 0 && (
          <Badge variant="neutral" className="text-[11px]">
            已保护人工字段: {(doc.user_edited_fields ?? []).join(", ")}
          </Badge>
        )}
      </div>

      {/* Metadata Editor */}
      <Card>
        <CardHeader>
          <CardTitle className="font-serif text-[20px]">论文元数据编辑</CardTitle>
          <CardDescription>
            人工修改过的字段会自动登记至 user_edited_fields，晚到的自动抽取任务绝不覆盖。
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form className="flex flex-col gap-4" onSubmit={handleSave}>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <label className="flex flex-col gap-1 text-[12px] md:col-span-2">
                <span className="text-muted-foreground">英文 / 原始标题</span>
                <Input value={title} onChange={(e) => setTitle(e.target.value)} required />
              </label>
              <label className="flex flex-col gap-1 text-[12px] md:col-span-2">
                <span className="text-muted-foreground">中文标题（可选）</span>
                <Input value={titleZh} onChange={(e) => setTitleZh(e.target.value)} />
              </label>
              <label className="flex flex-col gap-1 text-[12px] md:col-span-2">
                <span className="text-muted-foreground">作者（英文逗号分隔）</span>
                <Input value={authorsText} onChange={(e) => setAuthorsText(e.target.value)} />
              </label>
              <label className="flex flex-col gap-1 text-[12px]">
                <span className="text-muted-foreground">年份</span>
                <Input
                  type="number"
                  min={1900}
                  max={2100}
                  value={year}
                  onChange={(e) => setYear(e.target.value)}
                />
              </label>
              <label className="flex flex-col gap-1 text-[12px]">
                <span className="text-muted-foreground">会议 / 期刊 (Venue)</span>
                <Input value={venue} onChange={(e) => setVenue(e.target.value)} />
              </label>
              <label className="flex flex-col gap-1 text-[12px]">
                <span className="text-muted-foreground">CCF 分级</span>
                <Input value={ccfRank} onChange={(e) => setCcfRank(e.target.value)} placeholder="CCF-A" />
              </label>
              <label className="flex flex-col gap-1 text-[12px]">
                <span className="text-muted-foreground">DOI</span>
                <Input value={doi} onChange={(e) => setDoi(e.target.value)} />
              </label>
              <label className="flex flex-col gap-1 text-[12px]">
                <span className="text-muted-foreground">arXiv ID</span>
                <Input value={arxivId} onChange={(e) => setArxivId(e.target.value)} />
              </label>
              <label className="flex flex-col gap-1 text-[12px] md:col-span-2">
                <span className="text-muted-foreground">个人简短备注 (quick_note)</span>
                <Input value={quickNote} onChange={(e) => setQuickNote(e.target.value)} />
              </label>
            </div>

            {/* Named resource links (GitHub repo, project page, etc.) */}
            <div className="flex flex-col gap-2 border-t border-border pt-3">
              <div className="flex items-center justify-between">
                <span className="text-[13px] font-medium">关联代码与资源链接</span>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() =>
                    setLinks((prev) => [
                      ...prev,
                      { kind: "official_code", label: "Official GitHub", url: "" },
                    ])
                  }
                >
                  <Plus className="size-3.5" />
                  添加外链
                </Button>
              </div>
              {links.map((lnk, idx) => (
                <div key={idx} className="grid grid-cols-1 gap-2 sm:grid-cols-12">
                  <select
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
                    className="h-8 rounded-md border border-border bg-card px-2 text-[12px] sm:col-span-3"
                  >
                    <option value="official_code">官方代码</option>
                    <option value="third_party_code">第三方实现</option>
                    <option value="project_page">项目主页</option>
                    <option value="dataset">数据集</option>
                    <option value="other">其他</option>
                  </select>
                  <Input
                    value={lnk.label}
                    placeholder="名称"
                    className="sm:col-span-3"
                    onChange={(e) =>
                      setLinks((prev) =>
                        prev.map((item, i) => (i === idx ? { ...item, label: e.target.value } : item)),
                      )
                    }
                  />
                  <Input
                    value={lnk.url}
                    placeholder="https://github.com/..."
                    className="sm:col-span-5"
                    onChange={(e) =>
                      setLinks((prev) =>
                        prev.map((item, i) => (i === idx ? { ...item, url: e.target.value } : item)),
                      )
                    }
                  />
                  <div className="flex items-center justify-end gap-1 sm:col-span-1">
                    {lnk.url && (
                      <a
                        href={lnk.url}
                        target="_blank"
                        rel="noreferrer"
                        className="p-1 text-primary hover:opacity-80"
                        title="打开链接"
                      >
                        <ExternalLink className="size-3.5" />
                      </a>
                    )}
                    <button
                      type="button"
                      className="p-1 text-muted-foreground hover:text-destructive"
                      onClick={() => setLinks((prev) => prev.filter((_, i) => i !== idx))}
                      aria-label="删除链接"
                    >
                      <Trash2 className="size-3.5" />
                    </button>
                  </div>
                </div>
              ))}
            </div>

            <div className="flex items-center justify-between pt-2">
              <span className="text-[12px] text-muted-foreground">{saveMsg ?? ""}</span>
              <Button type="submit" size="sm" disabled={saveMutation.isPending}>
                <Save className="size-3.5" />
                {saveMutation.isPending ? "保存中..." : "保存元数据"}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      {/* AI Structured Summary (DOC-002 / V05) */}
      <SummaryCard docId={doc.id} canGenerate={Boolean(doc.active_revision_id)} />

      {/* Parse Revisions & Document Markdown Notes */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="text-[15px]">解析版本记录 (Parse Revisions)</CardTitle>
          </CardHeader>
          <CardContent className="text-[12px]">
            {!revisionsQuery.data || revisionsQuery.data.items.length === 0 ? (
              <p className="text-muted-foreground">暂无解析版本（后台 L0 解析完成后自动展示）。</p>
            ) : (
              <ul className="flex flex-col gap-2 font-mono">
                {revisionsQuery.data.items.map((rev) => (
                  <li
                    key={rev.id}
                    className="flex items-center justify-between rounded-md border border-border bg-background px-2.5 py-2"
                  >
                    <span>
                      {rev.channel} · {rev.block_count ?? 0} blocks
                    </span>
                    <Badge
                      variant={
                        rev.id === revisionsQuery.data?.active_revision_id ? "success" : "neutral"
                      }
                    >
                      {rev.id === revisionsQuery.data?.active_revision_id ? "active" : rev.status}
                    </Badge>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <CardTitle className="flex items-center gap-2 text-[15px]">
              <FileText className="size-4 text-primary" />
              论文个人 Markdown 笔记 ({(notesQuery.data ?? []).length})
            </CardTitle>
            <Button
              size="sm"
              variant="secondary"
              disabled={createNoteMutation.isPending}
              onClick={() => createNoteMutation.mutate()}
            >
              <Plus className="size-3.5" />
              新建笔记
            </Button>
          </CardHeader>
          <CardContent className="text-[12.5px]">
            {(notesQuery.data ?? []).length === 0 ? (
              <p className="text-muted-foreground">
                暂无个人笔记。点击右上角「新建笔记」，或在 Reader 三栏工作台中边读边记。
              </p>
            ) : (
              <ul className="flex flex-col gap-1.5">
                {(notesQuery.data ?? []).map((n) => (
                  <li
                    key={n.id}
                    className="flex items-center justify-between rounded-md border border-border bg-background px-3 py-2"
                  >
                    <Link
                      to={`/notes/${n.id}`}
                      className="truncate font-medium text-foreground hover:text-primary"
                    >
                      {n.title}
                    </Link>
                    <span className="shrink-0 font-mono text-[11px] text-subtle-foreground">
                      {n.size_bytes} B
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>
    </main>
  );
}
