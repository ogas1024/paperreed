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
import { Badge, Button, Input } from "@/shared/ui";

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
      if (error || !data) throw new Error("无法加载速览");
      return data;
    },
  });

  useEffect(() => {
    setEditing(false);
    setFeedback(null);
  }, [docId]);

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
      if (error || !data) throw new Error("保存失败");
      return data;
    },
    onSuccess: () => {
      setEditing(false);
      setFeedback("已保存");
      void queryClient.invalidateQueries({ queryKey: ["document", docId, "summary"] });
      window.setTimeout(() => setFeedback(null), 2200);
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
        throw new Error("生成失败，请确认模型已就绪");
      }
      return data;
    },
    onSuccess: () => {
      setShowOverwriteModal(false);
      setFeedback("已开始生成，稍后刷新即可查看");
      void queryClient.invalidateQueries({ queryKey: ["tasks"] });
      void queryClient.invalidateQueries({ queryKey: ["document", docId] });
      void queryClient.invalidateQueries({ queryKey: ["document", docId, "summary"] });
      window.setTimeout(() => setFeedback(null), 2800);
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

  if (summaryQuery.isPending) {
    return (
      <div className="animate-pulse space-y-4 py-2">
        <div className="h-3.5 w-1/3 rounded bg-muted" />
        <div className="h-16 w-full rounded bg-muted/60" />
        <div className="h-3.5 w-1/4 rounded bg-muted" />
        <div className="h-20 w-full rounded bg-muted/60" />
      </div>
    );
  }

  return (
    <div className="relative space-y-4">
      {/* Action strip */}
      <div className="flex min-h-7 items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          {summary?.source_revision_stale && (
            <Badge variant="warning" className="text-[11px]">
              原文已更新
            </Badge>
          )}
        </div>

        <div className="flex items-center gap-1">
          {summary?.exists && (
            <a
              href={`/api/v1/documents/${docId}/summary/export`}
              className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-[12px] font-medium text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground"
            >
              <Download className="size-3.5" strokeWidth={1.75} />
              导出
            </a>
          )}
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setEditing((v) => !v)}
          >
            {editing ? (
              <X className="size-3.5" strokeWidth={1.75} />
            ) : (
              <Pencil className="size-3.5" strokeWidth={1.75} />
            )}
            {editing ? "取消" : "编辑"}
          </Button>
          <Button
            size="sm"
            variant={summary?.exists ? "secondary" : "primary"}
            disabled={!canGenerate || regenMutation.isPending}
            onClick={handleRegenerateClick}
          >
            {summary?.exists ? (
              <RefreshCw className="size-3.5" strokeWidth={1.75} />
            ) : (
              <Sparkles className="size-3.5" strokeWidth={1.75} />
            )}
            {summary?.exists ? "重新生成" : "生成速览"}
          </Button>
        </div>
      </div>

      {editing ? (
        <div className="space-y-3.5">
          <label className="block space-y-1">
            <span className="text-[12px] font-medium text-muted-foreground">关键词</span>
            <Input
              value={keywordsText}
              onChange={(e) => setKeywordsText(e.target.value)}
              placeholder="用逗号分隔"
            />
          </label>
          {(
            [
              ["摘要", abstractMd, setAbstractMd],
              ["核心贡献", contributionsMd, setContributionsMd],
              ["方法概述", methodMd, setMethodMd],
              ["实验结果", experimentsMd, setExperimentsMd],
              ["启发与借鉴", takeawaysMd, setTakeawaysMd],
            ] as const
          ).map(([label, val, setter]) => (
            <label key={label} className="block space-y-1">
              <span className="text-[12px] font-medium text-muted-foreground">{label}</span>
              <textarea
                value={val}
                onChange={(e) => setter(e.target.value)}
                rows={3}
                className="w-full rounded-md border border-border bg-background p-2.5 text-[13px] leading-relaxed text-foreground transition-colors focus:border-primary focus:bg-card focus:outline-none focus:ring-2 focus:ring-primary/15"
              />
            </label>
          ))}
          <div className="flex justify-end gap-2 pt-1">
            <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>
              取消
            </Button>
            <Button
              size="sm"
              variant="primary"
              disabled={saveMutation.isPending}
              onClick={() => saveMutation.mutate()}
            >
              <Save className="size-3.5" strokeWidth={1.75} />
              {saveMutation.isPending ? "保存中..." : "保存"}
            </Button>
          </div>
        </div>
      ) : !summary?.exists ? (
        <div className="py-12 text-center">
          <p className="text-[13px] text-muted-foreground">还没有速览内容</p>
          <div className="mt-3 flex items-center justify-center gap-2">
            <Button
              size="sm"
              variant="primary"
              disabled={!canGenerate || regenMutation.isPending}
              onClick={handleRegenerateClick}
            >
              <Sparkles className="size-3.5" strokeWidth={1.75} />
              生成 AI 速览
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setEditing(true)}>
              手动撰写
            </Button>
          </div>
        </div>
      ) : (
        <div className="space-y-5">
          {(summary.keywords ?? []).length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {(summary.keywords ?? []).map((kw) => (
                <Badge key={kw} variant="neutral" className="text-[11px]">
                  {kw}
                </Badge>
              ))}
            </div>
          )}

          {(
            [
              ["摘要", summary.abstract_md],
              ["核心贡献", summary.contributions_md],
              ["方法概述", summary.method_md],
              ["实验结果", summary.experiments_md],
              ["启发与借鉴", summary.takeaways_md],
            ] as const
          ).map(([heading, content]) =>
            content ? (
              <section key={heading} className="space-y-1.5">
                <h3 className="font-serif text-[14px] font-semibold text-foreground">{heading}</h3>
                <div className="text-[13px] leading-relaxed text-foreground/90">
                  <MarkdownRenderer content={content} />
                </div>
              </section>
            ) : null,
          )}

          {(summary.citations ?? []).length > 0 && (
            <div className="space-y-2 border-t border-border pt-4">
              <p className="text-[11px] font-medium text-subtle-foreground">引用出处</p>
              <div className="flex flex-wrap gap-1.5">
                {(summary.citations ?? []).map((c, idx) => (
                  <Link
                    key={`${c.anchor_id ?? idx}`}
                    to={`/reader/${docId}?page=${c.page_no ?? 1}`}
                    className="inline-flex items-center gap-1 rounded-md bg-surface px-2 py-0.5 font-mono text-[11px] text-foreground transition-colors duration-150 hover:bg-highlight-soft"
                    title={c.snippet}
                  >
                    <span>p.{c.page_no ?? "?"}</span>
                    {c.label && <span className="font-sans text-muted-foreground">{c.label}</span>}
                  </Link>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Floating Feedback Toast — Zero Layout Shift */}
      {feedback && (
        <div
          role="status"
          aria-live="polite"
          className="animate-popover-in pointer-events-none fixed bottom-5 left-1/2 z-40 -translate-x-1/2 rounded-full bg-primary px-3.5 py-1 text-[12px] font-medium text-primary-foreground shadow-popover"
        >
          {feedback}
        </div>
      )}

      {/* Overwrite Protection Confirmation Dialog */}
      {showOverwriteModal && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-foreground/25 p-4 backdrop-blur-[1px]"
        >
          <div className="w-full max-w-md rounded-lg border border-border bg-card p-5 shadow-popover">
            <div className="flex items-start gap-2.5">
              <AlertTriangle className="mt-0.5 size-5 shrink-0 text-warning" strokeWidth={1.75} />
              <div className="space-y-1.5">
                <h4 className="text-[15px] font-semibold text-foreground">覆盖现有速览？</h4>
                <p className="text-[13px] leading-relaxed text-muted-foreground">
                  当前速览包含手动修改的内容，重新生成会将其覆盖。
                </p>
              </div>
            </div>
            <div className="mt-5 flex justify-end gap-2">
              <Button size="sm" variant="secondary" onClick={() => setShowOverwriteModal(false)}>
                取消
              </Button>
              <Button
                size="sm"
                variant="destructive"
                disabled={regenMutation.isPending}
                onClick={() => regenMutation.mutate(true)}
              >
                确认覆盖
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
