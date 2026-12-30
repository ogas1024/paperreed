import { useEffect, useRef } from "react";
import { defaultKeymap, history, historyKeymap } from "@codemirror/commands";
import { markdown } from "@codemirror/lang-markdown";
import { defaultHighlightStyle, syntaxHighlighting } from "@codemirror/language";
import { Compartment, EditorState } from "@codemirror/state";
import { EditorView, keymap, placeholder as cmPlaceholder } from "@codemirror/view";
import { livePreviewExtension } from "@/features/notes/livePreview";

const baseEditorTheme = EditorView.theme({
  "&": {
    height: "100%",
    backgroundColor: "#FFFFFF",
    color: "#141413",
  },
  ".cm-scroller": {
    overflow: "auto",
  },
  "&.cm-focused": {
    outline: "none",
  },
  ".cm-selectionBackground, ::selection": {
    backgroundColor: "#FBF0DF !important",
  },
  ".cm-activeLine": {
    backgroundColor: "#FAF9F5",
  },
  ".cm-gutters": {
    backgroundColor: "#F4F2EC",
    color: "#8A8881",
    borderRight: "1px solid #E5E2D9",
  },
});

const sourceModeTheme = EditorView.theme({
  "&": {
    fontSize: "13px",
    fontFamily: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace',
  },
  ".cm-content": {
    padding: "14px 16px",
    lineHeight: "1.7",
    caretColor: "#141413",
  },
});

interface CodeMirrorEditorProps {
  value: string;
  onChange: (next: string) => void;
  onSaveShortcut?: () => void;
  livePreview?: boolean;
  placeholder?: string;
}

export function CodeMirrorEditor({
  value,
  onChange,
  onSaveShortcut,
  livePreview = true,
  placeholder = "开始撰写笔记...",
}: CodeMirrorEditorProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const viewRef = useRef<EditorView | null>(null);
  const modeCompartmentRef = useRef(new Compartment());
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
        syntaxHighlighting(defaultHighlightStyle),
        baseEditorTheme,
        modeCompartmentRef.current.of(
          livePreview ? livePreviewExtension() : sourceModeTheme,
        ),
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
    // Initialize editor once per mount; external value and mode updates are synced below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const view = viewRef.current;
    if (!view) return;
    view.dispatch({
      effects: modeCompartmentRef.current.reconfigure(
        livePreview ? livePreviewExtension() : sourceModeTheme,
      ),
    });
  }, [livePreview]);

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
