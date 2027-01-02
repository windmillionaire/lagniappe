"""Validated, read-only filter queries for AI workspace tools."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ...definitions import FilterDefinition
    from ...entities.filter import Filter as SavedFilter
    from ...entities.user import User
    from .contract import CompiledFilter, FilterParent

from contextlib import suppress
import hashlib
import json

from lagniappe.core import exceptions
from lagniappe.core.definitions import Action, Fetch, FetchReason
from lagniappe.core.entities import Entities
from lagniappe.core.tools.ai.task_lists import (
    decode_snapshot_cursor,
    encode_snapshot_cursor,
    user_cache_key_id,
)
from lagniappe.core.tools.auth.context import acting_as_user
from lagniappe.core.tools.database import get as database_get

from .cache import FilterCache
from .contract import compile_filter_contract, describe_filter_contract


DEFAULT_LIMIT = 25
MAX_LIMIT = 100
MAX_SERIALIZATION_ERRORS = 5
RECOVERABLE_RESULT_ERRORS = (
    exceptions.UnloadedRelationError,
    exceptions.PropertyError,
    AttributeError,
    KeyError,
    TypeError,
    ValueError,
)
SORTS = frozenset(
    {
        "modified_desc",
        "modified_asc",
        "due_date_asc",
        "due_date_desc",
        "name_asc",
    }
)


def describe_filter_fields(parent: FilterParent, user: User) -> dict[str, object]:
    """Describe filterable fields visible to ``user`` under a project/category."""
    return describe_filter_contract(parent, user)


def compile_filter_definitions(parent: FilterParent, conditions: object, user: User) -> list[FilterDefinition]:
    """Compile AI condition DTOs through the shared filter contract."""
    compiled = compile_filter_contract(
        parent,
        {"version": 1, "conditions": conditions},
        user,
        allow_default_source=True,
    )
    return list(compiled.definitions)


def query_workspace_filter(
    parent: FilterParent,
    conditions: object,
    user: User,
    *,
    limit: object = DEFAULT_LIMIT,
    sort: object = "modified_desc",
    include_inactive: bool = False,
    cursor: object = None,
    include_document: bool = True,
) -> dict[str, object]:
    """Warm a shared parent cache and return permission-filtered AI records."""
    compiled = compile_filter_contract(
        parent,
        {"version": 1, "conditions": conditions},
        user,
        allow_default_source=True,
    )
    return _execute_compiled_filter(
        parent,
        compiled,
        user,
        limit=limit,
        sort=sort,
        include_inactive=include_inactive,
        cursor=cursor,
        include_document=include_document,
    )


def _execute_compiled_filter(
    parent: FilterParent,
    compiled: CompiledFilter,
    user: User,
    *,
    limit: object = DEFAULT_LIMIT,
    sort: object = "modified_desc",
    include_inactive: bool = False,
    cursor: object = None,
    include_document: bool = True,
) -> dict[str, object]:
    """Execute one already-compiled filter contract through the shared cache."""
    cursor_pair: tuple[str, int] | None = None
    if cursor is not None and not (isinstance(cursor, str) and not cursor.strip()):
        if not isinstance(cursor, str) or len(cursor) > 512:
            raise exceptions.ValidationError(
                "Invalid filter cursor. Restart this query without a cursor."
            )
        cursor_pair = decode_snapshot_cursor(cursor.strip())
        if cursor_pair is None:
            raise exceptions.ValidationError(
                "Invalid filter cursor. Restart this query without a cursor."
            )

    cache = FilterCache(parent, user=user)
    cache.update(queue=False)
    results = cache.query(compiled)
    visible = [
        result
        for result in results
        if result.allowed(Action.VIEW, user=user)
        and (include_inactive or getattr(result, "active", True))
    ]
    visible = _sort_results(visible, sort)
    snapshot = hashlib.sha256(
        json.dumps(
            [
                f"hash:{getattr(parent, 'hash', None) or getattr(parent, 'urlsafe_key', '')}",
                user_cache_key_id(user),
                str(sort),
                bool(include_inactive),
                bool(include_document),
                [
                    (
                        getattr(item, "hash", None) or getattr(item, "urlsafe_key", ""),
                        str(getattr(item, "modified", "")),
                    )
                    for item in visible
                ],
            ],
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    start = 0
    if cursor_pair is not None:
        cursor_snapshot, offset = cursor_pair
        if cursor_snapshot != snapshot or offset >= len(visible):
            raise exceptions.ValidationError(
                "Filter cursor is stale because matching results changed. Restart this query without a cursor."
            )
        start = offset
    result_limit = _result_limit(limit)
    selected = visible[start : start + result_limit]
    next_offset = start + len(selected)
    has_more = next_offset < len(visible)
    next_cursor = encode_snapshot_cursor(snapshot, next_offset) if has_more else None
    task_pages = []
    for result in selected:
        if not isinstance(result, Entities.TASK):
            continue
        try:
            page = result.page
        except RECOVERABLE_RESULT_ERRORS:
            continue
        if page:
            task_pages.append(page)
    if task_pages:
        # Task AI output includes direct Task relations such as completed_by and
        # categories derived through the parent Page. The filter UI needs only
        # row projections, but this AI boundary serializes that two-hop graph.
        # Serialization below isolates affected rows and returns a bounded
        # corrective result instead of promoting legacy data to an API 500.
        with suppress(*RECOVERABLE_RESULT_ERRORS):
            Entities.fetch(
                *selected,
                *task_pages,
                request=Fetch.nested(
                    because=FetchReason.AI_FILTER_RESULT_SERIALIZATION
                ),
            )
    schemas: dict[str, list[dict[str, object]]] = {}
    serialized, serialization_errors = _serialize_results(
        selected,
        user,
        schemas=schemas,
        include_document=include_document,
    )
    return {
        "parent": _entity_reference(parent),
        "result_kind": "task" if parent.kind == "project" else "page",
        "matched": len(visible),
        "returned": len(serialized),
        "truncated": has_more,
        "has_more": has_more,
        "next_cursor": next_cursor,
        "results": serialized,
        **({"schemas": schemas} if schemas else {}),
        **(
            {
                "serialization_errors": serialization_errors,
                "incomplete": True,
            }
            if serialization_errors
            else {}
        ),
    }


def _format_condition_item(item: object) -> str:
    if isinstance(item, str):
        return item
    if isinstance(item, Mapping):
        return str(item.get("name") or item.get("label") or item.get("title") or "")
    return str(getattr(item, "name", item) or "")


def _format_condition_display(details: Mapping[str, object]) -> str:
    if isinstance(or_values := details.get("or"), list) and or_values:
        parts = [_format_condition_item(item) for item in or_values]
        return " or ".join(part for part in parts if part)
    if (entity := details.get("entity")) is not None:
        return _format_condition_item(entity)
    status = str(details.get("status") or "")
    if details.get("type") == "boolean":
        return "True" if status == "IS_TRUE" else "False" if status == "IS_FALSE" else ""
    value = details.get("value")
    if value is None:
        return ""
    if isinstance(value, list):
        joiner = " and " if status == "BETWEEN" else ", "
        return joiner.join(_format_condition_item(item) for item in value if item is not None)
    return _format_condition_item(value)


def _describe_saved_filter_conditions(saved_filter: SavedFilter) -> list[dict[str, object]]:
    summaries: list[dict[str, object]] = []
    for condition in saved_filter.conditions:
        try:
            details = condition.details
        except Exception:
            details = {}
        field_obj = details.get("field") or getattr(condition, "field", None)
        field_label = str(
            getattr(field_obj, "filter_label", None)
            or getattr(field_obj, "label", None)
            or getattr(field_obj, "name", None)
            or getattr(field_obj, "filter_key", None)
            or getattr(condition, "label", None)
            or getattr(condition, "id", "")
            or ""
        ).strip()
        raw_comparator = getattr(condition, "comparator", None)
        fallback_comp = (
            raw_comparator.name.lower().replace("_", " ")
            if hasattr(raw_comparator, "name")
            else str(raw_comparator or "")
        )
        if details.get("type") == "boolean":
            comparator_text = "is"
        else:
            comparator_text = str(
                details.get("text")
                or getattr(condition, "comparator_label", None)
                or fallback_comp
            ).strip()
        display_text = (
            _format_condition_display(details)
            if details
            else str(getattr(condition, "display_value", None) or "").strip()
        )
        summaries.append(
            {
                "field": field_label,
                "comparator": comparator_text,
                "display": display_text,
            }
        )
    return summaries


def _saved_filter_fallback_name(conditions: list[dict[str, object]], parent_name: str) -> str:
    parts = []
    for cond in conditions[:3]:
        label = str(cond.get("field") or "").strip()
        comp = str(cond.get("comparator") or "").strip()
        disp = str(cond.get("display") or "").strip()
        piece = " ".join(p for p in (label, comp, disp) if p)
        if piece:
            parts.append(piece)
    if parts:
        return " & ".join(parts)
    return f"Saved filter on {parent_name}" if parent_name else "Saved filter"


def list_saved_filters(
    user: User,
    *,
    parent: FilterParent | None = None,
) -> dict[str, object]:
    """List permission-checked saved filters for one parent or across the workspace."""
    raw = (
        database_get.filters(parent)
        if parent is not None
        else database_get.all_saved_filters()
    )
    loaded = [
        entity
        for entity in Entities.fetch(*raw, request=Fetch.direct())
        if isinstance(entity, Entities.FILTER)
    ]
    items: list[dict[str, object]] = []
    for saved in loaded:
        owner = parent if parent is not None else saved.parent
        if owner is None or owner.kind not in {"project", "category"}:
            continue
        if not owner.allowed(Action.VIEW, user=user):
            continue
        try:
            with acting_as_user(user):
                compiled = saved.compile(user)
                conditions = _describe_saved_filter_conditions(saved)
        except exceptions.ValidationError:
            continue
        explicit_name = (saved.name or "").strip()
        items.append(
            {
                "hash": f"hash:{saved.hash}",
                "name": explicit_name or _saved_filter_fallback_name(conditions, owner.name or ""),
                "named": bool(explicit_name),
                "parent": _entity_reference(owner),
                "result_kind": "task" if owner.kind == "project" else "page",
                "url": saved.url,
                "condition_count": len(compiled.definitions),
                "conditions": conditions,
            }
        )
    items.sort(
        key=lambda row: (
            not row["named"],
            str(row["name"]).casefold(),
            str(row["hash"]),
        )
    )
    result: dict[str, object] = {
        "count": len(items),
        "filters": items,
    }
    if parent is not None:
        result["parent"] = _entity_reference(parent)
    return result


def resolve_saved_filter(identifier: str) -> SavedFilter | None:
    """Resolve a saved filter by ``hash:<token>`` or Datastore urlsafe key."""
    token = str(identifier or "").strip()
    if not token:
        return None
    if token.startswith("hash:"):
        raw = database_get.saved_filter_by_hash(token.removeprefix("hash:"))
        if not raw:
            return None
        loaded = Entities.fetch_one(raw, request=Fetch.direct())
        return loaded if isinstance(loaded, Entities.FILTER) else None
    loaded = Entities.fetch_one(token, request=Fetch.direct())
    return loaded if isinstance(loaded, Entities.FILTER) else None


def run_saved_filter(
    saved_filter: SavedFilter,
    user: User,
    *,
    limit: object = DEFAULT_LIMIT,
    sort: object = "modified_desc",
    include_inactive: bool = False,
    cursor: object = None,
    include_document: bool = True,
) -> dict[str, object]:
    """Compile and execute an existing saved filter with live permission checks."""
    parent = saved_filter.parent
    if parent is None or parent.kind not in {"project", "category"}:
        raise exceptions.ValidationError("Saved filter parent is unavailable.")
    if not parent.allowed(Action.VIEW, user=user):
        raise exceptions.ValidationError("Access denied.")
    with acting_as_user(user):
        compiled = saved_filter.compile(user)
        payload = _execute_compiled_filter(
            parent,
            compiled,
            user,
            limit=limit,
            sort=sort,
            include_inactive=include_inactive,
            cursor=cursor,
            include_document=include_document,
        )
        conditions = _describe_saved_filter_conditions(saved_filter)
    explicit_name = (saved_filter.name or "").strip()
    payload["filter"] = {
        "hash": f"hash:{saved_filter.hash}",
        "name": explicit_name or _saved_filter_fallback_name(conditions, parent.name or ""),
        "named": bool(explicit_name),
        "url": saved_filter.url,
    }
    return payload


def _serialize_results(results, user, schemas=None, *, include_document: bool = True):
    """Serialize rows independently so one legacy record cannot hide all matches."""
    from lagniappe.core.tools.ai.function_definitions.get_entity import (
        hoist_entity_form_schema,
    )

    serialized = []
    errors = []
    omitted_errors = 0
    for result in results:
        try:
            row = (
                result.to_ai(user)
                if include_document
                else result.to_ai(user, include_document=False)
            )
            if schemas is not None:
                row = hoist_entity_form_schema(row, schemas)
            serialized.append(row)
        except RECOVERABLE_RESULT_ERRORS:
            if len(errors) < MAX_SERIALIZATION_ERRORS:
                errors.append(
                    {
                        "code": "unrepresentable_result",
                        "entity": _entity_reference(result),
                        "message": (
                            "This matching record could not be represented for AI "
                            "output. Open and resave it, or inspect it in the app."
                        ),
                    }
                )
            else:
                omitted_errors += 1
    if omitted_errors:
        errors.append(
            {
                "code": "additional_unrepresentable_results",
                "count": omitted_errors,
                "message": "Additional matching records could not be represented.",
            }
        )
    return serialized, errors


def _result_limit(value):
    try:
        limit = int(value)
    except (TypeError, ValueError):
        limit = DEFAULT_LIMIT
    return max(1, min(limit, MAX_LIMIT))


def _sort_results(results, sort):
    if sort not in SORTS:
        raise exceptions.ValidationError(f"Unknown filter result sort: {sort}.")
    if sort == "name_asc":
        return sorted(results, key=lambda result: (result.name or "").casefold())

    field, descending = sort.rsplit("_", 1)
    reverse = descending == "desc"
    if not reverse:
        return sorted(
            results,
            key=lambda result: (
                getattr(result, field, None) is None,
                getattr(result, field, None),
            ),
        )
    return sorted(
        results,
        key=lambda result: (
            getattr(result, field, None) is not None,
            getattr(result, field, None),
        ),
        reverse=True,
    )


def _entity_reference(entity):
    return {
        "kind": entity.kind,
        "hash": f"hash:{entity.hash}",
        "name": entity.name,
    }
