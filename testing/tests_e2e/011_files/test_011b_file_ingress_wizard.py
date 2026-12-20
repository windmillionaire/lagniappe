"""
Tests for the CSV ingress import wizard on file pages.

Verified against:
- lagniappe/web/routes/files/ingress.py
- lagniappe/web/templates/files/ingress.html
- lagniappe/web/templates/files/status.html
- lagniappe/web/templates/files/status/*.html
- src/script/widgets/ingress.ts
"""

import re
from uuid import uuid4

from playwright.sync_api import expect
import pytest

from lagniappe.core.definitions import Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import get as database_get
from testing.definitions import Categories, Forms, SitePages, Uploads
from testing.elements import IngressWizard, SpinnerButtons
from testing.resources import File

pytestmark = pytest.mark.e2e


PAGE_IMPORT_CATEGORY = "Ingress Wizard Pages"
PAGE_IMPORT_FORM = "Ingress Wizard Page Form"
TASK_IMPORT_PROJECT = "Ingress Wizard Tasks"
TASK_IMPORT_FORM = "Ingress Wizard Task Form"
TARGET_PAGE_NAMES = ("Alpha Intake", "Beta Follow Up")


def _open_import_upload_form(user):
    admin = user.go(SitePages.ADMIN)
    return admin.open_import_upload_form()


def _upload_ingress_file(user, upload):
    admin = user.go(SitePages.ADMIN)
    file_item = admin.import_file(upload)

    file = File(user=user)
    file.key = file_item.get_attribute("data-key")

    user.go(file)
    return file, IngressWizard.open(user)


def _advance_page_import_to_assign(user, upload):
    file, wizard = _upload_ingress_file(user, upload)

    wizard.expect_stage("PROCESS_CSV", "Row Count")
    wizard.continue_stage("CHOOSE_TYPE", "Row Type")
    expect(wizard.progress.locator(wizard.ROW_TYPE_PAGE)).to_be_checked()

    wizard.continue_stage("CHOOSE_PARENT", "Choose or Create a Category")
    wizard.fill_parent_name(PAGE_IMPORT_CATEGORY)

    wizard.continue_stage("CHOOSE_FORM", "Choose or Create a Form")
    wizard.choose_form_mode("use-columns")
    wizard.fill_form_name(PAGE_IMPORT_FORM)

    wizard.continue_stage("ASSIGN_COLUMNS", "Assign Columns")
    expect(wizard.progress).to_contain_text("Form:")
    expect(wizard.progress).to_contain_text(PAGE_IMPORT_FORM)
    expect(wizard.progress.get_by_role("row", name="name")).to_be_visible()
    expect(wizard.progress.get_by_role("row", name="description")).to_be_visible()
    return file, wizard


def _create_task_target_pages(user):
    category = Categories.test_empty_category.get(user)
    existing_names = {
        page.name
        for page in Entities.fetch(
            *database_get.pages(category.key, limit=None).results,
            request=Fetch.direct(),
        )
    }

    for name in TARGET_PAGE_NAMES:
        if name in existing_names:
            continue
        page = Entities.PAGE.create(
            {
                "name": name,
                "description": f"Target page for {name}",
                "model": category.entity,
            }
        )
        page.save()

    return category


# @template home/ingress.html::upload_ingress_file
# @template files/ingress.html::ingress
# @template files/status.html::column_values
# @template files/status.html::row_type_choices
# @template files/status/parent.html::category_choice
# @template files/status/form.html::form_choice
# @template files/status/assign.html::assign_columns
# @template files/status/verify.html::verify_import
# @template files/status/results.html::importing
# @template files/status/results.html::completed
def test_import_wizard_page_import_full_lifecycle(get_admin, get_user):
    user = get_admin()
    _, wizard = _upload_ingress_file(user, Uploads.ingress_pages_import_csv)

    wizard.expect_stage("PROCESS_CSV", "Row Count")
    expect(wizard.progress).to_contain_text("The file contains 2 rows.")
    expect(wizard.progress).to_contain_text("Columns Found")
    expect(wizard.progress).to_contain_text("name")
    expect(wizard.progress).to_contain_text("description")
    expect(wizard.progress).to_contain_text("status")
    expect(wizard.stage_button("PROCESS_CSV")).to_contain_text("Verify Columns")
    expect(wizard.stage_button("CHOOSE_TYPE")).to_contain_text("Select Entity Type")

    wizard.continue_stage("CHOOSE_TYPE", "Row Type")
    expect(wizard.progress.locator(wizard.ROW_TYPE_PAGE)).to_be_checked()

    wizard.continue_stage("CHOOSE_PARENT", "Choose or Create a Category")
    wizard.fill_parent_name(PAGE_IMPORT_CATEGORY)

    wizard.continue_stage("CHOOSE_FORM", "Choose or Create a Form")
    wizard.choose_form_mode("use-columns")
    wizard.fill_form_name(PAGE_IMPORT_FORM)

    wizard.continue_stage("ASSIGN_COLUMNS", "Assign Columns")
    expect(wizard.progress).to_contain_text("Form:")
    expect(wizard.progress).to_contain_text(PAGE_IMPORT_FORM)
    expect(wizard.progress.get_by_role("row", name="name")).to_be_visible()
    expect(wizard.progress.get_by_role("row", name="description")).to_be_visible()

    wizard.continue_stage("VERIFY_IMPORT", "Verify Page Import")
    expect(wizard.progress).to_contain_text(PAGE_IMPORT_CATEGORY)
    expect(wizard.progress).to_contain_text(PAGE_IMPORT_FORM)
    expect(wizard.progress).to_contain_text("Column Mapping")
    expect(wizard.progress).to_contain_text("{ name }")
    expect(wizard.progress).to_contain_text("{ description }")

    wizard.start_import()

    results = wizard.progress.locator(wizard.COMPLETED_RESULTS)
    expect(results).to_be_visible()
    expect(results).to_contain_text("Alpha Intake")
    expect(results).to_contain_text("Beta Follow Up")


# @template files/status.html::row_type_choices
# @template files/status/parent.html::project_choice
# @template files/status/form.html::form_choice
# @template files/status/assign.html::assign_columns
# @template files/status/verify.html::verify_import
def test_import_wizard_task_import_stages_and_page_form_lookup(get_admin, get_user):
    user = get_admin()
    page_form = Forms.test_create_category_with_form.get(user)
    _create_task_target_pages(user)
    _, wizard = _upload_ingress_file(user, Uploads.ingress_tasks_stages_csv)

    wizard.expect_stage("PROCESS_CSV", "Row Count")
    wizard.continue_stage("CHOOSE_TYPE", "Row Type")
    wizard.choose_row_type("task")
    expect(wizard.progress.locator(wizard.ROW_TYPE_TASK)).to_be_checked()

    wizard.continue_stage("CHOOSE_PARENT", "Choose or Create a Project")
    wizard.fill_parent_name(TASK_IMPORT_PROJECT)

    wizard.continue_stage("CHOOSE_FORM", "Choose or Create a Form")
    wizard.choose_form_mode("use-columns")
    wizard.fill_form_name(TASK_IMPORT_FORM)

    wizard.continue_stage("ASSIGN_COLUMNS", "Assign Columns")
    expect(wizard.progress).to_contain_text(TASK_IMPORT_FORM)
    expect(wizard.progress).to_contain_text("Each row creates a new task")
    expect(wizard.progress.get_by_role("row", name="name")).to_be_visible()
    expect(wizard.progress.get_by_role("row", name="notes")).to_be_visible()
    expect(wizard.progress.get_by_role("row", name="completed_on")).to_be_visible()
    expect(
        wizard.progress.locator("select option[value='task_name']").first
    ).to_have_text("Task Name")

    wizard.continue_stage("VERIFY_IMPORT", "Verify Task Import")
    expect(wizard.progress).to_contain_text(TASK_IMPORT_PROJECT)
    expect(wizard.progress).to_contain_text(TASK_IMPORT_FORM)
    expect(wizard.progress).to_contain_text("Column Mapping")
    expect(wizard.progress).to_contain_text("{ name }")

    wizard.set_stage("ASSIGN_COLUMNS", "Assign Columns")
    wizard.ignore_column("name")

    wizard.continue_stage("VERIFY_IMPORT", "Verify Task Import")
    expect(wizard.section("page-index-field")).to_be_visible()
    expect(wizard.section("page-form-index")).to_contain_text("name")
    expect(wizard.section("page-form-index")).to_contain_text("Name")

    wizard.choose_page_index_mode("page-form")
    wizard.select_page_index_form(page_form.definition.name)
    wizard.select_index_source("name")
    wizard.select_index_destination("Pseudonym")

    expect(
        wizard.section("page-form-index").locator(
            "[data-option='page-form'] input[role='combobox']"
        )
    ).to_have_attribute("placeholder", page_form.definition.name)
    expect(wizard.section("page-form-index")).to_contain_text("Pseudonym")


# @template files/status/parent.html::category_choice
def test_import_wizard_error_persists_on_reopen_and_stage_navigation_reconciles(
    get_admin, get_user
):
    user = get_admin()
    file, wizard = _upload_ingress_file(user, Uploads.ingress_pages_stage_nav_csv)

    wizard.continue_stage("CHOOSE_TYPE", "Row Type")
    wizard.continue_stage("CHOOSE_PARENT", "Choose or Create a Category")
    wizard.choose_parent_mode("existing-parent")
    wizard.continue_stage()

    wizard.expect_stage("CHOOSE_PARENT", "Choose or Create a Category")
    expect(wizard.progress.locator(wizard.ERROR)).to_contain_text(
        "Please select an existing option"
    )

    user.go(SitePages.HOME)
    user.go(file)
    reopened = IngressWizard.open(user)

    reopened.expect_stage("CHOOSE_PARENT", "Choose or Create a Category")
    expect(reopened.progress.locator(reopened.ERROR)).to_contain_text(
        "Please select an existing option"
    )

    reopened.set_stage("CHOOSE_TYPE", "Row Type")
    reopened.choose_row_type("task")
    reopened.continue_stage("CHOOSE_PARENT", "Choose or Create a Project")


def test_import_wizard_rejects_non_csv_upload(get_admin, get_user, browser_failures):
    user = get_admin()
    form = _open_import_upload_form(user)

    Uploads.plain_text_file.set(form)
    with browser_failures.expect_http_error(
        user,
        status=422,
        path="/files/ingress",
    ):
        with user.page.expect_response("**/ingress") as response_info:
            SpinnerButtons.UPLOAD.click(form)
        assert response_info.value.status == 422
        expect(form).to_be_visible()
        expect(form.locator("[data-role='error']")).to_contain_text(
            "File must be a CSV or TSV file."
        )


def test_import_wizard_selects_existing_parent_and_form(get_admin, get_user):
    user = get_admin()
    category = Categories.test_empty_category.get(user)
    form = Forms.test_create_page_form.get(user)
    _, wizard = _upload_ingress_file(user, Uploads.ingress_pages_existing_csv)

    wizard.continue_stage("CHOOSE_TYPE", "Row Type")
    wizard.continue_stage("CHOOSE_PARENT", "Choose or Create a Category")
    wizard.choose_parent_mode("existing-parent")
    wizard.select_existing_parent(category.definition.name)

    wizard.continue_stage("CHOOSE_FORM", "Choose or Create a Form")
    expect(wizard.progress).to_contain_text(category.definition.name)
    wizard.choose_form_mode("existing-form")
    wizard.select_existing_form(form.definition.name)
    expect(
        wizard.progress.locator(f"{wizard.SEPARATOR} input[role='combobox']")
    ).to_be_visible()

    wizard.continue_stage("ASSIGN_COLUMNS", "Assign Columns")
    expect(wizard.progress).to_contain_text(form.definition.name)

    wizard.continue_stage("VERIFY_IMPORT", "Verify Page Import")
    expect(wizard.progress).to_contain_text(category.definition.name)
    expect(wizard.progress).to_contain_text(form.definition.name)


def test_import_wizard_ignored_columns_are_not_imported(get_admin, get_user):
    user = get_admin()
    _, wizard = _advance_page_import_to_assign(user, Uploads.ingress_pages_ignored_csv)

    wizard.ignore_column("status")
    expect(wizard.column_row("status").locator("[lp-select]")).to_have_class(
        re.compile(".*opacity-50.*")
    )

    wizard.continue_stage("VERIFY_IMPORT", "Verify Page Import")
    expect(wizard.progress).to_contain_text("{ name }")
    expect(wizard.progress).to_contain_text("{ description }")
    expect(wizard.progress).not_to_contain_text("{ status }")

    wizard.start_import()

    results = wizard.progress.locator(wizard.COMPLETED_RESULTS)
    expect(results).to_be_visible()
    expect(results).to_contain_text("Alpha Intake")
    expect(results).to_contain_text("Beta Follow Up")

    items = results.locator("li[lp-entity][data-key]")
    expect(items).to_have_count(2)
    created_keys = items.evaluate_all("nodes => nodes.map(node => node.dataset.key)")
    created_pages = [
        Entities.fetch_one(key, request=Fetch.direct()) for key in created_keys
    ]
    by_name = {page.name: page for page in created_pages}
    assert set(by_name) == {"Alpha Intake", "Beta Follow Up"}
    assert by_name["Alpha Intake"].description == "First imported page"
    assert by_name["Beta Follow Up"].description == "Second imported page"

    imported_form = Entities.fetch_one(
        created_pages[0].properties.form.key,
        request=Fetch.direct(),
    )
    status_field_ids = [
        field["id"]
        for field in (imported_form.schema or [])
        if str(field.get("title", "")).casefold() == "status"
    ]
    assert status_field_ids
    for page in created_pages:
        submission = page.properties.submission.value or {}
        for field_id in status_field_ids:
            assert not submission.get(field_id)
        serialized = " ".join(
            str(value) for value in submission.values() if value is not None
        )
        assert "Ready" not in serialized
        assert "Waiting" not in serialized


class _CsvPathUpload:
    def __init__(self, path):
        self.path = path

    def set(self, form):
        form.locator("input[type='file']").set_input_files(self.path)


# @template files/status/form.html::form_choice
# @template files/status/verify.html::verify_import
# @template files/status/results.html::completed
def test_import_wizard_existing_form_separator_and_task_page_matching(
    get_admin, tmp_path
):
    user = get_admin()
    token = uuid4().hex[:6]
    code_1 = f"GEN-{token}"
    code_2 = f"CHL-{token}"
    created_keys: list[str] = []

    page_form = Entities.FORM.create(
        {
            "name": f"Ingress Asset Form {token}",
            "form-type": "page",
            "schema": [
                {"id": "name", "type": "input", "input": "text", "title": "Name"},
                {
                    "id": "asset_code",
                    "type": "input",
                    "input": "text",
                    "title": "Asset Code",
                },
                {
                    "id": "tags",
                    "type": "select",
                    "title": "Tags",
                    "multiple": True,
                    "options": [
                        {"value": "pump_primary", "label": "Pump, Primary"},
                        {"value": "backup", "label": "Backup"},
                    ],
                },
            ],
        }
    )
    page_form.save()
    created_keys.append(page_form.urlsafe_key)

    task_form = Entities.FORM.create(
        {
            "name": f"Ingress Work Order Form {token}",
            "form-type": "task",
            "schema": [
                {"id": "notes", "type": "textarea", "title": "Notes"},
            ],
        }
    )
    task_form.save()
    created_keys.append(task_form.urlsafe_key)

    category = Entities.CATEGORY.create({"name": f"Ingress Assets Cat {token}"})
    category.save()
    created_keys.append(category.urlsafe_key)

    project = Entities.PROJECT.create({"name": f"Ingress Work Proj {token}"})
    project.save()
    created_keys.append(project.urlsafe_key)

    try:
        # 1. Import Pages using existing form + explicit semicolon multi-value separator.
        pages_csv = tmp_path / f"assets_{token}.csv"
        pages_csv.write_text(
            "Name,Asset Code,Tags\n"
            f'Generator {token},{code_1},"Pump, Primary; Backup"\n'
            f"Chiller {token},{code_2},Backup\n",
            encoding="utf-8",
        )
        page_file, wizard = _upload_ingress_file(user, _CsvPathUpload(pages_csv))
        created_keys.append(page_file.key)

        wizard.expect_stage("PROCESS_CSV", "Row Count")
        wizard.continue_stage("CHOOSE_TYPE", "Row Type")
        wizard.continue_stage("CHOOSE_PARENT", "Choose or Create a Category")
        wizard.choose_parent_mode("existing-parent")
        wizard.select_existing_parent(category.name)

        wizard.continue_stage("CHOOSE_FORM", "Choose or Create a Form")
        wizard.choose_form_mode("existing-form")
        wizard.select_existing_form(page_form.name)
        wizard.select_separator(";")

        wizard.continue_stage("ASSIGN_COLUMNS", "Assign Columns")
        wizard.continue_stage("VERIFY_IMPORT", "Verify Page Import")
        wizard.start_import()

        page_results = wizard.progress.locator(wizard.COMPLETED_RESULTS)
        expect(page_results).to_be_visible()
        expect(page_results.locator("p.text-delete-default")).to_have_count(0)
        page_items = page_results.locator("li[lp-entity][data-key]")
        expect(page_items).to_have_count(2)
        imported_page_keys = page_items.evaluate_all(
            "nodes => nodes.map(node => node.dataset.key)"
        )
        created_keys.extend(imported_page_keys)
        imported_pages = {
            page.name: page
            for page in (
                Entities.fetch_one(key, request=Fetch.direct())
                for key in imported_page_keys
            )
            if page is not None
        }
        generator_page = imported_pages[f"Generator {token}"]
        chiller_page = imported_pages[f"Chiller {token}"]

        gen_sub = generator_page.properties.submission.value or {}
        assert gen_sub["tags"] == ["pump_primary", "backup"]
        assert gen_sub["asset_code"] == code_1

        # 2. Import Tasks matching Pages by Name.
        name_tasks_csv = tmp_path / f"tasks_name_{token}.csv"
        name_tasks_csv.write_text(
            "Name,Task Name,Notes\n"
            f"Generator {token},Inspect Generator {token},Matched via page name\n",
            encoding="utf-8",
        )
        name_file, name_wizard = _upload_ingress_file(
            user, _CsvPathUpload(name_tasks_csv)
        )
        created_keys.append(name_file.key)

        name_wizard.expect_stage("PROCESS_CSV", "Row Count")
        name_wizard.continue_stage("CHOOSE_TYPE", "Row Type")
        name_wizard.choose_row_type("task")
        name_wizard.continue_stage("CHOOSE_PARENT", "Choose or Create a Project")
        name_wizard.choose_parent_mode("existing-parent")
        name_wizard.select_existing_parent(project.name)
        name_wizard.continue_stage("CHOOSE_FORM", "Choose or Create a Form")
        name_wizard.choose_form_mode("existing-form")
        name_wizard.select_existing_form(task_form.name)
        name_wizard.continue_stage("ASSIGN_COLUMNS", "Assign Columns")
        name_wizard.continue_stage("VERIFY_IMPORT", "Verify Task Import")
        name_wizard.start_import()

        name_results = name_wizard.progress.locator(name_wizard.COMPLETED_RESULTS)
        expect(name_results).to_be_visible()
        expect(name_results.locator("p.text-delete-default")).to_have_count(0)
        name_task_items = name_results.locator("li[lp-entity][data-key]")
        expect(name_task_items).to_have_count(1)
        name_task_key = name_task_items.evaluate_all(
            "nodes => nodes.map(node => node.dataset.key)"
        )[0]
        created_keys.append(name_task_key)
        name_task = Entities.fetch_one(name_task_key, request=Fetch.direct())
        assert name_task is not None
        assert name_task.page.key == generator_page.key

        # 3. Import Tasks matching Pages by an indexed TextInput field on the Page Form.
        code_tasks_csv = tmp_path / f"tasks_code_{token}.csv"
        code_tasks_csv.write_text(
            "Asset Code,Task Name,Notes\n"
            f"{code_2},Service Chiller {token},Matched via text code\n",
            encoding="utf-8",
        )
        code_file, code_wizard = _upload_ingress_file(
            user, _CsvPathUpload(code_tasks_csv)
        )
        created_keys.append(code_file.key)

        code_wizard.expect_stage("PROCESS_CSV", "Row Count")
        code_wizard.continue_stage("CHOOSE_TYPE", "Row Type")
        code_wizard.choose_row_type("task")
        code_wizard.continue_stage("CHOOSE_PARENT", "Choose or Create a Project")
        code_wizard.choose_parent_mode("existing-parent")
        code_wizard.select_existing_parent(project.name)
        code_wizard.continue_stage("CHOOSE_FORM", "Choose or Create a Form")
        code_wizard.choose_form_mode("existing-form")
        code_wizard.select_existing_form(task_form.name)
        code_wizard.continue_stage("ASSIGN_COLUMNS", "Assign Columns")
        code_wizard.continue_stage("VERIFY_IMPORT", "Verify Task Import")

        expect(code_wizard.section("page-index-field")).to_be_visible()
        code_wizard.choose_page_index_mode("page-form")
        code_wizard.select_page_index_form(page_form.name)
        code_wizard.select_index_source("Asset Code")
        code_wizard.select_index_destination("Asset Code")
        code_wizard.start_import()

        code_results = code_wizard.progress.locator(code_wizard.COMPLETED_RESULTS)
        expect(code_results).to_be_visible()
        expect(code_results.locator("p.text-delete-default")).to_have_count(0)
        code_task_items = code_results.locator("li[lp-entity][data-key]")
        expect(code_task_items).to_have_count(1)
        code_task_key = code_task_items.evaluate_all(
            "nodes => nodes.map(node => node.dataset.key)"
        )[0]
        created_keys.append(code_task_key)
        code_task = Entities.fetch_one(code_task_key, request=Fetch.direct())
        assert code_task is not None
        assert code_task.page.key == chiller_page.key
    finally:
        for key in reversed(created_keys):
            entity = Entities.fetch_one(key, request=Fetch.direct())
            if entity is not None:
                Entities.delete(entity)
