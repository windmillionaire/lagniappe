"""E2E coverage for the unified polling contract."""

from contextlib import ExitStack
from uuid import uuid4
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect

from lagniappe.core.definitions import Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.tools import cache
from lagniappe.core.tools.cache.keys import Keys
from lagniappe.core.tools.database import notifications as database_notifications
from lagniappe.core.tools.notifications.service import (
    create_ordinary_notification,
    publish_notification_aggregate,
)
from testing.definitions import SitePages
from testing.definitions.user_definitions import UserDefinition
from testing.elements import notifications_panel
from testing.utility.network import (
    expect_successful_response,
    scoped_browser_route,
)


pytestmark = pytest.mark.e2e


def test_cold_notification_state_seeds_through_one_poll(get_admin):
    owner = get_admin()
    actor = Entities.USER.load(owner.email)
    state_key = Keys.NOTIFICATIONS.value.format(actor.urlsafe_key)
    epoch_key = Keys.NOTIFICATION_EPOCH.value.format(actor.urlsafe_key)
    owner.go(SitePages.HOME)
    body = f"Cold notification seed {uuid4().hex}"
    create_ordinary_notification(
        actor,
        identifier=uuid4().hex,
        body=body,
    )
    expected_count = len(Entities.NOTIFICATION.keys_for_parent(actor))

    cache.core.cache.redis.delete(state_key, epoch_key)
    with owner.page.expect_response(
        lambda response: (
            urlsplit(response.url).path == "/l/poll"
            and response.request.method == "POST"
        )
    ):
        owner.page.reload()

    count = owner.locate("[data-role='notification-count']")
    expect(count).to_have_text(str(expected_count), timeout=15000)
    notifications = owner.locate("[data-role='notifications']")
    expect(notifications).to_have_attribute(
        "aria-label", f"Notifications: {expected_count}"
    )
    notifications.click()
    panel = notifications_panel(owner.page)
    expect(panel).to_be_visible()
    expect(panel.get_by_text(body, exact=True)).to_be_visible()


def _seed_ordinary_notification(actor, *, identifier, body):
    notification, created = create_ordinary_notification(
        actor,
        identifier=identifier,
        body=body,
    )
    assert created
    publish_notification_aggregate(
        actor,
        database_notifications.get_notification_aggregate(actor),
    )
    return notification


def _sync_notification_state_via_ping(user, browser_failures):
    indicator = user.locate("[data-role='offline']")
    with ExitStack() as stack:
        for path in ("/l/poll", "/analytics/track"):
            stack.enter_context(
                browser_failures.expect_http_error(
                    user,
                    status=503,
                    path=path,
                    method="POST",
                    body='{"ok":false,"error":"You are offline"}',
                    count=0,
                    max_count=1,
                )
            )
        with browser_failures.expect_offline(user, max_ping_count=6):
            user.offline = True
            expect(indicator).to_be_visible()
            with expect_successful_response(
                user.page,
                method="HEAD",
                path="/l/ping",
            ) as ping_response:
                user.offline = False
            expect(indicator).to_be_hidden()
        return ping_response.value


def test_notifications_swr_cold_load_stale_reopen_live_sync_and_dismissal(
    get_admin,
    get_user,
    browser_failures,
):
    """Notifications show loading on cold open, cached items on stale reopen, and live updates."""
    suffix = uuid4().hex[:8]
    admin = get_admin()
    user = get_user(
        UserDefinition(
            name=f"Notify SWR {suffix}",
            email=f"notify-swr-{suffix}@test.com",
        ),
        creator=admin,
    )
    actor = Entities.USER.load(user.email)
    created_keys = []

    body_1 = f"Cold notification {suffix}"
    body_2 = f"Stale reopen notification {suffix}"
    body_3 = f"Live open notification {suffix}"

    try:
        first = _seed_ordinary_notification(
            actor,
            identifier=f"swr-1-{suffix}",
            body=body_1,
        )
        created_keys.append(first.key)

        home = user.go(SitePages.HOME)
        home.wait_for_interaction_readiness()

        trigger = user.locate("button[data-role='notifications']")
        badge = user.locate("[data-role='notification-count']")
        panel = notifications_panel(user.page)
        expect(trigger).to_be_visible()
        expect(badge).to_have_text("1", timeout=15000)

        # 1. Cold open: hold GET /l/notifications and verify the loading notice,
        #    then release and verify the real notification swaps in.
        cold_held = []
        release_cold = False

        def hold_cold(route):
            if route.request.method == "GET" and not release_cold:
                cold_held.append(route)
                return
            route.continue_()

        with scoped_browser_route(user.page.context, "**/l/notifications", hold_cold):
            try:
                with user.page.context.expect_event(
                    "request",
                    predicate=lambda req: req.method == "GET"
                    and urlsplit(req.url).path == "/l/notifications",
                ):
                    trigger.click()

                expect(panel).to_be_visible()
                expect(panel.locator("[data-role='loading']")).to_have_text(
                    "Loading notifications…"
                )
                assert cold_held

                with expect_successful_response(
                    user.page,
                    method="GET",
                    path="/l/notifications",
                ):
                    release_cold = True
                    while cold_held:
                        cold_held.pop(0).continue_()

                expect(panel.locator("[data-role='loading']")).not_to_be_attached()
                expect(panel.get_by_text(body_1, exact=True)).to_be_visible()
            finally:
                release_cold = True
                while cold_held:
                    cold_held.pop(0).continue_()

        # 2. Dismiss via Escape (Notifications uses popupRole="dialog", so
        #    Escape closes the dialog and collapses aria-expanded without menu focus).
        user.page.keyboard.press("Escape")
        expect(panel).to_be_hidden()
        expect(trigger).to_have_attribute("aria-expanded", "false")

        # 3. Seed a second notification and propagate X-Lagniappe-Notification-State
        #    while closed, then reopen with GET /l/notifications held: cached items
        #    must render immediately (SWR) before the background refresh finishes.
        second = _seed_ordinary_notification(
            actor,
            identifier=f"swr-2-{suffix}",
            body=body_2,
        )
        created_keys.append(second.key)

        ping_closed = _sync_notification_state_via_ping(user, browser_failures)
        assert "x-lagniappe-notification-state" in {
            k.lower(): v for k, v in ping_closed.headers.items()
        }
        expect(badge).to_have_text("2", timeout=15000)

        stale_held = []
        release_stale = False

        def hold_stale(route):
            if route.request.method == "GET" and not release_stale:
                stale_held.append(route)
                return
            route.continue_()

        with scoped_browser_route(user.page.context, "**/l/notifications", hold_stale):
            try:
                with user.page.context.expect_event(
                    "request",
                    predicate=lambda req: req.method == "GET"
                    and urlsplit(req.url).path == "/l/notifications",
                ):
                    trigger.click()

                expect(panel).to_be_visible()
                expect(panel.locator("[data-role='loading']")).not_to_be_attached()
                expect(panel.get_by_text(body_1, exact=True)).to_be_visible()
                expect(panel.get_by_text(body_2, exact=True)).not_to_be_attached()
                assert stale_held

                with expect_successful_response(
                    user.page,
                    method="GET",
                    path="/l/notifications",
                ):
                    release_stale = True
                    while stale_held:
                        stale_held.pop(0).continue_()

                expect(panel.get_by_text(body_1, exact=True)).to_be_visible()
                expect(panel.get_by_text(body_2, exact=True)).to_be_visible()
            finally:
                release_stale = True
                while stale_held:
                    stale_held.pop(0).continue_()

        # 4. Seed a third notification while the panel remains open and deliver a
        #    live X-Lagniappe-Notification-State header: the open list refreshes in place.
        third = _seed_ordinary_notification(
            actor,
            identifier=f"swr-3-{suffix}",
            body=body_3,
        )
        created_keys.append(third.key)

        with expect_successful_response(
            user.page,
            method="GET",
            path="/l/notifications",
        ):
            ping_open = _sync_notification_state_via_ping(user, browser_failures)

        assert "x-lagniappe-notification-state" in {
            k.lower(): v for k, v in ping_open.headers.items()
        }
        expect(panel).to_be_visible()
        expect(badge).to_have_text("3", timeout=15000)
        expect(panel.get_by_text(body_3, exact=True)).to_be_visible()
        expect(panel.get_by_text(body_2, exact=True)).to_be_visible()
        expect(panel.get_by_text(body_1, exact=True)).to_be_visible()

        # 5. Outside-click closes the panel cleanly.
        user.page.mouse.click(8, 120)
        expect(panel).to_be_hidden()
        expect(trigger).to_have_attribute("aria-expanded", "false")
    finally:
        user.offline = False
        for key in created_keys:
            saved = Entities.fetch_one(key, request=Fetch.direct())
            if saved is not None:
                Entities.delete(saved)

