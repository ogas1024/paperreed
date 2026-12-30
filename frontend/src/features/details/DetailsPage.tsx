import { useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import { Link, useParams } from "react-router";
import { PaperInspectorPanel } from "@/features/details/PaperInspectorPanel";
import { apiClient } from "@/shared/api/client";
import { useWorkspaceStore } from "@/shared/workspace/store";

export function DetailsPage() {
  const { docId } = useParams<{ docId: string }>();
  const openTab = useWorkspaceStore((s) => s.openTab);

  const docQuery = useQuery({
    queryKey: ["document", docId],
    enabled: Boolean(docId),
    queryFn: async () => {
      if (!docId) throw new Error("Missing docId");
      const { data, error } = await apiClient.GET("/api/v1/documents/{doc_id}", {
        params: { path: { doc_id: docId } },
      });
      if (error || !data) throw new Error("文献不存在或无权访问");
      return data;
    },
  });

  useEffect(() => {
    if (docId && docQuery.data) {
      openTab({
        tabId: `paper:${docId}`,
        route: `/papers/${docId}`,
        title: docQuery.data.title,
        kind: "paper",
      });
    }
  }, [docId, docQuery.data, openTab]);

  if (!docId) {
    return (
      <main className="mx-auto max-w-3xl p-8 text-[13px] text-muted-foreground">
        未指定文献。
      </main>
    );
  }

  return (
    <main className="mx-auto flex h-[calc(100vh-36px)] max-w-3xl flex-col px-6 py-4">
      <div className="mb-3 shrink-0">
        <Link
          to="/library"
          className="inline-flex items-center gap-1.5 rounded-md px-1.5 py-1 text-[12px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        >
          <ArrowLeft className="size-3.5" strokeWidth={1.75} />
          返回文献库
        </Link>
      </div>
      <div className="min-h-0 flex-1 overflow-hidden rounded-lg border border-border bg-card">
        <PaperInspectorPanel docId={docId} mode="page" />
      </div>
    </main>
  );
}
