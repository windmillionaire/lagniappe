"""
Tests for task completion history from the page task row.

Verified against:
- lagniappe/web/templates/pages/tasks.html
- lagniappe/web/routes/tasks/main.py
- src/script/widgets/taskHistory.ts
- lagniappe/core/entities/task.py
"""

from dataclasses import replace
import re
import json
from datetime import datetime, timedelta, UTC
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from lagniappe.core.definitions import Fetch, FetchReason
from lagniappe.core.entities import Entities
from lagniappe.core.tools.tasks.ordering import page_task_roots
from lagniappe.core.tools.forms.drafts import archive_form_generation
from testing.definitions import ModelTasks, Pages, Tasks
from testing.resources import Page, Task
from testing.utility.network import (
    expect_successful_response,
    multipart_form_fields,
    scoped_browser_route,
)

pytestmark = pytest.mark.e2e


def _delete_entities(*items):
    for item in items:
        if item is None:
            continue
        key = item.key if hasattr(item, "key") else None
        if not key:
            continue
        saved = Entities.fetch_one(key, request=Fetch.direct())
        if saved is not None:
            Entities.delete(saved)


def _complete_then_uncomplete(task, *, reload=True):
    task.complete()
    assert task.completed
    task.uncomplete()
    assert not task.completed
    history_toggles = task.element.locator("button[lp-control='history']")
    expect(history_toggles).to_have_count(1)
    expect(
        task.element.locator("button[lp-control='history']:visible")
    ).to_have_count(1)
    expect(task.element.locator(Task.TASK_HISTORY)).to_have_count(1)
    if reload:
        task.user.reload()
        task.wait_for_load()


def _open_history(task):
    task._wait_for_page_task_list()
    task._close_task()
    history_toggle = task.element.locator(Task.TASK_HISTORY_TOGGLE)
    expect(history_toggle).to_be_visible()
    with expect_successful_response(
        task.user.page,
        method="GET",
        path=f"/tasks/{task.key}/history",
    ) as history_response:
        history_toggle.click()
    assert history_response.value.headers["cache-control"] == "no-store"

    history = task.element.locator(Task.TASK_HISTORY)
    expect(history).to_be_visible()
    expect(
        history.locator("[data-role='history-group'] table[data-card-table='true']").first
    ).to_be_visible()
    return history


def _open_history_visibility(history):
    toggle = history.locator("[data-role='embedded-table-visibility']")
    expect(toggle).to_be_visible()
    toggle.click()

    controller = history.locator("[data-role='columns-popover']")
    expect(controller).to_be_visible()
    return controller


# @template tasks/history.html::completion_history
# @template pages/tasks.html::task_form
def test_completion_views_follow_generation_and_archive_original_answers(get_admin, get_user):
    """Uncompletion archives the displayed answers after an optional original view."""
    from testing.resources.form import Form

    user = get_admin()
    suffix = uuid4().hex[:8]
    parent = Page(
        user=user,
        definition=replace(
            Pages.test_create_page_task.value.definition,
            name=f"Completion definitions page {suffix}",
        ),
    ).create()
    form = Entities.FORM.create({
        "name": f"Completion definitions {suffix}", "form-type": "task",
        "schema": [
            {"id": "note", "type": "input", "title": "Original question"},
            {"id": "intro", "type": "html", "title": "Instructions"},
        ],
    })
    form.set_html_field("intro", "<p>Original instructions</p>")
    form.save()
    original_version = form.version
    original_generation = form.generation
    resources = []
    try:
        for name in (
            "Unopened completion", "Original completion", "Modified completion",
            "Archived completion",
        ):
            entity = Entities.TASK.create({
                "name": f"{name} {suffix}", "page": parent.entity, "form": form,
                "submission": {"note": "Original answer"},
            })
            entity = Entities.fetch_one(entity, request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS))
            entity.save()
            resource = Task(user=user)
            resource.entity = entity
            resource.mark_completed()
            resources.append(resource)
        *live_completions, archived = resources
        archived.entity = Entities.fetch_one(
            archived.key,
            request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
        )
        archived.entity.uncomplete()
        archived.entity.save()

        form_resource = Form(user=user)
        form_resource.entity = form
        builder = form_resource.builder
        builder.model.locator("[id='note']").click()
        builder.settings.locator("input[name='title']").fill("Updated question")
        builder.model.locator("[id='intro']").click()
        builder.open_condition("html", role="edit")
        editor = builder.condition.locator("[data-role='editor'] .ProseMirror")
        expect(editor).to_have_attribute("contenteditable", "true")
        editor.fill("Updated instructions")
        editor.blur()
        builder.condition.locator("button[data-role='close']").click()
        builder.save()
        saved_form = Entities.fetch_one(form.key, request=Fetch.root())
        assert saved_form.version != original_version
        assert saved_form.generation == original_generation

        user.go(live_completions[0])
        compatible_form = live_completions[0].task_form
        expect(compatible_form).to_contain_text("Updated question")
        expect(compatible_form).to_contain_text("Updated instructions")
        expect(compatible_form.locator("[data-role='view-original-completion']")).to_have_count(0)
        expect(compatible_form.locator("button[type='submit'], input[type='submit']")).to_have_count(0)
        expect(compatible_form.locator("[data-role='original-completion-controls']")).to_have_count(0)
        user.go(archived)
        history = _open_history(archived)
        expect(history.get_by_role("button", name=re.compile("View completion"))).to_have_count(0)
        expect(history.locator("[data-role='completion-detail']")).to_have_count(0)
        original_history_key = history.locator("tbody tr[lp-entity]").get_attribute("data-key")
        controller = _open_history_visibility(history)
        controller.get_by_role("checkbox", name="Updated question", exact=True).check()
        note_cell = history.locator("td[data-column='note']")
        expect(note_cell).to_be_visible()
        expect(note_cell).to_have_attribute("data-label", "Updated question")
        expect(note_cell).to_have_text("Original answer")

        # Controlled generation fixture for the two completion read surfaces.
        # The real conversion engine has separate builder/job coverage; ordinary
        # saves correctly reject these synthetic generation jumps now.
        form = Entities.fetch_one(form.key, request=Fetch.root())
        archive_form_generation(form).save()
        form.schema = [
            {"id": "note", "type": "input", "title": "Next generation question"},
            {"id": "intro", "type": "html", "title": "Instructions"},
        ]
        form.set_html_field("intro", "<p>Next generation instructions</p>")
        form.save()
        form.generation = 1
        Entities.save_root(form, property_mask=("generation",))
        from lagniappe.core.tools.database.utility import save_mutations

        for live in live_completions:
            live.entity = Entities.fetch_one(live.key, request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS))
            live.entity.db["submission"] = json.dumps({"note": "Current converted answer"})
            live.entity.db["generation"] = 1
            save_mutations([(live.entity, ("submission", "generation"))])
            live.entity.save()

        for live, choice in zip(live_completions, ("unopened", "original", "modified"), strict=True):
            completion_path = f"/tasks/{live.key}/completion-details"
            completion_requests = []

            def track_completion_request(request, *, completion_path=completion_path, completion_requests=completion_requests):
                if request.method == "GET" and request.url.split("?", 1)[0].endswith(completion_path):
                    completion_requests.append(request)

            user.page.on("request", track_completion_request)
            try:
                user.go(live)
                task_form = live.task_form
                current_question = task_form.get_by_text("Next generation question", exact=True)
                current_answer = task_form.get_by_text("Current converted answer", exact=True)
                current_instructions = task_form.get_by_text("Next generation instructions", exact=True)
                expect(current_question).to_be_visible()
                expect(current_answer).to_be_visible()
                expect(current_instructions).to_be_visible()
                expect(task_form.locator("button[type='submit'], input[type='submit'], [data-role='archive-completion']")).to_have_count(0)
                expect(task_form.locator("input:not([type='hidden']):not([type='radio']), textarea, [contenteditable='true']")).to_have_count(0)

                warning = task_form.locator("[data-role='submission-changed-warning']")
                expect(warning).to_be_visible()
                expect(warning).to_contain_text("This form was modified after this task was completed.")
                original_button = task_form.get_by_role("button", name="View Original Submission", exact=True)
                expect(original_button).to_be_visible()
                choices = warning.get_by_role("group", name="When Reopened", include_hidden=True)
                expect(choices).to_be_hidden()
                original = task_form.locator("[data-role='original-completion-detail']")
                expect(original).to_be_hidden()

                if choice != "unopened":
                    with expect_successful_response(user.page, method="GET", path=completion_path) as original_response:
                        original_button.click()
                    assert original_response.value.headers["cache-control"] == "no-store"
                    expect(warning).to_be_visible()
                    expect(original_button).to_be_visible()
                    expect(choices).to_be_visible()
                    save_original = choices.get_by_role("radio", name="Archive original submission", exact=True)
                    save_modified = choices.get_by_role("radio", name="Archive modified submission", exact=True)
                    expect(save_original).to_be_checked()
                    expect(save_modified).not_to_be_checked()
                    expect(original).to_be_visible()
                    expect(original).to_contain_text("Updated question")
                    expect(original).to_contain_text("Original answer")
                    expect(original).to_contain_text("Updated instructions")
                    expect(original).not_to_contain_text("Current converted answer")
                    expect(original.locator("input:not([type='hidden']), textarea, [contenteditable='true']")).to_have_count(0)
                    expect(current_question).to_be_hidden()
                    expect(current_answer).to_be_hidden()
                    expect(current_instructions).to_be_hidden()

                    # The persistent link can show the loaded original again
                    # after previewing the modified values, without a second fetch.
                    save_modified.check()
                    expect(current_answer).to_be_visible()
                    original_button.click()
                    expect(save_original).to_be_checked()
                    expect(original).to_be_visible()
                    expect(current_answer).to_be_hidden()

                    if choice == "modified":
                        # Only the final selected radio should determine the
                        # archived values, even after viewing both forms again.
                        for selected in (save_modified, save_original, save_modified):
                            selected.check()
                            expect(selected).to_be_checked()
                            if selected == save_original:
                                expect(original).to_be_visible()
                                expect(current_question).to_be_hidden()
                                expect(current_answer).to_be_hidden()
                                expect(current_instructions).to_be_hidden()
                            else:
                                expect(original).to_be_hidden()
                                expect(current_question).to_be_visible()
                                expect(current_answer).to_be_visible()
                                expect(current_instructions).to_be_visible()
                    expect(task_form.locator("button[type='submit'], input[type='submit'], [data-role='archive-completion']")).to_have_count(0)

                with expect_successful_response(user.page, method="PUT", path=f"/tasks/{live.key}/update") as uncomplete_response:
                    parent.uncomplete_task(live)
                fields = dict(multipart_form_fields(uncomplete_response.value.request))
                expected_choice = "original" if choice == "original" else "modified"
                assert fields.get("completion_submission", "modified") == expected_choice
                assert len(completion_requests) == (0 if choice == "unopened" else 1)
            finally:
                user.page.remove_listener("request", track_completion_request)

            expect(live.element).to_have_attribute("data-completed", "false")
            expect(live.element.locator("[data-role='original-completion-controls']")).to_have_count(0)
            expect(live.task_form.locator("input[name='note']")).to_have_value("")
            history = _open_history(live)
            expected_generation = "0" if choice == "original" else "1"
            expect(history.locator("[data-role='history-group']")).to_have_attribute("data-generation", expected_generation)
            expect(history.get_by_role("button", name=re.compile("View completion"))).to_have_count(0)
            expect(history.locator("[data-role='completion-detail']")).to_have_count(0)
            controller = _open_history_visibility(history)
            controller.locator("input[type='checkbox'][name='note']").check()
            answer = history.locator("td[data-column='note']")
            expect(answer).to_be_visible()
            if choice == "original":
                expect(answer).to_have_attribute("data-label", "Updated question")
                expect(answer).to_have_text("Original answer")
            else:
                expect(answer).to_have_attribute("data-label", "Next generation question")
                expect(answer).to_have_text("Current converted answer")
            expect(history.locator("tbody input:not([type='hidden']), tbody textarea, tbody [contenteditable='true'], button[type='submit']")).to_have_count(0)

        # Original answers may be archived after a newer generation's answers.
        # They still belong to one original-generation table, not another run.
        archived.entity = Entities.fetch_one(
            archived.key,
            request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
        )
        completed_on = datetime.now(UTC)
        later_histories = []
        for offset, generation, answer in (
            (1, 1, "Middle converted answer"),
            (2, 0, "Latest original answer"),
        ):
            record = Entities.TASK_HISTORY.create(archived.entity, {
                "submission": {"note": answer},
                "generation": generation,
                "completed_on": completed_on,
                "created": completed_on + timedelta(seconds=offset),
            })
            record.save()
            later_histories.append(record)
        user.go(archived)
        history = _open_history(archived)
        groups = history.locator("[data-role='history-group']")
        expect(groups).to_have_count(2)
        expect(groups.nth(0)).to_have_attribute("data-generation", "0")
        expect(groups.nth(1)).to_have_attribute("data-generation", "1")
        expect(
            history.locator("[data-role='history-group'] table[data-card-table='true']")
        ).to_have_count(2)
        expect(history.locator("[data-role='completion-entry'], [data-role='completion-detail']")).to_have_count(0)
        for generation, title, keys, answers in (
            (0, "Updated question", [later_histories[1].urlsafe_key, original_history_key], ["Latest original answer", "Original answer"]),
            (1, "Next generation question", [later_histories[0].urlsafe_key], ["Middle converted answer"]),
        ):
            group = history.locator(f"[data-role='history-group'][data-generation='{generation}']")
            controller = _open_history_visibility(group)
            controller.locator("input[type='checkbox'][name='note']").check()
            expect(group.locator("td[data-column='note']").first).to_have_attribute("data-label", title)
            rows = group.locator("tbody > tr[lp-entity]")
            expect(rows).to_have_count(len(keys))
            for position, key in enumerate(keys):
                expect(rows.nth(position)).to_have_attribute("data-key", key)
            expect(group.locator("td[data-column='note']")).to_have_text(answers)
    finally:
        _delete_entities(*resources, parent, form)


def _create_combine_task(
    user,
    page,
    name,
    *,
    model=None,
    form=None,
    submission=None,
    completed_on=None,
):
    entity = Entities.TASK.create(
        {
            "name": name,
            "description": f"History retained from {name}",
            "page": page,
            "model": model,
            "form": form,
            "submission": submission,
        }
    )
    entity = Entities.fetch_one(
        entity,
        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
    )
    if completed_on:
        entity.complete(user=user.entity)
        entity.completed_on = completed_on
    entity.save()

    resource = Task(user=user)
    resource.entity = entity
    return resource


def _open_combine_form(user, task):
    task.wait_for_load()
    trigger = task.element.get_by_role("button", name="Task actions")
    trigger.evaluate("el => el.scrollIntoView({ block: 'center' })")
    trigger.click()
    menu = user.page.get_by_role("menu", name="Task actions")
    expect(menu).to_be_visible()
    action = menu.get_by_role("menuitem", name="Combine with Task")
    expect(action).to_have_attribute("data-kind", "task")
    with user.page.expect_response(
        lambda response: response.url.split("?", 1)[0]
        .rstrip("/")
        .endswith("/combine")
        and response.request.method == "GET"
    ) as response_info:
        action.click()

    assert response_info.value.headers.get("cache-control") == "no-store"

    combine_form = task.element.locator("[data-widget='TaskCombine']")
    expect(combine_form).to_be_visible()
    expect(combine_form).to_have_attribute("rendered", "")
    return combine_form


# @template cell.html::cell
# @template tasks/history.html::completion_history
# @template pages/tasks.html::task_history
# @style table.thead.th
def test_task_history_appears_after_completion_cycle(get_admin, get_user):
    user = get_admin()
    task_name = f"History Task {uuid4().hex}"
    task = _create_combine_task(
        user,
        Pages.test_create_page_task.get(user).entity,
        task_name,
    )
    task.definition = replace(
        Tasks.test_history_task.value.definition,
        name=task_name,
    )
    attachment_name = f"History Attachment {uuid4().hex}"
    attachment = Entities.FILE.create(
        data={"name": attachment_name, "filename": "history-attachment.txt"}
    )
    attachment.save()
    try:
        task.entity.description = "History task completion description"
        task.entity.properties.files.add(attachment)
        task.entity.save()
        user.go(task)

        _complete_then_uncomplete(task)
        expect(task.element.locator("[data-role='saved-files']")).to_have_count(0)
        history = _open_history(task)

        expect(history).to_have_css("outline-style", "none")
        group = history.locator("[data-role='history-group']")
        expect(group).to_have_css("border-top-width", "0px")
        expect(group).to_have_css("outline-style", "none")
        frame = group.locator("[data-role='history-table-frame']")
        expect(frame).to_have_css("border-top-width", "1px")
        expect(frame).to_have_css("border-top-style", "solid")
        expect(frame).to_have_css("border-top-left-radius", "6px")
        expect(frame).to_have_css(
            "background-color",
            re.compile(r"^(?:rgb\(255,\s*255,\s*255\)|oklch\(1\s+0\s+0\))$"),
        )
        expect(group.locator("thead")).to_be_visible()
        expect(history.get_by_role("button", name=re.compile("View completion"))).to_have_count(0)
        expect(history.locator("[data-role='completion-detail']")).to_have_count(0)

        expect(history.locator("td[data-column='completed_on']")).to_be_visible()
        expect(history.locator("td[data-column='name']")).to_be_visible()
        expect(history.locator("td[data-column='description']")).to_be_visible()
        expect(history.locator("td[data-column='completed_by']")).to_be_hidden()
        expect(history.locator("td[data-column='files']")).to_be_hidden()
        expect(history.locator("tbody tr")).not_to_have_count(0)
        expect(history.locator("tbody")).to_contain_text(task_name)
        expect(history.locator("tbody")).to_contain_text(
            "History task completion description"
        )
        expect(history.locator("tbody")).to_contain_text(attachment_name)
        attachment_link = history.locator("td[data-column='files'] a").filter(
            has_text=attachment_name
        )
        expect(attachment_link).to_be_hidden()
        expect(attachment_link).to_have_attribute("href", re.compile(r"/files/.+"))
    finally:
        _delete_entities(task, attachment)


# @template pages/tasks.html::task
# @template pages/tasks.html::task_form
# @template pages/tasks.html::task_history
def test_reopening_discards_inactive_history_until_next_click(get_admin, get_user):
    user = get_admin()
    parent = Pages.test_create_page_task.get(user)
    form = Entities.FORM.create({
        "name": f"History refresh {uuid4().hex[:8]}", "form-type": "task",
        "schema": [{"id": "answer", "type": "input", "title": "Answer"}],
    })
    form.save()
    task = _create_combine_task(
        user, parent.entity, f"History refresh {uuid4().hex[:8]}",
        form=form, submission={"answer": "First completion"},
    )
    try:
        user.go(task)
        parent.complete_task(task)
        parent.uncomplete_task(task)
        history = _open_history(task)
        expect(history.locator("tbody tr[lp-entity]")).to_have_count(1)
        controller = _open_history_visibility(history)
        expect(
            controller.get_by_role("checkbox", name="Completed On", exact=True)
        ).to_be_visible()
        history.locator("[data-role='embedded-table-visibility']").click()
        expect(controller).to_be_hidden()

        task.task_form.locator("input[name='answer']").fill("Second completion")
        parent.complete_task(task)
        expect(task.element).to_have_attribute("data-open", "false")
        history = _open_history(task)
        expect(history.locator("tbody tr[lp-entity]")).to_have_count(1)
        expect(task.task_form).to_contain_text("Second completion")
        expect(history).to_be_hidden()
        expect(history.locator("tbody tr[lp-entity]")).to_have_count(1)

        history_requests = []
        history_path = f"/tasks/{task.key}/history"

        def track_history(request):
            if request.method == "GET" and request.url.split("?", 1)[0].endswith(history_path):
                history_requests.append(request)

        user.page.on("request", track_history)
        try:
            parent.uncomplete_task(task)
            expect(task.element).to_have_attribute("data-completed", "false")
            expect(task.element).to_have_attribute("data-open", "false")
            expect(task.element.locator(Task.CHIP_TRAY)).not_to_have_attribute(
                "data-tray-open", "true"
            )
            expect(task.element.locator("[data-role='chip-drawer']:visible")).to_have_count(0)
            expect(task.element.locator(Task.TASK_FORM)).to_be_hidden()
            expect(task.task_form.locator("input[name='answer']")).to_have_value("")
            expect(history).to_be_hidden()
            assert history_requests == [], "Reopening must not fetch History"

            refreshed = _open_history(task)
            assert len(history_requests) == 1
            expect(refreshed.locator("tbody tr[lp-entity]")).to_have_count(2)
            controller = _open_history_visibility(refreshed)
            controller.get_by_role("checkbox", name="Answer", exact=True).check()
            expect(refreshed.locator("td[data-column='answer']")).to_have_text(
                ["Second completion", "First completion"]
            )
            refreshed.locator("[data-role='embedded-table-visibility']").click()
            expect(controller).to_be_hidden()

            # Uncompleting directly while History is open closes the row and hides History.
            task._close_task()
            parent.complete_task(task)
            expect(task.element).to_have_attribute("data-open", "false")
            open_history = _open_history(task)
            expect(open_history.locator("tbody tr[lp-entity]")).to_have_count(2)

            parent.uncomplete_task(task)
            expect(task.element).to_have_attribute("data-completed", "false")
            expect(task.element).to_have_attribute("data-open", "false")
            expect(task.element.locator(Task.CHIP_TRAY)).not_to_have_attribute(
                "data-tray-open", "true"
            )
            expect(task.element.locator("[data-role='chip-drawer']:visible")).to_have_count(0)
            expect(task.element.locator(Task.TASK_HISTORY)).to_be_hidden()

            final_history = _open_history(task)
            expect(final_history.locator("tbody tr[lp-entity]")).to_have_count(3)
        finally:
            user.page.remove_listener("request", track_history)
    finally:
        _delete_entities(task, form)


# @template pages/tasks.html::task
# @template pages/tasks.html::task_form
def test_completion_waits_for_acceptance_and_moves_closed_task(get_admin, get_user, browser_failures):
    user = get_admin()
    parent = Pages.test_create_page_task.get(user)
    form = Entities.FORM.create({
        "name": f"Completion transition {uuid4().hex[:8]}", "form-type": "task",
        "schema": [{"id": "answer", "type": "input", "title": "Answer"}],
    })
    form.save()
    task = _create_combine_task(
        user, parent.entity, f"Completion transition {uuid4().hex[:8]}", form=form,
    )
    try:
        user.go(task)
        task.task_form.locator("input[name='answer']").fill("Keep this answer")
        row = user.locate(f"li[lp-component][data-key='{task.key}']")
        path = f"/tasks/{task.key}/update"
        held = []

        def hold_update(route):
            held.append(route)

        with scoped_browser_route(user.page.context, f"**{path}", hold_update):
            for completed in (False, True):
                # Hold the response in each direction: the current form stays open,
                # and a server rejection must preserve it and its entered values.
                for rejected in (True, False):
                    with user.page.context.expect_event(
                        "request",
                        predicate=lambda request: request.method == "PUT" and request.url.endswith(path),
                    ):
                        row.locator("[data-role='complete-toggle']").click()
                    expect(row).to_have_attribute("data-completed", str(completed).lower())
                    expect(row).to_have_attribute("data-open", "TaskForm")
                    expect(row.locator(Task.TASK_FORM)).to_be_visible()
                    assert len(held) == 1
                    pending = held.pop()
                    if rejected:
                        with browser_failures.expect_http_error(user, status=422, path=path):
                            pending.fulfill(
                                status=422, content_type="text/plain",
                                body="Completion change rejected; review your answer.",
                            )
                            expect(row.locator("[data-role='error']:visible")).to_contain_text(
                                "Completion change rejected"
                            )
                        expect(row).to_have_attribute("data-open", "TaskForm")
                        expect(row).to_have_attribute("data-completed", str(completed).lower())
                        if completed:
                            expect(row.locator(Task.TASK_FORM)).to_contain_text("Keep this answer")
                        else:
                            expect(row.locator("input[name='answer']")).to_have_value("Keep this answer")
                    else:
                        with expect_successful_response(
                            user.page, method="PUT", path=path, entity_key=task.key,
                        ):
                            pending.continue_()
                        expect(row).to_have_attribute("data-completed", str(not completed).lower())
                        expect(row).to_have_attribute("data-open", "false")
                        expect(row.locator(Task.TASK_FORM)).to_be_hidden()

                destination = parent.active_task_list if completed else parent.completed_task_list
                task.element = destination.get_item(task)
                expect(task.element).to_be_visible()
                if not completed:
                    expect(task.task_form).to_contain_text("Keep this answer")
    finally:
        _delete_entities(task, form)


# @template pages/tasks.html::task_tab
def test_task_history_visibility_persists_after_reload(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_history_form_task.get(user)
    task.entity = Entities.fetch_one(
        task.key,
        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
    )
    task.entity.submission = {"input-textab12": "Persisted history text"}
    task.entity.save()
    user.go(task)

    _complete_then_uncomplete(task, reload=False)

    history = _open_history(task)
    form_column = history.locator("td[data-column='input-textab12']")
    expect(form_column).to_be_hidden()

    controller = _open_history_visibility(history)
    form_column_toggle = controller.locator(
        "input[type='checkbox'][name='input-textab12']"
    )
    expect(form_column_toggle).not_to_be_checked()
    form_column_toggle.set_checked(True)
    expect(form_column).to_be_visible()

    user.reload()
    task.wait_for_load()

    history = _open_history(task)
    expect(history.locator("td[data-column='completed_on']")).to_be_visible()
    expect(history.locator("td[data-column='input-textab12']")).to_be_visible()
    expect(history.locator("tbody tr")).not_to_have_count(0)

    controller = _open_history_visibility(history)
    expect(
        controller.locator("input[type='checkbox'][name='input-textab12']")
    ).to_be_checked()


# @template pages/tasks.html::task_form
def test_task_form_field_fills_from_latest_history(get_admin, get_user):
    """History restores this submission only; the next cycle starts empty."""
    user = get_admin()
    task = Tasks.test_history_fill_task.get(user)
    saved_settings = {
        name: task.entity.db.get(name)
        for name in ("form", "page", "name", "description")
    }
    assert not task.entity.has_history
    history_requests = []

    def record_history_request(request):
        if f"/tasks/{task.key}/history/latest-submission" in request.url:
            history_requests.append(request.url)

    user.page.context.on("request", record_history_request)
    try:
        user.go(task)
        expect(task.task_form).to_have_attribute("initialized", "")
        expect(task.task_form.locator("[data-role='history-fill']")).to_have_count(0)
        assert history_requests == [], "A Task without history must not fetch it"
    finally:
        user.page.context.remove_listener("request", record_history_request)

    _complete_then_uncomplete(task, reload=False)

    task_form = task.task_form
    text_field = task_form.locator("[id^='input-textab12'].form-element")
    expect(text_field).to_be_visible()
    fill_button = text_field.locator("[data-role='history-fill']")
    expect(fill_button).to_be_visible()
    expect(text_field.locator("input")).to_have_value("")

    number_field = task_form.locator("[id^='input-numgh78'].form-element")
    number_fill_button = number_field.locator("[data-role='history-fill']")
    expect(number_fill_button).to_be_visible()
    expect(number_field.locator("input")).to_have_value("")

    empty_field = task_form.locator("[id^='input-datecd34'].form-element")
    expect(empty_field.locator("[data-role='history-fill']")).to_have_count(0)

    fill_button.click()
    expect(text_field).to_contain_text("Historical text value")
    expect(number_field).to_be_visible()
    number_fill_button.click()

    expect(text_field).to_contain_text("Historical text value")
    expect(text_field.locator("input")).to_have_value("Historical text value")
    expect(number_field.locator("input")).to_have_value("42")

    with expect_successful_response(
        user.page,
        method="PUT",
        path=f"/tasks/{task.key}/update",
        entity_key=task.key,
    ):
        task_form.locator("button[type='submit']:not([data-role])").click()

    user.reload()
    task.wait_for_load()
    task_form = task.task_form
    expect(task_form.locator("[name='input-textab12']")).to_have_value(
        "Historical text value"
    )
    expect(task_form.locator("[name='input-numgh78']")).to_have_value("42")

    _complete_then_uncomplete(task, reload=False)
    task_form = task.task_form
    expect(task_form.locator("[name='input-textab12']")).to_have_value("")
    expect(task_form.locator("[name='input-numgh78']")).to_have_value("")

    user.reload()
    task.wait_for_load()
    task_form = task.task_form
    expect(task_form.locator("[name='input-textab12']")).to_have_value("")
    expect(task_form.locator("[name='input-numgh78']")).to_have_value("")
    expect(task_form.locator("[id^='input-textab12'].form-element [data-role='history-fill']")).to_be_visible()
    expect(task_form.locator("[id^='input-numgh78'].form-element [data-role='history-fill']")).to_be_visible()

    saved_task = Entities.fetch_one(task.key, request=Fetch.root())
    assert {name: saved_task.db.get(name) for name in saved_settings} == saved_settings
    assert "default_submission" not in saved_task.db
    history = _open_history(task)
    expect(history.locator("tbody tr[lp-entity]")).to_have_count(2)


# @template pages/tasks.html::task_form
def test_history_fill_converts_selected_fields_and_reports_invalid_values(get_admin, get_user, browser_failures):
    user = get_admin()
    parent = Pages.test_create_page_task.get(user)
    source = [{"id": key, "type": "input", "input": "text", "title": title}
              for key, title in (("quantity", "Quantity"), ("invalid", "Invalid quantity"), ("notes", "Notes"))]
    form = Entities.FORM.create({
        "name": f"History conversion {uuid4().hex[:8]}", "form-type": "task", "schema": source,
    })
    form.save()
    task = Entities.TASK.create({
        "name": f"History conversion {uuid4().hex[:8]}", "page": parent.entity,
        "form": form, "submission": {"quantity": "7", "invalid": "not a number", "notes": "Keep this"},
    })
    task = Entities.fetch_one(task, request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS))
    task.save()
    try:
        task.complete(user=user.entity)
        task.save()
        # Archived-generation fixture; this story tests requesting individual old
        # answers after reopening. Builder/job conversion has its own browser story.
        archive_form_generation(form).save()
        form.schema = [{**field, "input": "number" if field["id"] != "notes" else "text"} for field in source]
        form.generation = 1
        from lagniappe.core.tools.database.utility import save_mutations

        save_mutations([(form, ("schema", "generation"))])
        task.db["generation"] = 1
        task.db["submission"] = json.dumps({"quantity": 7, "notes": "Keep this"})
        save_mutations([(task, ("generation", "submission"))])
        task.save()
        resource = Task(user=user)
        resource.entity = task
        user.go(resource)
        resource.task_form.get_by_role("button", name="View Original Submission", exact=True).click()
        expect(resource.task_form.get_by_role("radio", name="Archive original submission", exact=True)).to_be_checked()
        parent.uncomplete_task(resource)
        task_form = resource.task_form
        expect(task_form.get_by_text("Saved answers use a different form definition", exact=False)).to_have_count(0)
        expect(task_form.locator("[data-role='history-fill-error']")).to_have_count(0)
        fields = {key: task_form.locator(f"[id^='{key}-'].form-element") for key in ("quantity", "invalid", "notes")}
        for field in fields.values():
            expect(field.get_by_role("button", name="Fill from latest history", exact=True)).to_be_visible()

        route = f"/tasks/{task.urlsafe_key}/history/latest-submission"
        with expect_successful_response(user.page, method="GET", path=route):
            fields["quantity"].get_by_role("button", name="Fill from latest history", exact=True).click()
        expect(fields["quantity"].locator("input")).to_have_value("7")
        invalid_button = fields["invalid"].get_by_role("button", name="Fill from latest history", exact=True)
        with browser_failures.expect_http_error(user, status=422, path=route):
            with user.page.expect_response(lambda response: response.url.endswith(f"{route}?field=invalid")) as rejected:
                invalid_button.click()
            assert rejected.value.status == 422
            expect(task_form.locator("[data-role='error']")).to_have_text(
                'The saved value for "Invalid quantity" cannot be converted to the current field type.'
            )
        expect(fields["invalid"].locator("input")).to_have_value("")
        expect(invalid_button).to_be_enabled()
        fields["notes"].get_by_role("button", name="Fill from latest history", exact=True).click()
        expect(fields["notes"].locator("input")).to_have_value("Keep this")
        expect(task_form.locator("[data-role='error']")).to_be_hidden()
        expect(fields["quantity"].locator("input")).to_have_value("7")
        assert Entities.fetch_one(task.key, request=Fetch.root()).properties.submission.value == {}
        history = _open_history(resource)
        controller = _open_history_visibility(history)
        controller.get_by_role("checkbox", name="Invalid quantity", exact=True).check()
        expect(history.locator("td[data-column='invalid']")).to_have_text("not a number")
    finally:
        _delete_entities(task, form)


# @template pages/tasks.html::task_form
def test_task_history_fill_controls_cover_submission_elements(get_admin, get_user):
    user = get_admin()
    parent = Pages.test_create_page_task.get(user)
    suffix = uuid4().hex
    options = [
        {"label": "First option", "value": "first"},
        {"label": "Second option", "value": "second"},
    ]
    form = Entities.FORM.create(
        {"name": f"History Fill Matrix Form {suffix}", "form-type": "task"}
    )
    form.schema = [
        {
            "id": "history-text",
            "type": "input",
            "input": "text",
            "title": "Text",
        },
        {
            "id": "history-date",
            "type": "input",
            "input": "date",
            "title": "Date",
        },
        {
            "id": "history-time",
            "type": "input",
            "input": "time",
            "title": "Time",
        },
        {
            "id": "history-number",
            "type": "input",
            "input": "number",
            "title": "Number",
        },
        {
            "id": "history-email",
            "type": "input",
            "input": "email",
            "title": "Email",
        },
        {
            "id": "history-phone",
            "type": "input",
            "input": "tel",
            "title": "Phone",
        },
        {"id": "history-notes", "type": "textarea", "title": "Notes"},
        {"id": "history-checkbox", "type": "checkbox", "title": "Checkbox"},
        {
            "id": "history-radio",
            "type": "radio",
            "title": "Radio",
            "options": options,
        },
        {
            "id": "history-select",
            "type": "select",
            "title": "Select",
            "options": options,
        },
        {
            "id": "history-multiselect",
            "type": "select",
            "title": "Multiple Select",
            "multiple": True,
            "options": options,
        },
        {
            "id": "history-link",
            "type": "link",
            "title": "External Link",
            "location": "out",
        },
        {"id": "history-location", "type": "location", "title": "Location"},
        {
            "id": "history-table",
            "type": "table",
            "title": "Table",
            "columns": [
                {
                    "id": "history-row-note",
                    "type": "input",
                    "input": "text",
                    "title": "Row Note",
                }
            ],
        },
        {"id": "history-todo", "type": "todo", "title": "To-do List"},
        {
            "id": "history-signature",
            "type": "signature",
            "title": "Signature",
        },
    ]
    form.save()

    fillable_values = {
        "history-text": "Historical text",
        "history-date": "2026-08-15",
        "history-time": "13:45",
        "history-number": 42,
        "history-email": "history@example.com",
        "history-phone": "5551234567",
        "history-notes": "Historical notes",
        "history-checkbox": True,
        "history-radio": "second",
        "history-select": "first",
        "history-multiselect": ["first", "second"],
        "history-link": {
            "url": "https://example.com/history",
            "title": "History Link",
        },
        "history-location": {
            "id": "history-place",
            "name": "History Place",
            "address": "123 History Street, Test City",
        },
        "history-table": {"rows": [{"history-row-note": "Historical row"}]},
        "history-todo": {
            "items": [{"text": "Historical to-do", "checked": True}]
        },
    }
    task_entity = Entities.TASK.create(
        {
            "name": f"History Fill Matrix Task {suffix}",
            "page": parent.entity,
            "form": form,
            "submission": fillable_values,
        }
    )
    task_entity = Entities.fetch_one(
        task_entity,
        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
    )
    task_entity.save()
    task = Task(user=user)
    task.entity = task_entity

    try:
        user.go(task)
        parent.complete_task(task)
        parent.uncomplete_task(task)

        task_form = task.task_form
        for field_id in fillable_values:
            field = task_form.locator(f"[id^='{field_id}-'].form-element")
            expect(field).to_be_visible()
            history_fill = field.locator("[data-role='history-fill']")
            expect(history_fill).to_be_visible()
            expect(history_fill).to_have_attribute(
                "aria-label", "Fill from latest history"
            )
            expect(
                history_fill.locator("[data-icon='historyFill'] .icon-glyph")
            ).to_be_visible()

        signature = task_form.locator(
            "[id^='history-signature-'].form-element"
        )
        expect(signature).to_be_visible()
        expect(signature.locator("[data-role='history-fill']")).to_have_count(0)

        table = task_form.locator("[id^='history-table-'].form-element")
        expect(table.locator("tbody tr[data-index]")).to_have_count(0)
        table.locator("[data-role='history-fill']").click()
        expect(table.locator("tbody tr[data-index]")).to_have_count(1)
        expect(table).to_contain_text("Historical row")

        todo = task_form.locator("[id^='history-todo-'].form-element")
        expect(todo.locator("li[data-index]")).to_have_count(0)
        todo.locator("[data-role='history-fill']").click()
        expect(todo.locator("li[data-index]")).to_have_count(1)
        expect(todo).to_contain_text("Historical to-do")
        expect(todo.locator("[data-role='todo-check']")).not_to_be_checked()
    finally:
        Entities.delete(task_entity)
        Entities.delete(form)


# @template cell.html::table_cell
# @template controls.html::expand
# @template tasks/history.html::completion_history
def test_task_history_expands_table_submission_cell(get_admin, get_user):
    user = get_admin()
    task = Tasks.test_history_table_task.get(user)
    user.go(task)

    _complete_then_uncomplete(task, reload=False)
    history = _open_history(task)

    cell = history.locator("td[data-column='items']")
    expect(cell).to_be_hidden()
    controller = _open_history_visibility(history)
    controller.locator("input[type='checkbox'][name='items']").set_checked(True)
    history.locator("[data-role='embedded-table-visibility']").click()
    expect(cell).to_be_visible()
    expect(cell).to_contain_text("1 row")

    expand = cell.locator("button[data-role='expand']")
    expect(expand).to_be_visible()
    with user.page.expect_response("**/forms/*/expand-table-cell/items"):
        expand.click()

    expect(expand).to_have_attribute("data-open", "true")
    embedded = history.locator(
        "[data-role='history-group'] table[data-card-table='true'] > tbody > tr[data-embedded='true']"
    )
    expect(embedded).to_be_visible()
    expect(embedded).to_contain_text("Note")
    expect(embedded).to_contain_text("History row")


# @template pages/tasks.html::combine_form
def test_combine_task_form_filters_compatible_tasks(get_admin, get_user):
    user = get_admin()
    fixture = Tasks.test_history_task.get(user)
    page = fixture.entity.page
    model_one = ModelTasks.test_create_model_task.get(user).entity
    model_two = ModelTasks.test_create_model_task_with_form.get(user).entity

    created_tasks = []

    def track_task(*args, **kwargs):
        created = _create_combine_task(*args, **kwargs)
        created_tasks.append(created)
        return created

    try:
        no_model_source = track_task(user, page, "Combine no-model source")
        no_model_peer = track_task(user, page, "Combine no-model peer")
        modeled_peer = track_task(
            user, page, "Combine modeled distractor", model=model_one
        )
        user.go(no_model_source)

        combine_form = _open_combine_form(user, no_model_source)
        expect(
            combine_form.get_by_role("checkbox", name=no_model_peer.entity.name)
        ).to_be_visible()
        expect(
            combine_form.get_by_role("checkbox", name=modeled_peer.entity.name)
        ).to_have_count(0)

        late_no_model_peer = track_task(
            user, page, "Combine late no-model peer"
        )
        no_model_source._close_task()
        combine_form = _open_combine_form(user, no_model_source)
        expect(
            combine_form.get_by_role("checkbox", name=late_no_model_peer.entity.name)
        ).to_be_visible()

        modeled_source = track_task(
            user, page, "Combine modeled source", model=model_one
        )
        same_model_peer = track_task(
            user, page, "Combine same-model peer", model=model_one
        )
        other_model_peer = track_task(
            user, page, "Combine other-model peer", model=model_two
        )
        user.go(modeled_source)

        combine_form = _open_combine_form(user, modeled_source)
        expect(
            combine_form.get_by_role("checkbox", name=same_model_peer.entity.name)
        ).to_be_visible()
        expect(
            combine_form.get_by_role("checkbox", name=no_model_peer.entity.name)
        ).to_have_count(0)

        expect(
            combine_form.get_by_role("checkbox", name=other_model_peer.entity.name)
        ).to_have_count(0)

        linked_page = Pages.test_task_pages_move_target.get(user)
        linked_source = track_task(
            user, page, "Combine source shown on linked page"
        )
        linked_source.entity.linked_pages = [linked_page.entity]
        linked_source.entity.save()
        linked_page_peer = track_task(
            user, linked_page.entity, "Combine linked-page peer"
        )

        user.go(linked_page)
        _ = linked_page.task_list
        linked_source.wait_for_load()
        linked_trigger = linked_source.element.get_by_role(
            "button", name="Task actions"
        )
        linked_trigger.evaluate("el => el.scrollIntoView({ block: 'center' })")
        linked_trigger.click()
        linked_menu = user.page.get_by_role("menu", name="Task actions")
        expect(linked_menu).to_be_visible()
        expect(
            linked_menu.get_by_role("menuitem", name="Combine with Task")
        ).to_have_count(0)
        expect(
            linked_source.element.locator("[data-widget='TaskCombine']")
        ).to_have_count(0)
        user.page.keyboard.press("Escape")

        combine_form = _open_combine_form(user, linked_page_peer)
        expect(
            combine_form.get_by_role("checkbox", name=linked_source.entity.name)
        ).to_have_count(0)
        expect(
            combine_form.get_by_role("checkbox", name=no_model_peer.entity.name)
        ).to_have_count(0)

        # A task on a different page with the same form is excluded from combine targets.
        shared_form = model_two.form
        same_page_form_source = track_task(
            user, page, "Combine form source", form=shared_form
        )
        other_page_same_form = track_task(
            user, linked_page.entity, "Combine cross-page same form", form=shared_form
        )
        user.go(same_page_form_source)
        combine_form = _open_combine_form(user, same_page_form_source)
        expect(
            combine_form.get_by_role("checkbox", name=other_page_same_form.entity.name)
        ).to_have_count(0)
    finally:
        _delete_entities(*created_tasks)

# @template pages/tasks.html::combine_form
# @template pages/tasks.html::task
# @template tasks/history.html::completion_history
def test_combine_tasks_migrates_history_and_reconciles_task_delta(get_admin, get_user):
    user = get_admin()
    fixture = Tasks.test_history_form_task.get(user)
    base_page = Pages.test_create_page_task.get(user)
    page_resource = Page(
        user=user,
        definition=replace(
            base_page.definition,
            name=f"Combine Delta Page {uuid4().hex[:8]}",
        ),
    ).create()
    page = page_resource.entity
    form = fixture.entity.form
    created = []
    try:
        source = _create_combine_task(
            user,
            page,
            "Combine source archived",
            form=form,
            submission={"input-textab12": "Archived source submission"},
        )
        secondary = _create_combine_task(user, page, "Combine secondary current")
        winner = _create_combine_task(
            user,
            page,
            "Combine completed winner",
            completed_on=datetime(2026, 7, 1, tzinfo=UTC),
        )
        created.extend((source, secondary, winner))

        archived_attachment = Entities.FILE.create(
            data={
                "name": "Combine archived attachment",
                "filename": "combine-archived.txt",
            }
        )
        current_attachment = Entities.FILE.create(
            data={
                "name": "Combine current attachment",
                "filename": "combine-current.txt",
            }
        )
        Entities.save(archived_attachment, current_attachment)
        created.extend((archived_attachment, current_attachment))

        source.entity.properties.files.add(archived_attachment)
        source.entity.complete(user=user.entity)
        source.entity.completed_on = datetime(2026, 6, 1, tzinfo=UTC)
        source.entity.uncomplete()
        source.entity.name = "Combine source current"
        source.entity.submission = {"input-textab12": "Current source submission"}
        source.entity.properties.files.add(current_attachment)
        source.entity.save()
        source.entity = Entities.fetch_one(
            source.key,
            request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
        )
        user.go(source)
        combine_form = _open_combine_form(user, source)
        before_url = user.page.url
        combine_form.get_by_role("checkbox", name=secondary.entity.name).check()
        combine_form.get_by_role("checkbox", name=winner.entity.name).check()

        # Another client adds a Task after this browser loaded the list. The
        # combine response must not assume its order is entirely mounted here.
        concurrent = _create_combine_task(user, page, "Created while combining")
        created.append(concurrent)
        expect(user.locate(f"li[data-key='{concurrent.key}']")).not_to_be_attached()

        with user.page.expect_response(
            lambda response: response.url.split("?", 1)[0]
            .rstrip("/")
            .endswith("/combine")
            and response.request.method == "PUT"
        ) as response_info:
            combine_form.get_by_role("button", name="Combine Tasks").click()

        delta = response_info.value.json()["task_delta"]
        assert [update["key"] for update in delta["upsert"]] == [winner.key]
        assert set(delta["remove"]) == {source.key, secondary.key}
        assert delta["order"] == [task.urlsafe_key for task in page_task_roots(page)]

        assert user.page.url == before_url

        winner_row = user.locate(f"[data-key='{winner.key}']")
        expect(winner_row).to_be_attached()
        expect(winner_row).to_have_attribute("data-completed", "true")
        expect(user.locate(f"[data-key='{source.key}']")).not_to_be_attached()
        expect(user.locate(f"[data-key='{secondary.key}']")).not_to_be_attached()
        expect(user.locate(f"li[data-key='{concurrent.key}']")).to_be_visible()

        _ = page_resource.completed_task_list
        expect(winner_row).to_be_visible()
        winner.element = winner_row
        history = _open_history(winner)
        groups = history.locator("[data-role='history-group']")
        for name in (
            "Combine source archived",
            "Combine source current",
            "Combine secondary current",
        ):
            expect(history).to_contain_text(name)

        source_group = groups.filter(has_text="Combine source archived")
        expect(source_group).to_have_count(1)
        expect(source_group).to_contain_text("Combine source current")
        controller = _open_history_visibility(source_group)
        controller.locator("input[type='checkbox'][name='files']").set_checked(True)
        for attachment in (
            "Combine archived attachment",
            "Combine current attachment",
        ):
            expect(history.get_by_role("link", name=attachment)).to_be_visible()
    finally:
        _delete_entities(*created, page_resource)


# @template tasks/history.html::completion_history
# @template tasks/history.html::history_pager
# @template pages/tasks.html::task_history
def test_task_history_paginates_beyond_ten_entries_and_columns_escape(get_admin):
    user = get_admin()
    token = uuid4().hex[:8]
    page_resource = Page(
        user=user,
        definition=replace(
            Pages.test_create_page_task.value.definition,
            name=f"History Pagination Page {token}",
        ),
    ).create()
    task = _create_combine_task(
        user,
        page_resource.entity,
        f"History Pagination Task {token}",
    )
    extra_records = []
    try:
        base_time = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
        task.entity.description = "Completion entry 01"
        task.entity.complete(user=user.entity)
        task.entity.completed_on = base_time
        task.entity.uncomplete()
        task.entity.description = f"Active task after pagination seed {token}"
        task.entity.save()

        task_entity = Entities.fetch_one(
            task.key,
            request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
        )
        extra_records = [
            Entities.TASK_HISTORY.create(
                task_entity,
                {
                    "description": f"Completion entry {index:02d}",
                    "completed_on": base_time + timedelta(minutes=index),
                    "created": base_time + timedelta(minutes=index),
                },
            )
            for index in range(2, 13)
        ]
        Entities.save(*extra_records)

        user.go(task)
        history = _open_history(task)

        expect(history).to_contain_text("Showing 1–10 of 12 completions")
        pager = history.locator("[data-role='history-pagination']")
        expect(pager).to_be_visible()
        expect(pager).to_contain_text("1 / 2")
        prev_btn = pager.get_by_role("button", name="Previous history page")
        next_btn = pager.get_by_role("button", name="Next history page")
        expect(prev_btn).to_be_disabled()
        expect(next_btn).to_be_enabled()
        expect(history.locator("tbody > tr[lp-entity]")).to_have_count(10)
        expect(history.locator("td[data-column='description']")).to_have_text(
            [f"Completion entry {index:02d}" for index in range(12, 2, -1)]
        )

        # EmbeddedTableVisibility (Columns): Escape returns focus & syncs aria-expanded; outside click hides.
        vis_toggle = history.locator("[data-role='embedded-table-visibility']")
        columns_popover = history.locator("[data-role='columns-popover']")
        expect(vis_toggle).to_have_attribute("aria-expanded", "false")

        vis_toggle.click()
        expect(columns_popover).to_be_visible()
        expect(vis_toggle).to_have_attribute("aria-expanded", "true")
        columns_popover.locator("input[type='checkbox']").first.focus()
        user.page.keyboard.press("Escape")
        expect(columns_popover).to_be_hidden()
        expect(vis_toggle).to_have_attribute("aria-expanded", "false")
        expect(vis_toggle).to_be_focused()

        vis_toggle.click()
        expect(columns_popover).to_be_visible()
        expect(vis_toggle).to_have_attribute("aria-expanded", "true")
        user.locate(Page.PAGE_TITLE).click()
        expect(columns_popover).to_be_hidden()
        expect(vis_toggle).to_have_attribute("aria-expanded", "false")

        # Load page 2 via Next history page and verify remaining 2 entries render.
        history_path = f"/tasks/{task.key}/history"
        with expect_successful_response(
            user.page, method="GET", path=history_path, query={"page": "2"}
        ):
            next_btn.click()

        expect(history).to_contain_text("Showing 11–12 of 12 completions")
        pager = history.locator("[data-role='history-pagination']")
        expect(pager).to_contain_text("2 / 2")
        expect(history.locator("tbody > tr[lp-entity]")).to_have_count(2)
        expect(history.locator("td[data-column='description']")).to_have_text(
            ["Completion entry 02", "Completion entry 01"]
        )
        expect(
            pager.get_by_role("button", name="Next history page")
        ).to_be_disabled()
        prev_btn = pager.get_by_role("button", name="Previous history page")
        expect(prev_btn).to_be_enabled()

        # Return to page 1 and confirm the 10-entry slice renders cleanly again.
        with expect_successful_response(
            user.page, method="GET", path=history_path, query={"page": "1"}
        ):
            prev_btn.click()
        expect(history).to_contain_text("Showing 1–10 of 12 completions")
        expect(history.locator("[data-role='history-pagination']")).to_contain_text(
            "1 / 2"
        )
        expect(history.locator("tbody > tr[lp-entity]")).to_have_count(10)
    finally:
        _delete_entities(task, *extra_records, page_resource)


# @template tasks/history.html::completion_history
def test_expanded_task_history_summary_and_light_svg_charts(get_admin):
    user = get_admin()
    token = uuid4().hex[:8]
    page_resource = Page(
        user=user,
        definition=replace(
            Pages.test_create_page_task.value.definition,
            name=f"Expanded History Page {token}",
        ),
    ).create()
    form = Entities.FORM.create(
        {
            "name": f"Expanded History Form {token}",
            "form-type": "task",
            "schema": [
                {"id": "weight", "type": "input", "input": "number", "title": "Weight"},
                {"id": "workout", "type": "checkbox", "title": "Workout"},
                {
                    "id": "energy",
                    "type": "select",
                    "title": "Energy",
                    "options": [
                        {"value": "High", "label": "High"},
                        {"value": "Steady", "label": "Steady"},
                        {"value": "Low", "label": "Low"},
                    ],
                },
            ],
        }
    )
    form.save()

    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    task = _create_combine_task(
        user,
        page_resource.entity,
        f"Daily Health Log {token}",
        form=form,
        submission={"weight": 184, "workout": False, "energy": "Low"},
    )
    extra_records = []
    try:
        # Archive one completion through the real domain flow so task.has_history is set,
        # then re-complete as the live Current occurrence and seed the remaining history.
        task.entity.complete(user=user.entity)
        task.entity.completed_on = now - timedelta(days=110)
        task.entity.uncomplete()
        task.entity.save()

        task.entity = Entities.fetch_one(
            task.key,
            request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
        )
        task.entity.submission = {"weight": 172, "workout": True, "energy": "High"}
        task.entity.complete(user=user.entity)
        task.entity.completed_on = now
        task.entity.save()

        task_entity = Entities.fetch_one(
            task.key,
            request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
        )
        history_seed = [
            (5, 174, True, "High"),
            (12, 176, True, "Steady"),
            (25, 178, False, "Steady"),
            (50, 180, True, "Steady"),
            (80, 182, True, "Low"),
        ]
        extra_records = [
            Entities.TASK_HISTORY.create(
                task_entity,
                {
                    "name": task_entity.name,
                    "form": form,
                    "generation": 0,
                    "submission": {
                        "weight": weight,
                        "workout": workout,
                        "energy": energy,
                    },
                    "completed_on": now - timedelta(days=days_ago),
                    "created": now - timedelta(days=days_ago),
                },
            )
            for days_ago, weight, workout, energy in history_seed
        ]
        Entities.save(*extra_records)

        # Inline drawer shows Expand (7) link and keeps aggregation out of inline drawer.
        user.go(task)
        history = _open_history(task)
        expect(history.locator("tfoot[data-role='table-aggregation']")).to_have_count(0)
        expand_link = history.locator("a[data-role='history-expand']")
        expect(expand_link).to_be_visible()
        expect(expand_link).to_contain_text("Expand")
        expect(expand_link).to_have_attribute("href", f"/tasks/{task.key}/history/view")

        # Navigate to full-page Expanded Task History view.
        with expect_successful_response(
            user.page, method="GET", path=f"/tasks/{task.key}/history/data"
        ):
            expand_link.click()

        view = user.locate("[lp-view][data-kind='task_history']")
        expect(view).to_have_attribute("initialized", "")
        expect(view.locator("[data-role='history-window-summary']")).to_contain_text(
            "7 completions"
        )
        expect(view.locator("[data-role='history-current-badge']")).to_be_visible()

        # Full-window Summary footer is active by default and reacts to date presets.
        table = view.locator("#task-history-table")
        tfoot = table.locator("tfoot[data-role='table-aggregation']")
        expect(tfoot).to_be_visible()
        weight_trigger = tfoot.locator(
            "td[data-column='weight'] button[data-role='aggregation-trigger']"
        )
        weight_trigger.click()
        menu = user.page.locator("[data-role='aggregation-popover']:popover-open")
        expect(menu).to_be_visible()
        menu.locator("button[data-op='average']").click()
        expect(weight_trigger).to_contain_text("178")

        # Open lazy SVG Charts panel and verify numeric line + trendline + 7d avg + rollup.
        charts_toggle = view.locator("button[data-role='history-charts-toggle']")
        charts_host = view.locator("[data-role='history-charts-host']")
        expect(charts_host).to_be_hidden()

        charts_toggle.click()
        expect(charts_host).to_be_visible()
        expect(charts_toggle).to_have_attribute("data-active", "true")
        expect(charts_host.locator("svg[data-chart-kind='numeric']")).to_be_visible()
        expect(charts_host.locator("[data-chart-layer='trendline']")).to_be_visible()
        expect(charts_host.locator("circle[data-chart-point='true']")).to_have_count(7)

        charts_host.locator("button[data-overlay='ma7']").click()
        expect(charts_host.locator("[data-chart-layer='ma7']")).to_be_visible()

        # Period preset 30d updates both Summary and Chart live with zero extra fetches.
        view.locator("button[data-role='history-period'][data-period='30d']").click()
        expect(view.locator("[data-role='history-window-summary']")).to_contain_text(
            "4 of 7 completions"
        )
        expect(weight_trigger).to_contain_text("175")
        expect(charts_host.locator("circle[data-chart-point='true']")).to_have_count(4)

        view.locator("button[data-role='history-period'][data-period='all']").click()
        expect(charts_host.locator("circle[data-chart-point='true']")).to_have_count(7)

        # Switch chart modes via SelectBox combobox: Monthly rollup, Workout, Energy, Cadence.
        charts_host.locator(
            "button[data-role='chart-rollup-option'][data-value='monthly']"
        ).click()
        expect(
            charts_host.locator("button[data-role='chart-reducer-option'][data-value='sum']")
        ).to_be_visible()

        def select_chart_metric(label: str):
            combobox = charts_host.locator(
                "[data-role='chart-metric-combobox'] input[role='combobox']"
            )
            expect(combobox).to_be_visible()
            combobox.click()
            expect(combobox).to_have_attribute("aria-controls", re.compile(r".+"))
            panel_id = combobox.get_attribute("aria-controls")
            listbox = user.page.locator(f"[role='listbox'][id='{panel_id}']")
            expect(listbox).to_be_visible()
            listbox.locator("[role='option']", has_text=label).click()

        select_chart_metric("Workout")
        expect(charts_host.locator("svg[data-chart-kind='boolean']")).to_be_visible()
        expect(charts_host.locator("[data-role='chart-kpis']")).to_contain_text(
            "Current Streak"
        )

        # Filtering a column updates the chart and displays the active filter badge in the legend.
        table.locator("thead th[data-column='energy']").click()
        sort_row = table.locator("thead tr[data-widget='TableSorting']")
        sort_row.locator("input[type='checkbox'][name='High']").set_checked(True)
        filter_badge = charts_host.locator("[data-role='chart-active-filters']")
        expect(filter_badge).to_be_visible()
        expect(filter_badge).to_contain_text("Energy: High")
        table.locator("thead th[data-column='energy'] button[data-toggle='filter']").click()
        expect(filter_badge).to_have_count(0)

        select_chart_metric("Energy")
        expect(charts_host.locator("svg[data-chart-kind='categorical']")).to_be_visible()
        expect(charts_host.locator("rect[data-chart-bar='true']")).to_have_count(3)

        select_chart_metric("Completion cadence")
        expect(charts_host.locator("svg[data-chart-kind='cadence']")).to_be_visible()

        # Clicking a table row opens the completion details modal.
        first_row = table.locator("tbody > tr[data-entry-key]").first
        first_row.click()
        modal = user.page.locator("dialog[data-role='history-completion-modal']")
        expect(modal).to_be_visible()
        expect(modal).to_contain_text("172")
        modal.locator("button[lp-control='close']").click()
        expect(modal).to_have_count(0)

        # Reload persists Charts open state and selected metric.
        user.page.reload()
        reloaded_view = user.locate("[lp-view][data-kind='task_history']")
        expect(reloaded_view).to_have_attribute("initialized", "")
        reloaded_charts = reloaded_view.locator("[data-role='history-charts-host']")
        expect(reloaded_charts).to_be_visible()
        expect(reloaded_charts.locator("svg[data-chart-kind='cadence']")).to_be_visible()
    finally:
        _delete_entities(task, *extra_records, form, page_resource)
