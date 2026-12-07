"""Persisted direct-message values, identity, validation, and projection."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities import types as models


import hashlib

from ..exceptions import ValidationError
from .base_db import DBProperty
from .message_conversation import encoded_identifier, participant_id


MESSAGE_BODY_LIMIT = 1000
OPERATION_ID_LIMIT = 128
LINK_PATH_LIMIT = 1024
LINK_LABEL_LIMIT = 200
LINK_KIND_LIMIT = 40


def normalize_link(value: object) -> dict[str, str] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ValidationError("Message link is invalid.")
    raw_path = value.get("path")
    raw_label = value.get("label")
    raw_kind = value.get("kind")
    if (
        not isinstance(raw_path, str)
        or not isinstance(raw_label, str)
        or not isinstance(raw_kind, str)
    ):
        raise ValidationError("Message link is invalid.")
    path = raw_path.strip()
    label = " ".join(raw_label.split()).strip()
    kind = raw_kind.strip()
    if (
        not path
        or not path.startswith("/")
        or path.startswith("//")
        or len(path) > LINK_PATH_LIMIT
        or "\\" in path
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in path)
    ):
        raise ValidationError("Message link path is invalid.")
    if not label or len(label) > LINK_LABEL_LIMIT:
        raise ValidationError("Message link label is invalid.")
    if not kind or len(kind) > LINK_KIND_LIMIT:
        raise ValidationError("Message link kind is invalid.")
    return {"path": path, "label": label, "kind": kind}


def normalize_body(value: object) -> str:
    if not isinstance(value, str):
        raise ValidationError("Message body is required.")
    body = value.strip()
    if not body:
        raise ValidationError("Message body is required.")
    if len(body) > MESSAGE_BODY_LIMIT:
        raise ValidationError(
            f"Message body must be {MESSAGE_BODY_LIMIT} characters or fewer."
        )
    return body


def normalize_operation_id(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError("Message operation ID is required.")
    operation_id = value.strip()
    if len(operation_id) > OPERATION_ID_LIMIT:
        raise ValidationError("Message operation ID is too long.")
    return operation_id


def message_identity(sender: models.User | Key, operation_id: str) -> str:
    identity = f"{participant_id(sender)}\0{operation_id}"
    return hashlib.sha256(identity.encode()).hexdigest()


def initial_values(
    conversation: models.MessageConversation | DatastoreEntity,
    actor: models.User,
    recipient: models.User,
    body: str,
    operation_id: str,
    sequence: int,
    now: datetime,
    *,
    link: Mapping[str, object] | None = None,
) -> dict[str, object]:
    values: dict[str, object] = {
        "type": "message",
        "kind": "message",
        "conversation": conversation.key,
        "sequence": sequence,
        "sender": actor.key,
        "recipient": recipient.key,
        "sender_name": actor.name,
        "recipient_name": recipient.name,
        "body": body,
        "hidden_for": [],
        "operation_id": operation_id,
        "active": True,
        "created": now,
        "modified": now,
    }
    normalized_link = normalize_link(link)
    if normalized_link is not None:
        values["link"] = normalized_link
    return values


def _stored_link(row: Mapping[str, object]) -> dict[str, str] | None:
    raw = row.get("link")
    if raw is None:
        return None
    try:
        return normalize_link(raw)
    except ValidationError:
        return None


def payload_matches(
    row: Mapping[str, object],
    actor: models.User,
    recipient: models.User,
    body: str,
    operation_id: str,
    *,
    link: Mapping[str, object] | None = None,
) -> bool:
    return bool(
        row.get("sender") == actor.key
        and row.get("recipient") == recipient.key
        and row.get("body") == body
        and row.get("operation_id") == operation_id
        and _stored_link(row) == normalize_link(link)
    )


def projection(row: DatastoreEntity, viewer: models.User) -> dict[str, object]:
    created = row.get("created")
    sender_id = encoded_identifier(row.get("sender"))
    recipient_id = encoded_identifier(row.get("recipient"))
    return {
        "id": encoded_identifier(row.key),
        "sequence": int(row.get("sequence") or 0),
        "sender": {
            "id": sender_id,
            "name": row.get("sender_name") or "Deleted user",
        },
        "recipient": {
            "id": recipient_id,
            "name": row.get("recipient_name") or "Deleted user",
        },
        "body": row.get("body") or "",
        "link": _stored_link(row),
        "created": created.isoformat() if created else None,
        "mine": row.get("sender") == viewer.key,
    }


class Conversation(DBProperty["Key"]):
    _id = "conversation"


class Sequence(DBProperty[int]):
    _id = "sequence"


class Sender(DBProperty["Key"]):
    _id = "sender"


class Recipient(DBProperty["Key"]):
    _id = "recipient"


class SenderName(DBProperty[str]):
    _id = "sender_name"


class RecipientName(DBProperty[str]):
    _id = "recipient_name"


class Body(DBProperty[str]):
    _id = "body"


class HiddenFor(DBProperty["list[Key]"]):
    _id = "hidden_for"


class OperationID(DBProperty[str]):
    _id = "operation_id"


class Link(DBProperty["dict[str, str] | None"]):
    _id = "link"
