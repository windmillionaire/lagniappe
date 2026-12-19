"""End-to-end browser workflows for personal AI Automations."""

import json
import re
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from lagniappe.core.definitions import AI, Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.tools.automations import scheduler as automation_scheduler
from lagniappe.core.tools.deferred_jobs.service import DeferredJobs
from lagniappe.web import app
from testing.definitions import SitePages
from testing.definitions.user_definitions import UserDefinition
from testing.elements import MobileNav, Modal, Select
from testing.resources import Report
from testing.resources.core import SiteResource
from testing.utility.network import expect_successful_response, scoped_browser_route

pytestmark = pytest.mark.e2e

AUTOMATIONS_COMPONENT = "#automations[lp-component]"
AUTOMATION_LIST_TOGGLE = "button[lp-show='automations:AutomationList'][data-toggle]"
CREATE_AUTOMATION_TOGGLE = "button[lp-show='automations:CreateAutomation'][data-toggle]"
CREATE_AUTOMATION_FORM = "form[data-widget='CreateAutomation']"
AUTOMATION_LIST = "#automations [data-widget='AutomationList']"


def _suffix():
    return uuid4().hex[:8]


def _owner(user):
    return Entities.USER.load(user.email)


def _delete_entities(*keys):
    for key in keys:
        if not key:
            continue
        saved = Entities.fetch_one(key, request=Fetch.direct())
        if saved is None:
            continue
        if getattr(saved, "entity_kind", None) == "automation" and getattr(
            saved, "scheduled_task_name", None
        ):
            automation_scheduler.cancel_scheduled_task(saved.scheduled_task_name)
        Entities.delete(saved)


def _json_post(user, path, payload):
    return user.page.evaluate(
        """async ({ path, payload }) => {
            const send = async () => fetch(path, {
                method: "POST",
                credentials: "include",
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": document.getElementById("token")?.value || "",
                    "X-Lagniappe-Request": "true",
                },
                body: JSON.stringify(payload),
            });

            let response = await send();
            if (response.status === 400) {
                const token = await (await fetch("/l/token")).text();
                const tokenElt = document.getElementById("token");
                if (tokenElt) tokenElt.value = token;
                response = await send();
            }
            return { status: response.status, text: await response.text() };
        }""",
        {"path": path, "payload": payload},
    )


def _open_automation_list(user, home):
    home.wait_for_interaction_readiness()
    panel = user.locate(AUTOMATION_LIST)
    if panel.get_attribute("data-visible") != "true":
        user.locate(AUTOMATION_LIST_TOGGLE).click()
    expect(panel).to_be_visible()
    expect(panel).to_have_attribute("data-visible", "true")
    return panel


def _choose_select_option(scope, select_role, option_name):
    host = scope.locator("[data-role='automation-select']").filter(
        has=scope.page.locator(f"select[data-role='{select_role}']")
    )
    expect(host).to_have_attribute("data-combobox-id", re.compile(r".+"))
    box = Select(host)
    panel = box.open()
    option = panel.get_by_role("option", name=option_name, exact=True)
    expect(option).to_be_visible()
    option.click()
    expect(panel).to_be_hidden()
    return box


def _open_automation_menu(user):
    trigger = user.page.get_by_role("button", name="Automation actions", exact=True)
    expect(trigger).to_be_visible()
    trigger.click()
    menu = user.page.get_by_role("menu")
    expect(menu).to_be_visible()
    return menu


# @template home/home.html::links
# @template home/automations.html::create_automation
# @template home/automations.html::automation_config_fields
# @template home/automations.html::automation_list
# @template home/automations.html::automation_item
def test_home_automations_create_schedule_and_ai_tier_gating(
    get_admin, get_user, browser_failures
):
    admin = get_admin()
    suffix = _suffix()
    created_keys = []
    no_ai_user = get_user(
        UserDefinition(
            name=f"Automation Tier None {suffix}",
            email=f"automation-tier-none-{suffix}@example.test",
            ai_access=AI.NONE,
        ),
        creator=admin,
    )
    ask_user = get_user(
        UserDefinition(
            name=f"Automation Tier Ask {suffix}",
            email=f"automation-tier-ask-{suffix}@example.test",
            ai_access=AI.ASK,
        ),
        creator=admin,
    )

    try:
        # AI.NONE cannot see Home #automations or create automations.
        no_ai_user.go(SitePages.HOME)
        expect(no_ai_user.locate(AUTOMATIONS_COMPONENT)).to_have_count(0)
        with browser_failures.expect_http_error(
            no_ai_user, status=403, path="/automations"
        ):
            denied_none = _json_post(
                no_ai_user,
                "/automations",
                {
                    "name": f"Blocked None {suffix}",
                    "prompt": "Summarize tasks",
                    "execution_mode": "answer_only",
                },
            )
        assert denied_none["status"] == 403

        # AI.ASK sees #automations, is restricted to answer_only mode, and cannot save review plans.
        ask_user.go(SitePages.HOME)
        expect(ask_user.locate(AUTOMATIONS_COMPONENT)).to_be_visible()
        ask_user.locate(CREATE_AUTOMATION_TOGGLE).click()
        ask_form = ask_user.locate(CREATE_AUTOMATION_FORM)
        expect(ask_form).to_be_visible()
        expect(
            ask_form.locator("select[data-role='automation-field-mode'] option")
        ).to_have_count(1)
        expect(
            ask_form.locator(
                "select[data-role='automation-field-mode'] option[value='answer_only']"
            )
        ).to_have_text("Answer only")
        with browser_failures.expect_http_error(
            ask_user, status=403, path="/automations"
        ):
            denied_ask = _json_post(
                ask_user,
                "/automations",
                {
                    "name": f"Blocked Review {suffix}",
                    "prompt": "Create a follow-up task",
                    "execution_mode": "review",
                },
            )
        assert denied_ask["status"] == 403
        ask_created = _json_post(
            ask_user,
            "/automations",
            {
                "name": f"Ask Only Digest {suffix}",
                "prompt": "Summarize open notes",
                "execution_mode": "answer_only",
            },
        )
        assert ask_created["status"] == 201
        created_keys.append(json.loads(ask_created["text"])["automation"]["key"])

        # AI.CREATE walks the real Step 1 -> Step 2 create flow on Home #automations.
        home = admin.go(SitePages.HOME)
        home.wait_for_interaction_readiness()
        expect(admin.locate(AUTOMATIONS_COMPONENT)).to_be_visible()
        admin.locate(CREATE_AUTOMATION_TOGGLE).click()
        form = admin.locate(CREATE_AUTOMATION_FORM)
        expect(form).to_be_visible()

        step1 = form.locator("[data-role='automation-step-1']")
        step2 = form.locator("[data-role='automation-step-2']")
        expect(step1).to_be_visible()
        expect(step2).to_be_hidden()

        # Empty Step 1 submit surfaces inline validation without calling the server.
        form.locator("[data-role='automation-draft-submit']").click()
        draft_error = form.locator("[data-role='automation-draft-error']")
        expect(draft_error).to_be_visible()
        expect(draft_error).to_contain_text("Describe what you want")

        automation_name = f"Quick Capture Helper {suffix}"
        draft_payload = {
            "ok": True,
            "draft": {
                "name": automation_name,
                "prompt": "Review my open notes using the quick note I provide.",
                "trigger": "weekly",
                "schedule": {
                    "time": "09:00",
                    "weekdays": [0, 4],
                    "day_of_month": 1,
                    "last_day_of_month": False,
                },
                "inputs": {
                    "types": [],
                    "text_placeholder": "",
                    "keep_voice_file": False,
                },
                "execution_mode": "review",
                "delivery": {
                    "notify": True,
                    "email_self": False,
                    "skip_if_empty": False,
                },
                "unsupported_requests": [],
            },
        }
        draft_requests = []

        def fulfill_draft(route):
            draft_requests.append(route.request.post_data_json)
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(draft_payload),
            )

        with scoped_browser_route(
            admin.page.context, "**/automations/draft", fulfill_draft
        ):
            form.locator("[data-role='automation-description']").fill(
                "Review my notes every Monday and Friday at 9 AM"
            )
            form.locator("[data-role='automation-draft-submit']").click()
            expect(step2).to_be_visible()
            expect(step1).to_be_hidden()

        assert len(draft_requests) == 1
        assert "Monday and Friday" in draft_requests[0]["description"]

        # Verify Scheduled fields + SelectBox controls in Step 2.
        schedule_fields = form.locator("[data-role='automation-field-schedule-fields']")
        weekly_fields = form.locator("[data-role='automation-field-weekly-fields']")
        input_fields = form.locator("[data-role='automation-field-input-fields']")
        expect(schedule_fields).to_be_visible()
        expect(weekly_fields).to_be_visible()
        expect(input_fields).to_be_hidden()

        time_box = _choose_select_option(form, "automation-field-time", "10:30 AM")
        expect(time_box.input).to_have_attribute("placeholder", "10:30 AM")
        expect(form.locator("select[data-role='automation-field-time']")).to_have_value(
            "10:30"
        )
        mode_box = _choose_select_option(form, "automation-field-mode", "Answer only")
        expect(mode_box.input).to_have_attribute("placeholder", "Answer only")
        expect(form.locator("select[data-role='automation-field-mode']")).to_have_value(
            "answer_only"
        )
        mode_box = _choose_select_option(
            form, "automation-field-mode", "Review plan first"
        )
        expect(mode_box.input).to_have_attribute("placeholder", "Review plan first")
        expect(form.locator("select[data-role='automation-field-mode']")).to_have_value(
            "review"
        )

        # Switch from Scheduled to Manual and enable Text runtime input.
        trigger_group = form.locator("[data-role='automation-field-trigger-group']")
        trigger_group.get_by_role("radio", name="Manual", exact=True).check()
        expect(schedule_fields).to_be_hidden()
        expect(input_fields).to_be_visible()

        text_checkbox = form.locator("[data-role='automation-field-input-text']")
        placeholder_input = form.locator("[data-role='automation-field-placeholder']")
        expect(placeholder_input).to_be_hidden()
        text_checkbox.check()
        expect(placeholder_input).to_be_visible()
        placeholder_input.fill("What should I check?")

        with expect_successful_response(
            admin.page,
            method="POST",
            path="/automations",
            expected_status=201,
        ) as created_response:
            form.locator("[data-role='automation-save-submit']").click()

        created_key = created_response.value.json()["automation"]["key"]
        created_keys.append(created_key)

        list_panel = admin.locate(AUTOMATION_LIST)
        expect(list_panel).to_be_visible()
        card = list_panel.locator(
            f"[data-role='automation-item'][data-automation-key='{created_key}']"
        )
        expect(card).to_be_visible()
        expect(card.locator("[data-role='automation-title']")).to_have_text(
            automation_name
        )
        expect(card).to_contain_text("Manual")
        expect(card).to_contain_text("Text")

        # Reload Home and confirm the created card persists.
        admin.page.reload()
        home.initialize_view()
        list_panel = _open_automation_list(admin, home)
        reloaded_card = list_panel.locator(
            f"[data-role='automation-item'][data-automation-key='{created_key}']"
        )
        expect(reloaded_card).to_be_visible()
        expect(reloaded_card.locator("[data-role='automation-title']")).to_have_text(
            automation_name
        )
        expect(reloaded_card).to_contain_text("Text")

        saved = Entities.fetch_one(created_key, request=Fetch.direct())
        assert saved is not None
        assert saved.name == automation_name
        assert saved.trigger == "manual"
        assert saved.input_types == ["text"]
        assert saved.text_placeholder == "What should I check?"
        assert saved.execution_mode == "review"
    finally:
        _delete_entities(*created_keys)


# @template home/automations.html::automation_list
# @template home/automations.html::automation_item
def test_home_automation_play_capture_and_deferred_run_report(get_admin):
    user = get_admin()
    owner = _owner(user)
    suffix = _suffix()
    automation = Entities.AUTOMATION.create(
        user=owner,
        name=f"Quick Note Runner {suffix}",
        prompt="Respond with a concise summary incorporating the user's quick note.",
        trigger="manual",
        execution_mode="answer_only",
        inputs={
            "types": ["text"],
            "text_placeholder": "Add context for this run",
        },
        delivery={"notify": False, "email_self": False, "skip_if_empty": False},
        enabled=True,
    )
    Entities.save(automation)
    Entities.touch(owner)

    report_key = None
    job_key = None
    try:
        home = user.go(SitePages.HOME)
        list_panel = _open_automation_list(user, home)
        row = list_panel.locator(
            f"[data-role='automation-item'][data-automation-key='{automation.urlsafe_key}']"
        )
        expect(row).to_be_visible()
        expect(row).to_contain_text("Text")

        # Click Play to open inline capture and submit runtime quick text.
        row.locator("[data-role='automation-play']").click()
        capture = row.locator("[data-role='automation-capture']")
        expect(capture).to_be_visible()
        note_input = capture.get_by_placeholder("Add context for this run")
        expect(note_input).to_be_visible()
        quick_note = f"Check dinner ingredients {suffix}"
        note_input.fill(quick_note)

        with expect_successful_response(
            user.page,
            method="POST",
            path=f"/automations/{automation.urlsafe_key}/run",
        ) as run_response:
            capture.get_by_role("button", name="Run", exact=True).click()

        run_payload = run_response.value.json()
        assert run_payload["ok"] is True
        assert run_payload["started"] is True
        report_key = run_payload["report_key"]
        report_url = run_payload["report_url"]

        expect(capture).to_be_hidden()
        expect(row).to_have_attribute("data-status", "running")
        expect(row.locator("[data-role='automation-progress']")).to_be_visible()
        expect(row.locator("[data-role='automation-status-pill']")).to_have_text(
            "Running"
        )

        # Inspect queued report/job and settle the durable deferred job deterministically.
        report = Entities.fetch_one(report_key, request=Fetch.direct())
        assert report is not None
        assert report.origin == "automation"
        assert quick_note in report.instructions
        job_key = (report.deferred_job or {}).get("key")
        assert job_key
        job = Entities.fetch_one(job_key, request=Fetch.direct())
        assert job is not None

        answer_text = f"Ingredients summary {suffix}: pasta and sauce are on hand."
        job.checkpoint = {
            "schema_version": 1,
            "stage": "ready_to_apply",
            "proposal": {
                "summary": answer_text,
                "confidence": 1,
                "issues": [],
                "answer_html": f"<p>{answer_text}</p>",
                "actions": [],
            },
            "file_usage": [],
            "status": "complete",
        }
        Entities.save(job)

        with app.test_request_context("/"):
            result = DeferredJobs.run(job.urlsafe_key)
        assert result.success, result.error

        # Wait for the natural /automations/<key>/status poll to update the card.
        expect(row).to_have_attribute("data-status", "executed", timeout=15_000)
        expect(row.locator("[data-role='automation-progress']")).to_be_hidden()
        feedback = row.locator("[data-role='automation-feedback']")
        expect(feedback).to_be_visible()
        expect(feedback.locator("[data-role='automation-feedback-text']")).to_contain_text(
            answer_text
        )
        view_link = feedback.locator("[data-role='automation-feedback-link']")
        expect(view_link).to_be_visible()
        expect(view_link).to_have_attribute("href", report_url)

        with user.page.expect_navigation():
            view_link.click()

        expect(user.page).to_have_url(re.compile(rf"/tools/reports/{re.escape(report_key)}$"))
        expect(user.locate(Report.VIEW)).to_have_attribute(
            "initialized", "", timeout=15_000
        )
        expect(user.locate(Report.ANSWER)).to_contain_text(answer_text)
    finally:
        _delete_entities(report_key, job_key, automation.key)


# @template automations/detail.html::edit_toggles
# @template automations/detail.html::mobile_nav
# @template menus.html::title
# @template menus.html::automation_action
# @template menus.html::delete
def test_automation_detail_edit_menu_actions_and_run_history(get_admin):
    user = get_admin()
    owner = _owner(user)
    suffix = _suffix()
    original_name = f"Weekly Summary {suffix}"
    automation = Entities.AUTOMATION.create(
        user=owner,
        name=original_name,
        prompt="Original weekly summary instructions.",
        trigger="weekly",
        schedule={"time": "08:00", "weekdays": [0, 2]},
        execution_mode="answer_only",
        delivery={"notify": False, "email_self": False, "skip_if_empty": False},
        enabled=True,
    )
    Entities.save(automation)

    seeded_runs = []
    for index in range(1, 4):
        summary = f"Completed run #{index} ({suffix})"
        run_report = Entities.REPORT.create(
            {
                "parent": automation,
                "user": owner,
                "name": original_name,
                "instructions": automation.prompt,
                "origin": "automation",
                "automation_manifest": {
                    "automation_key": automation.urlsafe_key,
                    "automation_name": original_name,
                    "trigger_source": "manual",
                    "execution_mode": "answer_only",
                },
                "status": "complete",
                "pending": False,
                "summary": summary,
                "proposal": {
                    "summary": summary,
                    "confidence": 1,
                    "answer_html": f"<p>{summary}</p>",
                    "actions": [],
                },
            }
        )
        Entities.save(run_report)
        seeded_runs.append(run_report)

    try:
        user.go(SiteResource(url=f"automations/{automation.urlsafe_key}", user=user))
        view = user.locate("[lp-view][data-kind='automation']")
        expect(view).to_have_attribute("initialized", "", timeout=15_000)

        read_section = view.locator("[data-role='detail-read']")
        edit_form = view.locator("[data-role='detail-edit-form']")
        edit_btn = view.locator("[data-role='detail-toggle-edit'][data-scope='desktop']")
        close_edit_btn = view.locator(
            "[data-role='detail-close-edit'][data-scope='desktop']"
        )

        # Toggle Read <-> Edit and save updated instructions + schedule.
        expect(read_section).to_be_visible()
        expect(edit_form).to_be_hidden()
        edit_btn.click()
        expect(edit_form).to_be_visible()
        expect(read_section).to_be_hidden()
        expect(close_edit_btn).to_be_visible()

        close_edit_btn.click()
        expect(read_section).to_be_visible()
        expect(edit_form).to_be_hidden()

        edit_btn.click()
        expect(edit_form).to_be_visible()
        updated_prompt = f"Updated daily instructions {suffix}."
        edit_form.locator("[data-role='edit-prompt']").fill(updated_prompt)
        edit_form.locator("[data-role='edit-trigger-group']").get_by_role(
            "radio", name="Daily", exact=True
        ).check()
        expect(edit_form.locator("[data-role='edit-weekly-fields']")).to_be_hidden()
        _choose_select_option(edit_form, "edit-time", "10:00 AM")

        with (
            user.page.expect_navigation(),
            expect_successful_response(
                user.page, method="POST", path=f"/automations/{automation.urlsafe_key}"
            ),
        ):
            edit_form.locator("[data-role='detail-save-edit']").click()

        expect(view).to_have_attribute("initialized", "", timeout=15_000)
        expect(read_section).to_contain_text(updated_prompt)
        expect(read_section).to_contain_text("Daily · 10:00 AM")

        user.page.reload()
        expect(view).to_have_attribute("initialized", "", timeout=15_000)
        expect(read_section).to_contain_text(updated_prompt)
        expect(read_section).to_contain_text("Daily · 10:00 AM")

        # Automation actions menu: inline Rename (Escape cancels, Enter saves).
        title_span = view.locator("[data-nav='view'] [data-role='title']")
        menu = _open_automation_menu(user)
        menu.get_by_role("menuitem", name="Rename", exact=True).click()
        rename_input = view.locator("input[aria-label='Automation name']")
        expect(rename_input).to_be_visible()
        expect(rename_input).to_be_focused()
        rename_input.fill(f"Discarded Name {suffix}")
        rename_input.press("Escape")
        expect(rename_input).to_have_count(0)
        expect(title_span).to_have_text(original_name)
        assert (
            Entities.fetch_one(automation.key, request=Fetch.direct()).name
            == original_name
        )

        renamed = f"Renamed Automation {suffix}"
        menu = _open_automation_menu(user)
        menu.get_by_role("menuitem", name="Rename", exact=True).click()
        rename_input = view.locator("input[aria-label='Automation name']")
        expect(rename_input).to_be_visible()
        rename_input.fill(renamed)
        with expect_successful_response(
            user.page, method="POST", path=f"/automations/{automation.urlsafe_key}"
        ):
            rename_input.press("Enter")

        expect(title_span).to_have_text(renamed)
        expect(user.page).to_have_title(f"{renamed} · Automations")
        assert Entities.fetch_one(automation.key, request=Fetch.direct()).name == renamed

        user.page.reload()
        expect(view).to_have_attribute("initialized", "", timeout=15_000)
        expect(title_span).to_have_text(renamed)
        expect(user.page).to_have_title(f"{renamed} · Automations")

        # Pause / Resume schedule updates in place with toast and persists across reload.
        enabled_pill = view.locator("[data-role='automation-enabled-pill']")
        expect(enabled_pill).to_have_text("Active")
        menu = _open_automation_menu(user)
        with expect_successful_response(
            user.page, method="POST", path=f"/automations/{automation.urlsafe_key}"
        ):
            menu.get_by_role("menuitem", name="Pause schedule", exact=True).click()

        expect(enabled_pill).to_have_text("Paused")
        expect(view).to_have_attribute("data-enabled", "false")
        expect(user.locate("#lp-toast-region")).to_contain_text("Schedule paused.")
        assert Entities.fetch_one(automation.key, request=Fetch.direct()).enabled is False

        user.page.reload()
        expect(view).to_have_attribute("initialized", "", timeout=15_000)
        expect(enabled_pill).to_have_text("Paused")

        menu = _open_automation_menu(user)
        with expect_successful_response(
            user.page, method="POST", path=f"/automations/{automation.urlsafe_key}"
        ):
            menu.get_by_role("menuitem", name="Resume schedule", exact=True).click()

        expect(enabled_pill).to_have_text("Active")
        expect(view).to_have_attribute("data-enabled", "true")
        expect(user.locate("#lp-toast-region")).to_contain_text("Schedule resumed.")
        assert Entities.fetch_one(automation.key, request=Fetch.direct()).enabled is True

        # Run History renders on desktop and switches cleanly in mobile tabs.
        history = view.locator("#history")
        run_items = history.locator("[data-role='detail-run-item']")
        expect(history).to_be_visible()
        expect(run_items).to_have_count(3)

        # Opening a run report shows the Automation run banner linking back.
        second_run = seeded_runs[1]
        second_row = history.locator(
            f"[data-role='detail-run-item'][data-report-key='{second_run.urlsafe_key}']"
        )
        with user.page.expect_navigation():
            second_row.locator("a").first.click()
        open_auto_link = user.page.get_by_role(
            "link", name="Open automation", exact=True
        )
        expect(open_auto_link).to_be_visible()
        with user.page.expect_navigation():
            open_auto_link.click()
        expect(view).to_have_attribute("initialized", "", timeout=15_000)
        expect(run_items).to_have_count(3)

        user.mobile = True
        mobile_nav = MobileNav(user)
        expect(mobile_nav.nav).to_be_visible()
        mobile_nav.select_section("history")
        expect(history).to_be_visible()
        expect(run_items).to_have_count(3)
        user.mobile = False
        expect(history).to_be_visible()
        expect(view.locator("#configuration")).to_be_visible()

        # Single-delete removes one run immediately and deletes it from Datastore.
        target_run = seeded_runs[0]
        target_row = history.locator(
            f"[data-role='detail-run-item'][data-report-key='{target_run.urlsafe_key}']"
        )
        expect(target_row).to_be_visible()
        with expect_successful_response(
            user.page,
            method="DELETE",
            path=f"/automations/{automation.urlsafe_key}/history/{target_run.urlsafe_key}",
        ):
            target_row.locator("[data-role='detail-delete-run']").click()

        expect(target_row).to_have_count(0)
        expect(run_items).to_have_count(2)
        assert Entities.fetch_one(target_run.key, request=Fetch.direct()) is None

        # Clear run history asks for confirmation, then clears in place without reload.
        history.locator("[data-role='detail-clear-history']").click()
        confirm_dialog = user.locate("dialog[data-role='confirm-clear-history']")
        expect(confirm_dialog).to_be_visible()
        confirm_dialog.get_by_role("button", name="Cancel", exact=True).click()
        expect(confirm_dialog).to_have_count(0)
        expect(run_items).to_have_count(2)

        history.locator("[data-role='detail-clear-history']").click()
        confirm_dialog = user.locate("dialog[data-role='confirm-clear-history']")
        expect(confirm_dialog).to_be_visible()
        with expect_successful_response(
            user.page,
            method="DELETE",
            path=f"/automations/{automation.urlsafe_key}/history",
        ):
            confirm_dialog.locator(
                "[data-role='confirm-clear-history-submit']"
            ).click()

        expect(confirm_dialog).to_have_count(0)
        expect(history.locator("[data-role='detail-history-empty']")).to_be_visible()
        expect(history.locator("[data-role='detail-run-item']")).to_have_count(0)
        expect(user.locate("#lp-toast-region")).to_contain_text("Run history cleared.")
        for remaining in seeded_runs[1:]:
            assert Entities.fetch_one(remaining.key, request=Fetch.direct()) is None

        # Delete automation via Modal: Escape and Cancel leave intact; Delete redirects to /.
        menu = _open_automation_menu(user)
        menu.get_by_role("menuitem", name="Delete", exact=True).click()
        modal = Modal(user.page)
        expect(modal.element).to_be_visible()
        modal.dismiss_escape()
        assert Entities.fetch_one(automation.key, request=Fetch.direct()) is not None

        menu = _open_automation_menu(user)
        menu.get_by_role("menuitem", name="Delete", exact=True).click()
        expect(modal.element).to_be_visible()
        modal.close()
        assert Entities.fetch_one(automation.key, request=Fetch.direct()) is not None

        menu = _open_automation_menu(user)
        menu.get_by_role("menuitem", name="Delete", exact=True).click()
        expect(modal.element).to_be_visible()
        with (
            user.page.expect_navigation(),
            expect_successful_response(
                user.page,
                method="DELETE",
                path=f"/automations/{automation.urlsafe_key}",
            ),
        ):
            modal.delete()

        expect(user.page).to_have_url(re.compile(r"/$"))
        expect(user.page).to_have_title("Home")
        assert Entities.fetch_one(automation.key, request=Fetch.direct()) is None
    finally:
        user.mobile = False
        _delete_entities(*(run.key for run in seeded_runs), automation.key)


# @template home/automations.html::automation_list
# @template home/automations.html::automation_item
# @template layouts/delete.html::delete_action
def test_home_automation_list_delete_removes_in_place_and_syncs_reports(
    get_admin, get_user
):
    suffix = _suffix()
    user = get_user(
        UserDefinition(
            name=f"Home Auto Delete {suffix}",
            email=f"home-auto-delete-{suffix}@example.test",
            ai_access=AI.CREATE,
        ),
        creator=get_admin(),
    )
    owner = _owner(user)
    automation = Entities.AUTOMATION.create(
        user=owner,
        name=f"Home Deletable Auto {suffix}",
        prompt="Create a daily summary plan.",
        trigger="manual",
        execution_mode="review",
        inputs={"types": []},
        delivery={"notify": False, "email_self": False, "skip_if_empty": False},
        enabled=True,
    )
    Entities.save(automation)

    review_report = Entities.REPORT.create(
        {
            "parent": automation,
            "user": owner,
            "name": f"Needs Review Plan {suffix}",
            "instructions": automation.prompt,
            "origin": "automation",
            "automation_manifest": {
                "automation_key": automation.urlsafe_key,
                "automation_name": automation.name,
                "trigger_source": "manual",
                "execution_mode": "review",
            },
            "status": "ready",
            "pending": False,
            "summary": "Reviewable automation plan.",
            "proposal": {
                "summary": "Reviewable automation plan.",
                "actions": [{"type": "needs_review", "data": {}}],
            },
        }
    )
    Entities.save(review_report)
    automation.last_status = "needs_review"
    automation.last_report_key = review_report.urlsafe_key
    Entities.save(automation)
    Entities.touch(owner)

    try:
        home = user.go(SitePages.HOME)
        reports_panel = home.report_list
        expect(reports_panel.get_by_role("link", name=review_report.name)).to_be_visible()

        list_panel = _open_automation_list(user, home)
        row = list_panel.locator(
            f"[data-role='automation-item'][data-automation-key='{automation.urlsafe_key}']"
        )
        expect(row).to_be_visible()
        delete_trigger = row.locator("button[lp-delete]")
        expect(delete_trigger).to_be_visible()

        # Escape and Cancel preserve the automation.
        delete_trigger.click()
        modal = Modal(user.page)
        expect(modal.element).to_be_visible()
        modal.dismiss_escape()
        expect(row).to_be_visible()
        assert Entities.fetch_one(automation.key, request=Fetch.direct()) is not None

        delete_trigger.click()
        expect(modal.element).to_be_visible()
        modal.close()
        expect(row).to_be_visible()
        assert Entities.fetch_one(automation.key, request=Fetch.direct()) is not None

        # Confirming delete removes the card in place on Home and clears its review report.
        delete_trigger.click()
        expect(modal.element).to_be_visible()
        with expect_successful_response(
            user.page,
            method="DELETE",
            path=f"/automations/{automation.urlsafe_key}",
        ):
            modal.delete()

        expect(modal.element).to_be_hidden()
        expect(user.page).to_have_url(re.compile(r"/$"))
        expect(row).to_have_count(0)
        expect(list_panel).to_contain_text("No automations yet")
        expect(
            reports_panel.get_by_role("link", name=review_report.name)
        ).to_have_count(0)
        assert Entities.fetch_one(automation.key, request=Fetch.direct()) is None
        assert Entities.fetch_one(review_report.key, request=Fetch.direct()) is None
    finally:
        _delete_entities(review_report.key, automation.key)
