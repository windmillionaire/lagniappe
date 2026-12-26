---
title: External API Connectors
category: ai_and_automation
keywords:
  - external connectors
  - api connectors
  - external api
  - deterministic sync
  - connector skill
  - external_connector
  - named api key
  - safe auto execute
  - notify on failure
  - schema drift
  - task history
  - automated sync
related:
  - external_ai
  - user_settings
  - ai_tools
  - task_history
  - html_artifacts
---
Build standalone, zero-AI deterministic scripts that sync external data (health logs, finances, calendars, tools, or scheduled exports) into Lagniappe through the versioned REST API (`/api/v1`).

Both `AI_ENABLED` and `EXTERNAL_AI_ENABLED` must be enabled on the installation, and you must sign in with an active managed (non-public) account (demo guests are read-only). When enabled for your account, your **Connector skill URL (requires your API key)** — and, when Remote MCP is configured, your **Connection name** and **MCP server** URL — appear automatically below this article.

## Two-phase connector workflow

External API connectors separate AI-assisted workspace setup from daily deterministic syncing so ongoing runs use zero AI tokens:

1. **AI-assisted setup (run once over Remote MCP or REST):** Tell your coding assistant to load Lagniappe's connector runbook with `get_guidelines(task="external_connector")` (or fetch `/api/v1/connector-skill.md`). The assistant inspects your existing Categories, Forms, Pages, and recurring Tasks, proposes any missing workspace structure for your approval in the browser, pins live `hash:` entity IDs and Form `field_id`s, and writes a lightweight local script backed by a local state database.
2. **Dry-run with browser review:** Run the new script once with a `review_only` API key (or `require_review: true`) so you can inspect a real proposal in **Plans & Reports** before enabling unattended execution.
3. **Zero-AI runtime sync:** Schedule the script locally (cron, systemd timer, launchd, or CI). When nothing changed in the source data, the script exits without making any HTTP request. When new or changed rows exist, it reads `contract_version` dynamically from `GET /api/v1` and submits deterministic plans (`POST /api/v1/plans` → `POST /api/v1/plans/{id}/submit`) with `execute: true`, `notify: "on_failure"`, and a deterministic `operation_id`.

## Named API keys and per-key execution policy

- Open **Navigation menu → Account Settings → External agent API** to create up to **10 named active API keys** (`lgn_` prefix, shown once, Bearer authentication only).
- Give each connector its own named key (for example, `Health sync` or `Bank import`), choose an expiration (**30 days**, **90 days**, **1 year**, or **No expiry**), and set its execution policy independently:
    - **Require browser review (`review_only`)**: Default for new keys. Submitted proposals wait in **Plans & Reports** for manual approval.
    - **Auto-execute safe plans (`safe_auto_execute`)**: Available when the site enables **Allow automatic plan execution**. Applies only to that key, independently of your general **on-site and Remote MCP** auto-execute default.
- Rename keys, flip a key between **Require browser review** and **Auto-execute safe plans**, or revoke an individual key at any time without rotating secrets or disrupting other connectors.
- Even on a `safe_auto_execute` key, Lagniappe always pauses proposals for browser review if they change a Form schema, delete records, remove or replace a Page Image, update a published public HTML artifact, flag issues, or set `require_review: true`.

## Choosing Lagniappe primitives and `TaskHistory` immutability

- **Time-series and daily logs → Recurring Task `TaskHistory`:** Target one recurring Task with `create_task` (`task`, `page`, `completed: true`, `completed_on: "YYYY-MM-DD"`, and `submission`). Because `TaskHistory` entries are immutable and submitting an earlier date appends a new entry rather than overwriting an existing row, apply a client-side finalization lag (typically 24–48 hours), never re-submit an already-logged date, and bootstrap a fresh local state database with `get_task_history` before backfilling.
- **Mutable records → Pages in a Category:** Use `create_page` and idempotent `update_page` (`changes.submission` updates only the specified Form field IDs while preserving omitted fields).
- **Action items → Tasks:** Use `create_task`, `update_task`, `complete_task`, and `reopen_task`, reconciling state with `get_page_tasks` when needed.
- **Summaries and dashboards → Page Documents or HTML Artifacts:** Push deterministic Markdown with `replace_page_document` or standalone HTML with `create_artifact` / `update_artifact` (which also support `execute: true` and `notify: "on_failure"`).

## Quiet execution, failure alerts, and report history

- **Quiet on success:** Submitting with `execute: true` and `notify: "on_failure"` suppresses routine publication notifications, completion alerts, and notification emails when a sync completes cleanly.
- **Loud on problems:** Lagniappe sends an immediate in-app notification if a quiet connector run pauses for browser review, fails during execution, or fails HTTP `422` validation (such as Form schema drift — deduped to at most one alert per day per key; scripts should call `DELETE /api/v1/plans/{id}` on `422` so stale drafts do not accumulate).
- **Automatic cleanup and Executed-tab toggle:** Plans created by named keys display their key name in **Plans & Reports**. Clean succeeded quiet connector runs are automatically pruned past the latest **20 per key** (failed and paused plans are never pruned), and routine succeeded quiet connector runs stay hidden behind the **Show connector runs** toggle in the **Executed** tab so they do not crowd out interactive plans.

See [External AI Connections](/help/external_ai) for API rate limits and plan caps, or [External AI & MCP](/manual/mcp#rest) for step-by-step client setup.
