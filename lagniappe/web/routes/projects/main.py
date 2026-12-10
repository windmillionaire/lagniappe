from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue
    from google.cloud.datastore import Key
    from lagniappe.core.entities import types as models
    from lagniappe.web.auth import EntityContext
    from typing import Unpack
    from werkzeug.datastructures import MultiDict

from lagniappe.core.entities.project import ProjectData
from lagniappe.core.entities.model_task import ModelTaskData

from flask import abort, jsonify, request

from lagniappe.core.entities import Entities
from lagniappe.core.tools import filters
from lagniappe.core.tools.exports import (
    export_document_html,
    export_document_markdown,
    safe_export_filename,
)
from lagniappe.core.tools.ai import project as ai_project
from lagniappe.core.tools.database import utility as database_utility
from lagniappe.core.tools.deferred_jobs.locks import (
    DOCUMENT_AI_LOCK_SCOPE,
    deferred_job_lock_key,
)
from lagniappe.core.tools.polling.projections import channel_paths
from lagniappe.core.definitions import (
    AI,
    Action,
    MutationIntent,
    Resource,
)
from lagniappe.core import exceptions
from lagniappe.web.auth import permission, require_ai_access
from lagniappe.web import deferred_document_ai
from lagniappe.web import responses

from . import projects


def _project_view_context_keys() -> tuple[Key, ...]:
    """Preload deterministic Project document-AI lock and tasks revision in auth batch."""
    key = (request.view_args or {}).get("key")
    keys: list[Key] = []
    if isinstance(key, str) and key:
        lock_key = deferred_job_lock_key(key, DOCUMENT_AI_LOCK_SCOPE)
        if lock_key is not None:
            keys.append(lock_key)
    keys.extend(database_utility.site_fingerprint_keys(channel_paths("tasks")).values())
    return tuple(dict.fromkeys(keys))


def _project_view_fingerprint(project, _user):
    doc_ai = deferred_document_ai.document_ai_fingerprint(project)
    return f"{project.fingerprint}:{doc_ai}" if doc_ai else project.fingerprint


@projects.route("/<key>", methods=["GET"])
@permission(
    Resource.PROJECT,
    Action.VIEW,
    fingerprint=_project_view_fingerprint,
    context_keys=_project_view_context_keys,
)
def view(
    key: str, **kwargs: Unpack[EntityContext[models.Project]]
) -> ResponseReturnValue:
    project = kwargs["entity"]
    if not isinstance(project, Entities.PROJECT):
        abort(404)
    filters.FilterCache(project).update()

    return responses.project_view(project)


@projects.route("/<key>/document/export", methods=["GET"])
@permission(Resource.PROJECT, Action.VIEW, no_store=True)
def export_document(
    key: str, **kwargs: Unpack[EntityContext[models.Project]]
) -> ResponseReturnValue:
    project = kwargs["entity"]
    if not isinstance(project, Entities.PROJECT):
        abort(404)
    fmt = (request.args.get("format") or "md").strip().lower()
    if fmt in {"md", "markdown"}:
        content = export_document_markdown(project)
        ext, media_type = "md", "text/markdown"
    elif fmt == "html":
        content = export_document_html(project)
        ext, media_type = "html", "text/html"
    else:
        return responses.bad_request("format must be 'md' or 'html'")

    if content is None:
        return responses.not_found("Document not found")

    filename = safe_export_filename(project.name, ext, default="document")
    return responses.document_export(content, filename, media_type=media_type)


@projects.route("/<key>/info/replace", methods=["GET"])
@permission(Resource.PROJECT, Action.VIEW)
def info(
    key: str, **kwargs: Unpack[EntityContext[models.Project]]
) -> ResponseReturnValue:
    return responses.project_info(kwargs["entity"])


def create_update_data(form: MultiDict[str, str]) -> ProjectData:
    return {
        "name": form.get("name"),
        "description": form.get("description"),
    }


@projects.route("<key>/update", methods=["PUT"])
@permission(Resource.PROJECT, Action.EDIT)
def update(
    key: str, **kwargs: Unpack[EntityContext[models.Project]]
) -> ResponseReturnValue:
    project = kwargs["entity"]

    update_data = create_update_data(request.form)
    project.update(update_data)

    Entities.save(project, *project.model_tasks)

    return responses.project_info(project)


@projects.route("/<key>/patch", methods=["PATCH"])
@permission(Resource.PROJECT, Action.EDIT)
def patch(
    key: str, **kwargs: Unpack[EntityContext[models.Project]]
) -> ResponseReturnValue:
    project = kwargs["entity"]
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return responses.bad_request("Invalid project patch payload")

    schema_id = payload.get("schema_id")
    value = payload.get("value")

    data: ProjectData
    if schema_id == "name":
        data = {
            "name": str(value) if value is not None else "",
            "description": project.description,
        }
    elif schema_id == "description":
        data = {
            "name": project.name,
            "description": str(value) if value is not None else "",
        }
    else:
        return responses.bad_request(f"Unsupported project field '{schema_id}'")

    try:
        project.update(data)
    except exceptions.ValidationError as error:
        return responses.error(str(error))

    Entities.save(project, *project.model_tasks)

    return responses.entity_response(
        (
            jsonify(
                {
                    "name": project.name,
                    "description": project.description or "",
                    "fingerprint": project.fingerprint,
                }
            ),
            200,
        ),
        project,
        *project.model_tasks,
    )


class _GeneratedForm(TypedDict):
    name: str | None
    schema: object
    form_type: str


class _GeneratedModelTask(ModelTaskData, total=False):
    form_data: _GeneratedForm


class _GeneratedProject(ProjectData):
    model_tasks: list[_GeneratedModelTask]


def _create_project(generated_data: ai_project.GeneratedProject) -> _GeneratedProject:
    project_data: _GeneratedProject = {
        "name": generated_data.get("project_name"),
        "description": generated_data.get("project_description"),
        "model_tasks": [],
    }

    for model_task in generated_data.get("model_tasks"):
        new_model_task_data: _GeneratedModelTask = {
            "name": model_task.get("name"),
        }
        project_data["model_tasks"].append(new_model_task_data)

        if model_task.get("form_schema"):
            new_model_task_data["form_data"] = {
                "name": model_task.get("name"),
                "schema": model_task.get("form_schema"),
                "form_type": "task",
            }

    return project_data


@projects.route("/create", methods=["POST"])
@permission(Resource.PROJECTS, Action.CREATE)
def create() -> ResponseReturnValue:
    generate = request.form.get("generate")
    if request.form.get("role") == "explain" or request.form.get("explain"):
        return responses.error("Initial Prompt is no longer available.")

    if generate:
        require_ai_access(AI.CREATE)
        prompt = ai_project.project_creation_prompt(request.form.get("user_description") or "")
        try:
            generated_data = ai_project.generate_project(prompt)
        except (exceptions.AIException, Exception) as e:
            return responses.error(str(e), exception=e)

        project_data = _create_project(generated_data)
        new_project = Entities.PROJECT.create(project_data)
        new_project.ai_generated = True

        for model_task in project_data.get("model_tasks") or []:
            new_model_task = Entities.MODEL_TASK.create(new_project, model_task)
            new_project.add_mutation_intents(
                MutationIntent.standard(
                    new_model_task,
                    reason="generated-project-model-task",
                )
            )
            if form_data := model_task.get("form_data"):
                form = Entities.FORM.create(
                    {
                        "name": form_data.get("name"),
                        "form-type": form_data["form_type"],
                    }
                )
                form.properties.schema.validate_ai(form_data.get("schema"))
                new_model_task.form = form
                new_project.add_mutation_intents(
                    MutationIntent.standard(
                        form,
                        reason="generated-project-model-task-form",
                    )
                )

    else:
        new_project = Entities.PROJECT.create(create_update_data(request.form))

    new_project.save()

    return responses.new_project(new_project)


@projects.route("<key>/delete", methods=["DELETE"])
@permission(Resource.PROJECT, Action.DELETE)
def delete(
    key: str, **kwargs: Unpack[EntityContext[models.Project]]
) -> ResponseReturnValue:
    project = kwargs["entity"]
    if not project:
        return responses.not_found("project not found")

    Entities.delete(project)

    return responses.ok()
