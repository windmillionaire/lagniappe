"""Submission-time validation and live public-review checks for update_artifact actions."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from lagniappe.core import exceptions
from lagniappe.core.definitions import Action, Fetch, FetchReason
from lagniappe.core.entities import Entities
from lagniappe.core.tools.files.artifacts import (
    apply_artifact_edits,
    artifact_etag,
    artifact_html_bytes,
    artifact_name,
    read_artifact_html,
)

if TYPE_CHECKING:
    from lagniappe.core.entities import types as models
    from lagniappe.core.entities.entity import Entity
    from lagniappe.core.tools.ai.reporting.contracts.actions import ReportProposal


def _resolve_file(
    reference: str,
    *,
    loaded_by_id: Mapping[str, Entity] | None = None,
) -> Entity | None:
    if loaded_by_id and reference in loaded_by_id:
        return loaded_by_id[reference]
    return Entities.fetch_one(
        reference,
        request=Fetch.nested(
            because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
        ),
    )


def prepare_artifact_update_actions(
    proposal: ReportProposal,
    user: models.User | None,
    *,
    loaded_by_id: Mapping[str, Entity] | None = None,
) -> ReportProposal:
    """Validate update_artifact targets, dry-run targeted edits, and stamp review metadata."""
    actions = proposal.get("actions") if isinstance(proposal, dict) else None
    if not isinstance(actions, list):
        return proposal

    targets_seen: set[str] = set()
    for action in actions:
        if not isinstance(action, dict) or action.get("skip") is True:
            continue
        if action.get("type") != "update_artifact":
            continue
        data = action.get("data")
        if not isinstance(data, dict):
            raise exceptions.ValidationError("update_artifact action data must be an object.")

        file_ref = data.get("file")
        if not isinstance(file_ref, str) or not file_ref.strip():
            raise exceptions.ValidationError(
                "Updating an artifact requires an exact existing File reference."
            )
        file_ref = file_ref.strip()
        target = _resolve_file(file_ref, loaded_by_id=loaded_by_id)
        if not isinstance(target, Entities.FILE) or not target.is_artifact:
            raise exceptions.ValidationError(
                "Updating an artifact requires an existing interactive HTML artifact File."
            )
        if not target.allowed(Action.EDIT, user=user):
            raise exceptions.ValidationError(
                "You do not have permission to update this HTML artifact."
            )

        target_id = getattr(target, "urlsafe_key", None) or getattr(target, "hash", None) or file_ref
        if target_id in targets_seen:
            raise exceptions.ValidationError(
                "This Plan contains duplicate update_artifact actions for the same File. "
                "Combine edits into one update_artifact action per File."
            )
        targets_seen.add(target_id)

        if data.get("name") is not None:
            artifact_name(data.get("name"))

        has_html = data.get("artifact_html") is not None
        has_edits = data.get("edits") is not None
        if has_html == has_edits:
            raise exceptions.ValidationError(
                "update_artifact requires exactly one of data.artifact_html or data.edits."
            )

        if has_html:
            artifact_html_bytes(data.get("artifact_html"))
            mode = "replace"
            edit_count = 0
        else:
            current_html = read_artifact_html(target)
            edits = data.get("edits")
            apply_artifact_edits(current_html, edits)
            mode = "edits"
            edit_count = len(edits) if isinstance(edits, list) else 0

        action["_artifact_update"] = {
            "is_public": bool(target.is_public),
            "mode": mode,
            "edit_count": edit_count,
            "previous_fingerprint": artifact_etag(target),
        }

    return proposal


def live_public_artifact_update_reason(
    proposal: Mapping[str, object] | None,
) -> str | None:
    """Recheck live File.is_public state at execution request time before auto-running."""
    if not isinstance(proposal, Mapping):
        return None
    actions = proposal.get("actions")
    if not isinstance(actions, list):
        return None

    file_ids: list[str] = []
    for action in actions:
        if not isinstance(action, Mapping) or action.get("skip") is True:
            continue
        if action.get("type") != "update_artifact":
            continue
        data = action.get("data")
        if not isinstance(data, Mapping):
            continue
        file_ref = data.get("file")
        if isinstance(file_ref, str) and file_ref.strip():
            file_ids.append(file_ref.strip())

    if not file_ids:
        return None

    loaded = Entities.fetch(
        *dict.fromkeys(file_ids),
        request=Fetch.direct(),
    )
    for entity in loaded:
        if isinstance(entity, Entities.FILE) and bool(entity.is_public):
            return (
                "Paused for browser review because this plan updates a published "
                "public HTML artifact."
            )
    return None
