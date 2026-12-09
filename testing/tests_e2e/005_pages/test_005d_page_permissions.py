import pytest
from playwright.sync_api import expect

from testing.definitions import Pages, Users
from testing.elements import FormElements, Tabs
from testing.resources import Page

pytestmark = pytest.mark.e2e


def test_page_is_forbidden_without_model_or_page_permission(
    get_admin, get_user, browser_failures
):
    owner = get_admin()
    page = Pages.test_create_page.get(owner)

    blocked = get_user(Users.user_no_access)
    with browser_failures.expect_http_error(blocked, status=403, path=page.url):
        blocked.navigate(page.url)
        expect(blocked.page).to_have_title("Error 403")


# @template pages/info.html::info_form
def test_page_viewer_reads_page_without_page_editing_affordances(get_admin, get_user):
    owner = get_admin()
    page = Pages.acl_lab_visible.get(owner)

    viewer = get_user(Users.page_acl_one_visible)
    viewer.go(page)

    tabs = Tabs(viewer)
    expect(tabs.info).to_be_visible()
    expect(viewer.locate(Tabs.DOCUMENT_TOGGLE_DESKTOP)).not_to_be_attached()
    expect(viewer.locate(Tabs.DOCUMENT_TAB)).not_to_be_attached()
    expect(tabs.tasks).to_be_visible()

    expect(viewer.locate(Page.QUICK_ADD_FORM)).not_to_be_attached()
    expect(viewer.locate(Page.SITE_SETTINGS_TOGGLE)).not_to_be_attached()
    expect(viewer.locate(Page.PAGE_PERMISSIONS_TOGGLE)).not_to_be_attached()

    info_form = page.info_form
    expect(viewer.locate(Page.PAGE_TITLE)).to_contain_text(page.definition.name)
    expect(viewer.locate("[data-role='description']")).not_to_be_attached()
    expect(viewer.locate("[data-page-action='rename']")).not_to_be_attached()
    expect(viewer.locate("[data-page-action='description']")).not_to_be_attached()
    expect(info_form.locator("#description")).to_contain_text(
        page.definition.description
    )
    expect(info_form.locator(FormElements.NAME)).not_to_be_attached()
    expect(info_form.locator(FormElements.DESCRIPTION)).not_to_be_attached()
    expect(info_form.locator("[data-role='categories']")).not_to_be_attached()
    expect(info_form.locator("[data-role='autofill']")).not_to_be_attached()


# @template pages/page.html::main
def test_page_viewer_can_read_document_content(get_admin, get_user):
    owner = get_admin()
    page = Pages.acl_lab_document.get(owner)
    marker = "Readonly document content marker"
    if marker not in (page.entity.properties.document.html or ""):
        page.entity.properties.document.save(html=f"<p>{marker}</p>", ydoc=None)
        page.entity.save()

    viewer = get_user(Users.page_acl_one_visible)
    viewer.go(page)

    expect(viewer.locate(Tabs.DOCUMENT_TOGGLE_DESKTOP)).to_be_visible()
    document = Tabs(viewer).document
    expect(document).to_be_visible()
    expect(document).to_contain_text(marker)


# @template pages/files.html::file_list
def test_page_viewer_sees_empty_files_tab_without_upload_affordances(get_admin, get_user):
    owner = get_admin()
    page = Pages.acl_lab_visible.get(owner)

    viewer = get_user(Users.page_acl_one_visible)
    viewer.go(page)

    files = Tabs(viewer).files
    expect(files).to_be_visible()
    expect(viewer.locate(Page.FILE_LIST)).to_have_attribute("loaded", "")
    expect(viewer.locate(Page.EMPTY_FILE_LIST_ITEM)).to_contain_text(
        "No files attached yet"
    )

    expect(viewer.locate(Page.UPLOAD_FILE_TOGGLE)).not_to_be_attached()
    expect(files.locator(Page.UPLOAD_FILE_FORM)).not_to_be_attached()


def test_owner_can_open_page_permissions_panel(get_admin):
    owner = get_admin()
    owner.go(Pages.test_create_page)

    _ = Tabs(owner).info
    permissions_toggle = owner.locate(Page.PAGE_PERMISSIONS_TOGGLE)
    expect(permissions_toggle).to_be_visible()
    permissions_toggle.click()

    permissions = owner.locate(Page.PAGE_PERMISSIONS_FORM)
    expect(permissions).to_be_visible()
    expect(permissions.locator(Page.PAGE_PERMISSIONS_RESTRICT_ACCESS)).to_be_visible()
    expect(permissions.get_by_role("button", name="Save Restrictions")).to_be_visible()
