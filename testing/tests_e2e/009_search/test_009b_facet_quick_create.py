import re
from urllib.parse import quote
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from lagniappe.core.definitions import Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.entities.category import UNCATEGORIZED_PAGES_NAME
from testing.definitions import Categories, Pages, Projects, SitePages, Users
from testing.definitions.user_definitions import UserDefinition
from testing.elements import (
    FormElements,
    FormSelect,
    Select,
    SpinnerButtons,
)
from testing.resources import Page

pytestmark = pytest.mark.e2e


def _unique(label):
    return f"test-quick-create-{label}-{uuid4().hex[:8]}"


def _set_owner_task_assignment_opt_in(owner, enabled):
    owner_page = Page(user=owner, definition=owner.definition)
    owner_page.entity = owner.entity.page
    owner.go(owner_page)
    owner.locate(owner_page.USER_SETTINGS_TOGGLE).first.click()
    settings = owner.locate(owner_page.USER_SETTINGS_FORM)
    expect(settings).to_have_attribute("initialized", "")
    expect(settings).to_be_visible()
    checkbox = settings.locator("input[name='allow_task_assignments']")
    checkbox.set_checked(enabled)
    with owner.page.expect_response("**/pages/*/update"):
        SpinnerButtons.UPDATE.click(settings)
    owner.page.wait_for_load_state("load")
    expect(owner.locate("[lp-view]")).to_have_attribute("initialized", "")


def _fetch_json(user, path, method="GET", data=None):
    return user.page.evaluate(
        """async ({ path, method, data }) => {
            const csrfMethods = new Set(["POST", "PUT", "PATCH", "DELETE"]);
            const bodyMethods = new Set(["POST", "PUT", "PATCH"]);
            const formBody = () => {
                const body = new FormData();
                for (const [key, value] of Object.entries(data || {})) {
                    body.append(key, value);
                }
                return body;
            };
            const send = async () => {
                const headers = { "X-Lagniappe-Request": "true" };
                if (csrfMethods.has(method)) {
                    headers["X-CSRFToken"] =
                        document.getElementById("token")?.value || "";
                }
                return fetch(path, {
                    method,
                    credentials: "include",
                    headers,
                    body: bodyMethods.has(method) ? formBody() : undefined,
                });
            };

            let response = await send();
            if (response.status === 400 && csrfMethods.has(method)) {
                const tokenResponse = await fetch("/l/token");
                const token = await tokenResponse.text();
                const tokenElt = document.getElementById("token");
                if (tokenElt) tokenElt.value = token;
                response = await send();
            }

            const text = await response.text();
            return {
                status: response.status,
                json: text ? JSON.parse(text) : null,
                text,
            };
        }""",
        {"path": path, "method": method, "data": data or {}},
    )


def _quick_create_option(user, panel, label, name, response_glob):
    option = panel.get_by_role(
        "option",
        name=f"Add New {label}: {name}",
        exact=True,
    )
    expect(option).to_be_visible()

    with user.page.expect_response(response_glob):
        option.click()


def _quick_create_from_select_button(user, select_button, label, name, response_glob):
    panel = select_button.panel(fill=name)
    _quick_create_option(user, panel, label, name, response_glob)
    select_button._expect_selection_text(name)


def _quick_create_from_combobox(user, combobox, label, name, response_glob):
    panel = combobox.open()
    combobox.input.fill(name)
    _quick_create_option(user, panel, label, name, response_glob)
    expect(combobox.input).to_have_attribute("placeholder", re.compile(re.escape(name)))


def test_quick_create_command_requires_opt_in_and_create_permission(get_admin, get_user):
    owner = get_admin()
    owner.go(SitePages.HOME)
    query = _unique("project-command")

    opted_in = _fetch_json(
        owner,
        f"/l/search-index/project?q={quote(query)}&creatable=true",
    )
    assert opted_in["status"] == 200
    assert f"Add New Project: {query}" in opted_in["json"]["results"]

    lookup_only = _fetch_json(owner, f"/l/search-index/project?q={quote(query)}")
    assert lookup_only["status"] == 200
    assert "Add New Project" not in lookup_only["json"]["results"]
    assert "No Results" in lookup_only["json"]["results"]

    viewer = get_user(Users.general_models_view_only, creator=owner)
    viewer.go(SitePages.HOME)
    denied = _fetch_json(
        viewer,
        f"/l/search-index/project?q={quote(query)}&creatable=true",
    )
    assert denied["status"] == 200
    assert "Add New Project" not in denied["json"]["results"]
    assert "No Results" in denied["json"]["results"]


def test_category_search_permission_filter_returns_editable_categories(get_admin, get_user):
    owner = get_admin()
    allowed = Categories.acl_create_allowed.get(owner)
    denied = Categories.acl_create_denied.get(owner)

    user = get_user(Users.single_category_create)
    user.go(SitePages.HOME)

    response = _fetch_json(
        user,
        f"/l/search-index/category?q={quote('acl')}&permission=edit",
    )

    assert response["status"] == 200
    html = response["json"]["results"]
    assert allowed.name in html
    assert denied.name not in html


# @template pages/tasks.html::task_details
def test_user_assign_search_permission_filter_returns_assignable_users(get_admin, get_user):
    owner = get_admin()
    assignable = get_user(Users.assignable_user, creator=owner)
    denied = get_user(Users.create_user, creator=owner)

    assigner = get_user(Users.specific_user_assigner, creator=owner)
    assigner.go(SitePages.HOME)

    response = _fetch_json(
        assigner,
        f"/l/search-index/user?q={quote('User')}&permission=assign",
    )

    assert response["status"] == 200
    html = response["json"]["results"]
    assert assignable.definition.name in html
    assert denied.definition.name not in html

    home = assigner.go(SitePages.HOME)
    with assigner.page.expect_navigation():
        home.user_page_button.click()

    user_page = Page(user=assigner, definition=assigner.definition)
    user_page.entity = assigner.entity.page
    task_elt, _ = user_page.quick_add_task(_unique("assign-filter"))
    task_elt.locator("[data-chip='assigned_to']").click()
    drawer = task_elt.locator("[data-role='chip-drawer']")
    expect(drawer).to_be_visible()
    combobox = drawer.locator("input[role='combobox']")
    with assigner.page.expect_response(
        lambda response: "/l/search-index/user" in response.url
        and "permission=assign" in response.url
    ):
        combobox.fill("User")

    panel = assigner.page.locator("[role='listbox'][data-visible='true']")
    expect(panel).to_be_visible()
    expect(
        panel.get_by_role("option", name=assignable.definition.name, exact=True)
    ).to_be_visible()
    expect(
        panel.get_by_role("option", name=denied.definition.name, exact=True)
    ).not_to_be_attached()


# @template pages/tasks.html::task_details
# @template pages/info.html::user_settings
@pytest.mark.e2e_group("owner")
def test_owner_assignment_opt_in_enables_managed_user_combobox(get_user):
    owner = get_user(Users.OWNER)
    suffix = uuid4().hex
    managed = get_user(
        UserDefinition(
            name=f"Task Assignment User {suffix[:8]}",
            email=f"task-assignment-{suffix}@example.test",
        ),
        creator=owner,
    )
    original_opt_in = owner.entity.allow_task_assignments

    try:
        _set_owner_task_assignment_opt_in(owner, True)

        user_page = Page(user=managed, definition=managed.definition)
        user_page.entity = managed.entity.page
        managed.go(user_page)
        user_page.wait_for_interaction_readiness()
        task_elt, _ = user_page.quick_add_task(_unique("owner-opt-in"))
        assignee_chip = task_elt.locator("[data-chip='assigned_to']")
        expect(assignee_chip).to_be_visible()
        expect(assignee_chip).to_be_enabled()
        assignee_chip.click()
        drawer = task_elt.locator("[data-role='chip-drawer']")
        expect(drawer).to_be_visible()
        combobox = drawer.locator("input[role='combobox']")

        with managed.page.expect_response(
            lambda response: "/l/search-index/user" in response.url
            and "permission=assign" in response.url
        ):
            combobox.fill(owner.definition.name)

        panel = managed.page.locator("[role='listbox'][data-visible='true']")
        expect(panel).to_be_visible()
        expect(
            panel.get_by_role("option", name=owner.definition.name, exact=True)
        ).to_be_visible()
    finally:
        _set_owner_task_assignment_opt_in(owner, original_opt_in)


def test_page_quick_create_uses_visible_uncategorized_pages_category(get_admin, get_user):
    user = get_admin()
    user.go(SitePages.HOME)

    first = _fetch_json(
        user,
        "/l/search-index/page/create",
        method="POST",
        data={"name": _unique("page-one")},
    )
    second = _fetch_json(
        user,
        "/l/search-index/page/create",
        method="POST",
        data={"name": _unique("page-two")},
    )

    assert first["status"] == 200
    assert second["status"] == 200

    first_page = Entities.fetch_one(
        first["json"]["option"]["id"], request=Fetch.direct()
    )
    second_page = Entities.fetch_one(
        second["json"]["option"]["id"], request=Fetch.direct()
    )

    assert first_page.model.name == UNCATEGORIZED_PAGES_NAME
    assert first_page.model.reserved is False
    assert second_page.model.key == first_page.model.key


# @template pages/tasks.html::task_details
def test_project_combobox_quick_create_selects_new_project(get_admin, get_user):
    user = get_admin()
    page = Pages.test_create_page_task.get(user)
    user.go(page)
    project_name = _unique("project-combobox")

    task_elt, task_key = page.quick_add_task(_unique("project-quick-create"))
    task_elt.locator("[data-chip='project']").click()
    drawer = task_elt.locator("[data-role='chip-drawer']")
    expect(drawer).to_be_visible()
    combobox = drawer.locator("input[role='combobox']")
    combobox.fill(project_name)
    panel = user.page.locator("[role='listbox'][data-visible='true']")
    expect(panel).to_be_visible()
    create_option = panel.locator("[role='option'][data-command='create']")
    expect(create_option).to_contain_text(f"Add New Project: {project_name}")
    with (
        user.page.expect_response("**/l/search-index/project/create") as create_resp,
        user.page.expect_response(f"**/tasks/{task_key}/update") as update_resp,
    ):
        create_option.click()
    assert create_resp.value.ok
    assert update_resp.value.ok

    expect(task_elt.locator("[data-chip='project']")).to_contain_text(project_name)


# @template projects/model_tasks.html::create_model_task
def test_model_task_form_selector_quick_creates_form(get_admin, get_user):
    user = get_admin()
    project = Projects.test_create_model_task.get(user)
    user.go(project)

    model_task_name = _unique("model-task")
    form_name = _unique("model-task-form")

    create_form = project.create_model_task_form()
    create_form.locator(FormElements.NAME).fill(model_task_name)
    _quick_create_from_select_button(
        user,
        FormSelect(create_form),
        "Form",
        form_name,
        "**/l/search-index/form/create",
    )

    with user.page.expect_response("**/create-model"):
        SpinnerButtons.CREATE.click(create_form)

    saved_project = Entities.fetch_one(project.key, request=Fetch.direct())
    model_task = next(t for t in saved_project.model_tasks if t.name == model_task_name)
    assert model_task.form.name == form_name
    assert model_task.form.form_type == "task"


# @template home/categories.html::create
def test_home_create_category_form_selector_quick_creates_form(get_admin, get_user):
    user = get_admin()
    home = user.go(SitePages.HOME)
    category_name = _unique("category")
    form_name = _unique("category-form")

    create_form = home.create_category_form()
    create_form.locator(FormElements.NAME).fill(category_name)
    _quick_create_from_select_button(
        user,
        FormSelect(create_form),
        "Form",
        form_name,
        "**/l/search-index/form/create",
    )

    with user.page.expect_response("**/categories/create") as response_info:
        SpinnerButtons.CREATE.click(create_form)

    category_key = home.entity_key_from_response(response_info.value)
    category = Entities.fetch_one(category_key, request=Fetch.direct())
    assert category.form.name == form_name
    assert category.form.form_type == "page"


# @template pages/info.html::info_form
def test_page_info_category_multiselect_quick_creates_category(get_admin, get_user):
    user = get_admin()
    base_category = Categories.test_create_page.get(user).entity
    page_entity = Entities.PAGE.create(
        {"name": _unique("page-info-owner"), "model": base_category}
    )
    page_entity.save()
    page = Page(user=user)
    page.entity = page_entity
    user.go(page)
    page.wait_for_interaction_readiness()
    category_name = _unique("page-info-category")
    original_page = Entities.fetch_one(page.key, request=Fetch.direct())
    original_categories = original_page.categories
    original_category_ids = {category.details["id"] for category in original_categories}
    original_category_names = {category.name for category in original_categories}

    info_form = page.info_form
    category_select = Select(info_form.locator("[data-role='categories']"))
    _quick_create_from_combobox(
        user,
        category_select,
        "Category",
        category_name,
        "**/l/search-index/category/create",
    )
    placeholder = category_select.placeholder
    assert category_name in placeholder
    assert original_category_names <= set(placeholder.split(", "))

    selected_ids = info_form.locator("select[name='category']").evaluate(
        "(select) => Array.from(select.selectedOptions).map((option) => option.value)"
    )
    assert original_category_ids <= set(selected_ids)
    category_select.input.press("Escape")

    with user.page.expect_response("**/update"):
        SpinnerButtons.UPDATE.click(info_form)

    saved_page = Entities.fetch_one(page.key, request=Fetch.direct())
    saved_category_names = {category.name for category in saved_page.categories}
    assert original_category_names <= saved_category_names
    assert category_name in saved_category_names
