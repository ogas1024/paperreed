import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  BookOpen,
  Copy,
  FileText,
  Plus,
  Save,
  Sparkles,
  Trash2,
} from "lucide-react";
import { Link, useNavigate, useParams } from "react-router";
import { useAuthMe } from "@/features/auth/useAuth";
import { ChatWorkspace } from "@/features/chat/ChatWorkspace";
import { NoteEditorPane } from "@/features/notes/NoteEditorPane";
import { apiClient } from "@/shared/api/client";
import { Badge, Button, Card } from "@/shared/ui";
import { useWorkspaceStore } from "@/shared/workspace/store";

export function ProjectPage() {
  const { projectId = "" } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const authQuery = useAuthMe(true);
  const aiReady = authQuery.data?.ai_ready ?? false;
  const openTab = useWorkspaceStore((s) => s.openTab);
  const closeTab = useWorkspaceStore((s) => s.closeTab);

  const [instructions, setInstructions] = useState("");
  const [nameDraft, setNameDraft] = useState("");
  const [selectedMemberIds, setSelectedMemberIds] = useState<string[]>([]);
  const [rightTab, setRightTab] = useState<"chat" | "notes">("chat");
  const [addDocId, setAddDocId] = useState("");
  const [recommendTopic, setRecommendTopic] = useState("");
  const [citationText, setCitationText] = useState<string | null>(null);

  const detailQuery = useQuery({
    queryKey: ["project-detail", projectId],
    enabled: Boolean(projectId),
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/projects/{project_id}", {
        params: { path: { project_id: projectId } },
      });
      if (error || !data) throw new Error("项目不存在");
      return data;
    },
  });

  const allDocsQuery = useQuery({
    queryKey: ["documents-for-project-add"],
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/documents", {
        params: { query: { limit: 100 } },
      });
      if (error || !data) return [];
      return data.items;
    },
  });

  useEffect(() => {
    if (detailQuery.data) {
      const p = detailQuery.data.project;
      setNameDraft(p.name);
      setInstructions(p.instructions_md);
      setSelectedMemberIds(
        (detailQuery.data.members ?? []).filter((m) => !m.is_trashed).map((m) => m.doc_id),
      );
      openTab({
        tabId: `project:${p.id}`,
        route: `/projects/${p.id}`,
        title: `项目: ${p.name}`,
        kind: "project",
      });
    }
  }, [detailQuery.data, openTab]);

  const updateProjectMutation = useMutation({
    mutationFn: async () => {
      const { data, error } = await apiClient.PATCH("/api/v1/projects/{project_id}", {
        params: { path: { project_id: projectId } },
        body: { name: nameDraft.trim() || undefined, instructions_md: instructions },
      });
      if (error || !data) throw new Error("保存项目失败");
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["project-detail", projectId] });
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
  });

  const setMembersMutation = useMutation({
    mutationFn: async (docIds: string[]) => {
      const { data, error } = await apiClient.PUT("/api/v1/projects/{project_id}/documents", {
        params: { path: { project_id: projectId } },
        body: {
          members: docIds.map((id) => ({ doc_id: id, citation_role: "research_material" as const })),
        },
      });
      if (error || !data) throw new Error("更新项目文献失败");
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["project-detail", projectId] });
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
  });

  const recommendMutation = useMutation({
    mutationFn: async () => {
      const { data, error } = await apiClient.POST(
        "/api/v1/projects/{project_id}/recommendations",
        {
          params: { path: { project_id: projectId } },
          body: { topic: recommendTopic.trim() || undefined, top_k: 5 },
        },
      );
      if (error || !data) throw new Error("推荐候选论文失败");
      return data;
    },
  });

  const exportBibMutation = useMutation({
    mutationFn: async () => {
      const { data, error } = await apiClient.POST("/api/v1/citations/export", {
        body: { project_id: projectId, format: "bibtex" },
      });
      if (error || !data) throw new Error("导出 BibTeX 失败");
      return data.content;
    },
    onSuccess: (content) => {
      setCitationText(content);
    },
  });

  const deleteProjectMutation = useMutation({
    mutationFn: async () => {
      await apiClient.DELETE("/api/v1/projects/{project_id}", {
        params: { path: { project_id: projectId } },
      });
    },
    onSuccess: () => {
      closeTab(`project:${projectId}`);
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
      void navigate("/library");
    },
  });

  if (detailQuery.isPending) {
    return (
      <div className="flex flex-1 items-center justify-center text-[13px] text-muted-foreground">
        正在加载研究项目...
      </div>
    );
  }

  if (detailQuery.isError || !detailQuery.data) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-2 text-[13px]">
        <p className="text-destructive">研究项目不存在或无权访问。</p>
        <Link to="/library" className="text-primary hover:underline">
          返回文献库
        </Link>
      </div>
    );
  }

  const { project } = detailQuery.data;
  const members = detailQuery.data.members ?? [];
  const memberIdSet = new Set(members.map((m) => m.doc_id));
  const availableToAdd = (allDocsQuery.data ?? []).filter((d) => !memberIdSet.has(d.id));

  function handleAddDoc(did: string) {
    if (!did) return;
    const next = [...members.map((m) => m.doc_id), did];
    setMembersMutation.mutate(next);
    setAddDocId("");
  }

  function handleRemoveDoc(did: string) {
    setMembersMutation.mutate(members.map((m) => m.doc_id).filter((id) => id !== did));
  }

  return (
    <div className="flex flex-1 flex-col overflow-hidden bg-background">
      {/* Top project toolbar */}
      <div className="flex h-11 shrink-0 items-center justify-between border-b border-border bg-surface px-4">
        <div className="flex items-center gap-2">
          <input
            value={nameDraft}
            onChange={(e) => setNameDraft(e.target.value)}
            className="h-7 rounded border border-transparent bg-transparent px-1.5 font-serif text-[17px] font-semibold text-foreground hover:border-border focus:border-primary focus:bg-card focus:outline-none"
          />
          <Badge variant="neutral" className="font-mono text-[11px]">
            {members.length} 篇文献
          </Badge>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            onClick={() => exportBibMutation.mutate()}
            disabled={exportBibMutation.isPending}
          >
            <Copy className="size-3.5" />
            导出 BibTeX
          </Button>
          <Button
            size="sm"
            onClick={() => updateProjectMutation.mutate()}
            disabled={updateProjectMutation.isPending}
          >
            <Save className="size-3.5" />
            保存项目
          </Button>
          <Button
            variant="ghost"
            size="sm"
            className="text-destructive"
            onClick={() => {
              if (window.confirm("确定删除该项目？个人文献库中的论文原件不会被删除。")) {
                deleteProjectMutation.mutate();
              }
            }}
          >
            <Trash2 className="size-3.5" />
          </Button>
        </div>
      </div>

      {/* Main split layout */}
      <div className="grid flex-1 grid-cols-12 overflow-hidden">
        {/* Left: Instructions + Member papers + Recommendations */}
        <div className="col-span-5 flex flex-col gap-4 overflow-y-auto border-r border-border p-4">
          <Card className="p-3">
            <h2 className="mb-1.5 text-[13px] font-semibold text-foreground">
              研究指令（Project Instructions）
            </h2>
            <textarea
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              rows={4}
              placeholder="输入项目研究背景、对比维度与回答偏好（将自动注入项目 Agent 对话）..."
              className="w-full rounded-md border border-border bg-background p-2 text-[12px] leading-relaxed focus:border-primary focus:outline-none"
            />
          </Card>

          <Card className="p-3">
            <div className="mb-2 flex items-center justify-between">
              <h2 className="text-[13px] font-semibold text-foreground">项目文献集</h2>
              <div className="flex items-center gap-1">
                <select
                  value={addDocId}
                  onChange={(e) => setAddDocId(e.target.value)}
                  className="h-7 max-w-[180px] rounded border border-border bg-card px-1.5 text-[11px]"
                >
                  <option value="">从个人库添加...</option>
                  {availableToAdd.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.title}
                    </option>
                  ))}
                </select>
                <Button
                  size="sm"
                  variant="secondary"
                  className="h-7 px-2 text-[11px]"
                  disabled={!addDocId}
                  onClick={() => handleAddDoc(addDocId)}
                >
                  <Plus className="size-3" />
                </Button>
              </div>
            </div>

            {members.length === 0 ? (
              <p className="text-[12px] text-muted-foreground">
                尚未关联文献，可从个人库添加或点击下方推荐候选论文。
              </p>
            ) : (
              <ul className="space-y-2">
                {members.map((m) => {
                  const checked = selectedMemberIds.includes(m.doc_id);
                  return (
                    <li
                      key={m.doc_id}
                      className="rounded-md border border-border bg-background p-2.5 text-[12px]"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <label className="flex min-w-0 flex-1 items-start gap-2">
                          <input
                            type="checkbox"
                            disabled={m.is_trashed}
                            checked={checked && !m.is_trashed}
                            onChange={(e) =>
                              setSelectedMemberIds((prev) =>
                                e.target.checked
                                  ? [...prev, m.doc_id]
                                  : prev.filter((id) => id !== m.doc_id),
                              )
                            }
                            className="mt-0.5"
                          />
                          <div className="min-w-0 flex-1">
                            <div className="font-medium text-foreground">{m.title}</div>
                            <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                              {m.year && <span>{m.year}</span>}
                              {m.venue && <span>{m.venue}</span>}
                              <span className="font-mono">{m.citation_key}</span>
                              {m.is_trashed && (
                                <Badge variant="warning" className="text-[10px]">
                                  <AlertTriangle className="mr-0.5 size-2.5" />
                                  来源位于回收站
                                </Badge>
                              )}
                            </div>
                          </div>
                        </label>
                        <div className="flex shrink-0 items-center gap-1">
                          <Link
                            to={`/reader/${m.doc_id}?projectId=${project.id}`}
                            className="rounded p-1 text-primary hover:bg-muted"
                            title="在项目上下文中精读"
                          >
                            <BookOpen className="size-3.5" />
                          </Link>
                          <button
                            type="button"
                            onClick={() => handleRemoveDoc(m.doc_id)}
                            className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-destructive"
                            title="从项目移除（不删个人库原件）"
                          >
                            <Trash2 className="size-3.5" />
                          </button>
                        </div>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </Card>

          {/* Explicit Library Recommendation */}
          <Card className="p-3">
            <h2 className="mb-1.5 flex items-center gap-1.5 text-[13px] font-semibold text-foreground">
              <Sparkles className="size-3.5 text-primary" />
              从个人库推荐候选论文
            </h2>
            <div className="flex items-center gap-1.5">
              <input
                value={recommendTopic}
                onChange={(e) => setRecommendTopic(e.target.value)}
                placeholder="可选：补充推荐主题关键词..."
                className="h-7 flex-1 rounded-md border border-border bg-card px-2 text-[12px]"
              />
              <Button
                size="sm"
                variant="secondary"
                className="h-7 text-[11px]"
                disabled={recommendMutation.isPending}
                onClick={() => recommendMutation.mutate()}
              >
                推荐候选
              </Button>
            </div>
            {recommendMutation.data && (
              <div className="mt-2 space-y-1.5">
                {(recommendMutation.data.candidates ?? []).length === 0 ? (
                  <p className="text-[12px] text-muted-foreground">暂无新的未入项候选文献。</p>
                ) : (
                  (recommendMutation.data.candidates ?? []).map((cand) => (
                    <div
                      key={cand.doc_id}
                      className="flex items-start justify-between gap-2 rounded border border-border bg-background p-2 text-[12px]"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="font-medium text-foreground">{cand.title}</div>
                        <div className="text-[11px] text-muted-foreground">{cand.rationale}</div>
                      </div>
                      <Button
                        size="sm"
                        variant="secondary"
                        className="h-6 shrink-0 px-2 text-[11px]"
                        onClick={() => handleAddDoc(cand.doc_id)}
                      >
                        加入项目
                      </Button>
                    </div>
                  ))
                )}
              </div>
            )}
          </Card>

          {citationText !== null && (
            <Card className="p-3">
              <div className="mb-1 flex items-center justify-between text-[12px] font-medium">
                <span>项目 BibTeX 导出</span>
                <button
                  type="button"
                  onClick={() => setCitationText(null)}
                  className="text-muted-foreground hover:text-foreground"
                >
                  关闭
                </button>
              </div>
              <pre className="max-h-40 overflow-auto rounded bg-surface p-2 font-mono text-[11px]">
                {citationText || "% 当前项目无可用文献"}
              </pre>
            </Card>
          )}
        </div>

        {/* Right: Project Chat & Project Notes */}
        <div className="col-span-7 flex flex-col overflow-hidden">
          <div className="flex h-9 shrink-0 items-center gap-1 border-b border-border bg-surface px-3">
            <button
              type="button"
              onClick={() => setRightTab("chat")}
              className={`rounded px-2.5 py-1 text-[12px] font-medium ${
                rightTab === "chat"
                  ? "bg-card text-foreground border border-border"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              项目多文献 Chat
            </button>
            <button
              type="button"
              onClick={() => setRightTab("notes")}
              className={`inline-flex items-center gap-1 rounded px-2.5 py-1 text-[12px] font-medium ${
                rightTab === "notes"
                  ? "bg-card text-foreground border border-border"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              <FileText className="size-3.5" />
              项目专属笔记
            </button>
          </div>
          <div className="flex-1 overflow-hidden">
            {rightTab === "chat" ? (
              <ChatWorkspace
                scopeType="project"
                projectId={project.id}
                defaultAllowedDocIds={selectedMemberIds}
                aiReady={aiReady}
              />
            ) : (
              <NoteEditorPane scopeType="project" projectId={project.id} />
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
