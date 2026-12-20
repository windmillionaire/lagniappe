"""Direct-message transactions, projections, and deletion contracts."""

from types import SimpleNamespace

from google.cloud.datastore import Entity as DatastoreEntity
from google.cloud.datastore import Key
import pytest

from lagniappe.core.definitions import MessageConflict, MessageRevisionConflict
from lagniappe.core.entities.message import Message, MessageConversation
from lagniappe.core.exceptions import ValidationError
from lagniappe.core.mutations.delete import DeleteCollector
from lagniappe.core.properties import message as message_values
from lagniappe.core.properties import message_conversation as conversation_values
from lagniappe.core.tools.database import messaging as messaging_database
from lagniappe.core.tools.database import notifications as notification_database
from lagniappe.core.tools.messaging import service as message_service
from lagniappe.core.tools.messaging import views as message_views
from lagniappe.core.tools.notifications import service as notification_service
from testing.utility.messaging_fakes import MemoryDatastore, managed_user


pytestmark = pytest.mark.unit


def test_message_transactions_are_idempotent_and_keep_exact_unread_counts(monkeypatch):
    store = MemoryDatastore()
    monkeypatch.setattr(messaging_database.DATA, "_datastore_client", store)
    actor = managed_user("actor", "Alice")
    recipient = managed_user("recipient", "Bob")
    recipient_aggregate = notification_database.new_aggregate(
        notification_database.aggregate_key(recipient)
    )
    actor_aggregate = notification_database.new_aggregate(
        notification_database.aggregate_key(actor)
    )
    store.put(recipient_aggregate)
    store.put(actor_aggregate)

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
    published = []
    monkeypatch.setattr(
        message_service.notification_service,
        "publish_notification_aggregate",
        lambda user, aggregate: published.append((user, dict(aggregate))),
    )
    monkeypatch.setattr(
        message_views,
        "_peer_status",
        lambda rows, user: {
            conversation_values.peer_key(rows[0], user): {
                "peer_available": True,
                "peer_replyable": True,
                "peer_deleted": False,
            }
        },
    )

    first = message_service.send_message(
        actor, recipient.urlsafe_key, "  hello  ", "op-1"
    )
    replay = message_service.send_message(
        actor, recipient.urlsafe_key, "hello", "op-1"
    )

    assert first["created"] is True
    assert first["message"]["body"] == "hello"
    assert replay["created"] is False
    assert replay["message"]["id"] == first["message"]["id"]
    conversation_key = messaging_database.conversation_key(actor, recipient)
    assert conversation_key == messaging_database.conversation_key(recipient, actor)
    conversation = store.get(conversation_key)
    assert "hash" not in conversation
    messages = [row for row in store.rows.values() if row.get("type") == "message"]
    assert len(messages) == 1 and "hash" not in messages[0]
    recipient_id = conversation_values.participant_id(recipient)
    assert conversation["unread_counts"][recipient_id] == 1
    assert notification_service.aggregate_counts(recipient_aggregate)["count"] == 1
    assert recipient_aggregate["message_revision"] == 1
    monkeypatch.setattr(
        message_service.collaboration,
        "recipient_allowed",
        lambda candidate, *_args, **_kwargs: candidate is actor,
    )
    with pytest.raises(PermissionError):
        message_service.send_message(
            recipient,
            actor.urlsafe_key,
            "reply without conversation",
            "reply-denied",
        )
    reply = message_service.send_message(
        recipient,
        actor.urlsafe_key,
        "reply in conversation",
        "reply-1",
        conversation_key,
    )
    assert reply["created"] is True
    assert reply["message"]["body"] == "reply in conversation"

    with pytest.raises(MessageConflict):
        message_service.send_message(
            actor, recipient.urlsafe_key, "changed", "op-1"
        )

    with pytest.raises(MessageRevisionConflict):
        message_service.mark_read(recipient, conversation_key, 0)
    message_service.mark_read(
        recipient, conversation_key, conversation["revision"]
    )
    read = store.get(conversation_key)
    aggregate = store.get(notification_database.aggregate_key(recipient))
    assert read["unread_counts"][recipient_id] == 0
    assert aggregate["unread_message_count"] == 0
    assert aggregate["message_revision"] == 1

    second, conversation, _aggregate, created = messaging_database.send_message_record(
        actor, recipient, "second", "op-2"
    )
    assert created is True
    assert message_service.hide_message(recipient, second.key)
    aggregate = store.get(notification_database.aggregate_key(recipient))
    assert recipient.key in store.get(second.key)["hidden_for"]
    assert aggregate["unread_message_count"] == 0
    assert aggregate["message_revision"] == 2

    messaging_database.send_message_record(actor, recipient, "third", "op-3")
    message_service.clear_conversation(recipient, conversation_key)
    cleared = store.get(conversation_key)
    aggregate = store.get(notification_database.aggregate_key(recipient))
    assert recipient.key not in cleared["visible_to"]
    assert cleared["cleared_through"][recipient_id] == cleared["sequence"]
    assert aggregate["unread_message_count"] == 0

    message_service.send_message(actor, recipient.urlsafe_key, "fourth", "op-4")
    restored = store.get(conversation_key)
    assert set(restored["visible_to"]) == {actor.key, recipient.key}
    assert restored["unread_counts"][recipient_id] == 1
    assert published[-1][1]["unread_message_count"] == 1

    class PageResult(list):
        next_cursor = "next-page"

    class MessageQuery:
        def __init__(self, kind, ancestor=None):
            self.kind = kind
            self.ancestor = ancestor
            self.page_limit = None

        def filter(self, _filter):
            return self

        def order(self, _field):
            return self

        def limit(self, value):
            self.page_limit = value
            return self

        def cursor(self, _value):
            return self

        def fetch(self):
            if self.kind == messaging_database.KINDS.message_conversations:
                return PageResult([restored])
            rows = sorted(
                (
                    row
                    for row in store.rows.values()
                    if row.key.parent == conversation_key
                    and row.get("type") == "message"
                ),
                key=lambda row: row["sequence"],
                reverse=True,
            )
            page = PageResult(rows[: self.page_limit])
            page.next_cursor = None
            return page

    monkeypatch.setattr(messaging_database, "Query", MessageQuery)
    listed = message_views.conversations(recipient)
    history = message_views.conversation_history(recipient, restored.key)
    assert listed["conversations"][0]["peer"]["available"] is True
    assert listed["conversations"][0]["peer"]["replyable"] is True
    assert listed["cursor"] == "next-page"
    assert [item["body"] for item in history["messages"]] == ["fourth"]

    stranger = managed_user("stranger", "Mallory")
    with pytest.raises(PermissionError, match="unavailable"):
        message_views.conversation_history(stranger, restored.key)

    with pytest.raises(ValidationError):
        message_values.normalize_body("   ")
    with pytest.raises(ValidationError):
        message_values.normalize_body("x" * 1001)


def test_user_delete_preserves_or_purges_message_history_by_survivor(monkeypatch):
    deleted_user = managed_user("deleted", "Deleted User")
    survivor = managed_user("survivor", "Surviving User")
    conversation_key = Key(
        messaging_database.KINDS.message_conversations.value,
        "conversation",
        project="messaging-test",
    )
    conversation_row = DatastoreEntity(key=conversation_key)
    conversation_row.update(
        {
            "type": "message_conversation",
            "participants": [deleted_user.key, survivor.key],
            "visible_to": [deleted_user.key, survivor.key],
            "participant_names": {
                conversation_values.participant_id(deleted_user): deleted_user.name,
                conversation_values.participant_id(survivor): survivor.name,
            },
        }
    )
    conversation = MessageConversation(conversation_row)
    message_key = Key(
        messaging_database.KINDS.messages.value,
        "message",
        parent=conversation_key,
        project="messaging-test",
    )

    class MessagingRegistry:
        USER = SimpleNamespace
        MESSAGE_CONVERSATION = MessageConversation
        MESSAGE = Message

        def __init__(self, *rows):
            self.rows = {row.key: row for row in rows}

        def fetch(self, *keys, request):
            return [self.rows[key] for key in keys if key in self.rows]

    monkeypatch.setattr(
        "lagniappe.core.mutations.delete.database_messaging.message_conversation_keys",
        lambda _user: [conversation_key],
    )
    monkeypatch.setattr(
        "lagniappe.core.mutations.delete.database_messaging.message_keys",
        lambda _conversation: [message_key],
    )

    preserving = DeleteCollector(
        MessagingRegistry(deleted_user, survivor, conversation)
    )
    preserving.user_messages(deleted_user)
    preserving.delete(deleted_user)
    preserving.finalize_message_conversations()

    assert conversation.db["visible_to"] == [survivor.key]
    assert conversation.db["participant_names"][
        conversation_values.participant_id(deleted_user)
    ] == "Deleted User"
    assert [item.entity for item in preserving.survivors] == [conversation]
    assert preserving.survivors[0].refresh_cache is False
    assert conversation.to_cache == {}
    assert conversation.required == []
    assert conversation.properties.requires.value == []
    assert Message(message_key).to_cache == {}
    assert Message(message_key).required == []
    assert conversation not in preserving.to_delete

    purging = DeleteCollector(MessagingRegistry(survivor, conversation))
    purging.user_messages(survivor)
    purging.delete(survivor)
    purging.finalize_message_conversations()

    deleted_keys = {entity.key for entity in purging.to_delete}
    assert conversation_key in deleted_keys
    assert message_key in deleted_keys


def test_conversation_history_does_not_skip_messages_after_hidden_rows(monkeypatch):
    from datetime import UTC, datetime

    from lagniappe.core.tools.messaging import views as messaging_views

    viewer = managed_user("viewer", "Viewer")
    peer = managed_user("peer", "Peer")
    conversation_key = Key(
        messaging_database.KINDS.message_conversations.value,
        "conv-paginated",
        project="messaging-test",
    )
    conversation = DatastoreEntity(key=conversation_key)
    conversation.update(
        {
            "type": "message_conversation",
            "participants": [viewer.key, peer.key],
            "visible_to": [viewer.key, peer.key],
            "participant_names": {
                conversation_values.participant_id(viewer): viewer.name,
                conversation_values.participant_id(peer): peer.name,
            },
            "last_sequence": 5,
            "unread_counts": {},
            "cleared_through": {},
        }
    )

    def make_msg(seq: int, *, hidden: bool = False) -> DatastoreEntity:
        row = DatastoreEntity(
            key=Key(
                messaging_database.KINDS.messages.value,
                f"msg-{seq}",
                parent=conversation_key,
                project="messaging-test",
            )
        )
        row.update(
            {
                "type": "message",
                "sequence": seq,
                "sender": peer.key,
                "body": f"Message {seq}",
                "created": datetime(2026, 12, 3, 12, seq, tzinfo=UTC),
                "hidden_for": [viewer.key] if hidden else [],
            }
        )
        return row

    # Newest-first stream: 5, 4 (hidden), 3, 2, 1. Limit=2 should return [3, 5] on
    # page 1 and [1, 2] on page 2 without dropping message 2.
    all_rows = [
        make_msg(5),
        make_msg(4, hidden=True),
        make_msg(3),
        make_msg(2),
        make_msg(1),
    ]

    class FakePage(list):
        def __init__(self, items, next_cursor):
            super().__init__(items)
            self.next_cursor = next_cursor

    def fake_messages_page(_conversation, cursor, requested):
        start = int(cursor) if cursor is not None else 0
        slice_rows = all_rows[start : start + requested]
        end = start + len(slice_rows)
        next_cursor = str(end) if end < len(all_rows) else None
        return FakePage(slice_rows, next_cursor)

    monkeypatch.setattr(
        messaging_views.database_messaging,
        "get_conversation",
        lambda _key: conversation,
    )
    monkeypatch.setattr(
        messaging_views.database_messaging, "messages_page", fake_messages_page
    )
    monkeypatch.setattr(
        messaging_views,
        "_peer_status",
        lambda _convs, _user: {
            peer.key: {
                "peer_available": True,
                "peer_replyable": True,
                "peer_deleted": False,
            }
        },
    )

    page1 = messaging_views.conversation_history(
        viewer, conversation_key, limit=2
    )
    assert [m["sequence"] for m in page1["messages"]] == [3, 5]
    assert page1["cursor"] is not None

    page2 = messaging_views.conversation_history(
        viewer, conversation_key, cursor=page1["cursor"], limit=2
    )
    assert [m["sequence"] for m in page2["messages"]] == [1, 2]
    assert page2["cursor"] is None


@pytest.mark.unit
def test_messaging_peer_page_url_respects_view_permissions(monkeypatch):
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.messaging import views as messaging_views

    def _ds_row(kind: str, entity_id: str, data: dict[str, object]) -> DatastoreEntity:
        row = DatastoreEntity(key=Key(kind, entity_id, project="test-project"))
        row.update(data)
        return row

    viewer = Entities.USER(
        _ds_row(
            "users",
            "viewer-1",
            {"type": "user", "name": "Viewer", "email": "v@example.invalid"},
        )
    )
    peer_page_key = Key("instances", "peer-page-1", project="test-project")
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
    assert (
        messaging_views.peer_page_url(peer, viewer) == f"/pages/{peer_page.urlsafe_key}"
    )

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
