"""Saved Filter impact inspection and automatic cleanup for Form schema migrations."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
import json
from typing import TYPE_CHECKING, Literal

from ...definitions import Action, Fetch, MutationOperation
from ...entities import Entities
from ...exceptions import MutationConflict
from ...mutations import execute_mutation
from ...mutations.base import MutationPlanBuilder
from ..database import get as database_get
from ..filters.contract import (
    FilterContractError,
    parse_filter_request,
    source_matches_id,
)
from .conversions import CHOICE, _columns, _options, field_kind

if TYPE_CHECKING:
    from google.cloud.datastore import Key

    from ...entities.category import Category
    from ...entities.filter import Filter
    from ...entities.form import Form
    from ...entities.project import Project
    from ...entities.user import User
    from ...properties.base_schema import FieldDefinition


@dataclass(frozen=True)
class SavedFilterMigrationPlan:
    saved_filter: Filter
    action: Literal["unchanged", "update", "delete"]
    updated_contract: dict[str, object] | None = None
    dropped_fields: tuple[str, ...] = field(default_factory=tuple)
    pruned_options: tuple[str, ...] = field(default_factory=tuple)


def _schema_field_map(
    schema: Sequence[FieldDefinition],
) -> dict[str, FieldDefinition]:
    """Return a flat map of top-level fields and Table sub-columns by ID."""
    fields: dict[str, FieldDefinition] = {}
    for entry in schema:
        field_id = entry.get("id")
        if isinstance(field_id, str) and field_id:
            fields[field_id] = entry
        if entry.get("type") == "table":
            for column in _columns(entry):
                col_id = column.get("id")
                if isinstance(col_id, str) and col_id:
                    fields[col_id] = column
    return fields


def _field_label(field_def: Mapping[str, object] | None, fallback: str) -> str:
    if not field_def:
        return fallback
    title = field_def.get("title") or field_def.get("label")
    return str(title).strip() if title else fallback


def _option_label_map(field_def: Mapping[str, object] | None) -> dict[str, str]:
    if not field_def:
        return {}
    return {
        str(opt["value"]): str(opt.get("label") or opt["value"])
        for opt in _options(field_def)
        if opt.get("value") is not None
    }


def _stored_contract_conditions(saved_filter: Filter) -> list[dict[str, object]] | None:
    raw = saved_filter.db.get("definitions")
    if not raw:
        return []
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, json.JSONDecodeError):
        return None
    try:
        if isinstance(parsed, dict):
            contract = parse_filter_request(json.dumps(parsed), [])
        elif isinstance(parsed, list):
            contract = parse_filter_request(
                None,
                [json.dumps(item) for item in parsed],
            )
        else:
            return None
    except FilterContractError:
        return None
    if not isinstance(contract, dict):
        return None
    raw_conditions = contract.get("conditions", [])
    if not isinstance(raw_conditions, list):
        return None
    return [deepcopy(cond) for cond in raw_conditions if isinstance(cond, dict)]


def evaluate_filter_for_schema(
    saved_filter: Filter,
    form: Form,
    target_schema: Sequence[FieldDefinition],
    *,
    source_schema: Sequence[FieldDefinition] | None = None,
) -> SavedFilterMigrationPlan:
    """Compute how a breaking Form schema edit affects one Saved Filter."""
    conditions = _stored_contract_conditions(saved_filter)
    if conditions is None:
        return SavedFilterMigrationPlan(saved_filter=saved_filter, action="unchanged")

    old_fields = _schema_field_map(
        source_schema if source_schema is not None else (form.schema or [])
    )
    new_fields = _schema_field_map(target_schema)

    next_conditions: list[dict[str, object]] = []
    dropped_fields: list[str] = []
    pruned_options: list[str] = []
    changed = False

    for cond in conditions:
        if not source_matches_id(form, cond.get("source_id")):
            next_conditions.append(cond)
            continue

        field_id = str(cond.get("field") or "")
        source_field = old_fields.get(field_id)
        target_field = new_fields.get(field_id)
        label = _field_label(source_field or target_field, field_id)

        if target_field is None:
            changed = True
            if label not in dropped_fields:
                dropped_fields.append(label)
            continue

        before_kind = field_kind(source_field) if source_field else None
        after_kind = field_kind(target_field)
        if before_kind != after_kind and not (
            before_kind in CHOICE and after_kind in CHOICE
        ):
            changed = True
            if label not in dropped_fields:
                dropped_fields.append(label)
            continue

        if after_kind in CHOICE:
            allowed_values = {
                str(opt["value"])
                for opt in _options(target_field)
                if opt.get("value") is not None
            }
            raw_values = cond.get("values")
            if isinstance(raw_values, list):
                kept = [v for v in raw_values if str(v) in allowed_values]
                removed = [v for v in raw_values if str(v) not in allowed_values]
                if removed:
                    changed = True
                    option_labels = _option_label_map(source_field)
                    removed_names = [
                        option_labels.get(str(v), str(v)) for v in removed
                    ]
                    if not kept:
                        if label not in dropped_fields:
                            dropped_fields.append(label)
                        continue
                    cond = {**cond, "values": kept}
                    pruned_options.append(f"{label} ({', '.join(removed_names)})")

        next_conditions.append(cond)

    if not changed:
        return SavedFilterMigrationPlan(saved_filter=saved_filter, action="unchanged")

    if not next_conditions:
        return SavedFilterMigrationPlan(
            saved_filter=saved_filter,
            action="delete",
            updated_contract=None,
            dropped_fields=tuple(dropped_fields),
            pruned_options=tuple(pruned_options),
        )

    return SavedFilterMigrationPlan(
        saved_filter=saved_filter,
        action="update",
        updated_contract={"version": 1, "conditions": next_conditions},
        dropped_fields=tuple(dropped_fields),
        pruned_options=tuple(pruned_options),
    )


def _load_referencing_filters(form: Form) -> list[Filter]:
    raw_rows = database_get.filters_referencing(form)
    if not raw_rows:
        return []
    return [
        entity
        for entity in Entities.fetch(*raw_rows, request=Fetch.direct())
        if isinstance(entity, Entities.FILTER)
    ]


def inspect_saved_filter_impact(
    form: Form,
    target_schema: Sequence[FieldDefinition],
    actor: User,
) -> dict[str, object]:
    """Return a privacy-safe summary of Saved Filters affected by a schema edit."""
    saved_filters = _load_referencing_filters(form)
    if not saved_filters:
        return {"affected_total": 0, "visible": [], "restricted_count": 0}

    plans = [
        plan
        for saved in saved_filters
        if (plan := evaluate_filter_for_schema(saved, form, target_schema)).action
        != "unchanged"
    ]
    if not plans:
        return {"affected_total": 0, "visible": [], "restricted_count": 0}

    parent_keys = [
        parent_key
        for plan in plans
        if (parent_key := plan.saved_filter.properties.parent.key) is not None
    ]
    parents_by_key: dict[object, Category | Project] = {}
    if parent_keys:
        for parent in Entities.fetch(*parent_keys, request=Fetch.direct()):
            if isinstance(parent, (Entities.CATEGORY, Entities.PROJECT)) and parent.key:
                parents_by_key[parent.key] = parent

    visible: list[dict[str, object]] = []
    restricted_count = 0
    for plan in plans:
        saved = plan.saved_filter
        parent_key = saved.properties.parent.key
        parent = parents_by_key.get(parent_key) if parent_key else None
        if parent is not None and parent.allowed(Action.VIEW, user=actor):
            visible.append(
                {
                    "key": saved.urlsafe_key,
                    "name": saved.name or "",
                    "parent_name": parent.name or "",
                    "parent_kind": parent.entity_kind,
                    "action": plan.action,
                    "dropped_fields": list(plan.dropped_fields),
                    "pruned_options": list(plan.pruned_options),
                }
            )
        else:
            restricted_count += 1

    return {
        "affected_total": len(visible) + restricted_count,
        "visible": visible,
        "restricted_count": restricted_count,
    }


def apply_saved_filter_cleanup(
    form: Form,
    *,
    source_schema: Sequence[FieldDefinition],
    target_schema: Sequence[FieldDefinition],
    max_attempts: int = 3,
) -> dict[str, int]:
    """Update or delete Saved Filters affected after a Form migration publishes."""
    attempts = max(1, int(max_attempts))
    for attempt in range(attempts):
        saved_filters = _load_referencing_filters(form)
        if not saved_filters:
            return {"updated": 0, "deleted": 0}

        updated: list[Filter] = []
        deleted: list[Filter] = []
        guards: list[tuple[Key, Mapping[str, object] | None]] = []
        touched_parent_keys: dict[Key, Key] = {}

        for saved in saved_filters:
            plan = evaluate_filter_for_schema(
                saved,
                form,
                target_schema,
                source_schema=source_schema,
            )
            if plan.action == "unchanged":
                continue
            if saved.key is not None:
                guards.append((saved.key, {"definitions": saved.db.get("definitions")}))
            parent_key = saved.properties.parent.key
            if parent_key is not None:
                touched_parent_keys[parent_key] = parent_key
            if plan.action == "delete":
                deleted.append(saved)
            elif plan.action == "update" and plan.updated_contract is not None:
                saved.db["definitions"] = json.dumps(plan.updated_contract)
                saved._compiled_filters = {}
                saved._definitions = None
                saved._conditions = None
                updated.append(saved)

        if not updated and not deleted:
            return {"updated": 0, "deleted": 0}

        parents = [
            parent
            for parent in (
                Entities.fetch(*touched_parent_keys.values(), request=Fetch.direct())
                if touched_parent_keys
                else []
            )
            if isinstance(parent, (Entities.CATEGORY, Entities.PROJECT))
        ]
        builder = MutationPlanBuilder(
            MutationOperation.SAVE,
            (*updated, *deleted, *parents),
            registry=Entities,
        )
        for saved in updated:
            builder.patch(
                saved,
                "definitions",
                property_updates=("modified",),
                refresh_cache=True,
                reason="form-migration-filter-cleanup",
            )
        for saved in deleted:
            builder.delete(saved, reason="form-migration-filter-cleanup")
        for parent in parents:
            builder.touch(
                parent,
                refresh_cache=True,
                reason="form-migration-filter-cleanup",
            )
        try:
            outcome = execute_mutation(builder.build(), guards=guards)
        except MutationConflict:
            if attempt + 1 >= attempts:
                raise
            continue
        if not outcome.post_commit_complete:
            raise RuntimeError(
                "Saved filters were updated; their display refresh needs retrying."
            )
        return {"updated": len(updated), "deleted": len(deleted)}
    return {"updated": 0, "deleted": 0}
