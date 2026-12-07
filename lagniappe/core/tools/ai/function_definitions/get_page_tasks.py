"""Function declaration and handler for loading a page's tasks."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lagniappe.core.entities.user import User

from google.genai import types

from lagniappe.core.definitions import Action, Fetch
from lagniappe.core.entities import Entities
from ..references import hash_reference
from ..task_lists import DEFAULT_TASK_LIMIT, TASK_LIMIT_SCHEMA, compact_task_list


GET_PAGE_TASKS = types.FunctionDeclaration(
    name="get_page_tasks",
    description=(
        "Load active and completed tasks belonging to a page. Prefer compact=true "
        "for discovery and duplicate-work checks: names, hashes, browser links, "
        "completion state, bounded descriptions, dates and model/form references, "
        "without schemas or submissions. Inspect task_list for counts, continuation "
        "and partial errors; follow next_cursor before claiming a complete inventory. "
        "Use get_entities on likely matches when descriptions or form values matter; "
        "use get_schema for a referenced task/form when preparing field values. "
        "Reuse sufficient search/list evidence; a duplicate check does not require both. "
        "Omit compact for the existing full task details."
    ),
    parameters=types.Schema.model_validate({
        "type": "object",
        "properties": {
            "view": {"type": "string", "enum": ["default", "edit"]},
            "id": {
                "type": "string",
                "description": "The page hash token from prompt context or search results.",
            },
            "compact": {
                "type": "boolean",
                "description": "Return lightweight, paginated tasks. Defaults to false.",
            },
            "limit": TASK_LIMIT_SCHEMA,
            "cursor": {
                "type": "string",
                "description": "task_list.next_cursor from this page's previous compact get_page_tasks result. Omit on the first read; restart without it if stale.",
            },
        },
        "required": ["id"],
    }),
)


def execute_get_page_tasks(args: Mapping[str, object], user: User) -> Mapping[str, object]:
    identifier = args.get("id")
    if not isinstance(identifier, str) or not identifier:
        return {"error": "id is required"}

    page = Entities.fetch_one(identifier, request=Fetch.direct())
    if not page or not isinstance(page, Entities.PAGE):
        return {"error": "Page not found"}

    if not page.allowed(Action.VIEW, user):
        return {"error": "Access denied"}

    if args.get("compact") or args.get("view") == "edit":
        listing = compact_task_list(
            page,
            user,
            include_completed=True,
            view=args.get("view"),
            limit=args.get("limit", DEFAULT_TASK_LIMIT),
            cursor=args.get("cursor"),
        )
        if "error" in listing:
            return listing
        return {"page": {"hash": hash_reference(page), "name": page.name}, **listing}
    if "limit" in args or "cursor" in args:
        return {"error": "limit and cursor require compact=true"}

    from .get_entity import hoist_entity_form_schema

    schemas: dict[str, list[dict[str, object]]] = {}
    active_tasks = [
        hoist_entity_form_schema(t.to_ai(user), schemas) for t in page.tasks
    ]
    done_tasks = [
        hoist_entity_form_schema(t.to_ai(user), schemas) for t in page.completed_tasks
    ]
    return {
        "page": {
            "hash": hash_reference(page),
            "name": page.name,
        },
        "tasks": active_tasks,
        "completed_tasks": done_tasks,
        **({"schemas": schemas} if schemas else {}),
    }
