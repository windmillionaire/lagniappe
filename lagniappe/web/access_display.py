"""Read-only access, role, and effective-permission summaries for templates."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from lagniappe.core.entities.entity import Entity
    from lagniappe.core.entities.user import User

from flask_login import current_user

from lagniappe import CONFIG
from lagniappe.core.entities import Entities
from lagniappe.core.tools import cache, collaboration


_LEVEL_LABELS: dict[str, str] = {
    "FALSE": "Off",
    "TRUE": "On",
    "NONE": "None",
    "RESTRICTED": "Specific only",
    "VIEW": "View",
    "ASSIGN": "Assign",
    "EDIT": "Edit",
    "DELETE": "Delete",
    "PUBLISH": "Publish",
    "CREATE": "Create",
}

_AI_LABELS: dict[str, str] = {
    "NONE": "None",
    "ASK": "Ask",
    "CREATE": "Create",
}

_SOURCE_TITLES: dict[str, str] = {
    "page": "Page restrictions",
    "page_form": "Page form restrictions",
    "task_form": "Task form restrictions",
    "form": "Form restrictions",
}


def _viewer_group_hashes(viewer: Any) -> set[str]:
    if not viewer or not getattr(viewer, "is_authenticated", False):
        return set()
    belongs_to = getattr(getattr(getattr(viewer, "properties", None), "restrictions", None), "belongs_to", None)
    if isinstance(belongs_to, list):
        return {str(h) for h in belongs_to if h}
    return set()


def _group_details_for_hashes(
    hashes: list[str],
    loaded_groups: list[Any],
) -> list[dict[str, Any]]:
    by_hash: dict[str, dict[str, Any]] = {}
    for group in loaded_groups:
        g_hash = getattr(group, "hash", None)
        if g_hash and g_hash in hashes:
            by_hash[g_hash] = dict(group.details)
    missing = [h for h in hashes if h != "admin" and h not in by_hash]
    if missing:
        cached = cache.get_details_by_hash(missing)
        for h, detail in cached.items():
            if isinstance(detail, dict):
                by_hash[h] = dict(detail)
    return [by_hash[h] for h in hashes if h in by_hash]


def _build_source_entry(
    source_key: str,
    stored_hashes: list[str],
    loaded_groups: list[Any],
    *,
    is_admin: bool,
    viewer_groups: set[str],
) -> dict[str, Any] | None:
    cleaned = [str(h) for h in stored_hashes if h]
    if not cleaned:
        return None
    title = _SOURCE_TITLES.get(source_key, "Restrictions")
    if "admin" in cleaned:
        return {
            "source": source_key,
            "title": title,
            "admin_only": True,
            "groups": [],
            "hidden_restriction": False,
        }
    if is_admin:
        groups = _group_details_for_hashes(cleaned, loaded_groups)
        return {
            "source": source_key,
            "title": title,
            "admin_only": False,
            "groups": groups,
            "hidden_restriction": not groups,
        }
    # Non-admin viewers only see restricting groups they themselves belong to.
    visible_hashes = [h for h in cleaned if h in viewer_groups]
    groups = _group_details_for_hashes(visible_hashes, loaded_groups) if visible_hashes else []
    return {
        "source": source_key,
        "title": title,
        "admin_only": False,
        "groups": groups,
        "hidden_restriction": not groups,
    }


def _safe_groups(entity: Any) -> list[Any]:
    if not entity:
        return []
    prop = getattr(getattr(entity, "properties", None), "groups", None)
    if prop is None or not getattr(prop, "is_set", True):
        return []
    try:
        return list(entity.groups or ())
    except Exception:
        return []


def entity_access_summary(entity: Entity, viewer: Any = None) -> dict[str, Any]:
    """Return a privacy-safe read-only access summary for Page, Form, or File."""
    active_viewer = viewer if viewer is not None else current_user
    is_admin = bool(getattr(active_viewer, "is_admin", False))
    viewer_groups = _viewer_group_hashes(active_viewer)

    sources: list[dict[str, Any]] = []
    is_inherited = False
    owner_label: str | None = None
    is_public = bool(getattr(entity, "is_public", False))
    public_settings = getattr(entity, "public_settings", None) or {}
    public_slug = public_settings.get("slug") if is_public else None
    stored_public_id = entity.db.get("public_id") if is_public and getattr(entity, "db", None) else None
    public_url: str | None = None
    if is_public:
        if public_slug:
            public_url = f"/public/{public_slug}"
        elif stored_public_id:
            if isinstance(entity, Entities.PAGE):
                public_url = f"/pages/public/{stored_public_id}"
            elif isinstance(entity, Entities.FILE):
                public_url = f"/files/public/{stored_public_id}"

    if isinstance(entity, Entities.PAGE):
        page_entry = _build_source_entry(
            "page",
            entity.properties.restricted_to.stored,
            _safe_groups(entity),
            is_admin=is_admin,
            viewer_groups=viewer_groups,
        )
        if page_entry:
            sources.append(page_entry)
        page_form = entity.form
        if page_form:
            form_entry = _build_source_entry(
                "page_form",
                page_form.properties.restricted_to.stored,
                _safe_groups(page_form),
                is_admin=is_admin,
                viewer_groups=viewer_groups,
            )
            if form_entry:
                sources.append(form_entry)
    elif isinstance(entity, Entities.FORM):
        form_entry = _build_source_entry(
            "form",
            entity.properties.restricted_to.stored,
            _safe_groups(entity),
            is_admin=is_admin,
            viewer_groups=viewer_groups,
        )
        if form_entry:
            sources.append(form_entry)
    elif isinstance(entity, Entities.FILE):
        is_inherited = True
        owner = getattr(entity, "owner", None)
        owner_label = getattr(owner, "name", None) if owner else None
        raw_map = entity.properties.restricted_to.value
        loaded_by_source: dict[str, list[Any]] = {}
        if isinstance(owner, Entities.PAGE):
            loaded_by_source["page"] = _safe_groups(owner)
            if owner.form:
                loaded_by_source["page_form"] = _safe_groups(owner.form)
        elif isinstance(owner, Entities.TASK):
            if owner.page:
                loaded_by_source["page"] = _safe_groups(owner.page)
                if owner.page.form:
                    loaded_by_source["page_form"] = _safe_groups(owner.page.form)
            if owner.form:
                loaded_by_source["task_form"] = _safe_groups(owner.form)
        for source_key, hashes in raw_map.items():
            entry = _build_source_entry(
                source_key,
                list(hashes),
                loaded_by_source.get(source_key, []),
                is_admin=is_admin,
                viewer_groups=viewer_groups,
            )
            if entry:
                sources.append(entry)

    restricted = bool(sources)
    non_admin_sources = [s for s in sources if not s["admin_only"]]
    combined_note = is_admin and len(non_admin_sources) > 1
    public_blocked = restricted and (is_public or isinstance(entity, Entities.FILE))

    return {
        "restricted": restricted,
        "is_public": is_public,
        "public_url": public_url,
        "public_blocked": public_blocked,
        "is_inherited": is_inherited,
        "owner_label": owner_label,
        "is_admin_viewer": is_admin,
        "sources": sources,
        "combined_note": combined_note,
        "show": restricted or is_public,
    }


def user_role_label(user: User | None) -> str:
    if not user:
        return "User"
    if getattr(user, "is_owner", False):
        return "Owner"
    if getattr(user, "is_admin", False):
        return "Administrator"
    if getattr(user, "is_public", False):
        return "Public"
    return "Managed User"


_GENERAL_ICONS = {
    "models": "model",
    "forms": "form",
    "users": "users",
}

_SPECIFIC_KINDS = {
    "categories": "category",
    "projects": "project",
    "pages": "page",
    "groups": "group",
}


def user_effective_permissions(user: User | None) -> dict[str, Any]:
    """Build a compact, read-only effective-permissions summary for User Info."""
    if not user or getattr(user, "is_public", False):
        return {
            "is_admin": False,
            "general": [],
            "specific": [],
            "ai_access": None,
            "ai_active": False,
        }

    ai_label = (
        _AI_LABELS.get(str(getattr(user, "ai_access", "NONE") or "NONE"), "None")
        if getattr(CONFIG, "AI_ENABLED", False)
        else None
    )
    ai_active = bool(ai_label and ai_label != "None")
    if getattr(user, "is_admin", False):
        return {
            "is_admin": True,
            "general": [],
            "specific": [],
            "ai_access": ai_label,
            "ai_active": ai_active,
        }

    raw_sections = user.properties.permissions.permissions_form().get("sections", {})
    sections = raw_sections if isinstance(raw_sections, dict) else {}
    general: list[dict[str, Any]] = []
    for key in ("models", "forms", "users"):
        section = sections.get(key)
        if not isinstance(section, dict):
            continue
        perm = section.get("permission") or {}
        raw_level = str(perm.get("level") or "NONE")
        general.append(
            {
                "key": key,
                "title": str(section.get("title") or key.title()),
                "level": _LEVEL_LABELS.get(raw_level, raw_level.title()),
                "kind": str(section.get("kind") or "default"),
                "icon": _GENERAL_ICONS[key],
                "active": raw_level != "NONE",
            }
        )

    specific: list[dict[str, Any]] = []
    for key in ("categories", "projects", "pages", "groups"):
        section = sections.get(key)
        if not isinstance(section, dict):
            continue
        raw_items = section.get("permissions") or []
        items = [
            {
                "label": str(item.get("label") or item.get("name") or ""),
                "level": _LEVEL_LABELS.get(
                    str(item.get("level") or "VIEW"),
                    str(item.get("level") or "View").title(),
                ),
            }
            for item in raw_items
            if isinstance(item, dict) and (item.get("label") or item.get("name"))
        ]
        if items:
            kind = str(section.get("kind") or _SPECIFIC_KINDS[key])
            specific.append(
                {
                    "key": key,
                    "title": str(section.get("title") or key.title()),
                    "kind": kind,
                    "icon": kind,
                    "items": items,
                }
            )

    return {
        "is_admin": False,
        "general": general,
        "specific": specific,
        "ai_access": ai_label,
        "ai_active": ai_active,
    }


def can_message_user(target_user: User | None, viewer: Any = None) -> bool:
    active_viewer = viewer if viewer is not None else current_user
    if not getattr(active_viewer, "is_authenticated", False):
        return False
    return collaboration.recipient_allowed(
        cast("User", active_viewer), target_user, channel="message"
    )
