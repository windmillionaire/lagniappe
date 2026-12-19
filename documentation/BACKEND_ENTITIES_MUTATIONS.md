# Backend Entity Mutations

Entity persistence is planned before it is executed. This boundary keeps
root writes, dependent repairs, cache work, and provider cleanup explicit and
makes partial failure observable.

## Save flow

`Entity.save()` delegates to `Entities.save()`. The registry selects the
entity-kind planner under `lagniappe/core/mutations/` and produces a
`MutationPlan` containing:

- complete root writes;
- property-masked dependent writes;
- durable deletes and survivor repairs;
- cache/search effects; and
- asset cleanup and other post-commit work.

`mutations/registry.py` owns the explicit kind-to-planner catalog.
`MutationPlanBuilder` receives its `planner_for` lookup from the save, delete,
document-checkpoint, or form-change entry point; the base builder does not
import the catalog. Builders used only for masked/root writes or parent touches
need no lookup. Any caller that plans standard roots or consumes standard
intents must supply one.

Every entity passed directly to `Entities.save(*entities)` is a complete root
write. Lifecycle properties, requirements, process serialization, and the full
`exclude_from_indexes` set are prepared by the executor.
If a dependency touch carries a different instance of the same entity, the
complete root save supplies the authoritative instance for both the durable
write and cache refresh, regardless of planning order. A shallow dependency
copy must never replace the complete root's fields or permission requirements.
Dependency ordering tracks completed entity keys and removes each ready write
by object identity. Mutation-effect equality excludes its entity and dependencies,
so equal-looking effects for different roots must remain distinct.

An entity may declare `retired_fields` for obsolete stored keys. The executor
discards those keys while preparing any otherwise-requested complete save,
allowing old records to converge without a global data migration.

Domain code can register typed `MutationIntent` values while it changes an
entity. `standard` means another complete domain write; `patch` and `touch`
name narrow dependent changes; cache-state and search-delete intents are
post-commit effects. Intents are consumed only after all durable writes and
deletes succeed, so a failed commit can be retried from the same domain state.

Form publication stages new HTML at isolated Storage paths, then atomically
commits its references and Form changes with exact source-row guards. Publication
reads the saved Form at the explicit save boundary; Form construction and ordinary
row access do not retain a second row or intercept database reads. The saved
source supplies the compatibility check, prior generation, restriction comparison,
and concurrency guard. Creating a Form never queues permission reconciliation:
there are no existing submissions to update. Content edits invalidate submission
revisions without queuing permission work. An existing Form's restriction change
queues reconciliation after the durable save, with failed dispatches remaining
retryable.
A conversion preserves the previous Form generation and its independent HTML/image
assets in FormHistory; compatible saves only refresh the content fingerprint.
`ExactEntityState` includes the absence of additional
properties, so concurrently adding a restriction is detected even if the
modified timestamp is unchanged. Document checkpoints retain their narrower
property-subset guards. The shared executor also collects history-creation
and completion guards. A rejected compare-and-set raises `MutationConflict`
before any durable Datastore mutation. Builder Save rechecks its baseline on retry and
preserves concurrent restrictions. Known rejected attempt blobs are removed
with generation-qualified deletion; ambiguous commit failures retain objects
until their references can be reconciled. Replaced live HTML is deleted only after
an accepted commit; independently archived generation assets remain intact.

Representation-changing builder Saves stage a `pending_form_change` and deferred
job rather than publishing the schema immediately. The executor fences affected
writes and deletes using the current pending marker and generation. Migration
application uses explicit, lease-guarded answer masks and normal projection/cache
effects; successful publication uses the same archive and exact-source guards
above. See [BACKEND_JOBS.md](BACKEND_JOBS.md#form-changes).

## Property masks

Masked writes use Datastore `update`, not a partial upsert. A missing row is
not recreated from an incomplete document. Use a mask when the contract owns a
small dependent change, such as:

- touching a list owner's `modified` timestamp;
- updating an exact mirrored relationship;
- persisting one task default field; or
- advancing document assets/history independently from the parent lifecycle.

`save_root(entity, property_mask=...)` is a low-level root-only write. It keeps
the complete index-exclusion set but deliberately skips lifecycle values,
intent consumption, and cache work. `touch()` uses the same boundary with a
`modified` mask.

Collaborative documents have two masks. `save_document_checkpoint()` writes
only `assets` and `document_history` and refreshes the document cache without
changing the parent fingerprint. `advance_document_parent()` later touches the
Page/Project and list owner when the changed document leaves its active
lifecycle. See [SYNC_DOCUMENTS.md](SYNC_DOCUMENTS.md).

## Delete flow

`Entities.delete()` uses the same planner/executor boundary. It:

1. resolves cascade and survivor effects (batching multi-page and multi-task
   cascade queries via `IN`-chunked Datastore lookups);
2. merges repeated survivor instances by key;
3. commits survivor unlinks and durable deletes;
4. runs cache, search, and blob cleanup (parallelized inline for small batches
   and offloaded to OIDC-authenticated `POST /process/delete-blobs` Cloud Tasks
   in chunks of 100 when more than 5 blobs are queued, with inline parallel
   fallback); and
5. returns a `MutationOutcome` that separates durable commit from post-commit
   completion.

Deleting a Form archives its current generation and deletes the Form in the same
guarded Datastore transaction. A concurrent Form edit rejects both operations.
The mutation writer accepts explicit `deletes` alongside writes for this atomic
boundary. When a plan has concurrency guards, its remaining durable deletes also
commit with the guarded writes so that a racing migration cannot be bypassed.

A post-commit Redis or Storage failure never rolls back or obscures the durable
result. Callers must inspect and report post-commit errors when their workflow
needs them.

Category deletion cascades to its Pages. Page deletion removes its current
Tasks, directly owned Files, and Filters. Each deleted Task takes its full
history with it, including snapshots recorded on earlier Pages. Project deletion
removes its ModelTasks and orphaned Forms. Non-owning references are preserved
unless the mutation contract declares a survivor repair.

Category deletion preserves Pages that still belong to another Category and
deletes those with no remaining Category. Decide this before removing the
Category: ordinary Page category removal can assign the Uncategorized Pages
fallback. Surviving Page repairs persist both `categories` and `model` so a
deleted model Category cannot remain as a stale durable reference.

## Mutation contracts

`core/definitions/mutation_contracts.py` is the machine-readable inventory for
persisted entity kinds and DB-backed relations. Each relation declares:

- source and target types;
- cardinality and storage shape;
- durable authority and mutation gateway;
- save effects; and
- source/target delete policy.

Query-derived edges are included with `persisted=False`. Virtual Site/Home
objects and non-persisted Conditions are outside the registry. Unregistered
persisted kinds fail instead of receiving generic mutation behavior.

Inspect the inventory with:

```bash
venv/bin/python run.py mutation-contracts --kind task --json
venv/bin/python run.py mutation-contracts --check
```

Run the check whenever a persisted kind, relation, cascade, property mask, or
post-commit effect changes.

## Fetch depth and relation loading

Reads are explicit about the total graph promised to a consumer:

| Request | Available graph | Relation batches for a typed root |
| --- | --- | --- |
| `Fetch.root()` | Roots only. | 0 |
| `Fetch.direct()` | Roots and their direct relations. | At most 1. |
| `Fetch.nested(because=...)` | Roots, direct relations, and their relations. | At most 2. |

Starting from keys adds one root-loading batch. Nested fetching stops after two
relationship levels: at most three batches from keys, or two from loaded roots.

Nested reads require a registered `FetchReason`. Request authentication loads
the session User and user Page with `Fetch.direct()`. Task and File permission
boundaries use `Fetch.nested()` so effective restrictions have their Page and
Form dependencies loaded. History authorization resolves the live Task as a
nested root, because its current Page can differ from the historical Page.
Other handlers declare the graph needed at the point of use. Attached relations
are reused, so only missing second-level keys need another batch.

`DEBUG_TRACING` records the declared depth, reason, stage, key counts, and
database read counts. Strict relation checks make an unplanned relation access
visible rather than allowing an implicit N+1 read.

## Fingerprints and cache effects

`modified` represents dependency invalidation, not only direct content edits.
Changing a Page can touch its Category owners because their rendered Page lists
changed. Those owners receive new fingerprints and ETags even though their own
form fields did not change.

Page/Form restriction changes and Page/Task attached-Form changes mark a pending
permission-source invalidation. The source's full save advances the Tasks
collection fingerprint in its Datastore batch and queues permission
reconciliation after durable success. The pending marker survives commit
failure for retry; incidental masked touches do not consume it.
Page/Form save planners pass their already-resolved Category/Project owner keys
to reconciliation so completion can refresh those lists without another owner
query. Reconciliation supplements those hints with raw Category/Project keys
from its root Page/Task batches, preserving their deduplicated union across
continuations before the final touch. Finding these owners requires no relation
expansion and does not depend solely on the Category's Form registry.

Redis search/detail refresh, filter-index updates, cache invalidation, and blob
deletion happen after durable success. The browser receives entity revisions
from mutation responses and obtains collection changes through durable site
fingerprints. Do not move those authorities into Redis.

## Before changing a mutation

Trace the whole effect, not just the root method:

1. Find the kind and relation entries in `mutation_contracts.py`.
2. Read the kind planner and any property methods that register intents.
3. Identify every dependent fingerprint and survivor relation.
4. Separate durable changes from reconstructable/provider effects.
5. Add focused unit coverage for commit failure, retry, and delete behavior.
6. Run `mutation-contracts --check` and
   `venv/bin/python -m ty check`.

## File ownership

Direct Page attachments store `page`. Task attachments store `task` and the
unindexed `task_page` ancestry key, with no direct `page`. File saves recalculate
`task_page` from the Task and clear incompatible links; the primary link supplies
File permissions and restrictions. Unattached upload/report Files stay private
and unsearchable; `report_user` identifies the uploader allowed to view staged
content. Task form uploads retain their signed, actor-and-scope-bound attachment
claims until final attachment. A TaskHistory's `files` are non-owning references; the
live Task remains the permission owner after a completion is archived. Removing
a current attachment does not erase that ownership. `File.move_to()` updates
current Task attachment lists and both owners' refresh intents.

Report `attach_file` assigns an unowned upload but never changes an existing
owner. Repeating the same attachment writes no File state; a different owner
requires explicit `move_file`. TaskHistory attachments retain the live Task as
owner and cannot bypass this check. Ordinary links can reference a File elsewhere
without changing its ownership, permissions, or deletion lifecycle.

Report saves update the Report and its parent/user lists without touching input
Files. Upload, summary, and execution operations save the Files they change.

Deleting a Page or Task deletes its owned Files, including history-only Task
attachments, and removes surviving history references. Combining Tasks transfers
all owned Files before deleting the old Task. Moving a Task updates its owned
Files' `task_page` and `requires` through masked writes. A pending Task move survives a
failed durable commit for retry. Page Files tabs and the Page-only File delete
cascade query `page` to select only direct Page attachments.

Upgrade and repair steps are documented in
[Durable Data Migrations](DATA_MIGRATIONS.md).

File ownership updates use explicit empty `MutationIntent.depends_on` tuples
for reverse links and owner touches. Those key-list writes do not depend on the
File's computed fields; the File's `requires` calculation depends on its owner.
Other patch/touch intents retain their default dependency on the emitting entity.

AI report batches reuse working entities and submit their final states together.
Report input Files and their loaded relations are copied into that workspace;
only committed versions replace the Report's in-memory inputs. Discarding a batch
therefore cannot leak a staged attachment or summary into its retry.
Additional transaction guards are consumed after every successful upsert, including
masked writes; they must not remain attached to an in-memory entity and reject its
next save. Report document appends stage Storage uploads and merge masked document
writes and named history into that same commit before publishing collaborative state.
The working map also adopts staged relationship patches and keeps their targets
bound to the same entity instance. Related Form registration refreshes its attached
entity cache immediately, so later edits in a batch retain earlier registrations.
