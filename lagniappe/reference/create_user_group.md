---
title: Creating User Groups
category: permissions_and_users
keywords:
  - create user group
  - new group
  - new user group
  - role permissions
  - group grants
  - team access
related:
  - user_groups
  - permissions
  - user_settings
  - restrictions
---
A user group packages a reusable set of workspace permissions under one role name — ideal for teams like Editors, Staff, Clients, or Reviewers.

Only **Administrators and the Owner** can create and configure User Groups. Because every member automatically inherits edits to a group, designing clean roles makes onboarding and offboarding teammates much simpler than trying to track access ad hoc. See [Permissions](/manual/permissions) for visual examples.

## Steps to create and configure a new group

1. Open **Navigation menu → Users → User Groups** and click **New Group** (`+`) to open **New User Group**.
2. Enter a clear **Group Name** and click **Create User Group**. The exact lowercase name `public` is reserved and cannot be used.
3. In the group's **Permissions** screen that opens immediately, configure the **3 global sections** (**Models**, **Forms**, **Users**) and/or the **4 specific sections** (**User Groups**, **Categories**, **Projects**, **Pages**), then click **Update User Group**.
   - New groups start with **Forms: View** selected and **Models** and **Users** set to **None**.
   - Selecting any broad **Models** level above **None** hides the specific **Categories**, **Projects**, and **Pages** sections within that group (if someone needs broad View plus Edit on one Category, combine two separate groups — see [Permissions](/help/permissions)).
4. Assign teammates to the group when [Creating Users](/help/create_user) or anytime under their [User Settings](/help/user_settings).

## Design tips

- **Names never confer privilege**: Naming a group `"Administrators"` or `"Owners"` grants no special status — the Owner manages true Administrator status under [Administrators](/help/site_administrators).
- **Start targeted**: Prefer specific Category, Project, or Page grants over broad **Models** grants for focused roles, and remember that **Publish** implies **Delete** and **Edit** on the same resource.
- For renaming, auditing members, and deleting existing groups (including the restriction-orphan caveat), see [User Groups](/help/user_groups).
