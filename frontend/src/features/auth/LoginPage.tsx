import { useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { resetAuthBoundary } from "@/app/authBoundary";
import { apiClient } from "@/shared/api/client";
import { setCsrfToken } from "@/shared/api/csrf";
import { Button, Card, CardContent, Input } from "@/shared/ui";

export function LoginPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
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
      const setupStatus = queryClient.getQueryData(["setup", "status"]);
      await queryClient.cancelQueries();
      resetAuthBoundary(queryClient);
      if (setupStatus !== undefined) {
        queryClient.setQueryData(["setup", "status"], setupStatus);
      }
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
    <main className="mx-auto flex min-h-screen max-w-[380px] flex-col justify-center gap-6 px-6 py-12">
      <div className="space-y-1">
        <span className="font-serif text-[22px] font-semibold tracking-tight text-foreground">
          PaperReed
        </span>
        <p className="text-[13px] text-muted-foreground">登录以进入个人文献工作台</p>
      </div>

      <Card>
        <CardContent className="p-5">
          <form className="flex flex-col gap-4" onSubmit={(e) => void handleSubmit(e)}>
            <label className="flex flex-col gap-1.5 text-[13px]">
              <span className="font-medium text-foreground">用户名</span>
              <Input
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                required
                autoFocus
                autoComplete="username"
              />
            </label>
            <label className="flex flex-col gap-1.5 text-[13px]">
              <span className="font-medium text-foreground">密码</span>
              <Input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                autoComplete="current-password"
              />
            </label>
            {error && (
              <p className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-[12px] text-destructive">
                {error}
              </p>
            )}
            <Button
              type="submit"
              variant="primary"
              size="lg"
              disabled={submitting}
              className="mt-1 w-full"
            >
              {submitting ? "登录中..." : "登录"}
            </Button>
          </form>
        </CardContent>
      </Card>
    </main>
  );
}
