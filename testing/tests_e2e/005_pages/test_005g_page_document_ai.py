from contextlib import contextmanager
import json
import re

import pytest
from playwright.sync_api import expect

from testing.definitions import Pages, Tasks, Uploads
from testing.elements import (
    EditorAddImage,
    EditorGenerateText,
    EditorGenerateTextMode,
)
from testing.resources import File
from testing.utility.network import (
    expect_successful_response,
    multipart_form_fields,
    scoped_browser_route,
)
from testing.utility.live_ai import submit_live_ai

pytestmark = pytest.mark.e2e


@contextmanager
def _mock_generate_text(
    browser_page, key, *, error=None, expected_selected_text=None, expected_mode=None
):
    path = f"/assets/{key}/document/generate"

    def fulfill_generate_text(route):
        assert route.request.method == "POST"
        fields = multipart_form_fields(route.request)
        if expected_selected_text is not None:
            assert ("selected_text", expected_selected_text) in fields
        if expected_mode is not None:
            assert ("mode", expected_mode) in fields

        if error:
            route.fulfill(status=422, content_type="text/plain", body=error)
            return

        body = {
            "deferred": True,
            "kind": "text",
            "operation": "mock-doc-ai-op",
            "revision": 0,
            "status": {
                "key": "mock-doc-ai-op",
                "type": "document-ai",
                "status": "queued",
                "phase": "queued",
                "phase_label": "Waiting to start",
                "revision": 0,
                "terminal": False,
                "elapsed_seconds": 0,
                "can_cancel": True,
                "operation_id": "mock-op-id",
                "source_widget": "document-ai:text",
            },
        }
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(body),
        )

    with scoped_browser_route(
        browser_page.context,
        f"**{path}",
        fulfill_generate_text,
    ):
        yield path


def test_generate_text_queues_deferred_job_closes_form_and_shows_badge(
    get_admin, get_user
):
    user = get_admin()
    page = user.go(Pages.test_document_generation_page)
    editor = page.editor

    editor.clear_text()
    editor.type_text("Original page text")

    with _mock_generate_text(
        user.page,
        page.key,
        expected_mode="append",
    ) as path:
        form = EditorGenerateText(editor)
        form.set_mode(EditorGenerateTextMode.APPEND_TO_DOCUMENT)
        form.fill_prompt("Append a summary paragraph")
        with expect_successful_response(user.page, method="POST", path=path):
            form.submit()

    expect(form.form).not_to_be_visible()
    badge = editor.toolbar.locator("[data-role='document-ai-status']")
    expect(badge).to_be_visible()
    expect(badge).to_contain_text("Generating text")
    expect(badge.locator("[data-role='document-ai-cancel']")).to_be_visible()


def test_generate_text_selection_chip_defaults_to_replace_and_posts_selected_text(
    get_admin, get_user
):
    user = get_admin()
    page = user.go(Pages.test_document_generation_selection_page)
    editor = page.editor

    selected_text = "Selected page document text"

    editor.clear_text()
    editor.type_text(selected_text)
    editor.select_text()

    form = EditorGenerateText(editor)
    expect(form.form.locator("input[name='selected_text']")).to_have_value(
        selected_text
    )
    expect(form.form.locator("[data-role='selection-context']")).to_be_visible()
    expect(form.form.locator('input[name="mode"][value="replace"]')).to_be_checked()
    selection_highlight = editor.text_entry.locator(
        "[data-role='selection-highlight']"
    )
    expect(selection_highlight).to_have_text(selected_text)
    form.fill_prompt("Rewrite the selected text")

    with (
        _mock_generate_text(
            user.page,
            page.key,
            expected_selected_text=selected_text,
            expected_mode="replace",
        ) as path,
        expect_successful_response(user.page, method="POST", path=path),
    ):
        form.submit()

    expect(form.form).not_to_be_visible()
    expect(selection_highlight).to_have_count(0)
    expect(editor.toolbar.locator("[data-role='document-ai-status']")).to_be_visible()


def test_document_toolbar_click_outside_and_mobile_saved_layout(get_admin, get_user):
    user = get_admin()
    page = user.go(Pages.test_document_generation_page)
    editor = page.editor

    # Clicking in the editor prose dismisses Generate Text.
    form = EditorGenerateText(editor)
    expect(form.form).to_be_visible()
    editor.text_entry.click()
    expect(form.form).not_to_be_visible()

    # Clicking outside the editor card entirely (page header) also dismisses it.
    form = EditorGenerateText(editor)
    expect(form.form).to_be_visible()
    user.locate("[data-nav='view']").click()
    expect(form.form).not_to_be_visible()

    # On mobile width, Toggle Focus remains available, the toolbar buttons fit in
    # <= 2 rows, and the floating Saved pill anchors cleanly below the toolbar
    # before fading out automatically.
    user.page.set_viewport_size({"width": 390, "height": 844})
    save_status = editor.toolbar.locator("[data-role='save-status']")
    expect(save_status).not_to_be_visible()

    editor.clear_text()
    editor.type_text("Mobile saved layout check")
    editor.blur()

    expect(save_status).to_be_visible()
    expect(save_status).to_have_attribute("data-save-state", "saved")
    expect(save_status.locator("[data-icon]")).to_have_count(0)
    expect(save_status).to_have_text("Saved")
    expect(
        editor.toolbar.locator("button[title='Toggle Focus']")
    ).to_be_visible()

    layout = editor.toolbar.evaluate(
        """(toolbar) => {
            const toolbarRect = toolbar.getBoundingClientRect();
            const statusEl = toolbar.querySelector('[data-role="save-status"]');
            const statusRect = statusEl.getBoundingClientRect();
            const items = Array.from(
                toolbar.querySelectorAll(':scope > div:first-child button')
            )
                .map((el) => {
                    const rect = el.getBoundingClientRect();
                    return {
                        label: el.getAttribute('title') || el.textContent?.trim() || '',
                        top: Math.round(rect.top),
                        left: Math.round(rect.left),
                        width: Math.round(rect.width),
                        height: Math.round(rect.height),
                    };
                })
                .filter((item) => item.width > 0 && item.height > 0)
                .sort((a, b) => a.top - b.top);
            const rows = [];
            for (const item of items) {
                const existing = rows.find((row) => Math.abs(row.top - item.top) <= 10);
                if (existing) existing.items.push(item);
                else rows.push({ top: item.top, items: [item] });
            }
            return {
                rowCount: rows.length,
                rows,
                toolbarBottom: Math.round(toolbarRect.bottom),
                statusTop: Math.round(statusRect.top),
                statusRight: Math.round(statusRect.right),
                toolbarRight: Math.round(toolbarRect.right),
            };
        }"""
    )
    assert layout["rowCount"] <= 2, f"Expected mobile toolbar buttons to fit in <= 2 rows: {layout}"
    assert layout["statusTop"] >= layout["toolbarBottom"], (
        f"Expected floating save pill below toolbar: {layout}"
    )
    assert layout["statusRight"] <= layout["toolbarRight"], (
        f"Expected floating save pill within toolbar right edge: {layout}"
    )
    expect(save_status).not_to_be_visible(timeout=5000)


def test_generate_image_queues_deferred_job_closes_form_and_cancels(
    get_admin, get_user
):
    user = get_admin()
    page = user.go(Pages.test_document_generation_page)
    editor = page.editor

    image_path = f"/assets/{page.key}/document/image"
    cancel_path = "/tools/operations/mock-doc-img-op/cancel"

    def fulfill_generate_image(route):
        fields = multipart_form_fields(route.request)
        assert ("role", "generate") in fields
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(
                {
                    "deferred": True,
                    "kind": "image",
                    "operation": "mock-doc-img-op",
                    "revision": 0,
                    "status": {
                        "key": "mock-doc-img-op",
                        "type": "document-ai",
                        "status": "queued",
                        "phase": "queued",
                        "phase_label": "Waiting to start",
                        "revision": 0,
                        "terminal": False,
                        "elapsed_seconds": 0,
                        "can_cancel": True,
                        "operation_id": "mock-img-op-id",
                        "source_widget": "document-ai:image",
                    },
                }
            ),
        )

    def fulfill_cancel(route):
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(
                {
                    "status": {
                        "key": "mock-doc-img-op",
                        "type": "document-ai",
                        "status": "cancelled",
                        "phase": "cancelled",
                        "phase_label": "Cancelled",
                        "revision": 2,
                        "terminal": True,
                        "elapsed_seconds": 1,
                        "source_widget": "document-ai:image",
                    }
                }
            ),
        )

    image_widget = EditorAddImage(editor)
    generate_toggle = image_widget.form.get_by_role("button", name="Generate")
    expect(generate_toggle).to_be_visible()
    generate_toggle.click()

    generate_panel = image_widget.form.locator("[data-role='generate-image']")
    expect(generate_panel).to_be_visible()
    generate_panel.locator(EditorAddImage.PROMPT).fill("A sunlit botanical diagram")

    with (
        scoped_browser_route(
            user.page.context, f"**{image_path}", fulfill_generate_image
        ),
        scoped_browser_route(user.page.context, f"**{cancel_path}", fulfill_cancel),
    ):
        with expect_successful_response(user.page, method="POST", path=image_path):
            generate_panel.locator(EditorAddImage.GENERATE_SUBMIT).click()

        expect(image_widget.form).not_to_be_visible()
        badge = editor.toolbar.locator("[data-role='document-ai-status']")
        expect(badge).to_be_visible()
        expect(badge).to_contain_text("Generating image")

        cancel_btn = badge.locator("[data-role='document-ai-cancel']")
        expect(cancel_btn).to_be_visible()
        with expect_successful_response(user.page, method="POST", path=cancel_path):
            cancel_btn.click()
        expect(badge).to_contain_text("AI generation cancelled")


def test_generate_text_provider_error_surfaces_in_form(
    get_admin,
    get_user,
    browser_failures,
):
    user = get_admin()
    page = user.go(Pages.test_document_generation_page)
    editor = page.editor
    error = "Synthetic provider failure"

    editor.clear_text()
    form = EditorGenerateText(editor)
    prompt = "Trigger an error"
    form.fill_prompt(prompt)

    with _mock_generate_text(
        user.page,
        page.key,
        error=error,
    ) as path, browser_failures.expect(
        user,
        kind="console",
        console_type="error",
        text_contains=(
            "Failed to load resource: the server responded with a status of 422"
        ),
        source_path=path,
    ):
        with user.page.expect_response(
            lambda response: (
                response.request.method == "POST"
                and response.url.endswith(path)
            )
        ) as response_info:
            form.submit()

        response = response_info.value
        assert response.status == 422
        assert response.text() == error
        expect(form.form.locator("[data-role='error']")).to_contain_text(
            re.compile(error)
        )


@pytest.mark.parametrize(
    "live_ai_quota",
    [
        pytest.param(False, id="live", marks=pytest.mark.ai),
        pytest.param(True, id="quota-fallback"),
    ],
    indirect=True,
)
def test_generate_text_live_page_context_with_tasks_and_files(
    get_admin, get_user, request, browser_failures, live_ai_quota
):
    """
    Exercise real deferred document-AI generation with page context.

    The ``ai`` mark automatically attaches ``request.node.ai_results`` so prompt,
    response, and generated document output are saved under reports/test_reports/.
    """
    user = get_admin()
    page = Pages.test_page_review.get(user)
    seeded_tasks = [
        Tasks.test_page_review_active.get(user),
        Tasks.test_page_review_due.get(user),
        Tasks.test_page_review_form.get(user),
    ]
    uploaded_file = File.upload_from_page(user, page, Uploads.plain_text_file)

    page = user.go(page)
    editor = page.editor
    source_text = (
        "Live AI page context note. Include the existing document, related "
        "tasks, and attached file in the response."
    )
    editor.clear_text()
    editor.type_text(source_text)
    editor.blur()

    prompt = (
        "Append two short QA notes for this page. Use the existing page "
        "document, page details, open page tasks, and attached file context if "
        "available. Keep the result under 80 words."
    )

    report = request.node.ai_results
    report.record(
        "setup",
        {
            "page": page.definition.name,
            "tasks": [task.definition.name for task in seeded_tasks],
            "file": uploaded_file.key,
        },
    )
    report.record("prompt", prompt)
    report.record("document_before", source_text)

    form = EditorGenerateText(editor)
    form.set_mode(EditorGenerateTextMode.APPEND_TO_DOCUMENT)
    form.fill_prompt(prompt)
    path = f"/assets/{page.key}/document/generate"

    used_fallback = False

    def fallback():
        nonlocal used_fallback
        used_fallback = True
        with _mock_generate_text(user.page, page.key, expected_mode="append"):
            with expect_successful_response(user.page, method="POST", path=path) as response:
                form.submit()
            expect(editor.toolbar.locator("[data-role='document-ai-status']")).to_be_visible()
        report.record(
            "alternate_verification",
            "Deferred document-AI start contract verified with mocked queue response.",
        )
        return response.value

    with live_ai_quota(user, path):
        generated_response = submit_live_ai(
            user,
            path=path,
            submit=form.submit,
            results=report,
            browser_failures=browser_failures,
            fallback=fallback,
        )
    response_body = generated_response.text()
    report.record("response_status", generated_response.status)
    report.record("response_body", response_body)

    assert generated_response.ok, response_body

    if not used_fallback:
        badge = editor.toolbar.locator("[data-role='document-ai-status']")
        expect(badge).to_contain_text("AI edit applied", timeout=120_000)
        expect(editor.text_entry).to_contain_text(source_text, timeout=15_000)
        final_text = editor.get_text()
        report.record("document_after", final_text)
        assert source_text in final_text
        assert len(final_text) > len(source_text)
