import re
from copy import copy
from types import SimpleNamespace
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from config import SETTINGS
from lagniappe.core.definitions import Fetch, General, Levels, Site
from lagniappe.core.entities import Entities
from testing.definitions import Groups, Permissions, SitePages, Users
from testing.definitions.group_definitions import GroupDefinition
from testing.definitions.user_definitions import UserDefinition
from testing.elements import Buttons, Modal, PermissionsForm, SpinnerButtons
from testing.resources import Category, Group, Page, Project
from testing.utility.polling import expect_poll_result
from testing.utility.user_cache import acknowledge_user_cache_invalidation

pytestmark = pytest.mark.e2e


def _new_group(user, name):
    return Group(
        user=user,
        definition=GroupDefinition(name=f"{name} {uuid4().hex}"),
    )


def _set_and_verify_permissions(user, group, permissions):
    permissions_form = PermissionsForm(user, group)
    expect(permissions_form.form).to_be_visible()

    for p in permissions.definition:
        resource = p[0].get(user) if hasattr(p[0], "get") else p[0]
        permissions_form.set(resource, p[1])

    permissions_form.submit()
    for p in permissions.definition:
        resource = p[0].get(user) if hasattr(p[0], "get") else p[0]
        permissions_form.verify(resource, p[1])


def _create_group(user, user_index, group):
    groups = user_index.create_user_group_form
    name = group.definition.name
    groups.locator(user_index.GROUP_NAME_INPUT).fill(name)

    with user.page.expect_response("**/create-group"):
        SpinnerButtons.CREATE.click(groups)

    title = f"{name} Permissions"
    title_matches = user.locate(f"[data-title='{title}']")
    expect(title_matches).to_have_count(1)
    permissions_widget = user.locate(f"form[data-title='{title}']")
    expect(permissions_widget).to_have_count(1)
    expect(permissions_widget).to_be_visible()
    group.key = permissions_widget.get_attribute("data-key")
    assert group.key

    return title


# @template common.html::format_name
# @template users/tools.html::group_permissions
def test_group_column_link_opens_group_tools_and_tracks_url(get_admin, get_user):
    owner = get_admin()
    member = get_user(Users.general_users_view_only, creator=owner)
    group = Groups.general_users_view_only.get(owner)
    user_index = owner.go(SitePages.USER_INDEX)

    create_user = user_index.create_user_form
    expect(create_user).to_be_visible()

    row = owner.locate(f"#table tbody tr[data-key='{member.entity.page.urlsafe_key}']")
    expect(row).to_be_visible()
    group_link = row.locator("td[data-column='groups'] a[data-kind='group']")
    expect(group_link).to_have_attribute(
        "href", re.compile(rf"/users/index\?group={re.escape(group.key)}$")
    )

    group_link.click()

    permissions = owner.locate(
        f"form[data-widget^='GroupPermissions/'][data-key='{group.key}']"
    )
    expect(permissions).to_be_visible()
    expect(create_user).to_be_hidden()
    expect(owner.page).to_have_url(
        re.compile(rf"/users/index\?group={re.escape(group.key)}$")
    )

    owner.reload(user_index)
    expect(permissions).to_be_visible()

    owner.locate(user_index.GROUPS_NAV).locator(
        "button[lp-control='reset']"
    ).click()
    expect(owner.page).to_have_url(re.compile(r"/users/index$"))


# @template users/tools.html::create_user_group
# @template users/tools.html::group_permissions
def test_set_general_permissions(get_admin):
    user = get_admin()
    user_index = user.go(SitePages.USER_INDEX)
    group = _new_group(user, "Model View Group")

    nav_title = _create_group(user, user_index, group)

    groups_nav = user.locate(user_index.GROUPS_NAV)
    expect(groups_nav.locator('[data-role="title"]')).to_have_text(nav_title)
    permissions = Permissions.test_set_general.get(user)

    _set_and_verify_permissions(user, group, permissions)


# @template users/tools.html::create_user_group
# @template users/tools.html::group_permissions
# @template users/tools.html::user_groups
# @template users/permissions.html::sections
def test_set_entity_specific_permissions(get_admin, get_user, browser_failures):
    owner = get_admin()
    suffix = uuid4().hex
    granted_category_entity = Entities.CATEGORY.create(
        {"name": f"Perm Category {suffix}"}
    )
    granted_category_entity.save()
    granted_project_entity = Entities.PROJECT.create(
        {"name": f"Perm Project {suffix}"}
    )
    granted_project_entity.save()
    page_category_entity = Entities.CATEGORY.create(
        {"name": f"Perm Page Parent {suffix}"}
    )
    page_category_entity.save()
    granted_page_entity = Entities.PAGE.create(
        {
            "name": f"Perm Page {suffix}",
            "model": page_category_entity,
        }
    )
    granted_page_entity.save()
    target_group_entity = Entities.USER_GROUP.create(f"Perm Target Group {suffix}")
    target_group_entity.save()

    granted_category = Category(
        user=owner,
        definition=SimpleNamespace(name=granted_category_entity.name),
    )
    granted_category.entity = granted_category_entity
    granted_project = Project(
        user=owner,
        definition=SimpleNamespace(name=granted_project_entity.name),
    )
    granted_project.entity = granted_project_entity
    granted_page = Page(
        user=owner,
        definition=SimpleNamespace(name=granted_page_entity.name),
    )
    granted_page.entity = granted_page_entity
    target_group = Group(
        user=owner,
        definition=GroupDefinition(name=target_group_entity.name),
    )
    target_group.entity = target_group_entity

    group = _new_group(owner, "Entity Specific Group")
    member = None
    try:
        user_index = owner.go(SitePages.USER_INDEX)
        nav_title = _create_group(owner, user_index, group)

        groups_nav = owner.locate(user_index.GROUPS_NAV)
        expect(groups_nav.locator('[data-role="title"]')).to_have_text(nav_title)
        expect(owner.page).to_have_url(
            re.compile(rf"/users/index\?group={re.escape(group.key)}$")
        )

        # Attach a fresh member to this group before saving so each UI save exercises
        # real group-to-member permission propagation and cache invalidation.
        member = get_user(
            UserDefinition(
                name=f"Entity Perm Member {suffix[:8]}",
                email=f"entity-perm-member-{suffix}@example.test",
            ),
            creator=owner,
        )
        created_group_entity = Entities.fetch_one(group.key, request=Fetch.direct())
        member_entity = Entities.fetch_one(member.entity.key, request=Fetch.direct())
        member_entity.groups = [created_group_entity]
        member_entity.properties.permissions.create()
        Entities.save(member_entity)
        acknowledge_user_cache_invalidation(member)

        permissions_form = PermissionsForm(owner, group)
        categories_section = permissions_form.form.locator("[data-section='categories']")
        projects_section = permissions_form.form.locator("[data-section='projects']")
        pages_section = permissions_form.form.locator("[data-section='pages']")
        users_section = permissions_form.form.locator("[data-section='users']")
        groups_section = permissions_form.form.locator("[data-section='groups']")

        # PermissionSections rules (upgrade overrides allowed below top ceiling):
        # 1) Global MODELS = VIEW keeps Categories/Projects/Pages visible for overrides;
        #    Global MODELS = CREATE covers all models and hides them.
        permissions_form.set(General.MODELS, Levels.VIEW)
        for section in (categories_section, projects_section, pages_section):
            expect(section).to_have_attribute("data-visible", "true")
            expect(section).to_be_visible()
        permissions_form.set(General.MODELS, Levels.CREATE)
        for section in (categories_section, projects_section, pages_section):
            expect(section).to_have_attribute("data-visible", "false")
            expect(section).to_be_hidden()
        permissions_form.set(General.MODELS, Levels.NONE)
        for section in (categories_section, projects_section, pages_section):
            expect(section).to_have_attribute("data-visible", "true")
            expect(section).to_be_visible()

        # 2) Global USERS = ASSIGN keeps Groups visible for per-group overrides;
        #    Global USERS = DELETE covers all groups and hides the Groups section.
        permissions_form.set(General.USERS, Levels.ASSIGN)
        expect(groups_section).to_have_attribute("data-visible", "true")
        expect(groups_section).to_be_visible()
        permissions_form.set(General.USERS, Levels.DELETE)
        expect(groups_section).to_have_attribute("data-visible", "false")
        expect(groups_section).to_be_hidden()
        permissions_form.set(General.USERS, Levels.NONE)
        expect(groups_section).to_have_attribute("data-visible", "true")
        expect(groups_section).to_be_visible()

        # 3) Add Page, Category, Project, and Group grants via segmented controls;
        # adding a Group grant keeps the global USERS section visible for baseline grants.
        permissions_form.set(granted_category, Levels.EDIT)
        permissions_form.set(granted_project, Levels.PUBLISH)
        permissions_form.set(granted_page, Levels.EDIT)
        permissions_form.set(target_group, Levels.ASSIGN)
        expect(users_section).to_have_attribute("data-visible", "true")
        expect(users_section).to_be_visible()

        permissions_form.submit()
        for resource, level in (
            (granted_category, Levels.EDIT),
            (granted_project, Levels.PUBLISH),
            (granted_page, Levels.EDIT),
            (target_group, Levels.ASSIGN),
        ):
            permissions_form.verify(resource, level)

        saved_group = Entities.fetch_one(group.key, request=Fetch.direct())
        assert saved_group.permissions[granted_category_entity.hash] == Levels.EDIT.value
        assert saved_group.permissions[granted_project_entity.hash] == Levels.PUBLISH.value
        assert saved_group.permissions[granted_page_entity.hash] == Levels.EDIT.value
        assert saved_group.permissions[target_group_entity.hash] == Levels.ASSIGN.value

        owner.reload(user_index)
        permissions_form = PermissionsForm(owner, group)
        for resource, level in (
            (granted_category, Levels.EDIT),
            (granted_project, Levels.PUBLISH),
            (granted_page, Levels.EDIT),
            (target_group, Levels.ASSIGN),
        ):
            permissions_form.verify(resource, level)
        expect(
            permissions_form.form.locator("[data-section='users']")
        ).to_have_attribute("data-visible", "true")

        # Verify member experiences the granted Page & Category access in browser.
        granted_page_url = (
            f"{SETTINGS.test_config['BASE_URL'].rstrip('/')}/pages/{granted_page.key}"
        )
        page_response = acknowledge_user_cache_invalidation(member, granted_page_url)
        assert page_response.status == 200
        expect(member.locate(Page.PAGE_TITLE)).to_contain_text(
            granted_page.definition.name
        )
        expect(member.locate("[lp-view]")).to_have_attribute("data-readonly", "false")

        member_category = Category(
            user=member,
            definition=granted_category.definition,
        )
        member_category.entity = granted_category_entity
        member.go(member_category)
        expect(member.page).to_have_title(
            re.compile(re.escape(granted_category.definition.name))
        )

        # Remove Page and Group rows: removing the last Group grant restores USERS.
        permissions_form.remove(granted_page)
        permissions_form.remove(target_group)
        expect(
            permissions_form.form.locator("[data-section='users']")
        ).to_have_attribute("data-visible", "true")
        expect(permissions_form.form.locator("[data-section='users']")).to_be_visible()

        permissions_form.submit()
        updated_group = Entities.fetch_one(group.key, request=Fetch.direct())
        assert granted_page_entity.hash not in updated_group.permissions
        assert target_group_entity.hash not in updated_group.permissions
        assert (
            updated_group.permissions[granted_category_entity.hash] == Levels.EDIT.value
        )
        assert (
            updated_group.permissions[granted_project_entity.hash]
            == Levels.PUBLISH.value
        )

        owner.reload(user_index)
        permissions_form = PermissionsForm(owner, group)
        expect(permissions_form.specific_permission_row(granted_page)).to_have_count(0)
        expect(permissions_form.specific_permission_row(target_group)).to_have_count(0)
        permissions_form.verify(granted_category, Levels.EDIT)
        permissions_form.verify(granted_project, Levels.PUBLISH)
        expect(permissions_form.form.locator("[data-section='users']")).to_be_visible()

        # Verify member loses access to the removed Page while keeping Category access.
        with browser_failures.expect_http_error(
            member, status=403, path=granted_page_url
        ):
            revoked_response = acknowledge_user_cache_invalidation(
                member, granted_page_url
            )
        assert revoked_response.status == 403
        expect(member.page).to_have_title("Error 403")

        member.go(member_category)
        expect(member.page).to_have_title(
            re.compile(re.escape(granted_category.definition.name))
        )

        # Nested Back arrow returns to groups list, resets heading, and clears ?group=.
        back_button = owner.locate(user_index.GROUPS_NAV).locator(
            "button[lp-control='reset']"
        )
        expect(back_button).to_be_visible()
        expect(back_button).to_have_attribute("aria-label", "Back to groups")
        expect(back_button.locator("[data-icon='back']")).to_be_visible()
        back_button.click()

        expect(permissions_form.form).to_be_hidden()
        expect(owner.locate("[data-role='group-selectors']")).to_be_visible()
        expect(
            owner.locate(user_index.GROUPS_NAV).locator("[data-role='title']")
        ).to_have_text("User Groups")
        expect(owner.page).to_have_url(re.compile(r"/users/index$"))
    finally:
        if member is not None:
            saved_member = Entities.fetch_one(member.entity.key, request=Fetch.direct())
            if saved_member:
                saved_member.groups = []
                saved_member.properties.permissions.create()
                Entities.save(saved_member)
        for key in (
            group.key,
            target_group_entity.key,
            granted_page_entity.key,
            page_category_entity.key,
            granted_category_entity.key,
            granted_project_entity.key,
        ):
            if not key:
                continue
            saved = Entities.fetch_one(key, request=Fetch.direct())
            if saved:
                Entities.delete(saved)


# @template users/tools.html::group_permissions
# @template users/tools.html::group_selector
def test_rename_group(get_admin):
    user = get_admin()
    user_index = user.go(SitePages.USER_INDEX)
    group = _new_group(user, "Rename Flow Group")
    _create_group(user, user_index, group)

    permissions = PermissionsForm(user, group)
    renamed = f"Renamed User Group {uuid4().hex}"
    name_input = permissions.form.locator("input[name='name']")
    expect(name_input).to_have_value(group.definition.name)
    name_input.fill(renamed)
    expect(name_input).to_have_value(renamed)
    permissions.submit()

    groups = user.locate(user_index.USER_GROUPS_COMPONENT)
    selector = groups.locator(f"button[data-key='{group.key}']")
    expect(selector.locator("[data-role='group-name']")).to_have_text(renamed)
    expect(permissions.form).to_have_attribute(
        "data-title", f"{renamed} Permissions"
    )
    expect(groups.locator("[data-role='title']")).to_have_text(
        f"{renamed} Permissions"
    )
    expect(name_input).to_have_value(renamed)

    user.reload(user_index)
    expect(selector.locator("[data-role='group-name']")).to_have_text(renamed)
    expect(name_input).to_have_value(renamed)


# @template users/tools.html::group_permissions
# @template users/permissions.html::sections
def test_permissions_html_preserves_dirty_form_until_explicit_reset(get_admin):
    owner = get_admin()
    collaborator = copy(owner)
    collaborator.page = owner.page.context.new_page()
    user_index = owner.go(SitePages.USER_INDEX)
    group = _new_group(owner, "Permission Revision Group")
    _create_group(owner, user_index, group)
    local = PermissionsForm(owner, group)
    local_name = local.form.locator("input[name='name']")
    local_name.fill("Unsaved group name")

    remote_index = collaborator.go(SitePages.USER_INDEX)
    remote_index.user_groups.locator(f"button[data-key='{group.key}']").click()
    remote = PermissionsForm(collaborator, group)
    saved_name = f"Saved group name {uuid4().hex}"
    remote.form.locator("input[name='name']").fill(saved_name)
    remote.set(General.MODELS, Levels.VIEW)
    with expect_poll_result(owner.page, subscription_id=f"edit:{group.key}", timeout=25000):
        response = remote.submit()

    assert response.headers["content-type"].startswith("text/html")
    assert 'data-form-control="permission-sections"' in response.text()
    assert 'data-section="models"' in response.text()
    marker = local.form.locator("[lp-edited-marker]")
    expect(marker).to_be_visible()
    expect(local_name).to_have_value("Unsaved group name")
    local.verify(General.MODELS, Levels.NONE)
    marker.locator("[data-role='edited-reset']").click()
    expect(local_name).to_have_value(saved_name)
    local.verify(General.MODELS, Levels.VIEW)
    expect(marker).to_be_hidden()

    # The replacement is editable and retains ordinary form submission behavior.
    local.set(General.MODELS, Levels.NONE)
    local.submit()
    local.verify(General.MODELS, Levels.NONE)


# @template users/tools.html::public_permissions
@pytest.mark.e2e_group("public_users")
def test_set_public_permissions(get_user):
    owner = get_user(Users.OWNER)
    user_index = owner.go(SitePages.USER_INDEX)
    public_form = user_index.public_permissions_form
    permissions_form = PermissionsForm(owner, form=public_form)

    permissions_form.set(Site.PUBLIC, Levels.FALSE)
    permissions_form.submit()
    permissions_form.verify(Site.PUBLIC, Levels.FALSE)

    anonymous = get_user(Users.ANONYMOUS)
    login_page = anonymous.go(SitePages.LOGIN_PAGE)
    auth_method = anonymous.locate(login_page.AUTH_METHOD_FORM)
    expect(auth_method).to_be_visible()
    auth_method.locator("[data-role='show-email-check']").click()
    email_check = anonymous.locate(login_page.EMAIL_CHECK_FORM)
    expect(email_check).to_be_visible()
    email_check.locator("input[type='email']").fill(
        f"closed-public-{uuid4().hex}@example.test"
    )
    with anonymous.page.expect_response("**/users/check-user-status?**"):
        email_check.locator(Buttons.SIGNIN).click()
    expect(anonymous.locate(login_page.SIGN_IN_FORM)).to_be_visible()
    expect(anonymous.locate(login_page.FIRST_TIME_SETUP_FORM)).not_to_be_visible()

    try:
        permissions_form.set(Site.PUBLIC, Levels.TRUE)
        permissions_form.set(General.MODELS, Levels.VIEW)
        permissions_form.set(General.FORMS, Levels.VIEW)
        permissions_form.submit()
        permissions_form.verify(Site.PUBLIC, Levels.TRUE)

        anonymous = get_user(Users.ANONYMOUS)
        login_page = anonymous.go(SitePages.LOGIN_PAGE)
        auth_method = anonymous.locate(login_page.AUTH_METHOD_FORM)
        expect(auth_method).to_be_visible()
        auth_method.locator("[data-role='show-email-check']").click()
        email_check = anonymous.locate(login_page.EMAIL_CHECK_FORM)
        expect(email_check).to_be_visible()
        email_check.locator("input[type='email']").fill(
            f"open-public-{uuid4().hex}@example.test"
        )
        with anonymous.page.expect_response("**/users/check-user-status?**"):
            email_check.locator(Buttons.SIGNIN).click()
        expect(anonymous.locate(login_page.FIRST_TIME_SETUP_FORM)).to_be_visible()
        expect(anonymous.locate(login_page.SIGN_IN_FORM)).not_to_be_visible()
    finally:
        user_index = owner.go(SitePages.USER_INDEX)
        public_form = user_index.public_permissions_form
        permissions_form = PermissionsForm(owner, form=public_form)
        permissions_form.set(Site.PUBLIC, Levels.FALSE)
        permissions_form.submit()


# @template users/tools.html::group_nav
def test_delete_group_refreshes_group_navigation(get_admin):
    user = get_admin()
    user_index = user.go(SitePages.USER_INDEX)
    group = _new_group(user, "Delete Flow Group")

    _create_group(user, user_index, group)

    groups = user.locate(user_index.USER_GROUPS_COMPONENT)
    selector = groups.locator(f"button[data-key='{group.key}']")
    form = groups.locator(f"form[data-key='{group.key}']")
    expect(selector).to_have_count(1)
    expect(form).to_be_visible()

    delete_button = groups.locator(Buttons.LP_DELETE)
    expect(delete_button).to_be_visible()
    with user.page.expect_response("**/delete-group/*"):
        Modal(user.page).open(delete_button).delete()

    expect(selector).to_have_count(0)
    expect(form).to_have_count(0)
    expect(groups.locator("[data-role='title']")).to_have_text("User Groups")


# @template users/tools.html::group_nav
# @template users/tools.html::group_permissions
def test_group_detail_members_restricted_cards_upgrade_override_and_fail_closed_delete(
    get_admin,
    get_user,
    browser_failures,
):
    owner = get_admin()
    suffix = uuid4().hex[:8]
    category_entity = Entities.CATEGORY.create(
        {"name": f"Override Category {suffix}"}
    )
    category_entity.save()
    restricted_page_entity = Entities.PAGE.create(
        {"name": f"Sole Group Page {suffix}", "model": category_entity}
    )
    group = _new_group(owner, "Detail Impact Group")
    member = None
    try:
        user_index = owner.go(SitePages.USER_INDEX)
        _create_group(owner, user_index, group)
        created_group = Entities.fetch_one(group.key, request=Fetch.direct())
        owner.locate(user_index.USER_GROUPS_COMPONENT).locator(
            "[data-role='controls'] button[lp-control='reset']"
        ).click()
        expect(
            owner.locate("[data-role='public-group-selector'] [data-role='public-status-badge']")
        ).to_be_visible()

        member = get_user(
            UserDefinition(
                name=f"Group Impact Member {suffix}",
                email=f"group-impact-member-{suffix}@example.test",
            ),
            creator=owner,
        )
        member_entity = Entities.fetch_one(member.entity.key, request=Fetch.direct())
        member_entity.groups = [created_group]
        member_entity.properties.permissions.create()
        Entities.save(member_entity)

        restricted_page_entity.groups = [created_group]
        restricted_page_entity.save()

        # Navigate with ?group= so lazy group detail loads Members + Restricted cards.
        owner.go(SitePages.USER_INDEX, query_params={"group": group.key})
        permissions_form = PermissionsForm(owner, group)
        expect(permissions_form.form).to_be_visible()

        members_card = permissions_form.form.locator("[data-role='group-members']")
        restricted_card = permissions_form.form.locator(
            "[data-role='group-restricted-items']"
        )
        expect(members_card).to_be_visible()
        expect(members_card).to_contain_text(member.name)
        expect(restricted_card).to_be_visible()
        expect(restricted_card).to_contain_text(restricted_page_entity.name)

        # Save MODELS=VIEW + Category=EDIT upgrade override together.
        category_res = Category(
            user=owner,
            definition=SimpleNamespace(name=category_entity.name),
        )
        category_res.entity = category_entity
        permissions_form.set(General.MODELS, Levels.VIEW)
        permissions_form.set(category_res, Levels.EDIT)
        permissions_form.submit()

        saved_group = Entities.fetch_one(group.key, request=Fetch.direct())
        assert saved_group.permissions["models"] == Levels.VIEW.value
        assert saved_group.permissions[category_entity.hash] == Levels.EDIT.value

        # Deleting the sole restricting group must fail closed to admin-only.
        groups_comp = owner.locate(user_index.USER_GROUPS_COMPONENT)
        with owner.page.expect_response("**/delete-group/*"):
            Modal(owner.page).open(groups_comp.locator(Buttons.LP_DELETE)).delete()

        reloaded_page = Entities.fetch_one(
            restricted_page_entity.key, request=Fetch.root()
        )
        assert reloaded_page.db.get("restricted_to") == ["admin"]

        page_path = f"/pages/{restricted_page_entity.urlsafe_key}"
        page_url = f"{SETTINGS.test_config['BASE_URL'].rstrip('/')}{page_path}"
        with browser_failures.expect_http_error(member, status=403, path=page_path):
            denied = member.page.goto(page_url)
        assert denied is not None and denied.status == 403
    finally:
        if member is not None:
            saved_member = Entities.fetch_one(member.entity.key, request=Fetch.direct())
            if saved_member:
                saved_member.groups = []
                saved_member.properties.permissions.create()
                Entities.save(saved_member)
        for key in (group.key, restricted_page_entity.key, category_entity.key):
            if not key:
                continue
            saved = Entities.fetch_one(key, request=Fetch.direct())
            if saved:
                Entities.delete(saved)
