from dataclasses import replace
import re
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from lagniappe.core.definitions import Fetch
from lagniappe.core.entities import Entities
from testing.definitions import Pages, Users
from testing.elements import Modal, Tabs, notifications_panel
from testing.resources import Page
from testing.utility.network import expect_successful_response
from testing.utility.offline import wait_for_offline_mutations, wait_for_sw_precached


pytestmark = pytest.mark.e2e

OFFLINE_INDICATOR = "[data-role='offline']"


def _unique(label):
    return f"{label} {uuid4().hex[:8]}"


def _main_submit(form):
    return form.locator("button[type='submit']:not([data-role])")


def _fill_form_element(form, selector, value):
    field = form.locator(selector)
    field_input = field.locator("input, textarea").first
    if not field_input.is_visible():
        field.locator("[data-role='read']").click()
    expect(field_input).to_be_visible()
    field_input.fill(value)


# @template pages/info.html::info_form
# @template pages/document.html::document_settings
# @template notifications.html::list
def test_page_info_lp_offline_submit_replays_and_notifies(get_admin, browser_failures):
    owner = get_admin()
    page = owner.go(Pages.test_offline_sync_form_page)
    mutation_id = f"update:page:{page.key}"
    updated_name = _unique("Offline page info")

    info_form = page.info_form
    expect(_main_submit(info_form)).to_contain_text("Update Page")

    _ = page.document_tab
    owner.locate(Page.DOCUMENT_SETTINGS_TOGGLE).click()
    document_settings = owner.locate(Page.DOCUMENT_SETTINGS_FORM)
    expect(document_settings).to_be_visible()

    wait_for_sw_precached(owner, "/chunks/submission.js")
    with browser_failures.expect_offline(owner):
        owner.offline = True
        expect(owner.locate(OFFLINE_INDICATOR)).to_be_visible()

        blocked_submit = _main_submit(document_settings)
        expect(blocked_submit).to_be_disabled()
        expect(blocked_submit).to_contain_text("Server Offline")
        expect(blocked_submit.locator("[data-icon='offline']")).to_be_visible()
        expect(blocked_submit).to_have_class(re.compile("opacity-75"))

        _ = Tabs(owner).info
        info_form = page.info_form
        _fill_form_element(info_form, "[id^='sync-text-renderer-']", updated_name)
        owner.page.keyboard.press("Tab")
        info_submit = _main_submit(info_form)
        expect(info_submit.locator("[data-icon='builder.unsaved']")).to_be_visible()
        info_submit.click()
        expect(info_submit).to_contain_text("Queued Sync")
        expect(info_submit.locator("[data-icon='offline']")).to_be_visible()
        wait_for_offline_mutations(owner, record_id=mutation_id, exact=1)

    with owner.page.expect_response("**/pages/*/update", timeout=15000):
        owner.offline = False
    wait_for_offline_mutations(owner, record_id=mutation_id, exact=0)
    expect(info_submit.locator("[data-icon='offline']")).to_have_count(0)
    expect(info_submit).to_contain_text("Update Page")

    saved_page = Entities.fetch_one(page.key, request=Fetch.direct())
    assert saved_page.submission.get("sync-text") == updated_name

    notifications = owner.locate("[data-role='notifications']")
    expect(notifications).to_be_visible(timeout=15000)

    notifications.click()
    panel = notifications_panel(owner.page)
    expect(panel).to_be_visible()
    option = panel.locator("[role='group']").filter(
        has=owner.page.locator("[data-role='target']", has_text=saved_page.name)
    ).filter(
        has=owner.page.locator("[data-role='notification-body']", has_text="Offline page update synced.")
    )
    expect(option).to_be_visible()
    expect(option.locator("[data-role='target']")).to_contain_text(saved_page.name)
    expect(option.locator("[data-role='notification-body']")).to_have_text(
        "Offline page update synced."
    )

    with owner.page.expect_response("**/l/activity/*"):
        option.locator("[data-action='delete-notification']").click()
    expect(option).not_to_be_attached()


# @template pages/info.html::info_form
def test_page_info_replay_reconciles_after_reload(get_admin, browser_failures):
    owner = get_admin()
    page = owner.go(Pages.test_offline_sync_form_page)
    page = page.reload()
    mutation_id = f"update:page:{page.key}"
    updated_submission = _unique("Reloaded offline submission")

    info_form = page.info_form
    submission = info_form.locator("[id^='sync-text-renderer-']")
    original_submission = submission.locator("input").input_value()
    _fill_form_element(info_form, "[id^='sync-text-renderer-']", updated_submission)

    wait_for_sw_precached(owner, "/chunks/submission.js")
    with browser_failures.expect_http_error(
        owner,
        status=503,
        path="/analytics/track",
    ), browser_failures.expect_offline(
        owner,
        ping_count=2,
        max_ping_count=3,
    ):
        owner.offline = True
        expect(owner.locate(OFFLINE_INDICATOR)).to_be_visible()
        info_submit = _main_submit(info_form)
        info_submit.click()
        expect(info_submit).to_contain_text("Queued Sync")
        wait_for_offline_mutations(owner, record_id=mutation_id, exact=1)

        page = page.reload()
        expect(owner.locate(OFFLINE_INDICATOR)).to_be_visible()

        current_form = page.info_form
        current_submission = current_form.locator("[id^='sync-text-renderer-']")
        expect(current_submission.locator("input")).to_have_value(
            original_submission
        )
        current_submit = _main_submit(current_form)
        expect(current_submit).to_contain_text("Update Page")
        expect(current_submit.locator("[data-icon='offline']")).to_have_count(0)

        with owner.page.expect_response("**/pages/*/update", timeout=15000):
            owner.offline = False
        wait_for_offline_mutations(owner, record_id=mutation_id, exact=0)

    marker = current_form.locator("[lp-edited-marker]")
    expect(marker).to_be_visible()
    expect(marker.locator("[data-role='edited-message']")).to_contain_text(
        "Another user has edited this form"
    )
    marker.locator("[data-role='edited-reset']").click()
    modal = Modal(owner.page).element
    expect(modal).to_be_visible()
    expect(modal.get_by_text(updated_submission, exact=True)).to_be_visible()
    saved_choice = modal.locator("[data-revision-source='server']").filter(
        has_text=updated_submission
    )
    expect(saved_choice).to_have_attribute("aria-checked", "true")
    modal.get_by_role("button", name="Use selected values").click()
    expect(modal).to_be_hidden()
    expect(current_form.locator("input[name='sync-text']")).to_have_value(
        updated_submission
    )

    saved_page = Entities.fetch_one(page.key, request=Fetch.direct())
    assert saved_page.properties.submission.form_value["sync-text"] == (
        updated_submission
    )


# @template controls.html::edited_marker
# @template pages/info.html::info_form
def test_offline_submission_conflict_keeps_queue_until_choice(get_admin, get_user, browser_failures):
    owner = get_admin()
    collaborator = get_user(Users.admin, creator=owner)
    page = Page(
        user=owner,
        definition=replace(
            Pages.test_offline_sync_form_page.value.definition,
            name=_unique("Offline conflict page"),
        ),
    ).create()
    try:
        page = owner.go(page)
        mutation_id = f"update:page:{page.key}"
        queued_value = _unique("Queued conflict value")
        saved_value = _unique("Intervening saved value")

        info = page.info_form
        _fill_form_element(info, "[id^='sync-text-renderer-']", queued_value)
        wait_for_sw_precached(owner, "/chunks/submission.js")
        with browser_failures.expect_http_error(
            owner, status=409, path=f"/pages/{page.key}/update"
        ):
            with browser_failures.expect_offline(owner, max_ping_count=3):
                owner.offline = True
                expect(owner.locate(OFFLINE_INDICATOR)).to_be_visible()
                _main_submit(info).click()
                expect(_main_submit(info)).to_contain_text("Queued Sync")
                wait_for_offline_mutations(owner, record_id=mutation_id, exact=1)

                collaborator.page.goto(page.url)
                expect(collaborator.locate("[lp-view]")).to_have_attribute("initialized", "")
                collaborator_info = collaborator.locate(Page.INFO_FORM)
                expect(collaborator_info).to_have_attribute("rendered", "")
                _fill_form_element(
                    collaborator_info,
                    "[id^='sync-text-renderer-']",
                    saved_value,
                )
                with expect_successful_response(
                    collaborator.page,
                    method="PUT",
                    path=f"/pages/{page.key}/update",
                    entity_key=page.key,
                ):
                    _main_submit(collaborator_info).click()
                expect(collaborator_info.locator("input[name='sync-text']")).to_have_value(
                    saved_value
                )

                with owner.page.expect_response("**/pages/*/update", timeout=15000) as replay:
                    owner.offline = False
            assert replay.value.status == 409
            assert replay.value.json()["conflict_kind"] == "offline_fingerprint"

            marker = info.locator("[lp-edited-marker]")
            expect(marker).to_be_visible()
            expect(marker.locator("[data-role='edited-message']")).to_contain_text(
                "Another user has edited this form"
            )
            wait_for_offline_mutations(owner, record_id=mutation_id, exact=1)

        # Verify Close button, Escape, and backdrop dismissal all close FormRevisionModal,
        # return focus to the review trigger, and preserve the unapplied draft/marker/queue.
        review_trigger = marker.locator("[data-role='edited-reset']")
        revision_modal = Modal(owner.page)
        modal = revision_modal.element
        for dismiss in (
            revision_modal.close,
            revision_modal.dismiss_escape,
            revision_modal.dismiss_backdrop,
        ):
            review_trigger.click()
            expect(modal).to_be_visible()
            expect(modal.get_by_text(queued_value, exact=True)).to_be_visible()
            expect(modal.get_by_text(saved_value, exact=True)).to_be_visible()
            dismiss()
            expect(modal).to_be_hidden()
            expect(review_trigger).to_be_focused()
            expect(marker).to_be_visible()
            expect(info.locator("input[name='sync-text']")).to_have_value(queued_value)
            wait_for_offline_mutations(owner, record_id=mutation_id, exact=1)

        with browser_failures.expect_http_error(
            owner, status=409, path=f"/pages/{page.key}/update"
        ):
            with owner.page.expect_response("**/pages/*/update", timeout=15000) as reload_replay:
                page = page.reload()
            assert reload_replay.value.status == 409
            assert reload_replay.value.json()["conflict_kind"] == "offline_fingerprint"
            wait_for_offline_mutations(owner, record_id=mutation_id, exact=1)
            marker = page.info_form.locator("[lp-edited-marker]")
            expect(marker).to_be_visible()
        marker.locator("[data-role='edited-reset']").click()
        modal = Modal(owner.page).element
        expect(modal).to_be_visible()
        expect(modal.get_by_text(queued_value, exact=True)).to_be_visible()
        expect(modal.get_by_text(saved_value, exact=True)).to_be_visible()
        saved_choice = modal.locator("[data-revision-source='server']").filter(
            has_text=saved_value
        )
        queued_choice = modal.locator("[data-revision-source='local']").filter(
            has_text=queued_value
        )
        expect(queued_choice).to_have_attribute("aria-checked", "true")
        saved_choice.click()
        expect(saved_choice).to_have_attribute("aria-checked", "true")
        modal.get_by_role("button", name="Use selected values").click()

        expect(modal).to_be_hidden()
        wait_for_offline_mutations(owner, record_id=mutation_id, exact=0)
        expect(page.info_form.locator("input[name='sync-text']")).to_have_value(saved_value)
    finally:
        saved = Entities.fetch_one(page.key, request=Fetch.direct())
        if saved is not None:
            Entities.delete(saved)
