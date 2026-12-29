import { useQuery } from "@tanstack/react-query";
import { apiClient } from "@/shared/api/client";

export function App() {
  const healthQuery = useQuery({
    queryKey: ["health"],
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/health");
      if (error || !data) {
        throw new Error("Health check failed");
      }
      return data;
    },
  });

  return (
    <main className="mx-auto flex min-h-screen max-w-3xl flex-col justify-center gap-4 px-6">
      <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
        学术文献阅读辅助系统 · 工程脚手架就绪
      </h1>
      <p className="text-sm text-slate-600">
        Slice 1 底座已装配完成。后端健康状态：{" "}
        <span className="font-mono font-medium text-emerald-700">
          {healthQuery.isPending
            ? "checking..."
            : healthQuery.isError
              ? "offline"
              : `${healthQuery.data.status} (v${healthQuery.data.version})`}
        </span>
      </p>
    </main>
  );
}
