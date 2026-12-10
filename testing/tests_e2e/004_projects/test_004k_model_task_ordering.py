"""Project model-order controls save without replacing open editor state."""

from uuid import uuid4

import pytest
from playwright.sync_api import expect

from lagniappe.core.definitions import Fetch
from lagniappe.core.entities import Entities
from testing.definitions import Forms, SubmissionFields
from testing.definitions.project_definitions import ProjectDefinition
from testing.resources.project import Project
from testing.utility.network import expect_successful_response

pytestmark = pytest.mark.e2e


def _ordered_project(owner):
    project = Project(definition=ProjectDefinition(
        name=f"Model ordering {uuid4().hex[:8]}", description="Preserve Project description",
    ))
    project.user = owner
    project.create()
    form = Forms.test_alternate_task_form.get(owner)
    models = [Entities.MODEL_TASK.create(project.entity, {
        "name": name, "form": form.entity if name == "Beta" else None,
    }) for name in ("Alpha", "Beta", "Gamma")]
    Entities.save(*models)
    return project, models, form


# @template projects/model_tasks.html::model_task_list
# @template projects/model_tasks.html::model_task
def test_model_task_arrows_preserve_open_edits_and_saved_order(get_admin):
    owner = get_admin()
    project, models, form = _ordered_project(owner)
    owner.go(project)
    expect(owner.locate("[data-widget='ModelTaskList']")).to_have_attribute("loaded", "")
    rows = owner.locate("[data-widget='ModelTaskList'] > li[lp-entity]")
    titles = rows.locator("[data-role='header'] [data-role='title']")
    expect(titles).to_have_text(["Alpha", "Beta", "Gamma"])
    expect(rows.get_by_role("button", name="Move Alpha up", exact=True)).to_be_disabled()
    expect(rows.get_by_role("button", name="Move Gamma down", exact=True)).to_be_disabled()

    beta = owner.locate(f"li[data-key='{models[1].urlsafe_key}']")
    beta.locator("[data-role='header'] [data-role='title']").click(
        position={"x": 4, "y": 4}
    )
    expect(beta.locator("[data-widget='ModelTaskInfo']")).to_be_visible()
    name = SubmissionFields.INPUT.get("name", submission_value="Beta")
    assert name.verify_submission_value(beta.locator("[data-widget='ModelTaskInfo']"))
    name.value = "Unsaved Beta name"
    draft = beta.locator("[data-widget='ModelTaskInfo'] input[name='name']")
    with expect_successful_response(owner.page, method="PUT", path=f"/projects/{project.key}/reorder-models"):
        rows.get_by_role("button", name="Move Alpha down", exact=True).click()
    expect(titles).to_have_text(["Beta", "Alpha", "Gamma"])
    expect(draft).to_have_value("Unsaved Beta name")
    expect(beta.get_by_role("button", name="Move Beta up", exact=True, include_hidden=True)).to_be_disabled()
    with expect_successful_response(owner.page, method="PUT", path=f"/projects/{project.key}/reorder-models"):
        rows.get_by_role("button", name="Move Alpha down", exact=True).click()
    expect(titles).to_have_text(["Beta", "Gamma", "Alpha"])
    expect(draft).to_have_value("Unsaved Beta name")

    owner.go(project)
    expect(titles).to_have_text(["Beta", "Gamma", "Alpha"])
    expect(rows.get_by_role("button", name="Move Alpha down", exact=True)).to_be_disabled()
    saved = Entities.fetch_one(models[1].key, request=Fetch.direct())
    assert saved.name == "Beta"
    assert saved.form.key == form.entity.key
    assert Entities.fetch_one(project.entity.key, request=Fetch.root()).description == "Preserve Project description"
