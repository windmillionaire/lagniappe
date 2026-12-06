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

The watcher, reconciler, and review modals live in `forms/revisions/`. Core
loads the watcher through `ensureEditWatcher()`; the other modules remain
internal to that service. Pure schema compatibility comparisons live in
`forms/representation.ts`, canonical pure-data snapshots live in
`forms/stateSnapshot.ts`, and per-form reconciliation/operation state lives in
`forms/syncState.ts` (`FormSyncState` + pure `deriveBanner()`). `forms/reviewBar.ts`
(`renderBanner()`) is the sole DOM writer for `[lp-edited-marker]` across remote
edits, form-change locks, autofill progress/reviews, and migration notices;
`forms/migrationNotice.ts` owns the independent read-only **View changes**
dialog.

A server-rendered entity anchor carries `data-key`, `data-fingerprint`, and,
for Page/Task forms, `data-modified`. An `lp-edited-marker` inside a form points
to a side-effect-free focused replacement route. `EditWatcher` starts from
markers rather than every `[lp-entity]` row and subscribes only active visible
forms.

Each marker keeps its own baseline. The root entity subscription supplies the
newest observed revision. An inactive form performs no replacement request; on
activation it compares baselines and catches up once when stale.

For a changed active form, `EditReconciler` verifies `widget.canApplyRevision(response)`
and compares pure-data canonical snapshots (`widget.extractRemoteSnapshot(response)`,
`widget.projectLocalSnapshot(response, local)`, and `widget.revisionSnapshot()`)
without instantiating ghost widgets or touching live DOM:

- an unchanged saved baseline and schema leave the live form and draft intact;
- otherwise, equal state installs automatically unless projecting an unsaved or
  queued draft omitted incompatible fields;
- clean forms adopt a changed schema and its saved conversions automatically;
- dirty forms carry compatible local field IDs into the current schema;
- renderer-capable value drift offers field-by-field saved/local choices;
- a dirty non-renderer form offers **Reset form**;
- a queued non-renderer form offers queued versus saved whole-form state; and
- missing, inaccessible, or unsafe replacement falls back to **Reload page**.

`FormRevisionModal` renders saved/local/AI field previews using standalone
readonly `FormRenderer` instances that are destroyed in `finally` (including on
partial rejection). `WholeFormRevisionModal` formats canonical snapshot diffs
directly.

When an online Update or Autofill start fails with an HTTP `409` structured form
conflict (`conflict_kind`: `"revision"`, `"offline_fingerprint"`, or
`"generation"`), the request layer parses both replacement HTML and
`X-Lagniappe-Entity-Revisions` without acknowledging the entity as synced. The
reconciler refreshes saved values and opens the field chooser directly (clearing
the conflict if latest values already match, and releasing any pending submitter
on failure). Lock conflicts (`conflict_kind: "lock"` / `already_running: true`)
route to the deferred-lock handler instead of conflict review. If replacement
handling fails, the form retains its draft, falls back to **Reload page**, and
releases the submit control.

Widget protection is reported structurally via `widget.protectionState()`
(`"conflict" | "dirty" | "active" | "none"`), which reads `FormSyncState.remoteConflict`
instead of inspecting `[lp-edited-marker]` visibility (so passive migration
notices never block collection refreshes). A visible active form is protected
even when clean, and focused forms are protected before the first input event.
Probes are serialized per marker via `CoalescingRunner` and guarded by
`QueryLifecycle` tokens: identical overlap shares a request, and a newer
follow-up cannot let a slow earlier response overwrite current state.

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

All keyed row collections (`IndexTable`, `Users`, `PageTaskList`, `BaseList`,
`HomeTaskList`, `HomeActivityList`, and `OfflineQueue` row reconciliation) share
the single engine in `views/base/keyedCollection.ts`
(`reconcileKeyedCollection()`, `prepareKeyedDelta()`, `diffRowsToDelta()`).
It replaces changed rows, inserts or moves only out-of-order rows with minimal
DOM moves (preserving focus, sentinel rows, and unchanged mounted subtrees),
routes rows across multi-bucket containers (e.g. open vs. completed tasks),
defers order moves when a policy requests it, protects active/dirty/conflict
rows via `protectedKeys`, fires `onBeforeRemove`/`onBeforeReplace` row-lifecycle
hooks, and discards prepared async payloads if superseded before commit.
Existing sorting/filter controls still rebuild their row values and apply the
user's active sort after server order is reconciled.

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

`/l/refresh` serves `page-tasks`, `page-index`, `task-index`, and `user-index`.
Filtered table views (`FilterBar` saved or temporary filters) and Form indexes
fall back to replacing their collection from their focused route. Restriction
changes alter row fingerprints even when the entity's modification timestamp is
unchanged.

Star and delete are collection changes, not form revision changes. A committed
delete removes exact entity-key DOM nodes before collection and supplemental
navigation refresh.

## Deferred operations and form locks

An online deferred acknowledgement registers an opaque operation descriptor.
Server-rendered operation markers seed their current phase and revision; a
locally started operation requests an immediate check. `PollingCoordinator`
uses adaptive backoff, checks whether any subscriber needs another cycle after
dispatching results (preventing wakeups triggered mid-flight from stalling), and
rejects status revisions older than the one already seen.

`DeferredOperationManager` supports pluggable scope adapters
(`DeferredOperationAdapter`, registered via `registerAdapter()` or
`registerDeferredOperationAdapter()`) for scan gating, decoration, rendering,
poll-delay presentation, and terminal reconciliation checks; `FORM_REVIEW_ADAPTER`
routes both `autofill` and `form-change` updates (including poll delays) through
`renderBanner()` without injecting duplicate progress markup.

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
the deferred manager starts; `data-form-state` and `data-migration-notice` seed
operation, review, and migration state without polling, with
`data-operation-status` fallback reserved for non-form operation markers). Key
form-operation rules:

- **Locking vs. review bar:** `FormSyncState` + `deriveBanner()` drive all
  `[lp-edited-marker]` copy, actions, and form-change lock control disabling.
  Only schema migration (`form-change` / `blocks_edit`) locks inputs and Submit;
  autofill renders progress, delay, cancellation, failure, and review actions
  without disabling editing. A focused remote-form response carrying an active
  operation registers it for polling while preserving newer local status, and
  progress banners never outlive their subscription.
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
structured submission, ordinary fields, and files. `OfflineQueue.replay()` is
strictly single-flight and replays commands in order. An HTTP `409`
`offline_fingerprint` mismatch (enforced on Page, Task, and Category updates)
hands the form to `EditReconciler`; a safely rebased form updates the queued
precondition and retries in the same ordered pass. An HTTP `409` `lock` response
blocks replay without opening a conflict modal, and a choice-dependent conflict
stays queued. Personal task offline creates (`POST /tasks/<key>/personal`) use
`offline-id` deduplication matching `Note.save_idempotent()`.

After server acceptance (returning minimal `{"ok": true}` +
`X-Lagniappe-Entity-Revisions` + sync notification for Page and Task updates),
the queue removes the durable record and live lookup before publishing replay
success or requesting a fresh entity poll. That order prevents reconciliation
from treating committed work as still queued.

## Change checklist

- Choose entity, collection, operation, lock, notification, or document
  authority explicitly.
- Keep poll payloads bounded and fetch rich state from focused routes.
- Protect active drafts and rows from generic replacement.
- Serialize overlapping probes by identity and revision.
- Make terminal operation status trigger a refetch, not a success assumption.
- Test stale response rejection, hidden/active transitions, and offline replay
  at the JavaScript or E2E layer appropriate to the behavior.
