"""Structured-output schemas for AI report proposals."""

from collections.abc import Iterable
from typing import NotRequired, TypedDict, cast

from lagniappe.core.tools.files.artifacts import MAX_ARTIFACT_EDITS
from lagniappe.core.tools.files.constants import MAX_ARTIFACT_BYTES, MAX_ARTIFACT_NAME_LENGTH

from ...autofill import submission_response_schema
from ..schedules import task_schedule_response_schema
from .actions import ACTION_ORDER, DELETE_TARGETS, REPORT_ACTION_DATA_CONTRACTS, UPDATE_TARGETS


# Both transports return an object with property schemas. The external transport
# also publishes named action definitions referenced by its discriminators.
ProposalSchema = TypedDict(
    "ProposalSchema",
    {
        "type": str,
        "properties": dict[str, dict[str, object]],
        "required": list[str],
        "additionalProperties": bool,
        "propertyOrdering": NotRequired[list[str]],
        "$defs": NotRequired[dict[str, object]],
    },
)


def _report_schema_option_response_schema():
    return {
        "type": "object",
        "properties": {
            "value": {"type": "string"},
            "label": {"type": "string"},
        },
        "required": ["value", "label"],
        "propertyOrdering": ["value", "label"],
        "additionalProperties": False,
    }


def _report_schema_field_response_schema():
    """Return an explicit provider schema for executable form fields."""
    column_properties = {
        "id": {"type": "string"},
        "type": {"type": "string"},
        "title": {"type": "string"},
        "input": {"type": "string"},
        "placeholder": {"type": "string"},
        "required": {"type": "boolean"},
        "location": {"type": "string"},
    }
    column_schema = {
        "type": "object",
        "properties": column_properties,
        "required": ["id", "type", "title"],
        "propertyOrdering": list(column_properties),
        "additionalProperties": False,
    }
    field_properties = {
        "id": {"type": "string"},
        "type": {"type": "string"},
        "title": {"type": "string"},
        "label": {"type": "string"},
        "input": {"type": "string"},
        "placeholder": {"type": "string"},
        "required": {"type": "boolean"},
        "multiple": {"type": "boolean"},
        "location": {"type": "string"},
        "options": {"type": "array", "items": _report_schema_option_response_schema()},
        "columns": {"type": "array", "items": column_schema},
        "content_markdown": {"type": "string"},
        "address": {"type": "string"},
        "icon": {"type": "string"},
        "kind": {"type": "string"},
    }
    return {
        "type": "object",
        "properties": field_properties,
        "required": ["id", "type", "title"],
        "propertyOrdering": list(field_properties),
        "additionalProperties": False,
    }


def _report_schema_operation_response_schema():
    """Return typed provider variants for exact-ID schema operations."""
    patch = {
        key: {**value, **({"nullable": True} if key not in {"type", "title"} else {})}
        for key, value in _report_schema_field_response_schema()["properties"].items()
        if key not in {"id", "content_markdown"}
    }
    patch.update(
        visibility={"type": "array", "items": {"type": "object"}, "nullable": True},
        status={"type": "array", "items": {"type": "object"}, "nullable": True},
        layout={"type": "string", "nullable": True},
        checked={"type": "boolean", "nullable": True},
    )
    add_field = {
        "type": "object",
        "properties": {
            "op": {"type": "string", "enum": ["add_field"]},
            "field": _report_schema_field_response_schema(),
        },
        "required": ["op", "field"],
        "propertyOrdering": ["op", "field"],
        "additionalProperties": False,
    }
    add_select_option = {
        "type": "object",
        "properties": {
            "op": {"type": "string", "enum": ["add_select_option"]},
            "schema_id": {"type": "string"},
            "option": _report_schema_option_response_schema(),
        },
        "required": ["op", "schema_id", "option"],
        "propertyOrdering": ["op", "schema_id", "option"],
        "additionalProperties": False,
    }
    return {
        "anyOf": [
            add_field,
            add_select_option,
            {
                "type": "object",
                "properties": {
                    "op": {"type": "string", "enum": ["update_field"]},
                    "schema_id": {"type": "string"},
                    "patch": {
                        "type": "object",
                        "properties": patch,
                        "minProperties": 1,
                        "additionalProperties": False,
                    },
                },
                "required": ["op", "schema_id", "patch"],
                "additionalProperties": False,
            },
            {
                "type": "object",
                "properties": {
                    "op": {"type": "string", "enum": ["remove_field"]},
                    "schema_id": {"type": "string"},
                },
                "required": ["op", "schema_id"],
                "additionalProperties": False,
            },
            {
                "type": "object",
                "properties": {
                    "op": {"type": "string", "enum": ["reorder_fields"]},
                    "ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["op", "ids"],
                "additionalProperties": False,
            },
        ],
    }


def _report_conversion_response_schema():
    """Keep Todo item objects typed while allowing exact dynamic table columns."""
    identity = {
        "entity": {"type": "string"},
        "schema_id": {"type": "string"},
        "source_fingerprint": {"type": "string"},
    }
    value = {
        "anyOf": [
            {
                "type": "object",
                "properties": {
                    "items": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "properties": {
                                "text": {"type": "string", "minLength": 1},
                                "checked": {"type": "boolean"},
                            },
                            "required": ["text", "checked"],
                            "propertyOrdering": ["text", "checked"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["items"],
                "additionalProperties": False,
            },
            {
                "type": "object",
                "properties": {
                    "rows": {
                        "type": "array",
                        "minItems": 1,
                        # Column IDs come from the runtime preview. An object
                        # with no declared properties can constrain Vertex to empty
                        # rows; preparation validates these open row values.
                        "items": {},
                        "description": "Rows must be objects keyed by exact destination column IDs; omit absent cells.",
                    },
                },
                "required": ["rows"],
                "additionalProperties": False,
            },
        ],
    }
    return {
        "anyOf": [
            {
                "type": "object",
                "properties": {**identity, outcome: schema},
                "required": [*identity, outcome],
                "additionalProperties": False,
            }
            for outcome, schema in (
                ("value", value),
                ("unresolved_reason", {"type": "string", "minLength": 1}),
            )
        ],
    }


def _report_action_data_properties():
    """Return the complete field vocabulary used by typed action variants."""
    action_reference = {
        "type": "string",
        "description": (
            "Exact id of an earlier action in this proposal that creates the "
            "referenced entity; not a workspace hash or entity id."
        ),
    }
    submission = submission_response_schema()
    submission["description"] = (
        "Form field values to submit on the Page or Task created by this action, "
        "keyed by the exact ids from the referenced Form schema. This creates a "
        "new submission with the entity; it is not a reference to an existing "
        "submission."
    )
    return {
        "changes": {"type": "object"},
        "name": {"type": "string"},
        "description": {"type": "string"},
        "form_type": {"type": "string", "enum": ["page", "task"]},
        "schema": {
            "type": "array",
            "items": _report_schema_field_response_schema(),
            "minItems": 1,
        },
        "category": {"type": "string"},
        "category_action": action_reference,
        "category_name": {"type": "string"},
        "form": {"type": "string"},
        "form_action": action_reference,
        "form_name": {"type": "string"},
        "page": {"type": "string"},
        "page_action": action_reference,
        "page_name": {"type": "string"},
        "entity": {"type": "string"},
        "entity_action": action_reference,
        "entity_name": {"type": "string"},
        "task": {"type": "string"},
        "task_action": action_reference,
        "task_name": {"type": "string"},
        "project": {"type": "string"},
        "project_action": action_reference,
        "project_name": {"type": "string"},
        "model": {"type": "string"},
        "model_action": action_reference,
        "model_name": {"type": "string"},
        "file": {"type": "string"},
        "display_name": {"type": "string"},
        "from_page": {"type": "string"},
        "from_page_action": action_reference,
        "from_task": {"type": "string"},
        "from_task_action": action_reference,
        "to_page": {"type": "string"},
        "to_page_action": action_reference,
        "to_task": {"type": "string"},
        "to_task_action": action_reference,
        "operations": {
            "type": "array",
            "items": _report_schema_operation_response_schema(),
            "minItems": 1,
        },
        "baseline": {"type": "string"},
        "scope_fingerprint": {"type": "string"},
        "conversions": {
            "type": "array",
            "items": _report_conversion_response_schema(),
        },
        "submission": submission,
        "submission_empty_reason": {
            "type": "string",
            "description": (
                "Why no Form values can be grounded when this action still needs "
                "to create an intentionally empty submission."
            ),
        },
        "document_markdown": {
            "type": "string",
            "description": "Markdown for the new document, requested addition, or complete explicit replacement. append_page_document preserves existing text; replace_page_document pins it before replacement. The server prefixes trusted source/time attribution. Embed staged document_image uploads or viewable image Files via ![alt](doc-image:hash:<12-character-hash>) (optional \"Caption\" title); preserve existing page-owned images via ![alt](doc-image:image_...). External image URLs are rejected.",
        },
        "artifact_html": {
            "type": "string",
            "description": (
                f"A self-contained HTML document, up to {MAX_ARTIFACT_BYTES // 1024} KiB in UTF-8. "
                "Include CSS and JavaScript in style and script elements, using event listeners "
                "for interactions. Bundle any libraries. The preview blocks network resources."
            ),
        },
        "edits": {
            "type": "array",
            "description": (
                f"Ordered targeted search-and-replace edits (1 to {MAX_ARTIFACT_EDITS}) applied sequentially "
                "to the existing artifact HTML source. Use instead of artifact_html for localized changes."
            ),
            "items": {
                "type": "object",
                "properties": {
                    "old_text": {
                        "type": "string",
                        "minLength": 1,
                        "description": "Exact existing text to find in the artifact HTML.",
                    },
                    "new_text": {
                        "type": "string",
                        "description": "Replacement text (may be empty to delete old_text).",
                    },
                    "replace_all": {
                        "type": "boolean",
                        "description": "When true, replace every occurrence of old_text; otherwise require a unique match.",
                    },
                },
                "required": ["old_text", "new_text"],
                "propertyOrdering": ["old_text", "new_text", "replace_all"],
                "additionalProperties": False,
            },
        },
        "due_date": {"type": "string"},
        "assigned_to": {
            "type": "string",
            "description": "Optional hash token of an eligible User's personal Page to assign this task to.",
        },
        "schedule": task_schedule_response_schema(),
        "completed": {"type": "boolean"},
        "completed_on": {"type": "string"},
        "body": {
            "type": "string",
            "description": "Text content of the Note.",
        },
        "visibility": {
            "type": "string",
            "enum": ["private", "everyone"],
            "description": "Note visibility: 'private' (default, author only) or 'everyone' (visible to anyone with Page access, or everyone on Home for site editors).",
        },
        "note": {"type": "string"},
        "questions": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
        "retrieval_terms": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 2,
            "maxItems": 2,
        },
        "search": {"type": "boolean"},
    }


def _report_action_data_response_schema(action_type, include_submission_fields, *, vocabulary=None):
    """Return only the fields and requirements valid for one action type."""
    contract = REPORT_ACTION_DATA_CONTRACTS[action_type]
    vocabulary = _report_action_data_properties() if vocabulary is None else vocabulary
    omitted = (
        set()
        if include_submission_fields
        else {"submission", "submission_empty_reason"}
    )
    fields = [field for field in contract["fields"] if field not in omitted]
    required = [field for field in contract.get("required", ()) if field in fields]
    schema = {
        "type": "object",
        "properties": {field: vocabulary[field] for field in fields},
        "propertyOrdering": fields,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    if action_type in UPDATE_TARGETS:
        from lagniappe.core.tools.entity_patches import PATCH_FIELDS
        kind = UPDATE_TARGETS[action_type]
        fields: dict[str, dict[str, object]] = {}
        for field in sorted(PATCH_FIELDS[kind]):
            if field in {"categories", "model_tasks"}:
                fields[field] = {"type": "array", "items": {"type": "string"}}
            else:
                field_schema: dict[str, object] = {**vocabulary.get(field, {"type": "string"})}
                if field not in {"name", "page", "submission"}:
                    field_schema["nullable"] = True
                fields[field] = field_schema
        schema["properties"]["changes"] = {"type": "object", "properties": fields, "minProperties": 1, "additionalProperties": False}
        schema["properties"]["entity"] = {**schema["properties"]["entity"], "description": "Exact existing entity reference or $id of an earlier action. Omitted changes preserve values; null explicitly clears a supported field."}
    elif action_type in DELETE_TARGETS:
        schema["properties"]["entity"] = {**schema["properties"]["entity"], "description": "Exact hash reference of the existing record to delete."}


    # Cross-field reference alternatives remain an application validation
    # concern. Gemini requires ``anyOf`` to be the only field at its schema
    # node, which makes composing those alternatives with this typed object
    # contract provider-invalid.
    return schema


def _report_action_response_schema(action_type, include_submission_fields, *, require_file_summary_terms=False, vocabulary=None):
    """Return one discriminated action variant with its exact data contract."""
    properties = {
        "id": {"type": "string"},
        "type": {"type": "string", "enum": [action_type]},
        "display_label": {"type": "string"},
        "reason": {"type": "string"},
        "depends_on": {"type": "array", "items": {"type": "string"}},
        "data": _report_action_data_response_schema(
            action_type, include_submission_fields, vocabulary=vocabulary,
        ),
    }
    if action_type == "summarize_file" and require_file_summary_terms:
        properties["data"]["required"].append("retrieval_terms")
    return {
        "type": "object",
        "properties": properties,
        "required": ["type", "data"],
        "propertyOrdering": list(properties),
        "additionalProperties": False,
    }


def _proposal_action_types(allowed_actions: Iterable[str] | None) -> tuple[str, ...]:
    action_types = tuple(ACTION_ORDER if allowed_actions is None else allowed_actions)
    unknown_actions = [a for a in action_types if a not in REPORT_ACTION_DATA_CONTRACTS]
    if unknown_actions:
        raise ValueError(
            f"Missing report response schema for action types: {', '.join(unknown_actions)}"
        )
    return action_types


def _proposal_envelope_schema(
    actions_schema: dict[str, object],
    *,
    allow_answer_html: bool = False,
    require_issues: bool = False,
    include_property_ordering: bool = True,
) -> ProposalSchema:
    properties: dict[str, dict[str, object]] = {
        "summary": {"type": "string"},
        "answer_markdown": {"type": "string"},
        "confidence": {"type": "number"},
        "issues": {"type": "array", "items": {"type": "string"}},
        "actions": actions_schema,
    }
    if allow_answer_html:
        properties["answer_html"] = {"type": "string"}
    required = ["summary", "confidence", *(["issues"] if require_issues else ()), "actions"]
    schema: dict[str, object] = {"type": "object", "properties": properties, "required": required}
    if include_property_ordering:
        schema["propertyOrdering"] = [
            "summary",
            "answer_markdown",
            *(["answer_html"] if allow_answer_html else ()),
            "confidence", "issues", "actions",
        ]
    schema["additionalProperties"] = False
    return cast(ProposalSchema, schema)


def report_proposal_response_schema(
    allowed_actions: Iterable[str] | None = None,
    *,
    allow_answer_html: bool = False,
    require_issues: bool = False,
    include_submission_fields: bool = True,
) -> ProposalSchema:
    """Return typed provider JSON variants for report proposal responses."""
    action_types = _proposal_action_types(allowed_actions)
    vocabulary = _report_action_data_properties()
    return _proposal_envelope_schema(
        {
            "type": "array",
            "items": {
                "anyOf": [
                    _report_action_response_schema(
                        action_type, include_submission_fields,
                        require_file_summary_terms=True, vocabulary=vocabulary,
                    )
                    for action_type in action_types
                ]
            },
        },
        allow_answer_html=allow_answer_html,
        require_issues=require_issues,
    )


def _external_required_group_schema(fields):
    """Require at least one field from an external action reference group."""
    fields = tuple(fields)
    return {
        "description": f"At least one of {', '.join(fields)} is required.",
        "anyOf": [{"required": [field]} for field in fields],
    }


def external_task_schedule_response_schema() -> dict[str, object]:
    """Add conditional public requirements without changing the Gemini schema."""
    schema = _standard_schema_object(task_schedule_response_schema())
    schema["description"] = (
        "Repeating work only. A one-time reminder uses due_date without schedule. "
        "The kind selects the required interval or calendar fields below."
    )
    schema["allOf"] = [
        {
            "if": {"properties": {"kind": {"enum": ["recurring", "periodic"]}}},
            "then": {
                "required": ["interval", "unit"],
                "properties": {"interval": {"minimum": 1}},
            },
        },
        {
            "if": {"properties": {"kind": {"const": "periodic"}}},
            "then": {
                "required": ["description"],
                "properties": {"description": {"minLength": 1}},
            },
        },
        {
            "if": {"properties": {"kind": {"const": "scheduled"}}},
            "then": {"required": ["mode"]},
        },
        {
            "if": {
                "required": ["mode"],
                "properties": {
                    "kind": {"const": "scheduled"},
                    "mode": {"const": "weekly"},
                },
            },
            "then": {
                "required": ["days"],
                "properties": {
                    "days": {
                        "minItems": 1,
                        "items": {"minimum": 0, "maximum": 6},
                    }
                },
            },
        },
        {
            "if": {
                "required": ["mode"],
                "properties": {
                    "kind": {"const": "scheduled"},
                    "mode": {"enum": ["monthly", "yearly"]},
                },
            },
            "then": {
                "required": ["pattern_type", "description"],
                "properties": {"description": {"minLength": 1}},
                "allOf": [
                    {
                        "if": {
                            "required": ["pattern_type"],
                            "properties": {"pattern_type": {"const": "specific_day"}},
                        },
                        "then": {
                            "required": ["day"],
                            "properties": {"day": {"minimum": 1, "maximum": 31}},
                        },
                    },
                    {
                        "if": {
                            "required": ["pattern_type"],
                            "properties": {
                                "pattern_type": {"const": "ordinal_weekday"}
                            },
                        },
                        "then": {
                            "required": ["ordinal", "weekday"],
                            "properties": {
                                "ordinal": {"enum": [-1, 1, 2, 3, 4]},
                                "weekday": {"minimum": 0, "maximum": 6},
                            },
                        },
                    },
                ],
            },
        },
        {
            "if": {
                "required": ["mode"],
                "properties": {
                    "kind": {"const": "scheduled"},
                    "mode": {"const": "yearly"},
                },
            },
            "then": {
                "required": ["month"],
                "properties": {"month": {"minimum": 1, "maximum": 12}},
            },
        },
    ]
    return schema


def _external_report_action_response_schema(
    action_type,
    include_submission_fields,
    require_file_summary_terms,
    *,
    vocabulary=None,
):
    """Return a standard JSON Schema action variant for external clients."""
    schema = _report_action_response_schema(
        action_type,
        include_submission_fields,
        require_file_summary_terms=require_file_summary_terms,
        vocabulary=vocabulary,
    )
    schema["properties"]["type"] = {
        "type": "string",
        "const": action_type,
    }
    data_schema = schema["properties"]["data"]
    required_groups = REPORT_ACTION_DATA_CONTRACTS[action_type].get(
        "required_groups",
        (),
    )
    if required_groups:
        data_schema["allOf"] = [
            _external_required_group_schema(group) for group in required_groups
        ]


    if action_type == "create_task":
        data_schema["properties"]["schedule"] = external_task_schedule_response_schema()
        descriptions = {
            "due_date": "One-time deadline or first due date. Omit schedule for a one-time reminder.",
            "assigned_to": "Optional hash token of an eligible User's personal Page to assign this open task to (not valid when completed=true).",
            "page": "Hash token of the editable destination Page; a Task or model-task reference cannot replace it.",
            "page_action": "Id of an earlier create_page action for the editable destination Page.",
            "model": "Hash token of the reusable model task describing this work type.",
            "model_action": "Id of an earlier create_model_task action; use this for a reusable work type.",
            "task": "Exact existing Task override for a completed occurrence, not a reusable model task or open-task dependency.",
            "task_action": "Id of an earlier create_task action used as an exact completed-occurrence target; not model_action or an open-task dependency.",
        }
        for field, description in descriptions.items():
            data_schema["properties"][field] = {
                **data_schema["properties"][field],
                "description": description,
            }


    if action_type == "update_task":
        changes = data_schema["properties"]["changes"]["properties"]
        changes["due_date"] = {"type": ["string", "null"], "format": "date"}
        changes["schedule"] = {"anyOf": [external_task_schedule_response_schema(), {"type": "null"}]}

    if action_type == "create_artifact":
        data_schema["properties"]["name"] = {**data_schema["properties"]["name"], "minLength": 1, "maxLength": MAX_ARTIFACT_NAME_LENGTH}
        data_schema["properties"]["artifact_html"] = {**data_schema["properties"]["artifact_html"], "minLength": 1, "maxLength": MAX_ARTIFACT_BYTES}
    if action_type == "update_artifact":
        data_schema["properties"]["file"] = {
            **data_schema["properties"]["file"],
            "description": "Hash token of the editable existing interactive HTML artifact File.",
        }
        data_schema["properties"]["name"] = {
            **data_schema["properties"]["name"],
            "minLength": 1,
            "maxLength": MAX_ARTIFACT_NAME_LENGTH,
            "description": "Optional replacement display name for the artifact (omit to keep the current name).",
        }
        data_schema["properties"]["artifact_html"] = {
            **data_schema["properties"]["artifact_html"],
            "minLength": 1,
            "maxLength": MAX_ARTIFACT_BYTES,
        }
        data_schema["properties"]["edits"] = {
            **data_schema["properties"]["edits"],
            "minItems": 1,
            "maxItems": MAX_ARTIFACT_EDITS,
        }
        data_schema["allOf"] = [
            {
                "description": "Provide either artifact_html or edits, not both.",
                "oneOf": [
                    {"required": ["artifact_html"]},
                    {"required": ["edits"]},
                ],
            }
        ]
    if action_type == "set_page_image":
        data_schema["properties"]["page"] = {
            **data_schema["properties"]["page"],
            "description": "Hash token of the editable existing Page. Supply either page or page_action, not both.",
        }
        data_schema["properties"]["page_action"] = {
            **data_schema["properties"]["page_action"],
            "description": "Id of an earlier create_page action. Supply either page or page_action, not both.",
        }
        data_schema["properties"]["file"] = {
            **data_schema["properties"]["file"],
            "description": "Hash token of a verified raster image File (JPEG, PNG, GIF, or WebP, at most 10 MiB) staged in this Plan with file_usage='page_image' or viewable in the workspace.",
        }
    if action_type == "remove_page_image":
        data_schema["properties"]["page"] = {
            **data_schema["properties"]["page"],
            "description": "Hash token of the editable existing Page whose Page Image should be removed.",
        }
    if action_type == "create_note":
        data_schema["properties"]["body"] = {**data_schema["properties"]["body"], "minLength": 1}
        data_schema["properties"]["page"] = {
            **data_schema["properties"]["page"],
            "description": "Optional hash token of an editable Page to attach the note to. Omit both page and page_action to create a Home note.",
        }
        data_schema["properties"]["page_action"] = {
            **data_schema["properties"]["page_action"],
            "description": "Optional id of an earlier create_page action to attach the note to. Do not combine with page.",
        }
    if action_type == "update_note":
        data_schema["properties"]["note"] = {
            **data_schema["properties"]["note"],
            "description": "Hash token of the existing editable Note from get_notes or get_page_details.",
        }
        data_schema["allOf"] = [
            {
                "description": "Provide at least one of body or visibility.",
                "anyOf": [{"required": ["body"]}, {"required": ["visibility"]}],
            }
        ]
    if action_type == "delete_note":
        data_schema["properties"]["note"] = {
            **data_schema["properties"]["note"],
            "description": "Hash token of the existing deletable Note from get_notes or get_page_details.",
        }
    if action_type == "reopen_task":
        data_schema["properties"]["task"] = {
            **data_schema["properties"]["task"],
            "description": "Hash token of the completed editable Task to reopen (archives the completed run to TaskHistory).",
        }
    if action_type == "summarize_file":
        terms_schema = data_schema["properties"]["retrieval_terms"]
        data_schema["properties"]["retrieval_terms"] = {
            **terms_schema,
            "uniqueItems": True,
            "items": {**terms_schema["items"], "maxLength": 80},
        }
    return schema


def _standard_schema_object(value: dict[str, object]) -> dict[str, object]:
    result = {
        key: _standard_json_schema(child)
        for key, child in value.items()
        if key not in {"propertyOrdering", "nullable"}
    }
    if value.get("nullable") is True:
        return {"anyOf": [result, {"type": "null"}]}
    return result


def _standard_json_schema(value: object) -> object:
    """Translate provider annotations into standard JSON Schema semantics."""
    if isinstance(value, dict):
        return _standard_schema_object(value)
    if isinstance(value, list):
        return [_standard_json_schema(child) for child in value]
    return value


def external_report_proposal_response_schema(
    allowed_actions: Iterable[str] | None = None,
    *,
    require_issues: bool = False,
    include_submission_fields: bool = True,
    require_file_summary_terms: bool = False,
) -> ProposalSchema:
    """Return a named, machine-readable proposal schema for external clients.

    The internal Gemini schema intentionally keeps its provider-compatible
    inline ``anyOf`` representation. This transport adapter can use standard
    JSON Schema composition to expose named action variants and executable
    reference-group requirements without changing internal model prompts.
    """
    action_types = _proposal_action_types(allowed_actions)
    if not action_types:
        return _proposal_envelope_schema(
            {"type": "array", "maxItems": 0},
            require_issues=require_issues,
            include_property_ordering=False,
        )
    vocabulary = _report_action_data_properties()
    definitions = {
        action_type: _standard_json_schema(
            _external_report_action_response_schema(
                action_type,
                include_submission_fields,
                require_file_summary_terms,
                vocabulary=vocabulary,
            )
        )
        for action_type in action_types
    }
    mapping = {action_type: f"#/$defs/{action_type}" for action_type in action_types}
    schema = _proposal_envelope_schema(
        {
            "type": "array",
            "items": {
                "oneOf": [{"$ref": reference} for reference in mapping.values()],
                "discriminator": {
                    "propertyName": "type",
                    "mapping": mapping,
                },
            },
        },
        require_issues=require_issues,
        include_property_ordering=False,
    )
    schema["$defs"] = definitions
    return schema
