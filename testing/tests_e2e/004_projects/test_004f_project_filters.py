"""
Tests for project filter tab UI and integration with the filter cache.

Covers:
    - Static filter conditions: Task Name (string), Due Date (timestamp),
      In Categories / Assigned To (list/entity-valued)
    - Dynamic filter conditions: Model Task (entity-valued per project)
    - Attached form field conditions: string, number, checkbox, select
    - Save, reset, compound filters, and empty-result edge cases

Application:
    - Entity: lagniappe/core/entities/condition.py (Condition / FilterDefinition)
    - Properties: lagniappe/core/properties/project.py (ProjectFilters)
    - Properties: lagniappe/core/properties/base_filters.py (Filters base)
    - Routes: lagniappe/web/routes/filters/main.py (condition, options, test, save)
    - Templates: lagniappe/web/templates/filters.html (condition macros by type)
    - Templates: lagniappe/web/templates/projects/filters.html (project wiring)
    - Frontend: src/script/widgets/filters.ts (Filters widget)
    - Frontend: src/script/widgets/filterResults.ts (FilterResults widget)
    - Cache: lagniappe/core/tools/filters/cache.py (FilterCache)

Test Framework:
    - Elements: testing/elements/filters.py (Filters, ProjectFilterConditions)
    - Definitions: testing/definitions/task_definitions.py (filter task defs)
    - Definitions: testing/definitions/tasks.py (Tasks enum)
    - Resources: testing/resources/task.py (Task.create, mark_completed)
    - Resources: testing/resources/project.py (Project.filter_section)
"""

from dataclasses import replace
from contextlib import nullcontext
from datetime import datetime
import json
import re
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
import requests
from playwright.sync_api import expect

from lagniappe.core.definitions import Fetch, FetchReason
from lagniappe.core.entities import Entities
from testing.definitions import (
    Categories,
    Forms,
    ModelTasks,
    Projects,
    Schemas,
    Tasks,
    Users,
)
from testing.definitions.form_definitions import FormDefinition
from testing.definitions.project_definitions import ProjectDefinition
from testing.definitions.page_definitions import PageDefinition
from testing.definitions.model_task_definitions import ModelTaskDefinition
from testing.definitions.task_definitions import TaskDefinition
from testing.elements import (
    Badges,
    Filters,
    ProjectFilterConditions,
    Select,
    Tabs,
)
from testing.resources import Form, ModelTask, Page, Project, Task
from testing.utility.network import expect_successful_response
from testing.utility.polling import expect_poll_result
from testing.utility.reconnect import expect_reconnect_refresh

pytestmark = pytest.mark.e2e


def test_filters_tab_opens(get_admin, get_user):
    user = get_admin()
    project = Projects.test_create_project_manual_mode.get(user)
    user.go(project)

    filters = Filters(user, project)
    expect(filters.add_trigger).to_be_visible()
    expect(filters.saved_trigger).to_be_visible()
    expect(filters.results_table).to_be_visible()


def test_project_filter_conditions_include_task_fields(get_admin, get_user):
    user = get_admin()
    project = Projects.test_filter_project.get(user)
    user.go(project)

    filters = Filters(user, project)
    filters.open_add_popover()

    expect(filters.field_option("Task Name")).to_be_visible()
    expect(filters.field_option("Has Status")).to_be_visible()
    expect(filters.field_option("Completed")).to_be_visible()


def test_filter_preview_rejects_malformed_and_forged_contracts(
    get_admin, get_user,
    browser_failures,
):
    user = get_admin()
    project = Projects.test_filter_project.get(user)
    user.go(project)
    endpoint = f"{project.url.rsplit('/projects/', 1)[0]}/filters/{project.key}/test"
    path = f"/filters/{project.key}/test"

    def request_contract(value):
        return user.page.evaluate(
            """async ({endpoint, contract}) => {
                const query = new URLSearchParams({contract});
                const response = await fetch(`${endpoint}?${query}`, {
                    headers: {"X-Lagniappe-Request": "true"},
                });
                return {status: response.status, text: await response.text()};
            }""",
            {"endpoint": endpoint, "contract": value},
        )

    with browser_failures.expect_http_error(user, status=400, path=path):
        malformed = request_contract("{not-json")
    assert malformed == {
        "status": 400,
        "text": "Filter contract contains malformed JSON.",
    }

    forged_contract = json.dumps(
        {
            "version": 1,
            "conditions": [
                {
                    "source_id": "unrelated-source",
                    "field": "name",
                    "comparator": "substring",
                    "values": ["Filter"],
                }
            ],
        }
    )
    with browser_failures.expect_http_error(user, status=422, path=path):
        forged = request_contract(forged_contract)
    assert forged["status"] == 422
    assert "unavailable field" in forged["text"]


# --- String conditions (Task Name) ---


# @template projects/filters.html::project_tasks_tab
def test_filter_by_task_name(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_filter_by_task_name.get(user)
    project = user.go(task.project)

    filters = Filters(user, project)
    filters.set_condition(ProjectFilterConditions.NAME)

    badges = filters.name_contains("Filter").add_filter()
    expect(badges).to_be_visible()
    badge = Badges.TASK.contains(badges, "Filter")
    expect(badge).to_contain_text(ProjectFilterConditions.NAME.value)

    results = filters.run()
    expect(results).to_be_visible()
    row = results.locator("tr").filter(has_text=task.definition.name)
    expect(row).to_be_visible()
    expect(filters.match_status).to_have_text(re.compile(r"^\d+ match(?:es)?$"))


def test_filter_by_task_name_exact(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_filter_by_task_name.get(user)
    project = user.go(task.project)

    filters = Filters(user, project)
    filters.set_condition(ProjectFilterConditions.NAME)

    with expect_successful_response(
        user.page, method="GET", path=f"/filters/{project.key}/test"
    ) as response_info:
        badges = filters.name_equals(task.definition.name).add_filter()
    expect(badges).to_be_visible()
    contract = json.loads(
        parse_qs(urlsplit(response_info.value.url).query)["contract"][0]
    )
    assert contract["conditions"][0]["values"] == [task.definition.name]

    results = filters.run()
    expect(results).to_be_visible()
    row = results.locator("tr").filter(has_text=task.definition.name)
    expect(row).to_be_visible()


@pytest.mark.parametrize("comparator", ["matches", "contains"])
def test_filter_string_punctuation_matches_literal_values(get_admin, get_user, comparator):
    """Prove literal regex values against Redis through the browser filter UI."""
    user = get_admin()
    needle = f'Literal {uuid4().hex} Dr. René [a+b] ("x") \\folder ^$.?*|{{2}}'
    name = needle if comparator == "matches" else f"Before {needle} after"
    base = Tasks.test_filter_by_task_name.value.definition
    matching = Task(user=user, definition=replace(base, name=name)).create()
    distractor = Task(user=user, definition=replace(base, name=name.replace("Dr.", "DrX"))).create()
    project = user.go(matching.project)
    filters = Filters(user, project)
    filters.set_condition(ProjectFilterConditions.NAME)
    filters.text(comparator, needle.upper(), field="name").add_filter()

    results = filters.run()
    expect(results.locator(f"tr[data-key='{matching.key}']")).to_be_visible()
    expect(results.locator(f"tr[data-key='{distractor.key}']")).to_have_count(0)


# --- Timestamp conditions (Due Date) ---


def test_filter_by_due_date(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_filter_by_due_date.get(user)
    project = user.go(task.project)

    today = datetime.now().date().isoformat()

    filters = Filters(user, project)
    filters.set_condition(ProjectFilterConditions.DUE_DATE)

    badges = filters.due_date("is on or after", today).add_filter()
    expect(badges).to_be_visible()

    results = filters.run()
    expect(results).to_be_visible()
    row = results.locator("tr").filter(has_text=task.definition.name)
    expect(row).to_be_visible()


# --- List / entity-valued conditions (Categories) ---


def _expect_only_matching_task(results, matching_task, excluded_task):
    matching_row = results.locator("tr").filter(
        has_text=matching_task.definition.name
    )
    excluded_row = results.locator("tr").filter(has_text=excluded_task.definition.name)

    expect(matching_row).to_be_visible()
    expect(excluded_row).not_to_be_visible()


def _attached_form_filter_context(user):
    matching_task = Tasks.test_filter_by_attached_form_match.get(user)
    excluded_task = Tasks.test_filter_by_attached_form_nonmatch.get(user)
    attached_form = Forms.test_project_filter_task_form.get(user)
    project = user.go(matching_task.project)
    filters = Filters(user, project)

    filters.set_condition(attached_form)
    expect(filters.badges).to_contain_text(attached_form.definition.name)
    expect(filters.add_popover).to_be_visible()

    return filters, matching_task, excluded_task


# @template tasks/index.html::view
# @template forms/restrictions.html::restrict_access
@pytest.mark.parametrize("mode", ["preview", "saved"])
@pytest.mark.parametrize("permission_source", ["task_form", "model_form", "page", "page_form"])
def test_project_filter_results_respect_task_permissions(
    get_admin, get_user, mode, permission_source
):
    owner = get_admin()
    token = f"Permission Filter {uuid4().hex}"
    project = Project(
        user=owner, definition=ProjectDefinition(name=f"{token} Project")
    ).create()
    form = Form(
        user=owner,
        definition=FormDefinition(name=f"{token} Form", form_type="page" if permission_source == "page_form" else "task"),
    ).create()
    category = Entities.CATEGORY.create({"name": f"{token} Category"})
    category.save()
    page = Entities.PAGE.create({
        "name": f"{token} Page", "model": category,
        "form": form.entity if permission_source == "page_form" else None,
    })
    page.save()
    visible_page = Entities.PAGE.create({"name": f"{token} Visible Page"})
    visible_page.save()
    visible_task = Entities.TASK.create({
        "name": f"{token} Visible", "page": visible_page, "project": project.entity,
    })
    visible_task.save()
    model = None
    if permission_source == "model_form":
        model = ModelTask(user=owner, definition=ModelTaskDefinition(name=f"{token} Model", project=None))
        model.entity = Entities.MODEL_TASK.create(project.entity, {"name": model.definition.name, "form": form.entity})
        model.entity.save()
    page_resource = Page(user=owner, definition=PageDefinition(name=page.name, category=None))
    page_resource.entity = page
    owner.go(page_resource)
    task_name = f"{token} Restricted"
    task_elt, task_key = page_resource.quick_add_task(task_name)
    created_task = Task(user=owner, definition=TaskDefinition(name=task_name, origin=None))
    created_task.key = task_key
    created_task.element = task_elt
    if model:
        created_task.select_chip_option("project", model, query=project.definition.name)
        Badges.FORM.visible(created_task.element, form)
    else:
        created_task.select_chip_option("project", project)
        if permission_source == "task_form":
            created_task.select_chip_option("form", form)
    restricted_task = Entities.fetch_one(task_key, request=Fetch.root())
    assert restricted_task.properties.project.key == project.entity.key
    assert restricted_task.properties.model.key == (model.entity.key if model else None)
    if permission_source in {"task_form", "model_form"}:
        assert restricted_task.properties.form.key == form.entity.key

    if mode == "saved":
        owner.go(project)
        owner_filters = Filters(owner, project)
        owner_filters.set_condition(ProjectFilterConditions.NAME)
        owner_filters.name_contains(token).add_filter()
        saved_filter = owner_filters.save_filter()
        saved_url = saved_filter["url"]

    viewer = get_user(Users.general_models_view_only)
    project = viewer.go(project)
    filters = Filters(viewer, project)
    if mode == "preview":
        filters.set_condition(ProjectFilterConditions.NAME)
        with expect_successful_response(viewer.page, method="GET", path=f"/filters/{project.key}/test") as response_info:
            expect(filters.name_contains(token).add_filter()).to_be_visible()
        results = filters.run()
        initial_response = response_info.value
    else:
        base_url = project.url.rsplit("/projects/", 1)[0]
        with expect_successful_response(
            viewer.page, method="GET", path=f"/filters/{project.key}/test"
        ) as response_info:
            viewer.navigate(f"{base_url}{saved_url}")
            viewer.page.wait_for_selector("[lp-view][initialized]")
        results = viewer.locate("#project-tasks-table")
        initial_response = response_info.value

    etag = initial_response.headers["etag"]
    assert "no-store" not in initial_response.headers["cache-control"]

    def conditional_get(revision):
        # Check the server's conditional response directly; the service worker
        # turns a 304 into the cached 200 response for browser consumers.
        response = requests.get(
            initial_response.url,
            cookies={cookie["name"]: cookie["value"] for cookie in viewer.page.context.cookies()},
            headers={"If-None-Match": revision, "User-Agent": viewer.page.evaluate("navigator.userAgent")},
            allow_redirects=False,
            timeout=10,
        )
        return {"status": response.status_code, "etag": response.headers.get("etag")}

    # Both records must match before the form's real save changes access.
    visible_row = results.locator(f"tr[data-key='{visible_task.urlsafe_key}']")
    restricted_row = results.locator(f"tr[data-key='{restricted_task.urlsafe_key}']")
    expect(visible_row).to_be_visible()
    expect(restricted_row).to_be_visible()

    if permission_source == "page":
        owner.go(page_resource)
        _ = Tabs(owner).info
        owner.locate(Page.PAGE_PERMISSIONS_TOGGLE).click()
        restriction = owner.locate(Page.PAGE_PERMISSIONS_FORM).locator(Page.PAGE_RESTRICT_OWNER)
    else:
        builder = form.builder
        restriction = builder.restrictions().locator(builder.SPECIFIC_ACCESS_OWNER)

    for restrict in (True, False):
        boundary = (
            expect_poll_result(
                viewer.page, subscription_id="view:channel:tasks", timeout=45_000,
            )
            if mode == "saved" else nullcontext()
        )
        with boundary:
            if permission_source == "page":
                restriction.set_checked(restrict)
                with expect_successful_response(owner.page, method="PUT", path=f"/pages/{page_resource.key}/view-access"):
                    owner.locate(Page.PAGE_PERMISSIONS_FORM).locator("button[type='submit']").click()
            else:
                restriction.set_checked(restrict)
                builder.save_restrictions()
            if mode == "preview":
                filters.reset()
                filters.set_condition(ProjectFilterConditions.NAME)
                filters.name_contains(token).add_filter()
        fresh = conditional_get(etag)
        assert fresh["status"] == 200
        assert fresh["etag"] != etag
        etag = fresh["etag"]
        expect(visible_row).to_be_visible()
        if restrict:
            expect(restricted_row).to_have_count(0)
        else:
            expect(restricted_row).to_be_visible()


@pytest.mark.e2e_serial
@pytest.mark.parametrize("mode", ["preview", "saved"])
def test_unchanged_project_filter_returns_304(get_admin, mode):
    # Only this negative cache assertion needs a quiet global Tasks revision.
    # The permission/polling story above can run alongside unrelated mutations.
    user = get_admin()
    task = Tasks.test_filter_by_task_name.get(user)
    project = user.go(task.project)
    filters = Filters(user, project)
    filters.set_condition(ProjectFilterConditions.NAME)
    if mode == "preview":
        with expect_successful_response(user.page, method="GET", path=f"/filters/{project.key}/test") as result:
            filters.name_contains(task.definition.name).add_filter()
        results = filters.run()
        response = result.value
    else:
        filters.name_contains(task.definition.name).add_filter()
        saved = filters.save_filter()
        base_url = project.url.rsplit("/projects/", 1)[0]
        with expect_successful_response(
            user.page, method="GET", path=f"/filters/{project.key}/test"
        ) as result:
            user.navigate(f"{base_url}{saved['url']}")
            user.page.wait_for_selector("[lp-view][initialized]")
        results = user.locate("#project-tasks-table")
        response = result.value
    expect(results.locator(f"tr[data-key='{task.key}']")).to_be_visible()
    assert response.status == 200
    unchanged = requests.get(
        response.url,
        cookies={cookie["name"]: cookie["value"] for cookie in user.page.context.cookies()},
        headers={"If-None-Match": response.headers["etag"], "User-Agent": user.page.evaluate("navigator.userAgent")},
        allow_redirects=False, timeout=10,
    )
    assert unchanged.status_code == 304 and not unchanged.content


def test_filter_by_category(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_filter_by_task_name.get(user)
    category = Categories.test_create_page_task.get(user)
    project = user.go(task.project)

    filters = Filters(user, project)
    filters.set_condition(ProjectFilterConditions.CATEGORY)

    badges = filters.category(category.definition.name).add_filter()
    expect(badges).to_be_visible()

    results = filters.run()
    expect(results).to_be_visible()
    row = results.locator("tr").filter(has_text=task.definition.name)
    expect(row).to_be_visible()


def test_filter_by_assigned_user(get_admin, get_user):
    user = get_admin()
    assignee = Users.create_user.get(user)
    task = Tasks.test_filter_by_assigned_user.get(user)
    unrelated_task = Tasks.test_filter_by_task_name.get(user)
    project = user.go(task.project)

    filters = Filters(user, project)
    filters.set_condition(ProjectFilterConditions.ASSIGNED_TO)

    badges = filters.assigned_to(assignee.definition.name).add_filter()
    expect(badges).to_be_visible()
    expect(badges).to_contain_text(assignee.definition.name)

    results = filters.run()
    expect(results).to_be_visible()
    _expect_only_matching_task(results, task, unrelated_task)


# --- Dynamic entity conditions (Model Task) ---


def test_filter_by_model_task(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_filter_by_model_task.get(user)
    model_task = ModelTasks.test_filter_by_model_task.get(user)
    project = user.go(task.project)

    filters = Filters(user, project)
    filters.set_condition(model_task)

    expect(filters.badges).to_be_visible()

    results = filters.run()
    expect(results).to_be_visible()
    row = results.locator("tr").filter(has_text=task.definition.name)
    expect(row).to_be_visible()


# --- Dynamic attached-form field conditions ---


def test_filter_by_attached_form_text_condition(get_admin, get_user):
    user = get_admin()
    filters, matching_task, excluded_task = _attached_form_filter_context(user)

    badges = (
        filters.set_form_condition("Inspection Notes")
        .text("contains", "Urgent")
        .add_filter()
    )
    expect(badges).to_contain_text("Inspection Notes")

    results = filters.run()
    expect(results).to_be_visible()
    _expect_only_matching_task(results, matching_task, excluded_task)


def test_filter_by_attached_form_number_condition(get_admin, get_user):
    user = get_admin()
    filters, matching_task, excluded_task = _attached_form_filter_context(user)

    badges = (
        filters.set_form_condition("Risk Score")
        .number("is greater than or equal to", "90")
        .add_filter()
    )
    expect(badges).to_contain_text("Risk Score")

    results = filters.run()
    expect(results).to_be_visible()
    _expect_only_matching_task(results, matching_task, excluded_task)


def test_filter_by_attached_form_checkbox_condition(get_admin, get_user):
    user = get_admin()
    filters, matching_task, excluded_task = _attached_form_filter_context(user)

    badges = (
        filters.set_form_condition("Requires Follow Up").checkbox(True).add_filter()
    )
    expect(badges).to_contain_text("Requires Follow Up")

    results = filters.run()
    expect(results).to_be_visible()
    _expect_only_matching_task(results, matching_task, excluded_task)


def test_saved_filter_quick_edit_persists_attached_form_checkbox(get_admin, get_user):
    user = get_admin()
    task = Task(
        user=user,
        definition=replace(
            Tasks.test_filter_by_attached_form_nonmatch.value.definition,
            name=f"Attached Form Quick Edit {uuid4().hex}",
        ),
    ).create()
    filters, _matching_task, _excluded_task = _attached_form_filter_context(user)

    badges = (
        filters.set_form_condition("Inspection Notes")
        .text("contains", "Routine")
        .add_filter()
    )
    expect(badges).to_contain_text("Inspection Notes")

    saved_filter = filters.save_filter()
    base_url = task.project.url.rsplit("/projects/", 1)[0]
    with expect_successful_response(
        user.page, method="GET", path=f"/filters/{task.project.key}/test"
    ):
        user.navigate(f"{base_url}{saved_filter['url']}")

    view = user.locate("[lp-view][data-kind='project']")
    expect(view).to_have_attribute("initialized", "")
    table = view.locator("#project-tasks-table")

    visibility_toggle = view.locator(
        "button[lp-show='project-tasks-table:TableVisibility'][aria-label='Choose visible columns']"
    )
    visibility_toggle.click()
    visibility = user.locate("[data-role='columns-popover']")
    expect(visibility).to_be_visible()

    field = "filter-flagged"
    visible_toggle = visibility.locator(f"input[type='checkbox'][name='{field}']")
    expect(visible_toggle).to_be_visible()
    visible_toggle.set_checked(True)
    visibility_toggle.click()
    expect(visibility).to_be_hidden()

    row = table.locator(f"tbody tr[data-key='{task.key}']")
    expect(row).to_be_visible()
    cell = row.locator(f"td[data-column='{field}']")
    expect(cell).to_be_visible()
    expect(cell).to_have_attribute("data-edit-value", "false")

    edit_toggle = view.locator("button[lp-show='project-tasks-table:TableEditor']")
    edit_toggle.click()
    checkbox = cell.locator(f"input[type='checkbox'][name='{field}']")
    expect(checkbox).to_be_visible()
    expect(checkbox).not_to_be_checked()

    with user.page.expect_response("**/tasks/*/patch"):
        checkbox.set_checked(True)

    expect(checkbox).to_be_checked()
    expect(cell).to_have_attribute("data-edit-value", "true")

    with expect_successful_response(
        user.page, method="GET", path=f"/filters/{task.project.key}/test"
    ):
        user.reload()
    expect(view).to_have_attribute("initialized", "")

    row = table.locator(f"tbody tr[data-key='{task.key}']")
    cell = row.locator(f"td[data-column='{field}']")
    expect(cell).to_be_visible()
    expect(cell).to_have_attribute("data-edit-value", "true")
    expect(cell.locator("[aria-label='True']")).to_be_visible()


def test_filter_by_attached_form_select_condition(get_admin, get_user):
    user = get_admin()
    filters, matching_task, excluded_task = _attached_form_filter_context(user)

    badges = (
        filters.set_form_condition("Review Decision")
        .choice("Approved")
        .add_filter()
    )
    expect(badges).to_contain_text("Review Decision")

    results = filters.run()
    expect(results).to_be_visible()
    _expect_only_matching_task(results, matching_task, excluded_task)


# @template cell.html::table_cell
# @template controls.html::expand
def test_filter_results_expands_table_submission_cell(get_admin, get_user):
    user = get_admin()
    filters, matching_task, excluded_task = _attached_form_filter_context(user)

    badges = (
        filters.set_form_condition("Inspection Notes")
        .text("contains", "Urgent")
        .add_filter()
    )
    expect(badges).to_contain_text("Inspection Notes")

    saved_filter = filters.save_filter()
    base_url = matching_task.project.url.rsplit("/projects/", 1)[0]
    with expect_successful_response(
        user.page, method="GET", path=f"/filters/{matching_task.project.key}/test"
    ):
        user.navigate(f"{base_url}{saved_filter['url']}")
        user.page.wait_for_selector("[lp-view][initialized]")

    results = user.locate("#project-tasks-table")
    expect(results).to_be_visible()
    _expect_only_matching_task(results, matching_task, excluded_task)

    visibility_toggle = user.locate(
        "button[lp-show='project-tasks-table:TableVisibility'][aria-label='Choose visible columns']"
    )
    visibility_toggle.click()
    visibility = user.locate("[data-role='columns-popover']")
    expect(visibility).to_be_visible()

    items_toggle = visibility.locator("input[type='checkbox'][name='filter-items']")
    expect(items_toggle).to_be_visible()
    items_toggle.set_checked(True)
    visibility_toggle.click()
    expect(visibility).to_be_hidden()

    row = results.locator("tr").filter(has_text=matching_task.definition.name)
    cell = row.locator("td[data-column='filter-items']")
    expect(cell).to_be_visible()
    expect(cell).to_contain_text("1 row")

    expand = cell.locator("button[data-role='expand']")
    expect(expand).to_be_visible()
    with user.page.expect_response("**/forms/*/expand-table-cell/filter-items"):
        expand.click()

    expect(expand).to_have_attribute("data-open", "true")
    embedded = results.locator("> tbody > tr[data-embedded='true']")
    expect(embedded).to_be_visible()
    expect(embedded).to_contain_text("Note")
    expect(embedded).to_contain_text("Escalated item")


def test_filter_by_has_status_renders_status_column(get_admin, get_user):
    user = get_admin()
    matching_task = Tasks.test_filter_by_has_status_active.get(user)
    excluded_task = Tasks.test_filter_by_has_status_inactive.get(user)
    attached_form = Forms.test_task_status_form.get(user)
    project = user.go(matching_task.project)

    filters = Filters(user, project)
    filters.set_condition(attached_form)
    expect(filters.badges).to_contain_text(attached_form.definition.name)

    filters.set_condition(ProjectFilterConditions.HAS_STATUS)
    badges = filters.boolean("status").add_filter()
    expect(badges).to_contain_text("Has Status")

    saved_filter = filters.save_filter()
    base_url = project.url.rsplit("/projects/", 1)[0]
    with expect_successful_response(
        user.page, method="GET", path=f"/filters/{project.key}/test"
    ):
        user.navigate(f"{base_url}{saved_filter['url']}")
        user.page.wait_for_selector("[lp-view][initialized]")

    results = user.locate("#project-tasks-table")
    expect(results).to_be_visible()
    _expect_only_matching_task(results, matching_task, excluded_task)

    visibility_toggle = user.locate(
        "button[lp-show='project-tasks-table:TableVisibility'][aria-label='Choose visible columns']"
    )
    visibility_toggle.click()
    visibility = user.locate("[data-role='columns-popover']")
    expect(visibility).to_be_visible()

    status_toggle = visibility.locator("input[type='checkbox'][name='status-field']")
    expect(status_toggle).to_be_visible()
    status_toggle.set_checked(True)
    visibility_toggle.click()
    expect(visibility).to_be_hidden()

    row = results.locator("tr").filter(has_text=matching_task.definition.name)
    cell = row.locator("td[data-column='status-field']")
    expect(cell).to_be_visible()
    expect(cell).to_contain_text("Reorder Needed")


# --- Edge cases and compound filters ---


def test_filter_no_results(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_filter_by_task_name.get(user)
    project = user.go(task.project)

    filters = Filters(user, project)
    filters.set_condition(ProjectFilterConditions.NAME)
    filters.name_contains("ZZZZNONEXISTENT").add_filter()

    results = filters.run()
    expect(results).to_be_visible()
    expect(results).to_contain_text("No matching tasks found")


def test_filter_reset(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_filter_by_task_name.get(user)
    project = user.go(task.project)

    filters = Filters(user, project)
    filters.set_condition(ProjectFilterConditions.NAME)
    filters.name_contains("Filter").add_filter()

    expect(filters.badges.locator(".lp-badge")).to_have_count(1)

    filters.reset()

    expect(filters.badges.locator(".lp-badge")).to_have_count(0)
    expect(filters.bar_actions).to_have_attribute("data-visible", "false")


def test_filter_save(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_filter_by_task_name.get(user)
    project = user.go(task.project)
    token = f"Filter {uuid4().hex[:8]}"

    filters = Filters(user, project)
    filters.set_condition(ProjectFilterConditions.NAME)
    filters.name_contains(token).add_filter()

    saved_filter = filters.save_filter()
    filter_key = saved_filter["key"]

    user.reload(project)
    reloaded_filters = Filters(user, project)
    reloaded_saved = reloaded_filters.open_saved_popover(expect_fetch=True)
    reloaded_row = reloaded_saved.locator("> div").filter(has_text=token)
    expect(reloaded_row).to_be_visible()
    expect(reloaded_row).to_contain_text("Task Name")

    viewer = get_user(Users.general_models_view_only)
    viewer.go(project)
    viewer_filters = Filters(viewer, project)
    viewer_saved = viewer_filters.open_saved_popover(expect_fetch=True)
    viewer_row = viewer_saved.locator("> div").filter(has_text=token)
    expect(viewer_row).to_be_visible()
    expect(viewer_row.locator("[data-role='saved-delete']")).to_have_count(0)

    user.go(project)
    owner_filters = Filters(user, project)
    owner_saved = owner_filters.open_saved_popover(expect_fetch=True)
    owner_row = owner_saved.locator("> div").filter(has_text=token)
    expect(owner_row).to_be_visible()
    with expect_successful_response(
        user.page, method="DELETE", path=f"/filters/{filter_key}/delete"
    ):
        owner_row.locator("[data-role='saved-delete']").click()
    expect(owner_row).to_have_count(0)

    user.reload(project)
    reloaded_filters = Filters(user, project)
    reloaded_saved = reloaded_filters.open_saved_popover(expect_fetch=True)
    expect(reloaded_saved.locator("> div").filter(has_text=token)).to_have_count(0)


def test_filter_multiple_conditions(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_filter_by_due_date.get(user)
    project = user.go(task.project)
    today = datetime.now().date().isoformat()

    filters = Filters(user, project)

    filters.set_condition(ProjectFilterConditions.NAME)
    filters.name_contains("Filter").add_filter()

    filters.set_condition(ProjectFilterConditions.DUE_DATE)
    filters.due_date("is on or after", today).add_filter()

    results = filters.run()
    expect(results).to_be_visible()
    row = results.locator("tr").filter(has_text=task.definition.name)
    expect(row).to_be_visible()


# @template table.html::row
def test_saved_in_progress_filter_removes_completed_task_after_back_navigation(
    get_admin, get_user,
):
    user = get_admin()
    task = Task(
        user=user,
        definition=replace(
            Tasks.test_filter_by_completed.value.definition,
            name=f"Saved In Progress Filter Task {uuid4().hex}",
        ),
    ).create()
    project = user.go(task.project)

    filters = Filters(user, project)
    filters.set_condition(ProjectFilterConditions.COMPLETED)
    filters.boolean("in progress").add_filter()

    saved_filter = filters.save_filter()
    base_url = project.url.rsplit("/projects/", 1)[0]
    with expect_successful_response(
        user.page, method="GET", path=f"/filters/{project.key}/test"
    ):
        user.navigate(f"{base_url}{saved_filter['url']}")
        user.page.wait_for_selector("[lp-view][initialized]")

    filtered_row = user.locate("#project-tasks-table tbody tr[lp-entity]").filter(
        has_text=task.definition.name
    )
    expect(filtered_row).to_be_visible()
    filtered_row.locator("td[data-column='name'] a[data-role='title']").click()
    expect(user.locate(f"li[data-key='{task.key}']")).to_be_visible()

    task.complete()

    user.page.go_back()
    user.page.wait_for_selector("[lp-view][initialized]")
    expect(filtered_row).not_to_be_attached(timeout=15000)
    expect(user.locate("#project-tasks-table tbody")).to_have_attribute("loaded", "")


# @template projects/project.html::main
# @template table.html::row
def test_saved_in_progress_filter_refreshes_after_reconnect(
    get_admin, get_user,
    browser_failures,
):
    user = get_admin()
    task = Task(
        user=user,
        definition=replace(
            Tasks.test_filter_by_completed.value.definition,
            name=f"Saved Filter Reconnect Task {uuid4().hex}",
        ),
    ).create()
    project = user.go(task.project)

    filters = Filters(user, project)
    filters.set_condition(ProjectFilterConditions.COMPLETED)
    filters.boolean("in progress").add_filter()
    saved_filter = filters.save_filter()

    base_url = project.url.rsplit("/projects/", 1)[0]
    with expect_successful_response(
        user.page, method="GET", path=f"/filters/{project.key}/test"
    ):
        user.navigate(f"{base_url}{saved_filter['url']}")
        user.page.wait_for_selector("[lp-view][initialized]")

    root = user.locate("[lp-view]")
    expect(root).to_have_attribute("data-key", project.key)
    expect(root).to_have_attribute("data-poll-channel", "tasks")
    expect(root).to_have_attribute("data-poll-entity-revision", re.compile(r".+"))
    expect(root).to_have_attribute("data-fingerprint", re.compile(r".+"))

    filtered_row = user.locate(f"#project-tasks-table tbody tr[data-key='{task.key}']")
    expect(filtered_row).to_be_visible()

    with expect_poll_result(
        user.page,
        subscription_id="view:channel:tasks",
    ), expect_reconnect_refresh(
        user,
        browser_failures,
        method="GET",
        path=f"/filters/{project.key}/test",
        query={"mode": "rows"},
    ):
        task.mark_completed()
        user.offline = False

    expect(filtered_row).not_to_be_attached()
    expect(user.locate("#project-tasks-table tbody")).to_have_attribute("loaded", "")


def _delete_entities_by_key(*keys):
    for key in keys:
        if key is None:
            continue
        saved = Entities.fetch_one(key, request=Fetch.direct())
        if saved is not None:
            Entities.delete(saved)


# @template projects/filters.html::project_tasks_tab
def test_filter_bar_nested_escape_range_comparators_zero_rtt_clear_and_mobile_clamping(
    get_admin,
):
    user = get_admin()
    assignee = Users.create_user.get(user)
    matching_task = Tasks.test_filter_by_attached_form_match.get(user)
    excluded_task = Tasks.test_filter_by_attached_form_nonmatch.get(user)
    attached_form = Forms.test_project_filter_task_form.get(user)
    project = user.go(matching_task.project)

    filters = Filters(user, project)
    table_body = filters.results_table.locator("tbody")
    expect(table_body).to_have_attribute("loaded", "")
    matching_row = table_body.locator(f"tr[data-key='{matching_task.key}']")
    excluded_row = table_body.locator(f"tr[data-key='{excluded_task.key}']")
    expect(matching_row).to_be_visible()
    expect(excluded_row).to_be_visible()

    # Nested Escape #1: DatePicker inside add-popover closes first; second Escape closes popover and restores trigger focus.
    filters.set_condition(ProjectFilterConditions.DUE_DATE)
    expect(filters.add_trigger).to_have_attribute("aria-expanded", "true")
    date_trigger = filters.add_popover.locator("[data-role='date-picker-trigger']").first
    expect(date_trigger).to_be_visible()
    date_trigger.click()
    date_popover = user.page.locator("[data-role='date-picker-popover']")
    expect(date_popover).to_be_visible()

    user.page.keyboard.press("Escape")
    expect(date_popover).to_have_count(0)
    expect(filters.add_popover).to_be_visible()

    user.page.keyboard.press("Escape")
    expect(filters.add_popover).to_be_hidden()
    expect(filters.add_trigger).to_have_attribute("aria-expanded", "false")
    expect(filters.add_trigger).to_be_focused()

    # Nested Escape #2: FacetsBox listbox inside add-popover closes first; second Escape closes popover and restores focus.
    filters.set_condition(ProjectFilterConditions.ASSIGNED_TO)
    assignee_select = Select(filters.options.locator("[lp-select]"))
    assignee_select.input.fill(assignee.definition.name)
    expect(assignee_select.panel).to_be_visible()

    user.page.keyboard.press("Escape")
    expect(assignee_select.panel).to_be_hidden()
    expect(filters.add_popover).to_be_visible()

    user.page.keyboard.press("Escape")
    expect(filters.add_popover).to_be_hidden()
    expect(filters.add_trigger).to_have_attribute("aria-expanded", "false")
    expect(filters.add_trigger).to_be_focused()

    # Compact range comparators (<, ≤, =, >, ≥, Between) and inverted date range validation error.
    filters.set_condition(ProjectFilterConditions.DUE_DATE)
    expect(filters.options.locator("fieldset label span")).to_have_text(
        ["<", "≤", "=", ">", "≥", "Between"]
    )
    filters.options.get_by_text("Between", exact=True).click()
    expect(filters.options.locator("[data-role='single']")).to_have_attribute(
        "data-visible", "false"
    )
    expect(filters.options.locator("[data-role='range']")).to_have_attribute(
        "data-visible", "true"
    )
    filters.options.locator("input[name='due_date_value_from']").fill("2026-12-31")
    filters.options.locator("input[name='due_date_value_to']").fill("2026-01-01")
    filters.add_popover.locator(filters.ADD_FILTER_BUTTON).click()
    expect(filters.error).to_be_visible()
    expect(filters.error).to_contain_text("Please provide a valid range for Due Date.")
    expect(filters.add_popover).to_be_visible()

    filters.options.get_by_text("≥", exact=True).click()
    expect(filters.options.locator("[data-role='single']")).to_have_attribute(
        "data-visible", "true"
    )
    expect(filters.options.locator("[data-role='range']")).to_have_attribute(
        "data-visible", "false"
    )
    user.page.keyboard.press("Escape")
    expect(filters.add_popover).to_be_hidden()

    # Form-root chip + child number range condition (including inverted number range validation) and cascade removal.
    filters.set_condition(attached_form)
    expect(filters.badges.locator(".lp-badge")).to_have_count(1)
    expect(filters.badges).to_contain_text(attached_form.definition.name)

    filters.set_form_condition("Risk Score")
    expect(filters.options.locator("fieldset label span")).to_have_text(
        ["<", "≤", "=", ">", "≥", "Between"]
    )
    filters.between("is between", 100, 10)
    filters.add_popover.locator(filters.ADD_FILTER_BUTTON).click()
    expect(filters.error).to_be_visible()
    expect(filters.error).to_contain_text("Please provide a valid range for Risk Score.")
    expect(filters.add_popover).to_be_visible()

    filters.between("is between", 80, 100).add_filter()
    expect(filters.badges.locator(".lp-badge")).to_have_count(2)
    expect(filters.badges).to_contain_text("Risk Score")
    _expect_only_matching_task(filters.run(), matching_task, excluded_task)

    form_chip = filters.badges.locator(".lp-badge").filter(
        has_text=attached_form.definition.name
    )
    form_chip.locator("button[aria-label='Remove filter']").click()
    expect(filters.badges.locator(".lp-badge")).to_have_count(0)
    expect(filters.bar_actions).to_have_attribute("data-visible", "false")
    expect(matching_row).to_be_visible()
    expect(excluded_row).to_be_visible()

    # 0-RTT Clear All restores unfiltered rows from the client snapshot with zero /tasks requests.
    filters.set_condition(ProjectFilterConditions.NAME)
    filters.name_contains(matching_task.definition.name).add_filter()
    _expect_only_matching_task(filters.run(), matching_task, excluded_task)

    task_requests = []

    def track_task_requests(req):
        if urlsplit(req.url).path.endswith("/tasks"):
            task_requests.append(req.url)

    user.page.on("request", track_task_requests)
    try:
        filters.reset()
        expect(filters.badges.locator(".lp-badge")).to_have_count(0)
        expect(matching_row).to_be_visible()
        expect(excluded_row).to_be_visible()
    finally:
        user.page.remove_listener("request", track_task_requests)
    assert task_requests == []

    # Mobile 390x844 viewport clamping keeps add-popover strictly within [0, 390].
    viewport = user.page.viewport_size
    try:
        user.page.set_viewport_size({"width": 390, "height": 844})
        filters.open_add_popover()
        expect(filters.add_popover).to_be_visible()
        box = filters.add_popover.bounding_box()
        assert box is not None
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390, box
        user.page.keyboard.press("Escape")
        expect(filters.add_popover).to_be_hidden()
    finally:
        if viewport is not None:
            user.page.set_viewport_size(viewport)


# @template projects/filters.html::project_tasks_tab
# @template table.html::table
def test_project_table_visibility_escape_outside_click_and_editor_coexistence(
    get_admin,
):
    user = get_admin()
    suffix = uuid4().hex[:8]
    project = Project(
        user=user,
        definition=ProjectDefinition(name=f"Table Visibility Project {suffix}"),
    ).create()
    page_entity = Entities.PAGE.create({"name": f"Table Visibility Page {suffix}"})
    page_entity.save()
    initial_name = f"Editable Task {suffix}"
    task_entity = Entities.TASK.create(
        {
            "name": initial_name,
            "page": page_entity,
            "project": project.entity,
        }
    )
    task_entity = Entities.fetch_one(
        task_entity,
        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
    )
    task_entity.save()

    try:
        user.go(project)
        _ = project.filter_section

        visibility_toggle = user.locate(
            "button[lp-show='project-tasks-table:TableVisibility'][aria-label='Choose visible columns']"
        )
        popover = user.locate("[data-role='columns-popover']")
        expect(visibility_toggle).to_be_visible()
        expect(visibility_toggle).to_have_attribute("aria-expanded", "false")

        # Escape dismisses Columns popover, syncs aria-expanded, and restores trigger focus.
        visibility_toggle.click()
        expect(visibility_toggle).to_have_attribute("aria-expanded", "true")
        expect(popover).to_be_visible()

        user.page.keyboard.press("Escape")
        expect(popover).to_be_hidden()
        expect(visibility_toggle).to_have_attribute("aria-expanded", "false")
        expect(visibility_toggle).to_be_focused()

        # Reopen and dismiss via outside click.
        visibility_toggle.click()
        expect(popover).to_be_visible()
        expect(visibility_toggle).to_have_attribute("aria-expanded", "true")

        user.locate(project.PROJECT_TITLE).click()
        expect(popover).to_be_hidden()
        expect(visibility_toggle).to_have_attribute("aria-expanded", "false")

        # Coexistence with TableEditor: opening and closing Columns does not wedge an active cell edit.
        edit_toggle = user.locate("button[lp-show='project-tasks-table:TableEditor']")
        tbody = user.locate("#project-tasks-table tbody")
        edit_toggle.click()
        expect(tbody).to_have_attribute("data-editing", "true")
        expect(user.locate("[data-role='table-edit-status']")).to_have_text("Editable")

        row = tbody.locator(f"tr[data-key='{task_entity.urlsafe_key}']")
        name_cell = row.locator("td[data-column='name']")
        expect(name_cell).to_have_attribute("data-editable", "true")
        name_cell.click()
        name_input = name_cell.locator("input[name='name']")
        expect(name_input).to_be_visible()

        visibility_toggle.click()
        expect(popover).to_be_visible()
        expect(tbody).to_have_attribute("data-editing", "true")
        description_toggle = popover.locator(
            "input[type='checkbox'][name='description']"
        )
        expect(description_toggle).to_be_visible()
        description_toggle.set_checked(True)
        expect(
            user.locate("#project-tasks-table th[data-column='description']")
        ).to_be_visible()

        user.page.keyboard.press("Escape")
        expect(popover).to_be_hidden()
        expect(visibility_toggle).to_have_attribute("aria-expanded", "false")
        expect(tbody).to_have_attribute("data-editing", "true")

        updated_name = f"Edited After Columns {suffix}"
        expect(name_input).to_be_visible()
        name_input.click()
        name_input.fill(updated_name)
        with expect_successful_response(
            user.page,
            method="PATCH",
            path=f"/tasks/{task_entity.urlsafe_key}/patch",
        ):
            name_input.press("Enter")

        expect(name_cell).to_contain_text(updated_name)
        expect(tbody).to_have_attribute("data-editing", "true")

        edit_toggle.click()
        expect(tbody).to_have_attribute("data-editing", "false")
    finally:
        _delete_entities_by_key(task_entity.key, page_entity.key, project.key)


# @template projects/filters.html::project_tasks_tab
# @template table.html::table
def test_project_task_table_quick_edit_radio_and_multiselect_outside_click(get_admin):
    user = get_admin()
    suffix = uuid4().hex[:8]
    task_form = Form(
        user=user,
        definition=FormDefinition(
            name=f"Task Quick Edit Form {suffix}",
            form_type="task",
            schema=Schemas.selection_types.get(),
        ),
    ).create()
    project = Project(
        user=user,
        definition=ProjectDefinition(name=f"Task Quick Edit Project {suffix}"),
    ).create()
    model_entity = Entities.MODEL_TASK.create(
        project.entity,
        {"name": f"Quick Edit Model {suffix}", "form": task_form.entity},
    )
    model_entity.save()
    page_entity = Entities.PAGE.create({"name": f"Task Quick Edit Page {suffix}"})
    page_entity.save()
    task_entity = Entities.TASK.create(
        {
            "name": f"Quick Edit Choices Task {suffix}",
            "page": page_entity,
            "project": project.entity,
            "model": model_entity,
            "form": task_form.entity,
        }
    )
    task_entity = Entities.fetch_one(
        task_entity,
        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
    )
    task_entity.save()

    saved_filter_key = None
    try:
        user.go(project)
        filters = Filters(user, project)
        filters.set_condition(task_form)
        expect(filters.badges).to_contain_text(task_form.definition.name)

        saved_filter = filters.save_filter()
        saved_filter_key = saved_filter["key"]
        base_url = project.url.rsplit("/projects/", 1)[0]
        with expect_successful_response(
            user.page, method="GET", path=f"/filters/{project.key}/test"
        ):
            user.navigate(f"{base_url}{saved_filter['url']}")

        view = user.locate("[lp-view][data-kind='project']")
        expect(view).to_have_attribute("initialized", "")
        table = view.locator("#project-tasks-table")

        radio_field = "radio-priorityef"
        multi_field = "select-tagsij12"

        visibility_toggle = view.locator(
            "button[lp-show='project-tasks-table:TableVisibility'][aria-label='Choose visible columns']"
        )
        visibility_toggle.click()
        popover = user.locate("[data-role='columns-popover']")
        expect(popover).to_be_visible()
        for field in (radio_field, multi_field):
            toggle = popover.locator(f"input[type='checkbox'][name='{field}']")
            expect(toggle).to_be_visible()
            toggle.set_checked(True)
        visibility_toggle.click()
        expect(popover).to_be_hidden()

        row = table.locator(f"tbody tr[data-key='{task_entity.urlsafe_key}']")
        expect(row).to_be_visible()

        edit_toggle = view.locator("button[lp-show='project-tasks-table:TableEditor']")
        edit_toggle.click()
        expect(table.locator("tbody")).to_have_attribute("data-editing", "true")

        patch_path = f"/tasks/{task_entity.urlsafe_key}/patch"

        def cell_listbox(cell):
            combobox = cell.locator("[lp-select] input[role='combobox']")
            expect(combobox).to_be_visible()
            expect(combobox).to_have_attribute("aria-controls", re.compile(r".+"))
            panel_id = combobox.get_attribute("aria-controls")
            listbox = user.page.locator(f"[role='listbox'][id='{panel_id}']")
            expect(listbox).to_be_visible()
            return listbox

        # Radio field edits via single-select dropdown and auto-commits on pick.
        radio_cell = row.locator(f"td[data-column='{radio_field}']")
        expect(radio_cell).to_have_attribute("data-editable", "true")
        radio_cell.scroll_into_view_if_needed()
        radio_cell.click()
        listbox = cell_listbox(radio_cell)
        expect(radio_cell.locator("input[type='radio']")).to_have_count(0)
        with expect_successful_response(user.page, method="PATCH", path=patch_path):
            listbox.locator("[role='option']", has_text="High").click()
        expect(radio_cell).to_have_attribute("data-edit-value", '"high"')
        expect(radio_cell).to_contain_text("High")

        # Multi-select combobox stays open while toggling options and commits on outside click.
        multi_cell = row.locator(f"td[data-column='{multi_field}']")
        expect(multi_cell).to_have_attribute("data-editable", "true")
        multi_cell.scroll_into_view_if_needed()
        multi_cell.click()
        listbox = cell_listbox(multi_cell)
        listbox.locator("[role='option']", has_text="Featured").click()
        expect(listbox).to_be_visible()
        listbox.locator("[role='option']", has_text="New").click()
        expect(listbox).to_be_visible()

        with expect_successful_response(user.page, method="PATCH", path=patch_path):
            user.locate(project.PROJECT_TITLE).click()
        expect(multi_cell).to_have_attribute("data-edit-value", '["featured","new"]')
        expect(multi_cell).to_contain_text("Featured")
        expect(multi_cell).to_contain_text("New")

        # Both values persist across reload.
        with expect_successful_response(
            user.page, method="GET", path=f"/filters/{project.key}/test"
        ):
            user.reload()
        expect(view).to_have_attribute("initialized", "")

        reloaded_row = table.locator(f"tbody tr[data-key='{task_entity.urlsafe_key}']")
        reloaded_radio = reloaded_row.locator(f"td[data-column='{radio_field}']")
        expect(reloaded_radio).to_have_attribute("data-edit-value", '"high"')
        expect(reloaded_radio).to_contain_text("High")
        reloaded_multi = reloaded_row.locator(f"td[data-column='{multi_field}']")
        expect(reloaded_multi).to_have_attribute(
            "data-edit-value", re.compile(r'^\["featured",\s*"new"\]$')
        )
        expect(reloaded_multi).to_contain_text("Featured")
        expect(reloaded_multi).to_contain_text("New")
    finally:
        _delete_entities_by_key(
            saved_filter_key,
            task_entity.key,
            model_entity.key,
            page_entity.key,
            project.key,
            task_form.key,
        )
