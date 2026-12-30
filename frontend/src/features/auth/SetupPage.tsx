import { useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { apiClient } from "@/shared/api/client";
import { setCsrfToken } from "@/shared/api/csrf";
import { Button, Card, CardContent, Input } from "@/shared/ui";

export function SetupPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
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
        await queryClient.invalidateQueries({ queryKey: ["setup", "status"] });
        await queryClient.invalidateQueries({ queryKey: ["auth", "me"] });
        void navigate("/library", { replace: true });
      } else {
        void navigate("/login", { replace: true });
      }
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
        <p className="text-[13px] text-muted-foreground">创建首个管理员账号</p>
      </div>

      <Card>
        <CardContent className="p-5">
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
              />
            </label>
            <label className="flex flex-col gap-1.5 text-[13px]">
              <span className="font-medium text-foreground">密码</span>
              <Input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="至少 8 位字符"
                required
                minLength={8}
                autoComplete="new-password"
              />
            </label>
            <label className="flex flex-col gap-1.5 text-[13px]">
              <span className="font-medium text-foreground">确认密码</span>
              <Input
                type="password"
                value={confirm}
                onChange={(e) => setConfirm(e.target.value)}
                placeholder="再次输入密码"
                required
                minLength={8}
                autoComplete="new-password"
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
              {submitting ? "正在初始化..." : "创建并进入"}
            </Button>
          </form>
        </CardContent>
      </Card>
    </main>
  );
}
