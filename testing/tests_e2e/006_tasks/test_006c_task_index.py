import re
from dataclasses import replace
from uuid import uuid4

import pytest

from playwright.sync_api import expect

from lagniappe.core.definitions import Fetch, FetchReason
from lagniappe.core.entities import Entities

from testing.definitions import Pages, SitePages, Tasks, Users
from testing.definitions.task_definitions import TaskDefinition
from testing.elements import Buttons, Modal
from testing.resources import Page, Task
from testing.utility.local_time import local_date_iso
from testing.utility.network import expect_successful_response, scoped_browser_route

"""
Tests for the Tasks index page (/tasks).

Unit coverage for backend task-index query behavior lives in
``testing/tests_unit/test_010_task_index.py``.

When implemented, verify against:
- lagniappe/templates/tasks/index.html
- lagniappe/templates/tasks/rows.html
- src/script/views/indexes/task.mjs
"""


pytestmark = pytest.mark.e2e

VISIBLE_TASK_ROW = "#table tbody tr[lp-entity]:visible"
TASK_ROW = "#table tbody tr[lp-entity]"
TASK_NAME_CELL = "td[data-column='name']:visible"
SORTING_PANEL = "[data-widget='TableSorting']"
COLUMN_FILTER_BUTTON = "th[data-column='{column}'] button[data-toggle='filter']"


def _row_for(user, task):
    return user.locate(TASK_ROW).filter(has_text=task.definition.name)


def _open_sort_panel(user, column):
    button = user.locate(COLUMN_FILTER_BUTTON.format(column=column))
    expect(button).to_be_visible()
    button.click()
    panel = user.locate(SORTING_PANEL)
    expect(panel.locator(f'input[type="radio"][name="{column}"]').first).to_be_visible()
    return panel


def _select_sort(user, column, direction):
    panel = _open_sort_panel(user, column)
    radio = panel.locator(f'input[type="radio"][name="{column}"][value="{direction}"]')
    expect(radio).to_be_visible()
    radio.check()


def _assert_visible_task_order(user, tasks):
    expected = [task.definition.name for task in tasks]
    name_pattern = re.compile(
        rf"^(?:{'|'.join(re.escape(name) for name in expected)})$"
    )
    titles = user.locate(
        f"{VISIBLE_TASK_ROW} {TASK_NAME_CELL} a[data-role='title']"
    ).filter(has_text=name_pattern)
    expect(titles).to_have_text(expected)


def test_task_index_allows_own_page_only_users(get_user):
    user = get_user(Users.user_no_access)

    task_index = user.go(SitePages.TASK_INDEX)

    expect(user.page).to_have_title("Active Tasks")
    expect(user.locate(task_index.TABLE_BODY)).to_have_attribute("loaded", "")
    expect(
        user.locate(f"{task_index.TABLE_BODY} tr[data-role='empty']")
    ).to_be_visible()


# @template table.html::rows
# @template home/tasks.html::task
def test_assigned_tasks_on_hidden_page_appear_on_home_and_task_index(get_admin, get_user):
    """Live queries include an assignee's dated and undated restricted tasks.

    Waiting for the task-index table to finish loading executes both pagination
    streams. Together with the home list, this crosses every assigned-task
    composite-index query shape against the managed Datastore.
    """
    owner = get_admin()
    due_task = Tasks.test_assigned_due_permission_task.get(owner)
    undated_task = Tasks.test_assigned_permission_task.get(owner)

    assignee = get_user(Users.create_user)
    home = assignee.go(SitePages.HOME)
    expect(home.task_list.get_item(due_task)).to_be_visible()
    expect(home.task_list.get_item(undated_task)).not_to_be_attached()

    task_index = assignee.go(SitePages.TASK_INDEX)
    expect(assignee.locate(task_index.TABLE_BODY)).to_have_attribute("loaded", "")
    expect(_row_for(assignee, due_task)).to_be_visible()
    expect(_row_for(assignee, undated_task)).to_be_visible()


def test_tasks_table_columns(get_admin, get_user):
    user = get_admin()
    Tasks.test_mobile_index_task.get(user)

    user.go(SitePages.TASK_INDEX)

    expected_columns = {
        "completed": "Completed",
        "name": "Name",
        "description": "Description",
        "due_date": "Due Date",
        "assigned_to": "Assigned To",
        "modified": "Modified",
        "selector": "",
    }
    visible_columns = {"completed", "name", "due_date", "modified", "selector"}

    for column, title in expected_columns.items():
        header = user.locate(f"th[data-column='{column}']")
        expect(header).to_be_attached()
        if column in visible_columns:
            expect(header).to_be_visible()
        else:
            expect(header).to_be_hidden()
        if title:
            expect(header.locator("[data-role='title']")).to_have_text(title)

def test_task_index_name_sort_ascending_reorders_rows(get_admin, get_user):
    user = get_admin()
    personal = Tasks.test_task_index_personal_today.get(user)
    page_active = Tasks.test_task_index_page_active.get(user)
    future = Tasks.test_task_index_due_future.get(user)
    user.go(SitePages.TASK_INDEX)

    _select_sort(user, "name", "asc")

    _assert_visible_task_order(user, [future, page_active, personal])


def test_task_index_due_date_sort_filters_to_dated_rows(get_admin, get_user):
    user = get_admin()
    today = Tasks.test_task_index_personal_today.get(user)
    undated = Tasks.test_task_index_page_active.get(user)
    future = Tasks.test_task_index_due_future.get(user)
    user.go(SitePages.TASK_INDEX)

    expect(_row_for(user, undated)).to_be_visible()
    _select_sort(user, "due_date", "asc")

    expect(_row_for(user, undated)).not_to_be_visible()
    _assert_visible_task_order(user, [today, future])


def test_task_index_title_link_opens_backing_page_task(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_task_index_project_linked.get(user)
    user.go(SitePages.TASK_INDEX)

    row = _row_for(user, task)
    expect(row).to_be_visible()
    row.locator("td[data-column='name'] a[data-role='title']").click()

    task_on_page = user.locate(f"li[data-key='{task.key}']")
    expect(task_on_page).to_be_visible()
    expect(task_on_page.locator("[data-role='task-chips']")).to_have_attribute(
        "data-tray-open", "true"
    )


def test_task_route_rewrites_to_page_url_after_focus(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_task_index_page_active.get(user)
    page = task.definition.origin.get(user)
    canonical = re.compile(rf".*/pages/{re.escape(page.key)}$")

    user.go(task)

    task_on_page = user.locate(f"li[data-key='{task.key}']")
    expect(task_on_page).to_be_visible()
    expect(task_on_page.locator("[data-role='task-chips']")).to_have_attribute(
        "data-tray-open", "true"
    )
    expect(user.page).to_have_url(canonical)

    user.page.reload(wait_until="load")
    user.page.wait_for_selector("[lp-view][initialized]")

    expect(user.page).to_have_url(canonical)
    expect(user.locate("#tasks")).to_be_visible()
    expect(task_on_page).to_be_visible()


# @template table.html::row
def test_task_index_delete_task_from_row(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_task_index_delete_from_index.get(user)
    user.go(SitePages.TASK_INDEX)

    row = user.locate(f"{TASK_ROW}[data-key='{task.key}']")
    expect(row).to_be_visible()
    desktop_delete = row.locator(f"td[data-column='delete'] {Buttons.LP_DELETE}")
    mobile_delete = row.locator(f"td[data-column='name'] {Buttons.LP_DELETE}")

    expect(desktop_delete).to_be_visible()
    expect(mobile_delete).to_be_hidden()

    user.mobile = True

    expect(desktop_delete).to_be_hidden()
    expect(mobile_delete).to_be_visible()
    mobile_delete.click()

    Modal(user.page).delete()

    expect(row).not_to_be_visible()

    user.page.reload()
    expect(user.locate("[lp-view]")).to_have_attribute("initialized", "")
    expect(user.locate("#table tbody")).to_have_attribute("loaded", "")
    expect(user.locate(f"{TASK_ROW}[data-key='{task.key}']")).not_to_be_attached()


def test_task_index_quick_edit_updates_editable_cell(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_task_index_page_active.get(user)
    task_original_name = task.entity.name
    try:
        user.go(SitePages.TASK_INDEX)

        row = user.locate(f"{TASK_ROW}[data-key='{task.key}']")
        expect(row).to_be_visible()

        edit_toggle = user.locate("button[lp-show='table:TableEditor']")
        expect(edit_toggle).to_be_visible()
        edit_toggle.click()

        body = user.locate("#table tbody")
        expect(body).to_have_attribute("data-editing", "true")

        cell = row.locator("td[data-column='name']")
        expect(cell).to_have_attribute("data-editable", "true")
        title = cell.locator("a[data-role='title']")
        title.hover()
        expect(title).to_have_css("text-decoration-line", "none")
        title.click()

        name_input = cell.locator("input[name='name']")
        expect(name_input).to_be_visible()

        updated_name = "Task Index Quick Edit Updated"
        name_input.fill(updated_name)
        with user.page.expect_response("**/tasks/*/patch") as patch_response:
            name_input.press("Enter")
        assert patch_response.value.ok, patch_response.value.text()

        expect(cell).to_contain_text(updated_name)

        user.page.reload()
        expect(user.locate("[lp-view]")).to_have_attribute("initialized", "")
        expect(user.locate("#table tbody")).to_have_attribute("loaded", "")
        reloaded_row = user.locate(f"{TASK_ROW}[data-key='{task.key}']")
        expect(reloaded_row.locator("td[data-column='name']")).to_contain_text(
            updated_name
        )
    finally:
        restored = task.refresh_entity(
            request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
        )
        restored.name = task_original_name
        restored.save()


def test_task_index_quick_edit_background_save_preserves_newer_edit(get_admin, get_user):
    user = get_admin()
    first = Tasks.test_task_index_page_active.get(user)
    # A shared personal task may belong to another worker's Administrator,
    # whose Page is correctly read-only to this actor.
    second = Task(user=user, definition=replace(
        Tasks.test_task_index_personal_today.value.definition,
        name=f"Quick edit personal task {uuid4().hex}",
    ))
    second.create()
    first_original_name = first.entity.name
    try:
        user.go(SitePages.TASK_INDEX)

        body = user.locate("#table tbody")
        expect(body).to_have_attribute("loaded", "")
        toggle = user.locate("button[lp-show='table:TableEditor']")
        first_cell = user.locate(f"{TASK_ROW}[data-key='{first.key}'] td[data-column='name']")
        second_cell = user.locate(f"{TASK_ROW}[data-key='{second.key}'] td[data-column='name']")
        first_name = "Background quick edit saved"
        second_name = "Newer quick edit retained"
        first_path = f"/tasks/{first.key}/patch"
        held = []

        toggle.click()
        expect(body).to_have_attribute("data-editing", "true")
        expect(first_cell).to_have_attribute("data-editable", "true")
        expect(second_cell).to_have_attribute("data-editable", "true")
        first_cell.click()
        first_input = first_cell.locator("input[name='name']")
        first_input.fill(first_name)
        with scoped_browser_route(user.page.context, f"**{first_path}", lambda route: held.append(route)):
            try:
                with user.page.context.expect_event(
                    "request",
                    predicate=lambda request: request.method == "PATCH" and request.url.endswith(first_path),
                ):
                    first_input.press("Enter")
                expect(first_cell).to_have_attribute("aria-busy", "true")
                toggle.click()
                expect(body).to_have_attribute("data-editing", "false")
                expect(first_input).not_to_be_attached()

                toggle.click()
                expect(body).to_have_attribute("data-editing", "true")
                second_cell.click()
                second_input = second_cell.locator("input[name='name']")
                second_input.fill(second_name)
                expect(second_input).to_be_focused()

                assert len(held) == 1
                with expect_successful_response(user.page, method="PATCH", path=first_path):
                    held.pop().continue_()
                expect(first_cell).to_contain_text(first_name)
                expect(first_cell).not_to_have_attribute("aria-busy", "true")
                expect(second_input).to_have_value(second_name)
                expect(second_input).to_be_focused()

                with expect_successful_response(
                    user.page, method="PATCH", path=f"/tasks/{second.key}/patch",
                ):
                    second_input.press("Enter")
                expect(second_cell).to_contain_text(second_name)
            finally:
                for route in held:
                    route.continue_()

        user.go(SitePages.TASK_INDEX)
        expect(first_cell).to_contain_text(first_name)
        expect(second_cell).to_contain_text(second_name)
    finally:
        restored = first.refresh_entity(
            request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
        )
        restored.name = first_original_name
        restored.save()
        Entities.delete(second.entity)


def test_task_index_quick_edit_keeps_revealed_completed_column_editable(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_task_index_page_active.get(user)
    user.go(SitePages.TASK_INDEX)

    row = user.locate(f"{TASK_ROW}[data-key='{task.key}']")
    completed = row.locator("td[data-column='completed']")
    expect(row).to_be_visible()
    expect(completed).to_be_visible()

    edit_toggle = user.locate("button[lp-show='table:TableEditor']")
    edit_toggle.click()

    body = user.locate("#table tbody")
    expect(body).to_have_attribute("data-editing", "true")
    expect(completed).to_be_visible()
    expect(
        completed.locator("input[type='checkbox'][name='completed']")
    ).to_be_visible()
    expect(user.locate("[data-role='table-edit-status']")).to_be_visible()

    visibility_toggle = user.locate(
        "button[lp-show='table:TableVisibility'][aria-label='Choose visible columns']"
    )
    visibility_toggle.click()
    visibility = user.locate("[data-role='columns-popover']")
    expect(visibility).to_be_visible()

    completed_toggle = visibility.locator(
        "input[type='checkbox'][name='completed']"
    )
    expect(completed_toggle).to_be_checked()

    description_toggle = visibility.locator(
        "input[type='checkbox'][name='description']"
    )
    description_toggle.set_checked(True)

    expect(completed).to_be_visible()
    expect(body).to_have_attribute("data-editing", "true")
    expect(
        completed.locator("input[type='checkbox'][name='completed']")
    ).to_be_visible()

    visibility_toggle.click()
    expect(visibility).to_be_hidden()
    expect(body).to_have_attribute("data-editing", "true")
    expect(edit_toggle).to_have_attribute("data-editing", "true")

    edit_toggle.click()
    expect(body).to_have_attribute("data-editing", "false")
    expect(completed).to_be_visible()
    expect(user.locate("[data-role='table-edit-status']")).to_have_count(0)


def test_task_index_shows_delayed_loading_skeleton_when_rows_are_slow(get_admin, get_user):
    from config import SETTINGS

    user = get_admin()
    task = Tasks.test_task_index_page_active.get(user)
    held = []

    with scoped_browser_route(
        user.page.context,
        "**/tasks/rows*",
        lambda route: held.append(route),
    ):
        try:
            user.page.goto(
                f"{SETTINGS.test_config['BASE_URL']}/tasks/index",
                wait_until="domcontentloaded",
            )
            loading_rows = user.locate("#table tbody tr[data-role='loading']")
            expect(loading_rows).to_have_count(1, timeout=5000)
            expect(loading_rows.first).to_be_visible()
            expect(loading_rows.first).to_have_text("Loading…")
            expect(user.locate("#table tbody")).to_have_attribute("aria-busy", "true")
        finally:
            for route in held:
                route.continue_()

    expect(user.locate("#table tbody tr[data-role='loading']")).to_have_count(0)
    expect(user.locate("#table tbody")).to_have_attribute("loaded", "")
    expect(_row_for(user, task)).to_be_visible()


# @template tasks/index.html::view_header
# @template table.html::row
# @template home/tasks.html::task
def test_task_index_due_date_completed_quick_edit_cross_view_sync_and_columns_escape(
    get_admin,
):
    user = get_admin()
    token = uuid4().hex[:8]
    page = Page(
        user=user,
        definition=replace(
            Pages.test_create_page_task.value.definition,
            name=f"Task Index Sync Page {token}",
        ),
    ).create()
    user_page = Entities.fetch_one(
        user.entity.properties.page.key, request=Fetch.direct()
    )
    task_entity = Entities.TASK.create(
        {
            "name": f"Task Index Sync {token}",
            "page": page.entity,
            "assigned_to": user_page,
        }
    )
    task_entity = Entities.fetch_one(
        task_entity,
        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
    )
    task_entity.save()
    task = Task(
        user=user,
        definition=TaskDefinition(
            name=task_entity.name, origin=Pages.test_create_page_task
        ),
    )
    task.entity = task_entity
    today_iso = local_date_iso()
    patch_path = f"/tasks/{task.key}/patch"

    try:
        user.go(SitePages.TASK_INDEX)
        expect(user.locate("#table tbody")).to_have_attribute("loaded", "")
        row = user.locate(f"{TASK_ROW}[data-key='{task.key}']")
        expect(row).to_be_visible()

        # TableVisibility (Columns): Escape returns focus & syncs aria-expanded; outside click hides.
        visibility_toggle = user.locate(
            "button[lp-show='table:TableVisibility'][aria-label='Choose visible columns']"
        )
        columns_popover = user.locate("[data-role='columns-popover']")
        expect(visibility_toggle).to_have_attribute("aria-expanded", "false")

        visibility_toggle.click()
        expect(columns_popover).to_be_visible()
        expect(visibility_toggle).to_have_attribute("aria-expanded", "true")
        columns_popover.locator("input[type='checkbox']").first.focus()
        user.page.keyboard.press("Escape")
        expect(columns_popover).to_be_hidden()
        expect(visibility_toggle).to_have_attribute("aria-expanded", "false")
        expect(visibility_toggle).to_be_focused()

        visibility_toggle.click()
        expect(columns_popover).to_be_visible()
        expect(visibility_toggle).to_have_attribute("aria-expanded", "true")
        user.locate("[data-role='page-header'] [data-role='title']").click()
        expect(columns_popover).to_be_hidden()
        expect(visibility_toggle).to_have_attribute("aria-expanded", "false")

        # Quick-edit due_date via DatePicker and verify persistence after reload + Home sync.
        edit_toggle = user.locate("button[lp-show='table:TableEditor']")
        edit_toggle.click()
        expect(user.locate("#table tbody")).to_have_attribute("data-editing", "true")

        due_cell = row.locator("td[data-column='due_date']")
        expect(due_cell).to_have_attribute("data-editable", "true")
        due_cell.click()
        due_input = due_cell.locator("input[name='due_date']")
        dp_trigger = due_cell.locator("[data-role='date-picker-trigger']")
        expect(due_input).to_be_visible()
        expect(dp_trigger).to_be_visible()

        dp_trigger.click()
        dp_popover = user.page.locator("[data-role='date-picker-popover']")
        expect(dp_popover).to_be_visible()
        dp_popover.locator("[data-role='dp-today']").click()
        expect(dp_popover).to_have_count(0)
        expect(due_input).to_have_value(today_iso)

        # Refocus the date input after DatePicker returns focus to its trigger button.
        due_input.focus()
        with expect_successful_response(user.page, method="PATCH", path=patch_path):
            due_input.press("Enter")
        expect(due_cell).to_have_attribute("data-edit-value", f'"{today_iso}"')
        expect(due_cell).not_to_have_text("")

        edit_toggle.click()
        expect(user.locate("#table tbody")).to_have_attribute("data-editing", "false")

        user.page.reload()
        expect(user.locate("[lp-view]")).to_have_attribute("initialized", "")
        expect(user.locate("#table tbody")).to_have_attribute("loaded", "")
        row = user.locate(f"{TASK_ROW}[data-key='{task.key}']")
        expect(row).to_be_visible()
        reloaded_due = row.locator("td[data-column='due_date']")
        expect(reloaded_due).to_have_attribute("data-edit-value", f'"{today_iso}"')
        expect(reloaded_due).not_to_have_text("")

        home = user.go(SitePages.HOME)
        home_item = home.task_list.get_item(task)
        expect(home_item).to_be_visible()
        expect(home_item).to_have_attribute("data-due-date", today_iso)

        # Toggle completed in TaskIndex and verify persistence + cross-view sync on Home & Page.
        user.go(SitePages.TASK_INDEX)
        expect(user.locate("#table tbody")).to_have_attribute("loaded", "")
        row = user.locate(f"{TASK_ROW}[data-key='{task.key}']")
        expect(row).to_be_visible()
        completed_checkbox = row.locator(
            "td[data-column='completed'] input[type='checkbox'][name='completed']"
        )
        expect(completed_checkbox).to_be_visible()
        expect(completed_checkbox).not_to_be_checked()
        with expect_successful_response(user.page, method="PATCH", path=patch_path):
            completed_checkbox.check()
        expect(completed_checkbox).to_be_checked()

        user.page.reload()
        expect(user.locate("[lp-view]")).to_have_attribute("initialized", "")
        expect(user.locate("#table tbody")).to_have_attribute("loaded", "")
        expect(user.locate(f"{TASK_ROW}[data-key='{task.key}']")).not_to_be_attached()

        home = user.go(SitePages.HOME)
        expect(user.locate("#tasks ul[data-widget='HomeTaskList']")).to_have_attribute(
            "loaded", ""
        )
        expect(
            user.locate(f"#tasks ul[data-widget='HomeTaskList'] li[data-key='{task.key}']")
        ).to_have_count(0)
        expect(user.page.get_by_role("button", name="Tasks 0")).to_be_visible()

        user.go(page)
        completed_row = page.completed_task_list.get_item(task)
        expect(completed_row).to_be_visible()
        expect(completed_row).to_have_attribute("data-completed", "true")

        # Reopen the task on its owning Page and verify TaskIndex reflects the reopened state.
        task.element = completed_row
        page.uncomplete_task(task)
        expect(task.element).to_have_attribute("data-completed", "false")

        user.go(SitePages.TASK_INDEX)
        expect(user.locate("#table tbody")).to_have_attribute("loaded", "")
        reopened_row = user.locate(f"{TASK_ROW}[data-key='{task.key}']")
        expect(reopened_row).to_be_visible()
        expect(
            reopened_row.locator(
                "td[data-column='completed'] input[type='checkbox'][name='completed']"
            )
        ).not_to_be_checked()
    finally:
        for key in (task.key, page.key):
            saved = Entities.fetch_one(key, request=Fetch.direct())
            if saved is not None:
                Entities.delete(saved)
