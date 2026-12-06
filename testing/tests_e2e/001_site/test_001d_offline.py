"""
Tests for offline/online behavior and state transitions.

Exercises the app-layer offline logic through browser network events and
server health checks. This tests the offline indicator, sync queue behavior,
and transition resilience.

Related Files:
    Application:
        - src/script/views/base/core.ts: Core.offline() state transitions
        - src/script/shared/sync.ts: SyncManager.sendUpdates offline path
        - src/script/main.ts: pingServer, syncView

    Test Framework:
        - testing/resources/project.py: Project resource with editor property
"""

from contextlib import ExitStack, contextmanager
import re
from urllib.parse import urlsplit
from uuid import uuid4

import pytest

from testing.definitions import Projects, SitePages
from testing.elements import Modal
from testing.utility.network import (
    expect_successful_response,
    scoped_browser_route,
)
from testing.utility.offline import wait_for_offline_sync_records
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e

OFFLINE_INDICATOR = "[data-role='offline']"
OFFLINE_SW_BODY = '{"ok":false,"error":"You are offline"}'


@contextmanager
def _allow_home_offline_background_requests(browser_failures, user):
    """Allow in-flight Home poll/analytics POSTs to receive the SW offline 503."""
    with ExitStack() as stack:
        for path in ("/l/poll", "/analytics/track"):
            stack.enter_context(
                browser_failures.expect_http_error(
                    user,
                    status=503,
                    path=path,
                    method="POST",
                    body=OFFLINE_SW_BODY,
                    count=0,
                    max_count=1,
                )
            )
        yield


def test_offline_indicator_toggles(get_admin, browser_failures):
    """
    Test that the offline indicator responds to offline state changes.

    Flow:
        1. Navigate to home, verify indicator is hidden
        2. Set offline, verify indicator is visible
        3. Set online, verify indicator is hidden again

    Verifies:
        - Indicator defaults to hidden (data-visible="false")
        - Indicator becomes visible when offline
        - Indicator hides when back online
    """
    user = get_admin()
    user.go(SitePages.HOME)

    indicator = user.locate(OFFLINE_INDICATOR)
    expect(indicator).to_be_hidden()

    # Dashboard poll or initial analytics requests already in flight can receive
    # the service worker's synthetic offline response while Chromium switches network state.
    with _allow_home_offline_background_requests(browser_failures, user):
        with browser_failures.expect_offline(user, max_ping_count=3):
            user.offline = True
            expect(indicator).to_be_visible()

        user.offline = False
        expect(indicator).to_be_hidden()


def test_failed_ping_marks_view_offline_until_next_sync_event(
    get_admin,
    browser_failures,
):
    """
    Test that server health, not just client connectivity, drives offline UI.

    Flow:
        1. Navigate home while online
        2. Fail /l/ping while leaving the browser online
        3. Reload and verify the failed health check makes the indicator visible
        4. Restore /l/ping and reload again
        5. Verify the indicator hides again

    Verifies:
        - Failed server health checks mark the view offline
        - A later browser lifecycle sync restores online state
    """
    user = get_admin()
    user.go(SitePages.HOME)

    indicator = user.locate(OFFLINE_INDICATOR)
    failed_pings = []

    def fail_ping(route):
        assert route.request.method == "HEAD"
        failed_pings.append(route.request)
        route.abort("connectionfailed")

    # Reload startup can coalesce focus, pageshow, and controller events behind
    # the first failed health check. Keep the expectation open through the
    # recovery reload so Chromium has delivered every failure event.
    with browser_failures.expect(
        user,
        kind="requestfailed",
        count=1,
        max_count=3,
        method="HEAD",
        path="/l/ping",
        failure="net::ERR_CONNECTION_FAILED",
    ), browser_failures.expect(
        user,
        kind="console",
        count=1,
        max_count=3,
        console_type="error",
        text="Failed to load resource: net::ERR_CONNECTION_FAILED",
        source_path="/l/ping",
    ):
        with scoped_browser_route(user.page.context, "**/l/ping", fail_ping):
            user.reload()
            expect(indicator).to_be_visible()

        assert 1 <= len(failed_pings) <= 3

        with expect_successful_response(
            user.page,
            method="HEAD",
            path="/l/ping",
        ):
            user.reload()
    expect(indicator).to_be_hidden()


def test_offline_poll_recovers_without_online_event(get_admin, browser_failures):
    """
    Test that retry polling recovers after the native online event fails.

    Flow:
        1. Navigate home in the normal testing mode
        2. Set the browser context offline
        3. Verify the offline indicator becomes visible
        4. Restore the browser context and fail that native reconnect ping
        5. Verify the retry loop succeeds without a second online event

    Verifies:
        - Offline state schedules a server health retry
        - A later successful ping restores online UI without another event
    """
    user = get_admin()
    user.go(SitePages.HOME)

    indicator = user.locate(OFFLINE_INDICATOR)
    with _allow_home_offline_background_requests(browser_failures, user):
        with browser_failures.expect_offline(user, max_ping_count=3):
            user.offline = True
            expect(indicator).to_be_visible()

        failed_pings = []

        def fail_ping(route):
            assert route.request.method == "HEAD"
            failed_pings.append(route.request)
            route.abort("connectionfailed")

        with (
            expect_successful_response(
                user.page,
                method="HEAD",
                path="/l/ping",
                timeout=8000,
            ),
            scoped_browser_route(user.page.context, "**/l/ping", fail_ping),
            browser_failures.expect(
                user,
                kind="requestfailed",
                method="HEAD",
                path="/l/ping",
                failure="net::ERR_CONNECTION_FAILED",
            ),
            browser_failures.expect(
                user,
                kind="console",
                console_type="error",
                text="Failed to load resource: net::ERR_CONNECTION_FAILED",
                source_path="/l/ping",
            ),
        ):
            with user.page.expect_event(
                "requestfailed",
                predicate=lambda request: request.method == "HEAD"
                and request.url.endswith("/l/ping"),
            ):
                user.offline = False
            expect(indicator).to_be_visible()
            assert user.page.evaluate("navigator.onLine") is True

        assert len(failed_pings) == 1
        expect(indicator).to_be_hidden()


def test_offline_prevents_sync_requests(get_admin, browser_failures):
    """
    Test that going offline prevents sync network requests and that
    coming back online flushes the queue.

    Flow:
        1. Navigate to project with editor
        2. Set offline
        3. Type text and blur (should store to IndexedDB, not POST)
        4. Set online and expect the sync request to fire

    Verifies:
        - No sync POST while offline
        - Sync fires on re-online transition
    """
    user = get_admin()
    project = user.go(Projects.test_toolbar_loads)
    editor = project.editor
    user.page.evaluate("() => window.__CONNECTIVITY_READY__")
    document_sync_id = project.entity.sync_ids["document"]["id"]
    edit_text = f"offline edit {uuid4().hex[:8]}"
    offline_sync_posts = []

    def record_offline_sync(request):
        if request.method == "POST" and urlsplit(request.url).path == "/l/sync":
            offline_sync_posts.append(request.url)

    indicator = user.locate(OFFLINE_INDICATOR)
    with _allow_home_offline_background_requests(browser_failures, user):
        with browser_failures.expect_offline(user, max_ping_count=3):
            user.offline = True
            expect(indicator).to_be_visible()
            user.page.evaluate("() => window.__CONNECTIVITY_READY__")
            user.page.on("request", record_offline_sync)
            try:
                editor.type_text(edit_text)
                editor.text_entry.blur()
                wait_for_offline_sync_records(
                    user,
                    sync_id=document_sync_id,
                    minimum=1,
                )
            finally:
                user.page.remove_listener("request", record_offline_sync)

        assert offline_sync_posts == []

        with expect_successful_response(
            user.page,
            method="POST",
            path="/l/sync",
            request_payload_contains=document_sync_id,
        ):
            user.offline = False
        expect(indicator).to_be_hidden()
    wait_for_offline_sync_records(
        user,
        sync_id=document_sync_id,
        exact=0,
    )

    user.reload(project)
    expect(project.editor.text_entry).to_contain_text(edit_text)


def test_testing_mode_navigation_resets_offline_state(get_admin, browser_failures):
    """
    Test that a new testing-mode view rechecks server state after navigation.

    Flow:
        1. Navigate to home and fail /l/ping so the view and service worker enter
           server-offline state
        2. Verify indicator is visible and connectivity reports server offline
        3. Navigate directly to a project without calling user.go() to clear
           offline state beforehand
        4. Verify the new view re-pings /l/ping, restores server online state,
           and hides the offline indicator
    """
    user = get_admin()
    project = Projects.test_toolbar_loads.get(user)
    user.go(SitePages.HOME)
    user.page.evaluate("() => window.__CONNECTIVITY_READY__")

    failed_pings = []

    def fail_home_ping(route):
        assert route.request.method == "HEAD"
        if urlsplit(route.request.headers.get("referer", "")).path == "/":
            failed_pings.append(route.request)
            route.abort("connectionfailed")
        else:
            route.continue_()

    with (
        browser_failures.expect(
            user,
            kind="requestfailed",
            count=1,
            max_count=5,
            method="HEAD",
            path="/l/ping",
            failure="net::ERR_CONNECTION_FAILED",
        ),
        browser_failures.expect(
            user,
            kind="console",
            count=1,
            max_count=5,
            console_type="error",
            text="Failed to load resource: net::ERR_CONNECTION_FAILED",
            source_path="/l/ping",
        ),
        scoped_browser_route(user.page.context, "**/l/ping", fail_home_ping),
    ):
        user.reload()
        indicator = user.locate(OFFLINE_INDICATOR)
        expect(indicator).to_be_visible()
        assert user.page.evaluate("() => window.__CONNECTIVITY__.server") == "offline"

        with expect_successful_response(
            user.page,
            method="HEAD",
            path="/l/ping",
        ):
            user.navigate(project.url)
            project.user = user
            project.initialize_view()

    assert failed_pings
    user.page.evaluate("() => window.__CONNECTIVITY_READY__")
    indicator = user.locate(OFFLINE_INDICATOR)
    expect(indicator).to_be_hidden()
    assert user.page.evaluate("() => window.__CONNECTIVITY__.server") == "online"


def test_upstream_unavailable_preserves_current_form_state(
    get_admin,
    browser_failures,
):
    """A provider-shaped 503 stays outside the mounted application DOM."""
    user = get_admin()
    user.go(SitePages.HOME)

    search = user.locate("[lp-search] input[name='q']")
    main = user.locate("main")
    pages_button = main.get_by_role("button", name="Pages", exact=True)
    banner = user.locate("[data-role='upstream-unavailable']")
    retry = banner.locator("[data-role='upstream-unavailable-retry']")
    entered = "unfinished search state"
    search.fill(entered)

    with browser_failures.expect_http_error(
        user,
        status=503,
        path="/testing/upstream-unavailable",
        count=1,
        max_count=2,
    ):
        result = user.page.evaluate("() => window.__TEST_UPSTREAM_UNAVAILABLE__()")

    assert result == {
        "ok": False,
        "error": "The application server is temporarily unavailable.",
        "code": "upstream_instance_unavailable",
        "status": 503,
        "upstreamUnavailable": True,
        "stale": False,
        "retryable": True,
        "outcomeUncertain": False,
        "retryOutcome": "failed",
    }
    expect(banner).to_be_visible()
    expect(banner).to_contain_text("current page and unsaved work are unchanged")
    expect(retry).to_be_enabled()
    expect(search).to_have_value(entered)
    expect(pages_button).to_be_visible()
    expect(pages_button).to_be_enabled()

    # The current form remains live after the unavailable result.
    search.fill(f"{entered} still editable")
    expect(search).to_have_value(f"{entered} still editable")


def test_offline_modal_opens_from_button_and_dismisses_with_focus_return(
    get_admin,
    browser_failures,
):
    """Clicking the offline indicator opens an accessible modal and restores focus."""
    user = get_admin()
    user.go(SitePages.HOME)

    # Wait until the active Service Worker finishes precaching modal.js so the
    # lazy OfflineModal import succeeds while the browser context is offline.
    user.page.wait_for_function(
        """async () => {
            if (!navigator.serviceWorker?.controller) return false;
            await navigator.serviceWorker.ready;
            const names = await caches.keys();
            for (const name of names) {
                if (!name.startsWith("static-cache")) continue;
                const cache = await caches.open(name);
                const keys = await cache.keys();
                if (keys.some((req) => new URL(req.url).pathname === "/chunks/modal.js")) {
                    return true;
                }
            }
            return false;
        }""",
        timeout=30000,
    )

    indicator = user.locate(f"button{OFFLINE_INDICATOR}")
    expect(indicator).to_be_hidden()

    try:
        with (
            _allow_home_offline_background_requests(browser_failures, user),
            browser_failures.expect_offline(user, max_ping_count=3),
        ):
            user.offline = True
            expect(indicator).to_be_visible()

            modal = Modal(user.page)
            modal.open(indicator)
            expect(
                user.page.get_by_role("dialog", name="Offline")
            ).to_be_visible()
            assert modal.element.evaluate("el => el.matches('dialog:modal')") is True
            expect(
                modal.element.get_by_role("heading", name="Offline", exact=True)
            ).to_be_visible()
            expect(modal.element).to_contain_text("Cached pages remain available")
            expect(modal.element).to_contain_text(
                "saved locally and sync when you reconnect"
            )
            expect(modal.element).not_to_contain_text(
                re.compile(r"read[- ]only", re.IGNORECASE)
            )

            modal.dismiss_escape()
            expect(indicator).to_be_focused()

            modal.open(indicator)
            modal.close()
            expect(indicator).to_be_focused()
    finally:
        user.offline = False

    expect(indicator).to_be_hidden()

