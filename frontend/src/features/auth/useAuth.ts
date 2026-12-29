import { useQuery } from "@tanstack/react-query";
import { apiClient } from "@/shared/api/client";
import { setCsrfToken } from "@/shared/api/csrf";

export function useSetupStatus() {
  return useQuery({
    queryKey: ["setup", "status"],
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/setup/status");
      if (error || !data) {
        throw new Error("无法获取实例初始化状态");
      }
      return data;
    },
  });
}

export function useAuthMe(enabled = true) {
  return useQuery({
    queryKey: ["auth", "me"],
    enabled,
    queryFn: async () => {
      const { data, error, response } = await apiClient.GET("/api/v1/auth/me");
      if (response.status === 401) {
        setCsrfToken(null);
        return null;
      }
      if (error || !data) {
        throw new Error("无法获取当前登录态");
      }
      setCsrfToken(data.csrf_token);
      return data;
    },
  });
}
