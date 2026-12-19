"""Atomic mention-marker, notification, and aggregate persistence."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from google.cloud.datastore import Entity as Row
from google.cloud.datastore import Key

from ...properties import mention
from . import notifications
from .core import DATA
from .transactions import retry_aborted
from .utility import create_named_key

if TYPE_CHECKING:
    from lagniappe.core.entities.entity import Entity as DomainEntity
    from lagniappe.core.entities.user import User


@retry_aborted
def _create_mention_delivery_tx(
    actor: User,
    recipient: User,
    document: DomainEntity,
    occurrence_id: str,
    display_name: str,
) -> tuple[bool, Row | None, Key]:
    from ...entities.mention import MentionMarker

    identity = mention.occurrence_identity(document, occurrence_id)
    marker_key = create_named_key("mention_marker", identity, parent=document)
    notification_key = notifications.ordinary_notification_key(
        recipient, f"document-mention-{identity}"
    )
    recipient_agg_key = notifications.aggregate_key(recipient)
    now = datetime.now(UTC)
    with DATA.datastore.transaction() as transaction:
        loaded = notifications.get_multi_by_key(
            (marker_key, recipient_agg_key),
            transaction=transaction,
            datastore=DATA.datastore,
        )
        marker = loaded.get(marker_key)
        if marker is not None:
            return False, None, notification_key
        marker = MentionMarker.create(
            actor,
            recipient,
            document,
            occurrence_id,
            display_name,
            key=marker_key,
            now=now,
        ).db
        notification = notifications.prepare_ordinary_notification(
            notification_key,
            recipient,
            body=f"{actor.name} mentioned you in {document.name}.",
            target=document,
            target_tab="document",
        )
        aggregate = notifications.mutate_notification_aggregate(
            transaction,
            recipient,
            ordinary_delta=1,
            row=loaded.get(recipient_agg_key),
        )
        transaction.put(marker)
        transaction.put(notification)
    return True, aggregate, notification_key


def create_mention_delivery(
    actor: User,
    recipient: User,
    document: DomainEntity,
    occurrence_id: str,
    display_name: str,
) -> tuple[bool, Row | None, Key]:
    return notifications.run_with_notification_aggregate(
        lambda: _create_mention_delivery_tx(
            actor,
            recipient,
            document,
            occurrence_id,
            display_name,
        )
    )
