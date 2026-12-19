# Durable Data Migrations

Data migrations turn persisted source shapes into the current canonical shape.
They are explicit operator actions: setup and application startup never run
transforms automatically.

Implementation lives in
`lagniappe/core/tools/database/migrations.py` and
`lagniappe/core/tools/database/migration_steps/`. The owner-facing controls are
under **Admin → Site Settings → Maintenance**.

`migration_steps/base.py` owns the shared value types, execution context,
raw-row scanning, and bounded audit-result helpers. Both the catalog/ledger
runner and versioned steps import that support directly; steps must not import
`migrations.py`. The package initializer exposes only shared value types, so
importing the base does not load historical transforms. Import versioned
implementations from their specific modules. Existing public framework names
remain available through `migrations.py` for callers of that facade.

## Operator workflow

After deploying a release that includes migrations:

1. Sign in as an application Administrator.
2. Open **Admin → Site Settings → Maintenance**.
3. Click **Apply Updates**.
4. Resolve any linked failure and retry.
5. Click **Refresh Cache** after every migration is current.
6. Smoke-test the affected features.

**Refresh Cache** rebuilds derived Redis and search state. It does not transform
Datastore records, and the route rejects the request until migrations are
current.

Refresh loads nested permission dependencies in bounded batches. Individual
malformed records are skipped while the remaining cache is rebuilt; Maintenance
shows processed/skipped counts and up to 100 linked errors for review. Retry
after repairing those records. Infrastructure failures still stop the refresh.
Deleted optional Forms are treated as absent and restrictions are recalculated
from surviving sources, without rewriting or individually re-saving records.

## Catalog and ledger

`MIGRATION_CATALOG` is an ordered tuple of immutable `MigrationDefinition`
values. Each entry has:

- a strictly increasing `sequence`;
- a stable `id`;
- the release in `introduced_in`;
- an operator-facing `label`; and
- an idempotent `runner`.

Append new work to the catalog. Once an entry ships, do not reuse its ID,
change its sequence, or redefine its purpose. Follow-up corrections belong in
a new entry so every installation sees the same ordered catalog. The
`introduced_in` value is catalog metadata used to group migrations in the
Maintenance UI; correcting it does not invalidate an existing completion
record or cause the migration to run again.

Each entry has a Datastore ledger record:

```text
site/data-migration:<migration-id>
```

The record stores catalog identity and release metadata, execution state,
completion version and build, timestamps, and bounded attempt details. The
ledger schema, migration ID, and sequence are audited against the catalog;
`introduced_in` is not part of execution identity. Absence means pending;
persisted states are `running`, `failed`, and `complete`. Completion remains
sticky across application releases and catalog release-metadata corrections.

`site/data-migrations-control` is the renewable execution lease. It prevents
concurrent owner requests. A stale `running` entry is presented as interrupted;
the next retry records that attempt and resumes at the first incomplete entry.

Site Settings summarizes the catalog as:

- `current`: every entry is complete;
- `pending`: at least one entry has not run or is blocked by an earlier entry;
- `running`: another request owns the active lease;
- `failed`: the first incomplete entry failed or was interrupted; or
- `audit-error`: stored ledger identity or payload conflicts with the catalog.

Completed release groups are collapsed. Incomplete groups show attempts,
repairs, errors, and links to the affected application surface.

File-ownership (`FIL-001`, `FIL-002`) failures link to the affected File, using its display
name or filename when available. Saved failures from builds that recorded only
keys gain those links when Site Settings loads, without rerunning the migration
or rewriting audit history. Only old unlinked failures require a bounded batch
of file-name reads; missing files retain an “Open file” link.

The 2.0 follow-up migrations are append-only. `FIL-002` persists a Task File's
current Page in the unindexed `task_page` relation and removes its direct `page` link. A directly
attached File keeps `page` and has neither `task` nor `task_page`. The migration
normalizes legacy TaskHistory ownership to the live Task, recalculates stale
`task_page` values, and preserves private staged uploads without inferring an
attachment from that derived field. An interim singular `task`/`page` pair that
matches the Task's Page becomes `task`/`task_page`; conflicting direct ownership
still requires repair. The preceding `FIL-001` resolves legacy plural
`pages`/`tasks` references and reports multiple attachments, including a Page and
a Task on that same Page, without discarding either reference.

`RST-002` sorts and deduplicates local Form/Page
restriction arrays, removes the old owner bypass token, and converts owner-only
settings to admin-only. Page and Form arrays remain independent local sources;
their effective restrictions combine at load and cache projection time. The
migration never stores inherited Form groups on a Page. Refresh Cache after
both migrations complete so cached permissions and fingerprints use the new
representations. Stop ordinary traffic and older app processes before deploying
this change. **Refresh Cache** fully clears the existing cache, recreates its
indexes, and reloads all entities; complete it after **Apply Updates** and before
reopening traffic. Startup alone does not replace old permission projections.

The 3.0.0 migrations are also append-only:

- `PLK-001` (**Backfill page linked_pages**, `migration_steps/v3_0_page_links.py`)
  scans active `Page` submissions (including internal `Link` cells inside Table
  fields), resolves live page and user-page references, deduplicates and drops
  self/dead targets, and writes the indexed `linked_pages` relation powering
  Page Info **Referenced by** backlinks.
- `THS-001` (**Backfill task history timestamps**,
  `migration_steps/v3_0_task_history_timestamps.py`) scans all `TaskHistory`
  entities and guarantees both `completed_on` and `created` are stored as
  indexed, timezone-aware UTC `datetime` values (falling back across each other,
  `modified`, or UTC epoch when missing) so Expanded Task History queries can
  use the composite `(-completed_on, -created, __key__)` index cleanly.

Run **Refresh Cache** after both 3.0.0 migrations complete so search keywords
and expanded filter projections rebuild across existing records.

## When a migration is required

Add a migration when a release changes the stored shape or meaning of durable
data, such as:

- renaming, splitting, or nesting persisted properties;
- normalizing a source value type;
- materializing canonical data required by current code; or
- repairing a known source shape across active, inactive, or history records.

Do not add one for frontend-only changes, cache projections, or defaults that
the runtime can compute safely.

## Authoring a migration

### Define stable identity

Append the next `MigrationDefinition`. Put substantial transforms in a named
module under `migration_steps/`; the catalog should remain easy to scan.

### Make the transform deterministic

A transform should:

- accept one raw Datastore record;
- validate the source and canonical values it reads;
- preserve unrelated and unknown fields;
- prefer an already-valid canonical value;
- return the same result on repeated runs;
- report whether the candidate changed; and
- describe deterministic cleanup with `MigrationChange(..., repairs=...)`.

Raise `MigrationDataError` only when choosing a result would lose meaning or
damage unrelated data. Unambiguous invalid values should be corrected or
removed and reported as successful repairs.

The framework clones records and writes only validated changed candidates. Do
not construct typed entities from malformed source properties or call ordinary
save hooks unless their timestamps, cascades, and relation effects are part of
the migration design. Cloud Storage reads must treat missing objects and invalid
metadata as entity failures; blob mutation requires its own backup and recovery
plan.

### Use bounded runners

The runner receives a `MigrationContext` containing the raw query factory,
writer, Datastore client, and lease heartbeat. Import shared helpers from
`migration_steps/base.py`. Prefer `scan_kind`, filter by
kind and `type`, include inactive and history rows when relevant, and keep
writes within `MIGRATION_CHUNK_SIZE`. Batch relation reads instead of fetching
one related entity per record.

A runner may continue examining unrelated records after one record fails. The
catalog itself is fail-stop: a failed entry is checkpointed, later entries do
not run, and a retry resumes at that entry.

### Make diagnostics actionable

Every entity-specific failure or repair must include a link to the affected
application screen, using `scan_kind(..., reference=...)` or equivalent structured
detail metadata (`url` and `link_label`). Use the record's display name or filename
when available, with a readable fallback such as “Open file.” Keep the raw key in
the audit detail for diagnostics; it must not be the only way an operator can
identify or reach the record.

Choose a destination that remains usable with the malformed data being reported
and gives the operator a way to inspect or repair it. If the normal record screen
cannot handle that state, link to an appropriate repair or settings screen instead.
Internal failures without a record should explain the corrective action and link
to relevant settings when applicable.

Saved failures must benefit from diagnostic improvements too. When older attempt
details contain only keys, add safe links in the status projection without
requiring another migration run or rewriting audit history. Batch and bound any
extra reads needed for readable labels. Preserve diagnostic text as text when
rendering labels and messages.

### Design for an in-progress deployment

Application reads must remain correct before, during, and after the operator
applies updates. Partial execution and retry must be safe, and rollback needs a
forward conversion plan. If one deployment cannot meet those constraints,
redesign the data change.

## Required tests

Cover at least:

- representative source data becoming canonical;
- canonical data remaining unchanged;
- precedence when both shapes are present;
- deterministic invalid values becoming linked repairs;
- ambiguous data failing without mutating its record;
- idempotence on a second transform call;
- discovery of all intended kinds, types, inactive rows, and history rows;
- ordered checkpointing, fail-stop behavior, and retry;
- completion remaining current under a later build;
- fresh-install baselining;
- bounded attempt details with readable links for failures and repairs, including
  older saved failures when adding link support; and
- a usable link destination for the malformed state being reported.

Use focused unit tests and add route or frontend coverage when the response
envelope or Maintenance UI changes. Follow
[TESTING_WRITING_TESTS.md](TESTING_WRITING_TESTS.md), then run:

```bash
venv/bin/python -m ty check
```

## Fresh installations

Database initialization detects a newly seeded empty database.
`initialize_fresh_install()` then records every bundled catalog entry as
complete with source `fresh-install`; it does not execute transforms. Any site
with existing data or ledger state follows the normal pending workflow.

## Failure recovery

`POST /l/site-update` returns `200` only when the final catalog state is
`current`. Pending, running, failed, interrupted, and audit-error results return
`409`; a second request during a live run observes the lease rather than
starting another runner.

For a record failure, repair the linked entity or correct the migration,
deploy if necessary, and apply updates again. Never edit immutable ledger
identity fields to bypass work. Resolve an `audit-error` only after comparing
the stored record with the checked-in catalog.

Migration code and completion records are durable release infrastructure. Keep
catalog entries available for every installation the project allows to update,
and replace ledger storage only through a deliberate ledger-schema migration.
