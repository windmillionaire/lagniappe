---
title: Permissions
category: permissions_and_users
keywords:
  - permissions
  - roles
  - owner
  - administrator
  - editor
  - viewer
  - demo guest
  - grants
  - hierarchy
  - models
  - forms
  - users
  - access control
  - view edit create delete assign publish
related:
  - restrictions
  - user_groups
  - site_administrators
  - public_permissions
---
Permissions determine which categories, projects, pages, tasks, forms, and users each person can view, assign, edit, delete, publish, or create through User Group memberships.

Lagniappe enforces all permissions on the server before rendering pages or returning search, filter, export, or AI results. Regular managed users have **no per-user individual resource grants** — their workspace permissions come exclusively from their **User Group** memberships (strongest grant wins) plus automatic **Edit** access on their own personal **My Page**. See [Permissions](/manual/permissions) for interactive walkthroughs.

## Permission hierarchy (higher levels include all lower levels)

Every permission level sits on one strict ladder where each level automatically implies every level below it on that resource:

- **`None` < `View` < `Assign` < `Edit` < `Delete` < `Publish` < `Create`**
- **Important implications to watch**:
  - **Edit** includes **Assign** and **View** (and editing a Category allows creating new Pages inside it; editing a Project allows managing its Model Tasks).
  - **Delete** includes **Edit**, **Assign**, and **View**.
  - **Publish** includes **Delete**, **Edit**, **Assign**, and **View** — even though **Publish** appears before **Delete** in Category/Project button rows, granting **Publish** also permits **Delete** and **Edit** on that resource.
  - **Create** includes **Publish**, **Delete**, **Edit**, **Assign**, and **View** (global **Models: Create** is required to create new Categories or Projects).
- **Permissions-management level (`PERMISSIONS`)**: Cannot be granted in any User Group — only **Administrators and the Owner** can edit Page/Form restrictions, manage User Groups, run Admin CSV/TSV imports, or open other users' **User settings**.

## Global vs. specific sections on a User Group

- **Global (`General`) sections**:
  - **Models** *(all categories, projects, pages, and tasks)*: `None` (default), `View`, `Edit`, `Delete`, `Create`.
  - **Forms** *(all form templates)*: `None`, `View` *(default)*, `Edit`, `Delete`, `Create`. *(No per-form grant list exists; narrow individual forms with [Page and Form Restrictions](/help/restrictions).)*
  - **Users** *(ordinary user accounts)*: `None` (default), `View`, `Assign`, `Delete`, `Create` *(no `Edit` level; never grants User Groups management or access to another user's User Settings)*.
- **Specific sections**:
  - **User Groups** *(controls viewing, messaging, and assigning tasks to members of those groups — NOT editing group permissions)*: `View`, `Edit`, `Assign`.
  - **Categories** and **Projects**: `View`, `Edit`, `Publish`, `Delete`, `Create`.
  - **Pages**: `View`, `Edit`, `Publish`.
- **Combining global and specific sections**: Within one group, setting global **Models** to **Create** hides the specific **Categories**, **Projects**, and **Pages** sections (since `Create` already grants full access everywhere); lower general levels (`None`, `View`, `Edit`, `Delete`) keep those specific sections visible so you can combine broad `Models: View` with higher specific grants (such as `Edit` on one Category) inside a single group. Similarly, setting global **Users** to **Delete** or **Create** hides **User Groups**, while lower **Users** levels allow pairing with specific **User Groups** entries. Specific grants also apply cleanly even when general access is `None`.
- **Task and File inheritance**: Tasks inherit `View`/`Publish` from their parent page's `View`/`Publish`, and `Edit`/`Delete` from their parent page's `Edit` (an assigned user without Page `Edit` receives `View` + `Edit` without `Delete`). Files inherit permissions from their owning Page or Task.

## Roles at a glance

- **Owner**: Full workspace access plus exclusive control over the **Administrators** roster, secret-bearing **Configuration**, delegated **Installation Access**, and editing or deleting Administrator accounts.
- **Administrators**: Full access to ordinary workspace content, ordinary users, User Groups, imports, backups, analytics, and Site Settings. Cannot edit or delete the Owner, other Administrators, or their **own** identity/role fields (`Name`, `Email`, `Groups`, `AI Access`, `User Page`), and cannot open Owner-only configuration/handoff controls.
- **Managed users**: Combine all their User Group grants (strongest wins), narrowed afterward by any active [Page and Form Restrictions](/help/restrictions).
- **Signed-in Public users**: Follow the limited site-wide [Public Permissions](/help/public_permissions) policy (distinct from anonymous visitors reading a published page or file).
- **Demo Guest** *(when enabled)*: Strictly read-only across every route and mutation.
