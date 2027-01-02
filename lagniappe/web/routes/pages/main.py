from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue
    from google.cloud.datastore import Key
    from lagniappe.core.entities.page import PageData
    from lagniappe.core.entities.entity import Entity
    from werkzeug.datastructures import MultiDict
    from lagniappe.core.entities import types as models
    from lagniappe.web.auth import EntityContext
    from typing import Unpack

from flask import abort, g, redirect, request, url_for
from flask_login import current_user

from lagniappe import CONFIG
from lagniappe.core import exceptions
from lagniappe.core.exceptions import ValidationError
from lagniappe.core.properties.base_property import Property
from lagniappe.core.entities import Entities
from lagniappe.core.definitions.asset import ImageAsset
from lagniappe.core.definitions import AI
from lagniappe.core.tools.database import assets as database_assets
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import site as site_database
from lagniappe.core.tools.deferred_jobs.locks import (
    AUTOFILL_FORM_LOCK_SCOPE,
    DOCUMENT_AI_LOCK_SCOPE,
    deferred_job_lock_key,
)
from lagniappe.core.tools.site import public_documents, public_files
from lagniappe.core.tools.auth.references import (
    SubmittedReferenceResolver,
    UNAVAILABLE_REFERENCE_ERROR,
)
from lagniappe.core.tools.polling.forms import is_form_field, offline_replay_conflicts
from lagniappe.core.tools.forms import review as form_review
from lagniappe.core.definitions import Action, Fetch, Resource
from lagniappe.web.auth import (
    authenticated_user,
    abort_public_user_action,
    logged_in,
    permission,
    require_ai_access,
)
from lagniappe.web.ai_display import auto_execute_site_enabled
from lagniappe.web import responses
from lagniappe.web import public_visibility
from lagniappe.web import direct_uploads
from lagniappe.web import deferred_autofill
from lagniappe.web import deferred_document_ai
from lagniappe.web import experiments

from . import pages


def _is_public_users_own_page(page):
    return bool(
        getattr(current_user, "is_public", False)
        and getattr(getattr(current_user, "page", None), "key", None) == page.key
    )


def _load_page_settings_relations(page, *, restrictions=False):
    """Attach the group relations rendered by Page settings at the route boundary."""
    is_own_page = getattr(getattr(current_user, "page", None), "key", None) == page.key
    entities = [page.form] if restrictions and not is_own_page and page.form else []
    if page.user and current_user.is_admin and not is_own_page:
        entities.append(page.user)
    if entities:
        Entities.fetch(*entities, request=Fetch.direct())
    return page


def _page_view_fingerprint(page, user):
    """Empty-notes discovery changes initial HTML, not the Page's content revision."""
    doc_ai = deferred_document_ai.document_ai_fingerprint(page)
    base = f"{deferred_autofill.form_fingerprint(page, user)}:{int(page.has_notes)}:{doc_ai}"
    if getattr(page, "user", None):
        user_auth = getattr(page.user, "authorization_fingerprint", "")
        return f"{base}:{int(auto_execute_site_enabled())}:{user_auth}"
    return base


def _user_settings_fingerprint(page, user):
    user_auth = (
        getattr(page.user, "authorization_fingerprint", "")
        if getattr(page, "user", None)
        else ""
    )
    base = f"{page.fingerprint}:{int(auto_execute_site_enabled())}"
    return f"{base}:{user_auth}" if user_auth else base


def _page_view_context_keys() -> tuple[Key, ...]:
    """Preload deterministic Page lock and site settings in the auth root batch."""
    key = (request.view_args or {}).get("key")
    keys: list[Key] = []
    if isinstance(key, str) and key:
        for scope in (DOCUMENT_AI_LOCK_SCOPE, AUTOFILL_FORM_LOCK_SCOPE):
            lock_key = deferred_job_lock_key(key, scope)
            if lock_key is not None:
                keys.append(lock_key)
    if CONFIG.AI_ENABLED or CONFIG.EXTERNAL_AI_ENABLED:
        keys.append(site_database.key("ai"))
    return tuple(dict.fromkeys(keys))


def _page_info_context_keys() -> tuple[Key, ...]:
    key = (request.view_args or {}).get("key")
    if isinstance(key, str) and key:
        lock_key = deferred_job_lock_key(key, AUTOFILL_FORM_LOCK_SCOPE)
        if lock_key is not None:
            return (lock_key,)
    return ()


def _user_settings_context_keys() -> tuple[Key, ...]:
    if CONFIG.AI_ENABLED or CONFIG.EXTERNAL_AI_ENABLED:
        return (site_database.key("ai"),)
    return ()


@pages.route("<key>", methods=["GET"])
@permission(
    Resource.PAGE,
    Action.VIEW,
    fingerprint=_page_view_fingerprint,
    context_keys=_page_view_context_keys,
)
def view(key: str, **kwargs: Unpack[EntityContext[models.Page]]) -> ResponseReturnValue:
    page = _load_page_settings_relations(
        kwargs["entity"],
        restrictions=Resource.USER.allowed(Action.PERMISSIONS),
    )
    if (
        page.is_public
        and isinstance(page, Entities.PAGE)
        and not getattr(page, "_testing", False)
        and not page.db.get("public_id")
        and page.key is not None
    ):
        _ = page.public_id
        Entities.save(page)

    return responses.page(page)


@pages.route("/<key>/document/export", methods=["GET"])
@permission(Resource.PAGE, Action.VIEW, no_store=True)
def export_document(
    key: str, **kwargs: Unpack[EntityContext[models.Page]]
) -> ResponseReturnValue:
    return responses.exported_document_response(
        kwargs["entity"], request.args.get("format")
    )


@pages.route("<key>/info/replace", methods=["GET"])
@permission(
    Resource.PAGE,
    Action.VIEW,
    fingerprint=deferred_autofill.form_fingerprint,
    context_keys=_page_info_context_keys,
)
def info(key: str, **kwargs: Unpack[EntityContext[models.Page]]) -> ResponseReturnValue:
    page = kwargs["entity"]
    return responses.page_info(page)


@pages.route("<key>/user-settings/replace", methods=["GET"])
@permission(
    Resource.PAGE,
    Action.VIEW,
    fingerprint=_user_settings_fingerprint,
    context_keys=_user_settings_context_keys,
)
def user_settings(
    key: str, **kwargs: Unpack[EntityContext[models.Page]]
) -> ResponseReturnValue:
    page = kwargs["entity"]
    is_own_page = getattr(getattr(current_user, "page", None), "key", None) == page.key
    if not page.user or not (is_own_page or Resource.USER.allowed(Action.PERMISSIONS)):
        abort(403)
    _load_page_settings_relations(
        page, restrictions=Resource.USER.allowed(Action.PERMISSIONS)
    )
    return responses.user_settings(page)


@pages.route("<key>/permissions/replace", methods=["GET"])
@permission(Resource.PAGE, Action.PERMISSIONS)
def permissions(
    key: str, **kwargs: Unpack[EntityContext[models.Page]]
) -> ResponseReturnValue:
    page = _load_page_settings_relations(kwargs["entity"], restrictions=True)
    return responses.page_permissions(page)


@pages.route("<key>/document-settings/replace", methods=["GET"])
@permission(
    Resource.PAGE,
    Action.PUBLISH,
    context_keys=public_visibility.public_pages_context_keys,
)
def document_settings(
    key: str, **kwargs: Unpack[EntityContext[models.Page]]
) -> ResponseReturnValue:
    return responses.page_document_settings(kwargs["entity"])


@pages.route("<key>/tasks", methods=["GET"])
@permission(
    Resource.PAGE, Action.VIEW,
    fingerprint=deferred_autofill.page_tasks_fingerprint,
    context_keys=experiments.task_list_context_keys,
)
def tasks(
    key: str, **kwargs: Unpack[EntityContext[models.Page]]
) -> ResponseReturnValue:
    page = kwargs["entity"]
    if not g.get("task_list_prepared"):
        # Range/login invalidation may require a body after a matching ETag.
        deferred_autofill.prepare_form_states(page.tasks, authenticated_user())
    response = responses.page_tasks(page)
    deferred_autofill.finish_task_list_validation(page)
    return response


@pages.route("<key>/files", methods=["GET"])
@permission(Resource.PAGE, Action.VIEW)
def files(
    key: str, **kwargs: Unpack[EntityContext[models.Page]]
) -> ResponseReturnValue:
    page = kwargs["entity"]
    if _is_public_users_own_page(page):
        abort_public_user_action()

    return responses.page_files(page)


def _page_data(
    form: MultiDict[str, str], page: models.Page | None = None, category: models.Category | None = None,
) -> PageData:
    """Resolve form data into a dict suitable for Page.create() or Page.update()."""
    entities: list[Entity | str | None] = [page, category]
    # A user-Page save also persists its owning User, whose requirements use
    # groups, while Page.update() registers forms with the reserved Users model.
    # Make both entities direct roots without widening every Page update to a
    # nested fetch.
    if page and isinstance(page.model, Entities.USERS):
        entities.extend((page.model, page.user))
    for e in ["model", "group", "reassign-page"]:
        entities.extend(form.getlist(e))
    loaded = {
        e.urlsafe_key: e for e in Entities.fetch(*entities, request=Fetch.direct())
    }

    category_keys = form.getlist("category")
    form_key = form.get("form")
    resolver = SubmittedReferenceResolver(
        authenticated_user(),
        *category_keys,
        form_key,
    )
    current_categories = list(page.categories) if page else []
    categories = resolver.many(
        category_keys,
        expected=Entities.CATEGORY,
        action=Action.VIEW,
        existing=current_categories,
    )
    selected_category_keys = {selected.key for selected in categories}
    categories.extend(
        current
        for current in current_categories
        if current.key not in selected_category_keys
        and not current.allowed(Action.VIEW, user=current_user)
    )
    current_form = page.form if page else None
    selected_form = resolver.one(
        form_key,
        expected=Entities.FORM,
        action=Action.VIEW,
        existing=current_form,
        predicate=lambda candidate: candidate.form_type == "page",
    )
    if not form_key and current_form and not current_form.allowed(
        Action.VIEW, user=current_user
    ):
        selected_form = current_form
    if (
        page is not None
        and selected_form is not None
        and getattr(selected_form, "key", None) != getattr(current_form, "key", None)
        and selected_form.properties.restricted_to.stored
        and (page.is_public or _page_has_public_files(page))
    ):
        raise ValidationError(
            "This page or one of its files is public. Make them private before attaching a restricted form."
        )

    model = loaded.get(category.urlsafe_key) if category else None
    page_data: PageData = {
        "name": form.get("name") if "name" in form else (page.name if page else None),
        "description": (
            form.get("description")
            if "description" in form
            else (page.description if page else None)
        ),
        "email": form.get("email"),
        "categories": categories,
        "form": selected_form,
        "model": model if isinstance(model, Entities.CATEGORY) else None,
        "groups": [group for k in form.getlist("group") if isinstance(group := loaded.get(k), Entities.USER_GROUP)],
    }
    if "reassign-page" in form:
        replacement = loaded.get(form.get("reassign-page") or "")
        page_data["reassign-page"] = replacement if isinstance(replacement, Entities.PAGE) else None
    if "remove-user" in form:
        page_data["remove-user"] = form.get("remove-user") == "true"
    if "ai_access" in form:
        page_data["ai_access"] = form.get("ai_access")
    if "notification_email_mode" in form:
        page_data["notification_email_mode"] = form.get("notification_email_mode")
    category_keys = ("collaboration", "tasks", "ai")
    if any(f"notification_email_cat_{cat}" in form for cat in category_keys):
        page_data["notification_email_categories"] = {
            cat: form.get(f"notification_email_cat_{cat}") == "true"
            for cat in category_keys
        }
    if "allow_site_email" in form:
        page_data["allow_site_email"] = form.get("allow_site_email") == "true"
    if "allow_auto_execute" in form:
        page_data["allow_auto_execute"] = form.get("allow_auto_execute") == "true"
    for toggle in ("allow_messages_and_mentions", "allow_task_assignments"):
        if toggle in form:
            page_data[toggle] = form.get(toggle) == "true"

    return page_data


def _page_form_submission_response(page):
    return responses.form_submission(page)


# @scaffolding testing/resources/page.py::Page.submit_and_verify_submission
def _apply_page_submission(page, form):
    page.form_submission(form, actor=current_user)


def _apply_page_metadata_update(page, page_data, user=None):
    page.update(page_data)
    if page.user:
        page.update_user(page_data, user=user)


def _apply_user_settings_update(page, page_data, user=None):
    if not page.user:
        return
    page.name = page_data.get("name")
    page.update_user(page_data, user=user)


@pages.route("<key>/update", methods=["PUT", "GET"])
@permission(Resource.PAGE, Action.VIEW, fingerprint=deferred_autofill.form_fingerprint)
def update(
    key: str, **kwargs: Unpack[EntityContext[models.Page]]
) -> ResponseReturnValue:
    page = kwargs["entity"]

    if request.method == "GET":
        if request.values.get("form"):
            try:
                page.form = SubmittedReferenceResolver(
                    authenticated_user(),
                    request.values.get("form"),
                ).one(
                    request.values.get("form"),
                    expected=Entities.FORM,
                    action=Action.VIEW,
                    predicate=lambda candidate: candidate.form_type == "page",
                    required=True,
                )
            except exceptions.ValidationError:
                abort(404)
        return _page_form_submission_response(page)
    elif not page.allowed(Action.EDIT):
        abort(403)

    if offline_replay_conflicts(page, request.form):
        return responses.page_info(
            page,
            conflict=True,
            conflict_kind="offline_fingerprint",
            status=409,
        )

    role = request.form.get("role")
    if role != "user-settings":
        if not form_review.stage_submission_guard(page, request.form):
            return deferred_autofill.conflict_response(page)
        locked = deferred_autofill.locked_response(page, request.form)
        if locked:
            return locked

    if role == "autofill-submit" and request.files.get("autofill-file"):
        return responses.error(
            "The autofill attachment was not uploaded. Try attaching it again."
        )

    image = page.get_asset("image")
    old_image = image.path if image else None

    try:
        page_data = _page_data(request.form, page=page)
    except exceptions.ValidationError as error:
        return responses.error(str(error))
    if role == "user-settings":
        if request.form.get("restrictions") == "true" and not page.allowed(
            Action.PERMISSIONS
        ):
            abort(403)
        previous_user = page.user
        try:
            if request.form.get("restrictions") == "true":
                _apply_page_access_restrictions(page, request.form)
            _apply_user_settings_update(page, page_data, user=current_user)
        except PermissionError:
            abort(403)
        except (exceptions.ValidationError, ValueError) as error:
            return responses.error(str(error))
        page.save()
        if not page.user:
            if (
                previous_user is not None
                and page_data.get("reassign-page") is not None
                and previous_user.page.key != page.key
            ):
                return responses.json_response({"redirect": previous_user.page.url})
            return responses.json_response({"reload": True})
        _load_page_settings_relations(
            page, restrictions=Resource.USER.allowed(Action.PERMISSIONS)
        )
        return responses.user_settings(page)

    if role == "explain" or request.form.get("explain"):
        return responses.error("Initial Prompt is no longer available.")

    if role == "autofill-submit":
        require_ai_access(AI.CREATE)
        if getattr(page_data.get("form"), "key", None) != getattr(page.form, "key", None):
            return responses.error("Save the form selection before running autofill.")
        draft = None
        if page.form:
            try:
                draft = page.preview_form_submission(request, actor=current_user)
            except exceptions.FormGenerationConflict as error:
                return deferred_autofill.conflict_response(
                    page, conflict_kind="generation", error=str(error)
                )
            except exceptions.ValidationError as error:
                return responses.error(str(error))
        target_context: dict[str, object] = {
            "name": page_data.get("name"),
            "description": page_data.get("description"),
        }
        return responses.entity_response(
            deferred_autofill.start_deferred_autofill(
                page,
                authenticated_user(),
                request.form,
                multipart_file=bool(request.files.get("autofill-file")),
                submission=draft["values"] if draft else None,
                prompt_submission=draft["ai_values"] if draft else None,
                target_context=target_context,
            ),
            page,
        )
    else:
        _apply_page_metadata_update(page, page_data, user=current_user)
        try:
            _apply_page_submission(page, request)
        except exceptions.FormGenerationConflict as error:
            return deferred_autofill.conflict_response(
                page, conflict_kind="generation", error=str(error)
            )
        except exceptions.ValidationError as error:
            return responses.error(str(error))

    commit_response = deferred_autofill.commit_form_update(
        page,
        authenticated_user(),
        request.form,
        offline_message="Offline page update synced.",
        response_entities=(page,),
    )
    if commit_response is not None:
        return commit_response

    image = page.get_asset("image")
    new_image = image.path if image else None

    if old_image != new_image:
        return responses.json_response({"reload": True})

    return responses.page_info(page)


@pages.route("<key>/update/direct-upload", methods=["POST"])
@permission(Resource.PAGE, Action.EDIT, expected=Entities.PAGE)
def update_direct(
    key: str, **kwargs: Unpack[EntityContext[models.Page]]
) -> ResponseReturnValue:
    upload_data = request.get_json(silent=True) or request.form
    if upload_data.get("input_name") == "autofill-file":
        require_ai_access(AI.CREATE)
    locked = deferred_autofill.locked_response(kwargs["entity"], upload_data)
    if locked:
        return locked
    return direct_uploads.direct_upload_response()


@pages.route("<key>/patch", methods=["PATCH"])
@permission(Resource.PAGE, Action.EDIT, expected=Entities.PAGE)
def patch(
    key: str, **kwargs: Unpack[EntityContext[models.Page]]
) -> ResponseReturnValue:
    page = kwargs["entity"]

    patch_data = request.json
    schema_id = patch_data["schema_id"]
    value = patch_data["value"]
    column = patch_data.get("column")

    if is_form_field(page, schema_id):
        locked = deferred_autofill.locked_response(page)
        if locked:
            return locked
        if str(patch_data.get("form_generation", "0")) != str(page.generation):
            return responses.error("The form fields changed. Reload this table before editing the value.")

    if schema_id in page.properties:
        field = page.properties[schema_id]
        if not isinstance(field, Property) or (
            not field.editable and schema_id != "description"
        ):
            return responses.error("Field cannot be edited")
        if schema_id == "name":
            cleaned_name = str(value or "").strip()
            if not cleaned_name:
                return responses.error("Page name cannot be empty.")
            value = cleaned_name
        if schema_id == "name" and page.user:
            try:
                page.update_user({"name": value}, user=current_user)
            except PermissionError:
                abort(403)
        try:
            field.value = value
        except exceptions.ValidationError as error:
            return responses.error(str(error))
    else:
        field = page.properties.submission.fields.get(schema_id)
        if not field or not field.editable:
            return responses.error("Field cannot be edited")
        try:
            page.validate_browser_submission_references(
                {schema_id: value},
                actor=current_user,
                normalized=True,
            )
            field = page.properties.submission.patch(schema_id, value)
            page.save_submission()
        except exceptions.ValidationError as error:
            return responses.error(str(error))

    page.save()

    return responses.entity_response(
        responses.cell(field, page, column=column),
        page,
        *page.page_list_owners,
    )


@pages.route("<key>/create", methods=["POST"])
@permission(Resource.CATEGORY, Action.EDIT, expected=Entities.CATEGORY)
def create(
    key: str, **kwargs: Unpack[EntityContext[models.Category]]
) -> ResponseReturnValue:
    """Create a page within a category. Key is the category key, not a page key."""
    category = kwargs["entity"]

    if not (request.form.get("name") or "").strip():
        return responses.error("Name this page before creating it.")

    try:
        create_data = _page_data(request.form, category=category)
        page = Entities.PAGE.create(create_data)
    except exceptions.ValidationError as error:
        return responses.error(str(error))
    role = request.form.get("role")

    if role == "explain" or request.form.get("explain"):
        return responses.error("Initial Prompt is no longer available.")

    if role == "autofill-submit":
        return responses.error(
            "Create the page first, then use Autofill on the page form."
        )

    page.save()

    return responses.entity_response(
        responses.rows(page, category.index()),
        category,
    )


@pages.route("create", methods=["POST"])
@logged_in
def create_from_home() -> ResponseReturnValue:
    """Create a page from the homepage, using a selected or default category."""
    if not current_user.properties.restrictions.category_edit_restrictions:
        abort(403)

    if not (request.form.get("name") or "").strip():
        return responses.error("Name this page before creating it.")

    category_key = request.form.get("category")
    if category_key:
        category = Entities.fetch_one(category_key, request=Fetch.direct())
        if not isinstance(category, Entities.CATEGORY):
            return responses.error("Choose a category before creating this page.")
        if not category.allowed(Action.EDIT, current_user):
            abort(403)
    else:
        category = Entities.CATEGORY.get_uncategorized_pages()
        if not category.allowed(Action.EDIT, current_user):
            return responses.error("Choose a category before creating this page.")

    try:
        create_data = _page_data(request.form, category=category)
    except exceptions.ValidationError as error:
        return responses.error(str(error))
    create_data["model"] = category
    create_data["categories"] = [
        c for c in create_data.get("categories", []) if c and c.key != category.key
    ]
    if not create_data.get("form") and category.form:
        if (
            category.form.form_type != "page"
            or not category.form.allowed(Action.VIEW, user=current_user)
        ):
            return responses.error(UNAVAILABLE_REFERENCE_ERROR)
        create_data["form"] = category.form

    page = Entities.PAGE.create(create_data)
    page.save()

    return responses.new_page(page)


@pages.route("<key>/delete", methods=["DELETE"])
@permission(Resource.PAGE, Action.DELETE, expected=Entities.PAGE)
def delete(
    key: str, **kwargs: Unpack[EntityContext[models.Page]]
) -> ResponseReturnValue:
    page = kwargs["entity"]
    if not page:
        return responses.error("page not found")

    categories = list(page.categories)
    editable_categories = [c for c in categories if c.allowed(Action.EDIT)]
    retained_categories = [c for c in categories if c not in editable_categories]

    for category in editable_categories:
        page.properties.categories.remove(category)

    if not retained_categories:
        Entities.delete(page)
        Entities.save(*categories)
    else:
        page.save()
        Entities.save(*editable_categories)

    return responses.ok()


def _delete_blob_quietly(blob_ref: tuple[str, str] | None) -> None:
    if not blob_ref:
        return
    path, visibility = blob_ref
    try:
        database_assets.delete_file(path, visibility)
    except Exception as error:
        exceptions.capture(
            error,
            context={"operation": "page-preview-blob-cleanup", "path": path},
        )


def _apply_page_visibility(
    page: models.Page,
    form,
    *,
    prepared_preview=None,
) -> public_visibility.VisibilityApplyResult[tuple[str, str]]:
    making_public = form.get("visibility") == "public"
    if making_public and bool(page.restricted_to):
        return public_visibility.VisibilityApplyResult(
            error=responses.error(
                "Restricted pages cannot be made public. Remove access restrictions first."
            )
        )
    old_slug = page.public_settings.get("slug")
    new_slug = old_slug
    staged_blob: tuple[str, str] | None = None
    replaced_blob: tuple[str, str] | None = None
    page.is_public = making_public
    if form.get("public-settings-present") == "true":
        remove_uploaded = form.get("remove-preview-image") == "true"
        preview = form.get("preview-image-asset") or None
        directory_category = form.get("directory-category") or None
        existing_preview_def = page.assets.get(
            public_documents.PAGE_PREVIEW_ASSET_NAME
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
            prepared_preview.seek(0)
            saved_asset = page.save_asset(
                prepared_preview,
                public_documents.PAGE_PREVIEW_ASSET_NAME,
                "image",
                visibility="private",
                isolated=True,
            )
            if saved_asset is None:
                return public_visibility.VisibilityApplyResult(
                    error=responses.error("Unable to save preview image."),
                    old_slug=old_slug,
                    new_slug=old_slug,
                )
            staged_blob = (saved_asset.path, saved_asset.visibility.value)
            if existing_preview_blob and existing_preview_blob[0] != saved_asset.path:
                replaced_blob = existing_preview_blob
            preview = public_documents.PAGE_PREVIEW_ASSET_REF
        elif remove_uploaded and existing_preview_blob:
            page.assets.pop(public_documents.PAGE_PREVIEW_ASSET_NAME, None)
            page.db["assets"] = json.dumps(page.assets)
            replaced_blob = existing_preview_blob
            if preview == public_documents.PAGE_PREVIEW_ASSET_REF:
                preview = None

        if preview:
            valid_images = {
                choice["name"]
                for choice in public_documents.page_preview_images(page)
            }
            if preview not in valid_images:
                _delete_blob_quietly(staged_blob)
                return public_visibility.VisibilityApplyResult(
                    error=responses.error(
                        "Preview image must belong to this page."
                    ),
                    old_slug=old_slug,
                    new_slug=old_slug,
                )
        valid_categories = {category.urlsafe_key for category in page.categories}
        if directory_category and directory_category not in valid_categories:
            _delete_blob_quietly(staged_blob)
            return public_visibility.VisibilityApplyResult(
                error=responses.error(
                    "Directory category must be attached to this page."
                ),
                old_slug=old_slug,
                new_slug=old_slug,
            )
        try:
            page.public_settings = public_visibility.build_public_settings_payload(
                form,
                existing_settings=page.public_settings,
                making_public=making_public,
                preview=preview,
                directory_category=directory_category,
            )
        except ValidationError as error:
            _delete_blob_quietly(staged_blob)
            return public_visibility.VisibilityApplyResult(
                error=responses.error(error),
                old_slug=old_slug,
                new_slug=old_slug,
            )
        new_slug = page.public_settings.get("slug")
    if page.is_public:
        _ = page.public_id
    return public_visibility.VisibilityApplyResult(
        old_slug=old_slug,
        new_slug=new_slug,
        staged_ref=staged_blob,
        replaced_ref=replaced_blob,
    )


@pages.route("<key>/visibility", methods=["GET", "PUT"])
@permission(
    Resource.PAGE,
    Action.PUBLISH,
    context_keys=public_visibility.public_pages_context_keys,
)
def visibility(
    key: str, **kwargs: Unpack[EntityContext[models.Page]]
) -> ResponseReturnValue:
    page = kwargs["entity"]
    if request.method == "GET":
        return responses.page_document_settings(page)

    raw_upload = request.files.get("preview-image-upload")
    prepared_preview = None
    if raw_upload is not None and getattr(raw_upload, "filename", ""):
        try:
            prepared_preview = public_files.prepare_file_preview_upload(raw_upload)
        except ValidationError as error:
            return responses.error(error)

    def _reload_page(current: models.Page) -> models.Page | None:
        # Concurrent document syncs advance `assets`; reload once before reporting conflict.
        fresh = Entities.fetch_one(current.key, request=Fetch.direct())
        return fresh if isinstance(fresh, Entities.PAGE) else None

    saved_page, error_response = public_visibility.save_visibility_with_slug_retry(
        page,
        entity_kind="page",
        apply_fn=lambda current: _apply_page_visibility(
            current, request.form, prepared_preview=prepared_preview
        ),
        reload_fn=_reload_page,
        conflict_message="This page changed while saving visibility settings. Please try again.",
        on_staged_cleanup=_delete_blob_quietly,
        on_replaced_cleanup=_delete_blob_quietly,
    )
    if error_response is not None:
        return error_response
    if saved_page is None:
        abort(404)
    return responses.page_document_settings(saved_page)


def _fetch_public_page(public_id: str) -> models.Page | None:
    candidates = Entities.fetch(
        *database_get.public_pages(public_id), request=Fetch.direct()
    )
    return next(
        (
            candidate
            for candidate in candidates
            if isinstance(candidate, Entities.PAGE)
            and candidate.is_public
            and not candidate.restricted_to
        ),
        None,
    )


@pages.route("public/<public_id>", methods=["GET"])
def public(public_id: str) -> ResponseReturnValue:
    page = _fetch_public_page(public_id)
    if not page:
        abort(404)

    slug = page.public_settings.get("slug")
    if slug:
        return redirect(url_for("home.public_slug", slug=slug), code=302)

    return responses.public_document(page)


@pages.route("public/<public_id>/preview", methods=["GET", "HEAD"])
def public_preview(public_id: str) -> ResponseReturnValue:
    page = _fetch_public_page(public_id)
    if not page:
        abort(404)
    resolved = public_documents.resolve_page_preview_image(page)
    if resolved is None:
        abort(404)
    return responses.public_binary_asset(resolved.asset, resolved.content_type)


@pages.route("public/<public_id>/images/<asset_name>", methods=["GET", "HEAD"])
def public_image(public_id: str, asset_name: str) -> ResponseReturnValue:
    page = _fetch_public_page(public_id)
    if not page:
        abort(404)

    asset_key = asset_name.split(".", 1)[0]
    asset = page.get_asset(asset_key)
    if not isinstance(asset, ImageAsset):
        abort(404)
    if asset_key not in public_documents.document_image_names(page):
        abort(404)

    return responses.public_binary_asset(asset, asset.content_type)


def _page_has_public_files(page) -> bool:
    for row in database_get.discoverable_file_rows():
        if row.get("type") != "file" or not row.get("active", True):
            continue
        if row.get("page") == page.key or row.get("task_page") == page.key:
            return True
    return False


def _apply_page_access_restrictions(page, form):
    admin_only = form.get("admin") in {"on", "true"}
    keys = [] if admin_only else form.getlist("group-key")
    groups = SubmittedReferenceResolver(authenticated_user(), *keys).many(
        keys, expected=Entities.USER_GROUP, action=Action.VIEW
    )
    if admin_only or groups:
        if page.is_public:
            raise ValidationError(
                "This page is public. Make it private before adding access restrictions."
            )
        if _page_has_public_files(page):
            raise ValidationError(
                "This page has public files. Make them private before adding access restrictions."
            )
    page.groups = groups
    page.properties.restricted_to.materialize(admin_only=admin_only)


@pages.route("<key>/view-access", methods=["GET", "PUT"])
@permission(Resource.PAGE, Action.PERMISSIONS, expected=Entities.PAGE)
def view_access(
    key: str, **kwargs: Unpack[EntityContext[models.Page]]
) -> ResponseReturnValue:
    page = kwargs["entity"]

    if request.method == "PUT":
        try:
            _apply_page_access_restrictions(page, request.form)
            page.save()
        except (exceptions.ValidationError, ValueError) as error:
            return responses.error(str(error))

    _load_page_settings_relations(page, restrictions=True)
    return responses.page_permissions(page)
