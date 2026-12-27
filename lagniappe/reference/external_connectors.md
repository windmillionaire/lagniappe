---
title: External API Connectors
category: ai_and_automation
keywords:
  - external connectors
  - api connectors
  - external api
  - scheduled sync
  - sync script
  - connector skill
  - external_connector
  - named api key
  - safe auto execute
  - failure alerts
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
Sync data from outside apps, exports, or personal scripts — such as health trackers, finances, calendars, or home sensors — into Lagniappe automatically on a schedule, without spending AI tokens on every run.

External API connectors require `EXTERNAL_AI_ENABLED` on the installation (built-in site AI does not need to be turned on) and an active managed (non-public) account (demo guests are read-only). When enabled for your account, your **Connector skill URL (requires your API key)** — and, when Remote MCP is configured, your **Connection name** and **MCP server** URL — appear automatically below this article.

## How connectors work

Instead of asking an AI assistant to import your data every day, you use an assistant **once** to help build a small, repeatable script that syncs directly to Lagniappe:

1. **Set up your workspace and script with an assistant:** Connect a coding assistant via [External AI Connections](/help/external_ai) (Remote MCP is easiest) and ask it to build a Lagniappe connector for your data source using Lagniappe's `external_connector` guidelines (or point an HTTP client at your **Connector skill URL** below). The assistant checks what you already have, proposes any new Categories, Forms, Pages, or recurring Tasks for your approval in the browser, and writes a lightweight sync script you run on your own machine or schedule.
2. **Test safely with browser review first:** Create a dedicated **Review only** API key for the new connector and run a test sync. The script submits a normal draft proposal to **Plans & Reports** so you can inspect the exact records before anything runs automatically.
3. **Turn on quiet scheduled syncing:** Once the test run looks right, check **Allow safe automatic execution** on that key in **Account Settings** and put the script on your own schedule (cron, systemd timer, launchd, or CI). Ongoing runs talk straight to Lagniappe with zero AI usage and stay silent whenever nothing changed or a sync succeeds cleanly.

## Creating and managing API keys

- Open **Navigation menu → Account Settings → External agent API** to create up to **10 named active API keys** (for example, `Health Sync` or `Bank Import`). The full key is shown once — save it in your script's environment or secret store and keep it out of shared files or chats.
- Choose an expiration (**30 days**, **90 days**, **1 year**, or **No expiry**) and give each connector its own key so you can see when it was last used and disconnect one script without breaking the others.
- **Per-key automatic execution:** New keys start as **Review only**. When your site enables **Allow automatic plan execution**, you can enable **Allow safe automatic execution** individually on any named key (shown with a **Safe auto-execute** badge). This setting is independent of your general **on-site and Remote MCP** auto-execute default.
- Use **Rename**, the **Allow safe automatic execution** checkbox, or **Revoke** on any active key at any time without having to rotate secrets on other keys.
- **Safety guardrails still apply:** Even on a **Safe auto-execute** key, Lagniappe always pauses a sync for browser review if it edits a Form's fields, deletes records, removes or replaces a Page Image, updates a published public HTML artifact, flags issues, or explicitly requests review.

## What connectors can sync

- **Daily logs and measurements:** Recurring [Task History](/help/task_history) records daily entries (such as sleep, weight, workouts, or readings). Because completed task history entries cannot be edited retroactively, connectors typically wait 1–2 days before logging recent dates so late updates settle first.
- **Records that change over time:** Pages in a Category can be created and updated in place as fields change.
- **To-dos and action items:** Tasks on a Page or Project can be created, updated, completed, or reopened.
- **Summaries and dashboards:** Page Documents and [Interactive HTML Artifacts](/help/html_artifacts) can be refreshed on a schedule.

## Quiet syncing, failure alerts, and Plans & Reports

- **Quiet when everything works:** Connectors that opt into failure-only alerts run silently on clean syncs — no routine in-app notifications or notification emails.
- **Immediate alerts when attention is needed:** Lagniappe notifies you right away if a sync pauses for browser review, fails during execution, or hits a validation mismatch (for example, after you rename or edit a Form field, capped at one alert per day per key).
- **Clean history in Plans & Reports:** Plans submitted with a named key show that key's name as a badge. Lagniappe automatically keeps the **20 most recent** clean quiet runs per key (failed runs and plans waiting for review are never auto-deleted), and routine succeeded connector runs stay hidden behind the **Show connector runs** toggle in the **Executed** tab so they don't crowd out your interactive plans.

See [External AI Connections](/help/external_ai) for API rate limits and plan caps, or [External AI & MCP](/manual/mcp#rest) for client setup.
