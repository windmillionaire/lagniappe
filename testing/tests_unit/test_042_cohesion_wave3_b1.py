"""Unit regression tests for Wave 3, Bucket 1 (3.0.0) cohesion upgrades."""

from __future__ import annotations

from datetime import datetime, timedelta, UTC
from types import SimpleNamespace

from google.cloud.datastore import Entity as DatastoreEntity
from google.cloud.datastore import Key
import pytest

from lagniappe.core.definitions import Action, Restriction
from lagniappe.core.entities import Entities
from lagniappe.core.properties import home as home_props
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.messaging import views as messaging_views

pytestmark = pytest.mark.unit


def _make_key(kind: str, entity_id: str | int) -> Key:
    return Key(kind, entity_id, project="offline-cohesion-wave3-b1")


def _ds_row(kind: str, entity_id: str, data: dict[str, object]) -> DatastoreEntity:
    row = DatastoreEntity(key=_make_key(kind, entity_id))
    row.update(data)
    return row


def _fake_user(user_id: str = "u-1"):
    page = SimpleNamespace(key=_make_key("instances", f"user-page-{user_id}"))
    return SimpleNamespace(
        key=_make_key("users", user_id),
        page=page,
        properties=SimpleNamespace(
            restrictions=SimpleNamespace(task=Restriction.UNRESTRICTED)
        ),
    )


def _fake_task(
    task_id: str,
    name: str,
    *,
    due_date: datetime | None,
    created: datetime,
    viewable: bool = True,
):
    return SimpleNamespace(
        key=_make_key("instances", task_id),
        kind="task",
        name=name,
        db={
            "type": "task",
            "name": name,
            "due_date": due_date,
            "created": created,
            "page": None,
        },
        allowed=lambda action, user=None: viewable and action is Action.VIEW,
    )


def test_normalize_task_scope_accepts_known_values_and_defaults_to_due():
    assert home_props.normalize_task_scope(None) == "due"
    assert home_props.normalize_task_scope("") == "due"
    assert home_props.normalize_task_scope(" DUE ") == "due"
    assert home_props.normalize_task_scope("All") == "all"
    assert home_props.normalize_task_scope("unscheduled") == "unscheduled"
    assert home_props.normalize_task_scope("bogus") == "due"


def test_home_task_list_scopes_sort_and_enforce_permissions(monkeypatch):
    user = _fake_user()
    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    due_soon = _fake_task(
        "t-soon",
        "Inspect pump",
        due_date=now + timedelta(days=1),
        created=now - timedelta(days=2),
    )
    due_later = _fake_task(
        "t-later",
        "Annual audit",
        due_date=now + timedelta(days=20),
        created=now - timedelta(days=3),
    )
    undated_old = _fake_task(
        "t-undated-old",
        "Archive manuals",
        due_date=None,
        created=now - timedelta(days=5),
    )
    undated_new = _fake_task(
        "t-undated-new",
        "Call electrician",
        due_date=None,
        created=now - timedelta(hours=1),
    )
    hidden = _fake_task(
        "t-hidden",
        "Secret task",
        due_date=None,
        created=now,
        viewable=False,
    )

    due_calls = []
    open_calls = []

    monkeypatch.setattr(
        database_get,
        "due_tasks",
        lambda **kwargs: (due_calls.append(kwargs), [due_soon])[1],
    )
    monkeypatch.setattr(
        database_get,
        "open_assigned_tasks",
        lambda **kwargs: (
            open_calls.append(kwargs),
            [undated_old, due_later, hidden, due_soon, undated_new],
        )[1],
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        staticmethod(lambda *items, **_kwargs: list(items)),
    )

    due_list = home_props.TaskList(user=user, scope="due")
    assert due_list.scope == "due"
    assert [t.name for t in due_list.list] == ["Inspect pump"]
    assert len(due_calls) == 1
    assert len(open_calls) == 0

    all_list = home_props.TaskList(user=user, scope="all")
    assert all_list.scope == "all"
    assert [t.name for t in all_list.list] == [
        "Inspect pump",
        "Annual audit",
        "Call electrician",
        "Archive manuals",
    ]
    assert len(open_calls) == 1

    unscheduled_list = home_props.TaskList(user=user, scope="unscheduled")
    assert unscheduled_list.scope == "unscheduled"
    assert [t.name for t in unscheduled_list.list] == [
        "Call electrician",
        "Archive manuals",
    ]


def test_messaging_peer_page_url_respects_view_permissions(monkeypatch):
    viewer = Entities.USER(
        _ds_row(
            "users",
            "viewer-1",
            {"type": "user", "name": "Viewer", "email": "v@example.invalid"},
        )
    )
    peer_page_key = _make_key("instances", "peer-page-1")
    peer_page = Entities.PAGE(
        _ds_row(
            "instances",
            "peer-page-1",
            {"type": "page", "name": "Peer User", "active": True},
        )
    )
    peer = Entities.USER(
        _ds_row(
            "users",
            "peer-1",
            {
                "type": "user",
                "name": "Peer User",
                "email": "p@example.invalid",
                "page": peer_page_key,
            },
        )
    )
    conversation = _ds_row(
        "message_conversation",
        "conv-1",
        {
            "participants": [viewer.key, peer.key],
            "participant_names": {},
            "unread_counts": {},
            "revision": 1,
            "sequence": 1,
        },
    )

    by_key = {peer.key: peer, peer_page.key: peer_page}
    monkeypatch.setattr(
        Entities,
        "fetch",
        staticmethod(
            lambda *keys, **_kwargs: [by_key[k] for k in keys if k in by_key]
        ),
    )
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        staticmethod(lambda key, **_kwargs: by_key.get(key)),
    )
    monkeypatch.setattr(
        messaging_views.collaboration,
        "recipient_allowed",
        lambda *_a, **_kw: True,
    )
    monkeypatch.setattr(
        messaging_views.collaboration,
        "managed_user",
        lambda *_a, **_kw: True,
    )

    # 1. When viewer has Action.VIEW on peer's page, page_url is emitted.
    monkeypatch.setattr(peer_page, "allowed", lambda action, user=None: True)
    status = messaging_views._peer_status([conversation], viewer)[peer.key]
    serialized = messaging_views.serialize_conversation(conversation, viewer, **status)
    assert serialized["peer"]["page_url"] == f"/pages/{peer_page.urlsafe_key}"
    assert messaging_views.peer_page_url(peer, viewer) == f"/pages/{peer_page.urlsafe_key}"

    # 2. When viewer is denied Action.VIEW on peer's page, page_url is None.
    monkeypatch.setattr(peer_page, "allowed", lambda action, user=None: False)
    status_denied = messaging_views._peer_status([conversation], viewer)[peer.key]
    serialized_denied = messaging_views.serialize_conversation(
        conversation, viewer, **status_denied
    )
    assert serialized_denied["peer"]["page_url"] is None
    assert messaging_views.peer_page_url(peer, viewer) is None

    # 3. Deleted peer never emits a page_url.
    deleted = messaging_views.serialize_conversation(
        conversation,
        viewer,
        peer_available=False,
        peer_replyable=False,
        peer_deleted=True,
        peer_page_url="/pages/should-not-leak",
    )
    assert deleted["peer"]["page_url"] is None
