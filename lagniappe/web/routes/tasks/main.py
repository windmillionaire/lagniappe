from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from flask import Request
    from flask.typing import ResponseReturnValue
    from lagniappe.core.entities import types as models
    from lagniappe.core.entities.task import TaskData
    from lagniappe.web.auth import EntityContext
    from typing import Unpack

from flask import abort, g, make_response, render_template, request, get_template_attribute, url_for
from flask_login import current_user

from lagniappe.core import exceptions
from lagniappe.core.definitions import (
    AI,
    Action,
    Fetch,
    FetchReason,
    Resource,
)
from lagniappe.core.properties.home import normalize_task_scope
from lagniappe.core.properties.task_scheduling import ScheduleType
from lagniappe.core.properties.base_property import Property
from lagniappe.core.entities import Entities, index
from lagniappe.core.tools import dates
from lagniappe.core.properties.schema import SchemaFields
from lagniappe.core.tools.forms.definitions import history_groups, history_values_for
from lagniappe.core.tools.forms.history_series import build_task_history_series
from lagniappe.core.tools.database import task_history as task_history_db
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools import collaboration
from lagniappe.core.tools.auth.references import (
    SubmittedReferenceResolver,
    UNAVAILABLE_REFERENCE_ERROR,
)
from lagniappe.core.tools.tasks import combine as task_combine
from lagniappe.core.tools.tasks import scheduling
from lagniappe.core.tools.polling.forms import is_form_field, offline_replay_conflicts
from lagniappe.web.auth import (
    authenticated_user,
    load_route_entity,
    abort_public_user_action,
    logged_in,
    permission,
    require_ai_access,
)
from lagniappe.web.pagination import HistoryLinks, pagination_options
from lagniappe.web import responses
from lagniappe.web import direct_uploads
from lagniappe.web import deferred_autofill
from lagniappe.core.tools.forms import review as form_review

from ..pages.main import _load_page_settings_relations, _page_view_fingerprint
from . import attachments, tasks


def _ai_schedule_requested(form):
    schedule_type = form.get("schedule-type")
    return bool(
        form.get("periodic")
        or schedule_type in {"monthly", "yearly"}
        or (form.get("scheduled") and schedule_type not in {"daily", "weekly"})
    )


@tasks.route("/index", methods=["GET"])
@logged_in
def task_index() -> ResponseReturnValue:
    task_index = index.TaskIndex()

    return responses.index("tasks", task_index)


@tasks.route("/rows", methods=["GET"])
@logged_in
def rows() -> ResponseReturnValue:
    task_index = index.TaskIndex(undated=bool(request.values.get("undated")), **pagination_options())
    tasks = task_index.tasks

    return responses.rows(tasks, task_index)


@tasks.route("/<key>/replace", methods=["GET"])
@permission(Resource.TASK, Action.VIEW, fingerprint=deferred_autofill.form_fingerprint)
def get(key: str, **kwargs: Unpack[EntityContext[models.Task]]) -> ResponseReturnValue:
    task = load_route_entity(
        kwargs["entity"],
        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
    )

    return responses.page_task(task)


def _task_view_page(task: models.Task, user: models.User) -> models.Page | None:
    if not task.page:
        return None
    page = Entities.fetch_one(task.page, request=Fetch.direct())
    if not isinstance(page, Entities.PAGE):
        return None
    if not page.allowed(Action.VIEW, user) and task.is_assigned_to(user):
        page = Entities.fetch_one(user.page, request=Fetch.direct())
        if not isinstance(page, Entities.PAGE):
            return None
    return page


def _task_view_fingerprint(task: models.Task, user: models.User) -> str:
    task_fp = deferred_autofill.form_fingerprint(task, user)
    page = _task_view_page(task, user)
    if page is None:
        return f"{task_fp}:missing"
    g.task_view_page = page
    return f"{task_fp}:{_page_view_fingerprint(page, user)}"


@tasks.route("<key>", methods=["GET"])
@permission(Resource.TASK, Action.VIEW, fingerprint=_task_view_fingerprint)
def view(key: str, **kwargs: Unpack[EntityContext[models.Task]]) -> ResponseReturnValue:
    task = kwargs["entity"]
    page = g.pop("task_view_page", None)
    if not isinstance(page, Entities.PAGE):
        page = _task_view_page(task, authenticated_user())
    if not isinstance(page, Entities.PAGE):
        return responses.not_found("Page not found")

    _load_page_settings_relations(
        page, restrictions=Resource.USER.allowed(Action.PERMISSIONS)
    )
    return responses.page(page, focus_task=task)


@tasks.route("<key>/delete", methods=["DELETE"])
@permission(Resource.TASK, Action.DELETE, expected=Entities.TASK)
def delete(
    key: str, **kwargs: Unpack[EntityContext[models.Task]]
) -> ResponseReturnValue:
    task = load_route_entity(
        kwargs["entity"],
        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
    )

    Entities.delete(task)

    return responses.ok()


@tasks.route("<key>/move", methods=["PUT"])
@permission(Resource.TASK, Action.EDIT, expected=Entities.TASK)
def move(key: str, **kwargs: Unpack[EntityContext[models.Task]]) -> ResponseReturnValue:
    task = load_route_entity(
        kwargs["entity"],
        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
    )
    page_key = request.form.get("page")
    page = Entities.fetch_one(page_key, request=Fetch.direct()) if page_key else None

    if not isinstance(page, Entities.PAGE) or not page.allowed(Action.EDIT):
        return responses.error("Select a page you can edit")

    if task.page and task.page.key == page.key:
        return responses.error("Task is already on this page")

    task.page = page
    task.updated = True
    task.save()

    return responses.json_response({"reload": True})


@tasks.route("<key>/combine", methods=["GET", "PUT"])
@permission(Resource.TASK, Action.DELETE, expected=Entities.TASK, no_store=True)
def combine(
    key: str, **kwargs: Unpack[EntityContext[models.Task]]
) -> ResponseReturnValue:
    task = kwargs["entity"]
    page_key = request.args.get("page")
    page = Entities.fetch_one(page_key, request=Fetch.direct()) if page_key else None
    if not isinstance(page, Entities.PAGE) or not page.allowed(Action.VIEW):
        abort(404)

    if request.method == "GET":
        compatible = task_combine.compatible_tasks(task, page, authenticated_user())
        return responses.task_combine_form(task, compatible)

    try:
        result = task_combine.combine_tasks(
            task,
            request.form.getlist("task"),
            page,
            authenticated_user(),
        )
    except exceptions.MutationConflict as error:
        response = responses.error(str(error))
        response.status_code = 409
        return response
    except exceptions.ValidationError as error:
        return responses.error(str(error))

    return responses.task_combine_delta(result.main, result.removed, page)


def _task_base_data(request: Request) -> TaskData:
    return {
        "name": request.form.get("name"),
        "description": request.form.get("description"),
    }


def _public_task_tracking(task, project_key, model_key):
    if not getattr(current_user, "is_public", False):
        return None
    if project_key or model_key:
        abort_public_user_action()
    return (
        task.model if task else None,
        task.project if task else None,
    )


def _task_create_due_date_data(request):
    return request.form.get("due-date")


def _resolve_form_reference(
    resolver: SubmittedReferenceResolver,
    form_key: str | None,
    task: models.Task | None,
):
    current_form = task.form if task else None
    form = resolver.one(
        form_key,
        expected=Entities.FORM,
        action=Action.VIEW,
        existing=current_form,
        predicate=lambda selected: selected.form_type == "task",
    )
    if not form_key and current_form and not current_form.allowed(
        Action.VIEW, user=current_user
    ):
        form = current_form
    return form


def _resolve_tracking_references(
    resolver: SubmittedReferenceResolver,
    project_key: str | None,
    model_key: str | None,
    task: models.Task | None,
):
    public_tracking = _public_task_tracking(task, project_key, model_key)
    current_tracking = (task.model or task.project) if task else None

    def tracking_reference_valid(selected):
        if not isinstance(selected, Entities.MODEL_TASK) or not selected.form:
            return True
        return bool(
            selected.form.form_type == "task"
            and selected.form.allowed(Action.VIEW, user=current_user)
        )

    project_selection = resolver.one(
        project_key,
        expected=(Entities.PROJECT, Entities.MODEL_TASK),
        action=Action.VIEW,
        existing=[task.model, task.project] if task else None,
        predicate=tracking_reference_valid,
    )
    model_selection = resolver.one(
        model_key,
        expected=Entities.MODEL_TASK,
        action=Action.VIEW,
        existing=task.model if task else None,
        predicate=tracking_reference_valid,
    )
    model = (
        project_selection
        if isinstance(project_selection, Entities.MODEL_TASK)
        else model_selection
    )
    project = (
        project_selection
        if isinstance(project_selection, Entities.PROJECT)
        else model.project if model else None
    )
    if model_selection and model and model_selection.key != model.key:
        raise exceptions.ValidationError(UNAVAILABLE_REFERENCE_ERROR)
    model = model_selection or model
    if model and project and (
        not model.project or model.project.key != project.key
    ):
        raise exceptions.ValidationError(UNAVAILABLE_REFERENCE_ERROR)
    if (
        not model_key
        and not project_key
        and task is not None
        and current_tracking
        and not current_tracking.allowed(Action.VIEW, user=current_user)
    ):
        model = task.model
        project = task.project
    if public_tracking is not None:
        model, project = public_tracking
    return model, project


def _resolve_assignee_reference(
    resolver: SubmittedReferenceResolver,
    assignee_key: str | None,
    task: models.Task | None,
):
    current_assignee = task.assigned_to if task else None

    def assignee_authorized(selected):
        return bool(
            selected.user
            and collaboration.recipient_allowed(
                authenticated_user(),
                selected.user,
                channel="assign",
            )
        )

    assigned_to = resolver.one(
        assignee_key,
        expected=Entities.PAGE,
        existing=current_assignee,
        predicate=lambda selected: bool(selected.user),
        authorize=assignee_authorized,
    )
    if (
        not assignee_key
        and current_assignee
        and (
            not current_assignee.allowed(Action.VIEW, user=current_user)
            or not assignee_authorized(current_assignee)
        )
    ):
        assigned_to = current_assignee
    return assigned_to


def task_data(
    request: Request, page: models.Page, task: models.Task | None = None
) -> TaskData:
    """Resolve form data into a dict suitable for Task.create() or Task.update()."""
    assets = attachments.submitted_assets(request)
    asset_file_keys = attachments.file_keys(assets)
    if "page" in request.form:
        raise exceptions.ValidationError(UNAVAILABLE_REFERENCE_ERROR)

    form_key = request.form.get("form")
    assignee_key = request.form.get("assigned_to")
    project_key = request.form.get("project")
    model_key = request.form.get("model")
    resolver = SubmittedReferenceResolver(
        authenticated_user(),
        form_key,
        assignee_key,
        project_key,
        model_key,
        *asset_file_keys,
    )

    form = _resolve_form_reference(resolver, form_key, task)
    model, project = _resolve_tracking_references(resolver, project_key, model_key, task)
    assigned_to = _resolve_assignee_reference(resolver, assignee_key, task)

    task_data: TaskData = {
        **_task_base_data(request),
        "page": page,
        "task": None,
        "form": form,
        "model": model,
        "project": project,
        "assigned_to": assigned_to,
        "due_date": _task_create_due_date_data(request),
    }

    if assets is not None:
        task_data["asset_files"] = attachments.resolve_files(
            resolver, asset_file_keys, assets=assets, page=page, task=task
        )

    return task_data


def partial_task_data(
    request: Request, page: models.Page, task: models.Task, chip_field: str | None
) -> TaskData:
    """Resolve a single inline task chip update without clearing untouched fields."""
    if "page" in request.form:
        raise exceptions.ValidationError(UNAVAILABLE_REFERENCE_ERROR)

    if chip_field == "name":
        name = (request.form.get("name") or "").strip()
        if not name:
            raise exceptions.ValidationError("Task name is required.")
        return {"name": name}

    if chip_field == "description":
        return {"description": request.form.get("description") or ""}

    if chip_field == "schedule":
        return {"due_date": _task_create_due_date_data(request)}

    if chip_field == "form":
        form_key = request.form.get("form")
        resolver = SubmittedReferenceResolver(authenticated_user(), form_key)
        return {"form": _resolve_form_reference(resolver, form_key, task)}

    if chip_field == "project":
        project_key = request.form.get("project")
        model_key = request.form.get("model")
        include_form = "form" in request.form
        form_key = request.form.get("form") if include_form else None
        resolver = SubmittedReferenceResolver(
            authenticated_user(),
            project_key,
            model_key,
            form_key,
        )
        model, project = _resolve_tracking_references(
            resolver, project_key, model_key, task
        )
        result: TaskData = {"model": model, "project": project}
        if include_form:
            result["form"] = _resolve_form_reference(resolver, form_key, task)
        return result

    if chip_field == "assigned_to":
        assignee_key = request.form.get("assigned_to")
        resolver = SubmittedReferenceResolver(authenticated_user(), assignee_key)
        return {
            "assigned_to": _resolve_assignee_reference(resolver, assignee_key, task)
        }

    if chip_field == "files":
        assets = attachments.submitted_assets(request)
        if assets is None:
            raise exceptions.ValidationError("Attachments payload is required.")
        asset_file_keys = attachments.file_keys(assets)
        resolver = SubmittedReferenceResolver(authenticated_user(), *asset_file_keys)
        return {
            "asset_files": attachments.resolve_files(
                resolver, asset_file_keys, assets=assets, page=page, task=task
            )
        }

    raise exceptions.ValidationError("Invalid task field.")


def _should_submit_task_form(active, role, task):
    if "TaskForm" not in active:
        return False
    return not (role == "complete-toggle" and task.completed)


@tasks.route("<key>/update", methods=["PUT"])
@permission(Resource.TASK, Action.EDIT, expected=Entities.TASK)
def update(
    key: str, **kwargs: Unpack[EntityContext[models.Task]]
) -> ResponseReturnValue:
    task = load_route_entity(
        kwargs["entity"],
        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
    )

    if offline_replay_conflicts(task, request.form):
        return responses.page_task(
            task,
            conflict=True,
            conflict_kind="offline_fingerprint",
            status=409,
        )

    active = request.form.getlist("active")
    role = request.form.get("role")
    if role == "explain" or request.form.get("explain"):
        return responses.error("Initial Prompt is no longer available.")

    submitting_answers = (
        _should_submit_task_form(active, role, task)
        or role == "autofill-submit"
    )
    # Settings/completion also save the task row. Fence their loaded state so a
    # simultaneous AI commit cannot be replaced by that older row.
    baseline = request.form if submitting_answers else {"form-revision": task.autofill_revision}
    if not form_review.stage_submission_guard(task, baseline):
        return deferred_autofill.conflict_response(task)
    if submitting_answers:
        locked = deferred_autofill.locked_response(task, request.form)
        if locked:
            return locked

    if role == "autofill-submit" and request.files.get("autofill-file"):
        return responses.error(
            "The autofill attachment was not uploaded. Try attaching it again."
        )

    update_data = None
    partial_update = False
    update_schedule = False
    if "TaskChip" in active:
        try:
            page = task.page
            if page is None:
                return responses.error("The task page is no longer available.")
            chip_field = request.form.get("chip_field")
            update_data = partial_task_data(request, page, task, chip_field)
            partial_update = True
            update_schedule = chip_field == "schedule"
        except exceptions.ValidationError as error:
            return responses.error(str(error))
    elif "TaskSettings" in active:
        try:
            page = task.page
            if page is None:
                return responses.error("The task page is no longer available.")
            update_data = task_data(request, page, task)
            update_schedule = True
        except exceptions.ValidationError as error:
            return responses.error(str(error))

    autofill_requested = role == "autofill-submit"
    draft = None
    if autofill_requested:
        try:
            draft = task.preview_form_submission(request, actor=current_user)
        except exceptions.FormGenerationConflict as error:
            return deferred_autofill.conflict_response(
                task, conflict_kind="generation", error=str(error)
            )
        except exceptions.ValidationError as error:
            return responses.error(str(error))
    elif _should_submit_task_form(active, role, task):
        try:
            task.form_submission(request, actor=current_user)
        except exceptions.FormGenerationConflict as error:
            return deferred_autofill.conflict_response(
                task, conflict_kind="generation", error=str(error)
            )
        except exceptions.ValidationError as error:
            return responses.error(str(error))
        task.updated = True

    if update_data is not None:
        try:
            task.update(update_data, partial=partial_update)
        except exceptions.ValidationError as e:
            return responses.error(str(e))

        if update_schedule:
            if _ai_schedule_requested(request.form):
                require_ai_access(AI.CREATE)

            schedule = task.properties.schedule.update(request.form)
            if isinstance(schedule, ScheduleType) and schedule.generate:
                schedule.create()

            if isinstance(schedule, ScheduleType) and schedule.error:
                return responses.error(schedule.error)

    if role == "complete-toggle":
        try:
            if task.completed:
                task.uncomplete(
                    submission_source=request.form.get("completion_submission", "modified"),
                )
            else:
                task.complete()
        except (exceptions.TaskCompletionError, exceptions.ValidationError) as e:
            return responses.error(str(e))

    if autofill_requested and draft is not None:
        require_ai_access(AI.CREATE)
        return responses.entity_response(
            deferred_autofill.start_deferred_autofill(
                task,
                authenticated_user(),
                request.form,
                multipart_file=bool(request.files.get("autofill-file")),
                submission=draft["values"],
                prompt_submission=draft["ai_values"],
            ),
            task,
            task.page,
        )

    commit_response = deferred_autofill.commit_form_update(
        task,
        authenticated_user(),
        request.form,
        offline_message="Offline task update synced.",
        response_entities=(task, task.page),
    )
    if commit_response is not None:
        return commit_response

    return responses.page_task(task)


@tasks.route("<key>/update/direct-upload", methods=["POST"])
@permission(Resource.TASK, Action.EDIT, expected=Entities.TASK)
def update_direct(
    key: str, **kwargs: Unpack[EntityContext[models.Task]]
) -> ResponseReturnValue:
    upload_data = request.get_json(silent=True) or request.form
    if upload_data.get("input_name") == "autofill-file":
        require_ai_access(AI.CREATE)
    locked = deferred_autofill.locked_response(kwargs["entity"], upload_data)
    if locked:
        return locked
    return direct_uploads.direct_upload_response()


def _apply_requested_schedule(
    task: models.Task, form: Mapping[str, object]
) -> None:
    if _ai_schedule_requested(form):
        require_ai_access(AI.CREATE)

    schedule = task.properties.schedule.update(form)
    if isinstance(schedule, ScheduleType) and schedule.generate:
        schedule.create()

    if isinstance(schedule, ScheduleType) and schedule.error:
        raise exceptions.ValidationError(schedule.error)


@tasks.route("<key>/create", methods=["POST"])
@permission(Resource.PAGE, Action.EDIT, expected=Entities.PAGE)
def create(
    key: str, **kwargs: Unpack[EntityContext[models.Page]]
) -> ResponseReturnValue:
    """Create a task on a page. Key is the page key, not a task key."""
    page = kwargs["entity"]
    try:
        task = Entities.TASK.create(task_data(request, page))
    except exceptions.ValidationError as e:
        return responses.error(str(e))

    if request.form.get("explain") or request.form.get("role") == "explain":
        return responses.error("Initial Prompt is no longer available.")

    try:
        _apply_requested_schedule(task, request.form)
    except exceptions.ValidationError as e:
        return responses.error(str(e))

    task.save()
    task.updated = False

    return responses.page_task(task)


@tasks.route("<key>/personal", methods=["POST"])
@permission(Resource.PAGE, Action.EDIT, expected=Entities.PAGE)
def personal(
    key: str, **kwargs: Unpack[EntityContext[models.Page]]
) -> ResponseReturnValue:
    """Create a quick task on the current user's own page (from home)."""
    page = kwargs["entity"]
    if _ai_schedule_requested(request.form):
        require_ai_access(AI.CREATE)
    try:
        create_data = task_data(request, page)
        task = Entities.TASK.save_idempotent(
            create_data,
            actor=authenticated_user(),
            offline_id=request.form.get("offline-id"),
            prepare=lambda created: _apply_requested_schedule(created, request.form),
        )
    except exceptions.ValidationError as e:
        return responses.error(str(e))

    return _home_task_response(task, scope=request.form.get("scope"))


@tasks.route("<key>/archived-submission", methods=["GET"])
@permission(Resource.TASK, Action.VIEW, no_store=True)
def archived_submission(
    key: str, **kwargs: Unpack[EntityContext[models.Task]]
) -> ResponseReturnValue:
    task = kwargs["entity"]
    if not task.completed or task.form is not None or task.properties.form.key is None:
        abort(404)
    return responses.form_submission(task, archived=True)


HISTORY_PAGE_SIZE = 10


@tasks.route("<key>/history", methods=["GET"])
@permission(Resource.TASK, Action.VIEW, no_store=True)
def history(
    key: str, **kwargs: Unpack[EntityContext[models.Task]]
) -> ResponseReturnValue:
    task = kwargs["entity"]
    requested_page = request.args.get("page", 1, type=int) or 1
    links = HistoryLinks(current_user.urlsafe_key, task.urlsafe_key, HISTORY_PAGE_SIZE)
    records, info = task.history_page(
        page=requested_page, page_size=HISTORY_PAGE_SIZE,
        cursor=links.decode(requested_page, request.args.get("cursor")),
    )
    total, page, total_pages = info.total, info.page, info.total_pages
    groups = [
        {**group, "index": index.TaskHistoryIndex(entity=group["records"][0])}
        for group in history_groups(records)
    ]
    start = (page - 1) * HISTORY_PAGE_SIZE + 1 if total else 0
    end = min(page * HISTORY_PAGE_SIZE, total)
    pagination = {
        "page": page,
        "page_size": HISTORY_PAGE_SIZE,
        "total": total,
        "total_pages": total_pages,
        "start": start,
        "end": end,
        "prev_url": (
            url_for(
                "tasks.history", key=task.urlsafe_key, page=page - 1,
                cursor=links.encode(page - 1, info.previous),
            )
            if page > 1
            else None
        ),
        "next_url": (
            url_for(
                "tasks.history", key=task.urlsafe_key, page=page + 1,
                cursor=links.encode(page + 1, info.following),
            )
            if page < total_pages
            else None
        ),
    }
    template = get_template_attribute("tasks/history.html", "completion_history")
    expand_url = url_for("tasks.history_view", key=task.urlsafe_key)
    total_with_current = total + (1 if task.completed else 0)
    return template(
        groups,
        pagination=pagination,
        expand_url=expand_url,
        total_with_current=total_with_current,
    ), 200


@tasks.route("<key>/history/data", methods=["GET"])
@permission(Resource.TASK, Action.VIEW, no_store=True)
def history_data(
    key: str, **kwargs: Unpack[EntityContext[models.Task]]
) -> ResponseReturnValue:
    task = kwargs["entity"]
    requested_limit = request.args.get("limit", type=int)
    limit = (
        max(1, min(requested_limit, task_history_db.SERIES_MAX_LIMIT))
        if requested_limit is not None
        else task_history_db.SERIES_MAX_LIMIT
    )
    payload = build_task_history_series(
        task,
        limit=limit,
        user_timezone=str(dates.user_timezone()),
        can_edit=bool(task.allowed(Action.EDIT)),
    )
    etag = payload["etag"]
    g.NO_CACHE = False
    g.fingerprint = etag
    if request.if_none_match.contains(etag):
        response = make_response("", 304)
        response.headers["Cache-Control"] = "private, no-cache"
        return response
    response = make_response(responses.json_response(payload))
    response.headers["Cache-Control"] = "private, no-cache"
    return response


def _schedule_summary_label(schedule: object) -> str:
    if not isinstance(schedule, dict):
        return ""
    recurring = schedule.get("recurring")
    if isinstance(recurring, dict) and recurring.get("interval") and recurring.get("unit"):
        interval = int(recurring["interval"])
        unit = str(recurring["unit"])
        return f"Every {interval} {unit}{'s' if interval != 1 else ''} after completion"
    scheduled = schedule.get("scheduled")
    if isinstance(scheduled, dict):
        return str(scheduled.get("user_prompt") or scheduled.get("mode") or "").strip()
    periodic = schedule.get("periodic")
    if isinstance(periodic, dict):
        return str(periodic.get("user_prompt") or periodic.get("description") or "").strip()
    return ""


@tasks.route("<key>/history/view", methods=["GET"])
@permission(Resource.TASK, Action.VIEW, no_store=True)
def history_view(
    key: str, **kwargs: Unpack[EntityContext[models.Task]]
) -> ResponseReturnValue:
    task = load_route_entity(kwargs["entity"], request=Fetch.direct())
    page = task.page if getattr(task.properties.page, "is_set", False) else None
    project = task.project if getattr(task.properties.project, "is_set", False) else None
    schedule_summary = _schedule_summary_label(task.schedule)
    page_url = (
        url_for("pages.view", key=page.urlsafe_key, tab="tasks")
        if page is not None and page.urlsafe_key
        else None
    )
    project_url = (
        url_for("projects.view", key=project.urlsafe_key)
        if project is not None and project.urlsafe_key
        else None
    )
    return render_template(
        "tasks/history_view.html",
        task=task,
        page=page,
        page_url=page_url,
        project=project,
        project_url=project_url,
        schedule_summary=schedule_summary,
        can_edit=bool(task.allowed(Action.EDIT)),
        data_url=url_for("tasks.history_data", key=task.urlsafe_key),
        back_url=page_url or url_for("tasks.task_index"),
    )


@tasks.route("<key>/completion-details", methods=["GET"])
@permission(requested=Action.VIEW, no_store=True)
def completion_details(
    key: str, **kwargs: Unpack[EntityContext[models.Task | models.TaskHistory]]
) -> ResponseReturnValue:
    entity = Entities.fetch_one(kwargs["entity"], request=Fetch.direct())
    if not isinstance(entity, (Entities.TASK, Entities.TASK_HISTORY)) or (
        isinstance(entity, Entities.TASK) and not entity.completed
    ):
        abort(404)
    if isinstance(entity, Entities.TASK) and not entity.allowed(Action.EDIT):
        abort(403)
    return responses.form_submission(entity, original=isinstance(entity, Entities.TASK))


def _home_task_response(task, scope: str | None = None):
    normalized = normalize_task_scope(scope)
    due = task.properties.due_date.value
    if not task.completed and scheduling.task_in_home_scope(
        due, normalized, user=current_user
    ):
        return responses.home_task(task)

    return responses.home_task_removed(task)


@tasks.route("<key>/history/latest-submission", methods=["GET"])
@permission(Resource.TASK, Action.VIEW, no_store=True)
def latest_history_submission(
    key: str, **kwargs: Unpack[EntityContext[models.Task]]
) -> ResponseReturnValue:
    task = kwargs["entity"]
    histories = task.load_history(database_get.latest_task_history(task))
    history = histories[0] if histories else None
    field_id = request.args.get("field")
    schema = {field["id"]: field for field in task.submission_schema}
    if field_id is None:
        values = history.properties.submission.value if history else {}
        fields = [key for key, value in values.items()
                  if key in schema and value is not None and value != ""
                  and value != [] and value != {}
                  and schema[key]["type"] not in {"html", "signature", "status"}]
        return responses.json_response({"history_fields": fields})
    try:
        if not history:
            raise exceptions.ValidationError("This task has no saved answers to reuse.")
        values = history_values_for(task, history, field_id, zone=str(dates.user_timezone()))
        field = SchemaFields.create_field(schema[field_id], history)
        if field is None:
            raise exceptions.ValidationError("This field cannot be filled from history.")
        field.db_value = values[field_id]
        return responses.json_response({"latest_submission": {field_id: field.form_value}})
    except exceptions.ValidationError as error:
        return responses.json_response({"error": str(error)}, status=422)


@tasks.route("<key>/patch", methods=["PATCH"])
@permission(Resource.TASK, Action.EDIT, expected=Entities.TASK)
def patch(
    key: str, **kwargs: Unpack[EntityContext[models.Task]]
) -> ResponseReturnValue:
    task = load_route_entity(
        kwargs["entity"],
        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
    )

    task_data = request.json
    schema_id = task_data["schema_id"]
    value = task_data["value"]
    column = task_data.get("column")
    field = None

    if is_form_field(task, schema_id) or (schema_id == "completed" and task.form):
        locked = deferred_autofill.locked_response(task)
        if locked:
            return locked
        if str(task_data.get("form_generation", "0")) != str(task.generation):
            return responses.error("The form fields changed. Reload this table before editing the value.")

    if schema_id in task.properties:
        field = task.properties[schema_id]
        if not isinstance(field, Property) or not field.editable:
            return responses.error("Field cannot be edited")

        if schema_id == "completed":
            try:
                if value and not task.completed:
                    task.complete()
                elif not value and task.completed:
                    task.uncomplete(
                        submission_source=task_data.get("completion_submission", "modified"),
                    )
            except (exceptions.TaskCompletionError, exceptions.ValidationError) as e:
                return responses.error(str(e))
        else:
            try:
                field.value = value
            except exceptions.ValidationError as error:
                return responses.error(str(error))
    else:
        field = task.properties.submission.fields.get(schema_id)
        if not field:
            return responses.error("Field cannot be edited")
        if not field.editable:
            return responses.error("Field cannot be edited")
        try:
            task.validate_browser_submission_references(
                {schema_id: value},
                actor=current_user,
                normalized=True,
            )
            field = task.properties.submission.patch(schema_id, value)
            task.save_submission()
        except exceptions.ValidationError as error:
            return responses.error(str(error))

    task.save()

    return responses.entity_response(
        responses.cell(field, task, column=column),
        task,
        task.page,
    )


def _stale_occurrence() -> ResponseReturnValue:
    return responses.json_response(
        {
            "code": "stale_occurrence",
            "error": "This task changed. Refresh and check the current task before completing it.",
        },
        status=409,
    )


def _apply_due_date_restore(task: models.Task, form: Mapping[str, str]) -> None:
    restore_due = form.get("restoreDueDate", "").strip()
    restore_postponed = form.get("restorePostponedFrom", "").strip()
    task.due_date = restore_due or None
    if restore_postponed:
        task.db["postponed_from"] = (
            task.properties.due_date.set_utc_datetime(restore_postponed)
        )
    else:
        task.db.pop("postponed_from", None)


@tasks.route("/<key>/complete", methods=["PUT"])
@permission(Resource.TASK, Action.EDIT, expected=Entities.TASK)
def complete(
    key: str, **kwargs: Unpack[EntityContext[models.Task]]
) -> ResponseReturnValue:
    task = load_route_entity(
        kwargs["entity"],
        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
    )
    completed = request.form.get("completed") == "true"
    expected = request.form.get("expected_occurrence", "")
    operation_id = request.form.get("operation_id", "").strip()

    try:
        if completed:
            state = task.stage_completion_request(
                actor=authenticated_user(), operation_id=operation_id, expected_occurrence=expected
            )
            if state == "replay":
                return _home_task_response(task, scope=request.form.get("scope"))
            if state == "stale":
                return _stale_occurrence()
            if task.form:
                locked = deferred_autofill.locked_response(task, request.form)
                if locked:
                    return locked
            task.complete()
        else:
            task.uncomplete(
                submission_source=request.form.get("completion_submission", "modified"),
            )
            if request.form.get("restore") == "true":
                _apply_due_date_restore(task, request.form)
        task.save()
    except exceptions.MutationConflict as e:
        if completed and operation_id and expected:
            # Another request may have committed this operation after our read.
            current = Entities.fetch_one(
                task.key, request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS)
            )
            if not isinstance(current, Entities.TASK) or not current.allowed(Action.EDIT):
                abort(404)
            if current.completion_receipt == task.completion_receipt:
                return _home_task_response(current, scope=request.form.get("scope"))
            if current.fingerprint != expected:
                return _stale_occurrence()
        return responses.error(str(e))
    except (exceptions.TaskCompletionError, exceptions.ValidationError, ValueError) as e:
        return responses.error(str(e))

    return _home_task_response(task, scope=request.form.get("scope"))


@tasks.route("/<key>/change-due-date", methods=["PUT"])
@permission(Resource.TASK, Action.EDIT, expected=Entities.TASK)
def change_due_date(
    key: str, **kwargs: Unpack[EntityContext[models.Task]]
) -> ResponseReturnValue:
    task = load_route_entity(
        kwargs["entity"],
        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
    )

    if request.form.get("restore") == "true":
        try:
            _apply_due_date_restore(task, request.form)
        except ValueError as error:
            return responses.error(str(error))
    else:
        value = request.form.get("newDueDate")
        if value is None or value == "null":
            task.due_date = None
        else:
            task.postpone(value)

    task.save()

    return _home_task_response(task, scope=request.form.get("scope"))
