"""Cache write operations for entity hash and JSON index updates."""

from collections.abc import Collection
from typing import TYPE_CHECKING, cast
from redis.typing import EncodableT, FieldT

if TYPE_CHECKING:
    from redis.client import Pipeline
    from ...entities.entity import Entity

import json

from .core import cache, filter_cache
from .keys import SEARCH_SCORE_FIELD, Keys, Search
from .filter_publication import MEMBER_HISTORIES, queue_changes
from ...definitions.fingerprints import base_fingerprint
from ..auth.restrictions import normalize_restrictions

DEFAULT_SEARCH_SCORE = "0.75"
KIND_SEARCH_SCORES = {
    "category": "1.0",
    "page": "1.0",
    "project": "0.95",
    "task": "0.65",
    "model": "0.65",
    "file": "0.55",
}

# Only revision validity changes: preserve cached display/permission fields,
# including any concurrent refresh, and never create an incomplete cache row.
_INVALIDATE_REVISIONS = """
for _, field in ipairs(ARGV) do
    local value = redis.call('HGET', KEYS[1], field)
    if value then
        local row = cjson.decode(value)
        if not row.revision_stale then
            -- Append to the serialized root object, retaining JSON arrays
            -- exactly (Lua cjson re-encodes empty arrays as objects).
            local separator = next(row) and ',' or ''
            local marked = string.gsub(value, '}%s*$', separator .. '"revision_stale":true}', 1)
            redis.call('HSET', KEYS[1], field, marked)
        end
    end
end
"""


def invalidate_revisions(*entities: Entity) -> None:
    """Invalidate modified-only owners without rebuilding their relation graph."""
    owners = {entity.hash: entity for entity in entities if entity.hash}
    if not owners:
        return
    # A User and its personal Page can share a hash. A Page filter marker must
    # always point to the Page's Datastore key.
    members = {e.hash: e for e in entities if e.hash and e.kind in MEMBER_HISTORIES}
    if not members:
        with cache.pipeline() as pipe:
            pipe.eval(_INVALIDATE_REVISIONS, 1, Keys.ENTITY_HASHES.value, *owners)
            pipe.execute()
        return

    def _signal_and_invalidate(pipe: Pipeline) -> int:
        queued = queue_changes(pipe, members.values())
        pipe.eval(_INVALIDATE_REVISIONS, 1, Keys.ENTITY_HASHES.value, *owners)
        return queued + 1

    parents, _new = filter_cache.discover_parents(
        members.keys(),
        before_search=_signal_and_invalidate,
    )
    if not parents:
        return

    with cache.pipeline() as pipe:
        for entity_hash, indexes in parents.items():
            for index in indexes:
                pipe.json().set(
                    index, f"$.{entity_hash}",
                    {"refresh": 1, "id": members[entity_hash].urlsafe_key, "cache_key": entity_hash},
                    xx=True,
                )
        pipe.execute()


def _escape_pipe(text):
    """Escape only pipe and backslash for safe joining/splitting."""
    if not isinstance(text, str):
        return "" if text is None else str(text)
    # First escape backslashes, then pipes
    return text.replace("\\", "\\\\").replace("|", "\\|")


def _redis_details(entity):
    """Return entity details as Redis stores them, with parent represented by hash."""
    details = dict(entity.details)
    parent = details.pop("parent", None)
    if isinstance(parent, dict) and parent.get("hash"):
        details["parent_key"] = parent["hash"]
    kind = entity.entity_kind
    modified = getattr(entity, "modified", None)
    if modified:
        details["modified"] = base_fingerprint(modified)
    details["fingerprint"] = entity.fingerprint
    restrictions = normalize_restrictions(getattr(entity, "restricted_to", None))
    if restrictions:
        details["restricted_to"] = restrictions
    else:
        details.pop("restricted_to", None)
    if kind == "form":
        details["form_version"] = entity.version or ""
    elif kind in {"page", "task"}:
        form = entity.form
        details["form_version"] = (form.version or "") if form else ""
        if form is None and getattr(entity, "db", {}).get("form"):
            details.pop("form_hash", None)
        else:
            details["form_hash"] = form.hash if form and not form.reserved else None
    if kind == "file":
        owner = entity.owner
        if owner:
            details["parent_key"] = owner.hash
    return details


def _kind_search_score(kind):
    """Return the RediSearch document score for an entity kind."""
    return KIND_SEARCH_SCORES.get(kind, DEFAULT_SEARCH_SCORE)


def delete_entity_from_search(kind: str, entity: Entity) -> None:
    """Delete an entity from the search index."""
    key = Search[kind].key(entity)
    if not key:
        return
    cache.delete(key)


def _queue_hash_cache_updates(pipe: Pipeline, cacheable: list[Entity]) -> None:
    for entity in cacheable:
        cache_map = dict(entity.to_cache)
        cache_map.pop("details", None)

        key = Search[cast(str, cache_map["kind"])].key(entity)
        if not key:
            continue
        pipe.delete(key)

        if getattr(entity, "searchable", True) is False:
            if entity.hash:
                pipe.hset(
                    Keys.ENTITY_HASHES.value,
                    entity.hash,
                    json.dumps(_redis_details(entity)),
                )
            continue

        if not cache_map.get("name"):
            continue

        cache_map[SEARCH_SCORE_FIELD] = _kind_search_score(cache_map["kind"])

        if cache_map.get("keys") and cache_map.get("values"):
            cache_map["keys"] = "|".join(
                _escape_pipe(k) for k in cast(list[str], cache_map["keys"])
            )
            cache_map["values"] = "|".join(
                _escape_pipe(v) for v in cast(list[str], cache_map["values"])
            )

        # Form search lists have been encoded above. All remaining Redis fields are scalar.
        pipe.hset(key, mapping=cast(dict[FieldT, EncodableT], cache_map))

        if entity.hash:
            pipe.hset(
                Keys.ENTITY_HASHES.value,
                entity.hash,
                json.dumps(_redis_details(entity)),
            )


def _prepare_json_index_plan(
    entities: Collection[Entity],
) -> tuple[dict[str, Entity], dict[str, set[str]], dict[str, list[str]], set[str]]:
    entity_hash_map = {entity.hash: entity for entity in entities if entity.hash}
    if not entity_hash_map:
        return {}, {}, {}, set()

    members: dict[str, set[str]] = {}
    destinations: dict[str, set[str]] = {}
    for entity in entities:
        if not entity.hash:
            continue
        if entity.kind == "task":
            project = getattr(entity, "project", None)
            parents = (project,) if project else ()
        else:
            # Page.categories includes its model Category and additional Categories.
            parents = getattr(entity, "categories", ()) if entity.db.get("active") else ()
        destinations[entity.hash] = {parent.hash for parent in parents}
        for parent_hash in destinations[entity.hash]:
            members.setdefault(parent_hash, set()).add(entity.hash)

    existing, new_parents = filter_cache.discover_parents(
        entity_hash_map.keys(),
        new_parent_hashes=members,
        before_search=lambda pipe: queue_changes(pipe, entities, destinations),
    )
    indexes = set(new_parents)
    for keys in existing.values():
        indexes.update(keys)
    return entity_hash_map, members, existing, indexes


def _queue_json_index_updates(
    pipe: Pipeline,
    entity_hash_map: dict[str, Entity],
    members: dict[str, set[str]],
    existing: dict[str, list[str]],
    indexes: set[str],
) -> None:
    for key in indexes:
        parent_hash = key.rsplit(":", 2)[-2]
        current = members.get(parent_hash, set())
        for entity_hash in current:
            entity = entity_hash_map[entity_hash]
            pipe.json().set(key, f"$.{entity_hash}", {
                "refresh": 1, "id": entity.urlsafe_key, "cache_key": entity_hash,
            })
        for entity_hash, keys in existing.items():
            if key in keys and entity_hash not in current:
                pipe.json().delete(key, f"$.{entity_hash}")


def update(*entities: Entity, update: bool = True) -> None:
    """Write entity data to the hash cache and update JSON indexes."""
    entity_hash_map: dict[str, Entity] = {}
    members: dict[str, set[str]] = {}
    existing: dict[str, list[str]] = {}
    indexes: set[str] = set()
    if update:
        # Filter membership also applies to Pages without a searchable hash row.
        filter_entities = [
            entity for entity in entities if entity.kind in MEMBER_HISTORIES and entity.hash
        ]
        if filter_entities:
            entity_hash_map, members, existing, indexes = _prepare_json_index_plan(filter_entities)

    cacheable = [e for e in entities if getattr(e, "to_cache", None)]
    if not indexes and not cacheable:
        return

    with cache.pipeline() as pipe:
        if indexes:
            _queue_json_index_updates(pipe, entity_hash_map, members, existing, indexes)
        if cacheable:
            _queue_hash_cache_updates(pipe, cacheable)
        pipe.execute()


def update_json_index(entities: Collection[Entity]) -> None:
    """Propagate entity changes to parent JSON filter indexes."""
    if not entities:
        return

    entity_hash_map, members, existing, indexes = _prepare_json_index_plan(entities)
    if not indexes:
        return

    with cache.pipeline() as pipe:
        _queue_json_index_updates(pipe, entity_hash_map, members, existing, indexes)
        pipe.execute()
