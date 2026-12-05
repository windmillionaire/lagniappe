# AI Pipeline

Lagniappe treats model output as prepared data or a validated proposal, never as
unbounded authority to mutate the workspace. AI requests use permission-filtered
read tools, application-owned validation, durable jobs, and deterministic
application handlers. By default, mutation proposals pause for authenticated
browser review; safe proposals can optionally auto-execute when both site policy
(`AI_AUTO_EXECUTE`) and the user opt in.

Use the focused guides alongside this overview:

| Guide | Covers |
| --- | --- |
| [AI_CONTEXT.md](AI_CONTEXT.md) | Prompt construction, model calls, tools, context growth, validation, and observability. |
| [AI_WORKFLOWS.md](AI_WORKFLOWS.md) | Unified reports, Autofill, file summary, and reviewed report execution. |
| [AI_EMAIL.md](AI_EMAIL.md) | Resend setup, signed inbound email, unified intake, and feedback. |
| [AI_EXTERNAL_API.md](AI_EXTERNAL_API.md) | Bearer credentials, shared read tools, uploads, opt-in auto-execution, and provider-free answers and proposals. |
| [AI_EXTERNAL_API_MCP.md](AI_EXTERNAL_API_MCP.md) | Remote MCP adapter, tool projections, file transfers, artifacts, and schema/document actions. |
| [BACKEND_JOBS.md](BACKEND_JOBS.md) | Durable job records, locks, leases, retries, recovery, and browser status. |

## End-to-end path

```text
Browser form
  -> route validates request, resource permission, and AI tier
  -> route persists the target or pending AIReport
  -> DeferredJobs.start(typed inputs and browser destination)
  -> DeferredJob + Notification + optional target lock commit
  -> Cloud Task carries only the job key
  -> worker reloads actor, inputs, and job
  -> adapter reauthorizes and prepares output
       -> Prompt composes policy, context, files, tools, and output contract
       -> GenAI resolves and pins a model for this generation
       -> Gemini request and optional read-tool rounds
       -> structured final response when the workflow uses one
       -> application validation and repair
  -> adapter checkpoints prepared output
  -> adapter reloads state, checks drift/lease/lock, and applies idempotently
  -> terminal cleanup, Notification, and status revision commit
  -> /l/poll reports terminal invalidation
  -> browser refetches the authoritative destination
```

The polling payload never transports prompts or generated content. It returns
only bounded state, phase, retry timing, revision, and destination metadata.
Terminal means the operation has reached an outcome; the refetched report or
target determines whether that outcome succeeded.

External clients enter the report pipeline without invoking the site's
configured provider. The external-agent API (and remote MCP adapter) creates a
draft report, exposes the shared read-tool registry, and validates one proposal
contract. Questions need no saved report unless saving is requested. Empty
actions publish a completed answer; nonempty actions publish a `ready` proposal
for authenticated browser review unless opt-in automatic execution or an
experiments installation's `execute_plan` authority applies.

## Execution approval and auto-execute policy

Policy and safety pauses are centralized in `tools/ai/auto_execute.py`:

- **Default:** All mutation proposals stop in `ready` state until the report
  creator reviews and executes them in an authenticated browser session.
- **On-site plans & Personal Automations:** When an Administrator enables
  `AI_AUTO_EXECUTE` (default `false`) and the user has `AI.CREATE`, an
  explicitly opted-in Home request (checkbox defaulted from
  `User.allow_auto_execute`) or an Automation with `execution_mode="auto_execute"`
  chains safe plans directly from `ready` into `REPORT_EXECUTION`.
- **External REST & remote MCP:** When `AI_AUTO_EXECUTE` is enabled and a
  non-public user enables `User.allow_auto_execute` in Settings, their API key
  and remote MCP connections receive `capabilities.execute_plan: true` to run
  safe submitted proposals.
- **Mandatory browser review (never auto-executed):** Proposals containing
  `update_form_schema`, any delete action (`delete_page`, `delete_task`,
  `delete_category`, `delete_project`, `delete_model_task`, `delete_file`),
  `needs_review` actions, non-empty `issues`, or explicit `require_review: true`
  always pause in `ready` state on standard auto-execution. Inbound AI email
  plans never auto-execute.
- **Experiments preset:** On an installation with `EXPERIMENTS_ENABLED` and
  `EXPERIMENTS_EXECUTION_ENABLED`, the designated admin agent over verified
  remote MCP may call `execute_plan` directly (still honoring explicit
  `require_review: true`). See [INFRA_EXPERIMENTS.md](INFRA_EXPERIMENTS.md).

## Safety boundaries

- Workspace function tools are read-only and enforce the requesting User's
  view permissions.
- Provider-backed routes and workers enforce the required `AI.ASK` or
  `AI.CREATE` entitlement. Provider-free external plans and saved-report
  controls do not consult that billing entitlement.
- Every report read and mutation remains bound to its authenticated owner;
  deterministic execution rechecks current resource permissions action by
  action.
- Report output uses typed action contracts, deterministic normalization,
  and validation feedback in the same conversation.
- Model-authored prose uses Markdown contracts. Interactive editor text,
  static task-form content, answers, and created Page documents are
  converted and sanitized by application-owned policies before executable HTML
  is returned or stored; raw model HTML is rejected except for interactive HTML
  artifacts (`create_artifact`), which render inside a locked-down File preview
  sandbox.
- Report application runs as a separate deterministic deferred job with a
  resumable per-action ledger (`AIReport.result`), started either by browser
  approval or an eligible opt-in auto-execution path. Post-execution follow-ups
  use linked corrective plans (`revises_plan_id`), not automated undo.
- Autofill checkpoints validated field suggestions and publishes a review
  candidate receipt under revision/lease guards rather than overwriting saved
  form answers directly.
- Cloud Tasks carries only a durable key; actor, inputs, permissions, and
  request identity are reloaded from application data.
- Redis accelerates status polling but never authorizes an operation or owns
  its terminal result.
- Generation summaries exclude prompts, outputs, tool arguments/results, file
  content, and User/entity identifiers.

## Ownership map

| Boundary | Owner |
| --- | --- |
| Prompt structure and preview | `tools/ai/prompt.py` and workflow builders. |
| Provider lifecycle | `tools/ai/core.py`. |
| Function declarations and execution | `tools/ai/functions.py`, `function_definitions/`. |
| Workflow context and stages | `planner.py`, `autofill.py`. |
| Proposal schema and validation | `tools/ai/reporting/contracts/`, `proposals/`, `completion/`. |
| Durable request values | `properties/deferred_job_request.py`, `deferred_job_dispatch.py`, `deferred_job_lifecycle.py`. |
| Job orchestration | `tools/deferred_jobs/` and `tools/database/deferred_jobs.py`. |
| Auto-execute policy & safety pauses | `tools/ai/auto_execute.py`. |
| Deterministic report execution | `tools/ai/reporting/execution/`. |
| Reviewed proposal display | `tools/ai/reporting/display/`. |
| Browser completion | `/l/poll`, `PollingCoordinator`, `DeferredOperationManager`, and destination widgets. |

## Three checkpoint systems

Use precise names because the systems have different ownership:

1. A deferred-job checkpoint stores prepared adapter output before final apply.
2. `AIReport.upload_manifest` records per-file report ingestion progress.
3. `AIReport.result` is the action-by-action execution ledger once a proposal
   runs.

Do not use one checkpoint as authority for another stage.

## Request and authorization

The browser supplies an operation UUID. `DeferredJobs.start()` binds it to a
canonical fingerprint of job type, actor, inputs, parameters, and client
destination. Repeating the same request is idempotent; reusing the UUID for
different work is rejected.

The worker reloads the actor and inputs at claim time and again before apply.
The report planner requires `AI.ASK` and restricts output to answers/evidence
without `AI.CREATE`. Applying a prepared mutation proposal rechecks `AI.CREATE`.
Other provider-backed generation and autofill adapters retain their required tiers.
Reviewed report execution has no provider entitlement because it calls no
model; its deterministic action handlers enforce current domain authorization
instead.

## Preparation and application

Most adapters follow `prepare -> checkpoint -> inspect -> apply`:

- `prepare` may call the provider but must not perform the final domain
  mutation;
- the job stores the validated prepared result;
- `inspect` determines whether a previous delivery already applied it; and
- `apply` performs an idempotent domain mutation after reauthorization, drift,
  lease, and lock checks.

Report generation saves a proposal (`ready`) and, when an eligible on-site or
automation request opts into auto-execution with no safety-pause triggers,
chains straight into `REPORT_EXECUTION`; otherwise execution begins on explicit
browser approval (or an authorized `execute_plan` call). `REPORT_EXECUTION`
applies actions deterministically through `report.result`, where each action
records an idempotency key, before-state, expected committed state, and
applying/complete/failed checkpoint so Retry reconciles interrupted writes
without replaying completed creations.

## Browser completion

An `lp-deferred` submit is online-only. The acknowledgement installs an
`operation` subscription. `/l/poll` batches active jobs and returns a monotonic
status revision. On terminal state the browser rejects stale revisions and
fetches the declared authoritative replacement route. A Page/Task Autofill lock
also appears through `form-lock`, allowing another tab or a reload to restore
the progress state without fingerprint drift.

See [FRONTEND_VIEWS_RECONCILIATION.md](FRONTEND_VIEWS_RECONCILIATION.md) and
[SYNC_ARCHITECTURE.md](SYNC_ARCHITECTURE.md).

## Before changing an AI path

1. Identify the route permission and durable input owner; require an AI tier
   only if the operation calls the configured provider.
2. Keep tools read-only and permission-filtered.
3. Put dynamic response validation in application code, not only a provider
   schema or prompt instruction.
4. Decide which expensive stage needs a durable checkpoint.
5. Define target drift, idempotency, failure cleanup, and browser destination.
6. Record privacy-bounded observability that can distinguish provider, tool,
   validation, and queue failures.
7. Cover preparation, duplicate delivery, retry, authorization change, drift,
   apply, and terminal reconciliation at the smallest faithful test layer.
