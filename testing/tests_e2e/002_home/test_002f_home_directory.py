"""
Tests for directory navigation component on home page.

Tests directory list and navigation links.

Related Files:
    Application:
        - lagniappe/web/templates/home/home.html: Home view
        - lagniappe/web/templates/nav.html: Workspace directory navigation menu
    Test Framework:
        - testing/resources/home.py: HomePage.directory (List helper)
"""

from datetime import datetime, timedelta, UTC
import json
import re
from urllib.parse import urlparse
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from config import SETTINGS, constants
from lagniappe import CONFIG
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import analytics as analytics_database
from lagniappe.core.tools.database.core import DATA, KINDS
from testing.definitions import SitePages, Users


def _save_analytics_event(label, created):
    key = DATA.datastore.allocate_ids(DATA.datastore.key(KINDS.analytics.value), 1)[0]
    event = DATA.datastore.entity(key=key)
    event.update(
        {
            "urlsafe_key": key.to_legacy_urlsafe().decode(),
            "created": created,
            "action": "view",
            "route_prefix": "manual",
            "path": f"/manual/{label.lower().replace(' ', '-')}",
            "query": "",
            "page_title": label,
            "view_kind": "manual",
            "entity_key": "",
            "entity_hash": "",
            "index": "",
            "user_key": "",
            "user_hash": "",
            "user_name": "Analytics Retention",
            "user_email": "analytics-retention@test.com",
            "public_id": "",
            "referrer": "",
            "navigation_type": "test",
        }
    )
    DATA.datastore.put(event)
    return key


def _save_ai_record(telemetry_id, created):
    key = DATA.datastore.allocate_ids(
        DATA.datastore.key(KINDS.ai_observability.value), 1
    )[0]
    record = DATA.datastore.entity(key=key)
    record.update(
        {
            "correlation_id": f"correlation-{telemetry_id}",
            "telemetry_id": telemetry_id,
            "created": created,
            "updated": created,
            "workflow": "organize",
            "stage": "planning",
            "prompt_contract_id": "organize-report",
            "prompt_contract_version": 1,
            "state": "complete",
            "active_provider_stage": "structured_final",
            "resolved_model": "managed-test-model",
            "success": True,
            "provider_requests": 4,
            "provider_responses": 4,
            "tool_rounds": 2,
            "calls_per_round": [1, 3],
            "tool_calls": 4,
            "tool_names": ["get_entity", "get_guidelines", "get_guidelines", "get_guidelines"],
            "prompt_tokens": 31558,
            "cached_tokens": 7847,
            "output_tokens": 1118,
            "thought_tokens": 1900,
            "total_tokens": 34576,
            "duration_ms": 29991,
            "empty_response_retries": 0,
            "exact_call_cache_hits": 0,
            "outcome": "local_repair",
            "private_payload": "must not be exported",
        }
    )
    DATA.datastore.put(record)
    return key


@pytest.mark.e2e
def test_directory_links_present(get_admin):
    """Test that all directory links are present."""
    user = get_admin()
    home = user.go(SitePages.HOME)

    directory = home.directory
    list_root = directory.list

    for link in ["Active Tasks", "Forms", "Users", "Admin", "Account Settings"]:
        link_element = list_root.locator(f"a:has-text('{link}')")
        expect(link_element).to_be_visible()
    expect(list_root.get_by_role("menuitem", name="Sign out")).to_be_visible()
    expect(user.locate(home.MANUAL_BUTTON)).to_be_visible()

    user.locate(home.DIRECTORY_LIST_TOGGLE).click()
    expect(list_root).not_to_be_visible()


# @template nav.html::nav_menu
@pytest.mark.e2e
def test_directory_account_settings_and_sign_out(get_admin, get_user):
    """Account Settings opens User Info directly, and Sign out ends the session."""
    from testing.definitions.user_definitions import UserDefinition

    owner = get_admin()
    suffix = uuid4().hex
    user = get_user(
        UserDefinition(
            name=f"Directory Account {suffix[:8]}",
            email=f"directory-account-{suffix}@example.test",
        ),
        creator=owner,
    )
    home = user.go(SitePages.HOME)
    directory = home.directory.list

    account_settings = directory.get_by_role("menuitem", name="Account Settings")
    expect(account_settings).to_be_visible()
    with user.page.expect_navigation():
        account_settings.click()

    user_settings_form = user.locate("form[data-widget='UserSettings']")
    expect(user_settings_form).to_be_visible()
    expect(user_settings_form).to_have_attribute("initialized", "")
    assert "tab=" not in user.page.url

    home = user.go(SitePages.HOME)
    sign_out = home.directory.list.get_by_role("menuitem", name="Sign out")
    expect(sign_out).to_be_visible()
    with user.page.expect_navigation():
        sign_out.click()
    assert "/users/login" in user.page.url


# @template manual/content/overview.html::open_source
@pytest.mark.e2e
def test_navigate_to_manual_from_home_button(get_admin):
    """Test navigating to manual from the standalone home button."""
    user = get_admin()
    home = user.go(SitePages.HOME)

    user.locate(home.MANUAL_BUTTON).click()

    expect(user.page).to_have_title(f"Overview — {CONFIG.APP_NAME} Manual")
    source_link = user.locate(f"a[href='{constants.DEFAULT_SOURCE_URL}']")
    expect(source_link).to_be_visible()
    expect(source_link).to_contain_text("Source for this installation")


@pytest.mark.e2e
def test_admin_directory_link_opens_admin_settings(get_admin):
    """An administrator can open the Admin settings view from the home directory."""
    user = get_admin()
    home = user.go(SitePages.HOME)

    admin_link = home.directory.list.locator("a:has-text('Admin')")
    expect(admin_link).to_be_visible()
    admin_link.click()

    expect(user.page).to_have_title("Admin")
    expect(user.locate("[lp-view][data-kind='admin']")).to_have_attribute(
        "initialized", ""
    )
    settings = user.locate("[data-widget='SiteSettings']")
    expect(settings).to_have_attribute("initialized", "")
    expect(settings).to_be_visible()


# Deleting all analytics records and asserting an empty view needs a quiet site.
@pytest.mark.e2e_serial
@pytest.mark.e2e
def test_analytics_dashboard_owner_filter_and_retention_clear(
    get_admin, get_user, browser_failures
):
    owner = get_admin()
    visitor = get_user(Users.admin, creator=owner)
    # Clear prior full-suite activity rows first so this serial test starts
    # from a deterministic baseline and visitor stays within the bounded top-4
    # visitor summary regardless of earlier parallel home visits.
    analytics_database.delete_events()
    old_key = _save_analytics_event(
        "Retention Old", datetime.now(UTC) - timedelta(days=8)
    )
    recent_key = _save_analytics_event(
        "Retention Recent", datetime.now(UTC) - timedelta(days=1)
    )

    with visitor.page.expect_response("**/analytics/track"):
        visitor.go(SitePages.HOME)
    analytics_url = f"{SETTINGS.test_config['BASE_URL']}/analytics/"
    with browser_failures.expect_http_error(
        visitor,
        status=403,
        path=analytics_url,
    ):
        denied = visitor.page.goto(analytics_url)
    assert denied.status == 403

    with owner.page.expect_response("**/analytics/track"):
        home = owner.go(SitePages.HOME)

    analytics_link = home.directory.list.locator("a:has-text('Analytics')")
    expect(analytics_link).to_be_visible()
    with owner.page.expect_response("**/analytics/") as analytics_response:
        analytics_link.click()
    assert analytics_response.value.headers["cache-control"] == "no-store"

    expect(owner.page).to_have_title("Analytics")
    expect(owner.locate("[lp-view][data-kind='analytics']")).to_have_attribute(
        "initialized", ""
    )

    summary = owner.locate("[data-role='analytics-summary']")
    expect(summary).to_contain_text("Page Views")
    expect(summary).to_contain_text("Logins")
    expect(summary).to_contain_text("Public Views")
    expect(owner.locate("[aria-label='Analytics period']")).to_contain_text("Today")
    activity_retention = owner.locate(
        "[data-role='analytics-retention'][data-dataset='activity']"
    )
    expect(activity_retention).to_contain_text("Delete Activity Records")

    home_group = owner.locate("[data-role='analytics-prefix'][data-prefix='home']")
    expect(home_group).to_be_visible()
    with owner.page.expect_response("**/analytics/events/home*"):
        home_group.locator("summary").click()

    events = home_group.locator("[data-role='analytics-events']")
    expect(events).to_contain_text("Home")
    expect(events).to_contain_text("View")
    expect(events).to_contain_text(visitor.name)
    view_rows = events.get_by_role("listitem").filter(
        has=owner.page.get_by_text("View", exact=True)
    )
    expect(view_rows).not_to_contain_text(owner.name)

    retention_toggle = activity_retention.locator(
        "[data-role='analytics-retention-toggle']"
    )
    retention_toggle.click()
    retention_panel = activity_retention.locator(
        "[data-role='analytics-retention-panel']"
    )
    expect(retention_panel).to_be_visible()
    expect(
        retention_panel.locator("[data-role='analytics-clear'][data-retention='7d']")
    ).to_have_text("Delete Records Older Than 7 Days")

    with owner.page.expect_response("**/analytics/clear/7d") as old_clear:
        retention_panel.locator(
            "[data-role='analytics-clear'][data-retention='7d']"
        ).click()
    assert old_clear.value.ok
    assert old_clear.value.json()["deleted"] >= 1
    expect(
        activity_retention.locator("[data-role='analytics-clear-status']")
    ).to_contain_text("Deleted")
    assert DATA.datastore.get(old_key) is None
    assert DATA.datastore.get(recent_key) is not None

    retention_panel = activity_retention.locator(
        "[data-role='analytics-retention-panel']"
    )
    with owner.page.expect_response("**/analytics/clear/all") as all_clear:
        retention_panel.locator(
            "[data-role='analytics-clear'][data-retention='all']"
        ).click()
    assert all_clear.value.ok
    assert all_clear.value.json()["deleted"] >= 1
    expect(
        activity_retention.locator("[data-role='analytics-clear-status']")
    ).to_contain_text("Deleted")
    expect(owner.locate("[data-role='analytics-route-groups']")).to_contain_text(
        "No activity in this period."
    )
    assert DATA.datastore.get(recent_key) is None


# @template analytics/index.html::ai_observability
# @template analytics/index.html::ai_runs
@pytest.mark.e2e
def test_ai_dashboard_diagnostics_and_clipboard_copy(get_admin):
    owner = get_admin()
    telemetry_id = f"analytics-{uuid4().hex}"
    ai_key = _save_ai_record(telemetry_id, datetime.now(UTC))
    report = Entities.REPORT.create(
        {"user": owner.entity, "tool": "organize", "name": "Analytics run review"}
    )
    Entities.save(report)
    job = Entities.DEFERRED_JOB.create(
        {
            "actor": owner.entity,
            "job_type": "report-organize",
            "status": "succeeded",
            "idempotency_key": telemetry_id,
            "dispatch_state": "complete",
            "telemetry_id": telemetry_id,
            "inputs": {"report": {"kind": "report", "id": report.urlsafe_key}},
            "progress": {"phase": "finalizing"},
        }
    )
    Entities.save(job)
    unmeasured_job = Entities.DEFERRED_JOB.create(
        {
            "actor": owner.entity,
            "job_type": "report-ai",
            "status": "succeeded",
            "idempotency_key": f"unmeasured-{telemetry_id}",
            "telemetry_id": f"unmeasured-{telemetry_id}",
            "inputs": {"report": {"kind": "report", "id": "opaque-report-key"}},
        }
    )
    Entities.save(unmeasured_job)

    execution_job = Entities.DEFERRED_JOB.create(
        {
            "actor": owner.entity,
            "job_type": "report-execution",
            "status": "succeeded",
            "idempotency_key": f"execution-{telemetry_id}",
            "telemetry_id": f"execution-{telemetry_id}",
            "inputs": {"report": {"kind": "report", "id": report.urlsafe_key}},
        }
    )
    Entities.save(execution_job)

    try:
        owner.go(SitePages.HOME)
        response = owner.page.goto(f"{SETTINGS.test_config['BASE_URL']}/analytics/")
        assert response.ok
        expect(owner.locate("[data-role='analytics-summary']")).to_be_visible()
        ai_tab = owner.locate("[data-role='analytics-tab'][data-tab='ai']")
        expect(ai_tab).to_be_visible()
        ai_tab.click()
        expect(ai_tab).to_have_attribute("aria-selected", "true")
        expect(owner.locate("[data-role='ai-observability']")).to_be_visible()
        expect(owner.page.locator("body")).to_contain_text(job.urlsafe_key)
        expect(owner.page.locator("body")).to_contain_text(
            "Delete AI Generation Records"
        )
        expect(
            owner.locate(
                f"[data-role='ai-run'][data-job-id='{execution_job.urlsafe_key}']"
            )
        ).to_have_count(0)

        run = owner.locate(f"[data-role='ai-run'][data-job-id='{job.urlsafe_key}']")
        run.locator(":scope > summary").click()
        expect(run.locator("[data-role='ai-run-generation']")).to_contain_text(
            "managed-test-model"
        )
        expect(run).to_contain_text("34,576")
        expect(run).to_contain_text("7,847")
        expect(run).to_contain_text("1 → 3")
        expect(run.locator("[data-role='ai-run-tools']")).to_have_text(
            "Tools used: get_entity, get_guidelines (3 calls). "
            "Names are grouped, not shown in call order."
        )
        expect(run).to_contain_text("Locally adjusted")
        expect(run).to_contain_text("Older records include ordinary formatting")
        owner.page.evaluate("document.fonts.ready")
        assert owner.page.evaluate("""() => [...document.fonts].some(font =>
            font.family.replaceAll('"', '') === 'Source Sans 3' && font.status === 'loaded'
        )""")
        preload = owner.page.locator("link[rel='preload'][as='font']")
        expect(preload).to_have_count(2)
        for family in ("source-sans-latin", "material-symbols-rounded"):
            font = owner.page.locator(
                f'link[rel="preload"][as="font"][href^="/fonts/{family}."]'
            )
            expect(font).to_have_count(1)
            expect(font).to_have_attribute("type", "font/woff2")
            expect(font).to_have_attribute("crossorigin", "")
        expect(run.locator("[data-role='ai-run-report']")).to_have_attribute(
            "href", f"/tools/reports/{report.urlsafe_key}"
        )

        diagnostic_path = f"/analytics/ai/operations/{job.urlsafe_key}.json"
        with owner.page.expect_response(f"**{diagnostic_path}"):
            run.get_by_role("button", name="Copy run JSON").click()
        expect(run.get_by_role("status")).to_have_text("Run JSON copied.")
        copied = json.loads(owner.page.evaluate("navigator.clipboard.readText()"))
        assert copied["job_id"] == job.urlsafe_key
        assert copied["operation"]["input_refs"]["report"]["id"] == report.urlsafe_key
        assert len(copied["ai_generations"]) == 1
        assert copied["ai_generations"][0]["calls_per_round"] == [1, 3]
        assert copied["ai_generations"][0]["tool_names"] == [
            "get_entity",
            "get_guidelines",
            "get_guidelines",
            "get_guidelines",
        ]
        assert "must not be exported" not in str(copied)

        owner.page.set_viewport_size({"width": 390, "height": 844})
        owner.page.evaluate("""Object.defineProperty(navigator, 'clipboard', {
            configurable: true, value: {writeText: () => Promise.reject(new Error('denied'))}
        })""")
        try:
            with owner.page.expect_response(f"**{diagnostic_path}"):
                run.get_by_role("button", name="Copy run JSON").click()
            expect(run.get_by_role("status")).to_have_text(
                "Select and copy the JSON below."
            )
            fallback = run.get_by_role("textbox", name="Run JSON")
            expect(fallback).to_be_visible()
            assert json.loads(fallback.input_value())["job_id"] == job.urlsafe_key
        finally:
            owner.page.evaluate("delete navigator.clipboard")

        unmeasured = owner.locate(
            f"[data-role='ai-run'][data-job-id='{unmeasured_job.urlsafe_key}']"
        )
        expect(
            unmeasured.locator(":scope > summary span.font-semibold")
        ).to_have_text("Report")
        unmeasured.locator(":scope > summary").click()
        expect(unmeasured.locator("[data-role='ai-run-missing']")).to_be_visible()
        expect(unmeasured.locator("[data-role='ai-run-generation']")).to_have_count(0)
        expect(unmeasured.locator("[data-role='ai-run-report']")).to_have_count(0)
    finally:
        DATA.datastore.delete(ai_key)
        Entities.delete(job, unmeasured_job, execution_job, report)


@pytest.mark.e2e
def test_manual_ajax_section_navigation_and_popstate(get_admin):
    user = get_admin()
    home = user.go(SitePages.HOME)

    user.locate(home.MANUAL_BUTTON).click()
    expect(user.page).to_have_title(f"Overview — {CONFIG.APP_NAME} Manual")
    expect(user.locate("[lp-view]")).to_have_attribute("initialized", "")

    user.page.evaluate("window.__manualNavigationToken = 'preserved'")
    content = user.page.locator("[data-role='manual-content']")

    with user.page.expect_response("**/manual/section/forms"):
        user.page.locator("button[data-section='forms']").first.click()
    expect(user.page).to_have_url(re.compile(r".*/manual/forms$"))
    expect(user.page).to_have_title(f"Forms — {CONFIG.APP_NAME} Manual")
    expect(content.get_by_role("heading", name="What forms are for", exact=True)).to_be_visible()
    assert user.page.evaluate("window.__manualNavigationToken") == "preserved"

    with user.page.expect_response("**/manual/section/tasks"):
        user.page.locator("button[data-section='tasks']").first.click()
    expect(user.page).to_have_url(re.compile(r".*/manual/tasks$"))
    expect(user.page).to_have_title(f"Tasks — {CONFIG.APP_NAME} Manual")
    expect(content.get_by_role("heading", name="Tasks live on pages", exact=True)).to_be_visible()
    assert user.page.evaluate("window.__manualNavigationToken") == "preserved"

    with user.page.expect_response("**/manual/section/forms"):
        user.page.go_back()
    expect(user.page).to_have_url(re.compile(r".*/manual/forms$"))
    expect(user.page).to_have_title(f"Forms — {CONFIG.APP_NAME} Manual")
    expect(content.get_by_role("heading", name="What forms are for", exact=True)).to_be_visible()

    with user.page.expect_response("**/manual/section/tasks"):
        user.page.go_forward()
    expect(user.page).to_have_url(re.compile(r".*/manual/tasks$"))
    expect(user.page).to_have_title(f"Tasks — {CONFIG.APP_NAME} Manual")
    expect(content.get_by_role("heading", name="Tasks live on pages", exact=True)).to_be_visible()


# @template manual/macros.html::code
# @template manual/macros.html::card
# @style manual.code
# @style manual.codeShell
# @style manual.codeToolbar
# @style manual.copyButton
@pytest.mark.e2e
def test_manual_installation_commands_are_copyable_and_scroll_on_mobile(
    get_user,
):
    anonymous = get_user(Users.ANONYMOUS)
    anonymous.page.set_viewport_size({"width": 360, "height": 740})
    base_url = SETTINGS.test_config["BASE_URL"].rstrip("/")

    response = anonymous.page.goto(
        f"{base_url}/manual/installation",
        wait_until="load",
    )

    assert response.ok
    expect(anonymous.locate("[lp-view]")).to_have_attribute("initialized", "")
    commands = anonymous.locate("[data-role='manual-command']")
    clone_commands = commands.filter(
        has_text="https://github.com/windmillionaire/lagniappe.git"
    )
    expect(clone_commands).to_have_count(2)
    expect(clone_commands.nth(0)).to_have_text(
        '$lagniappePath = Join-Path $env:USERPROFILE "Lagniappe"\n'
        "git clone https://github.com/windmillionaire/lagniappe.git "
        "$lagniappePath\n"
        "Set-Location $lagniappePath"
    )
    expect(clone_commands.nth(1)).to_have_text(
        "git clone https://github.com/windmillionaire/lagniappe.git lagniappe\n"
        "cd lagniappe"
    )
    copy_buttons = anonymous.locate("[data-role='manual-command-copy']")
    expect(copy_buttons).to_have_count(commands.count())
    auth_command = commands.filter(has_text=re.compile(r"^gcloud auth login$"))
    expect(auth_command).to_have_count(1)
    copy_button = auth_command.locator(
        "xpath=ancestor::*[@data-role='manual-command-shell']"
    ).locator("[data-role='manual-command-copy']")
    copy_button.click()
    expect(copy_button).to_have_text("Copied!")
    assert (
        anonymous.page.evaluate("() => navigator.clipboard.readText()")
        == "gcloud auth login"
    )

    command = clone_commands.first
    expect(command).to_have_css("overflow-x", "auto")
    expect(command).to_have_css("white-space", "pre")
    dimensions = command.evaluate(
        "element => ({clientWidth: element.clientWidth, "
        "scrollWidth: element.scrollWidth})"
    )
    assert dimensions["scrollWidth"] > dimensions["clientWidth"]

    closed_disclosures = anonymous.locate(
        "details:not([open]):has([data-role='manual-command-shell']) > summary"
    )
    while closed_disclosures.count() > 0:
        closed_disclosures.first.click()
    command_shells = anonymous.locate("[data-role='manual-command-shell']")
    shell_bounds = command_shells.evaluate_all(
        """elements => elements.map((element) => {
                const shell = element.getBoundingClientRect();
                const container =
                    element.closest("details")?.querySelector(":scope > div")
                    || element.closest("[data-role='ai-assisted-install']")
                    || element.closest("[data-role='manual-card']")
                    || element.closest("section");
                const containerBounds = container.getBoundingClientRect();
                const containerStyle = getComputedStyle(container);
                return {
                    shellLeft: shell.left,
                    shellRight: shell.right,
                    contentLeft:
                        containerBounds.left + parseFloat(containerStyle.paddingLeft),
                    contentRight:
                        containerBounds.right - parseFloat(containerStyle.paddingRight),
                };
            })"""
    )
    for bounds in shell_bounds:
        assert bounds["shellLeft"] >= bounds["contentLeft"] - 0.5
        assert bounds["shellRight"] <= bounds["contentRight"] + 0.5


@pytest.mark.e2e
def test_public_manual_loads_without_login_or_auth_bootstrap(get_user):
    anonymous = get_user(Users.ANONYMOUS)
    base_url = SETTINGS.test_config["BASE_URL"].rstrip("/")
    auth_bootstrap_paths = []

    def track_auth_bootstrap(request):
        path = urlparse(request.url).path
        if path in {"/l/update-session", "/l/poll", "/l/sync"}:
            auth_bootstrap_paths.append(path)

    anonymous.page.on("request", track_auth_bootstrap)
    response = anonymous.page.goto(
        f"{base_url}/manual/security",
        wait_until="load",
    )

    assert response.ok
    expect(anonymous.page).to_have_title(f"Security — {CONFIG.APP_NAME} Manual")
    expect(anonymous.locate("meta[name='mode']")).to_have_attribute("content", "public")
    expect(anonymous.locate("[lp-view][data-kind='manual']")).to_have_attribute(
        "initialized", ""
    )
    expect(anonymous.locate("[lp-view][data-kind='manual']")).to_have_attribute(
        "data-readonly", "true"
    )
    expect(anonymous.locate("[data-role='manual-content']")).to_contain_text(
        "Protection at a glance"
    )
    assert "/users/login" not in anonymous.page.url
    assert auth_bootstrap_paths == []
