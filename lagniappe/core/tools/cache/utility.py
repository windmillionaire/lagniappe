"""Cache utility functions for deletion and maintenance."""

from collections.abc import Collection
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from redis.client import Pipeline
    from ...entities.entity import Entity

from lagniappe import CONFIG
from redis import ResponseError

from .core import cache, filter_cache
from .keys import Keys, Search
from .filter_publication import MEMBER_HISTORIES, queue_changes

MISSING_INDEX_MESSAGES = (
    "unknown index name",
    "no such index",
    "index not found",
)


def delete_cache() -> None:
    """Clear this environment's cache and recreate its search indexes."""
    if CONFIG.PREFIX:
        cleanup_test_data()
    else:
        cache.flush()
    cache.create_index()
    filter_cache.create_index()
    from .help import ensure_help

    ensure_help()


def cleanup_test_data() -> None:
    """Delete all keys and search indexes scoped to the configured prefix."""
    if not CONFIG.PREFIX:
        return

    pattern = f"{CONFIG.PREFIX}*"
    keys = cache.keys(pattern)
    if keys:
        cache.delete(*keys)

    _drop_index_if_exists(cache.INDEX)
    _drop_index_if_exists(filter_cache.INDEX)


def _drop_index_if_exists(index):
    try:
        cache.drop_index(index)
    except ResponseError as exc:
        message = str(exc).lower()
        if any(text in message for text in MISSING_INDEX_MESSAGES):
            return
        raise


def delete(entities: Collection[Entity | None]) -> None:
    """Remove entities from both the hash cache and parent JSON indexes."""
    members = {e.hash: e for e in entities if e and e.hash and e.kind in MEMBER_HISTORIES}

    entity_keys = set()
    for entity in (entity for entity in entities if entity):
        kinds = {entity.kind}
        if entity.kind == "page":
            # User-owned Pages are indexed under the virtual ``user`` kind.
            # Delete both projections because a removed Page can no longer tell
            # the cache which representation was previously stored.
            kinds.add("user")
        entity_keys.update(Search[kind].key(entity) for kind in kinds)

    to_delete = [k for k in entity_keys if k]
    entity_hashes = list(dict.fromkeys(e.hash for e in entities if e and e.hash))

    if not to_delete and not entity_hashes and not members:
        return

    if not members:
        with cache.pipeline() as pipe:
            if to_delete:
                pipe.delete(*to_delete)
            if entity_hashes:
                pipe.hdel(Keys.ENTITY_HASHES.value, *entity_hashes)
            pipe.execute()
        return

    def _signal_and_delete(pipe: Pipeline) -> int:
        queued = queue_changes(pipe, members.values())
        if to_delete:
            pipe.delete(*to_delete)
            queued += 1
        if entity_hashes:
            pipe.hdel(Keys.ENTITY_HASHES.value, *entity_hashes)
            queued += 1
        return queued

    existing_parents, _new = filter_cache.discover_parents(
        members.keys(),
        before_search=_signal_and_delete,
    )
    if not existing_parents:
        return

    with cache.pipeline() as pipe:
        for h, parents in existing_parents.items():
            for parent_key in parents:
                pipe.json().delete(parent_key, f"$.{h}")
        pipe.execute()


def check_hash(hash: str) -> bool:
    """Return whether a hash exists in the entity hash index."""
    return bool(cache.hget(Keys.ENTITY_HASHES.value, hash))
