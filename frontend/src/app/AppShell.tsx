import { useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  BookOpen,
  FilePenLine,
  FileText,
  FolderKanban,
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
import { useWorkspaceStore, type WorkspaceTab } from "@/shared/workspace/store";

type AuthMeResponse = components["schemas"]["AuthMeResponse"];

interface AppShellProps {
  auth: AuthMeResponse;
  children: ReactNode;
}

function resolveTabIcon(tab: WorkspaceTab) {
  const kind =
    tab.kind ??
    (tab.tabId.startsWith("note:")
      ? "note"
      : tab.tabId.startsWith("project:")
        ? "project"
        : tab.tabId.startsWith("paper:")
          ? "paper"
          : "reader");
  switch (kind) {
    case "note":
      return FilePenLine;
    case "project":
      return FolderKanban;
    case "paper":
      return FileText;
    case "reader":
    default:
      return BookOpen;
  }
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
      <header className="sticky top-0 z-30 flex h-9 items-center justify-between gap-2 border-b border-border bg-surface px-3">
        <div className="flex min-w-0 items-center gap-1 overflow-x-auto">
          <Link
            to="/library"
            className="mr-1.5 flex h-7 shrink-0 items-center gap-1.5 rounded-md px-1.5 text-foreground transition-[background-color,transform] duration-150 ease-out hover:bg-muted active:scale-[0.98]"
          >
            <span className="font-serif text-[14px] font-semibold tracking-tight">PaperReed</span>
          </Link>

          <span className="mr-1 h-3.5 w-px shrink-0 bg-border-strong/70" aria-hidden="true" />

          <Link
            to="/library"
            className={cn(
              "flex h-7 shrink-0 items-center gap-1.5 rounded-md px-2 text-[12px] transition-[background-color,color,box-shadow,transform] duration-150 ease-out active:scale-[0.98]",
              location.pathname === "/library"
                ? "bg-card font-medium text-foreground shadow-[inset_0_0_0_1px_var(--color-border)]"
                : "text-muted-foreground hover:bg-muted hover:text-foreground",
            )}
          >
            <Library className="size-3.5" strokeWidth={1.75} />
            文献库
          </Link>

          {tabs.map((tab, idx) => {
            const active = location.pathname === tab.route;
            const TabIcon = resolveTabIcon(tab);
            return (
              <div
                key={tab.tabId}
                className={cn(
                  "group animate-tab-in flex h-7 max-w-[210px] shrink-0 items-center rounded-md pr-1 text-[12px] transition-[background-color,color,box-shadow] duration-150 ease-out",
                  active
                    ? "bg-card font-medium text-foreground shadow-[inset_0_0_0_1px_var(--color-border)]"
                    : "text-muted-foreground hover:bg-muted hover:text-foreground",
                )}
              >
                <Link
                  to={tab.route}
                  title={tab.title}
                  className="flex min-w-0 items-center gap-1.5 py-1 pl-2 pr-1"
                >
                  <TabIcon className="size-3 shrink-0 opacity-75" strokeWidth={1.75} />
                  <span className="truncate">{tab.title}</span>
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
                    const remaining = tabs.filter((t) => t.tabId !== tab.tabId);
                    closeTab(tab.tabId);
                    if (active) {
                      const nextTab = remaining[Math.min(idx, remaining.length - 1)];
                      void navigate(nextTab ? nextTab.route : "/library");
                    }
                  }}
                  className={cn(
                    "ml-0.5 rounded-sm p-0.5 text-subtle-foreground transition-[opacity,background-color,color,transform] duration-150 ease-out hover:bg-muted hover:text-foreground active:scale-90",
                    active ? "opacity-80" : "opacity-0 group-hover:opacity-100 focus-visible:opacity-100",
                  )}
                  aria-label={`关闭 ${tab.title}`}
                >
                  <X className="size-3" strokeWidth={1.75} />
                </button>
              </div>
            );
          })}
        </div>

        <div className="flex shrink-0 items-center gap-0.5">
          {!auth.ai_ready && (
            <Badge variant="warning" className="mr-1.5 hidden text-[11px] sm:inline-flex">
              离线模式
            </Badge>
          )}
          <Button
            variant="ghost"
            size="sm"
            className="h-7 px-2 text-[12px]"
            onClick={() => setTasksOpen((v) => !v)}
          >
            <Activity className="size-3.5" strokeWidth={1.75} />
            任务
          </Button>
          <Link
            to="/settings"
            className={cn(
              "inline-flex h-7 items-center gap-1 rounded-md px-2 text-[12px] font-medium transition-[background-color,color,transform] duration-150 ease-out active:scale-[0.98]",
              location.pathname === "/settings"
                ? "bg-muted text-foreground"
                : "text-muted-foreground hover:bg-muted hover:text-foreground",
            )}
          >
            <Settings className="size-3.5" strokeWidth={1.75} />
            设置
          </Link>
          {auth.user.role === "admin" && (
            <Link
              to="/admin"
              className={cn(
                "inline-flex h-7 items-center gap-1 rounded-md px-2 text-[12px] font-medium transition-[background-color,color,transform] duration-150 ease-out active:scale-[0.98]",
                location.pathname === "/admin"
                  ? "bg-muted text-foreground"
                  : "text-muted-foreground hover:bg-muted hover:text-foreground",
              )}
            >
              <Shield className="size-3.5" strokeWidth={1.75} />
              管理
            </Link>
          )}
          <span className="mx-1.5 h-3.5 w-px bg-border-strong/70" aria-hidden="true" />
          <span className="px-1 font-mono text-[11px] text-muted-foreground">
            {auth.user.username}
          </span>
          <Button
            variant="ghost"
            size="icon-sm"
            className="text-muted-foreground hover:text-foreground"
            onClick={() => void handleLogout()}
            title="退出登录"
            aria-label="退出登录"
          >
            <LogOut className="size-3.5" strokeWidth={1.75} />
          </Button>
        </div>
      </header>

      <div className="flex-1">{children}</div>

      <TaskCenterDrawer open={tasksOpen} onClose={() => setTasksOpen(false)} />
    </div>
  );
}
