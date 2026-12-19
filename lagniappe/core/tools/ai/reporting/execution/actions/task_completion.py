"""Check off existing Tasks without importing/replacing a historical event."""


from lagniappe.core import exceptions
from lagniappe.core.definitions import Action
from lagniappe.core.entities import Entities

from .common import _data, _prepared_output_key, _require_allowed
from .completed_tasks import _checkpoint_datetime, _value_fingerprint, _task_state_fingerprint
from .references import _resolve_entity
from .results import _entity_result


def _completion_state(task):
    return {
        "completed": bool(task.completed),
        "completed_on": _checkpoint_datetime(task.completed_on),
        "completed_by": _entity_result(task.completed_by)
        if task.completed_by
        else None,
        "due_date": _checkpoint_datetime(task.due_date),
        "scheduled_uncomplete_token": task.scheduled_uncomplete_token,
        "scheduled_uncomplete_at": _checkpoint_datetime(task.scheduled_uncomplete_at),
        "schedule_fingerprint": _value_fingerprint(task.properties.schedule.value),
    }


def _complete_task(action, report, user, created, context=None):
    task = _resolve_entity(_data(action).get("task"), created, expected=Entities.TASK)
    _require_allowed(
        task.allowed(Action.EDIT, user=user),
        "You do not have permission to complete this task.",
    )
    context = context or {}
    for dependency in action.get("depends_on") or []:
        prior = context.get("action_records", {}).get(dependency) or {}
        if prior.get("status") != "complete":
            raise exceptions.ValidationError(
                "Required prior updates did not finish; this task was not completed."
            )
    if task.completed:
        return (
            task,
            [],
            {
                "note": "Task was already complete; no changes made.",
                "completion_state": _completion_state(task),
            },
        )
    history_key = _prepared_output_key(
        context,
        suffix=":history",
        record_key="history_output_key",
    )
    previous_histories = {history.urlsafe_key for history in task.new_history_created}
    task.complete(user=user, history_key=history_key)
    histories = [
        history
        for history in task.new_history_created
        if history.urlsafe_key not in previous_histories
    ]
    metadata = {
        "note": "Completed existing task.",
        "completion_state": _completion_state(task),
        "task_state_fingerprint": _task_state_fingerprint(task),
    }
    if histories:
        metadata.update(
            created_histories=[_entity_result(history) for history in histories],
            task_state_fingerprint=_task_state_fingerprint(task),
            note="Recorded completion in task history and reopened the next occurrence.",
        )
    return task, [task], metadata


def _reopen_task(action, report, user, created, context=None):
    task = _resolve_entity(_data(action).get("task"), created, expected=Entities.TASK)
    _require_allowed(
        task.allowed(Action.EDIT, user=user),
        "You do not have permission to reopen this task.",
    )
    context = context or {}
    for dependency in action.get("depends_on") or []:
        prior = context.get("action_records", {}).get(dependency) or {}
        if prior.get("status") != "complete":
            raise exceptions.ValidationError(
                "Required prior updates did not finish; this task was not reopened."
            )
    if not task.completed:
        return (
            task,
            [],
            {
                "note": "Task was already open; no changes made.",
                "completion_state": _completion_state(task),
            },
        )
    history_key = _prepared_output_key(
        context,
        suffix=":history",
        record_key="history_output_key",
    )
    previous_histories = {history.urlsafe_key for history in task.new_history_created}
    task.uncomplete(history_key=history_key)
    histories = [
        history
        for history in task.new_history_created
        if history.urlsafe_key not in previous_histories
    ]
    metadata = {
        "note": "Reopened completed task and archived completion to task history.",
        "completion_state": _completion_state(task),
        "task_state_fingerprint": _task_state_fingerprint(task),
    }
    if histories:
        metadata["created_histories"] = [_entity_result(history) for history in histories]
    return task, [task], metadata
