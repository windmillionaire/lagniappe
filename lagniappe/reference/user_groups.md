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

## Auditing group membership and restricted records

- **Group impact cards**: Opening any custom group displays a two-column summary directly in the editor:
  - **Members**: Shows the exact member count, up to **25** clickable links to member user pages, and an overflow count when a group has more than 25 members.
  - **Pages & Forms restricted to this group**: Shows the count and clickable links to every Page and Form currently restricted to the group.
- **Full directory & individual access**: You can also filter the **Groups** column in **Navigation menu → Users** (**User Index**), or open any person's **User settings** to inspect their **User Group(s)** and collapsible **Effective permissions** summary alongside any [Page and Form Restrictions](/help/restrictions).

## Deleting a User Group

- Open any non-Public group and click the header trash (**Delete**) button (`Public` cannot be deleted), then confirm **Delete ... Group**.
- **Effect on members and permissions**: Removes the group from all members, strips its reference from other User Groups' permission maps, recalculates affected members' permissions (leaving users with no remaining groups able to access only their own **My Page**), and invalidates their browser caches.
- **Fail-closed cleanup for Restrictions**: Deleting a User Group strips it from Pages and Forms; any Page or Form that was restricted **solely** to that deleted group automatically converts to **Administrators only** (failing closed rather than becoming unrestricted). Administrators can also run **Admin → Site Settings → Maintenance → Workspace Health** to detect and clean up any legacy dead group references.
