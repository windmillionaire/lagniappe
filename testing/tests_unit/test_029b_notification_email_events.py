"""Ordinary-notification, mention, and assignment email contracts."""

from datetime import datetime, timedelta, UTC
from types import SimpleNamespace

from flask import Flask, request
from google.cloud.datastore import Entity as DatastoreEntity
import pytest

from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import notification_email as email_database
from lagniappe.core.tools.database.core import KINDS
from lagniappe.core.tools.email.notifications import capture as email_capture
from lagniappe.core.tools.email.notifications import delivery as email_delivery
from lagniappe.core.tools.email.notifications import links as email_links
from lagniappe.core.tools.email.notifications import presentation as email_presentation
from testing.utility.notification_email_fakes import (
    MemoryDatastore,
    task_recorder,
    user_row,
)


pytestmark = pytest.mark.unit


def test_managed_local_test_origin_ignores_request_host_headers(monkeypatch):
    configuration = SimpleNamespace(
        testing=True,
        hosted_e2e=False,
        BASE_URL="http://127.0.0.1:8081",
        APP_URL="https://app.example.test",
        GOOGLE_LOGIN_URI="https://app.example.test/users/login",
    )
    monkeypatch.setattr(email_links, "CONFIG", configuration)
    monkeypatch.setenv("LAGNIAPPE_TEST_SESSION_MODE", "local-e2e")
    app = Flask(__name__)

    with app.test_request_context(
        "/",
        headers={
            "Host": "credential-thief.invalid",
            "X-Forwarded-Host": "forwarded-thief.invalid",
        },
    ):
        assert request.host == "credential-thief.invalid"
        assert request.headers["X-Forwarded-Host"] == "forwarded-thief.invalid"
        assert email_links.origin() == "http://127.0.0.1:8081"
        assert email_links.absolute_url("/api/v1/plans") == (
            "http://127.0.0.1:8081/api/v1/plans"
        )

    configuration.hosted_e2e = True
    assert email_links.origin() == "https://app.example.test"
    configuration.hosted_e2e = False
    monkeypatch.delenv("LAGNIAPPE_TEST_SESSION_MODE")
    assert email_links.origin() == "https://app.example.test"
    monkeypatch.setenv("LAGNIAPPE_TEST_SESSION_MODE", "local-e2e")
    configuration.testing = False
    assert email_links.origin() == "https://app.example.test"


def test_immediate_notification_is_delayed_escaped_and_delivered(monkeypatch):
    now = datetime(2026, 8, 15, 12, tzinfo=UTC)
    store = MemoryDatastore()
    monkeypatch.setattr(email_database.DATA, "_datastore_client", store)
    tasks = task_recorder(monkeypatch)
    recipient = user_row("recipient", now)
    source_key = store.key(KINDS.activity.value, "notice", parent=recipient.key)
    source = DatastoreEntity(key=source_key)
    source.update({"type": "notification", "notification_type": "ordinary"})
    store.put(source)

    assert (
        email_capture.record_notification(
            SimpleNamespace(notification_type="aggregate", pending=False),
            now=now,
        )
        is None
    )
    assert (
        email_capture.record_notification(
            SimpleNamespace(notification_type="ordinary", pending=True),
            now=now,
        )
        is None
    )

    delivery = email_capture.record_notification(
        SimpleNamespace(
            key=source_key,
            parent=recipient,
            body="Ready <b>now</b>",
            target=None,
            notification_type="ordinary",
            pending=False,
        ),
        now=now,
    )

    replay = email_capture.record_notification_event(
        recipient,
        source_key,
        body="Ready <b>now</b>",
        target=None,
        now=now,
    )

    assert replay.key == delivery.key
    assert delivery["due_at"] == now + timedelta(minutes=5)
    assert tasks[0]["task_id"] == tasks[1]["task_id"]

    class UnloadedTargetNotification(SimpleNamespace):
        @property
        def target(self):
            raise AssertionError("record_notification accessed an unloaded target")

    unloaded_source_key = store.key(
        KINDS.activity.value,
        "unloaded-target-notice",
        parent=recipient.key,
    )
    unloaded_target_key = store.key("page", "unloaded-target")
    unloaded_target = SimpleNamespace(url="/pages/unloaded-target")

    def fetch_unloaded_target(identifier, **_kwargs):
        assert identifier == unloaded_target_key
        return unloaded_target

    monkeypatch.setattr(
        email_capture.Entities,
        "fetch_one",
        fetch_unloaded_target,
    )
    unloaded_delivery = email_capture.record_notification(
        UnloadedTargetNotification(
            key=unloaded_source_key,
            parent=recipient,
            body="Target was not hydrated",
            properties=SimpleNamespace(
                target=SimpleNamespace(is_set=False, key=unloaded_target_key)
            ),
            notification_type="ordinary",
            pending=False,
        ),
        now=now,
    )
    assert unloaded_delivery["target_path"] == unloaded_target.url

    sent = []
    monkeypatch.setattr(
        email_delivery.Entities,
        "fetch_one",
        lambda *_args, **_kwargs: recipient,
    )
    monkeypatch.setattr(
        email_delivery.presence,
        "recently_active",
        lambda *_args, **_kwargs: False,
    )
    monkeypatch.setattr(
        email_presentation.smtp,
        "send_email",
        lambda *args, **kwargs: sent.append((args, kwargs)) or True,
    )

    result = email_delivery.deliver(
        delivery.key.to_legacy_urlsafe().decode(),
        now=now + timedelta(minutes=5),
    )

    assert result == {"state": "sent"}
    assert sent[0][0][0] == "recipient@example.test"
    assert "Ready &lt;b&gt;now&lt;/b&gt;" in sent[0][0][3]
    assert store.get(delivery.key)["state"] == "sent"

    active_source_key = store.key(
        KINDS.activity.value,
        "active-notice",
        parent=recipient.key,
    )
    active_source = DatastoreEntity(key=active_source_key)
    active_source.update({"type": "notification", "notification_type": "ordinary"})
    store.put(active_source)
    active_delivery = email_capture.record_notification_event(
        recipient,
        active_source_key,
        body="Visible on site",
        now=now + timedelta(minutes=10),
    )
    monkeypatch.setattr(
        email_delivery.presence,
        "recently_active",
        lambda *_args, **_kwargs: True,
    )

    assert email_delivery.deliver(
        active_delivery.key.to_legacy_urlsafe().decode(),
        now=now + timedelta(minutes=15),
    ) == {"state": "suppressed"}
    assert len(sent) == 1

    retry_source_key = store.key(
        KINDS.activity.value,
        "retry-notice",
        parent=recipient.key,
    )
    retry_source = DatastoreEntity(key=retry_source_key)
    retry_source.update({"type": "notification", "notification_type": "ordinary"})
    store.put(retry_source)
    retry_delivery = email_capture.record_notification_event(
        recipient,
        retry_source_key,
        body="Retry provider delivery",
        now=now + timedelta(minutes=20),
    )
    monkeypatch.setattr(
        email_delivery.presence,
        "recently_active",
        lambda *_args, **_kwargs: False,
    )
    monkeypatch.setattr(
        email_presentation.smtp,
        "send_email",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("SMTP unavailable")
        ),
    )

    with pytest.raises(RuntimeError, match="SMTP unavailable"):
        email_delivery.deliver(
            retry_delivery.key.to_legacy_urlsafe().decode(),
            now=now + timedelta(minutes=25),
        )
    retry_row = store.get(retry_delivery.key)
    assert retry_row["state"] == "pending"
    assert "lease_token" not in retry_row
    assert "lease_expires" not in retry_row

    monkeypatch.setattr(
        email_presentation.smtp,
        "send_email",
        lambda *args, **kwargs: sent.append((args, kwargs)) or True,
    )
    assert email_delivery.deliver(
        retry_delivery.key.to_legacy_urlsafe().decode(),
        now=now + timedelta(minutes=25),
    ) == {"state": "sent"}
    assert len(sent) == 2


def test_document_mention_email_uses_concise_copy_and_document_tab(monkeypatch):
    now = datetime(2026, 8, 15, 12, tzinfo=UTC)
    store = MemoryDatastore()
    monkeypatch.setattr(email_database.DATA, "_datastore_client", store)
    task_recorder(monkeypatch)
    monkeypatch.setattr(email_presentation.CONFIG, "APP_NAME", "Test Lagniappe")
    monkeypatch.setattr(
        email_links.CONFIG,
        "GOOGLE_LOGIN_URI",
        "https://lagniappe.example.test/login",
    )
    recipient = user_row("recipient", now)
    source_key = store.key(
        KINDS.activity.value,
        "document-mention",
        parent=recipient.key,
    )
    source = DatastoreEntity(key=source_key)
    source.update({"type": "notification", "notification_type": "ordinary"})
    store.put(source)
    document = SimpleNamespace(name="Roadmap & Launch", url="/pages/roadmap")

    delivery = email_capture.record_document_mention(
        recipient,
        source_key,
        document=document,
        now=now,
    )

    assert delivery["body"] == "You were mentioned in the Roadmap & Launch document."
    assert delivery["target_path"] == "/pages/roadmap?tab=document"

    sent = []
    monkeypatch.setattr(
        email_delivery.Entities,
        "fetch_one",
        lambda *_args, **_kwargs: recipient,
    )
    monkeypatch.setattr(
        email_delivery.presence,
        "recently_active",
        lambda *_args, **_kwargs: False,
    )
    monkeypatch.setattr(
        email_presentation.smtp,
        "send_email",
        lambda *args, **kwargs: sent.append((args, kwargs)) or True,
    )

    result = email_delivery.deliver(
        delivery.key.to_legacy_urlsafe().decode(),
        now=now + timedelta(minutes=5),
    )

    assert result == {"state": "sent"}
    _, subject, text_body, html_body = sent[0][0]
    assert subject == "Test Lagniappe document mention"
    assert text_body == (
        "You were mentioned in the Roadmap & Launch document.\n"
        "https://lagniappe.example.test/pages/roadmap?tab=document"
    )
    assert "<h1" not in html_body
    assert "<h2" not in html_body
    assert (
        "You were mentioned in the <i>Roadmap &amp; Launch</i> document." in html_body
    )
    assert (
        'href="https://lagniappe.example.test/pages/roadmap?tab=document"' in html_body
    )


def test_task_assignment_email_uses_task_copy_without_headers(monkeypatch):
    now = datetime(2026, 8, 15, 12, tzinfo=UTC)
    store = MemoryDatastore()
    monkeypatch.setattr(email_database.DATA, "_datastore_client", store)
    task_recorder(monkeypatch)
    monkeypatch.setattr(email_presentation.CONFIG, "APP_NAME", "Test Lagniappe")
    monkeypatch.setattr(
        email_links.CONFIG,
        "GOOGLE_LOGIN_URI",
        "https://lagniappe.example.test/login",
    )
    monkeypatch.setattr(
        email_capture.links,
        "target_path",
        lambda _target: "/tasks/assigned-task",
    )
    recipient = user_row("recipient", now)
    source_key = store.key(
        KINDS.activity.value,
        "task-assignment",
        parent=recipient.key,
    )
    source = DatastoreEntity(key=source_key)
    source.update({"type": "notification", "notification_type": "ordinary"})
    store.put(source)
    task_row = DatastoreEntity(key=store.key(KINDS.instances.value, "assigned-task"))
    task_row.update(
        {
            "type": "task",
            "kind": "task",
            "name": "Review <Launch>",
            "active": True,
            "completed": False,
        }
    )
    task = Entities.TASK(task_row)
    notification = SimpleNamespace(
        key=source_key,
        parent=recipient,
        body="Alice & Bob assigned you a task.",
        db={
            "event_type": email_capture.TASK_ASSIGNMENT_EVENT,
            "sender_name": "Alice & Bob",
        },
        properties=SimpleNamespace(
            target=SimpleNamespace(is_set=True, value=task),
        ),
        notification_type="ordinary",
        pending=False,
    )

    delivery = email_capture.record_notification(notification, now=now)

    assert delivery["event_type"] == email_capture.TASK_ASSIGNMENT_EVENT
    assert delivery["sender_name"] == "Alice & Bob"
    assert delivery["task_name"] == "Review <Launch>"
    assert delivery["target_path"] == "/tasks/assigned-task"

    sent = []
    monkeypatch.setattr(
        email_delivery.Entities,
        "fetch_one",
        lambda *_args, **_kwargs: recipient,
    )
    monkeypatch.setattr(
        email_delivery.presence,
        "recently_active",
        lambda *_args, **_kwargs: False,
    )
    monkeypatch.setattr(
        email_presentation.smtp,
        "send_email",
        lambda *args, **kwargs: sent.append((args, kwargs)) or True,
    )

    result = email_delivery.deliver(
        delivery.key.to_legacy_urlsafe().decode(),
        now=now + timedelta(minutes=5),
    )

    assert result == {"state": "sent"}
    _, subject, text_body, html_body = sent[0][0]
    assert subject == "Task assigned on Test Lagniappe"
    assert text_body == (
        "Alice & Bob assigned you the task Review <Launch>.\n"
        "https://lagniappe.example.test/tasks/assigned-task"
    )
    assert "<h1" not in html_body
    assert "<h2" not in html_body
    assert (
        "Alice &amp; Bob assigned you the task <i>Review &lt;Launch&gt;</i>."
        in html_body
    )
    assert 'href="https://lagniappe.example.test/tasks/assigned-task"' in html_body


@pytest.mark.unit
def test_task_completion_email_presentation():
    from lagniappe.core.tools.email.notifications import capture as email_capture

    copy = email_presentation.presentation(
        {
            "event_type": email_capture.TASK_COMPLETION_EVENT,
            "sender_name": "Casey",
            "task_name": "Inspect pump",
        },
        "Lagniappe",
    )
    assert copy["subject"] == "Task completed on Lagniappe"
    assert copy["title"] == "Task completed"
    assert copy["text"] == "Casey completed the task Inspect pump."


@pytest.mark.unit
def test_automation_completion_suppresses_duplicate_notification_email(monkeypatch):
    from unittest.mock import Mock
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities import Entities
    from lagniappe.core.entities.automation import Automation
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.user import User
    from lagniappe.core.tools.automations import completion as automation_completion

    def _make_key(kind: str, ident: str) -> Key:
        return Key(kind, ident, project="test-project")

    page_row = DatastoreEntity(_make_key("instances", "user-page-20"))
    page_row.update({"type": "page", "name": "Owner", "hash": "upage0020", "active": True})
    user_row = DatastoreEntity(_make_key("users", "user-20"))
    user_row.update(
        {
            "name": "Owner",
            "email": "owner@example.com",
            "hash": "uhash0020",
            "active": True,
            "owner": True,
            "admin": True,
            "public": False,
            "page": page_row.key,
            "groups": [],
            "last_login": datetime(2026, 12, 18, 8, 0, tzinfo=UTC),
        }
    )
    user = User(user_row)
    user._testing = True
    user.properties.groups._value = []
    user.properties.permissions._value = {}
    page_row["user"] = user.key
    page = Page(page_row)
    page.properties.user._value = user
    user.properties.page._value = page

    auto_row = DatastoreEntity(_make_key("automations", "auto-1"))
    auto_row["type"] = "automation"
    automation = Automation(auto_row)
    automation.name = "Daily Digest"
    automation.delivery = {"notify": True, "email_self": True}
    automation.properties.user._value = user

    report_row = DatastoreEntity(_make_key("activity", "rep-1"))
    report_row.update(
        {
            "type": "report",
            "status": "complete",
            "summary": "All caught up.",
            "origin": "automation",
            "automation_manifest": {},
        }
    )
    report = Entities.REPORT(report_row)
    report.status = "complete"
    report.summary = "All caught up."
    report.pending = False
    report.properties.user._value = user
    automation.active_report_key = report.urlsafe_key

    monkeypatch.setattr(
        automation_completion,
        "_resolve_owner_and_automation",
        lambda _r: (automation, user),
    )
    monkeypatch.setattr(
        automation_completion, "send_automation_email", lambda _a, _r, _u: True
    )
    monkeypatch.setattr(Entities, "save_root", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(Entities, "touch", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        automation_completion, "prune_automation_history", lambda *_a, **_k: None
    )
    monkeypatch.setattr(
        automation_completion, "_finish_run", lambda *_args, **_kwargs: True
    )

    notify_mock = Mock(return_value=(None, True))
    monkeypatch.setattr(
        automation_completion.notification_service,
        "create_ordinary_notification",
        notify_mock,
    )

    automation_completion.on_report_settled(report)

    notify_mock.assert_called_once()
    assert notify_mock.call_args.kwargs["suppress_email"] is True
