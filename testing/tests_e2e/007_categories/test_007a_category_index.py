import re
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from playwright.sync_api import expect

from lagniappe import CONFIG
from lagniappe.core.definitions import DeferredJobStatus, Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.tools.deferred_jobs.service import DeferredJobs
from testing.definitions import Categories, Forms, Pages
from testing.elements import (
    FormElements,
    FormSelect,
    Select,
    SpinnerButtons,
    Table,
)
from testing.elements.filters import CategoryFilterConditions, Filters
from testing.utility.network import scoped_browser_route, expect_successful_response
from testing.utility.reconnect import expect_reconnect_refresh
from testing.utility.live_ai import run_hosted_autofill


def _create_page(user, page, create_form):
    with user.page.expect_response("**/create"):
        SpinnerButtons.CREATE.click(create_form)

    table = Table(user)
    new_row = table.new_row(page.definition.name)
    return new_row.get_attribute("data-key")


def _toggle_quick_edit(category):
    menu = category.open_actions_menu()
    edit_toggle = menu.locator("button[lp-show='table:TableEditor']")
    expect(edit_toggle).to_be_visible()
    edit_toggle.click()


def _open_visibility_panel(user, category):
    toggle = user.locate(category.TABLE_VISIBILITY_TOGGLE)
    expect(toggle).to_be_visible()
    toggle.click()
    panel = user.locate("[data-role='columns-popover']")
    expect(panel).to_be_visible()
    return panel


# @template categories/index.html::view
# @template table.html::table
def test_category_index_renders_first_batch_before_cursor_continuation(
    get_admin, get_user, browser_failures
):
    user = get_admin()
    category = Categories.test_create_page.get(user)
    suffix = uuid4().hex
    created = [
        Entities.PAGE.create(
            {
                "name": f"Cursor Batch Page {position:02d} {suffix}",
                "model": category.entity,
            }
        )
        for position in range(26)
    ]
    Entities.save(*created)
    continuation_path = f"/categories/{category.key}/rows"
    continuation_route = re.compile(
        rf"^https?://[^/]+{re.escape(continuation_path)}\?.+$"
    )

    def is_continuation_request(request):
        url = urlsplit(request.url)
        return url.path == continuation_path and "cursor" in parse_qs(url.query)

    def reject_continuation(route):
        assert is_continuation_request(route.request)
        route.fulfill(
            status=503,
            content_type="text/plain",
            body="Test-only cursor continuation failure",
        )

    rows_requests = []

    def track_rows_requests(request):
        if urlsplit(request.url).path == continuation_path:
            rows_requests.append(request.url)

    try:
        category.user = user
        with browser_failures.expect_http_error(
            user,
            status=503,
            path=continuation_path,
        ), scoped_browser_route(
            user.page.context,
            continuation_route,
            reject_continuation,
        ):
            user.page.on("request", track_rows_requests)
            try:
                response = user.navigate(category.url)
                assert response.ok
                expect(user.locate("[lp-view]")).to_have_attribute(
                    "initialized", ""
                )
                body = user.locate(category.TABLE_BODY)
                rows = body.locator("tr[lp-entity]")
                continuation = user.locate("[data-role='table-continuation']")
                load_more = continuation.locator("button[data-role='load-more']")

                # Initial visit renders the first 25 rows ready and idle with no automatic cursor fetch.
                expect(rows).to_have_count(25)
                expect(rows.first).to_be_visible()
                expect(body).to_have_attribute("loaded", "")
                expect(load_more).to_be_visible()
            finally:
                user.page.remove_listener("request", track_rows_requests)
            assert rows_requests == []

            # Clicking Load more handles a 503 failure gracefully while preserving the 25 rows.
            with user.page.expect_response(
                lambda response: is_continuation_request(response.request)
                and response.status == 503
            ):
                load_more.click()
            expect(rows).to_have_count(25)
            expect(continuation.locator("[data-role='continuation-error']")).to_be_visible()
            expect(load_more).to_be_enabled()

        # Retrying Load more fetches the bounded continuation chunk and removes the footer when complete.
        with user.page.expect_response(
            lambda response: is_continuation_request(response.request)
            and response.ok
        ):
            load_more.click()
        expect(body).to_have_attribute("loaded", "")
        expect(rows.nth(25)).to_be_visible()
        expect(continuation).to_have_count(0)
        row_keys = set(rows.evaluate_all("rows => rows.map(row => row.dataset.key)"))
        assert {page.urlsafe_key for page in created}.issubset(row_keys)

        # Fresh visit -> FilterBar Apply + 0-RTT Clear restores 25 rows and the continuation bar.
        rows_requests.clear()
        user.page.on("request", track_rows_requests)
        try:
            response = user.navigate(category.url)
            assert response.ok
            body = user.locate(category.TABLE_BODY)
            rows = body.locator("tr[lp-entity]")
            continuation = user.locate("[data-role='table-continuation']")
            expect(rows).to_have_count(25)
            expect(body).to_have_attribute("loaded", "")
            expect(continuation).to_be_visible()
        finally:
            user.page.remove_listener("request", track_rows_requests)
        assert rows_requests == []

        target_name = f"Cursor Batch Page 25 {suffix}"
        filters = Filters(user, category)
        filters.set_condition(CategoryFilterConditions.NAME)
        filters.name_contains(target_name).add_filter()
        expect(rows.filter(has_text=target_name)).to_be_visible()
        expect(continuation).to_have_count(0)

        rows_requests.clear()
        user.page.on("request", track_rows_requests)
        try:
            filters.reset()
            expect(rows).to_have_count(25)
            expect(continuation).to_be_visible()
        finally:
            user.page.remove_listener("request", track_rows_requests)
        assert rows_requests == []

        # Activating column sort on a partially-loaded table drains remaining chunks on demand before sorting.
        name_sort_toggle = user.locate(
            "#table thead th[data-column='name'] button[data-toggle='filter']"
        )
        expect(name_sort_toggle).to_have_attribute("data-visible", "true")
        with user.page.expect_response(
            lambda response: is_continuation_request(response.request)
            and response.ok
        ):
            name_sort_toggle.click()
        expect(continuation).to_have_count(0)
        asc_radio = user.locate(
            "#table thead tr[data-widget='TableSorting'] td[data-sorts='name'] input[name='name'][value='asc']"
        )
        expect(asc_radio).to_be_attached()
        asc_radio.locator("xpath=..").click()
        expect(user.locate("#table thead th[data-column='name']")).to_have_attribute(
            "data-sorting", "true"
        )
        first_name = f"Cursor Batch Page 00 {suffix}"
        row_names = rows.evaluate_all(
            "rows => rows.map(row => row.querySelector(\"td[data-column='name']\")?.textContent?.trim() || '')"
        )
        assert row_names.index(first_name) < row_names.index(target_name)
        name_sort_toggle.click()
        expect(user.locate("#table thead th[data-column='name']")).to_have_attribute(
            "data-sorting", "false"
        )
    finally:
        Entities.delete(*created)


def test_create_page_from_category_index(get_admin, get_user):
    user = get_admin()
    category = Categories.test_empty_category.get(user)
    page = Pages.test_create_page.get(user, create=False)
    user.go(category)

    create_form = category.new_page_form()

    create_form.locator(FormElements.NAME).fill(page.definition.name)
    create_form.locator(FormElements.DESCRIPTION).fill(page.definition.description)

    page.key = _create_page(user, page, create_form)
    expect(Table(user).get_row(page.name)).to_be_visible()


# @template table.html::row
def test_category_index_reconnect_refreshes_external_page(get_admin, get_user, browser_failures):
    user = get_admin()
    category = Categories.test_empty_category.get(user)
    user.go(category)

    external_page = Entities.PAGE.create(
        {
            "name": f"Reconnect Refresh Page {uuid4().hex}",
            "model": category.entity,
        }
    )
    external_page.save()
    try:
        with expect_reconnect_refresh(user, browser_failures):
            user.offline = False

        expect(Table(user).get_row(external_page.name)).to_be_visible()
    finally:
        Entities.delete(external_page)


# @template categories/tools.html::create_page
# @template table.html::row
def test_page_creation_requires_name_and_rows_do_not_follow_attached_form(get_admin, get_user, browser_failures):
    user = get_admin()
    existing = Pages.test_category_filter_related_form_registration_page.get(user)
    category = existing.definition.category.get(user)
    attached = existing.definition.form.get(user)
    user.go(category)
    category_url = user.page.url
    create_form = category.new_page_form()
    create_form.locator("[data-role='related-form']", has_text=attached.definition.name).click()
    name = create_form.locator("input[name='name']")
    expect(name).to_have_attribute("required", "")
    SpinnerButtons.CREATE.click(create_form)
    assert name.evaluate("input => input.validity.valueMissing")
    expect(create_form).to_be_visible()
    name.fill("   ")
    path = f"/pages/{category.key}/create"
    with browser_failures.expect_http_error(user, status=422, path=path, count=0, max_count=1):
        with user.page.expect_response(lambda response: response.request.method == "POST" and response.url.endswith(path)) as response:
            SpinnerButtons.CREATE.click(create_form)
        assert response.value.status == 422
        expect(create_form).to_contain_text("Name this page before creating it.")
        page_name = f"Named page {uuid4().hex[:8]}"
        name.fill(page_name)
        with expect_successful_response(user.page, method="POST", path=path):
            SpinnerButtons.CREATE.click(create_form)
        row = Table(user).get_row(page_name)
        expect(row).to_be_visible()
        page_key = row.get_attribute("data-key")
        expect(user.page).to_have_url(category_url)
        row.locator("td[data-column='modified']").click()
        expect(user.page).to_have_url(re.compile(rf"/pages/{re.escape(page_key)}(?:\?.*)?$"))

        # Older nameless rows may still exist. Their row action must not pick the form link.
        legacy = Entities.PAGE.create({"model": category.entity, "form": attached.entity})
        legacy.save()
        try:
            user.go(category)
            panel = _open_visibility_panel(user, category)
            panel.locator("input[name='form']").check()
            user.locate(category.TABLE_VISIBILITY_TOGGLE).click()
            legacy_row = user.locate(f"tr[lp-entity][data-key='{legacy.urlsafe_key}']")
            expect(legacy_row.locator("td[data-column='form'] a")).to_be_visible()
            legacy_row.locator("td[data-column='name']").click()
            expect(user.page).to_have_url(category_url)
            expect(legacy_row).to_be_visible()
        finally:
            Entities.delete(legacy)


# @template categories/tools.html::create_page
def test_create_page_autofill_is_deferred(get_admin, get_user, monkeypatch, results):
    user = get_admin()
    category = Categories.test_basic_inputs_submission.get(user)
    user.go(category)

    create_form = category.new_page_form()
    expect(create_form).to_have_attribute("lp-deferred", "")
    suffix = uuid4().hex[:8]
    page_name = f"Deferred Create Autofill {suffix}"
    expected_text = f"Hosted autofill completed {suffix}"
    create_form.locator(FormElements.NAME).fill(page_name)
    create_form.locator("[data-role='show-autofill']").click()
    create_form.locator("textarea[name='autofill-description']").fill(
        f"Set Text Field to exactly '{expected_text}' and leave every "
        "other field blank."
    )

    with user.page.expect_response("**/create") as response_info:
        create_form.locator("button[data-role='autofill-submit']").click()

    payload = response_info.value.json()
    row = Table(user).get_row(page_name)
    expect(row).to_be_visible()

    row.locator(Table.ENTITY_URL).click()

    page_form = user.page.locator("[data-widget='PageInfo']")
    expect(page_form).to_have_attribute("data-operation", payload["operation"])
    expect(page_form).not_to_have_attribute("data-deferred-lock", "form")
    expect(page_form.locator("[name='input-textab12']")).to_be_enabled()
    expect(page_form.locator("[data-role='form-operation']")).to_contain_text("Autofill is running")

    job = Entities.fetch_one(payload["operation"], request=Fetch.direct())
    if CONFIG.hosted_e2e_runner:
        def verify_submission():
            assert expected_text in job.parameters["user_context"]
            results.record("independent_workspace_verification", {"instruction": job.parameters["user_context"], "expected": expected_text})
            return {"input-textab12": expected_text}
        completed = run_hosted_autofill(user, job, results=results, verify_submission=verify_submission)
        assert completed.status == DeferredJobStatus.SUCCEEDED.value

        user.page.reload()
        page_form = user.page.locator("[data-widget='PageInfo']")
        expect(page_form).to_have_attribute("initialized", "")
        expect(page_form).not_to_have_attribute("data-deferred-lock", "form")
    else:
        from lagniappe.web import app as web_app
        from lagniappe.core.tools.deferred_jobs.adapters import (
            autofill as autofill_adapter,
        )

        prompts = []
        monkeypatch.setattr(
            autofill_adapter.ai_autofill,
            "generate_autofilled_submission",
            lambda prompt, *, entity, user, schema: prompts.append(prompt)
            or {"input-textab12": expected_text},
        )
        with (
            user.page.expect_response("**/pages/*/info/replace"),
            web_app.test_request_context("/"),
        ):
            result = DeferredJobs.run(job.urlsafe_key)
        assert result.success is True
        preview = prompts[0].preview()
        assert page_name in preview
        assert expected_text in preview
        assert "input-textab12" in preview

    expect(page_form.locator("[data-role='edited-message']")).to_contain_text("Autofill is complete")
    page_form.locator("[data-role='edited-reset']").click()
    user.page.get_by_role("button", name="Use selected values", exact=True).click()
    expect(page_form.locator("[name='input-textab12']")).to_have_value(expected_text)
    expect(page_form.locator("[data-role='form-operation']")).to_be_hidden()
    page_key = job.inputs["target"]["id"]
    before = Entities.fetch_one(page_key, request=Fetch.direct())
    assert "input-textab12" not in before.properties.submission.value
    with expect_successful_response(user.page, method="PUT", path=f"/pages/{page_key}/update"):
        page_form.locator("[data-role='submit-group'] button[type='submit']").click()
    saved = Entities.fetch_one(page_key, request=Fetch.direct())
    assert saved.properties.submission.value["input-textab12"] == expected_text

# @template categories/index.html::view_header
def test_update_category_info_from_tools(get_admin, get_user):
    user = get_admin()
    category = Categories.test_category_info_update.get(user)
    original = {
        name: getattr(category.entity, name)
        for name in ("name", "description", "form")
    }
    updated_form = Forms.test_create_page_form.get(user)
    user.go(category)
    expect(user.page.get_by_role("button", name="Category actions")).to_be_visible()

    updated_name = "Updated Category Info"
    updated_description = "A category updated through the inline header controls."
    try:
        menu = category.open_actions_menu()
        menu.locator("[data-category-action='rename']").click()
        rename_input = user.locate("[data-role='rename-form'] input[name='name']")
        expect(rename_input).to_be_visible()
        rename_input.fill(updated_name)
        with expect_successful_response(
            user.page,
            method="PATCH",
            path=f"/categories/{category.key}/patch",
        ):
            rename_input.press("Enter")
        expect(user.locate(category.CATEGORY_TITLE)).to_have_text(updated_name)

        menu = category.open_actions_menu()
        menu.locator("[data-category-action='description']").click()
        desc_editor = user.locate("[data-role='description-editor']")
        expect(desc_editor).to_be_visible()
        desc_editor.locator("textarea[name='description']").fill(updated_description)
        with expect_successful_response(
            user.page,
            method="PATCH",
            path=f"/categories/{category.key}/patch",
        ):
            desc_editor.get_by_role("button", name="Save", exact=True).click()
        expect(user.locate(category.CATEGORY_DESCRIPTION)).to_have_text(
            updated_description
        )

        menu = category.open_actions_menu()
        menu.locator("[data-category-action='default-form']").click()
        form_editor = user.locate("[data-role='default-form-editor']")
        expect(form_editor).to_be_visible()
        Select(form_editor.locator("[lp-select]")).select_by_name(
            updated_form.definition.name
        )
        with (
            expect_successful_response(
                user.page,
                method="PATCH",
                path=f"/categories/{category.key}/patch",
            ),
            user.page.expect_navigation(),
        ):
            form_editor.get_by_role("button", name="Save", exact=True).click()
        user.page.wait_for_selector("[lp-view][initialized]")
        expect(user.locate(category.TABLE_BODY)).to_have_attribute("loaded", "")

        expect(user.locate(category.CATEGORY_TITLE)).to_have_text(updated_name)
        expect(user.locate(category.CATEGORY_DESCRIPTION)).to_have_text(
            updated_description
        )
        create_form = category.new_page_form()
        FormSelect(create_form).contains(updated_form)
    finally:
        restored = category.refresh_entity(request=Fetch.direct())
        for name, value in original.items():
            setattr(restored, name, value)
        Entities.save(restored)


def test_create_page_related_form_badge_selects_form(get_admin, get_user):
    user = get_admin()
    page = Pages.test_category_filter_related_form_registration_page.get(user)
    category = page.definition.category.get(user)
    related_form = page.definition.form.get(user)
    user.go(category)

    create_form = category.new_page_form()
    related_forms = create_form.locator("[data-role='related-forms']")
    expect(related_forms).to_be_visible()

    badge = related_forms.locator(
        "[data-role='related-form']",
        has_text=related_form.definition.name,
    )
    expect(badge).to_have_attribute("data-selected", "false")

    badge.click()

    expect(badge).to_have_attribute("data-selected", "true")
    FormSelect(create_form).contains(related_form)
    FormSelect(create_form).clear()
    expect(badge).to_have_attribute("data-selected", "false")

    badge.click()
    FormSelect(create_form).contains(related_form)

    created_name = "Related Form Badge Page"
    create_form.locator(FormElements.NAME).fill(created_name)
    create_form.locator(FormElements.DESCRIPTION).fill(
        "Created with a related form badge."
    )

    with user.page.expect_response("**/create"):
        SpinnerButtons.CREATE.click(create_form)

    Table(user).new_row(created_name)


def test_category_index_quick_edit_updates_text_cell(get_admin, get_user):
    user = get_admin()
    page = Pages.test_basic_input_submission.get(user)
    category = page.definition.category.get(user)
    user.go(category)

    row = user.locate(f"{category.TABLE} tbody tr[data-key='{page.key}']")
    expect(row).to_be_visible()

    _toggle_quick_edit(category)

    body = user.locate(category.TABLE_BODY)
    expect(body).to_have_attribute("data-editing", "true")

    cell = row.locator("td[data-column='name']")
    expect(cell).to_have_attribute("data-editable", "true")
    cell.click()

    name_input = cell.locator("input[name='name']")
    expect(name_input).to_be_visible()

    updated_name = "Category Index Quick Edit Updated"
    name_input.fill(updated_name)
    with user.page.expect_response("**/pages/*/patch"):
        name_input.press("Enter")

    user.reload(category)

    row = user.locate(f"{category.TABLE} tbody tr[data-key='{page.key}']")
    expect(row.locator("td[data-column='name']")).to_contain_text(updated_name)


def test_category_index_quick_edit_renders_checkbox_cells(get_admin, get_user):
    user = get_admin()
    page = Pages.test_category_filter_match_page.get(user)
    category = page.definition.category.get(user)
    user.go(category)

    field = "category-filter-flagged"
    panel = _open_visibility_panel(user, category)
    visible_toggle = panel.locator(f"input[type='checkbox'][name='{field}']")
    expect(visible_toggle).to_be_visible()
    visible_toggle.set_checked(True)

    row = user.locate(f"{category.TABLE} tbody tr[data-key='{page.key}']")
    expect(row).to_be_visible()
    cell = row.locator(f"td[data-column='{field}']")
    expect(cell).to_be_visible()

    _toggle_quick_edit(category)

    body = user.locate(category.TABLE_BODY)
    expect(body).to_have_attribute("data-editing", "true")

    checkbox = cell.locator(f"input[type='checkbox'][name='{field}']")
    expect(checkbox).to_be_visible()
    expect(checkbox).to_be_checked()

    try:
        with user.page.expect_response("**/pages/*/patch"):
            checkbox.set_checked(False)

        expect(checkbox).not_to_be_checked()
        expect(cell).to_have_attribute("data-edit-value", "false")

        _toggle_quick_edit(category)
        expect(checkbox).not_to_be_attached()
    finally:
        if body.get_attribute("data-editing") != "true":
            _toggle_quick_edit(category)
        if not checkbox.is_checked():
            with user.page.expect_response("**/pages/*/patch"):
                checkbox.set_checked(True)
        expect(checkbox).to_be_checked()


def test_category_index_quick_edit_edits_radio_and_select_cells(get_admin, get_user):
    user = get_admin()
    page = Pages.test_category_quick_edit_select.get(user)
    category = page.definition.category.get(user)
    user.go(category)

    radio_field = "radio-priorityef"
    single_field = "select-statusgh"
    multi_field = "select-tagsij12"

    panel = _open_visibility_panel(user, category)
    for field in (radio_field, single_field, multi_field):
        toggle = panel.locator(f"input[type='checkbox'][name='{field}']")
        expect(toggle).to_be_visible()
        toggle.set_checked(True)
    user.locate(category.TABLE_VISIBILITY_TOGGLE).click()

    row = user.locate(f"{category.TABLE} tbody tr[data-key='{page.key}']")
    expect(row).to_be_visible()

    _toggle_quick_edit(category)
    body = user.locate(category.TABLE_BODY)
    expect(body).to_have_attribute("data-editing", "true")

    patch_path = f"/pages/{page.key}/patch"

    def cell_listbox(cell):
        combobox = cell.locator("[lp-select] input[role='combobox']")
        expect(combobox).to_be_visible()
        expect(combobox).to_have_attribute("aria-controls", re.compile(r".+"))
        panel_id = combobox.get_attribute("aria-controls")
        listbox = user.page.locator(f"[role='listbox'][id='{panel_id}']")
        expect(listbox).to_be_visible()
        return listbox

    # Radio renders as a single-select combobox in edit mode, auto-commits on pick,
    # and clears back to null via the Clear option at the bottom of the dropdown menu.
    radio_cell = row.locator(f"td[data-column='{radio_field}']")
    expect(radio_cell).to_have_attribute("data-editable", "true")
    radio_cell.scroll_into_view_if_needed()
    radio_cell.click()
    listbox = cell_listbox(radio_cell)
    expect(radio_cell.locator("input[type='radio']")).to_have_count(0)

    with expect_successful_response(user.page, method="PATCH", path=patch_path):
        listbox.locator("[role='option']", has_text="High").click()
    expect(radio_cell).to_have_attribute("data-edit-value", '"high"')
    expect(radio_cell).to_contain_text("High")

    radio_cell.click()
    listbox = cell_listbox(radio_cell)
    clear_option = listbox.locator("[role='option'][data-role='cell-select-clear']")
    expect(clear_option).to_be_visible()
    expect(clear_option).to_have_text("Clear")
    with expect_successful_response(user.page, method="PATCH", path=patch_path):
        clear_option.click()
    expect(radio_cell).to_have_attribute("data-edit-value", "null")

    radio_cell.click()
    listbox = cell_listbox(radio_cell)
    with expect_successful_response(user.page, method="PATCH", path=patch_path):
        listbox.locator("[role='option']", has_text="Medium").click()
    expect(radio_cell).to_have_attribute("data-edit-value", '"medium"')
    expect(radio_cell).to_contain_text("Medium")

    # Single select cancels cleanly on Escape and auto-commits on selection.
    single_cell = row.locator(f"td[data-column='{single_field}']")
    expect(single_cell).to_have_attribute("data-editable", "true")
    single_cell.click()
    cell_listbox(single_cell)
    user.page.keyboard.press("Escape")
    expect(single_cell.locator("[lp-select]")).to_have_count(0)
    expect(single_cell).to_have_attribute("data-edit-value", "null")

    single_cell.click()
    listbox = cell_listbox(single_cell)
    with expect_successful_response(user.page, method="PATCH", path=patch_path):
        listbox.locator("[role='option']", has_text="Draft").click()
    expect(single_cell).to_have_attribute("data-edit-value", '"draft"')
    expect(single_cell).to_contain_text("Draft")

    # Multi-select stays open while toggling checkboxes and commits on outside click.
    multi_cell = row.locator(f"td[data-column='{multi_field}']")
    expect(multi_cell).to_have_attribute("data-editable", "true")
    multi_cell.click()
    listbox = cell_listbox(multi_cell)
    listbox.locator("[role='option']", has_text="Featured").click()
    expect(listbox).to_be_visible()
    listbox.locator("[role='option']", has_text="New").click()
    expect(listbox).to_be_visible()

    with expect_successful_response(user.page, method="PATCH", path=patch_path):
        user.locate("[data-nav='view'] [data-role='title']").click()
    expect(multi_cell).to_have_attribute("data-edit-value", '["featured","new"]')
    expect(multi_cell).to_contain_text("Featured")
    expect(multi_cell).to_contain_text("New")

    # Verify all three selections persisted across reload.
    user.reload(category)
    reloaded_row = user.locate(f"{category.TABLE} tbody tr[data-key='{page.key}']")
    expect(reloaded_row.locator(f"td[data-column='{radio_field}']")).to_contain_text(
        "Medium"
    )
    expect(reloaded_row.locator(f"td[data-column='{single_field}']")).to_contain_text(
        "Draft"
    )
    reloaded_multi = reloaded_row.locator(f"td[data-column='{multi_field}']")
    expect(reloaded_multi).to_contain_text("Featured")
    expect(reloaded_multi).to_contain_text("New")


# @template cell.html::table_cell
# @template controls.html::expand
def test_category_index_expands_table_submission_cell(get_admin, get_user):
    user = get_admin()
    page = Pages.test_category_table_expansion.get(user)
    category = page.definition.category.get(user)
    user.go(category)

    panel = _open_visibility_panel(user, category)
    items = panel.locator("input[type='checkbox'][name='items']")
    expect(items).to_be_visible()
    items.set_checked(True)

    row = user.locate(f"{category.TABLE} tbody tr[data-key='{page.key}']")
    expect(row).to_be_visible()
    cell = row.locator("td[data-column='items']")
    expect(cell).to_be_visible()
    expect(cell).to_contain_text("1 row")

    expand = cell.locator("button[data-role='expand']")
    expect(expand).to_be_visible()
    with user.page.expect_response("**/forms/*/expand-table-cell/items"):
        expand.click()

    expect(expand).to_have_attribute("data-open", "true")
    embedded = user.locate(f"{category.TABLE} > tbody > tr[data-embedded='true']")
    expect(embedded).to_be_visible()
    expect(embedded).to_contain_text("Note")
    expect(embedded).to_contain_text("Row one")
