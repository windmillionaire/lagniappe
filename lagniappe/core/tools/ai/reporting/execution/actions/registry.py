"""Supported forward-only report actions."""
from ...contracts.actions import ALLOWED_ACTIONS, DELETE_TARGETS, REPORT_ACTION_DATA_CONTRACTS
from ...entity_updates import UPDATE_TARGETS, execute_update_action
from .base import ReportActionAdapter
from .entities import _create_form, _create_category, _create_project, _create_model_task, _create_page, _create_note, _update_note, _delete_note, _delete_entity, _move_task, _suggest_page_deletion, _skip_action, _needs_review_action
from .files import _attach_file, _create_artifact, _move_file, _remove_page_image, _set_page_image, _summarize_file, _update_artifact
from .forms import _update_form_schema
from .tasks import _create_task
from .documents import _append_page_document
from .task_completion import _complete_task, _reopen_task

REPORT_ACTION_ADAPTERS = {adapter.action_type: adapter for adapter in (
    *(ReportActionAdapter(name, execute_update_action, uses_context=True) for name in UPDATE_TARGETS),
    *(ReportActionAdapter(name, _delete_entity, uses_context=True) for name in DELETE_TARGETS),
    ReportActionAdapter("create_form", _create_form, uses_context=True),
    ReportActionAdapter("create_category", _create_category, uses_context=True),
    ReportActionAdapter("create_project", _create_project, uses_context=True),
    ReportActionAdapter("create_model_task", _create_model_task, uses_context=True),
    ReportActionAdapter("create_page", _create_page, uses_context=True),
    ReportActionAdapter("create_task", _create_task, uses_context=True),
    ReportActionAdapter("append_page_document", _append_page_document, uses_context=True),
    ReportActionAdapter("replace_page_document", _append_page_document, uses_context=True),
    ReportActionAdapter("append_project_document", _append_page_document, uses_context=True),
    ReportActionAdapter("replace_project_document", _append_page_document, uses_context=True),
    ReportActionAdapter("complete_task", _complete_task, uses_context=True),
    ReportActionAdapter("reopen_task", _reopen_task, uses_context=True),
    ReportActionAdapter("move_task", _move_task),
    ReportActionAdapter("move_file", _move_file),
    ReportActionAdapter("update_form_schema", _update_form_schema, uses_context=True),
    ReportActionAdapter("attach_file", _attach_file, required=True),
    ReportActionAdapter("create_artifact", _create_artifact, uses_context=True),
    ReportActionAdapter("update_artifact", _update_artifact),
    ReportActionAdapter("set_page_image", _set_page_image, uses_context=True),
    ReportActionAdapter("remove_page_image", _remove_page_image, uses_context=True),
    ReportActionAdapter("create_note", _create_note, uses_context=True),
    ReportActionAdapter("update_note", _update_note, uses_context=True),
    ReportActionAdapter("delete_note", _delete_note, uses_context=True),
    ReportActionAdapter("suggest_page_deletion", _suggest_page_deletion),
    ReportActionAdapter("summarize_file", _summarize_file),
    ReportActionAdapter("skip", _skip_action),
    ReportActionAdapter("needs_review", _needs_review_action),
)}

def validate_report_action_registry() -> None:
    if set(REPORT_ACTION_ADAPTERS) != set(REPORT_ACTION_DATA_CONTRACTS) or set(REPORT_ACTION_ADAPTERS) != set(ALLOWED_ACTIONS):
        raise RuntimeError("Report action contracts and lifecycle adapters are inconsistent.")

validate_report_action_registry()

def report_action_adapter(action_type: str) -> ReportActionAdapter:
    return REPORT_ACTION_ADAPTERS[action_type]


def _is_required_file_placement(action):
    adapter = REPORT_ACTION_ADAPTERS.get(action.get("type"))
    return bool(adapter and adapter.required)
