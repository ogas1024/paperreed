import { useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { AlertCircle, Eye, EyeOff } from "lucide-react";
import { useNavigate } from "react-router";
import { AuthEditorialLayout } from "@/features/auth/LoginPage";
import { apiClient } from "@/shared/api/client";
import { setCsrfToken } from "@/shared/api/csrf";
import { Button, Input } from "@/shared/ui";

export function SetupPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (password.length < 8) {
      setError("密码至少需要 8 位字符。");
      return;
    }
    if (password !== confirm) {
      setError("两次输入的密码不一致。");
      return;
    }
    setSubmitting(true);
    try {
      const initRes = await apiClient.POST("/api/v1/setup/init-admin", {
        body: { username: username.trim(), password },
      });
      if (initRes.error) {
        setError("初始化失败，请检查用户名格式或刷新页面。");
        return;
      }
      const loginRes = await apiClient.POST("/api/v1/auth/login", {
        body: { username: username.trim(), password },
      });
      if (loginRes.data) {
        setCsrfToken(loginRes.data.csrf_token);
        queryClient.setQueryData(["setup", "status"], {
          initialized: true,
          web_setup_enabled: true,
        });
        queryClient.setQueryData(["auth", "me"], loginRes.data);
        void navigate("/library", { replace: true });
      } else {
        queryClient.setQueryData(["setup", "status"], {
          initialized: true,
          web_setup_enabled: true,
        });
        void navigate("/login", { replace: true });
      }
    } catch {
      setError("无法连接到服务，请稍后重试。");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AuthEditorialLayout title="初始化管理员">
      <form className="flex flex-col gap-4" onSubmit={(e) => void handleSubmit(e)}>
        <label className="flex flex-col gap-1.5 text-[13px]">
          <span className="font-medium text-foreground">用户名</span>
          <Input
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            placeholder="admin"
            required
            minLength={3}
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
              placeholder="至少 8 位字符"
              required
              minLength={8}
              autoComplete="new-password"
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

        <label className="flex flex-col gap-1.5 text-[13px]">
          <span className="font-medium text-foreground">确认密码</span>
          <Input
            type={showPassword ? "text" : "password"}
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
            required
            minLength={8}
            autoComplete="new-password"
            aria-invalid={error ? true : undefined}
            className="h-10 px-3 text-[14px]"
          />
        </label>

        <Button
          type="submit"
          variant="primary"
          size="lg"
          disabled={submitting}
          className="mt-2 h-10 w-full"
        >
          {submitting ? "初始化中…" : "创建并进入"}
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
