"""Shared fail-closed projection of the canonical site owner."""

import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, TypedDict, cast
from redis.typing import FieldT

from contextvars import ContextVar
import unicodedata

from config.datastore import encode_urlsafe_key
from lagniappe import CONFIG

from .core import cache
from .keys import Keys


if TYPE_CHECKING:
    from ...entities.entity import Entity
    from ...entities.user import User


class OwnerProjection(TypedDict):
    key: str
    page_key: str
    hash: str
    name: str
    normalized_name: str
    allow_messages_and_mentions: bool
    allow_task_assignments: bool
    revision: int


OWNER_SCHEMA_VERSION = "1"
_ADMIN_READY_FIELD = "__ready__"
_REQUEST_OWNER: ContextVar[OwnerProjection | None] = ContextVar("owner_projection", default=None)
_REQUEST_ADMINS: ContextVar[list[OwnerProjection] | None] = ContextVar("admin_projections", default=None)


def normalize_owner_name(value: object) -> str:
    value = unicodedata.normalize("NFKC", str(value or ""))
    return " ".join(value.casefold().split())


def clear_request_owner_projection() -> None:
    _REQUEST_OWNER.set(None)
    _REQUEST_ADMINS.set(None)


def _decode_map[K, V](values: Mapping[K, V] | None) -> dict[str, str]:
    return {
        (key.decode() if isinstance(key, bytes) else str(key)): (
            value.decode() if isinstance(value, bytes) else str(value)
        )
        for key, value in (values or {}).items()
    }


def _project[K, V](raw: Mapping[K, V] | None) -> OwnerProjection | None:
    values = _decode_map(raw)
    if values.get("schema") != OWNER_SCHEMA_VERSION:
        return None
    if not values.get("key") or not values.get("page_key"):
        return None
    return {
        "key": values["key"],
        "page_key": values["page_key"],
        "hash": values.get("hash", ""),
        "name": values.get("name", ""),
        "normalized_name": values.get("normalized_name", ""),
        "allow_messages_and_mentions": values.get(
            "allow_messages_and_mentions"
        )
        == "1",
        "allow_task_assignments": values.get("allow_task_assignments") == "1",
        "revision": int(values.get("revision") or 0),
    }


def _mapping(user: User, page_key: str, revision: int) -> dict[FieldT, str]:
    return {
        "schema": OWNER_SCHEMA_VERSION,
        "key": user.urlsafe_key,
        "page_key": page_key,
        "hash": user.hash or "",
        "name": user.name or "",
        "normalized_name": normalize_owner_name(user.name),
        "allow_messages_and_mentions": (
            "1" if user.allow_messages_and_mentions else "0"
        ),
        "allow_task_assignments": "1" if user.allow_task_assignments else "0",
        "revision": str(revision),
    }


def _project_json(raw: object) -> OwnerProjection | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw.decode() if isinstance(raw, bytes) else str(raw))
    except (ValueError, TypeError):
        return None
    if not isinstance(parsed, Mapping):
        return None
    return _project(parsed)


def _sync_additional_admin_projections(*users: Entity) -> None:
    """Mirror non-owner Administrator inbound-collaboration toggles in Redis."""
    if cache._redis is None:
        return
    touched = False
    for entity in users:
        if getattr(entity, "entity_kind", None) != "user":
            continue
        user = cast("User", entity)
        if getattr(user, "is_owner", False):
            continue
        try:
            user_key = user.urlsafe_key
        except RuntimeError:
            continue
        is_admin = bool(getattr(user, "is_admin", False))
        page_key = user.properties.page.key if is_admin else None
        if is_admin and page_key:
            projection = _mapping(user, encode_urlsafe_key(page_key), 1)
            cache.redis.hset(
                Keys.ADMIN_PROJECTIONS.value,
                mapping={
                    _ADMIN_READY_FIELD: OWNER_SCHEMA_VERSION,
                    user_key: json.dumps(projection),
                },
            )
            touched = True
        else:
            cache.redis.hdel(Keys.ADMIN_PROJECTIONS.value, user_key)
            touched = True
    if touched:
        _REQUEST_ADMINS.set(None)


def remove_admin_projections(*users: Entity) -> None:
    """Remove deleted User rows from the additional-admin projection cache."""
    if cache._redis is None:
        return
    keys: list[str] = []
    for entity in users:
        if getattr(entity, "entity_kind", None) != "user":
            continue
        try:
            keys.append(entity.urlsafe_key)
        except RuntimeError:
            continue
    if keys:
        cache.redis.hdel(Keys.ADMIN_PROJECTIONS.value, *keys)
        _REQUEST_ADMINS.set(None)


def update_owner_projection(*users: Entity) -> OwnerProjection | None:
    """Publish owner and additional-admin rows after durable mutations commit."""
    _sync_additional_admin_projections(*users)
    owner = next((cast("User", user) for user in users if getattr(user, "is_owner", False)), None)
    if not owner or not (page_key := owner.properties.page.key):
        return None
    current = _project(cache.redis.hgetall(Keys.OWNER_PROJECTION.value))
    projection = _mapping(owner, encode_urlsafe_key(page_key), (current["revision"] if current else 0) + 1)
    cache.redis.hset(Keys.OWNER_PROJECTION.value, mapping=projection)
    projected = _project(projection)
    _REQUEST_OWNER.set(projected)
    return projected


def get_admin_projections(*, repair: bool = True) -> list[OwnerProjection]:
    """Read request-memoized/Redis projections for additional Administrators."""
    memo = _REQUEST_ADMINS.get()
    if memo is not None:
        return list(memo)
    if cache._redis is None:
        return []

    raw_map = _decode_map(cache.redis.hgetall(Keys.ADMIN_PROJECTIONS.value))
    if raw_map.get(_ADMIN_READY_FIELD) == OWNER_SCHEMA_VERSION:
        projections = [
            projected
            for field, value in raw_map.items()
            if field != _ADMIN_READY_FIELD and (projected := _project_json(value)) is not None
        ]
        _REQUEST_ADMINS.set(projections)
        return list(projections)

    if not repair:
        _REQUEST_ADMINS.set([])
        return []

    from lagniappe.core.definitions import Fetch
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.database import get as database_get

    rows = database_get.users(limit=None).results
    users = [
        user
        for user in Entities.fetch(*rows, request=Fetch.direct())
        if isinstance(user, Entities.USER)
        and not user.is_public
        and not user.is_owner
        and user.is_admin
    ]
    mapping: dict[FieldT, str] = {_ADMIN_READY_FIELD: OWNER_SCHEMA_VERSION}
    projections: list[OwnerProjection] = []
    for user in users:
        page_key = user.properties.page.key
        if not page_key:
            continue
        encoded = _mapping(user, encode_urlsafe_key(page_key), 1)
        mapping[user.urlsafe_key] = json.dumps(encoded)
        if projected := _project(encoded):
            projections.append(projected)
    cache.redis.delete(Keys.ADMIN_PROJECTIONS.value)
    cache.redis.hset(Keys.ADMIN_PROJECTIONS.value, mapping=mapping)
    _REQUEST_ADMINS.set(projections)
    return list(projections)


def get_owner_projection(*, repair: bool = True) -> OwnerProjection | None:
    """Read the request memo/Redis projection and repair from User on a miss."""
    memo = _REQUEST_OWNER.get()
    if memo:
        return memo
    projected = _project(cache.redis.hgetall(Keys.OWNER_PROJECTION.value))
    if projected or not repair:
        _REQUEST_OWNER.set(projected)
        return projected

    from lagniappe.core.entities import Entities
    from lagniappe.core.definitions import Fetch
    from lagniappe.core.tools.database import get as database_get

    raw = database_get.user(CONFIG.ADMIN_EMAIL)
    # The canonical User row is selected by the typed, kind-specific datastore getter.
    owner = cast("User | None", Entities.fetch_one(raw, request=Fetch.root())) if raw else None
    if owner and not owner.is_owner and not owner.db.get("owner"):
        # Schema-compatible repair for an old canonical row that predates the
        # stored flag. IsOwner rejects every noncanonical email.
        owner.is_owner = True
        owner.save()
    if not owner or not owner.is_owner:
        return None
    return update_owner_projection(owner)


def owner_search_result(projection: OwnerProjection | None) -> dict[str, object] | None:
    """Return the selector shape used by user facets."""
    if not projection:
        return None
    details = {
        "id": projection["page_key"],
        "recipient_key": projection["key"],
        "hash": projection.get("hash"),
        "kind": "user",
        "name": projection.get("name"),
    }
    return {
        "id": projection["page_key"],
        "kind": "user",
        "name": projection.get("name"),
        "details": details,
    }
