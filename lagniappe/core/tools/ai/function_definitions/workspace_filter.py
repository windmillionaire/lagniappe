"""AI declarations and handlers for shared-cache workspace filter queries."""

from collections.abc import Mapping
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from lagniappe.core.entities.user import User
    from lagniappe.core.tools.filters.contract import FilterParent

from google.genai import types

from lagniappe.core import exceptions
from lagniappe.core.definitions import Action, Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.tools.filters import (
    describe_filter_fields,
    list_saved_filters,
    query_workspace_filter,
    resolve_saved_filter,
    run_saved_filter,
)


FILTER_COMPARATORS = (
    "is_true",
    "is_false",
    "eq",
    "gt",
    "lt",
    "gte",
    "lte",
    "contains",
    "in",
    "substring",
    "contains_any",
    "between",
)
FILTER_SORTS = (
    "modified_desc",
    "modified_asc",
    "due_date_asc",
    "due_date_desc",
    "name_asc",
)


GET_FILTER_SCHEMA = types.FunctionDeclaration(
    name="get_filter_schema",
    description=(
        "Describe the filterable task fields under one project or page fields "
        "under one category. Returns exact source hash tokens, field ids, value "
        "types, supported comparators, select choices, and allowed model-task/form "
        "values. Call this before query_workspace_filter when the needed fields "
        "or comparators are not already known."
    ),
    parameters=types.Schema.model_validate({
        "type": "object",
        "properties": {
            "id": {
                "type": "string",
                "description": (
                    "The project or category hash token from workspace inventory "
                    "or search results."
                ),
            },
        },
        "required": ["id"],
    }),
)


QUERY_WORKSPACE_FILTER = types.FunctionDeclaration(
    name="query_workspace_filter",
    description=(
        "Run a read-only structured filter over tasks in one project or pages in "
        "one category. The shared parent cache is warmed or refreshed first; "
        "results are then filtered by the current user's view permissions, with "
        "attached Form schemas deduplicated in top-level schemas keyed by form hash. Use "
        "get_filter_schema to discover source_id, field, comparator, and choice "
        "values. All conditions are combined with AND. Values are strings even "
        "for numbers and dates; use ISO YYYY-MM-DD dates. Follow next_cursor "
        "while has_more is true (restart without a cursor if stale). Set "
        "include_document=false to omit Page/Project document text and image "
        "summaries for faster fields-only syncs."
    ),
    parameters=types.Schema.model_validate({
        "type": "object",
        "properties": {
            "id": {
                "type": "string",
                "description": "The project or category hash token.",
            },
            "conditions": {
                "type": "array",
                "description": "One to twelve conditions, all of which must match.",
                "items": {
                    "type": "object",
                    "properties": {
                        "source_id": {
                            "type": "string",
                            "description": (
                                "The field source hash from get_filter_schema. "
                                "Omit for ordinary project/category fields; use a "
                                "form hash for attached form submission fields."
                            ),
                        },
                        "field": {
                            "type": "string",
                            "description": "Exact field id from get_filter_schema.",
                        },
                        "comparator": {
                            "type": "string",
                            "enum": list(FILTER_COMPARATORS),
                            "description": "A comparator allowed for this field.",
                        },
                        "values": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": (
                                "No values for is_true/is_false; exactly two for "
                                "between; otherwise one or more as required by the "
                                "selected comparator. Entity values must be hash "
                                "tokens."
                            ),
                        },
                    },
                    "required": ["field", "comparator", "values"],
                },
            },
            "limit": {
                "type": "integer",
                "description": "Maximum results to return; defaults to 25, max 100.",
            },
            "sort": {
                "type": "string",
                "enum": list(FILTER_SORTS),
                "description": "Result ordering; defaults to modified_desc.",
            },
            "include_inactive": {
                "type": "boolean",
                "description": "Include inactive records. Defaults to false.",
            },
            "cursor": {
                "type": "string",
                "description": "Opaque next_cursor from a previous response with the same query and sort.",
            },
            "include_document": {
                "type": "boolean",
                "description": "Include Page/Project document text and image summaries. Defaults to true.",
            },
        },
        "required": ["id", "conditions"],
    }),
)


LIST_SAVED_FILTERS = types.FunctionDeclaration(
    name="list_saved_filters",
    description=(
        "List saved filters visible to the current user across the workspace, or "
        "scoped to one project or category when id is provided. Returns each "
        "filter's hash token, name, parent, url, and readable conditions so you "
        "can run an existing saved view directly with run_saved_filter."
    ),
    parameters=types.Schema.model_validate({
        "type": "object",
        "properties": {
            "id": {
                "type": "string",
                "description": (
                    "Optional project or category hash token to list saved "
                    "filters for that container only."
                ),
            },
        },
    }),
)


RUN_SAVED_FILTER = types.FunctionDeclaration(
    name="run_saved_filter",
    description=(
        "Execute an existing saved filter by its hash token from "
        "list_saved_filters (or workspace context) through the shared parent "
        "cache with live view permission checks and deduplicated form schemas. "
        "Follow next_cursor while has_more is true; set include_document=false "
        "to omit document text and image summaries."
    ),
    parameters=types.Schema.model_validate({
        "type": "object",
        "properties": {
            "id": {
                "type": "string",
                "description": "The saved filter hash token from list_saved_filters.",
            },
            "limit": {
                "type": "integer",
                "description": "Maximum results to return; defaults to 25, max 100.",
            },
            "sort": {
                "type": "string",
                "enum": list(FILTER_SORTS),
                "description": "Result ordering; defaults to modified_desc.",
            },
            "include_inactive": {
                "type": "boolean",
                "description": "Include inactive records. Defaults to false.",
            },
            "cursor": {
                "type": "string",
                "description": "Opaque next_cursor from a previous response with the same filter and sort.",
            },
            "include_document": {
                "type": "boolean",
                "description": "Include Page/Project document text and image summaries. Defaults to true.",
            },
        },
        "required": ["id"],
    }),
)


def execute_get_filter_schema(args: Mapping[str, object], user: User) -> Mapping[str, object]:
    """Return a permission-filtered filter schema for a project/category."""
    parent, error = _filter_parent(args, user)
    if error:
        return error
    try:
        assert parent is not None
        return describe_filter_fields(parent, user)
    except exceptions.ValidationError as error:
        return {"error": str(error)}


def execute_query_workspace_filter(args: Mapping[str, object], user: User) -> Mapping[str, object]:
    """Compile and execute a permission-filtered shared-cache query."""
    parent, error = _filter_parent(args, user)
    if error:
        return error
    try:
        assert parent is not None
        limit = args.get("limit")
        sort = args.get("sort") or "modified_desc"
        include_inactive = bool(args.get("include_inactive", False))
        cursor = args.get("cursor")
        raw_include_document = args.get("include_document")
        if cursor is None and raw_include_document is None:
            return query_workspace_filter(
                parent,
                args.get("conditions"),
                user,
                limit=limit,
                sort=sort,
                include_inactive=include_inactive,
            )
        return query_workspace_filter(
            parent,
            args.get("conditions"),
            user,
            limit=limit,
            sort=sort,
            include_inactive=include_inactive,
            cursor=cursor,
            include_document=_bool_arg(raw_include_document, default=True),
        )
    except exceptions.ValidationError as error:
        return {"error": str(error)}


def execute_list_saved_filters(args: Mapping[str, object], user: User) -> Mapping[str, object]:
    """Return saved filters visible to the user, optionally scoped to one parent."""
    args = args or {}
    parent: FilterParent | None = None
    if args.get("id"):
        parent, error = _filter_parent(args, user)
        if error:
            return error
    try:
        return list_saved_filters(user, parent=parent)
    except exceptions.ValidationError as error:
        return {"error": str(error)}


def execute_run_saved_filter(args: Mapping[str, object], user: User) -> Mapping[str, object]:
    """Compile and run an existing saved filter by hash token."""
    args = args or {}
    identifier = args.get("id")
    if not isinstance(identifier, str) or not identifier.strip():
        return {"error": "id is required"}
    saved_filter = resolve_saved_filter(identifier)
    if saved_filter is None:
        return {"error": "Saved filter not found"}
    if not saved_filter.parent or not saved_filter.allowed(Action.VIEW, user=user):
        return {"error": "Access denied"}
    try:
        limit = args.get("limit")
        sort = args.get("sort") or "modified_desc"
        include_inactive = bool(args.get("include_inactive", False))
        cursor = args.get("cursor")
        raw_include_document = args.get("include_document")
        if cursor is None and raw_include_document is None:
            return run_saved_filter(
                saved_filter,
                user,
                limit=limit,
                sort=sort,
                include_inactive=include_inactive,
            )
        return run_saved_filter(
            saved_filter,
            user,
            limit=limit,
            sort=sort,
            include_inactive=include_inactive,
            cursor=cursor,
            include_document=_bool_arg(raw_include_document, default=True),
        )
    except exceptions.ValidationError as error:
        return {"error": str(error)}


def _bool_arg(value: object, *, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes"}:
            return True
        if lowered in {"0", "false", "no"}:
            return False
    return bool(value)


def _filter_parent(args, user):
    args = args or {}
    identifier = args.get("id")
    if not isinstance(identifier, str) or not identifier:
        return None, {"error": "id is required"}
    parent = Entities.fetch_one(identifier, request=Fetch.direct())
    if not parent or parent.kind not in {"project", "category"}:
        return None, {"error": "Project or category not found"}
    if not parent.allowed(Action.VIEW, user=user):
        return None, {"error": "Access denied"}
    return cast("FilterParent", parent), None
