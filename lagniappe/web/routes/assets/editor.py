from __future__ import annotations

from contextlib import suppress
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue
    from lagniappe.core.entities import types as models
    from lagniappe.web.auth import EntityContext
    from typing import Unpack

from flask import request, abort, get_template_attribute
from redis.exceptions import LockError

from lagniappe.core.definitions.asset import ImageAsset
from lagniappe.core.definitions import AI, Action, DeferredJobType, Fetch
from lagniappe.core.properties.form_special import HTML
from lagniappe.core.entities import Entities
from lagniappe.core import exceptions
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools import document_history, document_updates
from lagniappe.core.tools.deferred_jobs.service import DeferredJobs
from lagniappe.core.tools.files.html import sanitize_form_content_html
from lagniappe.core.tools.forms.definitions import (
    definition_for,
    original_completion,
    rendered_html_fields,
)
from lagniappe.web.auth import (
    authenticated_user,
    load_route_entity,
    abort_public_user_action,
    permission,
    require_ai_access,
)
from lagniappe.web import deferred_document_ai
from lagniappe.web import responses
from lagniappe.web import direct_uploads

from . import assets
from .main import _asset_metadata_response, _asset_redirect, _large_asset


@assets.route("<key>/html/<field_id>", methods=["GET"])
@permission(requested=Action.VIEW)
def html_field(
    key: str,
    field_id: str,
    **kwargs: Unpack[
        EntityContext[models.Form | models.Page | models.Task | models.TaskHistory]
    ],
) -> ResponseReturnValue:
    entity = Entities.fetch_one(
        kwargs["entity"],
        request=Fetch.direct(),
    )
    if isinstance(entity, (Entities.TASK, Entities.TASK_HISTORY)):
        return responses.document_html(
            rendered_html_fields(entity, only_field_id=field_id).get(field_id, "")
        )
    if entity is None:
        abort(404)
    form = entity if isinstance(entity, Entities.FORM) else entity.form
    if not isinstance(form, Entities.FORM):
        return responses.document_html("")
    html = form.get_html_field(field_id)
    return responses.document_html(
        sanitize_form_content_html(html, form, field_id)
    )


@assets.route("<key>/form-generation/<int:generation>/<asset_name>", methods=["GET", "HEAD"])
@permission(requested=Action.VIEW, no_store=True)
def historical_form_image(
    key: str,
    generation: int,
    asset_name: str,
    **kwargs: Unpack[EntityContext[models.Task | models.TaskHistory]],
) -> ResponseReturnValue:
    """Serve retained images through the authorized completion, never a free snapshot key."""
    entity = Entities.fetch_one(kwargs["entity"], request=Fetch.direct())
    if not isinstance(entity, (Entities.TASK, Entities.TASK_HISTORY)):
        abort(404)
    if isinstance(entity, Entities.TASK) and not entity.completed:
        abort(404)
    if isinstance(entity, Entities.TASK):
        definition = (
            definition_for(entity, archived=True)
            if entity.form is None and generation == entity.generation
            else original_completion(entity)["definition"]
        )
    else:
        definition = entity.submission_definition
    if (
        definition.source is None or not definition.immutable or definition.error or not definition.content_available
        or generation != definition.generation
    ):
        abort(404)
    name = asset_name if asset_name in definition.source.assets else asset_name.rsplit(".", 1)[0]
    html_ids = {field["id"] for field in definition.schema if field["type"] == "html"}
    stored = definition.source.assets.get(name)
    if not stored or stored.get("type") != "image" or not any(
        name.startswith(f"image_{field_id}_") for field_id in html_ids
    ):
        abort(404)
    asset = definition.source.get_asset(name)
    if not isinstance(asset, ImageAsset):
        abort(404)
    if request.method == "HEAD":
        return _asset_metadata_response(asset, asset.content_type)
    if _large_asset(asset):
        return _asset_redirect(asset, asset.content_type)
    content = asset.get()
    if content is None:
        abort(404)
    return responses.image_response(content, asset.content_type)


@assets.route("<key>/form-html/<field_id>", methods=["PUT"])
@permission(requested=Action.EDIT)
def form_html(
    key: str, field_id: str, **kwargs: Unpack[EntityContext[models.Form]]
) -> ResponseReturnValue:
    entity = load_route_entity(
        kwargs["entity"],
        request=Fetch.direct(),
    )

    html = sanitize_form_content_html(request.json["html"], entity, field_id)
    entity.set_html_field(field_id, html)
    entity.save()
    return responses.ok()


@assets.route("<key>/document/image", methods=["POST"])
@permission(requested=Action.EDIT)
def add_document_image(
    key: str,
    **kwargs: Unpack[
        EntityContext[models.Form | models.Page | models.Project | models.Task]
    ],
) -> ResponseReturnValue:
    entity = load_route_entity(
        kwargs["entity"],
        request=Fetch.direct(),
    )
    field = request.values.get("field")
    role = request.form.get("role", "upload")

    if isinstance(entity, Entities.FORM) and not field:
        return responses.error("field is required")

    if role == "generate":
        require_ai_access(AI.CREATE)
        user_prompt = request.form.get("prompt", "").strip()
        content = request.form.get("content", "").strip()
        if not user_prompt and not content:
            return responses.error("please describe the image you'd like to generate")
        visibility = request.form.get("visibility", "private")
        if not field and not isinstance(entity, (Entities.PAGE, Entities.PROJECT)):
            return responses.error("field is required")
        if field and isinstance(entity, (Entities.PAGE, Entities.TASK)):
            image_field = entity.properties.submission.fields.get(field)
            if not isinstance(image_field, HTML):
                return responses.error("field is unavailable")
        return deferred_document_ai.start_document_ai_job(
            entity,
            authenticated_user(),
            kind="image",
            prompt=user_prompt,
            existing_content=content,
            field=field,
            visibility=visibility,
            operation_id=request.form.get("operation-id"),
        )
    else:
        abort_public_user_action()
        file = request.files.get("add-image") or direct_uploads.direct_upload_file(
            "add-image"
        )
        if not file:
            return responses.error("no file selected")

    visibility = request.form.get("visibility", "private")
    before_assets = set(entity.assets)
    lock_sync_id: str | None = None

    if field and isinstance(entity, Entities.FORM):
        url = entity.add_html_field_image(field, file, visibility)
    elif field:
        if not isinstance(entity, (Entities.PAGE, Entities.TASK)):
            return responses.error("field is unavailable")
        image_field = entity.properties.submission.fields.get(field)
        if not isinstance(image_field, HTML):
            return responses.error("field is unavailable")
        url = image_field.add_image(file, visibility)
    elif isinstance(entity, (Entities.PAGE, Entities.PROJECT)):
        url = entity.properties.document.add_image(file, visibility)
        lock_sync_id = entity.properties.document.sync_id
    else:
        return responses.error("field is required")

    added_assets = {
        name: dict(entity.assets[name])
        for name in entity.assets
        if name not in before_assets
    }
    if not url or not added_assets:
        return responses.error("Unable to upload image.")

    try:
        document_updates.commit_added_assets(
            entity,
            added_assets,
            user=authenticated_user(),
            lock_sync_id=lock_sync_id,
        )
    except (exceptions.MutationConflict, exceptions.ValidationError, LockError) as error:
        for name in added_assets:
            asset = entity.get_asset(name)
            if asset is not None:
                with suppress(Exception):
                    asset.delete()
        if isinstance(error, (exceptions.MutationConflict, LockError)):
            return responses.error(
                "Document is busy saving; please retry pasting the image."
            )
        return responses.error(str(error))

    return responses.document_image(url)


@assets.route("<key>/document/image/direct-upload", methods=["POST"])
@permission(requested=Action.EDIT)
def add_document_image_direct(key: str, **kwargs: object) -> ResponseReturnValue:
    abort_public_user_action()

    return direct_uploads.direct_upload_response()


@assets.route("<key>/document/generate", methods=["POST"])
@permission(requested=Action.EDIT)
def generate_text(
    key: str,
    **kwargs: Unpack[EntityContext[models.Form | models.Page | models.Project]],
) -> ResponseReturnValue:
    require_ai_access(AI.CREATE)

    if request.form.get("role") == "explain" or request.form.get("explain"):
        return responses.error("Initial Prompt is no longer available.")

    entity = load_route_entity(
        kwargs["entity"],
        request=Fetch.direct(),
    )

    user_prompt = (request.form.get("prompt") or "").strip()
    if not user_prompt:
        return responses.error("Please describe the text you'd like to generate.")

    field = request.values.get("field")
    if isinstance(entity, Entities.FORM) and not field:
        return responses.error("field is required")
    if not isinstance(entity, (Entities.FORM, Entities.PAGE, Entities.PROJECT)):
        return responses.error("text generation is not available for this document")

    raw_mode = (
        request.form.get("mode")
        or request.form.get("insert_mode")
        or ("replace" if isinstance(entity, Entities.FORM) else "append")
    ).strip()
    mode = "replace" if raw_mode in {"replace", "replace-selection"} else "append"

    return deferred_document_ai.start_document_ai_job(
        entity,
        authenticated_user(),
        kind="text",
        prompt=user_prompt,
        mode=mode,
        selected_text=request.form.get("selected_text"),
        existing_content=request.form.get("existing_content"),
        field=field,
        operation_id=request.form.get("operation-id"),
    )


@assets.route("<key>/document/ai/<job_key>", methods=["GET"])
@permission(requested=Action.EDIT, no_store=True)
def document_ai_result(
    key: str,
    job_key: str,
    **kwargs: Unpack[
        EntityContext[models.Form | models.Page | models.Project | models.Task]
    ],
) -> ResponseReturnValue:
    entity = load_route_entity(
        kwargs["entity"],
        request=Fetch.direct(),
    )
    job = Entities.fetch_one(job_key, request=Fetch.direct())
    if (
        not isinstance(job, Entities.DEFERRED_JOB)
        or job.job_type != DeferredJobType.DOCUMENT_AI.value
    ):
        abort(404)
    target_ref = (job.inputs or {}).get("target") or {}
    if not isinstance(target_ref, dict) or target_ref.get("id") != entity.urlsafe_key:
        abort(404)
    statuses = DeferredJobs.statuses([job.urlsafe_key], authenticated_user())
    status = statuses[0] if statuses else None
    result = dict(job.result or {}) if job.status == "succeeded" else {}
    return responses.json_response(
        {
            "status": status,
            "result": {
                "kind": result.get("kind"),
                "mode": result.get("mode"),
                "field": result.get("field"),
                "markup": result.get("markup"),
                "src": result.get("src"),
                "applied": bool(result.get("applied")),
            }
            if result
            else None,
        }
    )


@assets.route("<key>/document/history", methods=["GET"])
@permission(requested=Action.VIEW, no_store=True)
def list_document_history(
    key: str, **kwargs: Unpack[EntityContext[models.Page | models.Project]]
) -> ResponseReturnValue:
    entity = load_route_entity(
        kwargs["entity"],
        request=Fetch.direct(),
    )
    results = database_get.document_history(entity)
    entries = Entities.fetch(*results, request=Fetch.root()) if results else []
    entries = Entities.DOCUMENT_HISTORY.ordered(entry for entry in entries if isinstance(entry, Entities.DOCUMENT_HISTORY))
    return responses.json_response(
        {
            "entries": [entry.entry for entry in entries],
            "unpinned_count": sum(not entry.pinned for entry in entries),
        }
    )


@assets.route("<key>/document/history/pin", methods=["POST"])
@permission(requested=Action.EDIT)
def pin_document_history(
    key: str, **kwargs: Unpack[EntityContext[models.Page | models.Project]]
) -> ResponseReturnValue:
    entity = load_route_entity(
        kwargs["entity"],
        request=Fetch.direct(),
    )
    payload = request.get_json(silent=True) or {}
    try:
        if payload.get("recovery_id"):
            html = payload.get("html")
            if not isinstance(html, str):
                raise exceptions.ValidationError("Document content must be text")
            history = document_history.recovery_pin(
                entity, authenticated_user(), name=payload.get("name") or "", html=html,
                operation_id=payload["recovery_id"],
            )
        else:
            history = Entities.DOCUMENT_HISTORY.create(
                entity, name=payload.get("name"), html=payload.get("html"),
            )
            if history is None:
                abort(404)
            Entities.save(history)
        if history is None:
            abort(404)
    except exceptions.ValidationError as error:
        return responses.error(str(error))

    return responses.json_response({"entry": history.entry})


@assets.route("<key>/document/history/backups", methods=["GET"])
@permission(requested=Action.VIEW, no_store=True)
def list_document_backups(
    key: str, **kwargs: Unpack[EntityContext[models.Page | models.Project]]
) -> ResponseReturnValue:
    entity = Entities.fetch_one(kwargs["entity"], request=Fetch.direct())
    if not isinstance(entity, (Entities.PAGE, Entities.PROJECT)):
        abort(404)
    try:
        return responses.json_response(document_history.list_backups(entity, request.args.get("cursor")))
    except exceptions.ValidationError as error:
        return responses.error(str(error))


@assets.route("<key>/document/history/backups/<token>", methods=["GET"])
@permission(requested=Action.VIEW, no_store=True)
def get_document_backup(
    key: str, token: str, **kwargs: Unpack[EntityContext[models.Page | models.Project]]
) -> ResponseReturnValue:
    from google.api_core.exceptions import NotFound

    entity = Entities.fetch_one(kwargs["entity"], request=Fetch.direct())
    if not isinstance(entity, (Entities.PAGE, Entities.PROJECT)):
        abort(404)
    try:
        return responses.shared_document(html=document_history.read_backup(entity, token))
    except exceptions.ValidationError as error:
        return responses.error(str(error))
    except NotFound:
        return responses.error("This storage backup has expired. Reopen the backup list.")


@assets.route("<key>/document/history/unpinned", methods=["GET", "DELETE"])
@permission(requested=Action.EDIT, no_store=True)
def unpinned_document_history(
    key: str, **kwargs: Unpack[EntityContext[models.Page | models.Project]]
) -> ResponseReturnValue:
    entity = load_route_entity(
        kwargs["entity"],
        request=Fetch.direct(),
    )
    results = database_get.document_history(entity)
    entries = Entities.fetch(*results, request=Fetch.root()) if results else []
    unpinned_count = sum(not entry.pinned for entry in entries)

    if request.method == "GET":
        confirmation = get_template_attribute(
            "delete/document_history.html", "confirmation"
        )
        return confirmation(entity, unpinned_count), 200

    cleared = Entities.DOCUMENT_HISTORY.delete_unpinned(entries)
    return responses.json_response({"cleared": cleared})


@assets.route("<key>/document/history/<history_key>", methods=["GET"])
@permission(requested=Action.VIEW)
def get_document_history(
    key: str,
    history_key: str,
    **kwargs: Unpack[EntityContext[models.Page | models.Project]],
) -> ResponseReturnValue:
    entity = load_route_entity(
        kwargs["entity"],
        request=Fetch.direct(),
    )
    history = Entities.fetch_one(history_key, request=Fetch.direct())
    if (
        not isinstance(history, Entities.DOCUMENT_HISTORY)
        or history.key is None or history.key.parent != entity.key
    ):
        abort(404)

    doc_html = history.get_asset("document")
    return responses.shared_document(
        html=doc_html.get() if doc_html else None,
    )
