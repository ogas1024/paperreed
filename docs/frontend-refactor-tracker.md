# PaperReed 前端分阶段重构追踪表

> **用途**：支持跨 Session、按单个页面/模块顺序推进前端调优与验收。每个新 Session 只需读取本文件 + `DESIGN.md`，即可立即进入目标 Stage，严格不越界。

## 协作与 Git 规则

1. **一 Session 一 Stage**：每次只聚焦一个 Stage 的文件范围，不顺手修改其他页面/模块。
2. **用户明确确认才算锁版**：只有用户在沙盒实测并明确确认通过后，才将该 Stage 标记为 `✅ 已锁版`。
3. **只做本地 Git 提交，不主动 `git push`**：每轮微调或 Stage 完成后，在 `pnpm run typecheck && pnpm run lint && pnpm run test:unit && pnpm run build` 全绿后做**本地 commit**，并把 commit hash 记入下表，方便随时回滚；除非用户明确要求，否则绝不 push 到 GitHub，避免浪费 Actions 额度。
4. **实验性工具隔离**：`.agents/` 目录仅用于本地试用（如 `impeccable` 与参考规范），不提交到 Git 仓库。

## 关键回滚基线

- `4946e63`：前端视觉重构前的原始基线
- `75ca1e4`：第一轮设计系统 + 文献库三栏 + 实时笔记初版基线

---

## Stage 进度表

| Stage | 模块 / 页面 | 涉及文件 | 状态 | 最近本地 Commit |
| :--- | :--- | :--- | :--- | :--- |
| **Stage 0** | 设计底座与全局外壳 | `DESIGN.md`, `frontend/src/shared/styles/theme.css`, `frontend/src/shared/ui/*`, `frontend/src/app/AppShell.tsx` | 🟡 初版待验收 | `75ca1e4` |
| **Stage 1** | 登录与初始化 | `frontend/src/features/auth/LoginPage.tsx`, `frontend/src/features/auth/SetupPage.tsx` | 🟡 初版待验收 | `75ca1e4` |
| **Stage 2** | 文献库三栏工作台（Zotero 核心） | `frontend/src/features/library/LibraryPage.tsx`, `ImportFeedbackCard.tsx`, `frontend/src/features/details/PaperInspectorPanel.tsx`, `DetailsPage.tsx`, `SummaryCard.tsx` | 🟡 初版待验收 | `75ca1e4` |
| **Stage 3** | Markdown 笔记系统（Typora / Obsidian 核心） | `frontend/src/features/notes/NoteEditorPane.tsx`, `CodeMirrorEditor.tsx`, `livePreview.ts`, `NotePage.tsx` | 🟡 初版待验收 | `75ca1e4` |
| **Stage 4** | 论文精读与双语翻译（EasyRead 核心） | `frontend/src/features/reader/ReaderPage.tsx`, `PdfCanvasViewer.tsx`, `StructuredBlockViewer.tsx`, `SelectionToolbar.tsx`, `AnnotationsDrawer.tsx` | ⬜ 未开始 | — |
| **Stage 5** | AI 问答与划词快问（NotebookLM 核心） | `frontend/src/features/chat/ChatWorkspace.tsx`, `ReaderChatSidebar.tsx`, `frontend/src/features/quick-chat/QuickChatPopover.tsx` | ⬜ 未开始 | — |
| **Stage 6** | 研究项目页 | `frontend/src/features/projects/ProjectPage.tsx` | ⬜ 未开始 | — |
| **Stage 7** | 设置、任务中心与管理页 | `frontend/src/features/settings/SettingsPage.tsx`, `frontend/src/features/tasks/TaskCenterDrawer.tsx`, `frontend/src/features/admin/AdminPage.tsx` | ⬜ 未开始 | — |

---

## 新 Session 快速启动口令示例

开新对话时直接发一句即可：

- `按 docs/frontend-refactor-tracker.md 开始调试 Stage 0 和 Stage 1`
- `按 docs/frontend-refactor-tracker.md 开始调试 Stage 2，只改这个阶段的文件`
- `按 docs/frontend-refactor-tracker.md 开始重构 Stage 4（阅读器），先给方案再动手`

## 每次 Stage 结束的固定收尾动作

1. 跑通前端四项检查：`cd frontend && pnpm run typecheck && pnpm run lint && pnpm run test:unit && pnpm run build`。
2. 仅暂存本 Stage 改动的文件 + 本追踪表，提交本地 commit（如 `style(frontend): stage-2 refine library inspector`），**不 push**。
3. 在上表更新该 Stage 状态与最新 commit hash。
