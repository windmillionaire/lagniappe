---
title: User Settings
category: permissions_and_users
keywords:
  - user settings
  - account settings
  - update user settings
  - email preferences
  - notification digest
  - timezone
  - dark mode
  - ai access
  - ai tier
  - none ask create
  - automatic plan execution
  - auto execute
  - external agent api
  - api key
  - manage ai connections
  - user groups
  - remove user from page
  - reassign page
related:
  - account_security
  - user_groups
  - permissions
  - messages_notifications
  - external_ai
  - external_connectors
---
Manage personal notification preferences, automatic AI execution, API connections, User Groups, AI access tiers, and user-page links in User Settings.

Reach your own settings from **Navigation menu → Account Settings** (which opens **My Page → Info → Settings**; unavailable to read-only demo guests). **Administrators and the Owner** can also inspect another user's **Info → User settings** panel (non-admins with `Users` grants cannot). Save form changes with **Update User Settings**.

## Personal preferences (visible only on your own Settings)

Administrators cannot view or modify another user's personal preferences below:

- **Email Notifications** *(managed accounts)*: Choose **No email**, **Email after five minutes**, or **Daily digest at 8:00 AM local time** (**default**), and optionally filter what gets emailed under **Include in notification emails** (**Messages & @mentions**, **Task assignments & completions**, and — when built-in AI or External API is enabled — **AI & Automations**, labeled **Plans & Connectors** in external-only mode, all checked by default). Signed-in public accounts instead see **Allow ... to email me** (unchecked by default). See [Messages and Notifications](/help/messages_notifications).
- **Automatic plan execution** *(shown when built-in AI or External API is enabled and site-wide **Allow automatic plan execution** is turned on in Admin → Site Settings)*: Toggle **Run safe AI plans automatically by default (on-site and Remote MCP)** (or **Run safe plans automatically by default (Remote MCP)** in external-only mode). Named REST API keys configure automatic execution individually inside **External agent API**. Even when enabled, plans still pause for browser review if they make form schema changes, delete records, remove or replace an existing Page Image, update a published public HTML artifact, contain review items or flagged issues, or request explicit review (inbound AI email always requires review).
- **AI Email** *(managed accounts with **Ask** or **Create** AI access when AI Email is enabled)*: Displays your site's copyable **`ai@`** receiving address alongside **`ai+note@`** and **`ai+SLUG@`** shortcuts — see [AI Email](/help/ai_email).
- **Administrator & Owner inbound controls** *(Administrators' and Owner's own Settings)*: Under **Allow managed users to**, separately toggle **Send messages and mention me** and **Assign tasks to me** (both default to **off**; neither reduces workspace access).
- **External agent API & Manage AI connections** *(managed accounts, when External AI is enabled)*: Create, rename, toggle per-key automatic execution on, or revoke up to **10 named personal API keys** (`lgn_`, expiry options of **30 days**, **90 days**, **1 year**, or **No expiry**) for scripts and [External API Connectors](/help/external_connectors), and open **Manage AI connections** (when Remote MCP is configured) to review or revoke external OAuth clients regardless of your on-site AI tier.
- **Timezone and Dark Mode (automatic)**: There are no manual timezone or theme pickers here — Lagniappe automatically detects your browser's IANA timezone (fallback `UTC`) and follows your OS/browser light or dark color scheme (`prefers-color-scheme`).

## Account overview and administration

- **Role, groups, and Effective permissions**: User settings displays a **Role** badge (**Owner**, **Administrator**, **Managed User**, or **Public**), **User Group(s)** (read-only for non-managers), and a collapsible **Effective permissions** summary showing combined general grants (`Models`, `Forms`, `Users`, `AI`) and specific entity overrides.
- **Managing ordinary users**: Administrators and the Owner can edit an ordinary user's **Name**, **Email**, **User Group(s)**, **AI Access** (**None**, **Ask**, or **Create** — hidden when site AI is off), **Restrict Access** (page restrictions), and **User Page** link.

### What `User Page` actions do

- **Remove user from page**: Does **not** delete the user — detaches them from this page (converting it into a regular workspace page, or moving it to **Uncategorized Pages** if uncategorized), automatically creates a **fresh blank personal page** for them, and recalculates permissions.
- **Reassign Page**: Links the user to another non-user workspace page (creatable inline when you hold **Models: Create**), converts their previous page into an ordinary workspace page, and recalculates permissions.

### Restrictions on account edits

- Your own **Email** is always read-only, and editing another user's **Email** updates only the Lagniappe record (not Google Identity Platform credentials) while invalidating their active session.
- Additional Administrators **cannot** edit their **own** `Name`, `Email`, `User Group(s)`, `AI Access`, or `User Page`, nor edit any other Administrator or the Owner — only the **Owner** manages Administrator accounts (and the configured Owner's email cannot be changed in-app).
- Deleting a user lives under **Page actions → Delete** on the user's page, not inside Settings — see [Creating Users](/help/create_user) and [Account Security](/help/account_security).
