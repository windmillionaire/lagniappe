"""Cached entity detail retrieval and parent hydration."""

from collections.abc import Iterable
from typing import Any, TypedDict, cast

import json

from .core import cache
from .keys import Keys

class CachedDetail(TypedDict, total=False):
    id: str
    kind: str
    name: str
    hash: str
    fingerprint: str
    parent_key: str
    form_hash: str | None
    parent: CachedDetail
    requires: list[str]
    restricted_to: dict[str, list[str]]
    form_version: str
    modified: str
    revision_stale: bool


# Entity-specific fields and Redis snippets extend the shared search projection.
type SearchRecord = dict[str, Any]


DETAIL_HASH_DISALLOWED = frozenset(
    {"users", "models", "forms", "categories", "projects", "tasks"}
)


def identify_entity(details: CachedDetail) -> tuple[str | None, str | None]:
    """Identify the stored entity represented by a cached display projection."""
    kind = details.get("kind")
    return details.get("id"), "page" if kind == "user" else kind


def get_details_by_hash(hashes: Iterable[str | None] | None) -> dict[str, CachedDetail]:
    """Return cached entity details by hash, hydrating parent pointers."""
    requested_hashes = _detail_hashes(hashes)
    if not requested_hashes:
        return {}

    details = _load_cached_details(requested_hashes)
    parent_hashes = _detail_hashes(
        details_item.get("parent_key") for details_item in details.values()
    )
    missing_parent_hashes = [
        parent_hash for parent_hash in parent_hashes if parent_hash not in details
    ]
    if missing_parent_hashes:
        details.update(_load_cached_details(missing_parent_hashes))

    return _hydrate_details(details, requested_hashes)


def _detail_hashes(hashes):
    """Return a stable list of real entity hashes from hash input."""
    if hashes is None:
        return []
    if isinstance(hashes, str):
        hashes = [hashes]

    return [
        h
        for h in dict.fromkeys(h for h in hashes if h)
        if h not in DETAIL_HASH_DISALLOWED
    ]


def _load_cached_details(hashes: Iterable[str]) -> dict[str, CachedDetail]:
    hash_list = list(hashes)
    if not hash_list:
        return {}

    names = cache.hmget(Keys.ENTITY_HASHES.value, hash_list)
    return {
        h: _redis_detail(json.loads(raw))
        for i, h in enumerate(hash_list)
        if (raw := names[i])
    }


def _redis_detail(details) -> CachedDetail:
    # Redis stores the serialized entity detail projection plus optional kind-specific fields.
    return cast(CachedDetail, dict(details))


def _hydrate_details(details, requested_hashes):
    hydrated = {}
    for h in requested_hashes:
        details_item = details.get(h)
        if not details_item:
            continue

        hydrated_item = dict(details_item)
        if hydrated_item.pop("revision_stale", False):
            hydrated_item.pop("fingerprint", None)
        hydrated_item.pop("form_hash", None)
        parent_key = hydrated_item.pop("parent_key", None)
        parent = details.get(parent_key)
        if parent:
            hydrated_parent = dict(parent)
            if hydrated_parent.pop("revision_stale", False):
                hydrated_parent.pop("fingerprint", None)
            hydrated_parent.pop("parent_key", None)
            hydrated_parent.pop("form_hash", None)
            hydrated_item["parent"] = hydrated_parent
        hydrated[h] = hydrated_item
    return hydrated


def hydrate_search_results(results: list[SearchRecord]) -> list[SearchRecord]:
    """Attach hydrated details to formatted search results."""
    result_hashes = _detail_hashes(result.get("details_key") for result in results)
    preload_hashes = _detail_hashes(result.get("parent_key") for result in results)
    if not result_hashes:
        for result in results:
            result.pop("details_key", None)
            result.pop("parent_key", None)
            result["details"] = {}
        return results

    all_hashes = list(dict.fromkeys([*result_hashes, *preload_hashes]))
    details = _load_cached_details(all_hashes)
    parent_hashes = _detail_hashes(
        details[h].get("parent_key")
        for h in result_hashes
        if h in details
    )
    missing_parent_hashes = [
        parent_hash for parent_hash in parent_hashes if parent_hash not in details
    ]
    if missing_parent_hashes:
        details.update(_load_cached_details(missing_parent_hashes))

    hydrated_details = _hydrate_details(details, result_hashes)

    for result in results:
        details_key = result.pop("details_key", None)
        result.pop("parent_key", None)
        result["details"] = hydrated_details.get(details_key, {})

    return results
