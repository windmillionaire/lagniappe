"""Review-time preparation and verification for inline document images in proposals."""

from __future__ import annotations

from collections.abc import Mapping
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lagniappe.core.entities import types as models
    from lagniappe.core.entities.entity import Entity
    from lagniappe.core.tools.ai.reporting.contracts.actions import ReportProposal

from lagniappe.core import exceptions
from lagniappe.core.definitions import Action
from lagniappe.core.entities import Entities
from lagniappe.core.tools.files.html import extract_markdown_images

from ..page_document import (
    DOC_IMAGE_PREFIX,
    DOC_IMAGE_TOKEN_PATTERN,
    owned_document_images,
)
from .contracts.actions import DOCUMENT_ACTION_TYPES as DOCUMENT_ACTION_TYPES
from .page_images import (
    _resolve_entity,
    is_report_input_file,
    verify_page_image_files,
)
from .proposals.references import _data_action_reference, _first_data_reference

_DOCUMENT_IMAGE_FILE_TARGET_PATTERN = re.compile(
    r"^(?:hash:[0-9a-z]{12}|[A-Za-z0-9_-]{1,512})$"
)
EXTERNAL_IMAGE_URL_ERROR = (
    "External or direct image URLs are not allowed in document_markdown. "
    "Stage the image via uploads or uploads/from-url with file_usage='document_image' "
    "(or reference an existing viewable image File) using "
    "![alt](doc-image:hash:<12-character-hash>), or preserve an existing page-owned "
    "![alt](doc-image:image_...) token."
)


def extract_document_markdown_image_refs(
    markdown_text: object,
) -> list[dict[str, str]]:
    """Classify Markdown images into page-owned tokens, File references, or invalid URLs."""
    refs: list[dict[str, str]] = []
    for image in extract_markdown_images(markdown_text):
        src = image["src"]
        alt = image["alt"]
        title = image["title"]
        if not src.startswith(DOC_IMAGE_PREFIX):
            refs.append(
                {
                    "kind": "invalid",
                    "src": src,
                    "target": src,
                    "alt": alt,
                    "title": title,
                }
            )
            continue
        owned_match = DOC_IMAGE_TOKEN_PATTERN.fullmatch(src)
        if owned_match:
            refs.append(
                {
                    "kind": "owned",
                    "src": src,
                    "target": owned_match.group(1),
                    "alt": alt,
                    "title": title,
                }
            )
            continue
        target = src[len(DOC_IMAGE_PREFIX) :].strip()
        if (
            not target
            or target.startswith(("image_", "$", "action:"))
            or not _DOCUMENT_IMAGE_FILE_TARGET_PATTERN.fullmatch(target)
        ):
            refs.append(
                {
                    "kind": "invalid",
                    "src": src,
                    "target": target,
                    "alt": alt,
                    "title": title,
                }
            )
            continue
        refs.append(
            {
                "kind": "file",
                "src": src,
                "target": target,
                "alt": alt,
                "title": title,
            }
        )
    return refs


def document_markdown_file_refs(proposal: Mapping[str, object]) -> set[str]:
    """Return all File references embedded in non-skipped document_markdown actions."""
    actions = proposal.get("actions")
    if not isinstance(actions, list):
        return set()
    file_refs: set[str] = set()
    for action in actions:
        if (
            not isinstance(action, Mapping)
            or action.get("skip") is True
            or action.get("type") not in DOCUMENT_ACTION_TYPES
        ):
            continue
        data = action.get("data")
        if not isinstance(data, Mapping):
            continue
        source = data.get("document_markdown")
        if not isinstance(source, str) or not source.strip():
            continue
        for entry in extract_document_markdown_image_refs(source):
            if entry["kind"] == "file":
                file_refs.add(entry["target"])
    return file_refs


def _target_existing_document_owner_ref(
    action_type: str, data: Mapping[str, object]
) -> tuple[str | None, str]:
    if action_type in {"create_page", "create_project"}:
        return None, "project" if action_type == "create_project" else "page"
    field = "project" if action_type in {"append_project_document", "replace_project_document"} else "page"
    if _data_action_reference(data, field):
        return None, field
    raw = _first_data_reference(data, field)
    if isinstance(raw, str):
        cleaned = raw.strip()
        if cleaned and not cleaned.startswith(("$", "action:")):
            return cleaned, field
    return None, field


def prepare_document_image_actions(
    proposal: ReportProposal,
    user: models.User | None,
    *,
    report: models.AIReport | None = None,
    loaded_by_id: Mapping[str, Entity] | None = None,
    staged_image_media_types: Mapping[str, str] | None = None,
) -> ReportProposal:
    """Validate inline document image references, permissions, and raster bytes."""
    actions = proposal.get("actions") or []
    action_images: list[tuple[str, Mapping[str, object], list[dict[str, str]]]] = []
    for action in actions:
        if not isinstance(action, dict) or action.get("skip") is True:
            continue
        action_type = action.get("type")
        if action_type not in DOCUMENT_ACTION_TYPES:
            continue
        data = action.get("data")
        if not isinstance(data, dict):
            continue
        source = data.get("document_markdown")
        if not isinstance(source, str) or not source.strip():
            continue
        refs = extract_document_markdown_image_refs(source)
        if refs:
            action_images.append((action_type, data, refs))
    if not action_images:
        return proposal

    unique_sources: dict[str, models.File] = {}
    resolved_owners: dict[tuple[str, str], models.Page | models.Project] = {}

    def _require_editable_owner(owner_ref: str, owner_kind: str) -> models.Page | models.Project:
        cache_key = (owner_kind, owner_ref)
        if cache_key in resolved_owners:
            return resolved_owners[cache_key]
        owner = _resolve_entity(owner_ref, loaded_by_id=loaded_by_id, report=report)
        expected_cls = Entities.PROJECT if owner_kind == "project" else Entities.PAGE
        label = "Project" if owner_kind == "project" else "Page"
        if not isinstance(owner, expected_cls) or (
            user is not None and not owner.allowed(Action.EDIT, user=user)
        ):
            raise exceptions.ValidationError(
                f"Editing document images requires an editable {label}."
            )
        resolved_owners[cache_key] = owner
        return owner

    for action_type, data, refs in action_images:
        existing_owner_ref, owner_kind = _target_existing_document_owner_ref(action_type, data)
        for entry in refs:
            kind = entry["kind"]
            if kind == "invalid":
                if not entry["src"].startswith(DOC_IMAGE_PREFIX):
                    raise exceptions.ValidationError(EXTERNAL_IMAGE_URL_ERROR)
                raise exceptions.ValidationError(
                    f"Invalid document image token {entry['src']!r} in document_markdown. "
                    "Use an existing document-owned doc-image:image_... token or "
                    "doc-image:hash:<12-character-hash> for a staged or viewable image File."
                )

            if kind == "owned":
                if existing_owner_ref is None:
                    new_label = "New projects" if action.get("type") == "create_project" else "New pages"
                    raise exceptions.ValidationError(
                        f"{new_label} cannot reference existing owned image token "
                        f"{entry['src']}; use doc-image:hash:<12-character-hash> for a "
                        "staged or viewable image File."
                    )
                owner = _require_editable_owner(existing_owner_ref, owner_kind)
                if entry["target"] not in owned_document_images(owner):
                    owner_label = "project" if owner_kind is Entities.PROJECT else "page"
                    raise exceptions.ValidationError(
                        f"Unknown {owner_label}-owned image token {entry['src']} in document_markdown."
                    )
                continue

            # kind == "file": inserting a new File-backed inline document image.
            if user is None or getattr(user, "is_public", False):
                raise exceptions.ValidationError(
                    "Inserting inline document images requires a signed-in non-public user."
                )
            if existing_owner_ref is not None:
                _require_editable_owner(existing_owner_ref, owner_kind)
            if (
                staged_image_media_types
                and entry["target"] in staged_image_media_types
            ):
                continue
            source = _resolve_entity(
                entry["target"], loaded_by_id=loaded_by_id, report=report
            )
            if not isinstance(source, Entities.FILE) or (
                not is_report_input_file(source, report)
                and not source.allowed(Action.VIEW, user=user)
            ):
                raise exceptions.ValidationError(
                    "Document images must reference an uploaded or viewable workspace image File."
                )
            source_id = getattr(source, "urlsafe_key", None) or str(id(source))
            unique_sources.setdefault(source_id, source)

    if unique_sources:
        verify_page_image_files(unique_sources, label_kind="Document image")

    return proposal
