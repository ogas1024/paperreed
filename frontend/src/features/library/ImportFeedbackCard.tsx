import { CheckCircle2, CopyCheck, Clock, X, XCircle } from "lucide-react";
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
      className="fixed right-5 bottom-5 z-30 w-[380px] rounded-lg border border-border bg-card p-3.5 shadow-popover"
    >
      <div className="flex items-center justify-between gap-2 pb-2">
        <span className="text-[13px] font-semibold text-foreground">
          入库回执（{batch.items.length} 项）
        </span>
        <Button variant="ghost" size="sm" className="h-6 w-6 p-0" onClick={onDismiss} aria-label="关闭">
          <X className="size-3.5" />
        </Button>
      </div>
      <ul className="flex max-h-60 flex-col gap-2 overflow-y-auto text-[12px]">
        {batch.items.map((item) => (
          <li
            key={item.id}
            className="flex items-start justify-between gap-2 rounded-md border border-border bg-background px-2.5 py-2"
          >
            <div className="min-w-0 flex-1">
              <p className="truncate font-medium text-foreground">
                {item.title ?? item.source_ref}
              </p>
              <div className="mt-1 flex items-center gap-2">
                {item.outcome === "created" && (
                  <Badge variant="success" className="text-[11px]">
                    <CheckCircle2 className="size-3" />
                    已入库 · 可立即阅读
                  </Badge>
                )}
                {item.outcome === "duplicate" && (
                  <Badge variant="warning" className="text-[11px]">
                    <CopyCheck className="size-3" />
                    已存在（未覆盖）
                  </Badge>
                )}
                {item.outcome === "pending_download" && (
                  <Badge variant="warning" className="text-[11px]">
                    <Clock className="size-3" />
                    后台拉取中
                  </Badge>
                )}
                {item.outcome === "failed" && (
                  <Badge variant="destructive" className="text-[11px]">
                    <XCircle className="size-3" />
                    失败 {item.error_code ? `(${item.error_code})` : ""}
                  </Badge>
                )}
              </div>
            </div>
            {item.doc_id && (
              <div className="flex shrink-0 flex-col items-end gap-1">
                <Link
                  to={`/papers/${item.doc_id}`}
                  className="text-[12px] font-medium text-primary hover:underline"
                >
                  详情
                </Link>
                {item.pdf_url && (
                  <Link
                    to={`/reader/${item.doc_id}`}
                    className="text-[12px] text-muted-foreground hover:text-foreground hover:underline"
                  >
                    阅读
                  </Link>
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
