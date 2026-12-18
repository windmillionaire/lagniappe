"""Participant-authorized direct-message reads and browser projections."""

from typing import TYPE_CHECKING, TypedDict, cast

if TYPE_CHECKING:
    from lagniappe.core.entities.user import User
    from google.cloud.datastore import Entity as DatastoreRow, Key

from ...definitions import Action, Fetch, FetchReason
from ...entities import Entities
from ...properties import message as message_values
from ...properties import message_conversation as conversation_values
from .. import collaboration
from lagniappe.core.tools.database import messaging as database_messaging
from ..database import messaging as message_database


class ConversationPeer(TypedDict):
    id: str | None
    name: str
    available: bool
    replyable: bool
    deleted: bool
    page_url: str | None


class ConversationProjection(TypedDict):
    id: str | None
    peer: ConversationPeer
    last_activity: str | None
    last_sender: str | None
    unread: int
    revision: int
    sequence: int


CONVERSATION_PAGE_SIZE = 25
HISTORY_PAGE_SIZE = 50


def _peer_page_key(peer: object) -> Key | None:
    props = getattr(peer, "properties", None)
    page_prop = getattr(props, "page", None)
    return getattr(page_prop, "key", None)


def peer_page_url(peer: User | None, viewer: User) -> str | None:
    if peer is None:
        return None
    page_key = _peer_page_key(peer)
    if page_key is None:
        return None
    loaded = Entities.fetch_one(
        page_key,
        request=Fetch.nested(
            because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
        ),
    )
    if isinstance(loaded, Entities.PAGE) and loaded.allowed(Action.VIEW, user=viewer):
        return f"/pages/{loaded.urlsafe_key}"
    return None


def _peer_status(rows, user):
    peers = {
        conversation_values.peer_key(row, user)
        for row in rows
        if conversation_values.peer_key(row, user) is not None
    }
    loaded = {
        entity.key: entity
        for entity in Entities.fetch(*peers, request=Fetch.direct())
        if isinstance(entity, Entities.USER)
    }
    page_keys = [
        page_key
        for peer in loaded.values()
        if (page_key := _peer_page_key(peer)) is not None
    ]
    loaded_pages = (
        {
            entity.key: entity
            for entity in Entities.fetch(
                *page_keys,
                request=Fetch.nested(
                    because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
                ),
            )
            if isinstance(entity, Entities.PAGE)
        }
        if page_keys
        else {}
    )
    status = {}
    for key in peers:
        peer = loaded.get(key)
        page_key = _peer_page_key(peer) if peer is not None else None
        peer_page = loaded_pages.get(page_key) if page_key is not None else None
        status[key] = {
            "peer_available": bool(
                peer
                and collaboration.recipient_allowed(
                    user, peer, channel="message"
                )
            ),
            "peer_replyable": bool(
                peer and collaboration.managed_user(peer)
            ),
            "peer_deleted": peer is None,
            "peer_page_url": (
                f"/pages/{peer_page.urlsafe_key}"
                if peer_page is not None and peer_page.allowed(Action.VIEW, user=user)
                else None
            ),
        }
    return status


def serialize_conversation(
    conversation: DatastoreRow,
    user: User,
    *,
    peer_available: bool = True,
    peer_replyable: bool = True,
    peer_deleted: bool = False,
    peer_page_url: str | None = None,
) -> ConversationProjection:
    user_id = conversation_values.participant_id(user)
    peer_key = conversation_values.peer_key(conversation, user)
    peer_id = conversation_values.encoded_identifier(peer_key) if peer_key else None
    names = conversation.get("participant_names") or {}
    return {
        "id": conversation_values.encoded_identifier(conversation.key),
        "peer": {
            "id": peer_id,
            "name": names.get(peer_id) or "Deleted user",
            "available": bool(peer_available),
            "replyable": bool(peer_replyable),
            "deleted": bool(peer_deleted),
            "page_url": None if peer_deleted else peer_page_url,
        },
        "last_activity": (
            last_activity.isoformat()
            if (last_activity := conversation.get("last_activity"))
            else None
        ),
        "last_sender": conversation_values.encoded_identifier(
            conversation.get("last_sender")
        )
        if conversation.get("last_sender")
        else None,
        "unread": int((conversation.get("unread_counts") or {}).get(user_id) or 0),
        "revision": int(conversation.get("revision") or 0),
        "sequence": int(conversation.get("sequence") or 0),
    }


def serialize_message(message: DatastoreRow, viewer: User) -> dict[str, object]:
    return message_values.projection(message, viewer)


def conversations(user: User, cursor: str | None = None, limit: int = CONVERSATION_PAGE_SIZE) -> dict[str, object]:
    if not collaboration.managed_user(user):
        raise PermissionError("Messaging is available to managed users only.")
    page = database_messaging.conversations_page(user, cursor, limit)
    rows = list(page)
    peer_status = _peer_status(rows, user)
    unavailable = {
        "peer_available": False,
        "peer_replyable": False,
        "peer_deleted": True,
    }
    return {
        "conversations": [
            serialize_conversation(
                row,
                user,
                **peer_status.get(
                    conversation_values.peer_key(row, user), unavailable
                ),
            )
            for row in rows
        ],
        "cursor": page.next_cursor,
    }


def get_conversation(user: User, conversation_identifier: str | Key) -> DatastoreRow:
    conversation = database_messaging.get_conversation(conversation_identifier)
    message_database.require_participant(conversation, user)
    return cast("DatastoreRow", conversation)


def conversation_history(
    user: User,
    conversation_identifier: str | Key,
    cursor: str | None = None,
    limit: int = HISTORY_PAGE_SIZE,
) -> dict[str, object]:
    conversation = get_conversation(user, conversation_identifier)
    peer_key = conversation_values.peer_key(conversation, user)
    peer_status = _peer_status([conversation], user).get(
        peer_key,
        {
            "peer_available": False,
            "peer_replyable": False,
            "peer_deleted": True,
        },
    )
    user_id = conversation_values.participant_id(user)
    cleared = int((conversation.get("cleared_through") or {}).get(user_id) or 0)
    visible = []
    next_cursor = cursor
    exhausted = False
    while len(visible) < limit and not exhausted:
        requested = limit - len(visible)
        page = database_messaging.messages_page(conversation, next_cursor, requested)
        next_cursor = page.next_cursor
        for row in page:
            if int(row.get("sequence") or 0) <= cleared:
                exhausted = True
                break
            if user.key not in set(row.get("hidden_for") or ()):
                visible.append(row)
                if len(visible) == limit:
                    break
        if not page.next_cursor:
            exhausted = True
    return {
        "conversation": serialize_conversation(conversation, user, **peer_status),
        "messages": [serialize_message(row, user) for row in reversed(visible)],
        "cursor": None if exhausted else next_cursor,
    }
