"""Provider-neutral result contracts for shared AI read tools."""


ENTITY = {"type": "object", "additionalProperties": True}
ENTITY_LIST = {"type": "array", "items": ENTITY}
SCHEMAS_MAP = {
    "type": "object",
    "description": "Deduplicated attached Form schemas keyed by form hash reference.",
    "additionalProperties": True,
}
REFERENCE = {
    "type": "object",
    "required": ["hash", "name"],
    "properties": {
        "hash": {"type": "string"},
        "name": {"type": "string"},
        "kind": {"type": "string"},
    },
    "additionalProperties": True,
}


def _object(*required, properties=None):
    return {
        "type": "object",
        "required": list(required),
        "properties": properties or {},
        "additionalProperties": True,
    }


# These describe the successful direct shared-handler result. REST wraps those values
# as {"result": <value>}; provider-native function calls receive <value>.
TASK_LIST_METADATA = _object(
    "scope",
    "limit",
    "total_count",
    "active_count",
    "completed_count",
    "returned_count",
    "has_more",
    "next_cursor",
    "incomplete",
    properties={
        "scope": {"type": "string", "enum": ["active", "active_and_completed"]},
        "limit": {"type": "integer"},
        "total_count": {
            "type": "integer",
            "description": "Visible tasks in this entire list scope, before pagination.",
        },
        "active_count": {"type": "integer"},
        "completed_count": {"type": "integer"},
        "returned_count": {
            "type": "integer",
            "description": "Successfully serialized tasks in this response.",
        },
        "has_more": {"type": "boolean"},
        "next_cursor": {"type": ["string", "null"]},
        "incomplete": {
            "type": "boolean",
            "description": "Some tasks in this response could not be serialized; inspect serialization_errors even when has_more is false.",
        },
        "serialization_errors": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["hash", "message"],
                "properties": {
                    "hash": {"type": "string"},
                    "message": {"type": "string"},
                },
            },
        },
    },
)

OUTPUT_SCHEMAS = {
    "get_help": _object("topics", properties={
        "topics": {"type": "array", "maxItems": 3, "items": _object(
            "id", "title", "url", "markdown", "summary", "related",
            properties={
                "id": {"type": "string"}, "title": {"type": "string"},
                "url": {"type": "string"}, "markdown": {"type": "string"},
                "summary": {"type": "string"},
                "related": {"type": "array", "items": {"type": "string"}},
                "context": {
                    "type": "object",
                    "properties": {
                        "email_address": {"type": "string"},
                        "skill_url": {"type": "string"},
                        "connector_skill_url": {"type": "string"},
                        "mcp_url": {"type": "string"},
                        "connection_name": {"type": "string"},
                    },
                    "additionalProperties": False,
                },
            },
        )},
        "catalog": {
            "type": "array",
            "items": _object(
                "id",
                "title",
                "category",
                "url",
                "summary",
                properties={
                    "id": {"type": "string"},
                    "title": {"type": "string"},
                    "category": {"type": "string"},
                    "url": {"type": "string"},
                    "summary": {"type": "string"},
                },
            ),
        },
    }),
    "preview_form_schema_update": _object(properties={"instances": ENTITY_LIST, "baseline": {"type": "string"}, "scope_fingerprint": {"type": "string"}, "has_more": {"type": "boolean"}, "next_cursor": {"type": ["string", "null"]}}),
    "search_entities": ENTITY_LIST,
    "get_entity": ENTITY,
    "get_entities": _object("results", properties={"results": {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {"entity": ENTITY, "error": {"type": "string"}},
            "oneOf": [{"required": ["entity"]}, {"required": ["error"]}],
            "additionalProperties": False,
        },
    }, "schemas": SCHEMAS_MAP}),
    "get_file": _object(
        properties={
            "content": {"type": "string"},
            "original_file": _object(
                "supported",
                "attached",
                properties={
                    "supported": {"type": "boolean"},
                    "attached": {"type": "boolean"},
                    "download_url": {"type": "string"},
                    "expires_in": {"type": "integer"},
                    "reason": {"type": "string"},
                },
            ),
        },
    ),
    "get_document_images": _object(
        "entity",
        "total_count",
        "returned_count",
        "truncated",
        "images",
        properties={
            "entity": REFERENCE,
            "total_count": {"type": "integer"},
            "returned_count": {"type": "integer"},
            "truncated": {"type": "boolean"},
            "omitted_images": {"type": "array", "items": {"type": "string"}},
            "images": {
                "type": "array",
                "items": _object(
                    "ref",
                    "attached",
                    properties={
                        "ref": {"type": "string"},
                        "role": {"type": "string", "enum": ["page_image", "document_image"]},
                        "alt": {"type": "string"},
                        "caption": {"type": "string"},
                        "mimetype": {"type": "string"},
                        "preview_mimetype": {"type": "string"},
                        "width": {"type": "integer"},
                        "height": {"type": "integer"},
                        "size": {"type": "integer"},
                        "attached": {"type": "boolean"},
                        "preview_url": {"type": "string"},
                        "reason": {"type": "string"},
                        "error": {"type": "string"},
                    },
                ),
            },
        },
    ),
    "get_category_pages": _object(
        "category",
        "requested_limit",
        "effective_limit",
        "returned_count",
        "has_more",
        "pages",
        properties={
            "category": {"type": "string"},
            "requested_limit": {"type": "integer"},
            "effective_limit": {"type": "integer"},
            "returned_count": {"type": "integer"},
            "has_more": {"type": "boolean"},
            "next_cursor": {"type": ["string", "null"]},
            "pages": ENTITY_LIST,
            "schemas": SCHEMAS_MAP,
        },
    ),
    "get_category_forms": _object(
        "category",
        "form_count",
        "forms",
        properties={
            "category": {"type": "string"},
            "form_count": {"type": "integer"},
            "forms": ENTITY_LIST,
        },
    ),
    "get_page_details": _object(
        "page",
        properties={
            "page": ENTITY,
            "category": ENTITY,
            "tasks": ENTITY_LIST,
            "files": ENTITY_LIST,
            "notes": ENTITY_LIST,
            "task_list": TASK_LIST_METADATA,
            "schemas": SCHEMAS_MAP,
        },
    ),
    "get_page_file_list": _object(
        "page",
        "files",
        properties={"page": REFERENCE, "files": ENTITY_LIST},
    ),
    "get_page_tasks": _object(
        "page",
        "tasks",
        "completed_tasks",
        properties={
            "page": REFERENCE,
            "tasks": ENTITY_LIST,
            "completed_tasks": ENTITY_LIST,
            "task_list": TASK_LIST_METADATA,
            "schemas": SCHEMAS_MAP,
        },
    ),
    "get_task_history": _object(
        "task",
        "count",
        "limit",
        "truncated",
        "history",
        properties={
            "task": ENTITY,
            "count": {"type": "integer"},
            "limit": {"type": "integer"},
            "truncated": {"type": "boolean"},
            "history": ENTITY_LIST,
            "original_completion": {
                "type": ["object", "null"],
                "required": ["generation", "schema", "schema_available", "values"],
                "properties": {
                    "generation": {"type": "integer"},
                    "schema": {"type": "array", "items": {"type": "object"}},
                    "schema_available": {"type": "boolean"},
                    "values": {"type": ["object", "null"]},
                    "error": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
    ),
    "get_category_details": ENTITY,
    "get_guidelines": _object(
        "task",
        "description",
        "guidelines",
        "content_bytes",
        "section_count",
        properties={
            "task": {"type": "string"},
            "tasks": {"type": "array", "items": {"type": "string"}},
            "description": {"type": "string"},
            "guidelines": {"type": "string"},
            "content_bytes": {"type": "integer"},
            "section_count": {"type": "integer"},
            "filters": {"type": "object"},
            "action_schema": {"type": "object"},
        },
    ),
    "get_schema": _object(
        "entity",
        "form",
        "schema",
        "field_count",
        properties={
            "entity": REFERENCE,
            "form": {"oneOf": [REFERENCE, {"type": "null"}]},
            "form_type": {"type": "string"},
            "schema": {"type": "array", "items": {"type": "object"}},
            "field_count": {"type": "integer"},
            "values": {"type": ["object", "null"]},
        },
    ),
    "get_form_instances": _object(
        "form",
        "form_type",
        "field_count",
        "instances",
        "total",
        "returned",
        "truncated",
        properties={
            "form": REFERENCE,
            "form_type": {"type": "string"},
            "field_count": {"type": "integer"},
            "instances": ENTITY_LIST,
            "total": {"type": "integer"},
            "returned": {"type": "integer"},
            "truncated": {"type": "boolean"},
        },
    ),
    "list_workspace_resources": _object(
        "personal_page",
        "categories",
        "projects",
        "standalone_forms",
        properties={
            "personal_page": REFERENCE,
            "categories": ENTITY_LIST,
            "projects": ENTITY_LIST,
            "standalone_forms": ENTITY_LIST,
        },
    ),
    "get_filter_schema": _object(
        properties={
            "parent": REFERENCE,
            "fields": {"type": "array", "items": {"type": "object"}},
        },
    ),
    "query_workspace_filter": _object(
        "parent",
        "result_kind",
        "matched",
        "returned",
        "truncated",
        "has_more",
        "results",
        properties={
            "parent": REFERENCE,
            "result_kind": {"type": "string", "enum": ["page", "task"]},
            "matched": {"type": "integer"},
            "returned": {"type": "integer"},
            "truncated": {"type": "boolean"},
            "has_more": {"type": "boolean"},
            "next_cursor": {"type": ["string", "null"]},
            "results": ENTITY_LIST,
            "schemas": SCHEMAS_MAP,
            "incomplete": {"type": "boolean"},
            "serialization_errors": {
                "type": "array",
                "items": {"type": "object"},
            },
        },
    ),
    "list_saved_filters": _object(
        "count",
        "filters",
        properties={
            "parent": REFERENCE,
            "count": {"type": "integer"},
            "filters": ENTITY_LIST,
        },
    ),
    "run_saved_filter": _object(
        "filter",
        "parent",
        "result_kind",
        "matched",
        "returned",
        "truncated",
        "has_more",
        "results",
        properties={
            "filter": REFERENCE,
            "parent": REFERENCE,
            "result_kind": {"type": "string", "enum": ["page", "task"]},
            "matched": {"type": "integer"},
            "returned": {"type": "integer"},
            "truncated": {"type": "boolean"},
            "has_more": {"type": "boolean"},
            "next_cursor": {"type": ["string", "null"]},
            "results": ENTITY_LIST,
            "schemas": SCHEMAS_MAP,
            "incomplete": {"type": "boolean"},
            "serialization_errors": {
                "type": "array",
                "items": {"type": "object"},
            },
        },
    ),
    "get_notes": _object(
        "scope",
        "total_count",
        "returned_count",
        "truncated",
        "notes",
        properties={
            "scope": {"type": "string", "enum": ["home", "page", "all"]},
            "page": REFERENCE,
            "total_count": {"type": "integer"},
            "returned_count": {"type": "integer"},
            "truncated": {"type": "boolean"},
            "notes": ENTITY_LIST,
        },
    ),
    "get_my_tasks": _object(
        "scope",
        "today",
        "total_count",
        "returned_count",
        "has_more",
        "next_cursor",
        "truncated",
        "tasks",
        properties={
            "scope": {"type": "string"},
            "today": {"type": "string"},
            "timezone": {"type": "string"},
            "assigned_only": {"type": "boolean"},
            "total_count": {"type": "integer"},
            "returned_count": {"type": "integer"},
            "overdue_count": {"type": "integer"},
            "has_more": {"type": "boolean"},
            "next_cursor": {"type": ["string", "null"]},
            "truncated": {"type": "boolean"},
            "tasks": ENTITY_LIST,
        },
    ),
}


RESULT_PATHS = {
    "get_help": {"primary_collection": "$.topics", "pagination": None},
    "preview_form_schema_update": {"primary_collection": "$.instances", "pagination": {"has_more": "$.has_more", "next_cursor": "$.next_cursor", "returned": "$.returned", "total": "$.affected"}},
    "search_entities": {"primary_collection": "$", "pagination": None},
    "get_entity": {"primary_entity": "$", "pagination": None},
    "get_entities": {"primary_collection": "$.results", "pagination": None},
    "get_file": {"primary_entity": "$", "pagination": None},
    "get_document_images": {"primary_collection": "$.images", "pagination": None},
    "get_category_pages": {
        "primary_collection": "$.pages",
        "pagination": {
            "has_more": "$.has_more",
            "next_cursor": "$.next_cursor",
            "returned": "$.returned_count",
        },
    },
    "get_category_forms": {"primary_collection": "$.forms", "pagination": None},
    "get_page_details": {
        "primary_entity": "$.page",
        "pagination": {
            "has_more": "$.task_list.has_more",
            "next_cursor": "$.task_list.next_cursor",
            "returned": "$.task_list.returned_count",
            "total": "$.task_list.total_count",
        },
    },
    "get_page_file_list": {"primary_collection": "$.files", "pagination": None},
    "get_page_tasks": {
        "primary_collections": ["$.tasks", "$.completed_tasks"],
        "pagination": {
            "has_more": "$.task_list.has_more",
            "next_cursor": "$.task_list.next_cursor",
            "returned": "$.task_list.returned_count",
            "total": "$.task_list.total_count",
        },
    },
    "get_task_history": {
        "primary_collection": "$.history",
        "pagination": {"truncated": "$.truncated", "returned": "$.limit"},
    },
    "get_category_details": {"primary_entity": "$", "pagination": None},
    "get_guidelines": {"primary_text": "$.guidelines", "pagination": None},
    "get_schema": {"primary_collection": "$.schema", "pagination": None},
    "get_form_instances": {
        "primary_collection": "$.instances",
        "pagination": {
            "truncated": "$.truncated",
            "returned": "$.returned",
            "total": "$.total",
        },
    },
    "list_workspace_resources": {
        "primary_collections": ["$.categories", "$.projects", "$.standalone_forms"],
        "pagination": None,
    },
    "get_filter_schema": {"primary_collection": "$.fields", "pagination": None},
    "query_workspace_filter": {
        "primary_collection": "$.results",
        "pagination": {
            "has_more": "$.has_more",
            "next_cursor": "$.next_cursor",
            "truncated": "$.truncated",
            "returned": "$.returned",
            "total": "$.matched",
        },
    },
    "list_saved_filters": {
        "primary_collection": "$.filters",
        "pagination": None,
    },
    "run_saved_filter": {
        "primary_collection": "$.results",
        "pagination": {
            "has_more": "$.has_more",
            "next_cursor": "$.next_cursor",
            "truncated": "$.truncated",
            "returned": "$.returned",
            "total": "$.matched",
        },
    },
    "get_notes": {
        "primary_collection": "$.notes",
        "pagination": {
            "truncated": "$.truncated",
            "returned": "$.returned_count",
            "total": "$.total_count",
        },
    },
    "get_my_tasks": {
        "primary_collection": "$.tasks",
        "pagination": {
            "has_more": "$.has_more",
            "next_cursor": "$.next_cursor",
            "truncated": "$.truncated",
            "returned": "$.returned_count",
            "total": "$.total_count",
        },
    },
}
