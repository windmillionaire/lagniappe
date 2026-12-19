# Backend Task Entities

Task behavior spans `entities/task.py`, `properties/task_*`, and
`tools/tasks/`. Read this guide before changing completion, recurrence,
history, task moves, or task combination.

## Scheduling

The `Schedule` process property selects one of three stored schedule sections:

| Type | Contract |
| --- | --- |
| Recurring | Numeric interval plus day/week/month/year unit. |
| Scheduled | Daily, selected weekdays, or a structured monthly/yearly calendar rule. |
| Periodic | Structured interval generated from a free-form description. |

`properties/task_scheduling.py` owns the stored section shape;
`tools/tasks/scheduling.py` owns recurrence and postponement calculations.
Reviewed AI report actions validate and write the same structured schedule
without invoking the scheduling model during execution.

Generated schedule sections store the original prompt as `user-prompt`, matching
the process-property storage convention. Reopening and submitting an unchanged
prompt reuses the saved schedule without another model call. Successful
regeneration removes the old `user_prompt` spelling from that section; existing
records are not bulk-migrated.

Dates are stored in UTC and projected in the user's timezone. `Completed`,
`CompletedOn`, and `DueDate` remain separate values so a recurring task can
stay active while temporarily completed.

AI report imports interpret date-only completion evidence as local midnight for
the acting user, then store UTC. Both checkpoint allocation and event recording
pass that user explicitly so background execution uses the same calendar day
for live completions and older history, including across daylight-saving changes.
Existing imported timestamps are not rewritten.

Reviewed `update_task` patches change only supplied fields. Task identity,
attachments, dates, recurrence and history remain intact unless an allowed field
is explicitly changed. A date-only due date uses local midnight in the acting
user's timezone; `null` clears it. A schedule changes only when explicitly supplied.

Form reassignment requires every target answer field, including empty values.
The review shows removed answers. The new Form, answers, classification and any
shortened description commit together under exact source guards. Existing-Form
answer patches retain unmentioned fields. Completed Tasks cannot be restructured;
completion and completed-task movement remain separate operations. Model-task
Form changes apply to future Tasks; updating existing Tasks requires explicit
`update_task` actions. Schema migrations run in their own reviewed plan before
planning patches against the resulting schema.

Calendar schedules select valid calendar positions rather than clamping dates.
A monthly schedule for day 31 skips months without a 31st, and a yearly
February 29 schedule advances to the next leap year. Recurring and periodic
month/year intervals instead retain interval semantics, including end-of-month
clamping. Daily, weekly, and monthly calendar occurrences retain the prior due
date's local wall-clock time; yearly calendar occurrences use local midnight.

The skipped badge counts additional missed occurrences strictly after the earliest
of `postponed_from` and `due_date`, and strictly before today's local midnight.
The original outstanding occurrence and today's occurrence do not count as skipped.
Calendar schedules include valid later occurrences in the baseline's own month
or year; impossible dates remain excluded. A daily task due yesterday has zero
skipped occurrences; one due two days ago has one. A December 25 yearly rule with
a January 2023 baseline has two skipped occurrences by June 2025.
Periodic interval schedules use the same exclusive endpoints. Recurring schedules
restart from completion rather than accumulating skipped calendar occurrences.

## Completion and scheduled uncompletion

Completing a scheduled Task computes its next due date. If the date falls
within the Home window, completion immediately archives the occurrence and
reopens the Task. For later dates in production, the completion mutation
stores a `scheduled_uncomplete_token` and an absolute `scheduled_uncomplete_at`.
A post-commit effect creates a deterministic Cloud Task. The Task stays
active with `completed=True` until a matching token clears completion state.

Home completion requests carry a fresh `operation_id` per checkbox and the
rendered Task fingerprint as `expected_occurrence`. The Task and its history
commit under a guard on the loaded row, together with one actor-scoped
`completion_receipt`. An exact retry returns the current Home projection
without saving. After a later completion replaces the receipt, the old
fingerprint still prevents a late retry from completing a newer occurrence.
Older clients can complete one-off Tasks without these fields.

Duplicate or stale Cloud Tasks deliveries are successful no-ops. Manual uncompletion and
schedule clearing remove the durable marker. Backup/restore regenerates only
Cloud Tasks represented by these durable markers.

Completing a Task stores one `completed_submission` JSON envelope containing
the original `submission`, integer Form `generation`, and `form_key`, including
when completion does not post new answers. The flat Task submission and generation
remain the current values. Ordinary Task views, tables, filters, and AI projections
use that current submission with the current Form, even while the Task is
completed. Completion does not create a FormHistory record or copy Form assets.

`tools/forms/definitions.py` separates current reads from explicitly requested
originals. **View Original Submission** is offered to editors only when a completed
Task's current submission has advanced beyond the envelope's generation and its
values differ. The live Task's completion-details endpoint also requires edit
access; immutable history retains its existing view permission.
A changed Form version or generation alone does not establish a converted Task.
The explicit view reads the envelope and uses the current Form when the recorded
generation matches, resolving FormHistory only for a different or missing Form.
Labels, HTML and other presentation changes within
one generation remain visible in original views. Old `schema_version` hashes
do not select history; legacy rows without a generation start at zero.

Manual reopening defaults to archiving the current modified submission. Opening
the original view reveals a radio choice, initially original; the chosen source
is sent as `completion_submission` when the existing completion checkbox is
clicked. Automatic/scheduled reopening always uses the original envelope.
`Task.uncomplete(submission_source=...)` keeps that automatic default; manual
routes explicitly supply their modified/original choice. Both paths archive the
chosen raw values and matching Form generation into flat TaskHistory, preserving
attachments, relationships, name, description and completion metadata. Reopening
removes the envelope and clears all submission values. TaskHistory has no completion envelope, and
its `modified` value is fixed at creation. History readers use each record's
generation and batch distinct older-definition lookups.
History rows sort by completion date, then by archive creation time, newest first.
Generation tables follow their newest row, so multiple completions on the same
date retain their creation order rather than Datastore query order.

The history screen and AI `get_task_history` use `Task.history_page`. They
load related Forms and attachments only for the selected rows. A first read
asks for up to 101 snapshots. Through 100 completions the app sorts locally.
Above 100, it compares the full count with the ordered count at the same
read time. Datastore omits records missing an ordered field, so a mismatch
keeps the complete local sort with missing timestamps last. Otherwise, two
ancestor indexes on `history` support traversal in either direction. The
forward order is `completed_on DESC, created DESC, __key__ ASC`, with the
key breaking exact ties. Deploy both indexes before serving the new code.

For indexed histories, Previous and Next carry a signed cursor scoped to
the viewer, Task, page size and destination page. They reuse the initial
read time and count for up to 15 minutes. A fresh visit, a numbered link
without a cursor or an invalid or expired cursor reads the current history
and clamps the requested page to its bounds. Every request still checks
current Task permissions.

### Expanded Task History series (`/history/view` and `/history/data`)

Long-running recurring tasks expose a full-page analytical view at
`GET /tasks/<key>/history/view` backed by a compact typed JSON endpoint at
`GET /tasks/<key>/history/data`.

- `tools/database/task_history.py::fetch_series_rows` runs a bounded ancestor
  query (default cap `2,000` archived `TaskHistory` rows, ordered newest-first
  via the existing `completed_on DESC, created DESC` index) directly over raw
  entity properties without `Fetch.nested` or `File` attachment loading,
  combining them with the Task's live completed occurrence (`current: true`)
  when `task.completed` is true.
- `tools/forms/history_series.py` unifies columns across form generations by
  merging fields with the same `field_id` and compatible `Ordering` (using the
  latest generation's label), separating incompatible type changes with
  generation-qualified IDs, and returning typed raw values alongside an ETag
  fingerprint so unchanged histories return `304 Not Modified`.
- The idempotent `THS-001` (`Backfill task history timestamps`, in
  `tools/database/migration_steps/v3_0_task_history_timestamps.py`) 3.0.0
  maintenance migration ensures every `TaskHistory` entity stores indexed,
  timezone-aware UTC `completed_on` and `created` timestamps so
  `fetch_series_rows` can query the composite `(-completed_on, -created, __key__)`
  index directly; `completed_date` and `file_count` are derived dynamically in
  `history_series.py`, and `fetch_series_rows` automatically falls back to a
  bounded unordered scan plus local sort if unmigrated rows are detected.

Ordinary answer/default edits and Form reassignment still require reopening a
completed Task. A later transfer workflow may update flat current values on
completed Tasks; it must preserve their envelopes and TaskHistory originals.
That transfer engine is outside Step 1. Task construction and ordinary reads
do not capture or clone rows. Completion, reopening and guarded writes fetch
the persisted state at their mutation boundary and compare the protected
completion fields to reject stale or direct changes to original answers.

Missing archived definitions or historical static content produce an explicit unavailable
state, retaining raw original answers for review. Historical images are authorized
through the Task/TaskHistory that references them. After
a live Form is deleted, its restriction clause no longer applies. Tasks, Pages,
and retained completion/history content use the remaining live permission
sources. Loading a stale Form key resolves it to `None` without requiring a
record re-save; a relation that was never loaded still raises an unloaded-relation
error. Reads do not silently rewrite stored relationship keys.

A completed Task whose stored Form key no longer resolves shows **This
submission's form has been deleted. Load the archived version**. Ordinary Task
reads do not query FormHistory. The explicit `archived-submission` GET checks
Task view access, then resolves the Task's current stored generation and renders
its saved values readonly. Original-completion review remains an editor-only
action when earlier answers differ. Loading either view does not save the Task;
missing archived definitions expose the existing unavailable state and raw answers.

## Fresh submissions and reopening

Every uncompletion opens a fresh submission. The attached Form, Page/Project,
assignment and other task settings remain in place; answer fields and completed
Todo items do not repeat. Legacy `default_submission` data is discarded on
uncompletion and ordinary submission saves.

**Fill from latest history** is an explicit, local form action. It restores one
field for the current submission, which is persisted through the normal Update
or completion flow. It creates no repeating defaults.

History fill discovers saved field IDs without rejecting the whole submission.
Each click requests one field and converts it from the archived definition to the
current schema using the deterministic migration rules. Table cells are converted
by column ID; removed columns are omitted. Missing definitions and unconvertible
values return HTTP 422 with specific feedback, retaining the original history and
current answers. Invalid cells or selections reject that field's fill instead of
silently clearing part of it. Reopening stages
source-asset cleanup after the guarded durable archive/reset commit.

## Move and combine

Task move and combine are dedicated services and routes, separate from ordinary
Task settings. That separation permits the actions on completed Tasks while
their settings and submission remain readonly.

History follows the Task across moves. A snapshot's `page` records where the
completion occurred and can refer to a Page that has since been deleted.
Deleting a Page selects its current Tasks and loads history by Task ancestor.
This preserves earlier snapshots when the former Page is deleted and removes
all snapshots when the Task itself is deleted.

Combine accepts Tasks from the same Page. Selected Tasks must have the same
model-task key; Tasks without a model can combine only with other unmodeled
Tasks. The caller needs delete permission for every selected Task.

The survivor is chosen deterministically:

1. newest `completed_on` when any selected Task has a completion timestamp;
2. otherwise newest `modified`;
3. entity key as the final tie-break.

Before deleting peers, the service writes their current state and existing
history beneath the survivor. Stable destination history keys make retry
idempotent. The browser receives one task-list delta containing the survivor,
deleted keys, and authoritative Page order.

## Ordering and indexes

`tools/tasks/ordering.py` owns canonical Page task ordering and Page-root
discovery. `TaskIndex` combines two ordered Datastore streams: due-dated Tasks
ascending by due date, followed by undated Tasks descending by modification.
`Entities.fetch()` preserves query-key order; do not sort a page again after
hydration.

## Change checklist

- Keep dates UTC at rest and timezone conversion at the presentation boundary.
- Make scheduled delivery token-checked and idempotent.
- Preserve immutable TaskHistory snapshots.
- Update mutation contracts when a relation or cascade changes.
- Cover duplicate delivery, retry, completion/reopening, and history behavior
  in focused unit tests.
