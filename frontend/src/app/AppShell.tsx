import { useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  BookOpen,
  Library,
  LogOut,
  Settings,
  Shield,
  X,
} from "lucide-react";
import { Link, useLocation, useNavigate } from "react-router";
import { resetAuthBoundary } from "@/app/authBoundary";
import { TaskCenterDrawer } from "@/features/tasks/TaskCenterDrawer";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/generated/schema";
import { cn } from "@/shared/lib/utils";
import { Badge, Button } from "@/shared/ui";
import { useWorkspaceStore } from "@/shared/workspace/store";

type AuthMeResponse = components["schemas"]["AuthMeResponse"];

interface AppShellProps {
  auth: AuthMeResponse;
  children: ReactNode;
}

export function AppShell({ auth, children }: AppShellProps) {
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [tasksOpen, setTasksOpen] = useState(false);
  const { tabs, closeTab, quickChats, removeQuickChatsByDoc } = useWorkspaceStore();

  async function handleLogout() {
    try {
      await apiClient.POST("/api/v1/auth/logout");
    } finally {
      resetAuthBoundary(queryClient);
      void navigate("/login", { replace: true });
    }
  }

  return (
    <div className="flex min-h-screen flex-col bg-background text-foreground">
      {/* 36px Top App Tab Bar per DESIGN.md §5 */}
      <header className="sticky top-0 z-30 flex h-9 items-center justify-between border-b border-border bg-surface px-3">
        <div className="flex min-w-0 items-center gap-1 overflow-x-auto">
          <Link
            to="/library"
            className={cn(
              "flex h-7 shrink-0 items-center gap-1.5 rounded-sm px-2 text-[12px] font-medium transition-colors",
              location.pathname === "/library"
                ? "bg-card text-foreground border border-border"
                : "text-muted-foreground hover:bg-muted hover:text-foreground",
            )}
          >
            <span className="font-serif text-sm font-semibold text-primary">PaperReed</span>
            <Library className="size-3.5 text-primary" strokeWidth={1.75} />
            文献库
          </Link>

          {tabs.map((tab) => {
            const active = location.pathname === tab.route;
            return (
              <div
                key={tab.tabId}
                className={cn(
                  "flex h-7 max-w-[200px] shrink-0 items-center gap-1 rounded-sm px-2 text-[12px]",
                  active
                    ? "bg-card text-foreground border border-border"
                    : "text-muted-foreground hover:bg-muted hover:text-foreground",
                )}
              >
                <BookOpen className="size-3 shrink-0 text-primary" strokeWidth={1.75} />
                <Link to={tab.route} className="truncate">
                  {tab.title}
                </Link>
                <button
                  type="button"
                  onClick={() => {
                    if (tab.tabId.startsWith("reader:")) {
                      const readerDocId = tab.tabId.slice("reader:".length);
                      for (const qc of quickChats.filter((w) => w.docId === readerDocId)) {
                        void apiClient.DELETE("/api/v1/sessions/{session_id}", {
                          params: { path: { session_id: qc.sessionId } },
                        });
                      }
                      removeQuickChatsByDoc(readerDocId);
                    }
                    closeTab(tab.tabId);
                    if (active) void navigate("/library");
                  }}
                  className="ml-0.5 rounded-sm p-0.5 hover:bg-muted"
                  aria-label={`关闭 ${tab.title}`}
                >
                  <X className="size-3" />
                </button>
              </div>
            );
          })}
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {!auth.ai_ready && (
            <Badge variant="warning" className="hidden text-[11px] sm:inline-flex">
              离线 / 模型未就绪（原件阅读可用）
            </Badge>
          )}
          <Button
            variant="ghost"
            size="sm"
            className="h-7 px-2 text-[12px]"
            onClick={() => setTasksOpen((v) => !v)}
          >
            <Activity className="size-3.5" strokeWidth={1.75} />
            任务中心
          </Button>
          <Link
            to="/settings"
            className={cn(
              "inline-flex h-7 items-center gap-1 rounded-md px-2 text-[12px] font-medium transition-colors",
              location.pathname === "/settings"
                ? "bg-muted text-foreground"
                : "text-muted-foreground hover:bg-muted hover:text-foreground",
            )}
          >
            <Settings className="size-3.5" strokeWidth={1.75} />
            模型设置
          </Link>
          {auth.user.role === "admin" && (
            <Link
              to="/admin"
              className={cn(
                "inline-flex h-7 items-center gap-1 rounded-md px-2 text-[12px] font-medium transition-colors",
                location.pathname === "/admin"
                  ? "bg-muted text-foreground"
                  : "text-muted-foreground hover:bg-muted hover:text-foreground",
              )}
            >
              <Shield className="size-3.5" strokeWidth={1.75} />
              管理员
            </Link>
          )}
          <span className="mx-1 font-mono text-[11px] text-muted-foreground">
            {auth.user.username}
          </span>
          <Button
            variant="ghost"
            size="sm"
            className="h-7 px-2 text-[12px]"
            onClick={() => void handleLogout()}
            title="退出登录"
          >
            <LogOut className="size-3.5" strokeWidth={1.75} />
            退出
          </Button>
        </div>
      </header>

      <div className="flex-1">{children}</div>

      <TaskCenterDrawer open={tasksOpen} onClose={() => setTasksOpen(false)} />
    </div>
  );
}
