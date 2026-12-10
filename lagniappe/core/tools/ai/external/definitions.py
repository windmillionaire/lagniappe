"""External API definitions."""

from typing import TypedDict



from lagniappe.core.definitions import FILE_CONSUMER_CAPABILITIES, FileConsumer
from lagniappe.core.report_contracts import (
    MAX_PROPOSAL_ACTIONS as MAX_PROPOSAL_ACTIONS,
    UPLOAD_BATCH_ID_PATTERN as UPLOAD_BATCH_ID_PATTERN,
)
from lagniappe.core.tools.files.artifacts import MAX_ARTIFACT_EDITS
from lagniappe.core.tools.files.constants import MAX_ARTIFACT_BYTES, MAX_ARTIFACT_NAME_LENGTH


class ObjectSchema(TypedDict):
    type: str
    additionalProperties: bool
    required: list[str]
    properties: dict[str, dict[str, object]]



CONTRACT_VERSION = 12
MAX_INSTRUCTIONS_BYTES = 65536
MAX_PROPOSAL_BYTES = 1024 * 1024
MAX_PLAN_TOOL_CALLS = 100
MAX_PLAN_FILES = 10
MAX_FILE_BYTES = 30 * 1024 * 1024
MAX_PAGE_IMAGE_BYTES = FILE_CONSUMER_CAPABILITIES[FileConsumer.PAGE_IMAGE].max_bytes or (10 * 1024 * 1024)
MAX_TOTAL_FILE_BYTES = 50 * 1024 * 1024
MAX_VALIDATION_ERRORS = 20
MAX_PLAN_NAME_CHARACTERS = 120
DEFAULT_CONTRACT_VIEW = "summary"
CONTRACT_VIEWS = ("full", "summary", "schema")
SCHEMA_CONTRACT_FIELDS = (
    "contract_version", "submission_format", "proposal_schema", "file_usage_schema",
    "schema_scope", "schema_actions", "schema_instructions",
)
UPLOAD_INPUT_NAME = "agent-api-files"
REFERENCE_FIELDS = frozenset(
    {
        "category",
        "entity",
        "file",
        "form",
        "from_page",
        "from_task",
        "model",
        "page",
        "project",
        "task",
        "to_page",
        "to_task",
    }
)


def _text_bytes(value):
    return len(str(value or "").encode("utf-8"))


def artifact_request_schema() -> ObjectSchema:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["page", "name", "html"],
        "properties": {
            "page": {"type": "string", "pattern": "^hash:[0-9a-z]{12}$"},
            "name": {"type": "string", "minLength": 1, "maxLength": MAX_ARTIFACT_NAME_LENGTH},
            "html": {"type": "string", "minLength": 1, "maxLength": MAX_ARTIFACT_BYTES},
        },
    }


def update_artifact_request_schema() -> dict[str, object]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["file"],
        "properties": {
            "file": {
                "type": "string",
                "pattern": "^hash:[0-9a-z]{12}$",
                "description": "Hash token of the editable existing interactive HTML artifact File.",
            },
            "name": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_ARTIFACT_NAME_LENGTH,
                "description": "Optional replacement display name for the artifact (omit to keep the current name).",
            },
            "html": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_ARTIFACT_BYTES,
                "description": (
                    f"Complete replacement self-contained HTML document (up to {MAX_ARTIFACT_BYTES // 1024} KiB in UTF-8). "
                    "Supply either html or edits, not both."
                ),
            },
            "edits": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_ARTIFACT_EDITS,
                "description": (
                    "Ordered targeted search-and-replace edits applied sequentially to the current HTML source. "
                    "Supply either html or edits, not both."
                ),
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["old_text", "new_text"],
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
                },
            },
            "require_review": {
                "type": "boolean",
                "description": "When true, lock this submitted Plan to browser review only.",
            },
            "execute": {
                "type": "boolean",
                "description": "When true and execution is enabled for this connection, immediately start executing the submitted proposal (requires operation_id).",
            },
            "operation_id": {
                "type": "string",
                "pattern": r"^[A-Za-z0-9._-]{1,128}$",
                "description": "Stable client operation ID (1–128 ASCII letters, digits, dots, underscores, or hyphens) when execute is true.",
            },
        },
        "oneOf": [
            {"required": ["html"]},
            {"required": ["edits"]},
        ],
    }


def actor_schema() -> dict[str, object]:
    """Public actor envelope consumed by OpenAPI and the standalone MCP adapter."""
    return {
        "type": "object",
        "required": ["user", "credential", "capabilities"],
        "properties": {
            "user": {
                "type": "object",
                "required": ["name", "hash", "timezone", "personal_page"],
                "properties": {
                    "name": {"type": "string"},
                    "hash": {"type": "string"},
                    "timezone": {"type": "string"},
                    "personal_page": {
                        "type": "object",
                        "required": [
                            "kind",
                            "hash",
                            "name",
                            "url",
                            "can_view",
                            "can_edit",
                        ],
                        "properties": {
                            "kind": {"const": "page"},
                            "hash": {"type": "string"},
                            "name": {"type": ["string", "null"]},
                            "url": {"type": "string"},
                            "can_view": {"type": "boolean"},
                            "can_edit": {"type": "boolean"},
                        },
                        "additionalProperties": False,
                    },
                },
                "additionalProperties": False,
            },
            "credential": {
                "type": "object",
                "required": [
                    "active",
                    "display_prefix",
                    "issued_at",
                    "expires_at",
                    "generation",
                ],
                "properties": {
                    "active": {"type": "boolean"},
                    "display_prefix": {"type": ["string", "null"]},
                    "issued_at": {"type": ["string", "null"], "format": "date-time"},
                    "expires_at": {"type": ["string", "null"], "format": "date-time"},
                    "generation": {"type": "integer", "minimum": 0},
                },
                "additionalProperties": False,
            },
            "capabilities": {
                "type": "object",
                "required": ["plans"],
                "properties": {
                    "plans": {"type": "boolean"},
                    "execute_plan": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            "installation": {
                "type": "object",
                "required": ["project", "experiments", "source_id"],
                "properties": {
                    "project": {"type": "string"},
                    "experiments": {"type": "boolean"},
                    "source_id": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
        },
        "additionalProperties": False,
    }


def create_plan_request_schema() -> ObjectSchema:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": [],
        "properties": {
            "instructions": {
                "type": "string",
                "description": f"The question or requested work, limited to {MAX_INSTRUCTIONS_BYTES:,} UTF-8 bytes.",
            },
            "name": {
                "type": "string",
                "maxLength": MAX_PLAN_NAME_CHARACTERS,
                "description": "Optional browser-review label.",
            },
            "revises_plan_id": {
                "type": ["string", "null"],
                "minLength": 1,
                "description": "Optional creator-owned stopped execution to correct. Omit or use null for a new independent Plan.",
            },
            "require_review": {
                "type": "boolean",
                "description": "When true, lock this Plan to browser review only so external execution is rejected.",
            },
        },
    }


def submission_request_schema() -> ObjectSchema:
    from ..planner import file_usage_schema

    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["contract_version", "proposal", "file_usage"],
        "properties": {
            "contract_version": {"type": "integer", "const": CONTRACT_VERSION},
            "proposal": {
                "type": "object",
                "description": "Must match the current plan contract's proposal_schema.",
            },
            "file_usage": file_usage_schema(),
            "name": {"type": "string", "minLength": 1, "maxLength": MAX_PLAN_NAME_CHARACTERS},
            "instructions": {
                "type": "string",
                "minLength": 1,
                "description": f"Updated current brief, at most {MAX_INSTRUCTIONS_BYTES} UTF-8 bytes. Original brief is retained; updates are atomic with proposal submission.",
            },
            "require_review": {
                "type": "boolean",
                "description": "When true, lock this submitted Plan to browser review only.",
            },
            "execute": {
                "type": "boolean",
                "description": "When true and execution is enabled for this connection, immediately start executing the submitted proposal (requires operation_id).",
            },
            "operation_id": {
                "type": "string",
                "pattern": r"^[A-Za-z0-9._-]{1,128}$",
                "description": "Stable client operation ID (1–128 ASCII letters, digits, dots, underscores, or hyphens) when execute is true.",
            },
        },
    }


def upload_file_schema() -> ObjectSchema:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["filename", "size"],
        "properties": {
            "filename": {"type": "string", "minLength": 1, "pattern": r"\S"},
            "content_type": {
                "type": "string", "minLength": 1, "pattern": r"\S",
                "default": "application/octet-stream",
            },
            "size": {
                "type": "integer", "minimum": 1, "maximum": MAX_FILE_BYTES,
                "description": "Exact file size in bytes.",
            },
        },
    }


def upload_batch_schema() -> dict[str, object]:
    return {
        "type": "string",
        "pattern": UPLOAD_BATCH_ID_PATTERN,
        "description": "Opaque server-issued identity for exactly one upload batch. Return it unchanged when finalizing that batch.",
    }


def upload_request_schema() -> ObjectSchema:
    return {
        "type": "object", "additionalProperties": False, "required": ["files"],
        "properties": {"files": {
            "type": "array", "minItems": 1, "maxItems": MAX_PLAN_FILES,
            "items": {"$ref": "#/components/schemas/UploadFile"},
        }},
    }


def finalize_request_schema() -> ObjectSchema:
    return {
        "type": "object", "additionalProperties": False,
        "required": ["upload_batch_id"],
        "properties": {"upload_batch_id": upload_batch_schema()},
    }


def upload_from_url_request_schema() -> ObjectSchema:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["url"],
        "properties": {
            "url": {
                "type": "string",
                "format": "uri",
                "minLength": 1,
                "maxLength": 2048,
                "description": "Public HTTPS URL of a JPEG, PNG, GIF, or WebP image (at most 10 MiB).",
            },
            "filename": {
                "type": "string",
                "minLength": 1,
                "maxLength": 255,
                "pattern": r"\S",
                "description": "Optional filename label for the staged image File.",
            },
        },
    }


def page_image_request_schema() -> ObjectSchema:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["operation", "page"],
        "properties": {
            "operation": {
                "type": "string",
                "enum": ["add", "remove"],
                "description": "add sets or replaces the Page Image using file; remove clears the Page Image.",
            },
            "page": {
                "type": "string",
                "pattern": "^hash:[0-9a-z]{12}$",
                "description": "Hash token of the editable existing Page.",
            },
            "file": {
                "type": "string",
                "pattern": "^hash:[0-9a-z]{12}$",
                "description": "Required when operation is add: hash token of a staged Plan File or viewable workspace image File.",
            },
            "require_review": {
                "type": "boolean",
                "description": "When true, lock this submitted Plan to browser review only.",
            },
            "execute": {
                "type": "boolean",
                "description": "When true and execution is enabled for this connection, immediately start executing the submitted proposal (requires operation_id).",
            },
            "operation_id": {
                "type": "string",
                "pattern": r"^[A-Za-z0-9._-]{1,128}$",
                "description": "Stable client operation ID (1–128 ASCII letters, digits, dots, underscores, or hyphens) when execute is true.",
            },
        },
    }
