---
name: "Warm Academic Paper Light"
colors:
  background: "#FAF9F6"
  card: "#FFFFFF"
  surface: "#F3F1EC"
  muted: "#ECE9E2"
  border: "#E6E2DA"
  border-strong: "#D4CFC4"
  foreground: "#1F1E1B"
  muted-foreground: "#6B665E"
  subtle-foreground: "#8F8A81"
  primary: "#2F4F6F"
  primary-hover: "#253F59"
  primary-foreground: "#FFFFFF"
  highlight: "#D9822B"
  highlight-soft: "#FBF0DF"
  success: "#2E6F4E"
  warning: "#B26A00"
  destructive: "#A63A3A"
  destructive-foreground: "#FFFFFF"
typography:
  sans: '"Inter", "PingFang SC", "Noto Sans SC", system-ui, -apple-system, sans-serif'
  serif: '"Source Serif 4", "Noto Serif SC", Georgia, "Songti SC", serif'
  mono: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace'
  title:
    fontSize: "1.375rem"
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
    lineHeight: "1.3"
rounded:
  sm: "0.25rem"
  md: "0.375rem"
  lg: "0.5rem"
shadows:
  popover: "0 4px 16px -4px rgb(31 30 27 / 0.08), 0 1px 3px 0 rgb(31 30 27 / 0.05)"
---

# Design System: Warm Academic Paper Light

Implemented as Tailwind v4 `@theme` tokens in `frontend/src/shared/styles/theme.css` and base primitives in `frontend/src/shared/ui/`. Keep this file and `theme.css` in sync on any token change.

## 1. Visual Theme and Atmosphere

- **Aesthetic anchor**: Calm, scholarly light mode modeled on Readwise Reader, NotebookLM, and Linear's structural restraint.
- **Elevation model**: Flat surfaces separated by `1px` `border-border` hairlines and subtle warm-stone tonal shifts (`background` -> `surface` -> `card`). Reserve `shadow-popover` strictly for floating layers (selection toolbar, pinned Quick Chat popover, dropdowns, modals).
- **Color discipline**: Neutral warm-paper surfaces occupy 90%+ of every viewport; chromatic color is limited to `primary` (interactive focus/actions), `highlight` (annotations/citations), and semantic status badges.

## 2. Color Palette and Roles

Style all components exclusively through semantic Tailwind classes backed by `theme.css`:

- `bg-background` (`#FAF9F6`): Root application canvas and reading desk background.
- `bg-card` (`#FFFFFF`): Elevated reading surfaces (PDF paper sheets, note editors, chat panes, popovers).
- `bg-surface` (`#F3F1EC`): Secondary chrome (library sidebar tree, toolbars, table headers, code blocks).
- `bg-muted` (`#ECE9E2`): Hover fills, active tab fills, neutral badges.
- `border-border` / `border-border-strong`: Structural dividers and interactive resize handles.
- `text-foreground` / `text-muted-foreground` / `text-subtle-foreground`: Primary ink, metadata/timestamps, disabled/placeholder copy.
- `bg-primary` / `text-primary` (`#2F4F6F`): Primary CTA buttons, active navigation indicators, clickable citation links, focus rings.
- `bg-highlight-soft` / `border-highlight` (`#FBF0DF` / `#D9822B`): Text selection highlights, annotation markers, citation locate callouts.
- `text-success` / `text-warning` / `text-destructive`: Pipeline states (`ready`, `degraded`/`running`, `failed`) and destructive actions.

## 3. Typography Rules

- **UI chrome (`font-sans`)**: Toolbars, sidebars, tables, buttons, and chat messages (`13px`–`14px`).
- **Editorial accents (`font-serif`)**: Paper titles and AI summary section headings (`20px`–`22px`, `font-semibold`).
- **Structured identifiers (`font-mono`)**: Annotation IDs (`ANN-001`), page coordinates (`p.4`), citation badges, and status/version readouts (`12px`).

## 4. Component Stylings

- **Primitives**: Compose and extend `frontend/src/shared/ui/` (`shadcn/ui` conventions: `Button`, `Badge`, `Card`, `Input`, `Separator`) using `cn()` from `@/shared/lib/utils`.
- **Icons**: Use `lucide-react` with `strokeWidth={1.75}` (`size-3.5` / `size-4` / `size-4.5`).
- **Buttons**: `rounded-md`, compact heights (`h-7` sm, `h-8` md, `h-9` lg), solid `primary` fill for primary actions and `1px` `border-border` `bg-card` for secondary actions.
- **Containers & Cards**: `rounded-lg`, `border border-border`, `bg-card`, zero drop shadow.
- **Resizable Panes**: Use `react-resizable-panels` for multi-pane reader workspaces with `1px` `border-border` dividers that highlight to `border-border-strong` on drag/hover.

## 5. Layout Principles

- **Desktop-first**: Optimize for viewports `>= 1280px` and `14"` split-screen laptops; follow view contracts in `docs/需求分析/毕设需求规格说明书.md` §3.
- **Chrome heights**: Top app tab bar `36px`; secondary view/reader toolbars `40px`–`44px`.
- **Themeability boundary**: Keep all visual tokens in `frontend/src/shared/styles/theme.css` and reusable styling in `frontend/src/shared/ui/` so theme swaps or Stitch-driven layout refreshes leave feature hooks, stores, and API clients untouched.
