---
title: Creating Users
category: permissions_and_users
keywords:
  - create user
  - new user
  - invite user
  - no invite email
  - attach to existing page
  - user index
  - account creation
  - ai access
  - adopt public user
  - delete user
  - google sign in
related:
  - user_settings
  - user_groups
  - permissions
  - site_administrators
  - account_security
---
Creating a user sets up a managed account paired with a personal page for their tasks, notes, files, and Account Settings.

Open **Navigation menu → Users** (**User Index**) and click **New User** (`+`) in the header to open **Create a User** (requires `Users: Create`; hidden while viewing **Public User Index**). The same header also includes **User Groups** (Administrators/Owner only) and **Show public users** / **Show regular users** (shown when **Public Users Allowed** is On).

## Creating a managed account

1. Enter **Name** (required) and **Email** (required — must match the email they will sign in with; the Site Owner's email cannot be used to create a new user).
2. **AI Access** *(shown only to Administrators and the Owner when site AI is enabled)*: Pick **None** (default), **Ask** (questions), or **Create** (proposals and AI generation tools). Non-administrators with `Users: Create` cannot set AI Access and always create users at **None**.
3. **Attach to Existing Page** (optional): Leave blank to create a fresh personal **My Page**, or select an existing workspace page (users with **Models: Create** can also quick-create a page inline) so you don't duplicate an existing record for that person. Attaching links the page to the `Users` category while preserving its other categories.
4. **User Group(s)**: Assign one or more [User Groups](/help/user_groups). Managed users receive workspace permissions **solely through User Group memberships** (strongest grant wins) plus automatic **Edit** access on their own personal **My Page** — a user with no groups starts with only their own personal page. Click **Create User**.

## Sign-in, no automatic invite email, and adopting Public users

- **No invite email is sent automatically**: Creating a user record in Lagniappe does **not** send an invitation email. Share your site URL and the saved email address directly — the verification email is sent only when the user completes first-time password setup on `/users/login` (or they can use **Sign in with Google** when enabled). Administrators can check **Admin → Site Settings → Maintenance → Workspace Health** anytime to spot invited users who have never signed in. See [Account Security](/help/account_security).
- **Defaults on new accounts**: **Email Notifications** defaults to **Daily digest at 8:00 AM local time**, and **Automatic plan execution** defaults to off. Managed users can use enabled [External AI Connections](/help/external_ai) regardless of their on-site AI tier, within their workspace permissions.
- **Duplicate emails and adopting a Public account**: Submitting an email that already belongs to a managed user returns that existing account unchanged. If an **Administrator or Owner** submits the exact email of an existing signed-in **Public** account, Lagniappe **adopts/promotes** that account in place into a managed user with the submitted name, groups, AI tier, and page (non-admins with `Users: Create` cannot adopt public accounts).

## Deleting a user

- Open the user's page and choose **Page actions → Delete** (**Delete User**). The Site Owner cannot be deleted, and additional Administrators can only be deleted by the Owner.
- Deleting a user always removes their **Google Identity Platform** login first (aborting if provider deletion fails).
- By default, **Also delete the user's page and all tasks and files attached to it** is **checked** (deleting the user, their page, document, cover image, tasks, task history, files, and page notes, and removing them from message threads). **Uncheck** that box to keep the page, its document, tasks, and files as a regular workspace page while deleting the user account and notes they authored.
