"""Function declaration and handler for loading sample pages from a category."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lagniappe.core.entities.user import User

from google.genai import types

from lagniappe.core.definitions import Action, Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import get as database_get

CATEGORY_PAGES_LIMIT = 5
FIELDS_ONLY_LIMIT = 50
SEARCH_LIMIT = 10
NAMES_LIMIT = 100


GET_CATEGORY_PAGES = types.FunctionDeclaration(
    name="get_category_pages",
    description=(
        "Load pages from a category. Use names_only=true for a bounded name/hash/URL "
        "inventory (up to 100), including when a user's wording may be an alias or "
        "abbreviation. Prefer keyword search for discovery; exact-name matching is "
        "not a prerequisite. Use compact=true for a lightweight "
        "name/hash/description scan before creating a new page. Set "
        "include_document=false to omit document text and image summaries while "
        "keeping form fields, metadata, and hoisted schemas (default 50, max 100). "
        "Use the default full result when you need page examples with form data, "
        "document text, and metadata. When filtered by form_id, returns only pages "
        "of that specific type. Call get_category_forms first to discover available "
        "form types, then pass a form hash token here to get focused examples."
    ),
    parameters=types.Schema.model_validate({
        "type": "object",
        "properties": {
            "id": {
                "type": "string",
                "description": "The category hash token from search results or context.",
            },
            "form_id": {
                "type": "string",
                "description": "The form hash token from search results or context.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": NAMES_LIMIT,
                "description": (
                    f"Maximum number of pages to return (default {CATEGORY_PAGES_LIMIT}, "
                    f"{FIELDS_ONLY_LIMIT} with include_document=false, {NAMES_LIMIT} with names_only=true). "
                    f"Max is {SEARCH_LIMIT}, or {NAMES_LIMIT} with names_only=true or include_document=false; "
                    "follow next_cursor when has_more is true."
                ),
            },
            "cursor": {
                "type": "string",
                "description": (
                    "Opaque next_cursor from a previous get_category_pages result "
                    "for the same category and form filter."
                ),
            },
            "compact": {
                "type": "boolean",
                "description": (
                    "When true, return lightweight page references only: hash, "
                    "name, page_description, form/category refs, URL, and "
                    "permissions. Use get_entities on a likely page hash to load "
                    "submission fields or document text."
                ),
            },
            "names_only": {
                "type": "boolean",
                "description": "Return only name, hash, kind and URL; defaults to 100 results and preserves permission filtering and pagination.",
            },
            "include_document": {
                "type": "boolean",
                "description": "Include Page document text and image summaries. When false, returns fields and metadata only with max limit 100 (default 50). Defaults to true.",
            },
        },
        "required": ["id"],
    }),
)


def execute_get_category_pages(args: Mapping[str, object], user: User) -> Mapping[str, object]:
    identifier = args.get("id")
    form_identifier = args.get("form_id")
    compact = _bool_arg(args.get("compact"))
    names_only = _bool_arg(args.get("names_only"))
    include_document = _bool_arg(args.get("include_document"), default=True)
    fields_only = not names_only and not compact and not include_document
    maximum = NAMES_LIMIT if (names_only or fields_only) else SEARCH_LIMIT
    if not isinstance(identifier, str) or not identifier:
        return {"error": "id is required"}

    category = Entities.fetch_one(identifier, request=Fetch.direct())
    if not category or not isinstance(category, Entities.CATEGORY):
        return {"error": "Category not found"}
    if not category.allowed(Action.RESTRICTED, user=user):
        return {"error": "Access denied"}
    form = None
    if form_identifier:
        if not isinstance(form_identifier, str):
            return {"error": "Form not found"}
        form = Entities.fetch_one(form_identifier, request=Fetch.direct())
        if not form or not isinstance(form, Entities.FORM):
            return {"error": "Form not found"}
        if not form.allowed(Action.VIEW, user=user) or getattr(form, "reserved", False):
            return {"error": "Access denied"}

    default_limit = (
        NAMES_LIMIT
        if names_only
        else FIELDS_ONLY_LIMIT
        if fields_only
        else CATEGORY_PAGES_LIMIT
    )
    raw_limit = args.get("limit", default_limit)
    if isinstance(raw_limit, bool) or not isinstance(raw_limit, int):
        return {
            "error": f"limit must be an integer from 1 to {maximum}",
            "minimum": 1,
            "maximum": maximum,
        }
    requested_limit = raw_limit
    # Preserve older integer callers while making the clamp visible in output.
    effective_limit = min(max(requested_limit, 1), maximum)
    cursor = args.get("cursor")
    if cursor is not None and not isinstance(cursor, str):
        return {"error": "cursor must be a string"}
    cursor = cursor.strip() if cursor else None
    restrictions = user.properties.restrictions.unrestricted_pages(category)
    category_key = category.key
    assert category_key is not None
    db = database_get.pages(
        category_key,
        form=form,
        start_cursor=cursor,
        limit=effective_limit,
        hashes=restrictions,
    )

    pages = [
        page
        for page in Entities.fetch(*db.results, request=Fetch.direct())
        if page.allowed(Action.VIEW, user=user)
    ]
    next_cursor = getattr(db, "next_cursor", None)

    from .get_entity import hoist_entity_form_schema

    schemas: dict[str, list[dict[str, object]]] = {}
    projected_pages = [
        {
            "name": p.name,
            "hash": f"hash:{p.hash}",
            "kind": p.entity_kind,
            "url": p._ai_url(),
        }
        if names_only
        else _compact_page_reference(p, user)
        if compact
        else hoist_entity_form_schema(
            p.to_ai(user) if include_document else p.to_ai(user, include_document=False),
            schemas,
        )
        for p in pages
    ]

    return {
        "category": category.name,
        "requested_limit": requested_limit,
        "effective_limit": effective_limit,
        "returned_count": len(pages),
        "has_more": bool(next_cursor),
        "next_cursor": next_cursor,
        # Retained for older callers; returned_count is the unambiguous name.
        "page_count": len(pages),
        "pages": projected_pages,
        **({"schemas": schemas} if schemas else {}),
    }


def _bool_arg(value, *, default: bool = False):
    if value is None:
        return default
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes"}:
            return True
        if lowered in {"0", "false", "no"}:
            return False
    return bool(value)


def _compact_page_reference(page, user):
    ai_url = getattr(page, "_ai_url", None)
    data = {
        "kind": page.entity_kind,
        "hash": f"hash:{page.hash}" if getattr(page, "hash", None) else None,
        "name": page.name,
        "page_description": page.description,
        "form": _compact_entity_reference(getattr(page, "form", None), user),
        "page_categories": [
            ref
            for ref in (
                _compact_entity_reference(category, user)
                for category in getattr(page, "categories", []) or []
            )
            if ref
        ],
        "url": ai_url() if callable(ai_url) else None,
        "permissions": {
            "can_view": page.allowed(Action.VIEW, user=user),
            "can_edit": page.allowed(Action.EDIT, user=user),
            "can_create": page.allowed(Action.CREATE, user=user),
        },
    }
    return {key: value for key, value in data.items() if value not in (None, [], {})}


def _compact_entity_reference(entity, user):
    if not entity or not entity.allowed(Action.VIEW, user):
        return None
    data = {
        "kind": getattr(entity, "entity_kind", None),
        "hash": f"hash:{entity.hash}" if getattr(entity, "hash", None) else None,
        "name": getattr(entity, "name", None),
    }
    return {key: value for key, value in data.items() if value is not None}
