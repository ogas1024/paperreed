import { CheckCircle2, Clock, CopyCheck, X, XCircle } from "lucide-react";
import { Link } from "react-router";
import type { ImportBatchResponse } from "@/shared/api/client";
import { Badge, Button } from "@/shared/ui";

interface ImportFeedbackCardProps {
  batch: ImportBatchResponse;
  onDismiss: () => void;
}

export function ImportFeedbackCard({ batch, onDismiss }: ImportFeedbackCardProps) {
  return (
    <div
      role="status"
      aria-live="polite"
      className="fixed right-5 bottom-5 z-30 w-[360px] rounded-lg border border-border bg-card shadow-popover"
    >
      <div className="flex items-center justify-between gap-2 border-b border-border px-3.5 py-2.5">
        <span className="tabular-nums text-[12px] font-medium text-foreground">
          导入结果 · {batch.items.length} 项
        </span>
        <Button
          variant="ghost"
          size="icon-sm"
          className="size-6"
          onClick={onDismiss}
          aria-label="关闭"
        >
          <X className="size-3.5" strokeWidth={1.75} />
        </Button>
      </div>
      <ul className="max-h-60 divide-y divide-border overflow-y-auto px-3.5 text-[12px]">
        {batch.items.map((item) => (
          <li key={item.id} className="flex items-center justify-between gap-3 py-2.5">
            <div className="min-w-0 flex-1">
              <p className="truncate font-medium text-foreground">
                {item.title ?? item.source_ref}
              </p>
              <div className="mt-1 flex items-center gap-1.5">
                {item.outcome === "created" && (
                  <Badge variant="success" className="text-[11px]">
                    <CheckCircle2 className="size-3" strokeWidth={1.75} />
                    已导入
                  </Badge>
                )}
                {item.outcome === "duplicate" && (
                  <Badge variant="neutral" className="text-[11px]">
                    <CopyCheck className="size-3" strokeWidth={1.75} />
                    已存在
                  </Badge>
                )}
                {item.outcome === "pending_download" && (
                  <Badge variant="warning" className="text-[11px]">
                    <Clock className="size-3" strokeWidth={1.75} />
                    下载中
                  </Badge>
                )}
                {item.outcome === "failed" && (
                  <Badge variant="destructive" className="text-[11px]">
                    <XCircle className="size-3" strokeWidth={1.75} />
                    导入失败
                  </Badge>
                )}
              </div>
            </div>
            {item.doc_id && item.pdf_url && (
              <Link
                to={`/reader/${item.doc_id}`}
                className="shrink-0 text-[12px] font-medium text-foreground hover:underline"
              >
                阅读
              </Link>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
