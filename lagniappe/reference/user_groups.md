---
title: User Groups
category: permissions_and_users
keywords:
  - user groups
  - groups
  - role
  - group permissions
  - team permissions
  - new group
  - delete group
  - rename group
  - audit members
  - public group
related:
  - create_user_group
  - permissions
  - user_settings
  - restrictions
  - public_permissions
---
User Groups let Administrators and the Owner maintain shared permission roles across teams so updating one group immediately updates every member.

Only **Administrators and the Owner** see **Navigation menu → Users → User Groups**. See [Creating User Groups](/help/create_user_group) for initial setup and [Permissions](/manual/permissions) for interactive access examples.

## Managing groups, renaming, and live updates

- **Controls**: Click **New Group** (`+`) to create a role, pick **Public** to manage the signed-in [Public Permissions](/help/public_permissions) policy, or open any existing group to rename **Group Name** (empty names and exact lowercase `public` are rejected) and update its permissions (**Update User Group**).
- **Immediate propagation**: Saving a group's permissions immediately recalculates effective permissions for every member and invalidates their cached browser pages.
- **How multiple groups combine**: Regular managed users receive workspace permissions **solely from their User Group memberships** (strongest grant across all groups wins) plus automatic **Edit** on their own **My Page**. Removing a grant from one group leaves any equivalent grant from another group intact, while [Page and Form Restrictions](/help/restrictions) narrow access separately.
- **Names are just labels**: Naming a group `"Administrators"` or `"Owners"` grants no elevated privileges — the Owner manages true Administrator status under [Administrators](/help/site_administrators).

## Auditing group membership

- The group editor itself does **not** list individual members.
- To see everyone in a group, open **Navigation menu → Users** (**User Index**) and filter the **Groups** column (clicking any group badge in **User Index** jumps directly to that group's permissions).
- To audit one person's full access, open their **User settings** to see their **User Group(s)**, inspect each group here, and check any [Page and Form Restrictions](/help/restrictions) on sensitive pages or forms.

## Deleting a User Group

- Open any non-Public group and click the header trash (**Delete**) button (`Public` cannot be deleted), then confirm **Delete ... Group**.
- **Effect on members**: Removes the group from all members, recalculates their permissions from remaining groups (leaving users with no remaining groups able to access only their own **My Page**), and invalidates their browser caches.
- **Important caveat for Restrictions**: Deleting a User Group does **not** strip its reference from existing Page or Form restrictions. Any page or form restricted **only** to that deleted group will lock out all non-administrators until an Administrator edits and re-saves that record's restrictions.
