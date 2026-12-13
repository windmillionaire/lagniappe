"""
Tests for model task management within projects.

Tests the ModelInfo widget including opening, editing name, form attachment,
form removal, and deletion of model tasks.

Related Files:
    Application:
        - lagniappe/web/routes/projects/tasks.py: Model task routes (create, update, delete)
        - lagniappe/web/templates/projects/model_tasks.html: Model task templates
        - src/script/widgets/project.mjs: CreateModelTask, ModelTaskInfo widgets

    Core Entity:
        - lagniappe/core/entities/model_task.py: ModelTask entity

    Test Framework:
        - testing/definitions/model_tasks.py: ModelTasks enum with test definitions
        - testing/definitions/model_task_definitions.py: ModelTaskDefinition dataclass
        - testing/resources/model_task.py: ModelTask resource with interaction methods

Model Task Structure:
    Each model task in the list has:
    - Header (lp-show): Clickable to open ModelTaskInfo widget
    - Title (data-role='title'): Display name with adjacent Model task actions menu
    - Title menu (Model task actions): Export tasks CSV link and Delete confirmation trigger
    - ModelTaskInfo form (data-widget='ModelTaskInfo'): Edit form with name and form selector
    - Status section: Completed/In Progress buttons (filter links)

ModelTaskInfo Widget:
    When clicking a model task header, the ModelTaskInfo widget shows:
    - Name input: Edit the model task name
    - Form selector: Attach or change the associated task form
    - Update button: Save changes (spinner during submit)
    - Close button: Hide the edit form

See Also:
    - test_005a_projects.py: Project creation and model task creation tests
"""

from dataclasses import replace
import re
from uuid import uuid4

from playwright.sync_api import expect
from lagniappe.core.definitions import Fetch
from lagniappe.core.entities import Entities
from testing.definitions.form_definitions import FormDefinition
from testing.definitions.project_definitions import ProjectDefinition
from testing.resources.form import Form
from testing.resources.model_task import ModelTask

from testing.definitions import Forms, ModelTasks, SubmissionFields, Tasks
from testing.elements import FormSelect, Modal, SpinnerButtons
from testing.resources import Project, Task
from testing.utility.network import expect_successful_response
from testing.utility.polling import expect_poll_result


def test_click_model_opens_info(get_admin, get_user):
    user = get_admin()
    model_task = ModelTasks.test_create_model_task.get(user)
    user.go(model_task.project)

    info_form = model_task.open_info()
    name_field = SubmissionFields.INPUT.get(
        "name", submission_value=model_task.definition.name
    )
    assert name_field.verify_submission_value(info_form)
    expect(FormSelect(info_form).button).to_be_visible()

    model_task.close_info()
    expect(model_task.info_form).to_be_hidden()


def test_edit_model_task_name(get_admin, get_user):
    user = get_admin()
    model_task = ModelTasks.test_edit_model_task_name.get(user)
    user.go(model_task.project)

    info_form = model_task.open_info()
    new_name = "Updated Model Task Name"
    name = SubmissionFields.INPUT.get(
        "name", submission_value=model_task.definition.name
    )
    assert name.verify_submission_value(info_form)
    name.value = new_name

    with user.page.expect_response("**/update-model/**"):
        SpinnerButtons.UPDATE.click(info_form)

    assert SpinnerButtons.UPDATE_SUCCESS.successful(info_form)

    new_info_form = model_task.open_info()
    name = SubmissionFields.INPUT.get("name", submission_value=new_name)
    assert name.verify_submission_value(new_info_form)

    title = model_task.element.locator(model_task.TITLE)
    expect(title).to_contain_text(new_name)


def test_change_model_task_form(get_admin, get_user):
    user = get_admin()

    new_form = Forms.test_alternate_task_form.get(user)
    model_task = ModelTasks.test_change_model_task_form.get(user)
    user.go(model_task.project)
    info_form = model_task.open_info()

    FormSelect(info_form).contains(model_task.definition.form.value)

    FormSelect(info_form).select(new_form)

    with user.page.expect_response("**/update-model/**"):
        SpinnerButtons.UPDATE.click(info_form)

    assert SpinnerButtons.UPDATE_SUCCESS.successful(info_form)

    FormSelect(info_form).contains(new_form)


def test_delete_model_task_form(get_admin, get_user):
    user = get_admin()
    model_task = ModelTasks.test_delete_model_task_form.get(user)
    user.go(model_task.project)

    info_form = model_task.open_info()

    FormSelect(info_form).contains(model_task.definition.form.value)

    FormSelect(info_form).clear()

    with user.page.expect_response("**/update-model/**"):
        SpinnerButtons.UPDATE.click(info_form)

    expect(FormSelect(info_form).button).to_contain_text("Form")


def _status_filter_context(user):
    completed_task = Tasks.test_status_filter_completed.get(user)
    in_progress_task = Tasks.test_status_filter_in_progress.get(user)
    if not completed_task.entity.completed:
        completed_task.entity.complete(user=Entities.USER.load(user.email))
        completed_task.entity.save()

    model_task = ModelTasks.test_status_filter_model_task.get(user)
    user.go(model_task.project)

    return model_task, completed_task, in_progress_task


def _click_status_filter(model_task, label):
    status_link = (
        model_task.element.locator("[data-role='status']")
        .get_by_role("link", name=label, exact=True)
    )
    expect(status_link).to_be_visible()
    status_href = status_link.get_attribute("href")
    with model_task.user.page.expect_response("**/filters/*/test?**"):
        status_link.click()

    results = model_task.user.locate("#project-tasks-table")
    expect(results).to_be_visible()
    expect(model_task.user.locate("#filter-bar [data-role='match-status']")).not_to_have_text(
        "Filtering…"
    )
    return results, status_href


# @template tasks/index.html::view
def test_completed_button(get_admin, get_user, browser_failures):
    user = get_admin()
    model_task, completed_task, in_progress_task = _status_filter_context(user)

    results, status_href = _click_status_filter(model_task, "Completed")

    chips = user.locate("#filter-bar [data-role='chips']")
    expect(chips).to_contain_text(model_task.definition.name)
    expect(results.locator(f"tr[data-key='{completed_task.key}']")).to_be_visible()
    expect(
        results.locator(f"tr[data-key='{in_progress_task.key}']")
    ).not_to_be_visible()

    base_url = model_task.project.url.rsplit("/projects/", 1)[0]
    with expect_successful_response(
        user.page,
        method="GET",
        path=f"/filters/{model_task.project.key}/test",
        query={"mode": "rows"},
    ):
        user.navigate(f"{base_url}{status_href}")
        user.page.wait_for_selector("[lp-view][initialized]")

    redirected_results = user.locate("#project-tasks-table")
    expect(redirected_results).to_be_visible()

    root = user.locate("[lp-view]")
    expect(root).to_have_attribute("data-kind", "project")
    expect(root).to_have_attribute("data-key", model_task.project.key)
    expect(root).to_have_attribute("data-poll-channel", "tasks")
    expect(root).to_have_attribute("data-poll-revision", re.compile(r".+"))
    expect(root).to_have_attribute("data-poll-entity-revision", re.compile(r".+"))

    expect(chips).to_contain_text(model_task.definition.name)
    expect(chips).to_contain_text(re.compile(r"Completed:\s*True"))

    expect(
        redirected_results.locator(f"tr[data-key='{completed_task.key}']")
    ).to_be_visible()
    expect(
        redirected_results.locator(f"tr[data-key='{in_progress_task.key}']")
    ).not_to_be_visible()

    offline_indicator = user.locate("[data-role='offline']")
    with browser_failures.expect_offline(user):
        user.offline = True
        expect(offline_indicator).to_be_visible()

    Task(
        user=user,
        definition=replace(
            in_progress_task.definition,
            name=f"Status Filter Reconnect Task {uuid4().hex}",
        ),
    ).create()
    try:
        with expect_poll_result(
            user.page,
            subscription_id="view:channel:tasks",
        ), expect_successful_response(
            user.page,
            method="GET",
            path=f"/filters/{model_task.project.key}/test",
            query={"mode": "rows"},
        ):
            user.offline = False
    finally:
        if user.offline:
            user.offline = False

    expect(offline_indicator).to_be_hidden()
    expect(
        redirected_results.locator(f"tr[data-key='{completed_task.key}']")
    ).to_be_visible()
    expect(
        redirected_results.locator(f"tr[data-key='{in_progress_task.key}']")
    ).not_to_be_visible()


def test_in_progress_button(get_admin, get_user):
    user = get_admin()
    model_task, completed_task, in_progress_task = _status_filter_context(user)

    results, _status_href = _click_status_filter(model_task, "In Progress")

    chips = user.locate("#filter-bar [data-role='chips']")
    expect(chips).to_contain_text(model_task.definition.name)
    expect(results.locator(f"tr[data-key='{in_progress_task.key}']")).to_be_visible()
    expect(
        results.locator(f"tr[data-key='{completed_task.key}']")
    ).not_to_be_visible()


# @template tasks/index.html::view
def test_status_filter_loads_task_page_form_permissions(get_admin):
    user = get_admin()
    suffix = uuid4().hex[:8]
    project = Project(
        user=user,
        definition=ProjectDefinition(name=f"Status Filter Project {suffix}"),
    ).create()
    model_entity = Entities.MODEL_TASK.create(
        project.entity, {"name": f"Status Filter Model {suffix}"}
    )
    model_entity.save()
    model_task = ModelTask(user=user)
    model_task.entity = model_entity
    form = Form(
        user=user,
        definition=FormDefinition(
            name=f"Status page form {suffix}", form_type="page",
        ),
    ).create()
    page = Entities.PAGE.create(
        {"name": f"Status page {suffix}", "form": form.entity}
    )
    page.save()
    task = Entities.TASK.create(
        {
            "page": page,
            "name": "Task on a page with a form",
            "model": model_entity,
            "project": project.entity,
        }
    )
    task.save()
    try:
        user.go(project)
        results, _status_href = _click_status_filter(model_task, "In Progress")
        row = results.locator(f"tr[data-key='{task.urlsafe_key}']")
        expect(row).to_be_visible()
        expect(row).to_have_attribute("data-fingerprint", re.compile(r".+"))
        expect(row).to_contain_text(task.name)
    finally:
        for key in (task.key, page.key, model_entity.key, project.key, form.key):
            saved = Entities.fetch_one(key, request=Fetch.direct())
            if saved is not None:
                Entities.delete(saved)


# @template projects/model_tasks.html::model_task
def test_delete_model_task(get_admin, get_user):
    user = get_admin()
    model_task = ModelTasks.test_delete_model_task.get(user)
    user.go(model_task.project)

    menu = model_task.open_actions_menu()
    menu.get_by_role("menuitem", name="Delete", exact=True).click()

    modal = Modal(user.page)
    modal.delete()

    expect(model_task.element).not_to_be_visible()


# @template projects/model_tasks.html::model_task
def test_delete_model_task_modal_cancel_escape_backdrop_and_focus_return(get_admin):
    user = get_admin()
    suffix = uuid4().hex[:8]
    project = Project(
        user=user,
        definition=ProjectDefinition(name=f"Model Delete Cancel Project {suffix}"),
    ).create()
    model_name = "Bug"
    model_entity = Entities.MODEL_TASK.create(project.entity, {"name": model_name})
    model_entity.save()

    try:
        user.go(project)
        model_item = user.locate(
            f"#model-tasks li[data-key='{model_entity.urlsafe_key}']"
        )
        expect(model_item).to_be_visible()
        menu_trigger = model_item.get_by_role("button", name="Model task actions")
        expect(menu_trigger).to_be_visible()

        # A single-word title used to push the menu onto a line of its own.
        title = model_item.locator("[data-menu-anchor] > [data-role='title']")
        expect(title).to_have_text(model_name)
        title_box = title.bounding_box()
        trigger_box = menu_trigger.bounding_box()
        assert title_box is not None and trigger_box is not None
        assert title.evaluate("el => el.getClientRects().length") == 1
        trigger_center = trigger_box["y"] + trigger_box["height"] / 2
        assert title_box["y"] <= trigger_center <= title_box["y"] + title_box["height"]
        assert title_box["x"] < trigger_box["x"] < title_box["x"] + title_box["width"]

        def _open_delete_modal():
            menu_trigger.click()
            menu = user.page.get_by_role("menu", name="Model task actions")
            expect(menu).to_be_visible()
            export_item = menu.get_by_role(
                "menuitem", name="Export tasks CSV", exact=True
            )
            expect(export_item).to_be_visible()
            expect(export_item).to_have_attribute(
                "href",
                f"/projects/{project.key}/export.csv?model={model_entity.urlsafe_key}",
            )
            return Modal(user.page).open(
                menu.get_by_role("menuitem", name="Delete", exact=True)
            )

        # Cancel closes modal, returns focus to menu trigger, and preserves the model task.
        modal = _open_delete_modal()
        expect(modal.element).to_contain_text(model_name)
        expect(modal.element.locator("[lp-control='close']")).to_be_focused()
        modal.close()
        expect(menu_trigger).to_be_focused()
        expect(model_item).to_be_visible()

        # Escape closes modal, returns focus to menu trigger, and preserves the model task.
        modal = _open_delete_modal()
        expect(modal.element.locator("[lp-control='close']")).to_be_focused()
        modal.dismiss_escape()
        expect(menu_trigger).to_be_focused()
        expect(model_item).to_be_visible()

        # Backdrop click closes modal, returns focus to menu trigger, and preserves the model task.
        modal = _open_delete_modal()
        expect(modal.element.locator("[lp-control='close']")).to_be_focused()
        modal.dismiss_backdrop()
        expect(menu_trigger).to_be_focused()
        expect(model_item).to_be_visible()

        assert Entities.fetch_one(model_entity.key, request=Fetch.direct()) is not None
    finally:
        for key in (model_entity.key, project.key):
            saved = Entities.fetch_one(key, request=Fetch.direct())
            if saved is not None:
                Entities.delete(saved)
