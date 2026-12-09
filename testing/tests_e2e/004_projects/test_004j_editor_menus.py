"""Document toolbar menus retain selection and expose contextual table actions."""

from uuid import uuid4

from playwright.sync_api import expect
import pytest

from lagniappe.core.definitions import Fetch
from lagniappe.core.entities import Entities
from testing.definitions.project_definitions import ProjectDefinition
from testing.elements import EditorAddLink, EditorFormOptions
from testing.elements.combobox import Dropdown
from testing.resources import Project
from testing.utility.network import expect_successful_response


def open_editor(get_admin, mobile):
    user = get_admin(has_touch=mobile)
    project = Project(
        user=user,
        definition=ProjectDefinition(name=f"Editor menus {uuid4().hex[:8]}"),
    ).create()
    user.go(project, query_params={"tab": "document"})
    user.mobile = mobile
    return user, project, project.editor


# @style editor.toolbar.menu
# @style editor.toolbar.menuIcon
# @style editor.toolbar.caret
# @style editor.toolbar.section
# @style editor.toolbar.portalIconContext
@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "mobile"])
def test_compact_editor_menus(get_admin, mobile):
    user, project, editor = open_editor(get_admin, mobile)
    if not mobile:
        user.page.set_viewport_size({"width": 1600, "height": 900})
    expect(
        editor.toolbar.locator('[data-role="toolbar-menus"] > button')
    ).to_have_count(7)
    assert editor.toolbar.locator('[data-role="toolbar-menus"] > button').evaluate_all(
        "buttons => buttons.map(button => button.title)"
    ) == ["Style", "Headings", "Lists", "Table", "Align", "Insert", "History"]
    # A resize can move the toolbar between browser calls. Measure the row together.
    row_controls = editor.toolbar.locator(
        'button:is([title="Bold"], [title="Style"], [title="Headings"])'
    )
    row = row_controls.evaluate_all(
        """buttons => Object.fromEntries(buttons.map(button => {
            const {top, bottom} = button.getBoundingClientRect();
            return [button.title, [top, bottom]];
        }))"""
    )
    assert set(row) == {"Bold", "Style", "Headings"}
    bold_top, bold_bottom = row["Bold"]
    row_center = (bold_top + bold_bottom) / 2
    assert all(top < row_center < bottom for top, bottom in row.values()), row
    for title, option in [
        ("History", "Pin Version"),
        ("Style", "Underline"),
        ("Headings", "Heading 1"),
        ("Lists", "Bullet List"),
        ("Table", "Insert Table"),
        ("Insert", "Link"),
        ("Align", "Align Left"),
    ]:
        trigger = editor.toolbar.get_by_label(title, exact=True)
        expect(trigger).to_be_visible()
        expect(trigger).to_have_attribute("title", title)
        expect(trigger.locator('[data-icon="menu"]')).to_be_visible()
        expect(trigger).to_have_accessible_name(title)
        expect(trigger.locator(":scope > :not([aria-hidden='true'])")).to_have_count(0)
        box = trigger.bounding_box()
        assert box and box["width"] <= 64
        assert (
            0 <= box["x"] < box["x"] + box["width"] <= user.page.viewport_size["width"]
        )
        dropdown = Dropdown(trigger)
        trigger.tap() if mobile else trigger.click()
        dropdown.expect_open(dropdown.panel)
        expect(
            dropdown.panel.get_by_role("option", name=option, exact=True)
        ).to_be_visible()
        icon = (
            dropdown.panel.get_by_role("option", name=option, exact=True)
            .locator(".icon-glyph")
            .first
        )
        expect(icon).to_have_css("font-size", "20px")
        if title == "History" and not mobile:
            panel_box = dropdown.panel.bounding_box()
            assert panel_box and abs(panel_box["x"] - box["x"]) <= 1
        trigger.tap() if mobile else trigger.click()
        expect(dropdown.panel).to_be_hidden()

    expect(editor.toolbar.locator('[data-icon="lists"]')).to_be_visible()
    for icon in ["lists", "table"]:
        expect(editor.toolbar.locator(f'[data-icon="{icon}"]')).to_have_attribute(
            "data-fill", "0"
        )
    expect(editor.toolbar.locator('button[title="Bullet List"]')).to_have_count(0)
    expect(editor.toolbar.locator('button[title="Ordered List"]')).to_have_count(0)
    expect(editor.toolbar.locator('button[title="Task List"]')).to_have_count(0)


@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "mobile"])
def test_list_menu_formats_selection(get_admin, mobile):
    user, project, editor = open_editor(get_admin, mobile)
    dropdown = Dropdown(editor.toolbar.get_by_label("Lists", exact=True))

    for title, selector in [
        ("Bullet List", "ul:not([data-type])"),
        ("Ordered List", "ol"),
        ("Task List", 'ul[data-type="taskList"]'),
    ]:
        editor.clear_text()
        editor.type_text("First item").press("Enter")
        editor.type_text("Second item")
        editor.select_text()
        dropdown.select_by_name(title)
        items = editor.get_element(f"{selector} > li")
        expect(items).to_have_count(2)
        expect(items.nth(0).locator("p")).to_have_text("First item")
        expect(items.nth(1).locator("p")).to_have_text("Second item")
        items.nth(1).locator("p").click()
        editor.wait_for_render()

        panel = dropdown.open()
        option = panel.get_by_role("option", name=title, exact=True)
        expect(option).to_have_attribute("data-active", "true")
        option.click()
        expect(items).to_have_count(1)
        expect(items.locator("p")).to_have_text("First item")
        items.locator("p").click()
        dropdown.select_by_name(title)
        expect(editor.get_element(selector)).to_have_count(0)
        expect(editor.get_element("p").filter(has_text="item")).to_have_text(
            ["First item", "Second item"]
        )


@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "mobile"])
def test_table_menu_creates_edits_and_saves(get_admin, mobile):
    user, project, editor = open_editor(get_admin, mobile)
    dropdown = Dropdown(editor.toolbar.get_by_label("Table", exact=True))
    panel = dropdown.open()
    expect(panel.get_by_role("option")).to_have_count(1)
    expect(panel.get_by_role("option", name="Insert Table", exact=True)).to_be_visible()
    dropdown.select_by_name("Insert Table")
    table = editor.get_element("table")
    expect(table.locator("tr")).to_have_count(3)
    expect(table.locator("th")).to_have_count(3)
    expect(table.locator("td")).to_have_count(6)
    # The header toggle affects the first row even with the caret in a body cell.
    table.locator("td").first.click()
    dropdown.select_by_name("Toggle Header Row")
    expect(table.locator("th")).to_have_count(0)
    dropdown.select_by_name("Toggle Header Row")
    expect(table.locator("tr").first.locator("th")).to_have_count(3)
    table.locator("tr").nth(1).locator("td").nth(1).click()
    editor.type_text("Keep this cell")
    cell = table.get_by_role("cell", name="Keep this cell", exact=True)

    panel = dropdown.open()
    expect(panel.get_by_role("option", name="Insert Table", exact=True)).to_have_count(
        0
    )
    for title, icon in [
        ("Add Row Above", "tableRowAbove"),
        ("Add Row Below", "tableRowBelow"),
        ("Add Column Left", "tableColumnLeft"),
        ("Add Column Right", "tableColumnRight"),
    ]:
        expect(
            panel.get_by_role("option", name=title).locator(f'[data-icon="{icon}"]')
        ).to_be_visible()
    dropdown.select_by_name("Add Row Above")
    expect(table.locator("tr")).to_have_count(4)
    expect(table.locator("tr").nth(2)).to_contain_text("Keep this cell")
    cell.click()
    dropdown.select_by_name("Add Row Below")
    expect(table.locator("tr")).to_have_count(5)
    expect(table.locator("tr").nth(2)).to_contain_text("Keep this cell")
    cell.click()
    dropdown.select_by_name("Add Column Left")
    expect(cell.locator("..").locator("td")).to_have_count(4)
    expect(cell.locator("..").locator("td").nth(2)).to_have_text("Keep this cell")
    cell.click()
    dropdown.select_by_name("Add Column Right")
    expect(cell.locator("..").locator("td")).to_have_count(5)
    expect(cell.locator("..").locator("td").nth(2)).to_have_text("Keep this cell")

    # Delete only the newly inserted row and column beside the retained content.
    table.locator("tr").nth(1).locator("td").nth(1).click()
    dropdown.select_by_name("Delete Row")
    expect(table.locator("tr")).to_have_count(4)
    cell.locator("..").locator("td").nth(1).click()
    dropdown.select_by_name("Delete Column")
    expect(cell.locator("..").locator("td")).to_have_count(4)
    expect(cell).to_be_visible()

    cell.click()
    editor.wait_for_render()
    with expect_successful_response(
        user.page,
        method="POST",
        path="/l/sync",
        request_payload_contains=(
            project.entity.sync_ids["document"]["id"],
            '"save":true',
            "Keep this cell",
        ),
    ):
        editor.text_entry.blur()

    user.go(project, query_params={"tab": "document"})
    user.mobile = mobile
    editor = project.editor
    table = editor.get_element("table")
    expect(table.locator("tr")).to_have_count(4)
    expect(table.locator("th, td")).to_have_count(16)
    expect(table.locator("tr").first.locator("th")).to_have_count(4)
    table.get_by_role("cell", name="Keep this cell", exact=True).click()
    Dropdown(editor.toolbar.get_by_label("Table", exact=True)).select_by_name(
        "Delete Table"
    )
    expect(editor.get_element("table")).to_have_count(0)
    editor.toolbar.locator('button[title="Undo"]').click()
    expect(editor.get_element("table")).to_contain_text("Keep this cell")


def test_table_menu_edits_pasted_table(get_admin):
    user, project, editor = open_editor(get_admin, False)
    user.page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    user.page.evaluate("""async () => {
        await navigator.clipboard.write([new ClipboardItem({
            'text/html': new Blob(['<table><tr><td>Label</td><td>Value</td></tr><tr><td>Pasted cell</td><td>42</td></tr></table>'], { type: 'text/html' }),
            'text/plain': new Blob(['Label\\tValue\\nPasted cell\\t42'], { type: 'text/plain' }),
        })]);
    }""")
    editor.text_entry.press("Control+V")
    table = editor.get_element("table")
    expect(table.locator("tr")).to_have_count(2)
    expect(table.locator("th")).to_have_count(0)
    cell = table.get_by_role("cell", name="Pasted cell", exact=True)
    cell.click()
    dropdown = Dropdown(editor.toolbar.get_by_label("Table", exact=True))
    dropdown.select_by_name("Toggle Header Row")
    expect(table.locator("tr").first.locator("th")).to_have_text(["Label", "Value"])
    expect(table.locator("tr").nth(1).locator("td")).to_have_text(["Pasted cell", "42"])
    dropdown.select_by_name("Add Row Below")
    expect(table.locator("tr")).to_have_count(3)
    cell.click()
    dropdown.select_by_name("Add Column Right")
    expect(table.locator("th, td")).to_have_count(9)
    expect(cell).to_be_visible()
    expect(table.get_by_role("cell", name="42", exact=True)).to_be_visible()


def test_editor_toolbar_dropdown_mutual_exclusion_inline_form_escape_and_link_popover_focus(
    get_admin,
):
    user, project, editor = open_editor(get_admin, False)

    try:
        # Toolbar dropdown mutual exclusion, Escape dismissal, and outside-click dismissal.
        lists_btn = editor.toolbar.get_by_label("Lists", exact=True)
        headings_btn = editor.toolbar.get_by_label("Headings", exact=True)
        lists_dropdown = Dropdown(lists_btn)
        headings_dropdown = Dropdown(headings_btn)

        lists_panel = lists_dropdown.open()
        expect(lists_panel).to_be_visible()
        expect(lists_btn).to_have_attribute("aria-expanded", "true")

        headings_btn.click()
        expect(headings_dropdown.panel).to_be_visible()
        expect(headings_btn).to_have_attribute("aria-expanded", "true")
        expect(lists_panel).to_be_hidden()
        expect(lists_btn).to_have_attribute("aria-expanded", "false")

        user.page.keyboard.press("Escape")
        expect(headings_dropdown.panel).to_be_hidden()
        expect(headings_btn).to_have_attribute("aria-expanded", "false")

        headings_dropdown.open()
        expect(headings_dropdown.panel).to_be_visible()
        user.locate(project.PROJECT_TITLE).click()
        expect(headings_dropdown.panel).to_be_hidden()
        expect(headings_btn).to_have_attribute("aria-expanded", "false")

        # Inline toolbar form (Add Link) closes cleanly on Escape and restores editor focus.
        editor.focus()
        editor.type_text("Project reference")
        editor.select_text()

        link_form = EditorFormOptions.LINK.form(editor)
        expect(link_form).to_be_visible()
        expect(editor.toolbar).to_have_attribute("data-open-form", "addLink")
        link_input = link_form.locator("input[name='link']")
        link_input.click()
        expect(link_input).to_be_focused()

        user.page.keyboard.press("Escape")
        expect(link_form).to_be_hidden()
        expect(editor.toolbar).to_have_attribute("data-open-form", "false")
        expect(editor.text_entry).to_be_focused()

        # Insert an internal link and verify LinkPopover Escape focus return + outside-click dismissal.
        link_href = f"/projects/{project.key}"
        add_link = EditorAddLink(editor)
        add_link.fill(link_href)
        add_link.submit()

        link = editor.get_element(f"a[href='{link_href}']")
        expect(link).to_be_visible()

        with expect_successful_response(user.page, method="GET", path="/l/preview"):
            link.click()
        popover = editor.link_popover
        expect(popover).to_be_visible()
        expect(popover).to_have_attribute("role", "dialog")

        edit_button = popover.locator("button[data-action='edit']")
        expect(edit_button).to_be_visible()
        edit_button.focus()
        expect(edit_button).to_be_focused()

        user.page.keyboard.press("Escape")
        expect(user.page.locator(editor.LINK_POPOVER)).to_have_count(0)
        expect(editor.text_entry).to_be_focused()

        user.page.mouse.move(1, 1)
        link.click(position={"x": 6, "y": 6})
        expect(editor.link_popover).to_be_visible()

        user.locate(project.PROJECT_TITLE).click()
        expect(user.page.locator(editor.LINK_POPOVER)).to_have_count(0)
    finally:
        saved = Entities.fetch_one(project.key, request=Fetch.direct())
        if saved is not None:
            Entities.delete(saved)


def test_insert_callout_and_toggle_persist_across_reload(get_admin):
    user, project, editor = open_editor(get_admin, False)
    insert_dropdown = Dropdown(editor.toolbar.get_by_label("Insert", exact=True))

    try:
        editor.focus()
        editor.type_text("Careful note")
        insert_dropdown.select_by_name("Callout")

        callout = editor.get_element('aside[data-type="callout"]')
        expect(callout).to_be_visible()
        expect(callout).to_have_attribute("data-callout", "note")
        expect(callout).to_contain_text("Careful note")

        # Click the inline badge twice to switch Note -> Tip -> Warning.
        kind_button = callout.locator(".editor-callout-kind")
        kind_button.click()
        expect(callout).to_have_attribute("data-callout", "tip")
        kind_button.click()
        expect(callout).to_have_attribute("data-callout", "warning")

        # Mod+Enter exits the callout cleanly; insert a Toggle via Slash menu.
        editor.text_entry.press("Control+Enter")
        editor.type_text("/toggle")
        slash_menu = user.page.locator('[data-role="slash-commands"]')
        expect(slash_menu).to_be_visible()
        slash_menu.get_by_role("option", name="Toggle", exact=True).click()

        details = editor.get_element('[data-type="details"]')
        expect(details).to_be_visible()
        expect(details).to_have_attribute("data-open", "true")

        editor.type_text("FAQ Summary")
        editor.text_entry.press("Enter")
        editor.type_text("Hidden answer")

        details_toggle = details.locator(".editor-details-toggle")
        details_toggle.click()
        expect(details).to_have_attribute("data-open", "false")
        expect(details.get_by_text("Hidden answer")).to_be_hidden()

        with expect_successful_response(
            user.page,
            method="POST",
            path="/l/sync",
            request_payload_contains=(
                project.entity.sync_ids["document"]["id"],
                '"save":true',
                "Careful note",
                "FAQ Summary",
            ),
        ):
            editor.text_entry.blur()

        user.go(project, query_params={"tab": "document"})
        editor = project.editor
        reloaded_callout = editor.get_element('aside[data-type="callout"]')
        expect(reloaded_callout).to_have_attribute("data-callout", "warning")
        expect(reloaded_callout).to_contain_text("Careful note")

        reloaded_details = editor.get_element('[data-type="details"]')
        expect(reloaded_details).to_have_attribute("data-open", "false")
        expect(reloaded_details).to_contain_text("FAQ Summary")
        expect(reloaded_details.get_by_text("Hidden answer")).to_be_hidden()

        reloaded_details.locator(".editor-details-toggle").click()
        expect(reloaded_details).to_have_attribute("data-open", "true")
        expect(reloaded_details.get_by_text("Hidden answer")).to_be_visible()
    finally:
        saved = Entities.fetch_one(project.key, request=Fetch.direct())
        if saved is not None:
            Entities.delete(saved)


def test_code_block_language_picker_syntax_highlighting_and_copy_persist_across_reload(
    get_admin,
):
    user, project, editor = open_editor(get_admin, False)
    user.page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    insert_dropdown = Dropdown(editor.toolbar.get_by_label("Insert", exact=True))

    try:
        editor.focus()
        insert_dropdown.select_by_name("Code Block")

        code_block = editor.get_element('[data-type="codeBlock"]')
        expect(code_block).to_be_visible()

        language_select = code_block.locator("select.editor-code-language")
        expect(language_select).to_have_value("")
        language_select.select_option("python")
        expect(code_block).to_have_attribute("data-language", "python")

        code_block.locator("pre code").click()
        editor.type_text('def greet():\n    return "hi"')
        expect(code_block.locator(".hljs-keyword").first).to_be_visible()

        copy_button = code_block.locator("button.editor-code-copy")
        copy_button.click()
        expect(copy_button).to_have_attribute("data-copied", "true")
        assert (
            user.page.evaluate("() => navigator.clipboard.readText()")
            == 'def greet():\n    return "hi"'
        )

        # Exit the code block and insert a Prompt block with Mod-e inline backtick code.
        code_block.locator("pre code").click()
        editor.text_entry.press("Control+Enter")
        insert_dropdown.select_by_name("Code Block")

        prompt_block = editor.get_element('[data-type="codeBlock"]').nth(1)
        expect(prompt_block).to_be_visible()
        prompt_block.locator("select.editor-code-language").select_option("prompt")
        expect(prompt_block).to_have_attribute("data-language", "prompt")

        prompt_block.locator("pre code").click()
        editor.type_text("Review Books")
        user.page.keyboard.press("Control+Shift+ArrowLeft")
        # Wait for ProseMirror to sync the native word selection before Mod-e.
        text_entry_handle = editor.text_entry.element_handle()
        assert text_entry_handle is not None
        user.page.wait_for_function(
            """element => {
                const ed = element.closest('[data-widget]')?._lp_widget?.editor;
                const sel = ed?.state?.selection;
                return Boolean(
                    sel && !sel.empty && ed.state.doc.textBetween(sel.from, sel.to) === 'Books'
                );
            }""",
            arg=text_entry_handle,
        )
        user.page.keyboard.press("Control+e")
        expect(prompt_block.locator(".prompt-inline-code")).to_have_text("Books")

        with expect_successful_response(
            user.page,
            method="POST",
            path="/l/sync",
            request_payload_contains=(
                project.entity.sync_ids["document"]["id"],
                '"save":true',
                "language-python",
                "language-prompt",
            ),
        ):
            editor.text_entry.blur()

        user.go(project, query_params={"tab": "document"})
        editor = project.editor
        reloaded_blocks = editor.get_element('[data-type="codeBlock"]')
        expect(reloaded_blocks).to_have_count(2)

        reloaded_python = reloaded_blocks.nth(0)
        expect(reloaded_python).to_have_attribute("data-language", "python")
        expect(reloaded_python.locator("select.editor-code-language")).to_have_value(
            "python"
        )
        expect(reloaded_python.locator(".hljs-keyword").first).to_be_visible()

        reloaded_prompt = reloaded_blocks.nth(1)
        expect(reloaded_prompt).to_have_attribute("data-language", "prompt")
        expect(reloaded_prompt.locator("select.editor-code-language")).to_have_value(
            "prompt"
        )
        expect(reloaded_prompt.locator(".prompt-inline-code")).to_have_text("Books")
    finally:
        saved = Entities.fetch_one(project.key, request=Fetch.direct())
        if saved is not None:
            Entities.delete(saved)


def test_editor_bubble_menu_table_popover_find_replace_and_outline(get_admin):
    user, project, editor = open_editor(get_admin, False)
    headings_dropdown = Dropdown(editor.toolbar.get_by_label("Headings", exact=True))
    table_dropdown = Dropdown(editor.toolbar.get_by_label("Table", exact=True))

    try:
        editor.focus()
        editor.type_text("Section One")
        headings_dropdown.select_by_name("Heading 2")
        editor.text_entry.press("Enter")
        editor.type_text("Detail Two")
        headings_dropdown.select_by_name("Heading 3")
        editor.text_entry.press("Enter")
        editor.type_text("alpha target beta")

        # Selecting text opens the floating bubble menu and applies formatting.
        editor.text_entry.press("Control+Shift+ArrowLeft")
        bubble_menu = user.page.locator('[data-role="editor-bubble-menu"]')
        expect(bubble_menu).to_be_visible()
        bubble_menu.locator('button[data-action="bold"]').click()
        expect(editor.get_element("strong")).to_have_text("beta")

        # Clicking inside a table opens the floating table popover.
        editor.text_entry.press("ArrowRight")
        editor.text_entry.press("Enter")
        table_dropdown.select_by_name("Insert Table")
        table = editor.get_element("table")
        table.locator("td").first.click()
        table_popover = user.page.locator('[data-role="editor-table-popover"]')
        expect(table_popover).to_be_visible()
        table_popover.locator('button[data-action="addRowAfter"]').click()
        expect(table.locator("tr")).to_have_count(4)

        # Document Outline loads its lazy chunk, lists headings, jumps, and closes on Escape.
        editor.toolbar.get_by_label("Document Outline", exact=True).click()
        outline = user.page.locator('[data-role="editor-outline-popover"]')
        expect(outline).to_be_visible()
        expect(
            outline.get_by_role("button", name="Section One", exact=True)
        ).to_be_visible()
        detail_btn = outline.get_by_role("button", name="Detail Two", exact=True)
        expect(detail_btn).to_be_visible()
        detail_btn.click()
        expect(detail_btn).to_have_attribute("data-active", "true")
        user.page.keyboard.press("Escape")
        expect(outline).to_be_hidden()

        # Find & Replace loads its lazy chunk, replaces a match, and returns focus on Escape.
        editor.toolbar.get_by_label("Find & Replace", exact=True).click()
        find_bar = editor.toolbar.locator('[data-role="editor-find-replace"]')
        expect(find_bar).to_be_visible()
        find_bar.locator('[data-role="find-input"]').fill("alpha")
        expect(find_bar.locator('[data-role="find-status"]')).to_have_text("1 / 1")
        find_bar.locator('button[data-action="toggle-replace"]').click()
        replace_input = find_bar.locator('[data-role="replace-input"]')
        expect(replace_input).to_be_visible()
        replace_input.fill("omega")
        find_bar.locator('button[data-action="replace-one"]').click()
        expect(editor.text_entry).to_contain_text("omega target beta")
        user.page.keyboard.press("Escape")
        expect(find_bar).to_be_hidden()
        expect(editor.text_entry).to_be_focused()
    finally:
        saved = Entities.fetch_one(project.key, request=Fetch.direct())
        if saved is not None:
            Entities.delete(saved)
