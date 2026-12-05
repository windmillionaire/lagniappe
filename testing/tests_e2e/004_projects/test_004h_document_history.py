"""
Tests for document history and restore functionality.

Verifies that ordinary saves do not create history, explicitly pinned versions
remain restorable, and legacy automatic versions can still be cleared.

Related Files:
    Application:
        - src/script/elements/editor/options/documentHistory.ts: History button
        - lagniappe/core/properties/common_assets.py: Document.save current state
        - lagniappe/web/routes/assets/editor.py: History list/restore endpoints

    Test Framework:
        - testing/elements/editor.py: Editor class
        - testing/resources/project.py: Project resource with editor property
"""

import re
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
import requests
from playwright.sync_api import expect

from lagniappe.core.entities import Entities
from lagniappe.core.definitions import Fetch

from testing.definitions import Projects
from testing.definitions.project_definitions import ProjectDefinition
from testing.elements import Modal
from testing.resources import Project
from testing.utility.network import assert_lagniappe_error_response, expect_successful_response


pytestmark = pytest.mark.e2e


def test_document_saves_do_not_create_automatic_history(get_admin, get_user):
    user = get_admin()
    project = user.go(Projects.test_document_history_created)
    editor = project.editor

    history_button = editor.toolbar.locator("button[title='History']")
    expect(history_button).to_be_visible()
    initial_history = editor.history
    expect(initial_history.get_by_role("option", name="Pin Version")).to_be_visible()
    expect(
        initial_history.get_by_role("option", name="Clear Unpinned Versions")
    ).to_have_count(0)
    history_button.click()
    expect(initial_history).to_be_hidden()

    editor.clear_text()
    editor.type_text("First version of the document")
    editor.blur()

    user.go(project)
    editor = project.editor
    editor.clear_text()
    editor.type_text("Second version of the document")
    editor.blur()

    user.go(project)
    editor = project.editor

    history_button = editor.toolbar.locator("button[title='History']")
    expect(history_button).to_be_visible()
    panel = editor.history
    expect(panel.get_by_role("option", name="Clear Unpinned Versions")).to_have_count(0)
    expect(panel.get_by_role("option", name="Storage backups", exact=True)).to_be_visible()
    expect(panel.get_by_role("option")).to_have_count(2)
    expect(editor.text_entry).to_have_text("Second version of the document")


def test_document_history_restore(get_admin, get_user):
    user = get_admin()
    project = user.go(Projects.test_document_history_restore)
    editor = project.editor

    editor.clear_text()
    editor.type_text("Original content to preserve")
    editor.history.get_by_role("option", name="Pin Version").click()
    pin_form = editor.toolbar.locator("[data-option='pinVersion']")
    pin_form.locator("input[name='name']").fill("Original notes")
    with user.page.expect_response("**/document/history/pin") as pin_response:
        pin_form.locator("button[type='submit']").click()
    assert pin_response.value.ok
    editor.focus()
    editor.blur()

    user.go(project)
    editor = project.editor
    editor.clear_text()
    editor.type_text("Replacement content")
    editor.blur()

    user.go(project)
    editor = project.editor
    assert "Replacement content" in editor.get_text()

    history = editor.history
    expect(history).to_be_visible()
    earliest_history = history.get_by_role("option", name=re.compile(r"Original notes — .+"))
    expect(earliest_history).to_be_visible()

    with user.page.expect_response("**/history/*"):
        earliest_history.click()

    preview = user.page.locator('[data-role="document-version-preview"]')
    expect(preview.locator('[data-role="version-content"]')).to_have_text("Original content to preserve")
    expect(preview.locator('[contenteditable="false"]')).to_be_visible()
    preview.get_by_role("button", name="Back to current").click()
    expect(editor.text_entry).to_have_text("Replacement content")
    editor.history.get_by_role("option", name=re.compile(r"Original notes — .+")).click()
    with expect_successful_response(
        user.page,
        method="POST",
        path="/l/sync",
        request_payload_contains=['"save":true', "Original content to preserve"],
    ):
        preview.get_by_role("button", name="Restore this version").click()
    expect(preview).not_to_be_attached()
    notice = user.page.locator('[data-role="document-version-notice"]')
    expect(notice).to_contain_text("Version restored")
    expect(editor.text_entry).to_contain_text("Original content to preserve")
    notice.get_by_role("button", name="View previous version").click()
    expect(preview.locator('[data-role="version-content"]')).to_have_text("Replacement content")
    expect(notice).to_be_hidden()
    preview.get_by_role("button", name="Back to current").click()
    expect(notice).to_be_visible()
    expect(editor.text_entry).to_have_text("Original content to preserve")
    user.go(project)
    expect(project.editor.text_entry).to_have_text("Original content to preserve")
    # Restored content remains the editable live document, and its recovery pin
    # still offers the version that was current before restoration.
    editor = project.editor
    editor.type_text(" Further edits")
    editor.blur()
    editor.history.get_by_role("option", name=re.compile(r"Before document restore — .+")).click()
    expect(preview.locator('[data-role="version-content"]')).to_have_text("Replacement content")
    preview.get_by_role("button", name="Back to current").click()
    expect(editor.text_entry).to_contain_text("Further edits")


# @template delete/document_history.html::confirmation
def test_pin_and_clear_document_history(get_admin, get_user, browser_failures):
    user = get_admin()
    project = user.go(Projects.test_document_history_pinned)
    other_project = Projects.test_formatting_persists.get(user)
    editor = project.editor

    editor.clear_text()
    editor.type_text("First automatic version")
    editor.blur()
    # Arrange pre-upgrade automatic history; new ordinary saves no longer
    # produce these records. The browser still owns clearing them below.
    legacy_first = Entities.DOCUMENT_HISTORY.create(Entities.fetch_one(project.key, request=Fetch.direct()))
    Entities.save(legacy_first)

    user.go(project)
    editor = project.editor
    editor.clear_text()
    editor.type_text("Saved live document")
    editor.blur()
    legacy_second = Entities.DOCUMENT_HISTORY.create(Entities.fetch_one(project.key, request=Fetch.direct()))
    Entities.save(legacy_second)

    user.go(project)
    editor = project.editor
    editor.clear_text()
    editor.type_text("Pinned but not saved checkpoint")

    history = editor.history
    history.get_by_role("option", name="Pin Version").click()
    pin_form = editor.toolbar.locator("[data-option='pinVersion']")
    expect(pin_form).to_be_visible()
    pin_url = f"/assets/{project.key}/document/history/pin"
    def is_pin_response(response):
        return (
            response.request.method == "POST"
            and urlsplit(response.url).path == pin_url
        )

    def assert_invalid_pin(message):
        expect(pin_form.locator("[data-role='error']")).to_have_text(message)

    pin_form.locator("input[name='name']").fill("<b> </b>")
    with browser_failures.expect_http_error(
        user,
        status=422,
        path=pin_url,
    ):
        with user.page.expect_response(is_pin_response):
            pin_form.locator("button[type='submit']").click()
        assert_invalid_pin("Version name is required")

    editor.clear_text()
    history = editor.history
    history.get_by_role("option", name="Pin Version").click()
    expect(pin_form).to_be_visible()
    pin_form.locator("input[name='name']").fill("Empty document")
    with browser_failures.expect_http_error(
        user,
        status=422,
        path=pin_url,
    ):
        with user.page.expect_response(is_pin_response):
            pin_form.locator("button[type='submit']").click()
        assert_invalid_pin("Document content is required")

    editor.type_text("Pinned but not saved checkpoint")
    history = editor.history
    history.get_by_role("option", name="Pin Version").click()
    expect(pin_form).to_be_visible()
    pin_form.locator("input[name='name']").fill("Release checkpoint")
    with user.page.expect_response(is_pin_response) as pin_response:
        pin_form.locator("button[type='submit']").click()

    pinned_payload = pin_response.value.json()["entry"]
    expect(pin_form).to_be_hidden()

    editor.clear_text()
    editor.type_text("Edits made after the checkpoint")
    history = editor.history
    pinned_option = history.get_by_role(
        "option", name=re.compile(r"Release checkpoint — .+")
    )
    expect(pinned_option).to_be_visible()
    with user.page.expect_response("**/document/history/*"):
        pinned_option.click()
    preview = user.page.locator('[data-role="document-version-preview"]')
    expect(preview.locator('[data-role="version-content"]')).to_have_text("Pinned but not saved checkpoint")
    preview.get_by_role("button", name="Back to current").click()

    # Keep the parent-scope route boundary here: lower-level entity tests own
    # ordering and cleanup, but cannot exercise the deployed permission route.
    cross_document = requests.get(
        f"{user.page.url.split('/projects/', 1)[0]}/assets/{other_project.key}"
        f"/document/history/{pinned_payload['key']}",
        cookies={
            cookie["name"]: cookie["value"]
            for cookie in user.page.context.cookies()
        },
        headers={"X-Lagniappe-Request": "true"},
        allow_redirects=False,
        timeout=10,
    )
    assert_lagniappe_error_response(cross_document, status=404)
    assert pinned_payload["key"] not in cross_document.text
    assert "Pinned but not saved checkpoint" not in cross_document.text

    history = editor.history
    history.get_by_role("option", name="Clear Unpinned Versions").click()
    modal = Modal(user.page).element
    expect(modal).to_be_visible()
    expect(modal).to_contain_text("clear 2 unpinned versions")
    delete_button = modal.locator("[data-role='delete']")
    with user.page.expect_response("**/document/history/unpinned"):
        delete_button.click()

    expect(modal).to_be_hidden()

    refreshed = editor.history
    expect(
        refreshed.get_by_role("option", name="Clear Unpinned Versions")
    ).to_have_count(0)
    expect(
        refreshed.get_by_role(
            "option", name=re.compile(r"Release checkpoint — .+")
        )
    ).to_be_visible()

    # History is the last toolbar control. Its populated menu must flip to
    # the trigger's end edge when space is tight, and use the start again
    # when a wider viewport makes the preferred placement available.
    history_button = editor.toolbar.get_by_role("combobox", name="History")
    for width, edge in [(1280, "right"), (1920, "left"), (1280, "right")]:
        user.page.set_viewport_size({"width": width, "height": 900})
        user.page.wait_for_function(
            """({button, panel, edge}) => {
                const anchor = document.getElementById(button).getBoundingClientRect();
                const menu = document.getElementById(panel).getBoundingClientRect();
                const gap = menu.top - anchor.bottom;
                return Math.abs(menu[edge] - anchor[edge]) <= 2 &&
                    gap >= 0 && gap <= 24 &&
                    menu.left >= 0 && menu.right <= innerWidth;
            }""",
            arg={
                "button": history_button.get_attribute("id"),
                "panel": refreshed.get_attribute("id"),
                "edge": edge,
            },
        )


# @template projects/document.html::document_tab
def test_storage_backup_preview_is_read_only(get_admin, get_user):
    from uuid import uuid4
    from lagniappe.core.tools.document_crdt import append_fragment
    from testing.resources import Project

    user = get_admin()
    entity = Entities.PROJECT.create({"name": f"test-storage-history-{uuid4().hex[:8]}"})
    snapshot, _ = append_fragment(None, "<p>Retained storage version</p>", "seed")
    entity.properties.document.save(html="<p>Retained storage version</p>", ydoc=snapshot)
    Entities.save(entity)
    snapshot, _ = append_fragment(snapshot, "<p>Current addition</p>", "add")
    entity.properties.document.save(html="<p>Retained storage version</p><p>Current addition</p>", ydoc=snapshot)
    Entities.save_document_checkpoint(entity)
    project = Project(user=user)
    project.entity = entity
    user.go(project)
    editor = project.editor
    expect(editor.text_entry).to_contain_text("Current addition")
    before = Entities.fetch_one(entity.key, request=Fetch.root()).db["assets"]
    with user.page.expect_response("**/history/backups?*") as listing:
        editor.history.get_by_role("option", name="Storage backups", exact=True).click()
    assert listing.value.ok
    backup = user.page.get_by_role("option", name=re.compile(r"Storage backup — .+"))
    expect(backup).to_have_count(1)
    backup.click()
    preview = user.page.locator('[data-role="document-version-preview"]')
    expect(preview.locator('[data-role="version-content"]')).to_have_text("Retained storage version")
    preview.get_by_role("button", name="Back to current").click()
    expect(editor.text_entry).to_contain_text("Current addition")
    assert Entities.fetch_one(entity.key, request=Fetch.root()).db["assets"] == before

    other = Projects.test_formatting_persists.get(user)
    token = listing.value.json()["entries"][0]["key"]
    cross_document = requests.get(
        f"{user.page.url.split('/projects/', 1)[0]}/assets/{other.key}/document/history/backups/{token}",
        cookies={cookie["name"]: cookie["value"] for cookie in user.page.context.cookies()},
        headers={"X-Lagniappe-Request": "true"}, allow_redirects=False, timeout=10,
    )
    assert cross_document.status_code == 422
    assert "Invalid or expired backup" in cross_document.text
    assert "Retained storage version" not in cross_document.text


# @template delete/document_history.html::confirmation
def test_clear_unpinned_history_modal_cancel_escape_and_backdrop_preserve_entries(
    get_admin,
):
    user = get_admin()
    suffix = uuid4().hex[:8]
    project = Project(
        user=user,
        definition=ProjectDefinition(name=f"Clear Unpinned Cancel {suffix}"),
    ).create()
    legacy_entries = []

    try:
        user.go(project)
        editor = project.editor
        editor.clear_text()
        editor.type_text("Version one kept after cancel")
        editor.blur()
        first = Entities.DOCUMENT_HISTORY.create(
            Entities.fetch_one(project.key, request=Fetch.direct())
        )
        Entities.save(first)
        legacy_entries.append(first.key)

        user.go(project)
        editor = project.editor
        editor.clear_text()
        editor.type_text("Version two kept after cancel")
        editor.blur()
        second = Entities.DOCUMENT_HISTORY.create(
            Entities.fetch_one(project.key, request=Fetch.direct())
        )
        Entities.save(second)
        legacy_entries.append(second.key)

        user.go(project)
        editor = project.editor

        def open_clear_modal():
            history = editor.history
            clear_option = history.get_by_role("option", name="Clear Unpinned Versions")
            expect(clear_option).to_be_visible()
            with expect_successful_response(
                user.page,
                method="GET",
                path=f"/assets/{project.key}/document/history/unpinned",
            ):
                clear_option.click()
            modal = Modal(user.page)
            expect(modal.element).to_be_visible()
            expect(modal.element).to_contain_text("clear 2 unpinned versions")
            expect(modal.element.locator("[lp-control='close']")).to_be_focused()
            return modal

        # Cancel, Escape, and backdrop click all dismiss the modal without clearing entries.
        main_landmark = user.page.locator("body > main")
        for dismiss in (
            lambda modal: modal.close(),
            lambda modal: modal.dismiss_escape(),
            lambda modal: modal.dismiss_backdrop(),
        ):
            modal = open_clear_modal()
            dismiss(modal)
            expect(main_landmark).not_to_have_attribute("inert", "")

        reopened = editor.history
        expect(
            reopened.get_by_role("option", name="Clear Unpinned Versions")
        ).to_be_visible()
        user.page.keyboard.press("Escape")
        expect(reopened).to_be_hidden()

        for entry_key in legacy_entries:
            assert Entities.fetch_one(entry_key, request=Fetch.direct()) is not None
    finally:
        for key in (*legacy_entries, project.key):
            saved = Entities.fetch_one(key, request=Fetch.direct())
            if saved is not None:
                Entities.delete(saved)
