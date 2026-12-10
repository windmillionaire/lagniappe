"""Datastore persistence for singleton site settings."""

import uuid
from collections.abc import Collection, Mapping

from google.cloud.datastore import Entity as DatastoreEntity
from google.cloud.datastore import Key

from config.ai_settings import AI_PERSISTED_SETTING_KEYS
from config.constants import DEFAULT_DEPLOYMENT_SETTINGS
from config.public_pages import PUBLIC_PAGE_SETTING_KEYS

from .core import DATA, KINDS


def get_or_create(key: Key) -> DatastoreEntity:
    """Fetch a site config entity by key, creating it if missing."""
    entity = DATA.datastore.get(key)
    if entity:
        return entity

    entity = DATA.datastore.entity(key=key)
    DATA.datastore.put(entity)
    return entity


def key(identifier: str) -> Key:
    """Build a Datastore key for a site config entry."""
    return DATA.datastore.key(KINDS.site.value, identifier)


def image() -> DatastoreEntity | None:
    """Fetch the stored site image metadata entity."""
    return DATA.datastore.get(key("image"))


def deployment() -> DatastoreEntity | None:
    """Fetch the stored deployment settings metadata entity."""
    return DATA.datastore.get(key("deployment"))


def ai() -> DatastoreEntity | None:
    """Fetch the stored AI model settings metadata entity."""
    return DATA.datastore.get(key("ai"))


def public_pages() -> DatastoreEntity | None:
    """Fetch the stored public-page discovery settings entity."""
    return DATA.datastore.get(key("public_pages"))


def starter_templates() -> DatastoreEntity | None:
    """Fetch the stored fresh-install starter templates marker entity."""
    return DATA.datastore.get(key("starter-templates"))


def _save_versioned(
    identifier: str,
    data: Mapping[str, object],
    *,
    allowed_keys: Collection[str] | None = None,
    exclude_from_indexes: Collection[str] = (),
) -> None:
    record_key = key(identifier)
    entity = DATA.datastore.get(record_key)
    if not entity:
        entity = DATA.datastore.entity(key=record_key)

    version = int(entity.get("version", 0)) + 1
    if allowed_keys is not None:
        payload = {name: value for name, value in data.items() if name in allowed_keys}
        entity.clear()
    else:
        payload = dict(data)
    entity.update({**payload, "version": version})
    if exclude_from_indexes and hasattr(entity, "exclude_from_indexes"):
        entity.exclude_from_indexes = set(entity.exclude_from_indexes) | set(
            exclude_from_indexes
        )
    DATA.datastore.put(entity)


def save_image(data: Mapping[str, object]) -> None:
    """Persist site image metadata and increment its version."""
    _save_versioned("image", data)


def save_deployment(data: Mapping[str, object]) -> None:
    """Persist canonical deployment settings and increment their version."""
    _save_versioned("deployment", data, allowed_keys=DEFAULT_DEPLOYMENT_SETTINGS)


def save_ai(data: Mapping[str, object]) -> None:
    """Persist canonical AI settings and increment their version."""
    _save_versioned("ai", data, allowed_keys=AI_PERSISTED_SETTING_KEYS)


def save_public_pages(data: Mapping[str, object]) -> None:
    """Persist canonical public-page settings and increment their version."""
    _save_versioned(
        "public_pages",
        data,
        allowed_keys=PUBLIC_PAGE_SETTING_KEYS,
        exclude_from_indexes=("PUBLIC_HOME_INTRO", "PUBLIC_HOME_LINKS"),
    )


def bump_fingerprint(identifier: str) -> str:
    """Advance the stored site fingerprint for a singleton channel such as home."""
    # Site fingerprint channels live under the unprefixed "site" kind across
    # utility.site_fingerprint_keys(), utility.update_site_fingerprints(), and
    # polling/task_lists.py even when CONFIG.testing prefixes other kinds.
    record_key = DATA.datastore.key("site", identifier)
    entity = DATA.datastore.entity(key=record_key)
    fingerprint = str(uuid.uuid4())
    entity["fingerprint"] = fingerprint
    DATA.datastore.put(entity)
    return fingerprint
