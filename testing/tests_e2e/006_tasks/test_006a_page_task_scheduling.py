from dataclasses import replace
from uuid import uuid4

from playwright.sync_api import expect

from lagniappe.core.definitions import Fetch, FetchReason
from lagniappe.core.entities import Entities
from testing.definitions import Pages, SitePages, Tasks, Users
from testing.definitions.task_definitions import TaskDefinition
from testing.elements import Badges, PostponeDropdown
from testing.resources import Page, Task
from testing.utility.local_time import (
    local_date_iso,
    local_date_plus_days_iso,
)
from testing.utility.network import expect_successful_response


DUE_DATE_BADGE = "[data-role='change-due-date']"
SCHEDULE_BADGE = "[data-role='schedule']"


def _open_schedule_drawer(task):
    drawer = task.open_chip("schedule")
    expect(drawer.locator("input[name='due-date']")).to_be_visible()
    return drawer


def _save_schedule(task, drawer):
    with expect_successful_response(
        task.user.page,
        method="PUT",
        path=f"/tasks/{task.key}/update",
        entity_key=task.key,
    ):
        drawer.locator("[data-role='save-schedule']").click()
    expect(drawer).not_to_be_visible()


def _add_recurring_schedule(task, interval="1", unit="day"):
    drawer = _open_schedule_drawer(task)
    drawer.locator("input[name='recurring']").check()
    expect(drawer.locator("[data-role='recurring']")).to_be_visible()
    drawer.locator("input[name='interval']").fill(interval)
    drawer.locator(f"input[name='unit'][value='{unit}']").check()
    _save_schedule(task, drawer)


def _add_weekly_schedule(task):
    drawer = _open_schedule_drawer(task)
    drawer.locator("input[name='scheduled']").check()
    expect(drawer.locator("[data-role='scheduled']")).to_be_visible()
    drawer.locator("input[name='schedule-type'][value='weekly']").check()
    expect(drawer.locator("[data-role='weekly']")).to_be_visible()
    drawer.locator("input[name='weekly-day-0']").check()
    _save_schedule(task, drawer)


def test_page_task_add_due_date(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_page_task_add_due_date.get(user)
    assignee = Users.create_user.get(user)
    user.go(task)

    task.select_chip_option("assigned_to", assignee)
    Badges.USER.visible(task.element, assignee)

    due_date = local_date_plus_days_iso(4)
    drawer = _open_schedule_drawer(task)
    expect(task.element).to_have_attribute("data-chip-open", "true")
    expect(task.element.locator("[data-role='chip-close']")).to_be_visible()
    # Verify the native DatePicker popover opens from the due-date trigger and closes on selection.
    drawer.locator("[data-role='due-date'] [data-role='date-picker-trigger']").click()
    popover = user.page.locator("[data-role='date-picker-popover']")
    expect(popover).to_be_visible()
    popover.locator("[data-role='dp-today']").click()
    expect(popover).to_be_hidden()
    drawer.locator("input[name='due-date']").fill(due_date)
    _save_schedule(task, drawer)

    expect(task.element.locator(DUE_DATE_BADGE)).to_be_visible()
    expect(task.element.locator(task.CHIP_TRAY)).to_have_attribute(
        "data-due-date", due_date
    )
    Badges.USER.visible(task.element, assignee)

    user.reload()
    task.wait_for_load()
    expect(task.element.locator(DUE_DATE_BADGE)).to_be_visible()
    expect(task.element.locator(task.CHIP_TRAY)).to_have_attribute(
        "data-due-date", due_date
    )
    Badges.USER.visible(task.element, assignee)

    assigned_user = get_user(Users.create_user)
    assigned_home = assigned_user.go(SitePages.HOME)
    _ = assigned_home.task_list
    expect(assigned_user.locate(f"[data-key='{task.key}']")).to_be_visible()


def test_page_task_remove_due_date(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_page_task_remove_due_date.get(user)
    user.go(task)

    drawer = _open_schedule_drawer(task)
    drawer.get_by_role("button", name="Clear").click()
    _save_schedule(task, drawer)

    expect(task.element.locator(DUE_DATE_BADGE)).not_to_be_attached()

    user.reload()
    task.wait_for_load()
    expect(task.element.locator(DUE_DATE_BADGE)).not_to_be_attached()


def test_page_task_due_today(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_page_task_due_today.get(user)
    user.go(task)

    drawer = _open_schedule_drawer(task)
    drawer.get_by_role("button", name="Today").click()
    _save_schedule(task, drawer)

    expect(task.element.locator(DUE_DATE_BADGE)).to_contain_text("Today")

    user.reload()
    task.wait_for_load()
    expect(task.element.locator(DUE_DATE_BADGE)).to_contain_text("Today")


def test_page_task_repeats_when_completed(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_page_task_repeats_when_completed.get(user)
    user.go(task)

    _add_recurring_schedule(task)
    expected_next_due = local_date_plus_days_iso(1)

    with expect_successful_response(
        user.page,
        method="PUT",
        path=f"/tasks/{task.key}/update",
        entity_key=task.key,
    ):
        task.element.locator(task.COMPLETE_TASK_CHECKBOX).click()

    expect(task.element.locator(task.COMPLETE_TASK_CHECKBOX)).not_to_be_checked()
    expect(task.element.locator(DUE_DATE_BADGE)).to_be_visible()
    expect(task.element.locator(task.CHIP_TRAY)).to_have_attribute(
        "data-due-date", expected_next_due
    )

    user.reload()
    task.wait_for_load()
    expect(task.element.locator(task.COMPLETE_TASK_CHECKBOX)).not_to_be_checked()
    expect(task.element.locator(DUE_DATE_BADGE)).to_be_visible()
    expect(task.element.locator(task.CHIP_TRAY)).to_have_attribute(
        "data-due-date", expected_next_due
    )


def test_page_task_add_schedule(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_page_task_add_schedule.get(user)
    user.go(task)

    _add_weekly_schedule(task)

    expect(task.element.locator(SCHEDULE_BADGE)).to_contain_text("weekly")

    user.reload()
    task.wait_for_load()
    expect(task.element.locator(SCHEDULE_BADGE)).to_contain_text("weekly")


def test_page_task_remove_schedule(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_page_task_remove_schedule.get(user)
    user.go(task)

    _add_weekly_schedule(task)

    drawer = _open_schedule_drawer(task)
    drawer.locator("input[name='scheduled']").uncheck()
    _save_schedule(task, drawer)

    expect(task.element.locator(SCHEDULE_BADGE)).not_to_be_attached()

    user.reload()
    task.wait_for_load()
    expect(task.element.locator(SCHEDULE_BADGE)).not_to_be_attached()


def test_page_task_add_recurring(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_page_task_add_recurring.get(user)
    user.go(task)

    _add_recurring_schedule(task, interval="2", unit="week")

    expect(task.element.locator(SCHEDULE_BADGE)).to_contain_text(
        "2 weeks after completion"
    )

    user.reload()
    task.wait_for_load()
    expect(task.element.locator(SCHEDULE_BADGE)).to_contain_text(
        "2 weeks after completion"
    )


# @template pages/tasks.html::task_details
# @template home/tasks.html::task
def test_task_chip_drawer_nested_escape_and_postpone_submenu_reset(get_admin):
    user = get_admin()
    token = uuid4().hex[:8]
    page = Page(
        user=user,
        definition=replace(
            Pages.test_create_page_task.value.definition,
            name=f"Task Nested Escape Page {token}",
        ),
    ).create()
    user_page = Entities.fetch_one(
        user.entity.properties.page.key, request=Fetch.direct()
    )
    task_entity = Entities.TASK.create(
        {
            "name": f"Task Nested Escape {token}",
            "page": page.entity,
            "assigned_to": user_page,
            "due_date": local_date_iso(),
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

    try:
        user.go(task)
        drawer = _open_schedule_drawer(task)
        expect(task.element).to_have_attribute("data-chip-open", "true")

        # Open DatePicker inside the schedule chip drawer.
        dp_trigger = drawer.locator(
            "[data-role='due-date'] [data-role='date-picker-trigger']"
        )
        expect(dp_trigger).to_be_visible()
        dp_trigger.click()
        popover = user.page.locator("[data-role='date-picker-popover']")
        expect(popover).to_be_visible()
        expect(dp_trigger).to_have_attribute("aria-expanded", "true")

        # Escape #1 closes DatePicker and returns focus to trigger while drawer stays open.
        user.page.keyboard.press("Escape")
        expect(popover).to_have_count(0)
        expect(dp_trigger).to_have_attribute("aria-expanded", "false")
        expect(dp_trigger).to_be_focused()
        expect(drawer).to_be_visible()
        expect(task.element).to_have_attribute("data-chip-open", "true")

        # Escape #2 closes the schedule chip drawer.
        user.page.keyboard.press("Escape")
        expect(drawer).to_be_hidden()
        expect(task.element).not_to_have_attribute("data-chip-open", "true")

        # On Home, open PostponeDropdown -> Next Week submenu, press Escape, and verify reset.
        home = user.go(SitePages.HOME)
        task_item = home.task_list.get_item(task)
        expect(task_item).to_be_visible()

        _dropdown, panel = PostponeDropdown.open_next_week(task_item)
        expect(panel.get_by_role("option", name="Back", exact=True)).to_be_visible()
        expect(panel.get_by_role("option", name="Tomorrow", exact=True)).to_have_count(
            0
        )

        user.page.keyboard.press("Escape")
        expect(panel).to_be_hidden()

        _dropdown, panel = PostponeDropdown.open(task_item)
        expect(panel.get_by_role("option", name="Back", exact=True)).to_have_count(0)
        expect(panel.get_by_role("option", name="Tomorrow", exact=True)).to_be_visible()
        expect(
            panel.get_by_role("option", name="Next Week…", exact=True)
        ).to_be_visible()
        expect(
            panel.get_by_role("option", name="No Due Date", exact=True)
        ).to_be_visible()

        user.page.keyboard.press("Escape")
        expect(panel).to_be_hidden()
    finally:
        for key in (task.key, page.key):
            saved = Entities.fetch_one(key, request=Fetch.direct())
            if saved is not None:
                Entities.delete(saved)
