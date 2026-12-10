"""Bounded in-memory URL image staging for on-site AI report planning."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from io import BytesIO
from typing import TYPE_CHECKING, TypedDict
from urllib.parse import unquote, urlsplit
import uuid

from PIL import Image, ImageOps
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

if TYPE_CHECKING:
    from google.cloud.datastore import Key
    from lagniappe.core.entities import types as models
    from lagniappe.core.tools.ai.planner import FileUsage
    from lagniappe.core.tools.ai.reporting.contracts.actions import ReportProposal
    from lagniappe.core.tools.cache.rate_limit import RateLimit

from lagniappe.core import exceptions
from lagniappe.core.definitions import AI, Fetch
from lagniappe.core.definitions.identifiers import random_hash
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import (
    agent_api as agent_api_store,
    assets as storage_assets,
)
from lagniappe.core.tools.files.downloads import IMAGE_FETCH_HEADERS
from lagniappe.core.tools.http import (
    OutboundStatus,
    PAGE_IMAGE_POLICY,
    fetch_user_content,
)

from ..page_document import DOC_IMAGE_PREFIX
from ..references import hash_reference, render_ai_markdown
from .contracts.actions import DOCUMENT_ACTION_TYPES
from .uploads import MAX_REPORT_FILES

STAGE_IMAGE_FROM_URL_TOOL_NAME = "stage_image_from_url"
MAX_ONSITE_URL_IMAGE_ATTEMPTS = 5
MAX_ONSITE_URL_IMAGES = 3
MAX_TOTAL_PLAN_IMAGE_BYTES = 50 * 1024 * 1024
URL_IMAGE_USER_RATE_LIMIT = (100, 60 * 60)
URL_IMAGE_HOST_BURST_RATE_LIMIT = (10, 60)
URL_IMAGE_PREVIEW_MAX_EDGE = 1024
URL_IMAGE_PREVIEW_DIRECT_MAX_BYTES = 512 * 1024

_URL_IMAGE_EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/webp": "webp",
}


class StagedPreviewPart(TypedDict):
    """Inline bounded preview image returned to the on-site model for visual review."""

    bytes: bytes
    mime_type: str
    report_file_ref: str


@dataclass(frozen=True)
class StagedUrlImage:
    """Verified full-resolution raster image staged in memory during one planning run."""

    ref: str
    hash_token: str
    image_bytes: bytes
    media_type: str
    filename: str
    display_name: str
    width: int
    height: int
    source_url: str
    final_url: str


def url_image_target_host(url: object) -> str | None:
    """Return the normalized ASCII target host for a candidate HTTPS image URL."""
    if not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned or len(cleaned) > 2048:
        return None
    try:
        parsed = urlsplit(cleaned)
        raw_host = parsed.hostname
    except ValueError:
        return None
    if parsed.scheme.casefold() != "https" or not raw_host:
        return None
    try:
        host = raw_host.rstrip(".").encode("idna").decode("ascii").casefold()
    except UnicodeError:
        return None
    return host or None


def url_image_filename(
    supplied: str | None,
    source_url: str,
    media_type: str,
) -> tuple[str, str]:
    """Derive a safe filename and human display name for a fetched URL image."""
    extension = _URL_IMAGE_EXTENSIONS.get(media_type, "jpg")
    candidate = supplied.strip() if isinstance(supplied, str) and supplied.strip() else ""
    if not candidate:
        path_name = unquote(urlsplit(source_url).path).rsplit("/", 1)[-1].strip()
        candidate = path_name
    cleaned = secure_filename(candidate)[:160]
    stem = cleaned.rsplit(".", 1)[0] if "." in cleaned else cleaned
    stem = stem.strip("._-") or "page-image"
    filename = f"{stem}.{extension}"
    display_name = stem.replace("_", " ").strip() or "Page image"
    return filename, display_name


def _inspect_and_build_preview(
    image_bytes: bytes,
    media_type: str,
    ref: str,
) -> tuple[int, int, StagedPreviewPart | None]:
    """Read pixel dimensions and build a bounded inline preview for Gemini visual verification."""
    try:
        with Image.open(BytesIO(image_bytes)) as opened:
            transposed = ImageOps.exif_transpose(opened)
            width, height = transposed.size
            if (
                media_type in {"image/jpeg", "image/png", "image/webp"}
                and len(image_bytes) <= URL_IMAGE_PREVIEW_DIRECT_MAX_BYTES
                and max(width, height) <= URL_IMAGE_PREVIEW_MAX_EDGE
            ):
                return width, height, {
                    "bytes": image_bytes,
                    "mime_type": media_type,
                    "report_file_ref": ref,
                }
            preview = transposed.copy()
            preview.thumbnail(
                (URL_IMAGE_PREVIEW_MAX_EDGE, URL_IMAGE_PREVIEW_MAX_EDGE),
                Image.Resampling.LANCZOS,
            )
            has_alpha = preview.mode in {"RGBA", "LA"} or "transparency" in preview.info
            buffer = BytesIO()
            if has_alpha:
                if preview.mode != "RGBA":
                    preview = preview.convert("RGBA")
                preview.save(buffer, format="PNG", optimize=True)
                preview_mime = "image/png"
            else:
                if preview.mode != "RGB":
                    preview = preview.convert("RGB")
                preview.save(buffer, format="JPEG", quality=82, optimize=True)
                preview_mime = "image/jpeg"
            preview_bytes = buffer.getvalue()
            if not preview_bytes:
                return width, height, None
            return width, height, {
                "bytes": preview_bytes,
                "mime_type": preview_mime,
                "report_file_ref": ref,
            }
    except Exception:
        return 0, 0, None


def _cleanup_uncommitted_file_asset(
    file: models.File | None,
    report: models.AIReport | None,
) -> None:
    if file is None:
        return
    asset = file.get_asset("file") if hasattr(file, "get_asset") else None
    if asset is None:
        return
    path = getattr(asset, "path", None)
    generation = getattr(asset, "generation", None)
    visibility = getattr(asset.visibility, "value", asset.visibility) or "private"
    if (
        not isinstance(path, str)
        or not path
        or not isinstance(generation, (str, int))
        or isinstance(generation, bool)
    ):
        return
    try:
        storage_assets.delete_file_generation(path, str(visibility), generation)
    except Exception as cleanup_error:
        exceptions.capture(
            cleanup_error,
            context={
                "onsite_url_image": {
                    "phase": "discard_uncommitted_url_upload",
                    "report_key": getattr(report, "urlsafe_key", None),
                }
            },
        )


def _default_rate_limit_check(
    scope: str, identifier: object, limit: int, window_seconds: int
) -> RateLimit:
    from lagniappe.core.tools.cache.rate_limit import check_limit

    return check_limit(scope, identifier, limit, window_seconds)


class StagedUrlImages:
    """Per-generation URL image staging session for the on-site AI planner."""

    def __init__(
        self,
        report: models.AIReport,
        user: models.User,
        *,
        max_attempts: int = MAX_ONSITE_URL_IMAGE_ATTEMPTS,
        max_images: int = MAX_ONSITE_URL_IMAGES,
        rate_limiter: Callable[[str, object, int, int], RateLimit] | None = None,
    ) -> None:
        self.report = report
        self.user = user
        self.max_attempts = max_attempts
        self.max_images = max_images
        self.active_job: tuple[Key, str] | None = None
        self._rate_limiter = rate_limiter or _default_rate_limit_check
        self._attempts = 0
        self._by_ref: dict[str, StagedUrlImage] = {}
        self._by_url: dict[str, StagedUrlImage] = {}

    @property
    def refs(self) -> tuple[str, ...]:
        return tuple(self._by_ref)

    @property
    def media_types(self) -> dict[str, str]:
        return {ref: item.media_type for ref, item in self._by_ref.items()}

    def resolved_reference_details(self) -> dict[str, dict[str, str]]:
        return {
            item.hash_token: {"kind": "file", "name": item.display_name}
            for item in self._by_ref.values()
        }

    def get(self, ref: str) -> StagedUrlImage | None:
        return self._by_ref.get(ref)

    def _existing_input_files(self) -> list[models.File]:
        return list(getattr(self.report, "input_files", None) or ())

    def _existing_hashes(self) -> set[str]:
        hashes = {item.hash_token for item in self._by_ref.values()}
        for file in self._existing_input_files():
            if file_hash := getattr(file, "hash", None):
                hashes.add(str(file_hash))
        return hashes

    def _allocate_temp_hash(self) -> str:
        from lagniappe.core.tools import cache

        taken = self._existing_hashes()
        for _ in range(32):
            candidate = random_hash()
            if candidate in taken:
                continue
            in_cache = False
            with suppress(Exception):
                in_cache = bool(cache.check_hash(candidate))
            if not in_cache:
                return candidate
        return random_hash()

    def _check_rate_limits(self, target_host: str) -> dict[str, object] | None:
        user_id = getattr(self.user, "urlsafe_key", None) or getattr(self.user, "hash", None) or id(self.user)
        checks = (
            (
                "onsite-ai-url-image",
                user_id,
                URL_IMAGE_USER_RATE_LIMIT,
                "Hourly URL image fetch limit reached. Fall back to an uploaded or existing workspace image.",
            ),
            (
                "agent-api-url-image-host",
                target_host,
                URL_IMAGE_HOST_BURST_RATE_LIMIT,
                "Too many image fetches from this host in a short period. Try another source or fall back to an uploaded image.",
            ),
        )
        for scope, identifier, (limit, window), message in checks:
            try:
                state = self._rate_limiter(scope, identifier, limit, window)
            except Exception as error:
                exceptions.capture(
                    error,
                    context={
                        "onsite_url_image": {
                            "phase": "rate_limit",
                            "scope": scope,
                            "report_key": getattr(self.report, "urlsafe_key", None),
                        }
                    },
                )
                return {
                    "error": "URL image fetching is temporarily unavailable. Fall back to an uploaded or existing workspace image.",
                    "reason": "service_unavailable",
                }
            if not state["allowed"]:
                return {"error": message, "reason": "rate_limited"}
        return None

    def stage(
        self, args: Mapping[str, object]
    ) -> tuple[dict[str, object], list[StagedPreviewPart]]:
        """Validate, fetch, verify, and stage one public HTTPS raster image in memory."""
        if not self.user.access(AI.CREATE) or getattr(self.user, "is_public", False):
            return {
                "error": "URL image staging requires a signed-in non-public user with AI Create access.",
                "reason": "access_denied",
            }, []

        raw_url = args.get("url")
        if (
            not isinstance(raw_url, str)
            or not raw_url.strip()
            or len(raw_url.strip()) > 2048
        ):
            return {
                "error": 'Supply a non-empty HTTPS "url" (at most 2048 characters).',
                "reason": "invalid_url",
            }, []
        url = raw_url.strip()
        if not url.lower().startswith("https://"):
            return {
                "error": "Only public HTTPS direct image URLs are supported.",
                "reason": "invalid_url",
            }, []
        target_host = url_image_target_host(url)
        if target_host is None:
            return {
                "error": "URL was rejected. Supply a valid public HTTPS image URL.",
                "reason": "invalid_url",
            }, []

        supplied_filename = args.get("filename")
        if supplied_filename is not None and (
            not isinstance(supplied_filename, str)
            or not supplied_filename.strip()
            or len(supplied_filename.strip()) > 255
        ):
            return {
                "error": '"filename" must be a non-empty string of at most 255 characters.',
                "reason": "invalid_file",
            }, []

        if existing := self._by_url.get(url):
            return {
                "report_file_ref": existing.ref,
                "filename": existing.filename,
                "display_name": existing.display_name,
                "content_type": existing.media_type,
                "size": len(existing.image_bytes),
                "width": existing.width,
                "height": existing.height,
                "already_staged": True,
                "preview_attached": False,
            }, []

        if self._attempts >= self.max_attempts:
            return {
                "error": (
                    f"Reached the per-plan URL image fetch limit ({self.max_attempts} attempts). "
                    "Use an already staged image or fall back to an uploaded or workspace image."
                ),
                "reason": "attempt_limit_reached",
            }, []

        existing_files = self._existing_input_files()
        if len(self._by_ref) >= self.max_images:
            return {
                "error": (
                    f"Reached the per-plan staged URL image limit ({self.max_images} images). "
                    "Use one of the already staged images."
                ),
                "reason": "staged_limit_reached",
            }, []
        if len(existing_files) + len(self._by_ref) >= MAX_REPORT_FILES:
            return {
                "error": f"This plan already has the maximum of {MAX_REPORT_FILES} files.",
                "reason": "too_many_files",
            }, []

        existing_bytes = sum(int(getattr(f, "size", 0) or 0) for f in existing_files)
        staged_bytes = sum(len(item.image_bytes) for item in self._by_ref.values())
        if existing_bytes + staged_bytes >= MAX_TOTAL_PLAN_IMAGE_BYTES:
            return {
                "error": "This plan has reached its total 50 MiB file size limit.",
                "reason": "files_too_large",
            }, []

        rate_error = self._check_rate_limits(target_host)
        if rate_error is not None:
            return rate_error, []

        self._attempts += 1
        fetched = fetch_user_content(
            url,
            PAGE_IMAGE_POLICY,
            headers=IMAGE_FETCH_HEADERS,
        )
        if fetched.status is OutboundStatus.TOO_LARGE:
            return {
                "error": "The image exceeds the 10 MiB page image limit.",
                "reason": "file_too_large",
            }, []
        if fetched.status is OutboundStatus.WRONG_TYPE:
            return {
                "error": (
                    "URL did not return a direct JPEG, PNG, GIF, or WebP image "
                    "(it may be an HTML web page or unsupported format). "
                    "Pass a direct image file URL instead."
                ),
                "reason": "invalid_content_type",
            }, []
        if fetched.status is OutboundStatus.REJECTED:
            return {
                "error": "URL was rejected. Supply a public HTTPS image URL.",
                "reason": "invalid_url",
            }, []
        if fetched.status is OutboundStatus.TIMEOUT:
            return {
                "error": "Timed out while downloading the image URL.",
                "reason": "fetch_failed",
            }, []
        if (
            not fetched.ok
            or not fetched.body
            or fetched.media_type not in PAGE_IMAGE_POLICY.accepted_media_types
        ):
            return {
                "error": "Could not download a valid image from the supplied URL.",
                "reason": "fetch_failed",
            }, []

        image_bytes = fetched.body
        media_type = fetched.media_type
        if existing_bytes + staged_bytes + len(image_bytes) > MAX_TOTAL_PLAN_IMAGE_BYTES:
            return {
                "error": "Staging this image would exceed the plan's 50 MiB total file limit.",
                "reason": "files_too_large",
            }, []

        final_url = fetched.final_url or url
        filename, display_name = url_image_filename(
            supplied_filename if isinstance(supplied_filename, str) else None,
            final_url,
            media_type,
        )
        hash_token = self._allocate_temp_hash()
        ref = f"hash:{hash_token}"
        width, height, preview_part = _inspect_and_build_preview(
            image_bytes, media_type, ref
        )
        staged = StagedUrlImage(
            ref=ref,
            hash_token=hash_token,
            image_bytes=image_bytes,
            media_type=media_type,
            filename=filename,
            display_name=display_name,
            width=width,
            height=height,
            source_url=url,
            final_url=final_url,
        )
        self._by_ref[ref] = staged
        self._by_url[url] = staged

        payload: dict[str, object] = {
            "report_file_ref": ref,
            "filename": filename,
            "display_name": display_name,
            "content_type": media_type,
            "size": len(image_bytes),
            "width": width,
            "height": height,
            "preview_attached": preview_part is not None,
        }
        return payload, ([preview_part] if preview_part is not None else [])

    def commit(
        self,
        used_refs: Iterable[str],
        *,
        active_job: tuple[Key, str] | None = None,
    ) -> dict[str, tuple[str, str]]:
        """Persist only the staged URL images referenced by the validated proposal."""
        from lagniappe.core.tools.ai import external_operations
        from lagniappe.core.tools.ai.observability import current_execution_control
        from lagniappe.core.tools.deferred_jobs.errors import DeferredJobDriftError

        ordered_refs = [
            ref for ref in dict.fromkeys(used_refs) if ref in self._by_ref
        ]
        if not ordered_refs:
            return {}

        control = current_execution_control()
        if control is not None:
            control.ensure_active(check_deadline=False)

        effective_job = active_job if active_job is not None else self.active_job
        report_key = getattr(self.report, "key", None)
        batch_id = uuid.uuid4().hex
        created_files: list[models.File] = []
        ref_map: dict[str, tuple[str, str]] = {}
        target_report = self.report
        if effective_job is not None and report_key is not None:
            fetched = Entities.fetch_one(
                self.report.urlsafe_key, request=Fetch.direct()
            )
            if not isinstance(fetched, Entities.REPORT):
                raise DeferredJobDriftError(
                    "Report generation was cancelled or replaced."
                )
            target_report = fetched
        previous_input_files: list[models.File] = list(
            getattr(target_report, "input_files", None) or ()
        )
        snapshot = (
            external_operations.report_snapshot(target_report)
            if effective_job is not None and report_key is not None
            else None
        )
        committed = False

        try:
            for index, ref in enumerate(ordered_refs):
                staged = self._by_ref[ref]
                file_key = (
                    agent_api_store.upload_file_key(report_key, batch_id, index)
                    if report_key is not None
                    and hasattr(report_key, "to_legacy_urlsafe")
                    else None
                )
                upload = FileStorage(
                    stream=BytesIO(staged.image_bytes),
                    filename=staged.filename,
                    content_type=staged.media_type,
                )
                created_file = Entities.FILE.create(
                    upload=upload,
                    data={
                        "name": staged.display_name,
                        "filename": staged.filename,
                        "mimetype": staged.media_type,
                    },
                    key=file_key,
                    report_user=self.user,
                )
                if created_file.file is None:
                    raise exceptions.ValidationError(
                        "The staged URL image could not be saved to storage."
                    )
                created_files.append(created_file)
                real_hash_ref = hash_reference(created_file)
                if not real_hash_ref:
                    raise exceptions.ValidationError(
                        "The staged URL image could not be indexed."
                    )
                ref_map[ref] = (created_file.urlsafe_key, real_hash_ref)

            target_report.input_files = [*previous_input_files, *created_files]
            if (
                effective_job is not None
                and report_key is not None
                and snapshot is not None
            ):
                outcome = external_operations.save_plan_if_idle(
                    target_report,
                    snapshot,
                    *created_files,
                    target_report,
                    active_job=effective_job,
                )
                if outcome != agent_api_store.PLAN_OPERATION_COMMITTED:
                    raise DeferredJobDriftError(
                        "Report generation was cancelled or replaced."
                    )
            else:
                if report_key is not None:
                    Entities.save(*created_files, target_report)
                else:
                    Entities.save(*created_files)
            committed = True
            if target_report is not self.report:
                self.report.input_files = list(target_report.input_files)
        except BaseException:
            if not committed:
                target_report.input_files = previous_input_files
                for created in created_files:
                    _cleanup_uncommitted_file_asset(created, target_report)
            raise

        return ref_map


def rewrite_staged_references(
    proposal: ReportProposal,
    file_usage: Sequence[FileUsage],
    ref_map: Mapping[str, tuple[str, str]],
) -> None:
    """Replace temporary staged URL image tokens with persisted File keys and hashes."""
    if not ref_map:
        return
    for action in proposal.get("actions") or []:
        if not isinstance(action, dict):
            continue
        action_type = action.get("type")
        data = action.get("data")
        if not isinstance(data, dict):
            continue
        if action_type == "set_page_image":
            file_ref = data.get("file")
            if isinstance(file_ref, str) and (cleaned := file_ref.strip()) in ref_map:
                data["file"] = ref_map[cleaned][0]
        elif action_type in DOCUMENT_ACTION_TYPES:
            markdown = data.get("document_markdown")
            if isinstance(markdown, str) and DOC_IMAGE_PREFIX in markdown:
                updated = markdown
                for temp_ref, (urlsafe_key, _hash_ref) in ref_map.items():
                    updated = updated.replace(
                        f"{DOC_IMAGE_PREFIX}{temp_ref}",
                        f"{DOC_IMAGE_PREFIX}{urlsafe_key}",
                    )
                if updated != markdown:
                    data["document_markdown"] = updated
                    data["document"] = render_ai_markdown(updated)

    for entry in file_usage:
        ref = entry.get("file")
        if isinstance(ref, str) and ref in ref_map:
            entry["file"] = ref_map[ref][1]
