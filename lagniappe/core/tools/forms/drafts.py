"""Draft validation and guarded publication of versioned Form definitions."""
import hashlib
import json
import re
from collections.abc import Callable, Mapping
from copy import deepcopy
from typing import TYPE_CHECKING, TypedDict, cast
from uuid import uuid4

from bs4 import BeautifulSoup
from google.cloud import datastore

from config.form_schema import normalize_form_schema as canonicalize_schema
from lagniappe.core import exceptions
from lagniappe.core.definitions import Action, Fetch, MutationOperation
from lagniappe.core.definitions.file_consumers import (
    FileConsumer,
    enforce_file_consumer,
)
from lagniappe.core.definitions.identifiers import short_hash
from lagniappe.core.entities import Entities
from lagniappe.core.properties.form import requires_submission_conversion
from lagniappe.core.tools.database import assets as storage_assets
from lagniappe.core.tools.database.assets import (
    cleanup_rejected_attempt,
    record_attempt_asset,
)
from lagniappe.core.tools.database.core import KINDS
from lagniappe.core.tools.database.utility import ExactEntityState
from lagniappe.core.tools.files.html import sanitize_form_content_html

from .contracts import FormPublication, pending_change, persisted_key

if TYPE_CHECKING:
    from ...definitions.asset import AssetDefinition, AssetUpload, ImageAsset
    from ...entities.form import Form
    from ...entities.history import FormHistory
    from ...entities.user import User
    from ...mutations.base import MutationPlanBuilder
    from ...properties.base_schema import FieldDefinition
    from ..database.assets import AttemptOwner

CONTENT_VERSION = 1
IMAGE_ID = re.compile(r"^[A-Za-z0-9_-]{1,100}$")


class DraftImage(TypedDict):
    field_id: str
    file: AssetUpload | Callable[[], AssetUpload]


class BuilderDraft(TypedDict):
    name: str
    schema: list[FieldDefinition]
    form_type: str | None
    html_fields: dict[str, str]
    baseline: str


type DraftImages = Mapping[str, DraftImage]


class FormDraftConflict(exceptions.ValidationError):
    """The saved Form no longer matches this draft's baseline."""


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        default=str,
    ).encode()).hexdigest()


def _field_records(field: dict[str, object], name: str) -> list[dict[str, object]]:
    records = field.get(name)
    if records is None:
        return []
    if not isinstance(records, list) or not all(isinstance(record, dict) for record in records):
        raise exceptions.ValidationError(f"Field {field['id']!r} requires {name} to be a list of objects.")
    return cast(list[dict[str, object]], records)


def validate_draft_schema(
    schema: object, form_type: str | None
) -> list[FieldDefinition]:
    """Validate a complete draft without dropping malformed definitions."""
    if form_type not in {"page", "task"}:
        raise exceptions.ValidationError("Unknown form type.")
    canonical = canonicalize_schema(schema, form_type=form_type)
    fields = {field["id"]: field for field in canonical}
    singletons = set()
    for field in canonical:
        field_id, field_type = field["id"], field["type"]
        if form_type == "page" and field_type in {"html", "status", "signature", "todo"}:
            raise exceptions.ValidationError(f"Field {field_id!r} of type {field_type!r} is available only on task forms.")
        if field_type in {"status", "signature", "bookmark"}:
            if field_type in singletons:
                raise exceptions.ValidationError(f"Field {field_id!r} duplicates type {field_type!r}, which may occur only once per Form.")
            singletons.add(field_type)
        if field_id in {"name", "description"}:
            expected = "input" if field_id == "name" else "textarea"
            if form_type != "page" or field_type != expected or (
                expected == "input" and field.get("input", "text") != "text"
            ):
                raise exceptions.ValidationError(f"Reserved Page field {field_id!r} cannot be changed.")
        values = [option.get("value") for option in _field_records(field, "options")]
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise exceptions.ValidationError(f"Field {field_id!r} option values must be non-empty strings.")
        if len(values) != len(set(values)):
            raise exceptions.ValidationError(f"Option values must be unique within field {field_id!r}.")
        for condition in [*_field_records(field, "visibility"), *_field_records(field, "status")]:
            target_id = condition.get("id")
            target = fields.get(target_id) if isinstance(target_id, str) else None
            if target is None or target["id"] == field_id:
                raise exceptions.ValidationError(f"A condition on field {field_id!r} references an unavailable field.")
            if target["type"] not in {"checkbox", "radio", "select"}:
                raise exceptions.ValidationError(f"A condition on field {field_id!r} requires a checkbox or selection field.")
            if target["type"] == "checkbox" and not isinstance(
                condition.get("value", condition.get("checked", True)), bool
            ):
                raise exceptions.ValidationError(f"The checkbox condition on field {field_id!r} requires a Boolean value.")
            if target["type"] in {"radio", "select"}:
                allowed = {option["value"] for option in _field_records(target, "options")}
                selected = condition.get("value", condition.get("checked"))
                selected = selected if isinstance(selected, list) else [selected]
                if any(not isinstance(value, str) or value not in allowed for value in selected):
                    raise exceptions.ValidationError(f"A condition on field {field_id!r} references an unavailable option.")
    return canonical


def validate_compatible_schema(
    previous: object, proposed: object, form_type: str | None = None
) -> list[FieldDefinition]:
    """Require the guarded form-change workflow for representation changes."""
    kind = form_type or "task"
    old = canonicalize_schema(previous or [], form_type=kind)
    new = validate_draft_schema(proposed, kind)
    removed_fields = {field["id"] for field in old if field["type"] not in {"html", "status"}} - {field["id"] for field in new}
    if removed_fields or requires_submission_conversion(old, new):
        raise exceptions.ValidationError(
            "Removing or changing a saved field, option or column requires a form migration, "
            "using Modify in the form builder and then Save."
        )
    return new


def _html_ids(form: Form) -> set[str]:
    return {cast(str, field["id"]) for field in form.schema if field.get("type") == "html"}


def draft_baseline(form: Form) -> str:
    """Return the revision baseline digest without loading HTML assets."""
    return _digest({
        "name": form.name, "schema": form.schema, "form_type": form.form_type,
        "assets": form.assets, "version": form.version,
    })


def builder_draft(form: Form) -> BuilderDraft:
    """Return one complete read-only builder baseline, including static content."""
    html = {
        field_id: str(sanitize_form_content_html(form.get_html_field(field_id) or "", form, field_id))
        for field_id in sorted(_html_ids(form))
    }
    return {
        "name": form.name or "", "schema": deepcopy(form.schema),
        "form_type": form.form_type, "html_fields": html,
        "baseline": draft_baseline(form),
    }





def _copy_private_asset(
    source: Form,
    target: Form | FormHistory,
    name: str,
    definition: AssetDefinition,
    *,
    destination_stem: str,
    owner: AttemptOwner,
    error_message: str,
):
    asset = source.get_asset(name)
    if asset is None:
        raise exceptions.ValidationError(error_message)
    destination = f"{destination_stem}.{asset.extension}"
    blob = storage_assets.copy_file(
        asset.path,
        asset.visibility.value,
        destination,
        "private",
        **({"source_generation": asset.generation} if asset.generation else {}),
    )
    if not blob:
        raise exceptions.ValidationError(error_message)
    copied = deepcopy(definition)
    copied["path"] = destination
    copied.pop("visibility", None)
    if getattr(blob, "generation", None) is not None:
        copied["generation"] = str(blob.generation)
    target.assets[name] = copied
    record_attempt_asset(owner, dict(copied))
    return asset


def archive_form_generation(
    source: Form, *, attempt_owner: AttemptOwner | None = None
) -> FormHistory:
    """Preserve a superseded Form and its private content before replacing it."""
    history = Entities.FORM_HISTORY.create(source, source.generation)
    owner = attempt_owner if attempt_owner is not None else history
    html_ids = _html_ids(source)
    source_urls = {}
    try:
        for name, definition in source.assets.items():
            is_image = any(name.startswith(f"image_{field_id}_") for field_id in html_ids)
            if name not in html_ids and not is_image:
                continue
            asset = _copy_private_asset(
                source,
                history,
                name,
                definition,
                destination_stem=f"{history.hash}_{name}_{uuid4().hex}",
                owner=owner,
                error_message="Could not preserve the Form's previous content.",
            )
            if definition.get("type") == "image":
                source_urls[name] = cast("ImageAsset", asset).url
    except Exception:
        cleanup_rejected_attempt(owner)
        raise
    history.db["assets"] = json.dumps(history.assets)
    history.db["source_asset_urls"] = source_urls
    history.db["form_content_version"] = CONTENT_VERSION
    return history


def prepare_form_publication(form: Form, builder: MutationPlanBuilder) -> None:
    """Compare with the saved Form and publish staged content at the save boundary."""
    assert builder.entities is not None
    source = cast("Form | None", builder.entities.fetch_one(form.key, request=Fetch.root()))
    prior_guard = getattr(form, "_form_save_guard", None)
    if prior_guard is not None:
        expected = prior_guard[1]
        actual = dict(source.db) if source is not None else None
        if actual != expected:
            raise exceptions.MutationConflict("This Form changed while preparing the Save; retry.")
    if source is not None:
        if source.modified != form.modified:
            raise exceptions.MutationConflict("This Form changed before saving; reload and retry.")
        if source.form_type != form.form_type:
            raise exceptions.ValidationError("A saved Form's type cannot be changed.")
        change = pending_change(source.db)
        if change and getattr(form, "_form_change_publication", None) == change["id"]:
            if form.schema != change["target"]["schema"] or not change["applied"]:
                raise exceptions.ValidationError("The pending Form change does not match its publication.")
        else:
            if change:
                raise exceptions.ValidationError("This Form is being updated. Wait for the update to finish.")
            validate_compatible_schema(source.schema, form.schema, form.form_type)
        form._form_save_guard = (form.key, ExactEntityState(dict(source.db)))
    else:
        if form.created:
            raise exceptions.MutationConflict("This Form was deleted before saving.")
        validate_draft_schema(form.schema, form.form_type)
        form._form_save_guard = (form.key, None)

    # Only existing submissions need their inherited permissions reconciled.
    # Compare the saved source, not a cache row that may be missing or stale.
    form._reconcile_restrictions = source is not None and (
        source.restricted_to != form.restricted_to
        or getattr(form, "_reconcile_restrictions", False)
    )
    if form._reconcile_restrictions:
        form._permission_sources_changed = True

    previous_generation = source.generation if source else 0
    changed_generation = source is not None and requires_submission_conversion(source.schema, form.schema)
    form.generation = previous_generation + 1 if changed_generation else previous_generation
    if not getattr(form, "_form_change_publication", None):
        stage_form_content(form)

    # Ordinary saves are compatible. A generation change is published only
    # after the guarded change workflow has converted the affected values.
    if changed_generation:
        assert source is not None
        history = archive_form_generation(source, attempt_owner=form)
        builder.plan_standard(history, reason="form-generation-history")
    if source is not None:
        for name, definition in source.assets.items():
            if definition.get("path") != (form.assets.get(name) or {}).get("path"):
                asset = source.get_asset(name)
                assert asset is not None
                builder.delete_blob(asset.path, asset.visibility.value, reason="replaced-form-content")
    previous_version = form.version
    form.properties.version.update()
    if form.version != previous_version:
        form._permission_sources_changed = True


def stage_form_content(form: Form) -> None:
    for field_id, content in getattr(form, "_pending_html", {}).items():
        if field_id not in _html_ids(form):
            raise exceptions.ValidationError("Static content must belong to a draft HTML field.")
        content = sanitize_form_content_html(content, form, field_id)
        if content:
            previous_path = (form.assets.get(field_id) or {}).get("path")
            asset = form.save_asset(content, field_id, "html", isolated=True)
            if asset and asset.path != previous_path:
                record_attempt_asset(form, dict(asset.definition))
        else:
            form.assets.pop(field_id, None)
            form.db["assets"] = json.dumps(form.assets)


def _saved_response(
    form: Form, image_urls: Mapping[str, str], *, post_commit_complete: bool = True
) -> FormPublication:
    accepted = dict(builder_draft(form))
    baseline = cast(str, accepted.pop("baseline"))
    return {"draft": accepted, "baseline": baseline, "image_urls": image_urls,
            "post_commit_complete": post_commit_complete}


def _validate_content(schema: list[FieldDefinition], html: object, images: DraftImages):
    html_ids = {field["id"] for field in schema if field["type"] == "html"}
    if not isinstance(html, dict) or set(html) != html_ids or any(not isinstance(value, str) for value in html.values()):
        raise exceptions.ValidationError("The draft must include content for every HTML field.")
    references = set()
    for field_id, content in html.items():
        for image in BeautifulSoup(content, "html.parser").find_all("img"):
            source = image.get("src", "")
            if isinstance(source, str) and source.startswith("draft-image:"):
                image_id = source.removeprefix("draft-image:")
                if not IMAGE_ID.fullmatch(image_id) or image_id not in images or images[image_id].get("field_id") != field_id:
                    raise exceptions.ValidationError("A draft image is missing or belongs to another field.")
                references.add(image_id)
    for image_id, image in images.items():
        if not IMAGE_ID.fullmatch(str(image_id)) or image.get("field_id") not in html_ids or image_id not in references:
            raise exceptions.ValidationError("A draft image has invalid ownership or is not referenced by its field.")


def _rewrite_images(content: str, replacements: Mapping[str, str]) -> str:
    soup = BeautifulSoup(content, "html.parser")
    for image in soup.find_all("img"):
        source = image.get("src")
        if isinstance(source, str) and source in replacements:
            image["src"] = replacements[source]
    return str(soup)


def _stage_content(
    form: Form, html: dict[str, str], images: DraftImages
) -> dict[str, str]:
    image_urls: dict[str, str] = {}
    for image_id, image in images.items():
        raw_file = image["file"]
        source = cast("AssetUpload", raw_file() if callable(raw_file) else raw_file)
        enforce_file_consumer(source, FileConsumer.IMAGE_FINGERPRINT)
        if isinstance(source, storage_assets.DirectUploadFile):
            # A rejected commit may need the same upload. The builder route
            # cleans up the source after successful publication.
            source.lagniappe_preserve_source = True
        asset_name = f"image_{image['field_id']}_{image_id}_{uuid4().hex}"
        asset = form.save_asset(source, asset_name, "image")
        if asset is None or not asset.url:
            raise exceptions.ValidationError("A draft image could not be stored.")
        record_attempt_asset(form, dict(asset.definition))
        image_urls[f"draft-image:{image_id}"] = asset.url
    for field_id, content in html.items():
        form.set_html_field(field_id, _rewrite_images(content, image_urls))
    return image_urls


def _stage_copy_content(
    copied: Form, source: Form, html: dict[str, str], images: DraftImages
) -> dict[str, str]:
    replacements: dict[str, str] = {}
    for asset_name, definition in source.assets.items():
        if definition.get("type") != "image" or not any(asset_name.startswith(f"image_{field_id}_") for field_id in html):
            continue
        asset = _copy_private_asset(
            source,
            copied,
            asset_name,
            definition,
            destination_stem=f"{copied.hash}_{uuid4().hex}_{asset_name}",
            owner=copied,
            error_message="The Form's images could not be copied.",
        )
        destination_asset = cast("ImageAsset | None", copied.get_asset(asset_name))
        if destination_asset is None:
            raise exceptions.ValidationError("The Form's images could not be copied.")
        source_url = cast("ImageAsset", asset).url
        destination_url = destination_asset.url
        if source_url and destination_url:
            replacements[source_url] = destination_url
    copied.db["assets"] = json.dumps(copied.assets)
    html = {field_id: _rewrite_images(content, replacements) for field_id, content in html.items()}
    return _stage_content(copied, html, images)


def save_form_draft(
    form: Form,
    draft: Mapping[str, object],
    baseline: str,
    save_id: str,
    actor: User,
    *,
    images: DraftImages | None = None,
    _retry: bool = True,
) -> FormPublication:
    """Publish one accepted draft; retries are recognized before consuming uploads."""
    # Keep the persistence entry point out of mutation-registry initialization.
    from lagniappe.core.mutations import execute_mutation, plan_mutation

    if not isinstance(save_id, str) or not IMAGE_ID.fullmatch(save_id):
        raise exceptions.ValidationError("A valid Save request identity is required.")
    if not isinstance(draft, dict):
        raise exceptions.ValidationError("A complete Form draft is required.")
    payload_digest = _digest(draft)
    current = cast("Form | None", Entities.fetch_one(form.key, request=Fetch.direct()))
    if current is None or not current.allowed(Action.EDIT, user=actor):
        raise exceptions.ValidationError("This Form is unavailable or no longer editable.")
    receipt = current.db.get("form_draft_receipt") or {}
    if isinstance(receipt, str):
        receipt = json.loads(receipt)
    receipt = cast(dict[str, object], receipt)
    if receipt.get("id") == save_id:
        if receipt.get("digest") != payload_digest:
            raise FormDraftConflict("This Save identity was already used for another draft.")
        if receipt.get("baseline") != draft_baseline(current):
            raise FormDraftConflict("The Form changed after this Save. Reload before reconciling your draft.")
        return _saved_response(current, cast(dict[str, str], receipt.get("image_urls") or {}))
    if not isinstance(baseline, str) or draft_baseline(current) != baseline:
        raise FormDraftConflict("This Form changed in another session. Your draft is preserved; reload to reconcile it.")
    if draft.get("form_type", current.form_type) != current.form_type:
        raise exceptions.ValidationError("A saved Form's type cannot be changed.")
    name = draft.get("name")
    if not isinstance(name, str) or not name.strip():
        raise exceptions.ValidationError("Please enter a Form name.")
    from .changes import start_change, change_response
    pending = pending_change(current.db)
    if pending:
        if pending["id"] == save_id and pending["digest"] == payload_digest:
            return change_response(current, actor)
        raise FormDraftConflict("A form change is already saved. Wait for it to finish before saving another draft.")
    schema = validate_draft_schema(draft.get("schema"), current.form_type)
    if requires_submission_conversion(current.schema, schema):
        return start_change(current, draft, save_id, actor, images=images)
    html = draft.get("html_fields")
    images = images or {}
    _validate_content(schema, html, images)
    html = cast(dict[str, str], html)

    current._form_save_guard = (current.key, ExactEntityState(dict(current.db)))
    current.name = name.strip()
    current.set_schema(schema)
    commit_started = False
    try:
        image_urls = _stage_content(current, html, images)
        plan = plan_mutation(MutationOperation.SAVE, current, registry=Entities)
        current.db["form_draft_receipt"] = json.dumps({
            "id": save_id, "digest": payload_digest, "version": current.version,
            "baseline": draft_baseline(current),
            "image_urls": image_urls,
        })
        commit_started = True
        outcome = execute_mutation(plan)
    except exceptions.MutationConflict as error:
        cleanup_rejected_attempt(current)
        if _retry:
            # Re-read permissions and metadata; the browser baseline still
            # prevents overwriting another editor's accepted draft.
            return save_form_draft(form, draft, baseline, save_id, actor, images=images, _retry=False)
        raise FormDraftConflict("The Form changed while saving. Your draft is preserved; reload to reconcile it.") from error
    except Exception:
        if not commit_started:
            cleanup_rejected_attempt(current)
        raise
    return _saved_response(current, image_urls, post_commit_complete=outcome.post_commit_complete)


def copy_form_draft(
    source: Form,
    draft: Mapping[str, object],
    baseline: str,
    save_id: str,
    actor: User,
    *,
    images: DraftImages | None = None,
) -> FormPublication:
    """Copy the complete draft into an independent Form without saving its source."""
    # Keep the persistence entry point out of mutation-registry initialization.
    from lagniappe.core.mutations import execute_mutation, plan_mutation

    if not isinstance(save_id, str) or not IMAGE_ID.fullmatch(save_id) or not isinstance(draft, dict):
        raise exceptions.ValidationError("A complete draft and valid Copy request identity are required.")
    loaded = cast("Form | None", Entities.fetch_one(source.key, request=Fetch.direct()))
    if loaded is None or not loaded.allowed(Action.VIEW, user=actor):
        raise exceptions.ValidationError("The source Form is unavailable.")
    source = loaded
    source_key = persisted_key(source)
    identity = _digest({"source": source.urlsafe_key, "actor": str(getattr(actor, "key", None)), "id": save_id})
    key = datastore.Key(KINDS.models.value, "form-copy-" + identity,
                        project=source_key.project, namespace=source_key.namespace)
    digest = _digest(draft)
    existing = cast("Form | None", Entities.fetch_one(key, request=Fetch.direct()))
    if existing is not None:
        encoded = existing.db.get("form_draft_receipt") or "{}"
        if not isinstance(encoded, str):
            raise FormDraftConflict("The saved copy receipt is invalid.")
        receipt = json.loads(encoded)
        if receipt.get("id") != save_id or receipt.get("digest") != digest or receipt.get("baseline") != draft_baseline(existing):
            raise FormDraftConflict("This copied Form changed after the original Copy request.")
        return {**_saved_response(existing, receipt.get("image_urls") or {}), "form_key": existing.urlsafe_key}
    if baseline != draft_baseline(source):
        raise FormDraftConflict("The source Form changed. Your draft is preserved; reload to reconcile it.")
    schema = validate_draft_schema(draft.get("schema"), source.form_type)
    name = draft.get("name")
    if not isinstance(name, str) or not name.strip():
        raise exceptions.ValidationError("Please enter a Form name.")
    if draft.get("form_type", source.form_type) != source.form_type:
        raise exceptions.ValidationError("A copy must keep its source Form type.")
    html = deepcopy(draft.get("html_fields"))
    images = images or {}
    _validate_content(schema, html, images)
    html = cast(dict[str, str], html)

    row = datastore.Entity(key=key)
    row.update({"type": "form", "form_type": source.form_type,
                "hash": short_hash(key.to_legacy_urlsafe().decode()), "name": "Copy of " + name.strip()})
    copied = Entities.FORM(row)
    copied._form_save_guard = (key, None)
    copied._form_additional_guards = [(source.key, ExactEntityState(deepcopy(dict(source.db))))]
    copied.set_schema(schema)
    commit_started = False
    try:
        image_urls = _stage_copy_content(copied, source, html, images)
        plan = plan_mutation(MutationOperation.SAVE, copied, registry=Entities)
        copied.db["form_draft_receipt"] = json.dumps({
            "id": save_id, "digest": digest, "version": copied.version,
            "baseline": draft_baseline(copied), "image_urls": image_urls,
        })
        commit_started = True
        outcome = execute_mutation(plan)
    except exceptions.MutationConflict as error:
        cleanup_rejected_attempt(copied)
        existing = cast("Form | None", Entities.fetch_one(key, request=Fetch.direct()))
        if existing is not None:
            return copy_form_draft(source, draft, baseline, save_id, actor, images=images)
        raise FormDraftConflict("The source Form changed while copying. Your draft is preserved.") from error
    except Exception:
        if not commit_started:
            cleanup_rejected_attempt(copied)
        raise
    return {**_saved_response(copied, image_urls, post_commit_complete=outcome.post_commit_complete),
            "form_key": copied.urlsafe_key}
