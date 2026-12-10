"""File creation, movement, attachment, and summary report actions."""

import hashlib
from io import BytesIO
import json

from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

from lagniappe.core import exceptions
from lagniappe.core.definitions import Action
from lagniappe.core.entities import Entities
from lagniappe.core.properties.base_property import UNSET
from lagniappe.core.tools.files.artifacts import (
    apply_artifact_edits,
    artifact_content,
    artifact_html_bytes,
    artifact_name,
    read_artifact_html,
)
from lagniappe.core.tools.files.constants import ARTIFACT_MIMETYPE

from ...page_images import read_and_verify_page_image_file
from .checkpoints import _prepared_output_key

from .references import (
    _add_file_to_endpoint,
    _file_attached_to_endpoint,
    _resolve_entity,
    _resolve_file_endpoint,
    _resolve_file_entity,
    _resolve_report_file,
)
from .common import (
    _data,
    _require_allowed,
)
from .results import (
    _entity_result,
    _file_summary_result,
)


def _create_artifact(action, _report, user, created, context=None):
    data = _data(action)
    page = _resolve_entity(
        data.get("page") or data.get("page_action"), created, expected=Entities.PAGE,
    )
    _require_allowed(
        page.allowed(Action.EDIT, user=user),
        "You do not have permission to attach artifacts to this Page.",
    )
    name, content = artifact_content(data.get("name"), data.get("artifact_html"))
    filename = f"{secure_filename(name)[:160] or 'artifact'}.html"
    upload = FileStorage(stream=BytesIO(content), filename=filename, content_type=ARTIFACT_MIMETYPE)
    file = Entities.FILE.create(
        page=page, upload=upload, data={"name": name}, key=_prepared_output_key(context),
    )
    if file.file is None:
        raise exceptions.ValidationError("The artifact could not be saved to storage.")
    file.file.fingerprint = hashlib.md5(content).hexdigest()
    file.assets["file"] = file.file.definition
    file.db["assets"] = json.dumps(file.assets)
    return file, [file], {"target": _entity_result(page)}


def _update_artifact(action, _report, user, created):
    data = _data(action)
    file = _resolve_entity(data.get("file"), created, expected=Entities.FILE)
    if not file.is_artifact:
        raise exceptions.ValidationError(
            "Target File is not an interactive HTML artifact."
        )
    _require_allowed(
        file.allowed(Action.EDIT, user=user),
        "You do not have permission to update this HTML artifact.",
    )
    new_name = artifact_name(data.get("name")) if data.get("name") is not None else None
    has_html = data.get("artifact_html") is not None
    has_edits = data.get("edits") is not None
    if has_html == has_edits:
        raise exceptions.ValidationError(
            "update_artifact requires exactly one of data.artifact_html or data.edits."
        )
    if has_html:
        content = artifact_html_bytes(data.get("artifact_html"))
    else:
        current_html = read_artifact_html(file)
        _, content = apply_artifact_edits(current_html, data.get("edits"))

    try:
        file.replace_artifact_html(content, name=new_name)
    except RuntimeError as error:
        raise exceptions.ValidationError(str(error)) from error

    metadata = {
        "updated_in_place": True,
        "is_public": bool(file.is_public),
        "file_summary": _file_summary_result(file),
    }
    if file.owner is not None:
        metadata["target"] = _entity_result(file.owner)
    return file, [file], metadata


def _move_file(action, _report, user, created):
    data = _data(action)
    source = _resolve_file_endpoint(data, created, endpoint="source")
    target = _resolve_file_endpoint(data, created, endpoint="target")
    file = _resolve_file_entity(data, created, source=source)
    if getattr(source, "entity_kind", None) == getattr(
        target, "entity_kind", None
    ) and getattr(source, "key", None) == getattr(target, "key", None):
        raise exceptions.ValidationError("File move source and target are the same.")

    _require_allowed(
        source.allowed(Action.EDIT, user=user),
        "You do not have permission to move files from this source.",
    )
    _require_allowed(
        target.allowed(Action.EDIT, user=user),
        "You do not have permission to move files to this target.",
    )
    if not _file_attached_to_endpoint(file, source):
        raise exceptions.ValidationError("File is not attached to the source.")

    file.move_to(target)
    metadata = {
        "target": _entity_result(target),
        "moved": {
            "from": _entity_result(source),
            "to": _entity_result(target),
        },
        "previous": {
            "source": _entity_result(source),
            "target": _entity_result(target),
        },
        "file_summary": _file_summary_result(file),
    }
    return file, [file], metadata


def _attach_file(action, report, user, created):
    data = _data(action)
    target = _resolve_entity(
        data.get("entity") or data.get("entity_action"),
        created,
    )
    if not isinstance(target, (Entities.PAGE, Entities.TASK, Entities.TASK_HISTORY)):
        raise exceptions.ValidationError(
            "Attachment target must be a Page, Task or task history."
        )
    _require_allowed(
        target.allowed(Action.EDIT, user=user),
        "You do not have permission to attach files to this target.",
    )
    file = _resolve_report_file(data.get("file"), report, created)
    if file.has_references:
        _require_allowed(file.allowed(Action.EDIT, user=user), "You do not have permission to attach this file.")
        owner = target.task if isinstance(target, Entities.TASK_HISTORY) else target
        if owner is None or file.owner.key != owner.key:
            raise exceptions.ValidationError(
                "This File already belongs to another Page or Task. "
                "A File has one owner; attach_file cannot move it. "
                "Use move_file for an explicit ownership change, or link to the File's existing URL."
            )
    changed = _add_file_to_endpoint(file, target)
    writes = ([file, target] if isinstance(target, Entities.TASK_HISTORY) else [file]) if changed else []
    return file, writes, {"file_summary": _file_summary_result(file), "target": _entity_result(target)}


def _summarize_file(action, report, user, created):
    data = _data(action)
    file = _resolve_report_file(
        data.get("file") or data.get("file_id") or data.get("file_ref"),
        report,
        created,
    )
    if file.has_references:
        _require_allowed(file.allowed(Action.EDIT, user=user), "You do not have permission to summarize this file.")
    summary = (data.get("summary") or data.get("description") or "").strip()
    if not summary:
        raise exceptions.ValidationError("Summarize file actions require summary text.")
    summarize = file.properties.summarize
    summarize.enabled = True
    summarize.search = data.get("search", True) is not False
    summarize.status = "Summary saved from report."
    summarize.error = None
    retrieval_terms = data.get("retrieval_terms")
    if isinstance(retrieval_terms, list):
        retrieval_terms = [
            term.strip()
            for term in retrieval_terms
            if isinstance(term, str) and term.strip()
        ][:2]
    else:
        retrieval_terms = []
    summarize.retrieval_terms = retrieval_terms or None
    summarize.complete = True
    file.summary = summary
    return file, [file], {"file_summary": _file_summary_result(file)}


_PAGE_IMAGE_EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/webp": "webp",
}


def _resolve_page_image_source_file(reference, report, user, created):
    try:
        file = _resolve_report_file(reference, report, created)
        if file.has_references:
            _require_allowed(
                file.allowed(Action.VIEW, user=user),
                "You do not have permission to view this File.",
            )
        return file
    except exceptions.ValidationError:
        file = _resolve_entity(reference, created, expected=Entities.FILE)
        _require_allowed(
            file.allowed(Action.VIEW, user=user),
            "You do not have permission to view this File.",
        )
        return file


def _set_page_image(action, report, user, created, context=None):
    if not user or getattr(user, "is_public", False):
        raise exceptions.ValidationError(
            "Page Image actions require a signed-in non-public user."
        )
    data = _data(action)
    page = _resolve_entity(
        data.get("page") or data.get("page_action"),
        created,
        expected=Entities.PAGE,
    )
    _require_allowed(
        page.allowed(Action.EDIT, user=user),
        "You do not have permission to edit this Page's image.",
    )
    source_file = _resolve_page_image_source_file(
        data.get("file"), report, user, created
    )
    raw_bytes, media_type = read_and_verify_page_image_file(source_file)

    previous_image = page.get_asset("image")
    extension = _PAGE_IMAGE_EXTENSIONS.get(media_type, "jpg")
    upload = FileStorage(
        stream=BytesIO(raw_bytes),
        filename=f"image.{extension}",
        content_type=media_type,
    )
    new_image = page.save_asset(upload, "image", "image", isolated=True)
    if new_image is None:
        raise exceptions.ValidationError(
            "The Page Image could not be saved to storage."
        )
    page.properties.image.unset()
    page.properties.image._asset = UNSET

    batch = (context or {}).get("batch")
    if batch is not None:
        batch.add_staged_asset(new_image)
        if previous_image is not None:
            batch.add_retired_asset(previous_image)
    elif previous_image is not None and previous_image.path != new_image.path:
        previous_image.delete()

    metadata = {
        "target": _entity_result(page),
        "replaced": previous_image is not None,
    }
    if previous_image is not None:
        metadata["previous"] = {"image": previous_image.path}
    return page, [page], metadata


def _remove_page_image(action, _report, user, created, context=None):
    if not user or getattr(user, "is_public", False):
        raise exceptions.ValidationError(
            "Page Image actions require a signed-in non-public user."
        )
    data = _data(action)
    page = _resolve_entity(
        data.get("page"),
        created,
        expected=Entities.PAGE,
    )
    _require_allowed(
        page.allowed(Action.EDIT, user=user),
        "You do not have permission to edit this Page's image.",
    )
    previous_image = page.get_asset("image")
    if previous_image is None:
        return page, [], {"target": _entity_result(page), "removed": False}

    page.assets.pop("image", None)
    page.db["assets"] = json.dumps(page.assets)
    page.properties.image.unset()
    page.properties.image._asset = UNSET

    batch = (context or {}).get("batch")
    if batch is not None:
        batch.add_retired_asset(previous_image)
    else:
        previous_image.delete()

    return page, [page], {
        "target": _entity_result(page),
        "removed": True,
        "previous": {"image": previous_image.path},
    }
