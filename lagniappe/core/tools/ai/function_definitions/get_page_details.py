"""Function declaration and handler for loading a page and its related context."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lagniappe.core.entities.user import User

from google.genai import types

from lagniappe.core.definitions import Action, Fetch
from lagniappe.core.entities import Entities
from ..task_lists import DEFAULT_TASK_LIMIT, TASK_LIMIT_SCHEMA, compact_task_list


GET_PAGE_DETAILS = types.FunctionDeclaration(
    name="get_page_details",
    description=(
        "Load the full details of a page, including its model category, tasks, "
        "and attached file metadata and summaries. Tasks are not simple "
        "checkboxes — they carry rich data such "
        "as form submissions, descriptions, and linked entities, and often "
        "represent goals, project details, or structured records. Use this "
        "when a form requires context from the page — for example, generating "
        "a summary, writing creative content, or filling fields that depend "
        "on the page's topic, category, or task data. Set compact_tasks=true for "
        "a bounded active-task list without task schemas/submissions; task_list "
        "describes counts, continuation and partial errors. Use get_page_tasks "
        "with compact=true when discovery also needs completed tasks."
    ),
    parameters=types.Schema.model_validate({
        "type": "object",
        "properties": {
            "view": {"type": "string", "enum": ["default", "edit"]},
            "id": {
                "type": "string",
                "description": "The page hash token from prompt context or search results.",
            },
            "exclude_tasks": {
                "type": "boolean",
                "description": (
                    "When true, omit the page's tasks from the response. "
                    "Tasks are included by default."
                ),
            },
            "exclude_files": {
                "type": "boolean",
                "description": (
                    "When true, omit files attached to the page. File metadata "
                    "and summaries are included by default."
                ),
            },
            "exclude_notes": {
                "type": "boolean",
                "description": (
                    "When true, omit notes attached to the page. Visible page "
                    "notes are included by default when present."
                ),
            },
            "compact_tasks": {
                "type": "boolean",
                "description": "Return compact active tasks; page/category and file details keep their existing shape. Defaults to false; exclude_tasks takes precedence.",
            },
            "task_limit": TASK_LIMIT_SCHEMA,
            "task_cursor": {
                "type": "string",
                "description": "task_list.next_cursor from this page's previous compact_tasks read. Continue with get_page_details using compact_tasks=true, or restart without it if stale.",
            },
        },
        "required": ["id"],
    }),
)


def execute_get_page_details(args: Mapping[str, object], user: User) -> Mapping[str, object]:
    identifier = args.get("id")
    if not isinstance(identifier, str) or not identifier:
        return {"error": "id is required"}

    page = Entities.fetch_one(identifier, request=Fetch.direct())
    if not page or not isinstance(page, Entities.PAGE):
        return {"error": "Page not found"}

    if not page.allowed(Action.VIEW, user):
        return {"error": "Access denied"}

    from .get_entity import edit_entity, hoist_entity_form_schema

    schemas: dict[str, list[dict[str, object]]] = {}
    is_edit = args.get("view") == "edit"
    result: dict[str, object] = {
        "page": (
            edit_entity(page, user, schemas)
            if is_edit
            else hoist_entity_form_schema(page.to_ai(user), schemas)
        )
    }

    if page.model:
        result["category"] = hoist_entity_form_schema(page.model.to_ai(user), schemas)

    if not args.get("exclude_tasks"):
        if args.get("compact_tasks") or is_edit:
            listing = compact_task_list(
                page,
                user,
                include_completed=False,
                view=args.get("view"),
                limit=args.get("task_limit", DEFAULT_TASK_LIMIT),
                cursor=args.get("task_cursor"),
                schemas=schemas,
            )
            if "error" in listing:
                return listing
            result.update(listing)
        elif "task_limit" in args or "task_cursor" in args:
            return {"error": "task_limit and task_cursor require compact_tasks=true"}
        else:
            result["tasks"] = [
                hoist_entity_form_schema(t.to_ai(user), schemas) for t in page.tasks
            ]

    if not args.get("exclude_files"):
        result["files"] = [f.to_ai(user) for f in page.files]

    if (
        not args.get("exclude_notes")
        and not getattr(page, "_testing", False)
        and getattr(page, "has_notes", False)
    ):
        from lagniappe.core.tools.database import get as database_get
        from .get_notes import _load_notes

        page_notes = _load_notes(database_get.page_notes(page), user)[:50]
        if page_notes:
            result["notes"] = [note.to_ai(user) for note in page_notes]

    if schemas or is_edit:
        result["schemas"] = schemas

    return result
