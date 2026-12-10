from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue
    from lagniappe.core.entities import types as models
    from lagniappe.web.auth import EntityContext
    from typing import Unpack

from dataclasses import dataclass

import json

from flask import Response, abort, g, redirect, request, url_for

from lagniappe.core.definitions import AI, Action, Fetch, FetchReason, Resource
from lagniappe.core.entities import Entities
from lagniappe.core import exceptions
from lagniappe.core.exceptions import ValidationError
from lagniappe.core.tools.ai.reporting.completion import files as report_files
from lagniappe.core.tools.auth.references import SubmittedReferenceResolver
from lagniappe.core.tools.database import assets as database_assets
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import public_slugs
from lagniappe.core.tools.database import site as site_database
from lagniappe.core.tools.files.artifacts import artifact_etag
from lagniappe.core.tools.files.constants import MAX_ARTIFACT_BYTES
from lagniappe.core.tools.site import public_pages as public_page_service
from lagniappe.web.auth import (
    authenticated_user,
    abort_public_user_action,
    permission,
    require_ai_access,
)
from lagniappe.web import responses
from lagniappe.web import direct_uploads
from lagniappe.web.routes.assets.main import serve_file_asset

from . import files


@files.route("/<key>", methods=["GET"])
@permission(Resource.FILE, Action.VIEW)
def view(
    key: str, **kwargs: Unpack[EntityContext[models.File | models.Ingress]]
) -> ResponseReturnValue:
    file = kwargs["entity"]

    return responses.file_page(file)


@files.route("/<key>/info/replace", methods=["GET"])
@permission(Resource.FILE, Action.VIEW)
def info(key: str, **kwargs: Unpack[EntityContext[models.File]]) -> ResponseReturnValue:
    return responses.file_info(kwargs["entity"])


@files.route("/<key>/download", methods=["GET"])
@permission(Resource.FILE, Action.VIEW, no_store=True)
def download(
    key: str, **kwargs: Unpack[EntityContext[models.File | models.Ingress]]
) -> ResponseReturnValue:
    entity = kwargs["entity"]
    if not isinstance(entity, (Entities.FILE, Entities.INGRESS)):
        return responses.not_found("File not found")

    return responses.file_download(entity)


@files.route("/<key>/artifact-preview", methods=["GET"])
@permission(Resource.FILE, Action.VIEW, no_store=True)
def artifact_preview(
    key: str, **kwargs: Unpack[EntityContext[models.File]]
) -> ResponseReturnValue:
    file = kwargs["entity"]
    if not isinstance(file, Entities.FILE) or not file.is_artifact:
        return responses.not_found("Artifact not found")
    asset = file.file
    if asset is None or asset.size is None or not 0 < asset.size <= MAX_ARTIFACT_BYTES:
        return responses.not_found("Artifact not found")
    content = asset.get()
    if not content or len(content) > MAX_ARTIFACT_BYTES:
        return responses.not_found("Artifact not found")
    g.artifact_preview = True
    etag = artifact_etag(file, asset)
    response = Response(content, content_type="text/html; charset=utf-8")
    response.headers["ETag"] = f'"{etag}"'
    return response


def _owner_page_categories(file: models.File):
    owner_page = file.owner_page
    if not owner_page:
        return []
    if owner_page.properties.categories.keys and not owner_page.properties.categories.is_set:
        loaded = Entities.fetch_one(owner_page.key, request=Fetch.direct())
        if isinstance(loaded, Entities.PAGE):
            owner_page = loaded
    return list(owner_page.categories)


@dataclass
class _FileVisibilityResult:
    error: ResponseReturnValue | None = None
    old_slug: str | None = None
    new_slug: str | None = None
    staged_preview_blob: tuple[str, str] | None = None
    replaced_preview_blob: tuple[str, str] | None = None


def _delete_blob_quietly(blob_ref: tuple[str, str] | None) -> None:
    if not blob_ref:
        return
    path, visibility = blob_ref
    try:
        database_assets.delete_file(path, visibility)
    except Exception as error:
        exceptions.capture(
            error,
            context={"operation": "file-preview-blob-cleanup", "path": path},
        )


def _apply_file_visibility(
    file: models.File,
    form,
    *,
    prepared_preview=None,
) -> _FileVisibilityResult:
    if not file.is_publishable:
        return _FileVisibilityResult(
            error=responses.error("This file type cannot be made public.")
        )
    making_public = form.get("visibility") == "public"
    if making_public and bool(file.restricted_to):
        return _FileVisibilityResult(
            error=responses.error(
                "Files on restricted pages or tasks cannot be made public. Remove access restrictions first."
            )
        )
    old_slug = file.public_settings.get("slug")
    new_slug = old_slug
    staged_blob: tuple[str, str] | None = None
    replaced_blob: tuple[str, str] | None = None
    file.is_public = making_public
    if form.get("public-settings-present") == "true":
        directory_category = form.get("directory-category") or None
        valid_categories = {
            category.urlsafe_key for category in _owner_page_categories(file)
        }
        if directory_category and directory_category not in valid_categories:
            return _FileVisibilityResult(
                error=responses.error(
                    "Directory category must be attached to this file's page."
                ),
                old_slug=old_slug,
                new_slug=old_slug,
            )

        is_image = bool(file.properties.file.image)
        remove_uploaded = form.get("remove-preview-image") == "true"
        preview = None if is_image else (form.get("preview-image-asset") or None)
        existing_preview_def = file.assets.get(
            public_page_service.FILE_PREVIEW_ASSET_NAME
        )
        existing_preview_blob = (
            (
                str(existing_preview_def["path"]),
                str(existing_preview_def.get("visibility") or "private"),
            )
            if isinstance(existing_preview_def, dict) and existing_preview_def.get("path")
            else None
        )

        if prepared_preview is not None:
            if is_image:
                return _FileVisibilityResult(
                    error=responses.error(
                        "Image files use the image itself as their sharing preview."
                    ),
                    old_slug=old_slug,
                    new_slug=old_slug,
                )
            prepared_preview.seek(0)
            saved_asset = file.save_asset(
                prepared_preview,
                public_page_service.FILE_PREVIEW_ASSET_NAME,
                "image",
                visibility="private",
                isolated=True,
            )
            if saved_asset is None:
                return _FileVisibilityResult(
                    error=responses.error("Unable to save preview image."),
                    old_slug=old_slug,
                    new_slug=old_slug,
                )
            staged_blob = (saved_asset.path, saved_asset.visibility.value)
            if existing_preview_blob and existing_preview_blob[0] != saved_asset.path:
                replaced_blob = existing_preview_blob
            preview = public_page_service.FILE_PREVIEW_ASSET_REF
        elif remove_uploaded and existing_preview_blob:
            file.assets.pop(public_page_service.FILE_PREVIEW_ASSET_NAME, None)
            file.db["assets"] = json.dumps(file.assets)
            replaced_blob = existing_preview_blob
            if preview == public_page_service.FILE_PREVIEW_ASSET_REF:
                preview = None

        if not is_image and preview:
            valid_previews = {
                choice["name"]
                for choice in public_page_service.file_preview_images(file)
            }
            if preview not in valid_previews:
                _delete_blob_quietly(staged_blob)
                return _FileVisibilityResult(
                    error=responses.error(
                        "Preview image must belong to this file or its owning page."
                    ),
                    old_slug=old_slug,
                    new_slug=old_slug,
                )

        existing_published_at = file.public_settings.get("published_at")
        published_at = existing_published_at
        if making_public and not published_at:
            from datetime import UTC, datetime

            published_at = (
                datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            )
        raw_slug = form.get("public-slug") if "public-slug" in form else old_slug
        try:
            file.public_settings = {
                "allow_indexing": form.get("allow-indexing") == "true",
                "show_in_directory": form.get("show-in-directory") == "true",
                "title": form.get("public-title"),
                "description": form.get("public-description"),
                "preview_image_asset": preview,
                "directory_category": directory_category,
                "directory_order": form.get("directory-order"),
                "published_at": published_at,
                "slug": raw_slug,
            }
        except ValidationError as error:
            _delete_blob_quietly(staged_blob)
            return _FileVisibilityResult(
                error=responses.error(error),
                old_slug=old_slug,
                new_slug=old_slug,
            )
        new_slug = file.public_settings.get("slug")
    if file.is_public:
        _ = file.public_id
    return _FileVisibilityResult(
        old_slug=old_slug,
        new_slug=new_slug,
        staged_preview_blob=staged_blob,
        replaced_preview_blob=replaced_blob,
    )


def _public_pages_context_keys():
    return (site_database.key("public_pages"),)


@files.route("/<key>/visibility", methods=["GET", "PUT"])
@permission(Resource.FILE, Action.PUBLISH, context_keys=_public_pages_context_keys)
def visibility(
    key: str, **kwargs: Unpack[EntityContext[models.File]]
) -> ResponseReturnValue:
    file = kwargs["entity"]
    if not isinstance(file, Entities.FILE) or not file.is_publishable:
        abort(404)
    if request.method == "GET":
        return responses.file_visibility_settings(file)

    abort_public_user_action()
    raw_upload = request.files.get("preview-image-upload")
    prepared_preview = None
    if raw_upload is not None and getattr(raw_upload, "filename", ""):
        try:
            prepared_preview = public_page_service.prepare_file_preview_upload(raw_upload)
        except ValidationError as error:
            return responses.error(error)

    result = _apply_file_visibility(
        file, request.form, prepared_preview=prepared_preview
    )
    if result.error is not None:
        return result.error

    claimed_slug: str | None = None
    if result.new_slug and result.new_slug != result.old_slug and file.key is not None:
        try:
            public_slugs.claim_slug(
                result.new_slug,
                entity_key=file.key,
                entity_kind="file",
                public_id=str(file.db.get("public_id") or "") or None,
            )
            claimed_slug = result.new_slug
        except ValidationError as error:
            _delete_blob_quietly(result.staged_preview_blob)
            return responses.error(error)

    def _rollback_attempt(staged_blob: tuple[str, str] | None) -> None:
        _delete_blob_quietly(staged_blob)
        if claimed_slug and file.key is not None:
            public_slugs.release_slug(claimed_slug, entity_key=file.key)

    try:
        Entities.save(file)
    except exceptions.MutationConflict:
        _delete_blob_quietly(result.staged_preview_blob)
        fresh = Entities.fetch_one(
            file.key,
            request=Fetch.nested(
                because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
            ),
        )
        if not isinstance(fresh, Entities.FILE) or not fresh.is_publishable:
            if claimed_slug and file.key is not None:
                public_slugs.release_slug(claimed_slug, entity_key=file.key)
            abort(404)
        if not fresh.allowed(Action.PUBLISH):
            if claimed_slug and file.key is not None:
                public_slugs.release_slug(claimed_slug, entity_key=file.key)
            abort(403)
        file = fresh
        result = _apply_file_visibility(
            file, request.form, prepared_preview=prepared_preview
        )
        if result.error is not None:
            if claimed_slug and file.key is not None:
                public_slugs.release_slug(claimed_slug, entity_key=file.key)
            return result.error
        if (
            result.new_slug
            and result.new_slug != claimed_slug
            and result.new_slug != result.old_slug
            and file.key is not None
        ):
            try:
                public_slugs.claim_slug(
                    result.new_slug,
                    entity_key=file.key,
                    entity_kind="file",
                    public_id=str(file.db.get("public_id") or "") or None,
                )
                if claimed_slug:
                    public_slugs.release_slug(claimed_slug, entity_key=file.key)
                claimed_slug = result.new_slug
            except ValidationError as error:
                _rollback_attempt(result.staged_preview_blob)
                return responses.error(error)
        try:
            Entities.save(file)
        except exceptions.MutationConflict:
            _rollback_attempt(result.staged_preview_blob)
            return Response(
                "This file changed while saving visibility settings. Please try again.",
                status=409,
                mimetype="text/plain",
            )
        except Exception:
            _rollback_attempt(result.staged_preview_blob)
            raise
    except Exception:
        _rollback_attempt(result.staged_preview_blob)
        raise

    if result.old_slug and result.old_slug != result.new_slug and file.key is not None:
        public_slugs.release_slug(result.old_slug, entity_key=file.key)
    _delete_blob_quietly(result.replaced_preview_blob)

    return responses.file_visibility_settings(file)


def _fetch_public_file(public_id: str) -> models.File | None:
    rows = database_get.public_files(public_id)
    if not rows:
        return None
    candidates = Entities.fetch(
        *rows,
        request=Fetch.nested(
            because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
        ),
    )
    return next(
        (
            candidate
            for candidate in candidates
            if isinstance(candidate, Entities.FILE)
            and candidate.active
            and candidate.is_public
            and candidate.is_publishable
            and not candidate.restricted_to
        ),
        None,
    )


@files.route("/public/<public_id>", methods=["GET"])
def public(public_id: str) -> ResponseReturnValue:
    file = _fetch_public_file(public_id)
    if not file:
        abort(404)
    slug = file.public_settings.get("slug")
    if slug:
        return redirect(url_for("home.public_slug", slug=slug), code=302)
    return responses.public_file(file)


@files.route("/public/<public_id>/preview", methods=["GET", "HEAD"])
def public_preview(public_id: str) -> ResponseReturnValue:
    file = _fetch_public_file(public_id)
    if not file:
        abort(404)
    resolved = public_page_service.resolve_file_preview_image(file)
    if resolved is None:
        abort(404)
    g.NO_CACHE = True
    if request.method == "HEAD":
        response = Response("", mimetype=resolved.content_type)
        if resolved.asset.size is not None:
            response.headers["Content-Length"] = str(resolved.asset.size)
        return response
    content = resolved.asset.get()
    if content is None:
        abort(404)
    return Response(content, mimetype=resolved.content_type)


@files.route("/public/<public_id>/content", methods=["GET", "HEAD"])
def public_content(public_id: str) -> ResponseReturnValue:
    file = _fetch_public_file(public_id)
    if not file:
        abort(404)
    asset = file.file
    if asset is None:
        abort(404)
    g.NO_CACHE = True
    if file.is_artifact:
        if asset.size is None or not 0 < asset.size <= MAX_ARTIFACT_BYTES:
            abort(404)
        g.artifact_preview = True
        etag = artifact_etag(file, asset)
        if request.if_none_match.contains(etag):
            response = Response("", status=304)
            response.headers["ETag"] = f'"{etag}"'
            return response
        if request.method == "HEAD":
            response = Response("", content_type="text/html; charset=utf-8")
            response.headers["Content-Length"] = str(asset.size)
            response.headers["ETag"] = f'"{etag}"'
            return response
        content = asset.get()
        if not content or len(content) > MAX_ARTIFACT_BYTES:
            abort(404)
        response = Response(content, content_type="text/html; charset=utf-8")
        response.headers["ETag"] = f'"{etag}"'
        return response
    return serve_file_asset(asset, file.mimetype)


@files.route("/public/<public_id>/download", methods=["GET"])
def public_download(public_id: str) -> ResponseReturnValue:
    file = _fetch_public_file(public_id)
    if not file or file.is_artifact:
        abort(404)
    return responses.file_download(file)


@files.route("/<key>/delete", methods=["DELETE"])
@permission(Resource.FILE, Action.DELETE)
def delete(
    key: str, **kwargs: Unpack[EntityContext[models.File]]
) -> ResponseReturnValue:
    abort_public_user_action()

    file = kwargs["entity"]
    Entities.delete(file)
    return responses.ok()


@files.route("/<key>/update", methods=["PUT"])
@permission(Resource.FILE, Action.EDIT)
def update(
    key: str, **kwargs: Unpack[EntityContext[models.File]]
) -> ResponseReturnValue:
    abort_public_user_action()

    if (
        request.form.get("enable-summarize") is not None
        or request.form.get("summarize") is not None
    ):
        require_ai_access(AI.CREATE)

    file = kwargs["entity"]
    if request.form.get("pages-control") or request.form.getlist("page"):
        return responses.error("Select one File owner.")
    changed = False
    if request.form.get("owner-control"):
        try:
            owner = SubmittedReferenceResolver(authenticated_user(), request.form.get("owner-key")).one(
                request.form.get("owner-key"), expected=(Entities.PAGE, Entities.TASK),
                action=Action.EDIT, required=True,
            )
            if file.is_public and bool(owner.restricted_to):
                return responses.error(
                    "Make this file private before moving it to a restricted page or task."
                )
            changed = file.move_to(owner)
        except (exceptions.ValidationError, ValueError) as error:
            return responses.error(str(error))
    file.update(request.form)
    Entities.save(file)
    file.dispatch_pending_processing(actor=authenticated_user())
    if changed:
        return responses.json_response({"reload": True})
    return responses.file_info(file)


def _uploaded_page_files():
    uploads = [
        *request.files.getlist("file-upload"),
        *direct_uploads.direct_upload_files("file-upload"),
    ]
    return [upload for upload in uploads if getattr(upload, "filename", None)]


def _page_upload_data(upload, multiple_uploads=False, batch_summarize=False):
    data = request.form.to_dict()
    data["filename"] = upload.filename
    data["mimetype"] = upload.content_type

    if multiple_uploads:
        data.pop("display-name", None)
        data.pop("name", None)

    if batch_summarize:
        data.pop("enable-summarize", None)
        data.pop("summarize", None)
        data.pop("search-summary", None)

    return data


@dataclass
class _PageUploadBatch:
    input_files: list[models.File]


def _summarize_page_uploads(files: list[models.File]) -> list[models.File]:
    if len(files) <= 1 or request.form.get("summarize") is None:
        return []

    report = _PageUploadBatch(files)
    return report_files.summarize_report_input_files(
        report,
        search=request.form.get("search-summary") is not None,
        raise_quota=False,
    )


@files.route("/<key>/html", methods=["GET"])
@permission(Resource.FILE, Action.VIEW)
def get_html(
    key: str, **kwargs: Unpack[EntityContext[models.File]]
) -> ResponseReturnValue:
    file = kwargs["entity"]

    markup = file.properties.text.markup
    return responses.document_html(markup if isinstance(markup, str) else None)


@files.route("/<key>/upload", methods=["POST"])
@permission(Resource.PAGE, Action.EDIT)
def upload(
    key: str, **kwargs: Unpack[EntityContext[models.Page]]
) -> ResponseReturnValue:
    abort_public_user_action()

    summarize_requested = request.form.get("summarize") is not None
    if summarize_requested:
        require_ai_access(AI.CREATE)

    page = kwargs["entity"]

    uploads = _uploaded_page_files()
    existing_file = request.form.get("existing-file")

    if existing_file:
        return responses.error("Upload a new File or move it from File Info.")

    if not uploads:
        return responses.error("No file uploaded")

    multiple_uploads = len(uploads) > 1
    batch_summarize = multiple_uploads and summarize_requested
    uploaded_files = [
        Entities.FILE().create(
            page=page,
            upload=upload,
            data=_page_upload_data(
                upload,
                multiple_uploads=multiple_uploads,
                batch_summarize=batch_summarize,
            ),
        )
        for upload in uploads
    ]
    _summarize_page_uploads(uploaded_files)
    Entities.save(*uploaded_files, page)
    for uploaded_file in uploaded_files:
        uploaded_file.dispatch_pending_processing(actor=authenticated_user())

    return responses.new_file_upload(uploaded_files, page)


@files.route("/<key>/upload/direct-upload", methods=["POST"])
@permission(Resource.PAGE, Action.EDIT)
def upload_direct(key: str, **kwargs: object) -> ResponseReturnValue:
    abort_public_user_action()

    return direct_uploads.direct_upload_response()
