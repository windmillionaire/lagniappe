# Backend Entity Properties

Read this guide before changing `lagniappe/core/properties/`, form schema
storage, asset properties, or a property's cache/AI/filter/table projection.

## Property lifecycle

`EntityProperties` stores property classes and lazily creates instances with
their owning entity. Ordinary access delegates through the entity, while rich
consumers use the property object itself.

| Base | Storage contract |
| --- | --- |
| `Property` | In-memory value with an explicit unset sentinel. |
| `DBProperty` | Reads and writes a key in `entity.db`; supports JSON encoding. |
| `AssetProperty` | Resolves an entity asset and writes through Cloud Storage. |
| `ProcessProperty` | Reads and writes one section of a shared JSON process record. |
| `Submission` | Manages typed fields from a form schema as one property collection. |

`Property` distinguishes unset, explicit `None`, `False`, and empty containers.
`DBProperty` treats `(None, [], {})` as blank unless a subclass overrides
`_blank_values` to preserve an otherwise blank value.

Do not use truthiness to decide whether a field was loaded or submitted. Use
`is_set`, `value`, and the property's normalization contract.

Home list sections are separate from the entity `Property` hierarchy. Their
`HomeProperty` constructor requires `user=viewer`; Home binds that user into
each section factory. Queries, visibility checks, and counts use the bound
user instead of Flask-Login or a mutable test default.

Entity descriptions and file summaries strip HTML tags while preserving internal
line breaks, blank lines, and spacing from textarea input. File summaries also
trim surrounding whitespace. The shared `strip_tags()` helper still collapses
whitespace by default; multiline properties opt into `preserve_whitespace=True`.

## Context mixins

Mixins provide a projection and mark the property as eligible for that context.

| Mixin | Projection |
| --- | --- |
| `CacheMixin` | `cache_key`, `cache_value` for search/detail indexes. |
| `ColumnMixin` | `column_value`, `sort_value`, ordering, selection, and editability. |
| `DetailsMixin` | Compact `details_key` / `details_value`. |
| `AIMixin` | Permission-aware `ai_key` / `ai_value`. |
| `FilterMixin` | Filter key, normalized value, type, and options. |
| `DateMixin` | User-timezone display and comparable filter/sort values. |
| `SearchMixin` | Submission text included in full-text search. |
| `RelatedEntityMixin` | One attached related entity. |
| `RelatedEntityListMixin` | An attached list of related entities. |
| `AssetMixin` | Entity-level asset read/write/copy/delete behavior. |
| `SubmitterMixin` | Form schema and submission behavior. |

Add a mixin only when the property belongs in that projection. A new property
does not automatically become searchable, filterable, or model-visible.

`entity.kind` reads the stored type; `entity_kind` is the class discriminator
used to construct entities and Datastore keys. The display exception is a Page
backed by a User: its stored kind is `page`, but its details/cache kind is
`user`. `tools/cache/details.py::identify_entity()` maps that display projection
back to the Page identity. Cached details do not need an `entity_kind` field.

## DB-backed relationships

Relation properties store keys and receive entity instances through
`Entities.fetch()` followed by `Entity.attach()`. They do not perform hidden
per-property reads. Accessing an unattached stored relation captures an
`UnloadedRelationError` with request, caller, entity, property, and key context,
then returns `None` or `[]`.

Missing targets are omitted from the attached value without rewriting the
owner during a read. The mutation path that owns a relationship decides when
to replace its stored keys. This keeps reads side-effect free and makes
relationship cleanup explicit.

`PageCategories` stores a Page's model separately from additional categories.
Removing the model does not promote another selected category. A Page with no
model or categories uses `Uncategorized Pages`; a Page with categories but no
model uses its first category only for parent display projections.

Page creation and updates register page-specific forms on ordinary categories
for form selection and filtering. This registry does not grant permissions.
Re-registering an existing form checks stored keys without loading the category's
other forms. `Uncategorized Pages` is a grab-bag and is excluded from that
registration, whether assigned automatically or supplied explicitly. Its pages
can still have their own forms; creation and updates do not read or extend any
legacy `forms` references on the fallback category.

## Submissions

`FormSubmission` and `RowSubmission` build fields from the attached schema.
Stored fields receive their backend value; absent fields remain unset. The
submission's stored projection omits unset and blank values, so an empty
submission removes `db["submission"]`.

Browser submissions reject malformed nonempty Email, Time, Date, and Number
values with a field-labeled `ValidationError`. Numbers must be finite; Email
uses the existing address pattern against the entire value. Missing or blank
optional values remain valid, and numeric zero remains an answer. Page and Task
update routes return HTTP 422 without saving the submission on validation
failure. This browser boundary does not change AI/import normalization policy
or retroactively validate stored answers.

Date fields accept calendar dates in the acting user's timezone and store UTC
datetimes. DateMixin uses the property's explicit user when there is no browser
session; table column fields inherit their table's user. AI values, form values
and displayed columns convert back through that same user context. AI proposals
should preserve supplied calendar days as YYYY-MM-DD without converting to UTC.

Aggregate projections are intentionally separate:

| Projection | Use |
| --- | --- |
| `value` | Raw typed field values. |
| `form_value` | Browser form rendering. |
| `ai_value` | Model context. |
| `filter_value` | Saved-filter index. |
| `search_value` | Labeled full-text index fields. |

Internal form links store compact entity-detail snapshots inside the
submission. A Task separately maintains `linked_pages` for live relationship
and permission behavior. Task history keeps its submission snapshot immutable.
Browser form submission and row-validation routes preflight changed internal
links against target `VIEW` permission before mutating any field. AI, import,
and other trusted service callers do not implicitly acquire browser-session
policy; see the submitted-reference boundary in
[BACKEND_WEB_PERMISSIONS.md](BACKEND_WEB_PERMISSIONS.md#submitted-reference-boundary).

Checkboxes illustrate the unset contract: an absent stored checkbox projects
as `None`; a complete submit without the checkbox input validates it to
explicit `False`.

Uncompleting a Task clears its submission while retaining its Form and task
settings. History preserves completed answers and checklist items. Filling from
history is a manual action for the current form; it does not establish repeating
submission defaults.

## Canonical form schemas

`properties/schema.py::canonicalize_schema()` is the durable schema-shape
authority. It validates fields and table columns, normalizes input types and
conditions, supplies defaults, and enforces unique IDs without mutating its
input. The `todo` type is valid only on task forms.

All durable assignment flows converge on `Schema.value` and should prefer
`Form.set_schema()`: builder saves, accepted AI form creation, ingress-created forms,
category/report operations, and direct updates. Browser builder defaults are a
presentation convenience, not a persistence contract.

AI-generated static task-form fields use `content_markdown` only at the model
boundary. `Schema.validate_ai()` removes that model-only field, renders it
through the shared AI Markdown policy, and stages the resulting HTML sidecar
on the Form. `Form.set_html_field()` does not write Storage; the common Form
save mutation publishes staged content with the schema. Raw model `html`, non-string Markdown,
static content on generated Page forms, and static fields in additive report
schema updates are rejected. Existing stored sidecars are not migrated; Form
read projections apply the Form-content policy before browser `innerHTML` use.
Single-field Task and TaskHistory HTML requests render only the requested field,
using the same current or historical definition and sanitization rules. Complete
original-submission responses still render all static sections.

`tools/forms/drafts.py` validates builder drafts and guards every ordinary Form
save against removal or representation changes to saved fields, options, and
table columns outside the guarded change workflow. Relabeling preserves IDs
and stored option values. Builder Save supplies the complete schema/HTML draft,
an opaque saved baseline, and a request identity; a receipt recognizes a retry
before its image uploads are consumed. Copy publishes an independent Form and
never saves the source draft.

Builder Save and Copy retain temporary image uploads until publication succeeds.
Each attempt creates its own image copies. A rejected attempt removes only its
own copies so a retry can reuse the upload. The route cleans up the temporary
source after success.

Forms have two independent change indicators in `properties/form.py`:

- `version` is a content fingerprint for cache invalidation. Schema metadata,
  field order, form type, and published HTML/image fingerprints affect it;
  the display name and Storage paths do not.
- `generation` is the integer representation generation for saved answers.
  Missing values default to zero, including legacy Forms. Publication advances
  it only when `requires_submission_conversion()` finds that existing answers
  need conversion: removed answer fields/options/columns or changed value
  representations. Labels, additions, ordering, static HTML, and computed status
  do not advance it. Older `version` and `schema_version` values are not
  interpreted as generations.

Before replacing a generation, publication preserves its FormHistory schema
and independent private HTML/image objects. Deleting a Form preserves its last
generation at the deletion boundary. Compatible saves do not create history.
Original-completion and TaskHistory readers use the current Form while its
generation matches, and resolve FormHistory only for an older or missing Form.
Presentation changes within one generation therefore remain visible in those
readers. Historical asset requests authorize the referencing Task or TaskHistory;
FormHistory is not directly viewable through generic entity or asset endpoints.
An unavailable generation is reported explicitly without guessing from old
content-version records or changing saved answers.

The guarded change workflow advances affected flat current submissions,
including completed Tasks, to the new generation while preserving their original
completion envelopes and TaskHistory records. See
[BACKEND_JOBS.md](BACKEND_JOBS.md#form-changes) for preflight, application,
publication, and recovery.

Form evolution code lives in `tools/forms/`. Import the focused owner directly;
the package initializer deliberately does not import or re-export workflows:

| Owner | Responsibility |
| --- | --- |
| `contracts.py` | Persisted change keys, answer fields, JSON/size checks, and populated-value predicate. |
| `conversions.py` | Schema differences and deterministic/AI-candidate value validation. |
| `population.py` | The shared cursor query and loading boundary for attached Page/Task submissions. |
| `definitions.py` | Current, pending, and historical generation readers, completion guards, and history projections. |
| `drafts.py` | Draft validation, content staging, archives, and guarded publication. |
| `schema_updates.py` | Schema operations, permission-checked impact previews, and candidate validation. |
| `changes.py` | Change reservation, application, mutation guards, status, and recovery. |

Contracts and conversions do not import publication or change workflows.
Definition readers resolve pending and historical generations without importing
those workflows; entity-registry access remains local to readers that need it.
Previews and the deferred adapter use `population.py` directly. The local
draft-save import of change orchestration remains intentional: Save delegates
incompatible edits to that workflow, while ordinary publication reads only the
shared persisted-state contract.

`schema_format` records the storage format independently from the content
fingerprint and submission generation. During a data update, readable rows remain projectable so
the Administrator workflow can report malformed values instead of silently
discarding them. See [DATA_MIGRATIONS.md](DATA_MIGRATIONS.md).

## Assets and processes

`AssetMixin` owns an entity's asset descriptors and delegates bytes to
`tools/database/assets.py`. Asset deletion is post-commit cleanup; a provider
failure cannot make the Datastore outcome ambiguous.

Document checkpoints keep current HTML and Yjs assets, not an automatic history
entry per save. Replaced document blobs are retired after commit through ordinary
mutation cleanup; named versions and legacy history are separate preserved
records. Text reads/copies honor recorded Storage generations. See
[SYNC_DOCUMENTS.md](SYNC_DOCUMENTS.md#versions-and-recovery).

`ProcessProperty` stores named sections such as extraction, summary, and task
scheduling in a shared JSON document. A process property declares its DB key,
section ID, and allowed dynamic attributes. Cross-record orchestration remains
in a service, not in the property.

## File organization

Property modules use domain prefixes (`page_*`, `task_*`, `file_*`, `user_*`,
`form_*`) and `common_*` for genuinely shared behavior. Base classes use
`base_*`. Keep a new property with the entity or concern it serves; split a
module when unrelated durable contracts begin sharing only a filename.
