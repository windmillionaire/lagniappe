from uuid import uuid4

import pytest
from playwright.sync_api import expect

from testing.definitions import Projects, Users
from testing.utility.polling import expect_poll_result

pytestmark = pytest.mark.e2e


def unique_text(label):
    return f"test-sync-{label}-{uuid4().hex[:8]}"


def document_save_response(text):
    def predicate(response):
        post_data = response.request.post_data or ""
        return (
            response.url.endswith("/l/sync")
            and '"save":true' in post_data
            and text in post_data
        )

    return predicate


def test_two_users_see_document_edits_without_reload(
    get_admin, get_user,
    browser_failures,
):
    owner = get_admin()
    collaborator = get_user(Users.admin, creator=owner)
    project = Projects.test_sync_document_collaboration.get(owner)

    owner.go(project)
    owner_editor = project.editor

    collaborator.go(project)
    collaborator_editor = project.editor
    document_sync_id = project.entity.sync_ids["document"]["id"]

    text = unique_text("live-document-text")
    with browser_failures.expect_offline(collaborator):
        collaborator.offline = True
        expect(collaborator.locate("[data-role='offline']")).to_be_visible()
    owner_editor.clear_text()
    owner_editor.type_text(text)
    owner_editor.wait_for_render()

    with owner.page.expect_response(document_save_response(text)):
        owner_editor.text_entry.blur()

    with expect_poll_result(
        collaborator.page,
        subscription_id=f"document:{document_sync_id}",
    ):
        collaborator.offline = False

    expect(collaborator_editor.text_entry).to_contain_text(text)
    expect(collaborator_editor.text_entry.locator("[data-editor-author]").first).to_have_attribute(
        "data-editor-author", owner.entity.name
    )

    owner.go(project)
    expect(project.editor.text_entry).to_contain_text(text)
