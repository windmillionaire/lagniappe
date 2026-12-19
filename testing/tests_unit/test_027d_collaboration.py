"""Managed-user collaboration and Owner projection contracts."""

from types import SimpleNamespace

from google.cloud.datastore import Key
import pytest

from lagniappe.core.definitions import Restriction
from lagniappe.core.entities.page import Page
from lagniappe.core.entities.user import User
from lagniappe.core.tools import collaboration
from lagniappe.core.tools.cache import owner
from lagniappe.core.tools.database import get as database_get
from testing.utility.messaging_fakes import HashRedis, managed_user


pytestmark = pytest.mark.unit


def test_collaboration_permissions_use_current_recipient_and_document_access(
    monkeypatch,
):
    actor = managed_user("actor", "Actor")
    actor.properties = SimpleNamespace(
        restrictions=SimpleNamespace(
            user_message_restrictions=["shared"],
            user_assign_restrictions=["assigned"],
            can_initiate_messages=True,
        )
    )
    assert collaboration.can_initiate_messages(actor)
    actor.properties.restrictions.can_initiate_messages = False
    assert not collaboration.can_initiate_messages(actor)
    actor.properties.restrictions.can_initiate_messages = True
    recipient = managed_user("recipient", "Recipient")
    recipient.requires = ["users", "shared"]

    assert collaboration.recipient_allowed(actor, recipient, channel="message")
    assert not collaboration.recipient_allowed(actor, actor, channel="message")
    public = managed_user("public", "Public", public=True)
    assert not collaboration.recipient_allowed(actor, public, channel="message")

    owner_recipient = managed_user("owner", "Owner", owner_user=True)
    assert not collaboration.recipient_allowed(
        actor, owner_recipient, channel="message"
    )
    owner_recipient.allow_messages_and_mentions = True
    assert collaboration.recipient_allowed(
        actor, owner_recipient, channel="message"
    )

    assignee = managed_user("assignee", "Assignee")
    assignee.requires = ["users", "assigned"]
    assert collaboration.recipient_allowed(actor, assignee, channel="assign")
    assert not collaboration.recipient_allowed(actor, recipient, channel="assign")
    assert collaboration.recipient_allowed(actor, actor, channel="assign")
    assert not collaboration.recipient_allowed(
        actor, owner_recipient, channel="assign"
    )
    owner_recipient.allow_task_assignments = True
    assert collaboration.recipient_allowed(actor, owner_recipient, channel="assign")

    viewers = []
    document = SimpleNamespace(
        allowed=lambda _action, user: viewers.append(user) or user is recipient
    )
    assert collaboration.mention_recipient_allowed(actor, recipient, document)
    assert viewers == [recipient]

    actor.properties.restrictions.user_message_restrictions = Restriction.UNRESTRICTED
    stranger = managed_user("stranger", "Stranger")
    assert collaboration.recipient_allowed(actor, stranger, channel="message")

    stored_user = User(testing=True)
    stored_page = Page(testing=True)
    stored_page.properties.user._value = stored_user
    monkeypatch.setattr(
        collaboration.Entities,
        "fetch_one",
        lambda identifier, request: stored_user if identifier == "user" else stored_page,
    )
    assert collaboration.resolve_user("user") is stored_user
    assert collaboration.resolve_user("page") is stored_user


def test_owner_projection_normalizes_and_round_trips(monkeypatch):
    redis = HashRedis()
    monkeypatch.setattr(owner.cache, "_redis", redis)
    owner.clear_request_owner_projection()
    user = managed_user("owner", "  JOSÉ   Example  ", owner_user=True)
    page_key = Key("pages", "owner-page", project="messaging-test")
    user.properties = SimpleNamespace(page=SimpleNamespace(key=page_key))
    user.allow_messages_and_mentions = True

    projection = owner.update_owner_projection(user)
    owner.clear_request_owner_projection()
    loaded = owner.get_owner_projection(repair=False)

    assert owner.normalize_owner_name("  Jose\u0301  EXAMPLE ") == "josé example"
    assert projection == loaded
    assert loaded["allow_messages_and_mentions"] is True
    assert loaded["allow_task_assignments"] is False
    result = owner.owner_search_result(loaded)
    assert result["details"]["recipient_key"] == user.urlsafe_key
    assert result["id"] == page_key.to_legacy_urlsafe().decode()

    redis.values.clear()
    owner.clear_request_owner_projection()
    canonical_row = object()
    lookups = []
    monkeypatch.setattr(
        database_get,
        "user",
        lambda email: lookups.append(email) or canonical_row,
    )
    monkeypatch.setattr(
        collaboration.Entities,
        "fetch_one",
        lambda row, request: user if row is canonical_row else None,
    )

    repaired = owner.get_owner_projection()

    assert lookups == [owner.CONFIG.ADMIN_EMAIL]
    assert repaired["key"] == user.urlsafe_key
    assert repaired["revision"] == 1


def test_collaboration_search_excludes_self_owner_and_stale_rows(monkeypatch):
    class SearchPage:
        def __init__(self, identifier, user):
            self.urlsafe_key = identifier
            self.user = user

    actor = managed_user("search-actor", "Actor")
    actor.page = SimpleNamespace(urlsafe_key="self-page")
    allowed_user = managed_user("allowed", "Allowed")
    denied_user = managed_user("denied", "Denied")
    pages = {
        "allowed-page": SearchPage("allowed-page", allowed_user),
        "denied-page": SearchPage("denied-page", denied_user),
    }
    projection = {
        "key": "owner-user",
        "page_key": "owner-page",
        "hash": "owner-hash",
        "name": "José Example",
        "normalized_name": "josé example",
        "allow_messages_and_mentions": True,
        "allow_task_assignments": False,
        "revision": 1,
    }
    rows = [
        {"id": "self-page", "name": "Actor", "kind": "user", "details": {}},
        {"id": "owner-page", "name": "Owner", "kind": "user", "details": {}},
        {
            "id": "allowed-page",
            "name": "Allowed",
            "kind": "user",
            "details": {"hash": "allowed-hash"},
        },
        {
            "id": "denied-page",
            "name": "Denied",
            "kind": "user",
            "details": {"hash": "denied-hash"},
        },
        {
            "id": "deleted-page",
            "name": "Deleted",
            "kind": "user",
            "details": {"hash": "deleted-hash"},
        },
    ]
    monkeypatch.setattr(collaboration.cache, "get_owner_projection", lambda: projection)
    monkeypatch.setattr(collaboration.Entities, "PAGE", SearchPage)
    monkeypatch.setattr(
        collaboration.Entities,
        "fetch",
        lambda *identifiers, **_kwargs: [
            pages[identifier] for identifier in identifiers if identifier in pages
        ],
    )
    message_results = collaboration.collaboration_user_results(
        [dict(row) for row in rows], "SÉ ex", "message", actor
    )
    mention_results = collaboration.collaboration_user_results(
        [dict(row) for row in rows],
        "example",
        "mention",
        actor,
        document_identifier="document-key",
    )
    blank_results = collaboration.collaboration_user_results(
        [dict(row) for row in rows], "", "message", actor
    )

    assert [row["id"] for row in message_results] == [
        "allowed-page",
        "denied-page",
        "owner-page",
    ]
    assert message_results[0]["details"]["recipient_key"] == allowed_user.urlsafe_key
    assert [row["id"] for row in mention_results] == [
        "allowed-page",
        "denied-page",
        "owner-page",
    ]
    assert [row["id"] for row in blank_results] == [
        "allowed-page",
        "denied-page",
    ]
    selected = {"owner-hash"}
    owner_results = collaboration.collaboration_user_results(
        [], "unrelated", "message", actor, selected_hashes=selected
    )
    assert [row["id"] for row in owner_results] == ["owner-page"]
    assert collaboration.collaboration_user_results(
        [], "unrelated", "assign", actor, selected_hashes=selected
    ) == []


@pytest.mark.unit
def test_additional_admin_inbound_collaboration_opt_in_parity():
    from datetime import UTC, datetime
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.user import User

    def _make_user(
        ident: int,
        *,
        name: str,
        email: str,
        is_admin: bool = False,
        allow_messages_and_mentions: bool = False,
        allow_task_assignments: bool = False,
    ) -> User:
        page_row = DatastoreEntity(
            Key("instances", f"user-page-{ident}", project="test-project")
        )
        page_row.update(
            {
                "type": "page",
                "name": name,
                "hash": f"upage{ident:04d}",
                "active": True,
            }
        )
        user_row = DatastoreEntity(
            Key("users", f"user-{ident}", project="test-project")
        )
        user_row.update(
            {
                "name": name,
                "email": email,
                "hash": f"uhash{ident:04d}",
                "active": True,
                "owner": False,
                "admin": is_admin,
                "public": False,
                "page": page_row.key,
                "groups": [],
                "allow_messages_and_mentions": allow_messages_and_mentions,
                "allow_task_assignments": allow_task_assignments,
                "notification_email_mode": "DAILY",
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
        return user

    actor = _make_user(1, name="Regular", email="regular@example.com")
    admin = _make_user(
        2,
        name="Alex Admin",
        email="alex@example.com",
        is_admin=True,
        allow_messages_and_mentions=False,
        allow_task_assignments=False,
    )
    # Regular user has no global users permission and shares no group with Alex.
    actor.properties.restrictions._state = {
        "version": actor.properties.restrictions._session_version,
        "fingerprint": "fp",
        "value": [],
        "belongs_to": [],
        "pages_by_category": {},
        "can_initiate_messages": False,
        "search": [],
        "task": [],
        "form": [],
        "project": [],
        "models": [],
        "page": [],
        "users": [],
        "category": [],
        "user_assign": [],
        "category_edit": [],
        "user_message": [],
    }
    actor.properties.restrictions._value = []

    assert collaboration.recipient_allowed(actor, admin, channel="message") is False
    assert collaboration.recipient_allowed(actor, admin, channel="assign") is False

    admin.allow_messages_and_mentions = True
    admin.allow_task_assignments = True
    assert collaboration.recipient_allowed(actor, admin, channel="message") is True
    assert collaboration.recipient_allowed(actor, admin, channel="mention") is True
    assert collaboration.recipient_allowed(actor, admin, channel="assign") is True

    # Additional admin can update their own inbound toggles on their own page.
    admin_page = admin.page
    admin_page.update_user(
        {
            "name": "Alex Admin",
            "allow_messages_and_mentions": False,
            "allow_task_assignments": True,
        },
        user=admin,
    )
    assert admin.allow_messages_and_mentions is False
    assert admin.allow_task_assignments is True
