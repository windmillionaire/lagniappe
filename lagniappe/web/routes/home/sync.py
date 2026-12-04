"""Apply revisioned collaborative-document updates."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue

from flask import request
from flask_login import current_user

from lagniappe.core.definitions import Action, Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.tools import cache
from lagniappe.core.tools.cache import documents
from lagniappe.core.tools.document_updates import (
    document_seed,
    fresh_document,
    save_checkpoint,
)
from lagniappe.core.tools.mentions import service as mentions
from lagniappe.core.tools.polling.forms import validate_sync_payload
from lagniappe.web import responses
from lagniappe.web.auth import authenticated_user, logged_in

from . import internal


def _document_seed(entity):
    return document_seed(entity)


def _document_fingerprint(entity) -> str | None:
    return entity.properties.document.fingerprint


@internal.route("/sync", methods=["POST"])
@logged_in
def sync() -> ResponseReturnValue:
    """Append Yjs deltas and persist only current-generation checkpoints."""
    payload = request.get_json(silent=True) or {}
    error = validate_sync_payload(payload)
    if error:
        return responses.error(error)

    updates = payload["updates"]
    keys = list(dict.fromkeys(update["key"] for update in updates))
    entities = {
        entity.urlsafe_key: entity
        for entity in Entities.fetch(*keys, request=Fetch.direct())
        if entity and entity.allowed(Action.EDIT, user=current_user)
    }
    if len(entities) != len(keys):
        return responses.error("Sync update references an unavailable entity.")
    if any(
        (entities[update["key"]].sync_ids.get("document") or {}).get("id")
        != update["sync_id"]
        for update in updates
    ):
        return responses.error("Sync update does not match its document entity.")

    acknowledgements = []
    for update in updates:
        with documents.document_write_lock(update["sync_id"]):
            entity = fresh_document(entities[update["key"]], authenticated_user())
            acknowledgements.append(_sync_document(update, entity))

    return responses.json_response({"updates": acknowledgements})


def _sync_document(update, entity):
    durable_fingerprint = _document_fingerprint(entity)
    has_document_payload = any(
        update.get(name) is not None for name in ("update", "ydoc", "html")
    )
    if has_document_payload:
        acknowledgement = cache.apply_document_update(
            update["sync_id"],
            seed=lambda: _document_seed(entity),
            generation=update.get("generation"),
            revision=update.get("revision"),
            update=update.get("update"),
            ydoc=update.get("ydoc"),
            author=current_user.details,
            reconcile=True,
            durable_fingerprint=durable_fingerprint,
        )
    else:
        acknowledgement = {
            "generation": update.get("generation"),
            "revision": int(update.get("revision") or 0),
            "fingerprint": durable_fingerprint,
            "checkpoint_accepted": False,
            "cursor_accepted": False,
        }

    checkpoint_persisted = acknowledgement["checkpoint_accepted"] and "html" in update
    entity_touched = False
    if checkpoint_persisted:
        save_checkpoint(
            entity,
            html=update.get("html"),
            ydoc=update.get("ydoc"),
            advance_parent=update.get("touch_parent", False),
            publish=False,
        )
        entity_touched = update.get("touch_parent", False)
        cache.update_document_asset(
            update["sync_id"],
            seed=_document_seed(entity),
        )
        mentions.deliver_mentions(
            authenticated_user(),
            entity,
            update.get("html") or "",
            update.get("mentions") or [],
        )
    elif update.get("touch_parent") and not has_document_payload:
        Entities.advance_document_parent(entity)
        entity_touched = True
    return {
        "sync_id": update["sync_id"],
        **acknowledgement,
        "checkpoint_persisted": checkpoint_persisted,
        "entity_touched": entity_touched,
    }
