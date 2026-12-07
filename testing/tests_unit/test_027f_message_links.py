"""Unit tests for direct-message link resolution, persistence, and email rendering."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from google.cloud.datastore import Key
import pytest

from lagniappe import CONFIG
from lagniappe.core.definitions import (
    Action,
    FetchReason,
    MessageConflict,
    NotificationEmailMode,
    Resource,
)
from lagniappe.core.entities import Entities
from lagniappe.core.entities.message import Message
from lagniappe.core.exceptions import ValidationError
from lagniappe.core.properties import message as message_values
from lagniappe.core.tools.database import messaging as messaging_database
from lagniappe.core.tools.database import notification_email as email_database
from lagniappe.core.tools.database import notifications as notification_database
from lagniappe.core.tools.email.notifications import capture as email_capture
from lagniappe.core.tools.email.notifications import presentation as email_presentation
from lagniappe.core.tools.messaging import links as message_links
from lagniappe.core.tools.messaging import service as message_service
from testing.utility.messaging_fakes import MemoryDatastore, managed_user


pytestmark = pytest.mark.unit


def _make_user(
    identifier: str,
    name: str,
    *,
    permissions: set[tuple[Resource, Action]] | None = None,
    page: object | None = None,
    unloaded_groups: bool = False,
):
    user = managed_user(identifier, name)
    granted = permissions or set()
    user.has_permission = lambda resource, action: (resource, action) in granted
    user.page = page
    user.properties = SimpleNamespace(
        groups=SimpleNamespace(
            keys=[Key("groups", "g1", project="messaging-test")] if unloaded_groups else [],
            is_set=not unloaded_groups,
        ),
        page=SimpleNamespace(keys=[], is_set=True),
    )
    return user


def _make_entity(cls, kind: str, identifier: str, name: str, *, allowed_fn=None, **extra):
    key = Key(kind, identifier, project="messaging-test")
    attrs = {"name": name, **extra}
    if allowed_fn is not None:
        attrs["allowed"] = staticmethod(allowed_fn)
    stub_cls = type(f"Stub{cls.__name__}", (cls,), attrs)
    entity = object.__new__(stub_cls)
    entity._key = key
    entity._urlsafe_key = key.to_legacy_urlsafe().decode()
    entity._db = {"name": name}
    entity._testing = True
    entity._properties = None
    return entity


def test_resolve_message_link_rejects_unsafe_and_private_urls():
    actor = _make_user("alice", "Alice")
    recipient = _make_user("bob", "Bob")

    for bad_url in (
        None,
        "",
        "   ",
        "https://example.com/pages/abc",
        "//evil.example/pages/abc",
        "pages/abc",
        "/pages/abc\nHeader: bad",
        "/pages/abc\\def",
        "/" + "a" * 1025,
        "/messages",
        "/messages?with=abc",
        "/l/messages",
        "/l/search-page",
        "/api/v1/pages",
        "/assets/key/image.png",
        "/public/",
        "/oauth/authorize",
        "/users/login",
        "/users/agent-login",
        "/offline",
        "/privacy-policy",
        "/unknown/route",
    ):
        with pytest.raises(ValidationError, match=message_links.UNSHAREABLE_LINK_ERROR):
            message_links.resolve_message_link(bad_url, actor=actor, recipient=recipient)

    for private_url in (
        "/tools/reports/rep-1",
        "/automations/auto-1",
        "/tools/api-plan/plan-1",
    ):
        with pytest.raises(ValidationError, match=message_links.PRIVATE_LINK_ERROR):
            message_links.resolve_message_link(
                private_url, actor=actor, recipient=recipient
            )


def test_resolve_message_link_pages_tabs_and_actor_first_auth(monkeypatch):
    actor = _make_user("alice", "Alice")
    recipient = _make_user("bob", "Bob")

    page = _make_entity(
        Entities.PAGE,
        "pages",
        "page-1",
        "Field Notes",
        allowed_fn=lambda action, user=None: (
            action is Action.VIEW and user in (actor, recipient)
        ),
    )
    monkeypatch.setattr(
        message_links.Entities,
        "fetch_one",
        lambda key, **_kwargs: page if key == page.urlsafe_key else None,
    )

    resolved = message_links.resolve_message_link(
        f"/pages/{page.urlsafe_key}?tab=document&evil=1&user=secret",
        actor=actor,
        recipient=recipient,
    )
    assert resolved == {
        "path": f"/pages/{page.urlsafe_key}?tab=document",
        "label": "Field Notes · Document",
        "kind": "page",
    }

    info_tab = message_links.resolve_message_link(
        f"/pages/{page.urlsafe_key}?tab=info",
        actor=actor,
        recipient=recipient,
    )
    assert info_tab == {
        "path": f"/pages/{page.urlsafe_key}?tab=info",
        "label": "Field Notes",
        "kind": "page",
    }

    # Recipient cannot view -> explicit recipient permission error.
    restricted_for_recipient = _make_entity(
        Entities.PAGE,
        "pages",
        "page-2",
        "Executive Plan",
        allowed_fn=lambda action, user=None: action is Action.VIEW and user is actor,
    )
    monkeypatch.setattr(
        message_links.Entities,
        "fetch_one",
        lambda key, **_kwargs: (
            restricted_for_recipient
            if key == restricted_for_recipient.urlsafe_key
            else None
        ),
    )
    with pytest.raises(
        ValidationError, match="Bob does not have permission to view this page."
    ):
        message_links.resolve_message_link(
            f"/pages/{restricted_for_recipient.urlsafe_key}",
            actor=actor,
            recipient=recipient,
        )

    # Actor cannot view -> generic unshareable error even if recipient could view.
    actor_denied = _make_entity(
        Entities.PAGE,
        "pages",
        "page-3",
        "Secret Page",
        allowed_fn=lambda action, user=None: action is Action.VIEW and user is recipient,
    )
    monkeypatch.setattr(
        message_links.Entities,
        "fetch_one",
        lambda key, **_kwargs: actor_denied if key == actor_denied.urlsafe_key else None,
    )
    with pytest.raises(ValidationError, match=message_links.UNSHAREABLE_LINK_ERROR):
        message_links.resolve_message_link(
            f"/pages/{actor_denied.urlsafe_key}",
            actor=actor,
            recipient=recipient,
        )


def test_resolve_message_link_tasks_uses_nested_fetch_and_hides_restricted_parent_name(
    monkeypatch,
):
    actor = _make_user("alice", "Alice")
    recipient_page = _make_entity(Entities.PAGE, "pages", "bob-page", "Bob")
    recipient = _make_user("bob", "Bob", page=recipient_page)
    fetch_requests = []

    parent_can_view = [actor]
    task_can_view = [actor, recipient]
    task_assigned = [recipient]

    parent_page = _make_entity(
        Entities.PAGE,
        "pages",
        "parent-1",
        "Confidential Client",
        allowed_fn=lambda action, user=None: action is Action.VIEW and user in parent_can_view,
    )
    task = _make_entity(
        Entities.TASK,
        "tasks",
        "task-1",
        "Prepare Quote",
        page=parent_page,
        allowed_fn=lambda action, user=None: action is Action.VIEW and user in task_can_view,
        is_assigned_to=staticmethod(lambda user: user in task_assigned),
    )

    def fake_fetch_one(key, *, request):
        fetch_requests.append((key, request))
        return task if key == task.urlsafe_key else None

    monkeypatch.setattr(message_links.Entities, "fetch_one", fake_fetch_one)

    resolved = message_links.resolve_message_link(
        f"/tasks/{task.urlsafe_key}", actor=actor, recipient=recipient
    )
    assert resolved == {
        "path": f"/tasks/{task.urlsafe_key}",
        "label": "Prepare Quote",
        "kind": "task",
    }
    assert fetch_requests[0][1].reason is FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION

    # When recipient can also view the parent page, include parent page context in label.
    parent_can_view.append(recipient)
    with_parent = message_links.resolve_message_link(
        f"/tasks/{task.urlsafe_key}", actor=actor, recipient=recipient
    )
    assert with_parent["label"] == "Confidential Client · Prepare Quote"

    # When recipient is neither allowed on parent nor assigned, deny clearly.
    parent_can_view.remove(recipient)
    task_can_view.remove(recipient)
    task_assigned.clear()
    with pytest.raises(
        ValidationError, match="Bob does not have permission to view this page."
    ):
        message_links.resolve_message_link(
            f"/tasks/{task.urlsafe_key}", actor=actor, recipient=recipient
        )


def test_resolve_message_link_projects_categories_forms_files_filters_and_global_routes(
    monkeypatch,
):
    admin_perms = {
        (Resource.FORMS, Action.VIEW),
        (Resource.USERS, Action.RESTRICTED),
        (Resource.SITE, Action.ALL),
        (Resource.SITE, Action.EDIT),
    }
    actor = _make_user("alice", "Alice", permissions=admin_perms)
    recipient = _make_user(
        "bob",
        "Bob",
        permissions={(Resource.FORMS, Action.VIEW), (Resource.USERS, Action.RESTRICTED)},
    )

    model = _make_entity(Entities.MODEL_TASK, "model_tasks", "model-1", "Inspection")
    project = _make_entity(
        Entities.PROJECT,
        "projects",
        "proj-1",
        "Onboarding",
        model_tasks=[model],
        allowed_fn=lambda action, user=None: (
            action is Action.VIEW and user in (actor, recipient)
        ),
    )
    category = _make_entity(
        Entities.CATEGORY,
        "categories",
        "cat-1",
        "Clients",
        allowed_fn=lambda action, user=None: (
            action is Action.RESTRICTED and user in (actor, recipient)
        ),
    )
    saved_filter = _make_entity(
        Entities.FILTER,
        "filters",
        "filter-1",
        "Active Clients",
        parent=category,
        allowed_fn=lambda action, user=None: (
            action is Action.VIEW and user in (actor, recipient)
        ),
        related_entities_allowed=staticmethod(
            lambda user=None: user in (actor, recipient)
        ),
    )
    form = _make_entity(
        Entities.FORM,
        "forms",
        "form-1",
        "Intake Form",
        allowed_fn=lambda action, user=None: (
            action is Action.VIEW and user in (actor, recipient)
        ),
    )
    file_entity = _make_entity(
        Entities.FILE,
        "files",
        "file-1",
        "Handbook.pdf",
        allowed_fn=lambda action, user=None: (
            action is Action.VIEW and user in (actor, recipient)
        ),
    )
    group = _make_entity(Entities.USER_GROUP, "groups", "grp-1", "Field Team")

    entities_by_key = {
        project.urlsafe_key: project,
        category.urlsafe_key: category,
        category: category,
        saved_filter.urlsafe_key: saved_filter,
        form.urlsafe_key: form,
        file_entity.urlsafe_key: file_entity,
        group.urlsafe_key: group,
    }
    monkeypatch.setattr(
        message_links.Entities,
        "fetch_one",
        lambda key, **_kwargs: entities_by_key.get(key),
    )

    assert message_links.resolve_message_link("/", actor=actor, recipient=recipient) == {
        "path": "/",
        "label": "Home",
        "kind": "home",
    }
    assert message_links.resolve_message_link(
        "/tasks/index?undated=true", actor=actor, recipient=recipient
    ) == {
        "path": "/tasks/index?undated=true",
        "label": "Undated Tasks",
        "kind": "task",
    }
    assert message_links.resolve_message_link(
        f"/projects/{project.urlsafe_key}/status/{model.urlsafe_key}?completed=false",
        actor=actor,
        recipient=recipient,
    ) == {
        "path": f"/projects/{project.urlsafe_key}?tab=tasks&model={model.urlsafe_key}&completed=false",
        "label": "Onboarding · In Progress Inspection",
        "kind": "project",
    }
    assert message_links.resolve_message_link(
        f"/categories/{category.urlsafe_key}?filter={saved_filter.urlsafe_key}",
        actor=actor,
        recipient=recipient,
    ) == {
        "path": f"/categories/{category.urlsafe_key}?filter={saved_filter.urlsafe_key}",
        "label": "Clients · Active Clients",
        "kind": "category",
    }
    assert message_links.resolve_message_link(
        f"/filters/{saved_filter.urlsafe_key}", actor=actor, recipient=recipient
    ) == {
        "path": f"/filters/{saved_filter.urlsafe_key}",
        "label": "Clients · Active Clients",
        "kind": "filter",
    }
    assert message_links.resolve_message_link(
        f"/forms/{form.urlsafe_key}", actor=actor, recipient=recipient
    ) == {
        "path": f"/forms/{form.urlsafe_key}",
        "label": "Intake Form",
        "kind": "form",
    }
    assert message_links.resolve_message_link(
        f"/files/{file_entity.urlsafe_key}?tab=preview",
        actor=actor,
        recipient=recipient,
    ) == {
        "path": f"/files/{file_entity.urlsafe_key}?tab=preview",
        "label": "Handbook.pdf · Preview",
        "kind": "file",
    }
    assert message_links.resolve_message_link(
        "/forms/index", actor=actor, recipient=recipient
    ) == {"path": "/forms/index", "label": "Forms", "kind": "form"}
    assert message_links.resolve_message_link(
        f"/users/index?group={group.urlsafe_key}", actor=actor, recipient=recipient
    ) == {
        "path": f"/users/index?group={group.urlsafe_key}",
        "label": "Users · Field Team",
        "kind": "user",
    }
    assert message_links.resolve_message_link(
        "/manual/tasks", actor=actor, recipient=recipient
    ) == {"path": "/manual/tasks", "label": "Manual · Tasks", "kind": "manual"}
    assert message_links.resolve_message_link(
        "/help/", actor=actor, recipient=recipient
    ) == {"path": "/help/", "label": "Help", "kind": "help"}

    # Admin requires Resource.SITE + Action.ALL.
    with pytest.raises(ValidationError, match="Bob does not have permission"):
        message_links.resolve_message_link(
            "/admin?tab=backups", actor=actor, recipient=recipient
        )

    admin_recipient = _make_user("carol", "Carol", permissions=admin_perms)
    assert message_links.resolve_message_link(
        "/admin?tab=backups", actor=actor, recipient=admin_recipient
    ) == {
        "path": "/admin?tab=backups",
        "label": "Admin · Backups & Archives",
        "kind": "admin",
    }

    # Analytics checks feature flag and Resource.SITE + Action.EDIT.
    monkeypatch.setattr(CONFIG, "ANALYTICS", True)
    assert message_links.resolve_message_link(
        "/analytics/?period=30d", actor=actor, recipient=admin_recipient
    ) == {
        "path": "/analytics/?period=30d",
        "label": "Analytics",
        "kind": "analytics",
    }
    with pytest.raises(ValidationError, match="Bob does not have permission"):
        message_links.resolve_message_link(
            "/analytics/?period=30d", actor=actor, recipient=recipient
        )


def test_resolve_message_link_hydrates_unloaded_recipient_relations(monkeypatch):
    actor = _make_user("alice", "Alice")
    unloaded_recipient = _make_user("bob", "Bob", unloaded_groups=True)
    hydrated_recipient = _make_entity(
        Entities.USER,
        "users",
        "bob",
        "Bob",
        is_authenticated=True,
        is_public=False,
        is_demo_guest=False,
        properties=SimpleNamespace(
            groups=SimpleNamespace(keys=[], is_set=True),
            page=SimpleNamespace(keys=[], is_set=True),
        ),
    )
    seen_users = []

    page = _make_entity(
        Entities.PAGE,
        "pages",
        "page-hydrate",
        "Hydrated Page",
        allowed_fn=lambda action, user=None: (
            seen_users.append(user) or (action is Action.VIEW)
        ),
    )

    def fake_fetch_one(target, **_kwargs):
        if target is unloaded_recipient:
            return hydrated_recipient
        if target == page.urlsafe_key:
            return page
        return None

    monkeypatch.setattr(message_links.Entities, "fetch_one", fake_fetch_one)
    resolved = message_links.resolve_message_link(
        f"/pages/{page.urlsafe_key}", actor=actor, recipient=unloaded_recipient
    )
    assert resolved["label"] == "Hydrated Page"
    assert seen_users[-1] is hydrated_recipient


def test_message_persistence_idempotency_service_and_email_with_link(monkeypatch):
    store = MemoryDatastore()
    monkeypatch.setattr(messaging_database.DATA, "_datastore_client", store)
    actor = _make_user("actor", "Alice")
    recipient = _make_user("recipient", "Bob")
    recipient_aggregate = notification_database.new_aggregate(
        notification_database.aggregate_key(recipient)
    )
    store.put(recipient_aggregate)

    page = _make_entity(
        Entities.PAGE,
        "pages",
        "page-shared",
        "Shared Handbook",
        allowed_fn=lambda action, user=None: (
            action is Action.VIEW and user in (actor, recipient)
        ),
    )
    private_page = _make_entity(
        Entities.PAGE,
        "pages",
        "page-private",
        "Private Plan",
        allowed_fn=lambda action, user=None: action is Action.VIEW and user is actor,
    )
    monkeypatch.setattr(
        message_links.Entities,
        "fetch_one",
        lambda key, **_kwargs: (
            page
            if key == page.urlsafe_key
            else private_page
            if key == private_page.urlsafe_key
            else None
        ),
    )
    monkeypatch.setattr(
        message_service.collaboration,
        "resolve_user",
        lambda key: actor if key == actor.urlsafe_key else recipient,
    )
    monkeypatch.setattr(
        message_service.collaboration,
        "recipient_allowed",
        lambda *_args, **_kwargs: True,
    )
    monkeypatch.setattr(
        message_service.notification_service,
        "publish_notification_aggregate",
        lambda *_args, **_kwargs: None,
    )
    real_record_message = email_capture.record_message
    monkeypatch.setattr(
        message_service.email_capture,
        "record_message",
        lambda *_args, **_kwargs: None,
    )

    # Preflight check works for both allowed and denied routes.
    check_ok = message_service.check_message_link(
        actor, recipient.urlsafe_key, f"/pages/{page.urlsafe_key}?tab=document"
    )
    assert check_ok == {
        "allowed": True,
        "link": {
            "path": f"/pages/{page.urlsafe_key}?tab=document",
            "label": "Shared Handbook · Document",
            "kind": "page",
        },
    }
    check_denied = message_service.check_message_link(
        actor, recipient.urlsafe_key, f"/pages/{private_page.urlsafe_key}"
    )
    assert check_denied == {
        "allowed": False,
        "error": "Bob does not have permission to view this page.",
    }

    # Sending with a denied link fails before any write or unread increment.
    with pytest.raises(ValidationError, match="Bob does not have permission"):
        message_service.send_message(
            actor,
            recipient.urlsafe_key,
            "Take a look",
            "op-denied",
            link_url=f"/pages/{private_page.urlsafe_key}",
        )
    assert not [row for row in store.rows.values() if row.get("type") == "message"]
    assert recipient_aggregate["unread_message_count"] == 0

    # Sending with an allowed link persists unindexed `link` and supports replay.
    sent = message_service.send_message(
        actor,
        recipient.urlsafe_key,
        "Check this doc",
        "op-link-1",
        link_url=f"/pages/{page.urlsafe_key}?tab=document",
    )
    assert sent["created"] is True
    assert sent["message"]["link"] == {
        "path": f"/pages/{page.urlsafe_key}?tab=document",
        "label": "Shared Handbook · Document",
        "kind": "page",
    }
    stored_messages = [row for row in store.rows.values() if row.get("type") == "message"]
    assert len(stored_messages) == 1
    assert "link" in stored_messages[0].exclude_from_indexes
    assert "link" in Message(testing=True).exclude_from_index

    replay = message_service.send_message(
        actor,
        recipient.urlsafe_key,
        "Check this doc",
        "op-link-1",
        link_url=f"/pages/{page.urlsafe_key}?tab=document",
    )
    assert replay["created"] is False

    # Reusing the same operation_id without the link (or with a different link) conflicts.
    with pytest.raises(MessageConflict):
        message_service.send_message(
            actor, recipient.urlsafe_key, "Check this doc", "op-link-1"
        )

    # Email delivery excludes `link` from indexes and renders it in text + HTML.
    assert "link" in email_database.DELIVERY_EXCLUDED_FIELDS
    captured_values = []
    monkeypatch.setattr(email_capture.policy, "eligible_user", lambda _u: True)
    monkeypatch.setattr(
        email_capture.policy, "mode", lambda _u: NotificationEmailMode.DAILY
    )
    monkeypatch.setattr(
        email_capture,
        "_record_event",
        lambda _user, values, **_kwargs: captured_values.append(values) or values,
    )
    conversation = store.get(messaging_database.conversation_key(actor, recipient))
    real_record_message(
        stored_messages[0],
        conversation,
        recipient,
        now=datetime(2026, 12, 7, tzinfo=UTC),
    )
    assert captured_values[0]["link"] == sent["message"]["link"]

    monkeypatch.setattr(
        email_presentation.links, "origin", lambda: "https://app.example.test"
    )
    text_body, html_body = email_presentation.render_email(
        "New messages on Lagniappe",
        [captured_values[0]],
    )
    expected_url = f"https://app.example.test/pages/{page.urlsafe_key}?tab=document"
    assert f"Linked page: Shared Handbook · Document ({expected_url})" in text_body
    assert f'href="{expected_url}"' in html_body
    assert "Shared Handbook · Document" in html_body

    # Digest grouping preserves and deduplicates shared links across grouped messages.
    duplicate = dict(captured_values[0])
    duplicate["body"] = "Second note"
    digest_text, digest_html = email_presentation.render_email(
        "Lagniappe daily digest",
        [captured_values[0], duplicate],
        digest=True,
    )
    assert digest_text.count("Linked page: Shared Handbook · Document") == 1
    assert digest_html.count("Shared Handbook · Document") == 1

    # Message without link projects `link: None`.
    plain_sent = message_service.send_message(
        actor, recipient.urlsafe_key, "Plain message", "op-plain-1"
    )
    assert plain_sent["message"]["link"] is None
    assert message_values.normalize_link(None) is None
