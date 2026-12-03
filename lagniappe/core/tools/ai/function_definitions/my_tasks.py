"""AI declaration and handler for cross-workspace user task lookups."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, cast

from google.genai import types

from lagniappe.core.definitions import Action, Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.tools.ai.references import hash_reference
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.dates import user_timezone

if TYPE_CHECKING:
    from google.cloud.datastore import Key
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.task import Task
    from lagniappe.core.entities.user import User


MY_TASKS_SCOPES = frozenset({"overdue", "due_today", "due_soon", "all_open"})
DEFAULT_DAYS_AHEAD = 7
MAX_DAYS_AHEAD = 90
DEFAULT_LIMIT = 30
MAX_LIMIT = 50


GET_MY_TASKS = types.FunctionDeclaration(
    name="get_my_tasks",
    description=(
        "List incomplete Tasks across the workspace and personal Page without looping "
        "over every Project. Ideal for overdue checks, daily/weekly digests, and "
        "workload summaries. Supports scopes: 'overdue' (strictly before today in the "
        "user's timezone), 'due_today' (due today), 'due_soon' (overdue plus tasks due "
        "within days_ahead), and 'all_open' (all incomplete tasks). Defaults to tasks "
        "assigned to the current user (assigned_only=true)."
    ),
    parameters=types.Schema.model_validate(
        {
            "type": "object",
            "properties": {
                "scope": {
                    "type": "string",
                    "enum": ["overdue", "due_today", "due_soon", "all_open"],
                    "description": (
                        "Task due-date window: 'overdue', 'due_today', 'due_soon' "
                        "(default), or 'all_open'."
                    ),
                },
                "days_ahead": {
                    "type": "integer",
                    "description": (
                        "Number of days ahead to include when scope is 'due_soon' "
                        "(1 to 90, default 7)."
                    ),
                },
                "assigned_only": {
                    "type": "boolean",
                    "description": (
                        "When true (default), return tasks assigned to the current user "
                        "or on their personal Page. When false, include all visible "
                        "workspace tasks matching the scope."
                    ),
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum tasks to return (1 to 50, default 30).",
                },
            },
        }
    ),
)


def _clamp_int(value: object, default: int, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        parsed = int(cast(int | str, value))
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, parsed))


def _due_local_date(value: object, tz) -> date | None:
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=UTC)
        return dt.astimezone(tz).date()
    if isinstance(value, date):
        return value
    return None


def _task_entry(task: Task, user: User, today_local: date, tz) -> dict[str, object]:
    due_local = _due_local_date(task.due_date, tz)
    overdue = bool(due_local and due_local < today_local)
    days_overdue = (today_local - due_local).days if overdue and due_local else 0
    page = task.page if task.properties.page.is_set else None
    project = task.project if task.properties.project.is_set else None
    entry: dict[str, object] = {
        "hash": hash_reference(task),
        "name": task.name,
        "due_date": due_local.isoformat() if due_local else None,
        "overdue": overdue,
        "days_overdue": days_overdue,
        "url": task._ai_url(),
    }
    if page is not None and page.allowed(Action.VIEW, user=user):
        entry["page"] = {
            "hash": hash_reference(page),
            "name": page.name,
            "kind": "page",
        }
    if project is not None and project.allowed(Action.VIEW, user=user):
        entry["project"] = {
            "hash": hash_reference(project),
            "name": project.name,
            "kind": "project",
        }
    return entry


def execute_get_my_tasks(
    args: Mapping[str, object], user: User
) -> Mapping[str, object]:
    """Return permission-filtered open tasks for the user across the workspace."""
    scope = str(args.get("scope") or "due_soon").strip().casefold()
    if scope not in MY_TASKS_SCOPES:
        scope = "due_soon"
    days_ahead = _clamp_int(
        args.get("days_ahead"), DEFAULT_DAYS_AHEAD, 1, MAX_DAYS_AHEAD
    )
    limit = _clamp_int(args.get("limit"), DEFAULT_LIMIT, 1, MAX_LIMIT)
    assigned_only = bool(args.get("assigned_only", True))

    tz = user_timezone(user)
    now_utc = datetime.now(UTC)
    today_local = now_utc.astimezone(tz).date()

    hashes = user.properties.restrictions.task
    viewer_page: Page | None = user.page
    query_hashes = [] if assigned_only else hashes

    if assigned_only and viewer_page is None:
        raw_tasks = []
    elif scope == "all_open":
        raw_tasks = database_get.open_assigned_tasks(
            hashes=query_hashes,
            assigned_to=viewer_page,
        )
    else:
        # Query with a 1-day UTC buffer on the upper bound, then filter precisely
        # in the user's local timezone.
        buffer_days = days_ahead + 2 if scope == "due_soon" else 2
        cutoff = now_utc + timedelta(days=buffer_days)
        raw_tasks = database_get.due_tasks(
            hashes=query_hashes,
            assigned_to=viewer_page,
            before=cutoff,
        )

    # Include personal Page open tasks, since personal tasks may not explicitly
    # set assigned_to and restricted users without group hashes can still view them.
    seen_keys = {getattr(row, "key", None) for row in raw_tasks}
    if viewer_page is not None:
        for row in database_get.page_tasks(viewer_page):
            if row.get("completed"):
                continue
            key = getattr(row, "key", None)
            if key and key not in seen_keys:
                raw_tasks.append(row)
                seen_keys.add(key)

    related_roots: list[Page | Key | str] = []
    for row in raw_tasks:
        row_data = getattr(row, "db", row)
        page_key = row_data.get("page")
        if page_key:
            related_roots.append(
                viewer_page
                if viewer_page and page_key == viewer_page.key
                else cast("Key | str", page_key)
            )
        project_key = row_data.get("project")
        if project_key:
            related_roots.append(cast("Key | str", project_key))

    loaded = Entities.fetch(*raw_tasks, *related_roots, request=Fetch.direct())
    visible_tasks: list[Task] = []
    for entity in loaded:
        if (
            getattr(entity, "entity_kind", None) != "task"
            or getattr(entity, "completed", False)
            or not entity.allowed(Action.VIEW, user=user)
        ):
            continue
        task = cast("Task", entity)
        if assigned_only:
            if viewer_page is None:
                continue
            is_personal = task.properties.page.key == viewer_page.key
            is_assigned = task.properties.assigned_to.key == viewer_page.key
            if not (is_personal or is_assigned):
                continue
        visible_tasks.append(task)

    horizon_local = today_local + timedelta(days=days_ahead)
    filtered: list[tuple[date | None, Task]] = []
    for task in visible_tasks:
        due_local = _due_local_date(task.due_date, tz)
        if scope == "overdue" and (due_local is None or due_local >= today_local):
            continue
        if scope == "due_today" and due_local != today_local:
            continue
        if scope == "due_soon" and (due_local is None or due_local > horizon_local):
            continue
        filtered.append((due_local, task))

    filtered.sort(
        key=lambda item: (
            item[0] is None,
            item[0] or date.max,
            (item[1].name or "").casefold(),
        )
    )

    total_count = len(filtered)
    selected = filtered[:limit]
    entries = [_task_entry(task, user, today_local, tz) for _, task in selected]
    overdue_count = sum(1 for entry in entries if entry["overdue"])

    return {
        "scope": scope,
        "today": today_local.isoformat(),
        "timezone": str(tz),
        "assigned_only": assigned_only,
        "total_count": total_count,
        "returned_count": len(entries),
        "overdue_count": overdue_count,
        "truncated": total_count > len(entries),
        "tasks": entries,
    }
