import { useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { BookOpen, ShieldCheck } from "lucide-react";
import { useNavigate } from "react-router";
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
        setError("初始化失败：实例可能已初始化或用户名格式不合法。");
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
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center gap-6 px-6 py-12">
      <div className="flex items-center gap-2 text-muted-foreground">
        <BookOpen className="size-4 text-primary" strokeWidth={1.75} />
        <span className="font-mono text-xs tracking-wide uppercase">
          Academic Reading Workspace · Initial Setup
        </span>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 font-serif text-[21px]">
            <ShieldCheck className="size-5 text-primary" strokeWidth={1.75} />
            初始化首个管理员账号
          </CardTitle>
          <CardDescription>
            此引导页仅在空实例首次启动时可用。单人自用可直接以该管理员账号日常阅读与管理文献。
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form className="flex flex-col gap-4" onSubmit={(e) => void handleSubmit(e)}>
            <label className="flex flex-col gap-1.5 text-[13px]">
              <span className="font-medium text-foreground">管理员用户名</span>
              <Input
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="admin"
                required
                minLength={3}
                autoComplete="username"
              />
            </label>
            <label className="flex flex-col gap-1.5 text-[13px]">
              <span className="font-medium text-foreground">密码（至少 8 位）</span>
              <Input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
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
                required
                minLength={8}
                autoComplete="new-password"
              />
            </label>
            {error && (
              <p className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-[13px] text-destructive">
                {error}
              </p>
            )}
            <Button type="submit" disabled={submitting} className="w-full">
              {submitting ? "正在初始化..." : "创建管理员并进入工作台"}
            </Button>
          </form>
        </CardContent>
      </Card>
    </main>
  );
}
