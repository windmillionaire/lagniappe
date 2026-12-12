# AI Workflows

## Unified reports

The homepage has one **Create a Plan** panel, subtitled “Organize files, create
structure, or ask a question,” with the existing upload, screenshot-paste,
prompt-preview, and report-review controls. A prompt and files are individually
optional; at least one is required. Files alone request filing. Questions can
use files as evidence without proposing their placement. Mixed questions and
changes stay in one report, including later revisions before execution.
On-site plan titles use the request text, a single filename, or a file count
without an AI prefix. Request-based titles retain the 80-character truncation.

Native planning and revision prompts and the external plan contract share the
same personal-Page guidance: the supplied `personal_page` is the authenticated
user's editable Page, and it does not appear in workspace search. Keep that
instruction in the shared guideline constant rather than only one entry point.
Selected `create_task` guidance also supplies the same scheduling rules to native
and external callers, including one-time due dates and recurrence semantics.

`POST /tools/ai` and `/tools/ai/direct-upload` are the on-site intake routes.
`REPORT_AI` runs `AIReportAdapter` and `tools/ai/planner.py`.
The report conversation has 17 common workspace read tools and Google Search,
plus an on-site-only `stage_image_from_url` tool for signed-in non-public
`AI.CREATE` users with image-capable actions (excluding `answer_only`
automations). `stage_image_from_url` downloads and verifies direct public HTTPS
raster images under SSRF-hardened `PAGE_IMAGE_POLICY` (up to 5 attempts and 3
staged images per run, rate-limited per user and per host), returns a bounded
inline visual preview for the model to inspect, and persists only the staged
images actually referenced by the validated proposal (`page_image` or
`document_image`) into `report.input_files` via atomic active-job commit.
Its initial structured output contract is compact: summary, optional
answer_markdown, confidence, issues, actions, and file_usage. The model obtains
exact action schemas and their guidance with
`get_guidelines(task="report_actions", actions=[...])`; actions must be a
nonempty selection. The shared validator checks the complete proposal and can
return errors to the same conversation twice for correction.

Initial and revision prompts share the same assembly. The base prompt covers
answers, evidence, permissions, and how to retrieve relevant guidance. Upload
classification is included only when uploads exist; detailed file organization
is retrieved with `get_guidelines(task="filing")` when the request needs it.
That bundle also covers reorganizing existing workspace files without uploads.
Those existing files do not belong in `file_usage` and do not require new upload
summary actions. Selected action guidance retains the general proposal rules
for work that has no files.

`AI.ASK` permits answers and evidence files. `AI.CREATE` additionally permits
proposals, constrained by live workspace permissions. Jobs recheck entitlement before publishing
mutations; deterministic browser execution also checks resource permissions.
External clients use their own model and do not require provider entitlement.

Each upload has exactly one `{file, usage}` entry in the report's `file_usage`,
where usage is `evidence`, `organize`, `page_image`, or `document_image`
(staged URL images from `stage_image_from_url` are optional when discarded and
may only be classified as `page_image` or `document_image` when referenced).
Organize files require an executable
attachment destination. When the native planner receives originals, it follows
the same filing contract as MCP. It proposes one `summarize_file` action with a
grounded summary and two distinct retrieval terms for each organized upload.
Execution saves the reviewed summaries. Evidence-only files require no actions.

Native jobs summarize uploaded files with the utility model before primary
planning. When two or more unsummarized readable uploads fit together within the
32,000-token utility budget (text bundles up to 32,000 bytes qualify without a
token-count preflight; other bundles up to 30 MiB call the utility model's
token-count endpoint once), the worker summarizes the whole batch in one utility
request and persists each file's summary and two retrieval terms. Larger
bundles, single files, Office extraction, and rejected batches fall back to the
concurrent per-file utility pass (up to four workers), checkpointing each
completed file so retries reuse saved summaries. The primary planner then plans
over compact text summaries and can call `get_file(include_original=true)` when
it needs direct inspection of a specific original.

Automation runs with attached voice or image inputs also enable direct-originals
planning (`originals_first`) so the primary planner receives the captured media
on the first turn without a separate utility summary pass (falling back to
summary-first automatically if the upload exceeds the token budget or is
rejected). On an Experiments installation, you can compare summary-first planning against
sending originals directly to the primary planner by sending the
`X-Lagniappe-Experiments-Report-Files: originals` (or `summaries`) header on
`POST /tools/ai`. Direct-originals mode attaches fresh readable bundles up to
32,000 tokens directly to the primary planner and asks it to author
`summarize_file` actions for organized uploads. AI Analytics records the primary
planner's attachment count and each utility generation.

A proposal contains summary, optional answer_markdown, confidence, issues, and
actions. Markdown is sanitized by the server. `output_kind` is derived from
actions: empty means answer, otherwise proposal. Answers complete immediately;
proposals become ready for browser review. When the site setting `AI_AUTO_EXECUTE` is enabled in Admin → Site Settings →
AI Models, users with `AI.CREATE` see an **Automatically run safe plans**
checkbox on the homepage **Create a Plan** form (defaulted from their saved
`User.allow_auto_execute` preference in Settings). Safe on-site plans with that
option enabled chain directly from `ready` into `REPORT_EXECUTION`. Proposals
containing `update_form_schema`, any delete action (`delete_*`), `needs_review`
actions, non-empty `issues`, or explicit `require_review: true` always pause in
`ready` state for browser review with an explicit reason banner. Inbound AI
email plans never auto-execute and always remain review-required. Revisions may
cross the answer/proposal boundary until execution begins. Approval, execution
ledgers, and skip controls use the existing deterministic report runner.

Generation and revision can be cancelled from report list/detail views or AI
Analytics. The control is bound to the exact operation; it requires the creator
or Analytics administrator, without a provider entitlement. Initial cancellation
retains a visible cancelled report with **Retry generation**. Revision cancellation
restores the saved response. Retry creates a fresh job and planning lifetime.

Report planning has a ten-minute lifetime, including queue waits, and each worker
attempt has a nine-minute soft deadline. Provider calls stream over outbound
`generate_content_stream` (enabling SDK automatic continuation across long
responses) with a 90-second inter-chunk idle timeout, a 240-second per-turn cap,
and one transient retry in the current conversation (resetting the HTTP client
and escalating standard-tier requests to priority tier). Retrying a failed
report from the browser also requests priority tier on the replacement job. A
final non-tool response that arrives right as the soft deadline expires is still
validated and saved unless the job was cancelled or superseded. Interrupted jobs
without a validated proposal require manual Retry. See [Backend Jobs](BACKEND_JOBS.md) for recovery.

## Report format compatibility

Current reports use `format_version=2` and external contract version `10`
(requiring `file_usage`). Incompatible reports are never migrated; they render
unavailable with only Delete enabled (deleting a report preserves files still
referenced in the workspace). Keep the app and remote MCP service deployed on
matching versions, and drain pending jobs before crossing a format cutover.

Email routing uses the code-defined `ai` alias; runtime ignores any persisted
workflow policy metadata in settings.

## Autofill

Autofill proposes selected-field updates for one Page or Task form. Its sealed
launch input includes:

- target name, description, schema, and current typed submission;
- compact parent Page and Category context for Tasks;
- references for optional Page/Category context through `get_entities`; and
- compact readable target File references and any supplied original File.

Existing answers use the same exact field-ID projection as `get_schema`, including
typed table cells. Labels are context, never submission keys. Autofill validates
the response against the target's effective schema using the same detached field
validator as report planning. Unknown IDs and invalid values enter the shared conversation
correction loop (at most two corrections); generation is marked validated only
after this check succeeds. Populated fields may be corrected, and table/todo
collections may grow. The model emits only changed fields; omission is not a
clear. Field-type guidance is filtered to the schema, including table columns.

It excludes Task history, sibling Tasks, completed Page Tasks, parent-Page Files,
and eager general workspace lookup. Google Search may supply focused public facts.
The supplied original reaches Gemini as a Cloud Storage URI in the initial
request; it does not need a model tool call. `get_file` appears only when another
stored target attachment exists and is capped at two rounds.

Autofill never waits for summaries. A supplied original is read directly from
its verified private temporary Cloud Storage URI; other attachments are
available via tools. Accepted starts persist only the job and its reservation:
validated draft answers are sealed in the job snapshot, not saved to the form.
Cancellation or failure leaves saved answers unchanged and retains the staged
upload for Retry. Automatic retries reuse the sealed snapshot. Explicit Retry
reuses the original prompt/upload with the current draft.

The durable `form-autofill` lock prevents duplicate AI operations, not editing.
Apply compares launch/current/proposed values under target, lease and reservation
guards, committing a review receipt atomically but never saving AI answers.
Concurrent human answer changes are preserved for review. If the Form identity,
generation or effective schema changes, the worker fails with a fresh-run message
and does not publish its candidate. Previously completed candidates from an older
schema are also withheld and cannot attach their staged File. Explicit Retry uses
the latest form and current draft; there is no automatic remapping round.
Ordinary Update saves the selected draft and, when an AI suggestion from the
uploaded original was chosen, attaches that File; otherwise it removes the
temporary upload. Collections are whole-field alternatives, not guessed
row-by-row merges.
Each attachment save attempt copies to its own asset path. A rejected save
cleans that copy by generation while retaining the temporary original for retry;
successful persistence deletes the temporary original.

The common form bar handles remote edits and schema changes. Schema migration
history uses a separate read-only **View changes** comparison; it is never an AI
candidate or a selectable answer source.
Prompt-only refinement stores an actor-private candidate; acceptance updates the
open draft and ordinary Update saves it. Latest shared/per-actor candidates are
referenced on the target, and unresolved referenced jobs are excluded from
diagnostic deletion. Autofill uses a cancellable provider session with a
four-minute total budget and one transient retry within it when at least 30
seconds remain, without nested SDK retry loops or delayed outer backoff.
Autofill prompts request Gemini `LOW` thinking; other AI workflows keep their
existing thinking settings. The total budget starts when the job is created,
so queue time reduces the provider window.

Multi-file Page upload summary is a separate synchronous route path. It checks
`AI.CREATE`, runs the shared report summary prepass, then saves the Files.

## File summary

File summary uses the utility model and the file's configured extraction path.
Provider input-limit results become clear domain errors rather than application
exceptions. File processing is dispatched only after the File and selected
options are durable. If summary and extraction are both selected, terminal
delivery starts one deterministic extraction successor even when summary
fails.

DOCX/XLSX files without a provider-readable attachment use the bounded OOXML
text fallback. Unsafe packages fail before the model call. When safe XML,
worksheet, row, cell, time, or prompt-text traversal reaches its fixed ceiling
after producing useful text, the model receives that prefix with an explicit
partial-extraction note.

## Interactive HTML artifacts

Ask the built-in Vertex AI planner to create an interactive artifact and
attach it to an editable Page. The Plan proposes a `create_artifact` action.
After execution, the artifact appears in the Page's **Files** and opens in
the sandboxed File preview. HTML, scripts, styles, and data share a 512 KiB
UTF-8 limit. The serialized proposal can be up to 750 KiB.

## Reviewed report execution

The cohesive-update preparation service is
`lagniappe/core/tools/entity_patches.py::prepare_patch`. It accepts resolved
entity references and returns detached writes, complete before/after values,
and removed answers. Omitted fields are preserved. A Form
reassignment requires every target answer field explicitly; an unchanged Form
accepts selected answer patches. Completed tasks and pending Form migrations
are rejected. Project ordering must contain each existing model task once.
The writes use the ordinary mutation executor, including its Form migration and
completion-transition checks. Preparation itself does not save.
`reporting/entity_updates.py` resolves exact references and successful earlier
action outputs through this service. Its review snapshot binds action content
and Form definitions; execution rejects missing dependencies, changed proposals,
and changed Form schemas before returning any writes. The report
runner must persist those writes together with its execution receipt.
The native planner, REST/MCP submission, browser review, and forward runner use
this preparation layer. Earlier Form/model creations are previewed without
writing workspace records. Failed or skipped dependencies prevent dependent
updates, including paired description cleanup. Read `view="edit"` for complete
descriptions, exact answer IDs, revisions, and ordered Project models. Task
edit reads are paginated and share schemas within each response.

AI/MCP documents support appended additions and explicit whole-document
replacement through `replace_page_document`. Replacement preserves a pinned
previous version and edits the existing CRDT, with the same checkpoint and retry
guards as append. Inline changes still belong in the editor; there is no
block-addressing or separate document replay protocol.

The homepage Plans & Reports panel uses Datastore cursor pagination (10/page,
newest first) with independent Active, Executed, and Answers filters (defaulting
to Active and Answers; incompatible reports stay visible under Active for
deletion). Markdown snippets and document previews are truncated for list/review
display only; the stored proposal retains complete executable HTML.

On-site and external schema plans carry exact converted values or explicit
unresolved reasons in `conversions`. The planning model prepares these from the
complete preview; the server validates them before review. Execution applies
the reviewed candidates without another model call. Todo conversion preserves
identifiable list items and tasks, but treats prose reporting an absence of items
as unresolved. Summaries describe proposed values, not changes already saved.

Selecting Executed alone exposes bulk history deletion with one count-based
confirmation. `DELETE /tools/reports/executed` accepts JSON `{"keys": [...]}`
and returns `deleted`, `skipped`, and `failed` key lists. The server rechecks
creator ownership and current completion, then guards each deletion against a
changed report or active API claim. Only the confirmed keys are considered;
later completions are retained. Cleanup shares the individual report-delete
path: unreferenced report-only uploads are removed, while workspace changes
and attached files remain. Missing, changed, busy, or ineligible reports are
skipped; individual failures do not stop the remaining deletions.

AI proposals may include reviewed create, move, rename,
attach, schema, and submission actions. `reporting/execution/` owns deterministic
application; the model is not called during execution.

`execution/actions/registry.py` owns the action catalog, completeness check,
and required-placement lookup. The runner selects an adapter there;
`ReportActionAdapter.apply()` invokes that adapter's bound handler and normalizes
its result without looking back into the registry. Checkpoint and recovery
helpers retain their existing lifecycle responsibilities.

Because execution is provider-free, viewing, skipping actions, running,
retrying and deleting a saved report do not require `User.ai_access`.
They remain creator-bound browser operations, and every action rechecks current
resource permissions. Generating or revising an internal report still calls the
configured provider and therefore retains its Ask or Create entitlement.

Supported action families include creation, cohesive updates (`update_task`,
`update_model_task`, `update_project`, `update_page`, `update_category`,
`update_file`), schema migration, completion, document append/replace, file
attachment/movement, interactive artifacts, confirmation-gated deletes, and
explicit manual cleanup notes (`needs_review`).

Each action records its idempotency key, before-state, expected committed state,
attempt count, and lifecycle status. Retry validates completed work and
reconciles interrupted writes. Changes are atomic per action, not across a plan.

After execution begins, **Create corrective plan** creates a new linked report.
The source must belong to the creator and have stopped; ambiguous writes and active Form
migrations must be reconciled first. The new report contains a bounded snapshot
of proposal/outcomes and reads current state to propose additional changes.
All embedded snapshot properties are excluded from Datastore indexes, including
long answer HTML, task descriptions, and execution notes.
Draft corrections leave source retry available. Browser approval checks the
source snapshot and atomically supersedes its execution; subsequent retries of
the source are rejected. External `start_plan`/REST creation accepts
`revises_plan_id` without provider access. Browser corrections require Create
access and create a site-origin report even when the original came from MCP.
The correction controls, generation/revision routes, and queued jobs enforce this
entitlement, including retries and revisions of the corrective proposal. Ordinary
answer revisions still require Ask access. Shared
evidence survives deletion while another linked report still references it.
Automatic record deletion is unsupported; identify manual cleanup explicitly.

Task actions with completion evidence may reuse exactly one matching editable
Task; the newest event stays on the live Task and earlier dates become history.
Ambiguous matches remain separate.
One source-dated completed occurrence uses one `create_task` with `completed=true`,
the source's `completed_on`, and an exact `task` reference when reusing a Task.
It does not require an extra completion for today. `complete_task` uses execution
time and cannot preserve a historical source date.

`complete_task` is distinct from historical `create_task` occurrences: it calls
normal Task completion with the executing actor and validates required fields.
It preserves submission values, descriptions, assignments and attachments,
except that normal recurrence may archive the completed occurrence and reset
the next occurrence immediately. Its completion history key is preallocated for
retry safety. Put field updates before completion and make it depend on them.
The existing scheduling policy is unchanged: near-term tasks reopen immediately
so the next occurrence appears on the homepage; other production completions
retain their midnight reopening job. Nonproduction still reopens immediately.
Already-completed Tasks are unchanged. Corrections preserve recorded completion history.
New imported completion events save their answers before capturing the original
answers and Form generation. Unknown generated field IDs are rejected before
existing values are reset. Normal Task AI reads use flat current values and the
current Form. Historical AI reads resolve the recorded generation; missing
originals are marked unavailable and recoverable answers use their saved IDs.

## Workspace semantics

Across workflows:

- Categories are collection scopes.
- Pages are durable subjects within those scopes.
- Files are source artifacts.
- Tasks are actions or occurrences concerning a Page subject.
- Forms model repeated structured values, not arbitrary one-off metadata.

Keep these semantics in shared guidelines and validators so workflow prompts do
not drift into different workspace models.

## Reviewed Form schema updates

Both site AI and external agents use `update_form_schema`. Read the
`schema_evolution` guideline and call `preview_form_schema_update` before proposing
changes to saved values. The shared preparation layer records complete affected
identities and source preconditions for review, and the Form-change adapter
handles deterministic and AI conversions in the same guarded mutation workflow.
Both report origins supply strict candidates before approval and execute without
a provider. Native report planning binds and validates candidates inside its conversation
validation loop, before the complete result is checkpointed. Malformed candidates
can be corrected before review; exhausted corrections fail generation. Publication and execution still recheck current
preconditions. Missing, invalid or stale candidates prevent proposal publication
or execution; execution never fills in missing conversions. Builder AI conversion
uses the same adapter without a report and retains its utility-model instructions
and resumable batches. The 750 KiB schema-proposal limit applies to both report
origins; oversized changes require a smaller scope or Builder. See
[the external contract](AI_EXTERNAL_API.md) and [Form jobs](BACKEND_JOBS.md).

Schema preparation assigns stable, collision-free IDs when the author omitted
an action ID, including when approving an older saved proposal. Existing IDs and
conversion values are preserved. Schema-impact review uses the original action
positions, matching the skip controls, so opening an ID-less report does not
mutate it or require regeneration.

Report execution prepares actions in proposal order against one working entity
map. Earlier creations and edits are immediately available to dependent actions
without an intermediate save or reload. Each entity's final state is written once;
shared owner touches and property masks are merged by the mutation planner.
Model creation loads the existing Project order before appending, while new
Projects start with an empty list. Category Form registration resolves any stored
but unloaded Form members before extending the list, preserving sibling Forms.
Groups commit at 50 actions or approximately 4 MiB of prepared root data. These
are general size boundaries, not boundaries between entity types or dependencies.
Form migrations flush prepared work before starting their asynchronous child job.

Ordinary creations reserve numeric Datastore IDs in bounded groups of at most
50, grouped by physical kind and resolved parent. Entity factories receive the
reserved key at construction, so they do not allocate a second unused identity.
Unresolved Project parents wait until available. Reservations do not write
entities; unused IDs after a skipped or rejected batch are harmless. Committed
receipts remain the authority for retry identities.

The report and its action results commit with the workspace writes in a guarded
transaction. A batch receipt distinguishes rejected writes from a lost commit
response. Retry resumes uncommitted groups; it does not replay successful creates
or reject completed work because it was subsequently edited. A preparation failure
discards that group's staged writes; recoverable skips rebuild only the uncommitted
group. There is no automatic per-action save/reload retry loop.

Approved patches have ordinary editor overwrite semantics. They apply the selected
fields to the working entity and retain omitted fields. Execution checks permissions,
values and Form definitions, but does not compare every field with the review's
before-state or guard whole linked Pages, Projects, and model tasks. Shared Form
migration/generation and completion fences still protect answer interpretation.
Transaction guards are consumed after a successful save, including guards on
Reports and Tasks reused in memory.

Public plan reads remove internal review snapshots before resolving references.
Temporary preview entity IDs never enter workspace lookups; public proposals
retain the original action references for round trips.

Document HTML and CRDT snapshots upload to isolated Storage objects during
preparation and populate the working entity's assets dictionary. Document references,
named pre-edit history, and action receipts join the batch. An existing Page receives
an assets/history/modified mask unless another action also edits its fields. One
pre-edit document version is retained per Page per batch. Collaborative state and
asset references are checked before committing; unsaved collaborative edits still
require reconciliation. A durable pending-publication list lets recovery finish
collaborative publication after a committed batch without appending text again.

For a report completed with skipped updates, use Create corrective plan to propose
only the remaining changes against the current workspace. The post-execution control
explains that this creates a separate linked report requiring review and approval;
unexecuted proposals retain the Revise Plan control.

## Personal Automations

The homepage **Automations** panel lets non-public users with `AI.ASK` (or
`AI.CREATE` for workspace mutations) save reusable prompts that run either on
demand (Play button) or on a recurring local-time schedule (Daily, Weekly, or
Monthly).

- **Authoring & revision:** `POST /automations/draft` compiles a plain-English
  description (or revision of an existing automation) into an editable preview
  using the utility model, grounded against the user's workspace inventory and
  live site capabilities, explicitly flagging unsupported requests before saving.
- **Live manual inputs:** Manual Play runs can capture high-accuracy browser GPS
  (resolved via `places.search_nearby_places` with an inline 1-tap disambiguation
  picker when multiple nearby spots match), inline `MediaRecorder` voice notes
  (`audio/webm` / `audio/mp4`, treated as temporary `evidence` by default), and/or
  a quick 1-line text note.
- **Isolation & history:** `Automation` records live in the `automations`
  Datastore kind; each run creates a normal `AIReport` parented under the
  `Automation` (`origin="automation"`), keeping runs out of **Plans & Reports**
  while reusing `REPORT_AI`, `REPORT_EXECUTION`, and `/tools/reports/<key>` review
  pages. Each automation retains its last 20 completed runs (never auto-pruning
  `ready` / Needs review runs) and exposes a dedicated `/automations/<key>` detail
  page. The pending report, job reference, active pointer and deferred job
  commit together. Concurrent starts reuse the winning report. A retry can
  reattach a job to an owner's unlinked pending report using its saved inputs,
  with automatic execution disabled. Settlement and cancellation release only
  the run that still owns the pointer.
- **Scheduling & delivery:** Recurring schedules self-chain via OIDC-authenticated
  Cloud Tasks to `/process/automation-run` (hopping at 25 days when the next run
  exceeds Cloud Tasks' 30-day window) with a monotonic `schedule_generation`
  token and zero idle server polling. Each wakeup queues its successor before
  running. An enqueue exception returns a retryable HTTP 503. Retries use the
  same task ID for the same generation, occurrence and hop type. The start
  transaction records the scheduled target time so redelivery after completion
  cannot run that occurrence again. Schedule edits
  cancel the prior task only after the replacement is saved.
  Active schedules are capped at 10 per user,
  overlapping runs are skipped, and scheduled automations auto-pause after 3
  consecutive failures with an in-app Notification. Creator-only email delivery
  uses operator SMTP with an optional `skip_if_empty` toggle.
- **Cross-workspace tasks tool:** `get_my_tasks` gives both regular Ask AI,
  MCP clients, and automations a single permission-filtered, cursor-paginated
  lookup (`cursor`, `has_more`, `next_cursor`) for overdue, due-today,
  due-soon, or open tasks across Projects and the user's personal Page.
