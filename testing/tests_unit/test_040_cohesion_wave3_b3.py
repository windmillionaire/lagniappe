"""Wave 3 Bucket 3 unit tests: AI, Automations, Inbound Email & Plan Actions."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

from google.cloud.datastore import Entity as DatastoreEntity, Key
import pytest

from lagniappe.core import exceptions
from lagniappe.core.definitions import AI
from lagniappe.core.entities import Entities
from lagniappe.core.entities.automation import Automation
from lagniappe.core.entities.note import Note
from lagniappe.core.properties.automation import (
    normalize_delivery,
    normalize_execution_mode,
    normalize_inputs,
    normalize_schedule,
    normalize_slug,
)
from lagniappe.core.tools.ai import auto_execute as ai_auto_execute
from lagniappe.core.tools.ai import references as ai_references
from lagniappe.core.tools.ai.reporting import entity_updates
from lagniappe.core.tools.ai.reporting.proposals.validation import validate_proposal
from lagniappe.core.tools.automations import completion as automation_completion
from lagniappe.core.tools.automations import runner as automation_runner
from lagniappe.core.tools.email import ai as ai_email
from lagniappe.core.tools.email import automations as email_automations
from lagniappe.core.tools.email import smtp as smtp_email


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


def test_reopen_task_is_allowed_for_auto_execute_and_delete_note_is_blocked():
    assert "reopen_task" not in ai_auto_execute.DELETE_ACTION_TYPES
    assert "delete_note" in ai_auto_execute.DELETE_ACTION_TYPES

    reopen_pause = ai_auto_execute.review_required_reason(
        {"actions": [{"type": "reopen_task", "data": {"task": "t1"}}]}
    )
    assert reopen_pause is None

    delete_note_pause = ai_auto_execute.review_required_reason(
        {"actions": [{"type": "delete_note", "data": {"note": "n1"}}]}
    )
    assert delete_note_pause is not None


def test_reopen_task_followed_by_update_task_simulates_and_wires_dependency(monkeypatch):
    page_row = DatastoreEntity(Key("instances", 10, project="test-project"))
    page_row.update({"type": "page", "name": "Pump Room", "hash": "pumproom0001", "active": True})
    page = Entities.PAGE(page_row)

    task_row = DatastoreEntity(Key("instances", 11, project="test-project"))
    task_row.update(
        {
            "type": "task",
            "name": "Pump Inspection",
            "hash": "pumpinsp0001",
            "active": True,
            "completed": True,
            "completed_on": datetime(2026, 12, 1, tzinfo=UTC),
            "due_date": datetime(2026, 12, 1, tzinfo=UTC),
            "page": page.key,
        }
    )
    task = Entities.TASK(task_row)
    task.attach({page.key: page}, resolved_keys={page.key})
    task.allowed = lambda action, user=None: True  # type: ignore[method-assign]
    user = SimpleNamespace(
        key="u1",
        is_authenticated=True,
        is_admin=True,
        is_owner=True,
        has_permission=lambda _entity, _action: True,
    )

    monkeypatch.setattr(
        entity_updates.Entities,
        "fetch",
        staticmethod(lambda *ids, **_kw: [task]),
    )

    proposal = {
        "summary": "Reopen and rename task",
        "actions": [
            {"id": "reopen_1", "type": "reopen_task", "data": {"task": task.urlsafe_key}},
            {
                "id": "update_1",
                "type": "update_task",
                "data": {"entity": task.urlsafe_key, "changes": {"name": "Pump Inspection v2"}},
            },
        ],
    }

    entity_updates.prepare_entity_updates(proposal, user)  # type: ignore[arg-type]
    update_action = proposal["actions"][1]
    assert "reopen_1" in (update_action.get("depends_on") or [])
    assert update_action["_entity_update"]["after"]["name"] == "Pump Inspection v2"


def test_create_task_rejects_assigned_to_when_completed(monkeypatch):
    monkeypatch.setattr(
        ai_references,
        "normalize_hash_references",
        lambda payload, **_kw: payload,
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.reporting.proposals.validation.normalize_hash_references",
        lambda payload, **_kw: payload,
    )
    with pytest.raises(exceptions.AIException, match="cannot assign a completed occurrence"):
        validate_proposal(
            {
                "summary": "Bad task",
                "actions": [
                    {
                        "type": "create_task",
                        "data": {
                            "page": "page-key-1",
                            "name": "Already done",
                            "completed": True,
                            "assigned_to": "user-page-key-2",
                        },
                    }
                ],
            },
            allowed_actions={"create_task"},
        )


def test_note_ai_readable_by_hides_other_users_private_notes_even_for_admins():
    alice = SimpleNamespace(
        key="alice-key",
        is_authenticated=True,
        is_admin=False,
        is_owner=False,
        is_demo_guest=False,
    )
    admin = SimpleNamespace(
        key="admin-key",
        is_authenticated=True,
        is_admin=True,
        is_owner=True,
        is_demo_guest=False,
    )

    private_row = DatastoreEntity(Key("activity", 71, project="test-project"))
    private_row.update({"type": "note", "user": "alice-key", "visibility": "private", "scope": "home"})
    private_note = Note(private_row)
    private_note.properties.user._key = "alice-key"

    assert private_note.ai_readable_by(alice) is True
    assert private_note.ai_readable_by(admin) is False

    shared_row = DatastoreEntity(Key("activity", 72, project="test-project"))
    shared_row.update({"type": "note", "user": "alice-key", "visibility": "everyone", "scope": "home"})
    shared_note = Note(shared_row)
    shared_note.properties.user._key = "alice-key"
    assert shared_note.ai_readable_by(admin) is True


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
        automation_completion, "_resolve_owner_and_automation", lambda _r: (automation, user)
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
    assert automation.scheduled_task_name == "projects/p/locations/l/queues/q/tasks/next"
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
        automation_completion, "_resolve_owner_and_automation", lambda _r: (automation, user)
    )
    monkeypatch.setattr(automation_completion.Entities, "save_root", Mock())
    monkeypatch.setattr(automation_completion.Entities, "touch", Mock())
    monkeypatch.setattr(automation_completion, "execute_mutation", Mock())
    monkeypatch.setattr(automation_completion, "prune_automation_history", Mock())
    monkeypatch.setattr(
        automation_completion.notification_service, "create_ordinary_notification", Mock()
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


def test_smtp_reply_to_and_automation_email_footer():
    sent_messages = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None, context=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context=None):
            pass

        def login(self, user, pwd):
            pass

        def send_message(self, message):
            sent_messages.append(message)

    smtp_cfg = {
        "provider": "smtp",
        "service": "SMTP",
        "host": "smtp.example.test",
        "port": 587,
        "security": "starttls",
        "username": "u",
        "password": "p",
        "senderEmail": "noreply@example.test",
        "senderName": "Lagniappe",
    }

    smtp_email.send_email(
        "user@example.test",
        "Digest",
        "Plain body",
        "<p>HTML body</p>",
        config=smtp_cfg,
        smtp_factory=FakeSMTP,  # type: ignore[arg-type]
        reply_to="ai@example.test\r\nBcc: evil@attacker.test",
    )
    assert len(sent_messages) == 1
    assert sent_messages[0]["Reply-To"] is None

    sent_messages.clear()
    smtp_email.send_email(
        "user@example.test",
        "Digest",
        "Plain body",
        "<p>HTML body</p>",
        config=smtp_cfg,
        smtp_factory=FakeSMTP,  # type: ignore[arg-type]
        reply_to="ai@example.test",
    )
    assert sent_messages[0]["Reply-To"] == "ai@example.test"

    auto = _make_automation(name="Weekly Summary")
    rep = SimpleNamespace(
        urlsafe_key="rep-1",
        status="complete",
        summary="Done",
        proposal={"summary": "Done"},
        result=None,
    )
    _subject, text_body, html_body = email_automations.build_automation_email(
        auto, rep, base_url="https://app.example.test", reply_to="ai@example.test"  # type: ignore[arg-type]
    )
    assert "Reply to this email to follow up with AI." in text_body
    assert "Reply to this email to follow up with AI." in html_body


def test_inbound_email_plus_addressing_note_and_automation_triggers(monkeypatch):
    config = {
        "provider": "resend",
        "enabled": True,
        "domain": "mail.example.test",
        "resend": {
            "inboundApiKey": "in-key",
            "sendingApiKey": "send-key",
            "senderEmail": "noreply@mail.example.test",
            "senderName": "Lagniappe",
            "webhookSecret": "whsec_test",
            "domainId": "d1",
            "webhookId": "w1",
        },
    }
    assert ai_email._validate_recipient(["ai@mail.example.test"], config) == ("ai", None)
    assert ai_email._validate_recipient(["ai+note@mail.example.test"], config) == (
        "ai",
        "note",
    )
    assert ai_email._validate_recipient(
        ["ai+Morning_Brief@mail.example.test"], config
    ) == ("ai", "morning-brief")
    with pytest.raises(ai_email.AIEmailRejection):
        ai_email._validate_recipient(
            ["ai@mail.example.test", "ai+note@mail.example.test"], config
        )

    assert normalize_slug("Morning Briefing!") == "morning-briefing"
    with pytest.raises(ValueError, match="reserved"):
        normalize_slug("note")

    user = SimpleNamespace(
        key="u-key",
        urlsafe_key="u-urlsafe",
        email="alice@example.test",
        is_public=False,
        active=True,
        access=lambda level: level in {AI.ASK, AI.CREATE},
    )
    saved_notes = []
    sent_replies = []

    class FakeClient:
        def send_email(self, payload, *, idempotency_key):
            sent_replies.append((payload, idempotency_key))
            return {"id": "sent-1"}

    monkeypatch.setattr(
        Entities.NOTE,
        "save_idempotent",
        classmethod(lambda cls, data, offline_id=None: saved_notes.append((data, offline_id)) or SimpleNamespace()),
    )
    monkeypatch.setattr(Entities, "touch", Mock())
    monkeypatch.setattr(ai_email, "_site_home_url", lambda _cfg=None: "https://app.example.test/")

    msg = ai_email.InboundMessage(
        provider_message_id="msg-1",
        sender="alice@example.test",
        recipients=("ai+note@mail.example.test",),
        subject="Gate code",
        text_body="4829",
        headers={},
        received_at="2026-12-18T00:00:00Z",
        attachments=(),
        tag="note",
    )
    ai_email._create_email_note(msg, user, (), "digest12345", config, FakeClient())
    assert len(saved_notes) == 1
    note_data, offline_id = saved_notes[0]
    assert note_data["visibility"] == "private"
    assert note_data["scope"] == "home"
    assert note_data["body"] == "Gate code\n\n4829"
    assert offline_id.startswith("email-note-")
    assert sent_replies[0][0]["subject"] == "Note saved to Home"

    from lagniappe.core.tools.automations import targets as automation_targets

    monkeypatch.setattr(
        automation_targets, "find_user_automation_by_slug", lambda _u, _s: None
    )
    unknown_msg = ai_email.InboundMessage(
        provider_message_id="msg-2",
        sender="alice@example.test",
        recipients=("ai+missing-slug@mail.example.test",),
        subject="Run",
        text_body="Go",
        headers={},
        received_at="2026-12-18T00:00:00Z",
        attachments=(),
        tag="missing-slug",
    )
    with pytest.raises(ai_email.AIEmailRejection) as err:
        ai_email._trigger_email_automation(
            unknown_msg, user, (), "digest999", config, FakeClient()
        )
    assert err.value.code == "automation_not_found"

    loc_auto = _make_automation(name="Check-in", trigger="manual", inputs=["location"])
    monkeypatch.setattr(
        automation_targets, "find_user_automation_by_slug", lambda _u, _s: loc_auto
    )
    loc_msg = ai_email.InboundMessage(
        provider_message_id="msg-3",
        sender="alice@example.test",
        recipients=("ai+check-in@mail.example.test",),
        subject="Here",
        text_body="",
        headers={},
        received_at="2026-12-18T00:00:00Z",
        attachments=(),
        tag="check-in",
    )
    with pytest.raises(ai_email.AIEmailRejection) as err2:
        ai_email._trigger_email_automation(
            loc_msg, user, (), "digest888", config, FakeClient()
        )
    assert err2.value.code == "automation_inputs_unsupported"


def test_saved_filter_condition_description_uses_details_and_readable_comparator():
    from lagniappe.core.definitions import Comparator
    from lagniappe.core.tools.filters.ai_query import (
        _describe_saved_filter_conditions,
        _saved_filter_fallback_name,
    )

    text_field = SimpleNamespace(filter_label="Short Text")
    bool_field = SimpleNamespace(filter_label="Checkbox")
    cond_text = SimpleNamespace(
        field=text_field,
        comparator=Comparator.SUBSTRING,
        details={"field": text_field, "type": "string", "text": "contains", "status": "SUBSTRING", "value": "old"},
    )
    cond_bool = SimpleNamespace(
        field=bool_field,
        comparator=Comparator.IS_TRUE,
        details={"field": bool_field, "type": "boolean", "text": "is true", "status": "IS_TRUE", "value": None},
    )
    saved = SimpleNamespace(conditions=[cond_text, cond_bool])

    described = _describe_saved_filter_conditions(saved)  # type: ignore[arg-type]
    assert described == [
        {"field": "Short Text", "comparator": "contains", "display": "old"},
        {"field": "Checkbox", "comparator": "is", "display": "True"},
    ]
    assert _saved_filter_fallback_name(described, "Wave 1") == "Short Text contains old & Checkbox is True"

    form_field = SimpleNamespace(filter_label="Form")
    cond_dict_or = SimpleNamespace(
        field=form_field,
        comparator=Comparator.EQUALS,
        details={
            "field": form_field,
            "type": "entity",
            "text": "is",
            "status": "EQUALS",
            "or": [{"name": "All Field Types (Page)", "kind": "form"}],
        },
    )
    assert _describe_saved_filter_conditions(SimpleNamespace(conditions=[cond_dict_or])) == [  # type: ignore[arg-type]
        {"field": "Form", "comparator": "is", "display": "All Field Types (Page)"}
    ]


def test_copy_entity_preserves_reopen_completion_transition_for_same_batch_update():
    from lagniappe.core.tools.entity_patches import _copy_entity
    from lagniappe.core.tools.forms.definitions import (
        _completion_projection,
        validate_completion_write,
    )

    task_row = DatastoreEntity(Key("instances", 905, project="test-project"))
    task_row.update({"type": "task", "name": "Pump", "completed": False})
    task = Entities.TASK(task_row)
    persisted = {"completed": True, "completed_submission": {"version": 1}, "completed_on": None}
    task._completion_transition = {"action": "reopen", "envelope": {"version": 1}}
    task._completion_write_guards = [(task.key, _completion_projection(persisted))]

    copied = _copy_entity(task)
    assert copied._completion_transition == task._completion_transition
    assert copied._completion_write_guards == task._completion_write_guards
    validate_completion_write(copied, persisted)


def test_execution_batch_commit_and_publish_support_project_documents(monkeypatch):
    from contextlib import nullcontext
    from lagniappe.core.tools.ai.reporting.execution import batch as execution_batch

    proj_row = DatastoreEntity(Key("models", 901, project="test-project"))
    proj_row.update({"type": "project", "name": "Test Project", "hash": "projdoc00001"})
    project = Entities.PROJECT(proj_row)

    rep_row = DatastoreEntity(Key("activity", 902, project="test-project"))
    rep_row.update({"type": "report", "name": "Plan", "hash": "repproj00001"})
    report = Entities.REPORT(rep_row)

    workspace = execution_batch.WorkingEntities()
    workspace.remember(project)
    result = {"status": "complete", "actions": []}
    batch = execution_batch.ExecutionBatch(report, result, workspace, lambda: None)  # type: ignore[arg-type]

    monkeypatch.setattr(
        execution_batch, "document_seed", lambda _entity: {"ydoc": None, "fingerprint": None, "markup": None}
    )
    monkeypatch.setattr(
        execution_batch.documents, "document_write_lock", lambda _sync_id: nullcontext()
    )
    monkeypatch.setattr(
        execution_batch.documents,
        "current_document_state",
        lambda _sync_id, **_kw: {"ydoc": None, "updates": []},
    )
    published = []
    monkeypatch.setattr(
        execution_batch.documents,
        "publish_document_checkpoint",
        lambda sync_id, **_kw: published.append(sync_id),
    )
    saved_calls = []
    monkeypatch.setattr(
        execution_batch.Entities,
        "save",
        staticmethod(lambda *items, **_kw: saved_calls.append(items)),
    )

    batch.add_document(project)
    batch.commit()
    assert len(saved_calls) == 2
    assert published == [project.properties.document.sync_id]


def test_acting_as_user_binds_context_user_for_background_workers():
    from lagniappe.core.tools.auth.context import acting_as_user, current_context_user

    before = current_context_user()
    worker_user = SimpleNamespace(key="worker-u1", is_authenticated=True, is_admin=True)
    assert before is not worker_user
    with acting_as_user(worker_user):  # type: ignore[arg-type]
        assert current_context_user() is worker_user
    assert current_context_user() is before


def test_automation_draft_resolves_target_ref_from_inventory(monkeypatch):
    from lagniappe.core.tools.ai import automations as ai_automations
    from lagniappe.core.tools.automations import targets as automation_targets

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
