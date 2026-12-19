# Frontend Views

The view system connects server-rendered Jinja HTML to browser behavior. Every
page has one view; views own components, components activate widgets, and
widgets own form fields, lists, tables, editors, and other leaf behavior.

```text
ShellView
  -> Core / Entity / EntityIndex (or a shell-only view)
       -> ViewComponent
            -> Widget
                 -> Elements
```

Read the focused guides for lifecycle and server-state behavior:

| Guide | Covers |
| --- | --- |
| [FRONTEND_VIEWS_LIFECYCLE.md](FRONTEND_VIEWS_LIFECYCLE.md) | Startup, readiness, transitions, component activation, and form submissions. |
| [FRONTEND_VIEWS_RECONCILIATION.md](FRONTEND_VIEWS_RECONCILIATION.md) | Polling, watched forms, collections, deferred operations, and notifications. |
| [FRONTEND_NAVIGATION.md](FRONTEND_NAVIGATION.md) | Template structure for components, widgets, nav, controls, and tabs. |
| [FRONTEND_TEMPLATES_ATTRIBUTES.md](FRONTEND_TEMPLATES_ATTRIBUTES.md) | Canonical `lp-*` and frontend-consumed `data-*` attributes. |

## ShellView

`views/base/shell.ts` installs the synchronous page shell. Before awaiting
feature code, storage, or network work, it installs delegated click, submit,
pointer, responsive-breakpoint, and cold-control handlers and publishes
`data-interactive="true"`.

Concrete views call `publish()` after structural initialization. Publication
sets `initialized`, stores `_lp_view`, and records `lagniappe:view-ready`.
Optional private services become ready later. Manual, Results, and Analytics
can use the shell without the component and authenticated-service stack.
The shell also delegates copy controls for the Manual command-block component,
so its padded, scrollable, copyable presentation can be reused in views such as
Admin without view-specific clipboard code.

Analytics renders only the selected tab. The first switch requests the other
tab's existing, permission-checked dashboard URL for the same period. A late
response fills only its own panel. Loaded panels retain their disclosure
state across switches. Changing the period starts a new view, and clearing
records refreshes just the affected panel. Unloaded panels are empty and
hidden. Browser Find can reveal a previously opened tab after initialization.

Analytics uses native `details`/`summary` disclosures for retention controls,
activity groups, run details, and aggregate breakdowns. Its delegated capture
listener loads activity rows when a group opens; a failed load can be retried
by closing and reopening the group. Run JSON is fetched on demand from the
existing diagnostic route, with a selectable-text fallback for denied clipboard
access. Both the browser tracker and the server event writer exclude the
`/analytics`, `/api`, `/mcp`, and `/l` route families from activity records,
including exact root paths. Human report-review pages under `/tools` remain
eligible for normal tracking. Existing historical records are not rewritten.

## Core

`views/base/core.ts` adds components and private application services. It owns:

- delegated control and `lp-show` routing;
- lazy component creation;
- create/update/load request flows;
- prefetch;
- modal and entity-menu loaders;
- service façades for polling, document sync, offline replay, watched forms,
  deferred operations, and Notifications; and
- collection and entity reconciliation.

`Core` reads `data-kind`, `data-hash`, `data-key`, and `data-readonly` from the
root. Lazy managers are obtained through idempotent `ensure...()` methods or
their readiness promises. Do not assume a manager exists merely because the
view is interactive.

Controls are delegated from the view root. `lp-control` handles help, star,
delete, pagination, close, and routed component controls; `lp-show` navigates
between widgets; `lp-link` forwards a row click to its title link. Entity table
rows use only the name column's title, so a nameless row cannot follow a related
form's link. Local widget
behavior such as table expansion stays with the widget instead of growing the
Core switch.

## Entity views

`views/base/entity.ts` extends Core for Page, Project, and File detail pages.
It owns:

- tab components marked `data-tab="true"`;
- active-tab persistence keyed by the entity hash;
- the shared mobile tab navigation; and
- moving secondary cards between desktop and mobile layouts.

Initial tab selection and later responsive changes prepare their state before
one synchronous commit. Each commit creates and runs its own tab and secondary
card reconciliation callbacks so overlapping preparations cannot consume another
update's layout state. Empty readonly document tabs are omitted; editors and
saved documents retain the document surface.

## Entity indexes

`views/base/index.ts` extends Core for User, Form, Category, and Task indexes.
It owns the tools component, inline table editing, and mobile controls.

`widgets/tables/` owns `IndexTable` and its sorting, editing, visibility,
aggregation (`aggregation.ts` + `aggregationMath.ts`, split into the lazy
`table-aggregation` chunk), and mobile controls. Each has a focused module
loaded through the existing widget registry names. `widgets/taskHistory.ts` owns
inline task-history embedded tables (with an `Expand` link to the full-page
view and without inline aggregation footers), reusing `EmbeddedTable` from
`elements/base/baseTable.ts`, which also owns the shared `BaseTable`.

`TableAggregation` mounts an opt-in Summary `<tfoot>` row (desktop sticky
footer / mobile top summary card) on tables marked `data-aggregatable="true"`
when toggled via `button[data-role="table-summary-toggle"]`. On Category and
Project tables it calculates strictly over loaded/visible DOM rows with zero
extra network fetches, surfacing a partial-load scope badge (`N loaded`) when
more continuation chunks remain. Preferences persist per table in
`localStorage`.

Large tables have two readiness stages. `TableVisibilityState` applies saved
column visibility before first paint. Category page indexes render the initial
25 rows immediately with a bounded on-demand continuation footer (`Load more`
fetches 100-row chunks; `Load all` drains the remaining chunks) instead of
auto-draining every row on page open. `TableSorting` controls appear
immediately; activating a column sort or restoring saved sort state while more
rows remain drains the remaining chunks on demand before sorting all rows.
Each column indexes all loaded data rows, including those hidden by another
filter. Active filters and ordering operate on the remaining visible rows.
Before replacing a column's index, restore the rows it hid so the current
filters can evaluate them again.

`FilterBar` tracks pending and successful saves by the conditions submitted
with each request. Editing those conditions while a save is pending updates
the button to reflect the filter currently on screen.
`FilterBar` Clear snapshots preserve the loaded rows and pending continuation
cursor for zero-round-trip restores, while collection refresh falls back to the
first batch when a table is still partially loaded. Task, Form, and User
indexes keep eager cursor continuation. `widgets/tables/visibilityState.ts`
stays in the build's `index-foundation` chunk and is imported directly by the
index view and the lazy visibility panel, which shares the view's state instance.

## Specialized views

- **Project model-task reordering:** Moving a row posts the full order to the
  Project's `reorder-models` endpoint (validated via the shared entity patch
  service), then reorders existing DOM rows in place without replacing open
  forms or discarding unsaved edits.
- **Help and Manual:** Help articles use `ShellView` directly with no entity
  polling or Report state; Markdown rendering is shared with the reference
  modal. Manual imports its section dropdown only on mobile. Its fictional
  examples bind to the chapter on first load and on section replacement.
  Keep them local to that DOM, without workspace reads, writes or storage.
  The permission scenarios illustrate specific cases, never authorize access.
- **Form Builder:** Owns an unsaved local schema and does not extend Core, but
  implements the shared connectivity `sync()` lifecycle. See
  [FRONTEND_BUILDER.md](FRONTEND_BUILDER.md).
- **Report reviews:** Initialize forms only when present. Skipping/restoring a
  schema action toggles its preview and pagination without mutating on failure.
  Starting a ready report rechecks that reviewed forms and submissions still
  match saved state; a stale review stays `ready` (leaving proposal actions
  visible) rather than launching a job.
- **Expanded Task History (`views/taskHistory.ts`):** Dedicated `ShellView`
  (`data-kind="task_history"`) rendered at `/tasks/<key>/history/view`. Fetches
  the compact ETag-cached `/tasks/<key>/history/data` series payload once,
  unifies columns across form generations, filters by date presets (`30d`,
  `90d`, `1y`, `All`), custom `DatePicker` bounds, search, and column filters,
  renders windowed table pages (50/100/250 rows), opens the existing
  `/tasks/<key>/completion-details` read-only modal on row click, and mounts
  `TableAggregation` open by default over the full active window. Its optional
  `HistoryChartsPanel` (`widgets/charts/historyCharts.ts` + `chartMath.ts`)
  lives in the lazy `history-charts` chunk and renders zero-dependency SVG
  charts (numeric/time line + OLS trendline + 7d/30d moving averages +
  raw/weekly/monthly rollups + LTTB downsampling + per-metric goal lines +
  form-generation dividers, stacked synced multi-metric comparison panels and
  X-vs-Y scatter plots with ±1 lag alignment and adaptive Pearson/group
  correlation KPIs, `Shade by` phase bands / colored & shaped points / split
  category lines / stacked cadence bars with interactive click-to-solo legends,
  boolean rate & streaks, categorical total or weekly/monthly stacked views,
  and completion cadence) synced live to the active window.
- **Page photo:** Page owns image visibility state (persisted in local storage
  for desktop; mobile uses the Image tab without coupling desktop visibility).
  `PagePhoto` activates only when visible/selected, owns image mutations, and
  only mounts its AI generation form when permitted. Before `initialized`, CSS
  keeps the mobile photo card hidden so it does not flash ahead of saved tab
  selection.

## ViewComponent

`views/base/component.ts` manages one `[lp-component]` element.

| State | Meaning |
| --- | --- |
| `active` | Current primary widget or standalone nav. |
| `widgets` | Loaded widgets by name. |
| `layers` | Active `mode` and `overlay` widgets coexisting with `primary`. |
| `visible` | Current component visibility. |
| `persistent` | Remains visible when inactive. |
| `nav` | Associated `NavElement`. |

`activate(name)` disables only conflicting widgets in the same layer (`primary`
vs. `mode` vs. `overlay`), resolves `default`, `active`, or `nav`, lazy-loads
the requested widget, follows its `lp-load` route when needed, applies
`data-if-empty`, and enables it. Network and initialization work finish before
`render()` commits component, widget, and nav visibility.

`updated(response)` prepares a component or widget replacement after PUT.
`created(response)` resolves the source widget's `data-destination` after POST.
Replacement components stage off-DOM via `createDetachedComponent()` and swap
into the live registry atomically via `attachComponent()`; `destroy()`
recursively cleans up nested components, widgets, and nav listeners. Both
return prepared work to the view transition boundary. Nested components
deactivate siblings and inherit the parent nav where needed.

Loaded collection widgets opt in with `refreshScope = "collection"` and use
`Widget.protectionState()` to shield active, dirty, or conflict-staged widgets.
`prepareCollectionRefresh()` resolves data and detached DOM first;
`refreshCollections()` commits all prepared changes together. Forms are never
generic collection refresh targets.

## Widget contract

`widgets/base/widget.ts` defines the base `Widget` class extended by all
behavioral widgets (`FormWidget`, `BaseList`, `BaseTable`, `BaseUpload`, and
leaf widgets). It owns `Disposables`, derived `readonly`, `isVisibleInTree()`,
`protectionState()` (`"conflict" | "dirty" | "active" | "none"`),
`rebindTarget()`, `onRowLifecycle()` pub/sub, `enable()`/`disable()`,
`reconcile()`, and terminal `destroy()`.

`widgets/loader.ts` maps `data-widget` names to lazy imports and caches one
instance per component. Unknown names receive `DefaultWidget` (extending
`Widget`), which provides visibility and configuration for simple show/hide
targets.

Specialized headless construction stays with its consuming feature:
`elements/editor/headless.ts` owns the headless document registry and lazy
construction used by offline document replay. Form revision comparisons operate
on pure-data snapshots (`forms/stateSnapshot.ts`) without constructing detached
form widgets. The generic loader does not import headless adapters.

`widgets/userSettings.ts` owns `UserSettings`, including user groups, Page
associations, notification preferences, and API-key controls. It and
`PagePermissions` independently extend `FormWidget`; their shared restriction
control is declared in HTML and owned by `FormController`.
`widgets/pageInfo.ts` owns Page information and creation.

Widgets implement only the lifecycle hooks they need:

| Member | Purpose |
| --- | --- |
| `init()` | One-time asynchronous setup. |
| `updated(response)` / `created(response)` | Prepare server response state. |
| `prereconcile()` | Finish imports, detached rendering, or data work. |
| `postreconcile()` | Commit connected-DOM work synchronously. |
| `protectionState()` | Report `"conflict" | "dirty" | "active" | "none"` to reconcilers. |
| `formData` | Contribute `FormData` to the component. |
| `showError(message)` | Present a validation error. |
| `destroy()` | Dispose listeners, timers, observers, and child resources. |

Loader settings come from the widget target, component, and view: key, kind,
readonly, visibility, persistence, endpoint registry, and parsed JSON values
such as schema, submission, conditions, columns, selected, preload, and options.

Most behavioral widgets extend `FormWidget`, `BaseList`, `BaseTable`, or
`BaseUpload`. See [FRONTEND_FORMS.md](FRONTEND_FORMS.md) and
[FRONTEND_ELEMENTS.md](FRONTEND_ELEMENTS.md).

## Change rules

- Install interaction handlers before awaited startup work.
- Keep network, imports, rendering preparation, and storage reads outside the
  synchronous DOM commit.
- Put feature behavior in the narrowest widget or manager that owns it.
- Use public `lp-*` / `data-*` contracts for template integration.
- Reconcile forms, collections, documents, and deferred jobs through their
  distinct authorities instead of a general refresh shortcut.
