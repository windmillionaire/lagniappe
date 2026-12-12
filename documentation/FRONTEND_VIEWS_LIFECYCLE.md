# Frontend View Lifecycle

This guide covers startup, readiness, structural DOM commits, component
activation, and create/update requests. For server-state invalidation after the
view is mounted, read
[FRONTEND_VIEWS_RECONCILIATION.md](FRONTEND_VIEWS_RECONCILIATION.md).

## Startup boundaries

`main.ts` finds `[lp-view]`, imports the matching stable entry from
`viewRegistry.ts`, constructs it, and calls `init()`.

```text
DOMContentLoaded
  -> main.initialize()
  -> getView()
  -> ShellView.init()
       install delegated interaction and cold-control handlers
       publish interaction-ready
  -> concrete view prepares structural state
  -> view.publish()
       set initialized and _lp_view
       publish view-ready
  -> start root polling, visible prefetch, and document sync when present
  -> inspect storage and warm capability-gated services
  -> publish services-ready
```

Readiness markers name different boundaries:

| Boundary | Meaning |
| --- | --- |
| `data-interactive`, `lagniappe:interaction-ready` | Delegated input is protected and can lazy-load its owner. |
| `initialized`, `lagniappe:view-ready` | Structural view initialization is complete. |
| `lagniappe:services-ready` | Capability-gated private service warming completed. |
| `window.__CONNECTIVITY_READY__` | The latest background connectivity cycle settled. |
| navigation transition ready/settled globals | Cross-document visual transition observation only. |

Component rendering does not wait for storage inspection, offline replay,
Notifications, or optional managers. A direct consumer calls the matching
`ensure...()` method and shares its single-flight promise.

The background health ping has a five-second deadline, including browser
scheduling and connection setup. A slow response alone must not disable online
controls after only half a second; network errors and browser offline events
still update connectivity immediately.

Cold controls prevent a native action when required, set `aria-busy`, import
their owner, and replay the intended action. A failed import clears the busy
and single-flight state so the next interaction can retry. Global Search keeps
its native GET submit available until `SearchBox` takes over.

## Retryable UI actions

A retryable action owns one local single-flight promise. It snapshots the state
being submitted, disables its initiating control, and sets `aria-disabled` and
`aria-busy` before starting the request. An explicit successful response may
commit authoritative state; an acknowledgement must not mark newer local edits
as saved. Non-OK responses and thrown errors keep persistent, accessible error
feedback and release the connected control in `finally`. Release restores the
original label/presentation and focus only when focus has not moved elsewhere.

Successful navigation, removal, or authoritative DOM replacement is terminal,
so the obsolete control is not restored. Teardown similarly prevents late
settlement from publishing UI. Domain state still has an owner: for example,
connectivity owns save visibility and ingress owns its polling subscription.
An ingress stop pauses polling while pending and restores it if the stop fails;
successful stage responses replace the controls from server state.

## Transition policy

Cross-document navigation uses the CSS View Transition opt-in. In-page
structural changes use `withTransition()` from `shared/transitions.ts` with a
synchronous callback. That module owns the single shared queue; consumers,
including the `showBriefly()` utility, import it directly.

Before that callback, finish:

- network requests;
- dynamic imports;
- widget activation;
- detached rendering; and
- any other awaited preparation.

The callback may only commit prepared connected-DOM changes. Calls made in the
same microtask join one serialized synchronous commit batch and every callback
runs once. In-page commits do not invoke `document.startViewTransition()`;
returning a Promise from a commit callback is treated as a programming error
and reported rather than awaited inside the commit.

Use `withTransition()` for coordinated structural DOM updates. Update progress
text, editor content/caret state, pointer-driven tables, and stable counters
directly. Keep the main header in the root layout layer rather than giving it
an independent `view-transition-name` that would paint above body-mounted
modals and dropdowns during cross-document navigation.

## Component navigation

`Core.renderComponent(trigger)` parses `componentId:widgetName` from `lp-show`
or `lp-close`.

- `active` reopens the selected widget or the default.
- `default` resolves the component's `data-default`.
- `nav` activates a standalone selector nav.
- `data-toggle="true"` hides an already-active target.

The view awaits `component.activate()` and `prepareRender()`, then calls
`component.render()` inside `withTransition()`. A trigger for an unloaded
`lp-load` or `lp-prefetch` widget carries `data-loading` and `aria-busy` until
preparation finishes.
After a user-triggered open commits, the view emits `component-opened` with the
component and original trigger. Widgets can respond to the completed action
without installing another click handler for the same control.

At concrete view publication, components marked `lp-prefetch` start loading
their child widget targets marked the same way. The response is held for later
activation; prefetch does not make the widget visible.

## Submit routing

`SubmissionManager` owns the root `submit` handler. It:

1. resolves the containing `ViewComponent`;
2. collects `FormData` from all active widgets in that component;
3. appends the submitter's `data-role`; and
4. routes to POST for `lp-create` or PUT for `lp-update`.

If asynchronous preparation finishes after the original form or widget was
disconnected or deactivated, the submit is abandoned.

When offline, only a form marked `lp-offline` whose widget implements
`offline(context)` may queue. Other forms show `Server Offline` and do not send
a request. Deferred forms are online-only.

## Create

The shell holds its per-form submission guard until the create request and
its response handling finish. For a report, this covers queueing the job.
The user can keep editing while the request is pending. The report widget
captures the form before upload preparation and resets it only if the
instructions, selected files, and auto-execute setting still match. A changed
draft keeps its local files and discards upload tokens used by the queued job.

For an ordinary POST:

1. `request.post()` obtains the response;
2. source and destination widgets run `created()` and `prereconcile()` against
   detached/prepared state;
3. one transition commits source reset, destination content, component
   visibility, and nav; and
4. the response's entity revisions update local reconciliation baselines.

`data-destination="componentId:WidgetName"` names the receiving widget. Offline
create uses the same destination contract for optimistic rendering and leaves
the source in queued state.

A deferred create may return immediate destination HTML with `background:
true`; that HTML renders and the source resets while operation tracking
continues. Without destination HTML, the source shows its pending state until
the terminal operation refreshes the destination.

## Update

For an ordinary PUT, the active widget consumes response schema/submission or
component HTML, prepares its replacement, and commits replacement plus nav and
visibility in one transition. Unloaded widget targets may be replaced directly;
loaded widgets retain their instance and run their update contract.

Task-row updates remove missing widgets only when the Task component owns them.
Nested components keep their own widgets, so an already-loaded history table
retains its rows and column controls during ordinary updates.

Completion and reopening wait for server acceptance, then replace the Task with
a closed row and move it in one transition. That commit destroys the old widgets;
opening history again loads the latest archived completions.

An offline update stores the mutation and keeps the form in `Queued Sync`.
Successful replay triggers a fresh poll/EditWatcher pass; it does not directly
install the replay response as authoritative form state.

## Response envelope

Shared envelope handling lives in `views/base/reconciliation.ts::handleResponseEnvelope()`
(called by `Core`, `SubmissionManager`, and view helpers) and recognizes:

- `reload` for a full navigation reload;
- `redirect` for navigation redirects;
- `error` for widget/component validation display;
- `modal` for returned modal HTML; and
- `html` for detached fragment parsing.

Form conflict responses return HTTP `409` JSON with an explicit `conflict_kind`
discriminator (`"lock"`, `"revision"`, `"offline_fingerprint"`, or
`"generation"`). `SubmissionManager` routes `"lock"` (and `already_running`)
before form-review conflicts so active deferred locks never open a revision
chooser. Client validation errors and inline table cell patches (`PATCH`)
continue returning plain-text HTTP `422`. The current Task stays in place. Open
widgets display their own errors; closed components use the component message
slot even when a previously opened widget is still loaded. These errors stay
visible while the user waits or retries. An accepted completion/reopening
replaces the task row and clears its error along with the old row.

A deferred acknowledgement is handled separately from ordinary create/update
reconciliation. It marks the source successful as configured and registers the
opaque operation; terminal status later drives the authoritative destination
fetch.

## Destruction and navigation

`destroy()` removes root, media-query, document bootstrap, and temporary
pointer listeners, even when a lazy load is pending. Views, components, and
widgets compose `Disposables` (`shared/disposables.ts`) for listeners, timers,
`AbortController`s, and nested disposables, and `CoalescingRunner`
(`shared/coalescingRunner.ts`) for serialized latest-wins or batch-drain async
workflows. `ViewComponent.destroy()` recursively destroys every nested
`ViewComponent`, every loaded widget across all layers, and its `NavElement`,
and removes itself from the view's component registry. Replacing a component
stages the replacement off-DOM via `createDetachedComponent()`, commits it via
`attachComponent()`, and destroys the displaced tree synchronously. Do not leave
page-scoped work attached to globals after navigation.

Asynchronous UI owners use `QueryLifecycle` (`shared/queryLifecycle.ts`) epoch
and token guards in addition to transport cancellation, and return pure
`prepare() => commit()` closures where commits run inside `withTransition()`. A
prepared result re-checks that its view and logical input owner are current
immediately before publishing connected DOM. Base combobox mutation/open methods
reject work after destroy as defense in depth.

`ViewComponent` tracks widgets by explicit layer (`primary`, `mode`, `overlay`),
so an overlay widget such as `TableVisibility` can open alongside an active
`mode` widget such as `TableEditor` without deactivating it. Containers emit
row-lifecycle notifications (`onRowLifecycle()`) before replacing or removing
rows, allowing table helpers to release row state without hard-coded widget
coupling. `TableEditor` and `TableSorting` have terminal, idempotent `destroy()`
hooks. Sorting removes its root listener and generated desktop/mobile controls
without clearing persisted sort preferences. Quick Edit owns its field
instances, pending field preparation, row listeners, and saved-feedback timers.
Cell opens and checkbox batches use `QueryLifecycle` tokens and re-check
ownership inside the DOM commit. Replaced, superseded, or closed preparations
release their fields. `IndexTable` notifies row-lifecycle subscribers before
replacing/removing rows and refreshes checkbox controls for the current rows
afterward, including rows detached by view-level deletion reconciliation.

Closing Quick Edit discards unsent drafts and field preparation immediately.
Already-submitted PATCHes continue independently of their field instances; the
submitting cell remains busy and inert until settlement. Repeated commits share
that cell's pending request. Success updates only the original surviving cell,
and failure remains visible inline, including after closure. A current failed
editor retains its draft for retry. Settlement cannot close a newer editor or
move its focus; removed rows and destroyed widgets reject late UI publication.
Opening the column-visibility picker continues to preserve Quick Edit.

Top-layer overlays are owned by exact instance references, never rediscovered by
a global ID during teardown. Modals render as native `<dialog id="modal" closedby="any">`
elements via `showModal()` (with a Safari `closedBy` backdrop fallback and pure-CSS
scroll containment); `Modal.remove()` detaches a reusable modal instance, while
`destroy()` permanently rejects late attachment. Floating overlays use the native
Popover API (`popover="auto"` for light-dismiss menus, `NavMenu`, `FilterBar`,
`TableVisibility`, `EmbeddedTableVisibility`, `DatePicker`, and `Dropdown`;
`popover="manual"` for text-input `Combobox` and editor `LinkPopover`/`Mention`
overlays) mounted into `overlayHostFor(anchor)` (`[popover]:popover-open` →
`dialog[open]` → `document.body`) so nested overlays stay interactive and stack in
top-layer order. `OfflineModal` stores one trigger callback so enable/disable/destroy
are idempotent. Core and standalone Builder views retain their SearchBox and modal
services, and destroy any manager whose initialization finishes after its view is gone.
