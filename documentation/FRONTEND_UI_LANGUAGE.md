# Frontend UI Language & Primitives

Lagniappe enforces a cohesive visual language across server-rendered Jinja
templates (`lagniappe/web/templates/`) and TypeScript DOM modules
(`src/script/`). Reusable primitives, semantic style/icon registries, and static
UI contracts keep new surfaces aligned without relying on per-feature CSS fixes.

For the build pipeline and `styles.yaml` / `icons.yaml` ownership rules, see
[INFRA_BUILD_STYLES.md](INFRA_BUILD_STYLES.md). For combobox internals, see
[FRONTEND_COMBOBOX.md](FRONTEND_COMBOBOX.md). For visual audit rubrics, see
[REVIEW_GUIDE.md](../testing/site_review/REVIEW_GUIDE.md) and
[POLISH_GUIDE.md](../testing/site_review/POLISH_GUIDE.md).

## Ownership boundaries

| Concern | Server (Jinja) owner | Frontend (TypeScript) owner | Registry / CSS owner |
| --- | --- | --- | --- |
| Collapsible disclosures | `common.html::disclosure`, `manual/macros.html::disclosure` | `elements/primitives.ts::disclosure` | `styles.disclosure.{summary,chevron}` |
| Select dropdowns | `common.html::select` (`[lp-select]`) | `elements/primitives.ts::select`, `elements/combobox/index.ts::{SelectBox,initSelectBoxes}` | `styles.select.{wrapper,default,icon}` |
| Badges, pills & counters | `badge.html::{pill,entity_badge,badge,due_date_badge,...}` | `elements/primitives.ts::badge` | `styles.badge.{default,compact,neutral,count,icon}`, `.lp-badge` in `src/style/content.css` |
| Checkboxes & radios | `common.html::checkbox`, `styles.{checkbox,radio}.*` | `elements/primitives.ts::{checkbox,radio}` | `styles.{checkbox,radio}.*`, `src/style/forms.css` |
| Action buttons & controls | `controls.html`, `styles.button.*` | `elements/buttons.ts` | `styles.{button,toggle}.*`, `src/style/buttons.css` |
| Entity links & menus | `common.html::{format_name,url}`, `menus.html` | `elements/formatting.ts`, `elements/combobox/dropdown.ts` | `styles.{entity,link,dropdown}.*` |
| Modals, popovers & toasts | `styles.modal.*` on `<dialog id="modal" closedby="any">` | `shared/modalShell.ts`, `shared/modal.ts`, `shared/popover.ts`, `shared/toast.ts` | `styles.{modal,dropdown,toast}.*`, `src/style/content.css` |
| Date inputs | `<input type="date" class="{{ styles.input }}">` + `wrapDateInput()` | `elements/primitives.ts::{input,wrapDateInput}`, `elements/datePicker.ts` | `styles.datePicker.*`, `src/style/forms.css` |
| Icons | `render_icon(id, classes)` | `shared/icons.ts::{createIcon,setIcon}` | `src/style/icons.yaml`, `src/style/icons.css` |

## Key invariants

### Squarish badges and optical text centering
Lagniappe uses squarish `rounded-md` corners for badges, status chips, metadata
tags, and counter pills—never `rounded-full`. Every badge variant under
`styles.badge.*` includes the `.lp-badge` hook, and badge text lives inside a
direct child `<span>` or `<a>` so `src/style/content.css` can apply:

```css
@supports (text-box: trim-both cap alphabetic) {
  :is(.lp-badge, .task-chip-add) > :is(a, span):not(.icon),
  .lp-badge .flex > :is(a, span):not(.icon) {
    padding-block: 0.3em;
    text-box: trim-both cap alphabetic;
  }
}
```

This keeps `Source Sans 3` vertically centered inside compact pills across
browsers. `rounded-full` is reserved for true circles (`size-*` status dots,
avatars, radio indicators, circular back-to-top controls), switch tracks/knobs,
and progress or skeleton bars.

### Disclosures without native triangles
Every application `<details>` element suppresses the browser disclosure triangle
via `styles.disclosure.summary` (`list-none [&::-webkit-details-marker]:hidden`)
and displays a right-aligned rotating Material `down` chevron via
`styles.disclosure.chevron` (`group-open:rotate-180`), paired with `class="group"`
on `<details>`. Author new disclosures through `common.html::disclosure` or
`primitives.disclosure()`.

### Combobox selects instead of bare `<select>`
Application dropdown selects use `[lp-select]` + `styles.select.{wrapper,default,icon}`
and mount `SelectBox` (via `common.html::select` / `primitives.select()` and
`initSelectBoxes()` or `new SelectBox()`). `SelectBox` supports explicit
non-hidden empty-value options (such as `"Auto-detect"`) while still ignoring
hidden placeholder `<option value="" hidden>` elements, and dispatches a bubbling
`change` event on the backing `<select>` whenever the selection changes.

### Semantic OKLCH colors and icons
Use semantic tokens defined in `src/style/main.css` (`canvas`, `surface`,
`surface-raised`, `base-*`, `kind-*`, entity scales `page-*`/`task-*`/`project-*`/
`form-*`/`category-*`/`user-*`/`note-*`/`file-*`/`delete-*`, and `code`/`code-ink`)
so automatic light/dark mode remains WCAG-consistent. Raw Tailwind palette
utilities (`bg-gray-*`, `text-slate-*`, `border-blue-*`, `text-red-*`) are
disallowed in application templates and TypeScript. Icons are referenced strictly
by semantic ID from `src/style/icons.yaml` via `render_icon()`, `createIcon()`,
or `setIcon()`.

## Static enforcement

`testing/utility/ui_contracts.py` checks templates and TypeScript sources for
raw `<details>`, raw `<select>`, `rounded-full` text pills, raw Tailwind palette
colors, raw Material icon classes, and raw `<dialog>` elements outside narrowly
documented allowlists (such as TipTap document extensions and the 500 debug
traceback page):

```bash
venv/bin/python run.py ui-contracts --check
venv/bin/python run.py ui-contracts --changed --check
venv/bin/python run.py test testing/tests_tooling/test_022_ui_consistency_contracts.py
```

Workspace sessions also ship the `lagniappe-ui` skill (`.agents/skills/lagniappe-ui/`)
and a `PostToolUse` hook (`.agents/hooks.json`) that runs `ui_contracts.py` on
edited `.html` and `.ts` files so regressions are flagged immediately.

## Change checklist

1. Check `common.html`, `badge.html`, `controls.html`, `menus.html`,
   `elements/primitives.ts`, `elements/buttons.ts`, and `shared/` before writing
   new markup or DOM builders.
2. Reuse or add semantic entries in `src/style/styles.yaml` / `src/style/icons.yaml`
   and run `npm run dev` to regenerate bindings.
3. Run `venv/bin/python run.py ui-contracts --changed --check`,
   `venv/bin/python run.py style-contracts --check --fail-on warning`, and
   `venv/bin/python run.py template-contracts --changed --check`.
