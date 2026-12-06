"""External API uploads."""

from collections.abc import Callable, Iterable

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from google.cloud.datastore import Key
    from ....entities.ai_report import AIReport
    from ....entities.user import User
    from ....entities.file import File
    from ..external_operations import PlanWriter


from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import re
import time
from urllib.parse import unquote, urlsplit
import uuid
from copy import deepcopy

from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

from lagniappe.core import exceptions
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import (
    agent_api as agent_api_store,
    assets as storage_assets,
    get as database_get,
)
from lagniappe.core.tools.files.downloads import IMAGE_FETCH_HEADERS
from lagniappe.core.tools.http import (
    OutboundStatus,
    PAGE_IMAGE_POLICY,
    fetch_user_content,
)

from . import definitions
from ..external_operations import (
    ExternalPlanError,
    claimed_plan_save,
    raise_plan_operation_error,
    release_plan_operation_claim,
)
from ..reporting.uploads import (
    CHECKPOINT_NOT_COMMITTED,
    finalize_report_upload_manifest,
    prepare_report_upload_manifest,
)
from .definitions import MAX_PLAN_FILES
from .plans import load_plan, require_draft, require_plan_access


_UPLOAD_BATCH_PATTERN = re.compile(definitions.UPLOAD_BATCH_ID_PATTERN)
_CLAIM_RENEW_INTERVAL_SECONDS = 30.0
_UPLOAD_SESSION_WORKERS = 6


def _saved_report_key(report: AIReport) -> Key:
    key = report.key
    if key is None:
        raise exceptions.ValidationError("The upload manifest identity is invalid.")
    return key


def prepare_upload_manifest(records: Iterable[object] | None, *, upload_batch_id: str) -> list[dict[str, object]]:
    """Normalize an external upload batch with one server-issued identity."""
    return prepare_report_upload_manifest(
        records,
        input_name=definitions.UPLOAD_INPUT_NAME,
        upload_batch_id=upload_batch_id,
        max_files=MAX_PLAN_FILES,
    )


def bind_upload_file_identities(report: AIReport, manifest: object, *, upload_batch_id: str) -> list[dict[str, object]]:
    """Bind each external upload record to one deterministic future File key."""
    if not isinstance(manifest, list) or len(manifest) > MAX_PLAN_FILES:
        raise exceptions.ValidationError("The upload manifest is invalid.")
    result = deepcopy(manifest)
    for index, record in enumerate(result):
        if (
            not isinstance(record, dict)
            or record.get("upload_batch_id") != upload_batch_id
        ):
            raise exceptions.ValidationError("The upload manifest is invalid.")
        try:
            key = agent_api_store.upload_file_key(
                _saved_report_key(report),
                upload_batch_id,
                index,
            )
            identity = database_get.urlsafe_key(key)
        except (TypeError, ValueError) as error:
            raise exceptions.ValidationError(
                "The upload manifest identity is invalid."
            ) from error
        if not isinstance(identity, str) or not identity:
            raise exceptions.ValidationError("The upload manifest identity is invalid.")
        stored_index = record.get("file_index")
        stored_identity = record.get("file_key")
        if stored_index is not None and stored_index != index:
            raise exceptions.ValidationError("The upload manifest identity is invalid.")
        if stored_identity is not None and stored_identity != identity:
            raise exceptions.ValidationError("The upload manifest identity is invalid.")
        record["file_index"] = index
        record["file_key"] = identity
    return result


def finalize_uploads(
    report: AIReport,
    user: User,
    *,
    asset_nonce: str | None = None,
    ensure_active: Callable[[], None] | None = None,
    save: PlanWriter | None = None,
) -> list[File]:
    """Finalize external uploads and make draft files visible to their submitter."""

    pending = report.upload_manifest or []
    if not isinstance(pending, list):
        raise exceptions.ValidationError("The upload manifest identity is invalid.")
    manifest = list(pending)
    batch_ids = {
        record.get("upload_batch_id") for record in manifest if isinstance(record, dict)
    }
    if len(batch_ids) != 1:
        raise exceptions.ValidationError("The upload manifest identity is invalid.")
    upload_batch_id = next(iter(batch_ids))
    if not isinstance(upload_batch_id, str):
        raise exceptions.ValidationError("The upload manifest identity is invalid.")
    report.upload_manifest = bind_upload_file_identities(
        report,
        manifest,
        upload_batch_id=upload_batch_id,
    )

    def create_file(*, upload, data):
        record = getattr(upload, "record", None)
        if not isinstance(record, dict):
            raise exceptions.ValidationError("The upload manifest identity is invalid.")
        batch_id = record.get("upload_batch_id")
        file_index = record.get("file_index")
        if not isinstance(batch_id, str) or not isinstance(file_index, int):
            raise exceptions.ValidationError("The upload manifest identity is invalid.")
        file_key = database_get.datastore_key(record.get("file_key"))
        expected_key = agent_api_store.upload_file_key(
            _saved_report_key(report),
            batch_id,
            file_index,
        )
        if file_key != expected_key:
            raise exceptions.ValidationError("The upload manifest identity is invalid.")
        if asset_nonce is not None:
            upload.lagniappe_asset_nonce = asset_nonce
        file = Entities.FILE.create(
            upload=upload,
            data=data,
            key=expected_key,
            report_user=user,
        )
        file._agent_upload_asset_nonce = asset_nonce
        return file

    def cleanup_failed_file(
        *,
        file,
        upload,
        error,
        checkpoint_disposition,
    ):
        if asset_nonce is None or checkpoint_disposition != CHECKPOINT_NOT_COMMITTED:
            return
        destination = getattr(upload, "lagniappe_saved_destination", None) or {}
        if not destination and file is not None:
            destination = (getattr(file, "assets", None) or {}).get("file") or {}
        path = destination.get("path")
        generation = destination.get("generation")
        if not path or generation is None:
            return
        try:
            storage_assets.delete_file_generation(
                path,
                destination.get("visibility", "private"),
                generation,
            )
        except Exception as cleanup_error:
            exceptions.capture(
                cleanup_error,
                context={
                    "agent_api": {
                        "phase": "discard_uncommitted_upload",
                        "report_key": getattr(report, "urlsafe_key", None),
                    }
                },
            )

    return finalize_report_upload_manifest(
        report,
        user,
        file_factory=create_file,
        failed_file_cleanup=cleanup_failed_file,
        ensure_active=ensure_active,
        save=save,
    )


def current_upload_batch_id(report: AIReport) -> str | None:
    """Return the persisted batch identity, rejecting inconsistent state."""
    manifest = (
        stored
        if isinstance(stored := getattr(report, "agent_manifest", None), dict)
        else {}
    )
    batch_id = manifest.get("upload_batch_id")
    pending = getattr(report, "upload_manifest", None)
    if batch_id is None and not pending:
        return None
    if (
        not isinstance(batch_id, str)
        or not _UPLOAD_BATCH_PATTERN.fullmatch(batch_id)
        or (
            pending
            and (
                not isinstance(pending, list)
                or any(
                    not isinstance(record, dict)
                    or record.get("upload_batch_id") != batch_id
                    for record in pending
                )
            )
        )
    ):
        raise ExternalPlanError(
            "invalid_upload_state",
            "The current upload batch state is invalid.",
        )
    return batch_id


def _upload_sizes(report, requested):
    existing_sizes = [int(file.size or 0) for file in report.input_files]
    requested_sizes = [int(item["size"]) for item in requested]
    if len(existing_sizes) + len(requested_sizes) > definitions.MAX_PLAN_FILES:
        raise ExternalPlanError(
            "too_many_files",
            f"A plan can contain at most {definitions.MAX_PLAN_FILES} files.",
        )
    if sum(existing_sizes) + sum(requested_sizes) > definitions.MAX_TOTAL_FILE_BYTES:
        raise ExternalPlanError(
            "files_too_large",
            "The plan's files exceed the total upload limit.",
        )


def create_upload_sessions(report: AIReport, user: User, data: dict[str, object], *, request_id: str | None) -> dict[str, object]:
    require_plan_access(report, user)
    plan_id = report.urlsafe_key
    require_uploads_available(report)
    envelope = definitions.upload_request_schema()
    file_schema = definitions.upload_file_schema()
    unsupported_fields = sorted(set(data) - set(envelope["properties"]))
    if unsupported_fields:
        raise ExternalPlanError(
            "unsupported_field",
            "Upload-session request contains unsupported fields.",
            details={
                "path": "$",
                "fields": unsupported_fields,
                "allowed_fields": list(envelope["properties"]),
            },
        )
    requested = data.get("files")
    if not isinstance(requested, list) or not requested:
        raise ExternalPlanError("invalid_files", "files must be a non-empty list.")

    normalized = []
    for index, item in enumerate(requested):
        if not isinstance(item, dict):
            raise ExternalPlanError("invalid_files", "Each file must be an object.")
        unsupported_fields = sorted(set(item) - set(file_schema["properties"]))
        if unsupported_fields:
            details = {
                "path": f"$.files[{index}]",
                "fields": unsupported_fields,
                "allowed_fields": sorted(file_schema["properties"]),
            }
            if "size_bytes" in unsupported_fields:
                details["use_field"] = "size"
            raise ExternalPlanError(
                "unsupported_field",
                "Upload file entry contains unsupported fields.",
                details=details,
            )
        filename = item.get("filename")
        if not isinstance(filename, str) or not filename.strip():
            raise ExternalPlanError(
                "invalid_file",
                'Each file\'s "filename" must be a non-empty string.',
                details={
                    "path": f"$.files[{index}].filename",
                    "expected": "non-empty string",
                },
            )
        filename = filename.strip()
        content_type = item.get("content_type", file_schema["properties"]["content_type"]["default"])
        if not isinstance(content_type, str) or not content_type.strip():
            raise ExternalPlanError(
                "invalid_content_type",
                'Each file\'s "content_type" must be a non-empty string.',
                details={
                    "path": f"$.files[{index}].content_type",
                    "expected": "non-empty string",
                },
            )
        content_type = content_type.strip()
        size_details = {
            "path": f"$.files[{index}].size",
            "expected": "positive integer byte size",
        }
        size = item.get("size")
        if isinstance(size, bool) or not isinstance(size, int):
            raise ExternalPlanError(
                "invalid_file_size",
                'Each file\'s "size" must be a positive integer byte size.',
                details=size_details,
            )
        if size <= 0:
            raise ExternalPlanError(
                "invalid_file_size",
                'Each file\'s "size" must be a positive integer byte size.',
                details=size_details,
            )
        if size > definitions.MAX_FILE_BYTES:
            raise ExternalPlanError(
                "file_too_large",
                f"{filename} exceeds the per-file upload limit.",
            )
        normalized.append(
            {
                "filename": filename,
                "content_type": content_type,
                "size": size,
            }
        )
    _upload_sizes(report, normalized)

    upload_batch_id = uuid.uuid4().hex
    claim_token = uuid.uuid4().hex
    claim_outcome = agent_api_store.claim_plan_operation(
        _saved_report_key(report),
        phase="create",
        operation_id=upload_batch_id,
        claim_token=claim_token,
    )
    if claim_outcome != agent_api_store.PLAN_OPERATION_CLAIMED:
        raise_plan_operation_error(claim_outcome)

    try:
        # The pre-claim entity may predate a completed upload operation. Always
        # resume from the authoritative state protected by this claim.
        report = load_plan(plan_id, user)
        require_uploads_available(report)
        _upload_sizes(report, normalized)
        save = claimed_plan_save(
            report,
            user=user, request_id=request_id,
            phase="create",
            operation_id=upload_batch_id,
            claim_token=claim_token,
        )
        if not agent_api_store.renew_plan_operation(
            _saved_report_key(report),
            phase="create",
            operation_id=upload_batch_id,
            claim_token=claim_token,
        ):
            raise ExternalPlanError(
                "plan_operation_lost",
                "This request no longer owns the Plan's upload batch.",
            )

        def _create_session(item):
            return storage_assets.create_direct_upload_session(
                item["filename"],
                content_type=item["content_type"],
                size=item["size"],
                input_name=definitions.UPLOAD_INPUT_NAME,
                origin=None,
            )

        if len(normalized) == 1:
            created_sessions = [_create_session(normalized[0])]
        else:
            workers = min(_UPLOAD_SESSION_WORKERS, len(normalized))
            with ThreadPoolExecutor(max_workers=workers) as executor:
                session_futures = [
                    executor.submit(_create_session, item) for item in normalized
                ]
                created_sessions = [future.result() for future in session_futures]

        sessions = []
        records = []
        for index, (item, session) in enumerate(
            zip(normalized, created_sessions, strict=True)
        ):
            records.append(
                {
                    "token": session["token"],
                    "input_name": definitions.UPLOAD_INPUT_NAME,
                    **item,
                }
            )
            sessions.append(
                {
                    "index": index,
                    "filename": item["filename"],
                    "session_url": session["session_url"],
                    "chunk_size": session["chunk_size"],
                }
            )
        prepared = prepare_upload_manifest(
            records,
            upload_batch_id=upload_batch_id,
        )
        report.upload_manifest = bind_upload_file_identities(
            report,
            prepared,
            upload_batch_id=upload_batch_id,
        )
        agent_manifest = (
            dict(stored)
            if isinstance(stored := getattr(report, "agent_manifest", None), dict)
            else {}
        )
        agent_manifest["upload_batch_id"] = upload_batch_id
        report.agent_manifest = agent_manifest
        save(report)
        return {
            "plan_id": report.urlsafe_key,
            "upload_batch_id": upload_batch_id,
            "uploads": sessions,
        }
    finally:
        release_plan_operation_claim(
            report,
            phase="create",
            operation_id=upload_batch_id,
            claim_token=claim_token,
        )


def finalize_upload_batch(report: AIReport, user: User, data: dict[str, object], *, request_id: str | None) -> AIReport:
    require_plan_access(report, user)
    plan_id = report.urlsafe_key
    require_draft(report)
    envelope = definitions.finalize_request_schema()
    unsupported_fields = sorted(set(data) - set(envelope["properties"]))
    if unsupported_fields:
        raise ExternalPlanError(
            "unsupported_field",
            "Upload finalization request contains unsupported fields.",
            details={
                "path": "$",
                "fields": unsupported_fields,
                "allowed_fields": list(envelope["properties"]),
            },
        )
    upload_batch_id = data.get("upload_batch_id")
    if not isinstance(upload_batch_id, str) or not _UPLOAD_BATCH_PATTERN.fullmatch(
        upload_batch_id
    ):
        raise ExternalPlanError(
            "invalid_upload_batch_id",
            "upload_batch_id must be the opaque identity returned at creation.",
            details={
                "path": "$.upload_batch_id",
                "expected": "server-issued upload batch identity",
            },
        )
    current_batch_id = current_upload_batch_id(report)
    if current_batch_id != upload_batch_id:
        raise ExternalPlanError(
            "upload_batch_mismatch",
            "This upload batch is no longer current for the Plan.",
        )
    if not report.upload_manifest:
        return report

    claim_token = uuid.uuid4().hex
    claim_outcome = agent_api_store.claim_plan_operation(
        _saved_report_key(report),
        phase="finalize",
        operation_id=upload_batch_id,
        claim_token=claim_token,
    )
    if claim_outcome == agent_api_store.PLAN_OPERATION_COMPLETE:
        current = load_plan(plan_id, user)
        return current
    if claim_outcome != agent_api_store.PLAN_OPERATION_CLAIMED:
        raise_plan_operation_error(claim_outcome)

    try:
        # A prior worker may have checkpointed one or more records between this
        # request's first fetch and claim acquisition. Never finalize its stale
        # in-memory manifest.
        report = load_plan(plan_id, user)
        require_draft(report)
        if current_upload_batch_id(report) != upload_batch_id:
            raise ExternalPlanError(
                "upload_batch_mismatch",
                "This upload batch is no longer current for the Plan.",
            )
        if not report.upload_manifest:
            return report

        last_renewed: float | None = None

        def ensure_active():
            nonlocal last_renewed
            now = time.monotonic()
            if (
                last_renewed is not None
                and (now - last_renewed) < _CLAIM_RENEW_INTERVAL_SECONDS
            ):
                return
            if not agent_api_store.renew_plan_operation(
                _saved_report_key(report),
                phase="finalize",
                operation_id=upload_batch_id,
                claim_token=claim_token,
            ):
                raise ExternalPlanError(
                    "plan_operation_lost",
                    "This request no longer owns the Plan's upload batch.",
                )
            last_renewed = now

        save = claimed_plan_save(
            report,
            user=user, request_id=request_id,
            phase="finalize",
            operation_id=upload_batch_id,
            claim_token=claim_token,
        )
        finalize_uploads(
            report,
            user,
            asset_nonce=claim_token,
            ensure_active=ensure_active,
            save=save,
        )
        report = load_plan(plan_id, user)
    finally:
        release_plan_operation_claim(
            report,
            phase="finalize",
            operation_id=upload_batch_id,
            claim_token=claim_token,
        )
    return report


def require_uploads_available(report: AIReport) -> None:
    require_draft(report)
    if report.upload_manifest:
        raise ExternalPlanError(
            "uploads_pending", "Finalize the current upload batch before starting another."
        )


_URL_IMAGE_EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/webp": "webp",
}


def _url_image_filename(
    supplied: str | None,
    source_url: str,
    media_type: str,
) -> tuple[str, str]:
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


def _cleanup_uncommitted_file_asset(file: File | None, report: AIReport) -> None:
    if file is None:
        return
    asset = file.get_asset("file") if hasattr(file, "get_asset") else None
    path = getattr(asset, "path", None) if asset is not None else None
    generation = getattr(asset, "generation", None) if asset is not None else None
    if asset is None or not isinstance(path, str) or not path or generation is None:
        return
    visibility = getattr(asset.visibility, "value", asset.visibility) or "private"
    try:
        storage_assets.delete_file_generation(path, str(visibility), generation)
    except Exception as cleanup_error:
        exceptions.capture(
            cleanup_error,
            context={
                "agent_api": {
                    "phase": "discard_uncommitted_url_upload",
                    "report_key": getattr(report, "urlsafe_key", None),
                }
            },
        )


def stage_image_from_url(
    report: AIReport,
    user: User,
    data: dict[str, object],
    *,
    request_id: str | None,
) -> tuple[AIReport, File]:
    """Fetch and verify a public HTTPS raster image and stage it as a draft Plan File."""
    require_plan_access(report, user)
    plan_id = report.urlsafe_key
    require_uploads_available(report)
    envelope = definitions.upload_from_url_request_schema()
    unsupported_fields = sorted(set(data) - set(envelope["properties"]))
    if unsupported_fields:
        raise ExternalPlanError(
            "unsupported_field",
            "URL upload request contains unsupported fields.",
            details={
                "path": "$",
                "fields": unsupported_fields,
                "allowed_fields": list(envelope["properties"]),
            },
        )
    raw_url = data.get("url")
    if (
        not isinstance(raw_url, str)
        or not raw_url.strip()
        or len(raw_url.strip()) > 2048
    ):
        raise ExternalPlanError(
            "invalid_url",
            'Supply a non-empty HTTPS "url" (at most 2048 characters).',
            details={"path": "$.url", "expected": "public HTTPS image URL"},
        )
    url = raw_url.strip()
    if not url.lower().startswith("https://"):
        raise ExternalPlanError(
            "invalid_url",
            "Only public HTTPS image URLs are supported.",
            details={"path": "$.url", "expected": "https:// URL"},
        )
    supplied_filename = data.get("filename")
    if supplied_filename is not None and (
        not isinstance(supplied_filename, str)
        or not supplied_filename.strip()
        or len(supplied_filename.strip()) > 255
    ):
        raise ExternalPlanError(
            "invalid_file",
            '"filename" must be a non-empty string of at most 255 characters.',
            details={"path": "$.filename", "expected": "non-empty string"},
        )

    # Check count and remaining byte headroom before making any outbound fetch.
    _upload_sizes(report, [{"size": 1}])

    fetched = fetch_user_content(
        url,
        PAGE_IMAGE_POLICY,
        headers=IMAGE_FETCH_HEADERS,
    )
    if fetched.status is OutboundStatus.TOO_LARGE:
        raise ExternalPlanError(
            "file_too_large",
            "The image exceeds the 10 MB page image limit.",
        )
    if fetched.status is OutboundStatus.WRONG_TYPE:
        raise ExternalPlanError(
            "invalid_content_type",
            "URL must return a valid JPEG, PNG, GIF, or WebP image.",
        )
    if fetched.status is OutboundStatus.REJECTED:
        raise ExternalPlanError(
            "invalid_url",
            "URL was rejected. Supply a public HTTPS image URL.",
        )
    if fetched.status is OutboundStatus.TIMEOUT:
        raise ExternalPlanError(
            "fetch_failed",
            "Timed out while downloading the image URL.",
        )
    if not fetched.ok or not fetched.body or fetched.media_type not in PAGE_IMAGE_POLICY.accepted_media_types:
        raise ExternalPlanError(
            "fetch_failed",
            "Could not download a valid image from the supplied URL.",
        )

    image_bytes = fetched.body
    media_type = fetched.media_type
    _upload_sizes(report, [{"size": len(image_bytes)}])
    filename, display_name = _url_image_filename(
        supplied_filename if isinstance(supplied_filename, str) else None,
        fetched.final_url or url,
        media_type,
    )

    operation_id = uuid.uuid4().hex
    claim_token = uuid.uuid4().hex
    claim_outcome = agent_api_store.claim_plan_operation(
        _saved_report_key(report),
        phase="create",
        operation_id=operation_id,
        claim_token=claim_token,
    )
    if claim_outcome != agent_api_store.PLAN_OPERATION_CLAIMED:
        raise_plan_operation_error(claim_outcome)

    created_file: File | None = None
    try:
        report = load_plan(plan_id, user)
        require_uploads_available(report)
        _upload_sizes(report, [{"size": len(image_bytes)}])
        save = claimed_plan_save(
            report,
            user=user,
            request_id=request_id,
            phase="create",
            operation_id=operation_id,
            claim_token=claim_token,
        )
        file_key = agent_api_store.upload_file_key(
            _saved_report_key(report),
            operation_id,
            0,
        )
        upload = FileStorage(
            stream=BytesIO(image_bytes),
            filename=filename,
            content_type=media_type,
        )
        created_file = Entities.FILE.create(
            upload=upload,
            data={
                "name": display_name,
                "filename": filename,
                "mimetype": media_type,
            },
            key=file_key,
            report_user=user,
        )
        if created_file.file is None:
            raise exceptions.ValidationError("The image could not be saved to storage.")
        report.input_files = [*report.input_files, created_file]
        try:
            save(created_file, report)
        except BaseException as error:
            if getattr(error, "checkpoint_disposition", None) == CHECKPOINT_NOT_COMMITTED:
                _cleanup_uncommitted_file_asset(created_file, report)
            raise
        refreshed = load_plan(plan_id, user)
    finally:
        release_plan_operation_claim(
            report,
            phase="create",
            operation_id=operation_id,
            claim_token=claim_token,
        )
    return refreshed, created_file
