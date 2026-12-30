import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { MessageSquare } from "lucide-react";
import { Group, Panel, Separator } from "react-resizable-panels";
import { useNavigate, useParams } from "react-router";
import { useAuthMe } from "@/features/auth/useAuth";
import { ChatWorkspace } from "@/features/chat/ChatWorkspace";
import { NoteEditorPane } from "@/features/notes/NoteEditorPane";
import { apiClient } from "@/shared/api/client";
import { cn } from "@/shared/lib/utils";
import { useWorkspaceStore } from "@/shared/workspace/store";

export function NotePage() {
  const { noteId } = useParams<{ noteId: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { data: auth } = useAuthMe();
  const openTab = useWorkspaceStore((s) => s.openTab);
  const closeTab = useWorkspaceStore((s) => s.closeTab);
  const [chatOpen, setChatOpen] = useState(true);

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

  const note = noteQuery.data;
  const returnTarget = note?.doc_id
    ? `/papers/${note.doc_id}`
    : note?.project_id
      ? `/projects/${note.project_id}`
      : "/library";

  const chatScope: "document" | "project" | "library" = note?.doc_id
    ? "document"
    : note?.project_id
      ? "project"
      : "library";

  const aiToggleButton = (
    <>
      <span className="mx-0.5 h-3.5 w-px bg-border" aria-hidden="true" />
      <button
        type="button"
        onClick={() => setChatOpen((v) => !v)}
        aria-pressed={chatOpen}
        className={cn(
          "inline-flex h-7 cursor-pointer items-center gap-1 rounded-md px-2 text-[12px] transition-colors duration-150 active:scale-[0.98]",
          chatOpen
            ? "bg-muted font-medium text-foreground"
            : "text-muted-foreground hover:bg-muted hover:text-foreground",
        )}
      >
        <MessageSquare className="size-3.5" strokeWidth={1.75} />
        AI 对话
      </button>
    </>
  );

  return (
    <div className="flex h-[calc(100vh-36px)] flex-col bg-background">
      <div className="min-h-0 flex-1">
        <Group orientation="horizontal" className="h-full">
          <Panel defaultSize={chatOpen ? "64%" : "100%"} minSize="40%">
            <NoteEditorPane
              initialNoteId={noteId}
              centered
              expandedActions
              headerExtra={aiToggleButton}
              onBack={() => void navigate(returnTarget)}
              onDeleted={() => {
                closeTab(`note:${noteId}`);
                void navigate(returnTarget);
              }}
            />
          </Panel>

          {chatOpen && (
            <>
              <Separator
                aria-label="调节右侧对话栏宽度"
                className="group relative w-px shrink-0 cursor-col-resize bg-border focus:outline-none before:absolute before:inset-y-0 before:-right-1.5 before:-left-1.5 before:z-10 before:content-['']"
              >
                <span
                  aria-hidden="true"
                  className="pointer-events-none absolute top-1/2 left-1/2 z-20 h-9 w-[5px] -translate-x-1/2 -translate-y-1/2 rounded-full bg-border-strong opacity-0 transition-opacity duration-150 group-hover:opacity-100 group-data-[separator=active]:bg-foreground/55 group-data-[separator=active]:opacity-100"
                />
              </Separator>
              <Panel defaultSize="36%" minSize="24%" maxSize="52%">
                <div className="h-full min-w-0 bg-card">
                  <ChatWorkspace
                    scopeType={chatScope}
                    docId={note?.doc_id ?? undefined}
                    projectId={note?.project_id ?? undefined}
                    aiReady={Boolean(auth?.ai_ready)}
                    onJumpToCitation={
                      note?.doc_id
                        ? (target) => {
                            void navigate(
                              `/papers/${note.doc_id}/read?page=${target.pageNo}`,
                            );
                          }
                        : undefined
                    }
                    onNoteApplied={(appliedNoteId) => {
                      void queryClient.invalidateQueries({ queryKey: ["note", appliedNoteId] });
                    }}
                  />
                </div>
              </Panel>
            </>
          )}
        </Group>
      </div>
    </div>
  );
}
