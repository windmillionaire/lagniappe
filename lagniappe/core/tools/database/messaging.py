"""Direct-message Datastore transactions and indexed query recipes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from google.cloud.datastore import Entity as Row
from google.cloud.datastore import Key

from ...definitions import MessageConflict, MessageRevisionConflict
from ...properties import message as message_values
from ...properties import message_conversation as conversation_values
from . import notifications
from .core import DATA, KINDS
from .filter import Filter, Query, Results
from .get import datastore_key
from .transactions import retry_aborted
from .utility import create_named_key, stored_key, stored_row

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from lagniappe.core.entities.user import User

    from .get import Identifier


def conversation_key(first: User, second: User) -> Key:
    return create_named_key(
        "message_conversation",
        conversation_values.conversation_identity(first, second),
    )


def message_key(conversation: Key, sender: User, operation_id: str) -> Key:
    return create_named_key(
        "message",
        message_values.message_identity(sender, operation_id),
        parent=conversation,
    )


def require_participant(conversation: Row | None, user: User) -> None:
    if not conversation or not conversation_values.participant(conversation, user):
        raise PermissionError("Conversation is unavailable.")


@retry_aborted
def _send_message_tx(
    actor: User,
    recipient: User,
    body: str,
    operation_id: str,
    *,
    require_existing: bool = False,
    link: Mapping[str, object] | None = None,
) -> tuple[Row, Row | None, Row | None, bool]:
    from ...entities.message import Message, MessageConversation

    current_conversation_key = conversation_key(actor, recipient)
    current_message_key = message_key(current_conversation_key, actor, operation_id)
    recipient_agg_key = notifications.aggregate_key(recipient)
    now = datetime.now(UTC)
    with DATA.datastore.transaction() as transaction:
        loaded = notifications.get_multi_by_key(
            (current_message_key, current_conversation_key, recipient_agg_key),
            transaction=transaction,
            datastore=DATA.datastore,
        )
        existing_message = loaded.get(current_message_key)
        conversation = loaded.get(current_conversation_key)
        if existing_message is not None:
            if not message_values.payload_matches(
                existing_message, actor, recipient, body, operation_id, link=link
            ):
                raise MessageConflict("Operation ID was already used.")
            return existing_message, conversation, None, False

        if conversation is None and require_existing:
            raise PermissionError("Conversation is unavailable.")
        if conversation is None:
            conversation = stored_row(MessageConversation.create(
                actor,
                recipient,
                key=current_conversation_key,
                now=now,
            ))
        require_participant(conversation, actor)
        if recipient.key not in set(conversation.get("participants") or ()):
            raise PermissionError("Conversation is unavailable.")

        sequence = conversation_values.apply_send(
            conversation, actor, recipient, now
        )
        message = stored_row(Message.create(
            MessageConversation(conversation),
            actor,
            recipient,
            key=current_message_key,
            body=body,
            operation_id=operation_id,
            sequence=sequence,
            now=now,
            link=link,
        ))
        aggregate = notifications.mutate_notification_aggregate(
            transaction,
            recipient,
            message_delta=1,
            row=loaded.get(recipient_agg_key),
        )
        transaction.put(conversation)
        transaction.put(message)
    return message, conversation, aggregate, True


def send_message_record(
    actor: User,
    recipient: User,
    body: str,
    operation_id: str,
    *,
    require_existing: bool = False,
    link: Mapping[str, object] | None = None,
) -> tuple[Row, Row | None, Row | None, bool]:
    return notifications.run_with_notification_aggregate(
        lambda: _send_message_tx(
            actor,
            recipient,
            body,
            operation_id,
            require_existing=require_existing,
            link=link,
        )
    )


@retry_aborted
def _mark_conversation_read_tx(
    user: User, key: Key, expected_revision: int | None = None
) -> tuple[Row, Row | None]:
    user_agg_key = notifications.aggregate_key(user)
    with DATA.datastore.transaction() as transaction:
        loaded = notifications.get_multi_by_key(
            (key, user_agg_key),
            transaction=transaction,
            datastore=DATA.datastore,
        )
        conversation = loaded.get(key)
        if conversation is None:
            raise PermissionError("Conversation is unavailable.")
        require_participant(conversation, user)
        if expected_revision is not None and int(
            conversation.get("revision") or 0
        ) != int(expected_revision):
            raise MessageRevisionConflict(conversation)
        prior = conversation_values.apply_read(
            conversation, user, datetime.now(UTC)
        )
        if not prior:
            return conversation, None
        aggregate = notifications.mutate_notification_aggregate(
            transaction,
            user,
            message_delta=-prior,
            row=loaded.get(user_agg_key),
        )
        transaction.put(conversation)
    return conversation, aggregate


def mark_conversation_read(
    user: User, key: Key, expected_revision: int | None = None
) -> tuple[Row, Row | None]:
    return notifications.run_with_notification_aggregate(
        lambda: _mark_conversation_read_tx(user, key, expected_revision)
    )


@retry_aborted
def _hide_message_tx(user: User, key: Key) -> tuple[Row | None, Row | None]:
    user_agg_key = notifications.aggregate_key(user)
    parent_key = getattr(key, "parent", None)
    with DATA.datastore.transaction() as transaction:
        loaded = notifications.get_multi_by_key(
            (key, parent_key, user_agg_key),
            transaction=transaction,
            datastore=DATA.datastore,
        )
        message = loaded.get(key)
        if message is None:
            return None, None
        conversation_ref = stored_key(message).parent
        if conversation_ref is None:
            conversation = None
        elif conversation_ref in loaded:
            conversation = loaded[conversation_ref]
        else:
            conversation = DATA.datastore.get(conversation_ref, transaction=transaction)
        if conversation is None:
            raise PermissionError("Conversation is unavailable.")
        require_participant(conversation, user)
        hidden: set[Key | None] = set(message.get("hidden_for") or ())
        if user.key in hidden:
            return conversation, None
        hidden.add(user.key)
        message["hidden_for"] = list(hidden)
        message["modified"] = datetime.now(UTC)
        aggregate = None
        if conversation_values.apply_hidden_message(conversation, message, user):
            aggregate = notifications.mutate_notification_aggregate(
                transaction,
                user,
                message_delta=-1,
                row=loaded.get(user_agg_key),
            )
            transaction.put(conversation)
        transaction.put(message)
    return conversation, aggregate


def hide_message_for_user(user: User, key: Key) -> tuple[Row | None, Row | None]:
    return notifications.run_with_notification_aggregate(
        lambda: _hide_message_tx(user, key)
    )


@retry_aborted
def _clear_message_conversation_tx(user: User, key: Key) -> tuple[Row, Row | None]:
    user_agg_key = notifications.aggregate_key(user)
    with DATA.datastore.transaction() as transaction:
        loaded = notifications.get_multi_by_key(
            (key, user_agg_key),
            transaction=transaction,
            datastore=DATA.datastore,
        )
        conversation = loaded.get(key)
        if conversation is None:
            raise PermissionError("Conversation is unavailable.")
        require_participant(conversation, user)
        prior = conversation_values.apply_clear(
            conversation, user, datetime.now(UTC)
        )
        aggregate = None
        if prior:
            aggregate = notifications.mutate_notification_aggregate(
                transaction,
                user,
                message_delta=-prior,
                row=loaded.get(user_agg_key),
            )
        transaction.put(conversation)
    return conversation, aggregate


def clear_message_conversation(user: User, key: Key) -> tuple[Row, Row | None]:
    return notifications.run_with_notification_aggregate(
        lambda: _clear_message_conversation_tx(user, key)
    )


def get_conversation(identifier: Identifier) -> Row | None:
    key = datastore_key(identifier)
    return DATA.datastore.get(key) if key else None


def conversations_page(
    user: User, cursor: str | None = None, limit: int = 25
) -> Results[Row]:
    return (
        Query(KINDS.message_conversations)
        .filter(Filter().eq("visible_to", user.key))
        .order("-last_activity")
        .limit(limit)
        .cursor(cursor)
        .fetch()
    )


def messages_page(
    conversation: Row, cursor: str | None = None, limit: int = 50
) -> Results[Row]:
    return (
        Query(KINDS.messages, ancestor=conversation.key)
        .order("-sequence")
        .limit(limit)
        .cursor(cursor)
        .fetch()
    )


def message_conversation_keys(participant: Identifier) -> list[Key]:
    participant_key = datastore_key(participant)
    if not participant_key:
        return []
    records = (
        Query(KINDS.message_conversations)
        .filter(Filter().eq("participants", participant_key))
        .keys_only()
        .fetch_all()
    )
    return [stored_key(record) for record in records]


def users_message_conversation_keys(participants: Iterable[Identifier]) -> list[Key]:
    """Return deduplicated MessageConversation keys for multiple users in IN-chunked batches."""
    from .get import IN_QUERY_CHUNK_SIZE

    keys = list(
        dict.fromkeys(
            k for raw in participants if (k := datastore_key(raw)) is not None
        )
    )
    if not keys:
        return []
    if len(keys) == 1:
        return message_conversation_keys(keys[0])
    seen: list[Key] = []
    seen_set: set[Key] = set()
    for offset in range(0, len(keys), IN_QUERY_CHUNK_SIZE):
        chunk = keys[offset : offset + IN_QUERY_CHUNK_SIZE]
        records = (
            Query(KINDS.message_conversations)
            .filter(Filter().contains("participants", chunk))
            .keys_only()
            .fetch_all()
        )
        for record in records:
            key = stored_key(record)
            if key not in seen_set:
                seen_set.add(key)
                seen.append(key)
    return seen


def message_keys(conversation: Identifier) -> list[Key]:
    current_key = datastore_key(conversation)
    if not current_key:
        return []
    records = (
        Query(KINDS.messages)
        .ancestor(current_key)
        .keys_only()
        .fetch_all()
    )
    return [stored_key(record) for record in records]
