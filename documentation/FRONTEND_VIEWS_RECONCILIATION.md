# Frontend View Reconciliation

Mounted browser state changes through four distinct paths: watched entity
forms, collection refresh, deferred-operation completion, and notification
state. Collaborative documents use their own revision protocol in
[SYNC_DOCUMENTS.md](SYNC_DOCUMENTS.md).

## Authorities

| Surface | Authority | Browser owner |
| --- | --- | --- |
| Entity/form values | Fingerprint derived from durable state, effective restrictions, and own form version. | `EditWatcher` / `EditReconciler`. |
| Collection membership | Durable site/channel revision. | Core collection refresh. |
| Deferred work | `DeferredJob.status_revision` and destination metadata. | `DeferredOperationManager`. |
| Form operation lock | `DeferredJobLock`. | Form widget plus `form-lock` polling. |
| Notification badge/list | Durable aggregate with Redis invalidation projection. | Notification state/menu. |

The shared `PollingCoordinator` batches these descriptors, but their consumers
remain separate. A poll result is an invalidation signal; focused replacement
routes continue to own HTML and full data.

## Watched forms

The watcher, reconciler, review modals, and detached preview adapter live in
`forms/revisions/`. Core loads the watcher through `ensureEditWatcher()`;
the other modules remain internal to that service. Pure schema compatibility
comparisons live below them in `forms/representation.ts`. Page/Task migration,
remote-edit, and autofill notices share the FormWidget-owned `forms/reviewBar.ts`;
`forms/migrationNotice.ts` owns the independent read-only **View changes** dialog,
using the shared bar's action or a fallback banner for forms without review state.

A server-rendered entity anchor carries `data-key`, `data-fingerprint`, and,
for Page/Task forms, `data-modified`. An `lp-edited-marker` inside a form points
to a side-effect-free focused replacement route. `EditWatcher` starts from
markers rather than every `[lp-entity]` row and subscribes only active visible
forms.

Each marker keeps its own baseline. The root entity subscription supplies the
newest observed revision. An inactive form performs no replacement request; on
activation it compares baselines and catches up once when stale.

For a changed active form, `EditReconciler` uses
`forms/revisions/preview.ts::loadRevisionPreview()` to render the focused
response in a detached preview and compares normalized submissions:

- an unchanged saved baseline and schema leave the live form and draft intact;
- otherwise, equal state installs automatically unless projecting an unsaved or
  queued draft omitted incompatible fields;
- clean forms adopt a changed schema and its saved conversions automatically;
- dirty forms carry compatible local field IDs into the current schema;
- renderer-capable value drift offers field-by-field saved/local choices;
- a dirty non-renderer form offers **Reset form**;
- a queued non-renderer form offers queued versus saved whole-form state; and
- missing, inaccessible, or unsafe replacement falls back to **Reload page**.

Revision modals use the same adapter for saved/local previews. It clones
response DOM and delegates construction to the generic widget loader, leaving
the original response available for application to the live form.

When an online Update or Autofill start fails with a structured form conflict,
the response carries replacement HTML parsed by the request layer: the
reconciler refreshes saved values and opens the field chooser directly (clearing
the conflict if latest values already match, and releasing any pending submitter
on failure). If preview construction fails, the form retains its draft, falls
back to **Reload page**, and releases the submit control.

A visible active form is protected even when clean, and focused forms are
protected before the first input event. Probes are serialized per marker and
revision: identical overlap shares a request, and a newer follow-up cannot let
a slow earlier response overwrite current state.

Successful mutation responses carry `X-Lagniappe-Entity-Revisions`. The
originating request normally acknowledges those revisions because its own
response already reconciled the component. Poll-driven probes suppress the
acknowledgement until comparison completes.

## Collection refresh

Loaded list/table widgets opt in with `refreshScope = "collection"`. A changed
channel invokes the batched `/l/refresh` contract where supported, then falls
back to a widget's focused GET route. Data fetch and detached preparation
finish first; root fingerprint, row changes, deletions, supplemental nav, and
widget commits apply together.

Each row manifest contains `key`, `hash`, and `fingerprint`. The server loads the
parent revision. A changed parent or authorization revision triggers a root
membership/order query; an unchanged parent reuses the manifest's membership.
Both paths compare a batch of cached detail fingerprints.
It resolves only new, changed, or uncached rows with `Fetch.nested()` before
authorization and rendering. The view carries a separate authorization revision;
a change to that revision rechecks all candidates. Cache loss triggers canonical
loading rather than treating the row as deleted. Display/sort timestamps remain
independent of refresh fingerprints.

User rows identify their cached Page. A changed Users collection also refreshes
User-backed columns such as groups and last login. Form indexes retain full
fragment replacement when their collection revision changes.
Switching between regular and public Users follows all cursor pages before
replacing the table. A failed continuation leaves the previous mode intact.

Index-table deltas replace changed rows and insert or move only rows that are
out of order. Unchanged rows remain attached, preserving focus and local input
state. Existing sorting/filter controls still rebuild their row values and
apply the user's active sort after the server order is reconciled.

Forms never participate in generic collection replacement. Active, dirty,
queued, or staged-review rows are protected. Hidden clean rows may refresh
silently. If a changed row belongs to a loaded DOM collection whose widget has
not been instantiated, Core loads the collection owner before refreshing it.

Task-index refresh fingerprints include the same viewer-scoped Tasks revision as
their poll channel. Other index roots retain their established fingerprints.
Home widgets own independent channels—Notes, Tasks, Starred, Pages,
Projects, Categories, Ingress, and Tool Reports—so a change refreshes only its
consumer.

A loaded Page task list subscribes to the Tasks channel with a
`collection_revision` independent of the Page fingerprint so Task Form
restriction/schema changes invalidate the list without changing the Page's form
revision.

- While a task row in that list is open, collection refreshes update existing
  rows in place and defer sort-order moves until the task closes or a later
  refresh, preventing saves or autofill from shifting the form under the user.
  Unchanged row order keeps existing DOM elements mounted.
- If a mutation delta orders an unknown row key (e.g., created by another
  client), the widget falls back to fetching its focused list route through the
  usual draft-preserving path.
- Task title clicks delegate through Core's `lp-show` handler rather than a
  widget click listener; the delegated `component-opened` event handles
  viewport-aware scrolling of the expanded row.

Polling service startup also schedules widget subscription reconciliation.
A cached list can finish rendering before the deferred coordinator loads;
its render-time reconciliation cannot subscribe yet. Revisiting loaded widgets
when the coordinator becomes available prevents that ordering from permanently
losing the list's subscription. This background pass does not delay rendering.

`ToolReportList` owns a panel containing filter controls, empty-state messaging,
and a nested `ul[data-role="report-items"]`. Report rows expose `data-tool` and
`data-status`; filtering changes row visibility locally without dropping hidden
rows or their deferred-operation markers. Collection replacements preserve the
widget's selected categories and reapply counts and visibility. Its panel stays
visible when empty, so users can change filters after clearing executed reports.

Full-page saved Project filters subscribe to both their Filter/Project entity
revision and the Tasks channel. Both subscriptions run periodically while active.
Saved Category filters subscribe to their Filter/Category entity revision.
Their durable filter key and hash let `/l/refresh` recompute membership through
the saved filter cache. Restriction changes alter row fingerprints even when the
entity's modification timestamp is unchanged.
Only changed or newly visible rows need replacement HTML; unchanged authorized
rows keep their DOM. Temporary project status filters use the Tasks
channel but retain their complete focused route, including query parameters,
and fall back to replacing that collection from the route.

Star and delete are collection changes, not form revision changes. A committed
delete removes exact entity-key DOM nodes before collection and supplemental
navigation refresh.

## Deferred operations and form locks

An online deferred acknowledgement registers an opaque operation descriptor.
Server-rendered operation markers seed their current phase and revision; a
locally started operation requests an immediate check. The coordinator uses
adaptive backoff and rejects a status revision older than the one already
seen.

Operation markers may live on the view root (Report detail) or inside a loaded
widget (Home AI Reports). Startup checks both. All markers for one job share
one subscription and the newest observed status, including when a later HTML
fragment carries an older revision. Notifications have their own aggregate
cursor and focused list fetch; they do not subscribe to individual jobs.

A terminal HTML seed normally triggers an immediate operation poll because HTML
attributes omit the full destination contract. Task forms are an exception when
their HTML already embeds the terminal autofill status and review candidate
(needing no eager poll or form initialization). Closed task forms do not
subscribe to running operations; opening subscribes and checks immediately,
closing unsubscribes. Other terminal payloads advance the poll cursor only after
reconciliation succeeds so failed replacements stay retryable.

A successful autofill stays subscribed until its authoritative review candidate
arrives; a newer running autofill supersedes an older completed review notice
(restoring the older candidate if the newer run fails). If a remote-edit notice
is already active, it takes precedence over temporary loading state.

For subscribed jobs, terminal status causes `DeferredOperationManager` to locate
the declared source and destination (keyed by mounted widget when repeated) and
fetch authoritative replacement state rather than applying model output from the
poll payload.

PageInfo and TaskForm also consume `form-lock` (`data-operation-scope` before
the deferred manager starts; `data-form-state`, `data-operation-bootstrap`, and
`data-migration-notice` seed state without polling). Key form-operation rules:

- **Locking vs. review bar:** Only schema migration sets `deferredLock` and
  disables editing. Autofill renders progress/review in `forms/reviewBar.ts`
  inside the edited marker without disabling inputs or Submit; a focused
  remote-form response carrying an active operation registers it for polling
  while preserving newer local status, and progress banners never outlive their
  subscription.
- **Autofill review semantics:** Autofill never auto-replaces an actively viewed
  form, even when clean. Opening Review fetches the latest saved values before
  showing the chooser; stale modal choices must reopen before applying.
  Prompt-only refinement stays actor-private until the user applies values and
  performs an ordinary Update (which retires the historical autofill bootstrap).
- **Three-way precedence:** The chooser compares tab draft, saved state, and AI
  candidate (omitting unchanged baselines or duplicates). If any saved answer
  changed after the autofill's launch snapshot, proposed fields default to the
  latest saved value (while unsaved edits in the current tab still win and AI
  values remain selectable) so stale-context AI values are never preselected.
  Incompatible local values are shown as read-only reference cards and dropped
  when applied.
- **Task parent locks:** For a Task job owned by its parent Page, an unchanged
  Task entity poll still checks the matching operation lock so completion stages
  even when an earlier poll already refreshed saved values.

Ordinary polling pauses while hidden, unfocused, or offline. A visible tab in
an unfocused window may retain only connected, rendered operation progress for
at most ten minutes. Documents, forms, entities, ingress, collections, health,
and notification-only work remain suspended.

## Notifications

`X-Lagniappe-Notification-State` contains only Redis generation, revision, and
the combined ordinary-plus-unread-message count. It can arrive on `/l/ping`,
ordinary requests, or `/l/poll`.

The authenticated control is always rendered. It shows an indeterminate state
until the first authoritative projection, then shows the exact count including
zero. Opening the menu loads ordinary Notifications and the durable aggregate.
A changed cursor marks an already-loaded list stale; the list refreshes
immediately only while open.
If the first menu click arrives during a pending connectivity recovery, loading
waits for that cycle to settle and then checks the view's current online state.
It does not discard the click based on the previous offline state or send a
request when the cycle finishes offline.

The Messages entry represents the aggregate and cannot be cleared with
ordinary Notifications. **Clear All** affects ordinary rows only. Message
history is loaded by the Messages view, not by the menu query.

## Offline replay

Offline mutation records retain the request, entity revision precondition,
structured submission, ordinary fields, and files. Reconnect replays in order.
A revision mismatch hands the form to `EditReconciler`; a safely rebased form
updates the queued precondition and retries in the same ordered replay. A
choice-dependent conflict stays queued.

After server acceptance, the queue removes the durable record and live lookup
before publishing replay success or requesting a fresh entity poll. That order
prevents reconciliation from treating committed work as still queued.

## Change checklist

- Choose entity, collection, operation, lock, notification, or document
  authority explicitly.
- Keep poll payloads bounded and fetch rich state from focused routes.
- Protect active drafts and rows from generic replacement.
- Serialize overlapping probes by identity and revision.
- Make terminal operation status trigger a refetch, not a success assumption.
- Test stale response rejection, hidden/active transitions, and offline replay
  at the JavaScript or E2E layer appropriate to the behavior.
