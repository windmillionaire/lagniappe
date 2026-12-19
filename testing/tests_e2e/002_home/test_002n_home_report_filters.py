"""Homepage report filtering and creator-scoped bulk history cleanup."""

from io import BytesIO
import re
from uuid import uuid4

import pytest
from playwright.sync_api import expect
from werkzeug.datastructures import FileStorage

from lagniappe.core.definitions import AI, Fetch
from lagniappe.core.entities import Entities
from testing.definitions import SitePages
from testing.definitions.user_definitions import UserDefinition
from testing.elements import Modal
from testing.resources import Report
from testing.utility.network import expect_successful_response
from testing.utility.polling import expect_poll_result

pytestmark = pytest.mark.e2e


def _reader(get_user):
    suffix = uuid4().hex
    return get_user(
        UserDefinition(
            name=f"Report filters {suffix}",
            email=f"report-filters-{suffix}@example.test",
            ai_access=AI.NONE,
        ),
    )


def _report(user, tool="create", status="ready", **data):
    owner = Entities.USER.load(user.email)
    report = Entities.REPORT.create(
        {
            "user": owner,
            "proposal": {"summary": "Saved report", "actions": [] if tool == "answer" else [{"type": "needs_review", "data": {}}]},
            "status": status,
            "pending": False,
            "name": f"{tool.title()} {status} {uuid4().hex[:8]}",
            "summary": "Saved report for filter review.",
            **data,
        }
    )
    Entities.save(report)
    return report


def _open_reports(user):
    home = user.go(SitePages.HOME)
    return home.report_list


def _filter(panel, value):
    return panel.locator(f"[data-role='report-filter'][data-filter='{value}']")


def _filter_radio(panel, value):
    return _filter(panel, value).locator("input[type='radio']")


def _executed_only(panel):
    _filter(panel, "executed").click()
    expect(_filter_radio(panel, "executed")).to_be_checked()
    expect(_filter(panel, "executed")).to_have_attribute("data-active", "true")


# @template home/tools.html::report_list
# @template home/tools.html::report_item
@pytest.mark.parametrize("mobile", [False, True])
def test_report_filters_persist_and_follow_live_status(
    get_user, mobile, browser_failures
):
    user = _reader(get_user)
    ready = _report(user)
    done = _report(user, "organize", "complete")
    answer = _report(user, "answer", "complete")
    panel = _open_reports(user)
    if mobile:
        user.page.set_viewport_size({"width": 360, "height": 800})

    expect(panel.get_by_role("link", name=ready.name)).to_be_visible()
    expect(panel.get_by_role("link", name=answer.name)).to_be_hidden()
    expect(panel.get_by_role("link", name=done.name)).to_be_hidden()
    expect(_filter_radio(panel, "active")).to_be_checked()
    for value in ("active", "executed", "answers"):
        expect(
            _filter(panel, value).locator("[data-role='report-count']")
        ).to_have_text("1")

    _filter(panel, "answers").click()
    expect(_filter_radio(panel, "answers")).to_be_checked()
    expect(panel.get_by_role("link", name=answer.name)).to_be_visible()
    expect(panel.get_by_role("link", name=ready.name)).to_be_hidden()

    # ArrowLeft from Answers moves to Executed via native radio-group navigation.
    _filter_radio(panel, "answers").focus()
    user.page.keyboard.press("ArrowLeft")
    expect(_filter_radio(panel, "executed")).to_be_checked()
    expect(panel.locator("[data-role='delete-reports']")).to_be_visible()
    expect(panel.get_by_role("link", name=done.name)).to_be_visible()
    assert panel.bounding_box()["width"] <= user.page.viewport_size["width"]

    panel = _open_reports(user)
    expect(_filter_radio(panel, "executed")).to_be_checked()
    expect(_filter(panel, "executed")).to_have_attribute("data-active", "true")
    expect(_filter(panel, "active")).to_have_attribute("data-active", "false")
    expect(_filter(panel, "answers")).to_have_attribute("data-active", "false")
    # Home collection subscriptions refresh on foreground/reconnect events;
    # reconnect through the real browser network lifecycle after a remote save.
    with browser_failures.expect_offline(user):
        user.offline = True
        expect(user.locate("[data-role='offline']")).to_be_visible()
    ready.status = "complete"
    Entities.save(ready)
    with expect_poll_result(user.page, subscription_id="home:channel:tool-reports"):
        user.offline = False
    expect(
        _filter(panel, "executed").locator("[data-role='report-count']")
    ).to_have_text("2")
    expect(panel.get_by_role("link", name=ready.name)).to_be_visible()
    expect(panel.get_by_role("link", name=answer.name)).to_be_hidden()


# @template home/tools.html::report_list
# @template layouts/delete.html::delete_action
def test_delete_executed_reports_confirms_snapshot_and_preserves_workspace(
    get_user,
):
    user = _reader(get_user)
    owner = Entities.USER.load(user.email)
    owner_page = Entities.fetch_one(owner.page, request=Fetch.direct())
    task_name = f"Task retained after report deletion {uuid4().hex[:8]}"
    report = _report(
        user,
        proposal={
            "summary": "Create a personal task.",
            "actions": [
                {
                    "id": "task",
                    "type": "create_task",
                    "data": {
                        "name": task_name,
                        "page": owner.page.urlsafe_key,
                    },
                }
            ],
        },
    )
    page = user.go(Report.for_entity(user, report))
    page.execute()
    expect(user.page.get_by_text("Work done.")).to_be_visible()
    report = Entities.fetch_one(report.key, request=Fetch.direct())
    task_key = next(
        action["entity"]["id"]
        for action in report.result["actions"]
        if action.get("entity", {}).get("kind") == "task"
    )
    files = []
    for name, attached in (("report-only.txt", False), ("retained.txt", True)):
        file = Entities.FILE.create(
            page=owner_page if attached else None,
            upload=FileStorage(stream=BytesIO(b"Report evidence"), filename=name),
            data={"filename": name, "mimetype": "text/plain"},
            report_user=owner,
        )
        files.append(file)
    report.input_files = files
    Entities.save(*files, report)
    answer = _report(user, "answer", "complete")
    unfinished = _report(user)
    panel = _open_reports(user)
    _executed_only(panel)
    clear = panel.locator("[data-role='delete-reports']")
    clear.click()
    dialog = user.page.get_by_role("dialog", name="Delete executed proposals")
    expect(dialog).to_contain_text("Delete 1 executed proposal?")
    expect(dialog).to_contain_text(
        "Pages, tasks, and other workspace changes will remain."
    )
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_be_hidden()
    assert Entities.fetch_one(report.key, request=Fetch.root()) is not None

    clear.click()
    expect(dialog).to_be_visible()
    arrival = _report(user, status="complete")
    confirm = dialog.get_by_role("button", name="Delete 1 proposal", exact=True)
    expect(dialog.get_by_role("button", name="Cancel")).to_be_focused()
    pending_deletes = []
    # Include service-worker-owned requests when holding the server response.
    user.page.context.route(
        "**/tools/reports/bulk", lambda route: pending_deletes.append(route)
    )
    try:
        with user.page.context.expect_event(
            "request", predicate=lambda request: request.url.endswith("/tools/reports/bulk")
        ):
            confirm.click()
        expect(confirm).to_be_disabled()
        expect(dialog.get_by_role("button", name="Cancel")).to_be_disabled()
        assert len(pending_deletes) == 1
        body = pending_deletes[0].request.post_data_json
        assert body["category"] == "executed"
        assert body["visible_keys"] == [report.urlsafe_key]
        assert isinstance(body["before"], str) and body["before"]
        with user.page.context.expect_event(
            "response", predicate=lambda response: response.url.endswith("/tools/reports/bulk")
        ) as response:
            pending_deletes.pop().continue_()
    finally:
        user.page.context.unroute("**/tools/reports/bulk")
    assert response.value.status == 200
    expect(dialog).to_be_hidden()
    expect(panel.get_by_role("link", name=report.name)).not_to_be_attached()
    expect(panel.get_by_role("link", name=arrival.name)).to_be_visible()
    assert Entities.fetch_one(report.key, request=Fetch.root()) is None
    assert Entities.fetch_one(files[0].key, request=Fetch.root()) is None
    assert Entities.fetch_one(files[1].key, request=Fetch.root()) is not None
    assert Entities.fetch_one(task_key, request=Fetch.root()).name == task_name
    for survivor in (answer, unfinished, arrival):
        assert Entities.fetch_one(survivor.key, request=Fetch.root()) is not None

    clear.click()
    with user.page.expect_response("**/tools/reports/bulk"):
        dialog.get_by_role("button", name="Delete 1 proposal", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(panel.locator("[data-role='report-empty']")).to_have_text(
        "No executed proposals."
    )
    expect(panel).to_be_visible()
    expect(clear).to_be_hidden()
    expect(_filter_radio(panel, "executed")).to_be_checked()
    expect(_filter(panel, "executed")).to_have_attribute("data-active", "true")
    _filter(panel, "answers").click()
    expect(panel.get_by_role("link", name=answer.name)).to_be_visible()
    expect(clear).to_be_visible()
    expect(clear).to_contain_text("Delete all answers")
    clear.click()
    answers_dialog = user.page.get_by_role("dialog", name="Delete answers")
    expect(answers_dialog).to_contain_text("Delete 1 answer?")
    with user.page.expect_response("**/tools/reports/bulk"):
        answers_dialog.get_by_role("button", name="Delete 1 answer", exact=True).click()
    expect(answers_dialog).to_be_hidden()
    expect(panel.locator("[data-role='report-empty']")).to_have_text("No answers.")
    assert Entities.fetch_one(answer.key, request=Fetch.root()) is None
    assert Entities.fetch_one(unfinished.key, request=Fetch.root()) is not None


# @template home/tools.html::report_list
# @template home/tools.html::report_item
# @template layouts/delete.html::delete_action
def test_home_plans_pagination_filter_reset_and_bulk_delete_refill(
    get_admin, get_user
):
    suffix = uuid4().hex[:8]
    user = get_user(
        UserDefinition(
            name=f"Report pagination {suffix}",
            email=f"report-pagination-{suffix}@example.test",
            ai_access=AI.NONE,
        ),
        creator=get_admin(),
    )
    created_reports = []
    try:
        for index in range(12):
            created_reports.append(
                _report(
                    user,
                    tool="organize",
                    status="complete",
                    name=f"Executed plan {index + 1:02d} {suffix}",
                )
            )
        for index in range(2):
            created_reports.append(
                _report(
                    user,
                    tool="create",
                    status="ready",
                    name=f"Active plan {index + 1:02d} {suffix}",
                )
            )
        pending_active = _report(
            user,
            tool="create",
            status="pending",
            pending=True,
            name=f"Pending active plan {suffix}",
        )
        created_reports.append(pending_active)
        answer = _report(
            user,
            tool="answer",
            status="complete",
            name=f"Saved answer {suffix}",
        )
        created_reports.append(answer)

        panel = _open_reports(user)
        visible_items = panel.locator("li[lp-entity][data-kind='report']:not([hidden])")
        next_button = panel.locator("[data-role='report-pagination'] button[lp-control='next']")
        previous_button = panel.locator(
            "[data-role='report-pagination'] button[lp-control='previous']"
        )
        clear_button = panel.locator("[data-role='delete-reports']")

        expect(panel).to_have_attribute("data-server-filtered", "true")
        expect(_filter(panel, "active").locator("[data-role='report-count']")).to_have_text("3")
        expect(_filter(panel, "executed").locator("[data-role='report-count']")).to_have_text("12")
        expect(_filter(panel, "answers").locator("[data-role='report-count']")).to_have_text("1")
        expect(visible_items).to_have_count(3)
        expect(next_button).to_have_count(0)
        expect(clear_button).to_be_visible()
        expect(clear_button).to_contain_text("Delete all active proposals")

        # Switch to Executed: page 1 renders 10 items with pagination and tab-wide bulk delete.
        with expect_successful_response(
            user.page,
            method="GET",
            path="/l/get/tools",
            query={"filters": "executed"},
        ):
            _filter(panel, "executed").click()

        expect(_filter_radio(panel, "executed")).to_be_checked()
        expect(visible_items).to_have_count(10)
        expect(next_button).to_be_visible()
        expect(next_button).to_have_attribute("data-route", re.compile(r"cursor=10"))
        expect(next_button).to_have_attribute("data-route", re.compile(r"filters=executed"))
        expect(previous_button).to_have_count(0)
        expect(clear_button).to_be_visible()
        expect(clear_button).to_contain_text("Delete all executed proposals")

        # Advance to page 2 (remaining 2 executed proposals).
        with expect_successful_response(
            user.page,
            method="GET",
            path="/l/get/tools",
            query={"cursor": "10", "filters": "executed"},
        ):
            next_button.click()

        expect(visible_items).to_have_count(2)
        expect(previous_button).to_be_visible()
        expect(next_button).to_have_count(0)

        # Switching filter tabs resets pagination back to page 1.
        with expect_successful_response(
            user.page,
            method="GET",
            path="/l/get/tools",
            query={"filters": "answers"},
        ):
            _filter(panel, "answers").click()

        expect(_filter_radio(panel, "answers")).to_be_checked()
        expect(visible_items).to_have_count(1)
        expect(panel.get_by_role("link", name=answer.name)).to_be_visible()

        with expect_successful_response(
            user.page,
            method="GET",
            path="/l/get/tools",
            query={"filters": "executed"},
        ):
            _filter(panel, "executed").click()

        expect(_filter_radio(panel, "executed")).to_be_checked()
        expect(visible_items).to_have_count(10)
        expect(next_button).to_be_visible()
        expect(previous_button).to_have_count(0)

        # Bulk delete removes all 12 executed proposals across both pages in one action.
        clear_button.click()
        modal = Modal(user.page)
        expect(modal.element).to_be_visible()
        expect(modal.element).to_contain_text("Delete all 12 executed proposals?")
        confirm = modal.element.get_by_role(
            "button", name="Delete 12 proposals", exact=True
        )
        expect(confirm).to_be_visible()

        with (
            expect_successful_response(
                user.page,
                method="GET",
                path="/l/get/tools",
                query={"filters": "executed"},
            ),
            expect_successful_response(
                user.page,
                method="DELETE",
                path="/tools/reports/bulk",
            ) as delete_response,
        ):
            confirm.click()

        assert len(delete_response.value.json()["deleted"]) == 12
        expect(modal.element).to_be_hidden()
        expect(visible_items).to_have_count(0)
        expect(panel.locator("[data-role='report-empty']")).to_have_text(
            "No executed proposals."
        )
        expect(_filter(panel, "executed").locator("[data-role='report-count']")).to_have_text("0")
        expect(panel.locator("[data-role='report-pagination']")).to_have_count(0)
        expect(clear_button).to_be_hidden()

        # Switch to Active: bulk delete removes the 2 ready plans while preserving the 1 pending plan.
        _filter(panel, "active").click()
        expect(visible_items).to_have_count(3)
        expect(clear_button).to_be_visible()
        clear_button.click()
        expect(modal.element).to_be_visible()
        expect(modal.element).to_contain_text("Delete all 2 active proposals?")
        expect(modal.element).to_contain_text(
            "1 in-progress proposal will not be deleted."
        )
        with expect_successful_response(
            user.page,
            method="DELETE",
            path="/tools/reports/bulk",
        ) as active_delete_response:
            modal.element.get_by_role(
                "button", name="Delete 2 proposals", exact=True
            ).click()

        active_payload = active_delete_response.value.json()
        assert len(active_payload["deleted"]) == 2
        assert active_payload["skipped_in_progress"] == 1
        expect(modal.element).to_be_hidden()
        expect(visible_items).to_have_count(1)
        expect(panel.get_by_role("link", name=pending_active.name)).to_be_visible()
        expect(clear_button).to_be_hidden()
        assert Entities.fetch_one(pending_active.key, request=Fetch.root()) is not None
    finally:
        for report in created_reports:
            saved = Entities.fetch_one(report.key, request=Fetch.direct())
            if saved is not None:
                Entities.delete(saved)
