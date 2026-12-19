"""Offline HTTP contract tests for direct-message page link checks and sends."""

from __future__ import annotations

from types import SimpleNamespace

from flask_wtf.csrf import generate_csrf
from google.cloud.datastore import Key
import pytest

from lagniappe.core.definitions import Action
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import messaging as messaging_database
from lagniappe.core.tools.database import notifications as notification_database
from lagniappe.core.tools.messaging import links as message_links
from lagniappe.core.tools.messaging import service as message_service
from lagniappe.web import app as flask_app
from testing.utility.messaging_fakes import MemoryDatastore


pytestmark = pytest.mark.http


def _http_user(identifier: str, name: str, *, public: bool = False):
    key = Key("users", identifier, project="messaging-test")
    page_key = Key("pages", f"{identifier}-page", project="messaging-test")
    stub_page = SimpleNamespace(
        key=page_key,
        urlsafe_key=page_key.to_legacy_urlsafe().decode(),
    )
    email = f"{identifier}@example.test"
    stub_cls = type(
        "StubUser",
        (Entities.USER,),
        {
            "name": name,
            "email": email,
            "hash": f"hash-{identifier}",
            "is_authenticated": True,
            "is_public": public,
            "is_owner": False,
            "is_demo_guest": False,
            "invalidate_cache": False,
            "allow_messages_and_mentions": False,
            "allow_task_assignments": False,
            "requires": ["users", f"group-{identifier}"],
            "page": stub_page,
            "properties": SimpleNamespace(
                groups=SimpleNamespace(keys=[], is_set=True),
                page=SimpleNamespace(keys=[], is_set=True),
            ),
            "get_id": lambda self: email,
        },
    )
    user = object.__new__(stub_cls)
    user._key = key
    user._urlsafe_key = key.to_legacy_urlsafe().decode()
    user._db = {"name": name, "email": email, "page": page_key}
    user._testing = True
    user._properties = None
    return user


def _make_page(identifier: str, name: str, *, allowed_fn):
    key = Key("pages", identifier, project="messaging-test")
    stub_cls = type(
        "StubPage",
        (Entities.PAGE,),
        {"name": name, "allowed": staticmethod(allowed_fn)},
    )
    page = object.__new__(stub_cls)
    page._key = key
    page._urlsafe_key = key.to_legacy_urlsafe().decode()
    page._db = {"name": name}
    page._testing = True
    page._properties = None
    return page


def _csrf_headers(client) -> dict[str, str]:
    with flask_app.test_request_context():
        token = generate_csrf()
        with client.session_transaction() as client_session:
            from flask import session as request_session

            client_session["csrf_token"] = request_session["csrf_token"]
    return {"X-CSRFToken": token, "X-Lagniappe-Request": "true"}


def test_check_link_and_send_message_with_link_http_contracts(
    http_client, authenticated_http_client, monkeypatch
):
    # Unauthenticated requests redirect to login.
    anon_resp = http_client.get("/l/messages/check-link?recipient=bob&url=/")
    assert anon_resp.status_code == 302
    assert "/users/login" in (anon_resp.headers.get("Location") or "")

    # Public users are rejected on messaging endpoints.
    public_user = _http_user("public", "Public Visitor", public=True)
    public_client = authenticated_http_client(public_user)
    pub_resp = public_client.get("/l/messages/check-link?recipient=bob&url=/")
    assert pub_resp.status_code == 403

    store = MemoryDatastore()
    monkeypatch.setattr(messaging_database.DATA, "_datastore_client", store)
    actor = _http_user("alice", "Alice")
    recipient = _http_user("bob", "Bob")
    recipient_agg = notification_database.new_aggregate(
        notification_database.aggregate_key(recipient)
    )
    store.put(recipient_agg)

    shared_page = _make_page(
        "shared-1",
        "Project Hub",
        allowed_fn=lambda action, user=None: action is Action.VIEW
        and user in (actor, recipient),
    )
    restricted_page = _make_page(
        "secret-1",
        "Private Notes",
        allowed_fn=lambda action, user=None: action is Action.VIEW and user is actor,
    )
    monkeypatch.setattr(
        message_links.Entities,
        "fetch_one",
        lambda key, **_kwargs: (
            shared_page
            if key == shared_page.urlsafe_key
            else restricted_page
            if key == restricted_page.urlsafe_key
            else None
        ),
    )
    monkeypatch.setattr(
        message_service.collaboration,
        "resolve_user",
        lambda key: recipient if key == recipient.urlsafe_key else None,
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
    monkeypatch.setattr(
        message_service.email_capture,
        "record_message",
        lambda *_args, **_kwargs: None,
    )

    client = authenticated_http_client(actor)

    # Missing recipient -> 422.
    missing_recipient = client.get(
        f"/l/messages/check-link?url=/pages/{shared_page.urlsafe_key}"
    )
    assert missing_recipient.status_code == 422

    # Ineligible/unknown recipient -> 403.
    unknown_recipient = client.get(
        f"/l/messages/check-link?recipient=unknown&url=/pages/{shared_page.urlsafe_key}"
    )
    assert unknown_recipient.status_code == 403

    # Allowed page link -> 200 with canonical metadata and no-store cache control.
    allowed_resp = client.get(
        f"/l/messages/check-link?recipient={recipient.urlsafe_key}"
        f"&url=/pages/{shared_page.urlsafe_key}%3Ftab%3Ddocument"
    )
    assert allowed_resp.status_code == 200
    assert "no-store" in (allowed_resp.headers.get("Cache-Control") or "")
    assert allowed_resp.get_json() == {
        "allowed": True,
        "link": {
            "path": f"/pages/{shared_page.urlsafe_key}?tab=document",
            "label": "Project Hub · Document",
            "kind": "page",
        },
    }

    # Recipient cannot view page -> 200 allowed=False with explicit error.
    denied_resp = client.get(
        f"/l/messages/check-link?recipient={recipient.urlsafe_key}"
        f"&url=/pages/{restricted_page.urlsafe_key}"
    )
    assert denied_resp.status_code == 200
    assert denied_resp.get_json() == {
        "allowed": False,
        "error": "Bob does not have permission to view this page.",
    }

    headers = _csrf_headers(client)

    # POST /l/messages with a denied link returns 422 without persisting or incrementing unread.
    denied_send = client.post(
        "/l/messages",
        data={
            "recipient": recipient.urlsafe_key,
            "body": "See this page",
            "operation_id": "http-op-denied",
            "link_url": f"/pages/{restricted_page.urlsafe_key}",
        },
        headers=headers,
    )
    assert denied_send.status_code == 422
    assert denied_send.get_json() == {
        "error": "Bob does not have permission to view this page."
    }
    assert not [row for row in store.rows.values() if row.get("type") == "message"]
    assert recipient_agg["unread_message_count"] == 0

    # POST /l/messages with an allowed link succeeds (201) and returns serialized link.
    allowed_send = client.post(
        "/l/messages",
        data={
            "recipient": recipient.urlsafe_key,
            "body": "See this doc",
            "operation_id": "http-op-allowed",
            "link_url": f"/pages/{shared_page.urlsafe_key}?tab=document",
        },
        headers=headers,
    )
    assert allowed_send.status_code == 201
    payload = allowed_send.get_json()
    assert payload["created"] is True
    assert payload["message"]["link"] == {
        "path": f"/pages/{shared_page.urlsafe_key}?tab=document",
        "label": "Project Hub · Document",
        "kind": "page",
    }
    assert recipient_agg["unread_message_count"] == 1


@pytest.mark.http
def test_messages_template_aligns_responsive_breakpoints_at_sm():
    """Messages layout uses sm: breakpoints consistently with styles.entity.cards."""
    from lagniappe.web import app as flask_app

    source = flask_app.jinja_loader.get_source(
        flask_app.jinja_env, "messages/index.html"
    )[0]
    assert "md:hidden" not in source
    assert "md:block" not in source
    assert "md:inline" not in source
    assert "sm:hidden" in source
    assert "sm:block" in source
    assert "sm:inline" in source


@pytest.mark.http
def test_messages_unread_endpoint_reads_aggregate_and_blocks_public_users(
    monkeypatch, authenticated_http_client
):
    from datetime import UTC, datetime
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.tools.database import notifications as database_notifications
    from lagniappe.web import auth as web_auth

    def _make_user(entity_id: str, *, name: str, public: bool = False):
        now = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
        page_row = DatastoreEntity(
            Key("instances", f"page-{entity_id}", project="test-msg-http")
        )
        page_row.update(
            {
                "type": "page",
                "name": name,
                "hash": f"page-hash-{entity_id}",
                "active": True,
                "created": now,
                "modified": now,
            }
        )
        user_row = DatastoreEntity(Key("users", entity_id, project="test-msg-http"))
        user_row.update(
            {
                "type": "user",
                "email": f"{entity_id}@example.invalid",
                "name": name,
                "hash": f"hash-{entity_id}",
                "admin": False,
                "public": public,
                "demo_guest": False,
                "page": page_row.key,
                "created": now,
                "modified": now,
            }
        )
        user = Entities.USER(user_row)
        page = Entities.PAGE(page_row)
        user.attach({page.key: page}, resolved_keys={page.key})
        return user

    member = _make_user("member-msg", name="Member", public=False)
    public_user = _make_user("public-msg", name="Public", public=True)

    # No aggregate row -> false / 0.
    monkeypatch.setattr(
        web_auth, "_load_request_context", lambda *_a, **_kw: (member, None)
    )
    client_member = authenticated_http_client(member)
    monkeypatch.setattr(
        database_notifications,
        "get_notification_aggregate",
        lambda _user: None,
    )
    res_zero = client_member.get("/l/messages/unread")
    assert res_zero.status_code == 200
    assert res_zero.get_json() == {"has_unread": False, "unread": 0}

    # Unread messages present -> true / count.
    monkeypatch.setattr(
        database_notifications,
        "get_notification_aggregate",
        lambda _user: {"ordinary_count": 1, "unread_message_count": 3},
    )
    res_some = client_member.get("/l/messages/unread")
    assert res_some.status_code == 200
    assert res_some.get_json() == {"has_unread": True, "unread": 3}

    # Public user blocked (403).
    monkeypatch.setattr(
        web_auth, "_load_request_context", lambda *_a, **_kw: (public_user, None)
    )
    client_pub = authenticated_http_client(public_user)
    res_pub = client_pub.get("/l/messages/unread")
    assert res_pub.status_code == 403
