# Installing Lagniappe with an AI Assistant (Zero-Terminal Guide)

You can install and deploy your own private Lagniappe instance on Google Cloud
using a desktop or IDE AI assistant with local tool execution (such as Claude
Desktop/Cowork, Codex, Antigravity, or Cursor) **without opening a terminal**
and **without pasting passwords or API keys into your AI chat**.

## How it keeps secrets out of chat and workspace files

When the assistant runs `./setup.sh --agent --answers answers.json --json`:

1. **Non-secret choices only in chat:** You answer plain-English questions in
   chat (workspace name, Google Cloud project ID, region, owner name/email,
   email provider, whether to enable AI or error monitoring). The installer
   **rejects** any `answers.json` containing secret-like keys (exit code `2`).
2. **One-shot localhost browser vault for secrets:** Whenever provider
   credentials are needed (Google OAuth Web client secret, Gmail App Password or
   Resend/SMTP password, Redis Cloud connection password, or optional Sentry
   DSN), the installer starts a temporary `127.0.0.1` web page with a random
   256-bit single-use URL token and opens it in your browser. You paste
   credentials directly into that local browser form, click **Test & Save**, and
   the vault validates and writes them straight from RAM to **GCP Secret
   Manager** (`lagniappe-runtime-secrets`) and **Identity Platform**, then
   immediately shuts down.
3. **Zero secrets on local disk:** `SECRETS_BACKEND: secret_manager` keeps
   `config/files/lagniappe_settings.yaml` free of runtime secrets. At startup,
   App Engine hydrates secrets directly from Secret Manager using its
   least-privilege runtime service account (`roles/secretmanager.secretAccessor`
   scoped only to `lagniappe-runtime-secrets`).

> **Honest threat-model note:** If a local desktop agent runs shell commands
> under your own Google Cloud owner session, a compromised or malicious agent
> could intentionally query Secret Manager via `gcloud`. This architecture
> eliminates **accidental** secret exposure — no secrets in chat logs, tool
> stdout, `answers.json`, workspace files, or App Engine upload bundles — and
> verifies the finished installation with read-only `./setup.sh doctor`.

## Prerequisites

Before starting, have:

- A Google account with a Google Cloud billing account (or willingness to link
  one in the browser when prompted).
- Python 3.14, Git, and the Google Cloud CLI (`gcloud`) installed (your AI
  assistant can check for these and guide you to official download links if any
  are missing).
- A Redis Cloud account (free 30 MB Essentials tier for testing, or a paid
  Essentials/Flex/Pro plan for production/TLS) — the browser vault includes a
  direct link to open Redis Cloud when you reach that step.

## Quick-Start Prompt for Your AI Assistant

Open a fresh conversation in your local desktop or IDE AI assistant and paste
this short prompt:

```text
Help me install and deploy Lagniappe to my own Google Cloud project. Clone
https://github.com/windmillionaire/lagniappe into a local folder, read
documentation/INSTALL_WITH_AI.md, and follow the Assistant Playbook to walk me
through the install. Never ask me to paste passwords or API keys in chat.
```

## Assistant Playbook (Instructions for the AI)

If the user asked you to install Lagniappe using this guide, follow these
safety rules strictly and use conversational judgment for the rest:

1. **Never handle secrets in chat or files:** NEVER ask the user to paste any
   password, API key, OAuth client secret, Redis password, Sentry DSN, or JSON
   credential file in chat. NEVER write any secret into `answers.json`, shell
   arguments, or workspace files, and NEVER hand-craft raw `gcloud` provisioning
   commands when `setup.sh` owns that step.
2. **Workspace & prerequisites:** Agree on a clean local folder (or use the
   cloned checkout you are already in) and verify that `git`, Python 3.14, and
   `gcloud` are installed. If any tool is missing, link the user to its official
   installer and wait until it is available. You can also check whether `gcloud`
   is already signed in (read-only) so you don't have to guess which Google
   account they plan to use.
3. **Have a natural, paced conversation — don't bundle everything at once:**
   Treat setup as a short back-and-forth, not a single form dump. Ask one or
   two related questions at a time, adapt to what the user already shared, and
   leave room for clarifying questions whenever something is ambiguous.

   Gather the core details naturally across a couple of turns rather than
   cramming them all into one message:
   - **Workspace & owner:** What they want to name the workspace, and who the
     permanent Owner will be (display name and Google email — or check if it
     matches their active `gcloud` account).
   - **Google Cloud project & account:** Once you know the workspace name, ask
     whether they want to create a new GCP project (offering a clean suggested
     project ID based on their workspace name) or use an existing project ID,
     and clarify if a different `gcloud` account should run the install
     (`"gcloud_account"`).

   Don't silently assume the user's preferences on meaningful setup choices —
   check in on these briefly (offering sensible defaults if they have no strong
   preference):
   - **Cloud region (`app_engine_location` / `resource_region` /
     `ocr_location`):** Default is `us-central` / `us-central1` / `us`, which
     works well for US users, **but App Engine's region is permanent for the
     project** and cannot be changed later. Check where they'd like it hosted
     (for example, US vs. Europe) before provisioning.
   - **Sign-in & email delivery (`google_signin_enabled`,
     `auth_email_provider`):** Google Sign-In on + Gmail App Password is the
     simplest default, but ask whether that works for them or if they prefer
     password-only sign-in, Resend, or custom SMTP (for example, if a Google
     Workspace admin disables App Passwords or they plan to send from their own
     domain).
   - **AI features (`ai_enabled`, `external_ai_enabled`):** Check whether they
     want built-in AI features enabled (uses Vertex AI billed to their GCP
     project) and whether they also want external AI/MCP enabled — explain in
     plain English that external AI/MCP lets assistants like Claude, ChatGPT,
     Codex, or Gemini connect directly to their workspace so they can share
     things from their phone or desktop and have them file or look up pages.
   - **Error reporting (explicit opt-in, off by default):** Ask whether they
     are willing to send privacy-reduced crash reports to the Lagniappe
     maintainer (`"capture_errors": true`). Give a brief, honest plea —
     Lagniappe is a solo-maintainer project, so opting in really helps catch
     bugs early, requires no Sentry account, and can be turned off anytime (see
     `ERROR_REPORTING_PRIVACY.md`). Never enable it without their explicit yes;
     if they prefer their own Sentry project instead, set
     `"sentry_mode": "custom"` so the browser vault asks for their DSN.

   Smaller settings (`analytics: true`, `public_manual: false`,
   `public_page_indexing: false`, `deploy_now: true`) can stay at their
   defaults unless the user brings them up, as long as you mention them in the
   summary before running setup.
4. **Confirm the plan, then run the agent installer:** Before creating cloud
   resources, briefly recap the choices you're about to write to `answers.json`
   (including any defaults being used) and confirm the user is ready to proceed
   or has any questions. Once confirmed, write ONLY non-secret choices to
   `answers.json` (see the schema below) and run:
   ```bash
   ./setup.sh --agent --answers answers.json --json
   ```
5. **Handle `needs_input` cleanly:** If `setup.sh` exits with code `3`
   (`"status": "needs_input"`), ask the user for the missing non-secret choice(s)
   reported in `missing_fields` (for example, choosing between multiple open
   billing accounts), answer any questions they have about the options, update
   `answers.json`, and rerun the exact same command.
6. **Guide browser steps warmly and clearly:** `setup.sh` automatically creates
   the GCP project, links billing, opens Google sign-in, and opens the one-shot
   `127.0.0.1` credential vault in the browser (and prints the clickable vault
   URL to `stderr` even under `--json`). Be friendly and helpful — tell the user
   when their browser needs attention, briefly explain the sections they'll see
   on the credential page based on their choices (such as Google Auth Platform
   Branding + Web OAuth JSON when Google Sign-In is on, their email provider
   credential, Redis Cloud CLI command, or Sentry DSN for custom Sentry), invite
   them to ask questions if anything looks unfamiliar, share the localhost vault
   link if needed, and wait until setup finishes. For Google Auth Platform,
   Lagniappe only requests basic sign-in scopes (`email`/`profile`), so do not
   tell the user to maintain a test-user list — just pick **External** audience
   (and optionally click **Publish app** under **Audience** if invited users
   will sign in with Google).
7. **Verify and finish:** After setup completes, confirm `./setup.sh doctor`
   exits with `0`, confirm no secrets exist in
   `config/files/lagniappe_settings.yaml`, and give the user their live
   Lagniappe URL.

## Non-Secret `answers.json` Reference

```json
{
  "app_name": "My Workspace",
  "project_id": "my-lagniappe-project",
  "admin_name": "Your Name",
  "admin_email": "you@example.com",
  "app_engine_location": "us-central",
  "resource_region": "us-central1",
  "ocr_location": "us",
  "google_signin_enabled": true,
  "auth_email_provider": "gmail",
  "ai_enabled": true,
  "external_ai_enabled": true,
  "capture_errors": false,
  "deploy_now": true
}
```

Other supported optional non-secret fields:

- `"gcloud_account"` — Google account running `gcloud` if different from `"admin_email"`.
- `"billing_account"` — Cloud Billing account ID (only needed when multiple open billing accounts exist).
- `"sentry_mode"` — `"maintainer"` (default when `"capture_errors": true`) or `"custom"` (prompts for your own DSN in the browser vault).
- `"mcp_name"` — Custom connection name for external AI/MCP.
- `"analytics"` (`true`), `"public_manual"` (`false`), `"public_page_indexing"` (`false`).

Supported values for `auth_email_provider`:

- `"gmail"` — Gmail / Google Workspace SMTP (`smtp.gmail.com:587`, STARTTLS) using a 16-character App Password entered in the browser vault.
- `"resend"` — Resend SMTP (`smtp.resend.com:465`, SSL); also supply `"auth_email_sender_email"`.
- `"custom_smtp"` — Supply `"auth_email_host"`, `"auth_email_port"`, `"auth_email_security"` (`"starttls"` or `"ssl"`), `"auth_email_username"`, `"auth_email_sender_email"`, and optional `"auth_email_service"`.

## After Install: Custom Domain, AI Email, and Updates

- **Non-secret changes and maintenance (assistant-friendly):** An AI assistant can directly run `./setup.sh doctor`, `./setup.sh repair`, `./setup.sh update`, `./setup.sh upgrade`, `./setup.sh mcp`, `./setup.sh monitoring`, `./setup.sh jobs`, and `./setup.sh backup ...`. To flip non-secret feature toggles (such as built-in AI, external AI/MCP, or error reporting), update `answers.json` and rerun `./setup.sh --agent --answers answers.json --json`.
- **Interactive credential workflows (terminal-guided):** Adding a custom domain (`./setup.sh url`), enabling inbound/outbound Resend AI email (`./setup.sh ai-email`), rotating sign-in email or Google OAuth credentials (`./setup.sh email`, `./setup.sh oauth`), or configuring Redis TLS (`./setup.sh security`) currently run interactively in a terminal. Assistants must **never** ask for Cloudflare, Resend, SMTP, or OAuth secrets in chat — instead, tell the user the exact `./setup.sh <command>` to run in their terminal. All of these commands honor `SECRETS_BACKEND: secret_manager` automatically, writing secrets straight to Secret Manager and keeping `config/files/lagniappe_settings.yaml` secret-free.

## Resuming, Recovery, and Migrating Existing Installs

- **Interrupted install:** Rerun `./setup.sh --agent --answers answers.json --json`. Already-provisioned GCP resources and already-saved Secret Manager entries are reused automatically; the browser vault only asks for credentials that are still missing.
- **Fresh checkout recovery:** Because `config/files/lagniappe_settings.yaml` holds only non-secret settings plus `SECRETS_BACKEND: secret_manager`, restoring into a new checkout only needs the non-secret settings file and your Google Cloud sign-in — runtime secrets hydrate directly from Secret Manager.
- **Migrating an older `local_yaml` install:** Run `./setup.sh secrets migrate` to enable Secret Manager, grant least-privilege access to your runtime service account, publish your existing runtime secrets to `lagniappe-runtime-secrets`, strip them from `config/files/lagniappe_settings.yaml`, and deploy the updated configuration.

See [INFRA_SETUP.md](INFRA_SETUP.md) and [INFRA_CONFIG.md](INFRA_CONFIG.md#runtime-secrets-backend-secrets_backend) for technical details.
