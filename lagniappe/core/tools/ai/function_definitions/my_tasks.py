"""AI declaration and handler for cross-workspace user task lookups."""

from __future__ import annotations

from collections.abc import Mapping
import base64
import binascii
from datetime import UTC, date, datetime, timedelta
import hashlib
import json
from typing import TYPE_CHECKING, cast

from google.genai import types

from lagniappe.core.definitions import Action, Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.tools.ai.references import hash_reference
from lagniappe.core.tools.cache.core import cache as redis_cache
from lagniappe.core.tools.cache.keys import Keys
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database.core import DATA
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
MY_TASKS_SNAPSHOT_SCHEMA_VERSION = 1
MY_TASKS_SNAPSHOT_TTL = int(timedelta(minutes=5).total_seconds())
MAX_CACHED_MY_TASKS = 2000
MY_TASKS_CHANNELS = ("categories", "projects", "pages", "tasks", "forms", "users")


GET_MY_TASKS = types.FunctionDeclaration(
    name="get_my_tasks",
    description=(
        "List incomplete Tasks across the workspace and personal Page without looping "
        "over every Project. Ideal for overdue checks, daily/weekly digests, and "
        "workload summaries. Supports scopes: 'overdue' (strictly before today in the "
        "user's timezone), 'due_today' (due today), 'due_soon' (overdue plus tasks due "
        "within days_ahead), and 'all_open' (all incomplete tasks). Defaults to tasks "
        "assigned to the current user (assigned_only=true). Follow next_cursor while "
        "has_more is true to retrieve all matching tasks."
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
                    "description": "Maximum tasks to return per page (1 to 50, default 30).",
                },
                "cursor": {
                    "type": "string",
                    "description": (
                        "Opaque next_cursor from a previous get_my_tasks response. "
                        "Omit on the first call; restart without it if stale."
                    ),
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


def _encode_cursor(snapshot: str, offset: int) -> str:
    return base64.urlsafe_b64encode(
        json.dumps(
            {"snapshot": snapshot, "offset": offset},
            separators=(",", ":"),
        ).encode()
    ).decode()


def _decode_cursor(cursor: str) -> tuple[str, int] | None:
    try:
        decoded = json.loads(
            base64.b64decode(cursor, altchars=b"-_", validate=True)
        )
    except (ValueError, TypeError, binascii.Error):
        return None
    if (
        not isinstance(decoded, dict)
        or set(decoded) != {"snapshot", "offset"}
        or not isinstance(decoded["snapshot"], str)
        or not decoded["snapshot"]
        or type(decoded["offset"]) is not int
        or decoded["offset"] <= 0
    ):
        return None
    return decoded["snapshot"], decoded["offset"]


def _snapshot_cache_key(user: User, snapshot: str) -> str:
    user_key = (
        getattr(user, "hash", None)
        or getattr(user, "urlsafe_key", None)
        or getattr(user, "email", None)
        or "anonymous"
    )
    return Keys.AI_MY_TASKS_SNAPSHOT.value.format(user_key, snapshot)


def _read_channel_revisions() -> tuple[str, ...] | None:
    """Read durable collection revisions in one batch; absent state disables shortcuts."""
    client = getattr(DATA, "_datastore_client", None)
    if client is None:
        return None
    keys = [client.key("site", channel) for channel in MY_TASKS_CHANNELS]
    rows = client.get_multi(keys)
    by_key = {row.key: row for row in rows if row and row.key is not None}
    revisions: list[str] = []
    for key in keys:
        value = by_key.get(key, {}).get("fingerprint")
        if not isinstance(value, str) or not value:
            return None
        revisions.append(value)
    return tuple(revisions)


def _get_cached_snapshot(cache_key: str) -> dict[str, object] | None:
    if getattr(redis_cache, "_redis", None) is None:
        return None
    try:
        raw = redis_cache.get(cache_key)
    except Exception:
        return None
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _store_cached_snapshot(cache_key: str, payload: Mapping[str, object]) -> None:
    if getattr(redis_cache, "_redis", None) is None:
        return
    try:
        redis_cache.redis.set(
            cache_key,
            json.dumps(payload, separators=(",", ":")),
            ex=MY_TASKS_SNAPSHOT_TTL,
        )
    except Exception:
        return


def _build_response(
    *,
    scope: str,
    today_local: date,
    tz: object,
    assigned_only: bool,
    total_count: int,
    entries: list[dict[str, object]],
    offset: int,
    snapshot: str,
) -> dict[str, object]:
    overdue_count = sum(1 for entry in entries if entry.get("overdue"))
    next_offset = offset + len(entries)
    has_more = next_offset < total_count
    return {
        "scope": scope,
        "today": today_local.isoformat(),
        "timezone": str(tz),
        "assigned_only": assigned_only,
        "total_count": total_count,
        "returned_count": len(entries),
        "overdue_count": overdue_count,
        "has_more": has_more,
        "next_cursor": _encode_cursor(snapshot, next_offset) if has_more else None,
        "truncated": has_more,
        "tasks": entries,
    }


def execute_get_my_tasks(
    args: Mapping[str, object], user: User
) -> Mapping[str, object]:
    """Return permission-filtered open tasks for the user across the workspace."""
    cursor = args.get("cursor")
    decoded_cursor: tuple[str, int] | None = None
    if cursor is not None:
        if not isinstance(cursor, str) or not cursor or len(cursor) > 512:
            return {
                "error": "Invalid task cursor. Restart get_my_tasks without a cursor."
            }
        decoded_cursor = _decode_cursor(cursor)
        if decoded_cursor is None:
            return {
                "error": "Invalid or stale task cursor. Restart get_my_tasks without a cursor."
            }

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
    user_ref = hash_reference(user)
    effective_days_ahead = days_ahead if scope == "due_soon" else None

    revisions_before = _read_channel_revisions()
    if decoded_cursor is not None and revisions_before is not None:
        cursor_snapshot, cursor_offset = decoded_cursor
        cached = _get_cached_snapshot(_snapshot_cache_key(user, cursor_snapshot))
        if (
            cached is not None
            and cached.get("schema_version") == MY_TASKS_SNAPSHOT_SCHEMA_VERSION
            and cached.get("user") == user_ref
            and cached.get("scope") == scope
            and cached.get("days_ahead") == effective_days_ahead
            and cached.get("assigned_only") is assigned_only
            and cached.get("today") == today_local.isoformat()
            and cached.get("timezone") == str(tz)
            and cached.get("revisions") == list(revisions_before)
            and isinstance(cached.get("entries"), list)
        ):
            cached_entries = cast("list[dict[str, object]]", cached["entries"])
            total_count = len(cached_entries)
            if not 0 < cursor_offset < total_count:
                return {
                    "error": "Invalid or stale task cursor. Restart get_my_tasks without a cursor."
                }
            selected_entries = cached_entries[cursor_offset : cursor_offset + limit]
            return _build_response(
                scope=scope,
                today_local=today_local,
                tz=tz,
                assigned_only=assigned_only,
                total_count=total_count,
                entries=selected_entries,
                offset=cursor_offset,
                snapshot=cursor_snapshot,
            )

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
            item[1].hash or "",
        )
    )

    total_count = len(filtered)
    snapshot = hashlib.sha256(
        json.dumps(
            [
                user_ref,
                scope,
                effective_days_ahead,
                assigned_only,
                today_local.isoformat(),
                [
                    (
                        task.hash or "",
                        due_local.isoformat() if due_local else None,
                        (task.name or "").casefold(),
                    )
                    for due_local, task in filtered
                ],
            ],
            separators=(",", ":"),
        ).encode()
    ).hexdigest()

    offset = 0
    if decoded_cursor is not None:
        cursor_snapshot, cursor_offset = decoded_cursor
        if not 0 < cursor_offset < total_count or cursor_snapshot != snapshot:
            return {
                "error": "Invalid or stale task cursor. Restart get_my_tasks without a cursor."
            }
        offset = cursor_offset

    next_offset = offset + min(limit, max(total_count - offset, 0))
    has_more = next_offset < total_count
    if (
        has_more
        and total_count <= MAX_CACHED_MY_TASKS
        and revisions_before is not None
        and _read_channel_revisions() == revisions_before
    ):
        all_entries = [_task_entry(task, user, today_local, tz) for _, task in filtered]
        _store_cached_snapshot(
            _snapshot_cache_key(user, snapshot),
            {
                "schema_version": MY_TASKS_SNAPSHOT_SCHEMA_VERSION,
                "user": user_ref,
                "scope": scope,
                "days_ahead": effective_days_ahead,
                "assigned_only": assigned_only,
                "today": today_local.isoformat(),
                "timezone": str(tz),
                "revisions": list(revisions_before),
                "entries": all_entries,
            },
        )
        entries = all_entries[offset : offset + limit]
    else:
        selected = filtered[offset : offset + limit]
        entries = [_task_entry(task, user, today_local, tz) for _, task in selected]

    return _build_response(
        scope=scope,
        today_local=today_local,
        tz=tz,
        assigned_only=assigned_only,
        total_count=total_count,
        entries=entries,
        offset=offset,
        snapshot=snapshot,
    )
