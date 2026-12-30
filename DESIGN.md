---
name: "Warm Ivory Editorial Workbench"
colors:
  background: "#FAF9F5"
  card: "#FFFFFF"
  surface: "#F4F2EC"
  muted: "#EBE8DF"
  border: "#E5E2D9"
  border-strong: "#D1CDC2"
  foreground: "#141413"
  muted-foreground: "#5E5D59"
  subtle-foreground: "#8A8881"
  primary: "#141413"
  primary-hover: "#2C2B29"
  primary-foreground: "#FAF9F5"
  highlight: "#D9822B"
  highlight-soft: "#FBF0DF"
  success: "#2E6F4E"
  warning: "#B26A00"
  destructive: "#B33A3A"
  destructive-foreground: "#FFFFFF"
typography:
  sans: '"Inter Variable", "Inter", "PingFang SC", "Noto Sans SC", system-ui, -apple-system, sans-serif'
  serif: '"Source Serif 4 Variable", "Source Serif 4", "Noto Serif SC", Georgia, "Songti SC", serif'
  mono: '"JetBrains Mono Variable", "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace'
  title:
    fontSize: "1.25rem"
    fontWeight: "600"
    lineHeight: "1.35"
  section:
    fontSize: "0.9375rem"
    fontWeight: "600"
    lineHeight: "1.4"
  body:
    fontSize: "0.875rem"
    fontWeight: "400"
    lineHeight: "1.65"
  ui:
    fontSize: "0.8125rem"
    fontWeight: "400"
    lineHeight: "1.45"
  meta:
    fontSize: "0.75rem"
    fontWeight: "500"
    lineHeight: "1.35"
rounded:
  sm: "0.25rem"
  md: "0.375rem"
  lg: "0.5rem"
shadows:
  popover: "0 6px 20px -4px rgb(20 20 19 / 0.10), 0 1px 3px 0 rgb(20 20 19 / 0.06)"
---

# Design System: Warm Ivory Editorial Workbench

Implemented as Tailwind v4 `@theme` tokens in `frontend/src/shared/styles/theme.css` and base primitives in `frontend/src/shared/ui/`. Keep this file and `theme.css` in sync on any token change.

## 1. Visual Theme and Surface Hierarchy

- **Visual anchor**: Anthropic's warm ivory paper and charcoal ink paired with Notion's quiet multi-module workspace chrome. The tool recedes so papers, translations, and notes hold focus.
- **Three neutral surfaces only**:
  - `bg-background` (`#FAF9F5`): Main workspace canvas and list background.
  - `bg-surface` (`#F4F2EC`): Quiet navigation sidebar, top tab strip, secondary toolbars, table headers, code blocks.
  - `bg-card` (`#FFFFFF`): Active reading sheets, note editors, popovers, and focused inputs.
- **One elevation signal per layer**: Separate fixed panes with `1px` `border-border` hairlines or tonal contrast (`surface` vs `background`). Reserve `shadow-popover` strictly for floating layers (selection toolbar, Quick Chat popover, dropdown menus, confirmation modals).
- **Color discipline**: Over 90% of every viewport stays neutral warm paper + charcoal ink (`#141413`). Use `highlight` (`#D9822B` / `#FBF0DF`) only for text highlights, stars, and citation locate markers; use semantic colors (`success`, `warning`, `destructive`) only for actionable or non-ready states.

## 2. Button and Control Hierarchy

- **One solid primary CTA per screen**: Use `variant="primary"` (`bg-primary text-primary-foreground`, charcoal `#141413`) for the single most important action on a view (e.g. `上传 PDF` on the Library page). Never place two competing solid primary buttons side by side.
- **Four button tiers only**:
  - `primary`: Single primary action per view or modal confirmation.
  - `secondary`: High-frequency peer actions (`1px` `border-border` `bg-card`).
  - `ghost`: Default for 80% of sidebar, toolbar, and row actions (transparent at rest, `bg-muted` on hover).
  - `destructive`: Irreversible actions (trash purge, delete confirmation) only.
- **Unified form controls**: Never ship raw browser `<select>` elements styled inconsistently with buttons. Match button heights (`h-7` compact / `h-8` standard / `h-9` comfortable), `rounded-md`, and `focus-visible` ring tokens across inputs, selects, and segmented switches.

## 3. Typography (Operate vs Read)

- **Operate surfaces (`font-sans`)**: Sidebars, tab bars, search bars, tables, buttons, and metadata stay in `font-sans` at fixed compact sizes (`12px` / `13px` / `14px`, line-height `1.4`–`1.5`). Apply `tabular-nums` to counts, years, page numbers, and timestamps.
- **Read surfaces (`font-serif` & comfortable measure)**: Reserve `font-serif` for paper titles, AI summary headings, and long-form reading accents (`16px`–`20px`, `font-semibold`). Keep prose measure around `65–75ch` with `1.65` line-height.
- **Structured identifiers (`font-mono`)**: Citation keys, annotation IDs (`ANN-001`), page coordinates (`p.4`), and code snippets (`11px`–`12px`).

## 4. Interaction and Progressive Disclosure

- **Hide creation forms at rest**: Sidebar sections (Folders, Tags, Projects) must not display permanently open `<input>` forms. Show a subtle `+` trigger on section header hover/focus and expand an inline input on demand.
- **Reveal row actions on demand**: Paper list rows show title, authors/year, and essential status at rest. Keep secondary row actions (copy citation, archive, delete) muted or revealed on row hover / focus-within / selection.
- **Quiet status signaling**: In paper lists, omit noisy `ready` parse badges on healthy documents—surface parse status only when `pending`, `running`, `degraded`, or `failed`.
- **Zero Layout Shift (空间稳定性)**: Never insert or remove block elements in normal document flow for transient states (save confirmations, error banners, batch selection bars, validation messages, hover controls, or resize handle indicators). Surrounding content must never jump or shift when a state changes: use floating overlays (`fixed`/`absolute` with `shadow-popover`) for toasts and contextual batch docks, pre-reserve fixed slots (`min-h-[...]`) for inline form feedback, and transform controls in-place (swap icon/label or float an absolutely positioned indicator).
- **Motion and feedback**: Use `150ms` transitions (`ease-out-expo` for panels/popovers, `ease-out-quad` for hover/press) with subtle tactile press (`active:scale-[0.98]`) on buttons and interactive triggers, plus lightweight entrance animations (`animate-popover-in`, `animate-slide-in-right`, `animate-slide-up-in`, `animate-tab-in`) respecting `prefers-reduced-motion`. Use lightweight skeletons instead of centered loading spinners; keep empty states to one clear sentence and at most one primary action.

## 5. Layout Skeleton and Module Placement

- **Desktop-first (`>= 1280px` and 14" split screens)**:
  - **Top tab bar (`AppShell`, `36px`)**: Brand + open paper/project tabs on the left; compact icon/ghost utilities (Tasks, Settings, Admin, Account) on the right.
  - **Management mode (`Library`, `Project`)**: Left `232px` quiet sidebar (`bg-surface`) + main list pane (`bg-background`). Clicking a paper opens a `440px–480px` right-hand **Inspector** (`bg-card`) to form a 3-column master-detail workspace (Left Nav | Center List | Right Inspector); closing it returns to the 2-column list. The right Inspector switches between `信息`, `速览`, and `笔记` via top tabs instead of stacking everything vertically.
  - **Reading mode (`Reader`, `Note`)**: Hide the global navigation sidebar and dedicate the full viewport to `react-resizable-panels` under a single `40px` toolbar. Keep the PDF / bilingual structured view as the primary stage; fold AI Q&A, Notes, and Annotations into a clean switchable right workspace rather than cramming four panes simultaneously.

## 6. Anti-Patterns (Do Not Ship)

- **No PRD subtitles or AI-style parenthetical hints**: Never print feature checklists under `<h1>`, never append explanatory parenthetical notes to labels/buttons/inputs (e.g. `中文标题（可选）`, `作者（英文逗号分隔）`, `个人简短备注 (quick_note)`, `含人工修订（防覆盖保护）`, `五模块结构化总结（...）`). Let clean labels and placeholders speak for themselves.
- **No internal system state leakage**: Never display backend enum badges, DB column names, or pipeline plumbing (`file: file_saved`, `parse: ready`, `bm25: ready`, `vector: idle`, `user_edited_fields`, `Parse Revisions`) on primary user surfaces. Tuck maintenance actions (re-parse, L1 parse, rebuild vectors) inside a quiet `···` overflow menu.
- **No clunky CRUD form walls for item details**: Edit paper metadata using a Notion/Zotero-style inline property table (fixed-width muted labels + borderless inputs that reveal a subtle surface on hover/focus) with a save bar that appears only when changes are unsaved.
- **No nested cards**: Never place bordered cards inside bordered cards, and never stack both a `1px` border and a wide drop shadow on static panels.
- **No layout-jumping feedback**: Never render in-flow notification banners (`已保存`, error alerts, batch action bars) that push headers, lists, or forms downward when toggled, and never thicken borders in layout flow on hover/drag.
- **No decorative AI tropes**: No purple/blue gradients, no glowing borders, no eyebrow kickers above page headings, no numbered section prefixes (`1. 2. 3.`), no emoji standing in for `lucide-react` icons (`strokeWidth={1.75}`).
- **Themeability boundary**: Keep all visual tokens in `frontend/src/shared/styles/theme.css` and reusable styling in `frontend/src/shared/ui/` so visual refinements never leak into feature hooks, stores, or API clients.
