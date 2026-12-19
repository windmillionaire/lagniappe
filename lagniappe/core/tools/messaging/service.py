"""Authorization and post-commit orchestration for direct messages."""

from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from lagniappe.core.entities.user import User
    from google.cloud.datastore import Entity as DatastoreRow, Key

from ...definitions import MessageRevisionConflict
from ...exceptions import ValidationError
from ...properties import message as message_values
from ...properties import message_conversation as conversation_values
from .. import collaboration
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import messaging as database_messaging
from ..email.notifications import capture as email_capture
from ..notifications import service as notification_service
from . import links as message_links
from . import views


def _resolve_message_recipient(
    actor: User,
    recipient_identifier: str,
    conversation_identifier: str | None = None,
    *,
    verify_existing_conversation: bool = False,
) -> tuple[User, bool]:
    recipient = collaboration.resolve_user(recipient_identifier)
    if not recipient:
        raise PermissionError("Recipient is not eligible for messages.")
    can_initiate = collaboration.recipient_allowed(actor, recipient, channel="message")
    reply_key = (
        database_get.datastore_key(conversation_identifier)
        if conversation_identifier
        else None
    )
    reply_matches = bool(
        reply_key and reply_key == database_messaging.conversation_key(actor, recipient)
    )
    if conversation_identifier and not reply_matches:
        raise PermissionError("Conversation is unavailable.")
    if not can_initiate and not reply_matches:
        raise PermissionError("Recipient is not eligible for messages.")
    if verify_existing_conversation and not can_initiate:
        conversation = (
            database_messaging.get_conversation(reply_key)
            if reply_key is not None
            else None
        )
        database_messaging.require_participant(conversation, actor)
    return recipient, can_initiate


def check_message_link(
    actor: User,
    recipient_identifier: str,
    link_url: str | None,
    conversation_identifier: str | None = None,
) -> dict[str, object]:
    if not str(recipient_identifier or "").strip():
        raise ValidationError("Recipient is required.")
    recipient, _can_initiate = _resolve_message_recipient(
        actor,
        recipient_identifier,
        conversation_identifier,
        verify_existing_conversation=True,
    )
    try:
        link = message_links.resolve_message_link(
            link_url, actor=actor, recipient=recipient
        )
    except ValidationError as error:
        return {"allowed": False, "error": str(error)}
    return {"allowed": True, "link": link}


def send_message(
    actor: User,
    recipient_identifier: str,
    body: str,
    operation_id: str,
    conversation_identifier: str | None = None,
    link_url: str | None = None,
) -> dict[str, object]:
    recipient, can_initiate = _resolve_message_recipient(
        actor, recipient_identifier, conversation_identifier
    )
    body = message_values.normalize_body(body)
    operation_id = message_values.normalize_operation_id(operation_id)
    cleaned_link_url = str(link_url or "").strip() if link_url is not None else ""
    link = (
        message_links.resolve_message_link(
            cleaned_link_url, actor=actor, recipient=recipient
        )
        if cleaned_link_url
        else None
    )
    message, conversation, aggregate, created = database_messaging.send_message_record(
        actor,
        recipient,
        body,
        operation_id,
        require_existing=not can_initiate,
        link=link,
    )
    if conversation is None:
        raise PermissionError("Conversation is unavailable.")
    if aggregate is not None:
        notification_service.publish_notification_aggregate(recipient, aggregate)
    if created:
        try:
            email_capture.record_message(message, conversation, recipient)
        except Exception as error:
            from ...exceptions import capture

            capture(error, context={"operation": "message-email-capture"})
    return {
        "message": views.serialize_message(message, actor),
        "conversation": views.serialize_conversation(
            conversation,
            actor,
            peer_page_url=views.peer_page_url(recipient, actor),
        ),
        "created": created,
    }


def mark_read(user: User, conversation_identifier: str | Key, expected_revision: int | None = None) -> views.ConversationProjection:
    key = database_get.datastore_key(conversation_identifier)
    if not key:
        raise ValueError("Conversation key is invalid.")
    try:
        conversation, aggregate = database_messaging.mark_conversation_read(
            user, key, expected_revision
        )
    except MessageRevisionConflict as error:
        error.conversation = views.serialize_conversation(cast("DatastoreRow", error.conversation), user)
        raise
    if aggregate is not None:
        notification_service.publish_notification_aggregate(user, aggregate)
    peer_key = conversation_values.peer_key(conversation, user)
    peer_status = views._peer_status([conversation], user).get(
        peer_key,
        {
            "peer_available": False,
            "peer_replyable": False,
            "peer_deleted": True,
        },
    )
    return views.serialize_conversation(conversation, user, **peer_status)


def hide_message(user: User, message_identifier: str | Key) -> bool:
    key = database_get.datastore_key(message_identifier)
    if not key:
        raise ValueError("Message key is invalid.")
    conversation, aggregate = database_messaging.hide_message_for_user(user, key)
    if aggregate is not None:
        notification_service.publish_notification_aggregate(user, aggregate)
    return bool(conversation)


def clear_conversation(user: User, conversation_identifier: str | Key) -> views.ConversationProjection:
    key = database_get.datastore_key(conversation_identifier)
    if not key:
        raise ValueError("Conversation key is invalid.")
    conversation, aggregate = database_messaging.clear_message_conversation(user, key)
    if aggregate is not None:
        notification_service.publish_notification_aggregate(user, aggregate)
    return views.serialize_conversation(conversation, user)
