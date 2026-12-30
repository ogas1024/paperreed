# PaperReed 前端分阶段重构追踪表

> **用途**：支持跨 Session、按单个页面/模块顺序推进前端调优与验收。每个新 Session 只需读取本文件 + `DESIGN.md`，即可立即进入目标 Stage，严格不越界。

## 协作与 Git 规则（仅适用于本前端重构验收阶段）

1. **一 Session 一 Stage，Stage 内按小任务（Slice）微循环推进**：
   - 每个 Stage 启动时，先按交互面拆成 **2–4 个独立小切片（Slice）** 并与用户确认顺序，**绝不在开头一次性甩出十几项全量检查清单**。
   - **一次只验 1 个 Slice**：Agent 每次只给出 **2–3 个聚焦观察点**（30 秒内可看完），等用户在沙盒截图或给出反馈后再动手修改；当前 Slice 确认过关并本地 commit 后，再进入下一个 Slice。
2. **先看后改、先确认再锁版**：
   - 未经用户沙盒实测并明确确认，不擅自推进到下一个 Slice，也不将 Stage 标记为 `✅ 已锁版`。
   - 任何交互调整必须严守 `DESIGN.md` 中的 **Zero Layout Shift（零布局抖动）** 原则（不因提示条/报错/hover/拖拽导致周围内容跳动）。
3. **跨层新需求不打断当前 Slice，统一沉淀为 GitHub Issue**：
   - 验收中发现涉及后端 Schema / 存储 / LLM Prompt 的新需求（如 HTML 可视化速览 #9、Zotero 多附件 #11）或跨 Stage 架构构想（如 Stage 6 的 Spaces 式研究项目），先与用户确认后创建独立 GitHub Issue 或记入对应 Stage 备注，不顺手扩大当前 Slice 改动面。
4. **本地小步提交，按需走 PR 分支推送**：
   - 每个 Slice 或微调完成后，在 `pnpm run typecheck && pnpm run lint && pnpm run test:unit && pnpm run build` 全绿后做**本地 commit** 并更新下表 commit hash。
   - 除非用户明确指示，**绝不主动 `git push`**；`main` 分支受线性历史与 CI 状态检查保护，推送时统一从已锁版 commit rebase 到 `origin/main` 并通过 PR 分支提交。
5. **实验性工具隔离**：`.agents/` 目录仅用于本地试用（如 `impeccable` 与参考规范），不提交到 Git 仓库。

## 关键回滚基线

- `4946e63`：前端视觉重构前的原始基线
- `75ca1e4`：第一轮设计系统 + 文献库三栏 + 实时笔记初版基线

---

## Stage 进度表

| Stage | 模块 / 页面 | 涉及文件 | 状态 | 最近本地 Commit |
| :--- | :--- | :--- | :--- | :--- |
| **Stage 0** | 设计底座与全局外壳 | `DESIGN.md`, `frontend/src/shared/styles/theme.css`, `frontend/src/shared/ui/*`, `frontend/src/app/AppShell.tsx` | ✅ 已锁版 | `df95b32` |
| **Stage 1** | 登录与初始化 | `frontend/src/features/auth/LoginPage.tsx`, `frontend/src/features/auth/SetupPage.tsx` | ✅ 已锁版 | `d6338c6` |
| **Stage 2** | 文献库三栏工作台（Zotero 核心） | `frontend/src/features/library/LibraryPage.tsx`, `ImportFeedbackCard.tsx`, `frontend/src/features/details/PaperInspectorPanel.tsx`, `DetailsPage.tsx`, `SummaryCard.tsx` | ✅ 已锁版 | `7f47cfc` |
| **Stage 3** | Markdown 笔记系统（Typora / Obsidian 核心） | `frontend/src/features/notes/NoteEditorPane.tsx`, `CodeMirrorEditor.tsx`, `livePreview.ts`, `NotePage.tsx`, `InlineMarkdownText.tsx` | ✅ 已锁版 | `58c26ba` |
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
