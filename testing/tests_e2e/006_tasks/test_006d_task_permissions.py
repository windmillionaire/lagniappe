"""
Permission tests for task visibility and task-row edit controls.

Verified against:
- lagniappe/web/templates/pages/tasks.html
- lagniappe/web/routes/tasks/main.py
- lagniappe/core/entities/task.py
"""

from uuid import uuid4

import pytest
from playwright.sync_api import expect

from lagniappe.core.definitions import Action, Fetch, FetchReason
from lagniappe.core.entities import Entities
from testing.definitions import Pages, Tasks, Users
from testing.resources import Task

pytestmark = pytest.mark.e2e


def test_task_route_is_forbidden_without_model_or_page_permission(
    get_admin, get_user, browser_failures
):
    owner = get_admin()
    # GET /tasks/<key> hashes the parent page fingerprint into its ETag, so
    # reserve the parent page alongside the task for parallel E2E isolation.
    Pages.test_create_page_task.get(owner)
    task = Tasks.test_create_page_task.get(owner)

    blocked = get_user(Users.user_no_access)
    with browser_failures.expect_http_error(blocked, status=403, path=task.url):
        blocked.navigate(task.url)
        expect(blocked.page).to_have_title("Error 403")


def test_page_task_viewer_sees_task_without_edit_controls(get_admin, get_user):
    owner = get_admin()
    task = Tasks.test_view_only_page_task.get(owner)

    viewer = get_user(Users.page_acl_one_visible)
    viewer.go(task)

    task_row = viewer.locate(f"[data-key='{task.key}']")
    expect(task_row).to_be_visible()
    complete_checkbox = task_row.locator(Task.COMPLETE_TASK_CHECKBOX)
    expect(complete_checkbox).to_be_visible()
    expect(complete_checkbox).to_be_disabled()
    expect(task_row.locator(Task.SETTINGS_FORM)).not_to_be_attached()
    expect(task_row.locator("button[lp-control='delete']")).not_to_be_attached()
    expect(
        task_row.get_by_role("menuitem", name="Combine with Task")
    ).not_to_be_attached()


# @template pages/tasks.html::task_list
def test_completed_only_task_list_hides_empty_marker(get_admin, get_user):
    owner = get_admin()
    token = uuid4().hex[:8]
    category = Entities.CATEGORY.create({"name": f"Completed only category {token}"})
    category.save()
    page = Entities.PAGE.create(
        {
            "name": f"Completed only page {token}",
            "model": category,
            "categories": [],
            "form": None,
        }
    )
    page.save()
    entity = Entities.TASK.create(
        {"name": f"Completed only task {token}", "page": page}
    )
    entity = Entities.fetch_one(
        entity,
        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
    )
    entity.save()
    task = Task(user=owner)
    task.entity = entity
    try:
        task.mark_completed()

        viewer = get_user(Users.general_models_view_only)
        assert page.allowed(Action.VIEW, user=viewer.entity)
        assert not page.allowed(Action.EDIT, user=viewer.entity)
        viewer.go(task)

        task_list = viewer.locate("[data-widget='PageTaskList']")
        expect(task_list).to_have_attribute("loaded", "")
        expect(
            task_list.locator("[data-role='active-tasks'] li[lp-entity]")
        ).to_have_count(0)
        expect(task_list.locator(f"[data-key='{task.key}']")).to_be_visible()
        expect(task_list.locator("[data-role='empty']")).to_be_hidden()
    finally:
        for key in (entity.key, page.key, category.key):
            saved = Entities.fetch_one(key, request=Fetch.direct())
            if saved is not None:
                Entities.delete(saved)


# @template pages/tasks.html::task
# @template pages/tasks.html::task_form
def test_page_task_viewer_sees_empty_form_structure_without_edit_controls(get_admin, get_user):
    owner = get_admin()
    task = Tasks.test_view_only_page_task_with_empty_form.get(owner)

    viewer = get_user(Users.page_acl_one_visible)
    viewer.go(task)

    task_row = viewer.locate(f"[data-key='{task.key}']")
    expect(task_row).to_be_visible()
    expect(task_row).to_have_attribute("data-completed", "false")
    expect(task_row).to_have_attribute("data-readonly", "true")

    task_form = task.task_form
    expect(task_form).to_be_visible()
    expect(task_form.locator("[data-role='show-autofill']")).to_have_count(0)
    expect(task_form.locator("button[type='submit']")).to_have_count(0)
    complete_checkbox = task_row.locator(Task.COMPLETE_TASK_CHECKBOX)
    expect(complete_checkbox).to_be_visible()
    expect(complete_checkbox).to_be_disabled()
    expect(task_row.locator(Task.SETTINGS_FORM)).not_to_be_attached()
    expect(task_row.locator("button[lp-control='delete']")).not_to_be_attached()

    readonly_field = task_form.locator("[id^='input-textab12'].form-element")
    expect(readonly_field).to_be_visible()
    expect(readonly_field).to_have_attribute("data-mode", "read")
    expect(readonly_field).to_contain_text("Text Field")
    expect(readonly_field).to_contain_text("Not provided")
    expect(readonly_field.locator("input")).to_have_count(0)


def test_assigned_user_can_work_their_assigned_task(get_admin, get_user):
    owner = get_admin()
    assignee = get_user(Users.create_user)
    Tasks.test_filter_by_assigned_user.get(owner)
    task = Tasks.test_assigned_permission_task.get(owner)

    assignee.go(task)

    task_row = assignee.locate(f"[data-key='{task.key}']")
    expect(task_row).to_be_visible()
    expect(task_row.locator(Task.COMPLETE_TASK_CHECKBOX)).to_be_visible()
    expect(task_row.locator(Task.CHIP_TRAY)).to_have_attribute("data-tray-open", "true")
    expect(task_row.locator(Task.CHIP_TRAY_TOGGLE)).to_be_visible()
