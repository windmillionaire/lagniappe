# Collaborative Document Sync

Collaborative Page and Project documents use Yjs in the browser, revisioned
Redis working state, and durable entity assets/checkpoints. Forms do not use
this protocol.

## Browser components

`CollaborativeDocument` owns the TipTap/Yjs editor. `SyncManager` owns state
loading, `/l/sync` writes, `document` polling, IndexedDB document records, and
headless replay.

The editor renders its shell immediately but remains inert until
`initialStateReady` loads the initial document state. Hydration creates a clean
baseline. Setup and untouched empty content do not produce a save; a user edit,
including clearing content, marks it dirty.

Delayed loading feedback overlays the empty editor area without changing its
height. Do not infer initial sync readiness from the Page/Project asset list:
cached parent HTML and Redis working state can outlive or precede the durable
document asset. Even an apparently empty document must resolve its sync state.

An active visible document subscribes with its entity key, `sync_id`, Redis
generation, and revision. Deactivation checkpoints local work and detaches
the subscription. Opening and closing a document do not publish reader lists.

## Redis working state

Each document has one isolated `Sync.DOCUMENTS:{sync_id}` key containing its
generation, revision, base revision, checkpoint, bounded deltas, author
projections, and asset fingerprint.

Document state expires after five minutes. An active document polls every
two seconds. A warm poll reads the state and refreshes its TTL with one
Redis `GETEX`. It skips the durable snapshot download, optimistic transaction,
and document rewrite. Authorization and document identity are checked on
every poll.
When working state is absent, the poll loads the durable YDoc (or legacy HTML
fallback) once, then enters the normal isolated transaction to initialize a new
generation. A generation created concurrently while loading or initializing
takes precedence over that fallback. Document updates and asset refreshes
continue to use optimistic transactions and fresh durable reads where required.

## Deltas and checkpoints

`POST /l/sync` appends Yjs deltas under a Redis optimistic transaction. Every
delta receives a monotonic revision. Polling returns:

- a full snapshot plus every retained delta after its base revision when
  generation differs or the cursor predates compaction (an old generation's
  numeric cursor must not filter the replacement generation's deltas), or
- only newer deltas otherwise.

Each delta records an author hash, and a response includes only the minimal
name projection needed for temporary highlight attribution. Author data is
pruned with the delta window and is not durable edit history. A compacted
snapshot carries one author only when every compacted revision shares that
author.

A submitted checkpoint is accepted only for the current generation and
revision. A stale writer may append its commutative delta but cannot replace
the checkpoint. It keeps its cursor, polls missing deltas, merges, and retries.
This prevents both lost concurrent edits and Redis-only state.
If a retry sends a changed YDoc without a delta, the checkpoint takes a
new revision so peers at the previous cursor receive a snapshot. Repeating
the same checkpoint without a delta leaves the revision unchanged.

After 64 retained deltas, the server requests a checkpoint from an editable
client. Editor blur can also send one. Accepted checkpoints persist document
assets through a property-masked entity mutation and refresh Redis
metadata without touching the parent's ordinary form fingerprint.

Checkpoint writers now share a bounded per-document Redis write lock, reload
the editable entity inside that lock, and guard the durable asset metadata with
a Datastore compare-and-set. Embedded document image uploads upload their unique
blob first, then commit only their new `assets` entry under the same
`document_write_lock` with a guarded CAS merge so concurrent pastes and
autosaves cannot clobber or race each other. If an unrelated sibling asset write
still triggers a `MutationConflict` during a checkpoint, `/l/sync` reloads and
retries while the document fingerprint is unchanged, and falls back to an
unpersisted acknowledgement (with `replaceErrorPage: false` in `SyncManager`) so
transient conflicts never replace the active editor view. The lock serializes
the common path; the durable guard still rejects an expired-lock/stale writer. HTML/YDoc checkpoint blobs use
attempt-isolated paths, so a losing writer cannot overwrite the winner's blob
before its metadata commit. After a successful commit, the existing mutation
cleanup retires only superseded HTML/YDoc objects, never embedded images. Paths
are not reused, even for equal content, so delayed cleanup cannot delete a newer
save. Readers and version copies use recorded Storage generations so an
in-flight reader can finish after its old live object is retired. Empty
documents retain Yjs tombstones to prevent offline resurrection.

## Versions and recovery

- Current editing state is one HTML/YDoc pair; normal checkpoints do not create
  DocumentHistory records or retained live checkpoint archives.
- Named/pinned versions remain explicit HTML snapshots in DocumentHistory.
  Existing automatic entries remain readable, restorable, and removable with
  Clear Unpinned Versions; no upgrade migration deletes them.
- Selecting a version opens a separate read-only preview. Back to current
  reveals the live editor, which continues syncing while hidden. Restore this
  version first saves a named recovery pin of the current content (including
  empty content), then replaces the visible nodes within the same Yjs document.
  Subsequent edits remain ordinary collaborative edits; the recovery pin is the
  way back to the content that preceded restoration.
  Current-document notices are hidden during preview and return with the live
  editor; preview and restore errors remain visible.
  Generated recovery names are short (for example, "Before document restore");
  History displays the creation date separately, once per entry.
- A reviewed append to an existing document saves one named "Before report
  append" version per execution batch in that same history, atomically with
  the append's metadata and Report receipt. Retrying a committed batch does
  not append content or create the version again.
  The version remains available for manual inspection or restoration in the editor.
- Reviewed replacements preserve a named "Before document replacement" version
  for each action, atomically with the document and Report receipt.
- History's Storage backups command lists retained noncurrent HTML generations
  in the private runtime bucket, on demand and in pages of 50 objects. Each
  entry shows its creation date; selecting one fetches that exact generation
  into the same read-only preview. Tokens are signed, expire after one hour,
  and bind both listing cursors and objects to the authorized Page or Project.
  Ordinary history and document polling do not list Storage. These are retained
  document checkpoints, not the operator-only full-installation backups. Normal
  noncurrent-version retention still applies; no new retention policy is added.

Cleanup is post-commit best-effort and failures use the existing mutation outcome
reporting. A provider failure or interrupted write can leave an unreferenced
blob; failed/ambiguous writes never trigger deletion of the accepted pair.

## Reviewed document edits

`append_page_document` uses `pycrdt` to append editor-compatible nodes to the
existing Yjs `default` fragment without reconstructing old nodes. Only new,
sanitized Markdown fragments are converted; existing rich content and IDs remain
untouched. New AI-created documents are initialized with Yjs state immediately.
Whitespace between list or table-cell blocks is ignored during conversion,
so source formatting cannot create empty paragraphs before bold list text.
Explicit paragraphs, nested lists, and code-block whitespace are preserved.

The action requires a saved baseline: pending Redis edits or an older HTML-only
document stop execution rather than guessing or replacing a draft. The latter
needs one ordinary editor save. A durable `lagniappeReports` Yjs map records the
operation receipt, including the expected post-edit content signature, so a
retry after a Report checkpoint failure does not apply the change twice.
`replace_page_document` uses the same execution path and saved-baseline guard,
but deletes the existing visible nodes and inserts the full supplied document
within the existing CRDT. It preserves tombstones and previous receipts rather
than resetting the document. Inline edits still belong in the editor.

Both reviewed replacements and browser restorations record the previous pin's
key/name in the `lagniappeReplacements` Yjs map in the same transaction as the
edit. Before merging a newly observed marker, a browser with local edits saves
its current HTML and any distinct offline draft as named recovery pins. This
also runs during headless offline replay. Recovery writes are retry-idempotent,
scoped to the document, User, operation, and content. A failed recovery write
leaves the incoming edit unapplied and the draft/cursor available for retry.
New readers hydrate silently; existing readers receive a small notice linking
the previous and recovered versions. No extra epoch or sync endpoint is needed.
Normal CRDT merge rules apply: concurrent new nodes can survive a replacement,
while edits inside deleted nodes may disappear from the visible result. Recovery
pins preserve that local content for inspection and explicit restoration.

An applied receipt is final evidence that its operation committed, even if a user
later edits or deletes the appended content. Its signature describes the historical
post-append state, not a requirement that the current document still match. Recovery
reconciles the Report checkpoint from that receipt without flagging later content
edits as drift, appending again, restoring deleted text, or making another document
version. Existing fresh-access checks still apply.

After an append commits, the server publishes a new revision/generation with the
merged snapshot. Connected/offline clients merge it using the existing sync
protocol. A fresh durable fingerprint also repairs a missed cache publication
at the next write; any retained CRDT changes are merged, not discarded. Ordinary
browser checkpoints keep their current generation when their metadata refresh
succeeds. Source/time quotes belong to reviewed AI additions, not normal typing.

Report execution uploads the document assets during preparation and keeps the
Page in its shared working set. The Page's masked asset/history write joins the
other actions in the batch. Before committing, the executor checks the original
document baseline without publishing it over current collaborative state. The
Report records pending publications in the same transaction, so recovery retries
publication without replaying already committed actions.

## Offline document records

Successful document reads are retained separately in the browser's
`response-cache`, scoped by User hash, authorization fingerprint, and document
sync ID. Snapshots and compact remote deltas are available on offline reload;
an online read remains authoritative, including an empty document. An explicit
unavailable/permission result clears the retained read rather than falling back
to it. Cached reads create no pending edit, checkpoint, history, or parent touch.
They share the response cache's logout, permission/build invalidation, and quota
eviction. Cache storage is best effort; a document never read in this browser
still needs an online visit before it can be opened offline.
Pending edits already contain a complete Yjs state and take precedence over
retained reads when offline, avoiding duplicate nodes from legacy HTML seeds.

The editor reports a ready checkpoint, unchanged content, a busy version
operation, or an unavailable editor. A restore or recovery pin can begin while
replay polls or renders. In that case no save was attempted. When the operation
finishes, the editor resumes just that draft from IndexedDB, provided the
same reconnect is still active. Ordinary saves skip unchanged content.

IndexedDB stores one coalesced record per document in the
[account-specific offline database](SYNC_OFFLINE.md#account-ownership): compact Yjs state/update,
latest HTML checkpoint, originating generation/revision, mention occurrences,
and pending parent-lifecycle intent. It is not an edit log.

Replay reuses an initialized mounted editor. When the editor is absent or
still waiting for initial state, a separate headless editor performs the
merge. Waiting for the mounted editor would block startup because its state
request awaits replay. The headless editor's cursor and save acknowledgement
stay separate so the newly opened editor still fetches a full snapshot.

Replay processes up to 64 documents at a time to match the server's request
limit. Each batch releases its headless editors before the next batch starts.

For each draft the client

1. polls once from the stored cursor;
2. applies the returned snapshot or deltas;
3. merges the compact offline Yjs state;
4. submits the merged checkpoint against the returned cursor; and
5. deletes the matching IndexedDB record only after the server confirms
   checkpoint persistence.

An unavailable checkpoint leaves the draft queued, including when a parent
touch is pending. An identical merged YDoc still needs a checkpoint receipt.
Replay compares the queued record in the same IndexedDB transaction as a
delete or retry write so a late response cannot displace a newer draft.
An ordinary online save can also finish after another tab queues work.
Its receipt clears only a draft covered by the saved Yjs state, including
deletions, pending mentions and parent touches. When a failed write and a
queued edit diverge, their Yjs states merge in the transaction. Replay renders
fresh HTML from the merged state.

Each document can resume ordinary saves as soon as its own checkpoint is
persisted and its queued record clears. A touch-only request needs only a
confirmed parent touch. Missing or rejected acknowledgements leave just the
affected drafts queued until the next reconnect. A late reply cannot release
a newer replay attempt.

If another writer wins between poll and save, the delta is still appended but
the checkpoint is rejected, leaving the compact record for another pass.

## Parent lifecycle

Document checkpoints do not advance Page/Project `modified` on every save.
The client remembers that a durable checkpoint still needs parent advancement.
Document deactivation, tab/window hide, or navigation sends one `touch_parent`
lifecycle update. The server either combines it with a new checkpoint or
performs a touch-only masked write.

This makes changed documents visible to collection polling without turning
each live checkpoint into a form-edit conflict. Offline records retain the same
intent.

## Mentions

New mention occurrences travel in the accepted document checkpoint. After the
asset is durable, the server verifies the occurrence in saved HTML, reloads the
recipient, checks current mention and document-view authorization, and creates
a deterministic marker, Notification, and aggregate update transactionally.
The marker makes replay idempotent. Public rendering converts mention atoms to
inert display text before sanitization.

See [BACKEND_COMMUNICATIONS.md](BACKEND_COMMUNICATIONS.md#mentions).

## Change checklist

- Treat Yjs deltas as commutative but checkpoints as revision-qualified.
- Keep Redis state isolated per document and recoverable from durable assets.
- Remove a queued edit only after its checkpoint is durably persisted.
- Advance parent/list fingerprints at the document lifecycle boundary.
- Test generation reset, stale checkpoint, simultaneous edits, compaction,
  offline replay, and author attribution.
