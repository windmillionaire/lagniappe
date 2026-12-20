---
name: lagniappe-ui
description: >-
  Lagniappe UI primitives, Jinja macros, semantic style/icon registries, and visual
  design defaults. Use BEFORE writing or modifying any UI markup, Jinja template
  (lagniappe/web/templates/), frontend DOM/widget/view (src/script/), or stylesheet
  (src/style/) so generated elements match Lagniappe's native controls instead of
  raw browser defaults or generic Tailwind styles.
---

# Lagniappe UI Primitives & Design Language

Before writing raw HTML elements or ad-hoc Tailwind utility strings in templates or
TypeScript, check the default Lagniappe primitive below. For full macro signatures,
TypeScript helper parameters, and curated `styles.yaml` families, read
[references/ui-catalog.md](./references/ui-catalog.md).

## Stop & Check Decision Table

| UI Element | Server (Jinja) Default | Frontend (TypeScript) Default | Never Do |
| --- | --- | --- | --- |
| **Collapsible / Accordion** | `common.disclosure(...)` (or `manual/macros.html::disclosure` in manual) | `primitives.disclosure(...)` (`elements/primitives.ts`) | Bare `<details><summary>` with browser disclosure triangle |
| **Select Dropdown** | `common.select(...)` (`lp-select` + `styles.select.*`) + `initSelectBoxes()` | `primitives.select(...)` + `SelectBox` / `initSelectBoxes()` (`elements/combobox/index.ts`) | Bare browser `<select>` without `lp-select` & `SelectBox` |
| **Badge / Pill / Counter** | `badge.pill(...)`, `badge.entity_badge(...)`, `badge.badge(...)` (`badge.html`) | `primitives.badge({ ..., variant })` / `STYLES.badge.{default,compact,neutral,count}` | `rounded-full` text pills; omitting `.lp-badge` or child `<span>` |
| **Segmented Toggle Bar** | `styles.{task.schedule,filterBar,permissions}.seg*`, `styles.home.reportFilter*` | Same `STYLES.*` hooks | `rounded-full` pill tabs or custom unstyled radios |
| **Checkbox / Radio** | `common.checkbox(...)` / `styles.{checkbox,radio}.*` | `primitives.checkbox(...)` / `primitives.radio(...)` | Unstyled native checkbox or local `makeStyledCheckbox` helper |
| **Buttons & Icon Controls** | `controls.html` (`star`, `delete`, `close`, `help`, `expand`, `reset`, `page_controls`), `styles.button.*` | `buttons.{default,submit,active}` (`elements/buttons.ts`) | Ad-hoc button classes or icon buttons without `action-icon-button` |
| **Entity Links / Names / Dates** | `common.format_name(...)`, `common.url(...)`, `common.name_separator()` | `formatting.{name,iconLabel,date,time,url,email}` (`elements/formatting.ts`) | Hand-building entity URLs or breadcrumb markup |
| **Entity Action Menus** | `menus.html` (`title`, `show`, `*_action`, `star`, `delete`, `link`, `divider`) | `Dropdown` (`elements/combobox/dropdown.ts`) | Custom absolute-positioned menu `<div>`s |
| **Modals** | `styles.modal.*` + `<dialog id="modal" closedby="any">` | `createModalDialog()` (`shared/modalShell.ts`) + `Modal` (`shared/modal.ts`) | Custom fixed backdrop `<div>`s or `alert()`/`confirm()` |
| **Popovers & Toasts** | Native `popover` attribute + `styles.dropdown.*` / `styles.filterBar.*` | `shared/popover.ts`, `showToast()` (`shared/toast.ts`) | Fixed z-index hacks outside top layer |
| **Date Inputs** | `<input type="date" class="{{ styles.input }}">` + `wrapDateInput()` | `primitives.input({ type: "date", label })` / `wrapDateInput()` | Raw date `<input>` without Lagniappe's calendar trigger |
| **Icons** | `render_icon("<id>", classes)` | `createIcon("<id>", classes)` / `setIcon(el, "<id>", classes)` (`shared/icons.ts`) | Raw `material-symbols-*` classes or glyph strings |
| **Colors & Dark Mode** | Semantic OKLCH tokens (`canvas`, `surface`, `surface-raised`, `base-*`, `kind-*`, `<entity>-*`, `delete-*`, `code`) | Same semantic tokens | Raw Tailwind palette (`gray-*`, `slate-*`, `blue-*`, `red-*`) |

## Core Visual Invariants

1. **Squarish badges with optical text centering (`.lp-badge`):**
   - Lagniappe badges, status chips, metadata tags, and numeric counters use **squarish `rounded-md` corners**—never `rounded-full`.
   - Always include `.lp-badge` (via `badge.pill(...)`, `styles.badge.{default,compact,neutral,count}`, or `primitives.badge(...)`) and wrap label text in a direct child `<span>` or `<a>`. `src/style/content.css` applies `@supports (text-box: trim-both cap alphabetic) { padding-block: 0.3em; text-box: trim-both cap alphabetic; }` on `.lp-badge > :is(a, span):not(.icon)` to center `Source Sans 3` vertically.
   - Reserve `rounded-full` strictly for true circles (`size-*` status dots, avatars, radio circles, circular back-to-top FABs), switch tracks/knobs, and progress/skeleton bars.

2. **Consistent `<details>` disclosures:**
   - Every collapsible `<details>` uses `class="group ..."` on `<details>`, `styles.disclosure.summary` (which hides the native browser triangle via `list-none [&::-webkit-details-marker]:hidden`), and a trailing `render_icon("down", styles.disclosure.chevron)` / `setIcon(el, "down", STYLES.disclosure.chevron)` that rotates 180° via `group-open:rotate-180`.
   - Prefer `common.disclosure(...)` in Jinja and `primitives.disclosure(...)` in TypeScript.

3. **Consistent `<select>` comboboxes:**
   - Never ship a bare browser `<select>`. Render via `common.select(...)` in Jinja or `primitives.select(...)` in TypeScript so it gets `lp-select`, `styles.select.{wrapper,default,icon}`, and the dropdown Material icon, then mount `SelectBox` (or call `initSelectBoxes(root)` from `elements/combobox/index.ts`, destroying instances on teardown).

4. **Semantic tokens & automatic light/dark mode:**
   - Use `data-kind="<entity>"` with `*-kind-{bg,light,default,dark,solid,solid-hover}` or explicit entity tokens (`page-*`, `task-*`, `project-*`, `form-*`, `category-*`, `user-*`, `note-*`, `file-*`, `delete-*`), `base-*`, `surface`, `surface-raised`, `canvas`, and `code`/`code-ink`. Never hardcode raw Tailwind grays/colors (`bg-gray-100`, `text-slate-700`, `border-red-400`).

5. **Style & icon registries stay in sync:**
   - Reuse existing keys in `src/style/styles.yaml` and `src/style/icons.yaml` before adding new ones.
   - When adding or modifying registry entries, update `surfaces`, `hooks`, and `css` links accurately and run `npm run dev` (never hand-edit `src/script/generated/*` or `lagniappe/web/start/styles/*`).

## Verification After UI Edits

Run these fast checks from `lagniappe/` before finishing any UI change:

```bash
npm run dev
venv/bin/python run.py ui-contracts --changed --check
venv/bin/python run.py style-contracts --check --fail-on warning
venv/bin/python run.py template-contracts --changed --check
npm run typecheck
npm run check
```
