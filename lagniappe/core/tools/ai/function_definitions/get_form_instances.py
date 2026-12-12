"""Function declaration and handler for loading pages/tasks that use a form."""

from collections import OrderedDict
from collections.abc import Iterator, Mapping
from heapq import nsmallest
from itertools import batched
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from google.cloud.datastore import Key
    from lagniappe.core.entities.form import Form
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.task import Task
    from lagniappe.core.entities.user import User

from google.genai import types

from lagniappe.core.definitions import Action, Fetch, FetchReason
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import get as database_get
from ..references import hash_reference


DEFAULT_LIMIT = 25
MAX_LIMIT = 100
_BATCH_SIZE = 256
ALLOWED_KINDS = ("page", "task")
TASK_STATUS_ALIASES = {
    "all": None,
    "any": None,
    "completed": True,
    "complete": True,
    "done": True,
    "incomplete": False,
    "open": False,
    "active": False,
    "pending": False,
}


GET_FORM_INSTANCES = types.FunctionDeclaration(
    name="get_form_instances",
    description=(
        "Load pages and/or tasks that use a specific form. Returns exact page/task "
        "hash tokens, edit permissions, task completion state, URLs, and compact "
        "current submission data keyed by schema field id. Use this before "
        "proposing reviewed batch submission updates for a form."
    ),
    parameters=types.Schema.model_validate({
        "type": "object",
        "properties": {
            "id": {
                "type": "string",
                "description": "The form hash token from prompt context or tool results.",
            },
            "kinds": {
                "type": "array",
                "items": {"type": "string", "enum": list(ALLOWED_KINDS)},
                "description": "Optional instance kinds to return: page, task, or both.",
            },
            "task_status": {
                "type": "string",
                "enum": sorted(TASK_STATUS_ALIASES),
                "description": (
                    "Optional task completion filter. Use completed for completed "
                    "tasks, incomplete/open for active tasks, or all for both."
                ),
            },
            "limit": {
                "type": "integer",
                "description": (
                    f"Maximum result count. Defaults to {DEFAULT_LIMIT}; capped at "
                    f"{MAX_LIMIT}."
                ),
            },
        },
        "required": ["id"],
    }),
)


def execute_get_form_instances(args: Mapping[str, object], user: User) -> Mapping[str, object]:
    """Return viewable page/task instances attached to a form."""
    identifier = args.get("id")
    if not isinstance(identifier, str) or not identifier:
        return {"error": "id is required"}

    form = Entities.fetch_one(identifier, request=Fetch.direct())
    if not form or not isinstance(form, Entities.FORM):
        return {"error": "Form not found"}
    if (
        not form.allowed(Action.VIEW, user=user)
        or getattr(form, "reserved", False)
    ):
        return {"error": "Access denied"}

    kinds, invalid_kinds = _instance_kinds(args.get("kinds"))
    if invalid_kinds:
        return {
            "error": "Unknown instance kind filter.",
            "invalid_kinds": invalid_kinds,
            "allowed_kinds": list(ALLOWED_KINDS),
        }

    task_completed, invalid_status = _task_status(args.get("task_status"))
    if invalid_status:
        return {
            "error": "Unknown task_status filter.",
            "invalid_task_status": invalid_status,
            "allowed_task_status": sorted(TASK_STATUS_ALIASES),
        }

    limit = _limit(args.get("limit"))
    total = 0

    def visible() -> Iterator[Page | Task]:
        nonlocal total
        for instance in _candidates(form, kinds, task_completed):
            if instance.allowed(Action.VIEW, user=user):
                total += 1
                yield instance

    # Consume every match for the exact total. nsmallest keeps query order on ties.
    selected = nsmallest(limit, visible(), key=lambda e: (e.kind, (e.name or "").lower()))
    returned = Entities.fetch(
        *selected, request=Fetch.nested(because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION),
    )
    # Hydration can reconcile different copies of a parent seen across batches.
    if any(not entity.allowed(Action.VIEW, user=user) for entity in returned):
        return {"error": "Access denied"}

    return {
        "form": _entity_result(form),
        "form_type": form.form_type,
        "field_count": len(form.schema or []),
        "instances": [_instance_result(entity, user) for entity in returned],
        "total": total,
        "returned": len(returned),
        "truncated": total > len(returned),
    }


def _instance_kinds(value):
    if value is None:
        return set(ALLOWED_KINDS), []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        value = [value]

    kinds = set()
    invalid = []
    for kind in value:
        if not isinstance(kind, str):
            invalid.append(str(kind))
            continue
        normalized = kind.strip().lower()
        if normalized in ALLOWED_KINDS:
            kinds.add(normalized)
        else:
            invalid.append(kind)
    return kinds or set(ALLOWED_KINDS), invalid


def _task_status(value):
    if value is None:
        return None, None
    if not isinstance(value, str):
        return None, str(value)
    normalized = value.strip().lower()
    if normalized not in TASK_STATUS_ALIASES:
        return None, value
    return TASK_STATUS_ALIASES[normalized], None


def _limit(value):
    try:
        limit = int(value)
    except (TypeError, ValueError):
        limit = DEFAULT_LIMIT
    return max(1, min(limit, MAX_LIMIT))


def _candidates(form: Form, kinds: set[str], task_completed: bool | None) -> Iterator[Page | Task]:
    """Supply the relationships that Page and Task view permissions depend on."""
    form_key = form.key
    assert form_key is not None
    forms = {form_key: form}
    parents: OrderedDict[Key, Page | None] = OrderedDict()
    rows = database_get.iter_form_instance_users(form_key)
    for batch in batched(rows, _BATCH_SIZE, strict=False):
        roots = Entities.fetch(*(r for r in batch if r.get("type") in kinds), request=Fetch.root())
        candidates = [
            root for root in roots
            if isinstance(root, Entities.PAGE) or (
                isinstance(root, Entities.TASK)
                and (task_completed is None or root.completed is task_completed)
                and root.properties.page.key is not None
            )
        ]
        pages = _permission_pages(candidates, parents)
        for entity in candidates:
            entity.properties.form.attach(forms)
            if isinstance(entity, Entities.TASK):
                entity.properties.page.attach(pages)
            yield entity


def _permission_pages(
    candidates: list[Page | Task], cache: OrderedDict[Key, Page | None],
) -> dict[Key, Page]:
    """Reuse parent pages and confirmed misses within this lookup only."""
    missing: dict[Key, None] = {}
    legacy = []
    for entity in candidates:
        if isinstance(entity, Entities.TASK):
            key = entity.properties.page.key
            if key is None:
                continue
            if key in cache:
                cache.move_to_end(key)
            else:
                missing[key] = None
        elif not entity.db.get("requires"):
            # Older Pages compute their requirements from categories and user.
            legacy.append(entity)

    if missing or legacy:
        # Direct loads include parent Forms, needed for inherited restrictions.
        loaded = Entities.fetch(*legacy, *missing, request=Fetch.direct())
        found = {p.key: p for p in loaded if isinstance(p, Entities.PAGE)}
        for key in missing:
            cache[key] = found.get(key)
        while len(cache) > _BATCH_SIZE:
            cache.popitem(last=False)

    return {key: page for key, page in cache.items() if page is not None}


def _entity_result(entity):
    return {
        "hash": hash_reference(entity),
        "kind": entity.kind,
        "name": entity.name,
    }


def _instance_result(entity, user):
    result = {
        **_entity_result(entity),
        "url": entity.url,
        "can_edit": entity.allowed(Action.EDIT, user=user),
        "submission": entity.properties.submission.form_value,
    }
    if isinstance(entity, Entities.TASK):
        result["completed"] = bool(entity.completed)
        if entity.completed_on:
            result["completed_on"] = entity.completed_on.isoformat()
        if entity.page:
            result["page"] = _entity_result(entity.page)
    elif isinstance(entity, Entities.PAGE) and entity.model:
        result["category"] = _entity_result(entity.model)
    return result
