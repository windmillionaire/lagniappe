"""Unit tests for stateful automation run memory, target binding, and failure isolation."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

from google.cloud.datastore import Entity as DatastoreEntity
from google.cloud.datastore import Key
import pytest

from lagniappe.core.definitions import AI
from lagniappe.core.entities.automation import Automation
from lagniappe.core.properties.automation import (
    normalize_delivery,
    normalize_execution_mode,
    normalize_inputs,
    normalize_schedule,
)
from lagniappe.core.tools.ai import automations as ai_automations
from lagniappe.core.tools.automations import completion as automation_completion
from lagniappe.core.tools.automations import runner as automation_runner
from lagniappe.core.tools.automations import targets as automation_targets

pytestmark = pytest.mark.unit


def _make_automation(
    *,
    name: str = "Morning Digest",
    trigger: str = "daily",
    schedule: dict[str, object] | None = None,
    enabled: bool = True,
    execution_mode: str = "review",
    inputs: dict[str, object] | list[str] | None = None,
    delivery: dict[str, bool] | None = None,
) -> Automation:
    row = DatastoreEntity(Key("automations", 42, project="test-project"))
    row["type"] = "automation"
    item = Automation(row)
    item.kind = "automation"
    item.name = name
    item.prompt = "Summarize overdue tasks."
    item.trigger = trigger
    item.schedule = normalize_schedule(schedule or {"time": "08:00"}, trigger=trigger)
    item.inputs = normalize_inputs(inputs)
    item.execution_mode = normalize_execution_mode(execution_mode)
    item.delivery = normalize_delivery(delivery)
    item.enabled = enabled
    item.schedule_generation = 1
    item.last_status = "idle"
    item.consecutive_failures = 0
    return item


def test_manual_automation_failure_does_not_pause_scheduled_automation(monkeypatch):
    user = SimpleNamespace(key="user-key", email="me@example.test")
    automation = _make_automation(trigger="daily", schedule={"time": "08:00"})
    automation.consecutive_failures = 2
    automation.scheduled_task_name = "projects/p/locations/l/queues/q/tasks/next"
    report = SimpleNamespace(
        urlsafe_key="rep-manual-fail",
        origin="automation",
        status="failed",
        automation_manifest={"trigger_source": "manual"},
        db={},
    )

    monkeypatch.setattr(
        automation_completion,
        "_resolve_owner_and_automation",
        lambda _r: (automation, user),
    )
    monkeypatch.setattr(automation_completion.Entities, "save_root", Mock())
    monkeypatch.setattr(automation_completion, "execute_mutation", Mock())
    monkeypatch.setattr(automation_completion, "prune_automation_history", Mock())
    cancel_mock = Mock()
    monkeypatch.setattr(
        automation_completion.automation_scheduler, "cancel_scheduled_task", cancel_mock
    )
    monkeypatch.setattr(
        automation_completion.notification_service,
        "create_ordinary_notification",
        Mock(),
    )

    automation_completion.on_report_failed(report, "Transient manual error")  # type: ignore[arg-type]
    assert automation.enabled is True
    assert automation.consecutive_failures == 2
    assert (
        automation.scheduled_task_name == "projects/p/locations/l/queues/q/tasks/next"
    )
    cancel_mock.assert_not_called()


def test_structured_nothing_to_report_and_prior_run_memory(monkeypatch):
    user = SimpleNamespace(
        key="user-key",
        email="me@example.test",
        timezone="UTC",
        is_authenticated=True,
    )
    automation = _make_automation(
        name="Overdue Watch",
        trigger="daily",
        schedule={"time": "08:00"},
        delivery={"notify": True, "email_self": False, "skip_if_empty": True},
    )

    completed_report = SimpleNamespace(
        urlsafe_key="rep-done-1",
        origin="automation",
        status="complete",
        summary="Flagged 2 overdue tasks.",
        proposal={
            "summary": "Flagged 2 overdue tasks.",
            "answer_markdown": "- Pump check\n- Filter swap",
            "actions": [],
            "nothing_to_report": False,
        },
        automation_manifest={"trigger_source": "scheduled"},
        db={},
    )
    monkeypatch.setattr(
        automation_completion,
        "_resolve_owner_and_automation",
        lambda _r: (automation, user),
    )
    monkeypatch.setattr(automation_completion.Entities, "save_root", Mock())
    monkeypatch.setattr(automation_completion.Entities, "touch", Mock())
    monkeypatch.setattr(automation_completion, "execute_mutation", Mock())
    monkeypatch.setattr(automation_completion, "prune_automation_history", Mock())
    monkeypatch.setattr(
        automation_completion.notification_service,
        "create_ordinary_notification",
        Mock(),
    )

    automation.active_report_key = completed_report.urlsafe_key
    automation_completion.on_report_settled(completed_report)  # type: ignore[arg-type]
    assert automation.last_completed_run_at is not None
    saved_time = automation.last_completed_run_at
    assert "Flagged 2 overdue tasks." in (automation.last_completed_summary or "")
    assert "Pump check" in (automation.last_completed_summary or "")

    skipped_report = SimpleNamespace(
        urlsafe_key="rep-skip-2",
        origin="automation",
        status="complete",
        summary="Nothing overdue today.",
        proposal={
            "summary": "Nothing overdue today.",
            "answer_markdown": "All clear.",
            "actions": [],
            "nothing_to_report": True,
        },
        automation_manifest={"trigger_source": "scheduled"},
        db={},
    )
    automation.active_report_key = skipped_report.urlsafe_key
    automation_completion.on_report_settled(skipped_report)  # type: ignore[arg-type]
    assert skipped_report.automation_manifest.get("skipped_empty") is True
    assert automation.last_status == "skipped"
    assert automation.last_completed_run_at == saved_time
    assert "Pump check" in (automation.last_completed_summary or "")

    instructions = automation_runner._build_runtime_instructions(
        automation,
        user,  # type: ignore[arg-type]
        trigger_source="scheduled",
        bound_target={
            "status": "ok",
            "kind": "filter",
            "raw_name": "Overdue Tasks",
            "hash": "hash:filter123456",
        },
    )
    assert 'run_saved_filter(id="hash:filter123456")' in instructions
    assert "Prior completed run context" in instructions
    assert "Pump check" in instructions
    assert "nothing_to_report=true" in instructions


def test_automation_draft_resolves_target_ref_from_inventory(monkeypatch):
    user = SimpleNamespace(
        key="u-draft",
        is_authenticated=True,
        access=lambda level: level in {AI.ASK, AI.CREATE},
        allow_auto_execute=True,
    )
    monkeypatch.setattr(ai_automations, "can_auto_execute_onsite_plan", lambda _u: True)
    monkeypatch.setattr(ai_automations, "automation_email_available", lambda: False)
    monkeypatch.setattr(
        automation_targets,
        "resolve_target_reference",
        lambda _u, ref: (
            {"key": "flt-key-1", "kind": "filter", "name": "Overdue (Ops)"}
            if ref == "hash:flt123456789"
            else None
        ),
    )

    draft = ai_automations._normalize_draft(
        {
            "title": "Overdue Watch",
            "prompt": "Check Overdue saved filter",
            "trigger": "daily",
            "schedule": {"time": "08:00"},
            "inputs": {"types": []},
            "execution_mode": "answer_only",
            "delivery": {"notify": True, "email_self": False, "skip_if_empty": True},
            "target_ref": "hash:flt123456789",
            "unsupported_requests": [],
        },
        user,  # type: ignore[arg-type]
        fallback_request="Check Overdue",
    )
    assert draft["target_key"] == "flt-key-1"
    assert draft["target_kind"] == "filter"
    assert draft["target_name"] == "Overdue (Ops)"
