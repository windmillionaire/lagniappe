---
title: Site Settings
category: site_administration
keywords:
  - site settings
  - admin
  - installation settings
  - owner controls
  - administrator panel
related:
  - site_maintenance
  - site_administrators
  - site_ai_models
  - site_deployment
  - site_public_pages
  - site_image
  - site_service_providers
  - site_configuration
  - site_installation_access
  - import_data
  - backups_archives
  - analytics
---
Open **Navigation menu → Admin** to manage live site settings, run spreadsheet data imports, inspect data protection and backup commands, and jump to external cloud dashboards.

**Admin** is available to application **Administrators** and the **Owner**, organized into three tabs — **Site Settings**, **Import Data**, and **Backups & Archives** — alongside **Navigation menu → Analytics** (shown in Navigation only when Site Activity or AI Observability is enabled). See [Data & Backups](/manual/data) and [Personalization](/manual/personalization#site-changes).

## All 8 Site Settings sections and when changes apply

Site Settings organizes controls into collapsible accordion sections (one open at a time, defaulting to **Maintenance**).

### Apply immediately to the running app

| Section | What it controls |
| --- | --- |
| **Maintenance** | **Apply Updates**, **Refresh Cache**, **Workspace Health** (`Run health check`), **Email & SMTP** (`Send test email to me`), **Open Backups & Archives**, and (Owner only) **Configuration** ([Maintenance](/help/site_maintenance)). |
| **Administrators** | View the roster read-only (with clickable User Page links) as any Administrator, or add/remove additional Administrators as the **Owner** ([Administrators](/help/site_administrators)). |
| **Public Pages** | Public homepage (`/public/`), optional Atom feed (`/public/feed.xml`), intro, links, search-engine indexing, and the live **Published Pages & Files** inventory with one-click unpublishing ([Public Pages and Search Discovery](/help/site_public_pages)). |
| **Installation Access** *(Owner only, delegated sites)* | Handoff status, identity summary, and mailbox warnings ([Installation Access and Handoff](/help/site_installation_access)). |
| **AI Models** *(or **External API & Plan Execution** when only `EXTERNAL_AI_ENABLED` is on)* | Primary, Utility, and Image models (when built-in AI is enabled), read-only `global` endpoint, **External API & MCP** / **AI Email** status badges and shortcuts, and the site-wide **Allow automatic plan execution** toggle ([AI Models](/help/site_ai_models)). |
| **Service Providers** | External cloud and service console shortcuts ([Service Providers](/help/site_service_providers)). |

### Save preferences first, then apply via CLI update + deploy

| Section | What it controls |
| --- | --- |
| **Deployment** | App Engine instance class (`F2`/`F4`) and automatic scaling Min/Max ([Deployment](/help/site_deployment)). |
| **Site Image** | Favicon, PWA icons, and iOS splash screens ([Site Image](/help/site_image)). |

Run `./setup.sh update` (Windows: `.\setup.cmd update`) and accept deployment to apply Deployment and Site Image changes — `./setup.sh update` also syncs live Datastore-saved **AI Models** and **Public Pages** settings back into `lagniappe_settings.yaml`.

## Settings managed outside Site Settings

- **Public Users Allowed**: Managed in **Navigation menu → Users → User Groups → Public** ([Public Permissions](/help/public_permissions)), not in Site Settings.
- **Deployment / CLI-only flags**: `AI_ENABLED`, `EXTERNAL_AI_ENABLED`, `AI_OBSERVABILITY`, `ANALYTICS`, `PUBLIC_MANUAL`, `CAPTURE_ERRORS` (Sentry), `APP_NAME`, custom domain, auth email, AI email, OAuth, MCP, Redis TLS, and Secret Manager migration are configured via `./setup.sh` (`.\setup.cmd`) subcommands or `lagniappe_settings.yaml` + deploy. Every setup command also supports `--agent`, so a desktop AI assistant can guide updates, custom domains, and email configuration using the one-time local browser vault without pasting credentials into chat.

## Owner-only boundaries and post-upgrade routine

- Only the configured primary **Owner** can add/remove Administrators, open **Installation Access**, or open/download secret-bearing **Configuration** (any Administrator can still view the Administrators roster read-only and `/reference/environment-variables` redacted settings). General administrator Help articles are readable by any signed-in user through Search without exposing secrets or granting Admin access.
- **After every upgrade**: Visit **Site Settings → Maintenance** — if **Site updates are ready**, run **Apply Updates** first (**Refresh Cache** stays disabled until updates complete). Before machine moves or major changes, download recovery settings from [Configuration and Recovery Settings](/help/site_configuration) and create a manual backup via [Backups and Archives](/help/backups_archives).
