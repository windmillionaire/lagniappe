"""Helpers for inspecting UserGroup membership, restrictions, and cleanup."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from lagniappe.core.entities import types as models

from lagniappe.core.definitions import Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database.core import KINDS
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database.filter import Filter, Query


def group_member_summary(group: models.UserGroup, *, limit: int = 25) -> dict[str, Any]:
    """Return bounded member details plus indexed total count for one UserGroup."""
    if not group.key:
        return {"members": [], "total_count": 0}
    total_count = int(
        Query(KINDS.users).filter(Filter().eq("groups", group.key)).count()
    )
    rows = database_get.users(group=group.key, limit=limit).results
    loaded = [
        user
        for user in Entities.fetch(*rows, request=Fetch.direct())
        if isinstance(user, Entities.USER) and not user.is_public
    ]
    members: list[dict[str, Any]] = []
    for user in sorted(loaded, key=lambda u: str(u.name or "").casefold()):
        page_key = user.properties.page.key
        url = (
            f"/pages/{database_get.urlsafe_key(page_key)}"
            if page_key is not None
            else None
        )
        members.append(
            {
                "name": user.name or user.email or "User",
                "email": user.email or "",
                "url": url,
                "is_admin": bool(user.is_admin),
            }
        )
    return {"members": members, "total_count": max(total_count, len(members))}


def group_restricted_items(group: models.UserGroup) -> list[dict[str, str]]:
    """Return Pages and Forms restricted to ``group``."""
    if not group.key:
        return []
    rows = database_get.restricted_by_group(group.key, group_hash=group.hash)
    loaded = [
        entity
        for entity in Entities.fetch(*rows, request=Fetch.direct())
        if isinstance(entity, (Entities.PAGE, Entities.FORM))
    ]
    items: list[dict[str, str]] = []
    for entity in sorted(
        loaded,
        key=lambda e: (
            0 if isinstance(e, Entities.PAGE) else 1,
            str(e.name or "").casefold(),
        ),
    ):
        kind = "page" if isinstance(entity, Entities.PAGE) else "form"
        url = (
            f"/pages/{entity.urlsafe_key}"
            if kind == "page"
            else f"/forms/{entity.urlsafe_key}"
        )
        items.append(
            {
                "kind": kind,
                "name": entity.name or ("Untitled page" if kind == "page" else "Untitled form"),
                "url": url,
            }
        )
    return items


def scrub_group_hash_from_other_groups(
    dead_hashes: set[str],
    *,
    exclude_group_key: Any = None,
) -> tuple[list[models.UserGroup], list[models.User]]:
    """Remove deleted/orphaned group hashes from other UserGroup.permissions maps."""
    if not dead_hashes:
        return [], []
    group_rows = database_get.groups()
    all_groups = [
        entity
        for entity in Entities.fetch(*group_rows, request=Fetch.direct())
        if isinstance(entity, Entities.USER_GROUP)
    ]
    modified_groups: list[models.UserGroup] = []
    affected_group_keys = []
    for other in all_groups:
        if exclude_group_key is not None and other.key == exclude_group_key:
            continue
        raw_perms = other.db.get("permissions")
        if not isinstance(raw_perms, dict):
            continue
        removed = False
        for h in list(raw_perms.keys()):
            if h in dead_hashes:
                raw_perms.pop(h, None)
                removed = True
        if removed:
            other.db["permissions"] = raw_perms
            modified_groups.append(other)
            if other.key is not None:
                affected_group_keys.append(other.key)

    rebuilt_users: dict[Any, models.User] = {}
    for group_key in affected_group_keys:
        user_rows = database_get.users(group=group_key, limit=None).results
        for entity in Entities.fetch(*user_rows, request=Fetch.direct()):
            if isinstance(entity, Entities.USER) and entity.key not in rebuilt_users:
                entity.properties.permissions.create()
                rebuilt_users[entity.key] = entity

    return modified_groups, list(rebuilt_users.values())
