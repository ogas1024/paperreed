import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Download,
  Pencil,
  RefreshCw,
  Save,
  Sparkles,
  X,
} from "lucide-react";
import { Link } from "react-router";
import { apiClient } from "@/shared/api/client";
import { MarkdownRenderer } from "@/shared/markdown/MarkdownRenderer";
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

interface SummaryCardProps {
  docId: string;
  canGenerate: boolean;
}

export function SummaryCard({ docId, canGenerate }: SummaryCardProps) {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [abstractMd, setAbstractMd] = useState("");
  const [keywordsText, setKeywordsText] = useState("");
  const [contributionsMd, setContributionsMd] = useState("");
  const [methodMd, setMethodMd] = useState("");
  const [experimentsMd, setExperimentsMd] = useState("");
  const [takeawaysMd, setTakeawaysMd] = useState("");
  const [feedback, setFeedback] = useState<string | null>(null);
  const [showOverwriteModal, setShowOverwriteModal] = useState(false);

  const summaryQuery = useQuery({
    queryKey: ["document", docId, "summary"],
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/documents/{doc_id}/summary", {
        params: { path: { doc_id: docId } },
      });
      if (error || !data) throw new Error("无法加载 AI 速览");
      return data;
    },
  });

  useEffect(() => {
    const s = summaryQuery.data;
    if (!s) return;
    setAbstractMd(s.abstract_md);
    setKeywordsText((s.keywords ?? []).join(", "));
    setContributionsMd(s.contributions_md);
    setMethodMd(s.method_md);
    setExperimentsMd(s.experiments_md);
    setTakeawaysMd(s.takeaways_md);
  }, [summaryQuery.data]);

  const saveMutation = useMutation({
    mutationFn: async () => {
      const rev = summaryQuery.data?.revision ?? 0;
      const { data, error } = await apiClient.PUT("/api/v1/documents/{doc_id}/summary", {
        params: {
          path: { doc_id: docId },
          header: { "If-Match": String(rev) },
        },
        body: {
          abstract_md: abstractMd,
          keywords: keywordsText
            .split(/[,，]/)
            .map((k) => k.trim())
            .filter(Boolean),
          contributions_md: contributionsMd,
          method_md: methodMd,
          experiments_md: experimentsMd,
          takeaways_md: takeawaysMd,
        },
      });
      if (error || !data) throw new Error("保存速览修订失败");
      return data;
    },
    onSuccess: () => {
      setEditing(false);
      setFeedback("人工修订已保存（已开启防覆盖保护）");
      void queryClient.invalidateQueries({ queryKey: ["document", docId, "summary"] });
    },
    onError: (err: Error) => setFeedback(err.message),
  });

  const regenMutation = useMutation({
    mutationFn: async (forceOverwrite: boolean) => {
      const rev = summaryQuery.data?.revision ?? 0;
      const { data, error, response } = await apiClient.POST(
        "/api/v1/documents/{doc_id}/summary/regenerate",
        {
          params: {
            path: { doc_id: docId },
            header: { "If-Match": String(rev) },
          },
          body: { force_overwrite: forceOverwrite },
        },
      );
      if (response.status === 409) {
        throw new Error("MANUALLY_EDITED");
      }
      if (error || !data) {
        throw new Error("触发速览生成失败（请确认已配置快档/强档模型且文献已完成解析）");
      }
      return data;
    },
    onSuccess: () => {
      setShowOverwriteModal(false);
      setFeedback("已提交 AI 速览生成任务，可在任务中心查看进度。");
      void queryClient.invalidateQueries({ queryKey: ["tasks"] });
      void queryClient.invalidateQueries({ queryKey: ["document", docId] });
      void queryClient.invalidateQueries({ queryKey: ["document", docId, "summary"] });
    },
    onError: (err: Error) => {
      if (err.message === "MANUALLY_EDITED") {
        setShowOverwriteModal(true);
      } else {
        setFeedback(err.message);
      }
    },
  });

  const summary = summaryQuery.data;

  function handleRegenerateClick() {
    setFeedback(null);
    if (summary?.is_manually_edited) {
      setShowOverwriteModal(true);
      return;
    }
    regenMutation.mutate(false);
  }

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <CardTitle className="font-serif text-[20px]">AI 结构化阅读速览</CardTitle>
            {summary?.is_manually_edited && (
              <Badge variant="warning" className="text-[11px]">
                含人工修订（防覆盖保护）
              </Badge>
            )}
            {summary?.source_revision_stale && (
              <Badge variant="neutral" className="text-[11px]">
                解析已升级，可重新生成
              </Badge>
            )}
          </div>
          <CardDescription>
            五模块结构化总结（摘要 / 关键词 / 核心贡献 / 方法概述 / 实验结果）与独立个性化借鉴（Takeaways）。
          </CardDescription>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {summary?.exists && (
            <a
              href={`/api/v1/documents/${docId}/summary/export`}
              className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border bg-card px-3 text-[12px] font-medium text-foreground hover:bg-muted"
            >
              <Download className="size-3.5" />
              导出 Markdown
            </a>
          )}
          <Button
            size="sm"
            variant="secondary"
            onClick={() => setEditing((v) => !v)}
          >
            {editing ? <X className="size-3.5" /> : <Pencil className="size-3.5" />}
            {editing ? "取消编辑" : "编辑速览"}
          </Button>
          <Button
            size="sm"
            disabled={!canGenerate || regenMutation.isPending}
            onClick={handleRegenerateClick}
          >
            {summary?.exists ? (
              <RefreshCw className="size-3.5" />
            ) : (
              <Sparkles className="size-3.5" />
            )}
            {summary?.exists ? "重新生成速览" : "生成 AI 速览"}
          </Button>
        </div>
      </CardHeader>

      <CardContent className="space-y-4">
        {feedback && (
          <p className="rounded-md border border-border bg-surface px-3 py-2 text-[12px] text-foreground">
            {feedback}
          </p>
        )}

        {editing ? (
          <div className="space-y-3">
            <label className="flex flex-col gap-1 text-[12px]">
              <span className="font-medium text-muted-foreground">关键词（逗号分隔）</span>
              <Input value={keywordsText} onChange={(e) => setKeywordsText(e.target.value)} />
            </label>
            {(
              [
                ["摘要", abstractMd, setAbstractMd],
                ["核心贡献", contributionsMd, setContributionsMd],
                ["方法概述", methodMd, setMethodMd],
                ["实验结果", experimentsMd, setExperimentsMd],
                ["个性化借鉴与思考（Takeaways）", takeawaysMd, setTakeawaysMd],
              ] as const
            ).map(([label, val, setter]) => (
              <label key={label} className="flex flex-col gap-1 text-[12px]">
                <span className="font-medium text-muted-foreground">{label}</span>
                <textarea
                  value={val}
                  onChange={(e) => setter(e.target.value)}
                  rows={3}
                  className="w-full rounded-md border border-border bg-card p-2.5 font-mono text-[12px] text-foreground focus:border-primary focus:outline-none"
                />
              </label>
            ))}
            <div className="flex justify-end gap-2">
              <Button size="sm" variant="secondary" onClick={() => setEditing(false)}>
                取消
              </Button>
              <Button
                size="sm"
                disabled={saveMutation.isPending}
                onClick={() => saveMutation.mutate()}
              >
                <Save className="size-3.5" />
                {saveMutation.isPending ? "保存中..." : "保存修订"}
              </Button>
            </div>
          </div>
        ) : !summary?.exists ? (
          <div className="rounded-lg border border-dashed border-border bg-background p-6 text-center text-[13px] text-muted-foreground">
            尚未生成 AI 结构化速览。可点击右上角「生成 AI 速览」，或点击「编辑速览」手动撰写。
          </div>
        ) : (
          <div className="space-y-4">
            {(summary.keywords ?? []).length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[12px] font-medium text-muted-foreground">关键词：</span>
                {(summary.keywords ?? []).map((kw) => (
                  <Badge key={kw} variant="neutral" className="text-[11px]">
                    {kw}
                  </Badge>
                ))}
              </div>
            )}

            {(
              [
                ["1. 摘要", summary.abstract_md],
                ["2. 核心贡献", summary.contributions_md],
                ["3. 方法概述", summary.method_md],
                ["4. 实验结果", summary.experiments_md],
                ["5. 个性化借鉴与思考（Takeaways）", summary.takeaways_md],
              ] as const
            ).map(([heading, content]) => (
              <section key={heading} className="rounded-md border border-border bg-background p-3.5">
                <h3 className="mb-1.5 font-serif text-[15px] font-semibold text-foreground">
                  {heading}
                </h3>
                <MarkdownRenderer content={content || "（暂无内容）"} />
              </section>
            ))}

            {(summary.citations ?? []).length > 0 && (
              <div className="rounded-md border border-border bg-surface p-3">
                <p className="mb-2 text-[12px] font-medium text-muted-foreground">原文出处依据</p>
                <div className="flex flex-wrap gap-1.5">
                  {(summary.citations ?? []).map((c, idx) => (
                    <Link
                      key={`${c.anchor_id ?? idx}`}
                      to={`/reader/${docId}?page=${c.page_no ?? 1}`}
                      className="inline-flex items-center gap-1 rounded-sm border border-border bg-card px-2 py-1 font-mono text-[11px] text-primary hover:bg-highlight-soft"
                      title={c.snippet}
                    >
                      <span>p.{c.page_no ?? "?"}</span>
                      {c.label && <span className="font-sans text-foreground">{c.label}</span>}
                    </Link>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </CardContent>

      {/* Overwrite Protection Confirmation Dialog (V05) */}
      {showOverwriteModal && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-foreground/20 p-4"
        >
          <div className="w-full max-w-md rounded-lg border border-border bg-card p-5 shadow-popover">
            <div className="flex items-start gap-2.5">
              <AlertTriangle className="mt-0.5 size-5 shrink-0 text-warning" />
              <div className="space-y-1.5">
                <h4 className="text-[15px] font-semibold text-foreground">
                  覆盖人工修订确认
                </h4>
                <p className="text-[13px] leading-relaxed text-muted-foreground">
                  当前 AI 速览包含您手动编辑过的修订内容。重新生成将会覆盖现有内容，是否继续？
                </p>
              </div>
            </div>
            <div className="mt-5 flex justify-end gap-2">
              <Button
                size="sm"
                variant="secondary"
                onClick={() => setShowOverwriteModal(false)}
              >
                取消并保留修订
              </Button>
              <Button
                size="sm"
                variant="destructive"
                disabled={regenMutation.isPending}
                onClick={() => regenMutation.mutate(true)}
              >
                确认覆盖重生成
              </Button>
            </div>
          </div>
        </div>
      )}
    </Card>
  );
}
