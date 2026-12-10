"""Strongly-consistent Datastore claim table for /public/<slug> URLs."""

from __future__ import annotations

from datetime import UTC, datetime
import json
from typing import TYPE_CHECKING

from google.cloud.datastore import Entity as DatastoreEntity

from lagniappe.core.exceptions import ValidationError
from lagniappe.core.properties.page_public import normalize_public_settings

from .core import DATA, KINDS
from .transactions import retry_aborted

if TYPE_CHECKING:
    from google.cloud.datastore import Key


class PublicSlugConflictError(ValidationError):
    """Raised when a requested /public/<slug> is already claimed by another entity."""


def slug_key(slug: str) -> Key:
    """Return the single-key Datastore Key for a normalized public slug."""
    return DATA.datastore.key(KINDS.public_slugs.value, slug)


def get_claim(slug: str) -> DatastoreEntity | None:
    """Fetch a public slug claim by strongly-consistent key lookup."""
    return DATA.datastore.get(slug_key(slug))


def _owner_still_holds_slug(owner_row: DatastoreEntity | None, slug: str) -> bool:
    if owner_row is None or not owner_row.get("active", True):
        return False
    raw = owner_row.get("public_settings")
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return False
    elif isinstance(raw, dict):
        parsed = raw
    else:
        return False
    try:
        return normalize_public_settings(parsed).get("slug") == slug
    except ValidationError:
        return False


@retry_aborted
def claim_slug(
    slug: str,
    *,
    entity_key: Key,
    entity_kind: str,
    public_id: str | None = None,
) -> None:
    """Atomically claim `slug` for `entity_key`, reclaiming only provably stale claims."""
    key = slug_key(slug)
    with DATA.datastore.transaction():
        existing = DATA.datastore.get(key)
        if existing is not None and existing.get("entity_key") != entity_key:
            owner_key = existing.get("entity_key")
            owner_row = DATA.datastore.get(owner_key) if owner_key is not None else None
            if _owner_still_holds_slug(owner_row, slug):
                raise PublicSlugConflictError(
                    "That public URL slug is already in use."
                )

        record = DATA.datastore.entity(
            key=key,
            exclude_from_indexes=("entity_kind", "entity_key", "public_id", "updated"),
        )
        record.update(
            {
                "entity_kind": entity_kind,
                "entity_key": entity_key,
                "public_id": public_id or "",
                "updated": datetime.now(UTC),
            }
        )
        DATA.datastore.put(record)


@retry_aborted
def release_slug(slug: str | None, *, entity_key: Key | None) -> None:
    """Delete the claim for `slug` only when it is still owned by `entity_key`."""
    if not slug or entity_key is None:
        return
    key = slug_key(slug)
    with DATA.datastore.transaction():
        existing = DATA.datastore.get(key)
        if existing is not None and existing.get("entity_key") == entity_key:
            DATA.datastore.delete(key)
