"""Bound-target validation, resolution, listing, and slug helpers for Automations."""

from __future__ import annotations

from typing import TYPE_CHECKING

from lagniappe.core.definitions import Action, Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.properties.automation import (
    AUTOMATION_TARGET_KINDS,
    MAX_SLUG_LENGTH,
    RESERVED_AUTOMATION_SLUGS,
    normalize_slug,
    normalize_target_kind,
)
from lagniappe.core.tools import cache
from lagniappe.core.tools.ai.references import hash_reference
from lagniappe.core.tools.database import automations as database_automations
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.filters.ai_query import resolve_saved_filter

if TYPE_CHECKING:
    from google.cloud.datastore import Key
    from lagniappe.core.entities.automation import Automation
    from lagniappe.core.entities.entity import Entity
    from lagniappe.core.entities.user import User


def _entity_target_kind(entity: object) -> str | None:
    if isinstance(entity, Entities.FILTER):
        return "filter"
    if isinstance(entity, Entities.PAGE):
        return "page"
    if isinstance(entity, Entities.CATEGORY):
        return "category"
    if isinstance(entity, Entities.PROJECT):
        return "project"
    return None


def _target_accessible(entity: Entity, user: User) -> bool:
    if getattr(entity, "active", True) is False:
        return False
    if not entity.allowed(Action.VIEW, user=user):
        return False
    if isinstance(entity, Entities.FILTER):
        parent = getattr(entity, "parent", None)
        if parent is None or getattr(parent, "active", True) is False:
            return False
        if not entity.related_entities_allowed(user=user):
            return False
    return True


def _target_display_name(entity: Entity, kind: str) -> str:
    explicit = str(getattr(entity, "name", "") or "").strip()
    if explicit:
        if kind == "filter":
            parent = getattr(entity, "parent", None)
            parent_name = str(getattr(parent, "name", "") or "").strip()
            return f"{explicit} ({parent_name})" if parent_name else explicit
        return explicit
    if kind == "filter":
        parent = getattr(entity, "parent", None)
        parent_name = str(getattr(parent, "name", "") or "").strip()
        return f"Saved filter ({parent_name})" if parent_name else "Saved filter"
    return kind.capitalize()


def validate_automation_target(
    user: User,
    target_key: object,
    target_kind: object = None,
) -> tuple[str | None, str | None]:
    """Validate an optional bound target (Saved Filter, Page, Category, or Project)."""
    cleaned_key = str(target_key or "").strip()
    normalized_kind = normalize_target_kind(target_kind)
    if not cleaned_key:
        if normalized_kind is not None:
            raise ValueError("Choose a target entity when a target kind is selected.")
        return None, None

    entity = Entities.fetch_one(cleaned_key, request=Fetch.direct())
    if entity is None:
        raise ValueError("Selected automation target could not be found.")
    inferred_kind = _entity_target_kind(entity)
    if inferred_kind is None or inferred_kind not in AUTOMATION_TARGET_KINDS:
        raise ValueError(
            "Automations can only bind to a Saved Filter, Page, Category, or Project."
        )
    if normalized_kind is not None and normalized_kind != inferred_kind:
        raise ValueError("Selected automation target does not match the chosen target kind.")
    if not _target_accessible(entity, user):
        raise PermissionError("You do not have access to the selected automation target.")
    return entity.urlsafe_key, inferred_kind


def resolve_automation_target(
    automation: Automation, user: User
) -> dict[str, object] | None:
    """Resolve an Automation's bound target live with permission rechecking."""
    target_key = automation.target_key
    target_kind = automation.target_kind
    if not target_key:
        return None
    entity = Entities.fetch_one(target_key, request=Fetch.direct())
    inferred_kind = _entity_target_kind(entity) if entity is not None else None
    if (
        entity is None
        or inferred_kind is None
        or (target_kind is not None and inferred_kind != target_kind)
        or not _target_accessible(entity, user)
    ):
        return {
            "status": "unavailable",
            "key": target_key,
            "kind": target_kind or inferred_kind or "target",
            "name": "Unavailable target",
            "url": None,
            "hash": None,
        }
    return {
        "status": "ok",
        "key": entity.urlsafe_key,
        "kind": inferred_kind,
        "name": _target_display_name(entity, inferred_kind),
        "raw_name": str(getattr(entity, "name", "") or "").strip()
        or _target_display_name(entity, inferred_kind),
        "url": getattr(entity, "url", None),
        "hash": hash_reference(entity),
        "entity": entity,
    }


def resolve_target_reference(user: User, target_ref: object) -> dict[str, str] | None:
    """Resolve a ``hash:...`` or key reference to an accessible bindable target."""
    token = str(target_ref or "").strip()
    if not token:
        return None
    entity = resolve_saved_filter(token)
    if entity is None:
        entity = Entities.fetch_one(token, request=Fetch.direct())
    if entity is None:
        return None
    kind = _entity_target_kind(entity)
    if kind is None or kind not in AUTOMATION_TARGET_KINDS:
        return None
    if not _target_accessible(entity, user):
        return None
    return {
        "key": entity.urlsafe_key,
        "kind": kind,
        "name": _target_display_name(entity, kind),
    }


def search_bindable_targets(
    user: User,
    *,
    query: str = "",
    limit: int = 15,
) -> list[dict[str, str]]:
    """Return bounded, permission-checked Saved Filters, Categories, Projects, and Pages."""
    cleaned = " ".join(str(query or "").split()).strip()
    capped_limit = max(1, min(int(limit or 15), 25))
    items: list[dict[str, str]] = []
    seen: set[str] = set()

    # Always check viewable saved filters (bounded per workspace, directly filterable).
    filter_rows = database_get.all_saved_filters()
    if filter_rows:
        loaded_filters = Entities.fetch(*filter_rows, request=Fetch.direct())
        matches: list[tuple[str, str]] = []
        needle = cleaned.casefold()
        for entity in loaded_filters:
            if not isinstance(entity, Entities.FILTER):
                continue
            if not _target_accessible(entity, user):
                continue
            label = _target_display_name(entity, "filter")
            if needle and needle not in label.casefold():
                continue
            matches.append((entity.urlsafe_key, label))
        matches.sort(key=lambda pair: pair[1].casefold())
        max_filters = min(8 if not cleaned else capped_limit, capped_limit)
        for key, label in matches[:max_filters]:
            seen.add(key)
            items.append(
                {
                    "key": key,
                    "kind": "filter",
                    "name": label,
                    "group": "Saved Filters",
                }
            )

    if not cleaned:
        return items

    remaining = capped_limit - len(items)
    if remaining <= 0:
        return items

    raw_results, _ = cache.search(
        cleaned,
        user.properties.restrictions.search,
        user.properties.restrictions.belongs_to,
        kinds=["category", "project", "page"],
        limit=remaining + 5,
    )
    candidate_ids = [
        str(hit["id"])
        for hit in raw_results
        if isinstance(hit, dict) and hit.get("id")
    ]
    if not candidate_ids:
        return items

    group_labels = {
        "category": "Categories",
        "project": "Projects",
        "page": "Pages",
    }
    loaded = Entities.fetch(*candidate_ids, request=Fetch.direct())
    by_id = {
        entity.urlsafe_key: entity
        for entity in loaded
        if entity is not None and getattr(entity, "urlsafe_key", None)
    }
    for cand_id in candidate_ids:
        if len(items) >= capped_limit:
            break
        entity = by_id.get(cand_id)
        if entity is None:
            continue
        kind = _entity_target_kind(entity)
        if kind not in group_labels:
            continue
        if entity.urlsafe_key in seen or not _target_accessible(entity, user):
            continue
        seen.add(entity.urlsafe_key)
        items.append(
            {
                "key": entity.urlsafe_key,
                "kind": kind,
                "name": _target_display_name(entity, kind),
                "group": group_labels[kind],
            }
        )

    return items


def list_bindable_targets(user: User) -> list[dict[str, str]]:
    """Return bounded default bindable targets (Saved Filters only when no query is given)."""
    return search_bindable_targets(user, query="", limit=15)


def resolve_unique_slug(
    user_key: Key | None,
    requested: object,
    *,
    fallback_name: str = "",
    exclude_key: Key | None = None,
    explicit: bool = False,
) -> str | None:
    """Normalize and ensure a unique per-user Automation email-trigger slug."""
    used: set[str] = set()
    if user_key is not None:
        for row in database_automations.user_automations(user_key):
            if exclude_key is not None and row.key == exclude_key:
                continue
            raw_slug = row.get("slug")
            if isinstance(raw_slug, str) and raw_slug.strip():
                used.add(raw_slug.strip().casefold())

    if explicit:
        raw_text = str(requested or "").strip()
        if not raw_text:
            return None
        candidate = normalize_slug(raw_text, allow_reserved=False)
        if not candidate:
            raise ValueError(
                "Email trigger slug must contain at least one letter or number."
            )
        if candidate in used:
            raise ValueError(
                f"Another automation already uses the email trigger slug '{candidate}'."
            )
        return candidate

    base = normalize_slug(fallback_name, allow_reserved=True) or "automation"
    if base not in RESERVED_AUTOMATION_SLUGS and base not in used:
        return base
    for index in range(2, 1000):
        suffix = f"-{index}"
        prefix = base[: MAX_SLUG_LENGTH - len(suffix)].rstrip("-") or "automation"
        candidate = f"{prefix}{suffix}"
        if candidate not in RESERVED_AUTOMATION_SLUGS and candidate not in used:
            return candidate
    return None


def find_user_automation_by_slug(user: User, slug: str) -> Automation | None:
    """Find an Automation owned by ``user`` whose normalized slug matches ``slug``."""
    target = normalize_slug(slug, allow_reserved=True)
    if not target or user.key is None:
        return None
    for row in database_automations.user_automations(user.key):
        raw = row.get("slug")
        if isinstance(raw, str) and raw.strip().casefold() == target:
            entity = Entities.fetch_one(row, request=Fetch.direct())
            if isinstance(entity, Entities.AUTOMATION):
                return entity
    return None
