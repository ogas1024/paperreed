import { useEffect, useRef } from "react";
import { defaultKeymap, history, historyKeymap } from "@codemirror/commands";
import { markdown } from "@codemirror/lang-markdown";
import { Compartment, EditorState } from "@codemirror/state";
import { EditorView, keymap, placeholder as cmPlaceholder } from "@codemirror/view";
import { livePreviewExtension, sourceModeExtension } from "@/features/notes/livePreview";

const baseEditorTheme = EditorView.theme({
  "&": {
    height: "100%",
    backgroundColor: "var(--color-card)",
    color: "var(--color-foreground)",
  },
  ".cm-scroller": {
    overflow: "auto",
  },
  "&.cm-focused": {
    outline: "none",
  },
  ".cm-selectionBackground, ::selection": {
    backgroundColor: "var(--color-highlight-soft) !important",
  },
  ".cm-activeLine": {
    backgroundColor: "transparent",
  },
  ".cm-placeholder": {
    color: "var(--color-subtle-foreground)",
  },
  ".cm-gutters": {
    backgroundColor: "var(--color-surface)",
    color: "var(--color-subtle-foreground)",
    borderRight: "1px solid var(--color-border)",
  },
});

const centeredSheetTheme = EditorView.theme({
  "&": {
    backgroundColor: "var(--color-background)",
  },
  ".cm-scroller": {
    backgroundColor: "var(--color-background)",
  },
  ".cm-content": {
    width: "100%",
    maxWidth: "740px",
    minHeight: "100%",
    margin: "0 auto",
    padding: "36px 52px 96px",
    backgroundColor: "var(--color-card)",
    borderLeft: "1px solid var(--color-border)",
    borderRight: "1px solid var(--color-border)",
    boxSizing: "border-box",
  },
});

interface CodeMirrorEditorProps {
  value: string;
  onChange: (next: string) => void;
  onSaveShortcut?: () => void;
  livePreview?: boolean;
  centered?: boolean;
  placeholder?: string;
}

export function CodeMirrorEditor({
  value,
  onChange,
  onSaveShortcut,
  livePreview = true,
  centered = false,
  placeholder = "开始撰写笔记...",
}: CodeMirrorEditorProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const viewRef = useRef<EditorView | null>(null);
  const modeCompartmentRef = useRef(new Compartment());
  const layoutCompartmentRef = useRef(new Compartment());
  const onChangeRef = useRef(onChange);
  const onSaveRef = useRef(onSaveShortcut);

  onChangeRef.current = onChange;
  onSaveRef.current = onSaveShortcut;

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;

    const saveKeymap = keymap.of([
      {
        key: "Mod-s",
        run: () => {
          onSaveRef.current?.();
          return true;
        },
      },
    ]);

    const state = EditorState.create({
      doc: value,
      extensions: [
        history(),
        markdown(),
        baseEditorTheme,
        modeCompartmentRef.current.of(
          livePreview ? livePreviewExtension() : sourceModeExtension(),
        ),
        layoutCompartmentRef.current.of(centered ? centeredSheetTheme : []),
        EditorView.lineWrapping,
        cmPlaceholder(placeholder),
        saveKeymap,
        keymap.of([...defaultKeymap, ...historyKeymap]),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) {
            onChangeRef.current(update.state.doc.toString());
          }
        }),
      ],
    });

    const view = new EditorView({ state, parent: host });
    viewRef.current = view;

    return () => {
      view.destroy();
      viewRef.current = null;
    };
    // Initialize editor once per mount; external value, mode, and layout updates are synced below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const view = viewRef.current;
    if (!view) return;
    view.dispatch({
      effects: modeCompartmentRef.current.reconfigure(
        livePreview ? livePreviewExtension() : sourceModeExtension(),
      ),
    });
  }, [livePreview]);

  useEffect(() => {
    const view = viewRef.current;
    if (!view) return;
    view.dispatch({
      effects: layoutCompartmentRef.current.reconfigure(centered ? centeredSheetTheme : []),
    });
  }, [centered]);

  useEffect(() => {
    const view = viewRef.current;
    if (!view) return;
    const current = view.state.doc.toString();
    if (current !== value) {
      view.dispatch({
        changes: { from: 0, to: current.length, insert: value },
      });
    }
  }, [value]);

  return <div ref={hostRef} className="h-full min-h-[240px] w-full overflow-hidden" />;
}
