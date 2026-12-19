---
title: Maintenance
category: site_administration
keywords:
  - maintenance
  - apply updates
  - updates applied
  - refresh cache
  - rebuild search index
  - workspace health
  - health check
  - dead group references
  - email test
  - smtp test
  - site updates are current
  - cache refreshed
  - configuration
related:
  - site_settings
  - site_configuration
  - site_deployment
  - search
  - backups_archives
---
Apply required application data migrations, rebuild derived Redis search and filter indexes from stored records, run workspace health and email diagnostics, and (for the Owner) open recovery Configuration under **Admin → Site Settings → Maintenance**.

Maintenance displays an action row with **Refresh Cache**, **Apply Updates**, and — for the **Owner** only — **Configuration** ([Configuration and Recovery Settings](/help/site_configuration)), followed by **Workspace Health**, **Email & SMTP** diagnostics, and an **Open Backups & Archives** shortcut. Live status and detailed results appear directly inside each card. See [Data & Backups](/manual/data#maintenance).

## Applying site updates (`Apply Updates`)

Runs sequential data migrations required for the deployed Lagniappe version. The button transitions **Apply Updates** → **Applying Site Updates** → **Updates Applied** (or returns to **Apply Updates** on error).

### All 5 status states

| Status | Meaning & button availability |
| --- | --- |
| **Site updates are ready** (`pending`) | **Apply Updates** is enabled; **Refresh Cache** stays disabled until pending updates finish. |
| **Site updates are current** (`current`) | **Apply Updates** is disabled; **Refresh Cache** is enabled. |
| **Site updates are running** (`running`) | Another update holds the 10-minute migration lease; both buttons stay disabled until it finishes. |
| **Site updates need attention** (`failed`) | Later migrations stop (`Blocked by an earlier update`). Inspect collapsible per-release attempt histories (`changed`, `repaired`, `failed`), repair notes, and direct links to affected records, fix the underlying issue, and click **Apply Updates** to retry. |
| **Site update history needs repair** (`audit-error`) | Stored migration history does not match this build; **Apply Updates** and **Refresh Cache** stay disabled until repaired. |

## Refreshing cache (`Refresh Cache`)

- **When to run**: Use **Refresh Cache** after an upgrade, after Redis state loss, or **after running `./setup.sh restore BACKUP_ID`** (which clears Redis during restore) — not as routine daily upkeep. Attempting to refresh while updates are pending is blocked (`409`).
- **What it rebuilds**: Flushes Redis cache, recreates **both** the workspace search index and the structured filter index, republishes packaged Help entries, clears browser recent-search caches, and re-indexes all stored categories, projects, pages, tasks, files, forms, and users in **100-record batches** (automatically bisecting any failing batch so healthy records still index).
- **Status and errors**: Searches and filtered tables may temporarily return partial results while running. The button transitions **Refresh Cache** → **Refreshing Cache** → **Cache Refreshed** (or **Cache Refreshed — Review Errors** if any records failed, showing up to 100 skipped-record errors with links underneath **Cache refreshed with errors**). Packaged Help articles also refresh automatically whenever a new build changes them.

## Workspace Health and Email & SMTP diagnostics

### Workspace Health (`Run health check`)

Runs an on-demand diagnostic scan reporting four collapsible lists with direct links:

1. **Dead group references**: Pages, Forms, Users, or User Groups still referencing a deleted User Group — includes a one-click **Clean up dead group references** repair button (converting sole-group restrictions safely to **Administrators only** and rebuilding affected permissions).
2. **Invited users who have never signed in**: Managed accounts that have not yet completed first-time sign-in.
3. **Unused forms**: Forms not currently attached to any Category, Page, Model Task, or Task.
4. **Auto-paused automations**: Scheduled automations paused after repeated scheduled errors.

### Email & SMTP (`Send test email to me`)

Shows a redacted summary of outbound SMTP configuration and inbound AI Email status, and sends a live test email (`Test email from ...`) directly to your signed-in administrator email address to verify delivery.
