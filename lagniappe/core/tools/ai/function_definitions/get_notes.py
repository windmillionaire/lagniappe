"""Function declaration and handler for reading Home and Page notes."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from google.cloud.datastore import Entity as DatastoreEntity
    from lagniappe.core.entities.note import Note
    from lagniappe.core.entities.user import User

from google.genai import types

from lagniappe.core.definitions import Action, Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import get as database_get


DEFAULT_NOTE_LIMIT = 25
MAX_NOTE_LIMIT = 100

GET_NOTES = types.FunctionDeclaration(
    name="get_notes",
    description=(
        "List notes visible to the current user (Home notes, notes on a specific "
        "Page, or both). Returns each note's hash token, body, scope, visibility, "
        "author, timestamps, and parent page when applicable. Private notes "
        "authored by other users are never returned."
    ),
    parameters=types.Schema.model_validate({
        "type": "object",
        "properties": {
            "scope": {
                "type": "string",
                "enum": ["home", "page", "all"],
                "description": "Which notes to read: home, page, or all (defaults to all).",
            },
            "page_id": {
                "type": "string",
                "description": (
                    "Optional Page hash token to read notes attached to one Page. "
                    "Required when scope is page."
                ),
            },
            "limit": {
                "type": "integer",
                "description": f"Maximum notes to return; defaults to {DEFAULT_NOTE_LIMIT}, max {MAX_NOTE_LIMIT}.",
            },
        },
    }),
)


def _note_limit(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return DEFAULT_NOTE_LIMIT
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = DEFAULT_NOTE_LIMIT
    return max(1, min(parsed, MAX_NOTE_LIMIT))


def _load_notes(raw_notes: Sequence[DatastoreEntity], user: User) -> list[Note]:
    if not raw_notes:
        return []
    loaded = [
        entity
        for entity in Entities.fetch(*raw_notes, request=Fetch.direct())
        if isinstance(entity, Entities.NOTE)
    ]
    visible = [note for note in loaded if note.ai_readable_by(user)]
    visible.sort(
        key=lambda note: note.created or datetime.min.replace(tzinfo=UTC),
        reverse=True,
    )
    return visible


def execute_get_notes(args: Mapping[str, object], user: User) -> Mapping[str, object]:
    args = args or {}
    scope = str(args.get("scope") or "all").strip().lower()
    if scope not in {"home", "page", "all"}:
        return {"error": "scope must be home, page, or all"}

    page_id = args.get("page_id")
    limit = _note_limit(args.get("limit"))

    if scope == "page" or page_id:
        if not isinstance(page_id, str) or not page_id.strip():
            return {"error": "page_id is required when scope is page"}
        page = Entities.fetch_one(page_id, request=Fetch.direct())
        if not page or not isinstance(page, Entities.PAGE):
            return {"error": "Page not found"}
        if not page.allowed(Action.VIEW, user=user):
            return {"error": "Access denied"}
        visible = _load_notes(database_get.page_notes(page), user)
        selected = visible[:limit]
        from ..references import hash_reference

        return {
            "scope": "page",
            "page": {"hash": hash_reference(page), "name": page.name or ""},
            "total_count": len(visible),
            "returned_count": len(selected),
            "truncated": len(visible) > len(selected),
            "notes": [note.to_ai(user) for note in selected],
        }

    raw_by_key: dict[object, DatastoreEntity] = {}
    if scope in {"home", "all"}:
        for raw in database_get.home_notes(user):
            raw_by_key[raw.key] = raw
    if scope == "all":
        for raw in database_get.notes_by_user(user):
            raw_by_key.setdefault(raw.key, raw)

    visible = _load_notes(list(raw_by_key.values()), user)
    selected = visible[:limit]
    return {
        "scope": scope,
        "total_count": len(visible),
        "returned_count": len(selected),
        "truncated": len(visible) > len(selected),
        "notes": [note.to_ai(user) for note in selected],
    }
