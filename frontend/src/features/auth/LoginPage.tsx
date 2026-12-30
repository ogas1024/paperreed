import { useState, type FormEvent, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { AlertCircle, Eye, EyeOff } from "lucide-react";
import { useNavigate } from "react-router";
import { apiClient } from "@/shared/api/client";
import { setCsrfToken } from "@/shared/api/csrf";
import { destroyAllPdfResources } from "@/shared/pdf/pdfRegistry";
import { Button, Input } from "@/shared/ui";
import { useWorkspaceStore } from "@/shared/workspace/store";

function BrandMark() {
  return (
    <svg
      width="20"
      height="20"
      viewBox="0 0 20 20"
      fill="none"
      aria-hidden="true"
      className="shrink-0"
    >
      <rect
        x="2.5"
        y="2.5"
        width="15"
        height="15"
        rx="2.5"
        stroke="currentColor"
        strokeWidth="1.5"
      />
      <path d="M6.5 6.5H13.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
      <path d="M6.5 10H11.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
      <rect x="6.5" y="12.75" width="4.5" height="2" rx="0.75" fill="var(--color-highlight)" />
    </svg>
  );
}

function EditorialSpecimen() {
  return (
    <div
      aria-hidden="true"
      className="w-full max-w-[420px] rounded-lg border border-border bg-card px-8 py-8"
    >
      <div className="flex items-center justify-between border-b border-border pb-3 font-mono text-[11px] tracking-wide text-subtle-foreground">
        <span>§ 2.1</span>
        <span className="inline-flex items-center gap-1.5">
          <span className="size-1.5 rounded-full bg-highlight" />
          p. 04
        </span>
      </div>

      <div className="mt-6 space-y-5">
        <div className="space-y-2">
          <div className="h-3.5 w-[78%] rounded-[3px] bg-foreground/85" />
          <div className="h-3.5 w-[52%] rounded-[3px] bg-foreground/85" />
        </div>

        <div className="space-y-2.5 pt-1">
          <div className="h-2 w-full rounded-[2px] bg-muted" />
          <div className="h-2 w-[94%] rounded-[2px] bg-muted" />
          <div className="flex items-center gap-1.5">
            <div className="h-2 w-[26%] rounded-[2px] bg-muted" />
            <div className="h-3.5 w-[56%] rounded-[3px] border border-highlight/35 bg-highlight-soft" />
            <div className="h-2 w-[14%] rounded-[2px] bg-muted" />
          </div>
          <div className="h-2 w-[88%] rounded-[2px] bg-muted" />
          <div className="h-2 w-[64%] rounded-[2px] bg-muted" />
        </div>

        <div className="grid grid-cols-[1fr_auto] items-center gap-4 border-t border-border pt-4">
          <div className="space-y-2">
            <div className="h-2 w-[82%] rounded-[2px] bg-muted" />
            <div className="h-2 w-[58%] rounded-[2px] bg-muted" />
          </div>
          <span className="rounded bg-surface px-2 py-1 font-mono text-[11px] text-muted-foreground">
            [1]
          </span>
        </div>
      </div>
    </div>
  );
}

interface AuthEditorialLayoutProps {
  title: string;
  children: ReactNode;
}

export function AuthEditorialLayout({ title, children }: AuthEditorialLayoutProps) {
  return (
    <main className="grid min-h-screen w-full bg-background text-foreground lg:grid-cols-[1.08fr_0.92fr]">
      <aside className="hidden flex-col justify-between border-r border-border bg-surface px-12 py-10 lg:flex xl:px-16">
        <div className="flex items-center gap-2.5 text-foreground">
          <BrandMark />
          <span className="font-serif text-[19px] font-semibold tracking-[-0.015em]">
            PaperReed
          </span>
        </div>

        <div className="flex flex-1 items-center justify-center py-10">
          <EditorialSpecimen />
        </div>

        <div className="h-6" aria-hidden="true" />
      </aside>

      <section className="flex min-h-screen flex-col justify-center px-6 py-12 sm:px-10 lg:px-14">
        <div className="mx-auto w-full max-w-[340px]">
          <div className="mb-8 flex items-center gap-2.5 text-foreground lg:hidden">
            <BrandMark />
            <span className="font-serif text-[19px] font-semibold tracking-[-0.015em]">
              PaperReed
            </span>
          </div>

          <h1 className="font-serif text-[26px] font-semibold leading-tight tracking-[-0.02em] text-foreground">
            {title}
          </h1>

          <div className="mt-7">{children}</div>
        </div>
      </section>
    </main>
  );
}

export function LoginPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const { data, error: apiErr } = await apiClient.POST("/api/v1/auth/login", {
        body: { username: username.trim(), password },
      });
      if (apiErr || !data) {
        setError("用户名或密码错误，或账号已被停用。");
        return;
      }

      // Clear tenant-scoped caches and ephemeral workspace resources without
      // detaching App's live ["setup", "status"] and ["auth", "me"] observers.
      await queryClient.cancelQueries();
      destroyAllPdfResources();
      useWorkspaceStore.getState().resetAll();
      if (typeof window !== "undefined") {
        window.sessionStorage.clear();
      }
      queryClient.removeQueries({
        predicate: (query) => {
          const root = query.queryKey[0];
          return root !== "setup" && root !== "auth";
        },
      });
      setCsrfToken(data.csrf_token);
      queryClient.setQueryData(["auth", "me"], data);
      void navigate("/library", { replace: true });
    } catch {
      setError("无法连接到服务，请稍后重试。");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AuthEditorialLayout title="登录">
      <form className="flex flex-col gap-4" onSubmit={(e) => void handleSubmit(e)}>
        <label className="flex flex-col gap-1.5 text-[13px]">
          <span className="font-medium text-foreground">用户名</span>
          <Input
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            required
            autoFocus
            autoComplete="username"
            className="h-9"
          />
        </label>

        <label className="flex flex-col gap-1.5 text-[13px]">
          <span className="font-medium text-foreground">密码</span>
          <div className="relative">
            <Input
              type={showPassword ? "text" : "password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
              autoComplete="current-password"
              className="h-9 pr-9"
            />
            <button
              type="button"
              onClick={() => setShowPassword((prev) => !prev)}
              aria-label={showPassword ? "隐藏密码" : "显示密码"}
              className="absolute inset-y-0 right-0 flex w-9 cursor-pointer items-center justify-center text-subtle-foreground transition-colors duration-150 hover:text-foreground focus-visible:outline-none focus-visible:text-foreground"
            >
              {showPassword ? (
                <EyeOff className="size-4" strokeWidth={1.75} />
              ) : (
                <Eye className="size-4" strokeWidth={1.75} />
              )}
            </button>
          </div>
        </label>

        <Button
          type="submit"
          variant="primary"
          size="lg"
          disabled={submitting}
          className="mt-2 w-full"
        >
          {submitting ? "登录中…" : "登录"}
        </Button>

        <div className="min-h-[44px]" role="alert" aria-live="polite">
          {error && (
            <p className="flex items-start gap-2 rounded-md border border-destructive/25 bg-destructive/5 px-3 py-2 text-[12px] leading-snug text-destructive">
              <AlertCircle className="mt-0.5 size-3.5 shrink-0" strokeWidth={1.75} />
              <span>{error}</span>
            </p>
          )}
        </div>
      </form>
    </AuthEditorialLayout>
  );
}
