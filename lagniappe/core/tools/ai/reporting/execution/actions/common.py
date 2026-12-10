"""Small shared validation and entity-value helpers for report actions."""

from lagniappe.core import exceptions
from lagniappe.core.definitions import Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import get as database_get

from ...proposals.references import _first_data_reference as _first_data_reference

TASK_FORM_TYPE_ERROR = "Create task actions require a task form."
PAGE_FORM_TYPE_ERROR = "Add form to page actions require a page form."


def _require_allowed(allowed, message):
    if not allowed:
        raise exceptions.ValidationError(message)


def _data(action):
    data = action.get("data") or {}
    if not isinstance(data, dict):
        raise exceptions.ValidationError("Action data must be an object.")
    return data


def _prepared_output_key(
    context,
    *,
    record=None,
    suffix="",
    record_key="output_key",
):
    context = context or {}
    record = record if record is not None else (context.get("action_record") or {})
    identity = record.get("idempotency_key")
    cache_key = f"{identity}{suffix}" if suffix else identity
    key = context.get("prepared_keys", {}).get(cache_key)
    if key is None and record.get(record_key):
        key = database_get.datastore_key(record[record_key])
    return key


def _store_prepared_key(
    context,
    record,
    key,
    *,
    suffix="",
    record_key="output_key",
):
    record[record_key] = database_get.urlsafe_key(key)
    identity = record["idempotency_key"]
    cache_key = f"{identity}{suffix}" if suffix else identity
    context.setdefault("prepared_keys", {})[cache_key] = key


def _normalized_lookup_name(value):
    return " ".join(str(value or "").strip().casefold().split())


def _unique_entities(entities):
    unique = []
    seen = set()
    for entity in entities:
        if entity is None:
            continue
        key = getattr(entity, "key", None) or id(entity)
        if key in seen:
            continue
        seen.add(key)
        unique.append(entity)
    return unique


def _category_form(category):
    if category is None:
        return None

    form_property = getattr(getattr(category, "properties", None), "form", None)
    if form_property is not None and getattr(form_property, "is_set", False):
        form = form_property.value
        if form is not None:
            return form

    form = getattr(category, "form", None)
    if form is not None:
        return form

    form_key = _stored_relation_key(category, "form")
    if not form_key:
        return None

    form = Entities.fetch_one(form_key, request=Fetch.direct())
    return form if isinstance(form, Entities.FORM) else None


def _safe_entity_relation(entity, name):
    try:
        return getattr(entity, name, None)
    except Exception:
        return None


def _require_form_type(form, expected_type, message):
    if form is None:
        return
    form_type = getattr(form, "form_type", None)
    if form_type and form_type != expected_type:
        raise exceptions.ValidationError(message)


def _stored_relation_key(entity, name):
    relation = getattr(getattr(entity, "properties", None), name, None)
    if relation is not None:
        try:
            key = relation.key
        except Exception:
            key = None
        if key:
            return key

    db = getattr(entity, "db", None)
    if isinstance(db, dict):
        return db.get(name)
    return None


def _unique_values(values):
    unique = []
    seen = set()
    for value in values:
        key = value if isinstance(value, (str, int, float, tuple)) else id(value)
        if key in seen:
            continue
        seen.add(key)
        unique.append(value)
    return unique
