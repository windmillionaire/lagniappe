# Backend Filters

The filter system lets users create saved filter conditions on categories and projects, then query entities matching those conditions. It spans four layers: frontend widgets, backend entities, a Redis JSON cache, and a JSONPath query engine.

## Architecture

```
Frontend (filterBar.ts widget)
  │
  ├── GET  /filters/{key}/condition  → Build condition UI
  ├── GET  /filters/{key}/options    → Get comparator + value inputs
  ├── GET  /filters/{key}/test       → Preview/query filter results (mode=rows)
  ├── POST /filters/{key}/save       → Save filter (bar JSON response)
  └── GET  /filters/{key}            → Load saved filter conditions or redirect to filtered view
         │
         ▼
Routes (web/routes/filters/main.py)
  │
  ├── Parse the bounded v1 request contract
  ├── Resolve fields and values through the viewer's authorized catalog
  └── Produce an immutable CompiledFilter
         │
         ▼
Filter Entity (core/entities/filter.py)
  │
  ├── Stores the canonical versioned contract as JSON
  ├── Recompiles saved data for each viewer before use
  └── Adapts and validates legacy compact definitions at runtime
         │
         ▼
FilterCache (core/tools/filters/cache.py)
  │
  ├── Builds entity filter indices (entity.to_filter_index)
  ├── Stores as Redis JSON keyed by parent hash and format scope
  └── Queries with FilterExpression → JSONPath
         │
         ▼
FilterExpression (core/tools/filters/build.py)
  │
  └── Converts FilterDefinitions to JSONPath queries
```

## Value Alignment

The critical design constraint: the same field identifier must be consistent across the entire stack.

```
Frontend condition DTO: field="{field.filter_key}"
Condition.field:        Property or SubmissionField object
FilterDefinition.field: field.filter_key
Cache index key:        field.filter_key (from entity.to_filter_index())
JSONPath query:         @["{field}"] where field = FilterDefinition.field
```

For values, the same alignment applies -- `field.filter_value` is used consistently in definitions and cache indices.

Dynamic form/model selectors use their related entity hash for frontend
disambiguation and the relation field's `filter_key` for cache storage. The
authorized catalog maps the selector back to its exact attached entity.

## Versioned Request Contract

Browser preview/save requests and saved filters use this envelope:

```json
{
  "version": 1,
  "conditions": [
    {
      "source_id": "entity-hash",
      "field": "name",
      "comparator": "substring",
      "values": ["urgent"]
    }
  ]
}
```

The client never supplies field type or entity-valued flags. The compiler
derives those from the viewer's current catalog, validates referenced entities
and attached-form scope, normalizes values, and returns `CompiledFilter`.
`FilterCache.query()` and `query_roots()` reject every other input type.

The envelope is limited to 32 KiB, 12 effective predicates (including injected
form selectors), 25 values per condition, and 512 UTF-8 bytes per string or
identifier. Malformed JSON/envelopes return `400`; well-formed invalid,
unavailable, or oversized filters return `422`.

Repeated compact `definition` values remain a request compatibility input and
legacy saved top-level lists remain readable. Both are converted to v1 and
fully recompiled without trusting their stored type flags. New saves write v1;
there is no write-on-read migration.

## Condition (`entities/condition.py`)

Represents a single filter condition. A condition has:

- An **entity** to filter on (the category or project)
- A **field** within that entity (a Property or SubmissionField with `FilterMixin`)
- A **comparator** (equals, contains, greater than, etc.)
- A **value** to compare against

### Setting a Condition

`set_value(form_values, default_comparator)` processes form input:

1. Normalizes values to a list
2. For boolean fields, maps to `IS_TRUE`/`IS_FALSE` comparator
3. For list fields with multiple values, auto-selects `CONTAINS_ANY`
4. For string fields with multiple values, auto-selects `IN`
5. Creates a `FilterDefinition` with the field's `filter_key`, `field_type`, comparator, and normalized value

### Initializing from a Saved Filter

`initialize(entity_hashes_map)` restores a condition from a stored `FilterDefinition`:

1. Looks up the entity by hash
2. Finds the field in the entity's `filters.fields` dict
3. Sets the comparator and value from the definition

### Details for Display

`details` returns display information including entity-valued fields resolved to names. Lazy-loads related entities from cache if needed.

## Filter Entity (`entities/filter.py`)

Stores a saved filter configuration. Properties:

| Property | Description |
|---|---|
| `parent` | The Category or Project being filtered |
| `creator` | The User who created the filter |
| `related` | Entities referenced by conditions (for relationship loading) |
| `table` | Column configuration for displaying results |
| `definitions` | Canonical v1 contract, compiled to `FilterDefinition` objects on access |
| `conditions` | Condition objects created from definitions |

### Creation

`Filter.create(entity, compiled_filter, temporary=False)`:

1. Creates a new Filter entity
2. Stores the compiler's canonical contract
3. Stores only the authorized related entities returned by compilation
4. Initializes display conditions from the derived predicates

Saved filters retain parent-scoped sharing semantics. A direct run recompiles
for its current viewer. Stale or inaccessible filters never query Redis;
view-only users do not see them, while parent editors receive a generic
deletable unavailable row.

### Filter Table

`FilterTable` (in `properties/filter.py`) generates the column configuration for displaying filter results. It includes the entity name column plus columns derived from the filter conditions (fields that implement `ColumnMixin`).

## Filters Property (`properties/base_filters.py`)

Each filterable entity (Category, Project) has a `filters` property that provides:

- `fields` -- dict of filterable fields keyed by `filter_key`. Includes both entity properties and form submission fields that implement `FilterMixin`.
- `entity_fields` -- additional entity-valued fields (form references, etc.)
- `conditions` -- serialized field metadata for the frontend filter builder UI (field key, label, kind, icon)

## FilterCache (`tools/filters/cache.py`)

Caches entity filter indices in Redis JSON for fast querying.

### Cache Key

Projects and Categories use the parent hash and the `all-v4` format scope.
The first read rebuilds projections from older scopes. Each query checks the
viewer's permissions after loading the matching entities.

### Building the Cache

Categories fetch active Pages in batches of 100. A Page can belong through its
model Category, its additional Categories, or both. Projects fetch all their
Tasks, including completed Tasks, and their filterable relations. Both use
`entity.to_filter_index()` to build the RedisJSON document. A Page's own task
list uses `database_get.page_tasks()` and applies the viewer's permissions.

One worker holds a renewable Redis lease per parent. Concurrent readers share
its published index. After a committed edit, writers record the member hash
and its current parent hashes before looking up published indexes. Page and
Task changes have independent bounded histories. A builder reloads if its
parent or a member changed, or if its history no longer covers the scan.
Each Category retry starts at the first page with an empty result. A Redis
transaction verifies ownership and publishes the complete index with its expiry.

A clean index needs one RedisJSON read to check for refresh markers. An
incremental refresh watches the document and reloads marked members. It removes
deleted members, Tasks that moved to another Project, and Pages that became
inactive or left this Category. A racing edit or expiry causes a retry.
If a builder stops, its lease expires and a waiting reader can take over.

### Querying

`query(compiled_filter)` builds a `FilterExpression` from validated definitions,
executes it as a JSONPath query against the cached JSON, loads the matching
entity IDs with `Entities.fetch(..., request=Fetch.direct())`, and keeps only
entities the current user may view. `query_roots(compiled_filter)` uses `Fetch.root()`
for refresh membership checks that do not need relationships.

The AI `query_workspace_filter` compiles and queries this same contract and
cache. It differs only after matching: full `to_ai` Task projection requires a
nested fetch for completion and parent-Page-derived relations that the browser
table does not render. Projection errors are isolated per row and reported in a
bounded `serialization_errors` list, so a legacy record cannot turn otherwise
valid filter results into an opaque API 500. The comparator expression and
shared cache query are unchanged.

### Background Updates

In production, cache updates are deferred to Cloud Tasks (`process.update_cache` endpoint) to avoid blocking the request. In development, they run synchronously.

## FilterExpression (`tools/filters/build.py`)

Converts a list of `FilterDefinition` objects into a JSONPath query string. Each definition becomes a single JSONPath condition, and all conditions are AND-joined.

### JSONPath Patterns by Comparator

| Comparator | JSONPath Pattern |
|---|---|
| `IS_TRUE` | `@["field"] == true` |
| `IS_FALSE` | `@["field"] == false` |
| `EQUALS` (string) | `@["field"] =~ "(?i)^value$"` |
| `EQUALS` (non-string) | `@["field"] == value` |
| `GREATER_THAN` / `LESS_THAN` | Encoded numeric comparison |
| `GREATER_EQUAL` / `LESS_EQUAL` | Encoded numeric comparison |
| `BETWEEN` | Inclusive pair of encoded numeric comparisons |
| `CONTAINS` | Array membership plus scalar fallback |
| `IN` | Equality against each encoded value |
| `SUBSTRING` | Case-insensitive, regex-escaped literal match |
| `CONTAINS_ANY` | Membership against each encoded value |

The final query wraps all conditions: `$..[?((@.id) && (cond1) && (cond2))].id`

Field names use bracket notation and JSON encoding. Plain string comparisons
use case-insensitive regex predicates. For punctuation, quotes, backslashes,
Unicode, or control characters, `FilterCache` first runs the remaining Redis
predicates, then compares those cached candidate values literally in Python.
This avoids RedisJSON versions silently missing escaped regex operands such as
`Dr. Rivera`. Matching IDs still pass through normal entity permission checks.
These queries transfer candidate projections instead of only IDs; other queries
retain the existing Redis-only path. Unsupported comparators raise rather than
silently generating an incomplete expression.

## Routes (`lagniappe/web/routes/filters/main.py`)

All routes are on the `filters` blueprint (`/filters` prefix).

| Route | Method | Purpose |
|---|---|---|
| `/filters/{key}/condition` | GET | Build a condition: returns field options or a completed filter badge |
| `/filters/{key}/options` | GET | Get comparator/value inputs for a selected field |
| `/filters/{key}/test` | GET | Query: create temporary filter, build cache synchronously, query, return table rows (`mode=rows`) or preview table |
| `/filters/{key}/save` | POST | Save: create persistent filter, return saved filter bar JSON |
| `/filters/{key}` | GET | Run: load saved filter conditions (`format=bar`) or redirect to the filtered index view |
| `/filters/{key}/get` | GET | Get all saved filters for an entity as bar JSON |
| `/filters/{key}/delete` | DELETE | Delete a saved filter |

## Frontend Integration

The `FilterBar` widget (`src/script/widgets/filterBar.ts`) manages the inline
filter bar UI on category indexes and project tasks tabs. Server-rendered
condition popovers produce explicit condition DTOs; running or saving wraps them
in one v1 `contract` parameter. The test endpoint returns filtered table rows
(`mode=rows`) directly into `IndexTable`, while `save` and `get` return JSON for
the saved-filters popover. Saved filter links (`/filters/{key}`) redirect to the
parent view with `?filter={key}` and hydrate the filter bar automatically.
