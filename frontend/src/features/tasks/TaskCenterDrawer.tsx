import { useEffect } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, RefreshCw, RotateCcw, X, XCircle } from "lucide-react";
import { apiClient } from "@/shared/api/client";
import { Badge, Button } from "@/shared/ui";

interface TaskCenterDrawerProps {
  open: boolean;
  onClose: () => void;
}

const KIND_LABELS: Record<string, string> = {
  arxiv_fetch: "arXiv 拉取",
  parse_l0: "L0 本地解析",
  parse_l1: "L1 云端解析",
  publish_revision: "发布解析版本",
  build_chunks: "分块构建",
  embed_chunks: "向量嵌入",
};

function statusBadgeVariant(status: string): "success" | "warning" | "destructive" | "neutral" {
  if (status === "succeeded") return "success";
  if (status === "running" || status === "queued" || status === "retry_wait") return "warning";
  if (status === "failed" || status === "blocked") return "destructive";
  return "neutral";
}

export function TaskCenterDrawer({ open, onClose }: TaskCenterDrawerProps) {
  const queryClient = useQueryClient();

  const tasksQuery = useQuery({
    queryKey: ["tasks"],
    enabled: open,
    refetchInterval: open ? 4000 : false,
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/tasks", {
        params: { query: { limit: 50 } },
      });
      if (error || !data) throw new Error("无法加载任务列表");
      return data.items;
    },
  });

  // Subscribe to user-level SSE when drawer is open for instant updates
  useEffect(() => {
    if (!open) return;
    const es = new EventSource("/api/v1/events", { withCredentials: true });
    es.addEventListener("tasks_snapshot", () => {
      void queryClient.invalidateQueries({ queryKey: ["tasks"] });
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    });
    return () => {
      es.close();
    };
  }, [open, queryClient]);

  const retryMutation = useMutation({
    mutationFn: async (taskId: string) => {
      const { error } = await apiClient.POST("/api/v1/tasks/{task_id}/retry", {
        params: { path: { task_id: taskId } },
      });
      if (error) throw new Error("重试任务失败");
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["tasks"] });
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
  });

  const cancelMutation = useMutation({
    mutationFn: async (taskId: string) => {
      const { error } = await apiClient.POST("/api/v1/tasks/{task_id}/cancel", {
        params: { path: { task_id: taskId } },
      });
      if (error) throw new Error("取消任务失败");
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
  });

  if (!open) return null;

  return (
    <aside
      aria-label="后台任务中心"
      className="fixed inset-y-0 right-0 z-40 flex w-[400px] flex-col border-l border-border bg-card shadow-popover"
    >
      <div className="flex h-11 items-center justify-between border-b border-border bg-surface px-4">
        <div className="flex items-center gap-2">
          <Activity className="size-4 text-primary" strokeWidth={1.75} />
          <h2 className="text-[13px] font-semibold text-foreground">后台任务中心</h2>
        </div>
        <div className="flex items-center gap-1">
          <Button
            variant="ghost"
            size="sm"
            onClick={() => void tasksQuery.refetch()}
            title="刷新"
          >
            <RefreshCw className="size-3.5" />
          </Button>
          <Button variant="ghost" size="sm" onClick={onClose} title="关闭">
            <X className="size-4" />
          </Button>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto p-3">
        {tasksQuery.isPending ? (
          <p className="py-8 text-center text-[13px] text-muted-foreground">正在加载任务...</p>
        ) : !tasksQuery.data || tasksQuery.data.length === 0 ? (
          <p className="py-8 text-center text-[13px] text-muted-foreground">暂无后台任务</p>
        ) : (
          <ul className="flex flex-col gap-2">
            {tasksQuery.data.map((task) => {
              const canRetry =
                task.status === "failed" ||
                task.status === "blocked" ||
                task.status === "cancelled";
              const canCancel =
                task.status === "queued" ||
                task.status === "running" ||
                task.status === "retry_wait";
              return (
                <li
                  key={task.id}
                  className="rounded-lg border border-border bg-background p-3 text-[13px]"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium text-foreground">
                      {KIND_LABELS[task.kind] ?? task.kind}
                    </span>
                    <Badge variant={statusBadgeVariant(task.status)} className="font-mono text-[11px]">
                      {task.status}
                    </Badge>
                  </div>
                  <div className="mt-1 flex items-center justify-between font-mono text-[11px] text-muted-foreground">
                    <span>
                      attempt {task.attempt}/{task.max_attempts}
                    </span>
                    <span>{task.progress_pct}%</span>
                  </div>
                  {task.error_safe_msg && (
                    <p className="mt-2 rounded-sm bg-destructive/5 px-2 py-1 text-[12px] text-destructive">
                      {task.error_code ? `[${task.error_code}] ` : ""}
                      {task.error_safe_msg}
                    </p>
                  )}
                  {(canRetry || canCancel) && (
                    <div className="mt-2 flex items-center justify-end gap-2">
                      {canRetry && (
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={retryMutation.isPending}
                          onClick={() => retryMutation.mutate(task.id)}
                        >
                          <RotateCcw className="size-3.5" />
                          重试
                        </Button>
                      )}
                      {canCancel && (
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={cancelMutation.isPending}
                          onClick={() => cancelMutation.mutate(task.id)}
                        >
                          <XCircle className="size-3.5" />
                          取消
                        </Button>
                      )}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </aside>
  );
}
