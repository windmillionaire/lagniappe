# Backend Communications

Lagniappe communication consists of ordinary Notifications, direct Messages,
document mentions, Notes, and optional notification email. Domain records are
durable in Datastore; Redis is used only for reconstructable badge/presence
state and an activity hint.

## Ownership map

| Concern | Entity/property owners | Service and persistence owners |
| --- | --- | --- |
| Notifications | `properties/notification.py`, `notification_aggregate.py` | `tools/notifications/service.py`, `database/notifications.py` |
| Direct messages | `properties/message*.py` | `tools/messaging/`, `database/messaging.py` |
| Mentions | `properties/mention.py` | `tools/mentions/`, `database/mentions.py` |
| Notes | `entities/note.py` and note properties | Note routes plus normal mutation planning |
| Email delivery | User email preference and `email_deliveries` rows | `tools/email/notifications/`, `database/notification_email.py` |

Properties own validation, identity, and pure transitions. Authorization,
cross-record transactions, projection publication, email capture, and delivery
belong to services.

## Notifications and aggregate

An ordinary Notification belongs to one User, has plain text, may point to a
target, and may be pending while deferred work runs. Each User also has one
deterministic aggregate row containing exact ordinary and unread-message
counts plus revision/generation state. The aggregate remains durable at zero
and is rendered as one undeletable Messages entry, not as an ordinary row.

Create, update, delete, and clear operations update the durable row and
aggregate transactionally. A post-commit effect updates the Redis membership
projection. Redis failure does not roll back the mutation. The menu loads at
most 25 ordinary keys per page and reads the aggregate separately; it does not
query message history.

Dismiss and clear publish the aggregate returned by the successful transaction.
Redis stores its durable generation and revision alongside the badge revision.
A late publisher can reuse the newer cached counts. A cold cache or a changed
durable generation requires a fresh aggregate lookup.

Deferred work may create a pending Notification and update the same row at
completion. File jobs can use completion-only notifications. Reviewed report
execution uses no Notification. AI email ingestion creates a Notification only
when handoff fails before a report job owns the workflow.

External API and MCP drafts do not notify. First publication creates one ordinary
Notification for the Plan's creator, targeting the report: Ask at `complete`,
Create and Organize at `ready`. The Plan, its `agent_manifest` publication marker,
the Notification, and the aggregate increment commit together under the submit
claim. Revisions retain the marker, including after the user dismisses the alert.
Successful submissions (including identical retries) replay best-effort Redis
projection and idempotent optional email capture from the existing Notification.
Neither delivery failure nor a retry can duplicate the durable alert or count.

## Direct messages

`MessageConversation` uses a deterministic key derived from two sorted User
keys. It stores participant/name snapshots, per-user read/clear cursors,
visibility, sequence, and revision. Message children store sender, recipient,
sequence, a trimmed plain-text body of at most 1,000 characters, an optional
unindexed same-origin `link` (`{path, label, kind}`), and each participant's
hide state.

Optional shared links are resolved server-side in `tools/messaging/links.py`
for both the preflight `/l/messages/check-link` check and the authoritative
`POST /l/messages` send boundary. Links must target a recognized browsable
same-origin route (excluding `/messages`, creator-only reports/automations, and
internal/auth paths). The server checks actor view access before recipient view
access, derives canonical path/label/kind metadata, and preserves `link` in
message idempotency checks and notification emails.

A deterministic sender/operation key makes replay idempotent and conflicting
reuse an error. All reads are participant-authorized; Owner status does not
override message privacy. Losing permission blocks new sends but keeps the
existing participant's history. Per-message delete and conversation clear hide
only that User's copy.

Recipient eligibility comes from the cached union of group membership and
group `VIEW`, unless the User has global Users `VIEW`. The Owner's inbound
message and mention settings fail closed. Mutation authorization always checks
the loaded canonical Owner/User rows, not the Redis search projection.

## Mentions

The editor stores a mention occurrence, recipient, and display name in the
collaborative document checkpoint. Delivery begins only after that checkpoint
is accepted and the document asset is durable. The server then:

1. confirms the occurrence still exists in saved HTML;
2. reloads the recipient;
3. checks current mention eligibility and document `VIEW` permission; and
4. creates a deterministic `MentionMarker`, Notification, and aggregate update
   in one transaction.

The marker remains after Notification deletion, preventing replay from
delivering the same occurrence twice. Public document output replaces mention
nodes with inert display text before sanitization.

## Notes

Notes have an author, owning parent, optional plain text and photo, a
server-assigned `home` or `page` scope, and `private` or `everyone` visibility.
Home shared notes appear in authenticated feeds; Page shared notes also require
Page view access. Only the creator or an Administrator can delete a private
Note. Only an Administrator may make a Home Note visible to everyone; Page
creation follows Page edit access.

Offline retries share one Note key, but each attempt uploads its photo to a
unique storage path. If two attempts overlap, the one that loses the create
race deletes only its own upload and returns the saved Note.

Note mutations touch the parent and author. Page and User deletion cascade
through their Notes and photo assets.

These owner touches write only `modified`. Their post-commit cache effect marks
existing detail revisions stale and existing filter rows for refresh, preserving
display and permission projections without loading the owners' relations.
Normal authorized reads rebuild stale revisions; a full owner save in the same
mutation takes precedence. Note deletion can then finish cache/photo cleanup
with the direct Note fetch used by the route.

Page loading skips the notes request only after an unfiltered query has proved
the list empty. The unindexed `has_notes: false` hint is paired with
`notes_checked_revision` (the observed Page `modified` value). Unknown, legacy,
or changed Pages keep the ordinary fetch; the first empty read learns the hint
without a migration. Note creation/deletion already touches the parent, so a
late empty-reader write or stale full Page save cannot hide newer notes.
Private notes count as present even when the current viewer cannot see them.

The hint uses a masked root save, leaves content and collection fingerprints
unchanged, and participates only in the initial Page HTML validator. The list
still mounts as loaded for creation and normal collection refresh. Any Page
revision change conservatively costs one fresh notes read before empty Pages
can skip again.

## Notification email

Managed Users choose `NONE`, `IMMEDIATE`, or `DAILY`; public Users use their
separate site-email consent. Selecting `NONE` advances an opt-out generation so
queued deliveries are suppressed at send time.

After the primary communication transaction, the service captures a compact
`email_deliveries` row. Email is supplementary: capture or enqueue failure does
not roll back the Notification, Message, mention, or task assignment.

- Immediate Notification mail is due after five minutes and is suppressed by
  recent authenticated site activity.
- Immediate Message mail coalesces by conversation and is suppressed after a
  read, clear, hide, reply, or recent activity.
- Daily mail groups events for the recipient's next local 8:00 AM and includes
  events even when already viewed in the application.

`policy.py` decides eligibility and due time; `presence.py` owns the
best-effort Redis activity hint; `capture.py` creates delivery rows;
`dispatch.py` schedules Cloud Tasks; `presentation.py` renders provider-neutral
multipart email; `delivery.py` owns send-time suppression and terminal state.

Authenticated requests record activity at most once per minute in Redis, with
a ten-minute expiry. A bounded per-worker timing memo skips redundant Redis
checks between successful observations; failures are retried on the next
request. This is only an email-suppression hint. If Redis loses a presence key,
an active worker may take up to one minute to recreate it; permission checks
never use this memo.

## Browser surfaces

`views/messages.ts` owns the Messages page. `MessageComposer` is shared with
the Notification menu. Mention suggestions are owned by the editor. Badge and
menu invalidation use the notification projection described in
[BACKEND_CACHE.md](BACKEND_CACHE.md); browser polling and reconciliation are in
[SYNC_ARCHITECTURE.md](SYNC_ARCHITECTURE.md).

## Change checklist

- Keep message bodies and notification content durable and out of Redis.
- Update aggregate counters in the same transaction as visible unread state.
- Make replay keys deterministic.
- Recheck authorization at delivery time.
- Treat email as a non-authoritative side effect.
- Cover participant privacy, duplicate delivery, counter races, opt-out, and
  post-commit cache failure.
