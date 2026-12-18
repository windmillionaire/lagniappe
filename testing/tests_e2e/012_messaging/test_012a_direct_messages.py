"""End-to-end managed-user direct-message workflows."""

from dataclasses import replace
import re
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from config import SETTINGS
from lagniappe.core.definitions import Action, Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import notifications as database_notifications
from lagniappe.core.tools.notifications.service import (
    create_ordinary_notification,
    publish_notification_aggregate,
)
from testing.definitions import Groups, Projects, SitePages, Users
from testing.definitions.user_definitions import UserDefinition
from testing.elements import Dropdown, Modal, notifications_panel
from testing.resources import Project
from testing.resources.core import VIEW_INITIALIZATION_TIMEOUT
from testing.utility.network import expect_successful_response
from testing.utility.polling import expect_poll_result


pytestmark = pytest.mark.e2e


def _managed_definition(label):
    suffix = uuid4().hex
    return UserDefinition(
        name=f"{label} {suffix[:8]}",
        email=f"messaging-{label.lower()}-{suffix}@example.test",
        groups=[Groups.assignable_users],
    )


def _restricted_definition(label):
    suffix = uuid4().hex
    return UserDefinition(
        name=f"{label} {suffix[:8]}",
        email=f"messaging-{label.lower()}-{suffix}@example.test",
    )


def _initialized_messages_view(user):
    view = user.locate("[lp-view][data-kind='messages']")
    # Startup loads the conversation list, then opens the selected thread and
    # acknowledges its unread messages before publishing the initialized marker.
    expect(view).to_have_attribute("initialized", "", timeout=2 * VIEW_INITIALIZATION_TIMEOUT)
    return view


def _go_messages(user, conversation_id=None):
    query = f"?with={conversation_id}" if conversation_id else ""
    response = user.page.goto(
        f"{SETTINGS.test_config['BASE_URL']}/messages{query}",
        wait_until="load",
    )
    assert response and response.status == 200
    return _initialized_messages_view(user)


def _send_from_modal(user, recipient, body):
    compose = user.locate("[data-action='compose-message']")
    if compose.is_visible():
        compose.click()
    else:
        user.locate("[data-action='start-conversation']").click()
    dialog = user.locate("[data-role='message-composer']")
    expect(dialog).to_be_visible()
    recipient_input = dialog.locator("input[data-permission='message']")
    textarea = dialog.locator("textarea[name='body']")
    expect(recipient_input).to_have_attribute("data-kind", "user")
    expect(recipient_input).to_have_attribute("id", re.compile(r".+"))
    expect(textarea).to_have_attribute("data-kind", "user")
    recipient_id = recipient_input.get_attribute("id")
    recipient_input.fill(recipient.name)
    results = user.page.locator(
        f"[role='listbox'][aria-labelledby='{recipient_id}'][data-kind='user']"
    )
    expect(results).to_be_visible()
    option = results.locator("[role='option']").filter(
        has_text=recipient.name
    )
    expect(option).to_be_visible()
    option.click()
    expect(textarea).to_be_focused()
    textarea.fill(body)
    with expect_successful_response(
        user.page,
        method="POST",
        path="/l/messages",
    ) as response_info:
        dialog.get_by_role("button", name="Send", exact=True).click()
    response = response_info.value
    assert response.status == 201
    expect(dialog).to_be_hidden()
    return response.json()


def _fetch(user, path, method="GET", data=None):
    return user.page.evaluate(
        """async ({path, method, data}) => {
            const mutating = new Set(["POST", "PUT", "PATCH", "DELETE"]);
            const send = async () => {
                const headers = {"X-Lagniappe-Request": "true"};
                if (mutating.has(method)) {
                    headers["X-CSRFToken"] =
                        document.getElementById("token")?.value || "";
                }
                let body;
                if (data) {
                    body = new FormData();
                    Object.entries(data).forEach(([key, value]) =>
                        body.set(key, value),
                    );
                }
                return fetch(path, {
                    method,
                    credentials: "include",
                    headers,
                    body,
                });
            };
            let response = await send();
            if (response.status === 400 && mutating.has(method)) {
                const token = await (await fetch("/l/token")).text();
                const field = document.getElementById("token");
                if (field) field.value = token;
                response = await send();
            }
            let payload = null;
            try { payload = await response.json(); } catch {}
            return {status: response.status, payload};
        }""",
        {"path": path, "method": method, "data": data},
    )


def test_document_mentions_use_anchored_menu_and_profile_links(get_admin, get_user):
    owner = get_admin()
    recipient = get_user(
        UserDefinition(
            name=f"Mention Recipient {uuid4().hex[:8]}",
            email=f"messaging-mention-{uuid4().hex}@example.test",
            groups=[Groups.all_create],
        ),
        creator=owner,
    )
    inaccessible_recipient = get_user(
        _restricted_definition("Mention No Access"), creator=owner
    )
    project = Project(
        user=owner,
        definition=replace(
            Projects.test_sync_document_contract.value.definition,
            name=f"Mention Document {uuid4().hex}",
        ),
    ).create()
    assert not project.entity.allowed(Action.VIEW, user=inaccessible_recipient.entity)
    owner.go(project)
    editor = project.editor
    editor.clear_text()

    popup = owner.locate("[data-role='mention-suggestions']")
    absent_query = f"absent{uuid4().hex}"
    with owner.page.expect_response(
        lambda response: (
            "/l/search-index/user?" in response.url
            and "permission=mention" in response.url
            and response.request.method == "GET"
        )
    ) as empty_response:
        editor.type_text(f"@{absent_query}")
    assert empty_response.value.status == 200
    expect(popup).to_be_visible()
    expect(popup).to_have_attribute("data-kind", "user")
    expect(popup.get_by_role("option", name="No Results")).to_be_visible()

    editor.text_entry.press("Escape")
    expect(popup).to_be_hidden()
    editor.type_text(" still typing")
    editor.blur()
    expect(popup).to_be_hidden()

    editor.clear_text()
    expect(popup).to_be_hidden()
    inaccessible_page_key = inaccessible_recipient.entity.page.urlsafe_key
    with owner.page.expect_response(
        lambda response: (
            "/l/search-index/user?" in response.url
            and "permission=mention" in response.url
            and response.request.method == "GET"
        )
    ) as inaccessible_response:
        editor.type_text(f"@{inaccessible_recipient.name}")
    assert inaccessible_response.value.status == 200

    inaccessible_option = popup.locator(
        f"[role='option'][data-id='{inaccessible_page_key}']"
    )
    expect(inaccessible_option).to_be_visible()
    inaccessible_option.click()
    expect(
        editor.text_entry.locator(
            "a[data-type='lagniappe-mention']"
            f"[data-profile-page='{inaccessible_page_key}']"
        )
    ).to_be_visible()
    editor.blur()

    inaccessible_recipient.go(SitePages.HOME)
    expect(
        inaccessible_recipient.locate("[data-role='notifications']")
    ).to_have_attribute(
        "aria-label",
        "Notifications: 0",
        timeout=15000,
    )

    editor.clear_text()
    expect(popup).to_be_hidden()
    page_key = recipient.entity.page.urlsafe_key
    with owner.page.expect_response(
        lambda response: (
            "/l/search-index/user?" in response.url
            and "permission=mention" in response.url
            and response.request.method == "GET"
        )
    ) as result_response:
        editor.type_text(f"@{recipient.name}")
    assert result_response.value.status == 200

    option = popup.locator(f"[role='option'][data-id='{page_key}']")
    expect(option).to_be_visible()
    owner.page.wait_for_function(
        """([panel, editor]) => {
            const p = panel.getBoundingClientRect();
            const e = editor.getBoundingClientRect();
            return (
                p.width > 0 &&
                p.height > 0 &&
                p.left >= 0 &&
                p.top >= 0 &&
                p.right <= window.innerWidth &&
                p.bottom <= window.innerHeight &&
                p.left >= e.left - 32 &&
                p.left <= e.right + 32 &&
                p.top >= e.top - p.height - 32 &&
                p.top <= e.bottom + 32
            );
        }""",
        arg=[popup.element_handle(), editor.text_entry.element_handle()],
    )
    option.click()

    mention = editor.text_entry.locator(
        f"a[data-type='lagniappe-mention'][data-profile-page='{page_key}']"
    )
    expect(mention).to_have_text(f"@{recipient.name}")
    expect(mention).to_have_attribute("href", f"/pages/{page_key}")
    expect(mention).to_have_attribute(
        "data-recipient", recipient.entity.urlsafe_key
    )
    expect(popup).to_be_hidden()

    document_url = owner.page.url
    mention.click()
    expect(owner.page).to_have_url(document_url)
    link_popover = owner.locate(
        "[data-role='editor-link-popover'][data-link-type='mention']"
    )
    expect(link_popover).to_be_visible()
    expect(link_popover.get_by_role("button", name="Open", exact=True)).to_be_visible()
    expect(link_popover.get_by_role("button", name="Edit", exact=True)).to_have_count(0)
    remove = link_popover.get_by_role("button", name="Remove", exact=True)
    expect(remove).to_be_visible()
    remove.click()
    expect(editor.text_entry.locator("a[data-type='lagniappe-mention']")).to_have_count(0)
    expect(editor.text_entry).to_contain_text(f"@{recipient.name}")


def test_direct_message_lifecycle_is_private_and_restores_after_clear(
    get_admin,
    get_user,
    browser_failures,
):
    owner = get_admin()
    sender = get_user(_managed_definition("Sender"), creator=owner)
    recipient = get_user(_managed_definition("Recipient"), creator=owner)

    recipient.go(SitePages.HOME)
    recipient.locate("button[data-role='nav-menu-trigger']").click()
    expect(recipient.page.get_by_role("menuitem", name="Messages", exact=True)).to_be_visible()
    notifications = recipient.locate("[data-role='notifications']")
    notification_count = recipient.locate("[data-role='notification-count']")
    expect(notification_count).not_to_have_text("...", timeout=15000)
    starting_count = int(notification_count.text_content())
    notifications.click()
    initial_menu = notifications_panel(recipient.page)
    expect(initial_menu).to_be_visible()
    message_user = initial_menu.locator("[data-action='message-user']")
    expect(message_user).to_be_visible()
    expect(
        initial_menu.locator("[role='group']:not([data-key^='__'])")
    ).to_have_count(0)
    expect(
        initial_menu.locator("[data-action='notification-settings']")
    ).to_be_visible()
    message_user.click()
    composer = recipient.locate("[data-role='message-composer']")
    expect(composer).to_be_visible()
    close_button = composer.get_by_role("button", name="Close", exact=True)
    expect(close_button).to_be_visible()
    close_button.click()
    expect(composer).to_be_hidden()

    _go_messages(sender)
    first_body = f"First durable message {uuid4().hex}"
    sent = _send_from_modal(sender, recipient, first_body)
    conversation_id = sent["conversation"]["id"]
    message_id = sent["message"]["id"]
    expect(sender.locate("[data-role='message-history']")).to_contain_text(
        first_body
    )

    recipient.go(SitePages.HOME)
    expect(notifications).to_have_attribute(
        "aria-label", f"Notifications: {starting_count + 1}", timeout=15000
    )
    # Unread messages indicator dot activates inside the navigation menu.
    nav_trigger = recipient.locate("button[data-role='nav-menu-trigger']")
    nav_trigger.click()
    expect(recipient.locate("[data-role='messages-unread-dot']")).to_have_attribute(
        "data-visible", "true", timeout=15000
    )
    nav_trigger.click()
    notifications.click()
    menu = notifications_panel(recipient.page)
    expect(menu).to_be_visible()
    aggregate = menu.locator("[role='group']").filter(
        has_text="1 new message"
    )
    expect(aggregate).to_be_visible()
    with recipient.page.expect_navigation():
        aggregate.get_by_role("link", name="1 new message", exact=True).click()

    _initialized_messages_view(recipient)
    history = recipient.locate("[data-role='message-history']")
    expect(history).to_contain_text(first_body)
    header = recipient.locate("[data-role='message-header']")
    expect(header).to_have_text(sender.name)
    expect(header.locator("a[data-role='message-peer-link']")).to_have_count(0)
    expect(recipient.locate("[data-role='notifications']")).to_have_attribute(
        "aria-label", f"Notifications: {starting_count}", timeout=15000
    )

    live_body = f"Live message {uuid4().hex}"
    with (
        expect_poll_result(
            recipient.page,
            subscription_id="view:channel:messages",
            status="changed",
            timeout=25000,
        ),
        expect_successful_response(
            recipient.page,
            method="POST",
            path=f"/l/messages/conversations/{conversation_id}/read",
        ),
    ):
        _send_from_modal(sender, recipient, live_body)
    expect(history).to_contain_text(live_body)

    message = history.locator(f"article[data-message='{message_id}']")
    message.hover()
    delete_button = message.locator("[data-action='delete-message']")
    expect(delete_button).to_be_visible()
    with recipient.page.expect_response(
        lambda response: (
            response.url.endswith(f"/l/messages/{message_id}")
            and response.request.method == "DELETE"
        )
    ):
        delete_button.click()
    expect(message).not_to_be_attached()

    _go_messages(sender)
    sender_history = sender.locate("[data-role='message-history']")
    expect(sender_history).to_contain_text(first_body)

    # Inline reply submits via Ctrl+Enter shortcut.
    shortcut_body = f"Shortcut reply {uuid4().hex[:8]}"
    reply_box = sender.locate("[data-role='message-reply'] textarea[name='body']")
    reply_box.fill(shortcut_body)
    with expect_successful_response(
        sender.page,
        method="POST",
        path="/l/messages",
    ):
        reply_box.press("Control+Enter")
    expect(sender_history).to_contain_text(shortcut_body)

    _go_messages(recipient, conversation_id)
    conversation_row = recipient.locate(
        f"[data-role='conversation-list'] [data-conversation-row='{conversation_id}']"
    )
    clear_control = conversation_row.get_by_role(
        "button", name=f"Clear conversation with {sender.name}"
    )
    expect(clear_control).to_be_visible()
    expect(
        recipient.locate("[data-role='message-header']").get_by_role(
            "button", name="Clear conversation"
        )
    ).to_have_count(0)
    clear_control.click()
    delete_modal = Modal(recipient.page).element
    expect(delete_modal).to_be_visible()
    expect(
        delete_modal.get_by_role("heading", name="Clear Conversation")
    ).to_be_visible()
    expect(delete_modal).to_contain_text(
        f"clear your conversation with {sender.name} from your message history"
    )
    clear_button = delete_modal.locator("[data-role='delete']")
    expect(clear_button.locator("#spinner[data-role='icon']")).to_have_count(1)
    with recipient.page.expect_response(
        lambda response: (
            response.url.endswith(f"/l/messages/conversations/{conversation_id}")
            and response.request.method == "DELETE"
        )
    ):
        clear_button.click()
    expect(delete_modal).to_be_hidden()
    expect(
        recipient.locate("[data-role='conversation-list'] [data-conversation-row]")
    ).to_have_count(0)

    second_body = f"Message after clear {uuid4().hex}"
    _send_from_modal(sender, recipient, second_body)
    _go_messages(recipient)
    expect(recipient.locate("[data-role='message-history']")).to_contain_text(
        second_body
    )
    expect(recipient.locate("[data-role='message-history']")).not_to_contain_text(
        first_body
    )

    owner.go(SitePages.HOME)
    denied_path = f"/l/messages/conversations/{conversation_id}"
    with browser_failures.expect_http_error(
        owner, status=404, path=denied_path
    ):
        denied = _fetch(owner, denied_path)
    assert denied["status"] == 404

    # A viewer permitted to view the peer's user page gets a clickable peer link.
    _go_messages(owner)
    _send_from_modal(owner, recipient, f"Admin peer link check {uuid4().hex[:8]}")
    owner_peer_link = owner.locate(
        "[data-role='message-header'] a[data-role='message-peer-link']"
    )
    expect(owner_peer_link).to_be_visible()
    expect(owner_peer_link).to_have_text(recipient.name)
    expect(owner_peer_link).to_have_attribute(
        "href", f"/pages/{recipient.entity.page.urlsafe_key}"
    )


@pytest.mark.e2e_group("owner")
def test_owner_cannot_read_other_users_direct_message_conversation(
    get_user,
    browser_failures,
):
    owner = get_user(Users.OWNER)
    sender = get_user(_managed_definition("Private Sender"), creator=owner)
    recipient = get_user(_managed_definition("Private Recipient"), creator=owner)

    _go_messages(sender)
    sent = _send_from_modal(sender, recipient, f"Private DM {uuid4().hex}")
    conversation_id = sent["conversation"]["id"]

    owner.go(SitePages.HOME)
    denied_path = f"/l/messages/conversations/{conversation_id}"
    with browser_failures.expect_http_error(
        owner, status=404, path=denied_path
    ):
        denied = _fetch(owner, denied_path)
    assert denied["status"] == 404


def test_messages_page_uses_mobile_peer_selector_with_inline_reply(get_admin, get_user):
    owner = get_admin()
    user = get_user(_managed_definition("Mobile"), creator=owner, has_touch=True)
    peer = get_user(_managed_definition("Mobile Peer"), creator=owner)
    other_peer = get_user(_managed_definition("Other Mobile Peer"), creator=owner)

    user.mobile = True
    empty_view = _go_messages(user)
    expect(empty_view.locator("[data-role='conversation-selector']")).to_be_hidden()
    expect(empty_view.locator("[data-action='compose-message']")).to_be_hidden()
    empty_pane = empty_view.locator("[data-role='message-history'] [data-role='empty']")
    expect(empty_pane).to_be_visible()
    expect(empty_pane).to_contain_text("No conversations yet")
    start_button = empty_pane.locator("[data-action='start-conversation']")
    expect(start_button).to_be_visible()
    start_button.click()
    composer = user.locate("[data-role='message-composer']")
    expect(composer).to_be_visible()
    composer.get_by_role("button", name="Close", exact=True).click()
    expect(composer).to_be_hidden()

    peer_body = f"Mobile selector {uuid4().hex}"
    _send_from_modal(user, peer, peer_body)
    view = empty_view

    expect(view.locator("[data-role='message-history']")).to_contain_text(peer_body)

    selector = view.locator("[data-role='conversation-selector']")
    expect(selector).to_be_visible()
    expect(selector).to_have_attribute("role", "combobox")
    expect(selector).to_have_attribute("aria-expanded", "false")
    expect(selector).to_contain_text(peer.name)
    expect(view.locator("select[data-role='conversation-selector']")).to_have_count(0)

    other_body = f"Other mobile selector {uuid4().hex}"
    _send_from_modal(user, other_peer, other_body)
    expect(selector).to_contain_text(peer.name)
    expect(view.locator("[data-role='message-history']")).to_contain_text(peer_body)
    expect(view.locator("[data-role='message-history']")).not_to_contain_text(
        other_body
    )

    Dropdown(selector).select_by_name(other_peer.name)
    expect(view.locator("[data-role='message-history']")).to_contain_text(other_body)
    expect(selector).to_contain_text(other_peer.name)
    Dropdown(selector).select_by_name(peer.name)
    expect(view.locator("[data-role='message-history']")).to_contain_text(
        peer_body,
        timeout=15000,
    )
    expect(selector).to_contain_text(peer.name)

    _go_messages(other_peer)
    incoming_other = f"Incoming other peer {uuid4().hex}"
    _send_from_modal(other_peer, user, incoming_other)
    expect(selector).to_contain_text(peer.name)
    expect(view.locator("[data-role='message-history']")).to_contain_text(peer_body)
    expect(view.locator("[data-role='message-history']")).not_to_contain_text(
        incoming_other
    )
    selector_dropdown = Dropdown(selector)
    selector_panel = selector_dropdown.open()
    other_option = selector_panel.get_by_role("option").filter(has_text=other_peer.name)
    expect(other_option).to_contain_text("1 unread", timeout=15000)
    selector.press("Escape")
    expect(selector_panel).to_be_hidden()

    view = _go_messages(user)
    selector = view.locator("[data-role='conversation-selector']")
    expect(selector).to_contain_text(peer.name)
    expect(view.locator("[data-role='conversation-list']")).to_be_hidden()
    expect(view.locator("[data-role='message-header']")).to_be_hidden()
    expect(view.locator("[data-role='message-reply']")).to_have_count(1)
    expect(view.locator("[data-role='message-reply']")).to_be_visible()

    clear_control = view.get_by_role(
        "button", name=f"Clear conversation with {peer.name}"
    )
    expect(clear_control).to_be_visible()
    clear_control.click()
    delete_modal = Modal(user.page).element
    expect(delete_modal).to_be_visible()
    expect(
        delete_modal.get_by_role("heading", name="Clear Conversation")
    ).to_be_visible()
    expect(delete_modal).to_contain_text(
        f"clear your conversation with {peer.name} from your message history"
    )
    delete_modal.get_by_role("button", name="Cancel").click()
    expect(delete_modal).to_be_hidden()


def test_inbound_message_allows_reply_without_compose_permission(get_admin, get_user):
    owner = get_admin()
    recipient = get_user(_restricted_definition("Reply Only"), creator=owner)

    _go_messages(owner)
    incoming = f"Inbound message {uuid4().hex}"
    incoming_message = _send_from_modal(owner, recipient, incoming)

    home = recipient.go(SitePages.HOME)
    home.wait_for_interaction_readiness()
    notifications = recipient.locate("[data-role='notifications']")
    notifications.click()
    menu = notifications_panel(recipient.page)
    expect(menu).to_be_visible()
    expect(menu.locator("[data-action='message-user']")).to_have_count(0)
    aggregate = menu.locator("[role='group']").filter(has_text="1 new message")
    expect(aggregate).to_be_visible()
    with recipient.page.expect_navigation():
        aggregate.get_by_role("link", name="1 new message", exact=True).click()

    view = _initialized_messages_view(recipient)
    expect(view.locator("[data-action='compose-message']")).to_have_count(0)
    expect(view).not_to_contain_text("Messaging unavailable")
    reply = view.locator("[data-role='message-reply']")
    expect(reply).to_be_visible()
    expect(reply).not_to_contain_text("Reply to")
    textarea = reply.get_by_label("Reply", exact=True)
    expect(textarea).to_have_attribute("data-kind", "user")
    response_body = f"Reply message {uuid4().hex}"
    textarea.fill(response_body)
    with expect_successful_response(
        recipient.page,
        method="POST",
        path="/l/messages",
    ) as response_info:
        reply.get_by_role("button", name="Reply", exact=True).click()
    assert response_info.value.status == 201
    expect(view.locator("[data-role='message-history']")).to_contain_text(
        response_body
    )

    _go_messages(owner, incoming_message["conversation"]["id"])
    expect(owner.locate("[data-role='message-history']")).to_contain_text(
        response_body
    )


# @template notifications.html::list
# @template notifications.html::aggregate_item
def test_notifications_clear_all_keeps_unread_dm_aggregate(get_admin, get_user):
    owner = get_admin()
    sender = get_user(_managed_definition("ClearAllSender"), creator=owner)
    recipient = get_user(_managed_definition("ClearAllRecipient"), creator=owner)

    ordinary_body = f"Mixed ordinary notification {uuid4().hex[:8]}"
    ordinary, created = create_ordinary_notification(
        recipient.entity,
        identifier=f"mixed-clear-all-{uuid4().hex}",
        body=ordinary_body,
    )
    assert created
    publish_notification_aggregate(
        recipient.entity,
        database_notifications.get_notification_aggregate(recipient.entity),
    )

    try:
        _go_messages(sender)
        _send_from_modal(sender, recipient, f"Unread DM before clear {uuid4().hex}")

        recipient.go(SitePages.HOME)
        notifications = recipient.locate("[data-role='notifications']")
        expect(notifications).to_have_attribute(
            "aria-label", "Notifications: 2", timeout=15000
        )

        notifications.click()
        panel = notifications_panel(recipient.page)
        expect(panel).to_be_visible()

        message_user = panel.locator("[data-action='message-user']")
        dm_aggregate = panel.locator("[data-action='open-messages']")
        ordinary_item = panel.locator("[role='group']").filter(has_text=ordinary_body)
        clear_all = panel.locator("[data-action='clear-notifications']")

        expect(message_user).to_be_visible()
        expect(message_user).to_contain_text("Message a user")
        expect(dm_aggregate).to_be_visible()
        expect(dm_aggregate).to_contain_text("1 new message")
        expect(ordinary_item).to_be_visible()
        expect(clear_all).to_be_visible()

        with expect_successful_response(
            recipient.page,
            method="DELETE",
            path="/l/notifications",
        ):
            clear_all.get_by_role("button", name="Clear all notifications").click()

        expect(panel).to_be_visible()
        expect(ordinary_item).not_to_be_attached()
        expect(clear_all).to_have_count(0)
        expect(dm_aggregate).to_be_visible()
        expect(dm_aggregate).to_contain_text("1 new message")
        expect(message_user).to_be_visible()
        expect(message_user).to_contain_text("Message a user")
        expect(notifications).to_have_attribute(
            "aria-label", "Notifications: 1", timeout=15000
        )
        expect(recipient.locate("[data-role='notification-count']")).to_have_text("1")
        assert Entities.fetch_one(ordinary.key, request=Fetch.direct()) is None
    finally:
        saved_ordinary = Entities.fetch_one(ordinary.key, request=Fetch.direct())
        if saved_ordinary:
            Entities.delete(saved_ordinary)


def test_message_composer_nested_escape_and_backdrop_dismiss_return_focus(
    get_admin,
    get_user,
):
    owner = get_admin()
    sender = get_user(_managed_definition("EscapeSender"), creator=owner)
    peer = get_user(_managed_definition("EscapePeer"), creator=owner)

    view = _go_messages(sender)
    trigger = view.locator("[data-action='start-conversation']")
    expect(trigger).to_be_visible()

    modal = Modal(sender.page).open(trigger)
    expect(modal.element).to_have_attribute("data-role", "message-composer")

    recipient_input = modal.element.locator("input[data-permission='message']")
    expect(recipient_input).to_be_focused()
    expect(recipient_input).to_have_attribute("id", re.compile(r".+"))
    recipient_id = recipient_input.get_attribute("id")

    recipient_input.fill(peer.name)
    results = sender.page.locator(
        f"[role='listbox'][aria-labelledby='{recipient_id}'][data-kind='user']"
    )
    expect(results).to_be_visible()
    expect(results.locator("[role='option']").filter(has_text=peer.name)).to_be_visible()

    # First Escape closes the nested recipient listbox without closing ComposerModal.
    sender.page.keyboard.press("Escape")
    expect(results).to_be_hidden()
    expect(modal.element).to_be_visible()

    # Second Escape dismisses ComposerModal without sending and restores trigger focus.
    modal.dismiss_escape()
    expect(trigger).to_be_focused()
    expect(
        view.locator("[data-role='message-history'] [data-role='empty']")
    ).to_contain_text("No conversations yet")

    # Reopen and verify backdrop click dismisses ComposerModal cleanly.
    modal.open(trigger)
    expect(modal.element).to_have_attribute("data-role", "message-composer")
    modal.dismiss_backdrop()
    expect(
        view.locator("[data-role='message-history'] [data-role='empty']")
    ).to_contain_text("No conversations yet")


def test_message_composer_shares_current_page_tab_link_with_recipient_permission_check(
    get_admin,
    get_user,
):
    owner = get_admin()
    allowed_recipient = get_user(
        UserDefinition(
            name=f"Link Allowed {uuid4().hex[:8]}",
            email=f"messaging-link-allowed-{uuid4().hex}@example.test",
            groups=[Groups.all_create],
        ),
        creator=owner,
    )
    denied_recipient = get_user(
        _restricted_definition("Link Denied"),
        creator=owner,
    )
    project = Project(
        user=owner,
        definition=replace(
            Projects.test_sync_document_contract.value.definition,
            name=f"Shared Link Project {uuid4().hex[:8]}",
        ),
    ).create()
    assert project.entity.allowed(Action.VIEW, user=allowed_recipient.entity)
    assert not project.entity.allowed(Action.VIEW, user=denied_recipient.entity)

    # Open the Project's Document tab so the composer captures ?tab=document.
    owner.go(project)
    _ = project.editor

    # Entity title menu renders dividers and Share via Message pre-checks the page link.
    project_trigger = owner.page.get_by_role("button", name="Project actions")
    project_trigger.click()
    project_menu = owner.page.get_by_role("menu", name="Project actions")
    expect(project_menu).to_be_visible()
    expect(project_menu.locator("hr")).not_to_have_count(0)
    project_menu.get_by_role("menuitem", name="Share via Message", exact=True).click()
    share_dialog = owner.locate("[data-role='message-composer']")
    expect(share_dialog).to_be_visible()
    expect(share_dialog.get_by_label("Include a link to this page")).to_be_checked()
    share_dialog.get_by_role("button", name="Close", exact=True).click()
    expect(share_dialog).to_be_hidden()

    owner.locate("[data-role='notifications']").click()
    panel = notifications_panel(owner.page)
    expect(panel).to_be_visible()
    panel.locator("[data-action='message-user']").click()

    dialog = owner.locate("[data-role='message-composer']")
    expect(dialog).to_be_visible()

    checkbox = dialog.get_by_label("Include a link to this page")
    expect(checkbox).to_be_visible()
    expect(checkbox).not_to_be_checked()

    link_preview = dialog.locator("[data-role='message-link-preview']")
    link_error = dialog.locator("[data-role='message-link-error']")
    send_button = dialog.get_by_role("button", name="Send", exact=True)
    recipient_input = dialog.locator("input[data-permission='message']")
    expect(recipient_input).to_have_attribute("id", re.compile(r".+"))
    recipient_id = recipient_input.get_attribute("id")
    results = owner.page.locator(
        f"[role='listbox'][aria-labelledby='{recipient_id}'][data-kind='user']"
    )

    # Checking before selecting a recipient shows no premature error.
    checkbox.check()
    expect(link_error).to_be_hidden()

    # Selecting an unauthorized recipient reports an inline error and blocks Send.
    recipient_input.fill(denied_recipient.name)
    expect(results).to_be_visible()
    denied_option = results.locator("[role='option']").filter(
        has_text=denied_recipient.name
    )
    expect(denied_option).to_be_visible()
    with expect_successful_response(
        owner.page,
        method="GET",
        path="/l/messages/check-link",
    ):
        denied_option.click()
    expect(link_error).to_be_visible()
    expect(link_error).to_contain_text(
        f"{denied_recipient.name} does not have permission to view this page."
    )
    expect(send_button).to_be_disabled()

    # Switching to a permitted recipient clears the error, shows the preview, and enables Send.
    recipient_input.fill(allowed_recipient.name)
    expect(results).to_be_visible()
    allowed_option = results.locator("[role='option']").filter(
        has_text=allowed_recipient.name
    )
    expect(allowed_option).to_be_visible()
    with expect_successful_response(
        owner.page,
        method="GET",
        path="/l/messages/check-link",
    ):
        allowed_option.click()
    expect(link_error).to_be_hidden()
    expect(link_preview).to_be_visible()
    expect(link_preview).to_have_text(
        f"Links to: {project.entity.name} · Document"
    )
    expect(send_button).to_be_enabled()

    body = f"Please review this doc {uuid4().hex[:8]}"
    dialog.locator("textarea[name='body']").fill(body)
    with expect_successful_response(
        owner.page,
        method="POST",
        path="/l/messages",
    ) as response_info:
        send_button.click()
    assert response_info.value.status == 201
    expect(dialog).to_be_hidden()

    # Recipient sees the linked message in /messages and opens the Project Document tab directly.
    messages_view = _go_messages(allowed_recipient)
    history = messages_view.locator("[data-role='message-history']")
    expect(history).to_contain_text(body)
    shared_link = history.locator("[data-role='message-link'] a").filter(
        has_text=f"{project.entity.name} · Document"
    )
    expect(shared_link).to_be_visible()

    with allowed_recipient.page.expect_navigation():
        shared_link.click()

    project_view = allowed_recipient.locate("[lp-view][data-kind='project']")
    expect(project_view).to_have_attribute(
        "initialized", "", timeout=2 * VIEW_INITIALIZATION_TIMEOUT
    )
    assert f"/projects/{project.key}" in allowed_recipient.page.url
    assert "tab=document" in allowed_recipient.page.url
    expect(allowed_recipient.locate("#document")).to_be_visible()

    # On /messages itself, New message hides the page-link checkbox.
    owner_messages = _go_messages(owner)
    owner_messages.locator("[data-action='compose-message']").click()
    owner_dialog = owner.locate("[data-role='message-composer']")
    expect(owner_dialog).to_be_visible()
    expect(owner_dialog.locator("[data-role='include-page-link']")).to_have_count(0)
    owner_dialog.get_by_role("button", name="Close", exact=True).click()
    expect(owner_dialog).to_be_hidden()
