import csv
from dataclasses import replace
import io
from pathlib import Path
import re
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import expect
import pytest

from lagniappe.core.definitions import Fetch
from lagniappe.core.entities import Entities
from testing.definitions import Categories, Forms, Pages, Users
from testing.resources import Category, Page
from testing.elements import FormElements, FormSelect, Select, SpinnerButtons, Table
from testing.elements.filters import CategoryFilterConditions, Filters
from testing.utility.network import expect_successful_response
from testing.utility.polling import expect_poll_result
from testing.utility.reconnect import expect_reconnect_refresh

pytestmark = pytest.mark.e2e

def _category_filter_context(user):
    category = Categories.test_category_filter_pages.get(user)
    matching_page = Pages.test_category_filter_match_page.get(user)
    excluded_page = Pages.test_category_filter_nonmatch_page.get(user)
    public_document_page = Pages.test_category_filter_public_document_page.get(user)
    extra_category = Categories.test_category_filter_extra.get(user)

    if (
        extra_category.entity.key
        not in matching_page.entity.properties.categories.keys
    ):
        matching_page.entity.properties.categories.add(extra_category.entity)
        matching_page.entity.save()

    document_marker = "Category filter document marker."
    public_document_changed = False
    if not public_document_page.entity.is_public:
        public_document_page.entity.is_public = True
        public_document_changed = True
    if document_marker not in (
        public_document_page.entity.properties.document.html or ""
    ):
        public_document_page.entity.properties.document.save(
            html=f"<p>{document_marker}</p>"
        )
        public_document_changed = True
    if public_document_changed:
        public_document_page.entity.save()

    return category, matching_page, excluded_page, public_document_page, extra_category


def _expect_result_includes_excludes(results, matching_page, excluded_page):
    matching_row = results.locator("tr").filter(
        has_text=matching_page.definition.name
    )
    excluded_row = results.locator("tr").filter(
        has_text=excluded_page.definition.name
    )

    expect(matching_row).to_be_visible()
    expect(excluded_row).not_to_be_visible()


def _create_category_page(user, page, create_form):
    with user.page.expect_response("**/create"):
        SpinnerButtons.CREATE.click(create_form)

    table = Table(user)
    new_row = table.new_row(page.definition.name)
    return new_row.get_attribute("data-key")


def _attached_form_filter_context(user):
    category, matching_page, excluded_page, _, _ = _category_filter_context(user)
    attached_form = Forms.test_category_filter_page_form.get(user)
    user.go(category)

    filters = Filters(user, category)
    filters.set_condition(attached_form)
    expect(filters.badges).to_contain_text(attached_form.definition.name)
    expect(filters.add_popover).to_be_visible()

    return filters, attached_form, matching_page, excluded_page


def test_category_filter_select_includes_form_from_created_page(get_admin):
    user = get_admin()
    category = Categories.test_category_filter_related_form_registration.get(user)
    page = Page(
        user=user,
        definition=replace(
            Pages.test_category_filter_related_form_registration_page.value.definition,
            name=f"Related Form Registration {uuid4().hex}",
        ),
    )
    form = Forms.test_category_filter_page_form.get(user)
    user.go(category)

    create_form = category.new_page_form()
    create_form.locator(FormElements.NAME).fill(page.definition.name)
    create_form.locator(FormElements.DESCRIPTION).fill(page.definition.description)
    FormSelect(create_form).select(form)
    page.key = _create_category_page(user, page, create_form)

    user.reload(category)
    filters = Filters(user, category)
    filters.set_condition(form)
    expect(filters.badges).to_contain_text(form.definition.name)
    expect(filters.field_option("Inspection Notes")).to_be_visible()


def test_category_filter_popovers_validation_tool_toggle_and_url_open(get_admin):
    user = get_admin()
    category = Categories.test_empty_category.get(user)
    user.go(category, query_params={"tool": "filters"})

    filters = Filters(user, category)
    expect(filters.add_trigger).to_be_visible()
    expect(filters.saved_trigger).to_be_visible()
    expect(filters.add_popover).to_be_visible()
    expect(filters.field_option(CategoryFilterConditions.NAME.value)).to_be_visible()
    expect(
        filters.field_option(CategoryFilterConditions.DESCRIPTION.value)
    ).to_be_visible()
    expect(user.locate("#tools")).to_be_hidden()

    expect(filters.bar_actions).to_be_hidden()
    expect(filters.save_button).to_be_hidden()
    expect(filters.reset_button).to_be_hidden()

    filters.set_condition(CategoryFilterConditions.NAME)
    filters.add_popover.locator(filters.ADD_FILTER_BUTTON).click()
    expect(filters.error).to_be_visible()
    expect(filters.error).to_contain_text("Please provide a value for Page Name.")
    expect(filters.add_popover).to_be_visible()
    expect(filters.bar_actions).to_be_hidden()

    user.page.keyboard.press("Escape")
    expect(filters.add_popover).to_be_hidden()

    create_page = category.new_page_form()
    expect(create_page).to_be_visible()

    saved = filters.open_saved_popover(expect_fetch=True)
    expect(saved).to_be_visible()
    expect(saved).to_contain_text("No saved filters yet")
    expect(create_page).to_be_visible()

    filters.open_add_popover()
    expect(saved).to_be_hidden()
    expect(filters.add_popover).to_be_visible()

    user.locate(category.CREATE_PAGE_TOGGLE).click()
    expect(create_page).to_be_hidden()
    expect(filters.add_popover).to_be_hidden()


def test_category_built_in_filter_conditions(get_admin):
    user = get_admin()
    category, matching_page, excluded_page, public_document_page, extra_category = (
        _category_filter_context(user)
    )
    user.go(category)

    filters = Filters(user, category)
    filters.set_condition(CategoryFilterConditions.NAME)
    filters.name_contains("Urgent").add_filter()
    _expect_result_includes_excludes(filters.run(), matching_page, excluded_page)
    filters.reset()

    filters.set_condition(CategoryFilterConditions.DESCRIPTION)
    filters.text("contains", "permit", field="description").add_filter()
    _expect_result_includes_excludes(filters.run(), matching_page, excluded_page)
    filters.reset()

    filters.set_condition(CategoryFilterConditions.CATEGORY)
    filters.category(extra_category.definition.name).add_filter()
    _expect_result_includes_excludes(filters.run(), matching_page, excluded_page)
    filters.reset()

    filters.set_condition(CategoryFilterConditions.PUBLIC)
    filters.boolean("public").add_filter()
    _expect_result_includes_excludes(
        filters.run(), public_document_page, excluded_page
    )
    filters.reset()

    filters.set_condition(CategoryFilterConditions.DOCUMENT)
    filters.boolean("document").add_filter()
    _expect_result_includes_excludes(
        filters.run(), public_document_page, excluded_page
    )


def test_category_filter_results_respect_page_permissions(get_admin, get_user):
    owner = get_admin()
    category = Categories.test_category_filter_pages.get(owner)
    visible = Pages.test_category_filter_permission_visible.get(owner)
    hidden = Pages.test_category_filter_permission_hidden.get(owner)
    if hidden.entity.properties.restricted_to.stored != ["admin"]:
        hidden.entity.properties.restricted_to.materialize(admin_only=True)
        hidden.entity.save()

    subject = get_user(Users.general_models_view_only)
    category = subject.go(category)

    filters = Filters(subject, category)
    filters.set_condition(CategoryFilterConditions.NAME)
    filters.name_contains("Permission Filter").add_filter()
    results = filters.run()
    _expect_result_includes_excludes(results, visible, hidden)


def test_category_attached_form_filter_conditions(get_admin):
    user = get_admin()
    filters, attached_form, matching_page, excluded_page = (
        _attached_form_filter_context(user)
    )

    (
        filters.set_form_condition("Inspection Notes")
        .text("contains", "Urgent")
        .add_filter()
    )
    _expect_result_includes_excludes(filters.run(), matching_page, excluded_page)

    filters.reset()
    filters.set_condition(attached_form)
    (
        filters.set_form_condition("Risk Score")
        .number("is greater than or equal to", "90")
        .add_filter()
    )
    _expect_result_includes_excludes(filters.run(), matching_page, excluded_page)

    filters.reset()
    filters.set_condition(attached_form)
    filters.set_form_condition("Requires Follow Up").checkbox(True).add_filter()
    _expect_result_includes_excludes(filters.run(), matching_page, excluded_page)

    filters.reset()
    filters.set_condition(attached_form)
    filters.set_form_condition("Review Decision").choice("Approved").add_filter()
    _expect_result_includes_excludes(filters.run(), matching_page, excluded_page)


# @template categories/index.html::view
def test_category_saved_filter_save_and_run(get_admin, browser_failures):
    user = get_admin()
    category, matching_page, excluded_page, _, _ = _category_filter_context(user)
    user.go(category)

    filters = Filters(user, category)
    filters.set_condition(CategoryFilterConditions.NAME)
    filters.name_contains("Urgent").add_filter()

    saved_filter = filters.save_filter()
    filter_url = saved_filter["url"]

    user.reload(category)
    reloaded_filters = Filters(user, category)
    reloaded_saved = reloaded_filters.open_saved_popover(expect_fetch=True)
    apply_btn = reloaded_saved.locator("button:not([data-role])").filter(
        has_text="Urgent"
    ).first
    expect(apply_btn).to_be_visible()
    expect(apply_btn).to_contain_text(CategoryFilterConditions.NAME.value)

    with user.page.expect_response("**/filters/*/test?**"):
        apply_btn.click()
    _expect_result_includes_excludes(
        reloaded_filters.run(), matching_page, excluded_page
    )

    base_url = category.url.rsplit("/categories/", 1)[0]
    with user.page.expect_response("**/filters/*/test?**"):
        user.navigate(f"{base_url}{filter_url}")
        user.page.wait_for_selector("[lp-view][initialized]")

    root = user.locate("[lp-view]")
    expect(root).to_have_attribute("data-key", category.key)
    expect(root).to_have_attribute("data-poll-channel", "categories")
    expect(root).to_have_attribute("data-fingerprint", re.compile(r".+"))

    table = user.locate("#table")
    expect(
        table.locator("tr").filter(has_text=matching_page.definition.name)
    ).to_be_visible()
    expect(
        table.locator("tr").filter(has_text=excluded_page.definition.name)
    ).not_to_be_visible()

    refreshed_page = Page(
        user=user,
        definition=replace(
            matching_page.definition,
            name=f"Urgent Filter Reconnect Page {uuid4().hex}",
        ),
    )
    refreshed_row = table.locator("tr").filter(
        has_text=refreshed_page.definition.name
    )
    expect(refreshed_row).not_to_be_attached()

    with expect_poll_result(
        user.page,
        subscription_id="view:channel:categories",
    ), expect_reconnect_refresh(
        user,
        browser_failures,
        method="GET",
        path=f"/filters/{category.key}/test",
        query={"mode": "rows"},
    ):
        refreshed_page.create()
        user.offline = False

    expect(refreshed_row).to_be_visible()


# @template categories/index.html::view
def test_category_filter_bar_nested_escape_zero_rtt_clear_and_saved_apply(get_admin):
    user = get_admin()
    category, matching_page, excluded_page, _, extra_category = _category_filter_context(
        user
    )
    user.go(category)

    filters = Filters(user, category)
    table_body = filters.results_table.locator("tbody")
    expect(table_body).to_have_attribute("loaded", "")
    matching_row = table_body.locator(f"tr[data-key='{matching_page.key}']")
    excluded_row = table_body.locator(f"tr[data-key='{excluded_page.key}']")
    expect(matching_row).to_be_visible()
    expect(excluded_row).to_be_visible()

    # Nested Escape #1: DatePicker inside add-popover closes first; second Escape closes popover and restores trigger focus.
    filters.set_condition(CategoryFilterConditions.MODIFIED)
    expect(filters.add_trigger).to_have_attribute("aria-expanded", "true")
    date_trigger = filters.add_popover.locator("[data-role='date-picker-trigger']").first
    expect(date_trigger).to_be_visible()
    date_trigger.click()
    date_popover = user.page.locator("[data-role='date-picker-popover']")
    expect(date_popover).to_be_visible()

    user.page.keyboard.press("Escape")
    expect(date_popover).to_have_count(0)
    expect(filters.add_popover).to_be_visible()

    user.page.keyboard.press("Escape")
    expect(filters.add_popover).to_be_hidden()
    expect(filters.add_trigger).to_have_attribute("aria-expanded", "false")
    expect(filters.add_trigger).to_be_focused()

    # Nested Escape #2: FacetsBox listbox inside add-popover closes first; second Escape closes popover and restores focus.
    filters.set_condition(CategoryFilterConditions.CATEGORY)
    category_select = Select(filters.options.locator("[lp-select]"))
    category_select.input.fill(extra_category.definition.name)
    expect(category_select.panel).to_be_visible()

    user.page.keyboard.press("Escape")
    expect(category_select.panel).to_be_hidden()
    expect(filters.add_popover).to_be_visible()

    user.page.keyboard.press("Escape")
    expect(filters.add_popover).to_be_hidden()
    expect(filters.add_trigger).to_have_attribute("aria-expanded", "false")
    expect(filters.add_trigger).to_be_focused()

    # 0-RTT Clear All restores unfiltered category rows with zero /rows network requests.
    filters.set_condition(CategoryFilterConditions.NAME)
    filters.name_contains("Urgent").add_filter()
    _expect_result_includes_excludes(filters.run(), matching_page, excluded_page)

    rows_requests = []

    def track_rows_requests(req):
        if urlsplit(req.url).path.endswith("/rows"):
            rows_requests.append(req.url)

    user.page.on("request", track_rows_requests)
    try:
        filters.reset()
        expect(filters.badges.locator(".lp-badge")).to_have_count(0)
        expect(matching_row).to_be_visible()
        expect(excluded_row).to_be_visible()
    finally:
        user.page.remove_listener("request", track_rows_requests)
    assert rows_requests == []

    # Save a filter, clear active chips, then apply it from the saved-filters popover.
    saved_filter_key = None
    try:
        filters.set_condition(CategoryFilterConditions.DESCRIPTION)
        filters.text("contains", "permit", field="description").add_filter()
        _expect_result_includes_excludes(filters.run(), matching_page, excluded_page)

        saved_filter = filters.save_filter()
        saved_filter_key = saved_filter["key"]
        expect(filters.save_button).to_be_disabled()
        expect(filters.save_button).to_contain_text("Saved")

        filters.reset()
        expect(matching_row).to_be_visible()
        expect(excluded_row).to_be_visible()

        saved_popover = filters.open_saved_popover(expect_fetch=True)
        apply_btn = saved_popover.locator(
            "button:not([data-role])"
        ).filter(has_text="permit").first
        expect(apply_btn).to_be_visible()
        with expect_successful_response(
            user.page, method="GET", path=f"/filters/{category.key}/test"
        ):
            apply_btn.click()

        expect(saved_popover).to_be_hidden()
        expect(filters.badges).to_contain_text("permit")
        expect(filters.save_button).to_be_disabled()
        expect(filters.save_button).to_contain_text("Saved")
        _expect_result_includes_excludes(filters.run(), matching_page, excluded_page)
    finally:
        if saved_filter_key is not None:
            saved = Entities.fetch_one(saved_filter_key, request=Fetch.direct())
            if saved is not None:
                Entities.delete(saved)


# @template filters.html::filter_bar
def test_named_saved_filter_inline_rename_and_url_persistence(get_admin):
    user = get_admin()
    category, matching_page, excluded_page, _, _ = _category_filter_context(user)
    user.go(category)

    filters = Filters(user, category)
    filters.set_condition(CategoryFilterConditions.NAME)
    filters.name_contains("Urgent").add_filter()

    # Ad-hoc active filter syncs ?fc= into the URL for shareable reload.
    expect(user.page).to_have_url(re.compile(r"[?&]fc="))
    user.page.reload()
    user.page.wait_for_selector("[lp-view][initialized]")
    reloaded = Filters(user, category)
    _expect_result_includes_excludes(reloaded.run(), matching_page, excluded_page)

    # Save with an explicit name via the Save popover; URL upgrades to ?filter=.
    initial_name = f"Urgent Triage {uuid4().hex[:6]}"
    renamed_name = f"Priority Queue {uuid4().hex[:6]}"
    saved_filter = reloaded.save_filter(name=initial_name)
    saved_key = saved_filter["key"]
    try:
        expect(user.page).to_have_url(
            re.compile(rf"[?&]filter={re.escape(saved_key)}\b")
        )

        # Inline rename inside the Saved Filters popover persists across reload.
        popover = reloaded.open_saved_popover(expect_fetch=False)
        row = popover.locator(f"[data-filter-key='{saved_key}']")
        expect(row.locator("[data-role='saved-name']")).to_have_text(initial_name)
        row.locator("button[data-role='saved-rename']").click()
        rename_input = row.locator("input[name='name']")
        expect(rename_input).to_be_visible()
        rename_input.fill(renamed_name)
        with expect_successful_response(
            user.page, method="PATCH", path=f"/filters/{saved_key}/rename"
        ):
            rename_input.press("Enter")
        expect(row.locator("[data-role='saved-name']")).to_have_text(renamed_name)

        user.reload(category)
        final_popover = Filters(user, category).open_saved_popover(expect_fetch=True)
        expect(
            final_popover.locator(
                f"[data-filter-key='{saved_key}'] [data-role='saved-name']"
            )
        ).to_have_text(renamed_name)
    finally:
        saved_entity = Entities.fetch_one(saved_key, request=Fetch.direct())
        if saved_entity:
            Entities.delete(saved_entity)


# @template categories/index.html::view
# @template filters.html::filter_bar
def test_category_csv_export_formats_multiselect_negatives_phones_and_formulas(
    get_admin,
):
    user = get_admin()
    token = uuid4().hex[:8]
    created_entities = []

    form_entity = Entities.FORM.create(
        {
            "name": f"CSV Export Form {token}",
            "form-type": "page",
            "schema": [
                {"id": "name", "type": "input", "input": "text", "title": "Name"},
                {"id": "offset", "type": "input", "input": "number", "title": "Offset"},
                {
                    "id": "phone",
                    "type": "input",
                    "input": "tel",
                    "title": "Support Phone",
                },
                {
                    "id": "formula_note",
                    "type": "input",
                    "input": "text",
                    "title": "Formula Note",
                },
                {
                    "id": "tags",
                    "type": "select",
                    "title": "Tags",
                    "multiple": True,
                    "options": [
                        {"value": "pump_primary", "label": "Pump, Primary"},
                        {"value": "backup", "label": "Backup"},
                        {"value": "critical", "label": "Critical"},
                    ],
                },
            ],
        }
    )
    form_entity.save()
    created_entities.append(form_entity)

    category_entity = Entities.CATEGORY.create(
        {"name": f"CSV Export Cat {token}", "form": form_entity}
    )
    category_entity.save()
    created_entities.append(category_entity)

    target_name = f"Export Target {token}"
    other_name = f"Export Other {token}"
    target_page = Entities.PAGE.create(
        {
            "name": target_name,
            "description": "Primary export fixture",
            "model": category_entity,
            "form": form_entity,
            "submission": {
                "offset": -12.5,
                "phone": "+15045550199",
                "formula_note": "=CMD()",
                "tags": ["pump_primary", "backup"],
            },
        }
    )
    target_page.save()
    created_entities.append(target_page)

    other_page = Entities.PAGE.create(
        {
            "name": other_name,
            "description": "Secondary export fixture",
            "model": category_entity,
            "form": form_entity,
            "submission": {
                "offset": 42.0,
                "phone": "+15045550100",
                "formula_note": "Normal note",
                "tags": ["critical"],
            },
        }
    )
    other_page.save()
    created_entities.append(other_page)

    try:
        category = Category(user=user)
        category.entity = category_entity
        user.go(category)

        # Unfiltered Category actions -> Export CSV
        menu = category.open_actions_menu()
        export_link = menu.get_by_role("menuitem", name="Export CSV")
        expect(export_link).to_be_visible()
        with user.page.expect_download() as download_info:
            export_link.click()

        assert download_info.value.suggested_filename.endswith(".csv")
        unfiltered_rows = list(
            csv.reader(
                io.StringIO(
                    Path(download_info.value.path()).read_text(encoding="utf-8")
                )
            )
        )
        headers = unfiltered_rows[0]
        by_name = {
            row_map["Name"]: row_map
            for row_map in (
                dict(zip(headers, row, strict=True)) for row in unfiltered_rows[1:]
            )
        }
        assert set(by_name) == {target_name, other_name}
        assert by_name[target_name]["Offset"] == "-12.5"
        assert by_name[target_name]["Support Phone"] == "+15045550199"
        assert by_name[target_name]["Formula Note"] == "'=CMD()"
        assert by_name[target_name]["Tags"] == "Pump, Primary; Backup"
        assert by_name[other_name]["Offset"] == "42"
        assert by_name[other_name]["Tags"] == "Critical"

        # Filtered bar -> Export CSV exports only matching rows with the same formatting
        filters = Filters(user, category)
        filters.set_condition(CategoryFilterConditions.NAME)
        filters.name_contains("Export Target").add_filter()
        expect(
            filters.run().locator("tr").filter(has_text=target_name)
        ).to_be_visible()

        filtered_export = filters.bar_actions.locator(
            "[data-role='export-filtered-csv']"
        )
        expect(filtered_export).to_be_visible()
        with user.page.expect_download() as filtered_download_info:
            filtered_export.click()

        assert filtered_download_info.value.suggested_filename.endswith(".csv")
        filtered_rows = list(
            csv.reader(
                io.StringIO(
                    Path(filtered_download_info.value.path()).read_text(
                        encoding="utf-8"
                    )
                )
            )
        )
        assert len(filtered_rows) == 2
        filtered_record = dict(zip(filtered_rows[0], filtered_rows[1], strict=True))
        assert filtered_record["Name"] == target_name
        assert filtered_record["Offset"] == "-12.5"
        assert filtered_record["Support Phone"] == "+15045550199"
        assert filtered_record["Formula Note"] == "'=CMD()"
        assert filtered_record["Tags"] == "Pump, Primary; Backup"
    finally:
        for entity in reversed(created_entities):
            loaded = Entities.fetch_one(entity.urlsafe_key, request=Fetch.direct())
            if loaded is not None:
                Entities.delete(loaded)


# @template categories/index.html::view
# @template table.html::table
def test_category_pages_summary_aggregation_and_partial_scope_badge(get_admin):
    user = get_admin()
    token = uuid4().hex[:8]
    created_entities = []

    form_entity = Entities.FORM.create(
        {
            "name": f"Category Summary Form {token}",
            "form-type": "page",
            "schema": [
                {
                    "id": "input-score1",
                    "type": "input",
                    "input": "number",
                    "title": "Score",
                },
                {
                    "id": "checkbox-passed1",
                    "type": "checkbox",
                    "title": "Passed",
                },
            ],
        }
    )
    form_entity.save()
    created_entities.append(form_entity)

    category_entity = Entities.CATEGORY.create(
        {"name": f"Category Summary {token}", "form": form_entity}
    )
    category_entity.save()
    created_entities.append(category_entity)

    pages = []
    for idx in range(27):
        page_entity = Entities.PAGE.create(
            {
                "name": f"Summary Page {idx + 1:02d} {token}",
                "model": category_entity,
                "form": form_entity,
                "submission": {"input-score1": 10, "checkbox-passed1": idx < 20},
            }
        )
        pages.append(page_entity)
    Entities.save(*pages)
    created_entities.extend(pages)

    try:
        category = Category(user=user)
        category.entity = category_entity
        user.go(category)

        view = user.locate("[lp-view][data-kind='category']")
        expect(view).to_have_attribute("initialized", "")
        table = view.locator("#table")
        expect(table.locator("tbody > tr[lp-entity]")).to_have_count(25)

        # Make Score visible.
        vis_toggle = view.locator(
            "button[lp-show='table:TableVisibility'][aria-label='Choose visible columns']"
        )
        vis_toggle.click()
        popover = user.locate("[data-role='columns-popover']")
        expect(popover).to_be_visible()
        popover.locator("input[type='checkbox'][name='input-score1']").set_checked(True)
        vis_toggle.click()
        expect(popover).to_be_hidden()

        # Opt-in summary footer starts hidden.
        summary_toggle = view.locator(
            "button[data-role='table-summary-toggle'][data-for='table']"
        )
        expect(summary_toggle).to_have_attribute("data-active", "false")
        expect(table.locator("tfoot[data-role='table-aggregation']")).to_have_count(0)

        # Open summary row -> computes over 25 loaded rows with partial scope badge.
        summary_toggle.click()
        tfoot = table.locator("tfoot[data-role='table-aggregation']")
        expect(tfoot).to_be_visible()

        score_trigger = tfoot.locator(
            "td[data-column='input-score1'] button[data-role='aggregation-trigger']"
        )
        score_trigger.click()
        menu = user.page.locator("[data-role='aggregation-popover']:popover-open")
        expect(menu).to_be_visible()
        menu.locator("button[data-op='sum']").click()
        expect(score_trigger).to_contain_text("Sum")
        expect(score_trigger).to_contain_text("250")

        scope_badge = tfoot.locator("[data-role='aggregation-scope-badge']")
        expect(scope_badge).to_be_visible()
        expect(scope_badge).to_contain_text("25 loaded")

        # Load all remaining rows -> summary recalculates live to 270 and scope badge hides.
        load_all_btn = view.locator("button[data-role='load-all']")
        expect(load_all_btn).to_be_visible()
        with expect_successful_response(
            user.page, method="GET", path=f"/categories/{category.key}/rows"
        ):
            load_all_btn.click()

        expect(table.locator("tbody > tr[lp-entity]")).to_have_count(27)
        expect(score_trigger).to_contain_text("270")
        expect(scope_badge).to_be_hidden()

        # Reload persists summary open state & Sum selection.
        user.reload(category)
        reloaded_tfoot = user.locate("#table tfoot[data-role='table-aggregation']")
        expect(reloaded_tfoot).to_be_visible()
        expect(
            reloaded_tfoot.locator(
                "td[data-column='input-score1'] button[data-role='aggregation-trigger']"
            )
        ).to_contain_text("Sum")
    finally:
        for entity in reversed(created_entities):
            loaded = Entities.fetch_one(entity.urlsafe_key, request=Fetch.direct())
            if loaded is not None:
                Entities.delete(loaded)
