---
title: Account Security
category: permissions_and_users
keywords:
  - account security
  - password
  - sign in
  - google sign in
  - identity platform
  - reset password
  - forgot password
  - verify email
  - remember me
  - session
  - sign out
  - api key
  - regenerate api key
  - manage ai connections
related:
  - user_settings
  - create_user
  - external_ai
  - site_configuration
---
Manage how you sign in, create or reset passwords, control personal API keys and OAuth connections, and end sessions for your account.

Authentication runs through **Google Identity Platform**. Open **Navigation menu → Account Settings** (your **My Page → Settings** view) for personal account controls, or read [Security](/manual/security) for how cookies, CSRF protection, Content Security Policy, Owner vs. Administrator boundaries, and Secret Manager work together.

## Signing in, passwords, and session lifetimes

- **Sign-in methods**: Choose **Sign in with Google** (when enabled) or **Sign in with email** (enter your email and click **Continue**). Before a site Owner's first sign-in, the login screen shows **Finish setting up Lagniappe**; when read-only demo mode is enabled, **Explore read-only demo** also appears.
- **First-time password setup**: Users who have not yet set a password (and new self-registering visitors when **Public Users Allowed** is On) see **Create your password** (**Choose a password**, minimum **6 characters**, **Create Password**), which sends a verification link to your email before opening **Please sign in to your new account**.
- **Returning sign-in and password reset**: Returning email users land on **Enter your password** (**Sign In**). **Remember me** is **checked by default** (applies to Google sign-in as well). Standard sessions last **1 day**; **Remember me** extends sessions to **30 days** (`Secure`, `HttpOnly`, `SameSite=Lax`). If you forget your password, click **Forgot your password?** → **Reset your password** (**Send Reset Email**) and open the emailed link to **Create a new password** (**Update Password**; expired links offer **Request a new reset link**).
- **Rate limits**: Login endpoints limit attempts per IP (**20 per 5 minutes** for password/Google login, **5 per 15 minutes** for verification and reset emails, **30 per 5 minutes** for email-status checks).
- **Email addresses (important Identity Platform caveat)**: Your own **Email** field in **Settings** is read-only. Administrators can edit an ordinary user's email (only the **Owner** can edit another Administrator's email; the configured Owner's email cannot be changed in-app). Note that editing **Email** in User Settings updates **only the Lagniappe database record** — it does not update existing Google Identity Platform credentials, and it invalidates an active browser session on the next request.

## Personal API key, AI connections, and Owner options

- **External agent API** *(managed accounts only, when External AI is enabled)*: Each user can hold **at most one active API key** (`lgn_` prefix, **30-day** expiration, up to **5 generate/revoke changes per hour**). **Generate API key** displays the full secret once; once active, **Regenerate API key** replaces and immediately invalidates the old key, and **Revoke API key** disables it immediately.
- **Manage AI connections** *(when Remote MCP is enabled)*: Opens `/oauth/connection` to inspect and revoke individual OAuth clients (**Revoke ... access** across **ChatGPT**, **Codex**, **Antigravity**, **Claude**, **Claude Code**, and **Pi**; **8-hour** access tokens, **30-day** refresh tokens). Granting new OAuth access is always initiated from the external assistant itself (which opens the **AI connections** **Allow** / **Cancel** consent screen). See [External AI Connections](/help/external_ai).
- **Administrator & Owner inbound controls**: On an Administrator's or Owner's own settings, **Allow managed users to** toggles **Send messages and mention me** and **Assign tasks to me** independently (both default to off).

## Ending your session

- Click **Navigation menu → Sign out** to end your browser session and clear Service Worker response/asset caches for your account.
- **What Sign out does NOT clear**: Signing out of the browser does **not** revoke your personal API key or Remote MCP OAuth connections (revoke those in **Account Settings**), and pending offline edits in browser IndexedDB remain isolated per account (if another user signs in on the same browser, the previous account's offline queue is rejected rather than replayed). For site-wide credentials and recovery, see [Configuration and Recovery Settings](/help/site_configuration).
