---
title: Administrators
category: site_administration
keywords:
  - administrators
  - owner
  - admin role
  - site administrators
  - revoke admin
  - handoff
related:
  - permissions
  - create_user
  - site_settings
  - site_configuration
  - site_installation_access
---
Administrators operate day-to-day workspace content, ordinary users, User Groups, data imports, backups, analytics, and site settings, while the primary Owner controls who holds Administrator status.

All Administrators can view the **Administrators** roster read-only under **Admin → Site Settings → Administrators** (showing **Primary Owner**, clickable links to each administrator's User Page, email, and sign-in status), while adding and removing Administrators is exclusive to the **Owner**. See [Security](/manual/security#owner) and [Installation](/manual/installation#delegated).

## Adding, removing, and role boundaries

- **Eligibility**: Only existing **managed (non-public)** accounts not already listed as an Administrator or Owner appear in **Managed user** (`Search managed users...` → **Add Administrator**). Adopt a signed-in public account as a managed user under **Users** first before promoting them.
- **Removing an Administrator**: Click **Remove Administrator** and confirm. Removing Administrator status returns the person to ordinary managed permissions while keeping their account, personal page, content, and User Group memberships intact — use the footer link **Open Users to create or permanently delete an account** when an account should be deleted completely.
- **Owner immutability and Admin boundaries**:
  - The primary **Owner** is fixed by deployment setting `ADMIN_EMAIL` and **cannot be demoted or deleted by anyone** (including the Owner).
  - Additional Administrators cannot edit or delete the Owner, another Administrator, or their **own** identity/role fields in Users, and cannot open Owner-only **Configuration** or **Installation Access** controls.
  - On delegated installations, a temporary bootstrap administrator (`BOOTSTRAP_ADMIN_EMAIL`) permits installer sign-in only until the permanent Owner's first sign-in.

## Application roles vs. cloud & AI access

- Holding Administrator status inside Lagniappe does **not** grant Google Cloud IAM roles, external service console access, or automatic site AI access — promoted Administrators keep their existing **None / Ask / Create** tier (whereas the primary Owner defaults to **Create** on initial account creation).
- If a delegated installer helped deploy the site under a temporary Administrator role, removing them here is only Step 1 — complete [Installation Access and Handoff](/help/site_installation_access) with `./setup.sh handoff` (Windows: `.\setup.cmd handoff`) so cloud IAM bindings and setup metadata match.
