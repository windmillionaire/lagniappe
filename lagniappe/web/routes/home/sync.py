"""Apply revisioned collaborative-document updates."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue

from flask import g, request
from flask_login import current_user
from redis.exceptions import LockError

from lagniappe.core import exceptions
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
from lagniappe.web.auth import _is_local_identifier, authenticated_user, logged_in

from . import internal


def _document_seed(entity):
    return document_seed(entity)


def _document_fingerprint(entity) -> str | None:
    return entity.properties.document.fingerprint


def _sync_context() -> dict[str, object]:
    """Share validated sync document roots with the fresh auth lookup."""
    payload = request.get_json(silent=True) or {}
    if validate_sync_payload(payload):
        # Authentication still precedes reporting a malformed sync payload.
        return {}
    g.sync_payload = payload
    keys = tuple(
        dict.fromkeys(
            update["key"]
            for update in payload["updates"]
            if _is_local_identifier(update["key"])
        )
    )
    if not keys:
        return {}
    return {"context_entity_keys": keys}


def _is_delta_only_update(update: dict[str, object]) -> bool:
    return (
        not update.get("save")
        and not update.get("touch_parent")
        and update.get("ydoc") is None
        and update.get("html") is None
    )


@internal.route("/sync", methods=["POST"])
@logged_in(context=_sync_context)
def sync() -> ResponseReturnValue:
    """Append Yjs deltas and persist only current-generation checkpoints."""
    payload = g.get("sync_payload")
    if payload is None:
        payload = request.get_json(silent=True) or {}
        error = validate_sync_payload(payload)
        if error:
            return responses.error(error)

    updates = payload["updates"]
    keys = list(dict.fromkeys(update["key"] for update in updates))
    prefetched = g.get("request_context_entities")
    fetched_entities = (
        [prefetched[key] for key in keys if key in prefetched]
        if prefetched is not None
        else list(
            Entities.fetch(
                *(key for key in keys if _is_local_identifier(key)),
                request=Fetch.direct(),
            )
        )
    )
    entities = {
        entity.urlsafe_key: entity
        for entity in fetched_entities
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
    actor = authenticated_user()
    for update in updates:
        try:
            with documents.document_write_lock(update["sync_id"]) as uncontended:
                if uncontended and _is_delta_only_update(update):
                    entity = entities[update["key"]]
                    acknowledgements.append(
                        _sync_document(
                            update,
                            entity,
                            actor=actor,
                            reconcile=False,
                            seed_loader=lambda current=entity: _document_seed(
                                fresh_document(current, actor)
                            ),
                        )
                    )
                else:
                    entity = fresh_document(entities[update["key"]], actor)
                    entities[update["key"]] = entity
                    acknowledgements.append(
                        _sync_document(update, entity, actor=actor)
                    )
        except LockError:
            return responses.error("Document is busy saving; retry in a moment.")
        except exceptions.ValidationError as error:
            return responses.error(str(error))

    return responses.json_response({"updates": acknowledgements})


def _persist_checkpoint(
    entity,
    *,
    actor,
    expected_document_fingerprint: str | None,
    html: str,
    ydoc: str,
    advance_parent: bool,
    attempts: int = 3,
):
    """Persist a checkpoint, retrying if only unrelated sibling assets changed."""
    current = entity
    for attempt in range(attempts):
        try:
            save_checkpoint(
                current,
                html=html,
                ydoc=ydoc,
                advance_parent=advance_parent,
                publish=False,
            )
            return current
        except exceptions.MutationConflict:
            if attempt == attempts - 1:
                return None
            reloaded = fresh_document(current, actor)
            if _document_fingerprint(reloaded) != expected_document_fingerprint:
                return None
            current = reloaded
    return None


def _sync_document(
    update, entity, *, actor=None, reconcile: bool = True, seed_loader=None
):
    durable_fingerprint = _document_fingerprint(entity)
    has_document_payload = any(
        update.get(name) is not None for name in ("update", "ydoc", "html")
    )
    if has_document_payload:
        acknowledgement = cache.apply_document_update(
            update["sync_id"],
            seed=seed_loader or (lambda: _document_seed(entity)),
            generation=update.get("generation"),
            revision=update.get("revision"),
            update=update.get("update"),
            ydoc=update.get("ydoc"),
            author=current_user.details,
            reconcile=reconcile,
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
        resolved_actor = actor if actor is not None else authenticated_user()
        saved_entity = _persist_checkpoint(
            entity,
            actor=resolved_actor,
            expected_document_fingerprint=durable_fingerprint,
            html=update.get("html"),
            ydoc=update.get("ydoc"),
            advance_parent=update.get("touch_parent", False),
        )
        if saved_entity is None:
            checkpoint_persisted = False
            acknowledgement["checkpoint_accepted"] = False
        else:
            entity = saved_entity
            entity_touched = update.get("touch_parent", False)
            cache.update_document_asset(
                update["sync_id"],
                seed=_document_seed(entity),
            )
            mentions.deliver_mentions(
                resolved_actor,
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
