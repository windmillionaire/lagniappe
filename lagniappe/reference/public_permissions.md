---
title: Public Permissions
category: permissions_and_users
keywords:
  - public permissions
  - public users
  - public users allowed
  - public signup
  - adopt public user
  - convert public user
  - limited access
  - guest account
  - show public users
  - user index
related:
  - permissions
  - user_groups
  - document_settings
  - create_user
---
Public Permissions enable or disable self-service public sign-ins (`Public Users Allowed`) and define the limited categories, projects, pages, and forms accessible to signed-in public accounts — distinct from anonymous visitors reading a published page or file.

Only **Administrators and the Owner** can manage Public Permissions. Open **Navigation menu → Users → User Groups** and choose **Public** (the `Public` policy cannot be deleted). See [Permissions](/manual/permissions#public-access).

## Enabling public sign-in and setting the Public policy

1. Open **Navigation menu → Users → User Groups → Public** (also reachable via `?group=public` or the **Public Permissions** link under **Admin → Site Settings → Public Pages**) and toggle **Public Users Allowed** to **On** or **Off** (the Public card shows a live **Enabled** / **Off** status badge). When **Off**, unrecognized emails cannot self-register, all permission sections below are hidden, and **Show public users** is hidden on **User Index**.
2. When **On**, configure what all signed-in public accounts share, then click **Update Public Permissions**:
    - **Global sections**: **Models** (`None` or `View`) and **Forms** (`None` or `View`, defaulting to `View`).
    - **Specific sections**: **Categories**, **Projects**, and **Pages** — supporting **`View`** or **`Edit`** only (never `Publish`, `Delete`, or `Create`, and no `Users` or `User Groups` sections). You can combine broad **Models: View** with specific **Edit** overrides on individual categories, projects, or pages.
3. On **Navigation menu → Users**, toggle **Show public users** / **Show regular users** to inspect public accounts separately (`Public User Index`).

## Promoting (adopting) a Public user to a managed account

There is no one-click Convert button on a public user's page. To promote a public user into a managed account:

1. As an **Administrator or Owner**, switch **Navigation menu → Users** back to **Show regular users** (the **New User** button is hidden while viewing Public users).
2. Click **New User** (`+`) and submit that person's **exact email address** along with their display name, ordinary **User Group(s)**, **AI Access** tier, and optional page.
3. Lagniappe adopts the account in place so their ordinary User Group permissions replace the Public policy. (Non-administrators with `Users: Create` cannot adopt public accounts.)

## Features blocked for signed-in Public accounts

Even when granted **Edit** on a category, project, or page, signed-in public accounts cannot:

- Send or receive **Messages**, use **`@` mentions**, or receive managed notification digests (Settings shows only **Allow ... to email me**, unchecked by default).
- Use any **AI features** (on-site Plans & Reports, Automations, automatic plan execution, AI email, External agent API keys, or Remote MCP OAuth).
- **Upload, edit, move, delete, or publish files** (page files, task attachments, cover photos, and document image uploads are blocked, and **Files** / cover photo are hidden on their own **My Page**).
- Link tasks to **Projects** or **Model Tasks**, appear in workspace Search or regular **User Index**, or be promoted directly to Administrator.

Publishing a page or file via [Publishing Pages and Files](/help/document_settings) is completely separate — it shares only that document or file anonymously without altering signed-in Public Permissions.
