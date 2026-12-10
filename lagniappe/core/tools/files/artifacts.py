"""Validation, targeted search/replace editing, and reading for interactive HTML artifacts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import hashlib
from typing import TypedDict

from lagniappe.core.exceptions import ValidationError

from .constants import ARTIFACT_MIMETYPE, MAX_ARTIFACT_BYTES, MAX_ARTIFACT_NAME_LENGTH

MAX_ARTIFACT_EDITS = 50
_ALLOWED_EDIT_KEYS = frozenset({"old_text", "new_text", "replace_all"})


class ArtifactEdit(TypedDict):
    old_text: str
    new_text: str
    replace_all: bool


def artifact_name(name: object) -> str:
    """Validate and trim an interactive artifact display title."""
    title = name.strip() if isinstance(name, str) else ""
    if not title or len(title) > MAX_ARTIFACT_NAME_LENGTH:
        raise ValidationError(
            f"Artifact name must contain 1 to {MAX_ARTIFACT_NAME_LENGTH} characters."
        )
    return title


def artifact_html_bytes(html: object) -> bytes:
    """Validate self-contained artifact HTML and encode it as bounded UTF-8 bytes."""
    if not isinstance(html, str) or not html.strip() or "\x00" in html:
        raise ValidationError(
            "Artifact HTML must be a non-empty document without NUL characters."
        )
    try:
        content = html.encode("utf-8")
    except UnicodeEncodeError:
        raise ValidationError("Artifact HTML must be valid UTF-8.") from None
    if len(content) > MAX_ARTIFACT_BYTES:
        raise ValidationError(
            f"Artifact HTML must be at most {MAX_ARTIFACT_BYTES // 1024} KiB in UTF-8."
        )
    return content


def artifact_content(name: object, html: object) -> tuple[str, bytes]:
    """Validate the artifact's title and encode its original HTML as UTF-8."""
    return artifact_name(name), artifact_html_bytes(html)


def validate_artifact_edits(edits: object) -> list[ArtifactEdit]:
    """Validate targeted search/replace edits for an existing HTML artifact."""
    if not isinstance(edits, list) or not edits:
        raise ValidationError("Artifact edits must be a non-empty list.")
    if len(edits) > MAX_ARTIFACT_EDITS:
        raise ValidationError(
            f"Artifact edits support at most {MAX_ARTIFACT_EDITS} search/replace entries per update."
        )
    normalized: list[ArtifactEdit] = []
    for index, raw in enumerate(edits, start=1):
        if not isinstance(raw, Mapping):
            raise ValidationError(f"Artifact edit {index} must be an object.")
        extra = set(raw) - _ALLOWED_EDIT_KEYS
        if extra:
            raise ValidationError(
                f"Artifact edit {index} contains unsupported keys: {', '.join(sorted(extra))}."
            )
        old_text = raw.get("old_text")
        new_text = raw.get("new_text")
        replace_all = raw.get("replace_all", False)
        if not isinstance(old_text, str) or not old_text or "\x00" in old_text:
            raise ValidationError(
                f"Artifact edit {index} requires a non-empty old_text string without NUL characters."
            )
        if not isinstance(new_text, str) or "\x00" in new_text:
            raise ValidationError(
                f"Artifact edit {index} requires a new_text string without NUL characters."
            )
        if not isinstance(replace_all, bool):
            raise ValidationError(
                f"Artifact edit {index} replace_all must be a boolean."
            )
        normalized.append(
            {
                "old_text": old_text,
                "new_text": new_text,
                "replace_all": replace_all,
            }
        )
    return normalized


def apply_artifact_edits(
    current_html: str, edits: Sequence[Mapping[str, object]] | object
) -> tuple[str, bytes]:
    """Apply validated search/replace edits sequentially and validate the resulting HTML."""
    normalized = validate_artifact_edits(edits)
    updated = current_html
    for index, edit in enumerate(normalized, start=1):
        old_text = edit["old_text"]
        new_text = edit["new_text"]
        replace_all = edit["replace_all"]
        count = updated.count(old_text)
        if count == 0:
            raise ValidationError(
                f"Artifact edit {index} old_text was not found in the current artifact HTML."
            )
        if count > 1 and not replace_all:
            raise ValidationError(
                f"Artifact edit {index} old_text matched {count} times; "
                "include more surrounding context or set replace_all=true."
            )
        updated = (
            updated.replace(old_text, new_text)
            if replace_all
            else updated.replace(old_text, new_text, 1)
        )
    return updated, artifact_html_bytes(updated)


def read_artifact_html(file: object) -> str:
    """Read and decode the current UTF-8 HTML of an existing interactive artifact File."""
    if not getattr(file, "is_artifact", False) and getattr(file, "mimetype", None) != ARTIFACT_MIMETYPE:
        raise ValidationError("Target File is not an interactive HTML artifact.")
    asset = getattr(file, "file", None)
    if asset is None:
        raise ValidationError("The target artifact has no stored HTML content.")
    if asset.size is not None and not 0 < asset.size <= MAX_ARTIFACT_BYTES:
        raise ValidationError(
            f"The target artifact exceeds the {MAX_ARTIFACT_BYTES // 1024} KiB HTML limit."
        )
    raw = asset.get()
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        raise ValidationError("The target artifact HTML could not be loaded from storage.")
    if len(raw) > MAX_ARTIFACT_BYTES:
        raise ValidationError(
            f"The target artifact exceeds the {MAX_ARTIFACT_BYTES // 1024} KiB HTML limit."
        )
    try:
        return bytes(raw).decode("utf-8")
    except UnicodeDecodeError:
        raise ValidationError("The target artifact HTML is not valid UTF-8.") from None


def artifact_etag(file: object, asset: object | None = None) -> str:
    """Build a deterministic content/revision tag for artifact cache busting and ETags."""
    stored = asset if asset is not None else getattr(file, "file", None)
    asset_fp = getattr(stored, "fingerprint", None) if stored is not None else None
    if isinstance(asset_fp, str) and asset_fp:
        return asset_fp
    parts = [
        str(getattr(stored, "path", "") or ""),
        str(getattr(stored, "generation", "") or ""),
        str(getattr(file, "fingerprint", "") or ""),
    ]
    return hashlib.md5(":".join(parts).encode("utf-8")).hexdigest()
