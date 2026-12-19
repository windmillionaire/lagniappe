"""Task creation report action."""

from lagniappe.core.definitions import Action
from lagniappe.core.entities import Entities

from ....debug import ai_debug
from ...schedules import apply_task_schedule
from .completed_tasks import (
    _is_completed_task_event,
    _record_completed_task_event,
    _resolve_task_structure,
)
from .common import (
    TASK_FORM_TYPE_ERROR,
    _data,
    _require_allowed,
    _require_form_type,
)
from .results import (
    _diagnostic_entity,
    _diagnostic_file_refs,
    _entity_result,
    _submission_result,
    _task_structure_result,
)
from .references import _resolve_action_page, _resolve_entity
from .checkpoints import _prepared_output_key


def _create_task(action, _report, user, created, context=None):
    data = _data(action)
    page = _resolve_action_page(data, created, user)
    _require_allowed(
        page.allowed(Action.EDIT, user=user),
        "You do not have permission to create tasks on this page.",
    )
    form, project, model = _resolve_task_structure(data, created)
    _require_form_type(form, "task", TASK_FORM_TYPE_ERROR)
    ai_debug(
        "report_runner.create_task.resolved",
        report=_diagnostic_entity(_report),
        action={
            "id": action.get("id"),
            "type": action.get("type"),
            "display_label": action.get("display_label"),
            "data_keys": sorted(data.keys()),
            "completed": _is_completed_task_event(data),
            "submission_key_present": "submission" in data,
            "submission_field_count": (
                len(submission)
                if isinstance(submission := data.get("submission"), dict)
                else None
            ),
        },
        page=_diagnostic_entity(page),
        project=_diagnostic_entity(project),
        model=_diagnostic_entity(model),
        form=_diagnostic_entity(form),
        files=_diagnostic_file_refs(data),
    )
    if _is_completed_task_event(data):
        return _record_completed_task_event(
            action,
            data,
            page,
            form,
            project,
            model,
            _report,
            user,
            created,
            context,
        )

    assignee = None
    if data.get("assigned_to"):
        assignee = _resolve_entity(
            data.get("assigned_to"),
            created,
            expected=Entities.PAGE,
        )
        _require_allowed(
            assignee.allowed(Action.VIEW, user=user),
            "You do not have permission to assign tasks to this user.",
        )

    task = Entities.TASK.create(
        {
            "page": page,
            "name": data.get("name") or "Generated task",
            "description": data.get("description"),
            "form": form,
            "project": project,
            "model": model,
            "due_date": data.get("due_date") or data.get("due-date"),
        }, key=_prepared_output_key(context),
    )
    if assignee is not None:
        task.validate_assignment(assignee, actor=user)
        task.assigned_to = assignee
        task.assigned_by = getattr(user, "page", None)
        raw_revision = task.db.get("assignment_revision")
        current_revision = raw_revision if isinstance(raw_revision, int) and not isinstance(raw_revision, bool) else 0
        task.db["assignment_revision"] = current_revision + 1
        task._add_assignment_notice(user, assignee)
    if form is not None and "submission" in data:
        task.ai_submission(data.get("submission") or {})
    if data.get("schedule") is not None:
        metadata_schedule = apply_task_schedule(task, data["schedule"])
    else:
        metadata_schedule = None

    metadata = _task_structure_result(task)
    metadata["page"] = _entity_result(page)
    if assignee is not None:
        metadata["assigned_to"] = _entity_result(assignee)
    if metadata_schedule is not None:
        metadata["schedule"] = metadata_schedule
    if "submission" in data:
        metadata["submission"] = _submission_result(
            task,
            data.get("submission_empty_reason"),
        )
    ai_debug(
        "report_runner.create_task.created",
        task=_diagnostic_entity(task),
        form=_diagnostic_entity(form),
        submission=_submission_result(task),
    )
    return task, [task], metadata
