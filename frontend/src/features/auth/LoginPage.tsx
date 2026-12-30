import { useState, type FormEvent, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { AlertCircle, Eye, EyeOff } from "lucide-react";
import { useNavigate } from "react-router";
import { resetAuthBoundary } from "@/app/authBoundary";
import { apiClient } from "@/shared/api/client";
import { setCsrfToken } from "@/shared/api/csrf";
import { Button, Input } from "@/shared/ui";

const editorialIllustration = new URL(
  "./paperreed-auth-editorial.jpg",
  import.meta.url,
).href;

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

interface AuthEditorialLayoutProps {
  title: string;
  children: ReactNode;
}

export function AuthEditorialLayout({ title, children }: AuthEditorialLayoutProps) {
  return (
    <main className="grid min-h-screen w-full bg-background text-foreground lg:grid-cols-[0.82fr_1.18fr]">
      <aside className="relative hidden flex-col justify-between overflow-hidden border-r border-border bg-surface px-10 py-9 lg:flex xl:px-12">
        <div className="relative z-10 flex items-center gap-2.5 text-foreground">
          <BrandMark />
          <span className="font-serif text-[18px] font-semibold tracking-[-0.015em]">
            PaperReed
          </span>
        </div>

        <div className="flex flex-1 items-center justify-center">
          <img
            src={editorialIllustration}
            alt=""
            aria-hidden="true"
            className="pointer-events-none max-h-[60vh] w-full max-w-[390px] select-none object-contain"
          />
        </div>

        <div className="h-6" aria-hidden="true" />
      </aside>

      <section className="flex min-h-screen flex-col justify-center px-6 py-12 sm:px-10 lg:px-20">
        <div className="mx-auto w-full max-w-[380px]">
          <div className="mb-8 flex items-center gap-2.5 text-foreground lg:hidden">
            <BrandMark />
            <span className="font-serif text-[19px] font-semibold tracking-[-0.015em]">
              PaperReed
            </span>
          </div>

          <h1 className="font-serif text-[28px] font-semibold leading-tight tracking-[-0.02em] text-foreground">
            {title}
          </h1>

          <div className="mt-8">{children}</div>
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

      await queryClient.cancelQueries();
      resetAuthBoundary(queryClient);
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
            aria-invalid={error ? true : undefined}
            className="h-10 px-3 text-[14px]"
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
              aria-invalid={error ? true : undefined}
              className="h-10 pl-3 pr-10 text-[14px]"
            />
            <button
              type="button"
              onClick={() => setShowPassword((prev) => !prev)}
              aria-label={showPassword ? "隐藏密码" : "显示密码"}
              className="absolute inset-y-0 right-0 flex w-10 cursor-pointer items-center justify-center text-subtle-foreground transition-colors duration-150 hover:text-foreground focus-visible:outline-none focus-visible:text-foreground"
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
          className="mt-2 h-10 w-full"
        >
          {submitting ? "登录中…" : "登录"}
        </Button>

        <div className="min-h-[24px] pt-0.5" role="alert" aria-live="polite">
          {error && (
            <p className="flex items-center gap-1.5 text-[13px] leading-snug text-destructive">
              <AlertCircle className="size-3.5 shrink-0" strokeWidth={1.75} />
              <span>{error}</span>
            </p>
          )}
        </div>
      </form>
    </AuthEditorialLayout>
  );
}
