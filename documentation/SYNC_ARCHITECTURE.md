# Sync and Polling Architecture

Lagniappe uses one view-scoped browser polling coordinator for server-state
invalidation. It batches all due subscriptions into `POST /l/poll`; rich HTML
and data continue to come from focused routes.

Use the focused guides for stateful consumers:

| Guide | Covers |
| --- | --- |
| [SYNC_DOCUMENTS.md](SYNC_DOCUMENTS.md) | Collaborative Yjs state, Redis revisions, checkpoints, mentions, and offline replay. |
| [SYNC_OFFLINE.md](SYNC_OFFLINE.md) | Committed form edits, offline mutation replay, deferred form locks, and service-worker boundaries. |
| [FRONTEND_VIEWS_RECONCILIATION.md](FRONTEND_VIEWS_RECONCILIATION.md) | How mounted forms, collections, operations, and Notifications consume invalidations. |

## Authorities

| Surface | Durable or working authority | Poll type |
| --- | --- | --- |
| Entity and focused form | Fingerprint derived from durable state, effective restrictions, and the entity's own form version. | `entity`, `form-lock` |
| Collection membership | Datastore site/channel fingerprints. | `channel` |
| Deferred work | `DeferredJob.status_revision`; Redis is a verified read hint. | `operation` |
| Notification invalidation | Durable aggregate; Redis generation/revision/membership projection. | Request-level `notification_state` |
| File ingress | Ingress modification timestamp, committed row cursor, and execution status. | `ingress` |
| Collaborative document | Durable asset plus revisioned Redis working state. | `document` |
| Offline form mutation | IndexedDB command until accepted by the server. | Replayed on reconnect |

Entity and collection revisions can be reconstructed after Redis loss. Cached
details retain the base modification digest, effective restrictions, own form
version, and final fingerprint. Collection refresh loads the parent revision
first and queries membership only when that revision or viewer authorization
changes. Otherwise it compares cached projections for the existing rows,
including a batched lookup of their distinct Forms' cached versions. When
membership is refreshed, one root-depth Form batch uses the durable versions
even if the Form cache write is still pending. Form content edits therefore
refresh visible submissions without scheduling permission reconciliation.
An absent or stale cache row
falls back to loading and authorizing that entity. Root entity polling still
loads the canonical permission graph.

Polling batches authenticated User/Page roots, validated subscription roots and
requested channel revision keys in the initial durable lookup. Direct relations
then load together; Task/File permission dependencies still expand normally.
These are request-local records, not a permission cache. A stale session discards
the preloaded records and takes the ordinary authenticated read path.

## Browser scheduler

`src/script/shared/polling.ts` exports the coordinator and its public types.
Under `src/script/shared/polling/`, `coordinator.ts` schedules subscriptions
for one mounted view and `protocol.ts` validates request bodies, subscription
descriptors, and individual results. Each subscription has a stable ID,
type-specific fields, and an opaque revision. The browser imports its field sets,
limits and wire types from the Python polling contract through the
[wire schema generator](INFRA_BUILD.md#polling-and-external-api-schemas).
The coordinator:

- batches at most 64 due subscriptions;
- runs one `beforePoll` hook so document edits can flush first;
- permits one in-flight request and coalesces overlapping triggers;
- schedules one immediate follow-up when a trigger needs a subscription that
  was not in the active request;
- uses one jitter factor and scheduling timestamp per response so equal
  cadences remain batched;
- distinguishes periodic from foreground-only work and immediate from
  scheduled first checks;
- backs transport errors off to 60 seconds;
- keeps a cold notification seed pending until the response header publishes a
  warm generation, retrying an unacknowledged seed with the same 4-to-60-second
  jittered error backoff even when no ordinary subscriptions exist;
- suspends ordinary polling when hidden, unfocused, or offline; and
- performs one catch-up batch after focus, visibility, browser-online, or
  server-online recovery.

Current cadences:

| Type | First/steady behavior |
| --- | --- |
| Entity and form lock | First due after 15 seconds, then quiet backoff. |
| Collection channel | Foreground catch-up only; no idle timer. |
| Document | Immediate while active, then every 2 seconds. |
| Ingress | Immediate while running and visible, then every 2.5 seconds. |
| Server-rendered operation | First at 4 seconds, then 8/16/30-second quiet backoff. |
| Locally started operation | Immediate nudge, then adaptive cadence. |

A visible tab in an unfocused window may retain only operations whose progress
UI is connected and rendered, for at most ten minutes. All other subscription
types remain paused.

## Startup and ownership

Shell interaction becomes ready before polling or storage. When a concrete
Core view publishes, it starts its root subscription and visible prefetch.
Document capability starts SyncManager. An idle IndexedDB inspection starts
SyncManager or OfflineQueue only when persisted work exists. Capability-gated
services share idempotent `ensure...()` loaders.

Recurring work belongs to the narrowest visible consumer:

| Subscription | Lifetime |
| --- | --- |
| Root entity | Mounted, focused, visible detail view. |
| Index channel | Mounted view; checked on foreground catch-up. |
| Page Tasks channel | After the Page task list loads; checked periodically for task-form changes. |
| Home channel | After its owning Notes, Tasks, Starred, Pages, Projects, Categories, Ingress, or Tool Reports widget loads. |
| Watched entity/form lock | Active visible form only; root forms reuse the root entity result. |
| Document | Active visible collaborative editor. |
| Ingress | Visible wizard while the import is running. |
| Operation | From durable acknowledgement until terminal reconciliation, even if the source widget closes. |

Component rendering schedules ownership reconciliation without waiting on the
poll. Reconnect explicitly reconciles ownership before resuming.

## `POST /l/poll`

The version 1 request is exact:

```json
{
  "version": 1,
  "client_id": "browser-session-id",
  "subscriptions": [
    {
      "id": "edit:entity-key",
      "type": "entity",
      "key": "entity-key",
      "revision": "known-fingerprint"
    }
  ],
  "notification_state": {
    "generation": "known-generation",
    "revision": 12,
    "seed": false
  }
}
```

`version`, `client_id`, and `subscriptions` are required.
Descriptors require unique `id`, `type`, and `revision` fields plus the exact
type fields:

| Type | Fields | Revision |
| --- | --- | --- |
| `entity` | `key` | Null or opaque string. |
| `channel` | Allowlisted `channel` | Null or opaque string. |
| `form-lock` | `key` | Opaque string. |
| `ingress` | `key` | Null or opaque string. |
| `operation` | job `key` | Nonnegative JavaScript-safe integer. |
| `document` | `key`, `sync_id`, nullable `generation` | Nonnegative JavaScript-safe integer. |

Notification state is either a cold seed with null cursors and `seed: true`,
or a warm nonblank generation and nonnegative revision with `seed: false`.
Omitting it means the caller does not need notification state.

The browser validates descriptors before registration and request creation.
For compatibility the server accepts and validates older v1 tabs' `closed_documents`
and document `presence_digest` fields, then discards both. Serve the updated
poll handler before distributing clients that omit these fields.

The server repeats validation because the HTTP boundary is untrusted. Invalid
requests receive a safe `422 invalid_poll_contract` with a field path and
reason category; rejected values are not echoed or reported.

## Results

Every requested ID appears once with the matching type:

```json
{
  "id": "edit:entity-key",
  "type": "entity",
  "status": "changed",
  "revision": "new-revision",
  "poll_after_ms": 15000,
  "payload": {}
}
```

`status` is `unchanged`, `changed`, `unavailable`, or `error`. Changed results
carry the type's revision and bounded payload; unavailable/error results carry
neither. A malformed or missing result becomes a retryable error only for that
subscription.

| Type | Changed payload |
| --- | --- |
| `entity` | `fingerprint`, `modified`. |
| `channel` | `refresh: true`. |
| `form-lock` | Lock state and operation identity. |
| `operation` | Owner-safe job status/destination. |
| `ingress` | `refresh: true`. |
| `document` | Generation, revision, snapshot/deltas, and referenced edit authors. |

## Collection revisions

Channel loaders batch only the required `database.site_fingerprints()` values.
Permission fingerprints participate in collection revisions, so access changes
invalidate a viewer's list even when membership is unchanged. Home widgets use
independent channels. Personal Starred and Tool Reports channels combine their
narrow User/report authorities.

The Page Tasks fragment ETag combines the Page fingerprint with the Forms
collection revision. A saved Task Form can change labels and static content
without changing its Tasks or their Page, so this bounded revision read prevents
reusing old fragment HTML after publication. It does not load or touch Tasks.

Saved filtered Task indexes subscribe to both their Filter entity and the Tasks
channel, periodically while active. Filter entity revisions include their parent
Project and the viewer's authorization; result-page revisions also include Tasks.
The independent entity cursor is rendered as `data-poll-entity-revision`.
Saved filtered Page indexes watch their Filter/Category entity revision.
Collection manifests carry each row's key, hash, and fingerprint. Task indexes,
Category indexes, and filtered tables compare cached fingerprints, then load and
authorize changed or newly visible rows with `Fetch.nested()`. Viewer membership
or permission changes reauthorize every candidate. Unchanged authorized rows
retain their DOM; newly forbidden rows are removed. Page task lists also watch
the Tasks channel because Task Form changes need not change the Page fingerprint.
User rows use their Page projections. When the Users collection revision changes,
their User-backed columns also refresh even if the Page fingerprint is unchanged.

Operation and notification bookkeeping do not modify User or site collection
fingerprints.

## Extending the contract

Prefer an existing type when its permission, cadence, and payload fit. A new
type needs:

1. exact browser and server descriptor validation;
2. a bounded common result envelope;
3. one narrow authority and permission check;
4. ownership in the consuming component;
5. a focused route for rich content; and
6. backend contract tests plus JavaScript scheduler/consumer coverage.

Do not add feature-owned intervals or service-worker relays for application
state.
