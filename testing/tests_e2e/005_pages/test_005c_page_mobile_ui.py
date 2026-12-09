import pytest
from playwright.sync_api import expect

from testing.definitions import Pages
from testing.elements import MobileNav, Tabs
from testing.resources import Page
from testing.utility.network import scoped_browser_route

pytestmark = pytest.mark.e2e


def _empty_main_script(route):
    route.fulfill(status=200, content_type="text/javascript", body="")


# @template pages/page.html::main
# @style entity.tabIcon
def test_page_mobile_desktop_tabs_start_hidden_before_ui_initializes(get_admin, get_user):
    user = get_admin()
    page = Pages.test_page_loads.get(user)
    page.user = user
    user.page.set_viewport_size({"width": 375, "height": 667})

    with scoped_browser_route(user.page, "**/script.js?*", _empty_main_script):
        response = user.page.goto(page.url, wait_until="load")

    assert response.ok
    expect(user.locate("[lp-view]")).not_to_have_attribute("initialized", "")
    tabs_card = user.locate(page.TABS_CARD)
    expect(tabs_card).to_have_attribute("data-visible", "false")
    expect(tabs_card).to_be_hidden()
    expect(user.locate(page.DESKTOP_TAB_NAV)).to_be_hidden()
    expect(user.locate(page.MOBILE_NAV)).to_be_hidden()


def test_page_mobile_nav_replaces_desktop_tabs(get_admin, get_user):
    user = get_admin()
    page = user.go(Pages.test_page_loads)

    expect(user.locate(page.MOBILE_NAV)).to_be_hidden()
    expect(user.locate(page.TABS_CARD)).to_be_visible()
    expect(user.locate(page.DESKTOP_TAB_NAV)).to_be_visible()

    user.mobile = True

    mobile_nav = MobileNav(user)
    expect(mobile_nav.nav).to_be_visible()
    expect(user.locate(page.DESKTOP_TAB_NAV)).to_be_hidden()
    assert mobile_nav.get_section_title() == "Info"


def test_page_mobile_flipper_reveals_sections(get_admin, get_user):
    user = get_admin()
    page = Pages.test_page_loads.get(user)
    user.go(page)

    mobile_nav = page.mobile_nav
    expect(user.locate(Tabs.DOCUMENT_TOGGLE_MOBILE)).to_be_hidden()
    expect(user.locate(Tabs.TASKS_TOGGLE_MOBILE)).to_be_hidden()

    mobile_nav.open_tab_slider()

    expect(mobile_nav.nav.locator("button[lp-show='photo:active']")).to_be_visible()
    expect(user.locate(Tabs.DOCUMENT_TOGGLE_MOBILE)).to_be_visible()
    expect(user.locate(Tabs.TASKS_TOGGLE_MOBILE)).to_be_visible()
    expect(user.locate(Tabs.FILES_TOGGLE_MOBILE)).to_be_visible()


def test_page_mobile_section_switching_updates_visible_panel_and_title(get_admin, get_user):
    user = get_admin()
    page = Pages.test_page_loads.get(user)
    user.go(page)
    mobile_nav = page.mobile_nav

    mobile_nav.select_section("document")
    expect(user.locate(Tabs.DOCUMENT_TAB)).to_be_visible()
    assert mobile_nav.get_section_title() == "Document"

    mobile_nav.select_section("tasks")
    expect(user.locate(Tabs.TASKS_TAB)).to_be_visible()
    assert mobile_nav.get_section_title() in {"Tasks", "New Task"}

    mobile_nav.select_section("files")
    expect(user.locate(Tabs.FILES_TAB)).to_be_visible()
    assert mobile_nav.get_section_title() in {"Files", "Upload Files"}

    mobile_nav.select_section("info")
    expect(user.locate(Tabs.INFO_TAB)).to_be_visible()
    assert mobile_nav.get_section_title() == "Info"


def test_page_mobile_create_task_opens_from_tasks_section(get_admin, get_user):
    user = get_admin()
    page = Pages.test_page_loads.get(user)
    user.go(page)

    page.mobile_nav.select_section("tasks:active")

    quick_add = user.locate(Page.QUICK_ADD_FORM)
    expect(quick_add.get_by_role("textbox", name="Add a task")).to_be_visible()
    expect(quick_add.get_by_role("button", name="Add", exact=True)).to_be_visible()


def test_page_mobile_selection_persists_after_reload(get_admin, get_user):
    user = get_admin()
    page = Pages.test_page_loads.get(user)
    user.go(page)

    page.mobile_nav.select_section("tasks:active")
    expect(user.locate(Tabs.TASKS_TAB)).to_be_visible()
    assert page.mobile_nav.get_section_title() in {"Tasks", "New Task"}

    page = page.reload()

    expect(user.locate(page.MOBILE_NAV)).to_be_visible()
    expect(user.locate(Tabs.TASKS_TAB)).to_be_visible()
    assert page.mobile_nav.get_section_title() in {"Tasks", "New Task"}


# @template common.html::autofill
# @style button.autofill button.actionRow form.footer.container form.footer.inner
def test_page_info_sticky_footer_and_mobile_autofill_icon(get_admin, get_user):
    user = get_admin()
    page = Pages.test_page_loads.get(user)
    user.go(page)

    form = page.info_form
    footer = form.locator(":scope > [data-role='form-footer']")
    submit_btn = footer.locator("[data-role='submit-group'] button[type='submit']")
    autofill_btn = footer.locator("[data-role='show-autofill']")
    autofill_icon = autofill_btn.locator("[data-icon='generate']")
    autofill_label = autofill_btn.locator("span", has_text="Autofill")

    # Desktop: sticky footer wraps actions and Autofill is text-only (no CPU icon).
    expect(footer).to_be_visible()
    expect(footer).to_have_css("position", "sticky")
    expect(submit_btn).to_be_visible()
    expect(autofill_btn).to_be_visible()
    expect(autofill_label).to_be_visible()
    expect(autofill_icon).to_be_hidden()

    # Mobile: submit + CPU-icon Autofill stay on a single compact row (>= 44x44 touch target).
    user.page.set_viewport_size({"width": 390, "height": 844})
    expect(autofill_icon).to_be_visible()
    expect(autofill_label).to_be_hidden()

    row_metrics = footer.evaluate(
        """(footerEl) => {
            const submit = footerEl.querySelector('[data-role="submit-group"] button[type="submit"]');
            const autofill = footerEl.querySelector('[data-role="show-autofill"]');
            const sRect = submit.getBoundingClientRect();
            const aRect = autofill.getBoundingClientRect();
            return {
                sameRow: Math.abs(sRect.top - aRect.top) <= 4,
                submitWidth: Math.round(sRect.width),
                autofillWidth: Math.round(aRect.width),
                autofillHeight: Math.round(aRect.height),
            };
        }"""
    )
    assert row_metrics["sameRow"], f"Expected single-row mobile footer buttons: {row_metrics}"
    assert row_metrics["autofillWidth"] >= 44
    assert row_metrics["autofillHeight"] >= 44
    assert row_metrics["submitWidth"] > row_metrics["autofillWidth"] * 2

    # Expanding Autofill stays inside the sticky footer with a single-row submit + right-aligned cancel icon.
    autofill_btn.click()
    autofill_panel = footer.locator("[data-role='autofill']")
    expect(autofill_panel).to_be_visible()
    expect(autofill_panel.locator("textarea[name='autofill-description']")).to_be_focused()
    cancel_btn = autofill_panel.locator("[data-role='cancel-autofill']")
    expect(cancel_btn.locator("[data-icon='close']")).to_be_visible()
    expect(cancel_btn.locator("span", has_text="Cancel Autofill")).to_be_hidden()

    autofill_row_metrics = autofill_panel.evaluate(
        """(panelEl) => {
            const submit = panelEl.querySelector('[data-role="autofill-submit"]');
            const cancel = panelEl.querySelector('[data-role="cancel-autofill"]');
            const sRect = submit.getBoundingClientRect();
            const cRect = cancel.getBoundingClientRect();
            return {
                sameRow: Math.abs(sRect.top - cRect.top) <= 4,
                cancelOnRight: cRect.left >= sRect.right - 1,
                cancelWidth: Math.round(cRect.width),
                cancelHeight: Math.round(cRect.height),
                submitWidth: Math.round(sRect.width),
                fitsViewport: cRect.bottom <= window.innerHeight + 1,
            };
        }"""
    )
    assert autofill_row_metrics["sameRow"], (
        f"Expected single-row mobile autofill buttons: {autofill_row_metrics}"
    )
    assert autofill_row_metrics["cancelOnRight"]
    assert autofill_row_metrics["cancelWidth"] >= 44
    assert autofill_row_metrics["cancelHeight"] >= 44
    assert autofill_row_metrics["submitWidth"] > autofill_row_metrics["cancelWidth"] * 2
    assert autofill_row_metrics["fitsViewport"]

    cancel_btn.click()
    expect(autofill_panel).to_be_hidden()
    expect(autofill_btn).to_be_visible()
