"""Server-side validation and canonical metadata for shared direct-message links."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict
from urllib.parse import parse_qs, urlencode, urlparse

from lagniappe import CONFIG
from lagniappe.core.definitions import Action, Fetch, FetchReason, Resource
from lagniappe.core.definitions.manual import MANUAL_SECTIONS, VALID_MANUAL_SECTIONS
from lagniappe.core.entities import Entities
from lagniappe.core.exceptions import ValidationError
from lagniappe.core.tools import collaboration
from lagniappe.core.tools.database import get as database_get
from lagniappe.reference import get_topic

if TYPE_CHECKING:
    from lagniappe.core.entities.category import Category
    from lagniappe.core.entities.filter import Filter
    from lagniappe.core.entities.project import Project
    from lagniappe.core.entities.task import Task
    from lagniappe.core.entities.user import User


class MessageLink(TypedDict):
    """Canonical same-origin link attached to a direct message."""

    path: str
    label: str
    kind: str


MAX_RAW_URL_LENGTH = 1024
MAX_LINK_LABEL_LENGTH = 200
UNSHAREABLE_LINK_ERROR = "This page cannot be linked in a message."
PRIVATE_LINK_ERROR = "This page is private and cannot be linked in a message."

VALID_LINK_KINDS = frozenset(
    {
        "home",
        "page",
        "task",
        "project",
        "category",
        "form",
        "file",
        "filter",
        "user",
        "admin",
        "analytics",
        "manual",
        "help",
    }
)

PAGE_TABS: dict[str, str] = {
    "info": "Info",
    "document": "Document",
    "tasks": "Tasks",
    "files": "Files",
    "photo": "Photo",
}

PROJECT_TABS: dict[str, str] = {
    "info": "Info",
    "document": "Document",
    "tasks": "Tasks",
    "filters": "Task Filters",
    "model-tasks": "Model Tasks",
}

FILE_TABS: dict[str, str] = {
    "info": "Info",
    "text": "Text",
    "preview": "Preview",
    "ingress": "Import",
}

ADMIN_TABS: dict[str, str] = {
    "settings": "Settings",
    "ingress": "Import Data",
    "backups": "Backups & Archives",
}

ANALYTICS_PERIODS = frozenset({"today", "7d", "30d", "all"})

MANUAL_SECTION_NAMES: dict[str, str] = {
    section["key"]: section["name"] for section in MANUAL_SECTIONS
}

_CREATOR_ONLY_PREFIXES = (
    "/tools/reports",
    "/automations",
    "/tools/api-plan",
)

_BLOCKED_PREFIXES = (
    "/messages",
    "/l/",
    "/api/",
    "/assets/",
    "/public/",
    "/oauth/",
    "/process/",
    "/testing/",
    "/reference/",
    "/users/login",
    "/users/agent-login",
    "/offline",
    "/privacy-policy",
    "/reporting_privacy",
)


def _recipient_denied_error(recipient: User) -> str:
    name = str(getattr(recipient, "name", "") or "").strip()
    if name:
        return f"{name} does not have permission to view this page."
    return "This recipient does not have permission to view this page."


def _truncate_label(label: str) -> str:
    cleaned = " ".join(str(label or "").split()).strip()
    if len(cleaned) <= MAX_LINK_LABEL_LENGTH:
        return cleaned
    return f"{cleaned[: MAX_LINK_LABEL_LENGTH - 1].rstrip()}…"


def _format_label(base: str, detail: str | None = None) -> str:
    primary = _truncate_label(base)
    if not detail:
        return primary
    secondary = _truncate_label(detail)
    if not secondary:
        return primary
    return _truncate_label(f"{primary} · {secondary}")


def _build_path(base_path: str, params: list[tuple[str, str]] | None = None) -> str:
    if not params:
        return base_path
    return f"{base_path}?{urlencode(params)}"


def _first_param(query: dict[str, list[str]], name: str) -> str | None:
    values = query.get(name)
    if not values:
        return None
    value = values[0].strip()
    return value or None


def _hydrate_user(user: User) -> User:
    """Ensure direct relations needed for permission checks are attached."""
    if getattr(user, "_testing", False) or getattr(user, "key", None) is None:
        return user
    properties = getattr(user, "properties", None)
    if properties is None:
        return user
    groups_prop = getattr(properties, "groups", None)
    page_prop = getattr(properties, "page", None)
    needs_groups = bool(
        groups_prop is not None and groups_prop.keys and not groups_prop.is_set
    )
    needs_page = bool(
        page_prop is not None and page_prop.keys and not page_prop.is_set
    )
    if not needs_groups and not needs_page:
        return user
    loaded = Entities.fetch_one(user, request=Fetch.direct())
    if isinstance(loaded, Entities.USER):
        return loaded
    return user


def _parse_relative_url(raw_url: str | None) -> tuple[str, dict[str, list[str]]]:
    if not isinstance(raw_url, str):
        raise ValidationError(UNSHAREABLE_LINK_ERROR)
    value = raw_url.strip()
    if not value or len(value) > MAX_RAW_URL_LENGTH:
        raise ValidationError(UNSHAREABLE_LINK_ERROR)
    if "\\" in value or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValidationError(UNSHAREABLE_LINK_ERROR)
    if not value.startswith("/") or value.startswith("//"):
        raise ValidationError(UNSHAREABLE_LINK_ERROR)

    try:
        parsed = urlparse(value)
    except ValueError as error:
        raise ValidationError(UNSHAREABLE_LINK_ERROR) from error

    if parsed.scheme or parsed.netloc:
        raise ValidationError(UNSHAREABLE_LINK_ERROR)

    path = parsed.path or "/"
    if path.startswith("//"):
        raise ValidationError(UNSHAREABLE_LINK_ERROR)
    if any(
        path == prefix or path.startswith(f"{prefix}/")
        for prefix in _CREATOR_ONLY_PREFIXES
    ):
        raise ValidationError(PRIVATE_LINK_ERROR)
    if (
        path == "/l"
        or path == "/api"
        or path == "/assets"
        or path == "/public"
        or path == "/oauth"
        or path == "/process"
        or path == "/testing"
        or path == "/reference"
        or any(
            path == prefix or path.startswith(prefix if prefix.endswith("/") else f"{prefix}/")
            for prefix in _BLOCKED_PREFIXES
        )
    ):
        raise ValidationError(UNSHAREABLE_LINK_ERROR)

    return path, parse_qs(parsed.query, keep_blank_values=False)


def _require_access(
    *,
    actor_allowed: bool,
    recipient_allowed: bool,
    recipient: User,
) -> None:
    # Always evaluate actor first so unauthorized senders cannot probe
    # whether an entity exists or whether another user can view it.
    if not actor_allowed:
        raise ValidationError(UNSHAREABLE_LINK_ERROR)
    if not recipient_allowed:
        raise ValidationError(_recipient_denied_error(recipient))


def _can_view_task(task: Task, user: User) -> bool:
    if not task.page:
        return False
    if not task.allowed(Action.VIEW, user=user):
        return False
    if task.page.allowed(Action.VIEW, user=user):
        return True
    return bool(task.is_assigned_to(user) and getattr(user, "page", None) is not None)


def _resolve_saved_filter_for_parent(
    filter_key: str,
    parent: Project | Category,
    *,
    actor: User,
    recipient: User,
) -> Filter | None:
    saved = Entities.fetch_one(filter_key, request=Fetch.direct())
    if not isinstance(saved, Entities.FILTER):
        return None
    if not saved.parent or saved.parent.key != parent.key:
        return None
    if not saved.allowed(Action.VIEW, user=actor) or not saved.related_entities_allowed(
        user=actor
    ):
        return None
    if not saved.allowed(
        Action.VIEW, user=recipient
    ) or not saved.related_entities_allowed(user=recipient):
        raise ValidationError(_recipient_denied_error(recipient))
    return saved


def _resolve_page(
    key: str,
    query: dict[str, list[str]],
    *,
    actor: User,
    recipient: User,
) -> MessageLink:
    page = Entities.fetch_one(key, request=Fetch.direct())
    if not isinstance(page, Entities.PAGE):
        raise ValidationError(UNSHAREABLE_LINK_ERROR)
    _require_access(
        actor_allowed=page.allowed(Action.VIEW, user=actor),
        recipient_allowed=page.allowed(Action.VIEW, user=recipient),
        recipient=recipient,
    )
    tab = _first_param(query, "tab")
    params: list[tuple[str, str]] = []
    tab_label: str | None = None
    if tab in PAGE_TABS:
        params.append(("tab", tab))
        if tab != "info":
            tab_label = PAGE_TABS[tab]
    return {
        "path": _build_path(f"/pages/{page.urlsafe_key}", params),
        "label": _format_label(page.name or "Page", tab_label),
        "kind": "page",
    }


def _resolve_task(
    key: str,
    *,
    actor: User,
    recipient: User,
) -> MessageLink:
    task = Entities.fetch_one(
        key,
        request=Fetch.nested(because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION),
    )
    if not isinstance(task, Entities.TASK):
        raise ValidationError(UNSHAREABLE_LINK_ERROR)
    _require_access(
        actor_allowed=_can_view_task(task, actor),
        recipient_allowed=_can_view_task(task, recipient),
        recipient=recipient,
    )
    task_name = task.name or "Task"
    # Never expose a restricted parent page name when the recipient can only
    # open the task via direct assignment on their own personal page.
    if task.page and task.page.allowed(Action.VIEW, user=recipient) and task.page.name:
        label = _format_label(task.page.name, task_name)
    else:
        label = _format_label(task_name)
    return {
        "path": f"/tasks/{task.urlsafe_key}",
        "label": label,
        "kind": "task",
    }


def _match_project_model(project: Project, model_key: str):
    target_key = database_get.datastore_key(model_key)
    for model in project.model_tasks:
        if model.urlsafe_key == model_key or (
            target_key is not None and model.key == target_key
        ):
            return model
    return None


def _resolve_project(
    key: str,
    query: dict[str, list[str]],
    *,
    actor: User,
    recipient: User,
    status_model_key: str | None = None,
) -> MessageLink:
    project = Entities.fetch_one(key, request=Fetch.direct())
    if not isinstance(project, Entities.PROJECT):
        raise ValidationError(UNSHAREABLE_LINK_ERROR)
    _require_access(
        actor_allowed=project.allowed(Action.VIEW, user=actor),
        recipient_allowed=project.allowed(Action.VIEW, user=recipient),
        recipient=recipient,
    )
    project_name = project.name or "Project"

    if status_model_key is not None:
        model = _match_project_model(project, status_model_key)
        if model is None:
            raise ValidationError(UNSHAREABLE_LINK_ERROR)
        params: list[tuple[str, str]] = [
            ("tab", "tasks"),
            ("model", model.urlsafe_key),
        ]
        completed = _first_param(query, "completed")
        detail = model.name or "Model Task"
        if completed == "true":
            params.append(("completed", "true"))
            detail = f"Completed {detail}"
        elif completed == "false":
            params.append(("completed", "false"))
            detail = f"In Progress {detail}"
        return {
            "path": _build_path(f"/projects/{project.urlsafe_key}", params),
            "label": _format_label(project_name, detail),
            "kind": "project",
        }

    params = []
    detail = None
    tab = _first_param(query, "tab")
    if tab in PROJECT_TABS:
        params.append(("tab", tab))
        if tab != "info":
            detail = PROJECT_TABS[tab]

    model_key = _first_param(query, "model")
    filter_key = _first_param(query, "filter")
    if model_key:
        model = _match_project_model(project, model_key)
        if model is not None:
            if tab is None:
                params.append(("tab", "tasks"))
            params.append(("model", model.urlsafe_key))
            completed = _first_param(query, "completed")
            model_name = model.name or "Model Task"
            if completed == "true":
                params.append(("completed", "true"))
                detail = f"Completed {model_name}"
            elif completed == "false":
                params.append(("completed", "false"))
                detail = f"In Progress {model_name}"
            else:
                detail = model_name
    elif filter_key:
        saved = _resolve_saved_filter_for_parent(
            filter_key, project, actor=actor, recipient=recipient
        )
        if saved is not None:
            if tab is None:
                params.append(("tab", "tasks"))
            params.append(("filter", saved.urlsafe_key))
            detail = saved.name or detail

    return {
        "path": _build_path(f"/projects/{project.urlsafe_key}", params),
        "label": _format_label(project_name, detail),
        "kind": "project",
    }


def _resolve_category(
    key: str,
    query: dict[str, list[str]],
    *,
    actor: User,
    recipient: User,
) -> MessageLink:
    category = Entities.fetch_one(key, request=Fetch.direct())
    if not isinstance(category, Entities.CATEGORY):
        raise ValidationError(UNSHAREABLE_LINK_ERROR)
    _require_access(
        actor_allowed=category.allowed(Action.RESTRICTED, user=actor),
        recipient_allowed=category.allowed(Action.RESTRICTED, user=recipient),
        recipient=recipient,
    )
    params: list[tuple[str, str]] = []
    detail: str | None = None
    filter_key = _first_param(query, "filter")
    if filter_key:
        saved = _resolve_saved_filter_for_parent(
            filter_key, category, actor=actor, recipient=recipient
        )
        if saved is not None:
            params.append(("filter", saved.urlsafe_key))
            detail = saved.name
    elif _first_param(query, "tool") == "filters":
        params.append(("tool", "filters"))
        detail = "Filters"
    return {
        "path": _build_path(f"/categories/{category.urlsafe_key}", params),
        "label": _format_label(category.name or "Category", detail),
        "kind": "category",
    }


def _resolve_form(key: str, *, actor: User, recipient: User) -> MessageLink:
    form = Entities.fetch_one(key, request=Fetch.direct())
    if not isinstance(form, Entities.FORM):
        raise ValidationError(UNSHAREABLE_LINK_ERROR)
    _require_access(
        actor_allowed=form.allowed(Action.VIEW, user=actor),
        recipient_allowed=form.allowed(Action.VIEW, user=recipient),
        recipient=recipient,
    )
    return {
        "path": f"/forms/{form.urlsafe_key}",
        "label": _format_label(form.name or "Form"),
        "kind": "form",
    }


def _resolve_file(
    key: str,
    query: dict[str, list[str]],
    *,
    actor: User,
    recipient: User,
) -> MessageLink:
    entity = Entities.fetch_one(
        key,
        request=Fetch.nested(because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION),
    )
    if not isinstance(entity, (Entities.FILE, Entities.INGRESS)):
        raise ValidationError(UNSHAREABLE_LINK_ERROR)
    _require_access(
        actor_allowed=entity.allowed(Action.VIEW, user=actor),
        recipient_allowed=entity.allowed(Action.VIEW, user=recipient),
        recipient=recipient,
    )
    tab = _first_param(query, "tab")
    params: list[tuple[str, str]] = []
    tab_label: str | None = None
    if tab in FILE_TABS:
        params.append(("tab", tab))
        if tab != "info":
            tab_label = FILE_TABS[tab]
    file_name = (
        getattr(entity, "name", None)
        or getattr(entity, "filename", None)
        or "File"
    )
    return {
        "path": _build_path(f"/files/{entity.urlsafe_key}", params),
        "label": _format_label(str(file_name), tab_label),
        "kind": "file",
    }


def _resolve_filter(key: str, *, actor: User, recipient: User) -> MessageLink:
    saved = Entities.fetch_one(key, request=Fetch.direct())
    if not isinstance(saved, Entities.FILTER) or saved.parent is None:
        raise ValidationError(UNSHAREABLE_LINK_ERROR)
    parent = Entities.fetch_one(saved.parent, request=Fetch.direct())
    if isinstance(parent, Entities.CATEGORY):
        parent_action = Action.RESTRICTED
    elif isinstance(parent, Entities.PROJECT):
        parent_action = Action.VIEW
    else:
        raise ValidationError(UNSHAREABLE_LINK_ERROR)

    actor_ok = (
        parent.allowed(parent_action, user=actor)
        and saved.allowed(Action.VIEW, user=actor)
        and saved.related_entities_allowed(user=actor)
    )
    recipient_ok = (
        parent.allowed(parent_action, user=recipient)
        and saved.allowed(Action.VIEW, user=recipient)
        and saved.related_entities_allowed(user=recipient)
    )
    _require_access(
        actor_allowed=actor_ok,
        recipient_allowed=recipient_ok,
        recipient=recipient,
    )
    label = _format_label(parent.name or "Filter", saved.name) if parent.name else _format_label(saved.name or "Filter")
    return {
        "path": f"/filters/{saved.urlsafe_key}",
        "label": label,
        "kind": "filter",
    }


def _resolve_users_index(
    query: dict[str, list[str]],
    *,
    actor: User,
    recipient: User,
) -> MessageLink:
    _require_access(
        actor_allowed=actor.has_permission(Resource.USERS, Action.RESTRICTED),
        recipient_allowed=recipient.has_permission(Resource.USERS, Action.RESTRICTED),
        recipient=recipient,
    )
    params: list[tuple[str, str]] = []
    detail: str | None = None
    group_key = _first_param(query, "group")
    if group_key:
        group = Entities.fetch_one(group_key, request=Fetch.direct())
        if isinstance(group, Entities.USER_GROUP):
            params.append(("group", group.urlsafe_key))
            detail = group.name
    return {
        "path": _build_path("/users/index", params),
        "label": _format_label("Users", detail),
        "kind": "user",
    }


def _resolve_admin(
    query: dict[str, list[str]],
    *,
    actor: User,
    recipient: User,
) -> MessageLink:
    _require_access(
        actor_allowed=actor.has_permission(Resource.SITE, Action.ALL),
        recipient_allowed=recipient.has_permission(Resource.SITE, Action.ALL),
        recipient=recipient,
    )
    tab = _first_param(query, "tab")
    params: list[tuple[str, str]] = []
    tab_label: str | None = None
    if tab in ADMIN_TABS:
        params.append(("tab", tab))
        tab_label = ADMIN_TABS[tab]
    return {
        "path": _build_path("/admin", params),
        "label": _format_label("Admin", tab_label),
        "kind": "admin",
    }


def _resolve_analytics(
    query: dict[str, list[str]],
    *,
    actor: User,
    recipient: User,
) -> MessageLink:
    analytics_enabled = bool(getattr(CONFIG, "ANALYTICS", False)) or bool(
        getattr(CONFIG, "AI_OBSERVABILITY", False)
    )
    if not analytics_enabled:
        raise ValidationError(UNSHAREABLE_LINK_ERROR)
    _require_access(
        actor_allowed=actor.has_permission(Resource.SITE, Action.EDIT),
        recipient_allowed=recipient.has_permission(Resource.SITE, Action.EDIT),
        recipient=recipient,
    )
    period = _first_param(query, "period")
    params = [("period", period)] if period in ANALYTICS_PERIODS else []
    return {
        "path": _build_path("/analytics/", params),
        "label": "Analytics",
        "kind": "analytics",
    }


def _resolve_manual(parts: list[str]) -> MessageLink:
    if len(parts) == 1:
        return {"path": "/manual/", "label": "Manual", "kind": "manual"}
    if len(parts) == 2 and parts[1] in VALID_MANUAL_SECTIONS:
        section = parts[1]
        return {
            "path": f"/manual/{section}",
            "label": _format_label("Manual", MANUAL_SECTION_NAMES.get(section)),
            "kind": "manual",
        }
    raise ValidationError(UNSHAREABLE_LINK_ERROR)


def _resolve_help(parts: list[str]) -> MessageLink:
    if len(parts) == 1:
        return {"path": "/help/", "label": "Help", "kind": "help"}
    if len(parts) == 2:
        try:
            topic = get_topic(parts[1])
        except KeyError as error:
            raise ValidationError(UNSHAREABLE_LINK_ERROR) from error
        return {
            "path": f"/help/{topic.id}",
            "label": _format_label("Help", topic.title),
            "kind": "help",
        }
    raise ValidationError(UNSHAREABLE_LINK_ERROR)


def resolve_message_link(
    raw_url: str | None,
    *,
    actor: User,
    recipient: User,
) -> MessageLink:
    """Validate a same-origin app route and verify actor & recipient view access."""
    path, query = _parse_relative_url(raw_url)
    actor = _hydrate_user(actor)
    recipient = _hydrate_user(recipient)

    if not collaboration.managed_user(actor) or not collaboration.managed_user(recipient):
        raise ValidationError(UNSHAREABLE_LINK_ERROR)

    parts = [part for part in path.split("/") if part]

    if not parts:
        return {"path": "/", "label": "Home", "kind": "home"}

    head = parts[0]

    if head == "pages" and len(parts) == 2:
        return _resolve_page(parts[1], query, actor=actor, recipient=recipient)

    if head == "tasks":
        if len(parts) == 2 and parts[1] == "index":
            undated = _first_param(query, "undated") == "true"
            return {
                "path": "/tasks/index?undated=true" if undated else "/tasks/index",
                "label": "Undated Tasks" if undated else "Tasks",
                "kind": "task",
            }
        if len(parts) == 2:
            return _resolve_task(parts[1], actor=actor, recipient=recipient)

    if head == "projects":
        if len(parts) == 2:
            return _resolve_project(parts[1], query, actor=actor, recipient=recipient)
        if len(parts) == 4 and parts[2] == "status":
            return _resolve_project(
                parts[1],
                query,
                actor=actor,
                recipient=recipient,
                status_model_key=parts[3],
            )

    if head == "categories" and len(parts) == 2:
        return _resolve_category(parts[1], query, actor=actor, recipient=recipient)

    if head == "forms":
        if len(parts) == 1 or (len(parts) == 2 and parts[1] == "index"):
            _require_access(
                actor_allowed=actor.has_permission(Resource.FORMS, Action.VIEW),
                recipient_allowed=recipient.has_permission(Resource.FORMS, Action.VIEW),
                recipient=recipient,
            )
            return {"path": "/forms/index", "label": "Forms", "kind": "form"}
        if len(parts) == 2:
            return _resolve_form(parts[1], actor=actor, recipient=recipient)

    if head == "files" and len(parts) == 2:
        return _resolve_file(parts[1], query, actor=actor, recipient=recipient)

    if head == "filters" and len(parts) == 2:
        return _resolve_filter(parts[1], actor=actor, recipient=recipient)

    if head == "users" and len(parts) == 2 and parts[1] == "index":
        return _resolve_users_index(query, actor=actor, recipient=recipient)

    if head == "admin" and len(parts) == 1:
        return _resolve_admin(query, actor=actor, recipient=recipient)

    if head == "analytics" and len(parts) == 1:
        return _resolve_analytics(query, actor=actor, recipient=recipient)

    if head == "manual":
        return _resolve_manual(parts)

    if head == "help":
        return _resolve_help(parts)

    raise ValidationError(UNSHAREABLE_LINK_ERROR)
