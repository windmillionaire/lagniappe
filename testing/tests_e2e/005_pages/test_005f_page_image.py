from contextlib import contextmanager
from dataclasses import replace
import re
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from lagniappe.core.definitions import Fetch
from lagniappe.core.entities import Entities
from testing.definitions import Pages, Uploads, Users
from testing.elements import UploadDropdown, Tabs
from testing.resources import Page
from testing.utility.network import (
    expect_successful_response,
    scoped_browser_route,
)

pytestmark = pytest.mark.e2e


def _photo_form(user):
    form = user.locate(Page.PHOTO_FORM)
    expect(form).to_be_visible()
    return form


def _photo_prompt(page):
    page.wait_for_interaction_readiness()
    prompt = page.info_form.locator(f":scope > {page.PHOTO_PROMPT}")
    expect(prompt).to_be_visible()
    return prompt


def _upload_image_from_prompt(user, page):
    prompt = _photo_prompt(page)

    prompt.locator(page.PHOTO_PROMPT_UPLOAD).click()
    form = _photo_form(user)
    expect(user.locate(page.PHOTO_NEW_IMAGE)).to_be_visible()

    with expect_successful_response(
        user.page, method="POST", path=f"/assets/{page.key}/add-page-image"
    ):
        with user.page.expect_file_chooser() as chooser:
            form.locator("[data-role='dropzone']").click()
        chooser.value.set_files(Uploads.editor_test_image.definition.file.path)

    expect(prompt).to_be_visible()
    expect(form.locator("img")).to_be_visible()
    return form


def _ensure_photo_form(user, page):
    form = user.locate(page.PHOTO_FORM)
    if form.locator("img").count() == 0:
        return _upload_image_from_prompt(user, page)
    expect(form).to_be_visible()
    return form


@contextmanager
def _mock_generated_image(page, key, html):
    path = f"/assets/{key}/generate-page-image"

    def fulfill_generated_image(route):
        assert route.request.method == "POST"
        route.fulfill(status=200, content_type="text/html", body=html)

    with scoped_browser_route(
        page.context,
        f"**{path}",
        fulfill_generated_image,
    ):
        yield path


def _expect_cache_busted_image(form):
    image = form.locator("[data-role='existing-image'] img")
    expect(image).to_be_visible()
    expect(image).to_have_attribute("src", re.compile(r"[?&]v=\d+"))


def _desktop_photo_toggle(user):
    return user.locate("#tabs nav[data-nav='tabs'] button[lp-show='photo:active']")


def test_add_image_to_page(get_admin, get_user):
    user = get_admin()
    page = user.go(Pages.test_add_image_page)

    _upload_image_from_prompt(user, page)

    expect(user.locate(page.PHOTO_EXISTING_IMAGE)).to_be_visible()
    expect(user.locate(page.PHOTO_EXISTING_IMAGE).locator("img")).to_be_visible()
    expect(user.locate("[lp-view]")).to_have_class(re.compile(".*max-w-7xl.*"))

    page = page.reload()
    expect(user.locate(page.PHOTO_EXISTING_IMAGE)).to_be_visible()
    expect(user.locate(page.PHOTO_EXISTING_IMAGE).locator("img")).to_be_visible()
    expect(user.locate("[lp-view]")).to_have_class(re.compile(".*max-w-7xl.*"))


def test_photo_prompt_upload_keeps_mobile_photo_tab_hidden_on_desktop(get_admin, get_user):
    user = get_admin()
    page = user.go(Pages.test_desktop_photo_prompt_page)
    prompt = _photo_prompt(page)
    desktop_photo_toggle = _desktop_photo_toggle(user)

    expect(desktop_photo_toggle).to_be_hidden()

    prompt.locator(page.PHOTO_PROMPT_UPLOAD).click()

    expect(user.locate(page.PHOTO_FORM)).to_be_visible()
    expect(user.locate(page.PHOTO_NEW_IMAGE)).to_be_visible()
    expect(desktop_photo_toggle).to_be_hidden()


# @template pages/page.html::main
# @template pages/photo.html::photo_menu
def test_mobile_photo_prompt_rejoins_section_switching(get_admin, get_user):
    user = get_admin()
    page = user.go(Pages.test_mobile_photo_prompt_page)
    user.mobile = True

    # Desktop Page Image controls stay hidden in Info on mobile; Image tab is always available.
    expect(page.info_form.locator(f":scope > {page.PHOTO_PROMPT}")).to_be_hidden()

    photo_tab = page.mobile_nav.select_section("photo")
    expect(photo_tab).to_be_visible()
    photo_form = _photo_form(user)
    photo_component = user.locate("#photo")
    expect(user.locate("#tabs > #photo")).to_have_count(1)
    expect(photo_component).to_have_attribute("data-persistent", "false")
    expect(photo_form.locator("[data-upload-action='paste']")).to_be_visible()
    expect(photo_form.locator("[data-upload-action='generate']")).to_be_visible()
    expect(photo_form.locator("button[data-role='cancel']")).to_be_hidden()
    expect(user.locate("[data-role='mobile-photo-menu']")).to_be_hidden()

    document = page.mobile_nav.select_section("document")

    expect(document).to_be_visible()
    expect(photo_component).to_have_attribute("data-visible", "false")
    expect(photo_form).to_be_hidden()


def test_replace_image_on_page(get_admin, get_user):
    user = get_admin()
    page = user.go(Pages.test_image_page)
    form = _ensure_photo_form(user, page)

    with user.page.expect_response("**/add-page-image") as response_info:
        with user.page.expect_file_chooser() as chooser:
            UploadDropdown.REPLACE.select(form)
        chooser.value.set_files(Uploads.editor_test_image.definition.file.path)
    assert response_info.value.ok

    _expect_cache_busted_image(form)

    page = page.reload()
    reloaded_image = user.locate(page.PHOTO_EXISTING_IMAGE).locator("img")
    expect(reloaded_image).to_be_visible()
    expect(reloaded_image).to_have_attribute("src", re.compile(r"/assets/"))


def test_generate_image_on_page(get_admin, get_user):
    user = get_admin()
    page = user.go(Pages.test_generated_image_page)
    prompt = _photo_prompt(page)

    generated_dropzone = """
      <div data-role="dropzone" class="rounded-lg relative">
        <div data-role="existing-image" data-visible="true">
          <img src="/images/logo-192x192.png" alt="Generated test image">
        </div>
        <div data-role="new-image" data-visible="false">
          <p data-role="feedback">drop image here<br>or click to upload</p>
        </div>
      </div>
    """

    prompt.locator(page.PHOTO_PROMPT_GENERATE).click()
    form = _photo_form(user)
    generate_form = form.locator("[data-role='generate-image']")
    expect(generate_form).to_be_visible()
    image_prompt = "Create a bright page image"
    generate_form.locator("textarea[name='prompt']").fill(image_prompt)

    with _mock_generated_image(
        user.page,
        page.key,
        generated_dropzone,
    ) as path:
        with expect_successful_response(
            user.page,
            method="POST",
            path=path,
        ):
            generate_form.locator("button[data-role='generate']").click()

        expect(form.locator("img[alt='Generated test image']")).to_be_visible()
        expect(prompt).to_be_visible()
        expect(user.locate("[lp-view]")).to_have_class(re.compile(".*max-w-7xl.*"))


def test_paste_image_on_page(get_admin, get_user):
    user = get_admin()
    page = user.go(Pages.test_image_page)
    form = _ensure_photo_form(user, page)

    test_file = Uploads.editor_test_image.definition.file
    user.page.evaluate(
        """(data) => {
            const blob = new Blob([new Uint8Array(data.content)], {
                type: data.type,
            });
            navigator.clipboard.read = async () => [{
                types: [data.type],
                getType: async (requestedType) => {
                    if (requestedType !== data.type) {
                        throw new DOMException("Type not found", "NotFoundError");
                    }
                    return blob;
                },
            }];
        }""",
        {
            "content": list(test_file.content),
            "type": test_file.mime_type,
        },
    )
    with user.page.expect_response("**/add-page-image") as response_info:
        UploadDropdown.PASTE.select(form)
    assert response_info.value.ok

    _expect_cache_busted_image(form)

    page = page.reload()
    reloaded_image = user.locate(page.PHOTO_EXISTING_IMAGE).locator("img")
    expect(reloaded_image).to_be_visible()
    expect(reloaded_image).to_have_attribute("src", re.compile(r"/assets/"))


def test_remove_image_from_page(get_admin, get_user):
    user = get_admin()
    page = user.go(Pages.test_image_page)
    form = _ensure_photo_form(user, page)

    with user.page.expect_response("**/remove-page-image") as response_info:
        UploadDropdown.REMOVE.select(form)
    assert response_info.value.ok

    expect(user.locate(page.PHOTO_EXISTING_IMAGE).locator("img")).not_to_be_attached()
    expect(form).to_be_hidden()
    expect(_photo_prompt(page)).to_be_visible()
    expect(user.locate("[lp-view]")).to_have_class(re.compile(".*max-w-5xl.*"))

    page = page.reload()
    expect(user.locate(page.PHOTO_EXISTING_IMAGE).locator("img")).not_to_be_attached()
    expect(user.locate(page.PHOTO_FORM)).to_be_hidden()
    expect(_photo_prompt(page)).to_be_visible()
    expect(user.locate("[lp-view]")).to_have_class(re.compile(".*max-w-5xl.*"))


# @template pages/photo.html::image_controls
# @template pages/page.html::main
# @template pages/info.html::info_form
def test_photo_controls_toggle_and_remember_desktop_visibility(get_admin, get_user):
    user = get_admin()
    page = user.go(Pages.test_photo_visibility_page)
    prompt = _photo_prompt(page)
    toggle = prompt.locator(page.PHOTO_PROMPT_UPLOAD)

    toggle.click()
    expect(user.locate(page.PHOTO_NEW_IMAGE)).to_be_visible()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    toggle.click()
    expect(user.locate(page.PHOTO_FORM)).to_be_hidden()
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(prompt).to_be_visible()

    _upload_image_from_prompt(user, page)
    photo_toggle = prompt.locator("[data-role='photo-toggle']")
    expect(photo_toggle.locator("[data-icon]")).to_have_attribute("data-icon", "visibility.visible")
    photo_toggle.click()
    expect(user.locate(page.PHOTO_FORM)).to_be_hidden()
    expect(photo_toggle.locator("[data-icon]")).to_have_attribute("data-icon", "visibility.hidden")
    expect(user.locate("[lp-view]")).to_have_class(re.compile(".*max-w-5xl.*"))

    for tab in ("document", "files", "tasks"):
        getattr(Tabs(user), tab)
        expect(prompt).to_be_hidden()
    page.reload()
    expect(user.locate(page.PHOTO_FORM)).to_be_hidden()
    expect(prompt).to_be_hidden()
    info = page.info_form
    expect(prompt).to_be_visible()
    original = info.element_handle()
    with user.page.expect_response("**/update"):
        info.get_by_role("button", name="Update Page", exact=True).click()
    user.page.wait_for_function("element => !element.isConnected", arg=original)
    expect(prompt).to_be_visible()
    expect(photo_toggle.locator("[data-icon]")).to_have_attribute("data-icon", "visibility.hidden")
    expect(user.locate(page.PHOTO_FORM)).to_be_hidden()

    photo_tab = page.mobile_nav.select_section("photo")
    expect(photo_tab).to_be_visible()
    expect(prompt).to_be_hidden()
    expect(user.locate("[data-role='mobile-photo-menu']")).to_be_visible()
    page.mobile_nav.select_section("info")
    expect(user.locate("[data-role='mobile-photo-menu']")).to_be_hidden()
    expect(user.locate(page.PHOTO_FORM)).to_be_hidden()
    user.mobile = False
    expect(prompt).to_be_visible()
    expect(prompt.get_by_role("heading", name="Page Image")).to_be_visible()
    expect(user.locate(page.PHOTO_FORM)).to_be_hidden()
    photo_toggle.click()
    expect(user.locate(page.PHOTO_EXISTING_IMAGE)).to_be_visible()
    expect(prompt.locator("[data-photo-menu='true']")).to_be_visible()


# @template pages/photo.html::image_controls
# @template pages/photo.html::card
def test_readonly_viewer_can_toggle_image_without_editing(get_admin, get_user):
    owner = get_admin()
    page = owner.go(Pages.acl_lab_visible)
    _ensure_photo_form(owner, page)
    viewer = get_user(Users.page_acl_one_visible)
    viewer.go(page)
    prompt = _photo_prompt(page)
    toggle = prompt.locator("[data-role='photo-toggle']")
    expect(viewer.locate(page.PHOTO_EXISTING_IMAGE)).to_be_visible()
    expect(prompt.locator("[data-photo-menu='true']")).not_to_be_attached()
    expect(prompt.locator(page.PHOTO_PROMPT_GENERATE)).not_to_be_attached()
    expect(viewer.locate(f"{page.PHOTO_FORM} input[type='file']")).not_to_be_attached()
    toggle.click()
    expect(viewer.locate(page.PHOTO_FORM)).to_be_hidden()
    toggle.click()
    expect(viewer.locate(page.PHOTO_EXISTING_IMAGE)).to_be_visible()
    expect(prompt.locator("[data-photo-menu='true']")).not_to_be_attached()


# @template pages/photo.html::image_controls
# @template pages/photo.html::image
def test_site_ai_disabled_upload_has_no_generation_controls(get_admin, monkeypatch):
    from lagniappe import CONFIG
    from lagniappe.web import app

    owner = get_admin()
    page = Pages.test_generated_image_page.get(owner)
    page.entity.properties.image.delete()
    page.entity.save()
    with monkeypatch.context() as patch:
        patch.setattr(CONFIG, "AI_ENABLED", False)
        with app.test_client() as client:
            for cookie in owner.page.context.cookies():
                client.set_cookie(cookie["name"], cookie["value"])
            response = client.get(f"/pages/{page.key}")
        assert response.status_code == 200
        html = response.get_data(as_text=True)

    def serve_ai_disabled_page(route):
        route.fulfill(status=200, content_type="text/html", body=html)

    with scoped_browser_route(owner.page.context, page.url, serve_ai_disabled_page):
        owner.go(page)
        prompt = _photo_prompt(page)
        expect(prompt.locator(page.PHOTO_PROMPT_GENERATE)).not_to_be_attached()
        prompt.locator(page.PHOTO_PROMPT_UPLOAD).click()
        form = _photo_form(owner)
        expect(form.locator("[data-role='generate-image']")).not_to_be_attached()
        expect(form.locator("[data-role='submit-group']")).not_to_be_attached()
        expect(form.get_by_role("button", name="Cancel")).not_to_be_attached()
        expect(owner.locate(page.PHOTO_NEW_IMAGE)).to_be_visible()
        prompt.locator(page.PHOTO_PROMPT_UPLOAD).click()
        expect(form).to_be_hidden()


def test_cancel_generation_restores_previous_image_visibility(get_admin, get_user):
    user = get_admin()
    page = Pages.test_image_page.get(user)
    page.entity.properties.image.delete()
    page.entity.save()
    user.go(page)
    prompt = _photo_prompt(page)
    generate = prompt.locator(page.PHOTO_PROMPT_GENERATE)
    generate.click()
    empty_form = _photo_form(user)
    empty_form.get_by_role("button", name="Cancel", exact=True).click()
    expect(empty_form).to_be_hidden()
    expect(prompt).to_be_visible()
    _upload_image_from_prompt(user, page)
    photo_toggle = prompt.locator("[data-role='photo-toggle']")
    for initially_visible in (True, False):
        if not initially_visible:
            photo_toggle.click()
            expect(user.locate(page.PHOTO_FORM)).to_be_hidden()
        UploadDropdown.GENERATE.select(user.locate(page.PHOTO_FORM))
        form = _photo_form(user)
        expect(form.locator("[data-role='generate-image']")).to_be_visible()
        description = form.locator("textarea[name='prompt']")
        description.fill("Keep this image description")
        UploadDropdown.GENERATE.select(form)
        expect(description).to_have_value("Keep this image description")
        form.get_by_role("button", name="Cancel", exact=True).click()
        if initially_visible:
            expect(user.locate(page.PHOTO_EXISTING_IMAGE)).to_be_visible()
        else:
            expect(form).to_be_hidden()
        expect(prompt).to_be_visible()


@pytest.mark.parametrize("dirty", [False, True])
def test_image_changes_preserve_page_info_dom_and_draft(get_admin, get_user, dirty):
    user = get_admin()
    page = Page(
        user=user,
        definition=replace(
            Pages.test_offline_sync_form_page.value.definition,
            name=f"Image reconciliation {uuid4().hex}",
        ),
    ).create()
    try:
        user.go(page).wait_for_interaction_readiness()
        info = page.info_form
        original = info.element_handle()
        if dirty:
            field = info.locator("[id^='sync-text-renderer-']")
            text_input = field.locator("input, textarea")
            if not text_input.is_visible():
                field.locator("[data-role='read']").click()
            text_input.fill("Unsaved custom field")

        for action in ("add", "replace", "remove"):
            before = user.locate("[lp-view]").get_attribute("data-fingerprint")
            if action == "add":
                _upload_image_from_prompt(user, page)
            elif action == "replace":
                with expect_successful_response(
                    user.page, method="POST", path=f"/assets/{page.key}/add-page-image"
                ):
                    with user.page.expect_file_chooser() as chooser:
                        UploadDropdown.REPLACE.select(_photo_form(user))
                    chooser.value.set_files(Uploads.editor_test_image.definition.file.path)
            else:
                with expect_successful_response(
                    user.page, method="DELETE", path=f"/assets/{page.key}/remove-page-image"
                ):
                    UploadDropdown.REMOVE.select(_photo_form(user))
            # Page image responses include entity revision headers, so
            # EditWatcher updates the view fingerprint immediately.
            expect(user.locate("[lp-view]")).not_to_have_attribute(
                "data-fingerprint", before
            )
            page.wait_for_interaction_readiness()
            assert original.evaluate("element => element.isConnected")
            expect(info.locator("[lp-edited-marker]")).to_be_hidden()
            if dirty:
                expect(info.locator("input[name='sync-text']")).to_have_value("Unsaved custom field")
    finally:
        # Browser uploads changed the persisted assets, not this resource's
        # original entity object. Cleanup must load the current asset references.
        saved = Entities.fetch_one(page.key, request=Fetch.root())
        if saved is not None:
            Entities.delete(saved)


def test_failed_image_replacement_preserves_existing_image(get_admin, get_user, browser_failures):
    user = get_admin()
    page = user.go(Pages.test_image_page)
    form = _ensure_photo_form(user, page)
    original_src = form.locator("[data-role='existing-image'] img").get_attribute("src")
    path = f"/assets/{page.key}/add-page-image"

    def reject_replacement(route):
        route.fulfill(
            status=422,
            content_type="application/json",
            body='{"error":"Image upload rejected"}',
        )

    with (
        scoped_browser_route(user.page.context, f"**{path}", reject_replacement),
        browser_failures.expect_http_error(user, status=422, path=path),
    ):
        with user.page.expect_response(f"**{path}"):
            with user.page.expect_file_chooser() as chooser:
                UploadDropdown.REPLACE.select(form)
            chooser.value.set_files(Uploads.editor_test_image.definition.file.path)
        expect(form.locator("[data-role='image-error']")).to_have_text("Image upload rejected")
        image = form.locator("[data-role='existing-image'] img")
        expect(image).to_be_visible()
        expect(image).to_have_attribute("src", original_src)
        expect(user.locate("[data-photo-menu='true']")).to_be_enabled()


# @template pages/page.html::mobile_nav
# @template pages/photo.html::photo_menu
def test_mobile_page_photo_menu_open_escape_outside_click_and_action(get_admin):
    user = get_admin()
    page = Page(
        user=user,
        definition=replace(
            Pages.test_add_image_page.value.definition,
            name=f"Mobile Photo Menu {uuid4().hex[:8]}",
        ),
    ).create()
    try:
        user.go(page)
        _upload_image_from_prompt(user, page)
        expect(user.locate(page.PHOTO_EXISTING_IMAGE).locator("img")).to_be_visible()

        user.mobile = True
        user.page.set_viewport_size({"width": 390, "height": 844})

        photo_tab = page.mobile_nav.select_section("photo")
        expect(photo_tab).to_be_visible()

        mobile_menu_wrap = user.locate("[data-role='mobile-photo-menu']")
        expect(mobile_menu_wrap).to_be_visible()
        trigger = user.locate("button[data-photo-menu='mobile']")
        expect(trigger).to_be_visible()
        expect(trigger).to_have_attribute("aria-expanded", "false")

        menu = user.page.get_by_role("menu", name="Image actions")

        # Open mobile photo menu, navigate with keyboard, Escape closes & returns focus.
        trigger.click()
        expect(menu).to_be_visible()
        expect(trigger).to_have_attribute("aria-expanded", "true")
        user.page.keyboard.press("ArrowDown")
        user.page.keyboard.press("Escape")
        expect(menu).to_be_hidden()
        expect(trigger).to_have_attribute("aria-expanded", "false")
        expect(trigger).to_be_focused()

        # Reopen and click outside the menu to dismiss.
        trigger.click()
        expect(menu).to_be_visible()
        user.locate(page.PAGE_TITLE).click()
        expect(menu).to_be_hidden()
        expect(trigger).to_have_attribute("aria-expanded", "false")

        # Reopen and trigger a real Remove action.
        trigger.click()
        expect(menu).to_be_visible()
        with expect_successful_response(
            user.page,
            method="DELETE",
            path=f"/assets/{page.key}/remove-page-image",
        ):
            menu.get_by_role("menuitem", name="Remove", exact=True).click()

        expect(menu).to_be_hidden()
        expect(user.locate(page.PHOTO_EXISTING_IMAGE).locator("img")).not_to_be_attached()
        expect(mobile_menu_wrap).to_be_hidden()
        expect(user.locate(page.PHOTO_NEW_IMAGE)).to_be_visible()

        page = page.reload()
        photo_tab = page.mobile_nav.select_section("photo")
        expect(photo_tab).to_be_visible()
        expect(user.locate(page.PHOTO_EXISTING_IMAGE).locator("img")).not_to_be_attached()
        expect(user.locate("[data-role='mobile-photo-menu']")).to_be_hidden()
    finally:
        user.mobile = False
        saved = Entities.fetch_one(page.key, request=Fetch.direct())
        if saved is not None:
            Entities.delete(saved)
