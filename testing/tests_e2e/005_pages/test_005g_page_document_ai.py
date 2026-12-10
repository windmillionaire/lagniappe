from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import re
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from lagniappe import CONFIG
from lagniappe.core import exceptions
from lagniappe.core.definitions import DeferredJobStatus, Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.properties.deferred_job_lifecycle import ACTIVE_STATUSES
from lagniappe.core.tools.ai.core import ai_model
from lagniappe.core.tools.deferred_jobs.adapters import (
    document_ai as document_ai_adapter,
)
from lagniappe.core.tools.deferred_jobs.service import DeferredJobs
from lagniappe.web import app as web_app
from testing.definitions import Categories, Pages, Tasks, Uploads
from testing.elements import (
    EditorAddImage,
    EditorGenerateText,
    EditorGenerateTextMode,
)
from testing.resources import File, Page
from testing.utility import hosted_deferred_jobs
from testing.utility.network import (
    expect_successful_response,
    multipart_form_fields,
    scoped_browser_route,
)
from testing.utility.live_ai import (
    ProviderTimeoutBlocked,
    provider_blocked_job,
    run_live_ai,
    submit_live_ai,
)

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
    base_category = Categories.test_create_page.get(user).entity
    page_entity = Entities.PAGE.create(
        {
            "name": f"Mobile Toolbar Layout {uuid4().hex[:8]}",
            "model": base_category,
        }
    )
    page_entity.save()
    page = Page(user=user)
    page.entity = page_entity
    user.go(page)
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
        pytest.param(
            False,
            id="live",
            marks=[pytest.mark.ai, pytest.mark.e2e_group("live_ai")],
        ),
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
        payload = json.loads(response_body)
        operation_key = payload.get("operation")
        assert operation_key, f"Document AI response did not include an operation key: {payload}"
        job = Entities.fetch_one(operation_key, request=Fetch.direct())
        assert job is not None, f"Deferred document AI job not found: {operation_key}"
        def run_deferred_job(_number):
            if CONFIG.hosted_e2e_runner:
                saved_job, attempts = hosted_deferred_jobs.dispatch_hosted_deferred_job(
                    user.page, job, attempt_limit=2
                )
            else:
                def _run_local_worker(current):
                    ai_model.initialize()
                    records = []
                    for _ in range(2):
                        run_at = (
                            current.next_attempt_at
                            if current.status == DeferredJobStatus.RETRY_WAIT.value
                            else None
                        )
                        with web_app.test_request_context("/"):
                            DeferredJobs.run(current.urlsafe_key, now=run_at)
                        current = Entities.fetch_one(current.urlsafe_key, request=Fetch.direct())
                        records.append(
                            {"attempt": current.attempt, "status": current.status, "error": current.error}
                        )
                        if current.status != DeferredJobStatus.RETRY_WAIT.value:
                            break
                    return current, records

                with ThreadPoolExecutor(max_workers=1) as executor:
                    saved_job, attempts = executor.submit(_run_local_worker, job).result()
            report.record("deferred_job_attempts", attempts)
            if provider_blocked_job(saved_job):
                raise ProviderTimeoutBlocked(
                    (saved_job.error or {}).get("message", "Provider unavailable")
                )
            assert saved_job.status == DeferredJobStatus.SUCCEEDED.value, attempts
            return saved_job

        def deferred_fallback():
            expect(editor.text_entry).to_contain_text(source_text, timeout=15_000)
            report.record(
                "alternate_verification",
                "Deferred document-AI job was blocked by transient provider outage; original document remained intact.",
            )
            return None

        saved_job = run_live_ai(
            run_deferred_job,
            results=report,
            fallback=deferred_fallback,
        )
        if saved_job is not None:
            badge = editor.toolbar.locator("[data-role='document-ai-status']")
            expect(badge).to_contain_text("AI edit applied", timeout=120_000)
            expect(editor.text_entry).to_have_text(
                re.compile(
                    rf"(?:\S.*{re.escape(source_text)}|{re.escape(source_text)}.*\S)",
                    re.DOTALL,
                ),
                timeout=30_000,
            )
            final_text = editor.get_text()
            report.record("document_after", final_text)
            assert source_text in final_text
            assert len(final_text) > len(source_text)


def _create_document_ai_page(user, name_prefix):
    base_category = Categories.test_create_page.get(user).entity
    page_entity = Entities.PAGE.create(
        {
            "name": f"{name_prefix} {uuid4().hex[:8]}",
            "model": base_category,
        }
    )
    page_entity.save()
    page = Page(user=user)
    page.entity = page_entity
    return page


def _cleanup_document_ai(page_key, operation_key=None):
    if operation_key:
        saved_job = Entities.fetch_one(operation_key, request=Fetch.direct())
        if saved_job is not None:
            if saved_job.status in ACTIVE_STATUSES:
                with web_app.test_request_context("/"):
                    DeferredJobs.cancel(saved_job)
                saved_job = Entities.fetch_one(operation_key, request=Fetch.direct())
            if saved_job is not None:
                notification_key = saved_job.properties.notification.key
                if notification_key is not None:
                    saved_notification = Entities.fetch_one(
                        notification_key, request=Fetch.direct()
                    )
                    if saved_notification is not None:
                        Entities.delete(saved_notification)
                Entities.delete(saved_job)
    saved_page = Entities.fetch_one(page_key, request=Fetch.direct())
    if saved_page is not None:
        Entities.delete(saved_page)


# @template pages/document.html::document_tab
def test_document_ai_mid_job_reload_recovers_badge_and_applies_result(
    get_admin, monkeypatch
):
    user = get_admin()
    token = uuid4().hex[:8]
    page = _create_document_ai_page(user, "Document AI Reload Recovery")
    operation_key = None
    initial_text = f"Initial document prose {token}"
    generated_text = f"Appended durable AI paragraph {token}"

    try:
        user.go(page)
        editor = page.editor
        editor.clear_text()
        editor.type_text(initial_text)
        editor.wait_for_render()
        editor.blur()
        expect(editor.text_entry).to_contain_text(initial_text)

        generate_path = f"/assets/{page.key}/document/generate"
        form = EditorGenerateText(editor)
        form.set_mode(EditorGenerateTextMode.APPEND_TO_DOCUMENT)
        form.fill_prompt("Append a deterministic follow-up paragraph")
        with expect_successful_response(
            user.page, method="POST", path=generate_path
        ) as started:
            form.submit()

        payload = started.value.json()
        assert payload.get("deferred") is True, payload
        operation_key = payload.get("operation")
        assert operation_key, payload

        expect(form.form).not_to_be_visible()
        badge = editor.toolbar.locator("[data-role='document-ai-status']")
        expect(badge).to_be_visible()
        expect(badge).to_have_attribute("data-operation", operation_key)
        expect(badge).to_contain_text("Generating text")
        expect(badge.locator("[data-role='document-ai-cancel']")).to_be_visible()

        # Reload mid-flight and confirm SSR data-document-ai-operation restores the badge.
        page = page.reload()
        editor = page.editor
        expect(
            user.locate("[data-widget='CollaborativeDocument']")
        ).to_have_attribute(
            "data-document-ai-operation", re.compile(re.escape(operation_key))
        )
        badge = editor.toolbar.locator("[data-role='document-ai-status']")
        expect(badge).to_be_visible()
        expect(badge).to_have_attribute("data-operation", operation_key)
        expect(badge).to_contain_text("Generating text")
        expect(badge.locator("[data-role='document-ai-cancel']")).to_be_visible()

        # Complete the real deferred worker deterministically without calling live Gemini.
        monkeypatch.setattr(
            document_ai_adapter.ai_text,
            "generate_ai_text",
            lambda *_args, **_kwargs: generated_text,
        )
        with web_app.test_request_context("/"):
            result = DeferredJobs.run(operation_key)
        assert result.success, result.error

        # Live editor content updates via polling/sync without a manual reload.
        expect(editor.text_entry).to_contain_text(initial_text, timeout=25_000)
        expect(editor.text_entry).to_contain_text(generated_text, timeout=25_000)
        expect(badge).to_be_hidden(timeout=10_000)

        # Second reload confirms durable persistence and cleared active operation state.
        page = page.reload()
        editor = page.editor
        expect(editor.text_entry).to_contain_text(initial_text)
        expect(editor.text_entry).to_contain_text(generated_text)
        expect(
            editor.toolbar.locator("[data-role='document-ai-status']")
        ).to_be_hidden()
        expect(
            user.locate("[data-widget='CollaborativeDocument']")
        ).not_to_have_attribute(
            "data-document-ai-operation", re.compile(re.escape(operation_key))
        )
    finally:
        _cleanup_document_ai(page.key, operation_key)


# @template pages/document.html::document_tab
def test_document_ai_failure_dismiss_escape_and_clear_selection_context(
    get_admin, monkeypatch
):
    user = get_admin()
    token = uuid4().hex[:8]
    page = _create_document_ai_page(user, "Document AI Failure Dismiss")
    operation_key = None
    initial_text = f"Original untouched prose {token}"
    failure_message = f"Synthetic document AI worker failure {token}."

    try:
        user.go(page)
        editor = page.editor
        editor.clear_text()
        editor.type_text(initial_text)
        editor.wait_for_render()
        editor.blur()
        expect(editor.text_entry).to_have_text(initial_text)

        # Verify selection context capture, clear-selection-context, and Escape close.
        editor.select_text()
        form = EditorGenerateText(editor)
        selection_context = form.form.locator("[data-role='selection-context']")
        selection_highlight = editor.text_entry.locator(
            "[data-role='selection-highlight']"
        )
        expect(selection_context).to_be_visible()
        expect(form.form.locator("input[name='selected_text']")).to_have_value(
            initial_text
        )
        expect(selection_highlight).to_have_text(initial_text)
        expect(
            form.form.locator('input[name="mode"][value="replace"]')
        ).to_be_checked()

        form.form.locator("[data-role='clear-selection-context']").click()
        expect(selection_context).to_be_hidden()
        expect(form.form.locator("input[name='selected_text']")).to_have_value("")
        expect(selection_highlight).to_have_count(0)
        expect(
            form.form.locator('input[name="mode"][value="append"]')
        ).to_be_checked()
        prompt_input = form.form.locator(EditorGenerateText.TEXT_AREA)
        expect(prompt_input).to_be_focused()

        prompt_input.press("Escape")
        expect(form.form).not_to_be_visible()
        expect(editor.text_entry).to_be_focused()

        # Queue a real deferred document AI job and fail it deterministically.
        generate_path = f"/assets/{page.key}/document/generate"
        form = EditorGenerateText(editor)
        form.set_mode(EditorGenerateTextMode.APPEND_TO_DOCUMENT)
        form.fill_prompt("Trigger a deterministic deferred worker failure")
        with expect_successful_response(
            user.page, method="POST", path=generate_path
        ) as started:
            form.submit()

        payload = started.value.json()
        assert payload.get("deferred") is True, payload
        operation_key = payload.get("operation")
        assert operation_key, payload

        badge = editor.toolbar.locator("[data-role='document-ai-status']")
        expect(badge).to_be_visible()
        expect(badge).to_contain_text("Generating text")

        def fail_generate_text(*_args, **_kwargs):
            raise exceptions.ValidationError(failure_message)

        monkeypatch.setattr(
            document_ai_adapter.ai_text,
            "generate_ai_text",
            fail_generate_text,
        )
        with web_app.test_request_context("/"):
            result = DeferredJobs.run(operation_key)
        assert not result.success

        expect(badge).to_be_visible(timeout=25_000)
        expect(badge).to_have_attribute(
            "data-operation-status", "failed", timeout=25_000
        )
        expect(badge.locator("[data-role='document-ai-label']")).to_have_text(
            "AI text failed"
        )
        expect(badge.locator("[data-role='document-ai-error']")).to_contain_text(
            failure_message
        )
        dismiss_btn = badge.locator("[data-role='document-ai-dismiss']")
        expect(dismiss_btn).to_be_visible()

        dismiss_btn.click()
        expect(badge).to_be_hidden()
        expect(editor.text_entry).to_have_text(initial_text)

        page = page.reload()
        editor = page.editor
        expect(editor.text_entry).to_have_text(initial_text)
        expect(
            editor.toolbar.locator("[data-role='document-ai-status']")
        ).to_be_hidden()
    finally:
        _cleanup_document_ai(page.key, operation_key)
