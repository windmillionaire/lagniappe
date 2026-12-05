"""
Tests for starred items functionality.

Entities can be starred for quick access from the Home starred list. Existing
Home list controls remain icon-only shortcuts; entity pages expose labeled
Star/Unstar commands in their title menus.

Related Files:
    Application:
        - lagniappe/web/routes/home/main.py: toggle_star() route (PATCH /l/toggle-star/<key>)
        - lagniappe/web/templates/home/starred.html: Starred list component
        - lagniappe/web/templates/controls.html: icon-only home star() macro
        - lagniappe/web/templates/menus.html: labeled title-menu star() macro
        - src/script/views/base/core.ts: Core._toggleStar() handler

    Core:
        - lagniappe/core/entities/user.py: User.properties.starred
        - lagniappe/core/entities/home.py: Home entity

    Test Framework:
        - testing/definitions/categories.py: Categories for testing
        - testing/definitions/projects.py: Projects for testing
        - testing/definitions/pages.py: Pages for testing
        - testing/resources/home.py: HomePage selectors

Star controls use data-active="true/false" to track state. Clicking toggles via
PATCH to /l/toggle-star/<key>. The client updates both the hidden title-menu
source and its portal clone so an already-created menu stays current.
"""

from uuid import uuid4

import pytest
from playwright.sync_api import expect

from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import utility as database_utility
from testing.definitions import (
    Categories,
    Pages,
    Projects,
    SitePages,
    Uploads,
    Users,
)
from testing.elements import StarButton
from testing.resources import File


def _title_star_action(user, menu_name, action_name):
    trigger = user.page.get_by_role("button", name=menu_name)
    menu = user.page.get_by_role("menu", name=menu_name)
    if not menu.is_visible():
        trigger.click()

    # The first click cold-loads EntityMenu; its portal can become visible
    # before the background activation finishes replacing its options.
    expect(trigger).not_to_have_attribute("aria-busy", "true")
    menu = user.page.get_by_role("menu", name=menu_name)
    expect(menu).to_be_visible()

    action = menu.get_by_role("menuitem", name=action_name, exact=True)
    expect(action).to_be_visible()
    expect(action).to_have_attribute(
        "data-active", "true" if action_name == "Unstar" else "false"
    )
    icon_state = "active" if action_name == "Unstar" else "inactive"
    expect(action.locator(f"[data-icon='star.{icon_state}']")).to_be_visible()
    return action


def _toggle_title_star(user, menu_name, action_name):
    action = _title_star_action(user, menu_name, action_name)
    with user.page.expect_response("**/l/toggle-star/*"):
        action.click()
    expect(user.page.get_by_role("menu", name=menu_name)).to_be_hidden()


# @scaffolding testing/elements/containers.py::List.find_item
# @template menus.html::star
@pytest.mark.e2e
def test_star_category(get_admin, get_user):
    """Verify starring and unstarring categories and projects from home lists and title menus."""
    user = get_admin()
    category = Categories.test_star_category.get(user)
    project = Projects.test_star_project.get(user)
    home = user.go(SitePages.HOME)

    # 1. Category: star & unstar from Home category list, then star from Category title menu.
    category_item = home.category_list.find_item(category)
    star_button = StarButton(category_item)
    assert star_button.is_unstarred is True
    star_button.toggle()
    assert star_button.is_starred is True

    starred_category = home.starred_list.get_item(category)
    expect(starred_category).to_be_visible()

    star_button.toggle()
    assert star_button.is_unstarred is True
    expect(starred_category).not_to_be_visible()

    user.go(category)
    _toggle_title_star(user, "Category actions", "Star")
    _title_star_action(user, "Category actions", "Unstar")

    home = user.go(SitePages.HOME)
    expect(home.starred_list.get_item(category)).to_be_visible()

    # 2. Project: star & unstar from Home project list (verifying counter & toggle state),
    #    then star from Project title menu and confirm persistence on Home.
    project_item = home.project_list.find_item(project)
    starred_count = user.locate(home.STARRED_COUNT)
    starred_toggle = user.locate(home.STARRED_LIST_TOGGLE)
    initial_count = int((starred_count.text_content() or "0").strip())

    project_star = StarButton(project_item)
    assert project_star.is_unstarred is True
    project_star.toggle()
    assert project_star.is_starred is True
    expect(starred_count).to_have_text(str(initial_count + 1))
    expect(starred_toggle).not_to_contain_class("opacity-50")
    expect(starred_toggle).not_to_contain_class("pointer-events-none")

    starred_project = home.starred_list.get_item(project)
    expect(starred_project).to_be_visible()

    project_star.toggle()
    assert project_star.is_unstarred is True
    expect(starred_count).to_have_text(str(initial_count))
    expect(starred_project).not_to_be_visible()

    user.go(project)
    _toggle_title_star(user, "Project actions", "Star")
    _title_star_action(user, "Project actions", "Unstar")

    home = user.go(SitePages.HOME)
    expect(home.starred_list.get_item(project)).to_be_visible()
    assert StarButton(home.project_list.find_item(project)).is_starred is True


# @template menus.html::star
@pytest.mark.e2e
def test_star_page(get_admin, get_user):
    """Verify starring and unstarring pages and files via title menus and the Home starred list."""
    user = get_admin()
    page = Pages.test_star_page.get(user)

    # 1. Page: star from title menu, navigate from Home starred list, unstar from Page view.
    user.go(page)
    page.wait_for_interaction_readiness()
    _toggle_title_star(user, "Page actions", "Star")
    _title_star_action(user, "Page actions", "Unstar")

    home = user.go(SitePages.HOME)
    starred_page = home.starred_list.get_item(page)
    expect(starred_page).to_be_visible()

    with user.page.expect_navigation():
        starred_page.click()
    page.initialize_view()
    page.wait_for_interaction_readiness()
    _toggle_title_star(user, "Page actions", "Unstar")
    _title_star_action(user, "Page actions", "Star")

    # 2. File: upload, star from File actions menu, verify on Home, then unstar.
    file = File.upload_from_page(
        user,
        Pages.test_file_upload_page,
        Uploads.plain_text_file,
    )
    user.go(file)
    _toggle_title_star(user, "File actions", "Star")
    _title_star_action(user, "File actions", "Unstar")

    home = user.go(SitePages.HOME)
    expect(home.starred_list.get_item(file)).to_be_visible()

    user.go(file)
    _toggle_title_star(user, "File actions", "Unstar")
    _title_star_action(user, "File actions", "Star")


# @template home/starred.html::list
@pytest.mark.e2e
def test_unavailable_starred_items_can_be_unstarred_from_home(
    get_admin, get_user
):
    """Inaccessible and deleted starred entries render clearly on Home and can be removed."""
    owner = get_admin()
    target_entity = Entities.CATEGORY.create(
        {"name": f"Inaccessible Star Target {uuid4().hex}"}
    )
    target_entity.save()
    target_key = target_entity.urlsafe_key
    restricted = get_user(Users.user_one_category, creator=owner)
    saved_user = Entities.USER.load(restricted.email)
    starred_before = list(saved_user.db.get("starred", []))

    forbidden_path = f"/l/toggle-star/{target_key}"
    deleted_key = database_utility.create_named_key(
        "page", f"missing-star-{uuid4().hex}"
    )
    deleted_urlsafe_key = database_get.urlsafe_key(deleted_key)
    deleted_path = f"/l/toggle-star/{deleted_urlsafe_key}"
    saved_user.db["starred"] = [target_entity.key, deleted_key]
    saved_user.save()

    try:
        with restricted.page.expect_response("**/l/get/starred"):
            home = restricted.go(SitePages.HOME)
        expect(restricted.locate(home.STARRED_COUNT)).to_have_text("2")
        toggle = restricted.locate(home.STARRED_LIST_TOGGLE)
        starred = restricted.locate(home.STARRED_LIST)
        expect(starred).to_have_attribute("loaded", "")
        expect(starred).to_be_visible()
        inaccessible = starred.locator(
            f"li[data-role='unavailable-starred-item'][data-key='{target_key}']"
        )
        expect(inaccessible).to_have_attribute("data-state", "inaccessible")
        expect(inaccessible).to_contain_text("no longer accessible")
        missing = starred.locator(
            "li[data-role='unavailable-starred-item']"
            f"[data-key='{deleted_urlsafe_key}']"
        )
        expect(missing).to_have_attribute("data-state", "missing")
        expect(missing).to_contain_text("no longer exists")

        with restricted.page.expect_response(f"**{forbidden_path}"):
            inaccessible.get_by_role("button", name="Unstar").click()
        expect(inaccessible).not_to_be_attached()
        expect(restricted.locate(home.STARRED_COUNT)).to_have_text("1")

        with restricted.page.expect_response(f"**{deleted_path}"):
            missing.get_by_role("button", name="Unstar").click()
        expect(missing).not_to_be_attached()
        expect(restricted.locate(home.STARRED_COUNT)).to_have_text("0")
        expect(starred).not_to_be_visible()
        expect(toggle).to_contain_class("pointer-events-none")
        saved_user = Entities.USER.load(restricted.email)
        assert target_entity.key not in saved_user.db.get("starred", [])
        assert deleted_key not in saved_user.db.get("starred", [])
    finally:
        saved_user = Entities.USER.load(restricted.email)
        saved_user.db["starred"] = starred_before
        saved_user.save()
        Entities.delete(target_entity)
