from dataclasses import replace
import re
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from bs4 import BeautifulSoup
from playwright.sync_api import expect

from lagniappe import CONFIG
from lagniappe.core.definitions import Fetch, FetchReason
from lagniappe.core.entities import Entities
from testing.definitions import Categories, Forms, Pages, Submissions, Uploads
from testing.definitions.page_definitions import PageDefinition
from testing.elements import (
    Buttons,
    Dropdown,
    EditorAddImage,
    FormSelect,
    Modal,
    Select,
    SpinnerButtons,
    Table,
    Tabs,
)
from testing.resources import Page
from testing.utility.live_ai import (
    LIVE_AI_RESPONSE_TIMEOUT_MS,
    ProviderQuotaBlocked,
    ProviderTimeoutBlocked,
    is_provider_timeout_message,
    is_quota_message,
    run_live_ai,
)
from testing.utility.network import expect_successful_response
from testing.utility.test_file import TestFile as UploadTestFile

pytestmark = pytest.mark.e2e


def test_page_url_tab_overrides_saved_tab(get_admin, get_user):
    user = get_admin()
    page = Pages.test_page_loads.get(user)
    user.go(page)

    _ = Tabs(user).document
    expect(user.page).to_have_url(re.compile(r"[?&]tab=document\b"))

    user.go(page, query_params={"tab": "tasks"})

    expect(user.locate(Tabs.TASKS_TAB)).to_be_visible()
    expect(user.locate(Tabs.DOCUMENT_TAB)).to_be_hidden()
    expect(user.locate(Tabs.TASKS_TOGGLE_DESKTOP)).to_have_attribute(
        "data-selected", "true"
    )

    user.go(page)

    expect(user.locate(Tabs.TASKS_TAB)).to_be_visible()
    expect(user.locate(Tabs.DOCUMENT_TAB)).to_be_hidden()
    expect(user.locate(Tabs.TASKS_TOGGLE_DESKTOP)).to_have_attribute(
        "data-selected", "true"
    )


def test_page_with_default_category_form(get_admin, get_user):
    user = get_admin()
    page = Pages.test_page_with_default_category_form.get(user)
    user.go(page)

    submission = Submissions.default_category_form.get()

    # A label click should open the field, just like its Edit button.
    name_field = page.info_form.locator("[id^='name'].form-element")
    name_field.locator("[data-role='label'] > span").click()
    expect(name_field.locator("input")).to_be_visible()

    page.set_submission(submission)
    assert page.submit_and_verify_submission(submission)
    page = page.reload()
    assert page.verify_submission(submission)


def test_switch_page_form(get_admin, get_user):
    user = get_admin()
    page = Page(
        user=user,
        definition=replace(
            Pages.test_switch_page_form.value.definition,
            name=f"Switch Page Form {uuid4().hex[:8]}",
        ),
    ).create()
    try:
        user.go(page)

        info_form = page.info_form
        for field in page.form_definition.schema:
            expect(field.locate(info_form)).to_be_visible()

        new_form = Forms.test_basic_inputs_form.get(user)

        with user.page.expect_response("**/update?form=*") as form_response:
            FormSelect(info_form).select(new_form)
        assert form_response.value.ok

        for field in new_form.definition.schema:
            expect(field.locate(info_form)).to_be_visible()

        with expect_successful_response(
            user.page,
            method="PUT",
            path=f"/pages/{page.key}/update",
            entity_key=page.key,
        ):
            SpinnerButtons.UPDATE.click(info_form)

        assert SpinnerButtons.UPDATE_SUCCESS.successful(info_form)

        page = page.reload()
        reloaded_form = page.info_form
        assert FormSelect(reloaded_form).contains(new_form)
        for field in new_form.definition.schema:
            expect(field.locate(reloaded_form)).to_be_visible()
    finally:
        saved = Entities.fetch_one(page.key, request=Fetch.direct())
        if saved is not None:
            Entities.delete(saved)


def test_clear_page_info_form_selector_keeps_widget_stable(get_admin, get_user):
    user = get_admin()
    page = Pages.test_switch_page_form.get(user)
    user.go(page)

    info_form = page.info_form
    form_select = FormSelect(info_form)
    form_select.clear()
    expect(form_select.button.locator("[data-role='clear']")).to_have_count(0)
    expect(form_select.button.locator("input[role='combobox']")).to_have_value("")
    expect(info_form).to_be_visible()
    expect(info_form).to_have_attribute("rendered", "")
    expect(info_form).not_to_contain_class("pointer-events-none")


def _open_document_settings(user, page):
    _ = Tabs(user).document
    settings = user.locate(page.DOCUMENT_SETTINGS_FORM)
    if not settings.is_visible():
        user.locate(page.DOCUMENT_SETTINGS_TOGGLE).click()
    expect(settings).to_be_visible()
    return settings


def _document_save_response(text):
    def predicate(response):
        if not response.url.endswith("/l/sync"):
            return False
        post_data = response.request.post_data or ""
        return '"save":true' in post_data and text in post_data

    return predicate


def test_document_visibility_can_toggle_public_private(get_admin, get_user, browser_failures):
    user = get_admin()
    page = user.go(Pages.test_document_visibility_page)
    category = page.definition.category.get(user)

    editor = page.editor
    editor.clear_text()
    public_text = "Public document visibility marker"
    editor.type_text(public_text)
    editor.wait_for_render()
    with user.page.expect_response(_document_save_response(public_text)) as save_response:
        editor.text_entry.blur()
    assert save_response.value.ok

    settings = _open_document_settings(user, page)
    settings.locator("input[value='public']").check()
    directory_category = settings.locator("select[name='directory-category']")
    directory_category_select = Select(
        settings.locator("[data-role='directory-category']")
    )
    expect(directory_category).to_be_hidden()
    expect(directory_category.locator("option")).to_contain_text(
        ["Public Pages", category.definition.name]
    )
    expect(directory_category_select.input).to_have_attribute(
        "placeholder", "Public Pages"
    )
    directory_category_select.select_by_key(category.key)
    with user.page.expect_response("**/visibility"):
        SpinnerButtons.UPDATE.click(settings)

    expect(settings).to_contain_text("This page is public")
    expect(settings.locator("input[value='public']")).to_be_checked()
    expect(settings.locator("select[name='directory-category']")).to_have_value(
        category.key
    )
    public_link = settings.locator("a[href*='/public/']")
    expect(public_link).to_be_visible()
    public_url = public_link.evaluate("(element) => element.href")
    if CONFIG.ANALYTICS:
        analytics_link = settings.locator("a[data-role='view-in-analytics']")
        expect(analytics_link).to_be_visible()
        expect(analytics_link).to_have_attribute("href", re.compile(r"/analytics/"))

    public_response = user.page.goto(public_url)
    assert public_response.status == 200
    expect(user.locate("#content")).to_contain_text(public_text)

    user.go(page)
    info_tab = Tabs(user).info
    expect(info_tab.locator("[data-role='access-public-badge']")).to_be_visible()
    settings = _open_document_settings(user, page)
    expect(settings).to_contain_text("This page is public")
    expect(settings.locator("input[value='public']")).to_be_checked()
    assert (
        settings.locator("a[href*='/public/']").evaluate("(element) => element.href")
        == public_url
    )

    directory_category_select = Select(
        settings.locator("[data-role='directory-category']")
    )
    expect(directory_category_select.input).to_have_attribute(
        "placeholder", category.definition.name
    )
    directory_category_select.select_by_name("Public Pages")
    with user.page.expect_response("**/visibility"):
        SpinnerButtons.UPDATE.click(settings)
    assert SpinnerButtons.UPDATE_SUCCESS.successful(settings)
    expect(
        Select(settings.locator("[data-role='directory-category']")).input
    ).to_have_attribute("placeholder", "Public Pages")

    settings.locator("input[value='private']").check()
    with user.page.expect_response("**/visibility"):
        SpinnerButtons.UPDATE.click(settings)

    expect(settings).to_contain_text("This page is private")
    expect(settings.locator("input[value='private']")).to_be_checked()
    expect(settings.locator("a")).to_have_count(0)


# @template public/nav.html::public_nav
def test_public_document_images_are_anonymous_and_revocable(
    get_admin, get_user,
    browser,
    browser_failures,
    setup_test_server,
):
    user = get_admin()
    page = user.go(Pages.test_public_document_image_page)
    editor = page.editor
    editor.clear_text()
    marker = "Public image route marker"
    editor.type_text(marker)

    image_form = EditorAddImage(editor).form
    Uploads.editor_test_image.set(image_form)
    with user.page.expect_response("**/document/image"):
        SpinnerButtons.UPLOAD.click(image_form)
    image = editor.get_element("img")
    expect(image).to_be_visible()
    image_src = image.get_attribute("src")
    assert image_src
    editor.text_entry.focus()
    editor.wait_for_render()
    with user.page.expect_response(_document_save_response(image_src)) as save_response:
        editor.text_entry.blur()
    assert save_response.value.ok

    user.go(page)
    settings = _open_document_settings(user, page)
    settings.locator("input[value='public']").check()
    preview = settings.locator(
        "input[name='preview-image-asset']:not([value=''])"
    )
    expect(preview).to_have_count(1)
    preview.check()
    settings.locator("input[name='public-title']").fill("Public image preview")
    with user.page.expect_response("**/visibility"):
        SpinnerButtons.UPDATE.click(settings)
    public_url = settings.locator("a[href*='/public/']").evaluate("element => element.href")

    anonymous_context = browser.new_context()
    if setup_test_server.browser_cookies:
        anonymous_context.add_cookies(list(setup_test_server.browser_cookies))
    try:
        anonymous = anonymous_context.new_page()
        anonymous.add_init_script(
            """
            Object.defineProperty(navigator, "share", {
              configurable: true,
              value: undefined,
            });
            Object.defineProperty(navigator, "clipboard", {
              configurable: true,
              value: { writeText: async () => {} },
            });
            """
        )
        response = anonymous.goto(public_url)
        assert response.status == 200
        expect(anonymous.locator("meta[property='og:title']")).to_have_attribute(
            "content", "Public image preview"
        )
        share_button = anonymous.locator("[data-role='share-button']")
        expect(share_button).to_contain_class("action-button")
        expect(share_button.locator("[data-icon='share']")).to_be_visible()
        share_button.click()
        expect(share_button.locator("[data-role='share-label']")).to_have_text(
            "Copied"
        )
        expect(anonymous.locator("[data-role='share-status']")).to_have_text(
            "Link copied"
        )
        public_image = anonymous.locator("#content img")
        expect(public_image).to_be_visible()
        public_image_url = public_image.get_attribute("src")
        assert "/pages/public/" in public_image_url
        assert "/images/image_" in public_image_url
        public_image_path = urlsplit(public_image_url).path
        origin = anonymous.evaluate("location.origin")
        image_response = anonymous_context.request.get(
            f"{origin}{public_image_path}"
        )
        assert image_response.status == 200
    finally:
        anonymous_context.close()

    user.go(page)
    settings = _open_document_settings(user, page)
    settings.locator("input[value='private']").check()
    with user.page.expect_response("**/visibility"):
        SpinnerButtons.UPDATE.click(settings)

    revoked = user.page.context.request.get(f"{origin}{public_image_path}")
    assert revoked.status == 404
    with browser_failures.expect_http_error(
        user,
        status=404,
        path=public_url,
    ):
        private_response = user.page.goto(public_url)
    assert private_response.status == 404


def test_public_document_enhances_code_and_prompt_blocks(
    get_admin,
    browser,
    setup_test_server,
):
    user = get_admin()
    page = Page(
        user=user,
        definition=PageDefinition(
            name=f"Public Code Blocks {uuid4().hex[:8]}",
            category=Categories.test_create_page,
        ),
    ).create()

    try:
        user.go(page, query_params={"tab": "document"})
        editor = page.editor
        insert_dropdown = Dropdown(editor.toolbar.get_by_label("Insert", exact=True))

        editor.focus()
        insert_dropdown.select_by_name("Code Block")
        python_block = editor.get_element('[data-type="codeBlock"]').nth(0)
        python_block.locator("select.editor-code-language").select_option("python")
        python_block.locator("pre code").click()
        editor.type_text("def hello():\n    return 1")

        editor.text_entry.press("Control+Enter")
        insert_dropdown.select_by_name("Code Block")
        prompt_block = editor.get_element('[data-type="codeBlock"]').nth(1)
        prompt_block.locator("select.editor-code-language").select_option("prompt")
        prompt_block.locator("pre code").click()
        editor.type_text("Ask `Books` for ideas")

        editor.wait_for_render()
        with user.page.expect_response(
            _document_save_response("language-prompt")
        ) as save_response:
            editor.text_entry.blur()
        assert save_response.value.ok

        user.go(page)
        settings = _open_document_settings(user, page)
        settings.locator("input[value='public']").check()
        with user.page.expect_response("**/visibility"):
            SpinnerButtons.UPDATE.click(settings)
        public_url = settings.locator("a[href*='/public/']").evaluate("element => element.href")

        anonymous_context = browser.new_context()
        if setup_test_server.browser_cookies:
            anonymous_context.add_cookies(list(setup_test_server.browser_cookies))
        try:
            anonymous = anonymous_context.new_page()
            anonymous.add_init_script(
                """
                Object.defineProperty(navigator, "clipboard", {
                  configurable: true,
                  value: { writeText: async () => {} },
                });
                """
            )
            response = anonymous.goto(public_url)
            assert response.status == 200

            public_python = anonymous.locator(
                '#content .editor-code-block[data-language="python"]'
            )
            expect(public_python).to_be_visible()
            expect(
                public_python.locator(".editor-code-language-label")
            ).to_have_text("Python")
            expect(public_python.locator(".hljs-keyword").first).to_be_visible()
            public_python_copy = public_python.locator("button.editor-code-copy")
            public_python_copy.click()
            expect(public_python_copy).to_have_attribute("data-copied", "true")

            public_prompt = anonymous.locator(
                '#content .editor-code-block[data-language="prompt"]'
            )
            expect(public_prompt).to_be_visible()
            expect(
                public_prompt.locator(".editor-code-language-label")
            ).to_have_text("Prompt")
            expect(public_prompt.locator(".prompt-inline-code")).to_have_text("Books")
            public_prompt_copy = public_prompt.locator("button.editor-code-copy")
            public_prompt_copy.click()
            expect(public_prompt_copy).to_have_attribute("data-copied", "true")
        finally:
            anonymous_context.close()
    finally:
        saved = Entities.fetch_one(page.key, request=Fetch.direct())
        if saved is not None:
            Entities.delete(saved)


# @template pages/files.html::file_list_item
def test_add_file_to_page(get_admin, get_user):
    user = get_admin()
    page = user.go(Pages.test_file_upload_page)

    files_tab = page.files_tab
    upload_form = files_tab.locator(page.UPLOAD_FILE_FORM)
    if not upload_form.is_visible():
        user.locate(page.UPLOAD_FILE_TOGGLE).click()
    expect(upload_form).to_be_visible()

    image_file = UploadTestFile("editor_test_image.jpeg")
    image_file.input(upload_form.locator("input[type='file']"))

    with user.page.expect_response("**/upload"):
        SpinnerButtons.UPLOAD.click(upload_form)

    file_list = files_tab.locator("[data-widget='BaseList']")
    file_item = file_list.locator("li").filter(has_text="editor_test_image")
    expect(file_item).to_be_visible()
    thumbnail = file_item.locator("[data-role='thumbnail']")
    expect(thumbnail).to_be_visible()
    expect(thumbnail).to_have_attribute(
        "src", re.compile(r"/assets/.+/file\.jpeg$")
    )
    expect(file_item).to_have_attribute("data-key", re.compile(r"\S+"))

    file_item.locator(Buttons.LP_DELETE).click()
    Modal(user.page).delete()
    expect(file_item).not_to_be_visible()

    user.page.reload()
    files_tab = page.files_tab
    file_list = files_tab.locator("[data-widget='BaseList']")
    expect(file_list.locator("li").filter(has_text="editor_test_image")).to_have_count(0)


# @template pages/files.html::files_form
# @template pages/files.html::file_list_item
@pytest.mark.ai
@pytest.mark.e2e_group("live_ai")
def test_add_multiple_files_to_page_without_existing_file_select(get_admin, get_user, request):
    user = get_admin()
    page = user.go(Pages.test_file_upload_page)
    report = request.node.ai_results

    files_tab = page.files_tab
    upload_form = files_tab.locator(page.UPLOAD_FILE_FORM)
    if not upload_form.is_visible():
        user.locate(page.UPLOAD_FILE_TOGGLE).click()
    expect(upload_form).to_be_visible()

    upload_form.locator("input[type='file']").set_input_files(
        [
            UploadTestFile("sample_notes.txt").path,
            UploadTestFile("sample_document.pdf").path,
        ]
    )

    expect(upload_form.locator("[data-role='select-file']")).to_have_count(0)
    expect(upload_form.locator("[data-role='display-name']")).not_to_be_visible()
    expect(upload_form.locator("[data-role='dropzone']")).to_contain_text(
        "2 files selected"
    )
    upload_form.locator("input[name='summarize']").check()
    search_summary = upload_form.locator("input[name='search-summary']")
    expect(search_summary).to_be_visible()
    search_summary.check()

    report.record(
        "upload_batch",
        {
            "files": ["sample_notes.txt", "sample_document.pdf"],
            "summarize": True,
            "search_summary": True,
        },
    )
    with user.page.expect_response(
        "**/upload",
        timeout=LIVE_AI_RESPONSE_TIMEOUT_MS * 2,
    ) as response_info:
        SpinnerButtons.UPLOAD.click(upload_form)

    response = response_info.value
    response_body = response.text()
    report.record("upload_response_status", response.status)
    assert response.ok, response_body

    created_items = BeautifulSoup(response_body, "html.parser").select(
        "li[data-key][data-name]"
    )
    created_keys = {
        item["data-name"]: item["data-key"]
        for item in created_items
    }
    assert set(created_keys) == {"sample_notes", "sample_document"}

    files = [
        Entities.fetch_one(
            key,
            request=Fetch.nested(
                because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
            ),
        )
        for key in created_keys.values()
    ]
    retried = False

    def check_summaries(number):
        nonlocal retried
        if number > 1:
            from lagniappe.core.tools.ai.reporting.completion import files as report_files
            from lagniappe.core.tools.ai.core import ai_model
            ai_model.initialize()
            # Retry summary generation for the already uploaded identities.
            # Reposting the upload would duplicate files after a partial success.
            report_files.summarize_report_input_files(SimpleNamespace(input_files=files), search=True, raise_quota=False)
            Entities.save(*files)
            retried = True
        quota_errors = []
        timeout_errors = []
        for file in files:
            summary = file.properties.summarize
            if summary.error and is_quota_message(summary.error):
                quota_errors.append(summary.error)
            elif summary.error and is_provider_timeout_message(summary.error):
                timeout_errors.append(summary.error)
            else:
                assert file.summary and summary.complete and not summary.error, dict(file.db)
        if timeout_errors:
            raise ProviderTimeoutBlocked(timeout_errors[0])
        if quota_errors:
            raise ProviderQuotaBlocked(quota_errors[0])
        return False

    def fallback():
        for file in files:
            saved = Entities.fetch_one(file.key, request=Fetch.direct())
            assert saved.name in created_keys and saved.page.key == page.entity.key
            assert saved.file.get() == Path(UploadTestFile(saved.filename).path).read_bytes()
            if not saved.properties.summarize.complete:
                assert (
                    is_quota_message(saved.properties.summarize.error)
                    or is_provider_timeout_message(saved.properties.summarize.error)
                )
        report.record("alternate_verification", "Original uploaded bytes and identities are intact; provider-blocked summaries remain incomplete and are not fabricated.")
        return True

    quota_fallback = run_live_ai(check_summaries, results=report, fallback=fallback)
    if retried:
        page = user.go(page)
        files_tab = page.files_tab
    file_list = files_tab.locator("[data-widget='BaseList']")
    summaries = []
    for expected_name, file_key in created_keys.items():
        item = file_list.locator(f"li[data-key='{file_key}']")
        expect(item).to_be_visible()
        file_entity = Entities.fetch_one(file_key, request=Fetch.direct())
        assert file_entity.name == expected_name
        processing = file_entity.properties.summarize
        provider_blocked_summary = bool(
            processing.error
            and (
                is_quota_message(processing.error)
                or is_provider_timeout_message(processing.error)
            )
        )
        if not (quota_fallback and provider_blocked_summary):
            expect(item.locator("p")).not_to_be_empty()
            assert file_entity.summary
            assert processing.enabled is True and processing.complete is True
            assert processing.search is True and processing.error is None
        summaries.append({"file": file_entity.filename, "summary": file_entity.summary,
                          "search": processing.search, "error": processing.error})

    report.record("persisted_file_summaries", summaries)


def test_add_category_to_page(get_admin, get_user):
    user = get_admin()
    page = user.go(Pages.test_add_category_page)
    category = Categories.test_empty_category.get(user)

    info_form = page.info_form
    Select(info_form.locator("[data-role='categories']")).select_by_name(
        category.definition.name
    )

    with expect_successful_response(
        user.page, method="PUT", path=f"/pages/{page.key}/update", entity_key=page.key,
    ):
        SpinnerButtons.UPDATE.click(info_form)

    user.go(category)
    row = Table(user).get_row(page.definition.name)
    expect(row).to_be_visible()

    user.go(page)
    expect(user.locate(page.PAGE_TITLE)).to_contain_text(page.definition.name)


# @template pages/page.html::view_header
# @template menus.html::title
# @template menus.html::delete
def test_delete_page_from_title_menu(get_admin, get_user):
    user = get_admin()
    page = user.go(Pages.test_delete_page)
    page.wait_for_interaction_readiness()

    trigger = user.page.get_by_role("button", name="Page actions")
    trigger.hover()
    trigger.click()
    expect(trigger).to_have_attribute("aria-controls", re.compile(r".+"))
    expect(trigger).to_have_attribute("id", re.compile(r".+"))
    expect(trigger).not_to_have_attribute("aria-busy", "true")
    menu_id = trigger.get_attribute("aria-controls")
    trigger_id = trigger.get_attribute("id")
    menu = user.page.get_by_role("menu", name="Page actions")
    expect(menu).to_be_visible()
    expect(menu).to_have_attribute("id", menu_id)
    expect(menu).to_have_attribute("aria-labelledby", trigger_id)
    title_box = user.locate(page.PAGE_TITLE).bounding_box()
    menu_box = menu.bounding_box()
    assert title_box and menu_box
    assert menu_box["width"] >= title_box["width"]
    assert abs(menu_box["x"] - title_box["x"]) <= 16
    assert title_box["y"] + title_box["height"] - 2 <= menu_box["y"] <= title_box["y"] + title_box["height"] + 16
    delete_item = menu.get_by_role("menuitem", name="Delete")
    delete_item.click()

    Modal(user.page).delete()
    expect(user.page).to_have_url(re.compile(r"/$"))
    assert Entities.fetch_one(page.key, request=Fetch.root()) is None


def test_remove_category_from_page(get_admin, get_user):
    user = get_admin()
    page = user.go(Pages.test_category_edit_page)
    original = Categories.test_create_page.get(user)
    added = [
        Categories.test_empty_category.get(user),
        Categories.test_category_info_update.get(user),
    ]

    info_form = page.info_form
    category_select = Select(info_form.locator("[data-role='categories']"))
    for category in added:
        if category.definition.name not in category_select.placeholder:
            category_select.select_by_name(category.definition.name)
    if original.definition.name in category_select.placeholder:
        category_select.select_by_name(original.definition.name)

    with expect_successful_response(
        user.page,
        method="PUT",
        path=f"/pages/{page.key}/update",
        entity_key=page.key,
    ):
        SpinnerButtons.UPDATE.click(info_form)

    user.go(original)
    expect(Table(user).get_row(page.definition.name)).not_to_be_attached()
    user.go(page)
    expect(user.locate("[data-nav='view']")).to_contain_text(
        re.compile("|".join(re.escape(category.definition.name) for category in added))
    )


# @template pages/page.html::view_header
# @template menus.html::title
# @template menus.html::page_action
def test_page_title_menu_rename_description_and_escape_focus_return(get_admin):
    user = get_admin()
    token = uuid4().hex[:8]
    original_name = f"Title Menu Page {token}"
    renamed_title = f"Renamed Menu Page {token}"
    first_description = f"Initial description for page {token}"
    updated_description = f"Updated description for page {token}"

    page = Page(
        user=user,
        definition=replace(
            Pages.test_page_loads.value.definition,
            name=original_name,
            description="",
        ),
    ).create()
    try:
        user.go(page)
        page.wait_for_interaction_readiness()

        trigger = user.page.get_by_role("button", name="Page actions")
        menu = user.page.get_by_role("menu", name="Page actions")
        patch_path = f"/pages/{page.key}/patch"

        # Open Page actions menu, move focus into it, Escape closes and restores trigger focus.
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
        user.locate("#tabs [data-nav='tabs'] [data-role='title']").click()
        expect(menu).to_be_hidden()
        expect(trigger).to_have_attribute("aria-expanded", "false")

        # Inline rename: Escape cancels without changing title, Enter commits and persists.
        trigger.click()
        expect(menu).to_be_visible()
        menu.get_by_role("menuitem", name="Rename", exact=True).click()
        rename_input = user.locate("[data-role='rename-form'] input[name='name']")
        expect(rename_input).to_be_visible()
        expect(rename_input).to_be_focused()
        rename_input.fill(f"Cancelled Rename {token}")
        rename_input.press("Escape")
        expect(rename_input).to_have_count(0)
        expect(user.locate(page.PAGE_TITLE)).to_have_text(original_name)

        trigger.click()
        expect(menu).to_be_visible()
        menu.get_by_role("menuitem", name="Rename", exact=True).click()
        rename_input = user.locate("[data-role='rename-form'] input[name='name']")
        expect(rename_input).to_be_visible()
        rename_input.fill(renamed_title)
        with expect_successful_response(user.page, method="PATCH", path=patch_path):
            rename_input.press("Enter")
        expect(rename_input).to_have_count(0)
        expect(user.locate(page.PAGE_TITLE)).to_have_text(renamed_title)

        page = page.reload()
        page.wait_for_interaction_readiness()
        expect(user.locate(page.PAGE_TITLE)).to_have_text(renamed_title)

        # Description lives in Page Info rather than under the page header.
        expect(user.locate("[data-role='description']")).to_have_count(0)
        trigger = user.page.get_by_role("button", name="Page actions")
        menu = user.page.get_by_role("menu", name="Page actions")
        trigger.click()
        expect(menu).to_be_visible()
        expect(menu.locator("[data-page-action='description']")).to_have_count(0)
        user.page.keyboard.press("Escape")
        expect(menu).to_be_hidden()

        update_path = f"/pages/{page.key}/update"
        info_form = page.info_form
        desc_field = info_form.locator("#description")
        desc_input = desc_field.locator("textarea[name='description']")
        expect(desc_input).to_be_visible()
        desc_input.fill(first_description)
        with expect_successful_response(user.page, method="PUT", path=update_path):
            SpinnerButtons.UPDATE.click(info_form)
        assert SpinnerButtons.UPDATE_SUCCESS.successful(info_form)

        page = page.reload()
        page.wait_for_interaction_readiness()
        info_form = page.info_form
        desc_field = info_form.locator("#description")
        expect(desc_field.locator("[data-role='read']")).to_have_text(first_description)

        desc_field.locator("[data-role='label']").click()
        desc_input = desc_field.locator("textarea[name='description']")
        expect(desc_input).to_be_visible()
        desc_input.fill(updated_description)
        with expect_successful_response(user.page, method="PUT", path=update_path):
            SpinnerButtons.UPDATE.click(info_form)
        assert SpinnerButtons.UPDATE_SUCCESS.successful(info_form)

        page = page.reload()
        page.wait_for_interaction_readiness()
        info_form = page.info_form
        desc_field = info_form.locator("#description")
        expect(desc_field.locator("[data-role='read']")).to_have_text(
            updated_description
        )

        desc_field.locator("[data-role='label']").click()
        desc_field.locator("[data-role='clear']").click()
        with expect_successful_response(user.page, method="PUT", path=update_path):
            SpinnerButtons.UPDATE.click(info_form)
        assert SpinnerButtons.UPDATE_SUCCESS.successful(info_form)

        page = page.reload()
        page.wait_for_interaction_readiness()
        info_form = page.info_form
        expect(
            info_form.locator("#description textarea[name='description']")
        ).to_have_value("")
    finally:
        saved = Entities.fetch_one(page.key, request=Fetch.direct())
        if saved is not None:
            Entities.delete(saved)
