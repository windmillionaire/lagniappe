# AI Email

AI email lets a registered User create an AI report by
email. It is a signed transport into the existing report pipeline, not a login,
permission bypass, or separate proposal engine.

## Prerequisites and setup

`./setup.sh ai-email` requires:

- a custom application domain;
- Resend-backed authentication email;
- configured AI models and runtime credentials; and
- deployed deferred-job recovery infrastructure.

The installer creates or reconciles a dedicated receiving subdomain, verifies
its DNS through Resend, and configures one `email.received` webhook for
`https://<CUSTOM_DOMAIN>/webhooks/resend/ai-email`. The receiving-administration
key has Full access because runtime retrieval of the complete received message
and attachment download URLs requires it. Outbound receipts and results use
the existing domain-scoped Sending key from authentication email. The keys must
be distinct.

Setup keeps the webhook disabled until the application deployment succeeds,
then enables and verifies it. Disabling the feature disables the webhook before
saving local configuration; it does not delete provider domains, DNS records,
webhooks, or API keys.

`AI_EMAIL_CONFIG` contains installation choices: provider, enabled flag,
receiving domain, and Resend resource IDs/credentials. `config/ai_email.py`
validates those choices and exposes only a public enabled/address projection
to templates. The single `ai` alias and locked security/size limits are code
constants, not generated settings. Saved policy metadata (`version`, `aliases`,
`limits`) has no effect on routing, limits, or startup; normalization does not
modify its input or write the settings file. New email setup saves only the
installation fields.

## Inbound boundary

The webhook verifies the untouched request body, signature, and five-minute
timestamp window before processing the event. It claims five-minute leases on
HMAC-digested event (`svix-id`), received-message (`email_id`), and sender-scoped
RFC `Message-ID` identities before retrieving/handing off the message,
normalizing it, and matching one exact stored User email. If the webhook or
received-message metadata declares attachments but Resend's attachment list is
still empty, it fails retryably (`503`) so Resend retries once attachment
indexing completes. It does not store raw webhook payloads, raw provider headers,
full mail, signed attachment URLs, or authentication headers.

A duplicate delivery during an active lease receives HTTP 503 so Resend can
retry. If the worker stops before handoff, a later delivery can reclaim the
event after the lease expires. Accepted, rejected, and ignored events receive
HTTP 204 on redelivery without repeating the work.

Inbound sender matching identifies the report owner but does not create a
browser session. Report creation remains owner-scoped and rate-limited, AI tier
and workspace reads are checked normally, and mutations require
sign-in, review, and explicit execution.

## Intake

Only `ai@<receiving-domain>` is accepted. Every request goes directly to the
unified planner; there is no classifier model or stored workflow selection.
A subject/body or attachment is required. Files alone request organization;
questions may use them as evidence. The sender needs AI.ASK for answers and
AI.CREATE for proposals, with ordinary workspace permissions still enforced.

Changing the workflow does not migrate the installation email settings or
require a stored email schema version. The installer owns generated-file
writes; feature implementation and runtime startup must not edit those files.
Pause intake and drain old jobs before upgrading; reports and job checkpoints
are not migrated.

## Durable handoff

The webhook starts `EMAIL_INGEST`. Its adapter downloads ordinary attachments
and intentional inline content outside the webhook request, creates
deterministically keyed report-owned Files, and then starts the normal
`REPORT_AI` job.

`AIReport.inbound_manifest` contains only normalized message content, selected
address, received time, and safe attachment display
metadata. Provider IDs and signed URLs remain outside the report. Temporary
`report_user` relationships let the submitting User read evidence attached only
to the report without granting edit or placement authority. Report-only Files
remain absent from workspace search until approved execution attaches them to a
Page or Task.

Acceptance and handoff are independently idempotent. Ingestion failure before
a report job starts creates a linked error Notification. Once the report job
owns the workflow, it uses the normal report Notification and browser status.

## Outbound feedback and plus-addressing

The AI-email path sends acceptance, terminal completion (`AI answer ready` or
`AI proposal ready`), and pre-handoff failure receipts through its dedicated
reply contract (setting `Reply-To` to `ai@` and appending the reply marker).
Plus-addressing shortcuts route `ai+note@` directly to a private Home note
(bypassing AI with a `Note saved to Home` reply) and `ai+<slug>@` to the
matching personal Automation (`Automation started` reply; rejected when the
automation requires browser location or voice inputs).

All outbound mail uses the verified authentication-email sender identity and
Sending key. Provider idempotency keys keep retries from sending the same
receipt twice.

## Ownership

| Module | Responsibility |
| --- | --- |
| `installer/ai_email.py` | Provider domain, DNS, webhook, keys, deployment order, and disable flow. |
| `config/ai_email.py` | Runtime-safe schema and public projection. |
| `tools/email/ai.py` | Webhook verification, provider retrieval, normalization, identity matching, limits, and feedback. |
| `tools/ai/planner.py` | Shared answer and proposal conversation. |
| Deferred email adapter | Attachment ingestion and report-job handoff. |
| `properties/ai_report_*` | Durable inbound manifest and report state. |

Provider APIs and receiving requirements change outside this repository.
Recheck Resend's official receiving, received-message, domain, webhook, and
idempotency documentation before changing setup or runtime calls.
