"""Reference normalization helpers for AI report proposals."""

from typing import TypeGuard

from ..contracts.actions import (
    ENTITY_UPDATE_RELATION_FIELDS,
    REPORT_ACTION_DATA_CONTRACTS,
    UPDATE_TARGETS,
)

_REFERENCE_ROOT_KEYS = frozenset({
    "assigned_to",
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
})
_NOTE_REFERENCE_ACTIONS = frozenset({"update_note", "delete_note"})
_AMBIGUOUS_REFERENCE_KEYS = frozenset({"note", "note_action", "note_id", "note_ref"})


def _contract_reference_fields(action_type: str) -> frozenset[str]:
    contract = REPORT_ACTION_DATA_CONTRACTS.get(action_type)
    if not contract:
        return frozenset()
    allowed: set[str] = set()
    for field in contract.get("fields", ()):
        if not isinstance(field, str):
            continue
        if field in _REFERENCE_ROOT_KEYS:
            allowed.update((field, f"{field}_action", f"{field}_id", f"{field}_ref"))
            if field == "file":
                allowed.update(("files", "file_ids", "file_refs"))
        elif field.endswith("_action"):
            allowed.add(field)
        elif field == "note" and action_type in _NOTE_REFERENCE_ACTIONS:
            allowed.update(("note", "note_action", "note_id", "note_ref"))
    return frozenset(allowed)


_ACTION_REFERENCE_FIELDS: dict[str, frozenset[str]] = {
    action_type: _contract_reference_fields(action_type)
    for action_type in REPORT_ACTION_DATA_CONTRACTS
}
_DEFAULT_REFERENCE_KEYS: frozenset[str] = (
    frozenset().union(*_ACTION_REFERENCE_FIELDS.values(), ENTITY_UPDATE_RELATION_FIELDS)
    - _AMBIGUOUS_REFERENCE_KEYS
)


def _proposal_file_refs(data):
    refs = []
    for key in ("file", "file_id", "file_ref"):
        if data.get(key):
            refs.append(data[key])
    files = data.get("files") or data.get("file_ids") or data.get("file_refs") or []
    if isinstance(files, str):
        refs.append(files)
    elif isinstance(files, list):
        refs.extend(value for value in files if value)
    return refs


def _referenced_action_ids(action):
    yield from _explicit_dependency_ids(action)
    data = action.get("data") or {}
    action_type = action.get("type")
    yield from _data_action_references(
        data,
        action_type=action_type if isinstance(action_type, str) else None,
    )


def _explicit_dependency_ids(action):
    dependencies = action.get("depends_on") or []
    if isinstance(dependencies, str) or not isinstance(dependencies, list):
        dependencies = [dependencies]

    for dependency in dependencies:
        if isinstance(dependency, str):
            yield _strip_action_reference(dependency)


def _strip_action_reference(value):
    if value.startswith("$"):
        return value[1:]
    if value.startswith("action:"):
        return value.split(":", 1)[1]
    return value


def _data_action_reference(data, root):
    value = data.get(f"{root}_action")
    if isinstance(value, str) and value:
        return _strip_action_reference(value)

    value = data.get(root)
    if isinstance(value, dict) and isinstance(value.get("action"), str):
        return _strip_action_reference(value["action"])
    if isinstance(value, str) and value.startswith(("$", "action:")):
        return _strip_action_reference(value)
    return None


def _first_data_reference(data, *keys):
    for key in keys:
        for candidate in (key, f"{key}_id", f"{key}_ref", f"{key}_action"):
            value = data.get(candidate)
            if value:
                return value
    return None


def _has_form_reference_or_label(data):
    if _first_data_reference(data, "form"):
        return True
    return any(
        bool(data.get(key)) for key in ("form_name", "form_display", "form_label")
    )


def _proposal_string(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip())


def _data_action_references(
    value: object,
    key: str | None = None,
    *,
    action_type: str | None = None,
):
    allowed_fields = (
        _ACTION_REFERENCE_FIELDS.get(action_type, frozenset())
        if action_type is not None
        else _DEFAULT_REFERENCE_KEYS
    )
    scan_changes = action_type in UPDATE_TARGETS or action_type is None

    if key is None:
        if not isinstance(value, dict):
            return
        for child_key, child in value.items():
            if child_key == "changes" and scan_changes:
                if isinstance(child, dict):
                    for rel_key, rel_val in child.items():
                        if rel_key in ENTITY_UPDATE_RELATION_FIELDS:
                            yield from _scan_reference_value(rel_val, rel_key)
            elif child_key in allowed_fields:
                yield from _scan_reference_value(child, child_key)
        return

    if key == "changes" and scan_changes:
        if isinstance(value, dict):
            for rel_key, rel_val in value.items():
                if rel_key in ENTITY_UPDATE_RELATION_FIELDS:
                    yield from _scan_reference_value(rel_val, rel_key)
        return
    if key not in allowed_fields:
        return
    yield from _scan_reference_value(value, key)


def _scan_reference_value(value: object, key: str):
    if isinstance(value, dict):
        action = value.get("action")
        if isinstance(action, str) and action:
            yield _strip_action_reference(action)
        for child_key, child in value.items():
            if child_key == "action":
                continue
            if child_key in {"id", "key", "ref"} or child_key.endswith("_action"):
                yield from _scan_reference_value(child, child_key)
    elif isinstance(value, list):
        for child in value:
            yield from _scan_reference_value(child, key)
    elif isinstance(value, str) and (
        value.startswith("$")
        or value.startswith("action:")
        or key.endswith("_action")
    ):
        yield _strip_action_reference(value)
