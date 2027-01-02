"""E2E coverage for Service Worker Navigation Preload and Speculation Rules prefetch."""

import re
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect

from config import SETTINGS
from testing.definitions import SitePages

pytestmark = pytest.mark.e2e


def _site_url(path):
    return f"{SETTINGS.test_config['BASE_URL']}{path}"


def test_sw_navigation_preload_and_speculation_rules_prefetch(get_admin):
    """SW enables Navigation Preload, bypasses auth login, and Speculation Rules prefetches workspace links."""
    user = get_admin()
    home = user.go(SitePages.HOME)
    home.wait_for_interaction_readiness()

    # 1. Wait for the active Service Worker to finish activation and verify
    #    Navigation Preload is enabled on the registration.
    user.page.wait_for_function("() => Boolean(navigator.serviceWorker.controller)")
    preload_state = user.page.evaluate(
        """async () => {
            const registration = await navigator.serviceWorker.ready;
            if (!registration.navigationPreload) return null;
            return await registration.navigationPreload.getState();
        }"""
    )
    assert preload_state == {"enabled": True, "headerValue": "true"}

    # 2. Reload Home under SW control and capture both the Speculation-Rules
    #    response header and Chromium's automatic fetch of /l/speculation-rules.json.
    with user.page.context.expect_event(
        "response",
        predicate=lambda resp: urlsplit(resp.url).path == "/l/speculation-rules.json",
        timeout=15_000,
    ) as rules_response_info:
        home_response = user.page.reload(wait_until="load")

    home.initialize_view()
    home.wait_for_interaction_readiness()

    assert home_response is not None
    assert home_response.status == 200
    speculation_header = {
        k.lower(): v for k, v in home_response.headers.items()
    }.get("speculation-rules", "")
    assert re.fullmatch(
        r'"/l/speculation-rules\.json\?v=[^"]+"',
        speculation_header,
    ), f"Unexpected Speculation-Rules header: {speculation_header!r}"

    rules_response = rules_response_info.value
    assert rules_response.status == 200
    rules_content_type = {
        k.lower(): v for k, v in rules_response.headers.items()
    }.get("content-type", "")
    assert rules_content_type.startswith("application/speculationrules+json")

    rules_payload = rules_response.json()
    assert rules_payload["tag"] == "workspace-nav-prefetch"
    assert "prerender" not in rules_payload
    assert len(rules_payload["prefetch"]) == 1
    prefetch_rule = rules_payload["prefetch"][0]
    assert prefetch_rule["eagerness"] == "moderate"

    and_clauses = prefetch_rule["where"]["and"]
    included_patterns = {
        clause["href_matches"] for clause in and_clauses[0]["or"]
    }
    excluded_hrefs = {
        clause["not"]["href_matches"]
        for clause in and_clauses[1:]
        if "href_matches" in clause.get("not", {})
    }
    excluded_selectors = {
        clause["not"]["selector_matches"]
        for clause in and_clauses[1:]
        if "selector_matches" in clause.get("not", {})
    }
    assert {"/pages/*", "/manual/*"}.issubset(included_patterns)
    assert {"/users/logout", "/users/login", "/l/*"}.issubset(excluded_hrefs)
    assert {"[download]", "[data-no-prefetch]"}.issubset(excluded_selectors)

    # 3. Verify hovering Logout and a mutating toggle never triggers a prefetch
    #    or logout request, while hovering a workspace link triggers a real
    #    Sec-Purpose: prefetch request in Chromium.
    observed_requests = []

    def record_request(req):
        observed_requests.append((req.method, urlsplit(req.url).path, req.headers))

    user.page.context.on("request", record_request)
    try:
        menu_trigger = user.locate("[data-role='nav-menu-trigger']")
        menu_panel = user.locate("[data-role='nav-menu-panel']")
        menu_trigger.click()
        expect(menu_panel).to_be_visible()
        anchor_geometry = user.page.evaluate(
            """() => {
                const trigger = document.querySelector("[data-role='nav-menu-trigger']");
                const panel = document.querySelector("[data-role='nav-menu-panel']");
                const tRect = trigger.getBoundingClientRect();
                const pRect = panel.getBoundingClientRect();
                return {
                    supportsAnchor:
                        typeof CSS !== "undefined" &&
                        CSS.supports("position-area: block-end") &&
                        CSS.supports("anchor-name: --a"),
                    inlineLeft: panel.style.left,
                    inlineTop: panel.style.top,
                    leftDelta: Math.abs(pRect.left - tRect.left),
                    topDelta: Math.abs(pRect.top - (tRect.bottom + 8)),
                };
            }"""
        )
        assert anchor_geometry["leftDelta"] <= 1.5, anchor_geometry
        assert anchor_geometry["topDelta"] <= 1.5, anchor_geometry
        if anchor_geometry["supportsAnchor"]:
            assert anchor_geometry["inlineLeft"] == ""
            assert anchor_geometry["inlineTop"] == ""
        menu_panel.locator("[data-role='sign-out']").hover()
        user.page.keyboard.press("Escape")
        expect(menu_panel).to_be_hidden()

        user.locate(home.CREATE_TASK_TOGGLE).hover()

        with user.page.context.expect_event(
            "response",
            predicate=lambda resp: (
                resp.request.method == "GET"
                and urlsplit(resp.url).path == "/manual/"
            ),
            timeout=10_000,
        ) as prefetch_response_info:
            user.locate(home.MANUAL_BUTTON).hover()

        prefetch_response = prefetch_response_info.value
        assert prefetch_response.status == 200
        prefetch_headers = {
            k.lower(): v
            for k, v in prefetch_response.request.headers.items()
        }
        assert "prefetch" in prefetch_headers.get("sec-purpose", "").lower()
    finally:
        user.page.context.remove_listener("request", record_request)

    assert not any(
        path.startswith("/users/logout") or path.startswith("/users/login")
        for _, path, _ in observed_requests
    )
    for method, path, headers in observed_requests:
        sec_purpose = {k.lower(): v for k, v in headers.items()}.get(
            "sec-purpose", ""
        )
        if "prefetch" in sec_purpose.lower():
            assert method == "GET"
            assert path == "/manual/"

    # 4. Navigate to an uncached workspace page and verify SW intercepts it,
    #    uses Navigation Preload when exposed, and caches the response.
    workspace_path = f"/pages/{user.entity.page.urlsafe_key}"
    workspace_url = _site_url(workspace_path)
    workspace_response = user.navigate(workspace_url)
    expect(user.locate("[lp-view]")).to_have_attribute("initialized", "")

    assert workspace_response is not None
    assert workspace_response.status == 200
    assert workspace_response.from_service_worker is True
    workspace_request_headers = {
        k.lower(): v
        for k, v in workspace_response.request.headers.items()
    }
    if "service-worker-navigation-preload" in workspace_request_headers:
        assert (
            workspace_request_headers["service-worker-navigation-preload"]
            == "true"
        )
    workspace_worker_start = user.page.evaluate(
        "() => performance.getEntriesByType('navigation')[0]?.workerStart ?? 0"
    )
    assert workspace_worker_start > 0
    user.page.wait_for_function(
        """async (targetUrl) => {
            const cache = await caches.open("response-cache");
            return Boolean(await cache.match(targetUrl, { ignoreVary: true }));
        }""",
        arg=workspace_url,
        timeout=15_000,
    )

    # 5. Navigate to /users/login (while still authenticated) and verify the SW
    #    explicitly bypasses auth navigations and never caches them.
    login_url = _site_url("/users/login")
    login_response = user.navigate(login_url)

    assert login_response is not None
    assert login_response.status == 200
    assert login_response.from_service_worker is False
    login_cached = user.page.evaluate(
        """async (targetUrl) => {
            if (!(await caches.has("response-cache"))) return false;
            const cache = await caches.open("response-cache");
            return Boolean(await cache.match(targetUrl, { ignoreVary: true }));
        }""",
        arg=login_url,
    )
    assert login_cached is False
