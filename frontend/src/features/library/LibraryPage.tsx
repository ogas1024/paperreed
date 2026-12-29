import { useRef, useState, type DragEvent, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpen, FileText, Link2, Search, Upload } from "lucide-react";
import { Link } from "react-router";
import { ImportFeedbackCard } from "@/features/library/ImportFeedbackCard";
import { apiClient, uploadPdfBatch, type ImportBatchResponse } from "@/shared/api/client";
import { Badge, Button, Card, CardContent, Input } from "@/shared/ui";
import { useWorkspaceStore } from "@/shared/workspace/store";

function parseBadgeVariant(status: string): "success" | "warning" | "destructive" | "neutral" {
  if (status === "ready") return "success";
  if (status === "pending" || status === "running" || status === "degraded") return "warning";
  if (status === "failed") return "destructive";
  return "neutral";
}

export function LibraryPage() {
  const queryClient = useQueryClient();
  const openTab = useWorkspaceStore((s) => s.openTab);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [searchInput, setSearchInput] = useState("");
  const [activeQuery, setActiveQuery] = useState("");
  const [dragging, setDragging] = useState(false);
  const [arxivModalOpen, setArxivModalOpen] = useState(false);
  const [arxivText, setArxivText] = useState("");
  const [lastBatch, setLastBatch] = useState<ImportBatchResponse | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);

  const docsQuery = useQuery({
    queryKey: ["documents", activeQuery],
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/documents", {
        params: {
          query: activeQuery.trim() ? { q: activeQuery.trim(), limit: 100 } : { limit: 100 },
        },
      });
      if (error || !data) throw new Error("无法加载文献列表");
      return data.items;
    },
  });

  const uploadMutation = useMutation({
    mutationFn: async (files: File[]) => uploadPdfBatch(files, crypto.randomUUID()),
    onSuccess: (batch) => {
      setUploadError(null);
      setLastBatch(batch);
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
      void queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
    onError: (err: Error) => setUploadError(err.message),
  });

  const arxivMutation = useMutation({
    mutationFn: async (refs: string[]) => {
      const { data, error } = await apiClient.POST("/api/v1/imports/arxiv", {
        body: { refs },
      });
      if (error || !data) throw new Error("arXiv 收集提交失败");
      return data;
    },
    onSuccess: (batch) => {
      setArxivModalOpen(false);
      setArxivText("");
      setLastBatch(batch);
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
      void queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
  });

  function handleFiles(fileList: FileList | null) {
    if (!fileList || fileList.length === 0) return;
    uploadMutation.mutate(Array.from(fileList));
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragging(false);
    handleFiles(e.dataTransfer.files);
  }

  function handleSearchSubmit(e: FormEvent) {
    e.preventDefault();
    setActiveQuery(searchInput);
  }

  function handleArxivSubmit(e: FormEvent) {
    e.preventDefault();
    const refs = arxivText
      .split(/[\n,;]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (refs.length === 0) return;
    arxivMutation.mutate(refs);
  }

  return (
    <main
      className="mx-auto flex max-w-6xl flex-col gap-5 px-6 py-6"
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={handleDrop}
    >
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="font-serif text-[22px] font-semibold text-foreground">个人文献库</h1>
          <p className="text-[13px] text-muted-foreground">
            支持多文件拖拽上传与 arXiv 批量收集；PDF 落盘即刻可读，解析在后台异步推进。
          </p>
        </div>

        <div className="flex items-center gap-2">
          <input
            ref={fileInputRef}
            type="file"
            accept=".pdf,application/pdf"
            multiple
            className="hidden"
            onChange={(e) => {
              handleFiles(e.target.files);
              e.target.value = "";
            }}
          />
          <Button
            variant="secondary"
            size="sm"
            onClick={() => setArxivModalOpen((v) => !v)}
          >
            <Link2 className="size-3.5" />
            收集 arXiv
          </Button>
          <Button
            size="sm"
            disabled={uploadMutation.isPending}
            onClick={() => fileInputRef.current?.click()}
          >
            <Upload className="size-3.5" />
            {uploadMutation.isPending ? "上传中..." : "上传 PDF"}
          </Button>
        </div>
      </div>

      {/* Search bar */}
      <form className="flex items-center gap-2" onSubmit={handleSearchSubmit}>
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            placeholder="搜索标题、作者、年份、会议、DOI、arXiv ID、备注或代码链接..."
            className="pl-8"
          />
        </div>
        <Button type="submit" variant="secondary" size="sm">
          检索
        </Button>
        {activeQuery && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => {
              setSearchInput("");
              setActiveQuery("");
            }}
          >
            清除
          </Button>
        )}
      </form>

      {/* Drag & drop overlay cue */}
      {dragging && (
        <div className="rounded-lg border-2 border-dashed border-primary bg-highlight-soft/50 px-6 py-8 text-center text-[14px] font-medium text-primary">
          松开鼠标立即批量上传 PDF（自动 SHA-256 去重，不覆盖已有积累）
        </div>
      )}

      {/* arXiv batch collect panel */}
      {arxivModalOpen && (
        <Card>
          <CardContent className="pt-4">
            <form className="flex flex-col gap-3" onSubmit={handleArxivSubmit}>
              <div className="flex items-center justify-between">
                <span className="text-[13px] font-semibold">粘贴单条或多条 arXiv 链接 / ID</span>
                <span className="font-mono text-[11px] text-muted-foreground">
                  每行一条，如 2303.08774 或 https://arxiv.org/abs/2303.08774
                </span>
              </div>
              <textarea
                rows={3}
                value={arxivText}
                onChange={(e) => setArxivText(e.target.value)}
                placeholder={"https://arxiv.org/abs/2303.08774\n2401.12345"}
                className="w-full rounded-md border border-border bg-background p-2.5 font-mono text-[12px] focus:border-primary focus:outline-none"
              />
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => setArxivModalOpen(false)}
                >
                  取消
                </Button>
                <Button type="submit" size="sm" disabled={arxivMutation.isPending}>
                  {arxivMutation.isPending ? "提交中..." : "加入后台收集"}
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
      )}

      {uploadError && (
        <p className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-[13px] text-destructive">
          {uploadError}
        </p>
      )}

      {/* Document List */}
      {docsQuery.isPending ? (
        <p className="py-10 text-center text-[13px] text-muted-foreground">正在加载文献...</p>
      ) : !docsQuery.data || docsQuery.data.length === 0 ? (
        <Card>
          <CardContent className="flex flex-col items-center gap-3 py-14 text-center">
            <FileText className="size-8 text-muted-foreground" strokeWidth={1.5} />
            <p className="text-[14px] font-medium text-foreground">
              {activeQuery ? "未找到匹配的文献" : "文献库为空"}
            </p>
            <p className="text-[13px] text-muted-foreground">
              拖入本地 PDF 或点击上方「上传 PDF / 收集 arXiv」即可开始。
            </p>
          </CardContent>
        </Card>
      ) : (
        <div className="flex flex-col gap-2.5">
          {docsQuery.data.map((doc) => (
            <Card key={doc.id} className="transition-colors hover:border-border-strong">
              <CardContent className="flex items-start justify-between gap-4 py-3.5">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <Link
                      to={`/papers/${doc.id}`}
                      onClick={() =>
                        openTab({
                          tabId: `paper-${doc.id}`,
                          route: `/papers/${doc.id}`,
                          title: doc.title,
                        })
                      }
                      className="font-serif text-[16px] font-semibold text-foreground hover:text-primary"
                    >
                      {doc.title}
                    </Link>
                    {doc.year && (
                      <Badge variant="neutral" className="font-mono text-[11px]">
                        {doc.year}
                      </Badge>
                    )}
                    {doc.venue && (
                      <Badge variant="neutral" className="text-[11px]">
                        {doc.venue}
                      </Badge>
                    )}
                  </div>
                  {doc.title_zh && (
                    <p className="mt-0.5 text-[13px] text-muted-foreground">{doc.title_zh}</p>
                  )}
                  <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-muted-foreground">
                    <span>
                      {(doc.authors ?? []).length > 0 ? (doc.authors ?? []).join(", ") : "未知作者"}
                    </span>
                    <span className="font-mono">@{doc.citation_key}</span>
                    {doc.page_count && <span className="font-mono">{doc.page_count} 页</span>}
                    {(doc.links ?? []).length > 0 && (
                      <span className="text-primary">{(doc.links ?? []).length} 个外链</span>
                    )}
                  </div>
                  {doc.ai_brief_zh && (
                    <p className="mt-1.5 rounded-sm bg-surface px-2.5 py-1.5 text-[12.5px] leading-relaxed text-foreground/90">
                      {doc.ai_brief_zh}
                    </p>
                  )}
                  {doc.quick_note && (
                    <p className="mt-1.5 text-[12px] text-foreground/85">{doc.quick_note}</p>
                  )}
                </div>

                <div className="flex shrink-0 flex-col items-end gap-2">
                  <div className="flex items-center gap-1.5">
                    <Badge
                      variant={doc.file_status === "file_saved" ? "success" : "warning"}
                      className="font-mono text-[11px]"
                    >
                      file:{doc.file_status}
                    </Badge>
                    <Badge
                      variant={parseBadgeVariant(doc.parse_status)}
                      className="font-mono text-[11px]"
                    >
                      parse:{doc.parse_status}
                    </Badge>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <Link to={`/papers/${doc.id}`}>
                      <Button variant="secondary" size="sm">
                        详情
                      </Button>
                    </Link>
                    {doc.pdf_url && (
                      <Link
                        to={`/reader/${doc.id}`}
                        onClick={() =>
                          openTab({
                            tabId: `reader-${doc.id}`,
                            route: `/reader/${doc.id}`,
                            title: `阅读 · ${doc.title}`,
                          })
                        }
                      >
                        <Button size="sm">
                          <BookOpen className="size-3.5" />
                          阅读 PDF
                        </Button>
                      </Link>
                    )}
                  </div>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      {lastBatch && (
        <ImportFeedbackCard batch={lastBatch} onDismiss={() => setLastBatch(null)} />
      )}
    </main>
  );
}
