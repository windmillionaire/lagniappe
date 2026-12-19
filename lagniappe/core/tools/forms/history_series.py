"""Compact cross-generation series builder for Expanded Task History & Charts.

Reads raw Datastore ``TaskHistory`` rows via a single bounded query (no
``Fetch.nested()`` or ``File`` hydration), optionally includes a recurring
task's live completed occurrence (tagged ``current: True``), and unifies
unchanged form fields across generations by ``(form_key, field_id, ordering)``
so evolving a form over time never breaks longitudinal summaries or trendlines.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Literal, TypedDict, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ...definitions import Fetch
from ...entities import Entities
from ..database import get as database_get
from ..database import task_history as history_db
from .definitions import FormIdentity, original_completion, resolve_form_generations

if TYPE_CHECKING:
    from google.cloud.datastore import Key

    from ...entities.form import Form
    from ...entities.history import FormHistory
    from ...entities.task import Task
    from ...properties.base_schema import FieldDefinition


type ColumnOrdering = Literal[
    "numeric",
    "boolean",
    "date",
    "time",
    "lexical",
    "categorical",
    "exists",
]


class HistorySeriesColumn(TypedDict):
    id: str
    field_id: str
    title: str
    ordering: ColumnOrdering
    kind: Literal["builtin", "form"]
    field_type: str
    selected: bool
    generations: list[int]
    form_key: str | None


class HistorySeriesGeneration(TypedDict):
    form_key: str | None
    form_name: str | None
    generation: int
    count: int


class HistorySeriesRow(TypedDict):
    key: str
    current: bool
    can_inspect: bool
    has_form: bool
    generation: int
    completed_on: int | None
    completed_date: str | None
    completed_display: str
    completed_by: str
    name: str
    description: str
    files: int
    values: dict[str, object]


class TaskHistorySeriesPayload(TypedDict):
    task: dict[str, object]
    total: int
    loaded: int
    truncated: bool
    limit: int
    has_current: bool
    timezone: str
    columns: list[HistorySeriesColumn]
    generations: list[HistorySeriesGeneration]
    rows: list[HistorySeriesRow]
    etag: str


_DEFAULT_FORM_COLUMNS = 5


def _resolve_zone(timezone_name: str | None) -> tuple[ZoneInfo | UTC.__class__, str]:
    if timezone_name:
        try:
            return ZoneInfo(timezone_name), timezone_name
        except ZoneInfoNotFoundError:
            pass
    return UTC, "UTC"


def _normalize_timestamp(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    return None


def _format_completed_display(dt: datetime | None, tz: ZoneInfo | object) -> tuple[int | None, str | None, str]:
    if dt is None:
        return None, None, "—"
    epoch_seconds = int(dt.timestamp())
    local_dt = dt.astimezone(cast("ZoneInfo", tz))
    iso_date = local_dt.strftime("%Y-%m-%d")
    display = f"{local_dt.strftime('%b')} {local_dt.day}, {local_dt.year}"
    return epoch_seconds, iso_date, display


def _parse_raw_submission(raw: object) -> dict[str, object]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return {}
        if isinstance(parsed, dict):
            return parsed
    return {}


def _field_ordering(field: FieldDefinition) -> tuple[ColumnOrdering | None, str]:
    """Map a durable form schema definition to its ColumnOrdering + field_type."""
    field_type = str(field.get("type") or "").strip().lower()
    if field_type == "html":
        return None, "html"
    if field_type == "input":
        input_type = str(field.get("input") or "text").strip().lower()
        if input_type == "number":
            return "numeric", "number"
        if input_type == "date":
            return "date", "date"
        if input_type == "time":
            return "time", "time"
        return "lexical", input_type or "text"
    if field_type == "checkbox":
        return "boolean", "checkbox"
    if field_type in {"select", "radio"}:
        return "categorical", field_type
    if field_type in {"link", "bookmark"}:
        return "lexical", field_type
    if field_type in {"textarea", "table", "todo", "location", "signature", "status"}:
        return "exists", field_type
    return None, field_type


def _option_label_map(field: FieldDefinition) -> dict[str, str]:
    options = field.get("options")
    if not isinstance(options, list):
        return {}
    labels: dict[str, str] = {}
    for option in options:
        if not isinstance(option, dict):
            continue
        raw_val = option.get("value")
        raw_label = option.get("label")
        if raw_val is None:
            continue
        key = str(raw_val)
        label = str(raw_label).strip() if raw_label is not None else key
        labels[key] = label or key
    return labels


def _normalize_numeric(value: object) -> int | float | None:
    if isinstance(value, bool) or value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            parsed = float(stripped)
        except ValueError:
            return None
        if not math.isfinite(parsed):
            return None
        return int(parsed) if parsed.is_integer() and "." not in stripped else parsed
    return None


def _normalize_date_value(value: object) -> str | None:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        return stripped[:10] if len(stripped) >= 10 and stripped[4] == "-" else stripped
    return None


def _normalize_time_value(value: object) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


def _normalize_categorical(
    value: object, option_labels: Mapping[str, str]
) -> str | list[str] | None:
    if value is None or value == "":
        return None
    if isinstance(value, list):
        resolved: list[str] = []
        for item in value:
            if item is None:
                continue
            token = str(item).strip()
            if not token:
                continue
            resolved.append(option_labels.get(token, token))
        return resolved or None
    if isinstance(value, dict):
        keys = [str(k).strip() for k in value if str(k).strip()]
        return keys or None
    token = str(value).strip()
    if not token:
        return None
    return option_labels.get(token, token)


def _normalize_lexical(
    value: object, field_type: str, link_names: Mapping[str, str]
) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, dict):
        if field_type == "link":
            name = value.get("name") or value.get("title") or value.get("label")
            if isinstance(name, str) and name.strip():
                return name.strip()
            key_ref = value.get("key")
            if isinstance(key_ref, str) and key_ref in link_names:
                return link_names[key_ref]
            url = value.get("url") or value.get("href")
            if isinstance(url, str) and url.strip():
                return url.strip()
            return None
        if field_type == "bookmark":
            title = value.get("title") or value.get("name") or value.get("url")
            if isinstance(title, str) and title.strip():
                return title.strip()
            return None
        return None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        if field_type == "link" and stripped in link_names:
            return link_names[stripped]
        return stripped
    return str(value).strip() or None


def _normalize_exists(value: object, field_type: str) -> str | bool | None:
    if value is None or value == "" or value is False:
        return None
    if field_type == "textarea" and isinstance(value, str):
        stripped = " ".join(value.split())
        if not stripped:
            return None
        return stripped if len(stripped) <= 120 else f"{stripped[:117]}…"
    if field_type == "table":
        rows = value.get("rows") if isinstance(value, dict) else value
        if isinstance(rows, list) and rows:
            count = len(rows)
            return f"{count} row" if count == 1 else f"{count} rows"
        return None
    if field_type == "todo":
        items = value.get("items") if isinstance(value, dict) else value
        if isinstance(items, list) and items:
            done = sum(
                1
                for item in items
                if isinstance(item, dict) and bool(item.get("completed") or item.get("checked"))
            )
            return f"{done}/{len(items)} done"
        return None
    if field_type == "location" and isinstance(value, dict):
        label = (
            value.get("name")
            or value.get("formatted_address")
            or value.get("address")
            or value.get("label")
        )
        if isinstance(label, str) and label.strip():
            return label.strip()
        return True if value else None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    if isinstance(value, (list, dict)):
        return True if value else None
    return True


def _normalize_field_value(
    raw_value: object,
    ordering: ColumnOrdering,
    field_type: str,
    option_labels: Mapping[str, str],
    link_names: Mapping[str, str],
) -> object:
    if raw_value is None:
        return None
    if ordering == "numeric":
        return _normalize_numeric(raw_value)
    if ordering == "boolean":
        return raw_value if isinstance(raw_value, bool) else None
    if ordering == "date":
        return _normalize_date_value(raw_value)
    if ordering == "time":
        return _normalize_time_value(raw_value)
    if ordering == "categorical":
        return _normalize_categorical(raw_value, option_labels)
    if ordering == "lexical":
        return _normalize_lexical(raw_value, field_type, link_names)
    if ordering == "exists":
        return _normalize_exists(raw_value, field_type)
    return None


def _collect_internal_link_keys(
    submissions: Sequence[tuple[dict[str, object], Mapping[str, FieldDefinition]]],
) -> set[str]:
    encoded_keys: set[str] = set()
    for values, schema_by_id in submissions:
        for field_id, raw_val in values.items():
            defn = schema_by_id.get(field_id)
            if not defn or defn.get("type") != "link" or defn.get("location") != "in":
                continue
            candidate: str | None = None
            if isinstance(raw_val, str) and raw_val.strip():
                candidate = raw_val.strip()
            elif isinstance(raw_val, dict):
                if raw_val.get("name") or raw_val.get("title"):
                    continue
                if isinstance(raw_val.get("key"), str) and raw_val["key"].strip():
                    candidate = raw_val["key"].strip()
            if candidate:
                encoded_keys.add(candidate)
    return encoded_keys


def _resolve_entity_names(raw_keys: Sequence[Key]) -> dict[Key, str]:
    if not raw_keys:
        return {}
    unique_keys = list(dict.fromkeys(raw_keys))
    fetched = database_get.entities(*unique_keys)
    names: dict[Key, str] = {}
    for entity in fetched:
        if entity is None or entity.key is None:
            continue
        name = entity.get("name")
        if isinstance(name, str) and name.strip():
            names[entity.key] = name.strip()
    return names


def _resolve_encoded_link_names(encoded_keys: set[str]) -> dict[str, str]:
    if not encoded_keys:
        return {}
    decoded: dict[Key, str] = {}
    for token in encoded_keys:
        try:
            key = database_get.datastore_key(token)
        except Exception:
            continue
        if key is not None:
            decoded[key] = token
    if not decoded:
        return {}
    by_key = _resolve_entity_names(list(decoded.keys()))
    return {
        decoded[key]: name
        for key, name in by_key.items()
        if key in decoded
    }


def build_task_history_series(
    task: Task,
    *,
    limit: int = history_db.SERIES_MAX_LIMIT,
    user_timezone: str | None = None,
    can_edit: bool = False,
) -> TaskHistorySeriesPayload:
    """Assemble the compact JSON payload for ``GET /tasks/<key>/history/data``."""
    tz, tz_name = _resolve_zone(user_timezone)
    bounded_limit = max(1, min(int(limit), history_db.SERIES_MAX_LIMIT))

    if task.key is not None:
        raw_history_rows, raw_total, truncated = history_db.fetch_series_rows(
            task.key, limit=bounded_limit
        )
    else:
        raw_history_rows, raw_total, truncated = [], 0, False

    # Prepare raw row records (current live completed occurrence + archived snapshots).
    type EntrySpec = tuple[
        str,  # key (urlsafe)
        bool,  # current
        bool,  # can_inspect
        datetime | None,  # completed_on
        datetime | None,  # created
        Key | None,  # completed_by key
        str,  # name
        str,  # description
        int,  # files count
        Key | None,  # form_key
        int,  # generation
        dict[str, object],  # submission dict
    ]

    entries: list[EntrySpec] = []
    has_current = False

    if task.completed and task.urlsafe_key:
        completion = original_completion(task)
        current_dt = _normalize_timestamp(
            task.db.get("completed_on") or task.modified or task.created
        )
        current_created = _normalize_timestamp(task.created)
        current_by = cast("Key | None", task.db.get("completed_by"))
        current_files = task.db.get("files")
        current_file_count = len(current_files) if isinstance(current_files, list) else 0
        entries.append(
            (
                task.urlsafe_key,
                True,
                can_edit,
                current_dt,
                current_created,
                current_by,
                str(task.name or ""),
                str(task.description or ""),
                current_file_count,
                completion["form_key"],
                completion["generation"],
                dict(completion["submission"]),
            )
        )
        has_current = True

    for row in raw_history_rows:
        if row.key is None:
            continue
        row_key = database_get.urlsafe_key(row.key)
        if not row_key:
            continue
        row_completed = _normalize_timestamp(row.get("completed_on"))
        row_created = _normalize_timestamp(row.get("created"))
        row_by = cast("Key | None", row.get("completed_by"))
        row_files = row.get("files")
        file_count = len(row_files) if isinstance(row_files, list) else 0
        form_key = cast("Key | None", row.get("form"))
        generation = int(row.get("generation", 0) or 0)
        submission = _parse_raw_submission(row.get("submission"))
        entries.append(
            (
                row_key,
                False,
                True,
                row_completed or row_created,
                row_created,
                row_by,
                str(row.get("name") or task.name or ""),
                str(row.get("description") or ""),
                file_count,
                form_key,
                generation,
                submission,
            )
        )

    # Keep current completion ahead of archived entries of the same timestamp,
    # while ordering everything newest-first.
    entries.sort(
        key=lambda item: (
            history_db.sort_key(item[3], item[4]),
            1 if item[1] else 0,
        ),
        reverse=True,
    )

    # Batch-resolve all distinct (form_key, generation) definitions once.
    identities: set[FormIdentity] = set()
    current_task_form_key = task.properties.form.key
    live_form: Form | None = None
    if current_task_form_key is not None:
        if getattr(task.properties.form, "is_set", False):
            live_form = task.form
        else:
            fetched_live = Entities.fetch_one(current_task_form_key, request=Fetch.root())
            if fetched_live is not None and getattr(fetched_live, "entity_kind", None) == "form":
                live_form = cast("Form", fetched_live)
    current_task_form_gen = (
        getattr(live_form, "generation", 0) or 0 if live_form is not None else 0
    )
    if current_task_form_key is not None:
        identities.add((current_task_form_key, current_task_form_gen))
    for entry in entries:
        if entry[9] is not None:
            identities.add((entry[9], entry[10]))

    resolved_defs: dict[FormIdentity, Form | FormHistory | None] = (
        resolve_form_generations(identities) if identities else {}
    )
    if live_form is not None and current_task_form_key is not None:
        resolved_defs[(current_task_form_key, current_task_form_gen)] = live_form

    # Batch-resolve completed_by display names and internal link names.
    completed_by_keys = [entry[5] for entry in entries if entry[5] is not None]
    completed_by_names = _resolve_entity_names(completed_by_keys)

    schema_lookup_by_identity: dict[FormIdentity, dict[str, FieldDefinition]] = {}
    for identity, source in resolved_defs.items():
        if source is None:
            continue
        schema_lookup_by_identity[identity] = {
            str(field["id"]): field
            for field in source.schema
            if isinstance(field, dict) and isinstance(field.get("id"), str)
        }

    submissions_with_schemas = [
        (entry[11], schema_lookup_by_identity.get((entry[9], entry[10]), {}))
        for entry in entries
        if entry[11] and entry[9] is not None
    ]
    link_names = _resolve_encoded_link_names(
        _collect_internal_link_keys(submissions_with_schemas)
    )

    # Determine primary form_key (newest entry's form or current task form).
    primary_form_key: Key | None = current_task_form_key
    if primary_form_key is None:
        for entry in entries:
            if entry[9] is not None:
                primary_form_key = entry[9]
                break

    # Walk form definitions newest-first to unify columns by (form_key, field_id, ordering).
    # Latest generation's title and option labels win; older compatible generations merge in.
    ordered_identities = sorted(
        (identity for identity in resolved_defs if resolved_defs[identity] is not None),
        key=lambda item: (
            1 if item[0] == primary_form_key else 0,
            item[1],
            database_get.urlsafe_key(item[0]) or "",
        ),
        reverse=True,
    )

    # Track per-column unification state.
    # unify_key = (form_key_urlsafe, field_id, ordering) -> column_id
    unify_to_col_id: dict[tuple[str | None, str, ColumnOrdering], str] = {}
    used_col_ids: set[str] = {"completed_on", "completed_by", "name", "description", "files"}
    form_columns: list[HistorySeriesColumn] = []
    col_by_id: dict[str, HistorySeriesColumn] = {}
    col_option_labels: dict[str, dict[str, str]] = {}
    col_field_type: dict[str, str] = {}

    for identity in ordered_identities:
        source = resolved_defs[identity]
        if source is None:
            continue
        form_key, generation = identity
        form_key_str = database_get.urlsafe_key(form_key) if form_key is not None else None
        for field in source.schema:
            if not isinstance(field, dict):
                continue
            field_id = field.get("id")
            if not isinstance(field_id, str) or not field_id:
                continue
            ordering, field_type = _field_ordering(field)
            if ordering is None:
                continue

            unify_key = (form_key_str, field_id, ordering)
            existing_col_id = unify_to_col_id.get(unify_key)
            if existing_col_id is not None:
                col = col_by_id[existing_col_id]
                if generation not in col["generations"]:
                    col["generations"].append(generation)
                # Merge older option labels without overwriting newer labels.
                for opt_val, opt_label in _option_label_map(field).items():
                    col_option_labels[existing_col_id].setdefault(opt_val, opt_label)
                continue

            # Assign stable column id (prefer raw field_id; suffix only on type/form collision).
            col_id = field_id
            title = str(field.get("title") or field_id).strip() or field_id
            if col_id in used_col_ids:
                col_id = f"{field_id}__g{generation}"
                suffix_index = 2
                while col_id in used_col_ids:
                    col_id = f"{field_id}__g{generation}_{suffix_index}"
                    suffix_index += 1
                title = f"{title} (v{generation})"
            used_col_ids.add(col_id)

            col: HistorySeriesColumn = {
                "id": col_id,
                "field_id": field_id,
                "title": title,
                "ordering": ordering,
                "kind": "form",
                "field_type": field_type,
                "selected": len(form_columns) < _DEFAULT_FORM_COLUMNS,
                "generations": [generation],
                "form_key": form_key_str,
            }
            unify_to_col_id[unify_key] = col_id
            form_columns.append(col)
            col_by_id[col_id] = col
            col_option_labels[col_id] = _option_label_map(field)
            col_field_type[col_id] = field_type

    for col in form_columns:
        col["generations"].sort()

    has_form_columns = len(form_columns) > 0
    builtin_columns: list[HistorySeriesColumn] = [
        {
            "id": "completed_on",
            "field_id": "completed_on",
            "title": "Completed",
            "ordering": "date",
            "kind": "builtin",
            "field_type": "date",
            "selected": True,
            "generations": [],
            "form_key": None,
        },
    ]
    trailing_builtins: list[HistorySeriesColumn] = [
        {
            "id": "completed_by",
            "field_id": "completed_by",
            "title": "Completed By",
            "ordering": "categorical",
            "kind": "builtin",
            "field_type": "user",
            "selected": not has_form_columns,
            "generations": [],
            "form_key": None,
        },
        {
            "id": "name",
            "field_id": "name",
            "title": "Name",
            "ordering": "lexical",
            "kind": "builtin",
            "field_type": "text",
            "selected": not has_form_columns,
            "generations": [],
            "form_key": None,
        },
        {
            "id": "description",
            "field_id": "description",
            "title": "Description",
            "ordering": "exists",
            "kind": "builtin",
            "field_type": "textarea",
            "selected": not has_form_columns,
            "generations": [],
            "form_key": None,
        },
        {
            "id": "files",
            "field_id": "files",
            "title": "Files",
            "ordering": "numeric",
            "kind": "builtin",
            "field_type": "number",
            "selected": False,
            "generations": [],
            "form_key": None,
        },
    ]
    columns = [*builtin_columns, *form_columns, *trailing_builtins]

    # Build compact rows and generation summary counts.
    generation_counts: dict[FormIdentity, int] = {}
    rows: list[HistorySeriesRow] = []

    for entry in entries:
        (
            entry_key,
            is_current,
            can_inspect,
            completed_dt,
            _created_dt,
            completed_by_key,
            name,
            description,
            file_count,
            form_key,
            generation,
            submission,
        ) = entry

        identity: FormIdentity = (form_key, generation)
        if form_key is not None:
            generation_counts[identity] = generation_counts.get(identity, 0) + 1

        epoch_seconds, iso_date, display_date = _format_completed_display(completed_dt, tz)
        completed_by_name = (
            completed_by_names.get(completed_by_key, "") if completed_by_key else ""
        )

        schema_by_id = schema_lookup_by_identity.get(identity, {})
        form_key_str = database_get.urlsafe_key(form_key) if form_key is not None else None
        normalized_values: dict[str, object] = {}

        for field_id, raw_val in submission.items():
            defn = schema_by_id.get(field_id)
            if defn is None:
                continue
            ordering, field_type = _field_ordering(defn)
            if ordering is None:
                continue
            col_id = unify_to_col_id.get((form_key_str, field_id, ordering))
            if col_id is None:
                continue
            normalized = _normalize_field_value(
                raw_val,
                ordering,
                col_field_type.get(col_id, field_type),
                col_option_labels.get(col_id, {}),
                link_names,
            )
            if normalized is not None:
                normalized_values[col_id] = normalized

        rows.append(
            {
                "key": entry_key,
                "current": is_current,
                "can_inspect": can_inspect,
                "has_form": form_key is not None,
                "generation": generation,
                "completed_on": epoch_seconds,
                "completed_date": iso_date,
                "completed_display": display_date,
                "completed_by": completed_by_name,
                "name": name,
                "description": description,
                "files": file_count,
                "values": normalized_values,
            }
        )

    generations_meta: list[HistorySeriesGeneration] = []
    for identity, count in sorted(
        generation_counts.items(),
        key=lambda pair: (pair[0][1], pair[1]),
        reverse=True,
    ):
        source = resolved_defs.get(identity)
        generations_meta.append(
            {
                "form_key": database_get.urlsafe_key(identity[0]) if identity[0] else None,
                "form_name": getattr(source, "name", None) if source else None,
                "generation": identity[1],
                "count": count,
            }
        )

    total_count = raw_total + (1 if has_current else 0)
    latest_row = rows[0] if rows else None
    etag_source = json.dumps(
        {
            "task": task.urlsafe_key,
            "total": total_count,
            "loaded": len(rows),
            "truncated": truncated,
            "has_current": has_current,
            "latest_key": latest_row["key"] if latest_row else None,
            "latest_ts": latest_row["completed_on"] if latest_row else None,
            "task_mod": task.modified.isoformat() if task.modified else None,
            "form_gen": current_task_form_gen,
            "cols": [(c["id"], c["title"], c["ordering"], c["generations"]) for c in columns],
            "tz": tz_name,
            "can_edit": can_edit,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    etag = hashlib.sha256(etag_source.encode("utf-8")).hexdigest()[:24]

    return {
        "task": {
            "key": task.urlsafe_key,
            "hash": task.hash,
            "name": task.name,
            "completed": bool(task.completed),
        },
        "total": total_count,
        "loaded": len(rows),
        "truncated": truncated,
        "limit": bounded_limit,
        "has_current": has_current,
        "timezone": tz_name,
        "columns": columns,
        "generations": generations_meta,
        "rows": rows,
        "etag": etag,
    }
