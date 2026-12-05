from dataclasses import replace
import json
from uuid import uuid4

import pytest
from bs4 import BeautifulSoup
from playwright.sync_api import expect

from lagniappe import CONFIG
from lagniappe.core.definitions import DeferredJobStatus, Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.tools.deferred_jobs.service import DeferredJobs
from testing.definitions import Pages
from testing.elements import Modal
from testing.resources import Page
from testing.utility.live_ai import run_hosted_autofill


pytestmark = pytest.mark.e2e
FIELD_ID = "input-textab12"
FILE_SUMMARY = "Parcel 123 is assessed at $245,000 from the attached report."
EXPECTED_VALUE = "$245,000"


# @template pages/info.html::info_form
@pytest.mark.parametrize("task_state", ["none", "active", "completed"])
def test_page_form_state_does_not_load_task_collection(get_admin, get_user, monkeypatch, task_state):
    """Page form state survives completed Tasks without reading the collection."""
    from lagniappe.core.tools.database import get as database_get
    from lagniappe.web import app

    user = get_admin()
    page = Page(
        user=user,
        definition=replace(
            Pages.test_page_autofill.value.definition,
            name=f"Page form state {task_state} {uuid4().hex}",
        ),
    ).create()
    if task_state != "none":
        task = Entities.TASK.create({"name": "Unrelated Task", "page": page.entity})
        if task_state == "completed":
            task.complete(user=user.entity)
        task.save()

    task_queries = []
    original = database_get.page_tasks

    def record_page_tasks(target):
        if target.key == page.entity.key:
            task_queries.append(target.key)
        return original(target)

    with monkeypatch.context() as patch:
        patch.setattr(database_get, "page_tasks", record_page_tasks)
        with app.test_client() as client:
            for cookie in user.page.context.cookies():
                client.set_cookie(cookie["name"], cookie["value"])
            response = client.get(f"/pages/{page.key}")
            assert response.status_code == 200
            form = BeautifulSoup(response.get_data(as_text=True), "html.parser").select_one(
                "[data-widget='PageInfo']"
            )
            state = json.loads(form["data-form-state"])
            assert state["revision"]
            assert state["operation"] is None
            assert state["reviews"] == []
            assert task_queries == [], "Page form validation must not query its Tasks"


def _attach_evidence(page):
    file = Entities.FILE.create(
        page=page.entity,
        data={"name": "Assessment Evidence", "summary": FILE_SUMMARY},
    )
    file.filename = "assessment.pdf"
    file.mimetype = "application/pdf"
    file.save()
    return file


# @template pages/info.html::info_form
@pytest.mark.parametrize(
    "live_ai_job_quota",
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
def test_page_autofill_runs_deferred_with_attached_file_context(
    get_admin, get_user, monkeypatch, browser_failures, results, live_ai_job_quota
):
    user = get_admin()
    page = Page(
        user=user,
        definition=replace(
            Pages.test_page_autofill.value.definition,
            name=f"Autofill Evidence Page {uuid4().hex}",
        ),
    ).create()
    evidence_file = _attach_evidence(page)
    user.go(page)

    form = page.info_form
    expect(form).to_have_attribute("lp-deferred", "")
    expect(form).to_have_attribute("data-destination", "info:PageInfo")
    form.locator("[data-role='show-autofill']").click()
    form.locator("input[name='autofill-file']").set_input_files(
        {
            "name": "autofill-context.txt",
            "mimeType": "text/plain",
            "buffer": b"Assessment context uploaded for autofill.",
        }
    )
    form.locator("textarea[name='autofill-description']").fill(
        "Read the attached assessment evidence and set Text Field to exactly "
        "the assessed value, including the dollar sign and comma."
    )

    submit = form.locator("button[data-role='autofill-submit']")
    with user.page.expect_response("**/pages/*/update") as response_info:
        submit.click()
    payload = response_info.value.json()
    job = Entities.fetch_one(payload["operation"], request=Fetch.direct())
    assert job.status == DeferredJobStatus.QUEUED.value
    assert job.parameters["upload_record"]
    assert "autofill-context.txt" not in [file.filename for file in Entities.fetch_one(page.entity.key, request=Fetch.direct()).files]
    progress = form.locator("[data-role='form-operation']")
    expect(progress).to_be_visible()
    expect(progress).to_contain_text("running")
    expect(form.locator(f"[name='{FIELD_ID}']")).to_be_enabled()
    initial = user.page.reload()
    assert payload["operation"] in initial.text()
    form = user.page.locator("[data-widget='PageInfo']")
    expect(form).to_have_attribute("initialized", "")
    expect(form).to_have_attribute("data-operation", payload["operation"])
    expect(form.locator("[data-role='form-operation']")).to_be_visible()
    expect(form.locator(f"[name='{FIELD_ID}']")).to_be_enabled()

    update_path = f"/pages/{page.entity.urlsafe_key}/update"
    original_name = page.entity.name
    with browser_failures.expect_http_error(user, status=409, path=update_path):
        duplicate_start = user.page.evaluate(
            """async ({path, name}) => {
                const form = document.querySelector("[data-widget='PageInfo']");
                const body = new FormData(form);
                body.set("form-revision", JSON.parse(form.dataset.formState).revision);
                body.set("name", name);
                body.set("role", "autofill-submit");
                const response = await fetch(path, {
                    method: "PUT",
                    credentials: "include",
                    headers: {
                        "X-CSRFToken": document.getElementById("token")?.value,
                        "X-Lagniappe-Request": "true",
                    },
                    body,
                });
                return {status: response.status, body: await response.json()};
            }""",
            {"path": update_path, "name": "Unsaved duplicate autofill draft"},
        )
    assert duplicate_start["status"] == 409
    assert duplicate_start["body"]["already_running"] is True
    assert duplicate_start["body"]["operation"] == job.urlsafe_key
    expect(user.locate(Page.PAGE_TITLE)).to_have_text(original_name)

    if not CONFIG.hosted_e2e_runner and not live_ai_job_quota:
        from concurrent.futures import ThreadPoolExecutor

        from lagniappe.core.tools.ai.core import ai_model
        from lagniappe.web import app as web_app
        from testing.utility import hosted_deferred_jobs

        def deliver_local(_page, current, **_kwargs):
            def worker():
                ai_model.initialize()
                with web_app.test_request_context("/"):
                    DeferredJobs.run(current.urlsafe_key, now=current.next_attempt_at)
                saved = Entities.fetch_one(current.key, request=Fetch.direct())
                return saved, [
                    {
                        "attempt": saved.attempt,
                        "status": saved.status,
                        "error": saved.error,
                    }
                ]

            with ThreadPoolExecutor(max_workers=1) as executor:
                return executor.submit(worker).result()

        monkeypatch.setattr(
            hosted_deferred_jobs, "dispatch_hosted_deferred_job", deliver_local
        )

    replace_responses = []
    replace_path = f"/pages/{page.entity.urlsafe_key}/info/replace"

    def record_replace(response):
        if response.request.method == "GET" and response.url.split("?", 1)[0].endswith(
            replace_path
        ):
            replace_responses.append(response)

    user.page.on("response", record_replace)
    try:
        def verify_submission():
            evidence = Entities.fetch_one(evidence_file.key, request=Fetch.direct())
            assert EXPECTED_VALUE in evidence.summary
            results.record(
                "independent_workspace_verification",
                {"file": evidence.urlsafe_key, "summary": evidence.summary},
            )
            return {FIELD_ID: EXPECTED_VALUE}

        completed = run_hosted_autofill(
            user, job, results=results, verify_submission=verify_submission
        )
        assert completed.status == DeferredJobStatus.SUCCEEDED.value
        expect(form.locator("[data-role='edited-message']")).to_contain_text(
            "Autofill is complete", timeout=45_000
        )
    finally:
        user.page.remove_listener("response", record_replace)
    assert any(response.ok for response in replace_responses), (
        "Completed autofill must reconcile live via /pages/*/info/replace"
    )

    form.locator("[data-role='edited-reset']").click()
    modal = Modal(user.page).element
    expect(modal).to_be_visible()
    modal.get_by_role("button", name="Use selected values", exact=True).click()
    expect(modal).to_be_hidden()
    expect(form.locator(f"[name='{FIELD_ID}']")).to_have_value(EXPECTED_VALUE)
    expect(form.locator("[data-role='form-operation']")).to_be_hidden()
    expect(form.locator("[data-role='submit-group']")).to_be_attached()
    expect(form.locator("[data-role='autofill']")).to_be_attached()
    expect(form).to_have_css("opacity", "1")
    assert FIELD_ID not in Entities.fetch_one(page.entity.key, request=Fetch.direct()).properties.submission.value
    with user.page.expect_response("**/pages/*/update") as saved_response:
        form.locator("[data-role='submit-group'] button[type='submit']").click()
    assert saved_response.value.ok, saved_response.value.text()
    saved_page = Entities.fetch_one(page.entity.key, request=Fetch.direct())
    assert saved_page.properties.submission.value[FIELD_ID] == EXPECTED_VALUE
    assert "autofill-context.txt" in [file.filename for file in saved_page.files]
    with user.page.expect_response("**/pages/*/update") as repeated_update:
        form.locator("[data-role='submit-group'] button[type='submit']").click()
    assert repeated_update.value.ok, repeated_update.value.text()
