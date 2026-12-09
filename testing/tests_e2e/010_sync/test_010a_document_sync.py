from uuid import uuid4

import pytest
from playwright.sync_api import expect

from testing.definitions import Projects, Users
from testing.elements import Tabs
from testing.utility.network import expect_successful_response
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

    owner.go(project)
    expect(project.editor.text_entry).to_contain_text(text)


def _poll_presence_names(response_info, subscription_id):
    results = response_info.value.json().get("results") or []
    result = next(
        (
            item
            for item in results
            if isinstance(item, dict) and item.get("id") == subscription_id
        ),
        None,
    )
    assert result is not None, results
    payload = result.get("payload") or {}
    users = payload.get("users") or []
    return {entry.get("name") for entry in users if isinstance(entry, dict)}


def test_document_presence_appears_and_clears(get_admin, get_user, browser_failures):
    owner = get_admin()
    collaborator = get_user(Users.admin, creator=owner)
    project = Projects.test_sync_document_presence.get(owner)
    document_sync_id = project.entity.sync_ids["document"]["id"]
    subscription_id = f"document:{document_sync_id}"

    # Presence is document-scoped; the owner must mount and poll the document to join it.
    with expect_poll_result(
        owner.page,
        subscription_id=subscription_id,
        status=None,
    ):
        owner.go(project)
    expect(project.editor.text_entry).to_be_visible()

    with expect_poll_result(
        collaborator.page,
        subscription_id=subscription_id,
        status=None,
    ) as initial_poll:
        collaborator.go(project)
    collaborator_editor = project.editor
    expect(collaborator_editor.text_entry).to_be_visible()
    # The retired toolbar Users presence dropdown stays removed while presence continues syncing.
    expect(collaborator_editor.toolbar.locator("button[title='Users']")).to_have_count(0)
    assert owner.entity.name in _poll_presence_names(initial_poll, subscription_id)

    collaborator.page.wait_for_function(
        "() => !document.fonts || document.fonts.status === 'loaded'"
    )
    with browser_failures.expect_offline(collaborator):
        collaborator.offline = True
        expect(collaborator.locate("[data-role='offline']")).to_be_visible()
    try:
        with expect_successful_response(
            owner.page,
            method="POST",
            path="/l/poll",
            request_payload_contains=(
                f'"closed_documents":["{document_sync_id}"]'
            ),
        ):
            _ = Tabs(owner).tasks

        with expect_poll_result(
            collaborator.page,
            subscription_id=subscription_id,
        ) as cleared_poll:
            collaborator.offline = False
    finally:
        if collaborator.offline:
            collaborator.offline = False

    assert owner.entity.name not in _poll_presence_names(cleared_poll, subscription_id)
    expect(collaborator_editor.toolbar.locator("button[title='Users']")).to_have_count(0)
