# Infrastructure Data Lifecycle

Backup, archive, and restore are privileged installer workflows. They run as
the saved human operator, never through runtime `DataServices`, and use the
operator-only recovery bucket.

```bash
./setup.sh backup create
./setup.sh backup list
./setup.sh backup prepare AUTOMATIC_BACKUP_ID
./setup.sh backup delete BACKUP_ID
./setup.sh archive [BACKUP_ID] [--output PATH] [--zip]
./setup.sh archive validate ARCHIVE_PATH
./setup.sh restore BACKUP_ID --dry-run
./setup.sh restore BACKUP_ID
```

Use `setup.cmd` on Windows. Manual-backup deletion prints its exact bucket
prefix and requires `DELETE`. Restore prints its exact project, backup, target,
safety database, queue, counts, and sequence before requiring the operator to
type `RESTORE`. Headings and destructive details are visually distinguished,
and long maintenance deployment work retains a progress indicator.

## Recovery infrastructure

Setup enables the Cloud Firestore API before configuring a seven-day Firestore
PITR window, daily native backups retained for 14 days, Sunday backups retained
for 14 weeks, and 14-week noncurrent generation retention on runtime buckets.
Provider data protection is reconciled as its own setup step; deferred-job
Scheduler setup does not import or execute the application runtime. Lifecycle
commands preserve stored application records as they exist and never run the
Owner-controlled data migration catalog. Backup and restore fail read-only if
the official asset-generation migration is not complete, with directions to
the Owner's **Apply Updates** action.

The recovery bucket has no browser CORS and no runtime-account access. The
human installer/deployer has object administration. `GIBBERISH` deterministically
locates the bucket; keep the encrypted settings snapshot and its key off-machine.

Document History can browse the private runtime bucket's retained noncurrent
HTML generations by date. Listing and reads require current view access to that
Page or Project and fetch only its document objects. These checkpoints expire
under the existing 14-week lifecycle; restoring one creates an ordinary live
edit after pinning the current version. This does not expose the recovery bucket
or full-installation backup contents to the application.

## Automatic and manual backups

`backup create` chooses one whole-minute PITR timestamp, exports every kind and
namespace from `(default)`, inventories entity asset descriptors at the same
read time, and copies those exact Storage generations into a self-contained
manual backup. The manual backup remains until explicitly deleted.
`manifest.json` is create-only and written last, so incomplete prefixes are
neither listed nor consumed.

Google's scheduled automatic backups remain provider-managed and expire at the
end of their configured retention. `backup prepare` converts a selected
automatic backup into the same self-contained manual-backup format so it can be
restored with its exact referenced files or converted to a portable archive.
The command accepts the displayed automatic-backup ID and resolves its full
provider resource only within the saved target project; missing or ambiguous
IDs fail without creating recovery resources.
Delete invalidates the manifest before removing the exact prefix. A sanitized
summary is projected into the private runtime bucket for the authenticated
Admin view; backup objects and provider URIs remain confined to the
operator-only recovery bucket.

## Portable archives

Archive consumes one complete manual backup. Without an ID it first creates one.
It imports Datastore into a temporary named database, stages bounded pages in
owner-only local SQLite, replaces provider keys with typed portable identities,
and reads only generation-bound recovery copies. Ordinary content uses its
stored hash, users use a digest of their case-normalized unique email, and
hashless reserved models use a key-partition-independent internal identity
while retaining their explicit reserved role for target mapping.
Each archive asset retains its original runtime generation as provenance, while
the recovery catalog's separate generation pins the immutable copied object
used for every metadata read and byte download.

Output is either `archives/<backup-id>/` or a ZIP. It contains:

- a key-free portable JSON contract and machine schema;
- canonical document HTML;
- local referenced assets;
- checksums, inventory, and relationships; and
- a network-free Owner-oriented site at `site/index.html`.

Archives contain private Owner-visible content and are not encrypted.
They intentionally omit operational analytics, internal site/configuration
records, transient notifications, and unnamed automatic document history.
Named (pinned) document versions are retained with their exact saved document
asset and shown beneath the page or project that owns them.
Publication is atomic; `manifest.json` is the final ZIP entry. `archive
validate` checks paths, hashes, counts, identities, relations, links, assets,
and the absence of recognizable Datastore keys without network access. It is a
read-only integrity check: pass either the published archive directory or ZIP
path, normally the path printed by `archive`. A successful summary reports the
archive ID plus its portable entity and file counts; it does not modify the
archive or contact Google Cloud.

The archive code has three dependency layers within `installer/data_lifecycle/`:
`portable.py` owns the format constants, identities, value codec, record
validators, shard writer, and bundled schema; `validation.py` uses that format
to inspect complete directories and ZIPs; `import_planner.py` owns the read-only
`ImportPlanner`, including `plan_bundle()` validation and loading. Import the
planner from its own module. The format and standalone validator do not import
planning or restore workflows. Provider clients and application modules are not
loaded when importing the portable format; GeoPoint decoding retains its lazy
SDK value-type import.

Manual and provider-managed backups remain complete restore artifacts rather
than owner-facing archives. Google-managed automatic backups cannot filter
individual kinds, and pinned and unnamed document history share one physical
Datastore kind, so backup creation preserves both. This avoids importing
history rows whose exact Storage generations were not retained.

PITR and automatic backups remain inside Google Cloud and are limited by their
retention windows. A portable archive is instead an independent, downloadable
copy containing provider-independent data, rendered documents, and referenced
files. It can be validated without Google access, but it is not accepted as the
input to the in-place restore command; restore uses the manual backup ID.

Interrupted work resumes only for the exact project, command, backup, and
output. Failed scratch databases and private staging state remain for targeted
inspection/retry. Successful publication survives cleanup failure; rerunning
the exact command finishes cleanup.

Long-running Firestore work is polled within the lifecycle operation's bounded
six-hour budget. Each status request has a short timeout, and transient provider
or network timeouts are retried from the saved operation name rather than
aborting an otherwise healthy clone, export, or import. Restore shows progress
during its fixed request drain, whole-minute safety selection, safety clone,
and manual-backup import phases.

## Restore model

Restore merges the manual backup into `(default)`:

- matching keys are overwritten;
- missing manual-backup keys are recreated; and
- live keys absent from the manual backup remain.

Provider import supplies the exact key-overlay semantics; restore does not
compare application `modified` timestamps.

## Restore safety sequence

During a mutating restore, the installer takes these steps in order.

1. Pause deferred-job recovery and the Cloud Tasks queue, then switch traffic
   to maintenance.
2. Let in-flight tasks and requests on the prior App Engine version drain.
3. Capture a FULL-view queue audit, purge the queue, and record when the
   queue is empty.
4. Create a PITR safety clone of the quiescent database and record live asset
   generations.
5. Import the recovery data and copy exact recovery asset bytes to runtime
   paths.
6. Rebind entity asset descriptors to the copied generations.
7. Discard nonterminal jobs, locks, Scheduler control, and active operation
   pointers.
8. Perform relation-aware validation, then clear Redis so no pre-restore
   cache entry can survive the database merge.
9. Regenerate only task-uncompletion deliveries represented by durable Task
   markers.
10. Restore traffic and queue/Scheduler state, write an audit, and delete
    the safety clone.

After a successful restore, the console directs the Owner to **Admin → Site
Settings → Maintenance**, where the Owner selects **Refresh Cache**. That
explicit application-owned action must complete before cache-backed search and
navigation are treated as verified. **Apply Updates** remains a separate upgrade
action and is necessary only when the deployed application reports pending data
migrations. The installer clears Redis using the saved setup connection, but it
does not import application migrations, Flask, or authorization to transform
records or rebuild user-scoped cache projections.

Cloud Tasks has no atomic list-and-purge receipt; the queue audit is an
observation after producers are paused. Ordinary purged deliveries are not
replayed because their durable workflows recover from application records.

## Failure behavior

`--dry-run` performs reads only, reports overwrite/recreate counts, and ends
with an explicit confirmation that no provider or application resources were
changed. Its safety-clone collision guard uses the database-list API so the
expected absence of the proposed clone is not presented as a provider error. A
mutating run stores local and secret-free remote journal checkpoints and resumes
only the same project/manual backup.

The journal records acceptance of the purge request and verification of an
empty queue separately. If verification is interrupted, the next run checks
again without repeating the purge. After verification, a restart preserves
recreated deliveries in the paused queue and reuses their Cloud Tasks names
when retrying scheduling.

Failure leaves the application in maintenance with the safety clone and asset
versions available for diagnosis. Restore does not automatically roll back.
If clearing Redis fails, restore does not regenerate task deliveries or resume
traffic or the queue. Retrying the same restore resumes at cache clearing;
completed import and validation steps are not repeated.
The Admin **Backups & Archives** tab is informational; restore and delete remain
exact-confirmation operator commands.

## Restore journal compatibility

Restore journals are resumable only when they describe the current in-place
`(default)` database workflow and match the exact application version. Released
versions `v0.1.0` and `v0.2.0` did not include lifecycle restore journals, so
there is no released named-database cutover format to migrate.

For same-version journals that predate the queue verification flag, a recorded
safety snapshot time proves the initial empty-queue check succeeded.

Pre-release journals that target a separate named database or describe rollback
are never executed. The installer rejects them before confirmation or provider
mutation with guidance to inspect and archive the obsolete journal before
starting a current in-place restore. Named databases remain part of the active
design only as temporary, targeted safety clones and archive scratch databases.

## Change checklist

- Keep the recovery bucket outside runtime credentials.
- Bind every manual backup to one database read time and exact asset generations.
- Write publication manifests last.
- Keep archives provider-key-free and validate them offline.
- Pause producers and capture a safety clone before mutating restore.
- Regenerate only work with a durable application marker.
- Make resume identity exact and cleanup targeted.
