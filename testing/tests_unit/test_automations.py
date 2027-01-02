"""Unit tests for personal AI Automations, scheduling, Places Nearby, and settlement."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from itertools import count
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

from google.cloud.datastore import Entity as DatastoreEntity, Key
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
from lagniappe.core.tools.ai.automations import _normalize_draft, draft_automation
from lagniappe.core.tools.ai.core import GenAI
from lagniappe.core.tools.automations import completion as automation_completion
from lagniappe.core.tools.automations import scheduler as automation_scheduler
from lagniappe.core.tools.email.automations import build_automation_email
from lagniappe.core.tools.http.models import OutboundResult, OutboundStatus
from lagniappe.core.tools.services import places as places_service


pytestmark = pytest.mark.unit


def _make_automation(
    *,
    trigger: str = "daily",
    schedule: dict[str, object] | None = None,
    enabled: bool = True,
    execution_mode: str = "review",
    inputs: dict[str, object] | None = None,
    delivery: dict[str, bool] | None = None,
) -> Automation:
    row = DatastoreEntity(Key("automations", 42, project="test-project"))
    row["type"] = "automation"
    item = Automation(row)
    item.kind = "automation"
    item.name = "Morning overdue check"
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


def test_schedule_labels_and_normalization():
    daily = _make_automation(trigger="daily", schedule={"time": "08:30"})
    assert daily.schedule_label == "Daily · 8:30 AM"

    weekdays = _make_automation(
        trigger="weekly",
        schedule={"time": "17:05", "weekdays": [0, 1, 2, 3, 4]},
    )
    assert weekdays.schedule_label == "Weekdays · 5:05 PM"

    monthly_last = _make_automation(
        trigger="monthly",
        schedule={"time": "09:00", "last_day_of_month": True},
    )
    assert monthly_last.schedule_label == "Last day of month · 9:00 AM"

    manual = _make_automation(trigger="manual")
    assert manual.schedule_label == "Manual"


def test_compute_next_run_at_daily_weekly_monthly_and_dst():
    tz = ZoneInfo("America/Los_Angeles")

    # Daily before 8:00 AM local -> fires same day
    daily = _make_automation(trigger="daily", schedule={"time": "08:00"})
    now_before = datetime(2026, 6, 10, 14, 30, tzinfo=UTC)  # 7:30 AM PDT
    next_run = automation_scheduler.compute_next_run_at(daily, tz, now=now_before)
    assert next_run == datetime(2026, 6, 10, 15, 0, tzinfo=UTC)

    # Daily after 8:00 AM local -> fires next day
    now_after = datetime(2026, 6, 10, 15, 1, tzinfo=UTC)  # 8:01 AM PDT
    next_run_tomorrow = automation_scheduler.compute_next_run_at(daily, tz, now=now_after)
    assert next_run_tomorrow == datetime(2026, 6, 11, 15, 0, tzinfo=UTC)

    # Weekly on Mondays (0) and Thursdays (3); 2026-06-10 is Wednesday (2)
    weekly = _make_automation(
        trigger="weekly", schedule={"time": "09:00", "weekdays": [0, 3]}
    )
    next_weekly = automation_scheduler.compute_next_run_at(weekly, tz, now=now_after)
    assert next_weekly == datetime(2026, 6, 11, 16, 0, tzinfo=UTC)  # Thursday 9am PDT

    # Monthly last day of February (non-leap year 2026 -> Feb 28)
    monthly = _make_automation(
        trigger="monthly", schedule={"time": "10:00", "last_day_of_month": True}
    )
    feb_start = datetime(2026, 2, 1, 12, 0, tzinfo=UTC)
    next_feb = automation_scheduler.compute_next_run_at(monthly, tz, now=feb_start)
    assert next_feb == datetime(2026, 2, 28, 18, 0, tzinfo=UTC)  # 10am PST

    # DST transition (2026-03-08 America/Los_Angeles springs forward PST -> PDT)
    before_dst = datetime(2026, 3, 7, 17, 0, tzinfo=UTC)  # 9am PST (after 8am)
    next_dst = automation_scheduler.compute_next_run_at(daily, tz, now=before_dst)
    assert next_dst == datetime(2026, 3, 8, 15, 0, tzinfo=UTC)  # 8am PDT (UTC-7)


def test_schedule_retry_keeps_prior_state_and_reuses_task_id(monkeypatch):
    item = _make_automation()
    item.scheduled_task_name = "old-task"
    user = SimpleNamespace(key="user-1", timezone="UTC")
    now = datetime(2026, 1, 1, 9, tzinfo=UTC)
    enqueue = Mock(side_effect=[TimeoutError("unavailable"), "replacement"])
    monkeypatch.setattr(automation_scheduler, "user_timezone", lambda _: ZoneInfo("UTC"))
    monkeypatch.setattr(automation_scheduler, "origin", lambda: "https://app.test")
    monkeypatch.setattr(automation_scheduler.task_queue, "create_task", enqueue)
    with pytest.raises(TimeoutError):
        automation_scheduler.sync_automation_schedule(item, user, now=now)
    assert item.schedule_generation == 1
    assert item.scheduled_task_name == "old-task"
    assert item.next_run_at is None

    automation_scheduler.sync_automation_schedule(item, user, now=now)
    assert item.schedule_generation == 2
    assert item.scheduled_task_name == "replacement"
    assert item.next_run_at == datetime(2026, 1, 2, 8, tzinfo=UTC)
    first, second = enqueue.call_args_list
    assert first.kwargs["task_id"] == second.kwargs["task_id"]


@pytest.mark.parametrize("is_hop", [False, True])
def test_wakeup_waits_for_successor_before_saving_or_starting(monkeypatch, is_hop):
    from lagniappe.core.tools.automations import runner

    item = _make_automation()
    user = SimpleNamespace(key=Key("users", 99, project="test-project"), hash="owner")
    item.user = user
    now = datetime(2026, 1, 1, 9, tzinfo=UTC)
    item.next_run_at = datetime(2026, 1, 2, 8, tzinfo=UTC) if is_hop else now
    item.scheduled_task_name = "current"
    enqueue = Mock(side_effect=[TimeoutError("timeout"), None, "replacement"])
    save = Mock()
    start = Mock(return_value=(SimpleNamespace(urlsafe_key="report"), True))
    monkeypatch.setattr(runner.Entities, "fetch_one", Mock(side_effect=[item, user] * 3))
    monkeypatch.setattr(runner, "execute_mutation", save)
    monkeypatch.setattr(runner, "start_automation_run", start)
    monkeypatch.setattr(automation_scheduler, "user_timezone", lambda _: ZoneInfo("UTC"))
    monkeypatch.setattr(automation_scheduler, "origin", lambda: "https://app.test")
    monkeypatch.setattr(automation_scheduler.task_queue, "create_task", enqueue)

    for error in (TimeoutError, RuntimeError):
        with pytest.raises(error):
            runner.handle_scheduled_wakeup(item.urlsafe_key, 1, now=now, is_hop=is_hop)
        save.assert_not_called()
        start.assert_not_called()
        assert item.scheduled_task_name == "current"

    outcome = runner.handle_scheduled_wakeup(item.urlsafe_key, 1, now=now, is_hop=is_hop)
    assert outcome["status"] == ("hopped" if is_hop else "started")
    assert item.scheduled_task_name == "replacement"
    assert save.call_count == 1
    assert start.call_count == (0 if is_hop else 1)
    assert len({call.kwargs["task_id"] for call in enqueue.call_args_list}) == 1


def test_schedule_next_task_uses_hop_when_beyond_29_days(monkeypatch):
    monthly = _make_automation(
        trigger="monthly", schedule={"time": "08:00", "last_day_of_month": True}
    )
    user = SimpleNamespace(key="user-1", timezone="UTC")
    enqueued = []

    def fake_create_task(endpoint, payload, **kwargs):
        enqueued.append((endpoint, payload, kwargs))
        return "projects/p/locations/l/queues/q/tasks/t1"

    monkeypatch.setattr(
        automation_scheduler, "user_timezone", lambda _u: ZoneInfo("UTC")
    )
    monkeypatch.setattr(automation_scheduler, "origin", lambda: "https://app.test")
    monkeypatch.setattr(automation_scheduler.task_queue, "create_task", fake_create_task)

    now = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)  # 30 days until Jan 31 08:00 UTC
    next_run, task_name = automation_scheduler.schedule_next_task(
        monthly, user, now=now
    )
    assert next_run == datetime(2026, 1, 31, 8, 0, tzinfo=UTC)
    assert task_name == "projects/p/locations/l/queues/q/tasks/t1"
    assert len(enqueued) == 1
    _, payload, kwargs = enqueued[0]
    assert payload["is_hop"] is True
    assert kwargs["schedule_at"] == datetime(2026, 1, 26, 9, 0, tzinfo=UTC)


def test_normalize_draft_enforces_entitlements_and_schedule_input_rules(monkeypatch):
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.automations.automation_email_available",
        lambda: False,
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.automations.can_auto_execute_onsite_plan",
        lambda _u: False,
    )
    ask_only_user = SimpleNamespace(access=lambda tier: tier == AI.ASK)

    draft = _normalize_draft(
        {
            "title": "Daily place logger",
            "prompt": "Log where I am.",
            "trigger": "daily",
            "schedule": {"time": "08:00"},
            "inputs": {"types": ["location"]},
            "execution_mode": "auto_execute",
            "delivery": {"notify": False, "email_self": True, "skip_if_empty": True},
            "unsupported_requests": ["SMS alerts are not supported."],
        },
        ask_only_user,
        fallback_request="Log where I am every day and email me",
    )
    assert draft["inputs"] == {
        "types": [],
        "text_placeholder": "",
        "keep_voice_file": False,
    }
    assert draft["execution_mode"] == "answer_only"
    assert draft["delivery"] == {
        "notify": True,
        "email_self": False,
        "skip_if_empty": True,
    }
    warnings = draft["unsupported_requests"]
    assert isinstance(warnings, list)
    assert len(warnings) >= 3


def test_search_nearby_places_parses_and_computes_distance(monkeypatch):
    body = (
        b'{"places": [{"id": "p1", "displayName": {"text": "Tartine Manufactory"}, '
        b'"formattedAddress": "595 Alabama St, San Francisco, CA", '
        b'"primaryTypeDisplayName": {"text": "Bakery"}, '
        b'"location": {"latitude": 37.7614, "longitude": -122.4117}, '
        b'"websiteUri": "https://tartinebakery.com"}]}'
    )
    monkeypatch.setattr(places_service, "get_places_access_token", lambda: "tok")
    monkeypatch.setattr(
        places_service,
        "request_trusted_content",
        lambda *args, **kwargs: OutboundResult(
            status=OutboundStatus.OK,
            body=body,
            http_status=200,
            media_type="application/json",
            size=len(body),
            final_url="https://places.googleapis.com/v1/places:searchNearby",
        ),
    )
    results = places_service.search_nearby_places(37.7615, -122.4117)
    assert len(results) == 1
    assert results[0]["name"] == "Tartine Manufactory"
    assert results[0]["primary_type"] == "Bakery"
    assert isinstance(results[0]["distance_m"], int)
    assert 0 <= results[0]["distance_m"] <= 25


def test_skip_if_empty_sentinel_strips_marker_and_skips_delivery(monkeypatch):
    automation = _make_automation(
        trigger="daily",
        execution_mode="answer_only",
        delivery={"notify": True, "email_self": True, "skip_if_empty": True},
    )
    user = SimpleNamespace(key="user-key", email="me@example.test")
    report = SimpleNamespace(
        urlsafe_key="rep-1",
        origin="automation",
        status="complete",
        summary="[NOTHING_TO_REPORT] No overdue tasks.",
        proposal={
            "summary": "[NOTHING_TO_REPORT] No overdue tasks.",
            "answer_markdown": "[NOTHING_TO_REPORT] You have no overdue tasks today.",
            "actions": [],
        },
        automation_manifest={},
        db={},
        error=None,
    )

    monkeypatch.setattr(
        automation_completion,
        "_resolve_owner_and_automation",
        lambda _r: (automation, user),
    )
    monkeypatch.setattr(automation_completion.Entities, "save_root", Mock())
    monkeypatch.setattr(automation_completion, "execute_mutation", Mock())
    monkeypatch.setattr(automation_completion, "prune_automation_history", Mock())
    email_mock = Mock(return_value=True)
    notify_mock = Mock()
    monkeypatch.setattr(automation_completion, "send_automation_email", email_mock)
    monkeypatch.setattr(
        automation_completion.notification_service,
        "create_ordinary_notification",
        notify_mock,
    )

    automation_completion.on_report_settled(report)
    assert automation.last_status == "skipped"
    assert report.automation_manifest["skipped_empty"] is True
    assert "[NOTHING_TO_REPORT]" not in report.proposal["answer_markdown"]
    email_mock.assert_not_called()
    notify_mock.assert_not_called()


def test_skip_if_empty_strips_sentinel_from_rendered_answer_html_and_persists_process(
    monkeypatch,
):
    automation = _make_automation(
        trigger="manual",
        execution_mode="answer_only",
        delivery={"notify": True, "email_self": False, "skip_if_empty": True},
    )
    user = SimpleNamespace(key="user-key", email="me@example.test")
    report = SimpleNamespace(
        urlsafe_key="rep-html-1",
        origin="automation",
        status="complete",
        summary="Only filler speech in the voice recording.",
        proposal={
            "summary": "Only filler speech in the voice recording.",
            "answer_html": "<p>[NOTHING_TO_REPORT]</p><p>No actionable task found.</p>",
            "actions": [],
        },
        automation_manifest={},
        db={},
        error=None,
    )

    monkeypatch.setattr(
        automation_completion,
        "_resolve_owner_and_automation",
        lambda _r: (automation, user),
    )
    save_root_mock = Mock()
    monkeypatch.setattr(automation_completion.Entities, "save_root", save_root_mock)
    monkeypatch.setattr(automation_completion, "execute_mutation", Mock())
    monkeypatch.setattr(automation_completion.Entities, "touch", Mock())
    monkeypatch.setattr(automation_completion, "prune_automation_history", Mock())
    notify_mock = Mock()
    monkeypatch.setattr(
        automation_completion.notification_service,
        "create_ordinary_notification",
        notify_mock,
    )

    automation_completion.on_report_settled(report)
    assert automation.last_status == "skipped"
    assert report.automation_manifest["skipped_empty"] is True
    assert "[NOTHING_TO_REPORT]" not in report.proposal["answer_html"]
    assert "<p>No actionable task found.</p>" in report.proposal["answer_html"]
    notify_mock.assert_not_called()
    report_save_call = next(
        call for call in save_root_mock.call_args_list if call.args[0] is report
    )
    assert "process" in report_save_call.kwargs["property_mask"]
    assert "automation_manifest" in report_save_call.kwargs["property_mask"]


def test_clear_automation_history_deletes_needs_review_and_preserves_running(monkeypatch):
    from lagniappe.core.tools.automations import runner as automation_runner

    automation = _make_automation()
    automation.last_status = "needs_review"
    automation.last_report_key = "rep-ready"
    reports = [
        SimpleNamespace(
            entity_kind="report", urlsafe_key="rep-running", status="running", pending=True
        ),
        SimpleNamespace(
            entity_kind="report", urlsafe_key="rep-ready", status="ready", pending=False
        ),
        SimpleNamespace(
            entity_kind="report", urlsafe_key="rep-done", status="complete", pending=False
        ),
    ]
    monkeypatch.setattr(
        automation_runner.database_automations,
        "all_automation_reports",
        lambda _k: reports,
    )
    monkeypatch.setattr(
        automation_runner.Entities,
        "fetch",
        lambda *args, **_kw: list(args),
    )
    from lagniappe.core.tools.database import agent_api as agent_api_store

    deleted_keys: list[str] = []
    monkeypatch.setattr(
        automation_runner,
        "delete_report_record",
        lambda rep: (
            deleted_keys.append(rep.urlsafe_key)
            or agent_api_store.PLAN_OPERATION_COMMITTED
        ),
    )
    monkeypatch.setattr(automation_runner.Entities, "save_root", Mock())

    deleted = automation_runner.clear_automation_history(automation)
    assert deleted == 2
    assert deleted_keys == ["rep-ready", "rep-done"]
    assert automation.last_status == "idle"
    assert automation.last_report_key is None


def test_consecutive_failures_auto_pauses_scheduled_automation(monkeypatch):
    automation = _make_automation(trigger="daily", enabled=True)
    automation.consecutive_failures = 2
    automation.scheduled_task_name = "projects/p/locations/l/queues/q/tasks/next"
    user = SimpleNamespace(key="user-key", email="me@example.test")
    report = SimpleNamespace(
        urlsafe_key="rep-fail-3",
        origin="automation",
        status="failed",
        automation_manifest={"trigger_source": "scheduled"},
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
    notify_mock = Mock()
    monkeypatch.setattr(
        automation_completion.automation_scheduler, "cancel_scheduled_task", cancel_mock
    )
    monkeypatch.setattr(
        automation_completion.notification_service,
        "create_ordinary_notification",
        notify_mock,
    )

    automation_completion.on_report_failed(report, "Provider timeout")
    assert automation.enabled is False
    assert automation.consecutive_failures == 3
    assert automation.last_status == "failed"
    assert automation.scheduled_task_name is None
    cancel_mock.assert_called_once_with("projects/p/locations/l/queues/q/tasks/next")
    notify_mock.assert_called_once()


def test_prune_automation_history_preserves_needs_review_runs(monkeypatch):
    automation = _make_automation()
    fake_reports = []
    # 22 completed runs + 1 ready (Needs review) run at the oldest position
    for idx in range(22):
        fake_reports.append(
            SimpleNamespace(
                entity_kind="report",
                urlsafe_key=f"done-{idx}",
                status="complete",
                pending=False,
            )
        )
    fake_reports.append(
        SimpleNamespace(
            entity_kind="report",
            urlsafe_key="review-oldest",
            status="ready",
            pending=False,
        )
    )
    monkeypatch.setattr(
        automation_completion.database_automations,
        "all_automation_reports",
        lambda _k: fake_reports,
    )
    monkeypatch.setattr(
        automation_completion.Entities,
        "fetch",
        lambda *rows, request: list(rows),
    )
    from lagniappe.core.tools.database import agent_api as agent_api_store

    deleted_keys = []

    def fake_delete(rep):
        deleted_keys.append(rep.urlsafe_key)
        return agent_api_store.PLAN_OPERATION_COMMITTED

    monkeypatch.setattr(automation_completion, "delete_report_record", fake_delete)

    count = automation_completion.prune_automation_history(automation, keep=20)
    assert count == 2
    assert deleted_keys == ["done-20", "done-21"]
    assert "review-oldest" not in deleted_keys


def test_build_automation_email_renders_links_and_summary():
    automation = _make_automation()
    report = SimpleNamespace(
        urlsafe_key="rep-email",
        status="complete",
        summary="3 overdue tasks.",
        proposal={
            "summary": "3 overdue tasks.",
            "answer_markdown": "- Replace HVAC filter\n- Renew registration",
        },
        result={
            "actions": [
                {
                    "status": "complete",
                    "target_name": "HVAC Filter",
                    "url": "/tasks/t-1",
                }
            ]
        },
    )
    subject, text_body, html_body = build_automation_email(
        automation, report, base_url="https://lagniappe.example"
    )
    assert "Morning overdue check" in subject
    assert "Replace HVAC filter" in text_body
    assert "https://lagniappe.example/tasks/t-1" in text_body
    assert "https://lagniappe.example/tools/reports/rep-email" in html_body


def test_draft_automation_requests_uppercase_json_for_genai_cleanup(monkeypatch):
    user = SimpleNamespace(
        access=lambda perm: perm in (AI.ASK, AI.CREATE),
        allow_auto_execute=True,
    )
    monkeypatch.setattr(ai_automations, "_compact_inventory", lambda _u: "{}")
    monkeypatch.setattr(ai_automations, "can_auto_execute_onsite_plan", lambda _u: True)
    monkeypatch.setattr(ai_automations, "automation_email_available", lambda: False)

    captured_prompts = []

    def fake_generate(prompt):
        captured_prompts.append(prompt)
        output_type = prompt.output_format["type"] if prompt.output_format else None
        raw_json = (
            '{"title": "Log current place", '
            '"prompt": "Add a page about where I am now.", '
            '"trigger": "manual", '
            '"schedule": {}, '
            '"inputs": {"types": ["location"]}, '
            '"execution_mode": "auto_execute", '
            '"delivery": {"notify": true, "email_self": false, "skip_if_empty": false}, '
            '"unsupported_requests": []}'
        )
        return GenAI.cleanup(raw_json, output_type)

    monkeypatch.setattr(ai_automations.ai_model, "generate_content", fake_generate)

    draft = draft_automation("using my location, add a page about where I am now", user)
    assert len(captured_prompts) == 1
    assert captured_prompts[0].output_format["type"] == "JSON"
    assert draft["name"] == "Log current place"
    assert draft["inputs"]["types"] == ["location"]


def test_automation_required_uses_owner_hash():
    automation = _make_automation()
    owner = SimpleNamespace(
        key=Key("users", 99, project="test-project"),
        hash="owner-hash-99",
    )
    automation.user = owner
    assert automation.required == ["owner-hash-99"]
    automation.properties["requires"].update()
    assert automation.db["requires"] == ["owner-hash-99"]


def test_scheduled_automation_allows_auto_execute_when_onsite_auto_execute_enabled(
    monkeypatch,
):
    from lagniappe.core.tools.automations import runner as automation_runner

    monkeypatch.setattr(
        "lagniappe.core.tools.ai.automations.can_auto_execute_onsite_plan",
        lambda _u: True,
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.automations.runner.can_auto_execute_onsite_plan",
        lambda _u: True,
    )
    create_user = SimpleNamespace(
        access=lambda tier: tier in (AI.ASK, AI.CREATE),
        allow_auto_execute=False,
    )
    draft = _normalize_draft(
        {
            "title": "Daily 11:20 Home Note",
            "prompt": "Add a Home note with the current time.",
            "trigger": "daily",
            "schedule": {"time": "11:20"},
            "inputs": {"types": []},
            "execution_mode": "auto_execute",
            "delivery": {"notify": True, "email_self": False, "skip_if_empty": False},
        },
        create_user,
        fallback_request="Daily 11:20 Home Note",
    )
    assert draft["execution_mode"] == "auto_execute"

    automation = _make_automation(trigger="daily", execution_mode="auto_execute")
    should_run, reason = automation_runner._resolve_auto_execute(
        automation, create_user, trigger_source="scheduled"
    )
    assert should_run is True
    assert reason is None


def test_search_nearby_places_filters_public_types_with_unfiltered_fallback(monkeypatch):
    seen_bodies: list[dict[str, object]] = []

    def fake_request(method, endpoint, *, data=None, **_kwargs):
        seen_bodies.append(dict(data or {}))
        if len(seen_bodies) == 1:
            return {"places": []}
        return {
            "places": [
                {
                    "id": "fallback-1",
                    "displayName": {"text": "Lakeside Office"},
                    "formattedAddress": "1901 Harrison St, Oakland, CA",
                    "location": {"latitude": 37.806, "longitude": -122.265},
                }
            ]
        }

    monkeypatch.setattr(places_service, "_request_places_json", fake_request)
    results = places_service.search_nearby_places(37.806, -122.265)
    assert len(seen_bodies) == 2
    assert "includedTypes" in seen_bodies[0]
    assert "park" in seen_bodies[0]["includedTypes"]
    assert "includedTypes" not in seen_bodies[1]
    assert results[0]["name"] == "Lakeside Office"


def test_delete_automation_run_commits_and_recalculates_last_status(monkeypatch):
    import json
    from google.cloud.datastore import Entity as DatastoreEntity
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.automations import runner as automation_runner
    from lagniappe.core.tools.database import agent_api as agent_api_store

    automation = _make_automation()
    automation.last_status = "needs_review"

    report_ds_key = Key("automation", 1, "activity", 10, project="test-project")
    raw = DatastoreEntity(key=report_ds_key)
    raw.update(
        {
            "type": "report",
            "name": "Voice Note",
            "origin": "automation",
            "parent": automation.key,
            "process": json.dumps({"report": {"status": "ready"}}),
        }
    )
    report = Entities.REPORT(raw)
    report_key = report.urlsafe_key
    automation.last_report_key = report_key

    monkeypatch.setattr(
        automation_runner.Entities,
        "fetch_one",
        lambda _k, **_kw: report,
    )
    monkeypatch.setattr(
        automation_runner,
        "delete_report_record",
        lambda _r: agent_api_store.PLAN_OPERATION_COMMITTED,
    )
    monkeypatch.setattr(
        automation_runner.database_automations,
        "automation_reports",
        lambda _k, limit=5: SimpleNamespace(results=[]),
    )
    monkeypatch.setattr(automation_runner.Entities, "fetch", lambda *a, **_kw: [])
    monkeypatch.setattr(automation_runner.Entities, "save_root", Mock())

    assert automation_runner.delete_automation_run(automation, report_key) is True
    assert automation.last_status == "idle"
    assert automation.last_report_key is None


def test_skip_if_empty_serializes_stripped_answer_html_into_db_process(monkeypatch):
    import json
    from google.cloud.datastore import Entity as DatastoreEntity
    from lagniappe.core.entities import Entities

    automation = _make_automation(
        trigger="manual",
        execution_mode="answer_only",
        delivery={"notify": True, "email_self": True, "skip_if_empty": True},
    )
    user = SimpleNamespace(key="user-key", email="me@example.test")
    report_ds_key = Key("automation", 1, "activity", 99, project="test-project")
    raw = DatastoreEntity(key=report_ds_key)
    raw.update(
        {
            "type": "report",
            "name": "Check Tasks",
            "origin": "automation",
            "parent": automation.key,
            "process": json.dumps(
                {
                    "report": {
                        "status": "complete",
                        "summary": "[NOTHING_TO_REPORT] No tasks found.",
                        "proposal": {
                            "summary": "[NOTHING_TO_REPORT] No tasks found.",
                            "answer_html": "<p>[NOTHING_TO_REPORT] No open tasks found.</p>",
                            "actions": [],
                        },
                    }
                }
            ),
        }
    )
    report = Entities.REPORT(raw)

    monkeypatch.setattr(
        automation_completion,
        "_resolve_owner_and_automation",
        lambda _r: (automation, user),
    )
    monkeypatch.setattr(automation_completion.Entities, "save_root", Mock())
    monkeypatch.setattr(automation_completion, "execute_mutation", Mock())
    monkeypatch.setattr(automation_completion.Entities, "touch", Mock())
    monkeypatch.setattr(automation_completion, "prune_automation_history", Mock())
    notify_mock = Mock()
    monkeypatch.setattr(
        automation_completion.notification_service,
        "create_ordinary_notification",
        notify_mock,
    )

    automation_completion.on_report_settled(report)
    stored_process = json.loads(str(report.db["process"]))
    assert "[NOTHING_TO_REPORT]" not in stored_process["report"]["proposal"]["answer_html"]
    assert "No open tasks found." in stored_process["report"]["proposal"]["answer_html"]
    notify_mock.assert_not_called()


def test_report_adapter_suppresses_deferred_notification_for_automations():
    from lagniappe.core.definitions import DeferredJobSpec, DeferredJobType
    from lagniappe.core.tools.deferred_jobs.adapters.reports import AIReportAdapter

    adapter = AIReportAdapter()
    user = SimpleNamespace(key="user-key")
    auto_spec = DeferredJobSpec(
        job_type=DeferredJobType.REPORT_AI,
        actor=user,
        inputs={"report": SimpleNamespace(origin="automation")},
    )
    web_spec = DeferredJobSpec(
        job_type=DeferredJobType.REPORT_AI,
        actor=user,
        inputs={"report": SimpleNamespace(origin="web")},
    )
    assert adapter.notification_policy_for(auto_spec) == "none"
    assert adapter.notification_policy_for(web_spec) == "pending"


def test_build_automation_email_includes_created_note_bodies():
    automation = _make_automation()
    report = SimpleNamespace(
        urlsafe_key="rep-note-email",
        status="complete",
        summary="Created a Home note.",
        proposal={
            "summary": "Created a Home note.",
            "answer_html": "<p>Created a Home note.</p>",
        },
        result={
            "actions": [
                {
                    "type": "create_note",
                    "status": "complete",
                    "body": "Daily Home Note — 1:40 PM PST",
                }
            ]
        },
    )
    _subject, text_body, html_body = build_automation_email(
        automation, report, base_url="https://lagniappe.example"
    )
    assert "Notes created:" in text_body
    assert "Daily Home Note — 1:40 PM PST" in text_body
    assert "Notes created" in html_body
    assert "Daily Home Note — 1:40 PM PST" in html_body


def test_search_nearby_places_text_query_uses_search_text_and_allowlist_drops_generic_store(
    monkeypatch,
):
    from lagniappe.core.tools.services import places as places_service

    assert "store" not in places_service.PUBLIC_NEARBY_PLACE_TYPES
    assert "place_of_worship" not in places_service.PUBLIC_NEARBY_PLACE_TYPES
    assert "convenience_store" in places_service.PUBLIC_NEARBY_PLACE_TYPES
    assert "church" in places_service.PUBLIC_NEARBY_PLACE_TYPES
    assert len(places_service.PUBLIC_NEARBY_PLACE_TYPES) <= 50
    assert len(places_service.PUBLIC_NEARBY_PLACE_TYPES) == len(
        set(places_service.PUBLIC_NEARBY_PLACE_TYPES)
    )

    seen_calls: list[tuple[str, dict]] = []

    def fake_request(_method, path, **kwargs):
        seen_calls.append((path, dict(kwargs.get("data") or {})))
        return {
            "places": [
                {
                    "id": "p-corner",
                    "displayName": {"text": "Webster Corner Market"},
                    "formattedAddress": "1413 Webster St, Oakland, CA",
                    "primaryTypeDisplayName": {"text": "Convenience Store"},
                    "location": {"latitude": 37.8044, "longitude": -122.2711},
                }
            ]
        }

    monkeypatch.setattr(places_service, "_request_places_json", fake_request)
    results = places_service.search_nearby_places(
        37.8044, -122.2712, radius_meters=100.0, query="corner market"
    )
    assert len(seen_calls) == 1
    path, body = seen_calls[0]
    assert path == "v1/places:searchText"
    assert body["textQuery"] == "corner market"
    assert body["rankPreference"] == "DISTANCE"
    assert body["locationBias"]["circle"]["radius"] == 250.0
    assert "includedTypes" not in body
    assert results[0]["name"] == "Webster Corner Market"


def test_tool_reports_channel_resolves_reports_and_automation_fingerprints(monkeypatch):
    from lagniappe.core.tools.database import utility as database_utility

    monkeypatch.setattr(
        database_utility,
        "DATA",
        SimpleNamespace(datastore=SimpleNamespace(key=lambda *parts: parts)),
    )

    assert database_utility.Fingerprint["report"].value == "reports"
    assert database_utility.Fingerprint["reports"].value == "reports"
    assert database_utility.Fingerprint["automation"].value == "reports"

    keys = database_utility.site_fingerprint_keys(("/reports/index",))
    assert keys == {"/reports/index": ("site", "reports")}


def test_normalize_inputs_and_draft_support_image_runtime_input(monkeypatch):
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.automations.automation_email_available",
        lambda: False,
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.automations.can_auto_execute_onsite_plan",
        lambda _u: True,
    )
    user = SimpleNamespace(access=lambda tier: tier in {AI.ASK, AI.CREATE})

    normalized = normalize_inputs({"types": ["image", "text", "voice", "unknown", "image"]})
    assert normalized["types"] == ["image", "text", "voice"]
    assert "image" in ai_automations.AUTOMATION_DRAFT_SCHEMA["properties"]["inputs"]["properties"]["types"]["items"]["enum"]

    manual_draft = _normalize_draft(
        {
            "title": "Identify Artwork",
            "prompt": "Identify the artist and artwork from the attached image.",
            "trigger": "manual",
            "schedule": {},
            "inputs": {"types": ["image", "text"], "text_placeholder": "Museum name"},
            "execution_mode": "answer_only",
            "delivery": {"notify": True},
            "unsupported_requests": [],
        },
        user,
        fallback_request="Identify artist from photo",
    )
    assert manual_draft["inputs"]["types"] == ["image", "text"]
    assert manual_draft["inputs"]["text_placeholder"] == "Museum name"

    scheduled_draft = _normalize_draft(
        {
            "title": "Scheduled photo",
            "prompt": "Check photo.",
            "trigger": "daily",
            "schedule": {"time": "09:00"},
            "inputs": {"types": ["image"]},
            "execution_mode": "answer_only",
            "delivery": {"notify": True},
            "unsupported_requests": [],
        },
        user,
        fallback_request="Check photo daily",
    )
    assert scheduled_draft["inputs"]["types"] == []
    assert any("image" in msg.lower() for msg in scheduled_draft["unsupported_requests"])


def test_prepare_automation_upload_manifest_and_runtime_instructions(monkeypatch):
    from lagniappe.core import exceptions
    from lagniappe.core.tools.automations import runner as automation_runner

    image_record = {
        "token": "tok-img",
        "input_name": automation_runner.IMAGE_UPLOAD_INPUT_NAME,
        "filename": "artwork.jpg",
        "content_type": "image/jpeg",
        "size": 2048,
    }
    voice_record = {
        "token": "tok-voice",
        "input_name": automation_runner.VOICE_UPLOAD_INPUT_NAME,
        "filename": "note.webm",
        "content_type": "audio/webm",
        "size": 1024,
    }

    prepared_both = automation_runner.prepare_automation_upload_manifest(
        [voice_record, image_record]
    )
    assert prepared_both is not None
    assert [item["input_name"] for item in prepared_both] == [
        automation_runner.VOICE_UPLOAD_INPUT_NAME,
        automation_runner.IMAGE_UPLOAD_INPUT_NAME,
    ]

    with pytest.raises(exceptions.ValidationError, match="Only image files"):
        automation_runner.prepare_automation_upload_manifest(
            [
                {
                    "token": "tok-bad",
                    "input_name": automation_runner.IMAGE_UPLOAD_INPUT_NAME,
                    "filename": "notes.pdf",
                    "content_type": "application/pdf",
                    "size": 512,
                }
            ]
        )

    with pytest.raises(exceptions.ValidationError, match="Only one image"):
        automation_runner.prepare_automation_upload_manifest([image_record, dict(image_record, token="tok-img-2")])

    automation = _make_automation(
        trigger="manual",
        inputs={"types": ["image"]},
        execution_mode="review",
    )
    user = SimpleNamespace(
        key="user-1",
        timezone="UTC",
        db={"timezone": "UTC"},
        is_authenticated=True,
        is_active=True,
        is_public=False,
        access=lambda _tier: True,
    )

    image_only_instructions = automation_runner._build_runtime_instructions(
        automation,
        user,
        trigger_source="manual",
        has_voice=False,
        has_image=True,
    )
    assert "Image input:" in image_only_instructions
    assert "file_usage='evidence'" in image_only_instructions
    assert "Voice input:" not in image_only_instructions

    both_instructions = automation_runner._build_runtime_instructions(
        automation,
        user,
        trigger_source="manual",
        has_voice=True,
        has_image=True,
    )
    assert "Voice input:" in both_instructions
    assert "Image input:" in both_instructions

    monkeypatch.setattr(automation_runner, "CONFIG", SimpleNamespace(AI_ENABLED=True))
    monkeypatch.setattr(automation, "allowed", lambda _action, user=None: True)
    with pytest.raises(exceptions.ValidationError, match="An image is required"):
        automation_runner.start_automation_run(
            automation,
            user,
            trigger_source="manual",
            upload_manifest=[voice_record],
        )


@pytest.fixture
def automation_store(monkeypatch):
    """Run real report creation and start guards against independent worker snapshots."""
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.automations import runner
    from lagniappe.core.tools.database import deferred_jobs, utility
    from lagniappe.core.tools.deferred_jobs import service

    owner_row = DatastoreEntity(Key("users", 99, project="test-project"))
    owner_row.update({"type": "user", "hash": "automation-owner", "active": True})
    user = Entities.USER(owner_row)
    item = _make_automation()
    item.user = user
    rows = {item.key: deepcopy(item.db), user.key: deepcopy(user.db)}
    jobs = []
    ids = count(1)
    monkeypatch.setattr(runner, "CONFIG", SimpleNamespace(AI_ENABLED=True))
    monkeypatch.setattr(runner, "user_timezone", lambda _: ZoneInfo("UTC"))
    monkeypatch.setattr(type(user), "access", lambda self, level: True)
    monkeypatch.setattr(Automation, "allowed", lambda self, action, user=None: True)
    monkeypatch.setattr("lagniappe.core.properties.common_entity.cache.check_hash", lambda *a, **kw: False)
    monkeypatch.setattr(utility, "create_key", lambda kind, parent: Key("activity", next(ids), parent=item.key))
    monkeypatch.setattr(utility, "create_named_key", lambda kind, name, actor: Key("jobs", name, parent=actor.key))
    monkeypatch.setattr("lagniappe.core.tools.database.get.entity", lambda key: deepcopy(rows.get(key)))

    def fetch(key, **kwargs):
        if key == user.key:
            return user
        for k, row in rows.items():
            if key in (k, k.to_legacy_urlsafe().decode()):
                return (Automation if k == item.key else Entities.REPORT)(deepcopy(row))
        return None

    def get_multi(keys, *, missing, transaction):
        missing.extend(DatastoreEntity(k) for k in keys if k not in rows)
        return [rows[k] for k in keys if k in rows]

    def save(entity, *, property_mask=None):
        if isinstance(entity, Entities.DEFERRED_JOB):
            return
        if property_mask is None:
            rows[entity.key] = deepcopy(entity.db)
        else:
            for field in property_mask:
                rows[entity.key][field] = deepcopy(entity.db.get(field))

    def save_mutations(writes, *, guards):
        utility.check_mutation_guards(None, guards)
        for entity, mask in writes:
            save(entity, property_mask=mask)

    def create_job(job, notification, lock, *, writes, guards):
        assert notification is lock is None
        save_mutations(writes, guards=guards)
        jobs.append(job)
        return {"created": True}

    monkeypatch.setattr(utility, "DATA", SimpleNamespace(datastore=SimpleNamespace(get_multi=get_multi)))
    monkeypatch.setattr(Entities, "fetch", lambda *keys, **kw: [fetch(k) for k in keys])
    monkeypatch.setattr(utility, "save_mutations", save_mutations)
    monkeypatch.setattr(Entities, "fetch_one", fetch)
    monkeypatch.setattr(Entities, "save_root", save)
    monkeypatch.setattr(Entities, "save", save)
    monkeypatch.setattr(Entities, "touch", Mock())
    monkeypatch.setattr(deferred_jobs, "create_deferred_job_if_absent", create_job)
    monkeypatch.setattr(deferred_jobs, "begin_deferred_job_dispatch", Mock(return_value=True))
    monkeypatch.setattr(deferred_jobs, "update_deferred_job_recovery_dispatch", Mock(return_value=True))
    monkeypatch.setattr(service, "_publish_operation_projection", Mock())
    monkeypatch.setattr(runner.DeferredJobs, "dispatch", Mock(return_value="task"))
    monkeypatch.setattr(runner.DeferredJobs, "dispatch_feedback", Mock())
    return SimpleNamespace(
        runner=runner, user=user, item=item, rows=rows, jobs=jobs, fetch=fetch,
    )


def test_interrupted_automation_start_can_retry(monkeypatch, automation_store):
    store = automation_store
    runner = store.runner
    with monkeypatch.context() as patch:
        patch.setattr(runner.DeferredJobs, "start", Mock(side_effect=TimeoutError))
        with pytest.raises(TimeoutError):
            runner.start_automation_run(store.item, store.user)
    assert store.fetch(store.item.key).active_report_key is None
    assert len(store.rows) == 2
    report, started = runner.start_automation_run(store.item, store.user)
    assert started
    assert store.fetch(report.key).deferred_job["key"] == store.jobs[0].urlsafe_key


def test_concurrent_automation_starts_share_one_claim(automation_store):
    store = automation_store
    stale = store.fetch(store.item.key)
    first, started = store.runner.start_automation_run(store.item, store.user)
    second, started_again = store.runner.start_automation_run(stale, store.user)
    assert started and not started_again
    assert first.key == second.key
    assert len(store.jobs) == 1
    assert len(store.rows) == 3
    assert store.fetch(store.item.key).active_report_key == first.urlsafe_key
    assert store.fetch(first.key).deferred_job["key"] == store.jobs[0].urlsafe_key


def test_automation_crash_after_claim_keeps_recoverable_job(monkeypatch, automation_store):
    store = automation_store
    reconcile = Mock()
    monkeypatch.setattr(store.runner.DeferredJobs, "_sync_reconciler", reconcile)

    with monkeypatch.context() as patch:
        patch.setattr(store.runner.DeferredJobs, "_sync_reconciler", Mock(side_effect=TimeoutError))
        with pytest.raises(TimeoutError):
            store.runner.start_automation_run(store.item, store.user)
    store.runner.DeferredJobs.dispatch.assert_not_called()
    assert store.jobs[0].start_completed is False
    assert store.jobs[0].dispatch_state == "pending"
    current = store.fetch(store.item.key)
    report, started = store.runner.start_automation_run(current, store.user)
    assert not started
    assert report.urlsafe_key == current.active_report_key
    assert report.deferred_job["key"] == store.jobs[0].urlsafe_key
    assert len(store.jobs) == 1
    reconcile.assert_called_once_with(required=True)


def test_automation_resumes_unlinked_pending_report_in_place(automation_store):
    import json

    store = automation_store
    pending, _ = store.runner.start_automation_run(store.item, store.user, quick_text="Original input")
    # Recreate the old two-write state from before deferred-job creation.
    row = store.rows[pending.key]
    process = json.loads(row["process"])
    process["report"].pop("deferred-job")
    row["process"] = json.dumps(process)
    store.jobs.clear()
    current = store.fetch(store.item.key)
    resumed, started = store.runner.start_automation_run(current, store.user, quick_text="Other input")
    assert not started
    assert resumed.key == pending.key
    assert store.fetch(pending.key).deferred_job["key"] == store.jobs[0].urlsafe_key
    assert store.jobs[0].parameters["auto_execute"] is False
    assert store.fetch(pending.key).automation_manifest["quick_text"] == "Original input"
    store.runner.start_automation_run(current, store.user)
    assert len(store.jobs) == 1
    assert len(store.rows) == 3


def test_scheduled_redelivery_after_completion_does_not_start_again(monkeypatch, automation_store):
    store = automation_store
    target = datetime(2026, 1, 1, 8, tzinfo=UTC)
    schedule = Mock(return_value=(datetime(2026, 1, 2, 8, tzinfo=UTC), "next"))
    monkeypatch.setattr(automation_scheduler, "schedule_next_task", schedule)
    monkeypatch.setattr(automation_completion, "prune_automation_history", Mock())
    for expected in ("started", "ignored"):
        outcome = store.runner.handle_scheduled_wakeup(
            store.item.urlsafe_key, 1, now=target, target_run_at=target
        )
        assert outcome["status"] == expected
        if expected == "started":
            report = store.fetch(outcome["report_key"])
            report.status = "complete"
            report.pending = False
            automation_completion.on_report_settled(report)
            assert store.fetch(store.item.key).active_report_key is None
    assert len(store.jobs) == schedule.call_count == 1
    # A worker that read before the first commit must also lose the claim
    # after settlement has returned the active pointer to its original value.
    winner, started = store.runner.start_automation_run(
        store.item, store.user, trigger_source="scheduled", target_run_at=target
    )
    assert not started and winner.urlsafe_key == store.item.last_report_key
    assert len(store.jobs) == 1


@pytest.mark.parametrize("race", [False, True])
@pytest.mark.parametrize("execution", [False, True])
def test_automation_cancellation_releases_only_its_own_claim(
    monkeypatch, automation_store, race, execution
):
    import json

    from lagniappe.core.tools.deferred_jobs.adapters import reports

    store = automation_store
    report, _ = store.runner.start_automation_run(store.item, store.user)
    job = store.jobs[0]
    job.status = "cancelled"
    context = SimpleNamespace(job=job, actor=store.user, parameters={}, inputs={"report": report})
    context.input = context.inputs.get
    if execution:
        report.properties.process.begin_execution()
        store.rows[report.key]["process"] = json.dumps(report.processes["process"])
        monkeypatch.setattr(reports.Entities, "save", Mock())
    monkeypatch.setattr(
        reports.external_operations, "save_plan_if_idle",
        Mock(return_value=reports.agent_api_store.PLAN_OPERATION_COMMITTED),
    )
    execute = automation_completion.execute_mutation

    def commit(plan, *, guards):
        if race:
            store.rows[store.item.key]["active_report_key"] = "newer-report"
        return execute(plan, guards=guards)

    monkeypatch.setattr(automation_completion, "execute_mutation", commit)
    adapter = reports.ReportExecutionAdapter() if execution else reports.AIReportAdapter()
    adapter.cleanup(context, terminal=True)
    current = store.fetch(store.item.key)
    assert context.inputs["report"].status == "cancelled"
    assert current.active_report_key == ("newer-report" if race else None)
    assert current.last_status == ("running" if race else "idle")
    assert current.consecutive_failures == 0


@pytest.mark.parametrize(
    ("input_kind", "expected_originals_first"),
    [
        (None, False),
        ("image", True),
        ("voice", True),
    ],
)
def test_start_automation_run_enables_originals_first_only_for_voice_or_image_uploads(
    monkeypatch, input_kind, expected_originals_first
):
    from lagniappe.core.definitions import AI
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.automations import runner as automation_runner
    from lagniappe.core.tools.deferred_jobs.service import DeferredJobs
    from testing.utility.ai_report_fakes import _test_user

    user = _test_user("orig-first-owner")
    monkeypatch.setattr(type(user), "access", lambda self, level: level in {AI.ASK, AI.CREATE})
    automation = _make_automation(
        trigger="manual",
        execution_mode="review",
    )
    monkeypatch.setattr(automation_runner, "CONFIG", SimpleNamespace(AI_ENABLED=True))
    monkeypatch.setattr(automation, "allowed", lambda _action, user=None: True)
    monkeypatch.setattr(automation_runner, "_active_report_still_running", lambda _a: None)
    monkeypatch.setattr(Entities, "save", lambda *_a, **_kw: None)
    monkeypatch.setattr(Entities, "save_root", lambda *_a, **_kw: None)
    monkeypatch.setattr(Entities, "touch", lambda *_a, **_kw: None)
    monkeypatch.setattr(DeferredJobs, "start", lambda *_a, **_kw: None)

    created_report = SimpleNamespace(
        urlsafe_key="report-auto-1",
        automation_manifest={"trigger_source": "manual"},
        name=automation.name,
        db={},
    )
    monkeypatch.setattr(Entities.REPORT, "create", lambda data: created_report)

    manifest = None
    if input_kind == "image":
        manifest = [{"input_name": automation_runner.IMAGE_UPLOAD_INPUT_NAME, "token": "t1"}]
    elif input_kind == "voice":
        manifest = [{"input_name": automation_runner.VOICE_UPLOAD_INPUT_NAME, "token": "t2"}]

    report, started = automation_runner.start_automation_run(
        automation,
        user,
        trigger_source="manual",
        upload_manifest=manifest,
    )
    assert started is True
    assert bool(report.db.get("originals_first")) is expected_originals_first


def test_delete_automation_cancels_active_jobs_retries_stale_and_clears_history_in_batch(
    monkeypatch,
):
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.ai import report_history
    from lagniappe.core.tools.automations import runner as automation_runner
    from lagniappe.core.tools.database import agent_api as agent_api_store
    from testing.utility.ai_report_fakes import _patch_fake_keys, _test_user

    _patch_fake_keys(monkeypatch)
    owner = _test_user("auto-del-owner")
    automation = _make_automation(trigger="daily")
    automation.scheduled_task_name = "sched-task-1"

    running_report = Entities.REPORT.create(
        {
            "user": owner,
            "parent": automation,
            "status": "running",
            "origin": "automation",
            "deferred_job": {"key": "active-job-1"},
            "proposal": {"summary": "Running", "actions": []},
        }
    )
    done_report = Entities.REPORT.create(
        {
            "user": owner,
            "parent": automation,
            "status": "complete",
            "origin": "automation",
            "proposal": {"summary": "Done", "actions": []},
        }
    )

    cancelled_schedules: list[str] = []
    cancelled_jobs: list[object] = []
    deleted_entities: list[object] = []
    commit_attempts: dict[str, int] = {}

    monkeypatch.setattr(
        automation_runner.automation_scheduler,
        "cancel_scheduled_task",
        lambda name: cancelled_schedules.append(name),
    )
    monkeypatch.setattr(
        automation_runner.database_automations,
        "all_automation_reports",
        lambda _k: [running_report.key, done_report.key],
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *keys, **_kw: [
            item
            for item in (running_report, done_report)
            if item.key in keys or item.urlsafe_key in keys
        ],
    )
    monkeypatch.setattr(
        report_history.Entities,
        "fetch_one",
        lambda key, **_kw: running_report if key == running_report.key else None,
    )
    monkeypatch.setattr(
        report_history.DeferredJobs,
        "cancel",
        lambda job: cancelled_jobs.append(job),
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.reporting.schema_updates.migration_pending",
        lambda _r: False,
    )

    from lagniappe.core.definitions import MutationOperation, MutationPlan

    def fake_commit(report, _snapshot, *entities):
        key = report.urlsafe_key
        commit_attempts[key] = commit_attempts.get(key, 0) + 1
        # Simulate job cancellation mutating running_report so the first delete sees STALE.
        if report is running_report and commit_attempts[key] == 1:
            return agent_api_store.PLAN_OPERATION_STALE, MutationPlan(
                MutationOperation.DELETE, effects=[]
            )
        return agent_api_store.PLAN_OPERATION_COMMITTED, MutationPlan(
            MutationOperation.DELETE, effects=[]
        )

    monkeypatch.setattr(
        report_history.external_operations, "commit_plan_delete_if_idle", fake_commit
    )
    monkeypatch.setattr(
        automation_runner.Entities,
        "delete",
        lambda *entities: deleted_entities.extend(entities),
    )

    automation_runner.delete_automation(automation, owner)

    assert cancelled_schedules == ["sched-task-1"]
    assert cancelled_jobs[0] == {"key": "active-job-1"}
    assert commit_attempts[running_report.urlsafe_key] == 2
    assert commit_attempts[done_report.urlsafe_key] == 1
    assert deleted_entities == [automation]


def test_start_automation_run_report_key_reuses_terminal_and_resumes_unstarted(
    monkeypatch, automation_store
):
    import json
    from lagniappe.core.entities import Entities

    store = automation_store
    ensure_recovery = Mock()
    monkeypatch.setattr(store.runner.DeferredJobs, "ensure_recovery", ensure_recovery)
    monkeypatch.setattr(automation_completion, "prune_automation_history", Mock())
    monkeypatch.setattr(
        automation_completion.notification_service,
        "create_ordinary_notification",
        Mock(),
    )
    report_key = Key("activity", "email-auto-digest", parent=store.item.key, project="test-project")

    first, started_first = store.runner.start_automation_run(
        store.item, store.user, trigger_source="email", report_key=report_key
    )
    assert started_first is True
    assert first.key == report_key
    assert len(store.jobs) == 1

    # Simulate the run finishing before the webhook retry arrives.
    finished = store.fetch(report_key)
    finished.status = "complete"
    finished.pending = False
    store.rows[report_key]["process"] = json.dumps(finished.processes["process"])
    automation_completion.on_report_settled(finished)
    ensure_recovery.assert_not_called()

    reused, started_retry = store.runner.start_automation_run(
        store.fetch(store.item.key),
        store.user,
        trigger_source="email",
        report_key=report_key,
    )
    assert started_retry is False
    assert reused.key == report_key
    assert len(store.jobs) == 1
    ensure_recovery.assert_not_called()

    # Simulate a crash that persisted a pending deterministic report without a deferred job.
    resume_key = Key("activity", "email-auto-resume", parent=store.item.key, project="test-project")
    orphan = Entities.REPORT.create(
        {
            "parent": store.item,
            "user": store.user,
            "name": store.item.name,
            "origin": "automation",
            "status": "pending",
            "pending": True,
            "automation_manifest": {"trigger_source": "email"},
        },
        key=resume_key,
    )
    orphan.db["process"] = json.dumps(orphan.processes["process"])
    store.rows[resume_key] = deepcopy(orphan.db)
    resumed, started_resume = store.runner.start_automation_run(
        store.fetch(store.item.key),
        store.user,
        trigger_source="email",
        report_key=resume_key,
    )
    assert started_resume is False
    assert resumed.key == resume_key
    assert len(store.jobs) == 2
    saved_process = json.loads(store.rows[resume_key]["process"])
    assert saved_process["report"]["deferred-job"]["key"] == store.jobs[1].urlsafe_key


def test_on_report_failed_commits_marker_atomically_and_finishes_tail_on_retry(
    monkeypatch, automation_store
):
    import json
    from lagniappe.core.entities.automation import MAX_CONSECUTIVE_FAILURES

    store = automation_store
    store.item.consecutive_failures = MAX_CONSECUTIVE_FAILURES - 1
    store.item.scheduled_task_name = "task-to-cancel"
    store.rows[store.item.key] = deepcopy(store.item.db)

    report, _ = store.runner.start_automation_run(
        store.item, store.user, trigger_source="scheduled"
    )
    manifest = dict(report.automation_manifest or {})
    manifest["trigger_source"] = "scheduled"
    report.automation_manifest = manifest
    report.status = "failed"
    report.pending = False
    report.db["process"] = json.dumps(report.processes["process"])
    store.rows[report.key] = deepcopy(report.db)

    monkeypatch.setattr(automation_completion, "prune_automation_history", Mock())
    notify = Mock()
    monkeypatch.setattr(
        automation_completion.notification_service,
        "create_ordinary_notification",
        notify,
    )
    cancel = Mock()
    monkeypatch.setattr(
        automation_completion.automation_scheduler,
        "cancel_scheduled_task",
        cancel,
    )

    # First attempt fails before atomic commit: failure_recorded must not be saved.
    real_execute = automation_completion.execute_mutation
    with monkeypatch.context() as patch:
        patch.setattr(
            automation_completion,
            "execute_mutation",
            Mock(side_effect=TimeoutError("datastore hiccup")),
        )
        with pytest.raises(TimeoutError):
            automation_completion.on_report_failed(store.fetch(report.key), "boom")
    reloaded = store.fetch(report.key)
    assert not (reloaded.automation_manifest or {}).get("failure_recorded")
    assert store.fetch(store.item.key).consecutive_failures == MAX_CONSECUTIVE_FAILURES - 1
    assert store.fetch(store.item.key).enabled is True

    # Second attempt commits atomically, then crashes during cancel_scheduled_task.
    cancel.side_effect = RuntimeError("cloud tasks outage")
    with pytest.raises(RuntimeError, match="cloud tasks outage"):
        automation_completion.on_report_failed(store.fetch(report.key), "boom")
    after_commit = store.fetch(store.item.key)
    assert after_commit.consecutive_failures == MAX_CONSECUTIVE_FAILURES
    assert after_commit.enabled is False
    assert after_commit.schedule_generation == 2
    assert after_commit.active_report_key is None
    mid_report = store.fetch(report.key)
    assert mid_report.automation_manifest["failure_recorded"] is True
    assert not mid_report.automation_manifest.get("failure_settled")
    notify.assert_not_called()

    # Third attempt skips incrementing again and finishes the tail side effects.
    cancel.side_effect = None
    monkeypatch.setattr(automation_completion, "execute_mutation", real_execute)
    automation_completion.on_report_failed(store.fetch(report.key), "boom")
    assert store.fetch(store.item.key).consecutive_failures == MAX_CONSECUTIVE_FAILURES
    assert cancel.call_count == 2
    assert cancel.call_args_list[-1].args == ("task-to-cancel",)
    notify.assert_called_once()
    assert store.fetch(report.key).automation_manifest["failure_settled"] is True


def test_handle_scheduled_wakeup_fences_stale_generation_and_cancels_orphan_task(
    monkeypatch, automation_store
):
    from lagniappe.core.entities import Entities
    from lagniappe.core.entities.automation import MAX_CONSECUTIVE_FAILURES

    store = automation_store
    now = datetime(2026, 1, 1, 9, tzinfo=UTC)
    next_run = datetime(2026, 1, 2, 8, tzinfo=UTC)
    cancel = Mock()
    monkeypatch.setattr(automation_scheduler, "cancel_scheduled_task", cancel)

    # Site 2: schedule edited while enqueueing next wakeup -> cancel orphan task.
    def race_schedule(_auto, _user, *, now=None):
        store.rows[store.item.key]["schedule_generation"] = 2
        return next_run, "orphan-task"

    monkeypatch.setattr(automation_scheduler, "schedule_next_task", race_schedule)
    outcome = store.runner.handle_scheduled_wakeup(store.item.urlsafe_key, 1, now=now)
    assert outcome == {"status": "ignored", "reason": "stale-generation"}
    cancel.assert_called_once_with("orphan-task")
    assert store.fetch(store.item.key).scheduled_task_name is None

    # Site 3: blocked wakeup at threshold bumps generation and cancels only after commit.
    cancel.reset_mock()
    store.rows[store.item.key]["schedule_generation"] = 2
    store.rows[store.item.key]["consecutive_failures"] = MAX_CONSECUTIVE_FAILURES - 1
    monkeypatch.setattr(
        automation_scheduler, "schedule_next_task", Mock(return_value=(next_run, "next-task"))
    )
    monkeypatch.setattr(
        store.runner,
        "start_automation_run",
        Mock(side_effect=PermissionError("lost access")),
    )
    blocked = store.runner.handle_scheduled_wakeup(store.item.urlsafe_key, 2, now=now)
    assert blocked == {"status": "blocked", "reason": "lost access"}
    paused = store.fetch(store.item.key)
    assert paused.enabled is False
    assert paused.schedule_generation == 3
    assert paused.consecutive_failures == MAX_CONSECUTIVE_FAILURES
    cancel.assert_called_once_with("next-task")

    # Site 3 stale race: does not cancel newer generation's task.
    cancel.reset_mock()
    store.rows[store.item.key]["enabled"] = True
    store.rows[store.item.key]["schedule_generation"] = 3
    store.rows[store.item.key]["consecutive_failures"] = MAX_CONSECUTIVE_FAILURES - 1

    def race_block(*_args, **_kwargs):
        store.rows[store.item.key]["schedule_generation"] = 4
        raise PermissionError("lost access")

    monkeypatch.setattr(store.runner, "start_automation_run", race_block)
    stale_blocked = store.runner.handle_scheduled_wakeup(store.item.urlsafe_key, 3, now=now)
    assert stale_blocked == {"status": "ignored", "reason": "stale-generation"}
    cancel.assert_not_called()
    assert store.fetch(store.item.key).enabled is True

    # Site 1: inactive owner pause respects schedule_generation guard.
    store.rows[store.item.key]["schedule_generation"] = 4
    inactive_user = Entities.USER(deepcopy(store.user.db))
    inactive_user.active = False

    def race_fetch(key, **kwargs):
        if key == store.user.key:
            store.rows[store.item.key]["schedule_generation"] = 5
            return inactive_user
        return Automation(deepcopy(store.rows[store.item.key]))

    monkeypatch.setattr(store.runner.Entities, "fetch_one", race_fetch)
    stale_pause = store.runner.handle_scheduled_wakeup(store.item.urlsafe_key, 4, now=now)
    assert stale_pause == {"status": "ignored", "reason": "stale-generation"}
    assert store.fetch(store.item.key).enabled is True
