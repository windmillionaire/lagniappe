import json
import re
from dataclasses import replace
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from lagniappe.core.entities import Entities
from lagniappe.core.definitions import Fetch
from testing.definitions import (
    CommonFormFields,
    Forms,
    PageFormFields,
    Schemas,
    SitePages,
    TaskFormFields,
)
from testing.elements import Buttons, FormElements, Modal, SpinnerButtons, Table
from testing.resources.form import Builder
from testing.resources.site import FormIndex
from testing.definitions.form_definitions import FormDefinition
from testing.resources import Form
from testing.utility.reconnect import expect_reconnect_refresh
from testing.utility.live_ai import submit_live_ai
from testing.utility.network import expect_successful_response, multipart_form_fields, scoped_browser_route


# @template forms/index.html::view
def test_forms_index_page(get_admin, get_user, browser_failures):
    user = get_admin()
    user.go(SitePages.FORM_INDEX)

    expect(user.page).to_have_title(re.compile(r"Form Index"))
    expect(user.locate(Table.TABLE)).to_be_attached()
    expect(user.locate("button[lp-show='table:TableEditor']")).not_to_be_attached()

    external_form = Entities.FORM.create(
        {
            "name": f"Refresh Fingerprint Form {uuid4().hex}",
            "form-type": "page",
        }
    )
    external_form.save()
    try:
        with expect_reconnect_refresh(user, browser_failures):
            user.offline = False

        expect(Table(user).get_row(external_form.name)).to_be_visible()
    finally:
        Entities.delete(external_form)

    create_button = user.locate(FormIndex.CREATE_FORM_BUTTON)
    expect(create_button).to_be_visible()
    create_button.click()
    expect(user.locate(FormIndex.CREATE_FORM_WIDGET)).to_be_visible()
    user.locate("#tools [lp-close]").click()
    expect(user.locate("#tools")).to_be_hidden()


# @template delete/form.html::instance_link
def test_form_delete_modal_lists_page_and_task_users(get_admin, get_user):
    user = get_admin()
    suffix = uuid4().hex
    form = Entities.FORM.create(
        {"name": f"Delete Usage Form {suffix}", "form-type": "page"}
    )
    category = Entities.CATEGORY.create(
        {
            "name": f"Delete Usage Category {suffix}",
        }
    )
    form.save()
    category.save()
    pages = []
    tasks = []

    try:
        for index in range(3):
            page = Entities.PAGE.create(
                {
                    "name": f"Delete Usage Page {index} {suffix}",
                    "model": category,
                    "form": form,
                }
            )
            page.save()
            pages.append(page)

        for index in range(3):
            task = Entities.TASK.create(
                {
                    "name": f"Delete Usage Task {index} {suffix}",
                    "page": pages[index],
                    "form": form,
                }
            )
            task.save()
            tasks.append(task)

        user.go(SitePages.FORM_INDEX)
        trigger = Table(user).get_row(form.name).locator(
            f"td[data-column='delete'] {Buttons.LP_DELETE}"
        )
        with user.page.expect_response(f"**/l/delete/{form.urlsafe_key}"):
            modal = Modal(user.page).open(trigger)

        links = modal.element.locator("a[data-role='title']")
        expect(links).to_have_count(5)
        expect(modal.element).to_contain_text("and 1 more")
        expect(
            modal.element.locator("a[data-role='title'][data-kind='page']")
        ).to_have_count(3)
        expect(
            modal.element.locator("a[data-role='title'][data-kind='task']")
        ).to_have_count(2)
        expected_links = [*pages, *tasks[:2]]
        expect(links).to_have_text([entity.name for entity in expected_links])
        for index, entity in enumerate(expected_links):
            link = links.nth(index)
            expect(link).to_have_attribute("data-kind", entity.kind)
            route = "pages" if entity.kind == "page" else "tasks"
            expect(link).to_have_attribute(
                "href", f"/{route}/{entity.urlsafe_key}"
            )

        modal.click("Cancel")
    finally:
        Entities.delete(*tasks)
        Entities.delete(*pages)
        Entities.delete(form, category)


def _create_form(user, form, create_form):
    with user.page.expect_response("**/create"):
        SpinnerButtons.CREATE.click(create_form)
    table = Table(user)
    new_row = table.new_row(form.definition.name)
    return new_row.get_attribute("data-key")


# @template forms/tools.html::create_form
# @template forms/builder.html::main
def test_create_page_form(get_admin, get_user):
    user = get_admin()
    form = Form(user=user, definition=replace(
        Forms.test_create_page_form.value.definition,
        name=f"Created Page Form {uuid4().hex}",
    ))
    form_index = user.go(SitePages.FORM_INDEX)
    create_form = form_index.create_form_form()
    create_form.locator(FormElements.NAME).fill(form.definition.name)
    create_form.locator(form_index.FORM_TYPE_PAGE).check()

    form.key = _create_form(user, form, create_form)

    builder = form.builder
    expect(user.page.locator(builder.FORM_NAME)).to_be_visible()
    expect(user.page.locator(builder.FORM_NAME)).to_have_text(form.definition.name)

    defaults = builder.default
    expect(defaults.locator("#name")).not_to_be_attached()
    expect(defaults.locator("#description")).not_to_be_attached()

    components = user.locate(builder.COMPONENTS_COLUMN)
    for element_type in CommonFormFields:
        expect(components.locator(element_type.value)).to_be_visible()
    for element_type in PageFormFields:
        expect(components.locator(element_type.value)).to_be_visible()


# @template forms/tools.html::create_form
# @template forms/builder.html::main
def test_create_task_form(get_admin, get_user):
    user = get_admin()
    form = Form(user=user, definition=replace(
        Forms.test_create_task_form.value.definition,
        name=f"Created Task Form {uuid4().hex}",
    ))
    form_index = user.go(SitePages.FORM_INDEX)
    create_form = form_index.create_form_form()
    create_form.locator(FormElements.NAME).fill(form.definition.name)
    create_form.locator(form_index.FORM_TYPE_TASK).check()

    form.key = _create_form(user, form, create_form)

    builder = form.builder
    expect(user.page.locator(builder.FORM_NAME)).to_be_visible()
    expect(user.page.locator(builder.FORM_NAME)).to_have_text(form.definition.name)

    defaults = builder.default
    expect(defaults.locator("#name")).not_to_be_attached()
    expect(defaults.locator("#description")).not_to_be_attached()

    components = user.locate(builder.COMPONENTS_COLUMN)
    for element_type in CommonFormFields:
        expect(components.locator(element_type.value)).to_be_visible()
    for element_type in TaskFormFields:
        expect(components.locator(element_type.value)).to_be_visible()


# @template forms/builder.html::header
def test_copy_form_from_builder_title_menu(get_admin, get_user):
    user = get_admin()
    source = Form(
        user=user,
        definition=FormDefinition(
            name="Builder Copy Source",
            form_type="page",
            schema=Schemas.selection_types.get(),
        ),
    ).create()
    builder = source.builder
    source_schema = builder.schema

    actions = user.page.get_by_role("button", name="Form actions")
    actions.click()
    menu = user.page.get_by_role("menu", name="Form actions")
    expect(menu).to_be_visible()
    menu.get_by_role("menuitem", name="Delete Form").click()

    modal = Modal(user.page)
    expect(modal.element).to_be_visible()
    expect(modal.element).to_contain_text(source.definition.name)
    modal.click("Cancel")

    renamed = "Renamed Builder Copy Source"
    name_display = user.locate(Builder.FORM_NAME)
    name_display.click()
    name_input = user.locate("#form-name-input")
    expect(name_input).to_be_visible()
    name_input.fill(renamed)
    name_input.press("Enter")
    expect(name_display).to_have_text(renamed)

    menu_icon = actions.locator(".icon[data-icon='menu']")
    expect(menu_icon.locator(":scope > .icon-glyph")).to_have_text(
        "keyboard_arrow_down"
    )
    assert menu_icon.locator(":scope > .icon-glyph").evaluate(
        "(glyph) => glyph.scrollWidth <= glyph.parentElement.clientWidth + 1"
    )

    actions.click()
    menu = user.page.get_by_role("menu", name="Form actions")
    copy_action = menu.get_by_role("menuitem", name="Copy Form")
    expect(copy_action).to_be_visible()
    expect(copy_action).to_have_attribute("data-kind", "form")
    expect(copy_action.locator('.icon[data-icon="form"]')).to_have_count(1)
    with user.page.expect_response("**/forms/*/copy"):
        copy_action.click()

    expect(user.locate(Builder.FORM_NAME)).to_have_text(f"Copy of {renamed}")
    copied_view = user.locate("[lp-view][data-kind='builder']")
    expect(copied_view).to_have_attribute("initialized", "")
    expect(copied_view).not_to_have_attribute("data-key", source.key)
    expect(copied_view).to_have_attribute("data-form-type", "page")
    assert Builder(user).schema == source_schema


def test_add_inputs_to_form(get_admin, get_user):
    user = get_admin()
    form = Forms.test_add_inputs_to_form.get(user)
    schema = Schemas.add_inputs.get()

    builder = form.builder
    for field in schema:
        builder.add_field(field)

    expect(user.page.locator(builder.UNSAVED)).to_be_visible()
    expect(user.locate(builder.SAVE_BUTTON)).to_have_attribute("data-kind", "unsaved")
    builder.save()

    expect(user.locate(builder.SAVE_BUTTON)).to_have_attribute("data-kind", "saved")

    user.page.reload()
    builder = Builder(user)
    for field in schema:
        element = field.locate(builder.model)
        expect(element).to_be_visible()


# @template forms/builder.html::generate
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
def test_generate_form_schema_live_saved_state(get_admin, get_user, request, browser_failures, live_ai_quota):
    """
    Exercise real builder generation with bounded quota recovery.

    Generation changes only the current draft. The builder remains unsaved and
    the durable Form is unchanged until the user explicitly saves. The ``ai``
    mark saves the prompt and response under
    reports/test_reports/ for review.
    """
    user = get_admin()
    form = Form(
        user=user,
        definition=FormDefinition(
            name="Live AI Generated Schema Form",
            form_type="page",
        ),
    ).create()

    builder = form.builder
    persisted_before = Entities.fetch_one(form.key, request=Fetch.root())
    before = dict(persisted_before.db)
    prompt = (
        "Create a compact volunteer intake form with full name, email, "
        "phone number, preferred role, availability, and notes."
    )

    report = request.node.ai_results
    report.record("form", {"name": form.definition.name, "key": form.key})
    report.record("prompt", prompt)

    user.locate("button[data-role='generate']").click()
    generate = user.locate("form#generate")
    expect(generate).to_be_visible()
    generate.locator("textarea[name='description']").fill(prompt)

    def fallback():
        from lagniappe.core.tools.ai.form_draft import prepare_generated_changes

        def reply(route):
            data = dict(multipart_form_fields(route.request))
            draft = {"schema": json.loads(data["schema"]), "html_fields": json.loads(data["html_fields"])}
            fields = [
                {"id": "qa-full-name", "type": "input", "input": "text", "title": "Full name"},
                {"id": "qa-email", "type": "input", "input": "email", "title": "Email"},
                {"id": "qa-phone", "type": "input", "input": "tel", "title": "Phone"},
                {"id": "qa-role", "type": "input", "input": "text", "title": "Preferred role"},
                {"id": "qa-availability", "type": "textarea", "title": "Availability"},
                {"id": "qa-notes", "type": "textarea", "title": "Notes"},
            ]
            prepared = prepare_generated_changes(
                {"operations": [{"op": "add_field", "field": field} for field in fields]},
                draft, form_type="page",
            )
            report.record("independent_generation_validation", prepared)
            route.fulfill(status=200, content_type="application/json", body=json.dumps({
                **prepared, "request_id": data["request_id"], "draft_revision": int(data["draft_revision"]),
            }))

        with scoped_browser_route(user.page.context, "**/forms/create-schema", reply):
            with expect_successful_response(user.page, method="POST", path="/forms/create-schema") as response:
                generate.locator("button[type='submit']").click()
            expect(generate.get_by_role("button", name="Generated", exact=True)).to_be_visible()
        return response.value

    with live_ai_quota(user, "/forms/create-schema"):
        generated_response = submit_live_ai(
            user, path="/forms/create-schema", submit=lambda: generate.locator("button[type='submit']").click(),
            results=report, browser_failures=browser_failures, fallback=fallback,
        )
    response_text = generated_response.text()
    report.record("response_status", generated_response.status)
    report.record("response_body", response_text)

    assert generated_response.ok, response_text
    response_body = json.loads(response_text)
    operations = response_body["operations"]
    assert isinstance(operations, list)
    assert len(operations) >= 3, operations
    expect(generate.get_by_role("button", name="Generated", exact=True)).to_be_visible()
    expect(user.locate(builder.SAVE_BUTTON)).to_have_attribute("data-saved", "false")
    schema = builder.schema
    default_schema = [
        field for field in schema if field["id"] in {"name", "description"}
    ]
    generated_schema = [
        field for field in schema if field["id"] not in {"name", "description"}
    ]
    report.record("schema", schema)

    allowed_page_types = {
        "bookmark",
        "checkbox",
        "input",
        "link",
        "location",
        "radio",
        "select",
        "table",
        "textarea",
    }
    assert len(generated_schema) >= 3, generated_schema
    assert all(
        isinstance(field.get("title"), str) and field["title"].strip()
        for field in generated_schema
    ), generated_schema
    assert all(
        field.get("type") in allowed_page_types for field in generated_schema
    ), generated_schema
    assert any(
        field.get("type") == "input" for field in generated_schema
    ), generated_schema
    titles = " ".join(field["title"].lower() for field in generated_schema)
    expected_topic_groups = (
        ("name",),
        ("email", "e-mail"),
        ("phone", "tel", "mobile"),
        ("role", "position", "interest"),
        ("availab", "schedule", "shift", "hour", "day"),
        ("note", "comment", "detail"),
    )
    matched_topics = sum(
        any(keyword in titles for keyword in keywords)
        for keywords in expected_topic_groups
    )
    assert matched_topics >= 3, generated_schema

    assert dict(Entities.fetch_one(form.key, request=Fetch.root()).db) == before
    expect(builder.default.locator(".form-element")).to_have_count(
        len(default_schema)
    )
    expect(builder.model.locator(".form-element")).to_have_count(
        len(generated_schema)
    )

    builder.save()
    form.reload()
    builder = Builder(user)
    expect(user.locate(builder.SAVE_BUTTON)).to_have_attribute("data-saved", "true")
    assert builder.schema == schema
    expect(builder.default.locator(".form-element")).to_have_count(
        len(default_schema)
    )
    expect(builder.model.locator(".form-element")).to_have_count(
        len(generated_schema)
    )


def test_add_fields_to_form(get_admin, get_user):
    user = get_admin()
    form = Forms.test_add_fields_to_form.get(user)
    schema = Schemas.add_fields.get()

    builder = form.builder
    for field in schema:
        builder.add_field(field)

    expect(user.page.locator(builder.UNSAVED)).to_be_visible()
    builder.save()

    user.page.reload()
    builder = Builder(user)
    for field in schema:
        element = field.locate(builder.model)
        expect(element).to_be_visible()


# @template forms/builder.html::header
def test_builder_delete_modal_cancel_escape_backdrop_and_focus_return(get_admin):
    user = get_admin()
    form = Form(
        user=user,
        definition=FormDefinition(
            name=f"Builder Delete Cancel {uuid4().hex[:8]}",
            form_type="page",
        ),
    ).create()

    try:
        _ = form.builder
        actions = user.page.get_by_role("button", name="Form actions", exact=True)
        expect(actions).to_be_visible()

        def open_delete_modal():
            actions.click()
            menu = user.page.get_by_role("menu", name="Form actions")
            expect(menu).to_be_visible()
            with expect_successful_response(
                user.page, method="GET", path=f"/l/delete/{form.key}"
            ):
                menu.get_by_role("menuitem", name="Delete Form", exact=True).click()
            modal = Modal(user.page)
            expect(modal.element).to_be_visible()
            expect(modal.element).to_contain_text(form.definition.name)
            expect(modal.element.locator("[lp-control='close']")).to_be_focused()
            return modal

        # Cancel, Escape, and backdrop click each close the modal, return focus, and preserve the form.
        for dismiss in (
            lambda modal: modal.close(),
            lambda modal: modal.dismiss_escape(),
            lambda modal: modal.dismiss_backdrop(),
        ):
            modal = open_delete_modal()
            dismiss(modal)
            expect(actions).to_be_focused()
            expect(user.locate(Builder.FORM_NAME)).to_have_text(form.definition.name)

        assert Entities.fetch_one(form.key, request=Fetch.direct()) is not None
    finally:
        saved = Entities.fetch_one(form.key, request=Fetch.direct())
        if saved is not None:
            Entities.delete(saved)
