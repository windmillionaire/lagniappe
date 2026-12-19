---
title: AI Email
category: ai_and_automation
keywords:
  - ai email
  - email submissions
  - inbound email
  - send plan by email
  - attachments
  - rate limit
  - no auto execute
  - reply marker
  - plus addressing
  - ai+note
  - ai+slug
  - to header
  - email reply
  - evidence
related:
  - ai_tools
  - automations
  - user_settings
  - upload_file
  - external_ai
---
Send a question or file attachments by email to Lagniappe's unified AI address to start a Plan, save a quick Home note, or trigger a personal Automation directly from your inbox.

Your message must come from an active **managed** Lagniappe account (public and inactive accounts are silently ignored) with **Ask** or **Create** AI access, and both site AI and AI email must be enabled on the installation. When configured for your account, copyable **`ai@`** addresses appear below this article, inside **Account Settings → AI Email**, inside **Home → Plans & Reports → +**, and on each Automation's detail page (**Trigger by email**). See [AI Integration](/manual/ai#ai-email).

## Sending a request and limits

- **Addressing and sender match**: Send to the site's `ai@` receiving address in the **`To`** header (`Cc`/`Bcc`-only messages are rejected). The sender address must match the **exact** email saved on your Lagniappe account (local-part spelling is preserved — Gmail `+` aliases and dot variants do not match). Automated, bulk, mailing-list, and out-of-office messages are silently ignored.
- **Replying to Automation digests**: When AI email is enabled, Automation digest emails set `Reply-To` to `ai@` so you can reply directly from your inbox to start a follow-up AI request.
- **Instructions and attachments**: Include a subject, body, or attachment. Adding a brief instruction in the subject or body tells the planner whether to answer a question, organize attached files, or treat attachments as evidence-only without filing them onto pages or tasks. Intentional inline images above the reply marker are included, while email-signature and quoted-reply images are filtered out.
- **Permissions and AI tiers**: Uses the same planner as [Create a Plan](/help/ai_tools) — **Ask** permits questions and evidence analysis, while **Create** is required to prepare workspace proposals. Ordinary record permissions apply throughout.

### Plus-addressing shortcuts

| Address | Behavior |
| --- | --- |
| **`ai+note@`** | Saves a private Home note directly (with optional single image attachment) without running an AI model, and replies with a link to Home. |
| **`ai+SLUG@`** | Triggers the matching personal Automation by its normalized slug (configured on the Automation's detail page), passing the email text (and optional image attachment) as run input. Automations that require browser location or voice capture cannot be triggered by email. |

### Exact limits

| Limit | Maximum |
| --- | --- |
| **Subject + body** | **64 KiB** combined UTF-8 text |
| **Attachments** | **20 non-empty files** per email, **30 MiB** per file, **50 MiB** total (0-byte attachments are rejected) |
| **Rate limits** | **30 emails per hour** and **200 emails per day** per user |

## Reviewing results, receipts, and replies

> [!WARNING]
> **Never auto-executes**: Inbound email headers (SPF/DKIM) are not treated as an execution boundary, so **email-initiated plans NEVER execute mutations automatically** — even if automatic plan execution is enabled on the site or in your Account Settings. Always sign in to Lagniappe, review the saved plan, and click **Execute Proposal** yourself.

### Receipts, completion replies, and notifications

| Outcome | What Lagniappe sends |
| --- | --- |
| **Preflight rejection** | Recognized managed senders (e.g., missing AI access, empty message, or size/rate limits) receive an **`AI email was not accepted`** email. |
| **Accepted message** | Sends an **`AI email accepted`** receipt with a direct link to the saved report once attachments finish downloading (`ai+note@` replies with **`Note saved to Home`**; `ai+SLUG@` replies with **`Automation started`**). |
| **Report completed** | Sends **`AI answer ready`** (with the answer summary) or **`AI proposal ready`** (with a review link and summary — no changes are applied automatically). |
| **Pre-handoff or run failure** | Creates an in-app notification and sends an **`AI report could not be completed`** email. |

### Replying creates a new request

Receipts and completion replies set `Reply-To` to `ai@` and include `--- Reply above this line to start a new report ---`. Replying with new instructions above that marker starts a **new** plan rather than revising the existing one.
