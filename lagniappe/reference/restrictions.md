---
title: Page and Form Restrictions
category: permissions_and_users
keywords:
  - restrictions
  - restrict access
  - access restrictions
  - administrators only
  - save restrictions
  - private page
  - hidden
  - deleted group
  - publishing
  - group restriction
related:
  - permissions
  - user_groups
  - tasks
  - page_info
  - document_settings
---
Restrictions narrow who can open sensitive Pages or Forms (and their Tasks and Files) on top of ordinary User Group permission grants.

Think of normal [Permissions](/help/permissions) as opening doors to categories and workspaces, while Restrictions add a lock on individual Pages or Forms that require a smaller audience. **Only Pages, Forms, Tasks, and Files support restrictions** — Categories and Projects do not have access restrictions. See [Permissions](/manual/permissions#permission-layers).

## How restrictions combine and inherit

- **Permissions first**: Ordinary users still need normal **View** or **Edit** permission on the record, *plus* they must satisfy **every** active restriction source. Application **Administrators** and the **Owner** bypass content restrictions.
- **Administrators only**: Checking **Administrators only** clears listed group chips (and adding a group unchecks **Administrators only**), hiding the record from every ordinary user.
- **Server-enforced everywhere**: Restrictions are enforced across direct URLs, workspace Search (pre-pagination), Category/Project Filters, CSV and document exports, and on-site or external AI tools. Assigning a task to a user who fails its restrictions is rejected by the server.

### OR within one list, AND across sources

Within a single restriction list (such as a page's allowed groups), belonging to *any* listed group passes that list. Across multiple sources, an ordinary user must pass **all** active sources:

| Record | Required restriction sources |
| --- | --- |
| **Page** | `page` restrictions **AND** `page form` restrictions |
| **Task** | Inherits up to **3 independent sources**: `page` **AND** `page form` **AND** `task form` |
| **File** | Inherits the full effective restriction rules of its owning **Task** or **Page** |

## Viewing and editing restrictions

- **Read-only access summaries**: A privacy-safe summary card appears on **Page Info** (**Who has access**), **File Info** (**Inherited access**), and—for non-administrators viewing a restricted form—the Form Builder's **Form settings** (**Access restrictions**). Administrators see all restricting groups; non-administrators see only restricting groups they belong to (or a generic **Restricted access** badge).
- **Who can edit**: **Only Administrators and the Owner** can edit restrictions (regular editors and creators cannot). On another Administrator's user page, only the **Owner** can edit restrictions.

### Where to edit restrictions

- **On a regular Page**: Open the page's **Info** tab → **Restrictions** button (**Page Restrictions** → **Restrict Access**), select groups or **Administrators only**, and click **Save Restrictions**.
- **On another user's Page**: Open their **Info** tab → **User settings**, update **Restrict Access**, and click **Update User Settings**. (On your own personal **My Page**, **Settings** replaces **Restrictions**.)
- **On a Form**: Open the [Form Builder](/help/form_builder), view the **Form settings** panel in the right-hand **Settings** column, edit **Access Restrictions**, and click **Save Restrictions** (saves immediately, independent of the builder draft `Save` button).
- The editor separates page and form sources and hides unrestricted ones; clearing a page's restriction restores normal access subject to any form restriction still active.

## Interaction with Publishing and deleted User Groups

> [!WARNING]
> **Publishing conflict**: Restricted pages and files on restricted pages/tasks **cannot be made public**. Conversely, adding restrictions directly to a public page (or a page with public files), attaching a restricted Form to a public page, or adding restrictions to a **Form** already used by a public page or file is blocked until those items are made private first.

- **Deleted User Groups**: Deleting a User Group removes it from Pages and Forms and fails closed by converting any record restricted **solely** to that deleted group into **Administrators only** (Administrators can also clean up any legacy dead group references via **Admin → Site Settings → Maintenance → Workspace Health**).
