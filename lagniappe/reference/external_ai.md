---
title: External AI Connections
category: ai_and_automation
keywords:
  - external ai
  - mcp
  - rest api
  - client skill
  - claude
  - claude code
  - chatgpt
  - oauth
  - api key
  - revoke
  - manage ai connections
  - external agent api
  - automatic plan execution
  - page image
  - artifact
  - answer question
related:
  - external_connectors
  - ai_tools
  - html_artifacts
  - permissions
  - user_settings
  - account_security
---
Connect compatible external AI assistants via Remote MCP or the REST API to search your workspace, answer questions, draft artifacts, and prepare reviewable plans within your permissions.

Both `AI_ENABLED` and `EXTERNAL_AI_ENABLED` must be enabled on the installation, and you must sign in with an active managed (non-public) account (demo guests are read-only). When enabled for your account, your **Skill URL (requires your API key)** — and, when Remote MCP is configured, your **Connection name** and **MCP server** URL — appear automatically below this article. For step-by-step setup guides for Claude, Claude Code, ChatGPT, Codex, Antigravity, and Pi, see [External AI & MCP](/manual/mcp).

## Connecting via Remote MCP or the REST API

### Remote MCP (OAuth 2.0 + PKCE)

- Add this site's MCP server URL to your assistant and start sign-in from the assistant. Your browser redirects to Lagniappe's **AI connections** consent screen (`/oauth/authorize`), where you verify the displayed account email and choose **Allow** (or **Cancel**). No local package installation is required.
- Supports **6** separately revocable OAuth clients: **ChatGPT**, **Codex**, **Antigravity**, **Claude**, **Claude Code**, and **Pi**. Dynamic Client Registration (DCR) is **not** supported — use the REST API with a personal API key for other clients.
- Access tokens last **8 hours** and refresh tokens last **30 days**. Signing out of Lagniappe in the browser does **not** disconnect OAuth clients — review or disconnect anytime under **Navigation menu → Account Settings → Manage AI connections** (**Revoke ... access**).

### REST API (Named API keys)

- Open **Navigation menu → Account Settings → External agent API** to create up to **10 named active keys** (`lgn_` prefix, shown once, configurable expiry of **30 days**, **90 days**, **1 year**, or **No expiry**, up to **20 key changes per hour**, Bearer authentication only). You can rename keys, toggle per-key automatic execution, or revoke individual keys without rotating other integrations.
- Point HTTP-capable assistants to `/api/v1/client-skill.md` (requires your Bearer API key) or read `contract_version` from `GET /api/v1`. For standalone zero-AI sync scripts, see [External API Connectors](/help/external_connectors) and `/api/v1/connector-skill.md`. Store API keys in secret configuration, never in shared prompts or repository files.

## Read-only tools vs. Plans and automatic execution

- **Plan-free read-only queries**: Ordinary questions and lookups run directly without creating a saved Plan across **23 read-only tools** on Remote MCP (**24** on REST, including `get_entity`) — covering `search_entities`, `get_entities`, `get_file`, `get_document_images`, `get_page_details`, `get_page_tasks`, `get_task_history`, `get_my_tasks`, `get_notes`, `query_workspace_filter`, `list_saved_filters`, `run_saved_filter`, `get_schema`, `get_guidelines`, `preview_form_schema_update`, and `get_help` — plus `answer_question` and `get_actor`.
- **Plans, artifacts, and revisions**: Workspace changes (including Project documents, Note edits/deletes, and `reopen_task`), saved answers, page images, file uploads, and [Interactive HTML Artifacts](/help/html_artifacts) use Plan tools (`start_plan`, `get_plan`, `list_plans`, `delete_plan`, `submit_plan`, `create_artifact` and `update_artifact` — both supporting `require_review`, `execute`, and `operation_id`, `page_image`, `upload_files` / `prepare_file_uploads` + `finalize_file_uploads`, and `execute_plan`). Ready API-origin plans can be revised either through your assistant via `submit_plan` or directly in the Lagniappe browser UI via **Revise Plan** (when you hold **Create** AI access); use `revises_plan_id` for post-execution corrective plans.
- **Automatic execution and quiet connector runs**: When site-wide **Allow automatic plan execution** is enabled, your [User Settings](/help/user_settings) default governs on-site plans and Remote MCP, while each named REST API key has its own independent **Require browser review** / **Auto-execute safe plans** policy (automated scripts can also pass `notify: "on_failure"` with `execute: true` to stay silent on clean runs and alert only on pauses, failures, or `422` validation errors). Form schema updates, record deletions, removing or replacing an existing Page Image, updating a published public HTML artifact, review items, flagged issues, and plans marked `require_review: true` always pause for browser review.

## Permissions, rate limits, and plan caps

- **Independent of site AI tier**: External AI connections work regardless of your on-site **None / Ask / Create** tier because external clients use their own model provider, while your Lagniappe workspace permissions and restrictions remain strictly enforced (disabling External AI blocks existing keys and OAuth grants immediately).

### Limits and caps

| Category | Limit |
| --- | --- |
| **Rate limits** | **60 requests/minute**, **100 Plan starts/hour**, and **100 URL image fetches/hour** (**10/minute per target host**) |
| **Plan size** | **100 tool calls/plan**, **100 actions/plan**, **64 KiB** instructions, **1 MiB** JSON envelope |
| **Files & images** | **10 files/plan** (**30 MiB/file**, **50 MiB total**); **10 MiB** max for Page Images and inline document images |
| **Artifacts & migrations** | **750 KiB** serialized artifact/migration guard; **512 KiB** HTML artifact |

See [Create a Plan](/help/ai_tools) for browser review and execution.
