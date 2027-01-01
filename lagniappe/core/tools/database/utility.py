"""Entity creation, persistence, deletion, and site fingerprinting."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from copy import copy
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, cast

from google.api_core.exceptions import ServiceUnavailable
from google.cloud.datastore import Entity, Key
from google.cloud.datastore.transaction import Transaction

from lagniappe import CONFIG
from lagniappe.core.definitions.default import DefaultEnum

from .core import DATA, KINDS
from .defaults import DEFAULT_USER_FORM, DEFAULT_USER_PAGE
from .filter import Filter, Query
from .transactions import retry_aborted

if TYPE_CHECKING:
    from lagniappe.core.entities.entity import Entity as DomainEntity
    from lagniappe.core.entities.site import Site

    from .get import Identifier

PREFIX = CONFIG.PREFIX


def stored_row(entity: DomainEntity | Entity) -> Entity:
    """Return the keyed row for persistence, including SDK-compatible row subclasses."""
    row = getattr(entity, "db", entity)
    if not isinstance(row, dict) or getattr(row, "key", None) is None:
        raise ValueError("A persistent Datastore entity requires a key.")
    return cast(Entity, row)


def stored_key(row: Entity) -> Key:
    """Queries return persisted entities, each with its Datastore key."""
    key = row.key
    if key is None:
        raise ValueError("A queried Datastore entity has no key.")
    return key


class ExactEntityState(dict):
    """Guard a complete saved row, including absence of additional properties."""


class PageSubmissionState(ExactEntityState):
    """A full Page form edit leaves the revision-bound notes hint to its reader."""

    @staticmethod
    def with_current_note_hint[Row: dict[str, object]](
        row: Row, current: dict[str, object]
    ) -> Row:
        result = copy(row)
        for name in ("has_notes", "notes_checked_revision"):
            if name in current:
                result[name] = current[name]
            else:
                result.pop(name, None)
        return result


def initialize() -> bool:
    """Initialize data services and seed default reserved models if absent."""
    DATA.initialize()

    existing = Query(KINDS.models).filter(Filter().eq("reserved", True)).fetch_all()
    fresh_install = False

    if not existing:
        fresh_install = not any(
            Query(kind).fetch_one() for kind in KINDS if kind is not KINDS.site
        )
        partial = DATA.datastore.key(KINDS.models.value)
        keys = DATA.datastore.allocate_ids(partial, 2)

        default_user_form = Entity(keys[0])
        default_user_form.update(DEFAULT_USER_FORM)

        default_user_category = Entity(keys[1])
        default_user_category.update(DEFAULT_USER_PAGE)
        default_user_category["form"] = default_user_form.key

        DATA.datastore.put_multi([default_user_form, default_user_category])

    return fresh_install


def create_entity(key: Key) -> Entity:
    """Create a new Datastore Entity with the given key."""
    return Entity(key)


def create_key(entity_kind: str, parent: Identifier) -> Key:
    """Allocate a new Datastore key for the given entity kind and optional parent."""
    return create_keys(entity_kind, parent, 1)[0]


def create_keys(entity_kind: str, parent: Identifier, count: int) -> list[Key]:
    """Allocate a bounded group of numeric keys with one kind and parent."""
    if not 1 <= count <= 50:
        raise ValueError("Allocate between 1 and 50 keys at a time.")
    kind = KINDS[entity_kind].value
    if parent and isinstance(parent, Key):
        partial = DATA.datastore.key(kind, parent=parent)
    elif parent and (parent_key := getattr(parent, "key", None)):
        partial = DATA.datastore.key(kind, parent=parent_key)
    else:
        partial = DATA.datastore.key(kind)
    return DATA.datastore.allocate_ids(partial, count)


def create_named_key(
    entity_kind: str, identifier: int | str, parent: Identifier = None
) -> Key:
    """Create a stable complete key for an idempotent internal record."""
    kind = KINDS[entity_kind].value
    parent_key = getattr(parent, "key", parent)
    if parent_key:
        return DATA.datastore.key(kind, identifier, parent=parent_key)
    return DATA.datastore.key(kind, identifier)


class Fingerprint(Enum, metaclass=DefaultEnum):
    """Maps entity types and URL segments to site fingerprint identifiers."""

    # kind name
    category = "categories"
    project = "projects"
    model = "projects"
    page = "pages"
    ingress = "ingress"
    task = "tasks"
    form = "forms"
    user = "users"
    group = "users"
    public_group = "users"
    note = "home"
    notification = None
    report = "reports"
    automation = "reports"

    # url segment
    categories = category
    projects = project
    pages = page
    tasks = task
    forms = form
    users = user
    notes = note
    activity = note
    notifications = notification
    reports = report

    DEFAULT = None


DATASTORE_BATCH_LIMIT = 500
UNGUARDED_LEAF_DELETE_KINDS = frozenset(
    {"task_history", "file", "note", "mention_marker", "message"}
)


@dataclass(frozen=True)
class GuardedMutationUnit:
    """One atomic guarded Datastore transaction bounded by DATASTORE_BATCH_LIMIT."""

    writes: tuple[tuple[DomainEntity, tuple[str, ...] | None], ...] = ()
    deletes: tuple[DomainEntity, ...] = ()
    guards: tuple[tuple[Key, Mapping[str, object] | None], ...] = ()


def _dedupe_guards(
    guards: Iterable[tuple[Key, Mapping[str, object] | None]],
) -> tuple[tuple[Key, Mapping[str, object] | None], ...]:
    unique: list[tuple[Key, Mapping[str, object] | None]] = []
    by_key: dict[Key, list[Mapping[str, object] | None]] = {}
    for key, expected in guards:
        seen = by_key.setdefault(key, [])
        if any(
            type(existing) is type(expected) and existing == expected
            for existing in seen
        ):
            continue
        seen.append(expected)
        unique.append((key, expected))
    return tuple(unique)


def _entity_key(entity: DomainEntity) -> Key:
    key = entity.key
    if key is None:
        raise ValueError("A guarded mutation entity requires a Datastore key.")
    return key


def _entity_kind_name(entity: DomainEntity) -> str | None:
    kind = getattr(entity, "entity_kind", None)
    if isinstance(kind, str) and kind:
        return kind
    raw_type = entity.db.get("type")
    return raw_type if isinstance(raw_type, str) and raw_type else None


def _write_fingerprint_names(entity: DomainEntity, mask: tuple[str, ...] | None) -> frozenset[str]:
    if not _advances_site_fingerprint(entity, mask):
        return frozenset()
    names: set[str] = set()
    raw_type = entity.db.get("type")
    if isinstance(raw_type, str) and (name := Fingerprint[raw_type].value):
        names.add(name)
    if (
        (mask is None or "restricted_to" in mask)
        and raw_type in {"page", "form"}
        and getattr(entity, "_permission_sources_changed", False)
        and (task_name := Fingerprint["task"].value)
    ):
        names.add(task_name)
    return frozenset(names)


def _delete_fingerprint_names(entity: DomainEntity) -> frozenset[str]:
    if not _advances_site_fingerprint(entity, None):
        return frozenset()
    raw_type = entity.db.get("type")
    if isinstance(raw_type, str) and (name := Fingerprint[raw_type].value):
        return frozenset((name,))
    return frozenset()


def _fingerprints_for_operations(
    writes: Sequence[tuple[DomainEntity, tuple[str, ...] | None]],
    deletes: Sequence[DomainEntity],
) -> list[Entity]:
    fingerprint_entities = [
        entity.db for entity, mask in writes if _advances_site_fingerprint(entity, mask)
    ]
    fingerprint_entities.extend(
        entity.db for entity in deletes if _advances_site_fingerprint(entity, None)
    )
    if any(
        (mask is None or "restricted_to" in mask)
        and entity.db.get("type") in {"page", "form"}
        and getattr(entity, "_permission_sources_changed", False)
        for entity, mask in writes
    ):
        # One collection invalidation replaces a write to every affected Task.
        fingerprint_entities.append({"type": "task"})
    return (
        update_site_fingerprints(*fingerprint_entities) if fingerprint_entities else []
    )


def _pack_guarded_items(
    items: Sequence[
        tuple[
            tuple[tuple[DomainEntity, tuple[str, ...] | None], ...],
            tuple[DomainEntity, ...],
            frozenset[str],
        ]
    ],
    *,
    guards_for: Iterable[tuple[Key, Mapping[str, object] | None]],
    guard_keys_by_item: Sequence[set[Key]] | None = None,
    shared_guards: tuple[tuple[Key, Mapping[str, object] | None], ...] = (),
    guards_by_key: Mapping[Key, tuple[tuple[Key, Mapping[str, object] | None], ...]] | None = None,
    limit: int = DATASTORE_BATCH_LIMIT,
) -> list[GuardedMutationUnit]:
    """Pack indivisible write/delete items into guarded units within ``limit``."""
    if not items:
        return []
    static_guards = tuple(guards_for)
    keyed_guards = guards_by_key or {}
    units: list[GuardedMutationUnit] = []
    chunk_writes: list[tuple[DomainEntity, tuple[str, ...] | None]] = []
    chunk_deletes: list[DomainEntity] = []
    chunk_fps: set[str] = set()
    chunk_guard_keys: set[Key] = set()

    def flush() -> None:
        if not chunk_writes and not chunk_deletes:
            return
        if static_guards:
            unit_guards = static_guards
        else:
            collected: list[tuple[Key, Mapping[str, object] | None]] = []
            for key in chunk_guard_keys:
                collected.extend(keyed_guards.get(key, ()))
            collected.extend(shared_guards)
            unit_guards = _dedupe_guards(collected)
        units.append(
            GuardedMutationUnit(
                writes=tuple(chunk_writes),
                deletes=tuple(chunk_deletes),
                guards=unit_guards,
            )
        )
        chunk_writes.clear()
        chunk_deletes.clear()
        chunk_fps.clear()
        chunk_guard_keys.clear()

    for idx, (item_writes, item_deletes, item_fps) in enumerate(items):
        item_ops = len(item_writes) + len(item_deletes)
        if item_ops + len(item_fps) > limit:
            raise ValueError(
                f"Atomic guarded mutation unit has {item_ops + len(item_fps)} mutations; "
                f"limit is {limit}."
            )
        next_fps = chunk_fps | item_fps
        if (chunk_writes or chunk_deletes) and (
            len(chunk_writes) + len(chunk_deletes) + item_ops + len(next_fps) > limit
        ):
            flush()
        chunk_writes.extend(item_writes)
        chunk_deletes.extend(item_deletes)
        chunk_fps.update(item_fps)
        if guard_keys_by_item is not None:
            chunk_guard_keys.update(guard_keys_by_item[idx])
    flush()
    return units


def _validate_write_masks(
    writes: Sequence[tuple[DomainEntity, tuple[str, ...] | None]],
) -> None:
    for entity, mask in writes:
        if mask == ():
            raise ValueError("Property-masked writes require at least one property")
        if mask is not None and getattr(entity.key, "is_partial", False):
            raise ValueError("Property-masked writes require a complete entity key")


def plan_guarded_mutation_units(
    writes: Sequence[tuple[DomainEntity, tuple[str, ...] | None]],
    guards: Iterable[tuple[Key, Mapping[str, object] | None]],
    *,
    deletes: Sequence[DomainEntity] = (),
    limit: int = DATASTORE_BATCH_LIMIT,
) -> list[GuardedMutationUnit]:
    """Split guarded writes and deletes into dependency-safe transactions <= ``limit``.

    When everything fits in one Datastore commit (counting site fingerprints),
    returns a single atomic unit. Otherwise:
    - unguarded leaf deletes run first (checking all guards) so parents remain
      discoverable on partial failure and conflicts abort before parent deletes;
    - non-archive writes run next with their own guards plus unmutated/form-delete guards;
    - non-form deletes run next with their own guards plus unmutated/form-delete guards;
    - each deleted Form runs last, paired atomically with its FormHistory write(s).
    """
    deduped_guards = _dedupe_guards(guards)
    guard_keys = {key for key, _expected in deduped_guards}
    all_fps: set[str] = set()
    for entity, mask in writes:
        all_fps.update(_write_fingerprint_names(entity, mask))
    for entity in deletes:
        all_fps.update(_delete_fingerprint_names(entity))
    if len(writes) + len(deletes) + len(all_fps) <= limit:
        return [
            GuardedMutationUnit(
                writes=tuple(writes),
                deletes=tuple(deletes),
                guards=deduped_guards,
            )
        ]

    form_deletes = [entity for entity in deletes if _entity_kind_name(entity) == "form"]
    form_delete_keys = {_entity_key(entity) for entity in form_deletes}
    paired_history_by_form: dict[Key, list[tuple[DomainEntity, tuple[str, ...] | None]]] = {
        _entity_key(entity): [] for entity in form_deletes
    }
    remaining_writes: list[tuple[DomainEntity, tuple[str, ...] | None]] = []
    for entry in writes:
        entity, _mask = entry
        if _entity_kind_name(entity) == "form_history":
            target_form_key = entity.db.get("form")
            if not isinstance(target_form_key, Key) or target_form_key not in paired_history_by_form:
                parent_key = getattr(entity.key, "parent", None)
                target_form_key = (
                    parent_key
                    if isinstance(parent_key, Key) and parent_key in paired_history_by_form
                    else None
                )
            if target_form_key is not None and target_form_key in paired_history_by_form:
                paired_history_by_form[target_form_key].append(entry)
                continue
        remaining_writes.append(entry)

    leaf_deletes: list[DomainEntity] = []
    parent_deletes: list[DomainEntity] = []
    for entity in deletes:
        entity_key = _entity_key(entity)
        if entity_key in form_delete_keys:
            continue
        if _entity_kind_name(entity) in UNGUARDED_LEAF_DELETE_KINDS and entity_key not in guard_keys:
            leaf_deletes.append(entity)
        else:
            parent_deletes.append(entity)

    guards_by_key: dict[Key, list[tuple[Key, Mapping[str, object] | None]]] = {}
    for guard in deduped_guards:
        guards_by_key.setdefault(guard[0], []).append(guard)
    frozen_guards_by_key = {
        key: tuple(items) for key, items in guards_by_key.items()
    }
    mutated_keys = {_entity_key(entity) for entity, _mask in writes} | {
        _entity_key(entity) for entity in deletes
    }
    unmutated_guards = tuple(
        guard for guard in deduped_guards if guard[0] not in mutated_keys
    )
    form_delete_guards = tuple(
        guard for guard in deduped_guards if guard[0] in form_delete_keys
    )
    parent_delete_keys = {_entity_key(entity) for entity in parent_deletes}
    parent_delete_guards = tuple(
        guard for guard in deduped_guards if guard[0] in parent_delete_keys
    )
    phase_b1_shared_guards = _dedupe_guards(
        (*unmutated_guards, *parent_delete_guards, *form_delete_guards)
    )
    phase_b2_shared_guards = _dedupe_guards((*unmutated_guards, *form_delete_guards))

    units: list[GuardedMutationUnit] = []
    # Phase A: leaf deletes check every guard (nothing mutated yet) before removing children.
    leaf_items = [
        ((), (entity,), _delete_fingerprint_names(entity)) for entity in leaf_deletes
    ]
    units.extend(
        _pack_guarded_items(
            leaf_items,
            guards_for=deduped_guards,
            limit=limit,
        )
    )

    # Phase B1: non-archive writes with self-guards plus unmutated and deleted-form guards.
    write_items = [
        (((entity, mask),), (), _write_fingerprint_names(entity, mask))
        for entity, mask in remaining_writes
    ]
    write_guard_keys = [{_entity_key(entity)} for entity, _mask in remaining_writes]
    units.extend(
        _pack_guarded_items(
            write_items,
            guards_for=(),
            guard_keys_by_item=write_guard_keys,
            shared_guards=phase_b1_shared_guards,
            guards_by_key=frozen_guards_by_key,
            limit=limit,
        )
    )

    # Phase B2: non-form deletes with self-guards plus unmutated and deleted-form guards.
    parent_items = [
        ((), (entity,), _delete_fingerprint_names(entity)) for entity in parent_deletes
    ]
    parent_guard_keys = [{_entity_key(entity)} for entity in parent_deletes]
    units.extend(
        _pack_guarded_items(
            parent_items,
            guards_for=(),
            guard_keys_by_item=parent_guard_keys,
            shared_guards=phase_b2_shared_guards,
            guards_by_key=frozen_guards_by_key,
            limit=limit,
        )
    )

    # Phase C: each deleted Form stays atomically paired with its FormHistory write(s).
    form_items = []
    form_guard_keys: list[set[Key]] = []
    for form in form_deletes:
        form_key = _entity_key(form)
        histories = tuple(paired_history_by_form.get(form_key, ()))
        fps = set(_delete_fingerprint_names(form))
        keys: set[Key] = {form_key}
        for history, mask in histories:
            fps.update(_write_fingerprint_names(history, mask))
            keys.add(_entity_key(history))
        form_items.append((histories, (form,), frozenset(fps)))
        form_guard_keys.append(keys)
    units.extend(
        _pack_guarded_items(
            form_items,
            guards_for=(),
            guard_keys_by_item=form_guard_keys,
            shared_guards=unmutated_guards,
            guards_by_key=frozen_guards_by_key,
            limit=limit,
        )
    )
    return units


def save_guarded_mutation_units(units: Sequence[GuardedMutationUnit]) -> None:
    """Commit pre-planned atomic guarded transaction units in order."""
    for unit in units:
        if not unit.writes and not unit.deletes:
            continue
        _validate_write_masks(unit.writes)
        fingerprints = _fingerprints_for_operations(unit.writes, unit.deletes)
        _save_guarded_mutations(
            unit.writes,
            fingerprints,
            unit.guards,
            deletes=unit.deletes,
        )


def _put_multi_chunked(rows: Sequence[object]) -> None:
    if not rows:
        return
    if len(rows) <= DATASTORE_BATCH_LIMIT:
        DATA.datastore.put_multi(list(rows))
        return
    for offset in range(0, len(rows), DATASTORE_BATCH_LIMIT):
        DATA.datastore.put_multi(list(rows[offset : offset + DATASTORE_BATCH_LIMIT]))


def save(*entities: DomainEntity | Site) -> None:
    """Persist entities to Datastore and update their site fingerprints."""
    to_save = {e.key: e.db for e in entities if getattr(e, "key", None)}
    to_update = update_site_fingerprints(*to_save.values())

    _put_multi_chunked(list(to_save.values()) + to_update)


def _advances_site_fingerprint(entity, mask):
    fields = set(mask or ())
    if entity.db.get("type") == "notification":
        return False
    if entity.db.get("type") == "page" and fields and fields.issubset({
        "deferred_job", "has_notes", "notes_checked_revision",
    }):
        return False
    if not fields:
        return True
    return not (
        entity.db.get("type") in {"page", "project"}
        and "document_history" in fields
        and fields.issubset({"assets", "document_history"})
    )


def _put_mutation(writer, entity, property_mask=None):
    """Queue one full or property-masked Datastore mutation."""
    writer.put(entity)
    if property_mask is None:
        return
    mutation = writer.mutations[-1]
    mutation.update = mutation.upsert
    mutation.property_mask.paths.extend(property_mask)


@retry_aborted
def acknowledge_user_cache(key: Key, revision: str | int) -> bool:
    """Clear only the invalidation that the browser actually observed."""
    with DATA.datastore.transaction() as transaction:
        current = DATA.datastore.get(key, transaction=transaction)
        if current is None:
            return False
        if not current.get("invalidate_cache"):
            return True
        if revision != current.get("cache_invalidation_revision", "legacy"):
            return False
        current["invalidate_cache"] = False
        _put_mutation(transaction, current, ("invalidate_cache",))
    return True


def save_mutations(
    writes: Iterable[tuple[DomainEntity, Iterable[str] | None]],
    *,
    guards: Iterable[tuple[Key, Mapping[str, object] | None]] | None = None,
    deletes: Iterable[DomainEntity] = (),
) -> None:
    """Persist full and property-masked writes with their collection revisions.

    ``writes`` contains ``(typed_entity, property_mask)`` pairs. A ``None`` mask
    is a normal full upsert. A non-empty mask is converted to an ``update``
    mutation so a missing row fails rather than being recreated with only the
    selected properties. Optional typed ``deletes`` commit with these writes;
    when guards are supplied, both use the same transaction.
    """
    writes = [
        (entity, None if mask is None else tuple(dict.fromkeys(mask)))
        for entity, mask in writes
        if getattr(entity, "key", None)
    ]
    deletes = list({
        entity.key: entity for entity in deletes if getattr(entity, "key", None)
    }.values())
    if not writes and not deletes:
        return

    _validate_write_masks(writes)

    if guards:
        units = plan_guarded_mutation_units(writes, guards, deletes=deletes)
        return save_guarded_mutation_units(units)
    fingerprints = _fingerprints_for_operations(writes, deletes)
    operations: list[tuple[str, object, tuple[str, ...] | None]] = [
        ("write", entity.db, mask) for entity, mask in writes
    ]
    operations.extend(("fingerprint", fingerprint, None) for fingerprint in fingerprints)
    operations.extend(("delete", entity.key, None) for entity in deletes)
    for offset in range(0, len(operations), DATASTORE_BATCH_LIMIT):
        with DATA.datastore.batch() as batch:
            for op, target, mask in operations[offset : offset + DATASTORE_BATCH_LIMIT]:
                if op == "write":
                    _put_mutation(batch, target, mask)
                elif op == "fingerprint":
                    batch.put(target)
                else:
                    batch.delete(target)


@retry_aborted
def _save_guarded_mutations(writes, fingerprints, guards, *, deletes=()):
    total = len(writes) + len(fingerprints) + len(deletes)
    if total > DATASTORE_BATCH_LIMIT:
        raise ValueError(
            f"Guarded Datastore transaction has {total} mutations; "
            f"limit is {DATASTORE_BATCH_LIMIT}."
        )
    with DATA.datastore.transaction() as transaction:
        guarded_pages = check_mutation_guards(transaction, guards)
        for entity, mask in writes:
            row = entity.db
            if mask is None and (current := guarded_pages.get(row.key)) is not None:
                row = PageSubmissionState.with_current_note_hint(row, current)
            _put_mutation(transaction, row, mask)
        for fingerprint in fingerprints:
            transaction.put(fingerprint)
        for entity in deletes:
            transaction.delete(entity.key)


def check_mutation_guards(
    transaction: Transaction, guards: Iterable[tuple[Key, Mapping[str, object] | None]]
) -> dict[Key, Entity]:
    """Check every precondition and return Page rows whose notes hints must survive full writes."""
    guards = tuple(guards)
    keys = list(dict.fromkeys(key for key, _expected in guards))
    current_rows = {}
    # Datastore Lookup accepts at most 1,000 keys per request.
    for offset in range(0, len(keys), 1000):
        batch = keys[offset:offset + 1000]
        missing = []
        rows = DATA.datastore.get_multi(batch, missing=missing, transaction=transaction)
        current_rows.update((row.key, row) for row in rows)
        current_rows.update((row.key, None) for row in missing)
        # The SDK retries deferred keys, but can exhaust its retry loop without
        # resolving them. Only explicitly missing rows satisfy absence guards.
        if any(key not in current_rows for key in batch):
            raise ServiceUnavailable("Datastore did not resolve all mutation guards; retry.")
    guarded_pages = {}
    for key, expected in guards:
        current = current_rows[key]
        if isinstance(expected, PageSubmissionState) and current is not None:
            # Compare all other properties, including additions and removals.
            expected = PageSubmissionState.with_current_note_hint(expected, current)
            guarded_pages[key] = current
        conflict = (
            current is not None if expected is None else
            current is None or (
                dict(current) != expected if isinstance(expected, ExactEntityState) else
                any(current.get(name) != value for name, value in expected.items())
            )
        )
        if conflict:
            from lagniappe.core.exceptions import MutationConflict
            raise MutationConflict("Saved state changed while saving; reload and retry.")
    return guarded_pages


def save_raw(*entities: Entity) -> None:
    """Persist raw Datastore entities without running typed entity save hooks.

    Maintenance migrations use this path so malformed legacy properties do not
    need to survive typed entity construction. Site fingerprints still change,
    while business timestamps and unrelated fields remain untouched.
    """
    to_save = {
        entity.key: entity for entity in entities if getattr(entity, "key", None)
    }
    if not to_save:
        return

    to_update = update_site_fingerprints(*to_save.values())

    _put_multi_chunked(list(to_save.values()) + to_update)


def delete_entities(entities: Iterable[DomainEntity]) -> None:
    """Delete durable rows and update fingerprints in bounded Datastore batches."""
    to_delete = {e.key: e.db for e in entities if getattr(e, "key", None)}
    if not to_delete:
        return
    to_update = update_site_fingerprints(
        *(
            entity
            for entity in to_delete.values()
            if entity.get("type") != "notification"
        )
    )

    operations: list[tuple[str, object]] = [("put", entity) for entity in to_update]
    operations.extend(("delete", key) for key in to_delete)
    for offset in range(0, len(operations), DATASTORE_BATCH_LIMIT):
        with DATA.datastore.batch() as batch:
            for op, target in operations[offset : offset + DATASTORE_BATCH_LIMIT]:
                if op == "put":
                    batch.put(target)
                else:
                    batch.delete(target)


def delete_blobs(
    private_paths: Sequence[str],
    public_paths: Sequence[str],
    *,
    generation_deletes: Sequence[dict[str, object]] = (),
    allow_async: bool = True,
) -> list[str]:
    """Delete post-commit storage blobs and return provider error messages."""
    from . import blob_cleanup

    return blob_cleanup.delete_blobs(
        private_paths,
        public_paths,
        generation_deletes=cast(
            "Sequence[blob_cleanup.GenerationBlobDelete]", generation_deletes
        ),
        allow_async=allow_async,
        data_services=DATA,
    )


def update_site_fingerprints(*entities: Mapping[str, object]) -> list[Entity]:
    fingerprints = {
        Fingerprint[kind].value
        for entity in entities
        if isinstance(kind := entity.get("type"), str)
    }
    records: list[Entity] = []
    for name in fingerprints:
        if not name:
            continue
        record = DATA.datastore.entity(key=DATA.datastore.key("site", name))
        record["fingerprint"] = str(uuid.uuid4())
        records.append(record)

    return records


def advance_site_fingerprints(*kinds: str) -> None:
    """Publish completed projection changes through the existing channels."""
    records = update_site_fingerprints(*({"type": kind} for kind in kinds))
    if records:
        DATA.datastore.put_multi(records)


def site_fingerprint(path: str) -> str | None:
    """Return the current fingerprint UUID for a URL path, creating one if needed."""
    return site_fingerprints((path,)).get(path)


def site_fingerprint_keys(paths: Iterable[str]) -> dict[str, Key]:
    """Resolve channel paths to their canonical durable revision keys."""
    paths = tuple(dict.fromkeys(path for path in paths if isinstance(path, str)))
    indexes = {}
    for path in paths:
        parts = [part for part in path.split("/") if part]
        index = (
            "home"
            if not parts
            else next((part for part in parts if Fingerprint[part].value), None)
        )
        if index:
            indexes[path] = index

    keys_by_index = {
        index: DATA.datastore.key("site", index)
        for index in dict.fromkeys(indexes.values())
    }
    return {path: keys_by_index[index] for path, index in indexes.items()}


def site_fingerprints(
    paths: Iterable[str], *, records: Mapping[Key, Entity] | None = None
) -> dict[str, str | None]:
    """Read channel revisions once, or reuse this request's durable root batch."""
    path_keys = site_fingerprint_keys(paths)
    keys = list(dict.fromkeys(path_keys.values()))
    missing = []
    if records is None:
        rows = DATA.datastore.get_multi(keys, missing=missing)
    else:
        rows = [records[key] for key in keys if key in records]
        missing = [Entity(key) for key in keys if key not in records]
    for record in missing:
        record["fingerprint"] = str(uuid.uuid4())
    if missing:
        DATA.datastore.put_multi(missing)
    by_key = {record.key: record for record in [*rows, *missing] if record}

    return {
        path: by_key[key].get("fingerprint")
        for path, key in path_keys.items()
    }


def cleanup_test_data() -> None:
    """Delete all test Datastore entities and Storage objects (testing only)."""
    if not CONFIG.testing:
        return

    for kind in set([k.value for k in KINDS if k.value]):
        entities = Query(kind).fetch_all()
        if entities:
            DATA.datastore.delete_multi(entities)

    DATA.delete_buckets()
