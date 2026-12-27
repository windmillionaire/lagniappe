# External Agent API

Lagniappe exposes a versioned, REST-first API under `/api/v1` that lets external
clients run the same permission-bounded read tools and proposal workflows as
built-in AI without invoking Lagniappe's model.

Use the sibling guides for transport specifics and client examples:

| Guide | Covers |
| --- | --- |
| [AI_EXTERNAL_API_MCP.md](AI_EXTERNAL_API_MCP.md) | Remote MCP adapter, tool projections, interactive artifacts, file transfers, schema evolution, and document/file actions. |
| [AI_EXTERNAL_API_EXAMPLES.md](AI_EXTERNAL_API_EXAMPLES.md) | End-to-end cURL and Python client examples. |
| [AUTHENTICATION.md](AUTHENTICATION.md#remote-mcp) | Remote MCP OAuth flow, expiry, rotation, and revocation. |
| [INFRA_DEPLOYMENT.md](INFRA_DEPLOYMENT.md#remote-mcp-service) | Managed Cloud Run MCP provisioning and deployment. |
| [INFRA_EXPERIMENTS.md](INFRA_EXPERIMENTS.md) | Experiments-installation `execute_plan` authority. |

## Core model

- **Plan-free reads first:** Ordinary questions and lookups run directly against
  `/api/v1/tools/{tool_name}` (with `/api/v1/answer-context` or MCP
  `answer_question`) without creating a Plan.
- **Explicit Plans for persistence:** Create a Plan only when saving an answer
  or proposing workspace changes. All requests share contract version `12`; the
  server derives `output_kind` from `actions` (empty = saved answer, nonempty =
  proposal).
- **Review and execution boundary:** By default, submitted proposals pause in
  `ready` state for authenticated browser review and execution.
- **Opt-in auto-execution:** When an Administrator enables **Allow automatic
  plan execution** (`AI_AUTO_EXECUTE`), auto-execution eligibility is evaluated
  per channel:
  - `User.allow_auto_execute` governs on-site plans, Remote MCP connections, and
    legacy single-key API rows.
  - Each named REST API key carries its own independent `execution_policy`
    (`review_only` default or `safe_auto_execute`), toggleable in place without
    rotating the secret.
  - Eligible connections receive `capabilities.execute_plan: true` and may
    execute safe submitted proposals via `POST /api/v1/plans/{plan_id}/execute`
    (or one-step `submit_plan` / `create_artifact` / `update_artifact` /
    `page_image` with `execute: true` and a stable `operation_id`).
  - For named API keys, `DeferredJobSpec.parameters` records `credential_id` so
    `ReportExecutionAdapter._authorize_execution_policy` re-verifies that the
    specific key is still active, unexpired, and `safe_auto_execute` when the
    deferred worker runs.
- **Always review-gated on standard auto-execution:** Proposals containing
  `update_form_schema`, any delete action (`delete_page`, `delete_task`,
  `delete_category`, `delete_project`, `delete_model_task`, `delete_file`),
  `remove_page_image`, `set_page_image` replacing an existing Page Image
  (stamped at submit time and rechecked against live `page.image` before
  execution), `needs_review` actions, non-empty `issues`, or
  `require_review: true` always pause in `ready` state for browser confirmation.
  A designated experiments admin agent over verified remote MCP may execute
  those directly (still honoring explicit `require_review: true`).

## Installation policy and access paths

| Installation choice | Available AI & external entry points |
| --- | --- |
| `AI_ENABLED: false`, `EXTERNAL_AI_ENABLED: false` | No built-in generation, external API/skill, or MCP access. |
| `AI_ENABLED: false`, `EXTERNAL_AI_ENABLED: true` | Zero-Vertex-AI external mode: named REST API keys, `/api/v1`, skills, Remote MCP, Home **Plans & Reports** (without on-site prompt composer/Automations), and Admin **Allow automatic plan execution** without model pickers. |
| `AI_ENABLED: true`, `EXTERNAL_AI_ENABLED: false` | Built-in AI under normal per-user entitlements; no external API/skill or MCP access. |
| Both enabled | Built-in AI plus permission-bounded external access; setup manages the optional Cloud Run MCP service. |

External access is independent of both built-in `AI_ENABLED` and a user's
site-funded AI entitlement because external clients supply their own model (or
run deterministic scripts with zero AI tokens). Disabling `EXTERNAL_AI_ENABLED`
blocks existing credentials and new connections while retaining cloud resources
and records for re-enabling; revoke credentials explicitly to invalidate them
permanently. Saved reports and provider-free browser review/execution remain
available within normal permissions even when generation is disabled.

Direct REST clients authenticate with a per-user bearer API key; remote MCP
clients authorize via OAuth against the installation's Cloud Run `/mcp` URL
(with separately revocable grants for ChatGPT, Codex, Antigravity, Claude,
Claude Code, and Pi).

## Security model

- **API keys:** Up to **10 active named keys** per managed user, managed inline
  in Settings (`GET/POST /me/api-keys`, `PATCH/DELETE /me/api-keys/<key_id>`,
  20/hour rate limit; legacy `/me/api-key` remains supported). Keys support
  expiry presets (`30d` default, `90d`, `1y`, or `never`), independent
  `review_only` / `safe_auto_execute` policies, in-place rename and policy
  toggling without rotating the secret, coarse 24-hour `last_used_at` tracking,
  one-time secret display, and SHA-256 digest storage. Legacy single-key rows
  remain valid until expired or revoked. `GET /api/v1/me` projects
  `actor.credential` strictly to its 5 wire-schema fields (`active`,
  `display_prefix`, `issued_at`, `expires_at`, `generation`).
- **Transport auth:** `/api` and `/api/v1` accept `Authorization: Bearer ...`
  only (no cookie fallback; blueprints are CSRF-exempt). The remote MCP envelope
  additionally requires a verified Google workload identity and dedicated
  user-token header; an OAuth access token is never accepted as an API key.
- **Live permissions:** Calls execute as the authenticated user under normal
  entity permissions. Plans are bound to their creator. Validation and execution
  both recheck live permissions, so revoked access is honored at execution time.
- **Personal Page:** Every user has an editable personal Page not returned by
  ordinary workspace search; `/me`, plan contracts, and
  `list_workspace_resources` identify it explicitly. A User and personal Page
  share one public hash (`kind: "page"`), mapped to the Page's executable key
  under normal Page permissions.
- **Public references & URLs:** Existing entities use `hash:<12-character-hash>`
  references; raw URL-safe Datastore keys are rejected in proposals. Entity
  `url` fields are absolute browser links built from the validated configured
  site origin (never from an incoming `Host` header).
- **Cache & bounds:** API responses are `no-store`, carry `X-Lagniappe-Build-ID`,
  and emit no CORS headers. Original-file download URLs from `get_file` are
  signed for 5 minutes.
- **Rate and size limits:** 60 general requests/minute, 100 Plan starts/hour,
  100 URL image fetches/hour per user/IP, and 10 URL image fetches/minute per
  target host; 100 tool calls and 100 proposal actions per plan; 10 files/plan
  (30 MiB/file, 50 MiB total; 10 MiB max for JPEG/PNG/GIF/WebP Page Images and
  inline document images);
  1 MiB API envelope; 750 KiB serialized proposal guard (512 KiB UTF-8 max for
  interactive HTML artifacts).

## REST workflow

All working endpoints live under `/api/v1` and require authentication. Fetch
discovery, OpenAPI, and the tool catalog once per client run and reuse them in
memory (not as a persistent HTTP cache); always refresh the current Plan
contract after uploads and immediately before submission.

1. `GET /api` reports the current version and `contract_version`; `GET /api/v1`
   reports `contract_version` and links to OpenAPI, actor, tool catalog, client
   skill, connector skill, and plans.
2. `GET /api/v1/client-skill.md` serves the canonical minimal `SKILL.md`
   bootstrap for direct-REST AI clients; `GET /api/v1/connector-skill.md` serves
   the shared deterministic Connector Builder runbook (also delivered to MCP
   clients via `get_guidelines(task="external_connector")`).
3. `GET /api/v1/me` verifies the actor, timezone, personal Page reference, and
   external-plan capabilities (plus a discovery/catalog digest used by MCP
   workers for cache validation).
4. `GET /api/v1/tools` returns permission-bounded read tools with `input_schema`,
   `output_schema`, and `result_paths` (supports `names=...` filtering and
   `view=names`). Single-subject read tools name their primary argument `id`
   (`hash:<12-character-hash>`); secondary filters use `form_id`, `parent_id`,
   or `source_id`.
5. For ordinary questions, read `GET /api/v1/answer-context` and call
   `POST /api/v1/tools/{tool_name}` with `{"arguments": {...}}`.
6. To save an answer or propose workspace changes, `POST /api/v1/plans` creates
   a draft (`{instructions?, name?}`) and returns canonical `contract_url`,
   `submit_url`, and `status_url` links. Use `POST /api/v1/plans/{id}/tools/{tool_name}`
   for plan-scoped reads.
7. `GET /api/v1/plans/{id}/contract` returns contract version `12`, permissions,
   limits, timezone/current date, finalized uploads, and submission wrapper.
   - Default `view=summary` lists allowed actions with `proposal_schema: null`.
   - Pass `actions=...` (or `actions=` for an empty saved-answer schema) with
     `view=schema` for selected schemas, or `view=full` for all schemas and
     rules. Submission always validates against full live permissions regardless
     of which subset was fetched.
8. `POST /api/v1/plans/{id}/submit` validates and saves
   `{contract_version: 12, proposal, file_usage, name?, instructions?}` and
   returns a compact receipt (`status`, `review_url`, `preview_url`,
   `status_url`, `proposal_fingerprint`, and `action_summary`). Standalone
   convenience endpoints also accept `POST /api/v1/plans/{id}/uploads/from-url`
   (SSRF-hardened HTTPS raster image staging), `POST /api/v1/plans/{id}/page-image`
   (standalone add/remove), and `POST /api/v1/plans/{id}/artifacts`.

### Minimal client skill

`GET /api/v1/client-skill.md` returns a small Markdown bootstrap pointing back
to live OpenAPI and Plan contracts. It installs no executable or local upload
helper and deliberately omits action schemas and permission lists so the server
remains authoritative. Store `LAGNIAPPE_API_KEY` in environment/secret config,
never inside prompts or skill files.

## Answers, proposals, and lifecycle

- **Single Plan contract:** Proposals contain `summary`, optional
  `answer_markdown` (raw `answer_html` is rejected), `confidence`, `issues`, and
  `actions`. Instructions and files are individually optional, with at least one
  required before publication.
- **Upload classification:** Every finalized upload must appear once in
  `file_usage` as `evidence`, `organize`, `page_image`, or `document_image`.
  Pending uploads block submission. Uploads with no instructions must be
  `organize`. Each `organize` upload requires an attachment action and one
  `summarize_file` action with two distinct retrieval terms. Each `page_image`
  upload must be referenced by a `set_page_image` action (never `attach_file`
  or `summarize_file`), stays unattached so it never clutters `page.files` or
  search, and is cleaned up when the completed Report is deleted while
  `page.image` retains its own GCS object. Each `document_image` upload must be
  embedded inline in `create_page`, `append_page_document`, or
  `replace_page_document` `document_markdown` via
  `![alt](doc-image:hash:<12-character-hash>)` (optional `"Caption"` title;
  never `attach_file` or `summarize_file`), stays unattached, and is cleaned up
  when the Report is deleted while the Page retains its own isolated inline
  document image asset. Existing viewable workspace image `File` records may
  also be embedded the same way; arbitrary external image URLs in
  `document_markdown` are rejected with HTTP `422`.
- **Action references:** Existing entities use `hash:<12-character-hash>`.
  Earlier actions in the same proposal are referenced via `*_action` fields or
  `$action_id` tokens with `depends_on`. `data.submission` holds exact-field-ID
  Form values for new or updated records.
- **Cohesive updates & deletes:** Updates (`update_task`, `update_model_task`,
  `update_project`, `update_page`, `update_category`, `update_file`) require
  `entity` and a nonempty `changes` object; omitted fields are preserved, while
  Form reassignment requires a complete target submission. Deletes require live
  `DELETE` permission; `Uncategorized Pages` and personal Pages cannot be
  deleted, and `Uncategorized Pages` cannot be renamed.
- **Form creation:** `submit_plan` validates every `create_form` schema before
  saving. Static HTML, status, signature, and todo fields are Task-form only.
- **Revisions, listing, deletion, and corrections:** Submitting the same
  normalized proposal is idempotent. Until execution begins, repeated
  submissions atomically replace the proposal (including changing answer ↔
  proposal and updating current `name`/`instructions` while preserving
  `original_brief`), and ready API-origin plans can also be revised in-browser
  via **Revise Plan** (`status="revising"`, fenced via `save_plan_if_idle`,
  requiring `AI.CREATE`). `GET /api/v1/plans` (`list_plans`) lists the caller's
  recent plans and `DELETE /api/v1/plans/{id}` (`delete_plan`) deletes idle
  plans. Once execution starts, the plan locks; use
  `start_plan(revises_plan_id=...)` to create a linked corrective Plan that
  proposes only additional work.
- **Compact status & receipts:** `GET /api/v1/plans/{id}` accepts
  `?include_proposal=false` (the default for MCP `get_plan`) for compact
  polling, and returns a permission-checked `execution` receipt with action
  statuses, failure/skip reasons, and viewable resulting entity links.
  `preview_url` (`/tools/api-plan/<12-char-hash>`) requires the creator's
  browser session and grants no unauthenticated access.
- **Notifications and quiet connector hygiene:** Default publication
  (`notify: "always"`) atomically creates one creator notification linking to
  the report; drafts, retries, and revisions do not duplicate alerts. When
  `execute: true` is paired with `notify: "on_failure"` (on `submit_plan`,
  `create_artifact`, `update_artifact`, or `page_image`):
  - Clean auto-execution suppresses submit publication alerts, completion
    alerts, and notification email capture, and auto-prunes clean succeeded
    quiet connector reports past the latest **20 per key** (never pruning failed
    or paused `ready` runs).
  - Browser-review pauses and async worker execution failures emit an immediate
    ordinary notification linking to the Plan.
  - HTTP `422` validation failures keep the draft Plan unmutated and emit a
    date-bucketed deduped daily notification (`connector-validation-{key_scope}-{YYYY-MM-DD}`)
    with the key name and first validation error; scripts should `DELETE /api/v1/plans/{id}`
    on `422`.
  - Named-key plans store `credential_id` and `credential_name` in
    `agent_manifest`, display a key badge in **Plans & Reports**, and hide
    routine succeeded quiet connector runs behind the **Executed** tab's
    **Show connector runs** toggle (off by default).
- **Database format version:** Claims, publication, and notifications all
  enforce the shared `REPORT_FORMAT_VERSION` (`2`).

### Concurrency fence and error envelope

- **Transactional claim fence:** API uploads and submissions acquire a claim
  token, reload authoritative state, recheck eligibility, and commit with the
  exact claim token and expected Report revision. Browser actions (skip,
  execute, retry, delete) and execution workers use the shared claim key as a
  one-shot transactional fence against concurrent API writes. Deleting an
  API-origin report with an active deferred execution is rejected.
- **Validation & HTTP errors:** All `/api/v1` failures (including `404`/`405`)
  return one JSON error envelope with request ID (`405` preserves `Allow`).
  Schema/semantic submit failures collect up to 20 safe entries under
  `error.details.errors` (`code`, `path`, `message`, optional `expected`)
  without leaking private Form metadata. Read-tool failures return HTTP `422`
  with `error.code: "tool_error"`.

## Contract and lifecycle code ownership

`lagniappe/core/tools/ai/external_api.py` is the public import facade backed by
`lagniappe/core/tools/ai/external/`:

| Module | Ownership |
| --- | --- |
| `definitions.py` | Envelope fields, limits, defaults, and schema factories for runtime checks and OpenAPI. |
| `openapi.py` | OpenAPI document builder (explicit app name/server URL; no Flask request/global reads). |
| `contracts.py` | Actor-specific plan contracts and guidance assembly. |
| `connector_guidance.py` | Shared Connector Builder runbook for `get_guidelines(task="external_connector")` and `/api/v1/connector-skill.md`. |
| `validation.py` | Bounded JSON Schema subset collector and semantic validation. |
| `plans.py` | Plan creation, access checks, and submission orchestration. |
| `uploads.py` | Upload batch identity, Storage session creation, and finalization. |
| `presentation.py` | Public reference projection and execution receipts. |

Supporting boundaries:
- `lagniappe/core/tools/ai/external_operations.py` owns operation-claim guarded
  writes, checkpoint failure classification, and best-effort claim release.
- `lagniappe/web/routes/api/http.py` owns `/api` and `/api/v1` auth, rate/body
  limits, headers, and HTTP error translation; `main.py` owns the endpoint
  handlers.
- `validation.py` implements an intentionally bounded JSON Schema subset (local
  refs, discriminator-selected actions, `allOf`/`anyOf`/`oneOf`, `if`/`then`/`else`,
  types, enums/constants, object/array/string/number bounds, and `format: date`)
  paired with separate semantic validation for byte limits, permissions,
  references, file disposition, and record-specific rules. Preserve stable
  diagnostic codes and paths when extending either layer.
