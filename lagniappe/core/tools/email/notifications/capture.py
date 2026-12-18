"""Capture committed notifications, mentions, and messages for email."""

from typing import TYPE_CHECKING
from ...database.utility import stored_key

if TYPE_CHECKING:
    from lagniappe.core.entities.user import User
    from google.cloud.datastore import Entity as DatastoreRow, Key
    from datetime import datetime
    from lagniappe.core.entities.notification import Notification
    from lagniappe.core.entities.entity import Entity

from datetime import timedelta
from urllib.parse import quote

from ....definitions import Fetch, NotificationEmailMode
from ....entities import Entities
from ...database import notification_email as email_database
from . import dispatch, links, policy


DOCUMENT_MENTION_EVENT = "document_mention"
TASK_ASSIGNMENT_EVENT = "task_assignment"
TASK_COMPLETION_EVENT = "task_completion"

CATEGORY_COLLABORATION = "collaboration"
CATEGORY_TASKS = "tasks"
CATEGORY_AI = "ai"


def _notification_category(target: object, body: str) -> str | None:
    if isinstance(target, Entities.REPORT):
        return CATEGORY_AI
    text = str(body or "").strip()
    if isinstance(target, (Entities.PAGE, Entities.TASK)) and (
        text.endswith("autofill is ready.") or text.startswith("Autofill failed.")
    ):
        return CATEGORY_AI
    if isinstance(target, Entities.FILE) and (
        text.startswith("File summary complete for ")
        or text.startswith("File summary failed")
    ):
        return CATEGORY_AI
    return None


def _event_values(*, source_type, source_key, body, title, target_path, now):
    return {
        "source_type": source_type,
        "source_key": email_database.encoded_key(source_key),
        "body": str(body or "").strip(),
        "title": str(title or "Notification").strip(),
        "target_path": str(target_path or "/"),
        "occurred_at": now,
    }


def _notification_copy(target, body):
    title = "Notification"
    body = str(body or "").strip()
    target_name = str(getattr(target, "name", None) or "").strip()

    if isinstance(target, Entities.REPORT):
        label = "AI"
        title = target_name or f"{label} report"
        if body in {
            f"{label} report is ready.",
            f"{label} report revision is ready.",
        }:
            body = ""
    elif isinstance(target, (Entities.PAGE, Entities.TASK)):
        label = "Task" if isinstance(target, Entities.TASK) else "Page"
        completed = f"{label} autofill is ready."
        if body == completed or body.startswith("Autofill failed."):
            title = f"Autofill: {target_name or label}"
            if body == completed:
                body = ""
    elif isinstance(target, Entities.FILE):
        name = target_name or "file"
        completed = f"File summary complete for {name}"
        if body == completed or body.startswith("File summary failed"):
            title = f"Summarize: {name}"
            if body == completed:
                body = ""

    return title, body


def _record_event(user, values, *, now=None, category=None):
    now = policy.utc(now)
    if not policy.eligible_user(user):
        return None
    if category and not policy.category_enabled(user, category):
        return None
    if category:
        values = {**values, "email_category": category}
    mode = policy.mode(user)
    key = email_database.delivery_key(
        "event",
        email_database.encoded_key(user),
        values["source_type"],
        values["source_key"],
    )
    due_at = (
        now + timedelta(seconds=policy.IMMEDIATE_DELAY_SECONDS)
        if mode is NotificationEmailMode.IMMEDIATE
        else policy.next_digest(user, now)
    )
    row = email_database.new_delivery(
        key,
        user,
        record_type="event",
        mode=mode,
        due_at=due_at,
        preference_epoch=policy.preference_epoch(user),
        now=now,
    )
    row.update(values)
    if mode is NotificationEmailMode.DAILY:
        row["bucket"] = due_at.strftime("%Y%m%dT%H%M%SZ")
    row, created = email_database.put_if_absent(row)
    if created or row.get("state") == "pending":
        stored_mode = NotificationEmailMode.__members__.get(row.get("mode", ""))
        if stored_mode is NotificationEmailMode.DAILY:
            batch = email_database.digest_batch(
                user,
                row["due_at"],
                now,
                preference_epoch=policy.preference_epoch(user),
            )
            dispatch.schedule(batch, now=now)
        else:
            dispatch.schedule(row, now=now)
    return row


def record_notification(notification: Notification | None, *, now: datetime | None = None) -> DatastoreRow | None:
    """Capture one final ordinary notification for email delivery."""
    if (
        notification is None
        or getattr(notification, "notification_type", "ordinary") != "ordinary"
        or getattr(notification, "pending", False)
    ):
        return None
    target_property = getattr(getattr(notification, "properties", None), "target", None)
    if target_property is None:
        target = getattr(notification, "target", None)
    elif getattr(target_property, "is_set", False):
        target = target_property.value
    else:
        target_key = getattr(target_property, "key", None)
        target = (
            Entities.fetch_one(target_key, request=Fetch.direct())
            if target_key is not None
            else None
        )
    now = policy.utc(now)
    event_type = getattr(notification, "db", {}).get("event_type")
    if (
        event_type == TASK_ASSIGNMENT_EVENT
        and isinstance(target, Entities.TASK)
    ):
        sender_name = str(notification.db.get("sender_name") or "A user").strip()
        task_name = str(getattr(target, "name", None) or "task").strip()
        values = _event_values(
            source_type="notification",
            source_key=notification,
            body=f"{sender_name} assigned you the task {task_name}.",
            title="Task assigned",
            target_path=links.target_path(target),
            now=now,
        )
        values.update(
            {
                "event_type": TASK_ASSIGNMENT_EVENT,
                "sender_name": sender_name,
                "task_name": task_name,
            }
        )
        return _record_event(
            getattr(notification, "parent", None),
            values,
            now=now,
            category=CATEGORY_TASKS,
        )

    if (
        event_type == TASK_COMPLETION_EVENT
        and isinstance(target, Entities.TASK)
    ):
        sender_name = str(notification.db.get("sender_name") or "A user").strip()
        task_name = str(getattr(target, "name", None) or "task").strip()
        values = _event_values(
            source_type="notification",
            source_key=notification,
            body=f"{sender_name} completed the task {task_name}.",
            title="Task completed",
            target_path=links.target_path(target),
            now=now,
        )
        values.update(
            {
                "event_type": TASK_COMPLETION_EVENT,
                "sender_name": sender_name,
                "task_name": task_name,
            }
        )
        return _record_event(
            getattr(notification, "parent", None),
            values,
            now=now,
            category=CATEGORY_TASKS,
        )

    raw_body = str(getattr(notification, "body", "") or "")
    title, body = _notification_copy(target, raw_body)
    values = _event_values(
        source_type="notification",
        source_key=notification,
        body=body,
        title=title,
        target_path=links.target_path(target),
        now=now,
    )
    return _record_event(
        getattr(notification, "parent", None),
        values,
        now=now,
        category=_notification_category(target, raw_body),
    )


def record_notification_event(user: User, source_key: Key, *, body: str, target: Entity | None = None, now: datetime | None = None) -> DatastoreRow | None:
    """Capture a known final notification at a direct transaction boundary."""
    now = policy.utc(now)
    values = _event_values(
        source_type="notification",
        source_key=source_key,
        body=body,
        title="Notification",
        target_path=links.target_path(target),
        now=now,
    )
    return _record_event(
        user,
        values,
        now=now,
        category=_notification_category(target, body),
    )


def record_document_mention(user: User, source_key: Key, *, document: Entity, now: datetime | None = None) -> DatastoreRow | None:
    """Capture a document mention with its dedicated email presentation."""
    now = policy.utc(now)
    document_name = str(getattr(document, "name", None) or "document").strip()
    values = _event_values(
        source_type="notification",
        source_key=source_key,
        body=f"You were mentioned in the {document_name} document.",
        title="Document mention",
        target_path=f"{links.target_path(document)}?tab=document",
        now=now,
    )
    values.update(
        {"event_type": DOCUMENT_MENTION_EVENT, "document_name": document_name}
    )
    return _record_event(
        user,
        values,
        now=now,
        category=CATEGORY_COLLABORATION,
    )


def record_message(message: DatastoreRow, conversation: DatastoreRow, recipient: User, *, now: datetime | None = None) -> DatastoreRow | None:
    """Capture a newly-created inbound direct message."""
    now = policy.utc(now or message.get("created"))
    if not policy.eligible_user(recipient):
        return None
    if not policy.category_enabled(recipient, CATEGORY_COLLABORATION):
        return None
    conversation_id = email_database.encoded_key(stored_key(conversation))
    values = _event_values(
        source_type="message",
        source_key=message.key,
        body=message.get("body"),
        title=f"Message from {message.get('sender_name') or 'a user'}",
        target_path=f"/messages?with={quote(conversation_id, safe='')}",
        now=now,
    )
    values.update(
        {
            "email_category": CATEGORY_COLLABORATION,
            "conversation": conversation.key,
            "message": message.key,
            "message_sequence": int(message.get("sequence") or 0),
            "sender": message.get("sender"),
            "sender_name": message.get("sender_name") or "a user",
            "link": message.get("link"),
        }
    )
    if policy.mode(recipient) is NotificationEmailMode.DAILY:
        return _record_event(recipient, values, now=now)

    key = email_database.delivery_key(
        "message-candidate", email_database.encoded_key(recipient), conversation_id
    )
    due_at = now + timedelta(seconds=policy.IMMEDIATE_DELAY_SECONDS)
    row, schedule = email_database.upsert_message_candidate(
        key,
        recipient,
        values,
        due_at=due_at,
        preference_epoch=policy.preference_epoch(recipient),
        now=now,
    )
    if schedule:
        task_name = dispatch.schedule(
            row, task_suffix=row["message_sequence"], now=now
        )
        email_database.mark_message_scheduled(
            row, row["message_sequence"], task_name, now
        )
    return row
