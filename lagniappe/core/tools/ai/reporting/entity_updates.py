"""Shared proposal preparation and execution boundary for cohesive updates.

The action registry is intentionally enabled only with the coordinated contract
cutover. These functions never save; the report runner owns the atomic write of
the returned entities and its execution receipt.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Mapping
    from lagniappe.core.entities import types as models
    from lagniappe.core.entities.entity import Entity
    from lagniappe.core.entities.project import Project
    from lagniappe.core.entities.task import Task
    from lagniappe.core.tools.ai.reporting.contracts.actions import ActionData, ReportAction, ReportProposal
    from lagniappe.core.tools.ai.reporting.display.details import ProposalDetailCollector
    from lagniappe.core.tools.ai.reporting.execution.batch import WorkingEntities
    from lagniappe.core.tools.ai.reporting.execution.runner import ExecutionContext
    from lagniappe.core.tools.entity_patches import PreparedPatch


from copy import deepcopy

import hashlib
import json

from google.cloud.datastore import Entity as StoredEntity, Key
from lagniappe.core.entities import Entities
from lagniappe.core.exceptions import ValidationError
from lagniappe.core.tools.entity_patches import prepare_patch, _copy_entity

from .contracts.actions import UPDATE_TARGETS as UPDATE_TARGETS

RELATION_FIELDS = {
    "page": "page", "project": "project", "model": "model",
    "form": "form", "assigned_to": "page",
    "categories": "category", "model_tasks": "model",
}


def prepare_update_action(
    action: ReportAction,
    user: models.User,
    outputs: Mapping[str, Entity] | WorkingEntities | None = None,
    *,
    loaded_by_id: Mapping[str, Entity] | None = None,
) -> PreparedPatch:
    """Resolve one action against current entities or earlier successful outputs."""
    kind = UPDATE_TARGETS.get(action.get("type"))
    data = action.get("data")
    if not kind or not isinstance(data, dict) or set(data) != {"entity", "changes"}:
        raise ValidationError("An update requires an exact entity and a changes object.")
    changes = data["changes"]
    if not isinstance(changes, dict):
        raise ValidationError("Changes must be an object.")
    outputs = outputs if outputs is not None else {}
    target = _resolve(data["entity"], kind, outputs, loaded_by_id=loaded_by_id)
    resolved = deepcopy(changes)
    for field, expected in RELATION_FIELDS.items():
        if field not in changes:
            continue
        value = changes[field]
        if field in {"categories", "model_tasks"}:
            if not isinstance(value, list):
                raise ValidationError(f"{field} must be a list of exact references.")
            resolved[field] = [
                _resolve(item, expected, outputs, loaded_by_id=loaded_by_id)
                for item in value
            ]
        else:
            resolved[field] = (
                None
                if value is None
                else _resolve(value, expected, outputs, loaded_by_id=loaded_by_id)
            )
    return prepare_patch(target, resolved, user)


def review_update_action(
    action: ReportAction,
    user: models.User,
    outputs: Mapping[str, Entity] | WorkingEntities | None = None,
    *,
    loaded_by_id: Mapping[str, Entity] | None = None,
) -> PreparedPatch:
    """Replace any submitted review metadata with a server-prepared snapshot."""
    prepared = prepare_update_action(
        action, user, outputs, loaded_by_id=loaded_by_id
    )
    action["_entity_update"] = {
        "proposal": _fingerprint({"type": action.get("type"), "data": action.get("data", {})}),
        "sources": _sources(prepared, outputs),
        "comparison": _comparison(prepared.before, outputs),
        "before": deepcopy(prepared.before),
        "after": _comparison(prepared.after, outputs),
        "display_after": deepcopy(prepared.after),
        "removed_values": deepcopy(prepared.removed_values),
    }
    return prepared


def execute_update_action(
    action: ReportAction,
    report: models.AIReport,
    user: models.User,
    created: WorkingEntities,
    context: ExecutionContext | None = None,
) -> tuple[Entity, list[Entity], dict[str, object]]:
    """Return validated writes only when they match the server-reviewed proposal."""
    reviewed = action.get("_entity_update")
    if not isinstance(reviewed, dict) or reviewed.get("proposal") != _fingerprint({"type": action.get("type"), "data": action.get("data")}):
        raise ValidationError("This update needs a fresh review before execution.")
    prepared = prepare_update_action(action, user, created)
    if reviewed.get("sources") != _sources(prepared, created):
        raise ValidationError("The reviewed Form changed. Revise this update before execution.")
    return prepared.entity, list(prepared.writes), {
        "previous": deepcopy(prepared.before),
        "entity_update_after": deepcopy(prepared.after),
        "manual": True,
        "note": "Updated the reviewed fields. Further changes require a corrective plan.",
    }


def _resolve(
    reference,
    kind,
    outputs,
    *,
    loaded_by_id: Mapping[str, Entity] | None = None,
):
    if not isinstance(reference, str) or not reference:
        raise ValidationError("Use an exact entity reference or an earlier action reference.")
    if reference.startswith(("$", "action:")):
        action_id = reference[1:] if reference.startswith("$") else reference.split(":", 1)[1]
        entity = outputs.get(action_id)
        if entity is None:
            raise ValidationError(f"Required earlier action {action_id} has no successful output.")
        if hasattr(outputs, "hydrate"):
            entity = outputs.hydrate(entity)
    else:
        from .execution.actions.references import _fetch_report_entity

        if hasattr(outputs, "resolve"):
            entity = outputs.resolve(reference)
        else:
            entity = outputs.get(reference)
            if entity is None and loaded_by_id is not None:
                entity = loaded_by_id.get(reference)
            if entity is None:
                entity = _fetch_report_entity(reference)
    if entity is None or entity.entity_kind != kind:
        raise ValidationError(f"Expected an exact {kind} reference.")
    return entity


def _sources(prepared, outputs=None):
    forms = {}
    for form in prepared.forms:
        forms[_comparison({"id": form.urlsafe_key, "name": ""}, outputs)] = _fingerprint({
            "schema": form.schema, "generation": form.generation,
            "form_type": form.form_type, "pending": form.db.get("pending_form_change"),
        })
    return forms


def _comparison(value, outputs=None):
    aliases = {entity.urlsafe_key: "$" + name for name, entity in (outputs or {}).items() if isinstance(name, str) and not name.startswith(("$", "action:")) and name != entity.urlsafe_key}
    if isinstance(value, dict):
        if set(value) == {"id", "name"}:
            return aliases.get(value["id"], value["id"])
        return {key: _comparison(child, outputs) for key, child in value.items()}
    if isinstance(value, list):
        return [_comparison(child, outputs) for child in value]
    if isinstance(value, str):
        return aliases.get(value, value)
    return value


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def prepare_entity_updates(
    proposal: ReportProposal,
    user: models.User | None,
    *,
    loaded_by_id: Mapping[str, Entity] | None = None,
) -> ReportProposal:
    """Prepare updates in proposal order without creating workspace records."""
    if not any(action.get("type") in UPDATE_TARGETS for action in proposal.get("actions", [])):
        return proposal
    if user is None:
        raise ValidationError("An actor is required to review updates.")
    outputs = {}
    reopened_actions: dict[str, str] = {}
    action_ids = {action_id for action in proposal["actions"] if (action_id := action.get("id"))}
    touched = set()
    for index, action in enumerate(proposal["actions"], 1):
        action_id = action.get("id")
        if not action_id:
            action_id = f"update_{index}"
            while action_id in action_ids:
                action_id += "_next"
            action["id"] = action_id
            action_ids.add(action_id)
        kind, data = action.get("type"), action.get("data", {})
        if action.get("skip"):
            continue
        if kind == "reopen_task":
            task_ref = data.get("task")
            if isinstance(task_ref, str) and task_ref:
                task = _resolve(task_ref, "task", outputs, loaded_by_id=loaded_by_id)
                reopened = cast("Task", _copy_entity(task))
                if reopened.completed:
                    reopened.completed = False
                    reopened.completed_on = None
                    reopened.due_date = None
                    reopened.properties.submission._value = {}
                outputs[action_id] = reopened
                task_key = getattr(reopened, "urlsafe_key", None) or task_ref
                outputs[task_key] = reopened
                reopened_actions[task_key] = action_id
        elif kind in {"create_form", "create_project", "create_model_task"}:
            entity_kind = {"create_form": "form", "create_project": "project", "create_model_task": "model"}[kind]
            row = StoredEntity(key=Key(entity_kind, "proposal-" + action_id, project="proposal-preview"))
            row.update(kind=entity_kind, name=data.get("name"), hash="proposal-" + action_id)
            entity: Entity
            if kind == "create_form":
                form_entity = Entities.FORM(row)
                form_type = data.get("form_type")
                form_entity.form_type = form_type if isinstance(form_type, str) else None
                form_entity.properties.schema.validate_ai(data.get("schema"))
                entity = form_entity
            elif kind == "create_project":
                project_entity = Entities.PROJECT(row)
                description = data.get("description")
                project_entity.description = description if isinstance(description, str) else None
                project_entity.properties.model_tasks._value = []
                entity = project_entity
            else:
                model_entity = Entities.MODEL_TASK(row)
                reference = data.get("project") or f"${data.get('project_action', '')}"
                project = cast(
                    "Project",
                    _resolve(reference, "project", outputs, loaded_by_id=loaded_by_id),
                )
                if project.urlsafe_key not in outputs:
                    original = project
                    project = cast("Project", _copy_entity(project))
                    project.properties.model_tasks._value = list(original.model_tasks)
                    outputs[project.urlsafe_key] = project
                model_entity.project = project
                form_ref = data.get("form") or (f"${data['form_action']}" if data.get("form_action") else None)
                model_entity.form = (
                    _resolve(form_ref, "form", outputs, loaded_by_id=loaded_by_id)
                    if form_ref
                    else None
                )
                model_entity.order = len(project.model_tasks) + 1
                project.properties.model_tasks._value = [*project.model_tasks, model_entity]
                entity = model_entity
            outputs[action_id] = entity
            outputs[entity.urlsafe_key] = entity
        elif kind in UPDATE_TARGETS:
            prepared = review_update_action(
                action, user, outputs, loaded_by_id=loaded_by_id
            )
            target_id = prepared.entity.urlsafe_key
            if target_id in touched:
                raise ValidationError("Combine edits to the same entity into one cohesive update.")
            touched.add(target_id)
            outputs[action_id] = prepared.entity
            outputs[target_id] = prepared.entity
            if kind == "update_task" and target_id in reopened_actions:
                dependencies = set(action.get("depends_on", []))
                dependencies.add(reopened_actions[target_id])
                action["depends_on"] = sorted(dependencies)
            # Ordering depends on all newly created models in that Project.
            changes = data.get("changes")
            if kind == "update_project" and isinstance(changes, dict) and "model_tasks" in changes:
                dependencies = set(action.get("depends_on", []))
                dependencies.update(
                    name
                    for name, item in outputs.items()
                    if name in action_ids
                    and isinstance(item, Entities.MODEL_TASK)
                    and item.project is not None
                    and item.project.key == prepared.entity.key
                )
                action["depends_on"] = sorted(dependencies)
        elif kind == "update_form_schema":
            # Schema migration and answer patches must be separate reviewed jobs.
            raise ValidationError("Execute Form schema migrations before planning cohesive entity updates.")
    if len(json.dumps(proposal, default=str).encode()) > 750 * 1024:
        raise ValidationError("This proposal is too large; split the updates into smaller plans.")
    return proposal


def update_details(
    details: ProposalDetailCollector,
    data: ActionData,
    action: ReportAction | None = None,
) -> None:
    details.reference("Entity", data, "entity")
    review = (action or {}).get("_entity_update", {})
    before, after = review.get("before", {}), review.get("display_after", {})
    changes = data.get("changes", {})
    if not isinstance(before, dict) or not isinstance(after, dict) or not isinstance(changes, dict):
        return
    for field in sorted(changes):
        if field == "submission":
            after_submission = after.get("submission")
            has_after = (
                bool(after_submission)
                if isinstance(after_submission, dict)
                else after_submission is not None
            )
            details.add("Submission", "updated" if has_after else "cleared")
            continue
        values = [before.get(field), after.get(field)]
        if field in RELATION_FIELDS:
            values = [[item.get("name") for item in value] if isinstance(value, list) else value.get("name") if isinstance(value, dict) else value for value in values]
        details.add(field.replace("_", " ").title(), " → ".join(json.dumps(value, ensure_ascii=False, default=str) for value in values))
    removed = review.get("removed_values")
    if isinstance(removed, dict) and removed:
        count = len(removed)
        details.add("Removed answers", f"{count} {'field' if count == 1 else 'fields'}")
    elif removed:
        details.add("Removed answers", json.dumps(removed, ensure_ascii=False, default=str))
    if (action or {}).get("type") == "update_model_task" and "form" in changes:
        details.add("Existing tasks", "Unchanged. This default applies to future tasks only.")
