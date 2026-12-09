"""Shared review-time preparation and verification for Page Image report actions."""

from __future__ import annotations

from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lagniappe.core.entities import types as models
    from lagniappe.core.entities.entity import Entity
    from lagniappe.core.tools.ai.reporting.contracts.actions import ReportAction, ReportProposal

from lagniappe.core import exceptions
from lagniappe.core.definitions import (
    Action,
    Fetch,
    FetchReason,
    FileConsumer,
    FileConsumerLimitError,
    enforce_file_consumer,
    known_file_size,
)
from lagniappe.core.entities import Entities
from lagniappe.core.tools.files.utility import verify_raster_image

PAGE_IMAGE_ACTION_TYPES = frozenset({"set_page_image", "remove_page_image"})
_PAGE_IMAGE_VERIFY_WORKERS = 6
PAGE_IMAGE_REPLACE_PAUSE_REASON = (
    "Paused for browser review because this plan replaces an existing page image."
)
PAGE_IMAGE_REMOVE_PAUSE_REASON = (
    "Paused for browser review because this plan removes a page image."
)


def read_and_verify_page_image_file(
    file: models.File,
    *,
    label_kind: str = "Page Image",
) -> tuple[bytes, str]:
    """Enforce the 10 MiB raster image cap and verify JPEG/PNG/GIF/WebP bytes via Pillow."""
    label = getattr(file, "filename", None) or getattr(file, "name", None)
    asset = (
        file.get_asset("file")
        if hasattr(file, "get_asset")
        else getattr(file, "file", None)
    )
    if asset is None:
        raise exceptions.ValidationError("The selected File has no stored image data.")
    size = known_file_size(file)
    if size is None:
        size = known_file_size(asset)
    try:
        enforce_file_consumer(file, FileConsumer.PAGE_IMAGE, filename=label, size=size)
    except FileConsumerLimitError as error:
        raise exceptions.ValidationError(str(error)) from error
    raw = asset.get() if hasattr(asset, "get") else None
    if not isinstance(raw, (bytes, bytearray, memoryview)) or not raw:
        raise exceptions.ValidationError("The selected File has no readable image data.")
    data = bytes(raw)
    try:
        enforce_file_consumer(data, FileConsumer.PAGE_IMAGE, filename=label)
    except FileConsumerLimitError as error:
        raise exceptions.ValidationError(str(error)) from error
    media_type = verify_raster_image(data)
    if not media_type:
        raise exceptions.ValidationError(
            f"{label_kind} must be a valid JPEG, PNG, GIF, or WebP image."
        )
    return data, media_type


def is_report_input_file(file: Entity, report: models.AIReport | None) -> bool:
    """Return True when ``file`` belongs to ``report.input_files``."""
    if report is None:
        return False
    input_files = getattr(report, "input_files", None) or ()
    file_key = getattr(file, "key", None)
    file_urlsafe = getattr(file, "urlsafe_key", None)
    file_hash = getattr(file, "hash", None)
    for item in input_files:
        if item is file:
            return True
        if file_key is not None and getattr(item, "key", None) == file_key:
            return True
        if file_urlsafe and getattr(item, "urlsafe_key", None) == file_urlsafe:
            return True
        if file_hash and getattr(item, "hash", None) == file_hash:
            return True
    return False


def _resolve_entity(
    reference: str,
    *,
    loaded_by_id: Mapping[str, Entity] | None,
    report: models.AIReport | None,
) -> Entity | None:
    if loaded_by_id and reference in loaded_by_id:
        return loaded_by_id[reference]
    if report is not None:
        for item in getattr(report, "input_files", None) or ():
            if reference in {
                getattr(item, "urlsafe_key", None),
                getattr(item, "hash", None),
                f"hash:{getattr(item, 'hash', '')}",
            }:
                return item
    return Entities.fetch_one(
        reference,
        request=Fetch.nested(
            because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
        ),
    )


def prepare_page_image_actions(
    proposal: ReportProposal,
    user: models.User | None,
    *,
    report: models.AIReport | None = None,
    loaded_by_id: Mapping[str, Entity] | None = None,
) -> ReportProposal:
    """Validate live permissions/raster bytes and stamp server-owned _page_image metadata."""
    actions = proposal.get("actions") or []
    has_page_image = False
    for action in actions:
        if isinstance(action, dict):
            # Never trust client-supplied review annotations.
            action.pop("_page_image", None)
            if (
                action.get("type") in PAGE_IMAGE_ACTION_TYPES
                and action.get("skip") is not True
            ):
                has_page_image = True
    if not has_page_image:
        return proposal
    if user is None or getattr(user, "is_public", False):
        raise exceptions.ValidationError(
            "Page Image actions require a signed-in non-public user."
        )

    pending_verifications: list[tuple[ReportAction, bool, str, models.File]] = []
    unique_sources: dict[str, models.File] = {}

    for action in actions:
        if not isinstance(action, dict) or action.get("skip") is True:
            continue
        action_type = action.get("type")
        if action_type not in PAGE_IMAGE_ACTION_TYPES:
            continue
        data = action.get("data")
        if not isinstance(data, dict):
            raise exceptions.ValidationError("Page Image action data must be an object.")

        if action_type == "set_page_image":
            page_ref = data.get("page")
            if isinstance(page_ref, str) and page_ref.strip():
                page = _resolve_entity(
                    page_ref.strip(), loaded_by_id=loaded_by_id, report=report
                )
                if not isinstance(page, Entities.PAGE) or not page.allowed(
                    Action.EDIT, user=user
                ):
                    raise exceptions.ValidationError(
                        "Setting a Page Image requires an editable Page."
                    )
                replaces_existing = bool(page.get_asset("image"))
            else:
                replaces_existing = False

            file_ref = data.get("file")
            if not isinstance(file_ref, str) or not file_ref.strip():
                raise exceptions.ValidationError(
                    "Setting a Page Image requires an uploaded or viewable File."
                )
            source = _resolve_entity(
                file_ref.strip(), loaded_by_id=loaded_by_id, report=report
            )
            if not isinstance(source, Entities.FILE) or (
                not is_report_input_file(source, report)
                and not source.allowed(Action.VIEW, user=user)
            ):
                raise exceptions.ValidationError(
                    "Setting a Page Image requires an uploaded or viewable workspace File."
                )
            source_id = getattr(source, "urlsafe_key", None) or str(id(source))
            unique_sources.setdefault(source_id, source)
            pending_verifications.append((action, replaces_existing, source_id, source))
        elif action_type == "remove_page_image":
            page_ref = data.get("page")
            if not isinstance(page_ref, str) or not page_ref.strip():
                raise exceptions.ValidationError(
                    "Removing a Page Image requires an exact editable Page."
                )
            page = _resolve_entity(
                page_ref.strip(), loaded_by_id=loaded_by_id, report=report
            )
            if not isinstance(page, Entities.PAGE) or not page.allowed(
                Action.EDIT, user=user
            ):
                raise exceptions.ValidationError(
                    "Removing a Page Image requires an editable Page."
                )
            action["_page_image"] = {
                "had_image": bool(page.get_asset("image")),
            }

    if pending_verifications:
        verified_media_types: dict[str, str] = {}
        if len(unique_sources) == 1:
            source_id, source = next(iter(unique_sources.items()))
            _, media_type = read_and_verify_page_image_file(source)
            verified_media_types[source_id] = media_type
        else:
            workers = min(_PAGE_IMAGE_VERIFY_WORKERS, len(unique_sources))
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = [
                    (source_id, executor.submit(read_and_verify_page_image_file, source))
                    for source_id, source in unique_sources.items()
                ]
                for source_id, future in futures:
                    _, media_type = future.result()
                    verified_media_types[source_id] = media_type
        for action, replaces_existing, source_id, _source in pending_verifications:
            action["_page_image"] = {
                "replaces_existing": replaces_existing,
                "content_type": verified_media_types[source_id],
            }

    return proposal


def live_page_image_replacement_reason(
    proposal: Mapping[str, object] | None,
) -> str | None:
    """Recheck live Page.image state at execution request time before auto-running."""
    if not isinstance(proposal, Mapping):
        return None
    actions = proposal.get("actions")
    if not isinstance(actions, list):
        return None
    page_ids: list[str] = []
    for action in actions:
        if not isinstance(action, Mapping) or action.get("skip") is True:
            continue
        if action.get("type") != "set_page_image":
            continue
        data = action.get("data")
        if not isinstance(data, Mapping):
            continue
        page_ref = data.get("page")
        if (
            isinstance(page_ref, str)
            and page_ref.strip()
            and not page_ref.strip().startswith(("$", "action:"))
        ):
            page_ids.append(page_ref.strip())
    if not page_ids:
        return None
    unique_ids = list(dict.fromkeys(page_ids))
    pages = Entities.fetch(*unique_ids, request=Fetch.direct())
    for entity in pages:
        if isinstance(entity, Entities.PAGE) and entity.get_asset("image"):
            return PAGE_IMAGE_REPLACE_PAUSE_REASON
    return None
