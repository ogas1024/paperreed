import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, PlugZap, Save, XCircle } from "lucide-react";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/generated/schema";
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

type ModelConfigDTO = components["schemas"]["ModelConfigDTO"];

const SLOT_META: Record<
  ModelConfigDTO["slot"],
  { title: string; desc: string }
> = {
  fast_llm: {
    title: "快档 LLM (fast_llm)",
    desc: "用于查询术语扩展、AI 速览与全文逐块翻译。",
  },
  reasoning_llm: {
    title: "强推理档 LLM (reasoning_llm)",
    desc: "用于深度问答与多文献对比（可与快档指向同一模型）。",
  },
  embedding: {
    title: "Embedding 向量模型 (embedding)",
    desc: "用于构建本地向量索引；更换模型后旧向量自动标为待重建。",
  },
  reranker: {
    title: "Reranker 重排序模型 (reranker · 可选)",
    desc: "可选重排前 30 条混合召回候选，留空则默认关闭。",
  },
  parser_mineru: {
    title: "L1 主力解析：MinerU v4 (parser_mineru)",
    desc: "高保真云端版面/公式/表格解析（Slice 2 启用）。",
  },
  parser_paddle: {
    title: "L1 容灾解析：PaddleOCR-VL-1.8 (parser_paddle)",
    desc: "MinerU 异常时的自动容灾或手选解析通道（Slice 2 启用）。",
  },
};

function SlotCard({ item }: { item: ModelConfigDTO }) {
  const queryClient = useQueryClient();
  const [source, setSource] = useState<"user" | "instance_template">(
    item.source ?? "user",
  );
  const [baseUrl, setBaseUrl] = useState(item.base_url ?? "");
  const [modelName, setModelName] = useState(item.model_name ?? "");
  const [apiKey, setApiKey] = useState("");
  const [isEnabled, setIsEnabled] = useState(item.configured ? item.is_enabled : true);
  const [feedback, setFeedback] = useState<{ ok: boolean; text: string } | null>(null);

  const saveMutation = useMutation({
    mutationFn: async () => {
      const { data, error } = await apiClient.PUT("/api/v1/settings/models/{slot}", {
        params: { path: { slot: item.slot } },
        body: {
          source,
          base_url: source === "user" ? baseUrl.trim() : null,
          model_name: source === "user" ? modelName.trim() : null,
          api_key: source === "user" && apiKey.trim() ? apiKey.trim() : null,
          extra_params: item.extra_params,
          is_enabled: isEnabled,
        },
      });
      if (error || !data) throw new Error("保存配置失败，请检查地址与参数格式。");
      return data;
    },
    onSuccess: (res) => {
      setApiKey("");
      const staleMsg =
        res.stale_embedding_docs > 0
          ? `（已标记 ${res.stale_embedding_docs} 篇文献向量待重建）`
          : "";
      setFeedback({ ok: true, text: `配置已加密保存${staleMsg}` });
      void queryClient.invalidateQueries({ queryKey: ["settings", "models"] });
      void queryClient.invalidateQueries({ queryKey: ["auth", "me"] });
    },
    onError: (err: Error) => {
      setFeedback({ ok: false, text: err.message });
    },
  });

  const testMutation = useMutation({
    mutationFn: async () => {
      const { data, error } = await apiClient.POST("/api/v1/settings/models/{slot}/test", {
        params: { path: { slot: item.slot } },
      });
      if (error || !data) throw new Error("无法发起连通性测试（请先保存配置）");
      return data;
    },
    onSuccess: (res) => {
      setFeedback({
        ok: res.ok,
        text: `${res.ok ? "连通成功" : "连通失败"} (${res.latency_ms}ms): ${res.detail}`,
      });
      void queryClient.invalidateQueries({ queryKey: ["settings", "models"] });
    },
    onError: (err: Error) => {
      setFeedback({ ok: false, text: err.message });
    },
  });

  const meta = SLOT_META[item.slot];

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between gap-2">
          <CardTitle className="text-[15px]">{meta.title}</CardTitle>
          <div className="flex items-center gap-1.5">
            {item.configured ? (
              <Badge variant={item.is_enabled ? "success" : "neutral"}>
                {item.is_enabled ? "已配置" : "已停用"}
              </Badge>
            ) : (
              <Badge variant="neutral">未配置</Badge>
            )}
            {item.api_key_hint && (
              <Badge variant="neutral" className="font-mono text-[11px]">
                Key: {item.api_key_hint}
              </Badge>
            )}
          </div>
        </div>
        <CardDescription>{meta.desc}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {item.cloud_upload_disclosure && (
          <div className="flex items-start gap-2 rounded-md border border-warning/30 bg-highlight-soft px-3 py-2 text-[12px] text-foreground">
            <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-warning" />
            <span>
              第三方云端外发告知：启用此解析槽位后，系统会将 PDF 上传至对应云端解析服务；未配置时仅在本地运行 L0 PyMuPDF 解析。
            </span>
          </div>
        )}

        <div className="flex flex-wrap items-center gap-4 text-[13px]">
          <label className="flex items-center gap-1.5">
            <input
              type="radio"
              name={`source-${item.slot}`}
              checked={source === "user"}
              onChange={() => setSource("user")}
            />
            个人凭据（AES-256-GCM 加密）
          </label>
          <label className="flex items-center gap-1.5">
            <input
              type="radio"
              name={`source-${item.slot}`}
              checked={source === "instance_template"}
              disabled={!item.template_available}
              onChange={() => setSource("instance_template")}
            />
            使用实例 .env 模板{!item.template_available ? "（未配置）" : ""}
          </label>
          <label className="ml-auto flex items-center gap-1.5">
            <input
              type="checkbox"
              checked={isEnabled}
              onChange={(e) => setIsEnabled(e.target.checked)}
            />
            启用
          </label>
        </div>

        {source === "user" && (
          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            <label className="flex flex-col gap-1 text-[12px]">
              <span className="text-muted-foreground">Base URL</span>
              <Input
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                placeholder="https://api.openai.com/v1"
              />
            </label>
            <label className="flex flex-col gap-1 text-[12px]">
              <span className="text-muted-foreground">Model Name</span>
              <Input
                value={modelName}
                onChange={(e) => setModelName(e.target.value)}
                placeholder="gpt-4o-mini / text-embedding-3-small"
              />
            </label>
            <label className="flex flex-col gap-1 text-[12px]">
              <span className="text-muted-foreground">
                API Key{item.has_api_key ? "（留空保持不变）" : ""}
              </span>
              <Input
                type="password"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder={item.api_key_hint ?? "sk-..."}
              />
            </label>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
          <div className="flex items-center gap-1.5 text-[12px]">
            {feedback && (
              <span
                className={
                  feedback.ok ? "flex items-center gap-1 text-success" : "flex items-center gap-1 text-destructive"
                }
              >
                {feedback.ok ? (
                  <CheckCircle2 className="size-3.5" />
                ) : (
                  <XCircle className="size-3.5" />
                )}
                {feedback.text}
              </span>
            )}
          </div>
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              variant="secondary"
              disabled={!item.configured || testMutation.isPending}
              onClick={() => testMutation.mutate()}
            >
              <PlugZap className="size-3.5" />
              {testMutation.isPending ? "测试中..." : "连通性测试"}
            </Button>
            <Button
              size="sm"
              disabled={saveMutation.isPending}
              onClick={() => saveMutation.mutate()}
            >
              <Save className="size-3.5" />
              {saveMutation.isPending ? "保存中..." : "保存配置"}
            </Button>
          </div>
        </div>
      </CardContent>
    </Card>
  );
}

export function SettingsPage() {
  const configsQuery = useQuery({
    queryKey: ["settings", "models"],
    queryFn: async () => {
      const { data, error } = await apiClient.GET("/api/v1/settings/models");
      if (error || !data) throw new Error("无法加载模型配置");
      return data;
    },
  });

  return (
    <main className="mx-auto flex max-w-5xl flex-col gap-5 px-6 py-6">
      <div>
        <h1 className="font-serif text-[22px] font-semibold text-foreground">
          模型与解析服务配置
        </h1>
        <p className="mt-1 text-[13px] text-muted-foreground">
          个人 API Key 经 AES-256-GCM 加密存储，界面仅显示掩码且绝不写入日志或备份包。未配置外部模型时，文献上传、本地 L0 解析与原始 PDF 阅读仍可完全离线使用。
        </p>
      </div>

      {configsQuery.isPending ? (
        <p className="text-[13px] text-muted-foreground">加载中...</p>
      ) : configsQuery.isError ? (
        <p className="text-[13px] text-destructive">加载失败，请刷新重试。</p>
      ) : (
        <div className="flex flex-col gap-4">
          {configsQuery.data.map((cfg) => (
            <SlotCard key={`${cfg.slot}-${cfg.revision}`} item={cfg} />
          ))}
        </div>
      )}
    </main>
  );
}
