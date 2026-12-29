import { useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { BookOpen, LogIn } from "lucide-react";
import { useNavigate } from "react-router";
import { resetAuthBoundary } from "@/app/authBoundary";
import { apiClient } from "@/shared/api/client";
import { setCsrfToken } from "@/shared/api/csrf";
import {
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Input,
} from "@/shared/ui";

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
      resetAuthBoundary(queryClient);
      const { data, error: apiErr } = await apiClient.POST("/api/v1/auth/login", {
        body: { username: username.trim(), password },
      });
      if (apiErr || !data) {
        setError("用户名或密码错误，或账号已被停用。");
        return;
      }
      setCsrfToken(data.csrf_token);
      queryClient.setQueryData(["auth", "me"], data);
      void navigate("/library", { replace: true });
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center gap-6 px-6 py-12">
      <div className="flex items-center gap-2 text-muted-foreground">
        <BookOpen className="size-4 text-primary" strokeWidth={1.75} />
        <span className="font-mono text-xs tracking-wide uppercase">
          Academic Reading Workspace
        </span>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 font-serif text-[21px]">
            <LogIn className="size-5 text-primary" strokeWidth={1.75} />
            登录学术文献工作台
          </CardTitle>
          <CardDescription>
            个人文献库、笔记与模型密钥严格按账号隔离，登录态切换时自动清空本地缓存。
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form className="flex flex-col gap-4" onSubmit={(e) => void handleSubmit(e)}>
            <label className="flex flex-col gap-1.5 text-[13px]">
              <span className="font-medium text-foreground">用户名</span>
              <Input
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                required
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
              <p className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-[13px] text-destructive">
                {error}
              </p>
            )}
            <Button type="submit" disabled={submitting} className="w-full">
              {submitting ? "登录中..." : "登录"}
            </Button>
          </form>
        </CardContent>
      </Card>
    </main>
  );
}
