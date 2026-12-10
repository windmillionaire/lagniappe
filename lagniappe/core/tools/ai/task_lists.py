"""Bounded task discovery shared by page task and page detail reads."""

import base64
import binascii
from datetime import UTC, date, datetime, tzinfo
import hashlib
import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.user import User

from lagniappe.core.definitions import Action
from lagniappe.core.tools.dates import user_timezone

from .references import hash_reference


DEFAULT_TASK_LIMIT = 25
MAX_TASK_LIMIT = 100
DESCRIPTION_LIMIT = 500
TASK_LIMIT_SCHEMA = {
    "type": "integer",
    "minimum": 1,
    "maximum": MAX_TASK_LIMIT,
    "description": "Maximum compact tasks per response (default 25, maximum 100).",
}


def encode_snapshot_cursor(snapshot: str, offset: int) -> str:
    """Encode an opaque base64url pagination cursor for a snapshot and offset."""
    return base64.urlsafe_b64encode(
        json.dumps(
            {"snapshot": snapshot, "offset": offset},
            separators=(",", ":"),
        ).encode()
    ).decode()


def decode_snapshot_cursor(cursor: str) -> tuple[str, int] | None:
    """Decode an opaque snapshot cursor into ``(snapshot, offset)``."""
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


def to_local_date(value: object, tz: tzinfo) -> date | None:
    """Convert a ``datetime`` (defaulting naive values to UTC) or ``date`` into a local ``date``."""
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=UTC)
        return dt.astimezone(tz).date()
    if isinstance(value, date):
        return value
    return None


def user_cache_key_id(user: object) -> str:
    """Return a stable non-empty cache key identity for ``user``."""
    return str(
        getattr(user, "hash", None)
        or getattr(user, "urlsafe_key", None)
        or getattr(user, "email", None)
        or "anonymous"
    )


def compact_task_list(
    page: Page, user: User, *, include_completed: object, limit: object = DEFAULT_TASK_LIMIT,
    cursor: object = None, view: object = None,
    schemas: dict[str, list[dict[str, object]]] | None = None,
) -> dict[str, object]:
    """Page an authorized list without serializing task forms or submissions.

    Page loads and filters its task relations once. Pagination bounds projection
    and response size, not the underlying Page relation fetch. A cursor identifies
    one viewer/page/scope and ordered task revision snapshot, never authorization.
    """
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= MAX_TASK_LIMIT
    ):
        return {"error": "limit must be an integer from 1 to 100"}
    if cursor is not None and (
        not isinstance(cursor, str) or not cursor or len(cursor) > 512
    ):
        return {
            "error": "Invalid task cursor. Restart this task list without a cursor."
        }

    scope = "active_and_completed" if include_completed else "active"
    tasks = [*page.tasks, *(page.completed_tasks if include_completed else [])]
    tasks = [task for task in tasks if task.allowed(Action.VIEW, user=user)]
    tasks.sort(
        key=lambda task: (bool(task.completed), (task.name or "").casefold(), task.hash)
    )
    snapshot = hashlib.sha256(
        json.dumps(
            [
                hash_reference(page),
                hash_reference(user),
                scope,
                [
                    (task.hash, bool(task.completed), str(task.modified))
                    for task in tasks
                ],
            ],
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    offset = 0
    if cursor:
        decoded = decode_snapshot_cursor(cursor)
        if (
            decoded is None
            or decoded[0] != snapshot
            or not 0 < decoded[1] < len(tasks)
        ):
            return {
                "error": "Invalid or stale task cursor. Restart this task list without a cursor."
            }
        offset = decoded[1]

    selected = tasks[offset : offset + limit]
    active, completed, errors = [], [], []
    if schemas is None:
        schemas = {}
    tz = user_timezone(user)
    for task in selected:
        try:
            row = _compact_task(task, user, tz)
            if view == "edit":
                from .function_definitions.get_entity import edit_entity
                row.update(edit_entity(task, user, schemas))
                row["completed"] = bool(task.completed)
                row["description_truncated"] = False
        except Exception:
            # Do not expose exception text, related records, or submission data.
            errors.append(
                {
                    "hash": hash_reference(task),
                    "message": "Task details could not be read. Use get_entities for this task.",
                }
            )
            continue
        (completed if row["completed"] else active).append(row)
    next_offset = offset + len(selected)
    has_more = next_offset < len(tasks)
    return {
        "tasks": active,
        **({"schemas": schemas} if view == "edit" else {}),
        **({"completed_tasks": completed} if include_completed else {}),
        "task_list": {
            "scope": scope,
            "limit": limit,
            "total_count": len(tasks),
            "active_count": sum(not task.completed for task in tasks),
            "completed_count": sum(bool(task.completed) for task in tasks),
            "returned_count": len(active) + len(completed),
            "has_more": has_more,
            "next_cursor": encode_snapshot_cursor(snapshot, next_offset)
            if has_more
            else None,
            "incomplete": bool(errors),
            **({"serialization_errors": errors} if errors else {}),
        },
    }


def _compact_task(task, user, tz):
    description = task.description or ""
    result = {
        "kind": "task",
        "hash": hash_reference(task),
        "name": task.name,
        "url": task._ai_url(),
        "completed": bool(task.completed),
        "description": description[:DESCRIPTION_LIMIT],
        "description_truncated": len(description) > DESCRIPTION_LIMIT,
        "permissions": {
            "can_view": True,
            "can_edit": task.allowed(Action.EDIT, user=user),
        },
    }
    for field in ("project", "model", "form"):
        entity = getattr(task, field)
        if entity and entity.allowed(Action.VIEW, user=user):
            result[field] = {
                "kind": entity.entity_kind,
                "hash": hash_reference(entity),
                "name": entity.name,
            }
    for field in ("due_date", "completed_on"):
        value = getattr(task, field)
        if value:
            local_date = to_local_date(value, tz)
            result[field] = (local_date if local_date is not None else value).isoformat()
    return result
