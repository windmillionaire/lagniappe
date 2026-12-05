import re
from types import SimpleNamespace
from uuid import uuid4

from playwright.sync_api import expect
import pytest

from lagniappe.core.definitions import Fetch, Levels, Site
from lagniappe.core.entities import Entities
from testing.definitions import Categories, Groups, SitePages, Users
from testing.elements import (
    MobileTableControls,
    Modal,
    PermissionsForm,
    Select,
    SpinnerButtons,
    Table,
    Tabs,
)
from testing.resources import Page
from testing.utility.network import browser_fetch, expect_successful_response
from testing.utility.reconnect import expect_reconnect_refresh

pytestmark = pytest.mark.e2e


def _set_public_users_allowed(owner, enabled):
    user_index = owner.go(SitePages.USER_INDEX)
    permissions = PermissionsForm(
        owner,
        form=user_index.public_permissions_form,
    )
    permissions.set(Site.PUBLIC, Levels.TRUE if enabled else Levels.FALSE)
    permissions.submit()


def _create_public_user(email, name):
    user = Entities.USER.create(
        {
            "email": email,
            "name": name,
            "is_public": True,
            "test_user": True,
        }
    )
    user.save()
    return user


def _user_rows_response(mode):
    suffix = "/users/rows?mode=public" if mode == "public" else "/users/rows"
    return lambda response: (
        response.request.method == "GET" and response.url.endswith(suffix)
    )


# @template users/index.html::public_users_toggle
@pytest.mark.e2e_group("public_users")
def test_users_index_public_toggle_hidden_when_public_users_disabled(get_admin):
    owner = get_admin()
    _set_public_users_allowed(owner, False)

    user_index = owner.go(SitePages.USER_INDEX)

    expect(owner.locate(user_index.PUBLIC_USERS_TOGGLE)).to_have_count(0)


# @template users/index.html::public_users_toggle
@pytest.mark.e2e_group("public_users")
def test_users_index_public_toggle_shows_public_users(get_admin, browser_failures):
    owner = get_admin()
    public_name = f"Public Toggle User {uuid4().hex}"
    public_email = f"{uuid4().hex}@public-toggle.example"
    refreshed_public_name = f"Reconnect Public User {uuid4().hex}"
    refreshed_public_email = f"{uuid4().hex}@public-toggle.example"
    # Keep Owner beyond the first 25-row batch when regular mode is restored.
    regular_users = [Entities.USER.create({
        "name": f"Mode pagination {index} {uuid4().hex}",
        "email": f"{uuid4().hex}@mode-pagination.example",
        "test_user": True,
    }) for index in range(26)]

    try:
        _set_public_users_allowed(owner, True)
        _create_public_user(public_email, public_name)
        Entities.save(*regular_users)

        user_index = owner.go(SitePages.USER_INDEX)
        table = Table(owner)
        public_toggle = owner.locate(user_index.PUBLIC_USERS_TOGGLE_DESKTOP)

        expect(public_toggle).to_be_visible()
        expect(public_toggle).to_have_attribute("data-active", "false")
        expect(table.get_row(public_name)).to_have_count(0)
        expect(owner.locate(f"#table tbody tr[data-key='{owner.entity.page.urlsafe_key}']")).to_be_visible()

        with owner.page.expect_response(_user_rows_response("public")):
            public_toggle.click()

        expect(owner.locate("[lp-view]")).to_have_attribute("data-user-mode", "public")
        expect(owner.locate(user_index.TABLE_BODY)).to_have_attribute("loaded", "")
        expect(public_toggle).to_have_attribute("data-active", "true")
        expect(public_toggle).to_have_attribute("title", "Show regular users")
        expect(table.get_row(public_name)).to_be_visible()
        expect(owner.locate(f"#table tbody tr[data-key='{owner.entity.page.urlsafe_key}']")).to_have_count(0)

        _create_public_user(
            refreshed_public_email,
            refreshed_public_name,
        )
        with expect_reconnect_refresh(owner, browser_failures):
            owner.offline = False

        expect(table.get_row(public_name)).to_be_visible()
        expect(table.get_row(refreshed_public_name)).to_be_visible()
        expect(owner.locate(f"#table tbody tr[data-key='{owner.entity.page.urlsafe_key}']")).to_have_count(0)

        with owner.page.expect_response(_user_rows_response("regular")):
            public_toggle.click()

        expect(owner.locate("[lp-view]")).to_have_attribute("data-user-mode", "regular")
        expect(owner.locate(user_index.TABLE_BODY)).to_have_attribute("loaded", "")
        expect(public_toggle).to_have_attribute("data-active", "false")
        expect(public_toggle).to_have_attribute("title", "Show public users")
        expect(table.get_row(public_name)).to_have_count(0)
        expect(owner.locate(f"#table tbody tr[data-key='{owner.entity.page.urlsafe_key}']")).to_be_visible()
    finally:
        Entities.delete(*regular_users)
        _set_public_users_allowed(owner, False)


def _create_user(user, create_form, definition):
    with expect_successful_response(
        user.page,
        method="POST",
        path="/users/create",
    ):
        SpinnerButtons.CREATE.click(create_form)
    table = Table(user)
    new_row = table.new_row(definition.name)
    return new_row


# @template users/index.html::tools_section
# @template users/tools.html::create_user
def test_create_user_from_index(get_admin):
    owner = get_admin()
    suffix = uuid4().hex
    created_user = SimpleNamespace(
        name=f"User from Index {suffix}",
        email=f"user-from-index-{suffix}@example.test",
    )
    user_index = owner.go(SitePages.USER_INDEX)
    create_form = user_index.create_user_form

    create_form.locator("input[name='name']").fill(created_user.name)
    create_form.locator("input[name='email']").fill(created_user.email)
    ai_options = create_form.locator("input[name='ai_access']")
    expect(ai_options).to_have_count(3)
    expect(
        create_form.locator("input[name='ai_access'][value='NONE']")
    ).to_be_checked()
    create_form.locator("input[name='ai_access'][value='ASK']").check()

    new_row = _create_user(owner, create_form, created_user)
    expect(create_form.locator("input[name='name']")).to_have_value("")
    expect(create_form.locator("input[name='email']")).to_have_value("")
    expect(
        create_form.locator("input[name='ai_access'][value='NONE']")
    ).to_be_checked()

    new_row.locator(Table.ENTITY_URL).click()
    expect(owner.page).to_have_title(re.compile(created_user.name))
    settings_toggle = owner.locate(Page.USER_SETTINGS_TOGGLE).first
    expect(settings_toggle).to_be_visible()
    settings_toggle.click()
    settings_panel = owner.locate(Page.USER_SETTINGS_FORM)
    expect(settings_panel).to_be_visible()
    expect(
        settings_panel.locator("input[name='ai_access'][value='ASK']")
    ).to_be_checked()


# @template users/tools.html::create_user
def test_owner_create_adopts_public_user_and_resets_form(get_admin):
    owner = get_admin()
    suffix = uuid4().hex
    public_user = _create_public_user(
        f"adopt-public-{suffix}@example.test",
        f"Public User Before Adoption {suffix}",
    )
    public_user_key = public_user.key
    previous_page_key = public_user.page.key

    category = Categories.test_basic_inputs_submission.get(owner)
    target_page = Entities.PAGE.create(
        {
            "name": f"Adopted User Page {suffix}",
            "model": category.entity,
        }
    )
    target_page.save()
    group = Groups.general_users_view_only.get(owner)
    adopted_name = f"Owner Provisioned User {suffix}"

    user_index = owner.go(SitePages.USER_INDEX)
    create_form = user_index.create_user_form
    create_form.locator("input[name='name']").fill(adopted_name)
    create_form.locator("input[name='email']").fill(public_user.email)
    create_form.locator("input[name='ai_access'][value='ASK']").check()

    page_select = Select(
        create_form.locator("label").filter(has_text="Attach to Existing Page")
    )
    page_select.input.fill(target_page.name)
    page_select.select_by_key(target_page.urlsafe_key)
    group_select = Select(
        create_form.locator("label").filter(has_text="User Group(s)")
    )
    group_select.select_by_name(group.definition.name)

    new_row = _create_user(
        owner,
        create_form,
        SimpleNamespace(name=adopted_name),
    )
    expect(new_row).to_be_visible()

    saved_user = Entities.USER.load(public_user.email)
    saved_previous_page = Entities.fetch_one(
        previous_page_key,
        request=Fetch.direct(),
    )
    assert saved_user.key == public_user_key
    assert saved_user.name == adopted_name
    assert saved_user.is_public is False
    assert saved_user.page.key == target_page.key
    assert saved_user.ai_access == "ASK"
    assert [saved_group.key for saved_group in saved_user.groups] == [
        group.entity.key
    ]
    assert saved_previous_page.user is None

    expect(create_form.locator("input[name='name']")).to_have_value("")
    expect(create_form.locator("input[name='email']")).to_have_value("")
    expect(
        create_form.locator("input[name='ai_access'][value='NONE']")
    ).to_be_checked()
    reset_page_select = Select(
        create_form.locator("label").filter(has_text="Attach to Existing Page")
    )
    reset_group_select = Select(
        create_form.locator("label").filter(has_text="User Group(s)")
    )
    expect(reset_page_select.input).to_have_value("")
    expect(reset_group_select.input).to_have_value("")


# @template users/tools.html::create_user
def test_non_owner_cannot_set_ai_access_when_creating_user(
    get_admin, get_user, browser_failures
):
    owner = get_admin()
    admin = get_user(Users.admin, creator=owner)
    suffix = uuid4().hex
    email = f"forged-ai-access-{suffix}@example.test"

    user_index = admin.go(SitePages.USER_INDEX)
    create_form = user_index.create_user_form
    expect(create_form).to_have_attribute("data-can-edit-ai", "false")
    expect(create_form.locator("input[name='ai_access']")).to_have_count(0)

    with browser_failures.expect_http_error(
        admin,
        status=403,
        path="/users/create",
    ):
        result = browser_fetch(
            admin,
            "/users/create",
            method="POST",
            data={
                "name": f"Forged AI Access {suffix}",
                "email": email,
                "ai_access": "CREATE",
            },
        )
    assert result["status"] == 403
    assert Entities.USER.load(email) is None


# @template users/tools.html::create_user
def test_create_user_group_selector_accepts_multiple_groups(get_admin):
    owner = get_admin()
    first_group = Groups.general_users_view_only.get(owner)
    second_group = Groups.test_user_one_category.get(owner)
    suffix = uuid4().hex
    created_user = SimpleNamespace(
        name=f"Multi-group User {suffix}",
        email=f"multi-group-user-{suffix}@example.test",
    )
    user_index = owner.go(SitePages.USER_INDEX)
    create_form = user_index.create_user_form

    name_input = create_form.locator("input[name='name']")
    email_input = create_form.locator("input[name='email']")
    name_input.fill(created_user.name)
    email_input.fill(created_user.email)
    group_select = Select(
        create_form.locator("label").filter(has_text="User Group(s)")
    )
    expect(group_select.input).to_have_attribute("data-multiple", "true")
    group_select.select_by_name(first_group.definition.name)
    group_select.select_by_name(second_group.definition.name)

    new_row = _create_user(owner, create_form, created_user)
    saved_user = Entities.USER.load(created_user.email)
    assert {group.key for group in saved_user.groups} == {
        first_group.entity.key,
        second_group.entity.key,
    }

    new_row.locator(Table.ENTITY_URL).click()
    expect(owner.page).to_have_title(re.compile(created_user.name))
    settings_toggle = owner.locate(Page.USER_SETTINGS_TOGGLE).first
    expect(settings_toggle).to_be_visible()
    settings_toggle.click()
    groups = owner.locate(Page.USER_SETTINGS_FORM).locator(
        "[data-role='user-groups']"
    )
    expect(groups.locator("select[name='group'] option:checked")).to_have_count(2)
    group_input = Select(groups).input
    for group in (first_group, second_group):
        expect(
            groups.locator(
                "select[name='group'] "
                f"option[value='{group.entity.urlsafe_key}']:checked"
            )
        ).to_have_count(1)
        expect(group_input).to_have_attribute(
            "placeholder", re.compile(re.escape(group.definition.name))
        )


# @template users/index.html::view_header
# @template table.html::mobile_toggles
def test_user_index_initializes_mobile_tools_and_sorting_on_mobile_load(get_admin):
    owner = get_admin()
    user_index = owner.go(SitePages.USER_INDEX)

    owner.mobile = True
    owner.page.reload()
    user_index.initialize_view()

    create_button = owner.locate(user_index.CREATE_USER_BUTTON)
    expect(create_button).to_be_visible()
    create_button.click()
    expect(owner.locate(user_index.CREATE_USER_WIDGET)).to_be_visible()

    controls = MobileTableControls(owner)
    controls.open()
    controls.filter_button("name").click()

    sorting = owner.locate("#mobile-controls [data-sorts='name']")
    expect(sorting).to_be_visible()
    expect(
        sorting.locator('input[type="radio"][name="name"][value="asc"]')
    ).to_be_visible()


def test_create_user_attached_to_existing_page_preserves_page_info_form(get_admin):
    owner = get_admin()
    category = Categories.test_basic_inputs_submission.get(owner)
    form = category.definition.form.get(owner)
    user_index = owner.go(SitePages.USER_INDEX)
    create_form = user_index.create_user_form

    suffix = uuid4().hex
    existing_page = Entities.PAGE.create(
        {
            "name": f"Attach Existing Page {suffix}",
            "model": category.entity,
            "form": form.entity,
        }
    )
    existing_page.save()
    created_user = SimpleNamespace(
        name=f"Attached Page User {suffix}",
        email=f"attached-page-user-{suffix}@example.test",
    )

    create_form.locator("label").filter(has_text="Name").locator(
        "input[name='name']"
    ).fill(created_user.name)
    create_form.locator("label").filter(has_text="Email").locator(
        "input[name='email']"
    ).fill(created_user.email)
    page_select = create_form.locator("label").filter(
        has_text="Attach to Existing Page"
    )
    page_select = Select(page_select)
    page_select.input.fill(existing_page.name)
    page_select.select_by_key(existing_page.urlsafe_key)

    new_row = _create_user(owner, create_form, created_user)
    new_row.locator(Table.ENTITY_URL).click()

    expect(owner.page).to_have_title(re.compile(existing_page.name))
    assert existing_page.urlsafe_key in owner.page.url

    info_tab = Tabs(owner).info
    expect(info_tab).to_be_visible()
    info_form = info_tab.locator(Page.INFO_FORM)
    expect(info_form).to_be_visible()
    expect(info_form.locator("input[name='input-textab12']")).to_be_visible()

    settings_toggle = owner.locate(Page.USER_SETTINGS_TOGGLE).first
    expect(settings_toggle).to_be_visible()
    settings_toggle.click()
    settings_panel = owner.locate(Page.USER_SETTINGS_FORM)
    expect(settings_panel).to_be_visible()
    expect(settings_panel.locator("input[name='name']")).to_have_value(
        created_user.name
    )
    expect(settings_panel.locator("input[name='email']")).to_have_value(
        created_user.email
    )


# @template table.html::row
# @template controls.html::delete
# @template cell.html::format_table_cell
def test_delete_user_can_preserve_page(get_admin):
    owner = get_admin()
    suffix = uuid4().hex
    cascade_user = Entities.USER.create(
        {
            "name": f"Cascade Page User {suffix}",
            "email": f"cascade-page-user-{suffix}@example.test",
            "test_user": True,
        }
    )
    cascade_user.save()
    cascade_user_key = cascade_user.key
    cascade_page_key = cascade_user.page.key

    created_user = Entities.USER.create(
        {
            "name": f"Preserve Page User {suffix}",
            "email": f"preserve-page-user-{suffix}@example.test",
            "test_user": True,
        }
    )
    created_user.save()
    user_key = created_user.key
    page_key = created_user.page.key

    try:
        user_index = owner.go(SitePages.USER_INDEX)
        groups_tool = owner.locate(user_index.USER_GROUPS_COMPONENT)
        expect(groups_tool).not_to_be_visible()
        cascade_row = Table(owner).get_row(cascade_user.name)
        expect(cascade_row).to_be_visible()
        expect(cascade_row).to_have_attribute("data-key", cascade_user.page.urlsafe_key)
        expect(cascade_row).to_have_attribute("data-hash", cascade_user.page.hash)
        expect(cascade_row).to_have_attribute("data-fingerprint", cascade_user.page.fingerprint)
        expect(cascade_row.locator(
            f"button[lp-delete][data-delete-modal-route='/l/delete/{cascade_user.urlsafe_key}']"
        )).to_have_count(2)

        cascade_row.locator("td[data-column='delete'] button[lp-delete]").click()
        cascade_modal = Modal(owner.page)
        cascade_delete_page = cascade_modal.element.locator(
            "input[name='delete-page']"
        )
        expect(cascade_delete_page).to_be_visible()
        expect(cascade_delete_page).to_be_checked()

        with owner.page.expect_response("**/users/*/delete"):
            cascade_modal.delete()

        expect(cascade_row).not_to_be_attached()
        expect(groups_tool).not_to_be_visible()
        expect(owner.page).to_have_url(re.compile(r"/users/index$"))
        assert Entities.fetch_one(cascade_user_key, request=Fetch.root()) is None
        assert Entities.fetch_one(cascade_page_key, request=Fetch.root()) is None

        row = Table(owner).get_row(created_user.name)
        expect(row).to_be_visible()
        expect(row).to_have_attribute("data-key", created_user.page.urlsafe_key)
        expect(row).to_have_attribute("data-hash", created_user.page.hash)
        expect(row).to_have_attribute("data-fingerprint", created_user.page.fingerprint)

        row.locator("td[data-column='delete'] button[lp-delete]").click()
        modal = Modal(owner.page)
        delete_page = modal.element.locator("input[name='delete-page']")
        expect(delete_page).to_be_visible()
        expect(delete_page).to_be_checked()
        delete_page.uncheck()

        with owner.page.expect_response("**/users/*/delete"):
            modal.delete()

        expect(row).not_to_be_attached()
        expect(groups_tool).not_to_be_visible()
        expect(owner.page).to_have_url(re.compile(r"/users/index$"))
        assert Entities.fetch_one(user_key, request=Fetch.root()) is None

        preserved_page = Entities.fetch_one(page_key, request=Fetch.direct())
        assert preserved_page is not None
        assert preserved_page.user is None
        assert preserved_page.model.name == "Uncategorized Pages"

        owner.page.reload()
        expect(owner.locate("[lp-view]")).to_have_attribute("initialized", "")
        expect(Table(owner).get_row(cascade_user.name)).to_have_count(0)
        expect(Table(owner).get_row(created_user.name)).to_have_count(0)

        preserved_resource = Page(
            user=owner,
            definition=SimpleNamespace(name=preserved_page.name),
        )
        preserved_resource.entity = preserved_page
        owner.go(preserved_resource)
        expect(owner.page).to_have_title(re.compile(preserved_page.name))
        expect(owner.locate(Page.PAGE_TITLE)).to_contain_text(preserved_page.name)
        expect(owner.locate(Page.USER_SETTINGS_TOGGLE)).to_have_count(0)
    finally:
        cascade_page = Entities.fetch_one(cascade_page_key, request=Fetch.direct())
        if cascade_page:
            Entities.delete(cascade_page)
        preserved_page = Entities.fetch_one(page_key, request=Fetch.direct())
        if preserved_page:
            Entities.delete(preserved_page)


# @template users/index.html::view_header
# @template table.html::row
# @template controls.html::delete
def test_user_index_columns_popover_and_delete_modal_dismissal(get_admin):
    owner = get_admin()
    suffix = uuid4().hex
    disposable_user = Entities.USER.create(
        {
            "name": f"Dismiss Modal User {suffix}",
            "email": f"dismiss-modal-user-{suffix}@example.test",
            "test_user": True,
        }
    )
    disposable_user.save()
    user_key = disposable_user.key
    page_key = disposable_user.page.key

    try:
        owner.go(SitePages.USER_INDEX)

        columns_button = owner.page.get_by_role(
            "button", name="Choose visible columns"
        )
        popover = owner.locate("[data-role='columns-popover']")
        expect(columns_button).to_be_visible()
        expect(columns_button).to_have_attribute("aria-expanded", "false")

        columns_button.click()
        expect(columns_button).to_have_attribute("aria-expanded", "true")
        expect(popover).to_be_visible()

        owner.page.keyboard.press("Escape")
        expect(popover).to_be_hidden()
        expect(columns_button).to_have_attribute("aria-expanded", "false")
        expect(columns_button).to_be_focused()

        columns_button.click()
        expect(popover).to_be_visible()
        expect(columns_button).to_have_attribute("aria-expanded", "true")

        owner.locate("[data-nav='view'] [data-role='title']").click()
        expect(popover).to_be_hidden()
        expect(columns_button).to_have_attribute("aria-expanded", "false")

        row = Table(owner).get_row(disposable_user.name)
        expect(row).to_be_visible()
        delete_trigger = row.locator("td[data-column='delete'] button[lp-delete]")

        modal = Modal(owner.page).open(delete_trigger)
        expect(modal.element.get_by_role("button", name="Cancel")).to_be_focused()
        modal.dismiss_escape()
        expect(row).to_be_visible()
        assert Entities.fetch_one(user_key, request=Fetch.direct()) is not None

        modal.open(delete_trigger)
        modal.dismiss_backdrop()
        expect(row).to_be_visible()
        assert Entities.fetch_one(user_key, request=Fetch.direct()) is not None

        modal.open(delete_trigger)
        modal.close()
        expect(row).to_be_visible()
        assert Entities.fetch_one(user_key, request=Fetch.direct()) is not None
    finally:
        saved_page = Entities.fetch_one(page_key, request=Fetch.direct())
        if saved_page:
            Entities.delete(saved_page)
        saved_user = Entities.fetch_one(user_key, request=Fetch.direct())
        if saved_user:
            Entities.delete(saved_user)
