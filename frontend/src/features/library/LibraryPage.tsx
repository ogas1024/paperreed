import { useMemo, useRef, useState, type DragEvent, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Archive,
  BookOpen,
  Briefcase,
  Clock,
  Copy,
  FileText,
  Folder,
  FolderPlus,
  Inbox,
  LayoutGrid,
  Link2,
  List,
  MessageSquare,
  Plus,
  RotateCcw,
  Search,
  Star,
  Tag,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { Link, useNavigate } from "react-router";
import { useAuthMe } from "@/features/auth/useAuth";
import { ChatWorkspace } from "@/features/chat/ChatWorkspace";
import { ImportFeedbackCard } from "@/features/library/ImportFeedbackCard";
import { apiClient, uploadPdfBatch, type ImportBatchResponse } from "@/shared/api/client";
import type { components } from "@/shared/api/generated/schema";
import { Badge, Button, Card, CardContent, Input } from "@/shared/ui";
import { useWorkspaceStore } from "@/shared/workspace/store";

type CitationFormat = "bibtex" | "citation_key" | "latex_cite" | "gbt7714" | "ieee";
type SearchScope = "all" | "metadata" | "fulltext" | "summary" | "notes" | "annotations" | "sessions";
type NavView =
  | { kind: "all" }
  | { kind: "recent" }
  | { kind: "starred" }
  | { kind: "unclassified" }
  | { kind: "archived" }
  | { kind: "trash" }
  | { kind: "folder"; folderId: string }
  | { kind: "tag"; tagId: string };

function parseBadgeVariant(status: string): "success" | "warning" | "destructive" | "neutral" {
  if (status === "ready") return "success";
  if (status === "pending" || status === "running" || status === "degraded") return "warning";
  if (status === "failed") return "destructive";
  return "neutral";
}

export function LibraryPage() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { data: auth } = useAuthMe(true);
  const openTab = useWorkspaceStore((s) => s.openTab);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [nav, setNav] = useState<NavView>({ kind: "all" });
  const [viewLayout, setViewLayout] = useState<"detailed" | "compact">("detailed");
  const [searchInput, setSearchInput] = useState("");
  const [activeQuery, setActiveQuery] = useState("");
  const [searchScope, setSearchScope] = useState<SearchScope>("all");
  const [dragging, setDragging] = useState(false);
  const [arxivModalOpen, setArxivModalOpen] = useState(false);
  const [arxivText, setArxivText] = useState("");
  const [lastBatch, setLastBatch] = useState<ImportBatchResponse | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [newFolderName, setNewFolderName] = useState("");
  const [newTagName, setNewTagName] = useState("");
  const [newProjectName, setNewProjectName] = useState("");
  const [agentDrawerOpen, setAgentDrawerOpen] = useState(false);
  const [selectedDocIds, setSelectedDocIds] = useState<string[]>([]);
  const [citationModal, setCitationModal] = useState<{
    open: boolean;
    format: CitationFormat;
    content: string;
  }>({ open: false, format: "bibtex", content: "" });
  const [purgeTarget, setPurgeTarget] = useState<components["schemas"]["DeleteImpactResponse"] | null>(
    null,
  );

  const foldersQuery = useQuery({
    queryKey: ["folders"],
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/folders");
      if (error || !data) return [];
      return data.items;
    },
  });

  const tagsQuery = useQuery({
    queryKey: ["tags"],
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/tags");
      if (error || !data) return [];
      return data.items;
    },
  });

  const projectsQuery = useQuery({
    queryKey: ["projects"],
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/projects");
      if (error || !data) return [];
      return data.items;
    },
  });

  const docsQuery = useQuery({
    queryKey: ["documents", nav, activeQuery, searchScope],
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/documents", {
        params: {
          query: {
            q: activeQuery.trim() || undefined,
            search_scope: searchScope,
            folder_id: nav.kind === "folder" ? nav.folderId : undefined,
            tag_id: nav.kind === "tag" ? nav.tagId : undefined,
            unclassified: nav.kind === "unclassified" ? true : undefined,
            recent: nav.kind === "recent" ? true : undefined,
            is_starred: nav.kind === "starred" ? true : undefined,
            is_archived: nav.kind === "archived",
            trashed: nav.kind === "trash",
            limit: 100,
          },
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

  const createFolderMutation = useMutation({
    mutationFn: async (name: string) => {
      const { data, error } = await apiClient.POST("/api/v1/folders", {
        body: {
          name,
          parent_id: nav.kind === "folder" ? nav.folderId : null,
          sort_order: 0,
        },
      });
      if (error || !data) throw new Error("创建文件夹失败");
      return data;
    },
    onSuccess: () => {
      setNewFolderName("");
      void queryClient.invalidateQueries({ queryKey: ["folders"] });
    },
  });

  const deleteFolderMutation = useMutation({
    mutationFn: async (folderId: string) => {
      await apiClient.DELETE("/api/v1/folders/{folder_id}", {
        params: { path: { folder_id: folderId } },
      });
    },
    onSuccess: () => {
      if (nav.kind === "folder") setNav({ kind: "all" });
      void queryClient.invalidateQueries({ queryKey: ["folders"] });
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
  });

  const createTagMutation = useMutation({
    mutationFn: async (name: string) => {
      const { data, error } = await apiClient.POST("/api/v1/tags", {
        body: { name, color: "slate" },
      });
      if (error || !data) throw new Error("创建标签失败");
      return data;
    },
    onSuccess: () => {
      setNewTagName("");
      void queryClient.invalidateQueries({ queryKey: ["tags"] });
    },
  });

  const createProjectMutation = useMutation({
    mutationFn: async (name: string) => {
      const { data, error } = await apiClient.POST("/api/v1/projects", {
        body: { name, instructions_md: "", doc_ids: selectedDocIds },
      });
      if (error || !data) throw new Error("创建项目失败");
      return data;
    },
    onSuccess: (created) => {
      setNewProjectName("");
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
      void navigate(`/projects/${created.project.id}`);
    },
  });

  const patchDocMutation = useMutation({
    mutationFn: async (vars: {
      docId: string;
      patch: components["schemas"]["MetadataPatchRequest"];
    }) => {
      const { data, error } = await apiClient.PATCH("/api/v1/documents/{doc_id}", {
        params: { path: { doc_id: vars.docId } },
        body: vars.patch,
      });
      if (error || !data) throw new Error("更新文献失败");
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
  });

  const lifecycleMutation = useMutation({
    mutationFn: async (vars: {
      docId: string;
      op: "archive" | "unarchive" | "trash" | "restore";
    }) => {
      const { data, error } = await apiClient.POST("/api/v1/documents/{doc_id}/lifecycle", {
        params: { path: { doc_id: vars.docId } },
        body: { op: vars.op },
      });
      if (error || !data) throw new Error("状态变更失败");
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
      void queryClient.invalidateQueries({ queryKey: ["folders"] });
    },
  });

  const purgeMutation = useMutation({
    mutationFn: async (vars: { docId: string; token: string }) => {
      const { error } = await apiClient.DELETE("/api/v1/documents/{doc_id}", {
        params: { path: { doc_id: vars.docId }, query: { impact_token: vars.token } },
      });
      if (error) throw new Error("彻底删除失败");
    },
    onSuccess: () => {
      setPurgeTarget(null);
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
      void queryClient.invalidateQueries({ queryKey: ["folders"] });
    },
  });

  async function openDeleteImpact(docId: string) {
    const { data, error } = await apiClient.GET("/api/v1/documents/{doc_id}/delete-impact", {
      params: { path: { doc_id: docId } },
    });
    if (!error && data) {
      setPurgeTarget(data);
    }
  }

  async function handleExportCitations(docIds: string[], format: CitationFormat) {
    const { data, error } = await apiClient.POST("/api/v1/citations/export", {
      body: { doc_ids: docIds, format },
    });
    if (!error && data) {
      setCitationModal({ open: true, format, content: data.content });
    }
  }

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

  const childrenByParent = useMemo(() => {
    const listAll = foldersQuery.data ?? [];
    const map = new Map<string | null, typeof listAll>();
    for (const f of listAll) {
      const key = f.parent_id ?? null;
      const list = map.get(key) ?? [];
      list.push(f);
      map.set(key, list);
    }
    return map;
  }, [foldersQuery.data]);

  function renderFolderTree(parentId: string | null, depth: number) {
    const list = childrenByParent.get(parentId) ?? [];
    return list.map((f) => {
      const active = nav.kind === "folder" && nav.folderId === f.id;
      return (
        <div key={f.id}>
          <div
            style={{ paddingLeft: `${8 + depth * 14}px` }}
            className={`group flex items-center justify-between rounded px-2 py-1 text-[12px] ${
              active ? "bg-card font-medium text-primary border border-border" : "hover:bg-muted"
            }`}
          >
            <button
              type="button"
              onClick={() => setNav({ kind: "folder", folderId: f.id })}
              className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
            >
              <Folder className="size-3.5 shrink-0 text-primary" />
              <span className="truncate">{f.name}</span>
              <span className="font-mono text-[10px] text-muted-foreground">{f.document_count}</span>
            </button>
            <button
              type="button"
              onClick={() => deleteFolderMutation.mutate(f.id)}
              className="hidden rounded p-0.5 text-muted-foreground hover:text-destructive group-hover:block"
              title="删除文件夹（仅解除分类，不删文献）"
            >
              <Trash2 className="size-3" />
            </button>
          </div>
          {renderFolderTree(f.id, depth + 1)}
        </div>
      );
    });
  }

  const docs = docsQuery.data ?? [];

  return (
    <div
      className="flex flex-1 overflow-hidden bg-background"
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={handleDrop}
    >
      {/* Left Navigation Sidebar */}
      <aside className="flex w-60 shrink-0 flex-col justify-between overflow-y-auto border-r border-border bg-surface p-3">
        <div className="space-y-4">
          <div className="space-y-0.5">
            {(
              [
                { kind: "all", label: "全部文献", icon: BookOpen },
                { kind: "recent", label: "最近阅读", icon: Clock },
                { kind: "starred", label: "星标收藏", icon: Star },
                { kind: "unclassified", label: "未分类", icon: Inbox },
              ] as const
            ).map((item) => {
              const Icon = item.icon;
              const active = nav.kind === item.kind;
              return (
                <button
                  key={item.kind}
                  type="button"
                  onClick={() => setNav({ kind: item.kind })}
                  className={`flex w-full items-center gap-2 rounded px-2 py-1.5 text-[12px] ${
                    active
                      ? "bg-card font-medium text-primary border border-border"
                      : "text-foreground hover:bg-muted"
                  }`}
                >
                  <Icon className="size-3.5" />
                  {item.label}
                </button>
              );
            })}
          </div>

          {/* Nested Folders */}
          <div>
            <div className="mb-1 flex items-center justify-between px-1 text-[11px] font-medium text-muted-foreground">
              <span>文件夹</span>
              <FolderPlus className="size-3" />
            </div>
            <div className="space-y-0.5">{renderFolderTree(null, 0)}</div>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (newFolderName.trim()) createFolderMutation.mutate(newFolderName.trim());
              }}
              className="mt-1.5 flex items-center gap-1"
            >
              <input
                value={newFolderName}
                onChange={(e) => setNewFolderName(e.target.value)}
                placeholder="新建文件夹..."
                className="h-6 flex-1 rounded border border-border bg-card px-1.5 text-[11px]"
              />
              <button
                type="submit"
                className="rounded border border-border bg-card p-1 hover:bg-muted"
                title="新建文件夹"
              >
                <Plus className="size-3" />
              </button>
            </form>
          </div>

          {/* Free Tags */}
          <div>
            <div className="mb-1 flex items-center justify-between px-1 text-[11px] font-medium text-muted-foreground">
              <span>标签</span>
              <Tag className="size-3" />
            </div>
            <div className="flex flex-wrap gap-1">
              {(tagsQuery.data ?? []).map((t) => {
                const active = nav.kind === "tag" && nav.tagId === t.id;
                return (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => setNav({ kind: "tag", tagId: t.id })}
                    className={`rounded-full px-2 py-0.5 text-[11px] ${
                      active
                        ? "bg-primary text-primary-foreground"
                        : "border border-border bg-card text-foreground hover:bg-muted"
                    }`}
                  >
                    #{t.name}
                  </button>
                );
              })}
            </div>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (newTagName.trim()) createTagMutation.mutate(newTagName.trim());
              }}
              className="mt-1.5 flex items-center gap-1"
            >
              <input
                value={newTagName}
                onChange={(e) => setNewTagName(e.target.value)}
                placeholder="新建标签..."
                className="h-6 flex-1 rounded border border-border bg-card px-1.5 text-[11px]"
              />
              <button
                type="submit"
                className="rounded border border-border bg-card p-1 hover:bg-muted"
                title="新建标签"
              >
                <Plus className="size-3" />
              </button>
            </form>
          </div>

          {/* Research Projects */}
          <div>
            <div className="mb-1 flex items-center justify-between px-1 text-[11px] font-medium text-muted-foreground">
              <span>研究项目</span>
              <Briefcase className="size-3" />
            </div>
            <div className="space-y-0.5">
              {(projectsQuery.data ?? []).map((p) => (
                <Link
                  key={p.id}
                  to={`/projects/${p.id}`}
                  className="flex items-center justify-between rounded px-2 py-1 text-[12px] text-foreground hover:bg-muted"
                >
                  <span className="truncate">{p.name}</span>
                  <span className="font-mono text-[10px] text-muted-foreground">
                    {p.document_count}
                  </span>
                </Link>
              ))}
            </div>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (newProjectName.trim()) createProjectMutation.mutate(newProjectName.trim());
              }}
              className="mt-1.5 flex items-center gap-1"
            >
              <input
                value={newProjectName}
                onChange={(e) => setNewProjectName(e.target.value)}
                placeholder="新建研究项目..."
                className="h-6 flex-1 rounded border border-border bg-card px-1.5 text-[11px]"
              />
              <button
                type="submit"
                className="rounded border border-border bg-card p-1 hover:bg-muted"
                title="新建项目"
              >
                <Plus className="size-3" />
              </button>
            </form>
          </div>
        </div>

        {/* Bottom Lifecycle */}
        <div className="mt-4 space-y-0.5 border-t border-border pt-2">
          <button
            type="button"
            onClick={() => setNav({ kind: "archived" })}
            className={`flex w-full items-center gap-2 rounded px-2 py-1.5 text-[12px] ${
              nav.kind === "archived"
                ? "bg-card font-medium text-primary border border-border"
                : "text-muted-foreground hover:bg-muted hover:text-foreground"
            }`}
          >
            <Archive className="size-3.5" />
            已归档
          </button>
          <button
            type="button"
            onClick={() => setNav({ kind: "trash" })}
            className={`flex w-full items-center gap-2 rounded px-2 py-1.5 text-[12px] ${
              nav.kind === "trash"
                ? "bg-card font-medium text-destructive border border-border"
                : "text-muted-foreground hover:bg-muted hover:text-foreground"
            }`}
          >
            <Trash2 className="size-3.5" />
            回收站
          </button>
        </div>
      </aside>

      {/* Main Library Area */}
      <main className="flex flex-1 flex-col gap-4 overflow-y-auto px-6 py-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="font-serif text-[22px] font-semibold text-foreground">个人文献库</h1>
            <p className="text-[12px] text-muted-foreground">
              支持嵌套文件夹、自由标签、归档/回收站生命周期与 BibTeX / GB/T 7714 / IEEE 导出。
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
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
            {selectedDocIds.length > 0 && (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => void handleExportCitations(selectedDocIds, "bibtex")}
              >
                <Copy className="size-3.5" />
                导出引用 ({selectedDocIds.length})
              </Button>
            )}
            <Button variant="secondary" size="sm" onClick={() => setArxivModalOpen(true)}>
              <Link2 className="size-3.5" />
              粘贴 arXiv
            </Button>
            <Button size="sm" onClick={() => fileInputRef.current?.click()}>
              <Upload className="size-3.5" />
              上传 PDF
            </Button>
            <Button
              variant={agentDrawerOpen ? "primary" : "secondary"}
              size="sm"
              onClick={() => setAgentDrawerOpen((v) => !v)}
            >
              <MessageSquare className="size-3.5" />
              Library Agent
            </Button>
          </div>
        </div>

        {/* Search & View Controls */}
        <div className="flex flex-wrap items-center gap-2">
          <form onSubmit={handleSearchSubmit} className="flex flex-1 items-center gap-1.5">
            <select
              value={searchScope}
              onChange={(e) => setSearchScope(e.target.value as SearchScope)}
              className="h-8 rounded-md border border-border bg-card px-2 text-[12px]"
            >
              <option value="all">全部字段</option>
              <option value="metadata">元数据</option>
              <option value="fulltext">原文全文</option>
              <option value="summary">AI 速览</option>
              <option value="notes">个人笔记</option>
              <option value="annotations">批注</option>
              <option value="sessions">历史会话</option>
            </select>
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute top-2 left-2.5 size-4 text-muted-foreground" />
              <Input
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="按标题、作者、年份、代码链接、速览或笔记检索..."
                className="h-8 pl-8 text-[13px]"
              />
            </div>
            <Button type="submit" variant="secondary" size="sm" className="h-8">
              搜索
            </Button>
          </form>

          <div className="flex items-center rounded-md border border-border bg-card p-0.5">
            <button
              type="button"
              onClick={() => setViewLayout("detailed")}
              className={`rounded p-1 ${viewLayout === "detailed" ? "bg-muted text-foreground" : "text-muted-foreground"}`}
              title="详细列表视图"
            >
              <LayoutGrid className="size-3.5" />
            </button>
            <button
              type="button"
              onClick={() => setViewLayout("compact")}
              className={`rounded p-1 ${viewLayout === "compact" ? "bg-muted text-foreground" : "text-muted-foreground"}`}
              title="紧凑表格视图"
            >
              <List className="size-3.5" />
            </button>
          </div>
        </div>

        {dragging && (
          <div className="rounded-lg border-2 border-dashed border-primary bg-highlight-soft/40 p-6 text-center text-[13px] font-medium text-primary">
            松开鼠标即可批量上传 PDF
          </div>
        )}
        {uploadError && (
          <div className="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-[12px] text-destructive">
            {uploadError}
          </div>
        )}
        {lastBatch && <ImportFeedbackCard batch={lastBatch} onDismiss={() => setLastBatch(null)} />}

        {/* Document List / Table */}
        {docsQuery.isPending ? (
          <p className="text-[13px] text-muted-foreground">正在加载文献...</p>
        ) : docs.length === 0 ? (
          <Card>
            <CardContent className="py-10 text-center text-[13px] text-muted-foreground">
              当前视图暂无文献。
            </CardContent>
          </Card>
        ) : viewLayout === "compact" ? (
          <div className="overflow-x-auto rounded-lg border border-border bg-card">
            <table className="w-full text-left text-[12px]">
              <thead className="border-b border-border bg-surface text-muted-foreground">
                <tr>
                  <th className="px-3 py-2">选</th>
                  <th className="px-3 py-2">标题</th>
                  <th className="px-3 py-2">年份 / 会议</th>
                  <th className="px-3 py-2">状态</th>
                  <th className="px-3 py-2">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {docs.map((doc) => (
                  <tr key={doc.id} className="hover:bg-background">
                    <td className="px-3 py-2">
                      <input
                        type="checkbox"
                        checked={selectedDocIds.includes(doc.id)}
                        onChange={(e) =>
                          setSelectedDocIds((prev) =>
                            e.target.checked ? [...prev, doc.id] : prev.filter((id) => id !== doc.id),
                          )
                        }
                      />
                    </td>
                    <td className="px-3 py-2 font-medium">
                      <Link to={`/papers/${doc.id}`} className="hover:text-primary hover:underline">
                        {doc.title}
                      </Link>
                    </td>
                    <td className="px-3 py-2 text-muted-foreground">
                      {[doc.year, doc.venue].filter(Boolean).join(" · ") || "—"}
                    </td>
                    <td className="px-3 py-2">
                      <Badge variant={parseBadgeVariant(doc.parse_status)}>{doc.parse_status}</Badge>
                    </td>
                    <td className="px-3 py-2">
                      <div className="flex items-center gap-1.5">
                        <Link to={`/reader/${doc.id}`} className="text-primary hover:underline">
                          精读
                        </Link>
                        <button
                          type="button"
                          onClick={() => void handleExportCitations([doc.id], "bibtex")}
                          className="text-muted-foreground hover:text-foreground"
                        >
                          引用
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="space-y-2.5">
            {docs.map((doc) => (
              <Card key={doc.id} className="p-3.5">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex min-w-0 flex-1 items-start gap-2.5">
                    <input
                      type="checkbox"
                      className="mt-1"
                      checked={selectedDocIds.includes(doc.id)}
                      onChange={(e) =>
                        setSelectedDocIds((prev) =>
                          e.target.checked ? [...prev, doc.id] : prev.filter((id) => id !== doc.id),
                        )
                      }
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() =>
                            patchDocMutation.mutate({
                              docId: doc.id,
                              patch: { is_starred: !doc.is_starred },
                            })
                          }
                          className={
                            doc.is_starred ? "text-highlight" : "text-muted-foreground hover:text-highlight"
                          }
                          title="星标收藏"
                        >
                          <Star className="size-3.5" fill={doc.is_starred ? "currentColor" : "none"} />
                        </button>
                        <Link
                          to={`/papers/${doc.id}`}
                          onClick={() =>
                            openTab({
                              tabId: `paper:${doc.id}`,
                              route: `/papers/${doc.id}`,
                              title: doc.title,
                              kind: "paper",
                            })
                          }
                          className="truncate font-serif text-[16px] font-semibold text-foreground hover:text-primary"
                        >
                          {doc.title}
                        </Link>
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-2 text-[12px] text-muted-foreground">
                        {(doc.authors ?? []).length > 0 && (
                          <span>{(doc.authors ?? []).slice(0, 3).join(", ")}</span>
                        )}
                        {doc.year && <span>{doc.year}</span>}
                        {doc.venue && <Badge variant="neutral">{doc.venue}</Badge>}
                        <span className="font-mono text-[11px]">{doc.citation_key}</span>
                        <Badge variant={parseBadgeVariant(doc.parse_status)}>
                          解析: {doc.parse_status}
                        </Badge>
                      </div>
                      {doc.ai_brief_zh && (
                        <p className="mt-1.5 text-[12px] leading-relaxed text-foreground">
                          {doc.ai_brief_zh}
                        </p>
                      )}
                    </div>
                  </div>

                  <div className="flex shrink-0 items-center gap-1.5">
                    <select
                      value={doc.read_status}
                      onChange={(e) =>
                        patchDocMutation.mutate({
                          docId: doc.id,
                          patch: {
                            read_status: e.target.value as "unread" | "to_read" | "reading" | "read",
                          },
                        })
                      }
                      className="h-7 rounded border border-border bg-card px-1.5 text-[11px]"
                    >
                      <option value="unread">未读</option>
                      <option value="to_read">待读</option>
                      <option value="reading">阅读中</option>
                      <option value="read">已读</option>
                    </select>
                    <Link
                      to={`/reader/${doc.id}`}
                      className="inline-flex h-7 items-center gap-1 rounded-md border border-border bg-card px-2 text-[12px] text-primary hover:bg-muted"
                    >
                      <FileText className="size-3.5" />
                      阅读
                    </Link>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-7 px-1.5"
                      title="复制引用"
                      onClick={() => void handleExportCitations([doc.id], "bibtex")}
                    >
                      <Copy className="size-3.5" />
                    </Button>
                    {nav.kind === "trash" ? (
                      <>
                        <Button
                          variant="secondary"
                          size="sm"
                          className="h-7 px-2 text-[11px]"
                          onClick={() =>
                            lifecycleMutation.mutate({ docId: doc.id, op: "restore" })
                          }
                        >
                          <RotateCcw className="size-3" />
                          恢复
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-7 px-2 text-[11px] text-destructive"
                          onClick={() => void openDeleteImpact(doc.id)}
                        >
                          彻底删除
                        </Button>
                      </>
                    ) : (
                      <>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-7 px-1.5"
                          title={doc.is_archived ? "取消归档" : "归档"}
                          onClick={() =>
                            lifecycleMutation.mutate({
                              docId: doc.id,
                              op: doc.is_archived ? "unarchive" : "archive",
                            })
                          }
                        >
                          <Archive className="size-3.5" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-7 px-1.5 text-muted-foreground hover:text-destructive"
                          title="移入回收站"
                          onClick={() =>
                            lifecycleMutation.mutate({ docId: doc.id, op: "trash" })
                          }
                        >
                          <Trash2 className="size-3.5" />
                        </Button>
                      </>
                    )}
                  </div>
                </div>
              </Card>
            ))}
          </div>
        )}
      </main>

      {/* Optional Global Library Agent Drawer */}
      {agentDrawerOpen && (
        <aside className="flex w-[400px] shrink-0 flex-col border-l border-border bg-card">
          <div className="flex h-9 items-center justify-between border-b border-border bg-surface px-3 text-[12px] font-medium">
            <span>全局 Library Agent</span>
            <button type="button" onClick={() => setAgentDrawerOpen(false)}>
              <X className="size-3.5" />
            </button>
          </div>
          <div className="flex-1 overflow-hidden">
            <ChatWorkspace scopeType="library" aiReady={Boolean(auth?.ai_ready)} />
          </div>
        </aside>
      )}

      {/* arXiv Modal */}
      {arxivModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-foreground/20 p-4">
          <Card className="w-full max-w-lg p-4 shadow-popover">
            <h2 className="mb-2 text-[15px] font-semibold">粘贴 arXiv 链接或 ID 批量收集</h2>
            <form onSubmit={handleArxivSubmit} className="space-y-3">
              <textarea
                rows={4}
                value={arxivText}
                onChange={(e) => setArxivText(e.target.value)}
                placeholder="每行一条，例如：2304.01234 或 https://arxiv.org/abs/2304.01234"
                className="w-full rounded-md border border-border bg-background p-2 text-[13px]"
              />
              <div className="flex justify-end gap-2">
                <Button type="button" variant="secondary" size="sm" onClick={() => setArxivModalOpen(false)}>
                  取消
                </Button>
                <Button type="submit" size="sm" disabled={arxivMutation.isPending}>
                  提交收集
                </Button>
              </div>
            </form>
          </Card>
        </div>
      )}

      {/* Citation Export Modal */}
      {citationModal.open && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-foreground/20 p-4">
          <Card className="w-full max-w-xl p-4 shadow-popover">
            <div className="mb-2 flex items-center justify-between">
              <h2 className="text-[15px] font-semibold">导出参考文献引用</h2>
              <button
                type="button"
                onClick={() => setCitationModal((prev) => ({ ...prev, open: false }))}
              >
                <X className="size-4" />
              </button>
            </div>
            <div className="mb-2 flex flex-wrap gap-1">
              {(["bibtex", "citation_key", "latex_cite", "gbt7714", "ieee"] as const).map((fmt) => (
                <Button
                  key={fmt}
                  size="sm"
                  variant={citationModal.format === fmt ? "primary" : "secondary"}
                  className="h-7 text-[11px]"
                  onClick={() =>
                    void handleExportCitations(
                      selectedDocIds.length > 0 ? selectedDocIds : docs.slice(0, 1).map((d) => d.id),
                      fmt,
                    )
                  }
                >
                  {fmt}
                </Button>
              ))}
            </div>
            <pre className="max-h-64 overflow-auto rounded border border-border bg-surface p-3 font-mono text-[12px]">
              {citationModal.content}
            </pre>
            <div className="mt-3 flex justify-end gap-2">
              <Button
                size="sm"
                onClick={() => void navigator.clipboard?.writeText(citationModal.content)}
              >
                <Copy className="size-3.5" />
                复制到剪贴板
              </Button>
            </div>
          </Card>
        </div>
      )}

      {/* Purge Delete Impact Modal */}
      {purgeTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-foreground/20 p-4">
          <Card className="w-full max-w-md p-4 shadow-popover">
            <h2 className="mb-2 text-[15px] font-semibold text-destructive">
              确认彻底删除《{purgeTarget.title}》？
            </h2>
            <p className="mb-2 text-[12px] text-muted-foreground">
              彻底删除不可恢复，将同步清理原件 PDF、索引与以下关联内容：
            </p>
            <ul className="mb-3 space-y-1 rounded bg-surface p-2.5 text-[12px]">
              <li>关联个人笔记：{purgeTarget.note_count} 份</li>
              <li>关联批注：{purgeTarget.annotation_count} 条</li>
              <li>关联单篇会话：{purgeTarget.session_count} 条</li>
              <li>
                所属项目：{purgeTarget.project_count} 个
                {(purgeTarget.project_names ?? []).length > 0 &&
                  `（${(purgeTarget.project_names ?? []).join("、")}）`}
              </li>
            </ul>
            <div className="flex justify-end gap-2">
              <Button variant="secondary" size="sm" onClick={() => setPurgeTarget(null)}>
                取消
              </Button>
              <Button
                variant="destructive"
                size="sm"
                disabled={purgeMutation.isPending}
                onClick={() =>
                  purgeMutation.mutate({
                    docId: purgeTarget.doc_id,
                    token: purgeTarget.impact_token,
                  })
                }
              >
                确认彻底删除
              </Button>
            </div>
          </Card>
        </div>
      )}
    </div>
  );
}
