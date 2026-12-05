"""
Tests for category creation and management from the home page.

Tests the category widget including form interactions, manual/AI creation modes,
form attachment, list toggle behavior, navigation, and category-menu deletion.

Related Files:
    Application:
        - lagniappe/web/routes/categories/main.py: Category routes
        - lagniappe/web/templates/home/categories.html: Category component template
        - lagniappe/web/templates/categories/: Category page templates
        - src/script/widgets/home/lists.ts: HomeCategoryList widget
        - src/script/views/home.ts: Category initialization

    Core Entity:
        - lagniappe/core/entities/category.py: Category entity

    Test Framework:
        - testing/definitions/categories.py: Categories enum with test definitions
        - testing/resources/category.py: Category resource with create() logic
        - testing/resources/home.py: HomePage selectors for category component

Category Features:
    Categories are containers for pages. They can have:
    - An attached form (defines fields for pages in this category)
    - AI-generated or manually entered name/description
"""

import re

import pytest
from playwright.sync_api import expect

from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import get as database_get
from testing.definitions import Categories, SitePages
from testing.elements import (
    HeaderSearch,
    FormSelect,
    Buttons,
    FormElements,
    Link,
    Modal,
)
from testing.utility.network import expect_successful_response
from testing.utility.live_ai import submit_live_ai


def _create_category(user, home, definition, *, results=None, browser_failures=None):
    create_form = home.create_category_form()
    if not definition.description_for_ai:
        create_form.locator(FormElements.NAME).fill(definition.name)
    else:
        create_form.locator(Buttons.AI_MODE).click()
        create_form.locator(FormElements.AI_DESCRIPTION).fill(
            definition.description_for_ai
        )

    if definition.form:
        category_form = definition.form.get(user)
        FormSelect(create_form).select(category_form)

    def manual_submit():
        with expect_successful_response(user.page, method="POST", path="/categories/create") as response:
            create_form.get_by_role("button", name="Create Category", exact=True).click()
        return response.value

    if definition.description_for_ai:
        def fallback():
            create_form.locator(Buttons.MANUAL_MODE).click()
            create_form.locator(FormElements.NAME).fill(definition.name or "Books quota fallback")
            results.record("alternate_verification", "Manual creation validates the same save and list workflow; AI content remains unverified.")
            return manual_submit()
        response = submit_live_ai(
            user, path="/categories/create", submit=lambda: create_form.get_by_role("button", name="Create Category", exact=True).click(),
            results=results, browser_failures=browser_failures, fallback=fallback,
        )
    else:
        response = manual_submit()
    expect(create_form).not_to_be_visible()
    new_category_key = home.entity_key_from_response(response)
    category_list = home.category_list
    new_category = category_list.list.locator(f"li[data-key='{new_category_key}']")
    expect(new_category).to_be_visible()

    return new_category_key


# @scaffolding testing/elements/containers.py::List.find_item
@pytest.mark.e2e
def test_category_form_modes_and_list_navigation(get_admin, get_user):
    """Create category form opens, toggles Manual/AI modes, closes, and category list navigates."""
    user = get_admin()
    category = Categories.test_navigate_to_category.get(user)
    home = user.go(SitePages.HOME)

    form = user.locate(home.CREATE_CATEGORY_FORM)
    expect(form).to_be_hidden()

    user.locate(home.CREATE_CATEGORY_TOGGLE).click()
    expect(form).to_be_visible()

    manual_name = form.locator(FormElements.NAME)
    expect(manual_name).to_be_visible()
    expect(form.get_by_role("button", name="Create Category")).to_be_visible()
    expect(FormSelect(form).button).to_contain_text("Form")

    form.locator(Buttons.AI_MODE).click()
    ai_description = form.locator(FormElements.AI_DESCRIPTION)
    expect(ai_description).to_be_visible()
    expect(manual_name).not_to_be_visible()
    expect(form.locator("[data-role='explain']")).to_have_count(0)

    form.locator(Buttons.MANUAL_MODE).click()
    expect(manual_name).to_be_visible()
    expect(ai_description).not_to_be_visible()

    form.locator(Buttons.LP_CLOSE).click()
    expect(form).not_to_be_visible()

    category_element = home.category_list.find_item(category)
    Link(category_element).click()
    expect(user.page).to_have_title(re.compile(category.definition.name))


@pytest.mark.e2e
def test_create_category_manual_mode(get_admin, get_user):
    """
    Verify category creation in manual mode.

    Uses Categories.test_create_category_manual_mode definition.
    Verifies category appears in search after creation.
    """
    user = get_admin()
    category = Categories.test_create_category_manual_mode.get(user, create=False)
    home = user.go(SitePages.HOME)
    category.key = _create_category(user, home, category.definition)

    header_search = HeaderSearch(user)
    header_search.verify_entity_in_results(category)


@pytest.mark.ai
@pytest.mark.e2e_group("live_ai")
def test_create_category_ai_mode(get_admin, get_user, results, browser_failures):
    """
    Verify category creation in AI mode.

    Uses AI to generate category name and description from a prompt.
    The provider-backed create request gets the complete configured retry budget.
    """
    user = get_admin()
    category = Categories.test_create_category_ai_mode.get(user, create=False)
    home = user.go(SitePages.HOME)

    category.key = _create_category(
        user, home, category.definition, results=results,
        browser_failures=browser_failures,
    )
    results.record("category", category.entity.db)


@pytest.mark.e2e
def test_create_category_with_form(get_admin, get_user):
    """
    Verify category with attached form shows form fields.

    When a category has an attached Form entity, pages created in
    that category will have the form's fields. This test verifies
    the new page form on the category index shows all schema fields.

    Framework usage:
        - category.schema: List of field definitions from attached form
        - category.new_page_form(): Opens and returns the create page form
    """
    user = get_admin()
    category = Categories.test_create_category_with_form.get(user, create=False)
    home = user.go(SitePages.HOME)
    category.key = _create_category(user, home, category.definition)
    category_form = category.definition.form.get(user)

    category_page = user.go(category)
    new_page_form = category_page.new_page_form()
    assert FormSelect(new_page_form).contains(category_form)


# @template categories/index.html::view_header
# @template menus.html::title
# @template menus.html::delete
@pytest.mark.e2e
def test_delete_category(get_admin, get_user):
    """Deleting a category from its menu deletes pages created in it."""
    user = get_admin()
    category = Categories.test_delete_category.get(user)
    page = Entities.PAGE.create({
        "name": "Category deletion page",
        "model": category.entity,
    })
    page.save()
    assert database_get.entity(page.key)["model"] == category.entity.key
    user.go(category)

    user.page.get_by_role("button", name="Category actions").click()
    menu = user.page.get_by_role("menu", name="Category actions")
    menu.get_by_role("menuitem", name="Delete").click()

    Modal(user.page).delete()
    expect(user.page).to_have_url(re.compile(r"/$"))
    assert database_get.entity(category.entity.key) is None
    assert database_get.entity(page.key) is None
