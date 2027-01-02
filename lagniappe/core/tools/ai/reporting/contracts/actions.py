"""AI report action vocabulary and data contracts."""

from typing import Required, TypedDict


type ActionData = dict[str, object]


class ActionReferences(TypedDict, total=False):
    data: ActionData


class ReportAction(ActionReferences, total=False):
    """Validated action and server-owned annotations accumulated during review."""

    type: Required[str]
    id: str
    display_label: str
    reason: str
    depends_on: list[str]
    skip: bool
    _entity_update: dict[str, object]
    _schema_change: dict[str, object]
    _page_image: dict[str, object]
    _artifact_update: dict[str, object]


class ReportProposal(TypedDict, total=False):
    actions: Required[list[ReportAction]]
    issues: list[str]
    summary: str
    confidence: float
    answer_html: str
    answer_markdown: str
    nothing_to_report: bool


READ_ONLY_CONTEXT_TOOLS = (
    "get_help",
    "list_workspace_resources",
    "get_guidelines",
    "search_entities",
    "get_entities",
    "get_schema",
    "get_file",
    "get_document_images",
    "get_category_forms",
    "get_category_pages",
    "get_page_details",
    "get_page_file_list",
    "get_page_tasks",
    "get_notes",
    "get_form_instances",
    "preview_form_schema_update",
    "get_category_details",
    "list_saved_filters",
    "run_saved_filter",
)

UPDATE_TARGETS = {
    "update_task": "task",
    "update_model_task": "model",
    "update_project": "project",
    "update_category": "category",
    "update_page": "page",
    "update_file": "file",
}

DELETE_TARGETS = {
    "delete_page": "page",
    "delete_task": "task",
    "delete_category": "category",
    "delete_project": "project",
    "delete_model_task": "model",
    "delete_file": "file",
}

ENTITY_UPDATE_RELATION_FIELDS = {
    "page": "page",
    "project": "project",
    "model": "model",
    "form": "form",
    "assigned_to": "page",
    "categories": "category",
    "model_tasks": "model",
}

DOCUMENT_ACTION_TYPES = frozenset(
    {
        "create_page",
        "append_page_document",
        "replace_page_document",
        "create_project",
        "append_project_document",
        "replace_project_document",
    }
)

REPORT_ACTION_DATA_CONTRACTS = {
    **{name: {"fields": ("entity", "changes"), "required": ("entity", "changes")}
       for name in UPDATE_TARGETS},
    **{name: {"fields": ("entity", "entity_name"), "required": ("entity",)}
       for name in DELETE_TARGETS},
    "create_form": {
        "fields": ("name", "form_type", "schema"),
        "required": ("name", "form_type", "schema"),
    },
    "create_category": {
        "fields": (
            "name",
            "description",
            "form",
            "form_action",
            "form_name",
        ),
        "required": ("name",),
    },
    "create_project": {
        "fields": ("name", "description", "document_markdown"),
        "required": ("name",),
    },
    "create_model_task": {
        "fields": (
            "name",
            "project",
            "project_action",
            "project_name",
            "form",
            "form_action",
            "form_name",
        ),
        "required": ("name",),
        "required_groups": (("project", "project_action"),),
    },
    "create_page": {
        "fields": (
            "name",
            "description",
            "category",
            "category_action",
            "category_name",
            "form",
            "form_action",
            "form_name",
            "document_markdown",
            "submission",
            "submission_empty_reason",
        ),
        "required": ("name",),
    },
    "replace_page_document": {
        "fields": ("page", "page_action", "page_name", "document_markdown"),
        "required": ("document_markdown",),
        "required_groups": (("page", "page_action"),),
    },
    "append_page_document": {
        "fields": ("page", "page_action", "page_name", "document_markdown"),
        "required": ("document_markdown",),
        "required_groups": (("page", "page_action"),),
    },
    "replace_project_document": {
        "fields": ("project", "project_action", "project_name", "document_markdown"),
        "required": ("document_markdown",),
        "required_groups": (("project", "project_action"),),
    },
    "append_project_document": {
        "fields": ("project", "project_action", "project_name", "document_markdown"),
        "required": ("document_markdown",),
        "required_groups": (("project", "project_action"),),
    },
    "create_task": {
        "fields": (
            "name",
            "description",
            "page",
            "page_action",
            "page_name",
            "task",
            "task_action",
            "task_name",
            "project",
            "project_action",
            "project_name",
            "model",
            "model_action",
            "model_name",
            "form",
            "form_action",
            "form_name",
            "assigned_to",
            "due_date",
            "schedule",
            "completed",
            "completed_on",
            "submission",
            "submission_empty_reason",
        ),
        "required": ("name",),
        "required_groups": (("page", "page_action"),),
    },
    "move_task": {
        "fields": (
            "task",
            "task_action",
            "task_name",
            "to_page",
            "to_page_action",
            "page_name",
        ),
        "required_groups": (
            ("task", "task_action"),
            ("to_page", "to_page_action"),
        ),
    },
    "move_file": {
        "fields": (
            "file",
            "display_name",
            "from_page",
            "from_page_action",
            "from_task",
            "from_task_action",
            "to_page",
            "to_page_action",
            "to_task",
            "to_task_action",
        ),
        "required": ("file",),
        "required_groups": (
            ("from_page", "from_page_action", "from_task", "from_task_action"),
            ("to_page", "to_page_action", "to_task", "to_task_action"),
        ),
    },
    "update_form_schema": {
        "fields": ("form", "form_action", "form_name", "operations", "baseline", "scope_fingerprint", "conversions"),
        "required": ("operations",),
        "required_groups": (("form", "form_action"),),
    },
    "complete_task": {
        "fields": ("task", "task_name"),
        "required": ("task",),
    },
    "reopen_task": {
        "fields": ("task", "task_name"),
        "required": ("task",),
    },
    "attach_file": {
        "fields": ("entity", "entity_action", "entity_name", "file", "display_name"),
        "required": ("file",),
        "required_groups": (("entity", "entity_action"),),
    },
    "create_artifact": {
        "fields": ("name", "page", "page_action", "artifact_html"),
        "required": ("name", "artifact_html"),
        "required_groups": (("page", "page_action"),),
    },
    "update_artifact": {
        "fields": ("file", "name", "artifact_html", "edits"),
        "required": ("file",),
        "required_groups": (("artifact_html", "edits"),),
    },
    "set_page_image": {
        "fields": ("page", "page_action", "page_name", "file", "display_name"),
        "required": ("file",),
        "required_groups": (("page", "page_action"),),
    },
    "remove_page_image": {
        "fields": ("page", "page_name"),
        "required": ("page",),
    },
    "create_note": {
        "fields": ("body", "page", "page_action", "page_name", "visibility"),
        "required": ("body",),
    },
    "update_note": {
        "fields": ("note", "body", "visibility"),
        "required": ("note",),
    },
    "delete_note": {
        "fields": ("note",),
        "required": ("note",),
    },
    "suggest_page_deletion": {
        "fields": ("page", "page_action", "page_name"),
        "required_groups": (("page", "page_action"),),
    },
    "skip": {
        "fields": ("note",),
        "required": ("note",),
    },
    "needs_review": {
        "fields": ("note", "questions"),
        "required": ("note", "questions"),
    },
    "summarize_file": {
        "fields": ("file", "summary", "retrieval_terms", "search"),
        "required": ("file", "summary"),
    },
}

# The ordered contract registry is the source of truth for action vocabulary.
# Planners that receive originals explicitly add the reviewed summary action.
ALLOWED_ACTIONS = frozenset(REPORT_ACTION_DATA_CONTRACTS)
ACTION_ORDER = tuple(
    action_type
    for action_type in REPORT_ACTION_DATA_CONTRACTS
    if action_type != "summarize_file"
)
