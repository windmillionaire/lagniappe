"""End-to-end coverage for global Quick-Jump shortcuts and Recently Viewed history."""

import re
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from lagniappe.core.definitions import Fetch
from lagniappe.core.entities import Entities
from testing.definitions import Categories, Forms, Pages, Projects, SitePages
from testing.elements import Select

pytestmark = pytest.mark.e2e


def _search_input(user):
    return user.locate("[lp-search] input[name='q']")


def _search_panel(user):
    search = user.locate("[lp-search]")
    expect(search).to_have_attribute("data-combobox-id", re.compile(r".+"))
    return Select(search).panel


# @template nav.html::navbar
def test_quick_jump_shortcuts_recent_visits_and_input_guards(get_admin):
    user = get_admin()
    category = Categories.test_create_page.get(user)
    project = Projects.test_toolbar_loads.get(user)
    page = Pages.test_page_loads.get(user)
    form = Forms.test_create_page_form.get(user)

    # Visit Category -> Project -> Form Builder -> Page to populate Recently viewed.
    user.go(category)
    user.go(project)
    _ = form.builder
    user.go(page)

    # 1. Input / TipTap editor guard: typing '/' in the editor must not focus search.
    editor = page.editor
    editor.focus()
    editor.text_entry.press("/")
    expect(_search_input(user)).not_to_be_focused()

    # Typing '/' in a regular input (Page Info name or Search clear) does not hijack.
    user.go(SitePages.HOME)
    home_page_toggle = user.locate("button[lp-show='pages:CreatePage'][data-toggle]")
    home_page_toggle.click()
    name_input = user.locate("form[data-widget='CreatePage'] input[name='name']")
    expect(name_input).to_be_visible()
    name_input.focus()
    name_input.type("slash/guard")
    expect(name_input).to_be_focused()
    expect(name_input).to_have_value("slash/guard")
    expect(_search_input(user)).not_to_be_focused()
    user.locate("form[data-widget='CreatePage'] button[lp-close]").click()

    # 2. Pressing '/' when focus is outside inputs focuses Quick-Jump and opens zero-query list.
    user.page.locator("main").click(position={"x": 16, "y": 80})
    user.page.keyboard.press("/")
    search_input = _search_input(user)
    expect(search_input).to_be_focused()
    panel = _search_panel(user)
    expect(panel).to_be_visible()

    headings = panel.locator("[data-role='search-section-heading']")
    expect(headings).to_contain_text(["Recently viewed", "Go to"])

    # Most recently visited entity appears first among recent options.
    recent_options = panel.locator("[role='option']:not([data-quick-jump='true'])")
    expect(recent_options.first).to_contain_text(page.definition.name)
    expect(panel).to_contain_text(form.definition.name)
    expect(panel).to_contain_text(project.definition.name)
    expect(panel).to_contain_text(category.definition.name)

    # 3. Single-character query filters Go to locally without needing >=2 chars.
    search_input.fill("m")
    expect(
        panel.locator("[role='option'][data-quick-jump='true']").filter(
            has_text="Manual"
        )
    ).to_be_visible()

    # 4. First Escape closes panel (keeping focus/value); second Escape clears & blurs.
    search_input.press("Escape")
    expect(panel).to_be_hidden()
    expect(search_input).to_be_focused()
    search_input.press("Escape")
    expect(search_input).to_have_value("")

    # 5. Control+k opens Quick-Jump and selecting a Go to option navigates directly.
    user.page.keyboard.press("Control+k")
    expect(search_input).to_be_focused()
    expect(panel).to_be_visible()
    help_jump = panel.locator("[role='option'][data-quick-jump='true']").filter(
        has_text="Help"
    ).first
    expect(help_jump).to_be_visible()
    with user.page.expect_navigation():
        help_jump.click()
    expect(user.page).to_have_url(re.compile(r"/help/$"))


# @template nav.html::navbar
def test_quick_jump_dedupes_revisited_page_to_top(get_admin):
    user = get_admin()
    suffix = uuid4().hex[:8]
    category = Entities.CATEGORY.create({"name": f"QuickJump Cat {suffix}"})
    category.save()
    first_page = Entities.PAGE.create(
        {"name": f"QuickJump First {suffix}", "model": category}
    )
    first_page.save()
    second_page = Entities.PAGE.create(
        {"name": f"QuickJump Second {suffix}", "model": category}
    )
    second_page.save()
    try:
        from testing.resources import Page

        p1 = Page(user=user)
        p1.entity = first_page
        p2 = Page(user=user)
        p2.entity = second_page

        user.go(p1)
        user.go(p2)
        user.go(p1)

        user.page.keyboard.press("Control+k")
        panel = _search_panel(user)
        expect(panel).to_be_visible()
        matches = panel.locator("[role='option']").filter(has_text=first_page.name)
        expect(matches).to_have_count(1)
        recent_options = panel.locator("[role='option']:not([data-quick-jump='true'])")
        expect(recent_options.first).to_contain_text(first_page.name)
    finally:
        for entity in (second_page, first_page, category):
            saved = Entities.fetch_one(entity.key, request=Fetch.direct())
            if saved is not None:
                Entities.delete(saved)
