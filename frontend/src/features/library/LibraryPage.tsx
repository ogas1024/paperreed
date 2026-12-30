import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type DragEvent,
  type FormEvent,
  type MouseEvent as ReactMouseEvent,
} from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Archive,
  ArchiveRestore,
  ArrowUpToLine,
  BookOpen,
  Briefcase,
  Check,
  ChevronDown,
  ChevronRight,
  Clock,
  Copy,
  FileText,
  Folder,
  FolderOpen,
  FolderPlus,
  Inbox,
  LayoutGrid,
  Link2,
  List,
  Maximize2,
  MessageSquare,
  PanelRightOpen,
  Pencil,
  Plus,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Star,
  Tag,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { Link, useNavigate } from "react-router";
import { useAuthMe } from "@/features/auth/useAuth";
import { ChatWorkspace } from "@/features/chat/ChatWorkspace";
import { PaperInspectorPanel } from "@/features/details/PaperInspectorPanel";
import { ImportFeedbackCard } from "@/features/library/ImportFeedbackCard";
import { apiClient, uploadPdfBatch, type ImportBatchResponse } from "@/shared/api/client";
import type { components } from "@/shared/api/generated/schema";
import { cn } from "@/shared/lib/utils";
import { Badge, Button, Card, Input, Select } from "@/shared/ui";

type CitationFormat = "bibtex" | "citation_key" | "latex_cite" | "gbt7714" | "ieee";
type SearchScope = "all" | "metadata" | "fulltext" | "summary" | "notes" | "annotations" | "sessions";
type CreatingSection = "folder" | "tag" | "project" | null;
type ReadStatus = "unread" | "to_read" | "reading" | "read";
type SortOrder = "default" | "year_desc" | "year_asc" | "title_asc" | "created_desc";
type AttrFilterKey = "starred" | "has_code" | "has_links" | "missing_pdf" | "has_note" | "from_arxiv";

const ATTR_FILTER_META: Record<AttrFilterKey, string> = {
  starred: "仅星标",
  has_code: "含开源代码",
  has_links: "含外部链接",
  missing_pdf: "待补传 PDF",
  has_note: "有备注",
  from_arxiv: "来自 arXiv",
};
type ContextMenuState =
  | { kind: "doc"; x: number; y: number; doc: components["schemas"]["DocumentDTO"] }
  | { kind: "folder"; x: number; y: number; folder: components["schemas"]["FolderDTO"] }
  | { kind: "tag"; x: number; y: number; tag: components["schemas"]["TagDTO"] }
  | null;
type NavView =
  | { kind: "all" }
  | { kind: "recent" }
  | { kind: "starred" }
  | { kind: "unclassified" }
  | { kind: "archived" }
  | { kind: "trash" }
  | { kind: "folder"; folderId: string }
  | { kind: "tag"; tagId: string };

const READ_STATUS_META: Record<ReadStatus, { label: string; dotClass: string }> = {
  unread: { label: "未读", dotClass: "bg-border-strong" },
  to_read: { label: "待读", dotClass: "bg-warning/75" },
  reading: { label: "在读", dotClass: "bg-highlight" },
  read: { label: "已读", dotClass: "bg-success" },
};

const PARSE_STATUS_LABELS: Record<string, string> = {
  pending: "待解析",
  running: "解析中",
  degraded: "部分解析",
  failed: "解析失败",
};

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
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [nav, setNav] = useState<NavView>({ kind: "all" });
  const [viewLayout, setViewLayout] = useState<"detailed" | "compact">("detailed");
  const [searchInput, setSearchInput] = useState("");
  const [activeQuery, setActiveQuery] = useState("");
  const [searchScope, setSearchScope] = useState<SearchScope>("all");
  const [filterPopoverOpen, setFilterPopoverOpen] = useState(false);
  const [statusFilters, setStatusFilters] = useState<ReadStatus[]>([]);
  const [yearFrom, setYearFrom] = useState("");
  const [yearTo, setYearTo] = useState("");
  const [venueFilters, setVenueFilters] = useState<string[]>([]);
  const [rankFilters, setRankFilters] = useState<string[]>([]);
  const [tagFilters, setTagFilters] = useState<string[]>([]);
  const [attrFilters, setAttrFilters] = useState<AttrFilterKey[]>([]);
  const [sortOrder, setSortOrder] = useState<SortOrder>("default");
  const [dragging, setDragging] = useState(false);
  const [arxivModalOpen, setArxivModalOpen] = useState(false);
  const [arxivText, setArxivText] = useState("");
  const [lastBatch, setLastBatch] = useState<ImportBatchResponse | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);

  const [creatingSection, setCreatingSection] = useState<CreatingSection>(null);
  const [creatingFolderParentId, setCreatingFolderParentId] = useState<string | null>(null);
  const [newFolderName, setNewFolderName] = useState("");
  const [newTagName, setNewTagName] = useState("");
  const [newProjectName, setNewProjectName] = useState("");
  const [collapsedFolderIds, setCollapsedFolderIds] = useState<Record<string, boolean>>({});
  const [draggingFolderId, setDraggingFolderId] = useState<string | null>(null);
  const [dropTargetFolderId, setDropTargetFolderId] = useState<string | "__root__" | null>(null);
  const [renamingFolderId, setRenamingFolderId] = useState<string | null>(null);
  const [renameFolderName, setRenameFolderName] = useState("");
  const [contextMenu, setContextMenu] = useState<ContextMenuState>(null);
  const [statusMenuDocId, setStatusMenuDocId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const [agentDrawerOpen, setAgentDrawerOpen] = useState(false);
  const [inspectedDocId, setInspectedDocId] = useState<string | null>(null);
  const [sidebarWidth, setSidebarWidth] = useState(232);
  const [rightPaneWidth, setRightPaneWidth] = useState(460);
  const [resizingEdge, setResizingEdge] = useState<"left" | "right" | null>(null);
  const leftAsideRef = useRef<HTMLElement | null>(null);
  const rightAsideRef = useRef<HTMLElement | null>(null);
  const contextMenuRef = useRef<HTMLDivElement | null>(null);
  const [selectedDocIds, setSelectedDocIds] = useState<string[]>([]);
  const [copiedCitation, setCopiedCitation] = useState(false);
  const [citationModal, setCitationModal] = useState<{
    open: boolean;
    docIds: string[];
    format: CitationFormat;
    content: string;
  }>({ open: false, docIds: [], format: "bibtex", content: "" });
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
    mutationFn: async (vars: { name: string; parentId: string | null }) => {
      const { data, error } = await apiClient.POST("/api/v1/folders", {
        body: {
          name: vars.name,
          parent_id: vars.parentId,
          sort_order: 0,
        },
      });
      if (error || !data) throw new Error("创建文件夹失败");
      return data;
    },
    onSuccess: (created) => {
      setActionError(null);
      setNewFolderName("");
      setCreatingSection(null);
      setCreatingFolderParentId(null);
      if (created.parent_id) {
        setCollapsedFolderIds((prev) => ({ ...prev, [created.parent_id!]: false }));
      }
      void queryClient.invalidateQueries({ queryKey: ["folders"] });
    },
    onError: (err: Error) => setActionError(err.message),
  });

  const renameFolderMutation = useMutation({
    mutationFn: async (vars: { folderId: string; name: string }) => {
      const { data, error } = await apiClient.PATCH("/api/v1/folders/{folder_id}", {
        params: { path: { folder_id: vars.folderId } },
        body: { name: vars.name },
      });
      if (error || !data) throw new Error("重命名文件夹失败");
      return data;
    },
    onSuccess: () => {
      setActionError(null);
      setRenamingFolderId(null);
      setRenameFolderName("");
      void queryClient.invalidateQueries({ queryKey: ["folders"] });
    },
    onError: (err: Error) => setActionError(err.message),
  });

  const moveFolderMutation = useMutation({
    mutationFn: async (vars: { folderId: string; parentId: string | null }) => {
      const { data, error } = await apiClient.POST("/api/v1/folders/{folder_id}/move", {
        params: { path: { folder_id: vars.folderId } },
        body: { parent_id: vars.parentId },
      });
      if (error || !data) throw new Error("移动文件夹失败");
      return data;
    },
    onSuccess: (_data, vars) => {
      setActionError(null);
      if (vars.parentId) {
        setCollapsedFolderIds((prev) => ({ ...prev, [vars.parentId!]: false }));
      }
      void queryClient.invalidateQueries({ queryKey: ["folders"] });
    },
    onError: (err: Error) => setActionError(err.message),
  });

  const deleteFolderMutation = useMutation({
    mutationFn: async (folderId: string) => {
      const { error } = await apiClient.DELETE("/api/v1/folders/{folder_id}", {
        params: { path: { folder_id: folderId } },
      });
      if (error) throw new Error("删除文件夹失败");
      return folderId;
    },
    onSuccess: (deletedId) => {
      setActionError(null);
      if (nav.kind === "folder" && nav.folderId === deletedId) {
        setNav({ kind: "all" });
      }
      void queryClient.invalidateQueries({ queryKey: ["folders"] });
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
    onError: (err: Error) => setActionError(err.message),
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
      setActionError(null);
      setNewTagName("");
      setCreatingSection(null);
      void queryClient.invalidateQueries({ queryKey: ["tags"] });
    },
    onError: (err: Error) => setActionError(err.message),
  });

  const deleteTagMutation = useMutation({
    mutationFn: async (tagId: string) => {
      const { error } = await apiClient.DELETE("/api/v1/tags/{tag_id}", {
        params: { path: { tag_id: tagId } },
      });
      if (error) throw new Error("删除标签失败");
      return tagId;
    },
    onSuccess: (deletedId) => {
      setActionError(null);
      if (nav.kind === "tag" && nav.tagId === deletedId) {
        setNav({ kind: "all" });
      }
      void queryClient.invalidateQueries({ queryKey: ["tags"] });
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
    onError: (err: Error) => setActionError(err.message),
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
      setActionError(null);
      setNewProjectName("");
      setCreatingSection(null);
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
      void navigate(`/projects/${created.project.id}`);
    },
    onError: (err: Error) => setActionError(err.message),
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
      setActionError(null);
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
    onError: (err: Error) => setActionError(err.message),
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
    onSuccess: (_data, vars) => {
      setActionError(null);
      setSelectedDocIds((prev) => prev.filter((id) => id !== vars.docId));
      if (inspectedDocId === vars.docId) {
        setInspectedDocId(null);
      }
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
      void queryClient.invalidateQueries({ queryKey: ["folders"] });
    },
    onError: (err: Error) => setActionError(err.message),
  });

  const purgeMutation = useMutation({
    mutationFn: async (vars: { docId: string; token: string }) => {
      const { error } = await apiClient.DELETE("/api/v1/documents/{doc_id}", {
        params: { path: { doc_id: vars.docId }, query: { impact_token: vars.token } },
      });
      if (error) throw new Error("彻底删除失败");
      return vars.docId;
    },
    onSuccess: (deletedDocId) => {
      setPurgeTarget(null);
      setSelectedDocIds((prev) => prev.filter((id) => id !== deletedDocId));
      if (inspectedDocId === deletedDocId) {
        setInspectedDocId(null);
      }
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
      void queryClient.invalidateQueries({ queryKey: ["folders"] });
    },
    onError: (err: Error) => setActionError(err.message),
  });

  async function handleBatchLifecycle(op: "archive" | "unarchive" | "trash" | "restore") {
    const ids = visibleSelectedDocIds;
    if (ids.length === 0) return;
    try {
      await Promise.all(
        ids.map(async (docId) => {
          const { error } = await apiClient.POST("/api/v1/documents/{doc_id}/lifecycle", {
            params: { path: { doc_id: docId } },
            body: { op },
          });
          if (error) throw new Error("批量操作失败");
        }),
      );
      setActionError(null);
      setSelectedDocIds((prev) => prev.filter((id) => !ids.includes(id)));
      if (inspectedDocId && ids.includes(inspectedDocId)) {
        setInspectedDocId(null);
      }
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
      void queryClient.invalidateQueries({ queryKey: ["folders"] });
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "批量操作失败");
    }
  }

  async function openDeleteImpact(docId: string) {
    const { data, error } = await apiClient.GET("/api/v1/documents/{doc_id}/delete-impact", {
      params: { path: { doc_id: docId } },
    });
    if (!error && data) {
      setPurgeTarget(data);
    }
  }

  async function handleExportCitations(docIds: string[], format: CitationFormat) {
    if (docIds.length === 0) return;
    const { data, error } = await apiClient.POST("/api/v1/citations/export", {
      body: { doc_ids: docIds, format },
    });
    if (error || !data) {
      setActionError("导出引用失败，请稍后重试");
      return;
    }
    setActionError(null);
    setCopiedCitation(false);
    setCitationModal({ open: true, docIds, format, content: data.content });
  }

  function handleFiles(fileList: FileList | null) {
    if (!fileList || fileList.length === 0) return;
    uploadMutation.mutate(Array.from(fileList));
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    if (draggingFolderId || !e.dataTransfer.types.includes("Files")) return;
    e.preventDefault();
    setDragging(false);
    handleFiles(e.dataTransfer.files);
  }

  function handleSearchSubmit(e: FormEvent) {
    e.preventDefault();
    setActiveQuery(searchInput);
  }

  function handleClearSearch() {
    setSearchInput("");
    setActiveQuery("");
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

  const currentViewTitle = useMemo(() => {
    switch (nav.kind) {
      case "all":
        return "全部文献";
      case "recent":
        return "最近阅读";
      case "starred":
        return "星标收藏";
      case "unclassified":
        return "未分类";
      case "archived":
        return "已归档";
      case "trash":
        return "回收站";
      case "folder":
        return (foldersQuery.data ?? []).find((f) => f.id === nav.folderId)?.name ?? "文件夹";
      case "tag": {
        const tag = (tagsQuery.data ?? []).find((t) => t.id === nav.tagId);
        return tag ? `# ${tag.name}` : "标签";
      }
    }
  }, [nav, foldersQuery.data, tagsQuery.data]);

  function toggleDocSelection(docId: string, checked: boolean) {
    setSelectedDocIds((prev) =>
      checked ? (prev.includes(docId) ? prev : [...prev, docId]) : prev.filter((id) => id !== docId),
    );
  }

  const folderById = useMemo(() => {
    const map = new Map<string, components["schemas"]["FolderDTO"]>();
    for (const f of foldersQuery.data ?? []) {
      map.set(f.id, f);
    }
    return map;
  }, [foldersQuery.data]);

  const isFolderDescendant = useCallback(
    (candidateId: string, ancestorId: string): boolean => {
      let cur = folderById.get(candidateId);
      let guard = 0;
      while (cur && cur.parent_id && guard < 32) {
        if (cur.parent_id === ancestorId) return true;
        cur = folderById.get(cur.parent_id);
        guard += 1;
      }
      return false;
    },
    [folderById],
  );

  useEffect(() => {
    if (!contextMenu) return;
    const onPointerDown = (e: MouseEvent) => {
      if (contextMenuRef.current && !contextMenuRef.current.contains(e.target as Node)) {
        setContextMenu(null);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setContextMenu(null);
    };
    const onClose = () => setContextMenu(null);
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("resize", onClose);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", onClose);
    };
  }, [contextMenu]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setActiveQuery(searchInput);
    }, 220);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  useEffect(() => {
    setSelectedDocIds([]);
    setStatusMenuDocId(null);
    setFilterPopoverOpen(false);
    if (nav.kind === "starred") {
      setAttrFilters((prev) => prev.filter((k) => k !== "starred"));
    }
  }, [nav]);

  useEffect(() => {
    if (!filterPopoverOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as HTMLElement | null;
      if (!target?.closest("[data-filter-popover]")) {
        setFilterPopoverOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setFilterPopoverOpen(false);
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [filterPopoverOpen]);

  useEffect(() => {
    if (!statusMenuDocId) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as HTMLElement | null;
      if (!target?.closest("[data-status-menu]")) {
        setStatusMenuDocId(null);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setStatusMenuDocId(null);
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [statusMenuDocId]);

  function openContextMenu(
    e: ReactMouseEvent,
    payload:
      | { kind: "doc"; doc: components["schemas"]["DocumentDTO"] }
      | { kind: "folder"; folder: components["schemas"]["FolderDTO"] }
      | { kind: "tag"; tag: components["schemas"]["TagDTO"] },
  ) {
    e.preventDefault();
    e.stopPropagation();
    const menuWidth = 200;
    const menuHeight = payload.kind === "doc" ? 280 : payload.kind === "folder" ? 180 : 64;
    const x = Math.min(e.clientX, window.innerWidth - menuWidth - 8);
    const y = Math.min(e.clientY, window.innerHeight - menuHeight - 8);
    if (payload.kind === "doc") {
      setContextMenu({ kind: "doc", x: Math.max(8, x), y: Math.max(8, y), doc: payload.doc });
    } else if (payload.kind === "folder") {
      setContextMenu({ kind: "folder", x: Math.max(8, x), y: Math.max(8, y), folder: payload.folder });
    } else {
      setContextMenu({ kind: "tag", x: Math.max(8, x), y: Math.max(8, y), tag: payload.tag });
    }
  }

  function renderFolderTree(parentId: string | null, depth: number) {
    const list = childrenByParent.get(parentId) ?? [];
    return list.map((f) => {
      const children = childrenByParent.get(f.id) ?? [];
      const hasChildren = children.length > 0;
      const isCollapsed = Boolean(collapsedFolderIds[f.id]);
      const active = nav.kind === "folder" && nav.folderId === f.id;
      const isDragging = draggingFolderId === f.id;
      const isDropTarget = dropTargetFolderId === f.id;
      const isRenaming = renamingFolderId === f.id;
      const isCreatingChild = creatingSection === "folder" && creatingFolderParentId === f.id;

      return (
        <div key={f.id}>
          {isRenaming ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (renameFolderName.trim()) {
                  renameFolderMutation.mutate({ folderId: f.id, name: renameFolderName.trim() });
                } else {
                  setRenamingFolderId(null);
                }
              }}
              className="my-0.5 px-1"
            >
              <Input
                autoFocus
                value={renameFolderName}
                onChange={(e) => setRenameFolderName(e.target.value)}
                onBlur={() => setRenamingFolderId(null)}
                onKeyDown={(e) => {
                  if (e.key === "Escape") {
                    setRenamingFolderId(null);
                    setRenameFolderName("");
                  }
                }}
                className="h-7 text-[12px]"
              />
            </form>
          ) : (
            <div
              draggable
              onDragStart={(e) => {
                e.stopPropagation();
                setDraggingFolderId(f.id);
                e.dataTransfer.effectAllowed = "move";
                e.dataTransfer.setData("application/x-paperreed-folder", f.id);
              }}
              onDragEnd={() => {
                setDraggingFolderId(null);
                setDropTargetFolderId(null);
              }}
              onDragOver={(e) => {
                if (!draggingFolderId || draggingFolderId === f.id) return;
                if (isFolderDescendant(f.id, draggingFolderId)) return;
                e.preventDefault();
                e.stopPropagation();
                e.dataTransfer.dropEffect = "move";
                if (dropTargetFolderId !== f.id) setDropTargetFolderId(f.id);
              }}
              onDragLeave={(e) => {
                if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
                  setDropTargetFolderId((cur) => (cur === f.id ? null : cur));
                }
              }}
              onDrop={(e) => {
                e.preventDefault();
                e.stopPropagation();
                const sourceId =
                  draggingFolderId || e.dataTransfer.getData("application/x-paperreed-folder");
                setDraggingFolderId(null);
                setDropTargetFolderId(null);
                if (!sourceId || sourceId === f.id || isFolderDescendant(f.id, sourceId)) return;
                if (folderById.get(sourceId)?.parent_id === f.id) return;
                moveFolderMutation.mutate({ folderId: sourceId, parentId: f.id });
              }}
              onContextMenu={(e) => openContextMenu(e, { kind: "folder", folder: f })}
              className={cn(
                "group flex h-7 items-center justify-between rounded-md px-1.5 text-[13px] transition-colors duration-150",
                active
                  ? "bg-muted font-medium text-foreground"
                  : "text-muted-foreground hover:bg-muted/70 hover:text-foreground",
                isDragging && "opacity-45",
                isDropTarget && "bg-highlight-soft/80 text-foreground ring-1 ring-highlight",
              )}
            >
              <div className="flex min-w-0 flex-1 items-center gap-1">
                {hasChildren ? (
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setCollapsedFolderIds((prev) => ({ ...prev, [f.id]: !prev[f.id] }));
                    }}
                    className="flex size-4 shrink-0 cursor-pointer items-center justify-center rounded text-subtle-foreground hover:bg-muted hover:text-foreground"
                    aria-label={isCollapsed ? "展开子文件夹" : "折叠子文件夹"}
                  >
                    {isCollapsed ? (
                      <ChevronRight className="size-3" strokeWidth={1.75} />
                    ) : (
                      <ChevronDown className="size-3" strokeWidth={1.75} />
                    )}
                  </button>
                ) : (
                  <span className="size-4 shrink-0" aria-hidden="true" />
                )}
                <button
                  type="button"
                  onClick={() => setNav({ kind: "folder", folderId: f.id })}
                  className="flex min-w-0 flex-1 cursor-pointer items-center gap-1.5 text-left"
                >
                  {hasChildren && !isCollapsed ? (
                    <FolderOpen className="size-3.5 shrink-0 opacity-80" strokeWidth={1.75} />
                  ) : (
                    <Folder className="size-3.5 shrink-0 opacity-75" strokeWidth={1.75} />
                  )}
                  <span className="truncate">{f.name}</span>
                </button>
              </div>
              <div className="flex shrink-0 items-center gap-1 pl-1">
                <span className="tabular-nums text-[11px] text-subtle-foreground group-hover:hidden">
                  {f.document_count}
                </span>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    deleteFolderMutation.mutate(f.id);
                  }}
                  className="hidden cursor-pointer rounded p-0.5 text-subtle-foreground hover:text-destructive group-hover:inline-flex"
                  title="删除文件夹"
                  aria-label={`删除文件夹 ${f.name}`}
                >
                  <Trash2 className="size-3" strokeWidth={1.75} />
                </button>
              </div>
            </div>
          )}

          {(hasChildren && !isCollapsed) || isCreatingChild ? (
            <div className="mt-0.5 ml-3 space-y-0.5 border-l border-border pl-1.5">
              {isCreatingChild && (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (newFolderName.trim()) {
                      createFolderMutation.mutate({
                        name: newFolderName.trim(),
                        parentId: f.id,
                      });
                    }
                  }}
                  className="py-0.5 pr-1"
                >
                  <Input
                    autoFocus
                    value={newFolderName}
                    onChange={(e) => setNewFolderName(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Escape") {
                        setCreatingSection(null);
                        setCreatingFolderParentId(null);
                        setNewFolderName("");
                      }
                    }}
                    placeholder="子文件夹名称，回车创建"
                    className="h-7 text-[12px]"
                  />
                </form>
              )}
              {!isCollapsed && renderFolderTree(f.id, depth + 1)}
            </div>
          ) : null}
        </div>
      );
    });
  }

  const startResize = useCallback(
    (edge: "left" | "right", e: ReactMouseEvent) => {
      e.preventDefault();
      const startX = e.clientX;
      const startWidth = edge === "left" ? sidebarWidth : rightPaneWidth;
      const targetEl = edge === "left" ? leftAsideRef.current : rightAsideRef.current;
      let latestWidth = startWidth;
      let rafId: number | null = null;

      setResizingEdge(edge);
      document.body.style.cursor = "col-resize";
      document.body.style.userSelect = "none";

      const onMove = (ev: MouseEvent) => {
        const delta = ev.clientX - startX;
        latestWidth =
          edge === "left"
            ? Math.min(340, Math.max(180, startWidth + delta))
            : Math.min(820, Math.max(340, startWidth - delta));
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
        if (edge === "left") {
          setSidebarWidth(latestWidth);
        } else {
          setRightPaneWidth(latestWidth);
        }
        setResizingEdge(null);
        document.body.style.cursor = "";
        document.body.style.userSelect = "";
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
      };

      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    },
    [sidebarWidth, rightPaneWidth],
  );

  const rawDocs = useMemo(() => docsQuery.data ?? [], [docsQuery.data]);

  const yearBounds = useMemo(() => {
    let min = Infinity;
    let max = -Infinity;
    for (const d of rawDocs) {
      if (typeof d.year === "number") {
        if (d.year < min) min = d.year;
        if (d.year > max) max = d.year;
      }
    }
    const fallbackMax = new Date().getFullYear();
    const resolvedMax = Number.isFinite(max) ? max : fallbackMax;
    const resolvedMin = Number.isFinite(min) ? Math.min(min, resolvedMax - 5) : resolvedMax - 5;
    return {
      min: resolvedMin,
      max: resolvedMax,
      hasYears: Number.isFinite(min) && Number.isFinite(max),
    };
  }, [rawDocs]);

  const availableVenues = useMemo(() => {
    const set = new Set<string>();
    for (const d of rawDocs) {
      const v = d.venue?.trim();
      if (v) set.add(v);
    }
    return Array.from(set).sort((a, b) => a.localeCompare(b));
  }, [rawDocs]);

  const availableRanks = useMemo(() => {
    const set = new Set<string>();
    for (const d of rawDocs) {
      const r = d.ccf_rank?.trim();
      if (r) set.add(r);
    }
    return Array.from(set).sort((a, b) => a.localeCompare(b));
  }, [rawDocs]);

  const parsedYearFrom = /^\d{4}$/.test(yearFrom.trim()) ? Number(yearFrom.trim()) : null;
  const parsedYearTo = /^\d{4}$/.test(yearTo.trim()) ? Number(yearTo.trim()) : null;
  const hasYearFilter = parsedYearFrom !== null || parsedYearTo !== null;

  const docs = useMemo(() => {
    const filtered = rawDocs.filter((d) => {
      if (statusFilters.length > 0 && !statusFilters.includes(d.read_status as ReadStatus)) {
        return false;
      }
      if (parsedYearFrom !== null && (d.year == null || d.year < parsedYearFrom)) {
        return false;
      }
      if (parsedYearTo !== null && (d.year == null || d.year > parsedYearTo)) {
        return false;
      }
      if (venueFilters.length > 0 && (!d.venue || !venueFilters.includes(d.venue.trim()))) {
        return false;
      }
      if (rankFilters.length > 0 && (!d.ccf_rank || !rankFilters.includes(d.ccf_rank.trim()))) {
        return false;
      }
      if (tagFilters.length > 0) {
        const docTags = new Set(d.tag_ids ?? []);
        if (!tagFilters.every((tid) => docTags.has(tid))) return false;
      }
      for (const attr of attrFilters) {
        if (attr === "starred" && !d.is_starred) return false;
        if (
          attr === "has_code" &&
          !(d.links ?? []).some(
            (l) => l.kind === "official_code" || l.kind === "third_party_code",
          )
        ) {
          return false;
        }
        if (attr === "has_links" && (d.links ?? []).length === 0) return false;
        if (attr === "missing_pdf" && Boolean(d.pdf_url)) return false;
        if (attr === "has_note" && !d.quick_note?.trim()) return false;
        if (attr === "from_arxiv" && d.source_type !== "arxiv") return false;
      }
      return true;
    });

    const items = [...filtered];
    if (sortOrder === "year_desc") {
      items.sort((a, b) => (b.year ?? -1) - (a.year ?? -1) || a.title.localeCompare(b.title));
    } else if (sortOrder === "year_asc") {
      items.sort((a, b) => (a.year ?? 9999) - (b.year ?? 9999) || a.title.localeCompare(b.title));
    } else if (sortOrder === "title_asc") {
      items.sort((a, b) => a.title.localeCompare(b.title));
    } else if (sortOrder === "created_desc") {
      items.sort((a, b) => b.created_at.localeCompare(a.created_at));
    }
    return items;
  }, [
    rawDocs,
    statusFilters,
    parsedYearFrom,
    parsedYearTo,
    venueFilters,
    rankFilters,
    tagFilters,
    attrFilters,
    sortOrder,
  ]);

  const activeFilterCount =
    statusFilters.length +
    (hasYearFilter ? 1 : 0) +
    venueFilters.length +
    rankFilters.length +
    tagFilters.length +
    attrFilters.length;
  const hasActiveFilters = Boolean(activeQuery.trim()) || activeFilterCount > 0;

  function resetAllFilters() {
    setSearchInput("");
    setActiveQuery("");
    setStatusFilters([]);
    setYearFrom("");
    setYearTo("");
    setVenueFilters([]);
    setRankFilters([]);
    setTagFilters([]);
    setAttrFilters([]);
  }

  function toggleValue<T>(list: T[], value: T): T[] {
    return list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
  }
  const visibleSelectedDocIds = useMemo(() => {
    const visibleIds = new Set(docs.map((d) => d.id));
    return selectedDocIds.filter((id) => visibleIds.has(id));
  }, [docs, selectedDocIds]);
  const folders = foldersQuery.data ?? [];
  const tags = tagsQuery.data ?? [];
  const projects = projectsQuery.data ?? [];

  function renderStatusPill(doc: components["schemas"]["DocumentDTO"]) {
    const currentStatus = (doc.read_status as ReadStatus) ?? "unread";
    const meta = READ_STATUS_META[currentStatus] ?? READ_STATUS_META.unread;
    return (
      <div className="relative" data-status-menu>
        <button
          type="button"
          onClick={() => setStatusMenuDocId((cur) => (cur === doc.id ? null : doc.id))}
          className={cn(
            "inline-flex h-7 w-[64px] cursor-pointer items-center justify-center gap-1.5 rounded-full text-[12px] text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground",
            statusMenuDocId === doc.id && "bg-muted text-foreground",
          )}
          title="点击切换阅读进度"
          aria-label="切换阅读进度"
          aria-expanded={statusMenuDocId === doc.id}
        >
          <span className={cn("size-1.5 shrink-0 rounded-full", meta.dotClass)} />
          <span>{meta.label}</span>
        </button>
        {statusMenuDocId === doc.id && (
          <div
            role="menu"
            className="animate-popover-in absolute right-0 z-40 mt-1 w-28 rounded-lg border border-border bg-card p-1 shadow-popover"
          >
            {(["unread", "to_read", "reading", "read"] as const).map((st) => {
              const item = READ_STATUS_META[st];
              const selected = currentStatus === st;
              return (
                <button
                  key={st}
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setStatusMenuDocId(null);
                    if (!selected) {
                      patchDocMutation.mutate({
                        docId: doc.id,
                        patch: { read_status: st },
                      });
                    }
                  }}
                  className={cn(
                    "flex w-full cursor-pointer items-center justify-between rounded-md px-2 py-1.5 text-[12px] transition-colors hover:bg-muted",
                    selected ? "font-medium text-foreground" : "text-muted-foreground",
                  )}
                >
                  <span className="flex items-center gap-2">
                    <span className={cn("size-1.5 rounded-full", item.dotClass)} />
                    {item.label}
                  </span>
                  {selected && <Check className="size-3 text-foreground" strokeWidth={2} />}
                </button>
              );
            })}
          </div>
        )}
      </div>
    );
  }

  function renderIconActionCluster(doc: components["schemas"]["DocumentDTO"], inspected: boolean) {
    return (
      <div
        className={cn(
          "flex items-center gap-1.5 border-l border-border/80 pl-2.5 transition-opacity duration-150",
          inspected
            ? "opacity-100"
            : "opacity-0 group-hover:opacity-100 group-focus-within:opacity-100",
        )}
      >
        <Link
          to={`/reader/${doc.id}`}
          title="阅读原文"
          aria-label="阅读原文"
          className="inline-flex size-7 items-center justify-center rounded-md text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground active:scale-[0.98]"
        >
          <BookOpen className="size-3.5" strokeWidth={1.75} />
        </Link>
        <Button
          variant="ghost"
          size="icon-sm"
          title="导出引用"
          aria-label="导出引用"
          onClick={() => void handleExportCitations([doc.id], "bibtex")}
        >
          <Copy className="size-3.5" strokeWidth={1.75} />
        </Button>
        <Button
          variant="ghost"
          size="icon-sm"
          title={doc.is_archived ? "取消归档" : "归档"}
          aria-label={doc.is_archived ? "取消归档" : "归档"}
          onClick={() =>
            lifecycleMutation.mutate({
              docId: doc.id,
              op: doc.is_archived ? "unarchive" : "archive",
            })
          }
        >
          {doc.is_archived ? (
            <ArchiveRestore className="size-3.5" strokeWidth={1.75} />
          ) : (
            <Archive className="size-3.5" strokeWidth={1.75} />
          )}
        </Button>
        <Button
          variant="ghost"
          size="icon-sm"
          className="text-muted-foreground hover:text-destructive"
          title="移入回收站"
          aria-label="移入回收站"
          onClick={() => lifecycleMutation.mutate({ docId: doc.id, op: "trash" })}
        >
          <Trash2 className="size-3.5" strokeWidth={1.75} />
        </Button>
      </div>
    );
  }

  return (
    <div
      className="flex h-[calc(100vh-36px)] flex-1 overflow-hidden bg-background"
      onDragOver={(e) => {
        if (draggingFolderId || !e.dataTransfer.types.includes("Files")) return;
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={handleDrop}
    >
      {/* Left Navigation Sidebar — Quiet Notion-style Chrome (Resizable) */}
      <aside
        ref={leftAsideRef}
        style={{ width: `${sidebarWidth}px` }}
        className="flex shrink-0 flex-col justify-between overflow-y-auto bg-surface px-2.5 py-3"
      >
        <div className="space-y-5">
          {/* Primary Views */}
          <nav className="space-y-0.5" aria-label="文献视图">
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
                  className={cn(
                    "flex h-7 w-full cursor-pointer items-center gap-2 rounded-md px-2 text-[13px] transition-colors duration-150",
                    active
                      ? "bg-muted font-medium text-foreground"
                      : "text-muted-foreground hover:bg-muted/70 hover:text-foreground",
                  )}
                >
                  <Icon className="size-3.5 shrink-0 opacity-80" strokeWidth={1.75} />
                  <span>{item.label}</span>
                </button>
              );
            })}
          </nav>

          {/* Library Taxonomy: Nested Folders + Free Tags */}
          <div className="space-y-4 border-t border-border pt-4">
          <section className="group/section">
            <div className="mb-1 flex items-center justify-between px-2">
              <span className="text-[11px] font-medium text-subtle-foreground">文件夹</span>
              <button
                type="button"
                onClick={() => {
                  const opening = !(creatingSection === "folder" && creatingFolderParentId === null);
                  setCreatingSection(opening ? "folder" : null);
                  setCreatingFolderParentId(null);
                  setNewFolderName("");
                }}
                className={cn(
                  "cursor-pointer rounded p-0.5 text-subtle-foreground transition-opacity duration-150 hover:bg-muted hover:text-foreground",
                  creatingSection === "folder" && creatingFolderParentId === null
                    ? "opacity-100"
                    : "opacity-0 group-hover/section:opacity-100 focus-visible:opacity-100",
                )}
                title="新建文件夹"
                aria-label="新建文件夹"
              >
                <Plus className="size-3.5" strokeWidth={1.75} />
              </button>
            </div>
            {creatingSection === "folder" && creatingFolderParentId === null && (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  if (newFolderName.trim()) {
                    createFolderMutation.mutate({
                      name: newFolderName.trim(),
                      parentId: nav.kind === "folder" ? nav.folderId : null,
                    });
                  }
                }}
                className="mb-1.5 px-1"
              >
                <Input
                  autoFocus
                  value={newFolderName}
                  onChange={(e) => setNewFolderName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Escape") {
                      setCreatingSection(null);
                      setCreatingFolderParentId(null);
                      setNewFolderName("");
                    }
                  }}
                  placeholder="文件夹名称，回车创建"
                  className="h-7 text-[12px]"
                />
              </form>
            )}
            <div className="space-y-0.5">
              {folders.length > 0 ? (
                renderFolderTree(null, 0)
              ) : (
                <p className="px-2 py-1 text-[12px] text-subtle-foreground">暂无文件夹</p>
              )}
              {draggingFolderId && folderById.get(draggingFolderId)?.parent_id && (
                <div
                  onDragOver={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    e.dataTransfer.dropEffect = "move";
                    if (dropTargetFolderId !== "__root__") setDropTargetFolderId("__root__");
                  }}
                  onDragLeave={() =>
                    setDropTargetFolderId((cur) => (cur === "__root__" ? null : cur))
                  }
                  onDrop={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    const sourceId =
                      draggingFolderId || e.dataTransfer.getData("application/x-paperreed-folder");
                    setDraggingFolderId(null);
                    setDropTargetFolderId(null);
                    if (sourceId) {
                      moveFolderMutation.mutate({ folderId: sourceId, parentId: null });
                    }
                  }}
                  className={cn(
                    "mt-1.5 rounded-md border border-dashed px-2 py-1 text-center text-[11px] transition-colors",
                    dropTargetFolderId === "__root__"
                      ? "border-highlight bg-highlight-soft/70 text-foreground"
                      : "border-border-strong text-subtle-foreground",
                  )}
                >
                  拖到此处移至顶层
                </div>
              )}
            </div>
          </section>

          {/* Free Tags */}
          <section className="group/section">
            <div className="mb-1 flex items-center justify-between px-2">
              <span className="text-[11px] font-medium text-subtle-foreground">标签</span>
              <button
                type="button"
                onClick={() => setCreatingSection((cur) => (cur === "tag" ? null : "tag"))}
                className={cn(
                  "cursor-pointer rounded p-0.5 text-subtle-foreground transition-opacity duration-150 hover:bg-muted hover:text-foreground",
                  creatingSection === "tag"
                    ? "opacity-100"
                    : "opacity-0 group-hover/section:opacity-100 focus-visible:opacity-100",
                )}
                title="新建标签"
                aria-label="新建标签"
              >
                <Plus className="size-3.5" strokeWidth={1.75} />
              </button>
            </div>
            {creatingSection === "tag" && (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  if (newTagName.trim()) createTagMutation.mutate(newTagName.trim());
                }}
                className="mb-1.5 px-1"
              >
                <Input
                  autoFocus
                  value={newTagName}
                  onChange={(e) => setNewTagName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Escape") {
                      setCreatingSection(null);
                      setNewTagName("");
                    }
                  }}
                  placeholder="标签名，回车创建"
                  className="h-7 text-[12px]"
                />
              </form>
            )}
            {tags.length > 0 ? (
              <div className="flex flex-wrap gap-1 px-1.5">
                {tags.map((t) => {
                  const active = nav.kind === "tag" && nav.tagId === t.id;
                  return (
                    <div
                      key={t.id}
                      onContextMenu={(e) => openContextMenu(e, { kind: "tag", tag: t })}
                      className={cn(
                        "group/tag inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[12px] transition-colors duration-150",
                        active
                          ? "bg-primary text-primary-foreground"
                          : "bg-muted/70 text-muted-foreground hover:bg-muted hover:text-foreground",
                      )}
                    >
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          deleteTagMutation.mutate(t.id);
                        }}
                        title={`删除标签 ${t.name}`}
                        aria-label={`删除标签 ${t.name}`}
                        className="relative flex size-3 shrink-0 cursor-pointer items-center justify-center"
                      >
                        <Tag
                          className="size-2.5 opacity-70 transition-opacity group-hover/tag:opacity-0"
                          strokeWidth={1.75}
                        />
                        <X
                          className="absolute inset-0 m-auto size-3 opacity-0 transition-opacity hover:text-destructive group-hover/tag:opacity-100"
                          strokeWidth={2}
                        />
                      </button>
                      <button
                        type="button"
                        onClick={() => setNav({ kind: "tag", tagId: t.id })}
                        className="cursor-pointer"
                      >
                        {t.name}
                      </button>
                    </div>
                  );
                })}
              </div>
            ) : (
              <p className="px-2 py-1 text-[12px] text-subtle-foreground">暂无标签</p>
            )}
          </section>
          </div>

          {/* Independent Workspaces: Research Projects */}
          <section className="group/section border-t border-border pt-4">
            <div className="mb-1.5 flex items-center justify-between px-2">
              <span className="text-[11px] font-semibold tracking-wide text-muted-foreground">
                研究项目
              </span>
              <button
                type="button"
                onClick={() =>
                  setCreatingSection((cur) => (cur === "project" ? null : "project"))
                }
                className={cn(
                  "cursor-pointer rounded p-0.5 text-subtle-foreground transition-opacity duration-150 hover:bg-muted hover:text-foreground",
                  creatingSection === "project"
                    ? "opacity-100"
                    : "opacity-0 group-hover/section:opacity-100 focus-visible:opacity-100",
                )}
                title="新建研究项目"
                aria-label="新建研究项目"
              >
                <Plus className="size-3.5" strokeWidth={1.75} />
              </button>
            </div>
            {creatingSection === "project" && (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  if (newProjectName.trim()) createProjectMutation.mutate(newProjectName.trim());
                }}
                className="mb-2 px-1"
              >
                <Input
                  autoFocus
                  value={newProjectName}
                  onChange={(e) => setNewProjectName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Escape") {
                      setCreatingSection(null);
                      setNewProjectName("");
                    }
                  }}
                  placeholder="项目名称，回车创建"
                  className="h-7 text-[12px]"
                />
              </form>
            )}
            <div className="space-y-1">
              {projects.length > 0 ? (
                projects.map((p) => (
                  <Link
                    key={p.id}
                    to={`/projects/${p.id}`}
                    className="group/proj flex items-center justify-between gap-2 rounded-md border border-transparent px-1.5 py-1.5 text-[13px] text-foreground/90 transition-colors duration-150 hover:border-border hover:bg-card/85 hover:text-foreground"
                  >
                    <span className="flex min-w-0 items-center gap-2">
                      <span className="flex size-5 shrink-0 items-center justify-center rounded bg-muted/85 text-muted-foreground transition-colors group-hover/proj:bg-surface group-hover/proj:text-foreground">
                        <Briefcase className="size-3" strokeWidth={1.75} />
                      </span>
                      <span className="truncate font-medium">{p.name}</span>
                    </span>
                    <span className="tabular-nums shrink-0 rounded bg-muted/70 px-1.5 py-0.5 text-[11px] text-subtle-foreground">
                      {p.document_count}
                    </span>
                  </Link>
                ))
              ) : (
                <p className="px-2 py-1 text-[12px] text-subtle-foreground">暂无研究项目</p>
              )}
            </div>
          </section>
        </div>

        {/* Bottom Lifecycle */}
        <div className="mt-6 space-y-0.5 border-t border-border pt-2.5">
          <button
            type="button"
            onClick={() => setNav({ kind: "archived" })}
            className={cn(
              "flex h-7 w-full cursor-pointer items-center gap-2 rounded-md px-2 text-[13px] transition-colors duration-150",
              nav.kind === "archived"
                ? "bg-muted font-medium text-foreground"
                : "text-muted-foreground hover:bg-muted/70 hover:text-foreground",
            )}
          >
            <Archive className="size-3.5 opacity-75" strokeWidth={1.75} />
            已归档
          </button>
          <button
            type="button"
            onClick={() => setNav({ kind: "trash" })}
            className={cn(
              "flex h-7 w-full cursor-pointer items-center gap-2 rounded-md px-2 text-[13px] transition-colors duration-150",
              nav.kind === "trash"
                ? "bg-muted font-medium text-destructive"
                : "text-muted-foreground hover:bg-muted/70 hover:text-foreground",
            )}
          >
            <Trash2 className="size-3.5 opacity-75" strokeWidth={1.75} />
            回收站
          </button>
        </div>
      </aside>

      {/* Left Sidebar Resize Handle — 1px hairline + centered floating grip pill (zero layout shift) */}
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="调节左侧栏宽度"
        onMouseDown={(e) => startResize("left", e)}
        className="group relative w-px shrink-0 cursor-col-resize bg-border before:absolute before:inset-y-0 before:-right-1.5 before:-left-1.5 before:z-10 before:content-['']"
      >
        <span
          aria-hidden="true"
          className={cn(
            "pointer-events-none absolute top-1/2 left-1/2 z-20 h-9 w-[5px] -translate-x-1/2 -translate-y-1/2 rounded-full transition-opacity duration-150",
            resizingEdge === "left"
              ? "bg-foreground/55 opacity-100"
              : "bg-border-strong opacity-0 group-hover:opacity-100",
          )}
        />
      </div>

      {/* Main Library Area */}
      <div className="relative flex min-w-0 flex-1 flex-col overflow-hidden">
      <main className="flex flex-1 flex-col overflow-y-auto px-8 py-6">
        <div className="mx-auto flex w-full max-w-[1040px] flex-1 flex-col gap-5">
          {/* Header Row — Title + Count on left, single solid primary CTA on right */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-baseline gap-2.5">
              <h1 className="font-serif text-[20px] font-semibold tracking-tight text-foreground">
                {currentViewTitle}
              </h1>
              {!docsQuery.isPending && (
                <span className="tabular-nums text-[12px] text-subtle-foreground">
                  {docs.length} 篇
                </span>
              )}
            </div>

            <div className="flex items-center gap-1.5">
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
                variant={agentDrawerOpen ? "subtle" : "ghost"}
                size="sm"
                onClick={() =>
                  setAgentDrawerOpen((v) => {
                    const next = !v;
                    if (next) setInspectedDocId(null);
                    return next;
                  })
                }
              >
                <MessageSquare className="size-3.5" strokeWidth={1.75} />
                文献问答
              </Button>
              <Button variant="secondary" size="sm" onClick={() => setArxivModalOpen(true)}>
                <Link2 className="size-3.5" strokeWidth={1.75} />
                arXiv 导入
              </Button>
              <Button variant="primary" size="sm" onClick={() => fileInputRef.current?.click()}>
                <Upload className="size-3.5" strokeWidth={1.75} />
                上传 PDF
              </Button>
            </div>
          </div>

          {/* Search, Filter & Sort Controls */}
          <div className="space-y-2.5">
            <div className="flex flex-wrap items-center gap-2">
              <form onSubmit={handleSearchSubmit} className="flex flex-1 items-center gap-2">
                <Select
                  uiSize="md"
                  value={searchScope}
                  onChange={(e) => setSearchScope(e.target.value as SearchScope)}
                  aria-label="检索范围"
                >
                  <option value="all">全部字段</option>
                  <option value="metadata">元数据</option>
                  <option value="fulltext">原文全文</option>
                  <option value="summary">AI 速览</option>
                  <option value="notes">个人笔记</option>
                  <option value="annotations">批注</option>
                  <option value="sessions">历史会话</option>
                </Select>
                <div className="relative flex-1">
                  <Search
                    className="pointer-events-none absolute top-2 left-2.5 size-4 text-subtle-foreground"
                    strokeWidth={1.75}
                  />
                  <Input
                    value={searchInput}
                    onChange={(e) => setSearchInput(e.target.value)}
                    placeholder="实时搜索标题、作者、年份、速览或笔记..."
                    className="h-8 pr-8 pl-8 text-[13px]"
                  />
                  {(searchInput || activeQuery) && (
                    <button
                      type="button"
                      onClick={handleClearSearch}
                      className="absolute top-1.5 right-2 cursor-pointer rounded p-0.5 text-subtle-foreground hover:bg-muted hover:text-foreground"
                      aria-label="清除搜索"
                    >
                      <X className="size-3.5" strokeWidth={1.75} />
                    </button>
                  )}
                </div>
              </form>

              <div className="flex items-center rounded-md bg-surface p-0.5">
                <button
                  type="button"
                  onClick={() => setViewLayout("detailed")}
                  className={cn(
                    "cursor-pointer rounded-sm p-1.5 transition-colors duration-150",
                    viewLayout === "detailed"
                      ? "bg-card text-foreground shadow-[inset_0_0_0_1px_var(--color-border)]"
                      : "text-subtle-foreground hover:text-foreground",
                  )}
                  title="列表视图"
                  aria-label="列表视图"
                >
                  <LayoutGrid className="size-3.5" strokeWidth={1.75} />
                </button>
                <button
                  type="button"
                  onClick={() => setViewLayout("compact")}
                  className={cn(
                    "cursor-pointer rounded-sm p-1.5 transition-colors duration-150",
                    viewLayout === "compact"
                      ? "bg-card text-foreground shadow-[inset_0_0_0_1px_var(--color-border)]"
                      : "text-subtle-foreground hover:text-foreground",
                  )}
                  title="紧凑表格视图"
                  aria-label="紧凑表格视图"
                >
                  <List className="size-3.5" strokeWidth={1.75} />
                </button>
              </div>
            </div>

            {/* Multi-Dimensional Filter & Sort Bar */}
            {nav.kind !== "trash" && (
              <div className="flex min-h-7 flex-wrap items-center justify-between gap-2 text-[12px]">
                <div className="flex flex-wrap items-center gap-1.5">
                  {/* Multi-Dimensional Filter Popover Trigger */}
                  <div className="relative" data-filter-popover>
                    <button
                      type="button"
                      onClick={() => setFilterPopoverOpen((v) => !v)}
                      className={cn(
                        "inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-md border px-2.5 text-[12px] font-medium transition-colors duration-150",
                        filterPopoverOpen || activeFilterCount > 0
                          ? "border-border-strong bg-card text-foreground"
                          : "border-border bg-surface/60 text-muted-foreground hover:bg-surface hover:text-foreground",
                      )}
                      aria-expanded={filterPopoverOpen}
                    >
                      <SlidersHorizontal className="size-3.5" strokeWidth={1.75} />
                      <span>筛选</span>
                      {activeFilterCount > 0 && (
                        <span className="tabular-nums inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-primary px-1 text-[10px] font-semibold text-primary-foreground">
                          {activeFilterCount}
                        </span>
                      )}
                    </button>

                    {filterPopoverOpen && (
                      <div className="animate-popover-in absolute top-full left-0 z-40 mt-1.5 w-[420px] max-w-[calc(100vw-48px)] rounded-lg border border-border bg-card p-4 shadow-popover">
                        <div className="space-y-4">
                          {/* 1. Reading Status */}
                          <div className="space-y-1.5">
                            <span className="text-[11px] font-medium text-subtle-foreground">
                              阅读进度
                            </span>
                            <div className="flex flex-wrap gap-1.5">
                              {(["unread", "to_read", "reading", "read"] as const).map((st) => {
                                const active = statusFilters.includes(st);
                                const meta = READ_STATUS_META[st];
                                return (
                                  <button
                                    key={st}
                                    type="button"
                                    onClick={() => setStatusFilters((prev) => toggleValue(prev, st))}
                                    className={cn(
                                      "inline-flex h-6 cursor-pointer items-center gap-1.5 rounded-full border px-2.5 text-[12px] transition-colors",
                                      active
                                        ? "border-primary bg-primary text-primary-foreground"
                                        : "border-border bg-surface/60 text-muted-foreground hover:border-border-strong hover:text-foreground",
                                    )}
                                  >
                                    <span
                                      className={cn(
                                        "size-1.5 rounded-full",
                                        active ? "bg-primary-foreground" : meta.dotClass,
                                      )}
                                    />
                                    {meta.label}
                                  </button>
                                );
                              })}
                            </div>
                          </div>

                          {/* 2. Publication Year Range — Dual-Thumb Slider + Unified Capsule + Presets */}
                          <div className="space-y-2">
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-[11px] font-medium text-subtle-foreground">
                                发表年份
                              </span>
                              <div className="flex items-center gap-1">
                                {(
                                  [
                                    { label: "近 1 年", span: 0 },
                                    { label: "近 3 年", span: 2 },
                                    { label: "近 5 年", span: 4 },
                                  ] as const
                                ).map((preset) => {
                                  const fromStr = String(yearBounds.max - preset.span);
                                  const toStr = String(yearBounds.max);
                                  const active = yearFrom === fromStr && yearTo === toStr;
                                  return (
                                    <button
                                      key={preset.label}
                                      type="button"
                                      onClick={() => {
                                        if (active) {
                                          setYearFrom("");
                                          setYearTo("");
                                        } else {
                                          setYearFrom(fromStr);
                                          setYearTo(toStr);
                                        }
                                      }}
                                      className={cn(
                                        "inline-flex h-5 cursor-pointer items-center rounded px-1.5 text-[11px] transition-colors",
                                        active
                                          ? "bg-primary font-medium text-primary-foreground"
                                          : "text-subtle-foreground hover:bg-surface hover:text-foreground",
                                      )}
                                    >
                                      {preset.label}
                                    </button>
                                  );
                                })}
                              </div>
                            </div>

                            {(() => {
                              const span = Math.max(1, yearBounds.max - yearBounds.min);
                              const curFrom = Math.min(
                                yearBounds.max,
                                Math.max(yearBounds.min, parsedYearFrom ?? yearBounds.min),
                              );
                              const curTo = Math.max(
                                curFrom,
                                Math.min(yearBounds.max, parsedYearTo ?? yearBounds.max),
                              );
                              const leftPct = ((curFrom - yearBounds.min) / span) * 100;
                              const rightPct = ((curTo - yearBounds.min) / span) * 100;
                              const midYear = Math.round((yearBounds.min + yearBounds.max) / 2);
                              const thumbClasses =
                                "pointer-events-none absolute inset-0 h-full w-full appearance-none bg-transparent " +
                                "[&::-webkit-slider-thumb]:pointer-events-auto [&::-webkit-slider-thumb]:size-3.5 [&::-webkit-slider-thumb]:cursor-grab " +
                                "[&::-webkit-slider-thumb]:appearance-none [&::-webkit-slider-thumb]:rounded-full [&::-webkit-slider-thumb]:border-[1.5px] " +
                                "[&::-webkit-slider-thumb]:border-primary [&::-webkit-slider-thumb]:bg-card [&::-webkit-slider-thumb]:shadow-xs " +
                                "[&::-webkit-slider-thumb]:transition-transform [&::-webkit-slider-thumb]:hover:scale-115 [&::-webkit-slider-thumb]:active:cursor-grabbing " +
                                "[&::-moz-range-thumb]:pointer-events-auto [&::-moz-range-thumb]:size-3.5 [&::-moz-range-thumb]:cursor-grab " +
                                "[&::-moz-range-thumb]:rounded-full [&::-moz-range-thumb]:border-[1.5px] [&::-moz-range-thumb]:border-primary [&::-moz-range-thumb]:bg-card";

                              return (
                                <div className="space-y-2 rounded-md bg-surface/55 px-3 py-2.5">
                                  <div className="flex items-center justify-between gap-2">
                                    <div className="inline-flex items-center rounded-md border border-border bg-card px-1.5 py-0.5 transition-colors focus-within:border-border-strong">
                                      <input
                                        type="text"
                                        inputMode="numeric"
                                        maxLength={4}
                                        value={yearFrom}
                                        onChange={(e) =>
                                          setYearFrom(e.target.value.replace(/\D/g, "").slice(0, 4))
                                        }
                                        placeholder={String(yearBounds.min)}
                                        aria-label="起始年份"
                                        className="tabular-nums w-11 bg-transparent text-center text-[12px] font-medium text-foreground placeholder:font-normal placeholder:text-subtle-foreground focus:outline-none"
                                      />
                                      <span className="px-1 text-[11px] text-subtle-foreground">–</span>
                                      <input
                                        type="text"
                                        inputMode="numeric"
                                        maxLength={4}
                                        value={yearTo}
                                        onChange={(e) =>
                                          setYearTo(e.target.value.replace(/\D/g, "").slice(0, 4))
                                        }
                                        placeholder={String(yearBounds.max)}
                                        aria-label="结束年份"
                                        className="tabular-nums w-11 bg-transparent text-center text-[12px] font-medium text-foreground placeholder:font-normal placeholder:text-subtle-foreground focus:outline-none"
                                      />
                                    </div>
                                    <span className="tabular-nums text-[11px] text-subtle-foreground">
                                      {hasYearFilter
                                        ? parsedYearFrom !== null && parsedYearTo !== null
                                          ? parsedYearFrom === parsedYearTo
                                            ? `仅 ${parsedYearFrom} 年`
                                            : `${parsedYearFrom} 至 ${parsedYearTo} 年`
                                          : parsedYearFrom !== null
                                            ? `${parsedYearFrom} 年起`
                                            : `至 ${parsedYearTo} 年`
                                        : "全部年份"}
                                    </span>
                                  </div>

                                  {/* Dual-Thumb Range Track */}
                                  <div className="pt-1">
                                    <div className="relative flex h-4 items-center">
                                      <div className="h-[3px] w-full rounded-full bg-border" />
                                      <div
                                        style={{
                                          left: `${leftPct}%`,
                                          width: `${Math.max(0, rightPct - leftPct)}%`,
                                        }}
                                        className="pointer-events-none absolute h-[3px] rounded-full bg-primary transition-[left,width] duration-75"
                                      />
                                      <input
                                        type="range"
                                        min={yearBounds.min}
                                        max={yearBounds.max}
                                        step={1}
                                        value={curFrom}
                                        aria-label="起始年份滑块"
                                        onChange={(e) => {
                                          const next = Math.min(Number(e.target.value), curTo);
                                          setYearFrom(
                                            next <= yearBounds.min && curTo >= yearBounds.max
                                              ? ""
                                              : String(next),
                                          );
                                          if (curTo < yearBounds.max && !yearTo) {
                                            setYearTo(String(curTo));
                                          }
                                        }}
                                        className={cn(
                                          thumbClasses,
                                          curFrom === yearBounds.max ? "z-30" : "z-20",
                                        )}
                                      />
                                      <input
                                        type="range"
                                        min={yearBounds.min}
                                        max={yearBounds.max}
                                        step={1}
                                        value={curTo}
                                        aria-label="结束年份滑块"
                                        onChange={(e) => {
                                          const next = Math.max(Number(e.target.value), curFrom);
                                          setYearTo(
                                            next >= yearBounds.max && curFrom <= yearBounds.min
                                              ? ""
                                              : String(next),
                                          );
                                          if (curFrom > yearBounds.min && !yearFrom) {
                                            setYearFrom(String(curFrom));
                                          }
                                        }}
                                        className={cn(thumbClasses, "z-20")}
                                      />
                                    </div>
                                    <div className="tabular-nums mt-0.5 flex items-center justify-between text-[10px] text-subtle-foreground">
                                      <span>{yearBounds.min}</span>
                                      <span>{midYear}</span>
                                      <span>{yearBounds.max}</span>
                                    </div>
                                  </div>
                                </div>
                              );
                            })()}
                          </div>

                          {/* 3. Venue */}
                          {availableVenues.length > 0 && (
                            <div className="space-y-1.5">
                              <span className="text-[11px] font-medium text-subtle-foreground">
                                期刊 / 会议
                              </span>
                              <div className="flex flex-wrap gap-1.5">
                                {availableVenues.map((v) => {
                                  const active = venueFilters.includes(v);
                                  return (
                                    <button
                                      key={v}
                                      type="button"
                                      onClick={() => setVenueFilters((prev) => toggleValue(prev, v))}
                                      className={cn(
                                        "inline-flex h-6 cursor-pointer items-center rounded-md border px-2 text-[12px] transition-colors",
                                        active
                                          ? "border-primary bg-primary text-primary-foreground"
                                          : "border-border bg-surface/60 text-muted-foreground hover:border-border-strong hover:text-foreground",
                                      )}
                                    >
                                      {v}
                                    </button>
                                  );
                                })}
                              </div>
                            </div>
                          )}

                          {/* 4. CCF Rank (if present) */}
                          {availableRanks.length > 0 && (
                            <div className="space-y-1.5">
                              <span className="text-[11px] font-medium text-subtle-foreground">
                                分级
                              </span>
                              <div className="flex flex-wrap gap-1.5">
                                {availableRanks.map((r) => {
                                  const active = rankFilters.includes(r);
                                  return (
                                    <button
                                      key={r}
                                      type="button"
                                      onClick={() => setRankFilters((prev) => toggleValue(prev, r))}
                                      className={cn(
                                        "inline-flex h-6 cursor-pointer items-center rounded-md border px-2 text-[12px] transition-colors",
                                        active
                                          ? "border-primary bg-primary text-primary-foreground"
                                          : "border-border bg-surface/60 text-muted-foreground hover:border-border-strong hover:text-foreground",
                                      )}
                                    >
                                      {r}
                                    </button>
                                  );
                                })}
                              </div>
                            </div>
                          )}

                          {/* 5. Tags Combination */}
                          {tags.length > 0 && (
                            <div className="space-y-1.5">
                              <span className="text-[11px] font-medium text-subtle-foreground">
                                标签组合
                              </span>
                              <div className="flex flex-wrap gap-1.5">
                                {tags.map((t) => {
                                  const active = tagFilters.includes(t.id);
                                  return (
                                    <button
                                      key={t.id}
                                      type="button"
                                      onClick={() => setTagFilters((prev) => toggleValue(prev, t.id))}
                                      className={cn(
                                        "inline-flex h-6 cursor-pointer items-center gap-1 rounded-md border px-2 text-[12px] transition-colors",
                                        active
                                          ? "border-primary bg-primary text-primary-foreground"
                                          : "border-border bg-surface/60 text-muted-foreground hover:border-border-strong hover:text-foreground",
                                      )}
                                    >
                                      <Tag className="size-2.5 opacity-70" strokeWidth={1.75} />
                                      {t.name}
                                    </button>
                                  );
                                })}
                              </div>
                            </div>
                          )}

                          {/* 6. Rich Academic Attributes */}
                          <div className="space-y-1.5">
                            <span className="text-[11px] font-medium text-subtle-foreground">
                              文献属性
                            </span>
                            <div className="flex flex-wrap gap-1.5">
                              {(
                                [
                                  "starred",
                                  "has_code",
                                  "has_links",
                                  "has_note",
                                  "from_arxiv",
                                  "missing_pdf",
                                ] as const
                              )
                                .filter((k) => !(nav.kind === "starred" && k === "starred"))
                                .map((attr) => {
                                  const active = attrFilters.includes(attr);
                                  return (
                                    <button
                                      key={attr}
                                      type="button"
                                      onClick={() =>
                                        setAttrFilters((prev) => toggleValue(prev, attr))
                                      }
                                      className={cn(
                                        "inline-flex h-6 cursor-pointer items-center rounded-md border px-2 text-[12px] transition-colors",
                                        active
                                          ? "border-primary bg-primary text-primary-foreground"
                                          : "border-border bg-surface/60 text-muted-foreground hover:border-border-strong hover:text-foreground",
                                      )}
                                    >
                                      {ATTR_FILTER_META[attr]}
                                    </button>
                                  );
                                })}
                            </div>
                          </div>

                          {/* Footer */}
                          <div className="flex items-center justify-between border-t border-border pt-3">
                            <span className="tabular-nums text-[12px] text-subtle-foreground">
                              当前匹配 {docs.length} 篇
                            </span>
                            <div className="flex items-center gap-1.5">
                              {activeFilterCount > 0 && (
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="ghost"
                                  onClick={() => {
                                    setStatusFilters([]);
                                    setYearFrom("");
                                    setYearTo("");
                                    setVenueFilters([]);
                                    setRankFilters([]);
                                    setTagFilters([]);
                                    setAttrFilters([]);
                                  }}
                                >
                                  清空条件
                                </Button>
                              )}
                              <Button
                                type="button"
                                size="sm"
                                variant="primary"
                                onClick={() => setFilterPopoverOpen(false)}
                              >
                                完成
                              </Button>
                            </div>
                          </div>
                        </div>
                      </div>
                    )}
                  </div>

                  {/* Quick Presets (when empty) OR Active Removable Filter Chips */}
                  {activeFilterCount === 0 ? (
                    <div className="flex flex-wrap items-center gap-1">
                      <button
                        type="button"
                        onClick={() => setStatusFilters(["reading"])}
                        className="inline-flex h-6 cursor-pointer items-center gap-1.5 rounded-full px-2 text-muted-foreground transition-colors hover:bg-surface hover:text-foreground"
                      >
                        <span className="size-1.5 rounded-full bg-highlight" />
                        在读
                      </button>
                      <button
                        type="button"
                        onClick={() => setStatusFilters(["to_read"])}
                        className="inline-flex h-6 cursor-pointer items-center gap-1.5 rounded-full px-2 text-muted-foreground transition-colors hover:bg-surface hover:text-foreground"
                      >
                        <span className="size-1.5 rounded-full bg-warning/75" />
                        待读
                      </button>
                      {nav.kind !== "starred" && (
                        <button
                          type="button"
                          onClick={() => setAttrFilters(["starred"])}
                          className="inline-flex h-6 cursor-pointer items-center gap-1 rounded-full px-2 text-muted-foreground transition-colors hover:bg-surface hover:text-foreground"
                        >
                          <Star className="size-3 opacity-70" strokeWidth={1.75} />
                          仅星标
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => setAttrFilters(["has_code"])}
                        className="inline-flex h-6 cursor-pointer items-center rounded-full px-2 text-muted-foreground transition-colors hover:bg-surface hover:text-foreground"
                      >
                        含开源代码
                      </button>
                    </div>
                  ) : (
                    <div className="flex flex-wrap items-center gap-1">
                      {statusFilters.map((st) => (
                        <button
                          key={`st-${st}`}
                          type="button"
                          onClick={() => setStatusFilters((prev) => prev.filter((x) => x !== st))}
                          className="inline-flex h-6 cursor-pointer items-center gap-1 rounded-full bg-muted px-2 text-foreground transition-colors hover:bg-border"
                        >
                          <span className={cn("size-1.5 rounded-full", READ_STATUS_META[st].dotClass)} />
                          {READ_STATUS_META[st].label}
                          <X className="size-3 opacity-60" strokeWidth={1.75} />
                        </button>
                      ))}
                      {hasYearFilter && (
                        <button
                          type="button"
                          onClick={() => {
                            setYearFrom("");
                            setYearTo("");
                          }}
                          className="tabular-nums inline-flex h-6 cursor-pointer items-center gap-1 rounded-full bg-muted px-2 text-foreground transition-colors hover:bg-border"
                        >
                          {parsedYearFrom !== null && parsedYearTo !== null
                            ? parsedYearFrom === parsedYearTo
                              ? `${parsedYearFrom} 年`
                              : `${parsedYearFrom}–${parsedYearTo}`
                            : parsedYearFrom !== null
                              ? `${parsedYearFrom} 年起`
                              : `${parsedYearTo} 年前`}
                          <X className="size-3 opacity-60" strokeWidth={1.75} />
                        </button>
                      )}
                      {venueFilters.map((v) => (
                        <button
                          key={`vn-${v}`}
                          type="button"
                          onClick={() => setVenueFilters((prev) => prev.filter((x) => x !== v))}
                          className="inline-flex h-6 cursor-pointer items-center gap-1 rounded-full bg-muted px-2 text-foreground transition-colors hover:bg-border"
                        >
                          {v}
                          <X className="size-3 opacity-60" strokeWidth={1.75} />
                        </button>
                      ))}
                      {rankFilters.map((r) => (
                        <button
                          key={`rk-${r}`}
                          type="button"
                          onClick={() => setRankFilters((prev) => prev.filter((x) => x !== r))}
                          className="inline-flex h-6 cursor-pointer items-center gap-1 rounded-full bg-muted px-2 text-foreground transition-colors hover:bg-border"
                        >
                          {r}
                          <X className="size-3 opacity-60" strokeWidth={1.75} />
                        </button>
                      ))}
                      {tagFilters.map((tid) => {
                        const tagName = tags.find((t) => t.id === tid)?.name ?? "标签";
                        return (
                          <button
                            key={`tg-${tid}`}
                            type="button"
                            onClick={() => setTagFilters((prev) => prev.filter((x) => x !== tid))}
                            className="inline-flex h-6 cursor-pointer items-center gap-1 rounded-full bg-muted px-2 text-foreground transition-colors hover:bg-border"
                          >
                            #{tagName}
                            <X className="size-3 opacity-60" strokeWidth={1.75} />
                          </button>
                        );
                      })}
                      {attrFilters.map((attr) => (
                        <button
                          key={`at-${attr}`}
                          type="button"
                          onClick={() => setAttrFilters((prev) => prev.filter((x) => x !== attr))}
                          className="inline-flex h-6 cursor-pointer items-center gap-1 rounded-full bg-muted px-2 text-foreground transition-colors hover:bg-border"
                        >
                          {ATTR_FILTER_META[attr]}
                          <X className="size-3 opacity-60" strokeWidth={1.75} />
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                <div className="flex items-center gap-2">
                  {hasActiveFilters && (
                    <button
                      type="button"
                      onClick={resetAllFilters}
                      className="cursor-pointer text-[12px] text-subtle-foreground hover:text-foreground"
                    >
                      重置
                    </button>
                  )}
                  <Select
                    uiSize="sm"
                    variant="ghost"
                    value={sortOrder}
                    onChange={(e) => setSortOrder(e.target.value as SortOrder)}
                    aria-label="排序方式"
                  >
                    <option value="default">默认排序</option>
                    <option value="created_desc">最近添加</option>
                    <option value="year_desc">年份从新到旧</option>
                    <option value="year_asc">年份从旧到新</option>
                    <option value="title_asc">标题 A–Z</option>
                  </Select>
                </div>
              </div>
            )}
          </div>

          {dragging && (
            <div className="rounded-lg border border-dashed border-primary bg-surface px-6 py-8 text-center text-[13px] font-medium text-foreground">
              松开鼠标即可批量上传 PDF
            </div>
          )}
          {lastBatch && <ImportFeedbackCard batch={lastBatch} onDismiss={() => setLastBatch(null)} />}

          {/* Document List / Table */}
          {docsQuery.isPending ? (
            <div className="divide-y divide-border border-t border-border">
              {[0, 1, 2, 3].map((idx) => (
                <div key={idx} className="animate-pulse space-y-2 py-4">
                  <div className="h-4 w-2/3 rounded bg-muted" />
                  <div className="h-3 w-1/3 rounded bg-muted/70" />
                </div>
              ))}
            </div>
          ) : docs.length === 0 ? (
            <div className="flex flex-1 flex-col items-center justify-center border-t border-border py-20 text-center">
              <p className="text-[14px] text-muted-foreground">
                {hasActiveFilters ? "没有符合当前筛选条件的文献" : "当前视图还没有文献"}
              </p>
              <div className="mt-4">
                {hasActiveFilters ? (
                  <Button variant="secondary" size="sm" onClick={resetAllFilters}>
                    重置筛选条件
                  </Button>
                ) : nav.kind !== "trash" && nav.kind !== "archived" ? (
                  <Button variant="primary" size="sm" onClick={() => fileInputRef.current?.click()}>
                    <Upload className="size-3.5" strokeWidth={1.75} />
                    上传第一篇 PDF
                  </Button>
                ) : null}
              </div>
            </div>
          ) : viewLayout === "compact" ? (
            <div className="overflow-x-auto border-t border-border">
              <table className="w-full table-fixed text-left text-[13px]">
                <thead className="border-b border-border text-[11px] font-medium text-subtle-foreground">
                  <tr>
                    <th className="w-14 px-2 py-2" />
                    <th className="px-2 py-2 font-medium">文献</th>
                    <th className="w-36 px-2 py-2 font-medium">年份 / 会议</th>
                    {nav.kind !== "trash" && <th className="w-20 px-2 py-2 font-medium">进度</th>}
                    <th className="w-40 px-2 py-2 text-right font-medium">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {docs.map((doc) => {
                    const checked = selectedDocIds.includes(doc.id);
                    const inspected = inspectedDocId === doc.id;
                    const firstAuthor = (doc.authors ?? [])[0];
                    return (
                      <tr
                        key={doc.id}
                        onClick={() => {
                          setAgentDrawerOpen(false);
                          setInspectedDocId(doc.id);
                        }}
                        onDoubleClick={() => void navigate(`/reader/${doc.id}`)}
                        onContextMenu={(e) => openContextMenu(e, { kind: "doc", doc })}
                        className={cn(
                          "group cursor-pointer transition-colors duration-150 hover:bg-surface/65",
                          (checked || inspected) && "bg-surface/85",
                        )}
                      >
                        <td className="px-2 py-2" onClick={(e) => e.stopPropagation()}>
                          <div className="flex items-center gap-2">
                            <input
                              type="checkbox"
                              className={cn(
                                "cursor-pointer accent-primary transition-opacity duration-150",
                                checked
                                  ? "opacity-100"
                                  : "opacity-0 group-hover:opacity-100 focus-visible:opacity-100",
                              )}
                              checked={checked}
                              onChange={(e) => toggleDocSelection(doc.id, e.target.checked)}
                              aria-label={`选择 ${doc.title}`}
                            />
                            <button
                              type="button"
                              onClick={() =>
                                patchDocMutation.mutate({
                                  docId: doc.id,
                                  patch: { is_starred: !doc.is_starred },
                                })
                              }
                              className={cn(
                                "cursor-pointer transition-opacity duration-150",
                                doc.is_starred
                                  ? "text-highlight opacity-100"
                                  : "text-subtle-foreground opacity-35 hover:text-highlight hover:opacity-100 group-hover:opacity-80",
                              )}
                              aria-label={doc.is_starred ? "取消星标" : "星标收藏"}
                            >
                              <Star
                                className="size-3.5"
                                strokeWidth={1.75}
                                fill={doc.is_starred ? "currentColor" : "none"}
                              />
                            </button>
                          </div>
                        </td>
                        <td className="px-2 py-2">
                          <div className="flex min-w-0 items-center gap-2">
                            <span className="truncate font-medium text-foreground">{doc.title}</span>
                            {doc.parse_status !== "ready" && (
                              <Badge
                                variant={parseBadgeVariant(doc.parse_status)}
                                className="shrink-0"
                              >
                                {PARSE_STATUS_LABELS[doc.parse_status] ?? doc.parse_status}
                              </Badge>
                            )}
                          </div>
                          {firstAuthor && (
                            <p className="truncate text-[11px] text-subtle-foreground">
                              {firstAuthor}
                              {(doc.authors ?? []).length > 1 ? " 等" : ""}
                            </p>
                          )}
                        </td>
                        <td className="tabular-nums truncate px-2 py-2 text-[12px] text-muted-foreground">
                          {[doc.year, doc.venue].filter(Boolean).join(" · ") || "—"}
                        </td>
                        {nav.kind !== "trash" && (
                          <td className="px-2 py-2" onClick={(e) => e.stopPropagation()}>
                            {renderStatusPill(doc)}
                          </td>
                        )}
                        <td className="px-2 py-2 text-right" onClick={(e) => e.stopPropagation()}>
                          <div className="flex justify-end">
                            {nav.kind === "trash" ? (
                              <div className="flex items-center gap-1">
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  className="h-7 px-2 text-[12px]"
                                  onClick={() =>
                                    lifecycleMutation.mutate({ docId: doc.id, op: "restore" })
                                  }
                                >
                                  <RotateCcw className="size-3.5 opacity-75" strokeWidth={1.75} />
                                  恢复
                                </Button>
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  className="h-7 px-2 text-[12px] text-destructive hover:bg-destructive/10 hover:text-destructive"
                                  onClick={() => void openDeleteImpact(doc.id)}
                                >
                                  <Trash2 className="size-3.5" strokeWidth={1.75} />
                                  彻底删除
                                </Button>
                              </div>
                            ) : (
                              renderIconActionCluster(doc, inspected)
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="divide-y divide-border border-t border-border">
              {docs.map((doc) => {
                const checked = selectedDocIds.includes(doc.id);
                const inspected = inspectedDocId === doc.id;
                const metaParts = [
                  (doc.authors ?? []).slice(0, 3).join(", "),
                  doc.year ? String(doc.year) : "",
                  doc.venue ?? "",
                ].filter(Boolean);

                return (
                  <article
                    key={doc.id}
                    onClick={() => {
                      setAgentDrawerOpen(false);
                      setInspectedDocId(doc.id);
                    }}
                    onDoubleClick={() => void navigate(`/reader/${doc.id}`)}
                    onContextMenu={(e) => openContextMenu(e, { kind: "doc", doc })}
                    className={cn(
                      "group -mx-3 flex cursor-pointer items-start justify-between gap-4 rounded-md px-3 py-3.5 transition-colors duration-150 hover:bg-surface/65",
                      (checked || inspected) && "bg-surface/85",
                    )}
                  >
                    <div className="flex min-w-0 flex-1 items-start gap-2.5">
                      <div
                        className="mt-1 flex shrink-0 items-center gap-1.5"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <input
                          type="checkbox"
                          className={cn(
                            "cursor-pointer accent-primary transition-opacity duration-150",
                            checked
                              ? "opacity-100"
                              : "opacity-0 group-hover:opacity-100 focus-visible:opacity-100",
                          )}
                          checked={checked}
                          onChange={(e) => toggleDocSelection(doc.id, e.target.checked)}
                          aria-label={`选择 ${doc.title}`}
                        />
                        <button
                          type="button"
                          onClick={() =>
                            patchDocMutation.mutate({
                              docId: doc.id,
                              patch: { is_starred: !doc.is_starred },
                            })
                          }
                          className={cn(
                            "cursor-pointer transition-opacity duration-150",
                            doc.is_starred
                              ? "text-highlight opacity-100"
                              : "text-subtle-foreground opacity-40 hover:text-highlight hover:opacity-100 group-hover:opacity-80",
                          )}
                          title={doc.is_starred ? "取消星标" : "星标收藏"}
                          aria-label={doc.is_starred ? "取消星标" : "星标收藏"}
                        >
                          <Star
                            className="size-3.5"
                            strokeWidth={1.75}
                            fill={doc.is_starred ? "currentColor" : "none"}
                          />
                        </button>
                      </div>

                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <span className="truncate font-serif text-[16px] font-semibold leading-snug text-foreground">
                            {doc.title}
                          </span>
                          {doc.parse_status !== "ready" && (
                            <Badge variant={parseBadgeVariant(doc.parse_status)}>
                              {PARSE_STATUS_LABELS[doc.parse_status] ?? doc.parse_status}
                            </Badge>
                          )}
                        </div>

                        <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[12px] text-muted-foreground">
                          {metaParts.length > 0 && (
                            <span className="tabular-nums">{metaParts.join(" · ")}</span>
                          )}
                          {doc.citation_key && (
                            <span className="font-mono text-[11px] text-subtle-foreground">
                              {doc.citation_key}
                            </span>
                          )}
                        </div>

                        {doc.ai_brief_zh && (
                          <p className="mt-1.5 line-clamp-2 max-w-[72ch] text-[13px] leading-relaxed text-muted-foreground">
                            {doc.ai_brief_zh}
                          </p>
                        )}
                      </div>
                    </div>

                    {/* Row Actions — Aligned Status Pill + Uniform Ghost Icon Actions */}
                    <div
                      className="flex shrink-0 items-center gap-2 pt-0.5"
                      onClick={(e) => e.stopPropagation()}
                    >
                      {nav.kind === "trash" ? (
                        <div className="flex items-center gap-1">
                          <Link
                            to={`/reader/${doc.id}`}
                            className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-[12px] font-medium text-foreground transition-colors duration-150 hover:bg-muted"
                          >
                            <FileText className="size-3.5 opacity-75" strokeWidth={1.75} />
                            阅读
                          </Link>
                          <Button
                            variant="ghost"
                            size="sm"
                            className="h-7 px-2 text-[12px]"
                            onClick={() =>
                              lifecycleMutation.mutate({ docId: doc.id, op: "restore" })
                            }
                          >
                            <RotateCcw className="size-3.5 opacity-75" strokeWidth={1.75} />
                            恢复
                          </Button>
                          <Button
                            variant="ghost"
                            size="sm"
                            className="h-7 px-2 text-[12px] text-destructive hover:bg-destructive/10 hover:text-destructive"
                            onClick={() => void openDeleteImpact(doc.id)}
                          >
                            <Trash2 className="size-3.5" strokeWidth={1.75} />
                            彻底删除
                          </Button>
                        </div>
                      ) : (
                        <>
                          {renderStatusPill(doc)}
                          {renderIconActionCluster(doc, inspected)}
                        </>
                      )}
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </div>
      </main>

      {/* Floating Bottom Batch Action Dock — Ergonomic & Zero Layout Shift */}
      {visibleSelectedDocIds.length > 0 && (
        <div className="animate-slide-up-in absolute bottom-5 left-1/2 z-30 flex -translate-x-1/2 items-center gap-1.5 rounded-lg border border-border-strong bg-card/95 px-3 py-1.5 text-[12px] shadow-popover backdrop-blur-xs">
          <span className="tabular-nums pr-1.5 text-muted-foreground">
            已选 <strong className="font-semibold text-foreground">{visibleSelectedDocIds.length}</strong> 篇
          </span>
          <div className="h-4 w-px bg-border" />
          <Button
            variant="ghost"
            size="sm"
            className="h-7 px-2 text-[12px]"
            onClick={() => void handleExportCitations(visibleSelectedDocIds, "bibtex")}
          >
            <Copy className="size-3.5" strokeWidth={1.75} />
            导出引用
          </Button>
          {nav.kind === "trash" ? (
            <Button
              variant="ghost"
              size="sm"
              className="h-7 px-2 text-[12px]"
              onClick={() => void handleBatchLifecycle("restore")}
            >
              <RotateCcw className="size-3.5" strokeWidth={1.75} />
              恢复
            </Button>
          ) : (
            <>
              <Button
                variant="ghost"
                size="sm"
                className="h-7 px-2 text-[12px]"
                onClick={() =>
                  void handleBatchLifecycle(nav.kind === "archived" ? "unarchive" : "archive")
                }
              >
                {nav.kind === "archived" ? (
                  <ArchiveRestore className="size-3.5" strokeWidth={1.75} />
                ) : (
                  <Archive className="size-3.5" strokeWidth={1.75} />
                )}
                {nav.kind === "archived" ? "取消归档" : "归档"}
              </Button>
              <Button
                variant="ghost"
                size="sm"
                className="h-7 px-2 text-[12px] text-destructive hover:bg-destructive/10 hover:text-destructive"
                onClick={() => void handleBatchLifecycle("trash")}
              >
                <Trash2 className="size-3.5" strokeWidth={1.75} />
                移入回收站
              </Button>
            </>
          )}
          <div className="h-4 w-px bg-border" />
          <Button
            variant="ghost"
            size="icon-sm"
            className="size-6 text-subtle-foreground hover:text-foreground"
            onClick={() => setSelectedDocIds([])}
            title="取消选择"
            aria-label="取消选择"
          >
            <X className="size-3.5" strokeWidth={1.75} />
          </Button>
        </div>
      )}

      {/* Floating Error Toast — Zero Layout Shift */}
      {(uploadError || actionError) && (
        <div
          role="alert"
          className="animate-popover-in absolute right-5 bottom-5 z-30 flex items-center gap-2 rounded-lg border border-destructive/30 bg-card px-3 py-2 text-[12px] text-destructive shadow-popover"
        >
          <span>{uploadError ?? actionError}</span>
          <button
            type="button"
            onClick={() => {
              setUploadError(null);
              setActionError(null);
            }}
            className="cursor-pointer rounded p-0.5 hover:bg-destructive/10"
            aria-label="关闭错误提示"
          >
            <X className="size-3.5" strokeWidth={1.75} />
          </button>
        </div>
      )}
      </div>

      {/* Optional Right Column: Paper Inspector (3-column mode, Resizable) */}
      {inspectedDocId && !agentDrawerOpen && (
        <>
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label="调节右侧详情栏宽度"
            onMouseDown={(e) => startResize("right", e)}
            className="group relative w-px shrink-0 cursor-col-resize bg-border before:absolute before:inset-y-0 before:-right-1.5 before:-left-1.5 before:z-10 before:content-['']"
          >
            <span
              aria-hidden="true"
              className={cn(
                "pointer-events-none absolute top-1/2 left-1/2 z-20 h-9 w-[5px] -translate-x-1/2 -translate-y-1/2 rounded-full transition-opacity duration-150",
                resizingEdge === "right"
                  ? "bg-foreground/55 opacity-100"
                  : "bg-border-strong opacity-0 group-hover:opacity-100",
              )}
            />
          </div>
          <aside
            ref={rightAsideRef}
            style={{ width: `${rightPaneWidth}px` }}
            className="flex shrink-0 flex-col bg-card"
          >
            <PaperInspectorPanel
              docId={inspectedDocId}
              mode="inspector"
              onClose={() => setInspectedDocId(null)}
              onExportCitation={(id) => void handleExportCitations([id], "bibtex")}
            />
          </aside>
        </>
      )}

      {/* Optional Global Library Agent Drawer (Resizable) */}
      {agentDrawerOpen && (
        <>
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label="调节右侧问答栏宽度"
            onMouseDown={(e) => startResize("right", e)}
            className="group relative w-px shrink-0 cursor-col-resize bg-border before:absolute before:inset-y-0 before:-right-1.5 before:-left-1.5 before:z-10 before:content-['']"
          >
            <span
              aria-hidden="true"
              className={cn(
                "pointer-events-none absolute top-1/2 left-1/2 z-20 h-9 w-[5px] -translate-x-1/2 -translate-y-1/2 rounded-full transition-opacity duration-150",
                resizingEdge === "right"
                  ? "bg-foreground/55 opacity-100"
                  : "bg-border-strong opacity-0 group-hover:opacity-100",
              )}
            />
          </div>
          <aside
            ref={rightAsideRef}
            style={{ width: `${rightPaneWidth}px` }}
            className="flex shrink-0 flex-col bg-card"
          >
          <div className="flex h-9 items-center justify-between border-b border-border bg-surface px-3 text-[12px] font-medium text-foreground">
            <span>文献库问答</span>
            <Button
              variant="ghost"
              size="icon-sm"
              className="size-6"
              onClick={() => setAgentDrawerOpen(false)}
              aria-label="关闭文献库问答"
            >
              <X className="size-3.5" strokeWidth={1.75} />
            </Button>
          </div>
          <div className="flex-1 overflow-hidden">
            <ChatWorkspace scopeType="library" aiReady={Boolean(auth?.ai_ready)} />
          </div>
        </aside>
        </>
      )}

      {/* arXiv Modal */}
      {arxivModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-foreground/25 p-4 backdrop-blur-[1px]">
          <Card className="w-full max-w-lg p-5 shadow-popover">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-[15px] font-semibold text-foreground">通过 arXiv 导入文献</h2>
              <Button
                variant="ghost"
                size="icon-sm"
                onClick={() => setArxivModalOpen(false)}
                aria-label="关闭"
              >
                <X className="size-4" strokeWidth={1.75} />
              </Button>
            </div>
            <form onSubmit={handleArxivSubmit} className="space-y-3">
              <textarea
                rows={4}
                value={arxivText}
                onChange={(e) => setArxivText(e.target.value)}
                placeholder="每行一条，例如：2304.01234 或 https://arxiv.org/abs/2304.01234"
                className="w-full rounded-md border border-border bg-background p-2.5 text-[13px] text-foreground placeholder:text-subtle-foreground focus-visible:border-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/20"
              />
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={() => setArxivModalOpen(false)}
                >
                  取消
                </Button>
                <Button type="submit" variant="primary" size="sm" disabled={arxivMutation.isPending}>
                  开始导入
                </Button>
              </div>
            </form>
          </Card>
        </div>
      )}

      {/* Citation Export Modal */}
      {citationModal.open && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-foreground/25 p-4 backdrop-blur-[1px]">
          <Card className="w-full max-w-xl p-5 shadow-popover">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-[15px] font-semibold text-foreground">导出参考文献引用</h2>
              <Button
                variant="ghost"
                size="icon-sm"
                onClick={() => setCitationModal((prev) => ({ ...prev, open: false }))}
                aria-label="关闭"
              >
                <X className="size-4" strokeWidth={1.75} />
              </Button>
            </div>
            <div className="mb-3 flex flex-wrap gap-1">
              {(["bibtex", "citation_key", "latex_cite", "gbt7714", "ieee"] as const).map((fmt) => (
                <Button
                  key={fmt}
                  size="sm"
                  variant={citationModal.format === fmt ? "primary" : "secondary"}
                  className="h-7 text-[11px]"
                  onClick={() => void handleExportCitations(citationModal.docIds, fmt)}
                >
                  {fmt}
                </Button>
              ))}
            </div>
            <pre className="max-h-64 overflow-auto rounded-md border border-border bg-surface p-3 font-mono text-[12px] text-foreground">
              {citationModal.content}
            </pre>
            <div className="mt-3 flex justify-end gap-2">
              <Button
                variant="primary"
                size="sm"
                onClick={() => {
                  void navigator.clipboard?.writeText(citationModal.content);
                  setCopiedCitation(true);
                  window.setTimeout(() => setCopiedCitation(false), 1800);
                }}
              >
                {copiedCitation ? (
                  <>
                    <Check className="size-3.5" strokeWidth={1.75} />
                    已复制
                  </>
                ) : (
                  <>
                    <Copy className="size-3.5" strokeWidth={1.75} />
                    复制到剪贴板
                  </>
                )}
              </Button>
            </div>
          </Card>
        </div>
      )}

      {/* Custom Right-Click Context Menu */}
      {contextMenu && (
        <div
          ref={contextMenuRef}
          role="menu"
          style={{ left: `${contextMenu.x}px`, top: `${contextMenu.y}px` }}
          className="animate-popover-in fixed z-50 w-48 rounded-lg border border-border bg-card p-1 text-[12px] text-foreground shadow-popover"
        >
          {contextMenu.kind === "doc" ? (
            <>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  const id = contextMenu.doc.id;
                  setContextMenu(null);
                  void navigate(`/reader/${id}`);
                }}
                className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left transition-colors hover:bg-muted"
              >
                <FileText className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
                阅读原文
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setAgentDrawerOpen(false);
                  setInspectedDocId(contextMenu.doc.id);
                  setContextMenu(null);
                }}
                className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left transition-colors hover:bg-muted"
              >
                <PanelRightOpen className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
                右侧查看详情
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  const id = contextMenu.doc.id;
                  setContextMenu(null);
                  void navigate(`/papers/${id}`);
                }}
                className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left transition-colors hover:bg-muted"
              >
                <Maximize2 className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
                全页打开详情
              </button>
              <div className="my-1 h-px bg-border" />
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  patchDocMutation.mutate({
                    docId: contextMenu.doc.id,
                    patch: { is_starred: !contextMenu.doc.is_starred },
                  });
                  setContextMenu(null);
                }}
                className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left transition-colors hover:bg-muted"
              >
                <Star
                  className={cn(
                    "size-3.5",
                    contextMenu.doc.is_starred ? "text-highlight" : "text-muted-foreground",
                  )}
                  strokeWidth={1.75}
                  fill={contextMenu.doc.is_starred ? "currentColor" : "none"}
                />
                {contextMenu.doc.is_starred ? "取消星标" : "星标收藏"}
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  const nextStatus = contextMenu.doc.read_status === "read" ? "reading" : "read";
                  patchDocMutation.mutate({
                    docId: contextMenu.doc.id,
                    patch: { read_status: nextStatus },
                  });
                  setContextMenu(null);
                }}
                className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left transition-colors hover:bg-muted"
              >
                <Check className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
                {contextMenu.doc.read_status === "read" ? "标记为在读" : "标记为已读"}
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  const id = contextMenu.doc.id;
                  setContextMenu(null);
                  void handleExportCitations([id], "bibtex");
                }}
                className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left transition-colors hover:bg-muted"
              >
                <Copy className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
                导出引用
              </button>
              <div className="my-1 h-px bg-border" />
              {nav.kind === "trash" ? (
                <>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      lifecycleMutation.mutate({ docId: contextMenu.doc.id, op: "restore" });
                      setContextMenu(null);
                    }}
                    className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left transition-colors hover:bg-muted"
                  >
                    <RotateCcw className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
                    恢复文献
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      const id = contextMenu.doc.id;
                      setContextMenu(null);
                      void openDeleteImpact(id);
                    }}
                    className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-destructive transition-colors hover:bg-destructive/10"
                  >
                    <Trash2 className="size-3.5" strokeWidth={1.75} />
                    彻底删除
                  </button>
                </>
              ) : (
                <>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      lifecycleMutation.mutate({
                        docId: contextMenu.doc.id,
                        op: contextMenu.doc.is_archived ? "unarchive" : "archive",
                      });
                      setContextMenu(null);
                    }}
                    className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left transition-colors hover:bg-muted"
                  >
                    {contextMenu.doc.is_archived ? (
                      <ArchiveRestore className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
                    ) : (
                      <Archive className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
                    )}
                    {contextMenu.doc.is_archived ? "取消归档" : "归档"}
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      lifecycleMutation.mutate({ docId: contextMenu.doc.id, op: "trash" });
                      setContextMenu(null);
                    }}
                    className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-destructive transition-colors hover:bg-destructive/10"
                  >
                    <Trash2 className="size-3.5" strokeWidth={1.75} />
                    移入回收站
                  </button>
                </>
              )}
            </>
          ) : contextMenu.kind === "folder" ? (
            <>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  const id = contextMenu.folder.id;
                  setContextMenu(null);
                  setCollapsedFolderIds((prev) => ({ ...prev, [id]: false }));
                  setCreatingSection("folder");
                  setCreatingFolderParentId(id);
                  setNewFolderName("");
                }}
                className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left transition-colors hover:bg-muted"
              >
                <FolderPlus className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
                新建子文件夹
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  const folder = contextMenu.folder;
                  setContextMenu(null);
                  setRenamingFolderId(folder.id);
                  setRenameFolderName(folder.name);
                }}
                className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left transition-colors hover:bg-muted"
              >
                <Pencil className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
                重命名
              </button>
              {contextMenu.folder.parent_id && (
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    moveFolderMutation.mutate({ folderId: contextMenu.folder.id, parentId: null });
                    setContextMenu(null);
                  }}
                  className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left transition-colors hover:bg-muted"
                >
                  <ArrowUpToLine className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
                  移至顶层
                </button>
              )}
              <div className="my-1 h-px bg-border" />
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  deleteFolderMutation.mutate(contextMenu.folder.id);
                  setContextMenu(null);
                }}
                className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-destructive transition-colors hover:bg-destructive/10"
              >
                <Trash2 className="size-3.5" strokeWidth={1.75} />
                删除文件夹
              </button>
            </>
          ) : (
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                deleteTagMutation.mutate(contextMenu.tag.id);
                setContextMenu(null);
              }}
              className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-destructive transition-colors hover:bg-destructive/10"
            >
              <Trash2 className="size-3.5" strokeWidth={1.75} />
              删除标签
            </button>
          )}
        </div>
      )}

      {/* Purge Delete Impact Modal */}
      {purgeTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-foreground/25 p-4 backdrop-blur-[1px]">
          <Card className="w-full max-w-md p-5 shadow-popover">
            <h2 className="mb-2 text-[15px] font-semibold text-destructive">
              确认彻底删除《{purgeTarget.title}》？
            </h2>
            <p className="mb-3 text-[12px] text-muted-foreground">
              彻底删除不可恢复，将同步清理原件 PDF、索引与以下关联内容：
            </p>
            <ul className="mb-4 space-y-1 rounded-md bg-surface p-3 text-[12px] text-foreground">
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
