# AI Context and Model Calls

`lagniappe/core/tools/ai/` builds model requests from application-owned policy,
permission-filtered context, files, and optional function declarations. The
provider may choose which available read tools to call; application validation
owns the safety of the final result.

## Import boundaries

The `tools.ai` package exposes only the explicit `initialize()` startup entry
point. That call loads `core.ai_model` and initializes the same shared provider
client used by generation modules. Importing the package itself does not load
generation, report, upload, or provider-client workflows.

Import feature operations from their owning modules: `autofill`, `dates`,
`images`, `text`, `category`, `project`, `schema`, and `summarize` own their
respective prompts and generation. `planner` owns report generation;
`reporting/completion/files.py` owns input summaries, `reporting/uploads.py`
owns upload manifests, `reporting/proposals/selection.py` owns action selection,
and `reporting/execution/{ledger,runner}.py` own execution state and execution.
Use module-qualified calls when a shared operation needs a replaceable test
boundary, and patch that owner in tests. These operations are no longer
re-exported from `tools.ai`.

Shared policy and contract modules can now be imported without entering those
workflows. This does not make every AI submodule independent: generation still
loads its declared tool registry and entity dependencies, and Python still
initializes the parent `lagniappe` configuration package. Preserve deliberate
lazy imports and the single `core.ai_model` instance.

## Prompt contract

`Prompt` contains more than the string returned by `build()`:

- system instruction;
- context and instruction blocks;
- output format and optional response schema;
- examples;
- inline bytes and provider-hosted files;
- Google Search and function declarations;
- primary/utility model choice, thinking budget, and service tier;
- tool-round and per-turn file limits; and
- stable-instructions-before-context ordering.

`preview()` remains an internal prompt-inspection helper for tests and
diagnostics. It shows the system instruction and rendered prompt text, but not
provider configuration, function schemas, response schema, file parts, future
tool calls/results, or the structured-final request. The application no longer
exposes this partial view as a user-facing Initial Prompt action.

## Model selection

`GenAI` reads the live `site/ai` settings at the start of a top-level
generation and falls back to deployed configuration. It pins the chosen model
through SDK retries, tool turns, and a structured-final call. File summary
prepasses and later durable attempts are separate generations and may
resolve different saved settings.

Report planning owns an asynchronous client and event loop for each generation,
uses no SDK retries, and permits one durable transient retry of the current request.
Retrieval stops at 16 rounds or three minutes remaining in the bounded attempt.

Foreground calls use the normal SDK retry profile. Other deferred jobs use at most
two SDK attempts so durable job backoff owns longer outages. See
[BACKEND_JOBS.md](BACKEND_JOBS.md).

`provider_policy.py` owns shared retry options, provider error details/messages,
and quota/transient classification. `GenAI` and `ProviderSession` use that
policy directly. The session manages request lifecycle and uses execution
control's deadline and durable retry budget. Existing helper imports from
`core.py` remain available as aliases.

## Function-tool loop

Workflows explicitly select the declarations available to Gemini. When the
model returns function calls, the application:

1. normalizes reference arguments;
2. executes each handler in deterministic order;
3. enforces the requesting User's permissions in the handler;
4. caches the exact `(tool, normalized arguments)` result for this generation;
5. appends calls and responses—with any allowed file/image media nested inside each call's multimodal `FunctionResponse.parts`—to the transcript; and
6. sends the growing transcript back to Gemini.

Gemini can request several independent functions in one turn. The dispatcher
executes that list serially to keep Flask/entity context and failure order
deterministic. Tool response turns contain only `function_response` parts (no
sibling text or media parts in the same `role="user"` content); closing
instructions such as `retrieval_finished` are appended in a separate user turn.

Function tools in the shared external/internal registry (`DECLARATIONS`) are
retrieval only. On-site report planning additionally exposes the session-scoped
`stage_image_from_url` tool (`PLANNER_ONLY_DECLARATIONS`, omitted from the
stateless REST `/api/v1/tools` catalog), which buffers SSRF-verified raster
images in memory with bounded inline previews and commits only referenced
images to the report after proposal validation succeeds. Application workspace
mutation is performed by validated Autofill handlers or the reviewed report
executor after the model conversation has ended.

The external-agent REST API publishes ordinary JSON Schema definitions for
this same registry and invokes the same handlers as the bearer key's user. It
does not maintain a separate privileged data-access path.

Every catalog definition includes a provider-neutral input schema, output
schema, and result-path descriptor. Provider-native calls receive the successful
direct handler value; REST preserves its `{result: ...}` success envelope. External
catalog selection can return exact definitions or names only, but it never
creates a second handler registry.

On-site and external `search_entities` share the same tool description and
select bounded candidate discovery through registered tool dispatch:
sparse multiword queries may receive ranked OR matches in the same tool result,
with cached parent/snippet and Task completion context. This does not load every
candidate again to attach edit/create permissions. Explicit `exact_name` and
Category `parent_id` scopes remain available. There is no automatic report
retrieval prepass; the planner requests the discovery it needs.

## Structured output

When JSON, tools, and a provider response schema are enabled together, the
initial and tool turns omit the JSON MIME type and response schema so the model
can request functions. After discovery, the application issues a separate
structured-final request over the accumulated transcript. The unified report
planner validates the complete candidate and returns errors to this same
conversation for up to two corrections.

Autofill does not attach a provider response schema. Its keys are dynamic form
field IDs; the prompt names the exact expected fields and normal form validation
removes unknown keys and normalizes values. If `get_file` is available, the
terminal JSON from the tool conversation is accepted directly.

## Context growth

Tool results and file parts remain in subsequent transcript turns. Exact-call
caching avoids repeated handler work but does not remove the returned content
from later requests. Keep handlers bounded by count and projection depth.

Large-result risks include complete workspace inventories, Pages with all
Tasks/Files, rich entity projections, and full extracted text. When adding a
tool, declare:

- its permission check;
- result limit and ordering;
- whether it can return file parts;
- the projection fields the workflow actually needs; and
- how a caller obtains more detail without loading the entire domain.

`get_guidelines` defers specialized form, schema, page, project, scheduling,
image, and output policy until relevant. Both built-in and external callers can
request one bundle via `task="..."` or combine multiple bundles in one call via
`tasks=[...]` (deduplicating shared sections). Treat its result as model
guidance, not proof that a required rule was followed; the application validator
remains the contract. External plan contracts publish required/conditional
bundle arguments. The guideline tool can restrict Form value rules to actual
schema field types and action rules to selected action types; filtered and full
calls remain different arguments in the normal exact-call cache.

For an existing-submission patch, the same tool accepts `task="form_autofill"`
with `actions=["update_task"]` or `["update_page"]` and actual `field_types`; this returns
patch-specific guidance in both native and external flows, without the dedicated
Autofill file-reading workflow. `get_schema(include_values=true)` joins current
AI-readable values to exact schema ids in one read. Neither option adds a tool
name or a required model round. Shared submission projections also preserve
Table rows with exact column IDs, Todo `items` envelopes, numeric zero, and JSON
booleans in entity, task-list, and history reads. Human field labels remain the
outer keys in entity projections; use `get_schema` for exact outer field IDs.
These are actor-aware projections, not raw storage exports.

`get_form_instances` scans matching rows in batches of 256 to count every
visible match. Kind and completion filters run before loading parent Pages.
Within one lookup it caches up to 256 parent Pages, including missing ones.
Visibility checks use the attached Form, parent Page and its own Form. Pages
without stored access requirements also load their categories and user.
Only the first 25 matches by default (100 maximum) load nested relationships
for serialization. Ties on kind and lowercase name preserve query order.
The tool rechecks visibility after attaching those relationships.

`get_task_history` loads the newest completions through the same pager as the
Task history screen. Only the requested rows load related Forms and attachments
(10 by default, up to 50). `count` covers all completions and `truncated`
indicates whether more rows exist.

`get_task_history(include_original=true)` adds the completed Task's original
answers keyed by field ID, its recorded schema and generation. It requires edit
access, matching the website's Original answers view. Ordinary history reads
retain their existing view permission. Open Tasks return `original_completion:
null`; an unavailable historical schema is explicit and omits unsafe raw values.
The option is shared by native reports and external clients.

Prefer projections and reuse over splitting one
natural read into several dependent calls: each extra Gemini round sends another
provider request and replays prior tool output. Tool count alone is not the useful
measure; observe rounds, cumulative tokens, latency and provider errors.

`get_guidelines(task="report_actions", actions=[...])` shares general proposal
rules and the selected action schemas across built-in Gemini and external
clients. `get_guidelines(task="filing")` supplies specialized organization rules
only when filing uploads or reorganizing existing workspace files. Evidence-only
questions do not need it. The initial report prompt never embeds the full filing
bundle; upload classification instructions appear only when input files exist.
Without uploads, native prompts and external contracts explicitly require
`file_usage=[]`, even when the request concerns existing workspace files.

The current contract selects the allowed actions and file responsibilities.
Native jobs prepare summaries/retrieval terms
before generation; external clients author `summarize_file` actions when their
contract allows them. Both author final form values and requested task/document
updates themselves. Native validation feeds precise errors back into the same
conversation with its tool results/cache intact, for at most two corrections.
It does not rewrite a valid proposal in a separate structured-final model call.
The response schema remains visible in the conversation while local validation
enforces executable shapes. MCP lifecycle names and REST submission instructions
do not belong in built-in provider prompts. The external schedule schema adds
conditional requirements without changing Gemini's provider-compatible schema.
Both external and built-in Autofill permit grounded corrections and emit
selected field updates. A changed table/todo contains its complete proposed
collection, retaining existing rows/items unless the request warrants changing
them. Built-in guidance includes only field types in the actual schema, including
nested table columns; shared type filtering is also used by `get_guidelines`.

Summary-writing policy comes with the selected `summarize_file` action or the
`file_summary` bundle, not with general filing guidance. The native planner
reuses server-prepared summaries. General proposal completeness, target reuse,
and final-value requirements belong to `report_actions`, so requests without
files receive them without loading filing policy. Answer-only provider access
omits the planner's mutation and filing instructions.

`get_category_pages` returns at most ten Pages per call. Its response separates
the caller's `requested_limit`, the enforced `effective_limit`, and
`returned_count`; `page_count` remains as a compatibility alias for the returned
count. When `has_more` is true, pass the opaque `next_cursor` back with the same
Category/Form filter rather than treating the first page as a complete count.
The declared range is one through ten; the handler clamps older out-of-range
integer calls and exposes that choice through `effective_limit`.

## Files

Initial attachments and tool-returned files use the `FileConsumer` boundary.
Autofill receives a supplied original file directly and never waits for its
summary. Other target attachments are listed with compact identifiers, filenames
and MIME types; `get_file(include_original=true)` reads them when needed.
Viewable `Page` and `Project` projections also include compact `document_images`
metadata (for live embedded document images only, never orphaned blobs) and
`has_image: true` when a Page Photo exists. `get_document_images` retrieves
bounded visual previews (≤1024 px, ≤512 KiB JPEG/PNG/WebP, including GIF
transcoding) for a Page Photo (`"page_image"`) and/or up to 6 live document
images in one call (`all=true` or `images=[...]`), using a separate per-turn
image-preview budget (`max_tool_image_previews_per_turn`) so batch image reads
are not truncated by the full-file attachment limit. Optional Page/Category
background is referenced through `get_entities` instead of eagerly injecting
documents and descriptions. Focused public web research remains available,
including title-only requests. The report planner starts from saved summaries
and file metadata, then reads further evidence as needed in the same
conversation that authors the complete proposal.

## Validation and cleanup

`reporting/contracts/` defines action-specific schemas and ordering.
`reporting/proposals/` normalizes and validates. Narrow deterministic repairs
handle values such as stable field IDs and one unambiguous reference. Native
report planning returns remaining errors to the same conversation for bounded
correction; exhausted correction fails generation. No separate report repair
or form-completion model call remains.

`GenAI.cleanup()` removes citation-shaped numeric markers while preserving
ordinary bracketed text. Add only exact provider syntax to cleanup rules.

In a built-in report conversation, an entity with `same_as_tool_result`
reuses the exact serialized record at the indicated JSON Pointer in that tool's
numbered response (starting at 1). The hash, citation URL and available name
stay alongside the reference. A changed schema, permission or other field
gets its own representation. The lookup lasts for one report generation.
Explicit edit reads, dedicated schema reads, autofill and the external tool
contracts continue to return their ordinary results.

Fresh text-only Reports (no uploaded files, not a revision, and not a
corrective plan), autofill, automation drafting, file summarization, and form
conversions request `LOW` thinking; filing requests with uploaded files,
feedback revisions, corrective plans, document text generation, and project
generation request `MEDIUM` thinking so latency stays bounded without leaving
prompts at model-default `HIGH`.

## Observability

When `AI_OBSERVABILITY` is enabled, every text generation writes a bounded
summary keyed by an opaque correlation ID. Allowed fields include prompt
contract identity, model/location/tier, call and token counts, tool names and
counts, cache/file/result sizes, validation outcome, duration, and deferred job
type/attempt. The `requested_thinking_level` field records the explicit level
or `unset` when the caller leaves the choice to the model.

Run JSON reports exclusive foreground wall time in milliseconds. The
`provider_duration_ms` and `tool_duration_ms` fields cover provider requests
and local tool batches, including result serialization. Durable claim reads,
job progress writes (including projection publication), and live telemetry
upserts have separate durations and attempted-operation counts. A phase that
reuses the last progress value performs only a claim check. Other generation
work, including validation and setup, accounts for the remaining elapsed time.

Each entry in `round_timings` starts at a provider turn and includes the tool
batch it requests. The final answer turn can have zero calls. Totals cover
every turn, with details for the first 128. The initial live snapshot precedes
the first turn. Each snapshot includes previously completed writes, and the
terminal record includes every live upsert. The terminal write, retention
pruning, and background heartbeat run outside these measurements. Older run
exports supply only the combined duration.

The summary excludes prompts, model text, tool arguments/results, files,
errors, and User/entity/report/job identifiers. Persistence is best effort and
cannot change the generation result. Owner analytics queries at most the latest
1,000 summaries for the selected period; activity-driven retention removes
records older than 30 days in bounded batches.

Use actual provider usage for production measurement. Token-count preflight is
appropriate for diagnostics, evaluation budgets, or requests known to be
large—not as an unconditional extra provider call.

## Evaluation

Evaluate changes by workflow and stage. Track queue time, provider calls, tool
rounds, token classes, tool-result size, structured-final frequency, repair and
fallback rates, retry class, stage resume, target drift, and terminal browser
reconciliation. An optimization must preserve permission filtering,
application validation, deterministic apply, and privacy-bounded telemetry.

Provider behavior changes independently of this repository. Recheck the
official Gemini function-calling, token-counting, context-caching, and service
tier documentation before changing provider-specific behavior.

The unified planner starts with a compact envelope and a permission-bounded
catalog of actions. `get_guidelines(task="report_actions", actions=[...])`
requires a nonempty selection and returns exact selected schemas as well as
rules. No router or full action-schema union is included in the initial prompt.
The output's file_usage classifies each upload as evidence or organize; only
the latter creates filing obligations. See [AI_WORKFLOWS.md](AI_WORKFLOWS.md).

The model-facing permission context contains `allowed_actions` and action rules,
without a second capability map. The action catalog derives its choices from
internal create/update/delete hints; attachments, document appends, moves,
renames, and submission changes use the ordinary edit permission model. These
hints are computed on demand and are not stored in the Flask session. They do
not grant access to an individual record: discovery, proposal preparation, and
execution check the exact targets, including both sides of a move. Page editing
also supplies the Task editing hint, matching Task permission inheritance.
