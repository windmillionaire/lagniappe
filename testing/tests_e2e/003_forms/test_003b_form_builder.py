import re
from types import SimpleNamespace
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from lagniappe.core.definitions import Action, Fetch
from lagniappe.core.entities import Entities
from testing.definitions import Forms, Pages, Schemas, SitePages, Uploads
from testing.definitions.form_definitions import FormDefinition
from testing.definitions.schema_fields import SchemaFields
from testing.definitions.user_definitions import UserDefinition
from testing.elements import EditorAddImage, Select, SpinnerButtons
from testing.resources.form import Builder, Form
from testing.resources.task import Task as TaskResource
from testing.utility.network import expect_successful_response

pytestmark = pytest.mark.e2e


def _close_condition(builder):
    builder.condition.locator("button[data-role='close']").click()
    expect(builder.condition).not_to_be_visible()


def _condition_select(builder, name, index=0):
    Select(builder.condition.locator("[data-combobox-id]").nth(index)).select_by_name(
        name
    )


def _condition_error(builder):
    return builder.condition.locator("[data-role='error']")


def _option_labels(field):
    return [option["label"] for option in field.get("options", [])]


def _save_select_option(builder, label):
    success = builder.condition.locator(
        "[data-role='title'] [data-kind='success']"
    )
    expect(success).not_to_be_attached()
    builder.condition.locator("button[data-role='save']").click()
    expect(success).to_be_visible()
    expect(
        builder.settings.locator("[data-setting='options']")
    ).to_contain_text(label, timeout=15_000)


def _custom_schema(builder):
    return [
        field
        for field in builder.schema
        if field.get("id") not in {"name", "description"}
    ]


def _html_editor_text_entry(builder):
    editor = builder.condition.locator("[data-role='editor']")
    expect(editor).to_be_visible()
    expect(editor).to_have_attribute("loaded", "")
    text_entry = editor.locator(".ProseMirror")
    expect(text_entry).to_have_attribute("contenteditable", "true")
    return text_entry


def _set_forms_permission(user, action):
    entity = Entities.USER.load(user.email)
    entity.permissions = {**entity.permissions, "forms": action.name}
    entity.save()
    user.entity = entity


# @template forms/builder.html::header
def test_preview_panel(get_admin, get_user):
    user = get_admin()
    form = Forms.test_preview_panel.get(user)
    form.schema = Schemas.add_fields.get()

    builder = form.builder
    undo = user.locate("[data-role='undo-draft']")
    redo = user.locate("[data-role='redo-draft']")
    expect(undo).to_be_visible()
    expect(redo).to_be_visible()
    expect(undo).to_be_disabled()
    expect(redo).to_be_disabled()

    reason = builder.model.locator(".form-element").filter(
        has_text="Reason For Living"
    )
    reason.click()
    builder.settings.locator("input[name='title']").fill("Daily purpose")
    expect(undo).to_be_enabled()
    expect(redo).to_be_disabled()

    preview_panel = builder.toggle_preview()
    preview_toggle = user.locate(builder.PREVIEW_TOGGLE)
    expect(preview_toggle).to_have_attribute("data-active", "true")
    expect(preview_toggle).to_have_attribute("aria-checked", "true")
    expect(undo).to_be_hidden()
    expect(redo).to_be_hidden()

    for field_title in ["Name", "Daily purpose", "Subscribe to Newsletter"]:
        expect(preview_panel).to_contain_text(field_title)

    preview_toggle.click()
    expect(preview_panel).to_be_hidden()
    expect(preview_toggle).to_have_attribute("data-active", "false")
    expect(preview_toggle).to_have_attribute("aria-checked", "false")
    expect(undo).to_be_visible()
    expect(redo).to_be_visible()
    expect(undo).to_be_enabled()
    expect(redo).to_be_disabled()

    undo.click()
    expect(reason).to_be_visible()
    expect(undo).to_be_disabled()
    expect(redo).to_be_enabled()
    builder.toggle_preview()
    expect(preview_panel).to_contain_text("Reason For Living")
    expect(undo).to_be_hidden()
    expect(redo).to_be_hidden()

    # Undo returned to the saved baseline, so there is nothing to save yet.
    expect(user.locate(builder.SAVE_BUTTON)).to_be_disabled()
    preview_toggle.click()
    expect(preview_panel).to_be_hidden()
    expect(preview_toggle).to_have_attribute("aria-checked", "false")
    expect(undo).to_be_visible()
    expect(redo).to_be_visible()
    expect(undo).to_be_disabled()
    expect(redo).to_be_enabled()
    redo.click()
    expect(builder.model).to_contain_text("Daily purpose")
    expect(undo).to_be_enabled()
    expect(redo).to_be_disabled()

    builder.toggle_preview()
    builder.save()
    expect(preview_panel).to_be_visible()
    expect(preview_toggle).to_have_attribute("aria-checked", "true")
    expect(user.locate(builder.SAVE_BUTTON)).to_be_disabled()
    saved = Entities.fetch_one(form.key, request=Fetch.root())
    assert any(field.get("title") == "Daily purpose" for field in saved.schema)
    expect(undo).to_be_hidden()
    expect(redo).to_be_hidden()

    # Restoring an earlier draft closes Preview and leaves the saved schema intact.
    user.locate(builder.SAVE_BUTTON).press("Control+z")
    expect(preview_panel).to_be_hidden()
    expect(preview_toggle).to_have_attribute("aria-checked", "false")
    expect(undo).to_be_visible()
    expect(undo).to_be_disabled()
    expect(redo).to_be_enabled()
    expect(reason).to_be_visible()
    expect(user.locate(builder.SAVE_BUTTON)).to_be_enabled()


# @template forms/builder.html::main
def test_delete_components(get_admin, get_user):
    user = get_admin()
    form = Forms.test_delete_components.get(user)
    builder = form.builder

    deleted = builder.model.locator(".form-element").filter(
        has_text="Reason For Living"
    )
    expect(deleted).to_be_visible()
    deleted.click()

    builder.settings.get_by_role("button", name="Replace or Delete", exact=True).click()
    builder.condition.get_by_role(
        "button", name="Delete", exact=True
    ).click()
    expect(deleted).not_to_be_attached()
    user.locate("[data-role='undo-draft']").click()
    expect(deleted).to_be_visible()

    draft_field = SchemaFields.TEXT_INPUT.get(title="Temporary draft field")
    builder.add_field(draft_field)
    builder.settings.get_by_role("button", name="Replace or Delete", exact=True).click()
    builder.condition.get_by_role(
        "button", name="Delete", exact=True
    ).click()
    expect(builder.model.locator(f"[id='{draft_field.id}']")).not_to_be_attached()
    expect(builder.condition).to_be_hidden()
    assert builder.schema_field(draft_field.id) is None
    user.locate("[data-role='undo-draft']").click()
    expect(builder.model.locator(f"[id='{draft_field.id}']")).to_be_visible()
    user.locate("[data-role='redo-draft']").click()
    expect(builder.model.locator(f"[id='{draft_field.id}']")).not_to_be_attached()

    expect(
        builder.model.locator(".form-element").filter(has_text="Reason For Living")
    ).to_be_visible()
    assert builder.schema_field(title="Reason For Living") is not None

    # The staged saved-field removal was undone; the temporary field was removed.
    # Returning to the saved draft requires no publication.
    expect(user.locate(builder.SAVE_BUTTON)).to_have_attribute("data-saved", "true")
    user.page.reload()
    builder = Builder(user)
    expect(
        builder.model.locator(".form-element").filter(has_text="Reason For Living")
    ).to_be_visible()


def test_change_select_options(get_admin, get_user):
    user = get_admin()
    form = Forms.test_change_select_options.get(user)
    builder = form.builder
    field = SchemaFields.SELECT.get(title="Snack Choice")
    builder.add_field(field)

    label = field.element.locator("[data-role='label']").first
    expect(label.locator(":scope > span:not([data-icon])")).to_have_text(field.title)
    expect(label.locator(":scope > [data-icon='select'] .icon-glyph")).to_be_visible()

    builder.open_condition("options")
    for option in ["Apple", "Banana"]:
        option_name = builder.condition.locator("input[name='option-name']")
        option_name.fill(option)
        _save_select_option(builder, option)
        expect(builder.condition.locator("input[name='option-name']")).to_be_focused()
    _close_condition(builder)

    assert _option_labels(builder.schema_field(field.id)) == ["Apple", "Banana"]
    original_value = builder.schema_field(field.id)["options"][0]["value"]

    builder.settings.locator(
        "[data-setting='options'] li:has-text('Apple') [data-role='open']"
    ).click()
    option_name = builder.condition.locator("input[name='option-name']")
    expect(option_name).to_have_value("Apple")
    option_name.fill("Apricot")
    _save_select_option(builder, "Apricot")
    _close_condition(builder)

    assert builder.schema_field(field.id)["options"][0]["value"] == original_value

    builder.open_condition("options")
    builder.condition.locator("input[name='option-name']").fill("Cherry")
    _save_select_option(builder, "Cherry")
    _close_condition(builder)

    assert _option_labels(builder.schema_field(field.id)) == [
        "Apricot",
        "Banana",
        "Cherry",
    ]
    expect(builder.settings.locator("[data-setting='options']")).to_contain_text(
        "Apricot"
    )
    expect(builder.settings.locator("[data-setting='options']")).to_contain_text(
        "Cherry"
    )

    builder.save()
    user.page.reload()
    builder = Builder(user)
    builder.select_field(field)
    assert builder.schema_field(field.id)["options"][0]["value"] == original_value
    assert _option_labels(builder.schema_field(field.id)) == [
        "Apricot",
        "Banana",
        "Cherry",
    ]


def test_field_visibility(get_admin, get_user):
    user = get_admin()
    form = Forms.test_field_visibility.get(user)
    builder = form.builder
    checkbox = SchemaFields.CHECKBOX.get(title="Show Private Notes")
    notes = SchemaFields.TEXTAREA.get(title="Private Notes")

    builder.add_field(checkbox)
    builder.add_field(notes)
    builder.open_condition("visibility")
    _condition_select(builder, checkbox.title)
    expect(builder.condition).to_contain_text("is checked")
    # Confirm "is unchecked" option is offered and evaluates inverted before restoring "is checked".
    state_select = Select(builder.condition.locator("[data-combobox-id]").last)
    state_select.select_by_name("is unchecked")
    builder.save_condition()
    _close_condition(builder)
    assert builder.schema_field(notes.id)["visibility"][0]["checked"] is False
    preview = builder.toggle_preview()
    target = preview.locator(f"[id^='{notes.id}-']")
    expect(target).to_have_attribute("data-visible", "true")
    preview.locator(f"[id^='{checkbox.id}-'] input[type='checkbox']").check()
    expect(target).to_have_attribute("data-visible", "false")
    user.page.locator(builder.PREVIEW_TOGGLE).click()
    expect(builder.preview).to_be_hidden()
    builder.select_field(notes)
    builder.settings.get_by_role(
        "button", name=f"{checkbox.title} is unchecked"
    ).click()
    expect(builder.condition).to_be_visible()
    Select(builder.condition.locator("[data-combobox-id]").last).select_by_name(
        "is checked"
    )
    builder.save_condition()
    _close_condition(builder)

    visibility = builder.schema_field(notes.id)["visibility"][0]
    assert visibility["id"] == checkbox.id
    assert visibility["name"] == checkbox.title
    assert visibility["type"] == "checkbox"
    assert visibility["checked"] is True

    preview = builder.toggle_preview()
    target = preview.locator(f"[id^='{notes.id}-']")
    expect(target).to_have_attribute("data-visible", "false")
    preview.locator(f"[id^='{checkbox.id}-'] input[type='checkbox']").check()
    expect(target).to_have_attribute("data-visible", "true")

    builder.save()
    user.page.reload()
    builder = Builder(user)
    builder.select_field(notes)
    expect(builder.settings.locator("[data-setting='visibility']")).to_contain_text(
        checkbox.title
    )


def test_field_visibility_select_multiple_values(get_admin, get_user):
    user = get_admin()
    form = Forms.test_field_visibility_select_multiple_values.get(user)
    builder = form.builder
    color = SchemaFields.SELECT.get(title="Color")
    notes = SchemaFields.TEXTAREA.get(title="Color Notes")

    builder.add_field(color)
    for option in ["Red", "Blue", "Green"]:
        builder.open_condition("options")
        builder.condition.locator("input[name='option-name']").fill(option)
        _save_select_option(builder, option)
        _close_condition(builder)

    assert _option_labels(builder.schema_field(color.id)) == ["Red", "Blue", "Green"]

    builder.add_field(notes)
    for option in ["Red", "Blue"]:
        builder.open_condition("visibility")
        _condition_select(builder, color.title)
        _condition_select(builder, option, index=1)
        builder.save_condition()
        _close_condition(builder)

    visibility = builder.schema_field(notes.id)["visibility"]
    assert [condition["label"] for condition in visibility] == ["Red", "Blue"]

    preview = builder.toggle_preview()
    target = preview.locator(f"[id^='{notes.id}-']")
    expect(target).to_have_attribute("data-visible", "false")

    preview_select = Select(preview.locator(f"[id^='{color.id}-']"))
    preview_select.select_by_name("Red")
    expect(target).to_have_attribute("data-visible", "true")
    preview_select.select_by_name("Green")
    expect(target).to_have_attribute("data-visible", "false")
    preview_select.select_by_name("Blue")
    expect(target).to_have_attribute("data-visible", "true")


def test_table_column_condition_editor(get_admin, get_user):
    user = get_admin()
    form = Forms.test_table_column_condition_editor.get(user)
    builder = form.builder
    table = SchemaFields.TABLE.get(title="Line Items")
    builder.add_field(table)

    builder.open_condition("columns")
    _condition_select(builder, "Text")
    column_name = builder.condition.locator("input[name='column-name']")
    column_name.fill("Quantity")
    builder.save_condition()
    expect(builder.condition.locator("[data-combobox-id] input")).to_be_focused()
    _close_condition(builder)

    builder.settings.locator(
        "[data-setting='columns'] [data-role='open']:has-text('Quantity')"
    ).click()
    column_name = builder.condition.locator("input[name='column-name']")
    column_name.fill("")
    builder.condition.locator("button[data-role='save']").click()
    expect(_condition_error(builder)).to_contain_text("Please enter a column name")
    column_name.fill("Amount")
    column_type = Select(builder.condition.locator("[data-combobox-id]"))
    column_type.select_by_key("number")
    expect(column_type.input).to_have_attribute("placeholder", "Number")
    builder.save_condition()
    _close_condition(builder)

    column_setting = builder.settings.locator(
        "[data-setting='columns'] [data-role='open']"
    ).filter(has_text="Amount")
    expect(column_setting).to_be_visible()
    expect(column_setting.locator("[data-icon='number']")).to_be_visible()

    builder.save()
    user.page.reload()
    builder = Builder(user)
    builder.select_field(table)
    saved_column = builder.settings.locator(
        "[data-setting='columns'] [data-role='open']"
    ).filter(has_text="Amount")
    expect(saved_column).to_be_visible()
    expect(saved_column.locator("[data-icon='number']")).to_be_visible()


def test_status_message_condition_editor(get_admin, get_user):
    user = get_admin()
    form = Forms.test_status_message_condition_editor.get(user)
    builder = form.builder
    approved = SchemaFields.CHECKBOX.get(title="Approved")
    status = SchemaFields.STATUS.get(title="Approval Feedback")

    builder.add_field(approved)
    builder.add_field(status)

    preview = builder.toggle_preview()
    empty_status_message = preview.locator("[data-kind='status']")
    expect(empty_status_message).to_have_attribute("data-visible", "false")
    expect(empty_status_message.locator("input[type='hidden']")).to_have_count(1)
    user.page.locator(builder.PREVIEW_TOGGLE).click()
    expect(preview).to_have_attribute("data-visible", "false")
    builder.select_field(status)

    builder.open_condition("status")
    _condition_select(builder, approved.title)
    message = builder.condition.locator("input[name='status-message']")
    message.fill("Ready to submit")
    builder.save_condition()
    _close_condition(builder)

    builder.settings.locator(
        "[data-setting='status'] [data-role='open']:has-text('Approved')"
    ).click()
    message = builder.condition.locator("input[name='status-message']")
    message.fill("")
    builder.condition.locator("button[data-role='save']").click()
    expect(_condition_error(builder)).to_contain_text(
        "Please enter a status message"
    )
    message.fill("Approved and ready")
    builder.save_condition()
    _close_condition(builder)

    status_schema = builder.schema_field(status.id)["status"][0]
    assert status_schema["id"] == approved.id
    assert status_schema["name"] == approved.title
    assert status_schema["type"] == "checkbox"
    assert status_schema["checked"] is True
    assert status_schema["text"] == "Approved and ready"

    preview = builder.toggle_preview()
    status_message = preview.locator("[data-kind='status']")
    expect(status_message).to_have_attribute("data-visible", "false")
    preview.locator(f"[id^='{approved.id}-'] input[type='checkbox']").check()
    expect(status_message).to_have_attribute("data-visible", "true")
    expect(status_message).to_contain_text("Approved and ready")

    builder.save()
    user.page.reload()
    builder = Builder(user)
    builder.select_field(status)
    expect(builder.settings.locator("[data-setting='status']")).to_contain_text(
        "Approved"
    )


def test_signature_field_builder_unique_component(get_admin, get_user):
    user = get_admin()
    form = Forms.test_signature_field_builder_unique_component.get(user)
    builder = form.builder
    signature = SchemaFields.SIGNATURE.get(title="Customer Signature")
    builder.add_field(signature)

    assert builder.schema_field(signature.id)["type"] == "signature"

    signature_component = builder.components.locator(signature.component)
    signature_component.hover()
    add_button = signature_component.locator(builder.ADD_BUTTON)
    expect(add_button).to_be_visible()
    add_button.click()
    expect(builder.model.locator("[id^='signature']")).to_have_count(1)
    expect(user.locate("#notification")).to_contain_text(
        "Only one signature element is allowed per form"
    )

    preview = builder.toggle_preview()
    expect(preview.locator(f"[id^='{signature.id}-']")).to_contain_text(
        "Customer Signature"
    )

    builder.save()
    user.page.reload()
    builder = Builder(user)
    expect(builder.model.locator(f"[id='{signature.id}']")).to_be_visible()


def test_html_field(get_admin, get_user):
    user = get_admin()
    form = Forms.test_html_field.get(user)
    builder = form.builder
    persisted_before = Entities.fetch_one(form.key, request=Fetch.root())
    before_schema = persisted_before.schema
    before_assets = dict(persisted_before.assets)
    html = SchemaFields.HTML.get(title="Instructions")
    builder.add_field(html)

    text_entry = _html_editor_text_entry(builder)
    text = "Use this form carefully."
    text_entry.press_sequentially(text)

    editor = SimpleNamespace(
        toolbar=builder.condition.locator("[data-role='toolbar']")
    )
    image_form = EditorAddImage(editor).form
    Uploads.editor_test_image.set(image_form)
    SpinnerButtons.UPLOAD.click(image_form)
    expect(text_entry.locator("img")).to_be_visible()

    text_entry.click()
    text_entry.blur()
    _close_condition(builder)

    assert builder.schema_field(html.id)["type"] == "html"
    preview = builder.toggle_preview()
    expect(preview.locator(".html-content")).to_contain_text(text)
    expect(preview.locator(".html-content img")).to_be_visible()

    still_saved = Entities.fetch_one(form.key, request=Fetch.root())
    assert still_saved.schema == before_schema
    assert dict(still_saved.assets) == before_assets

    builder.save()

    saved_form = Entities.fetch_one(form.key, request=Fetch.root())
    assets = saved_form.assets
    image_assets = [
        key for key in assets if key.startswith(f"image_{html.id}_")
    ]
    assert assets[html.id]["type"] == "html"
    assert len(image_assets) == 1
    assert assets[image_assets[0]]["type"] == "image"
    assert image_assets[0] in saved_form.get_html_field(html.id)

    saved_form.set_html_field(
        html.id,
        saved_form.get_html_field(html.id)
        + '<script>document.body.dataset.hostileHtml = "script"</script>'
        + '<img src="https://external.test/tracker.png" '
        + 'onerror="document.body.dataset.hostileHtml = \'handler\'">',
    )
    saved_form.save()

    user.page.reload()
    builder = Builder(user)
    builder.select_field(html)
    builder.open_condition("html", role="edit")
    text_entry = _html_editor_text_entry(builder)
    expect(text_entry).to_contain_text(text)

    page = Pages.test_create_page_task.get(user)
    task_entity = Entities.TASK.create(
        {
            "name": "HTML Instructions Render Task",
            "description": "",
            "page": page.entity,
            "form": saved_form,
        }
    )
    task_entity.save()

    user.go(page)
    _ = page.task_list
    task = TaskResource(user=user)
    task.entity = task_entity
    with user.page.expect_response(
        f"**/assets/{task_entity.urlsafe_key}/html/{html.id}"
    ):
        task_form = task.task_form

    html_content = task_form.locator(".html-content")
    expect(html_content).to_contain_text(text)
    expect(html_content.locator("img")).to_be_visible()
    expect(html_content.locator("img")).to_have_count(1)
    expect(html_content.locator("script")).to_have_count(0)
    expect(user.page.locator("body")).not_to_have_attribute(
        "data-hostile-html",
        re.compile(r".+"),
    )


# @style message
# @style editor.container
def test_html_editor_recovers_from_failed_save(
    get_admin, get_user, browser_failures
):
    owner = get_admin()
    html = SchemaFields.HTML.get(title="Resilient instructions")
    form = Form(
        user=owner,
        definition=FormDefinition(
            name="Builder HTML Persistence Recovery",
            form_type="task",
            schema=(html,),
        ),
    ).create()
    user = get_user(
        UserDefinition(
            name="Builder HTML Recovery Editor",
            email=f"builder-html-recovery-{uuid4().hex}@example.test",
        ),
        creator=owner,
    )
    user.go(SitePages.HOME).wait_for_interaction_readiness()
    _set_forms_permission(user, Action.EDIT)
    form.user = user
    builder = form.builder
    builder.select_field(html)
    builder.open_condition("html", role="edit")
    text_entry = _html_editor_text_entry(builder)
    expect(builder.condition.locator("[data-role='editor-status']")).to_be_hidden()
    expect(builder.condition.locator("[data-role='editor']")).not_to_have_attribute(
        "inert", ""
    )

    save_path = f"/forms/{form.key}/update"
    text = "Retry this durable text."
    text_entry.press_sequentially(text)
    text_entry.blur()
    _close_condition(builder)
    expect(user.locate(builder.SAVE_BUTTON)).to_have_attribute("data-saved", "false")
    before_save = Entities.fetch_one(form.key, request=Fetch.root())
    assert not before_save.get_html_field(html.id)
    _set_forms_permission(user, Action.VIEW)
    with browser_failures.expect_http_error(user, status=403, path=save_path):
        with user.page.context.expect_event(
            "response",
            predicate=lambda response: response.url.endswith(save_path)
            and response.request.method == "PUT"
            and response.status == 403,
        ):
            user.locate(builder.SAVE_BUTTON).click()

        expect(user.locate("#notification")).to_be_visible()
        expect(user.locate(builder.SAVE_BUTTON)).to_be_enabled()
        expect(user.locate(builder.SAVE_BUTTON)).to_have_attribute("data-saved", "false")

    _set_forms_permission(user, Action.EDIT)
    builder.save()
    expect(user.locate("#notification")).to_be_hidden()

    saved_form = Entities.fetch_one(form.key, request=Fetch.root())
    assert text in saved_form.get_html_field(html.id)

    user.page.reload()
    builder = Builder(user)
    builder.select_field(html)
    builder.open_condition("html", role="edit")
    text_entry = _html_editor_text_entry(builder)
    expect(text_entry).to_contain_text(text)
    text_entry.click()
    text_entry.press("Control+A")
    text_entry.press("Backspace")
    text_entry.blur()
    _close_condition(builder)
    assert text in Entities.fetch_one(form.key, request=Fetch.root()).get_html_field(html.id)
    builder.save()

    cleared_form = Entities.fetch_one(form.key, request=Fetch.root())
    assert not cleared_form.get_html_field(html.id)


def test_drag_component(get_admin, get_user):
    user = get_admin()
    form = Forms.test_drag_component.get(user)
    builder = form.builder

    textarea_component = builder.components.locator("[data-type='textarea']")
    checkbox_component = builder.components.locator("[data-type='checkbox']")
    textarea_component.drag_to(builder.model)
    checkbox_component.drag_to(builder.model)

    expect(builder.model.locator(".form-element")).to_have_count(2)
    assert [field["type"] for field in _custom_schema(builder)] == [
        "textarea",
        "checkbox",
    ]

    checkbox = builder.model.locator(".form-element").nth(1)
    checkbox.drag_to(builder.model.locator(".form-element").first)
    assert [field["type"] for field in _custom_schema(builder)] == [
        "checkbox",
        "textarea",
    ]


# @template forms/builder.html::header
# @template forms/builder.html::main
def test_builder_option_and_column_reorder_and_condition_repair_banner(get_admin):
    user = get_admin()
    suffix = uuid4().hex[:8]
    priority = SchemaFields.RADIO.get(
        _id="priority",
        title="Priority",
        options=[
            {"value": "low", "label": "Low"},
            {"value": "medium", "label": "Medium"},
            {"value": "high", "label": "High"},
        ],
    )
    tags = SchemaFields.SELECT.get(
        _id="tags",
        title="Tags",
        options=[
            {"value": "alpha", "label": "Alpha"},
            {"value": "beta", "label": "Beta"},
            {"value": "gamma", "label": "Gamma"},
        ],
    )
    items = SchemaFields.TABLE.get(
        _id="items",
        title="Items",
        columns=[
            SchemaFields.TEXT_INPUT.get(_id="col-name", title="Item Name"),
            SchemaFields.NUMBER_INPUT.get(_id="col-qty", title="Qty"),
            SchemaFields.CHECKBOX.get(_id="col-done", title="Done"),
        ],
    )
    escalation = SchemaFields.TEXTAREA.get(
        _id="escalation",
        title="Escalation Notes",
        visibility=[
            {
                "id": "priority",
                "name": "Priority",
                "type": "radio",
                "value": "high",
                "label": "High",
            }
        ],
    )
    status_field = SchemaFields.STATUS.get(
        _id="status-msg",
        title="Alert Status",
        status=[
            {
                "id": "tags",
                "name": "Tags",
                "type": "select",
                "value": "alpha",
                "label": "Alpha",
                "text": "Alpha selected",
            }
        ],
    )
    form = Form(
        user=user,
        definition=FormDefinition(
            name=f"Reorder Repair Form {suffix}",
            form_type="task",
            schema=(priority, tags, items, escalation, status_field),
        ),
    ).create()

    try:
        builder = form.builder

        # Reorder radio options and verify boundary move controls.
        builder.select_field(priority)
        option_rows = builder.settings.locator("[data-setting='options'] li")
        option_labels = builder.settings.locator(
            "[data-setting='options'] li button[data-role='open']"
        )
        expect(option_labels).to_have_text(["Low", "Medium", "High"])
        expect(option_rows.nth(0).locator("button[data-role='moveUp']")).to_be_disabled()
        expect(
            option_rows.nth(2).locator("button[data-role='moveDown']")
        ).to_be_disabled()

        option_rows.nth(0).locator("button[data-role='moveDown']").click()
        expect(option_labels).to_have_text(["Medium", "Low", "High"])
        option_rows.nth(2).locator("button[data-role='moveUp']").click()
        expect(option_labels).to_have_text(["Medium", "High", "Low"])
        assert _option_labels(builder.schema_field("priority")) == [
            "Medium",
            "High",
            "Low",
        ]

        # Reorder select options.
        builder.select_field(tags)
        expect(option_labels).to_have_text(["Alpha", "Beta", "Gamma"])
        option_rows.nth(2).locator("button[data-role='moveUp']").click()
        expect(option_labels).to_have_text(["Alpha", "Gamma", "Beta"])
        assert _option_labels(builder.schema_field("tags")) == [
            "Alpha",
            "Gamma",
            "Beta",
        ]

        # Reorder table columns.
        builder.select_field(items)
        column_rows = builder.settings.locator("[data-setting='columns'] li")
        column_labels = builder.settings.locator(
            "[data-setting='columns'] li [data-role='open'] > span:not([data-icon])"
        )
        expect(column_labels).to_have_text(["Item Name", "Qty", "Done"])
        column_rows.nth(0).locator("button[data-role='moveDown']").click()
        expect(column_labels).to_have_text(["Qty", "Item Name", "Done"])
        column_rows.nth(2).locator("button[data-role='moveUp']").click()
        expect(column_labels).to_have_text(["Qty", "Done", "Item Name"])
        assert [col["title"] for col in builder.schema_field("items")["columns"]] == [
            "Qty",
            "Done",
            "Item Name",
        ]

        # Save + reload confirms reordered options and columns persist.
        builder.save()
        form.reload()
        builder = Builder(user)
        assert _option_labels(builder.schema_field("priority")) == [
            "Medium",
            "High",
            "Low",
        ]
        assert _option_labels(builder.schema_field("tags")) == [
            "Alpha",
            "Gamma",
            "Beta",
        ]
        assert [col["title"] for col in builder.schema_field("items")["columns"]] == [
            "Qty",
            "Done",
            "Item Name",
        ]

        # Removing a referenced option repairs the broken visibility condition and shows the repair banner.
        notification = user.locate("#notification")
        repair_message = (
            "Conditions that depended on removed or incompatible choices were removed from this draft."
        )
        builder.select_field(priority)
        builder.settings.locator("[data-setting='options'] li").filter(
            has_text="High"
        ).locator("button[data-role='remove']").click()
        expect(notification).to_be_visible()
        expect(notification).to_contain_text(repair_message)
        assert builder.schema_field("escalation").get("visibility") == []

        # Deleting a referenced field repairs the broken status condition too.
        builder.select_field(tags)
        builder.settings.get_by_role(
            "button", name="Replace or Delete", exact=True
        ).click()
        builder.condition.get_by_role("button", name="Delete", exact=True).click()
        expect(notification).to_be_visible()
        expect(notification).to_contain_text(repair_message)
        assert builder.schema_field("status-msg").get("status") == []

        # Saving persists the repaired schema and clears the condition-repair banner.
        with expect_successful_response(
            user.page, method="PUT", path=f"/forms/{form.key}/update", timeout=60_000
        ):
            user.locate(builder.SAVE_BUTTON).click()
        expect(user.locate("[data-role='form-change-status']")).to_be_hidden(
            timeout=30_000
        )
        expect(user.locate(builder.SAVED)).to_be_visible(timeout=30_000)
        expect(notification).not_to_contain_text(repair_message)

        form.reload()
        reloaded = Builder(user)
        expect(user.locate("#notification")).to_be_hidden()
        assert reloaded.schema_field("escalation").get("visibility") == []
        assert reloaded.schema_field("status-msg").get("status") == []
        assert reloaded.schema_field("tags") is None
    finally:
        saved = Entities.fetch_one(form.key, request=Fetch.direct())
        if saved is not None:
            Entities.delete(saved)


# @template forms/builder.html::mobile_preview
# @template forms/builder.html::main
def test_builder_mobile_readonly_preview(get_admin):
    user = get_admin()
    suffix = uuid4().hex[:8]
    form = Form(
        user=user,
        definition=FormDefinition(
            name=f"Mobile Preview Form {suffix}",
            form_type="page",
            schema=(
                SchemaFields.TEXT_INPUT.get(_id="full-name", title="Full Name"),
                SchemaFields.RADIO.get(
                    _id="urgency",
                    title="Urgency",
                    options=[
                        {"value": "normal", "label": "Normal"},
                        {"value": "urgent", "label": "Urgent"},
                    ],
                ),
                SchemaFields.CHECKBOX.get(_id="approved", title="Approved"),
            ),
        ),
    ).create()

    viewport = user.page.viewport_size
    try:
        user.page.set_viewport_size({"width": 390, "height": 844})
        user.navigate(form.url)
        expect(user.locate("[lp-view][data-kind='builder']")).to_have_attribute(
            "initialized", ""
        )

        mobile_preview = user.locate("#mobile-builder-preview")
        expect(mobile_preview).to_be_visible()
        expect(mobile_preview).to_contain_text(form.definition.name)

        notice = mobile_preview.locator("[data-role='desktop-only-notice']")
        expect(notice).to_be_visible()
        expect(notice).to_contain_text("Editing is desktop-only")

        preview_panel = mobile_preview.locator("#mobile-preview-panel")
        expect(preview_panel).to_be_visible()
        expect(preview_panel).to_have_attribute("inert", "")
        expect(preview_panel).to_have_attribute("rendered", "")
        for title in ("Full Name", "Urgency", "Approved"):
            expect(preview_panel).to_contain_text(title)

        # Desktop builder editing panels and save/preview controls are hidden on mobile.
        expect(user.locate("#components-column")).to_be_hidden()
        expect(user.locate("#settings-column")).to_be_hidden()
        expect(user.locate(Builder.SAVE_BUTTON)).to_be_hidden()
        expect(user.locate(Builder.PREVIEW_TOGGLE)).to_be_hidden()
    finally:
        if viewport is not None:
            user.page.set_viewport_size(viewport)
        saved = Entities.fetch_one(form.key, request=Fetch.direct())
        if saved is not None:
            Entities.delete(saved)
