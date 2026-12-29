import { useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import { Link, useParams } from "react-router";
import { NoteEditorPane } from "@/features/notes/NoteEditorPane";
import { apiClient } from "@/shared/api/client";
import { useWorkspaceStore } from "@/shared/workspace/store";

export function NotePage() {
  const { noteId } = useParams<{ noteId: string }>();
  const openTab = useWorkspaceStore((s) => s.openTab);

  const noteQuery = useQuery({
    queryKey: ["note", noteId],
    enabled: Boolean(noteId),
    queryFn: async () => {
      if (!noteId) return null;
      const { data, error } = await apiClient.GET("/api/v1/notes/{note_id}", {
        params: { path: { note_id: noteId } },
      });
      if (error || !data) throw new Error("笔记不存在");
      return data;
    },
  });

  useEffect(() => {
    if (noteId && noteQuery.data) {
      openTab({
        tabId: `note:${noteId}`,
        route: `/notes/${noteId}`,
        title: `笔记: ${noteQuery.data.title}`,
        kind: "note",
      });
    }
  }, [noteId, noteQuery.data, openTab]);

  if (!noteId) {
    return <p className="p-8 text-center text-[13px] text-destructive">缺少笔记 ID。</p>;
  }

  return (
    <div className="flex h-[calc(100vh-36px)] flex-col bg-background">
      <div className="flex h-10 items-center justify-between border-b border-border bg-card px-4">
        <div className="flex items-center gap-3 text-[12px]">
          <Link
            to={noteQuery.data?.doc_id ? `/papers/${noteQuery.data.doc_id}` : "/library"}
            className="inline-flex items-center gap-1 text-muted-foreground hover:text-foreground"
          >
            <ArrowLeft className="size-3.5" />
            返回
          </Link>
          <span className="font-serif text-[14px] font-semibold text-foreground">
            {noteQuery.data?.title ?? "独立笔记工作区"}
          </span>
        </div>
      </div>
      <div className="min-h-0 flex-1">
        <NoteEditorPane initialNoteId={noteId} />
      </div>
    </div>
  );
}
