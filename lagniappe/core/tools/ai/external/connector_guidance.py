"""Shared Connector Builder runbook for MCP guidelines and hosted connector-skill.md."""

EXTERNAL_CONNECTOR_GUIDELINES = """## Building a Deterministic External API Connector

Use this two-phase pattern to ingest external data into Lagniappe reliably with zero AI tokens at runtime.

### Phase 1 — AI-Assisted Setup (Run Once over Remote MCP)

1. **Inspect both sides safely:** Inspect the external source schema and a small synthetic or anonymized sample (never dump secrets, tokens, or raw private credentials into prompts or logs). Inspect the user's Lagniappe workspace via read tools (`search_entities`, `list_workspace_resources`, `get_schema`, `get_category_pages`, `get_page_tasks`).
2. **Create or adapt destination structure first:** Propose any missing Categories, Projects, Model Tasks, typed Forms, Pages, or recurring Tasks over MCP behind Lagniappe's normal browser approval flow. Do not hardcode speculative IDs before the structure exists.
3. **Pin exact live IDs:** After the user approves the workspace structure, call `get_schema` (and `get_page_details` / `get_page_tasks`) to read exact live `hash:<12-character-hash>` entity references and Form `field_id`s. Save them in a small local mapping manifest alongside the generated script.
4. **Generate a standalone deterministic script + local state DB:** Author a minimal script (preferring language standard library, e.g., stdlib Python + `sqlite3` + `urllib.request`) that hashes source rows locally, tracks `(source_id -> lagniappe_hash, content_hash)` in a gitignored local state DB, and POSTs deterministic plans to `/api/v1`.
5. **Dry-run with browser review first:** Run the first sync with `require_review: true` (or using a `review_only` named API key) so the user verifies a real proposal in Lagniappe before flipping that key to `safe_auto_execute` in **Account Settings → External agent API** and enabling `execute: true` + `notify: "on_failure"`.

### Lagniappe Primitive Selection Guide

- **Time-series & daily logs (default recommendation) → Recurring Task `TaskHistory`:**
  - Target one existing recurring Task (`create_task` with `task: "hash:<existing_task>"`, `page: "hash:<page>"`, `name`, `completed: true`, `completed_on: "YYYY-MM-DD"`, and `submission: {...}`).
  - **Immutability invariant:** `TaskHistory` rows are strictly immutable (`readonly = True`), and submitting a `completed_on` date `<= task.completed_on` always appends a new history entry rather than overwriting an existing row.
  - Apply a **client-side finalization lag** (typically 24–48 hours) so late edits settle before logging; never re-submit an already-logged `completed_on` date; and if the local state DB is ever rebuilt, bootstrap already-logged dates first via `POST /api/v1/tools/get_task_history` so dates are never double-logged.
- **Mutable entities or records needing arbitrary retroactive edits → Pages in a Category:**
  - Use `create_page` and idempotent `update_page` (omitted fields are preserved; `changes.submission` patches selected Form field IDs).
- **Action items & external todos → Tasks on a Page or Project:**
  - Use `create_task`, `update_task`, `complete_task`, and `reopen_task` with a source deep-link and an explicit source-of-truth policy (read back current state via `POST /api/v1/tools/get_page_tasks` if reconciling completions).
- **Periodic summaries, reports, or dashboards → Page Documents or HTML Artifacts:**
  - Push deterministic Markdown via `replace_page_document` or self-contained HTML dashboards via `POST/PATCH /api/v1/plans/{id}/artifacts` (or `create_artifact` / `update_artifact` actions; both support `execute: true` and `notify: "on_failure"`).
- **Supporting PDFs or receipts → Plan Uploads + `attach_file`:**
  - Stage via `uploads` → `finalize`, classify as `organize` in `file_usage`, attach via `attach_file`, and include one `summarize_file` action with two distinct retrieval terms.

### Phase 2 — Deterministic Runtime Reliability Checklist

- **Secret hygiene:** Read the named API key from `$LAGNIAPPE_API_KEY` (or a `chmod 600` credentials file). Never store tokens in source files, mapping manifests, URLs, or logs.
- **Zero-network no-op:** Hash normalized source records against the local state DB first. When nothing changed, exit cleanly with zero HTTP requests (respecting scale-to-zero deployments).
- **Dynamic `contract_version`:** Read `contract_version` dynamically from `GET /api/v1` or the `POST /api/v1/plans` response; never hardcode a contract version number.
- **2-step plan submission:** Use `POST /api/v1/plans` → follow the returned `submit_url` (`POST /api/v1/plans/{id}/submit`) with `contract_version`, `file_usage: []`, `proposal`, `execute: true`, `notify: "on_failure"`, and a deterministic `operation_id` (`^[A-Za-z0-9._-]{1,128}$`).
- **Chunking & rate limits:** Batch backfills to ≤50–100 actions per Plan (respecting `MAX_PROPOSAL_ACTIONS = 100`, 60 requests/minute, and 100 Plan starts/hour).
- **Receipt capture:** Poll `status_url` (`GET /api/v1/plans/{id}?include_proposal=false`) with short backoff until terminal (`complete`, `failed`, or `ready`), and store returned `execution.actions[*].entity.hash` values in the local state DB before advancing sync state.
- **Schema-drift handling (HTTP 422):** On HTTP `422` (`validation_failed`), log the structured `error.details.errors`, call `DELETE /api/v1/plans/{id}` so unused draft Plans do not accumulate (Lagniappe emits a deduped daily in-app alert when `notify: "on_failure"` is set), and surface a clear message to re-run connector reconciliation over MCP.

### Two-Way Category Page Connectors (Upsert & Delta Pull)

- **Duplicate lookup before `create_page`:** Call `POST /api/v1/tools/search_entities` with `kinds: ["page"]`, `parent_id: "hash:<category>"`, and `match_mode: "exact_name"` (or `"keywords"` for fuzzy checks), then confirm candidates via `POST /api/v1/tools/get_entities` (note the `{"results": [{"entity": ...}], "schemas": {...}}` response envelope).
- **Large-category initial backfill:** Use `POST /api/v1/tools/get_category_pages` with `include_document: false` and `limit: 100` (or `POST /api/v1/tools/query_workspace_filter` with `include_document: false` and `limit: 100`), following `next_cursor` while `has_more` is `true` so full form fields, metadata, and hoisted schemas are fetched without document bodies or 1 MiB response truncation.
- **Incremental delta pull:** Call `POST /api/v1/tools/query_workspace_filter` filtered on `modified >= last_sync` with `sort: "modified_asc"`, `include_document: false`, and `limit: 100`, following `next_cursor` while `has_more` is `true` (restart without a cursor if a snapshot cursor becomes stale).
- **Cover/image attachment on new pages:** Stage remote cover art with `POST /api/v1/plans/{id}/uploads/from-url` and pair it with a dependent `set_page_image` action so new-page syncs remain safe-auto-executable.
- **Per-run schema check:** Call `POST /api/v1/tools/get_schema` once per sync run to catch select-cardinality or field changes before submitting write plans.
""".strip()


def connector_skill_markdown(base_url: str) -> str:
    """Return the canonical copyable Connector Builder skill for this deployment."""
    base_url = str(base_url or "").rstrip("/")
    return f"""---
name: lagniappe-connector
description: Build and maintain standalone, zero-AI deterministic external API connectors that sync external data into Lagniappe via /api/v1.
---

# Lagniappe External API Connector Builder

Target API base URL: `{base_url}`

Read the named bearer API key from `$LAGNIAPPE_API_KEY` at runtime (never print it, commit it, or pass it in URLs). Start with `GET {base_url}` to discover `contract_version`, `openapi_url`, `actor_url`, `tools_url`, and `plans_url`, and verify `capabilities.execute_plan` via `actor_url` (`GET {base_url}/me`).

{EXTERNAL_CONNECTOR_GUIDELINES}
"""


__all__ = [
    "EXTERNAL_CONNECTOR_GUIDELINES",
    "connector_skill_markdown",
]
