import re
from copy import deepcopy
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from lagniappe.core.definitions import (
    AI,
    DeferredJobPhase,
    DeferredJobStatus,
    DeferredJobType,
    Fetch, FetchReason,
)
from lagniappe.core.entities import Entities
from lagniappe.core.tools.ai.reporting.execution import ledger as report_ledger
from lagniappe.core.tools.ai.reporting import uploads as report_uploads
from lagniappe.core.tools.ai.function_definitions.preview_form_schema_update import execute_preview_form_schema_update
from lagniappe.core.tools.ai.reporting.schema_updates import prepare_schema_updates
from lagniappe.web import app
from testing.definitions import SitePages, Uploads
from testing.definitions.user_definitions import UserDefinition
from testing.elements import List, MobileNav, Modal
from testing.resources import Report
from testing.utility.network import browser_fetch, expect_successful_response

pytestmark = pytest.mark.e2e


def _suffix():
    return uuid4().hex[:8]


def _owner(user):
    return Entities.USER.load(user.email)


def _empty_tool_request(user, path):
    return user.page.evaluate(
        """async (path) => {
            const send = async () => {
                const body = new FormData();
                return fetch(path, {
                    method: "POST",
                    credentials: "include",
                    headers: {
                        "X-CSRFToken":
                            document.getElementById("token")?.value || "",
                        "X-Lagniappe-Request": "true",
                    },
                    body,
                });
            };

            let response = await send();
            if (response.status === 400) {
                const token = await (await fetch("/l/token")).text();
                const tokenElt = document.getElementById("token");
                if (tokenElt) tokenElt.value = token;
                response = await send();
            }
            return {status: response.status, text: await response.text()};
        }""",
        path,
    )


def _ready_report(user):
    owner = _owner(user)
    suffix = _suffix()
    category_name = f"test-organize-category-{suffix}"
    page_name = f"test-organize-page-{suffix}"
    report = Entities.REPORT.create(
        {
            "parent": owner,
            "user": owner,
            "name": f"test-organize-ready-report-{suffix}",
            "status": "ready",
            "pending": False,
            "summary": "Ready seeded organize proposal.",
            "proposal": {
                "summary": "Create a category and page.",
                "confidence": 1,
                "actions": [
                    {
                        "id": "category",
                        "type": "create_category",
                        "data": {"name": category_name},
                    },
                    {
                        "id": "page",
                        "type": "create_page",
                        "data": {
                            "name": page_name,
                            "category_action": "category",
                        },
                    },
                    {
                        "id": "cleanup",
                        "type": "suggest_page_deletion",
                        "depends_on": ["page"],
                        "data": {"page_action": "page"},
                    },
                ],
            },
        }
    )
    Entities.save(report)
    return report, category_name, page_name


def _submission_preview_report(user):
    owner = _owner(user)
    suffix = _suffix()
    report = Entities.REPORT.create(
        {
            "parent": owner,
            "user": owner,
            "name": f"test-submission-preview-report-{suffix}",
            "status": "ready",
            "pending": False,
            "summary": "Ready submission-preview proposal.",
            "proposal": {
                "summary": "Create a labelled contact submission.",
                "confidence": 1,
                "actions": [
                    {
                        "id": "form",
                        "type": "create_form",
                        "data": {
                            "name": f"test-contact-form-{suffix}",
                            "form_type": "page",
                            "schema": [
                                {
                                    "id": "select-status",
                                    "type": "select",
                                    "title": "Contact Status",
                                    "options": [
                                        {"value": "active", "label": "Active"}
                                    ],
                                }
                            ],
                        },
                    },
                    {
                        "id": "page",
                        "type": "create_page",
                        "data": {
                            "name": f"test-contact-{suffix}",
                            "form_action": "form",
                            "submission": {"select-status": "active"},
                        },
                    },
                ],
            },
        }
    )
    Entities.save(report)
    return report


def _recoverable_failed_report(user):
    owner = _owner(user)
    suffix = _suffix()
    project = Entities.PROJECT.create({"name": f"partial-project-{suffix}"})
    report = Entities.REPORT.create(
        {
            "parent": owner,
            "user": owner,
            "name": f"test-recoverable-report-{suffix}",
            "status": "failed",
            "pending": False,
            "error": "Injected action failure.",
            "proposal": {
                "summary": "Partially completed proposal.",
                "confidence": 1,
                "actions": [
                    {
                        "id": "first",
                        "type": "create_project",
                        "data": {"name": f"partial-project-{suffix}"},
                    },
                    {
                        "id": "second",
                        "type": "create_project",
                        "data": {"name": f"retry-project-{suffix}"},
                    },
                ],
            },
            "result": {
                "ledger_version": report_ledger.REPORT_LEDGER_VERSION,
                "proposal_fingerprint": "display-only-ledger",
                "status": "failed",
                "failed_at": 2,
                "actions": [
                    {
                        "id": "first",
                        "type": "create_project",
                        "status": "complete",
                        "idempotency_key": "first-display-key",
                        "attempts": 1,
                        "created": True,
                        "entity": {
                            "id": project.urlsafe_key,
                            "kind": "project",
                            "name": project.name,
                        },
                        "note": "Created the first project.",
                    },
                    {
                        "id": "second",
                        "type": "create_project",
                        "status": "failed",
                        "idempotency_key": "second-display-key",
                        "attempts": 1,
                        "error": "Injected action failure.",
                    },
                ],
            },
        }
    )
    Entities.save(project, report)
    return report, project


def _dependency_report(user):
    owner = _owner(user)
    suffix = _suffix()
    report = Entities.REPORT.create(
        {
            "parent": owner,
            "user": owner,
            "name": f"test-organize-skip-report-{suffix}",
            "status": "ready",
            "pending": False,
            "summary": "Ready seeded skip proposal.",
            "proposal": {
                "summary": "Create and attach.",
                "confidence": 1,
                "actions": [
                    {
                        "id": "category",
                        "type": "create_category",
                        "display_label": "Create Category",
                        "data": {"name": f"skip-category-{suffix}"},
                    },
                    {
                        "id": "page",
                        "type": "create_page",
                        "display_label": "Create Page",
                        "data": {
                            "name": f"skip-page-{suffix}",
                            "category_action": "category",
                        },
                    },
                    {
                        "id": "review",
                        "type": "needs_review",
                        "display_label": "Review Later",
                        "data": {},
                    },
                ],
            },
        }
    )
    Entities.save(report)
    return report


def _schema_section_report(user):
    owner = _owner(user)
    suffix = _suffix()
    form = Entities.FORM.create(
        {
            "name": f"test-invoice-schema-form-{suffix}",
            "form-type": "page",
            "schema": [
                {
                    "id": "select-status",
                    "type": "select",
                    "title": "Status",
                    "options": [{"value": "due", "label": "Due"}],
                },
                {
                    "id": "input-note",
                    "type": "input",
                    "input": "text",
                    "title": "Note",
                },
            ],
        }
    )
    category = Entities.CATEGORY.create(
        {
            "name": f"test-invoice-schema-category-{suffix}",
            "form": form,
        }
    )
    page = Entities.PAGE.create(
        {
            "name": f"test-invoice-schema-page-{suffix}",
            "model": category,
            "form": form,
            "submission": {
                "select-status": "due",
                "input-note": "unpaid",
            },
        }
    )
    report = Entities.REPORT.create(
        {
            "parent": owner,
            "user": owner,
            "name": f"test-schema-section-report-{suffix}",
            "status": "ready",
            "pending": False,
            "summary": "Ready seeded schema section proposal.",
            "proposal": {
                "summary": "Add a paid option and mark the invoice note paid.",
                "confidence": 1,
                "actions": [
                    {
                        "id": "schema",
                        "type": "update_form_schema",
                        "display_label": "Add paid invoice option",
                        "data": {
                            "form": form.urlsafe_key,
                            "operations": [
                                {
                                    "op": "add_select_option",
                                    "schema_id": "select-status",
                                    "option": {
                                        "value": "paid",
                                        "label": "Paid",
                                    },
                                }
                            ],
                        },
                    },
                    {
                        "id": "update_note",
                        "type": "needs_review",
                        "display_label": "Mark invoice note paid",
                        "depends_on": ["schema"],
                        "data": {"note": "Review the invoice note after the schema change."},
                    },
                ],
            },
        }
    )
    Entities.save(form, category, page, report)
    report.proposal = prepare_schema_updates(report.proposal, owner)
    Entities.save(report)
    return report, form, page


def _create_ready_report(user):
    owner = _owner(user)
    suffix = _suffix()
    report = Entities.REPORT.create(
        {
            "parent": owner,
            "user": owner,
            "name": f"test-create-ready-report-{suffix}",
            "tool": "create",
            "status": "ready",
            "pending": False,
            "summary": "Ready seeded create proposal.",
            "proposal": {
                "summary": "Create a category and starter page.",
                "confidence": 1,
                "actions": [
                    {
                        "id": "category",
                        "type": "create_category",
                        "display_label": "Create Category",
                        "data": {"name": f"create-category-{suffix}"},
                    },
                    {
                        "id": "page",
                        "type": "create_page",
                        "display_label": "Create Page",
                        "data": {
                            "name": f"create-page-{suffix}",
                            "category_action": "category",
                        },
                    },
                ],
            },
        }
    )
    Entities.save(report)
    return report


def _personal_task_report(user):
    owner = _owner(user)
    suffix = _suffix()
    task_name = f"provider-free-task-{suffix}"
    report = Entities.REPORT.create(
        {
            "parent": owner,
            "user": owner,
            "name": f"provider-free-ready-report-{suffix}",
            "tool": "create",
            "status": "ready",
            "pending": False,
            "summary": "Ready provider-free proposal.",
            "proposal": {
                "summary": "Create a Task on the user's personal Page.",
                "confidence": 1,
                "actions": [
                    {
                        "id": "personal_task",
                        "type": "create_task",
                        "display_label": task_name,
                        "data": {
                            "name": task_name,
                            "page": owner.page.urlsafe_key,
                        },
                    }
                ],
            },
        }
    )
    Entities.save(report)
    return report, task_name


def _ask_answer_report(user):
    owner = _owner(user)
    question = (
        "Can you create a page in Johanna for family records and move all the "
        "family record files there so I can review the remaining duplicate pages?"
    )
    short_name = f"Ask: {question[:80]}..."
    report = Entities.REPORT.create(
        {
            "parent": owner,
            "user": owner,
            "name": short_name,
            "tool": "ask",
            "instructions": question,
            "status": "complete",
            "pending": False,
            "summary": "The Dance-Punk task exists.",
            "proposal": {
                "summary": "The Dance-Punk task exists.",
                "confidence": 0.9,
                "answer_html": (
                    '<p>Yes. The <a href="/tasks/dance-punk">Dance-Punk</a> '
                    "task exists in the workspace.</p><script>alert('bad')</script>"
                ),
                "actions": [],
            },
        }
    )
    Entities.save(report)
    return report


def _needs_review_report(user):
    owner = _owner(user)
    suffix = _suffix()
    report = Entities.REPORT.create(
        {
            "parent": owner,
            "user": owner,
            "name": f"test-organize-needs-review-{suffix}",
            "tool": "organize",
            "status": "ready",
            "pending": False,
            "proposal": {
                "summary": "The intended destination needs confirmation.",
                "confidence": 0.4,
                "issues": ["The workspace reference was unclear."],
                "actions": [
                    {
                        "id": "review_organization_plan",
                        "type": "needs_review",
                        "display_label": "Organization plan",
                        "reason": ("This plan could not be made safe automatically."),
                        "data": {
                            "note": "Choose the intended destination.",
                            "questions": ["Where should these files be organized?"],
                        },
                    }
                ],
            },
        }
    )
    Entities.save(report)
    return report


# @template home/tools.html::create_report
def test_tools_create_form_has_expected_controls(get_admin, get_user):
    user = get_admin()
    home = user.go(SitePages.HOME)
    user.locate(home.CREATE_TOOL_REPORT_TOGGLE).click()
    form = user.locate(home.CREATE_TOOL_REPORT_FORM)
    expect(form).to_be_visible()
    expect(form.locator("[data-role='title']")).to_have_text("Create a Plan")
    expect(form.locator("[data-role='tool-switcher']")).to_have_count(0)
    expect(form.locator("[data-role='dropzone']")).to_be_visible()
    instructions = form.locator("textarea[name='instructions']")
    expect(instructions).to_have_attribute("placeholder", "Ask a question or describe what you want done…")
    expect(form.locator("[data-role='explain']")).to_have_count(0)
    start = form.get_by_role("button", name="Start")
    start.click()
    error = form.locator("[data-role='error']")
    expect(error).to_be_visible()
    expect(error).to_contain_text("Add files or instructions")
    instructions.fill("Create a task and move its file.")
    expect(instructions).to_have_value("Create a task and move its file.")
    expect(error).to_be_hidden()
    expect(start).to_be_enabled()


# @template home/home.html::main
# @template home/tools.html::create_report
# @template home/tools.html::report_list
def test_ai_access_tiers_gate_tool_routes(get_admin, get_user, browser_failures):
    owner = get_admin()
    suffix = _suffix()
    user = get_user(
        UserDefinition(
            name=f"AI Access Tiers {suffix}",
            email=f"ai-access-tiers-{suffix}@example.test",
            ai_access=AI.NONE,
        ),
        creator=owner,
    )

    for tier, expected_status in (
        (AI.NONE, 403),
        (AI.ASK, 422),
        (AI.CREATE, 422),
    ):
        entity = Entities.USER.load(user.email)
        if entity.ai_access != tier.name:
            entity.ai_access = tier
            entity.save()
            assert entity.invalidate_cache is True
            user.entity = entity

            with user.page.context.expect_event(
                "response",
                predicate=lambda response: (
                    response.url.endswith("/l/validate-user")
                    and response.request.method == "POST"
                ),
            ) as validation_info:
                home = user.go(SitePages.HOME)

            validation = validation_info.value
            assert validation.status == 200
            assert validation.json()["cacheCleared"] is True
            assert Entities.USER.load(user.email).invalidate_cache is False
        else:
            home = user.go(SitePages.HOME)

        report_toggle = user.locate(home.TOOL_REPORT_LIST_TOGGLE)
        expect(report_toggle).to_be_visible()
        expect(report_toggle).to_contain_text("Plans & Reports")

        toggle = user.locate(home.CREATE_TOOL_REPORT_TOGGLE)
        if tier is AI.NONE:
            expect(toggle).to_have_count(0)
            expect(user.locate(home.CREATE_TOOL_REPORT_FORM)).to_have_count(0)
            report_toggle.click()
            report_list = user.locate(home.TOOL_REPORT_LIST)
            expect(report_list).to_be_visible()
            expect(report_list.locator("[data-role='report-empty']")).to_be_visible()
            expect(user.locate(home.TOOL_REPORT_LOADING)).to_be_visible()
            expect(user.locate(home.TOOL_REPORT_LOADING)).to_have_text("0")
            expect(user.locate(home.TOOLS_COMPONENT)).to_have_attribute(
                "data-open", "ToolReportList"
            )
            report_toggle.click()
            expect(user.locate(home.TOOLS_COMPONENT)).to_have_attribute(
                "data-open", "false"
            )
        else:
            expect(toggle).to_be_visible()
            toggle.click()
            form = user.locate(home.CREATE_TOOL_REPORT_FORM)
            expect(form).to_be_visible()
            expect(form.locator("[data-role='tool-switcher']")).to_have_count(0)
            expect(form.locator("[data-role='dropzone']")).to_be_visible()

        # An empty request proves authorized users reach input validation
        # without submitting a provider job or using the retired explain action.
        with browser_failures.expect_http_error(
            user,
            status=expected_status,
            path="/tools/ai",
        ):
            response = _empty_tool_request(user, "/tools/ai")
        assert response["status"] == expected_status
        if tier is not AI.NONE:
            assert response["text"] == "Add files or instructions before creating a report."


# @template home/home.html::main
# @template home/tools.html::report_list
# @template tools/report.html::proposal_action_item
def test_saved_report_controls_do_not_require_provider_access(get_admin, get_user):
    owner = get_admin()
    suffix = uuid4().hex
    user = get_user(
        UserDefinition(
            name=f"AI Access Report Reader {suffix}",
            email=f"ai-access-report-reader-{suffix}@example.test",
            ai_access=AI.NONE,
        ),
        creator=owner,
    )
    assert user.entity.ai_access == AI.NONE.name
    report, task_name = _personal_task_report(user)

    home = user.go(SitePages.HOME)
    expect(user.locate(home.CREATE_TOOL_REPORT_TOGGLE)).to_have_count(0)
    user.locate(home.TOOL_REPORT_LIST_TOGGLE).click()
    report_list = user.locate(home.TOOL_REPORT_LIST)
    expect(report_list.get_by_role("link", name=report.name)).to_be_visible()
    user.locate(home.TOOL_REPORT_LIST_TOGGLE).click()
    expect(report_list).to_be_hidden()
    user.locate(home.TOOL_REPORT_LIST_TOGGLE).click()
    expect(report_list.get_by_role("link", name=report.name)).to_be_visible()

    report_page = user.go(Report.for_entity(user, report))

    expect(report_page.title_element).to_have_text(report.name)
    expect(user.page.get_by_role("heading", name="Proposal")).to_be_visible()
    expect(report_page.proposal_actions).to_have_count(1)
    expect(report_page.execute_button).to_be_visible()
    expect(user.page.get_by_role("button", name="Revise Plan")).to_have_count(0)
    skip = report_page.proposal_actions.locator("[data-role='skip-action']")
    expect(skip).to_be_visible()

    with user.page.expect_response("**/tools/reports/*/actions/1/skip"):
        skip.click()
    expect(report_page.proposal_actions).to_have_attribute("data-skipped", "true")
    with user.page.expect_response("**/tools/reports/*/actions/1/skip"):
        skip.click()
    expect(report_page.proposal_actions).to_have_attribute("data-skipped", "false")

    report_page.execute()
    expect(user.page.get_by_text("Work done.")).to_be_visible()
    saved_report = Entities.fetch_one(report.urlsafe_key, request=Fetch.direct())
    task_key = next(
        action["entity"]["id"]
        for action in saved_report.result["actions"]
        if action.get("entity", {}).get("kind") == "task"
    )
    assert Entities.fetch_one(task_key, request=Fetch.direct()).name == task_name

    expect(user.page.get_by_role("button", name="Undo Report")).to_have_count(0)

    deleted = browser_fetch(
        user,
        f"/tools/reports/{report.urlsafe_key}",
        method="DELETE",
    )
    assert deleted["status"] == 200
    assert Entities.fetch_one(report.urlsafe_key, request=Fetch.root()) is None


# @template home/tools.html::generation_controls
@pytest.mark.parametrize("tier", [AI.NONE, AI.ASK, AI.CREATE])
def test_corrective_plan_controls_require_create_access(get_admin, get_user, browser_failures, tier):
    from lagniappe.core.tools.ai.reporting.corrections import link_correction, save_correction

    suffix = _suffix()
    user = get_user(
        UserDefinition(
            name=f"Correction Access {suffix}",
            email=f"correction-access-{suffix}@example.test",
            ai_access=tier,
        ),
        creator=get_admin(),
    )
    owner = _owner(user)
    source = Entities.REPORT.create({
        "user": owner, "parent": owner, "origin": "api",
        "name": f"test-executed-external-plan-{suffix}",
        "status": "complete", "pending": False,
        "proposal": {"summary": "Completed external work", "actions": []},
        "result": {"status": "complete", "actions": []},
    })
    Entities.save(source)
    correction = Entities.REPORT.create({
        "user": owner, "parent": owner, "origin": "web",
        "name": f"test-cancelled-correction-{suffix}",
        "status": "cancelled", "pending": False,
    })
    link_correction(correction, source, owner)
    save_correction(correction, source)

    user.go(Report.for_entity(user, source))
    correction_button = user.page.get_by_role("button", name="Create corrective plan", exact=True)
    if tier is AI.CREATE:
        expect(correction_button).to_be_visible()
    else:
        expect(correction_button).to_have_count(0)
        path = f"/tools/reports/{source.urlsafe_key}/revise"
        with browser_failures.expect_http_error(user, status=403, path=path):
            response = browser_fetch(user, path, data={"feedback": "Change this plan"})
        assert response["status"] == 403

    user.go(Report.for_entity(user, correction))
    retry_path = f"/tools/reports/{correction.urlsafe_key}/retry-generation"
    retry_form = user.page.locator("[data-role='retry-generation-form']")
    if tier is AI.CREATE:
        expect(retry_form).to_be_visible()
    else:
        expect(retry_form).to_have_count(0)
        with browser_failures.expect_http_error(user, status=403, path=retry_path):
            response = browser_fetch(user, retry_path)
        assert response["status"] == 403
        persisted = Entities.fetch_one(correction.urlsafe_key, request=Fetch.direct())
        assert persisted.status == "cancelled"
        assert not persisted.pending and not persisted.deferred_job

    home = user.go(SitePages.HOME)
    user.locate(home.TOOL_REPORT_LIST_TOGGLE).click()
    report_list = user.locate(home.TOOL_REPORT_LIST)
    expect(report_list.get_by_role("link", name=correction.name)).to_be_visible()
    expect(report_list.locator(f'form[action="{retry_path}"]')).to_have_count(
        1 if tier is AI.CREATE else 0
    )

    if tier is AI.ASK:
        answer = _ask_answer_report(user)
        user.go(Report.for_entity(user, answer))
        expect(user.page.get_by_role("button", name="Revise Response", exact=True)).to_be_visible()


# @template home/tools.html::create_report
@pytest.mark.parametrize("cold_list", [False, True])
def test_create_tool_starts_pending_report(get_admin, get_user, cold_list):
    user = get_admin()
    home = user.go(SitePages.HOME)
    user.locate(home.TOOL_REPORT_LIST_TOGGLE).click()
    report_panel = user.locate(home.TOOL_REPORT_LIST)
    expect(report_panel).to_have_attribute("loaded", "")
    report_panel.locator("[data-role='report-filter'][data-filter='executed']").click()
    expect(report_panel.locator("[data-filter='active']")).to_have_attribute(
        "data-active", "false"
    )
    expect(
        report_panel.locator("[data-filter='executed'] input[type='radio']")
    ).to_be_checked()
    if cold_list:
        user.locate(home.TOOL_REPORT_LIST_TOGGLE).click()
        expect(report_panel).to_be_hidden()
        home = user.go(SitePages.HOME)
    instructions = (
        f"Create {_suffix()} a household inventory tracker with rooms, warranties, "
        "purchase dates, serial numbers, and replacement values"
    )

    user.locate(home.CREATE_TOOL_REPORT_TOGGLE).click()
    form = user.locate(home.CREATE_TOOL_REPORT_FORM)
    form.locator("textarea[name='instructions']").fill(instructions)

    with expect_successful_response(user.page, method="POST", path="/tools/ai") as created:
        form.get_by_role("button", name="Start").click()

    payload = created.value.json()
    operation = payload["operation"]
    assert isinstance(operation, str) and operation
    assert f'data-operation="{operation}"' in payload["html"]
    report_list = List(user.locate(home.TOOL_REPORT_LIST))
    report_name = f"{instructions[:80]}..."
    item = report_list.new_item(report_name, flash=False)
    expect(report_panel.locator("[data-filter='active']")).to_have_attribute(
        "data-active", "true"
    )
    expect(
        report_panel.locator("[data-filter='active'] input[type='radio']")
    ).to_be_checked()
    expect(item.locator("[data-role='report-stage']")).to_have_text("Proposal pending")
    expect(item).to_have_attribute("data-operation", operation)
    expect(item.locator("[data-role='deferred-phase']")).to_have_text(
        "Waiting to start"
    )
    expect(form).to_have_attribute("data-deferred-status", "false")
    expect(form).not_to_have_attribute("data-operation", re.compile(".+"))
    expect(form.locator("[data-role='deferred-progress']")).not_to_be_attached()

    report = Entities.fetch_one(item.get_attribute("data-key"), request=Fetch.direct())
    assert report.name == report_name
    assert report.instructions == instructions
    assert report.input_files == []
    assert report.status == "pending"
    assert report.pending is True


# @template home/tools.html::report_item
def test_lazy_report_list_reconciles_active_job_status(get_admin, get_user):
    user = get_admin()
    owner = _owner(user)
    suffix = _suffix()
    report = Entities.REPORT.create(
        {
            "parent": owner,
            "user": owner,
            "name": f"Recovering organize report {suffix}",
            "tool": "organize",
            "status": "pending",
            "pending": True,
            "summary": "Summarized 6 file(s).",
        }
    )
    job = Entities.DEFERRED_JOB.create(
        {
            "actor": owner,
            "job_type": DeferredJobType.REPORT_AI.value,
            "idempotency_key": f"recovering-report-{suffix}",
            "status": DeferredJobStatus.RETRY_WAIT.value,
            "dispatch_state": "dispatched",
            "status_revision": 4,
            "inputs": {},
            "client": {
                "source_widget": "CreateToolReport",
                "destination": "tools:ToolReportList",
            },
            "progress": {"phase": DeferredJobPhase.USING_TOOLS.value},
        }
    )
    report.deferred_job = {
        "key": job.urlsafe_key,
        "idempotency_key": job.idempotency_key,
    }
    Entities.save(job, report)

    home = user.go(SitePages.HOME)
    user.locate(home.TOOL_REPORT_LIST_TOGGLE).click()
    report_list = List(user.locate(home.TOOL_REPORT_LIST))
    assert report_list.is_loaded
    item = report_list.list.locator(f"li[data-key='{report.urlsafe_key}']")

    expect(item).to_be_visible()
    expect(item).to_contain_text("Summarized 6 file(s).")
    expect(item).to_have_attribute("data-operation-status", "retry_wait")
    expect(item).to_have_attribute("data-operation-phase", "using_tools")
    expect(item.locator("[data-role='deferred-phase']")).to_have_text(
        "Checking context. Taking longer than expected."
    )


# @template home/tools.html::create_report
def test_text_only_organize_plans_updates(get_admin, get_user):
    user = get_admin()
    home = user.go(SitePages.HOME)
    question = f"Rename the CLI task to CLI review {_suffix()}"

    user.locate(home.CREATE_TOOL_REPORT_TOGGLE).click()
    form = user.locate(home.CREATE_TOOL_REPORT_FORM)
    form.locator("textarea[name='instructions']").fill(question)

    with user.page.expect_response("**/tools/ai"):
        form.get_by_role("button", name="Start").click()

    report_list = List(user.locate(home.TOOL_REPORT_LIST))
    item = report_list.new_item(question, flash=False)
    expect(item.locator("[data-role='report-stage']")).to_have_text("Proposal pending")

    report = Entities.fetch_one(item.get_attribute("data-key"), request=Fetch.direct())
    assert report.instructions == question
    assert report.input_files == []


def test_organize_rejects_zero_byte_folder_placeholder(get_admin, get_user, browser_failures):
    user = get_admin()
    user.go(SitePages.HOME)

    with browser_failures.expect_http_error(
        user,
        status=422,
        path="/tools/ai",
    ):
        result = user.page.evaluate(
            """async () => {
                const body = new FormData();
                body.append("tool-files", new File([], "documents"));
                const response = await fetch("/tools/ai", {
                    method: "POST",
                    credentials: "include",
                    headers: {
                        "X-CSRFToken": document.getElementById("token")?.value,
                        "X-Lagniappe-Request": "true",
                    },
                    body,
                });
                return {status: response.status, text: await response.text()};
            }"""
        )

    assert result["status"] == 422
    assert "Only individual files are supported" in result["text"]


def _create_uploaded_report_item(user):
    home = user.go(SitePages.HOME)
    user.locate(home.CREATE_TOOL_REPORT_TOGGLE).click()
    form = user.locate(home.CREATE_TOOL_REPORT_FORM)
    expect(form).to_be_visible()
    form.locator("textarea[name='instructions']").fill("")
    Uploads.plain_text_file.set(form)

    with user.page.expect_response("**/tools/ai") as response_info:
        form.get_by_role("button", name="Start").click()

    report_list = List(user.locate(home.TOOL_REPORT_LIST))
    assert report_list.is_loaded
    key = re.search(r'data-key="([^"]+)"', response_info.value.json()["html"]).group(1)
    item = report_list.list.locator(f"li[data-key='{key}']")
    expect(item).to_be_visible()
    report = Entities.fetch_one(item.get_attribute("data-key"), request=Fetch.direct())
    return item, report


# @template home/tools.html::report_item
def test_report_list_snippets_are_plain_text_and_at_most_five_lines(get_admin, get_user):
    user = get_admin()
    markdown = (
        "**Prepared for review.** [Checklist](https://example.com/long-task-id)\n\n"
        "| Task | Count |\n| --- | --- |\n| Pens | 0 |\n\n"
        "Preserve &lt;original&gt; values. "
        + "Review the proposed conversions before executing this report. " * 30
    )
    prose = "A detailed proposal summary in ordinary prose. " * 40
    reports = []
    for summary in (markdown, prose):
        report, _, _ = _ready_report(user)
        report.summary = summary
        report.proposal = {**report.proposal, "summary": summary}
        Entities.save(report)
        reports.append(report)

    home = user.go(SitePages.HOME)
    user.locate(home.TOOL_REPORT_LIST_TOGGLE).click()
    report_list = user.locate(home.TOOL_REPORT_LIST)
    markdown_item = report_list.locator(f"li[data-key='{reports[0].urlsafe_key}']")
    markdown_snippet = markdown_item.locator("[data-role='report-snippet']")
    expect(markdown_snippet).to_contain_text(
        "Prepared for review. Checklist Task Count Pens 0 Preserve <original> values."
    )
    expect(markdown_snippet).not_to_contain_text("https://")
    expect(markdown_snippet).not_to_contain_text("**")
    expect(markdown_snippet).not_to_contain_text("|")
    expect(markdown_snippet.locator("a, table, original")).to_have_count(0)

    for width in (1280, 390):
        user.page.set_viewport_size({"width": width, "height": 900})
        user.page.evaluate("() => document.fonts.ready.then(() => true)")
        for report in reports:
            item = report_list.locator(f"li[data-key='{report.urlsafe_key}']")
            snippet = item.locator("[data-role='report-snippet']")
            expect(snippet).to_be_visible()
            size = snippet.evaluate(
                """element => ({
                    height: element.getBoundingClientRect().height,
                    lineHeight: parseFloat(getComputedStyle(element).lineHeight),
                    scrollHeight: element.scrollHeight,
                    width: element.clientWidth,
                    scrollWidth: element.scrollWidth,
                })"""
            )
            assert 4.9 <= size["height"] / size["lineHeight"] <= 5.1
            assert size["scrollHeight"] > size["height"]
            assert size["scrollWidth"] <= size["width"] + 1

    markdown_item.locator("[data-role='title']").click()
    expect(user.page).to_have_url(re.compile(f"/tools/reports/{reports[0].urlsafe_key}$"))
    expect(user.locate("[data-role='report-proposal']")).to_contain_text(markdown)
    saved = Entities.fetch_one(reports[0].urlsafe_key, request=Fetch.direct())
    assert saved.summary == markdown
    assert saved.proposal["summary"] == markdown


# @template home/tools.html::report_item
def test_report_list_item_delete_removes_report_only_file(get_admin, get_user):
    user = get_admin()
    item, report = _create_uploaded_report_item(user)

    finalized = report_uploads.finalize_report_upload_manifest(report, _owner(user))
    assert len(finalized) == 1
    uploaded_file = finalized[0]

    item.locator("[lp-delete]").click()
    modal = Modal(user.page)
    expect(modal.element).to_contain_text("Delete AI Report")

    with user.page.expect_response("**/tools/reports/*"):
        modal.delete()
    expect(item).not_to_be_attached()
    assert Entities.fetch_one(report.urlsafe_key, request=Fetch.root()) is None
    assert Entities.fetch_one(uploaded_file.urlsafe_key, request=Fetch.root()) is None


def test_report_detail_runs_ready_report(get_admin, get_user):
    user = get_admin()
    report, category_name, page_name = _ready_report(user)

    report_page = user.go(Report.for_entity(user, report))
    expect(report_page.execute_button).to_be_visible()
    expect(report_page.execute_button).to_have_attribute("data-kind", "success")
    action_summary = user.page.locator("[data-role='proposal-action-summary']")
    expect(action_summary).to_contain_text("3 proposed actions")
    expect(action_summary).to_contain_text("Create category: 1")
    expect(action_summary).to_contain_text("Create page: 1")
    expect(action_summary).to_contain_text("Suggest page deletion: 1")
    report_page.execute()

    expect(user.page.get_by_text("Work done.")).to_be_visible()
    expect(report_page.execute_button).not_to_be_visible()
    expect(user.page.get_by_role("link", name=category_name)).to_be_visible()
    saved_report = Entities.fetch_one(report.urlsafe_key, request=Fetch.direct())
    assert saved_report.status == "complete"
    created = {
        action["entity"]["kind"]: action["entity"]["id"]
        for action in saved_report.result["actions"]
        if "entity" in action
    }
    result_items = user.page.locator("[data-role='report-result'] > ul > li")
    created_page_item = result_items.filter(has_text="Created Page:")
    expect(created_page_item).to_have_count(1)
    page_link = created_page_item.get_by_role("link", name=page_name)
    expect(page_link).to_be_visible()
    expect(page_link).to_have_attribute("href", f"/pages/{created['page']}")
    json_panel = report_page.expand_json("Result JSON")
    expect(json_panel).to_contain_text('"status": "complete"')
    repeat_run = user.page.evaluate(
        """async (url) => {
            const response = await fetch(url, {
                method: "POST",
                credentials: "include",
                headers: {
                    "X-CSRFToken": document.querySelector("#token").value,
                    "X-Lagniappe-Request": "true",
                },
            });
            return {status: response.status, text: await response.text()};
        }""",
        f"/tools/reports/{report.urlsafe_key}/run",
    )
    assert repeat_run["status"] == 200
    assert (
        "Only ready or recoverable failed reports can be run" not in repeat_run["text"]
    )
    category = Entities.fetch_one(created["category"], request=Fetch.direct())
    page = Entities.fetch_one(created["page"], request=Fetch.direct())
    assert category.name == category_name
    assert page.name == page_name

    user.page.get_by_role("button", name=f"Delete {page_name}").click()
    modal = Modal(user.page)
    expect(modal.element.get_by_role("heading")).to_have_accessible_name("Delete Page")
    delete_button = modal.element.get_by_role("button", name=f"Delete {page_name}")
    expect(delete_button).to_have_attribute(
        "data-route",
        re.compile(rf"/pages/{re.escape(page.urlsafe_key)}/delete$"),
    )
    modal.element.get_by_role("button", name="Cancel").click()


# @template tools/report.html::proposal_details
def test_report_document_previews_are_plain_text_and_at_most_ten_lines(get_admin, get_user):
    user = get_admin()
    report, _, _ = _ready_report(user)
    prose = "Review the document before applying this plan. " * 100
    html = (
        "<p><strong>Hotel details.</strong> Preserve &lt;original&gt; values.</p>"
        f"<p>{prose}</p><p>End of hotel document.</p>"
    )
    markdown = f"**Flight details.** Preserve &lt;original&gt; values.\n\n{prose}\n\nEnd of flight document."
    proposal = deepcopy(report.proposal)
    proposal["actions"][1]["data"]["document"] = html
    proposal["actions"].append({
        "id": "append",
        "type": "append_page_document",
        "display_label": "Add flight details",
        "depends_on": ["page"],
        "data": {"page_action": "page", "document_markdown": markdown},
    })
    report.proposal = proposal
    Entities.save(report)

    report_page = user.go(Report.for_entity(user, report))
    documents = report_page.proposal_actions.locator("[data-role='proposal-document']")
    expect(documents).to_have_count(2)
    for width in (1280, 390):
        user.page.set_viewport_size({"width": width, "height": 900})
        user.page.evaluate("() => document.fonts.ready.then(() => true)")
        for title, ending in (
            ("Hotel details.", "End of hotel document."),
            ("Flight details.", "End of flight document."),
        ):
            document = documents.filter(has_text=title)
            preview = document.locator("[data-role='proposal-document-preview']")
            full = document.locator("[data-role='proposal-document-full']")
            expect(preview).to_be_visible()
            expect(preview).to_contain_text(f"{title} Preserve <original> values.")
            expect(preview).not_to_contain_text("<p>")
            expect(preview).not_to_contain_text("**")
            expect(document.locator("p, strong, original")).to_have_count(0)
            expect(full).not_to_be_visible()
            size = preview.evaluate(
                """element => ({
                    height: element.getBoundingClientRect().height,
                    lineHeight: parseFloat(getComputedStyle(element).lineHeight),
                    scrollHeight: element.scrollHeight,
                    width: element.clientWidth,
                    scrollWidth: element.scrollWidth,
                })"""
            )
            assert 9.9 <= size["height"] / size["lineHeight"] <= 10.1
            assert size["scrollHeight"] > size["height"]
            assert size["scrollWidth"] <= size["width"] + 1
            document.get_by_text("Show full text", exact=True).click()
            expect(preview).not_to_be_visible()
            expect(full).to_be_visible()
            expect(full).to_contain_text(ending)
            document.get_by_text("Show less", exact=True).click()
            expect(preview).to_be_visible()
            expect(full).not_to_be_visible()

    saved = Entities.fetch_one(report.urlsafe_key, request=Fetch.direct())
    assert saved.proposal == proposal


# @template tools/report.html::proposal_details
def test_report_detail_shows_proposed_submission_values(get_admin, get_user):
    user = get_admin()
    report = _submission_preview_report(user)

    report_page = user.go(Report.for_entity(user, report))

    expect(report_page.proposal_actions).to_have_count(1)
    expect(report_page.proposal_actions).to_contain_text("Submission: created")
    expect(report_page.proposal_actions).to_contain_text("Contact Status: Active")
    expect(
        report_page.proposal_actions.locator("[data-role=proposal-detail]").filter(
            has_text="Submission: created"
        )
    ).to_have_class(re.compile(r"\bbasis-full\b"))


def test_email_report_detail_collapses_message_behind_subject_and_sender(get_admin, get_user):
    user = get_admin()
    owner = _owner(user)
    subject = f"Fwd: invoice confirmation {_suffix()}"
    body = "Confirmation number: INV-2048"
    report = Entities.REPORT.create(
        {
            "parent": owner,
            "user": owner,
            "name": f"Email: {subject}",
            "tool": "organize",
            "origin": "email",
            "inbound_manifest": {
                "subject": subject,
                "body": body,
                "tool": "organize",
                "requested_tool": "ai",
                "resolved_tool": "organize",
                "alias": "ai@inbound.example.com",
            },
            "status": "failed",
            "pending": False,
            "error": "Test report status.",
        }
    )
    Entities.save(report)

    user.go(Report.for_entity(user, report))
    submission = user.page.locator("[data-role='email-submission']")
    summary = submission.locator("[data-role='email-submission-summary']")

    expect(summary).to_contain_text(subject)
    expect(summary).to_contain_text(f"From {user.email}")
    expect(submission.get_by_text(body, exact=True)).not_to_be_visible()

    summary.click()

    expect(submission.get_by_text(body, exact=True)).to_be_visible()
    expect(submission.locator("[data-role='email-route']")).to_have_text(
        "AI / Organize"
    )


def test_failed_report_detail_offers_retry_and_preserves_completed_work(get_admin, get_user):
    user = get_admin()
    report, project = _recoverable_failed_report(user)

    user.go(Report.for_entity(user, report))

    run_form = user.page.locator("[data-role='retry-report-form']")
    error = run_form.locator("[data-role='error']")
    expect(error).to_be_visible()
    expect(error).to_have_text("Injected action failure.")
    expect(user.page.get_by_role("button", name="Retry Proposal")).to_be_visible()
    assert (
        error.bounding_box()["y"]
        < user.page.get_by_role("button", name="Retry Proposal").bounding_box()["y"]
    )
    expect(user.page.get_by_role("button", name="Undo Completed Actions")).to_have_count(0)
    assert Entities.fetch_one(project.urlsafe_key, request=Fetch.root()) is not None


def test_ask_report_detail_shows_answer_without_duplicate_proposal(get_admin, get_user):
    user = get_admin()
    report = _ask_answer_report(user)

    report_page = user.go(Report.for_entity(user, report))

    expect(report_page.title_element).to_have_text(report.name)
    expect(user.page.get_by_role("heading", name="Answer")).to_be_visible()
    expect(user.page.get_by_role("heading", name="Status")).not_to_be_visible()
    expect(user.page.get_by_role("heading", name="Proposal")).not_to_be_visible()
    expect(
        user.page.get_by_role("heading", name="Suggested Actions")
    ).not_to_be_visible()
    expect(user.page.get_by_role("button", name="Revise Response")).to_be_visible()
    answer = report_page.answer
    expect(answer.get_by_role("link", name="Dance-Punk")).to_have_attribute(
        "href", "/tasks/dance-punk"
    )
    expect(answer.locator("script")).not_to_be_attached()
    expect(report_page.execute_button).not_to_be_visible()


def test_report_revision_requires_saved_response_and_allows_corrections(
    get_admin, get_user, browser_failures
):
    user = get_admin()
    owner = _owner(user)

    for tool in ("ask", "organize", "create"):
        suffix = _suffix()
        report = Entities.REPORT.create(
            {
                "parent": owner,
                "user": owner,
                "name": f"test-{tool}-revision-state-{suffix}",
                "tool": tool,
                "status": "ready",
                "pending": False,
                "proposal": {
                    "summary": f"Ready {tool} response.",
                    "actions": [
                        {
                            "id": "review",
                            "type": "needs_review",
                            "display_label": "Review response",
                            "data": {},
                        }
                    ],
                },
            }
        )
        Entities.save(report)

        user.go(Report.for_entity(user, report))
        button_name = "Revise Plan"
        expect(user.page.get_by_role("button", name=button_name)).to_be_visible()

        report.status = "complete"
        Entities.save(report)
        user.page.reload()
        expect(user.page.get_by_role("button", name=button_name)).not_to_be_attached()

        revise_path = f"/tools/reports/{report.urlsafe_key}/revise"
        with browser_failures.expect_http_error(
            user,
            status=422,
            path=revise_path,
        ):
            response = user.page.evaluate(
                """async (url) => {
                    const response = await fetch(url, {
                        method: "POST",
                        credentials: "include",
                        headers: {
                            "Content-Type": "application/x-www-form-urlencoded",
                            "X-CSRFToken": document.querySelector("#token").value,
                            "X-Lagniappe-Request": "true",
                        },
                        body: new URLSearchParams({feedback: "Change the response."}),
                    });
                    return {status: response.status, text: await response.text()};
                }""",
                revise_path,
            )
        assert response["status"] == 422
        assert "Only reports with saved responses can be revised" in response["text"]

        report.result = {"status": "complete", "actions": [{"id": "review", "type": "needs_review", "status": "complete"}]}
        Entities.save(report)
        user.page.reload()
        expect(user.page.get_by_role("button", name=button_name, exact=True)).not_to_be_attached()
        expect(user.page.get_by_role("button", name="Create corrective plan", exact=True)).to_be_visible()
        expect(user.page.get_by_text("Creates a new linked plan for additional changes.", exact=False)).to_be_visible()



# @template tools/report.html::proposal_action_item
def test_report_detail_shows_review_only_proposal_without_execute(get_admin, get_user):
    user = get_admin()
    report = _needs_review_report(user)

    report_page = user.go(Report.for_entity(user, report))

    expect(report_page.proposal_actions).to_have_count(1)
    expect(report_page.proposal_actions).to_contain_text(
        "Needs Review: Organization plan"
    )
    expect(report_page.proposal_actions).to_contain_text(
        "could not be made safe automatically"
    )
    expect(
        report_page.proposal_actions.locator("[data-role='skip-action']")
    ).to_have_count(0)
    expect(report_page.execute_button).not_to_be_visible()
    expect(user.page.get_by_role("button", name="Revise Plan")).to_be_visible()


def test_create_report_detail_shows_revision_and_manual_execution(get_admin, get_user):
    user = get_admin()
    report = _create_ready_report(user)

    report_page = user.go(Report.for_entity(user, report))

    expect(report_page.title_element).to_have_text(report.name)
    expect(user.page.get_by_role("heading", name="Proposal")).to_be_visible()
    expect(user.page.get_by_role("button", name="Revise Plan")).to_be_visible()
    expect(report_page.execute_button).to_be_visible()
    actions = report_page.proposal_actions
    expect(actions).to_have_count(1)
    expect(actions.nth(0).locator("[data-role='skip-action']")).to_be_visible()
    proposal_json = report_page.expand_json("Proposal JSON")
    expect(proposal_json).to_contain_text('"type": "create_page"')


def test_organize_report_detail_submits_revision(
    get_admin, get_user,
):
    user = get_admin()
    report, _category_name, _page_name = _ready_report(user)

    user.go(Report.for_entity(user, report))
    expect(
        user.page.get_by_text("Create a category and page.", exact=True)
    ).to_be_visible()

    user.page.locator("#report-feedback").fill("Use a review step instead.")
    with user.page.expect_response(
        f"**/tools/reports/{report.urlsafe_key}/revise"
    ) as revision_info:
        user.page.get_by_role("button", name="Revise Plan").click()

    revision_response = revision_info.value
    assert revision_response.ok
    revision_payload = revision_response.json()
    assert revision_payload["deferred"] is True
    operation = revision_payload["operation"]
    assert isinstance(operation, str) and operation
    report_view = user.locate(Report.VIEW)
    expect(report_view).to_have_attribute("data-pending", "true")
    expect(report_view).to_have_attribute("data-operation", operation)

    saved = Entities.fetch_one(report.urlsafe_key, request=Fetch.direct())
    job = Entities.fetch_one(operation, request=Fetch.direct())
    assert saved.deferred_job["key"] == operation
    assert job.parameters["feedback"] == "Use a review step instead."
    assert job.parameters["mode"] == "revise"


def test_report_detail_skips_action_dependencies(get_admin, get_user):
    user = get_admin()
    report = _dependency_report(user)

    report_page = user.go(Report.for_entity(user, report))
    actions = report_page.proposal_actions
    expect(actions).to_have_count(2)
    expect(actions.nth(0)).not_to_contain_text("create_category")
    expect(actions.nth(0)).not_to_contain_text("create_page")
    first_toggle = actions.nth(0).locator("[data-role='skip-action']")
    expect(first_toggle).to_have_attribute("data-kind", "delete")
    expect(first_toggle).to_have_attribute("class", re.compile("action-icon-button"))
    expect(first_toggle).to_have_attribute("class", re.compile("opacity-100"))

    with user.page.expect_response("**/tools/reports/*/actions/2/skip"):
        first_toggle.click()

    expect(actions.nth(0)).to_have_attribute("data-skipped", "true")
    expect(actions.nth(1)).to_have_attribute("data-skipped", "false")
    expect(actions.nth(0).locator("[data-role='skipped-label']")).to_have_attribute(
        "data-visible", "true"
    )
    expect(actions.nth(0).locator("[data-role='skip-action']")).to_have_attribute(
        "title", "Restore action"
    )
    expect(first_toggle).to_have_attribute("data-kind", "reset")

    saved_report = Entities.fetch_one(report.urlsafe_key, request=Fetch.direct())
    assert [action.get("skip") for action in saved_report.proposal["actions"]] == [
        True,
        True,
        None,
    ]

    with user.page.expect_response("**/tools/reports/*/actions/2/skip"):
        actions.nth(0).locator("[data-role='skip-action']").click()

    expect(actions.nth(0)).to_have_attribute("data-skipped", "false")
    expect(actions.nth(0).locator("[data-role='skipped-label']")).to_have_attribute(
        "data-visible", "false"
    )
    expect(actions.nth(0).locator("[data-role='skip-action']")).to_have_attribute(
        "title", "Skip action"
    )
    expect(first_toggle).to_have_attribute("data-kind", "delete")

    saved_report = Entities.fetch_one(report.urlsafe_key, request=Fetch.direct())
    assert [action.get("skip") for action in saved_report.proposal["actions"]] == [
        None,
        None,
        None,
    ]


def test_report_adds_schema_fields_persists_all_task_values_and_completes(get_admin, get_user):
    user = get_admin()
    report, _page_form, page = _schema_section_report(user)
    form = Entities.FORM.create(
        {
            "name": f"test-task-details-{_suffix()}",
            "form-type": "task",
            "schema": [
                {
                    "id": "textarea-notes",
                    "type": "textarea",
                    "title": "Implementation Notes",
                }
            ],
        }
    )
    task = Entities.TASK.create(
        {
            "name": f"test-optional-ask-{_suffix()}",
            "page": page,
            "form": form,
            "submission": {"textarea-notes": "Previous notes"},
        }
    )
    expected = {
        "textarea-notes": "Problem: saving was required. Solution: answer first.",
        "textarea-acceptance": "Save only on request.",
        "textarea-verification": "Checked live retrieval.",
        "input-commit": "abc123",
    }
    report.proposal = {
        "summary": "Record details and complete the task",
        "confidence": 1,
        "actions": [
            {
                "id": "schema",
                "type": "update_form_schema",
                "data": {
                    "form": form.urlsafe_key,
                    "operations": [
                        {
                            "op": "add_field",
                            "field": {
                                "id": field_id,
                                "type": field_id.split("-", 1)[0],
                                "title": field_id,
                                **(
                                    {"input": "text"}
                                    if field_id.startswith("input-")
                                    else {}
                                ),
                            },
                        }
                        for field_id in list(expected)[1:]
                    ],
                },
            },
            {
                "id": "done",
                "type": "complete_task",
                "depends_on": ["schema"],
                "data": {"task": task.urlsafe_key},
            },
        ],
    }
    report.proposal["actions"].pop()  # Publish schema changes before planning answer patches.
    Entities.save(form, task, report)
    report.proposal = prepare_schema_updates(report.proposal, _owner(user))
    Entities.save(report)

    report_page = user.go(Report.for_entity(user, report))
    report_page.execute(timeout=60_000)
    expect(user.page.get_by_text("Work done.")).to_be_visible()

    from lagniappe.core.tools.ai.reporting.entity_updates import prepare_entity_updates
    report = Entities.REPORT.create({
        "user": _owner(user), "name": "Complete reviewed task details", "status": "ready", "pending": False,
        "proposal": {"summary": "Save the exact answers and complete the task", "confidence": 1, "actions": [
            {"id": "details", "type": "update_task", "data": {"entity": task.urlsafe_key, "changes": {"submission": expected}}},
            {"id": "done", "type": "complete_task", "depends_on": ["details"], "data": {"task": task.urlsafe_key}},
        ]},
    })
    report.proposal = prepare_entity_updates(report.proposal, _owner(user))
    Entities.save(report)
    report_page = user.go(Report.for_entity(user, report))
    report_page.execute(timeout=60_000)
    expect(user.page.get_by_text("Work done.")).to_be_visible()

    saved = Entities.fetch_one(task.urlsafe_key, request=Fetch.direct())
    receipt = Entities.fetch_one(report.urlsafe_key, request=Fetch.direct()).result
    assert saved.completed is True
    assert saved.submission == expected
    assert len(saved.form.schema) == 4
    assert [action["status"] for action in receipt["actions"]] == ["complete"] * 2
    expect(report_page.result).to_contain_text("Completed Task:")


# @template tools/report.html::proposal_action_item
@pytest.mark.parametrize("origin", ["api", "web"])
def test_stale_schema_plan_keeps_review_and_explains_recovery(get_admin, get_user, browser_failures, origin):
    user = get_admin()
    report, form, page = _schema_section_report(user)
    report.origin = origin
    report.proposal["actions"][0]["data"]["operations"].append(
        {"op": "update_field", "schema_id": "input-note", "patch": {"input": "number"}}
    )
    data = report.proposal["actions"][0]["data"]
    with app.test_request_context("/"):
        preview = execute_preview_form_schema_update({"id": form.urlsafe_key, "operations": data["operations"]}, _owner(user))
    data["scope_fingerprint"] = preview["scope_fingerprint"]
    report.proposal = prepare_schema_updates(report.proposal, _owner(user))
    prepare_schema_updates(report.proposal, _owner(user), verify=True)
    reviewed_proposal = deepcopy(report.proposal)
    original_schema = deepcopy(form.schema)
    Entities.save(report)

    # A saved answer changes after review, before the user approves the plan.
    edited_submission = {**page.submission, "input-note": "New answer after review"}
    page.submission = edited_submission
    Entities.save(page)
    assert Entities.fetch_one(page.urlsafe_key, request=Fetch.direct()).submission == edited_submission

    report_page = user.go(Report.for_entity(user, report))
    run_form = user.page.locator("[data-role='run-report-form']")
    error = run_form.get_by_role("alert")
    expect(error).to_be_hidden()
    path = f"/tools/reports/{report.urlsafe_key}/run"
    with browser_failures.expect_http_error(user, status=422, path=path):
        # Headers can arrive before the body and Chromium's HTTP-error event.
        # Keep the intentional failure scope open through both boundaries.
        with user.page.expect_event(
            "console",
            predicate=lambda message: (
                message.type == "error"
                and "status of 422 " in message.text
                and message.location.get("url", "").split("?", 1)[0].endswith(path)
            ),
            timeout=35_000,
        ):
            with user.page.expect_response(
                lambda response: response.url.endswith(path) and response.request.method == "POST",
                timeout=35_000,
            ) as response:
                report_page.execute_button.click()
            assert response.value.status == 422
            response.value.finished()
        expect(error).to_be_visible()

    recovery = (
        "Ask the assistant that created it to refresh this same plan, then review the updated conversions."
        if origin == "api"
        else "Use Revise Plan to refresh it, then review the updated conversions."
    )
    expect(error).to_have_text(
        "This plan needs another review because the form or saved answers changed. "
        "Execution hasn't started. " + recovery
    )
    expect(error).to_be_visible()
    expect(report_page.execute_button).to_be_enabled()
    expect(report_page.proposal_actions).to_have_count(2)
    for index in range(2):
        expect(report_page.proposal_actions.nth(index)).to_have_attribute("data-skipped", "false")
    expect(user.page.get_by_role("button", name="Revise Plan", exact=True)).to_have_count(0 if origin == "api" else 1)

    # The live error has breathing room above it and before Execute Proposal.
    gaps = run_form.evaluate("""form => {
        const error = form.querySelector('[role="alert"]').getBoundingClientRect();
        const previous = form.previousElementSibling.getBoundingClientRect();
        const button = form.querySelector('button[type="submit"]').getBoundingClientRect();
        return [error.top - previous.bottom, button.top - error.bottom];
    }""")
    assert all(gap >= 16 for gap in gaps), gaps

    saved_report = Entities.fetch_one(report.urlsafe_key, request=Fetch.direct())
    assert saved_report.status == "ready"
    assert saved_report.proposal == reviewed_proposal
    assert not saved_report.result
    assert not saved_report.deferred_job
    assert Entities.fetch_one(form.urlsafe_key, request=Fetch.direct()).schema == original_schema
    assert Entities.fetch_one(page.urlsafe_key, request=Fetch.direct()).submission == edited_submission


def test_report_detail_reviews_schema_action_without_id(get_admin, get_user):
    user = get_admin()
    report, form, page = _schema_section_report(user)
    schema_action = report.proposal["actions"][0]
    schema_action.pop("id")
    report.proposal["actions"] = [
        {"id": "2", "type": "needs_review", "data": {"note": "Unrelated review"}},
        schema_action,
    ]
    reviewed_proposal = deepcopy(report.proposal)
    original_schema = deepcopy(form.schema)
    Entities.save(report)

    user.go(Report.for_entity(user, report))
    impact = user.page.locator("[data-role='schema-impact-action']")
    expect(impact).to_have_count(1)
    expect(impact).to_have_attribute("data-schema-action-index", "2")
    expect(impact.get_by_role("link", name=form.name, exact=True)).to_be_visible()
    expect(impact).to_contain_text("Add choice: Paid")
    assert Entities.fetch_one(report.urlsafe_key, request=Fetch.direct()).proposal == reviewed_proposal
    assert Entities.fetch_one(form.urlsafe_key, request=Fetch.direct()).schema == original_schema
    assert Entities.fetch_one(page.urlsafe_key, request=Fetch.direct()).submission["input-note"] == "unpaid"


# @template tools/report.html::proposal_action_item
def test_report_detail_skips_schema_section_and_dependent_submission_updates(get_admin, get_user):
    user = get_admin()
    report, form, page = _schema_section_report(user)
    report.proposal["actions"][0]["data"]["operations"].append(
        {"op": "update_field", "schema_id": "input-note", "patch": {"input": "number"}}
    )
    data = report.proposal["actions"][0]["data"]
    with app.test_request_context("/"):
        preview = execute_preview_form_schema_update({"id": form.urlsafe_key, "operations": data["operations"]}, _owner(user))
    data["scope_fingerprint"] = preview["scope_fingerprint"]
    report.proposal = prepare_schema_updates(report.proposal, _owner(user))
    Entities.save(report)

    report_page = user.go(Report.for_entity(user, report))
    expect(user.page.get_by_role("heading", name="Schema Updates")).to_be_visible()
    actions = report_page.proposal_actions
    expect(actions).to_have_count(2)
    schema_action = actions.nth(0)
    update_action = actions.nth(1)
    expect(schema_action).to_have_attribute("data-skip-dependencies", "true")
    expect(update_action).to_contain_text("Mark invoice note paid")
    impact = user.page.locator("[data-role='schema-impact-action']")
    details = impact.locator("[data-role='schema-impact-details']")
    skipped_note = impact.locator("[data-role='schema-impact-skipped']")
    expect(details).to_be_visible()
    expect(details.get_by_role("link", name=page.name, exact=True)).to_be_visible()
    expect(skipped_note).to_be_hidden()

    with expect_successful_response(
        user.page, method="POST", path=f"/tools/reports/{report.urlsafe_key}/actions/1/skip"
    ):
        schema_action.locator("[data-role='skip-action']").click()

    expect(schema_action).to_have_attribute("data-skipped", "true")
    expect(update_action).to_have_attribute("data-skipped", "true")
    expect(details).to_be_hidden()
    expect(skipped_note).to_have_text(
        "Skipped — the form and saved submissions will stay unchanged."
    )
    expect(skipped_note).to_be_visible()
    saved_report = Entities.fetch_one(report.urlsafe_key, request=Fetch.direct())
    assert [action.get("skip") for action in saved_report.proposal["actions"]] == [
        True,
        True,
    ]

    report_page = user.go(Report.for_entity(user, report))
    expect(details).to_be_hidden()
    expect(skipped_note).to_be_visible()
    with expect_successful_response(
        user.page, method="POST", path=f"/tools/reports/{report.urlsafe_key}/actions/1/skip"
    ):
        schema_action.locator("[data-role='skip-action']").click()
    expect(details).to_be_visible()
    expect(skipped_note).to_be_hidden()
    expect(update_action).to_have_attribute("data-skipped", "false")
    with expect_successful_response(
        user.page, method="POST", path=f"/tools/reports/{report.urlsafe_key}/actions/1/skip"
    ):
        schema_action.locator("[data-role='skip-action']").click()
    expect(details).to_be_hidden()

    report_page.execute()

    expect(user.page.get_by_text("Work done.")).to_be_visible()
    updated = report_page.result.locator("[data-role='submission-update-target']")
    expect(updated).to_have_count(0)

    saved_report = Entities.fetch_one(report.urlsafe_key, request=Fetch.direct())
    saved_page = Entities.fetch_one(page.urlsafe_key, request=Fetch.direct())
    saved_form = Entities.fetch_one(form.urlsafe_key, request=Fetch.direct())
    assert [action["status"] for action in saved_report.result["actions"]] == [
        "skipped",
        "skipped",
    ]
    assert saved_page.submission["input-note"] == "unpaid"
    note_field = next(field for field in saved_form.schema if field["id"] == "input-note")
    assert note_field["type"] == "input" and note_field["input"] == "text"
    status_field = next(
        field for field in saved_form.schema if field["id"] == "select-status"
    )
    assert {"value": "paid", "label": "Paid"} not in status_field["options"]


# @template home/tools.html::report_item
@pytest.mark.parametrize("malformed", [False, True])
def test_incompatible_reports_render_and_delete_without_touching_workspace(get_admin, get_user, malformed):
    user = get_admin()
    _item, report = _create_uploaded_report_item(user)
    file = report_uploads.finalize_report_upload_manifest(report, _owner(user))[0]
    page = Entities.fetch_one(_owner(user).page.urlsafe_key, request=Fetch.nested(because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION))
    # Keep the file in the workspace independently of its report ownership.
    file.page = page
    Entities.save(file)
    if malformed:
        report.proposal = ["unrecognized"]
        report.result = "bad"
        report.deferred_job = ["bad"]
    else:
        report.db.pop("format_version", None)
    Entities.save(report)
    home = user.go(SitePages.HOME)
    item = home.report_list.locator(f"li[data-key='{report.urlsafe_key}']")
    expect(item).to_contain_text("this plan is no longer available")
    expect(item).not_to_have_attribute("data-operation", re.compile(".+"))
    item.locator("[data-role='title']").click()
    expect(user.page.get_by_text("this plan is no longer available", exact=True)).to_be_visible()
    expect(user.page.get_by_role("button", name="Execute Proposal")).to_have_count(0)
    result = browser_fetch(user, f"/tools/reports/{report.urlsafe_key}", method="DELETE")
    assert result["status"] == 200
    assert Entities.fetch_one(report.urlsafe_key, request=Fetch.root()) is None
    assert Entities.fetch_one(file.urlsafe_key, request=Fetch.root()) is not None


# @template home/tools.html::generation_controls
@pytest.mark.parametrize("revision", [False, True])
def test_cancel_report_generation_restores_terminal_view(get_admin, get_user, revision):
    user = get_admin()
    owner = _owner(user)
    report = Entities.REPORT.create({
        "parent": owner, "user": owner, "name": f"Cancel generation {_suffix()}",
        "instructions": "Review my tasks", "status": "revising" if revision else "pending",
        "pending": True,
        "proposal": {"summary": "Original saved response", "actions": []} if revision else None,
    })
    job = Entities.DEFERRED_JOB.create({
        "actor": owner, "job_type": DeferredJobType.REPORT_AI.value,
        "idempotency_key": f"cancel-generation-{_suffix()}",
        "inputs": {"report": {"id": report.urlsafe_key, "kind": "report"}},
        "parameters": {"mode": "revise"} if revision else {},
        "status": "running", "dispatch_state": "dispatched",
        "client": {"key": report.urlsafe_key, "destination": "tools:ToolReportList"},
    })
    report.deferred_job = {"key": job.urlsafe_key, "idempotency_key": job.idempotency_key}
    Entities.save(report, job)
    other_tab = None
    retry_job = None
    try:
        user.go(Report.for_entity(user, report))
        other_tab = user.page.context.new_page()
        other_tab.goto(user.page.url)
        expect(other_tab.locator(Report.VIEW)).to_have_attribute("data-pending", "true")
        user.page.get_by_role("button", name="Cancel", exact=True).click()
        view = user.locate(Report.VIEW)
        expect(view).to_have_attribute("data-pending", "false")
        expect(view).to_have_attribute("data-status", "complete" if revision else "cancelled")
        expect(view.get_by_role("button", name="Cancel", exact=True)).to_have_count(0)
        if revision:
            expect(view).to_contain_text("Original saved response")
        else:
            expect(view.get_by_role("button", name="Retry generation", exact=True)).to_be_visible()
        expect(other_tab.locator(Report.VIEW)).to_have_attribute("data-pending", "false")
        user.page.reload()
        expect(user.locate(Report.VIEW)).to_have_attribute("data-pending", "false")
        persisted_job = Entities.fetch_one(job.urlsafe_key, request=Fetch.direct())
        assert persisted_job.status == "cancelled"
        assert persisted_job.dispatch_state == "complete"
        assert persisted_job.lease_token is None
        if not revision:
            user.page.get_by_role("button", name="Retry generation", exact=True).click()
            expect(user.locate(Report.VIEW)).to_have_attribute("data-pending", "true")
            retried = Entities.fetch_one(report.urlsafe_key, request=Fetch.direct())
            retry_job = Entities.fetch_one(retried.deferred_job["key"], request=Fetch.direct())
            assert retry_job.key != job.key
    finally:
        if other_tab:
            other_tab.close()
        if retry_job:
            from lagniappe.core.tools.deferred_jobs.service import DeferredJobs
            DeferredJobs.cancel(retry_job)
            Entities.delete(retry_job)
        Entities.delete(report, job)


def _delete_direct(*keys):
    for key in keys:
        if not key:
            continue
        saved = Entities.fetch_one(key, request=Fetch.direct())
        if saved is not None:
            Entities.delete(saved)


# @template tools/report.html::report_toggles
# @template tools/report.html::mobile_nav
def test_report_detail_tabs_memory_and_post_execute_result(get_admin):
    user = get_admin()
    owner = _owner(user)
    suffix = _suffix()
    three_tab_report = Entities.REPORT.create(
        {
            "parent": owner,
            "user": owner,
            "name": f"Tabbed Plan {suffix}",
            "tool": "create",
            "status": "complete",
            "pending": False,
            "summary": "Completed plan with answer and result.",
            "proposal": {
                "summary": "Create a follow-up task.",
                "confidence": 1,
                "answer_html": f"<p>Tabbed answer {suffix}.</p>",
                "actions": [
                    {
                        "id": "task",
                        "type": "create_task",
                        "display_label": f"Follow up {suffix}",
                        "data": {
                            "name": f"Follow up {suffix}",
                            "page": owner.page.urlsafe_key,
                        },
                    }
                ],
            },
            "result": {
                "ledger_version": report_ledger.REPORT_LEDGER_VERSION,
                "status": "complete",
                "actions": [
                    {
                        "id": "task",
                        "type": "create_task",
                        "status": "complete",
                        "note": "Completed follow up.",
                    }
                ],
            },
        }
    )
    Entities.save(three_tab_report)

    ready_report, task_name = _personal_task_report(user)
    ready_proposal = deepcopy(ready_report.proposal)
    ready_proposal["answer_html"] = f"<p>Pre-execution answer {suffix}.</p>"
    ready_report.proposal = ready_proposal
    Entities.save(ready_report)
    created_task_key = None

    try:
        # Desktop tab switching and persistence across reload.
        report_page = user.go(Report.for_entity(user, three_tab_report))
        expect(user.locate(Report.RESULT_TAB)).to_be_visible()
        expect(user.locate(Report.PLAN_TAB)).to_be_hidden()
        expect(user.locate(Report.ANSWER_TAB)).to_be_hidden()

        report_page.open_tab("plan")
        expect(user.locate(Report.PLAN_TAB)).to_be_visible()
        expect(user.locate(Report.RESULT_TAB)).to_be_hidden()
        expect(user.locate(Report.ANSWER_TAB)).to_be_hidden()

        user.page.reload()
        report_page.initialize_view()
        expect(user.locate(Report.PLAN_TAB)).to_be_visible()
        expect(user.locate(Report.RESULT_TAB)).to_be_hidden()

        report_page.open_tab("answer")
        expect(user.locate(Report.ANSWER_TAB)).to_be_visible()
        expect(user.locate(Report.ANSWER)).to_contain_text(f"Tabbed answer {suffix}.")
        expect(user.locate(Report.PLAN_TAB)).to_be_hidden()

        user.page.reload()
        report_page.initialize_view()
        expect(user.locate(Report.ANSWER_TAB)).to_be_visible()

        # Mobile flipper switches tabs and persists selected tab across reload.
        user.mobile = True
        mobile_nav = MobileNav(user)
        expect(mobile_nav.nav).to_be_visible()
        mobile_nav.select_section("result")
        expect(user.locate(Report.RESULT_TAB)).to_be_visible()
        expect(user.locate(Report.ANSWER_TAB)).to_be_hidden()
        expect(user.page.get_by_text("Work done.", exact=True)).to_be_visible()

        user.page.reload()
        report_page.initialize_view()
        expect(user.locate(Report.RESULT_TAB)).to_be_visible()
        expect(user.locate(Report.ANSWER_TAB)).to_be_hidden()

        mobile_nav.select_section("plan")
        expect(user.locate(Report.PLAN_TAB)).to_be_visible()
        user.mobile = False

        # Executing a ready proposal automatically lands on the Result tab.
        ready_page = user.go(Report.for_entity(user, ready_report))
        expect(user.locate(Report.PLAN_TAB)).to_be_visible()
        expect(user.locate(Report.ANSWER_TAB)).to_be_hidden()

        ready_page.open_tab("answer")
        expect(user.locate(Report.ANSWER_TAB)).to_be_visible()
        user.page.reload()
        ready_page.initialize_view()
        expect(user.locate(Report.ANSWER_TAB)).to_be_visible()

        ready_page.open_tab("plan")
        expect(ready_page.execute_button).to_be_visible()
        ready_page.execute()

        expect(user.locate(Report.VIEW)).to_have_attribute("data-default-tab", "result")
        expect(user.locate(Report.RESULT_TAB)).to_be_visible()
        expect(user.page.get_by_text("Work done.", exact=True)).to_be_visible()
        expect(user.locate(Report.PLAN_TAB)).to_be_hidden()
        expect(user.locate(Report.ANSWER_TAB)).to_be_hidden()

        saved_ready = Entities.fetch_one(ready_report.key, request=Fetch.direct())
        created_task_key = next(
            (
                action["entity"]["id"]
                for action in (saved_ready.result or {}).get("actions", [])
                if action.get("entity", {}).get("kind") == "task"
            ),
            None,
        )
        assert created_task_key is not None
        assert Entities.fetch_one(created_task_key, request=Fetch.direct()).name == task_name
    finally:
        user.mobile = False
        _delete_direct(created_task_key, three_tab_report.key, ready_report.key)


# @template menus.html::title
# @template menus.html::report_action
# @template menus.html::delete
def test_report_plan_actions_rename_and_delete_redirects(get_admin):
    user = get_admin()
    owner = _owner(user)
    suffix = _suffix()
    home_report = _needs_review_report(user)
    original_name = home_report.name

    automation = Entities.AUTOMATION.create(
        user=owner,
        name=f"Report Redirect Automation {suffix}",
        prompt="Summarize notes.",
        trigger="manual",
        execution_mode="answer_only",
        delivery={"notify": False, "email_self": False, "skip_if_empty": False},
        enabled=True,
    )
    Entities.save(automation)
    automation_report = Entities.REPORT.create(
        {
            "parent": automation,
            "user": owner,
            "name": f"Automation Run {suffix}",
            "instructions": automation.prompt,
            "origin": "automation",
            "automation_manifest": {
                "automation_key": automation.urlsafe_key,
                "automation_name": automation.name,
                "trigger_source": "manual",
                "execution_mode": "answer_only",
            },
            "status": "complete",
            "pending": False,
            "summary": "Automation completed.",
            "proposal": {
                "summary": "Automation completed.",
                "confidence": 1,
                "answer_html": "<p>Automation run answer.</p>",
                "actions": [],
            },
        }
    )
    Entities.save(automation_report)

    def open_plan_actions():
        trigger = user.page.get_by_role("button", name="Plan actions", exact=True)
        expect(trigger).to_be_visible()
        trigger.click()
        menu = user.page.get_by_role("menu")
        expect(menu).to_be_visible()
        return menu

    try:
        report_page = user.go(Report.for_entity(user, home_report))
        expect(report_page.title_element).to_have_text(original_name)

        # Inline Rename: Escape cancels without mutating UI or Datastore.
        menu = open_plan_actions()
        menu.get_by_role("menuitem", name="Rename", exact=True).click()
        rename_input = user.locate("input[aria-label='Plan name']")
        expect(rename_input).to_be_visible()
        expect(rename_input).to_be_focused()
        rename_input.fill(f"Discarded Plan Name {suffix}")
        rename_input.press("Escape")
        expect(rename_input).to_have_count(0)
        expect(report_page.title_element).to_have_text(original_name)
        assert (
            Entities.fetch_one(home_report.key, request=Fetch.direct()).name
            == original_name
        )

        # Inline Rename: Enter persists across heading, document title, Datastore, and reload.
        renamed = f"Renamed Saved Plan {suffix}"
        menu = open_plan_actions()
        menu.get_by_role("menuitem", name="Rename", exact=True).click()
        rename_input = user.locate("input[aria-label='Plan name']")
        expect(rename_input).to_be_visible()
        rename_input.fill(renamed)
        with expect_successful_response(
            user.page,
            method="POST",
            path=f"/tools/reports/{home_report.urlsafe_key}/rename",
        ):
            rename_input.press("Enter")

        expect(report_page.title_element).to_have_text(renamed)
        expect(user.page).to_have_title(renamed)
        assert (
            Entities.fetch_one(home_report.key, request=Fetch.direct()).name == renamed
        )

        user.page.reload()
        report_page.initialize_view()
        expect(report_page.title_element).to_have_text(renamed)
        expect(user.page).to_have_title(renamed)

        # Delete via Modal: Escape and Cancel leave the report intact; Delete redirects to /.
        modal = Modal(user.page)
        menu = open_plan_actions()
        menu.get_by_role("menuitem", name="Delete", exact=True).click()
        expect(modal.element).to_be_visible()
        modal.dismiss_escape()
        assert Entities.fetch_one(home_report.key, request=Fetch.direct()) is not None

        menu = open_plan_actions()
        menu.get_by_role("menuitem", name="Delete", exact=True).click()
        expect(modal.element).to_be_visible()
        modal.close()
        assert Entities.fetch_one(home_report.key, request=Fetch.direct()) is not None

        menu = open_plan_actions()
        menu.get_by_role("menuitem", name="Delete", exact=True).click()
        expect(modal.element).to_be_visible()
        with (
            user.page.expect_navigation(),
            expect_successful_response(
                user.page,
                method="DELETE",
                path=f"/tools/reports/{home_report.urlsafe_key}",
            ),
        ):
            modal.delete()

        expect(user.page).to_have_url(re.compile(r"/$"))
        expect(user.page).to_have_title("Home")
        assert Entities.fetch_one(home_report.key, request=Fetch.direct()) is None

        # Deleting an automation-backed run report redirects to /automations/<key>.
        user.go(Report.for_entity(user, automation_report))
        menu = open_plan_actions()
        menu.get_by_role("menuitem", name="Delete", exact=True).click()
        expect(modal.element).to_be_visible()
        with (
            user.page.expect_navigation(),
            expect_successful_response(
                user.page,
                method="DELETE",
                path=f"/tools/reports/{automation_report.urlsafe_key}",
            ),
        ):
            modal.delete()

        expect(user.page).to_have_url(
            re.compile(rf"/automations/{re.escape(automation.urlsafe_key)}$")
        )
        expect(user.locate("[lp-view][data-kind='automation']")).to_have_attribute(
            "initialized", "", timeout=15_000
        )
        assert Entities.fetch_one(automation_report.key, request=Fetch.direct()) is None
    finally:
        _delete_direct(home_report.key, automation_report.key, automation.key)
