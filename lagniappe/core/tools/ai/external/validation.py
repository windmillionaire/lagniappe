"""External API validation."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from google.cloud.datastore import Key
    from ..reporting.contracts.actions import ReportProposal
    from ....entities.ai_report import AIReport
    from ....entities.entity import Entity
    from ....entities.user import User

from typing import cast
import json
from copy import deepcopy

from config.form_schema import normalize_form_schema
from lagniappe.core import exceptions
from lagniappe.core.definitions import Action, Fetch, FetchReason
from lagniappe.core.entities import Entities
from lagniappe.core.properties.schema import SchemaFields
from lagniappe.core.report_contracts import MAX_PROPOSAL_ACTIONS as MAX_PROPOSAL_ACTIONS
from lagniappe.core.tools import cache
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.files.html import (
    extract_markdown_images,
    render_markdown,
    strip_tags,
)
from lagniappe.core.tools.forms import schema_updates as form_schema_updates

from ..page_document import DOC_IMAGE_PREFIX, DOC_IMAGE_TOKEN_PATTERN
from ..planner import file_usage_schema, validate_file_usage
from ..references import HASH_PREFIXED_ID_REGEX, HASH_REFERENCE_REGEX
from ..reporting.contracts.schema import external_report_proposal_response_schema
from ..reporting.document_images import (
    DOCUMENT_ACTION_TYPES,
    EXTERNAL_IMAGE_URL_ERROR,
)
from ..reporting.proposals.validation import validate_artifact_proposal_size, validate_proposal
from .contracts import _external_allowed_report_actions, report_file_references
from .definitions import (
    CONTRACT_VERSION,
    MAX_INSTRUCTIONS_BYTES,
    MAX_PLAN_NAME_CHARACTERS,
    MAX_PROPOSAL_BYTES,
    MAX_VALIDATION_ERRORS,
    NOTIFY_MODES,
    REFERENCE_FIELDS,
    _text_bytes,
    submission_request_schema,
)


def submission_validation_errors(data: object, report: AIReport, user: User) -> list[dict[str, object]]:
    """Collect safe independent envelope/schema errors before semantic validation."""
    errors = []
    if not isinstance(data, dict):
        return [
            {
                "code": "type",
                "path": "$",
                "message": "Submission must be a JSON object.",
                "expected": "object",
            }
        ]

    envelope = submission_request_schema()
    for field in envelope["required"]:
        if field not in data:
            errors.append(
                {
                    "code": "required",
                    "path": f"$.{field}",
                    "message": f"{field} is required.",
                    "expected": CONTRACT_VERSION
                    if field == "contract_version"
                    else "array"
                    if field == "file_usage"
                    else "object",
                }
            )
    for field in sorted(
        set(data) - set(envelope["properties"])
    ):
        errors.append(
            {
                "code": "additional_property",
                "path": f"$.{field}",
                "message": "Unsupported top-level submission field.",
            }
        )
    for field, maximum in (("name", MAX_PLAN_NAME_CHARACTERS), ("instructions", MAX_INSTRUCTIONS_BYTES)):
        if field in data and (
            not isinstance(data[field], str)
            or not data[field].strip()
            or (len(data[field]) if field == "name" else _text_bytes(data[field]))
            > maximum
        ):
            errors.append(
                {
                    "code": "invalid_brief",
                    "path": f"$.{field}",
                    "message": f"{field} must be non-empty text within its {maximum} limit.",
                }
            )

    for field in ("require_review", "execute"):
        if field in data and not isinstance(data[field], bool):
            errors.append(
                {
                    "code": "type",
                    "path": f"$.{field}",
                    "message": f"{field} must be a boolean.",
                    "expected": "boolean",
                }
            )
    if "operation_id" in data:
        from ..auto_execute import OPERATION_ID_PATTERN

        op_id = data["operation_id"]
        if not isinstance(op_id, str) or not OPERATION_ID_PATTERN.fullmatch(op_id):
            errors.append(
                {
                    "code": "invalid_operation_id",
                    "path": "$.operation_id",
                    "message": "operation_id must be 1–128 ASCII letters, digits, dots, underscores, or hyphens.",
                }
            )
    if data.get("execute") is True:
        if "operation_id" not in data:
            errors.append(
                {
                    "code": "required",
                    "path": "$.operation_id",
                    "message": "operation_id is required when execute is true.",
                    "expected": "string",
                }
            )
        if data.get("require_review") is True:
            errors.append(
                {
                    "code": "invalid_execution",
                    "path": "$.execute",
                    "message": "execute cannot be true when require_review is true.",
                }
            )
    if "notify" in data:
        notify = data["notify"]
        if not isinstance(notify, str) or notify not in NOTIFY_MODES:
            errors.append(
                {
                    "code": "enum",
                    "path": "$.notify",
                    "message": "notify must be 'always' or 'on_failure'.",
                    "expected": list(NOTIFY_MODES),
                }
            )
        elif notify == "on_failure" and data.get("execute") is not True:
            errors.append(
                {
                    "code": "invalid_notify",
                    "path": "$.notify",
                    "message": "notify='on_failure' requires execute to be true.",
                }
            )

    version = data.get("contract_version")
    if "contract_version" in data and (
        isinstance(version, bool)
        or not isinstance(version, int)
        or version != CONTRACT_VERSION
    ):
        errors.append(
            {
                "code": "contract_version",
                "path": "$.contract_version",
                "message": "Unsupported plan contract version.",
                "expected": CONTRACT_VERSION,
            }
        )

    proposal = data.get("proposal")
    if "proposal" not in data:
        return _bounded_validation_errors(errors)
    if not isinstance(proposal, dict):
        errors.append(
            {
                "code": "type",
                "path": "$.proposal",
                "message": "proposal must be an object.",
                "expected": "object",
            }
        )
        return _bounded_validation_errors(errors)

    usage_schema = file_usage_schema()
    errors.extend(
        _schema_errors(
            data.get("file_usage"), usage_schema, usage_schema, "$.file_usage"
        )
    )
    schema = external_report_proposal_response_schema(
        allowed_actions=_external_allowed_report_actions(user),
        include_submission_fields=True,
        require_file_summary_terms=True,
    )
    errors.extend(_schema_errors(proposal, schema, schema, "$.proposal"))

    summary = proposal.get("summary")
    if isinstance(summary, str) and not summary.strip():
        errors.append(
            {
                "code": "min_length",
                "path": "$.proposal.summary",
                "message": "summary must be a non-empty string.",
                "expected": "non-empty string",
            }
        )
    confidence = proposal.get("confidence")
    if (
        isinstance(confidence, (int, float))
        and not isinstance(confidence, bool)
        and not 0 <= confidence <= 1
    ):
        errors.append(
            {
                "code": "range",
                "path": "$.proposal.confidence",
                "message": "confidence must be from 0 to 1.",
                "expected": {"minimum": 0, "maximum": 1},
            }
        )
    return _bounded_validation_errors(errors)


def _bounded_validation_errors(errors):
    unique = []
    seen = set()
    for error in errors:
        identity = (error.get("code"), error.get("path"), error.get("message"))
        if identity in seen:
            continue
        seen.add(identity)
        unique.append(error)
    if len(unique) <= MAX_VALIDATION_ERRORS:
        return unique
    omitted = len(unique) - (MAX_VALIDATION_ERRORS - 1)
    return unique[: MAX_VALIDATION_ERRORS - 1] + [
        {
            "code": "validation_errors_truncated",
            "path": "$",
            "message": f"{omitted} additional validation errors were omitted.",
            "expected": {"maximum_reported": MAX_VALIDATION_ERRORS},
        }
    ]


def _schema_errors(value, schema, root, path):
    if not isinstance(schema, dict):
        return []
    if "$ref" in schema:
        target = root
        for part in schema["$ref"].removeprefix("#/").split("/"):
            target = target[part.replace("~1", "/").replace("~0", "~")]
        return _schema_errors(value, target, root, path)

    errors = []
    discriminator = schema.get("discriminator")
    if (
        "oneOf" in schema
        and isinstance(discriminator, dict)
        and isinstance(value, dict)
    ):
        property_name = discriminator.get("propertyName")
        mapping = discriminator.get("mapping") or {}
        selected = mapping.get(value.get(property_name))
        if not selected:
            return [
                {
                    "code": "enum",
                    "path": f"{path}.{property_name}",
                    "message": "Unknown action type.",
                    "expected": sorted(mapping),
                }
            ]
        return _schema_errors(value, {"$ref": selected}, root, path)

    for child in schema.get("allOf") or []:
        errors.extend(_schema_errors(value, child, root, path))
    if "if" in schema:
        branch = "else" if _schema_errors(value, schema["if"], root, path) else "then"
        if branch in schema:
            errors.extend(_schema_errors(value, schema[branch], root, path))
    for keyword in ("anyOf", "oneOf"):
        choices = schema.get(keyword) or []
        if choices:
            candidates = [_schema_errors(value, child, root, path) for child in choices]
            matches = sum(not candidate for candidate in candidates)
            if not matches:
                errors.extend(min(candidates, key=len))
            elif keyword == "oneOf" and matches != 1:
                errors.append(
                    {
                        "code": "one_of",
                        "path": path,
                        "message": "Value must match exactly one schema alternative.",
                        "expected": "exactly one alternative",
                    }
                )

    expected_type = schema.get("type")
    if expected_type and not _schema_type_matches(value, expected_type):
        return errors + [
            {
                "code": "type",
                "path": path,
                "message": f"Value must be {expected_type}.",
                "expected": expected_type,
            }
        ]
    if "const" in schema and value != schema["const"]:
        errors.append(
            {
                "code": "const",
                "path": path,
                "message": "Value does not match the required constant.",
                "expected": schema["const"],
            }
        )
    if "enum" in schema and value not in schema["enum"]:
        errors.append(
            {
                "code": "enum",
                "path": path,
                "message": "Value is not one of the allowed values.",
                "expected": schema["enum"],
            }
        )

    if isinstance(value, dict):
        if len(value) < int(schema.get("minProperties") or 0):
            errors.append({"code": "minProperties", "path": path, "message": "Provide at least one changed field."})
        properties = schema.get("properties") or {}
        for field in schema.get("required") or []:
            if field not in value:
                errors.append(
                    {
                        "code": "required",
                        "path": f"{path}.{field}",
                        "message": f"{field} is required.",
                        "expected": "present",
                    }
                )
        if schema.get("additionalProperties") is False:
            for field in sorted(set(value) - set(properties)):
                errors.append(
                    {
                        "code": "additional_property",
                        "path": f"{path}.{field}",
                        "message": "Unsupported field.",
                    }
                )
        for field, child in value.items():
            if field in properties:
                errors.extend(
                    _schema_errors(child, properties[field], root, f"{path}.{field}")
                )
    elif isinstance(value, list):
        if len(value) < int(schema.get("minItems") or 0):
            errors.append(
                {
                    "code": "min_items",
                    "path": path,
                    "message": "Array has too few items.",
                    "expected": {"minimum": schema["minItems"]},
                }
            )
        maximum = schema.get("maxItems")
        if maximum is not None and len(value) > maximum:
            errors.append(
                {
                    "code": "max_items",
                    "path": path,
                    "message": "Array has too many items.",
                    "expected": {"maximum": maximum},
                }
            )
        if schema.get("uniqueItems"):
            encoded = [json.dumps(item, sort_keys=True, default=str) for item in value]
            if len(encoded) != len(set(encoded)):
                errors.append(
                    {
                        "code": "unique_items",
                        "path": path,
                        "message": "Array items must be unique.",
                        "expected": "unique items",
                    }
                )
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(value):
                errors.extend(
                    _schema_errors(item, item_schema, root, f"{path}[{index}]")
                )
    elif isinstance(value, str):
        if schema.get("format") == "date":
            from ..reporting.schedules import validate_task_due_date

            try:
                validate_task_due_date(value)
            except exceptions.AIException as error:
                errors.append(
                    {
                        "code": "format",
                        "path": path,
                        "message": str(error),
                        "expected": "YYYY-MM-DD",
                    }
                )
        minimum = schema.get("minLength")
        maximum = schema.get("maxLength")
        if minimum is not None and len(value) < minimum:
            errors.append(
                {
                    "code": "min_length",
                    "path": path,
                    "message": "String is too short.",
                    "expected": {"minimum_length": minimum},
                }
            )
        if maximum is not None and len(value) > maximum:
            errors.append(
                {
                    "code": "max_length",
                    "path": path,
                    "message": "String is too long.",
                    "expected": {"maximum_length": maximum},
                }
            )
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        for bound in ("minimum", "maximum"):
            threshold = schema.get(bound)
            if threshold is not None and (
                (bound == "minimum" and value < threshold)
                or (bound == "maximum" and value > threshold)
            ):
                errors.append(
                    {
                        "code": bound,
                        "path": path,
                        "message": f"Number is outside the allowed {bound}.",
                        "expected": {bound: threshold},
                    }
                )
    return errors


def _schema_type_matches(value, expected):
    expected = expected if isinstance(expected, list) else [expected]
    checks = {
        "object": lambda item: isinstance(item, dict),
        "array": lambda item: isinstance(item, list),
        "string": lambda item: isinstance(item, str),
        "number": lambda item: (
            isinstance(item, (int, float)) and not isinstance(item, bool)
        ),
        "integer": lambda item: isinstance(item, int) and not isinstance(item, bool),
        "boolean": lambda item: isinstance(item, bool),
        "null": lambda item: item is None,
    }
    return any(checks.get(name, lambda _item: True)(value) for name in expected)


def _walk_strings(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _walk_strings(key)
            if key not in {"artifact_html", "edits"}:
                yield from _walk_strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_strings(child)
    elif isinstance(value, str):
        yield value


def _reference_values(proposal):
    for action in proposal.get("actions") or []:
        data = action.get("data") if isinstance(action, dict) else None
        if not isinstance(data, dict):
            continue
        for row in data.get("conversions", []):
            if isinstance(row, dict) and isinstance(row.get("entity"), str):
                yield "entity", row["entity"]
        changes = data.get("changes") or {}
        for field in ("page", "project", "model", "form", "assigned_to", "categories", "model_tasks"):
            value = changes.get(field) if isinstance(changes, dict) else None
            for reference in value if isinstance(value, list) else [value]:
                if isinstance(reference, str) and reference:
                    yield field, reference
        action_type = action.get("type")
        for field, value in data.items():
            if field not in REFERENCE_FIELDS and not (
                field == "note" and action_type in {"update_note", "delete_note"}
            ):
                continue
            if isinstance(value, dict):
                value = value.get("id") or value.get("key") or value.get("hash")
            if isinstance(value, str) and value:
                yield field, value


def _validate_reference_notation(proposal):
    for _field, value in _reference_values(proposal):
        if value.startswith(("$", "action:")):
            continue
        if HASH_REFERENCE_REGEX.fullmatch(value):
            continue
        if HASH_PREFIXED_ID_REGEX.fullmatch(value) or database_get.is_urlsafe_key(
            value
        ):
            raise exceptions.AIException(
                "Proposal references must use hash:<12-character-hash>, not internal ids."
            )
        raise exceptions.AIException(
            "Proposal contains an invalid existing-entity reference."
        )
    for action in proposal.get("actions") or []:
        if (
            not isinstance(action, dict)
            or action.get("skip") is True
            or action.get("type") not in DOCUMENT_ACTION_TYPES
        ):
            continue
        data = action.get("data")
        if not isinstance(data, dict):
            continue
        source = data.get("document_markdown")
        if not isinstance(source, str) or not source.strip():
            continue
        for image in extract_markdown_images(source):
            src = image["src"]
            if not src.startswith(DOC_IMAGE_PREFIX):
                raise exceptions.AIException(EXTERNAL_IMAGE_URL_ERROR)
            if DOC_IMAGE_TOKEN_PATTERN.fullmatch(src):
                continue
            target = src[len(DOC_IMAGE_PREFIX) :].strip()
            if HASH_REFERENCE_REGEX.fullmatch(target):
                continue
            if HASH_PREFIXED_ID_REGEX.fullmatch(target) or database_get.is_urlsafe_key(
                target
            ):
                raise exceptions.AIException(
                    "Proposal references must use hash:<12-character-hash>, not internal ids."
                )
            raise exceptions.AIException(
                "Proposal contains an invalid doc-image: reference in document_markdown."
            )


def _validate_reference_visibility(proposal, report, user) -> dict[str, Entity]:
    hashes = {
        match
        for text in _walk_strings(proposal)
        for match in HASH_REFERENCE_REGEX.findall(text)
    }
    if not hashes:
        return {}
    details = cache.get_details_by_hash(sorted(hashes))
    if not isinstance(details, dict):
        details = {}
    note_hashes = {
        match.group(1)
        for action in (proposal.get("actions") or [])
        if isinstance(action, dict)
        and action.get("type") in {"update_note", "delete_note"}
        and isinstance((action.get("data") or {}).get("note"), str)
        and (match := HASH_REFERENCE_REGEX.fullmatch((action.get("data") or {})["note"]))
    }
    by_hash: dict[str, Entity] = {}
    missing_note_hashes = note_hashes - set(details)
    for note_hash in sorted(missing_note_hashes):
        raw_note = database_get.note_by_hash(note_hash)
        if not raw_note:
            continue
        loaded_note = Entities.fetch_one(raw_note, request=Fetch.direct())
        if isinstance(loaded_note, Entities.NOTE) and loaded_note.ai_readable_by(user):
            details[note_hash] = {"id": loaded_note.urlsafe_key, "kind": "note"}
            by_hash[note_hash] = loaded_note
    if (
        set(details) != hashes
        or any(
            not isinstance(details.get(value), dict) or not details[value].get("id")
            for value in hashes
        )
    ):
        raise exceptions.AIException(
            "Proposal contains an inaccessible or unknown entity reference."
        )

    fetch_ids = [
        details[value].get("id")
        for value in hashes
        if value not in by_hash
    ]
    entities = (
        Entities.fetch(
            *fetch_ids,
            request=Fetch.nested(
                because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
            ),
        )
        if fetch_ids
        else []
    )
    by_hash.update({entity.hash: entity for entity in entities if entity})
    by_id: dict[str, Entity] = {}
    report_files = {file.hash for file in report.input_files}
    for value in hashes:
        entity = by_hash.get(value)
        if not entity or (
            value not in report_files and not entity.allowed(Action.VIEW, user=user)
        ):
            raise exceptions.AIException(
                "Proposal contains an inaccessible or unknown entity reference."
            )
        entity_id = details[value].get("id")
        if isinstance(entity_id, str) and entity_id:
            by_id[entity_id] = entity
        if getattr(entity, "key", None) is not None:
            by_id[entity.urlsafe_key] = entity
    for action in proposal.get("actions") or []:
        if not isinstance(action, dict):
            continue
        action_type = action.get("type")
        data = action.get("data")
        if action_type == "create_artifact":
            page = data.get("page") if isinstance(data, dict) else None
            match = HASH_REFERENCE_REGEX.fullmatch(page) if isinstance(page, str) else None
            if match:
                entity = by_hash[match[1]]
                if not isinstance(entity, Entities.PAGE) or not entity.allowed(Action.EDIT, user=user):
                    raise exceptions.AIException("Creating an artifact requires an editable Page.")
        elif action_type == "update_artifact":
            file_ref = data.get("file") if isinstance(data, dict) else None
            match = HASH_REFERENCE_REGEX.fullmatch(file_ref) if isinstance(file_ref, str) else None
            if match:
                entity = by_hash[match[1]]
                if (
                    not isinstance(entity, Entities.FILE)
                    or not entity.is_artifact
                    or not entity.allowed(Action.EDIT, user=user)
                ):
                    raise exceptions.AIException(
                        "Updating an artifact requires an editable interactive HTML artifact File."
                    )
    return by_id


def _strip_proposal_action_ref(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if cleaned.startswith("$"):
        return cleaned[1:] or None
    if cleaned.startswith("action:"):
        return cleaned.split(":", 1)[1] or None
    return None


def _first_str(data: Mapping[str, object], *keys: str) -> str | None:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _loaded_or_key_form(
    entity: Entity,
) -> tuple[Entity | None, Key | str | None]:
    props = getattr(entity, "properties", None)
    form_prop = getattr(props, "form", None) if props is not None else None
    if form_prop is not None:
        if getattr(form_prop, "is_set", False):
            return form_prop.value, None
        form_key = getattr(form_prop, "key", None)
        return None, cast("Key | str | None", form_key)
    return getattr(entity, "form", None), None


def _schema_submission_field_ids(schema: object) -> set[str]:
    if not isinstance(schema, list):
        return set()
    field_ids: set[str] = set()
    for definition in schema:
        if not isinstance(definition, dict):
            continue
        field_id = definition.get("id")
        if not isinstance(field_id, str) or not field_id:
            continue
        field_type = definition.get("input") or definition.get("type")
        if not isinstance(field_type, str):
            continue
        if field_type.strip().upper() in SchemaFields.__members__:
            field_ids.add(field_id)
    return field_ids


def _validate_creation_submissions(
    proposal: ReportProposal,
    user: User,
    loaded_by_id: Mapping[str, Entity],
) -> None:
    """Validate create_task/create_page submission field IDs before accepting a plan."""
    actions = proposal.get("actions") or []
    needs_validation = any(
        isinstance(action, dict)
        and action.get("skip") is not True
        and action.get("type") in {"create_task", "create_page"}
        and isinstance(action_data := action.get("data"), dict)
        and "submission" in action_data
        and action_data.get("submission") is not None
        for action in actions
    )
    if not needs_validation:
        return

    # Batch-fetch any unloaded indirect forms attached to referenced models/categories/tasks.
    indirect_form_keys: list[Key | str] = []
    seen_form_keys: set[object] = set()
    for action in actions:
        if not isinstance(action, dict) or action.get("skip") is True:
            continue
        action_type = action.get("type")
        data = action.get("data")
        if not isinstance(data, dict) or action_type not in {"create_task", "create_page"}:
            continue
        if not data.get("submission"):
            continue
        owner_ref = (
            _first_str(data, "model", "model_id", "model_ref", "task", "task_id", "task_ref")
            if action_type == "create_task"
            else _first_str(data, "category", "category_id", "category_ref", "model", "model_id")
        )
        if owner_ref and owner_ref in loaded_by_id:
            loaded_form, form_key = _loaded_or_key_form(loaded_by_id[owner_ref])
            if loaded_form is None and form_key is not None and form_key not in seen_form_keys:
                seen_form_keys.add(form_key)
                indirect_form_keys.append(form_key)

    forms_by_key: dict[object, Entity] = {}
    for entity in loaded_by_id.values():
        if getattr(entity, "entity_kind", None) == "form" and getattr(entity, "key", None) is not None:
            forms_by_key[entity.key] = entity
    if indirect_form_keys:
        fetched = Entities.fetch(*indirect_form_keys, request=Fetch.direct())
        for entity in fetched:
            if entity is not None and getattr(entity, "key", None) is not None:
                forms_by_key[entity.key] = entity

    virtual_forms: dict[str, tuple[str | None, list[dict[str, object]]]] = {}
    updated_existing_forms: dict[str, tuple[str | None, list[dict[str, object]]]] = {}
    virtual_model_forms: dict[str, str | None] = {}
    virtual_category_forms: dict[str, str | None] = {}

    def _resolve_form_target(
        form_ref: str | None,
    ) -> tuple[Entity | None, tuple[str | None, object] | None]:
        if not form_ref:
            return None, None
        action_ref = _strip_proposal_action_ref(form_ref)
        if action_ref and action_ref in virtual_forms:
            return None, virtual_forms[action_ref]
        if form_ref in virtual_forms:
            return None, virtual_forms[form_ref]
        entity = loaded_by_id.get(form_ref)
        if entity is not None and getattr(entity, "entity_kind", None) == "form":
            if form_ref in updated_existing_forms:
                return entity, updated_existing_forms[form_ref]
            entity_id = entity.urlsafe_key if getattr(entity, "key", None) is not None else form_ref
            if entity_id in updated_existing_forms:
                return entity, updated_existing_forms[entity_id]
            return entity, (getattr(entity, "form_type", None), getattr(entity, "schema", []))
        return None, None

    def _resolve_owner_form(
        owner_ref: str | None,
        virtual_map: Mapping[str, str | None],
    ) -> tuple[Entity | None, tuple[str | None, object] | None]:
        if not owner_ref:
            return None, None
        action_ref = _strip_proposal_action_ref(owner_ref)
        lookup_id = action_ref or owner_ref
        if lookup_id in virtual_map:
            return _resolve_form_target(virtual_map[lookup_id])
        owner = loaded_by_id.get(owner_ref)
        if owner is None:
            return None, None
        loaded_form, form_key = _loaded_or_key_form(owner)
        if loaded_form is None and form_key is not None:
            loaded_form = forms_by_key.get(form_key)
        if loaded_form is None or getattr(loaded_form, "entity_kind", None) != "form":
            return None, None
        entity_id = (
            loaded_form.urlsafe_key
            if getattr(loaded_form, "key", None) is not None
            else None
        )
        if entity_id and entity_id in updated_existing_forms:
            return loaded_form, updated_existing_forms[entity_id]
        return loaded_form, (
            getattr(loaded_form, "form_type", None),
            getattr(loaded_form, "schema", []),
        )

    for index, action in enumerate(actions, 1):
        if not isinstance(action, dict) or action.get("skip") is True:
            continue
        action_type = action.get("type")
        data = action.get("data")
        if not isinstance(data, dict):
            continue
        action_id = action.get("id")
        action_label = f"{action_id or index} ({action_type})"

        if action_type == "create_form" and isinstance(action_id, str) and action_id:
            form_type = _first_str(data, "form_type", "form-type")
            raw_schema = data.get("schema")
            if isinstance(raw_schema, list) and form_type in {"page", "task"}:
                normalized_schema = normalize_form_schema(raw_schema, form_type=form_type)
                virtual_forms[action_id] = (form_type, normalized_schema)
            continue

        if action_type == "update_form_schema":
            form_ref = _first_str(data, "form_action", "form")
            operations = data.get("operations")
            if not form_ref or not isinstance(operations, list):
                continue
            action_ref = _strip_proposal_action_ref(form_ref) or form_ref
            if action_ref in virtual_forms:
                v_type, v_schema = virtual_forms[action_ref]
                if v_type in {"page", "task"}:
                    virtual_forms[action_ref] = (
                        v_type,
                        form_schema_updates.apply_operations(v_schema, operations, v_type),
                    )
            else:
                entity = loaded_by_id.get(form_ref)
                if entity is not None and getattr(entity, "entity_kind", None) == "form":
                    e_type = getattr(entity, "form_type", None)
                    e_schema = getattr(entity, "schema", [])
                    if e_type in {"page", "task"} and isinstance(e_schema, list):
                        entity_id = (
                            entity.urlsafe_key
                            if getattr(entity, "key", None) is not None
                            else form_ref
                        )
                        updated_existing_forms[entity_id] = (
                            e_type,
                            form_schema_updates.apply_operations(e_schema, operations, e_type),
                        )
            continue

        if action_type == "create_model_task" and isinstance(action_id, str) and action_id:
            virtual_model_forms[action_id] = _first_str(
                data, "form", "form_id", "form_ref", "form_action"
            )
            continue

        if action_type == "create_category" and isinstance(action_id, str) and action_id:
            virtual_category_forms[action_id] = _first_str(
                data, "form", "form_id", "form_ref", "form_action"
            )
            continue

        if action_type not in {"create_task", "create_page"} or "submission" not in data:
            continue

        submission = data.get("submission")
        if submission is None:
            continue
        if not isinstance(submission, dict):
            raise exceptions.AIException(
                f"Action {action_label} data.submission must be an object."
            )
        if not submission:
            continue

        direct_form_ref = _first_str(data, "form", "form_id", "form_ref", "form_action")
        existing_form, resolved_schema = _resolve_form_target(direct_form_ref)
        if resolved_schema is None:
            if action_type == "create_task":
                model_ref = _first_str(data, "model", "model_id", "model_ref", "model_action")
                existing_form, resolved_schema = _resolve_owner_form(
                    model_ref, virtual_model_forms
                )
                if resolved_schema is None:
                    task_ref = _first_str(data, "task", "task_id", "task_ref")
                    existing_form, resolved_schema = _resolve_owner_form(task_ref, {})
            else:
                category_ref = _first_str(
                    data,
                    "category",
                    "category_id",
                    "category_ref",
                    "category_action",
                    "model",
                    "model_id",
                    "model_action",
                )
                existing_form, resolved_schema = _resolve_owner_form(
                    category_ref, virtual_category_forms
                )

        if existing_form is not None and not existing_form.allowed(Action.VIEW, user=user):
            raise exceptions.AIException(
                f"Action {action_label} cannot submit answers for an inaccessible form."
            )
        if resolved_schema is None:
            raise exceptions.AIException(
                f"Action {action_label} includes data.submission, but no form is attached."
            )
        form_type, schema = resolved_schema
        if action_type == "create_task" and form_type is not None and form_type != "task":
            raise exceptions.AIException(
                f"Action {action_label} requires a task form."
            )
        valid_ids = _schema_submission_field_ids(schema)
        unknown = sorted(key for key in submission if key not in valid_ids)
        if unknown:
            formatted = ", ".join(repr(key) for key in unknown)
            raise exceptions.AIException(
                f"Action {action_label} data.submission contains unknown form field id(s): {formatted}."
            )


def _validate_top_level(proposal):
    if not isinstance(proposal, dict):
        raise exceptions.AIException("Proposal must be a JSON object.")
    unsupported = set(proposal) - {
        "summary",
        "answer_markdown",
        "confidence",
        "issues",
        "actions",
    }
    if unsupported:
        raise exceptions.AIException(
            f"Proposal contains unsupported fields: {', '.join(sorted(unsupported))}"
        )
    try:
        encoded = json.dumps(proposal, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise exceptions.AIException(
            "Proposal must contain valid JSON values."
        ) from error
    if len(encoded) > MAX_PROPOSAL_BYTES:
        raise exceptions.AIException("Proposal is too large.")
    if not isinstance(proposal.get("summary"), str) or not proposal["summary"].strip():
        raise exceptions.AIException("Proposal summary must be a non-empty string.")
    confidence = proposal.get("confidence")
    if (
        not isinstance(confidence, (int, float))
        or isinstance(confidence, bool)
        or not 0 <= confidence <= 1
    ):
        raise exceptions.AIException(
            "Proposal confidence must be a number from 0 to 1."
        )
    actions = proposal.get("actions")
    if not isinstance(actions, list):
        raise exceptions.AIException("Proposal actions must be a list.")
    if len(actions) > MAX_PROPOSAL_ACTIONS:
        raise exceptions.AIException("Proposal contains too many actions.")


def _answer_visible_text(field, value):
    if field == "answer_markdown":
        return strip_tags(render_markdown(value))
    return value


def validate_external_proposal(
    proposal: object, report: AIReport, user: User, *, file_usage: object, instructions: object = None, resolved_references: dict[str, str] | None = None
) -> ReportProposal:
    """Validate an external final proposal without provider repair."""
    _validate_top_level(proposal)
    assert isinstance(proposal, dict)
    proposal = deepcopy(proposal)
    if not report.available:
        raise exceptions.AIException("this plan is no longer available")
    for field in ("summary", "answer_markdown"):
        value = proposal.get(field)
        visible = (
            _answer_visible_text(field, value) if isinstance(value, str) else value
        )
        if isinstance(visible, str) and HASH_REFERENCE_REGEX.search(visible):
            raise exceptions.AIException(
                "Answers must use human names and URLs instead of hash tokens."
            )
    usage = validate_file_usage(
        file_usage,
        report_file_references(report),
        require_organization=not str(
            instructions if instructions is not None else report.instructions or ""
        ).strip(),
    )
    _validate_reference_notation(proposal)
    loaded_by_id = _validate_reference_visibility(proposal, report, user)
    allowed = _external_allowed_report_actions(user)
    resolved_details = {}
    normalized = validate_proposal(
        proposal,
        allowed_actions=allowed,
        allow_pending_submissions=False,
        required_file_refs=[
            item["file"] for item in usage if item["usage"] == "organize"
        ],
        page_image_file_refs=[
            item["file"] for item in usage if item["usage"] == "page_image"
        ],
        document_image_file_refs=[
            item["file"] for item in usage if item["usage"] == "document_image"
        ],
        require_file_summaries=True,
        validate_reference_kinds=True,
        user=user,
        preserve_document_markdown=True,
        resolved_reference_details=resolved_details,
    )
    from ..reporting.schema_updates import prepare_schema_updates

    prepare_schema_updates(normalized, user)
    from ..reporting.entity_updates import prepare_entity_updates
    prepare_entity_updates(normalized, user, loaded_by_id=loaded_by_id)
    from ..reporting.artifact_updates import prepare_artifact_update_actions
    from ..reporting.page_images import prepare_page_image_actions
    from ..reporting.document_images import prepare_document_image_actions

    try:
        prepare_page_image_actions(
            normalized,
            user,
            report=report,
            loaded_by_id=loaded_by_id,
        )
        prepare_document_image_actions(
            normalized,
            user,
            report=report,
            loaded_by_id=loaded_by_id,
        )
        prepare_artifact_update_actions(
            normalized,
            user,
            loaded_by_id=loaded_by_id,
        )
    except exceptions.ValidationError as error:
        raise exceptions.AIException(str(error)) from error
    _validate_creation_submissions(normalized, user, loaded_by_id)
    validate_artifact_proposal_size(normalized)
    if resolved_references is not None:
        resolved_references.update(
            {
                item["id"]: f"hash:{entity_hash}"
                for entity_hash, item in resolved_details.items()
                if isinstance(item, dict) and item.get("id")
            }
        )
    return normalized
