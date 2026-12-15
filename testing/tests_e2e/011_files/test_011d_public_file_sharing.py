"""End-to-end public File sharing, restriction guards, and HTML artifact sandbox."""

from io import BytesIO
from pathlib import Path
import re
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from playwright.sync_api import expect
from werkzeug.datastructures import FileStorage

from config import SETTINGS
from lagniappe import CONFIG
from lagniappe.core.definitions import Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.tools import cache
from lagniappe.core.tools.database import site as site_database
from lagniappe.core.tools.site import public_pages as public_page_service
from lagniappe.core.tools.files.artifacts import artifact_content
from lagniappe.core.tools.files.constants import ARTIFACT_MIMETYPE
from testing.definitions import SitePages, Uploads, Users
from testing.elements import Select, SpinnerButtons, Tabs
from testing.resources import File, Page
from testing.utility.network import browser_fetch, expect_successful_response

pytestmark = pytest.mark.e2e


def _create_isolated_page(user, name_prefix, *, category=None, admin_only=False):
    suffix = uuid4().hex
    created_category = None
    if category is None:
        created_category = Entities.CATEGORY.create(
            {"name": f"{name_prefix} Category {suffix}"}
        )
        created_category.save()
        category = created_category
    page_entity = Entities.PAGE.create(
        {
            "name": f"{name_prefix} Page {suffix}",
            "model": category,
        }
    )
    if admin_only:
        page_entity.properties.restricted_to.materialize(admin_only=True)
    page_entity.save()
    page = Page(
        user=user,
        definition=SimpleNamespace(name=page_entity.name),
    )
    page.entity = page_entity
    return created_category, page_entity, page


def _open_file_document_settings(user):
    _ = Tabs(user).preview
    settings = user.locate("#preview form[data-widget='DocumentSettings']")
    if not settings.is_visible():
        toggle = user.locate(
            "#tabs [data-nav='tabs'] button[lp-show='preview:DocumentSettings']"
        )
        expect(toggle).to_be_visible()
        toggle.click()
    expect(settings).to_be_visible()
    expect(settings).to_have_attribute("loaded", "")
    expect(settings).to_have_attribute("rendered", "")
    return settings


def _publish_file(user, file_resource, public_title, *, show_in_directory=True):
    user.go(file_resource)
    settings = _open_file_document_settings(user)
    settings.locator("input[name='visibility'][value='public']").check()
    settings.locator("input[name='public-title']").fill(public_title)
    settings.locator("input[name='show-in-directory']").set_checked(show_in_directory)
    with expect_successful_response(
        user.page,
        method="PUT",
        path=f"/files/{file_resource.key}/visibility",
    ):
        SpinnerButtons.UPDATE.click(settings)
    assert SpinnerButtons.UPDATE_SUCCESS.successful(settings)

    saved = Entities.fetch_one(file_resource.key, request=Fetch.direct())
    assert saved is not None
    assert saved.is_public is True
    assert saved.public_id
    assert saved.public_settings["show_in_directory"] is show_in_directory

    public_path = f"/files/public/{saved.public_id}"
    public_link = settings.locator("a[href*='/files/public/']")
    expect(public_link).to_be_visible()
    expect(public_link).to_have_attribute("href", public_path)
    return saved.public_id, public_path


def _revoke_file(user, file_resource):
    user.go(file_resource)
    settings = _open_file_document_settings(user)
    settings.locator("input[name='visibility'][value='private']").check()
    with expect_successful_response(
        user.page,
        method="PUT",
        path=f"/files/{file_resource.key}/visibility",
    ):
        SpinnerButtons.UPDATE.click(settings)
    assert SpinnerButtons.UPDATE_SUCCESS.successful(settings)
    expect(settings).to_contain_text("This file is private.")
    expect(settings.locator("a[href*='/files/public/']")).to_have_count(0)


def _delete_entities(*keys):
    for key in keys:
        if not key:
            continue
        saved = Entities.fetch_one(key, request=Fetch.direct())
        if saved:
            Entities.delete(saved)


# @template files/file.html::main
# @template files/preview.html::preview_tab
# @template files/preview.html::file_visibility_settings
# @template public/nav.html::public_nav
@pytest.mark.e2e_group("site_settings")
def test_public_file_sharing_publish_anonymous_preview_download_directory_and_revoke(
    get_admin,
    get_user,
    browser_failures,
):
    owner = get_admin()
    owner.go(SitePages.HOME)
    original_public_pages = public_page_service.runtime_settings(config=CONFIG)

    suffix = uuid4().hex[:8]
    category_entity, page_entity, page = _create_isolated_page(
        owner, "Public File Share"
    )
    pdf_file = None
    image_file = None
    try:
        if not (
            original_public_pages["PUBLIC_DIRECTORY_ENABLED"]
            and original_public_pages["PUBLIC_PAGE_INDEXING"]
        ):
            enabled = browser_fetch(
                owner,
                "/l/site-settings/public-pages",
                "POST",
                data={
                    "PUBLIC_DIRECTORY_ENABLED": "true",
                    "PUBLIC_PAGE_INDEXING": "true",
                },
            )
            assert enabled["status"] == 200

        pdf_file = File.upload_from_page(owner, page, Uploads.pdf_file)
        image_file = File.upload_from_page(owner, page, Uploads.editor_test_image)

        pdf_title = f"Shared Public PDF {suffix}"
        image_title = f"Shared Public Image {suffix}"
        pdf_public_id, pdf_public_path = _publish_file(
            owner, pdf_file, pdf_title, show_in_directory=True
        )
        # Verify published state persists across full page reload.
        pdf_file.reload()
        reloaded_pdf_settings = _open_file_document_settings(owner)
        expect(
            reloaded_pdf_settings.locator("input[name='visibility'][value='public']")
        ).to_be_checked()
        expect(
            reloaded_pdf_settings.locator("input[name='show-in-directory']")
        ).to_be_checked()
        expect(
            reloaded_pdf_settings.locator(f"a[href='{pdf_public_path}']")
        ).to_be_visible()

        image_public_id, image_public_path = _publish_file(
            owner, image_file, image_title, show_in_directory=True
        )
        image_file.reload()
        reloaded_image_settings = _open_file_document_settings(owner)
        expect(
            reloaded_image_settings.locator("input[name='visibility'][value='public']")
        ).to_be_checked()
        expect(
            reloaded_image_settings.locator("input[name='show-in-directory']")
        ).to_be_checked()
        expect(
            reloaded_image_settings.locator(f"a[href='{image_public_path}']")
        ).to_be_visible()

        anonymous = get_user(Users.ANONYMOUS)
        base_url = SETTINGS.test_config["BASE_URL"].rstrip("/")

        # Anonymous preview + download for published PDF.
        pdf_response = anonymous.navigate(f"{base_url}{pdf_public_path}")
        assert pdf_response.status == 200
        expect(anonymous.page).to_have_title(re.compile(re.escape(pdf_title)))
        expect(anonymous.locate("body")).not_to_contain_text(page_entity.name)
        canvas = anonymous.locate("#preview [data-widget='PDFPreview'] canvas").first
        expect(canvas).to_be_visible()
        expect(canvas).not_to_have_attribute("width", "0")
        expect(canvas).not_to_have_attribute("height", "0")
        expect(canvas.locator("xpath=..")).to_have_attribute("data-rendered", "true")

        pdf_download_link = anonymous.locate("a[data-role='public-download']")
        expect(pdf_download_link).to_be_visible()
        with (
            anonymous.page.expect_download() as pdf_dl_info,
            anonymous.page.expect_response(
                f"**/files/public/{pdf_public_id}/download"
            ) as pdf_dl_resp,
        ):
            pdf_download_link.click()
        assert pdf_dl_resp.value.status == 200
        assert (
            pdf_dl_resp.value.headers["content-disposition"]
            == 'attachment; filename="sample_document.pdf"'
        )
        assert pdf_dl_info.value.suggested_filename == "sample_document.pdf"
        assert (
            Path(pdf_dl_info.value.path()).read_bytes()
            == Uploads.pdf_file.definition.file.content
        )

        # Anonymous preview + download for published image.
        image_response = anonymous.navigate(f"{base_url}{image_public_path}")
        assert image_response.status == 200
        expect(anonymous.page).to_have_title(re.compile(re.escape(image_title)))
        expect(anonymous.locate("body")).not_to_contain_text(page_entity.name)
        public_img = anonymous.locate(f"#main img[src='{image_public_path}/content']")
        expect(public_img).to_be_visible()
        anonymous.page.wait_for_function(
            "(el) => Boolean(el && el.complete && el.naturalWidth > 0 && el.naturalHeight > 0)",
            arg=public_img.element_handle(),
        )

        image_download_link = anonymous.locate("a[data-role='public-download']")
        expect(image_download_link).to_be_visible()
        with (
            anonymous.page.expect_download() as img_dl_info,
            anonymous.page.expect_response(
                f"**/files/public/{image_public_id}/download"
            ) as img_dl_resp,
        ):
            image_download_link.click()
        assert img_dl_resp.value.status == 200
        assert (
            img_dl_resp.value.headers["content-disposition"]
            == 'attachment; filename="editor_test_image.jpeg"'
        )
        assert img_dl_info.value.suggested_filename == "editor_test_image.jpeg"
        assert (
            Path(img_dl_info.value.path()).read_bytes()
            == Uploads.editor_test_image.definition.file.content
        )

        # Both published files appear in /public/ under Public Files (expanded by default).
        directory_response = anonymous.navigate(f"{base_url}/public/")
        assert directory_response.status == 200
        public_files_group = anonymous.locate("details").filter(
            has=anonymous.page.locator("summary", has_text="Public Files")
        )
        expect(public_files_group).to_be_visible()
        expect(public_files_group).to_have_attribute("open", "")
        expect(
            public_files_group.locator(f"a[href='{pdf_public_path}']")
        ).to_be_visible()
        expect(
            public_files_group.locator(f"a[href='{image_public_path}']")
        ).to_be_visible()

        # Revoke PDF first: returns 404 anonymously and disappears from /public/
        # while the image remains listed.
        _revoke_file(owner, pdf_file)
        with browser_failures.expect_http_error(
            anonymous, status=404, path=pdf_public_path
        ):
            revoked_pdf_response = anonymous.navigate(f"{base_url}{pdf_public_path}")
        assert revoked_pdf_response.status == 404

        directory_after_pdf = anonymous.navigate(f"{base_url}/public/")
        assert directory_after_pdf.status == 200
        expect(anonymous.locate(f"a[href='{pdf_public_path}']")).to_have_count(0)
        public_files_group = anonymous.locate("details").filter(
            has=anonymous.page.locator("summary", has_text="Public Files")
        )
        expect(public_files_group).to_have_attribute("open", "")
        expect(
            public_files_group.locator(f"a[href='{image_public_path}']")
        ).to_be_visible()

        # Revoke image as well: returns 404 anonymously and disappears from /public/.
        _revoke_file(owner, image_file)
        with browser_failures.expect_http_error(
            anonymous, status=404, path=image_public_path
        ):
            revoked_image_response = anonymous.navigate(
                f"{base_url}{image_public_path}"
            )
        assert revoked_image_response.status == 404

        anonymous.navigate(f"{base_url}/public/")
        expect(anonymous.locate(f"a[href='{image_public_path}']")).to_have_count(0)
    finally:
        site_database.save_public_pages(original_public_pages)
        cache.invalidate_public_discovery()
        _delete_entities(
            pdf_file.key if pdf_file else None,
            image_file.key if image_file else None,
            page_entity.key,
            category_entity.key if category_entity else None,
        )


# @template files/preview.html::file_visibility_settings
# @template files/info.html::info_form
# @template pages/info.html::permissions_form
def test_public_file_and_page_restriction_mutual_exclusion_guards(
    get_admin,
    browser_failures,
):
    owner = get_admin()
    category_entity, restricted_page_entity, restricted_page = _create_isolated_page(
        owner, "Restricted Guard", admin_only=True
    )
    _, public_owner_page_entity, public_owner_page = _create_isolated_page(
        owner, "Public Owner Guard", category=category_entity
    )
    restricted_file = None
    public_file = None
    try:
        restricted_file = File.upload_from_page(
            owner, restricted_page, Uploads.editor_test_image
        )
        public_file = File.upload_from_page(
            owner, public_owner_page, Uploads.editor_test_image
        )
        _publish_file(owner, public_file, f"Mutual Exclusion File {uuid4().hex[:8]}")

        # Guard 1: Attempting to publish a file whose parent page is access-restricted -> 422.
        owner.go(restricted_file)
        settings = _open_file_document_settings(owner)
        settings.locator("input[name='visibility'][value='public']").check()
        visibility_path = f"/files/{restricted_file.key}/visibility"
        error_one = settings.locator("[data-role='error']")
        with browser_failures.expect_http_error(
            owner, status=422, path=visibility_path
        ):
            with owner.page.expect_response(
                lambda response: (
                    response.request.method == "PUT"
                    and urlsplit(response.url).path == visibility_path
                )
            ) as guard_one_response:
                SpinnerButtons.UPDATE.click(settings)
            assert guard_one_response.value.status == 422
            expect(error_one).to_be_visible()
            expect(error_one).to_contain_text(
                "Files on restricted pages or tasks cannot be made public."
            )
        saved_restricted_file = Entities.fetch_one(
            restricted_file.key, request=Fetch.direct()
        )
        assert saved_restricted_file.is_public is False

        # Guard 2: Attempting to add an access restriction to a page that owns a public file -> 422.
        owner.go(public_owner_page)
        _ = Tabs(owner).info
        toggle = owner.locate(Page.PAGE_PERMISSIONS_TOGGLE)
        expect(toggle).to_be_visible()
        toggle.click()
        permissions = owner.locate(Page.PAGE_PERMISSIONS_FORM)
        expect(permissions).to_be_visible()
        permissions.locator(Page.PAGE_RESTRICT_OWNER).check()
        view_access_path = f"/pages/{public_owner_page.key}/view-access"
        error_two = permissions.locator("[data-role='error']")
        with browser_failures.expect_http_error(
            owner, status=422, path=view_access_path
        ):
            with owner.page.expect_response(
                lambda response: (
                    response.request.method == "PUT"
                    and urlsplit(response.url).path == view_access_path
                )
            ) as guard_two_response:
                permissions.get_by_role(
                    "button", name="Save Restrictions", exact=True
                ).click()
            assert guard_two_response.value.status == 422
            expect(error_two).to_be_visible()
            expect(error_two).to_contain_text(
                "This page has public files. Make them private before adding access restrictions."
            )
        saved_public_owner = Entities.fetch_one(
            public_owner_page_entity.key, request=Fetch.direct()
        )
        assert not saved_public_owner.restricted_to

        # Guard 3: Attempting to move a public file onto an access-restricted page -> 422.
        owner.go(public_file)
        info_form = public_file.info_form
        owner_select = Select(info_form.locator(public_file.INFO_OWNER))
        panel = owner_select.open()
        expect(owner_select.input).to_be_focused()
        owner_select.input.fill(restricted_page_entity.name)
        target_option = panel.locator(
            f"[role='option'][data-id='{restricted_page_entity.urlsafe_key}']"
        )
        expect(target_option).to_be_visible()
        target_option.click()
        owner_select.input.press("Escape")

        update_path = f"/files/{public_file.key}/update"
        error_three = info_form.locator("[data-role='error']")
        with browser_failures.expect_http_error(owner, status=422, path=update_path):
            with owner.page.expect_response(
                lambda response: (
                    response.request.method == "PUT"
                    and urlsplit(response.url).path == update_path
                )
            ) as guard_three_response:
                SpinnerButtons.UPDATE.click(info_form)
            assert guard_three_response.value.status == 422
            expect(error_three).to_be_visible()
            expect(error_three).to_contain_text(
                "Make this file private before moving it to a restricted page or task."
            )
        saved_public_file = Entities.fetch_one(public_file.key, request=Fetch.direct())
        assert saved_public_file.page.key == public_owner_page_entity.key
        assert saved_public_file.is_public is True
    finally:
        _delete_entities(
            restricted_file.key if restricted_file else None,
            public_file.key if public_file else None,
            restricted_page_entity.key,
            public_owner_page_entity.key,
            category_entity.key if category_entity else None,
        )


# @template files/file.html::main
# @template files/preview.html::preview_tab
def test_html_artifact_preview_runs_in_isolated_sandbox_iframe(
    get_admin,
    browser_failures,
):
    owner = get_admin()
    suffix = uuid4().hex[:8]
    category_entity, page_entity, _ = _create_isolated_page(owner, "Artifact Sandbox")
    artifact_entity = None
    try:
        artifact_html = """<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="UTF-8">
    <title>Sandbox Probe</title>
  </head>
  <body>
    <h1>Interactive Sandbox Probe</h1>
    <p id="interactive-status">Waiting for interaction</p>
    <button type="button" id="probe-action">Run interactive check</button>
    <p id="probe-origin"></p>
    <p id="probe-top"></p>
    <p id="probe-cookie"></p>
    <p id="probe-fetch"></p>
    <script>
      let clicks = 0;
      const statusEl = document.getElementById("interactive-status");
      const originEl = document.getElementById("probe-origin");
      const topEl = document.getElementById("probe-top");
      const cookieEl = document.getElementById("probe-cookie");
      const fetchEl = document.getElementById("probe-fetch");
      document.getElementById("probe-action").addEventListener("click", async () => {
        clicks += 1;
        statusEl.textContent = "Clicked " + clicks + " time";
        originEl.textContent = String(window.origin);
        try {
          void window.top.document.title;
          topEl.textContent = "ALLOWED";
        } catch (err) {
          topEl.textContent = "BLOCKED:" + (err && err.name ? err.name : "Error");
        }
        try {
          const cookieValue = document.cookie;
          cookieEl.textContent = cookieValue === "" ? "EMPTY" : "LEAKED:" + cookieValue;
        } catch (err) {
          cookieEl.textContent = "BLOCKED:" + (err && err.name ? err.name : "Error");
        }
        try {
          const response = await fetch("/");
          fetchEl.textContent = "ALLOWED:" + response.status;
        } catch (err) {
          fetchEl.textContent = "BLOCKED:" + (err && err.name ? err.name : "Error");
        }
      });
    </script>
  </body>
</html>
"""
        name, content = artifact_content(f"Sandbox Probe {suffix}", artifact_html)
        upload = FileStorage(
            stream=BytesIO(content),
            filename=f"sandbox_probe_{suffix}.html",
            content_type=ARTIFACT_MIMETYPE,
        )
        artifact_entity = Entities.FILE.create(
            page=page_entity,
            upload=upload,
            data={"name": name},
        )
        Entities.save(artifact_entity, page_entity)

        artifact_file = File(
            user=owner,
            definition=SimpleNamespace(name=artifact_entity.name),
        )
        artifact_file.entity = artifact_entity

        owner.go(artifact_file)

        iframe = owner.locate("#preview iframe[data-widget='FilePreview']")
        expect(iframe).to_be_visible()
        # Emulated media preferences alone can mask a forced light scheme on an iframe.
        expect(iframe).to_have_css("color-scheme", "light dark")
        light_bgs = owner.page.evaluate(
            """() => ({
                iframe: getComputedStyle(document.querySelector("#preview iframe[data-widget='FilePreview']")).backgroundColor,
                surface: getComputedStyle(document.querySelector("#tabs")).backgroundColor,
            })"""
        )
        assert light_bgs["iframe"] == light_bgs["surface"]
        try:
            owner.page.emulate_media(color_scheme="dark")
            dark_bgs = owner.page.evaluate(
                """() => ({
                    iframe: getComputedStyle(document.querySelector("#preview iframe[data-widget='FilePreview']")).backgroundColor,
                    surface: getComputedStyle(document.querySelector("#tabs")).backgroundColor,
                })"""
            )
            assert dark_bgs["iframe"] == dark_bgs["surface"]
            assert dark_bgs["iframe"] != light_bgs["iframe"]
            assert dark_bgs["iframe"] != "rgb(255, 255, 255)"
        finally:
            owner.page.emulate_media(color_scheme="light")
        expect(iframe).to_have_attribute(
            "sandbox", "allow-scripts allow-forms allow-downloads"
        )
        expect(iframe).to_have_attribute("referrerpolicy", "no-referrer")
        expect(iframe).to_have_attribute(
            "src",
            re.compile(
                rf"^/files/{re.escape(artifact_file.key)}/artifact-preview\?v=[0-9a-f]{{12}}$"
            ),
        )

        frame = owner.page.frame_locator("#preview iframe[data-widget='FilePreview']")
        expect(frame.locator("h1")).to_have_text("Interactive Sandbox Probe")
        expect(frame.locator("#interactive-status")).to_have_text(
            "Waiting for interaction"
        )

        with (
            browser_failures.expect(
                owner,
                kind="console",
                count=None,
                console_type="error",
                text_contains="Content Security Policy",
            ),
            browser_failures.expect(
                owner,
                kind="requestfailed",
                count=None,
                path="/",
            ),
        ):
            frame.locator("#probe-action").click()
            expect(frame.locator("#interactive-status")).to_have_text("Clicked 1 time")
            expect(frame.locator("#probe-origin")).to_have_text("null")
            expect(frame.locator("#probe-top")).to_have_text("BLOCKED:SecurityError")
            expect(frame.locator("#probe-cookie")).to_have_text(
                re.compile(r"^(BLOCKED:SecurityError|EMPTY)$")
            )
            expect(frame.locator("#probe-fetch")).to_have_text(
                re.compile(r"^BLOCKED:")
            )
    finally:
        _delete_entities(
            artifact_entity.key if artifact_entity else None,
            page_entity.key,
            category_entity.key if category_entity else None,
        )
