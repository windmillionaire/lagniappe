# Form and Offline Synchronization

Ordinary forms do not send field patches or register collaborative presence.
They use durable entity revisions for external-edit detection and explicit
IndexedDB commands for opted-in offline submissions.

## Committed form edits

`EditWatcher` discovers `lp-edited-marker` forms and records a baseline from
their nearest fingerprinted entity anchor. It subscribes only active visible
forms; a root form reuses the root entity subscription.

When a fingerprint changes, the watcher loads the form's focused replacement
route and delegates normalized comparison to `EditReconciler`:

- equivalent values acknowledge automatically unless the comparison omits
  incompatible fields from an unsaved or queued draft;
- clean forms adopt schema changes automatically, including saved conversions;
- dirty forms carry compatible local field IDs into the current schema;
- renderer-backed value drift offers per-field saved/local choices;
- dirty simple forms offer reset;
- queued simple forms offer queued or saved whole-form state; and
- unsafe or unavailable replacements require a page reload.

Inactive forms retain their baseline and catch up when activated. Overlapping
probes are serialized by marker and revision. See
[FRONTEND_VIEWS_RECONCILIATION.md](FRONTEND_VIEWS_RECONCILIATION.md#watched-forms).

## Account ownership

The signed-in layout renders the account hash in the `offline-owner` meta
element. Both document edits and queued form mutations live in a separate
`offline-db:<account hash>` IndexedDB database for that account. Startup
discovery, replay and cleanup use the same database. Without a rendered owner
the client reads no pending work and refuses writes. The old unscoped
`offline-db` remains untouched because its records have no reliable owner.

Queued requests and document writes send `X-Lagniappe-Offline-Owner`.
The server compares it with the authenticated user before handling the write.
A stale tab cannot replay work after a different account signs in. Returning
to the original account makes its pending work available again.

## OfflineQueue

Only a create/update form with `lp-offline` and a widget
`offline(context)` implementation may queue. IndexedDB stores:

- method, route, submitter role, and destination;
- entity fingerprint/modified precondition;
- structured FormRenderer values, their originating schema, and ordinary fields;
- selected Files; and
- enough optimistic UI state to restore the queued record.

Local drafts are not durable until the User submits them.

Every IndexedDB helper resolves only after both its requested operation has
finished and the containing transaction emits `complete`. Request-level
success is not a durability acknowledgement. Transaction errors, aborts,
executor failures, and unexpected database closure reject once with the first
useful error and close the database connection. Read-only helpers use the same
boundary so callers always observe results from a completed transaction.

Reconnect replays commands in order via a single-flight `OfflineQueue.replay()`
pass. An HTTP `409` `offline_fingerprint` mismatch (enforced on Page, Task, and
Category updates) retains the command and opens the same reconciliation path
used for an external edit. If current schema/state can safely rebase the queued
submission, the queue saves the new precondition and retries within the same
ordered pass. An HTTP `409` `lock` response keeps the command queued without
opening a conflict modal; a conflict needing User choice remains queued and
blocks later commands. Personal task creates (`POST /tasks/<key>/personal`)
deduplicate retries via `offline-id` (`Task.save_idempotent()`), matching
`Note.save_idempotent()`. After a reload, comparison and review use the
persisted command's values and schema, not the newly rendered saved form.
If the form mounts after replay found the conflict, it receives the retained
conflict when it initializes.

Home task completions persist the operation ID and displayed Task fingerprint
in the queued form data. Every retry sends the same pair. A `409`
`stale_occurrence` cancels only that command and allows later commands to run.
The mounted Home list tells the user to review the current task. Never rebase
a completion onto a different occurrence.

After acceptance (minimal `{"ok": true}` + `X-Lagniappe-Entity-Revisions` + sync
notification for Page and Task updates), the queue removes the IndexedDB record
and live lookup before requesting an immediate entity poll. That ordering
prevents the watcher from mistaking accepted work for a pending local mutation.

## Startup and reconnect

Forms render authoritative server HTML without inspecting IndexedDB. Initial
replay waits for view publication and remains background work. Reconnect resumes
polling, document sync, EditWatcher, and visible refresh without waiting for
queue hydration or replay.

Code that needs to create a record calls `ensureOfflineQueue()`. `replayReady`
is an observation boundary for the current reconnect pass, not a rendering
prerequisite.

## Deferred form locks

Autofill's durable `DeferredJobLock` reserves one AI operation for the target;
it does not block ordinary editing or saving. Page/Task HTML bootstraps operation
status and review candidates. Focused form and task-list ETags include operation
revisions, and `form-lock` polling detects subsequent starts in other tabs.
Schema migration retains its real writer fence (`blocks_edit=true`).

The shared bar above Submit combines running autofill (Cancel), completed
autofill (Review), saved schema conversions (View changes), and another editor's
saved changes.
Completion does not replace an actively viewed or dirty form. The review modal
compares current, saved, and compatible AI-proposed values. Incompatible local
draft values remain visible as reference cards without selection controls.
Acceptance changes the open form only; ordinary Update persists it.
Prompt-only AI refinement produces a
private candidate for the requesting editor, not an immediate saved answer.

Online Page/Task form writes carry `form-revision` as well as `form-generation`.
The server checks those baselines and fences the eventual commit with the loaded
row; mismatches return unified HTTP `409` JSON conflict envelopes with
`conflict_kind` (`"revision"` or `"generation"`, plus `"lock"` for active
deferred locks) and leave the draft untouched. Missing baselines require review,
including pre-upgrade cached clients. Duplicate AI starts likewise return HTTP
`409` (`conflict_kind: "lock"`) and do not acknowledge or clear the submitted
draft. Inline table cell `PATCH` endpoints keep HTTP `422` when generation does
not match.

A pending deterministic Form change also pauses every attached Page/Task. Its
Form-owned marker remains authoritative after job failure or expiry, so an old
terminal autofill descriptor cannot unlock partially converted submissions.
Builder recovery finishes or cancels the Form change through its dedicated route.

Submission forms and quick-edit requests carry their rendered generation. The
server rejects old representations after publication. Reconciliation checks field
type, cardinality, option identities and table columns before carrying local
values forward. Removed or incompatible local fields remain visible in the
saved/local review, but cannot be selected into a schema that cannot represent
them. A dirty or queued form requires explicit review before discarding those
values. Compatible local fields can still be retained.

Check schema compatibility before accepting matching projected values. Projection
omits incompatible local fields, so equality with the saved submission does not
mean the original draft is safe to discard. Keep its original schema and values,
and any queued command, until the user resolves the review.

`pre_migration` feeds the independent informational **View changes** modal only
when saved values were converted, cleared or removed. Closing it never saves or
clears the durable notice; the next successful ordinary save/completion does.
Opening or reloading a clean form shows the current schema and saved values.
Successful ordinary saves consume explicitly reviewed AI references; another editor's
private candidate is unaffected.

## Service worker boundary

The service worker owns response caching and offline network behavior. It
receives only the versioned connectivity-state message and does not carry
application updates between windows. `OfflineQueue` and document IndexedDB are
page-owned modules, not service-worker queues.

See [FRONTEND_SERVICE_WORKER.md](FRONTEND_SERVICE_WORKER.md).

## Change checklist

- Do not initialize forms from queued storage.
- Keep offline queueing opt-in per widget.
- Preserve ordered replay and stop at unresolved conflict.
- Reuse the normal form reconciliation UI for revision changes.
- Remove accepted records before publishing success.
- Keep service-worker caching separate from application mutation replay.
