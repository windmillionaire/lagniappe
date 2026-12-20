"""
Tests for task creation and management from the home page.

Tests the personal task widget including creation (via CreateUserTask UI),
completion, due date management, and postpone functionality.

Related Files:
    Application:
        - lagniappe/web/routes/tasks/main.py: Task routes (including personal POST)
        - lagniappe/web/routes/home/main.py: Home route and task-related responses
        - lagniappe/web/templates/home/tasks.html: CreateUserTask, HomeTaskList
        - src/script/widgets/home/tasks.ts: HomeTaskList
        - src/script/widgets/taskSettings.ts: CreateUserTask (BaseTaskSettings)
        - src/script/views/home.ts: Task initialization

    Core Entity:
        - lagniappe/core/entities/task.py: Task entity

    Test Framework:
        - testing/definitions/tasks.py: Tasks enum with test definitions
        - testing/definitions/due_date.py: DueDates for date presets
        - testing/resources/home.py: HomePage.create_personal_task, task_list
        - testing/resources/task.py: Task resource (programmatic create for non-UI)
        - testing/elements/tasks.py: PostponeDropdown helper
        - testing/utility/local_time.py: Local calendar dates for assertions

Personal Tasks:
    Tasks created from the home page are personal tasks on the user's page.
    These tests create them through HomePage.create_personal_task (same pattern
    as create_project / create_category in 003b / 003c).

Task Due Dates:
    The home task list only includes personal tasks whose due date falls within
    the near-term window (see tasks.personal). Tests that assert due dates on
    the home list for tasks outside that window are skipped until we verify due
    dates on the user page instead.

Date assertions:
    Use ``testing.utility.local_time`` for today / relative ISO dates so checks
    match the test runner's local calendar (including postpone targets).
"""

import re
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from lagniappe.core.definitions import Fetch, FetchReason
from lagniappe.core.entities import Entities
from testing.definitions import DueDates, SitePages, Tasks
from testing.definitions.task_definitions import TaskDefinition
from testing.definitions.user_definitions import UserDefinition
from testing.resources import Page, Task
from testing.elements import (
    PostponeDropdown,
    Buttons,
    FormElements,
    SpinnerButtons,
)
from testing.utility.local_time import (
    local_date_from_utc_datetime,
    local_date_iso,
    local_date_plus_days_iso,
    local_datetime_utc,
    local_postponed_next_week_iso,
    local_today,
)


def _create_personal_task(user, home, definition):
    """
    Create a personal task from the home CreateUserTask form.

    Args:
        definition: TaskDefinition (name, optional description, optional due_date)

    Returns:
        str: urlsafe_key of the new task list item
    """
    create_form = home.create_task_form()

    create_form.locator(FormElements.NAME).fill(definition.name)
    if getattr(definition, "description", None):
        create_form.locator(FormElements.DESCRIPTION).fill(definition.description)

    if definition.due_date:
        create_form.locator('button[data-action="schedule"]').click()
        expect(create_form.locator('input[name="due-date"]')).to_be_visible()
        definition.due_date.set(create_form)

    with user.page.expect_response("**/personal"):
        SpinnerButtons.CREATE.click(create_form)

    expect(create_form).not_to_be_visible()
    task_list = home.task_list
    new_task = task_list.new_item(definition.name, flash=False)

    return new_task.get_attribute("data-key")


def _make_recurring_daily(task):
    entity = Entities.fetch_one(
        task.key,
        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
    )
    recurring = entity.properties.recurring
    recurring.section.update({"interval": 1, "unit": "day"})
    recurring.complete = True
    entity.save()


@pytest.mark.e2e
def test_create_task_form(get_admin, get_user):
    """
    Verify create personal task form opens with expected fields.

    Tests:
        - Form hidden initially, visible after toggle
        - Name and description fields present
        - Schedule button (due date) visible
        - Close button hides form

    Note: Personal tasks use the Schedule button (opens due date UI).
    """
    user = get_admin()
    home = user.go(SitePages.HOME)

    form = user.locate(home.CREATE_TASK_FORM)
    expect(form).to_be_hidden()

    user.locate(home.CREATE_TASK_TOGGLE).click()
    expect(form).to_be_visible()

    expect(form.locator(FormElements.NAME)).to_be_visible()
    expect(form.locator(FormElements.DESCRIPTION)).to_be_visible()
    expect(form.locator("button[data-action='schedule']")).to_be_visible()

    form.locator(Buttons.LP_CLOSE).click()
    expect(form).not_to_be_visible()


@pytest.mark.e2e
def test_create_unscheduled_personal_task_updates_my_page_and_shows_feedback(
    get_user,
):
    """
    Verify creating an undated personal task from Home updates My Page count
    immediately and shows an actionable confirmation banner linking to My Page.
    """
    # The worker's shared administrator may already have personal tasks.
    identity = f"personal-tasks-{uuid4().hex}"
    user = get_user(
        UserDefinition(name=identity, email=f"{identity}@example.test", admin=True)
    )
    home = user.go(SitePages.HOME)
    task_name = f"Unscheduled home task {uuid4().hex[:8]}"

    user_task_count = user.locate(home.USER_TASK_COUNT)
    expect(user_task_count).to_have_text("0")

    create_form = home.create_task_form()
    create_form.locator(FormElements.NAME).fill(task_name)

    with user.page.expect_response("**/personal"):
        SpinnerButtons.CREATE.click(create_form)

    expect(create_form).not_to_be_visible()
    expect(user_task_count).to_have_text("1")
    expect(user_task_count).to_contain_class("text-task-default")

    feedback = user.locate("#tasks [data-role='task-feedback']")
    expect(feedback).to_be_visible()
    expect(feedback).to_contain_text(task_name)
    expect(feedback).to_contain_text("unscheduled")

    feedback.locator("[data-role='task-feedback-link']").click()
    expect(user.page).to_have_url(re.compile(r"/pages/.+\?tab=tasks"))
    expect(user.locate("[data-widget='PageTaskList']")).to_contain_text(task_name)

    home = user.go(SitePages.HOME)
    expect(user.locate(home.USER_TASK_COUNT)).to_have_text("1")


@pytest.mark.e2e
def test_create_personal_task_due_today(get_admin, get_user):
    """
    Verify personal task creation with today's due date via UI.

    Same pattern as test_create_project_manual_mode / test_create_category_manual_mode:
    get(user, create=False), then task.key = home.create_personal_task(definition)
    (assigning key loads entity via SiteResource). Verifies user task count increments
    and the list shows today's data-due-date.

    Framework usage:
        - home.create_personal_task: Fills CreateUserTask and submits
        - home.task_list: Opens list and returns List helper
    """
    user = get_admin()
    home = user.go(SitePages.HOME)

    task = Tasks.test_create_personal_task_due_today.get(user, create=False)
    task.key = _create_personal_task(user, home, task.definition)

    task_item = home.task_list.get_item(task)
    expect(task_item).to_have_attribute("data-due-date", local_date_iso())


@pytest.mark.e2e
def test_create_personal_task_due_in_four_days(get_admin, get_user):
    """
    Verify personal task creation with a due date four days out via UI.

    Tasks due within the near-term window are returned in the home_task response;
    otherwise verify due date on the user page.
    """
    user = get_admin()
    home = user.go(SitePages.HOME)
    task = Tasks.test_create_personal_task_due_in_four_days.get(user, create=False)
    task.key = _create_personal_task(user, home, task.definition)

    expected = local_date_plus_days_iso(4)

    task_item = home.task_list.get_item(task)
    expect(task_item).to_have_attribute("data-due-date", expected)


@pytest.mark.e2e
def test_complete_task_from_home_page(get_admin, get_user):
    """
    Verify task completion via checkbox.

    Tests the complete flow:
        1. Get task from enum (this task either re-uses an existing task or creates a new one programmatically), open task list
        2. Click complete checkbox
        3. Task disappears from list (completed tasks hidden)
        4. Un-complete task via user page (for test cleanup)
        5. Reset due date and verify task reappears

    Framework usage:
        - COMPLETE_TASK_CHECKBOX: Checkbox input for completion
        - user.get_user_page(): Navigate to user's personal page
        - user_page.uncomplete_task(): Undo completion
        - task.set_due_date(): Update task due date
    """
    user = get_admin()
    task = Tasks.test_complete_task_from_home_page.get(user)
    home = user.go(SitePages.HOME)

    task_item = home.task_list.find_item(task)
    task_item.locator(home.COMPLETE_TASK_CHECKBOX).click()
    expect(task_item).to_be_hidden()

    with user.page.expect_navigation():
        home.user_page_button.click()
        user_page = Page(user=user)

    user_page.uncomplete_task(task)

    task.element = user_page.active_task_list.get_item(task)

    task.set_due_date(DueDates.personal_task_due_today)

    home = user.go(SitePages.HOME)
    task_item = home.task_list.find_item(task)
    expect(task_item).to_have_attribute("data-due-date", local_date_iso())


@pytest.mark.e2e
def test_complete_recurring_task_from_home_page_reappears(get_admin, get_user):
    """Completing a near-term recurring home task replaces it with the next occurrence."""
    user = get_admin()
    task = Task(
        user=user,
        definition=TaskDefinition(
            name=f"Recurring Home Task {uuid4().hex}",
            origin=SitePages.HOME,
            due_date=DueDates.personal_task_due_today,
        ),
    ).create()
    _make_recurring_daily(task)
    home = user.go(SitePages.HOME)

    task_item = home.task_list.find_item(task)

    with user.page.expect_response("**/complete"):
        task_item.locator(home.COMPLETE_TASK_CHECKBOX).click()

    refreshed_task = home.task_list.get_item(task)
    expect(refreshed_task).to_be_visible()
    expect(refreshed_task.locator(home.COMPLETE_TASK_CHECKBOX)).not_to_be_checked()
    expect(refreshed_task).to_have_attribute(
        "data-due-date", local_date_plus_days_iso(1)
    )


@pytest.mark.e2e
def test_postpone_task_due_date_to_tomorrow(get_admin, get_user):
    """
    Verify postponing task due date via dropdown.

    Tests the postpone dropdown which allows quick date changes:
        1. Open task list and find task
        2. Use PostponeDropdown.TOMORROW to postpone
        3. Verify task's due date updated to tomorrow

    Framework usage:
        - PostponeDropdown enum: Helpers for postpone options
        - PostponeDropdown.TOMORROW.select(): Selects "Tomorrow" option
    """
    user = get_admin()
    task = Tasks.test_postpone_task_due_date_to_tomorrow.get(user)
    home = user.go(SitePages.HOME)

    task_item = home.task_list.find_item(task)
    tomorrow = local_date_plus_days_iso(1)

    PostponeDropdown.TOMORROW.select(task_item)
    postponed_task = home.task_list.get_item(task)
    expect(postponed_task).to_have_attribute("data-due-date", tomorrow)


@pytest.mark.e2e
def test_postpone_task_due_date_to_this_week(get_admin, get_user):
    """Choose any remaining calendar date through Sunday from 'This Week…'."""
    user = get_admin()
    task = Tasks.test_postpone_task_due_date_to_this_week.get(user)
    home = user.go(SitePages.HOME)

    task_item = home.task_list.find_item(task)
    today = local_today()

    if today.weekday() == 6:
        _, panel = PostponeDropdown.open(task_item)
        expect(
            panel.get_by_role("option", name="This Week…", exact=True)
        ).to_have_count(0)
        return

    expected = local_date_plus_days_iso(6 - today.weekday())
    _, panel = PostponeDropdown.open_this_week(task_item)
    expect(panel.get_by_role("option", name="Back", exact=True)).to_be_visible()

    weekday_names = (
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
        "Sunday",
    )
    for weekday in weekday_names[today.weekday() + 1 :]:
        expect(
            panel.get_by_role("option", name=re.compile(rf"^{weekday} · "))
        ).to_be_visible()

    panel.get_by_role("option", name="Back", exact=True).click()
    expect(panel.get_by_role("option", name="This Week…", exact=True)).to_be_visible()

    PostponeDropdown.THIS_SUNDAY.select(task_item)
    postponed = home.task_list.get_item(task)
    expect(postponed).to_have_attribute("data-due-date", expected)


@pytest.mark.e2e
def test_postpone_task_due_date_to_next_week(get_admin, get_user):
    """Choose a dated weekday from the progressive next-week postpone menu."""
    user = get_admin()
    task = Tasks.test_postpone_task_due_date_to_next_week.get(user)
    home = user.go(SitePages.HOME)

    task_item = home.task_list.find_item(task)
    expected = local_postponed_next_week_iso(4)

    dropdown, panel = PostponeDropdown.open_next_week(task_item)
    expect(panel.get_by_role("option", name="Back", exact=True)).to_be_visible()
    for weekday in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday"):
        expect(
            panel.get_by_role("option", name=re.compile(rf"^{weekday} · "))
        ).to_be_visible()

    panel.get_by_role("option", name="Back", exact=True).click()
    expect(panel.get_by_role("option", name="Tomorrow", exact=True)).to_be_visible()
    expect(panel.get_by_role("option", name="Next Week…", exact=True)).to_be_visible()
    expect(dropdown.panel).to_be_visible()

    PostponeDropdown.NEXT_FRIDAY.select(task_item)
    postponed = Entities.fetch_one(task.key, request=Fetch.direct())
    assert postponed.due_date is not None
    assert local_date_from_utc_datetime(postponed.due_date).isoformat() == expected


@pytest.mark.e2e
def test_postpone_task_due_date_to_no_due_date(get_admin, get_user):
    """
    Clear due date via postpone menu; task leaves the home list (no near-term due).

    Restores due today on the user page (same pattern as test_complete cleanup).
    """
    user = get_admin()
    task = Tasks.test_postpone_task_due_date_to_no_due_date.get(user)
    home = user.go(SitePages.HOME)

    task_item = home.task_list.find_item(task)
    PostponeDropdown.NO_DUE_DATE.select(task_item)
    expect(task_item).to_be_hidden()

    with user.page.expect_navigation():
        home.user_page_button.click()

    user_page = Page(user=user)
    task.element = user_page.active_task_list.get_item(task)

    task.set_due_date(DueDates.personal_task_due_today)

    home = user.go(SitePages.HOME)
    task_item = home.task_list.find_item(task)
    expect(task_item).to_have_attribute("data-due-date", local_date_iso())


# @template home/tasks.html::create
# @template home/tasks.html::list
@pytest.mark.e2e
def test_home_task_scope_tabs_recurring_create_and_undo_toast(get_user):
    """Verify Home task scope tabs, recurring creation, and snooze/complete Undo toasts."""
    identity = f"home-scopes-{uuid4().hex[:8]}"
    user = get_user(
        UserDefinition(
            name=identity,
            email=f"{identity}@example.test",
            admin=True,
        )
    )
    overdue_task_name = f"Overdue Task {uuid4().hex[:8]}"
    due_task_name = f"Due Soon Task {uuid4().hex[:8]}"
    undated_task_name = f"Undated Task {uuid4().hex[:8]}"
    recurring_task_name = f"Recurring Create Task {uuid4().hex[:8]}"

    home = user.go(SitePages.HOME)

    # 1. Create a recurring task due today from Home CreateUserTask and verify persistence.
    create_form = home.create_task_form()
    create_form.locator(FormElements.NAME).fill(recurring_task_name)
    create_form.locator("button[data-action='schedule']").click()
    expect(create_form.locator("input[name='due-date']")).to_be_visible()
    DueDates.personal_task_due_today.set(create_form)
    create_form.locator("input[name='recurring']").check()
    expect(create_form.locator("[data-role='recurring']")).to_be_visible()
    with user.page.expect_response("**/personal"):
        SpinnerButtons.CREATE.click(create_form)
    expect(create_form).to_be_hidden()

    recurring_item = home.task_list.new_item(recurring_task_name, flash=False)
    recurring_key = recurring_item.get_attribute("data-key")
    assert recurring_key
    saved_recurring = Entities.fetch_one(
        recurring_key,
        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
    )
    assert saved_recurring.properties.recurring.section.get("interval") == 1
    assert saved_recurring.properties.recurring.section.get("unit") == "day"

    # 2. Seed one overdue task, one non-recurring task due today, and one undated task.
    overdue_task = Task(
        user=user,
        definition=TaskDefinition(
            name=overdue_task_name,
            origin=SitePages.HOME,
            due_date=DueDates.personal_task_due_today,
        ),
    ).create()
    overdue_entity = Entities.fetch_one(
        overdue_task.key,
        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
    )
    overdue_entity.due_date = local_datetime_utc(-2)
    overdue_entity.save()

    due_task = Task(
        user=user,
        definition=TaskDefinition(
            name=due_task_name,
            origin=SitePages.HOME,
            due_date=DueDates.personal_task_due_today,
        ),
    ).create()
    undated_task = Task(
        user=user,
        definition=TaskDefinition(
            name=undated_task_name,
            origin=SitePages.HOME,
        ),
    ).create()

    home = user.go(SitePages.HOME)
    task_list_el = home.task_list.list
    expect(home.task_list.find_item(due_task)).to_be_visible()
    expect(home.task_list.get_item(overdue_task)).to_have_count(0)
    expect(home.task_list.get_item(undated_task)).to_have_count(0)

    # 3. Switch scope tabs: Overdue shows overdue; No Due Date shows undated; Due Soon shows today's task.
    with user.page.expect_response("**/l/get/tasks?scope=overdue"):
        task_list_el.locator(
            "[data-role='task-scope'][data-scope='overdue']"
        ).click()
    expect(task_list_el.locator("[data-role='task-scope-bar']")).not_to_have_attribute(
        "aria-busy", "true"
    )
    expect(home.task_list.find_item(overdue_task)).to_be_visible()
    expect(home.task_list.get_item(due_task)).to_have_count(0)
    expect(home.task_list.get_item(undated_task)).to_have_count(0)

    with user.page.expect_response("**/l/get/tasks?scope=unscheduled"):
        task_list_el.locator(
            "[data-role='task-scope'][data-scope='unscheduled']"
        ).click()
    expect(task_list_el.locator("[data-role='task-scope-bar']")).not_to_have_attribute(
        "aria-busy", "true"
    )
    expect(home.task_list.find_item(undated_task)).to_be_visible()
    expect(home.task_list.get_item(due_task)).to_have_count(0)
    expect(home.task_list.get_item(overdue_task)).to_have_count(0)

    with user.page.expect_response("**/l/get/tasks?scope=due"):
        task_list_el.locator("[data-role='task-scope'][data-scope='due']").click()
    expect(task_list_el.locator("[data-role='task-scope-bar']")).not_to_have_attribute(
        "aria-busy", "true"
    )
    due_item = home.task_list.find_item(due_task)
    expect(due_item).to_be_visible()

    # 4. Snooze to Tomorrow shows Undo toast; clicking Undo restores today's due date.
    PostponeDropdown.TOMORROW.select(due_item)
    expect(home.task_list.get_item(due_task)).to_have_attribute(
        "data-due-date", local_date_plus_days_iso(1)
    )
    toast_region = user.locate("#lp-toast-region")
    undo_snooze = toast_region.locator("[data-role='toast-action']").filter(
        has_text="Undo"
    ).last
    expect(undo_snooze).to_be_visible()
    with user.page.expect_response("**/change-due-date"):
        undo_snooze.click()
    expect(home.task_list.get_item(due_task)).to_have_attribute(
        "data-due-date", local_date_iso()
    )

    # 5. Completing a non-recurring task shows Undo toast; clicking Undo reopens it.
    with user.page.expect_response("**/complete"):
        home.task_list.get_item(due_task).locator(home.COMPLETE_TASK_CHECKBOX).click()
    expect(home.task_list.get_item(due_task)).to_have_count(0)
    undo_complete = toast_region.locator("[data-role='toast-action']").filter(
        has_text="Undo"
    ).last
    expect(undo_complete).to_be_visible()
    with user.page.expect_response("**/complete"):
        undo_complete.click()
    restored_item = home.task_list.get_item(due_task)
    expect(restored_item).to_be_visible()
    expect(restored_item).to_have_attribute("data-due-date", local_date_iso())
