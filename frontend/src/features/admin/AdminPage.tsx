import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, UserPlus, Users } from "lucide-react";
import { apiClient } from "@/shared/api/client";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Input,
} from "@/shared/ui";

export function AdminPage() {
  const queryClient = useQueryClient();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<"user" | "admin">("user");
  const [createErr, setCreateErr] = useState<string | null>(null);

  const usersQuery = useQuery({
    queryKey: ["admin", "users"],
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/admin/users");
      if (error || !data) throw new Error("无管理员权限或加载失败");
      return data;
    },
  });

  const diagQuery = useQuery({
    queryKey: ["admin", "diagnostics"],
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/admin/diagnostics");
      if (error || !data) throw new Error("无法加载系统诊断信息");
      return data;
    },
  });

  const healthQuery = useQuery({
    queryKey: ["ops", "health"],
    refetchInterval: 10000,
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/health");
      if (error || !data) throw new Error("无法加载健康状态");
      return data;
    },
  });

  const createUserMutation = useMutation({
    mutationFn: async () => {
      const { data, error } = await apiClient.POST("/api/v1/admin/users", {
        body: { username: username.trim(), password, role },
      });
      if (error || !data) throw new Error("创建用户失败：用户名可能已存在。");
      return data;
    },
    onSuccess: () => {
      setUsername("");
      setPassword("");
      setCreateErr(null);
      void queryClient.invalidateQueries({ queryKey: ["admin", "users"] });
      void queryClient.invalidateQueries({ queryKey: ["admin", "diagnostics"] });
    },
    onError: (err: Error) => setCreateErr(err.message),
  });

  const toggleActiveMutation = useMutation({
    mutationFn: async ({ userId, nextActive }: { userId: string; nextActive: boolean }) => {
      const { error } = await apiClient.PATCH("/api/v1/admin/users/{user_id}", {
        params: { path: { user_id: userId } },
        body: { is_active: nextActive },
      });
      if (error) throw new Error("更新账号状态失败");
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin", "users"] });
      void queryClient.invalidateQueries({ queryKey: ["admin", "diagnostics"] });
    },
  });

  function handleCreate(e: FormEvent) {
    e.preventDefault();
    setCreateErr(null);
    createUserMutation.mutate();
  }

  return (
    <main className="mx-auto flex max-w-5xl flex-col gap-6 px-6 py-6">
      <div>
        <h1 className="font-serif text-[22px] font-semibold text-foreground">
          实例管理与脱敏诊断
        </h1>
        <p className="mt-1 text-[13px] text-muted-foreground">
          管理员权限严格限于账号启停与系统级聚合诊断，不提供访问任何其他用户文献、笔记、会话或密钥的入口。
        </p>
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-[15px]">
              <UserPlus className="size-4 text-primary" />
              创建新账号
            </CardTitle>
            <CardDescription>不开放公网自由注册，由管理员按需创建账号。</CardDescription>
          </CardHeader>
          <CardContent>
            <form className="flex flex-col gap-3" onSubmit={handleCreate}>
              <Input
                placeholder="用户名（3~64 位字母数字）"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                required
                minLength={3}
              />
              <Input
                type="password"
                placeholder="初始密码（至少 8 位）"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                minLength={8}
              />
              <div className="flex items-center justify-between gap-3">
                <select
                  value={role}
                  onChange={(e) => setRole(e.target.value === "admin" ? "admin" : "user")}
                  className="h-8 rounded-md border border-border bg-card px-2.5 text-[13px]"
                >
                  <option value="user">普通用户 (user)</option>
                  <option value="admin">管理员 (admin)</option>
                </select>
                <Button type="submit" size="sm" disabled={createUserMutation.isPending}>
                  创建账号
                </Button>
              </div>
              {createErr && <p className="text-[12px] text-destructive">{createErr}</p>}
            </form>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-[15px]">
              <Activity className="size-4 text-primary" />
              脱敏运行诊断
            </CardTitle>
            <CardDescription>仅展示全局账号数与后台任务聚合计数，零业务正文。</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-3 text-[13px]">
            {healthQuery.data && (
              <div className="flex flex-wrap items-center gap-2 rounded-md border border-border bg-surface px-3 py-2 font-mono text-[11.5px]">
                <Badge
                  variant={
                    healthQuery.data.status === "ok"
                      ? "success"
                      : healthQuery.data.status === "maintenance"
                        ? "warning"
                        : "destructive"
                  }
                >
                  {healthQuery.data.status}
                </Badge>
                <span>DB: {healthQuery.data.database}</span>
                <span>存储: {healthQuery.data.storage_writable ? "可写" : "异常"}</span>
                <span>模式: {healthQuery.data.maintenance_mode}</span>
                <span>v{healthQuery.data.version}</span>
                <span>
                  任务(待跑/运行/失败/阻塞): {healthQuery.data.tasks_queued}/
                  {healthQuery.data.tasks_running}/{healthQuery.data.tasks_failed}/
                  {healthQuery.data.tasks_blocked}
                </span>
              </div>
            )}
            {diagQuery.data ? (
              <>
                <div className="flex items-center gap-4 font-mono text-[12px]">
                  <span>总账号: {diagQuery.data.total_users}</span>
                  <span>活跃账号: {diagQuery.data.active_users}</span>
                  <span>
                    实例模板: {diagQuery.data.allow_instance_model_templates ? "允许" : "关闭"}
                  </span>
                </div>
                {diagQuery.data.task_stats.length === 0 ? (
                  <p className="text-muted-foreground">当前无任务统计记录。</p>
                ) : (
                  <table className="w-full border-collapse text-left font-mono text-[12px]">
                    <thead>
                      <tr className="border-b border-border text-muted-foreground">
                        <th className="py-1">kind</th>
                        <th className="py-1">status</th>
                        <th className="py-1 text-right">count</th>
                      </tr>
                    </thead>
                    <tbody>
                      {diagQuery.data.task_stats.map((st) => (
                        <tr key={`${st.kind}-${st.status}`} className="border-b border-border/60">
                          <td className="py-1">{st.kind}</td>
                          <td className="py-1">{st.status}</td>
                          <td className="py-1 text-right">{st.task_count}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </>
            ) : (
              <p className="text-muted-foreground">加载中...</p>
            )}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-[15px]">
            <Users className="size-4 text-primary" />
            账号列表
          </CardTitle>
        </CardHeader>
        <CardContent>
          {usersQuery.data ? (
            <table className="w-full border-collapse text-left text-[13px]">
              <thead>
                <tr className="border-b border-border bg-surface text-muted-foreground">
                  <th className="px-3 py-2 font-medium">用户名</th>
                  <th className="px-3 py-2 font-medium">角色</th>
                  <th className="px-3 py-2 font-medium">状态</th>
                  <th className="px-3 py-2 text-right font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                {usersQuery.data.map((u) => (
                  <tr key={u.id} className="border-b border-border/60">
                    <td className="px-3 py-2 font-medium">{u.username}</td>
                    <td className="px-3 py-2 font-mono text-[12px]">{u.role}</td>
                    <td className="px-3 py-2">
                      <Badge variant={u.is_active ? "success" : "destructive"}>
                        {u.is_active ? "启用" : "已停用"}
                      </Badge>
                    </td>
                    <td className="px-3 py-2 text-right">
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={toggleActiveMutation.isPending}
                        onClick={() =>
                          toggleActiveMutation.mutate({
                            userId: u.id,
                            nextActive: !u.is_active,
                          })
                        }
                      >
                        {u.is_active ? "停用" : "恢复启用"}
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="text-[13px] text-muted-foreground">加载中...</p>
          )}
        </CardContent>
      </Card>
    </main>
  );
}
