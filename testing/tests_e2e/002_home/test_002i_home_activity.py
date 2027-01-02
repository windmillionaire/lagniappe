"""E2E coverage for homepage activity, notifications, and offline replay."""

import re
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from lagniappe.core.definitions import Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import notifications as database_notifications
from lagniappe.core.tools.notifications.service import (
    create_ordinary_notification,
    publish_notification_aggregate,
)
from lagniappe.web.start.styles.fonts import FONTS
from testing.definitions import DueDates, Pages, SitePages, Users
from testing.definitions.task_definitions import TaskDefinition
from testing.definitions.user_definitions import UserDefinition
from testing.elements import Buttons, FormElements, List, Modal, notifications_panel
from testing.resources import Task
from testing.utility.network import scoped_browser_route
from testing.utility.offline import (
    wait_for_connectivity_replay,
    wait_for_offline_mutations,
    wait_for_sw_precached,
)
from testing.utility.test_file import TestFile as _TestFile
from testing.utility.local_time import local_date_from_utc_datetime

pytestmark = pytest.mark.e2e


def _unique(label):
    return f"{label} {uuid4().hex[:8]}"


def _activity_item(home, text):
    return home.user.locate(home.NOTE_LIST).locator(":scope > li").filter(has_text=text)


def _task_item(home, text):
    return (
        home.user.locate(home.TASK_LIST)
        .locator("[data-role='task-items'] > li")
        .filter(has_text=text)
    )


def _loaded_activity_list(home):
    activity_list = List(home.user.locate(home.NOTE_LIST))
    assert activity_list.is_loaded
    return activity_list


def _loaded_task_list(home):
    task_list = List(home.user.locate(home.TASK_LIST))
    assert task_list.is_loaded
    return task_list


def _save_note(user, body, visibility="private"):
    note = Entities.NOTE.create(
        {
            "parent": user.entity,
            "user": user.entity,
            "body": body,
            "visibility": visibility,
            "scope": "home",
        }
    )
    Entities.save(note)
    return note


def _save_notification(user, body, target=None, pending=False):
    notification, created = create_ordinary_notification(
        user.entity,
        identifier=f"home-activity-{uuid4().hex}",
        body=body,
        target=target,
    )
    assert created
    publish_notification_aggregate(
        user.entity,
        database_notifications.get_notification_aggregate(user.entity),
    )
    if pending:
        notification.pending = True
        Entities.save(notification)
    return notification


def _save_personal_task(user, name):
    task = Task(
        user=user,
        definition=TaskDefinition(
            name=name,
            origin=SitePages.HOME,
            due_date=DueDates.personal_task_due_today,
        ),
    )
    return task.create()


def _create_text_note_from_home(
    user, home, body, expect_network=True, visible_text=None, visibility=None
):
    home.user.locate(home.CREATE_NOTE_TOGGLE).click()
    form = home.user.locate(home.CREATE_NOTE_FORM)
    expect(form).to_be_visible()
    form.locator("textarea[name='body']").fill(body)
    if visibility:
        form.locator(f"input[name='visibility'][value='{visibility}']").check()
    else:
        expect(
            form.locator("input[name='visibility'][value='private']")
        ).to_be_checked()

    if expect_network:
        with user.page.expect_response("**/l/activity/notes"):
            form.locator("button[type='submit']").click()
    else:
        form.locator("button[type='submit']").click()

    item = _activity_item(home, visible_text or body)
    expect(item).to_have_count(1)
    expect(item).to_be_visible()
    return item


def _create_photo_note_from_home(user, home, body, visibility="private"):
    home.user.locate(home.CREATE_NOTE_TOGGLE).click()
    form = home.user.locate(home.CREATE_NOTE_FORM)
    expect(form).to_be_visible()
    form.locator("textarea[name='body']").fill(body)
    form.locator(f"input[name='visibility'][value='{visibility}']").check()

    with user.page.expect_file_chooser() as chooser_info:
        form.locator("[data-action='add-photo']").click()
    chooser_info.value.set_files(_TestFile("editor_test_image.jpeg").path)
    expect(form.locator("textarea[name='body']")).to_be_visible()
    expect(form.locator("textarea[name='body']")).to_have_value(body)
    expect(form.locator("[data-role='photo-preview']")).to_be_visible()

    with user.page.expect_response("**/l/activity/notes"):
        form.locator("button[type='submit']").click()

    item = _activity_item(home, body)
    expect(item).to_have_count(1)
    expect(item).to_be_visible()
    expect(item.locator("img")).to_be_attached()
    return item


def _create_task_from_home(home, name, expect_network=True):
    home.user.locate(home.CREATE_TASK_TOGGLE).click()
    form = home.user.locate(home.CREATE_TASK_FORM)
    expect(form).to_be_visible()

    form.locator(FormElements.NAME).fill(name)
    form.locator('button[data-action="schedule"]').click()
    expect(form.locator('input[name="due-date"]')).to_be_visible()
    DueDates.personal_task_due_today.set(form)

    if expect_network:
        with home.user.page.expect_response("**/personal"):
            form.locator("button[type='submit']").click()
    else:
        form.locator("button[type='submit']").click()

    item = _task_item(home, name)
    expect(item).to_have_count(1)
    expect(item).to_be_visible()
    return item


def _open_and_close_create_form(home, toggle_selector, form_selector):
    home.user.locate(toggle_selector).click()
    form = home.user.locate(form_selector)
    expect(form).to_be_visible()
    form.locator(Buttons.LP_CLOSE).click()
    expect(form).to_be_hidden()


def _warm_offline_create_widgets(home, *, note=True, task=True):
    wait_for_sw_precached(
        home.user,
        "/chunks/submission.js",
        "/chunks/offline-replay.js",
    )
    if note:
        _open_and_close_create_form(
            home,
            home.CREATE_NOTE_TOGGLE,
            home.CREATE_NOTE_FORM,
        )
    if task:
        _open_and_close_create_form(
            home,
            home.CREATE_TASK_TOGGLE,
            home.CREATE_TASK_FORM,
        )


# @template home/notes.html::list
# @template home/notes.html::empty_note_item
@pytest.mark.e2e_group("home_shared_notes")
def test_home_notes_empty_state_opens_with_hint(get_admin, get_user):
    owner = get_admin()
    suffix = uuid4().hex
    user = get_user(
        UserDefinition(
            name=f"Empty Notes {suffix[:8]}",
            email=f"empty-notes-{suffix}@example.test",
        ),
        creator=owner,
    )
    home = user.go(SitePages.HOME)
    notes_toggle = user.locate(home.NOTE_LIST_TOGGLE)
    notes_list = user.locate(home.NOTE_LIST)

    expect(notes_list).to_be_hidden()
    notes_toggle.click()
    expect(notes_toggle).to_have_attribute("aria-expanded", "true")
    expect(notes_list).to_be_visible()
    empty_item = notes_list.locator("li[data-role='empty']")
    expect(empty_item).to_be_visible()
    expect(empty_item).to_contain_text("No notes yet")

    note_body = _unique("First note after empty hint")
    _create_text_note_from_home(user, home, note_body)
    expect(empty_item).not_to_be_attached()


# @template home/notes.html::list
# @template home/notes.html::note_item
def test_home_notes_exclude_notifications(get_admin, get_user):
    user = get_admin()
    note_body = _unique("Activity note load")
    notification_body = _unique("Activity notification load")
    _save_note(user, note_body)
    _save_notification(user, notification_body)

    home = user.go(SitePages.HOME)
    activity_list = home.activity_list.list

    expect(activity_list).to_contain_text(note_body)
    expect(activity_list).not_to_contain_text(notification_body)
    expect(_activity_item(home, notification_body)).not_to_be_attached()


# @template home/notes.html::add_note_form
# @template notes.html::note_item
@pytest.mark.e2e_group("home_shared_notes")
def test_create_note_body_and_photo_from_home(get_admin, get_user):
    user = get_admin()
    home = user.go(SitePages.HOME)

    raw_body = f"<strong>{_unique('Activity body note')}</strong>"
    visible_body = raw_body.replace("<strong>", "").replace("</strong>", "")
    text_item = _create_text_note_from_home(
        user, home, raw_body, visible_text=visible_body
    )
    text_key = text_item.get_attribute("data-key")
    text_note = Entities.fetch_one(text_key, request=Fetch.direct())

    assert text_note.body == visible_body
    assert text_note.visibility == "private"
    assert text_note.properties.parent.key == user.entity.key
    assert text_note.properties.user.key == user.entity.key
    expect(text_item).to_contain_text(visible_body)
    expect(text_item).not_to_contain_text("<strong>")

    photo_body = _unique("Activity photo note")
    photo_item = _create_photo_note_from_home(
        user, home, photo_body, visibility="everyone"
    )
    photo_note = Entities.fetch_one(
        photo_item.get_attribute("data-key"), request=Fetch.direct()
    )
    try:
        assert photo_note.body == photo_body
        assert photo_note.visibility == "everyone"
        assert photo_note.scope == "home"
        assert "photo" in photo_note.assets
        expect(photo_item).to_contain_text("Everyone")
    finally:
        Entities.delete(photo_note)


# @template home/home.html::create
# @template notes.html::composer
def test_home_note_shared_visibility_is_owner_only(get_user):
    user = get_user(Users.create_user)
    home = user.go(SitePages.HOME)

    expect(user.locate(home.CREATE_NOTE_TOGGLE)).to_be_visible()
    user.locate(home.CREATE_NOTE_TOGGLE).click()
    form = user.locate(home.CREATE_NOTE_FORM)
    expect(form).to_be_visible()
    expect(
        form.locator("input[name='visibility'][value='everyone']")
    ).not_to_be_attached()
    expect(form.locator("input[name='visibility'][value='private']")).to_be_checked()

    private_body = _unique("Private Home note")
    form.locator("textarea[name='body']").fill(private_body)
    with user.page.expect_response("**/l/activity/notes"):
        form.locator("button[type='submit']").click()
    private_item = _activity_item(home, private_body)
    expect(private_item).to_be_visible()
    expect(private_item).to_contain_text("Private")

    reloaded_home = user.go(SitePages.HOME)
    expect(user.locate(reloaded_home.NOTE_LIST)).to_be_visible()
    expect(_activity_item(reloaded_home, private_body)).to_be_visible()


# @template notes.html::note_item
def test_delete_activity_item_from_home(get_admin, get_user):
    user = get_admin()
    other_user = get_user(Users.create_user, creator=user)
    own_body = _unique("Activity note delete")
    other_body = _unique("Other user activity note")
    own_note = _save_note(user, own_body)
    _save_note(other_user, other_body)

    home = user.go(SitePages.HOME)
    activity_list = home.activity_list.list

    own_item = _activity_item(home, own_body)
    expect(own_item).to_be_visible()
    own_item.locator(Buttons.LP_DELETE).click()
    modal = Modal(user.page)
    expect(modal.element).to_contain_text("Delete Note")
    modal.element.get_by_role("button", name="Cancel").click()
    expect(modal.element).to_be_hidden()
    expect(own_item).to_be_visible()

    own_item.locator(Buttons.LP_DELETE).click()
    with user.page.expect_response(
        lambda response: (
            response.request.method == "DELETE"
            and response.url.endswith(f"/l/activity/{own_note.urlsafe_key}")
        )
    ):
        modal.delete()
    expect(own_item).not_to_be_visible()
    expect(activity_list).to_contain_text(other_body)


# @template notes.html::note_item
@pytest.mark.e2e_group("home_shared_notes")
def test_home_note_visibility_across_users(get_admin, get_user):
    owner = get_admin()
    author = get_user(Users.create_user, creator=owner)
    viewer = get_user(Users.create_user_from_index, creator=owner)
    shared_body = _unique("Shared Home note")
    private_body = _unique("Private Home note")
    shared_note = _save_note(author, shared_body, visibility="everyone")
    private_note = _save_note(author, private_body, visibility="private")
    try:
        viewer_home = viewer.go(SitePages.HOME)
        _ = viewer_home.activity_list
        expect(_activity_item(viewer_home, shared_body)).to_be_visible()
        expect(_activity_item(viewer_home, private_body)).not_to_be_attached()

        author_home = author.go(SitePages.HOME)
        _ = author_home.activity_list
        expect(_activity_item(author_home, shared_body)).to_be_visible()
        expect(_activity_item(author_home, private_body)).to_be_visible()

        owner_home = owner.go(SitePages.HOME)
        _ = owner_home.activity_list
        expect(_activity_item(owner_home, private_body)).to_be_visible()
    finally:
        Entities.delete(shared_note, private_note)


# @template notifications.html::item
def test_notification_menu_renders_target_and_preserves_pending_state(get_admin, get_user):
    user = get_admin()
    page = Pages.test_create_page.get(user)
    body = f"{_unique('Notification target pending')} Error:{'x' * 240}"
    notification = _save_notification(user, body, target=page.entity, pending=True)
    report_summary = _unique("Create a category and sort the uploaded files")
    report = Entities.REPORT.create(
        {
            "parent": user.entity,
            "user": user.entity,
            "name": "File three receipts",
            "format_version": 2,
            "status": "ready",
            "pending": False,
            "summary": report_summary,
        }
    )
    report_body = _unique("Plan is ready")
    Entities.save(report)
    _save_notification(user, report_body, target=report)
    assert notification.pending is True
    assert (
        Entities.fetch_one(notification.urlsafe_key, request=Fetch.direct()).pending
        is True
    )

    user.go(SitePages.HOME)
    notifications = user.locate("[data-role='notifications']")
    expect(notifications).to_be_visible(timeout=15000)
    notifications.click()

    panel = notifications_panel(user.page)
    expect(panel).to_be_visible()
    option = panel.locator("[role='group']").filter(has_text=body)
    expect(option).to_be_visible()
    panel_box = panel.bounding_box()
    option_box = option.bounding_box()
    assert panel_box and panel_box["width"] <= 400
    assert option_box and option_box["width"] <= panel_box["width"] + 1

    target = option.locator("[data-role='target']")
    expect(target).to_be_visible()
    expect(target).to_have_attribute("data-kind", "page")
    expect(target).to_contain_text(page.name)
    time_el = option.locator("time[data-role='notification-time']")
    expect(time_el).to_be_visible()
    expect(time_el).to_have_attribute("datetime", re.compile(r"\S+"))
    expect(
        panel.locator("[data-action='notification-settings'] a")
    ).to_be_visible()

    report_option = panel.locator("[role='group']").filter(has_text=report_body)
    expect(report_option).to_be_visible()
    report_target = report_option.locator("[data-role='target']")
    expect(report_target).to_have_attribute(
        "href", f"/tools/reports/{report.urlsafe_key}"
    )
    expect(report_target).to_have_text("File three receipts")
    expect(report_target).to_have_css("font-weight", "600")
    expect(report_option.locator("[data-role='report-summary']")).to_have_text(
        report_summary
    )
    delete_notification = report_option.locator(
        "[data-action='delete-notification']"
    )
    expect(delete_notification).to_have_css("position", "static")
    title_box = report_target.bounding_box()
    delete_box = delete_notification.bounding_box()
    assert title_box and delete_box
    assert abs(
        title_box["y"]
        + title_box["height"] / 2
        - delete_box["y"]
        - delete_box["height"] / 2
    ) <= 2


# @template nav.html::navbar
@pytest.mark.parametrize("reconnect_before_open", [False, True])
def test_notification_menu_deletes_and_clears(
    get_admin, get_user, browser_failures, reconnect_before_open,
):
    owner = get_admin()
    suffix = uuid4().hex
    user = get_user(
        UserDefinition(
            name=f"Notification Clear {suffix[:8]}",
            email=f"notification-clear-{suffix}@example.test",
        ),
        creator=owner,
    )
    first_body = _unique("Notification delete one")
    second_body = _unique("Notification clear rest")
    starting_count = len(Entities.NOTIFICATION.keys_for_parent(user.entity))
    first = _save_notification(user, first_body)
    second = _save_notification(user, second_body)
    user.go(SitePages.HOME)
    notifications = user.locate("[data-role='notifications']")
    expect(notifications).to_be_visible(timeout=15000)
    expect(notifications).to_have_attribute(
        "aria-label", f"Notifications: {starting_count + 2}"
    )
    expect(notifications).to_have_attribute("aria-hidden", "false")
    expect(notifications).to_have_attribute("tabindex", "0")

    if reconnect_before_open:
        with browser_failures.expect_offline(user, max_ping_count=3):
            user.offline = True
            expect(user.locate("[data-role='offline']")).to_be_visible()
        pending = []
        with scoped_browser_route(
            user.page.context, "**/l/ping", lambda route: pending.append(route),
        ):
            try:
                with user.page.expect_request("**/l/ping"):
                    user.offline = False
                notifications.click()
            finally:
                user.offline = False
                for route in pending:
                    route.continue_()
    else:
        notifications.click()
    panel = notifications_panel(user.page)
    expect(panel).to_be_visible()

    clear_all = panel.locator("[data-action='clear-notifications']")
    expect(clear_all).to_be_visible()

    first_option = panel.locator("[role='group']").filter(has_text=first_body)
    expect(first_option).to_be_visible()
    with user.page.expect_response(f"**/l/activity/{first.urlsafe_key}"):
        first_option.locator("[data-action='delete-notification']").click()

    expect(panel).to_be_visible()
    expect(first_option).not_to_be_attached()
    expect(panel).to_contain_text(second_body)
    expect(notifications).to_have_attribute(
        "aria-label", f"Notifications: {starting_count + 1}"
    )

    with user.page.expect_response(
        lambda response: (
            response.request.method == "DELETE"
            and response.url.endswith("/l/notifications")
        )
    ):
        clear_all.click()

    expect(panel).to_be_visible()
    expect(panel.locator("[role='group']:not([data-key^='__'])")).to_have_count(0)
    expect(panel.locator("[data-action='clear-notifications']")).to_have_count(0)
    expect(panel.locator("[data-action='notification-settings']")).to_be_visible()
    expect(panel.locator("[data-role='empty']")).to_have_text(
        "No unread notifications"
    )
    expect(notifications).to_have_attribute("data-visible", "true")
    expect(notifications).to_have_attribute("aria-hidden", "false")
    expect(notifications).to_have_attribute("tabindex", "0")
    expect(notifications).to_have_attribute("aria-label", "Notifications: 0")
    assert Entities.fetch_one(first.urlsafe_key, request=Fetch.root()) is None
    assert Entities.fetch_one(second.urlsafe_key, request=Fetch.root()) is None


# @template home/notes.html::note_item
# @template home/tasks.html::task
def test_offline_home_create_mutations_persist_after_reload(get_admin, get_user, browser_failures):
    user = get_admin()
    home = user.go(SitePages.HOME)
    home = home.reload()

    note_body = _unique("Offline activity note")
    task_name = _unique("Offline activity task")

    _warm_offline_create_widgets(home)

    # The italic font may already be cached before this offline workflow.
    # Account for its cache miss without requiring a font failure to occur.
    with browser_failures.expect_http_error(
        user,
        status=503,
        path=FONTS["source-sans-italic-latin"],
        count=0,
        max_count=1,
    ), browser_failures.expect_http_error(
        user,
        status=503,
        path="/analytics/track",
    ), browser_failures.expect_offline(
        user,
        ping_count=2,
        max_ping_count=3,
    ):
        user.offline = True
        expect(user.locate("[data-role='offline']")).to_be_visible()

        note_item = _create_text_note_from_home(
            user, home, note_body, expect_network=False
        )
        task_item = _create_task_from_home(
            home, task_name, expect_network=False
        )
        expect(note_item).to_have_attribute("data-offline", "true")
        expect(task_item).to_have_attribute("data-offline", "true")
        expect(note_item).to_have_attribute(
            "data-key", re.compile(r"^offline:")
        )
        expect(task_item).to_have_attribute(
            "data-key", re.compile(r"^offline:")
        )
        note_key = note_item.get_attribute("data-key")
        task_key = task_item.get_attribute("data-key")
        note_mutation_id = note_key.removeprefix("offline:")
        task_mutation_id = task_key.removeprefix("offline:")
        wait_for_offline_mutations(
            user, record_id=note_mutation_id, exact=1
        )
        wait_for_offline_mutations(
            user, record_id=task_mutation_id, exact=1
        )

        home = home.reload()

        _loaded_activity_list(home)
        _loaded_task_list(home)
        expect(_activity_item(home, note_body)).not_to_be_attached()
        expect(_task_item(home, task_name)).not_to_be_attached()

        with user.page.expect_response(
            "**/l/activity/notes", timeout=15000
        ), user.page.expect_response("**/personal", timeout=15000):
            user.offline = False

        wait_for_offline_mutations(
            user, record_id=note_mutation_id, exact=0
        )
        wait_for_offline_mutations(
            user, record_id=task_mutation_id, exact=0
        )
    # The queue clears before replay refreshes Home's prefetched lists.
    wait_for_connectivity_replay(user)
    _ = home.activity_list
    expect(_activity_item(home, note_body)).to_be_visible()
    expect(_task_item(home, task_name)).to_be_attached()
    _ = home.task_list
    expect(_task_item(home, task_name)).to_be_visible()


# @template home/notes.html::list
# @template home/tasks.html::list
# @template home/tasks.html::task
def test_offline_home_reload_uses_server_state_until_replay(get_admin, get_user, browser_failures):
    user = get_admin()
    note_body = _unique("Offline cached note")
    task_name = _unique("Offline cached task")
    task = _save_personal_task(user, task_name)
    task_mutation_id = f"complete:{task.key}"
    expected_due_date = local_date_from_utc_datetime(task.entity.due_date).isoformat()

    home = user.go(SitePages.HOME)
    home = home.reload()
    _ = home.task_list
    task_item = _task_item(home, task_name)
    expect(task_item).to_be_visible()
    expect(task_item).to_have_attribute("data-due-date", expected_due_date)

    _warm_offline_create_widgets(home, task=False)

    with browser_failures.expect_http_error(
        user,
        status=503,
        path="/analytics/track",
    ), browser_failures.expect_offline(
        user,
        ping_count=2,
        max_ping_count=3,
    ):
        user.offline = True
        expect(user.locate("[data-role='offline']")).to_be_visible()
        note_item = _create_text_note_from_home(
            user, home, note_body, expect_network=False
        )
        expect(note_item).to_have_attribute("data-offline", "true")
        expect(note_item).to_have_attribute(
            "data-key", re.compile(r"^offline:")
        )
        note_key = note_item.get_attribute("data-key")
        note_mutation_id = note_key.removeprefix("offline:")
        wait_for_offline_mutations(
            user, record_id=note_mutation_id, exact=1
        )
        note_item.locator("[data-action='delete-activity']").click()
        wait_for_offline_mutations(
            user, record_id=note_mutation_id, exact=0
        )
        # Clicking removes the task item optimistically offline, so avoid .check()'s
        # post-click detached-locator verification race.
        task_item.locator("input[data-role='complete']").click()
        expect(note_item).not_to_be_attached()
        expect(task_item).not_to_be_attached()
        wait_for_offline_mutations(
            user, record_id=task_mutation_id, exact=1
        )

        home = home.reload()

        _loaded_activity_list(home)
        _loaded_task_list(home)
        expect(_activity_item(home, note_body)).not_to_be_attached()
        expect(_task_item(home, task_name)).to_be_attached()
        expect(_task_item(home, task_name)).to_have_attribute(
            "data-due-date", expected_due_date
        )

        with user.page.expect_response("**/complete", timeout=15000):
            user.offline = False

        wait_for_offline_mutations(
            user, record_id=task_mutation_id, exact=0
        )
    expect(_task_item(home, task_name)).not_to_be_attached()


# @template home/notes.html::note_item
def test_offline_home_mutations_replay_when_online(get_admin, get_user, browser_failures):
    user = get_admin()
    home = user.go(SitePages.HOME)
    note_body = _unique("Offline replay note")

    _warm_offline_create_widgets(home, task=False)

    with browser_failures.expect_offline(user, max_ping_count=3):
        user.offline = True
        expect(user.locate("[data-role='offline']")).to_be_visible()
        optimistic_item = _create_text_note_from_home(
            user, home, note_body, expect_network=False
        )
        expect(optimistic_item).to_have_attribute(
            "data-key", re.compile(r"^offline:")
        )

    with user.page.expect_response("**/l/activity/notes", timeout=15000):
        user.offline = False

    replayed_item = _activity_item(home, note_body)
    expect(replayed_item).to_be_visible()
    expect(replayed_item).not_to_have_attribute("data-offline", "true")
    expect(replayed_item).to_have_attribute("data-key", re.compile(r"\S+"))
    expect(replayed_item).not_to_have_attribute(
        "data-key", re.compile(r"^offline:")
    )
    replayed_key = replayed_item.get_attribute("data-key")
    assert Entities.fetch_one(replayed_key, request=Fetch.direct()).body == note_body


# @template home/notes.html::note_item
# @template notes.html::note_item
@pytest.mark.e2e_group("home_shared_notes")
def test_home_note_inline_edit_and_non_destructive_promote(get_admin):
    user = get_admin()
    home = user.go(SitePages.HOME)
    initial_body = _unique("Promote source note")
    updated_body = f"{_unique('Edited home note')}\nSecond line details"

    item = _create_text_note_from_home(user, home, initial_body)
    note_key = item.get_attribute("data-key")
    assert note_key
    try:
        item.locator("button[data-action='edit-note']").click()
        edit_form = item.locator("form[data-role='note-edit-form']")
        expect(edit_form).to_be_visible()
        edit_form.locator("textarea[name='body']").fill(updated_body)
        edit_form.locator("input[type='radio'][value='everyone']").check()
        with user.page.expect_response(f"**/l/notes/{note_key}") as update_response:
            edit_form.locator("button[data-role='note-edit-save']").click()
        assert update_response.value.ok

        updated_item = home.user.locate(home.NOTE_LIST).locator(
            f"li[data-key='{note_key}']"
        )
        expect(updated_item.locator("[data-role='note-body']")).to_have_text(
            updated_body
        )
        expect(
            updated_item.locator("[data-role='note-visibility-badge']")
        ).to_contain_text("Everyone")

        # Promote to Task prefills CreateUserTask and leaves the original note intact.
        updated_item.locator(
            "button[data-action='promote-note'][data-promote='task']"
        ).click()
        task_form = user.locate(home.CREATE_TASK_FORM)
        expect(task_form).to_be_visible()
        first_line, second_line = updated_body.split("\n", 1)
        expect(task_form.locator(FormElements.NAME)).to_have_value(first_line)
        expect(task_form.locator(FormElements.DESCRIPTION)).to_have_value(second_line)
        task_form.locator(Buttons.LP_CLOSE).click()
        expect(task_form).to_be_hidden()

        # Reload confirms inline edit persisted and promotion was non-destructive.
        home = user.reload(home)
        _ = home.activity_list
        reloaded_item = home.user.locate(home.NOTE_LIST).locator(
            f"li[data-key='{note_key}']"
        )
        expect(reloaded_item).to_be_visible()
        expect(reloaded_item.locator("[data-role='note-body']")).to_have_text(
            updated_body
        )
        expect(
            reloaded_item.locator("[data-role='note-visibility-badge']")
        ).to_contain_text("Everyone")
    finally:
        saved = Entities.fetch_one(note_key, request=Fetch.direct())
        if saved:
            Entities.delete(saved)
