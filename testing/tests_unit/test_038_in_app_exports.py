"""Unit tests for in-app permission-scoped CSV table exports and document exports."""

from __future__ import annotations

import csv
from datetime import UTC, datetime
import io
from types import SimpleNamespace

from google.cloud import datastore
import pytest

from lagniappe.core.entities import Entities
from lagniappe.core.tools.exports import (
    export_document_html,
    export_document_markdown,
    export_pages_csv,
    export_tasks_csv,
    neutralize_csv_cell,
    safe_export_filename,
)
from lagniappe.core.tools.files.validate import process_csv
from lagniappe.core.tools.ingress.mapping import IngressMapping
from testing.utility.test_entities import TestEntities


pytestmark = pytest.mark.unit


def _make_key(kind: str, entity_id: int) -> datastore.Key:
    return datastore.Key(kind, entity_id, project="test-exports")


def _make_viewer(name: str = "Viewer", *, tz: str = "UTC") -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        is_authenticated=True,
        is_admin=False,
        is_owner=False,
        timezone=tz,
        db={"timezone": tz},
        key=_make_key("users", 1),
    )


def _parse_csv(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text)))


def _make_form(
    form_id: int,
    name: str,
    form_type: str,
    schema: list[dict[str, object]],
    *,
    viewable: bool = True,
):
    TestEntities.initialize(Entities)
    form = TestEntities.get("FORM", {"name": name})
    form._key = _make_key("models", form_id)
    form.db["hash"] = f"formhash{form_id}"
    form.form_type = form_type
    form.schema = schema
    form.allowed = lambda action, user=None, _ok=viewable: _ok  # type: ignore[method-assign]
    return form


def test_neutralize_csv_cell_guards_formula_prefixes_and_preserves_safe_values():
    assert neutralize_csv_cell(None) == ""
    assert neutralize_csv_cell("") == ""
    assert neutralize_csv_cell("Hello, world") == "Hello, world"
    assert neutralize_csv_cell("2026-06-15") == "2026-06-15"
    assert neutralize_csv_cell("42") == "42"
    assert neutralize_csv_cell("-42") == "-42"
    assert neutralize_csv_cell("-3.14") == "-3.14"
    assert neutralize_csv_cell("+15045550199") == "+15045550199"
    assert neutralize_csv_cell("+1 504 555 0199") == "+1 504 555 0199"

    for dangerous in ("=CMD()", "+1+2", "-3+4", "+1-2", "@SUM(A1:A2)", "\t=1", "\r=1"):
        assert neutralize_csv_cell(dangerous) == f"'{dangerous}"


def test_safe_export_filename_sanitizes_unicode_and_suffix():
    assert safe_export_filename("Q1 / Sales & Notes!", "csv") == "q1-sales-notes.csv"
    assert safe_export_filename("Café Guide", "md") == "caf-guide.md"
    assert (
        safe_export_filename("Maintenance", "csv", suffix="Filter Check")
        == "maintenance-filter-check.csv"
    )
    assert safe_export_filename("   ", "html", default="document") == "document.html"


def test_export_pages_csv_formats_fields_quotes_utf8_and_filters_permissions():
    TestEntities.initialize(Entities)
    viewer = _make_viewer()

    public_form = _make_form(
        10,
        "Book Details",
        "page",
        [
            {"id": "name", "type": "input", "input": "text", "title": "Name"},
            {"id": "description", "type": "textarea", "title": "Description"},
            {"id": "author", "type": "input", "input": "text", "title": "Author"},
            {"id": "pages_count", "type": "input", "input": "number", "title": "Pages"},
            {"id": "read_date", "type": "input", "input": "date", "title": "Read Date"},
            {"id": "start_time", "type": "input", "input": "time", "title": "Start Time"},
            {"id": "favorite", "type": "checkbox", "title": "Favorite"},
            {
                "id": "genre",
                "type": "select",
                "title": "Genre",
                "options": [
                    {"value": "sci_fi", "label": "Sci-Fi"},
                    {"value": "history", "label": "History"},
                ],
            },
            {
                "id": "tags",
                "type": "select",
                "title": "Tags",
                "multiple": True,
                "options": [
                    {"value": "classic", "label": "Classic"},
                    {"value": "award", "label": "Award Winner"},
                ],
            },
            {"id": "website", "type": "link", "location": "out", "title": "Website"},
            {"id": "related", "type": "link", "location": "in", "title": "Related Page"},
            {"id": "shop", "type": "location", "title": "Bookshop"},
            {
                "id": "editions",
                "type": "table",
                "title": "Editions",
                "columns": [
                    {"id": "isbn", "type": "input", "input": "text", "title": "ISBN"},
                    {"id": "year", "type": "input", "input": "number", "title": "Year"},
                ],
            },
            {
                "id": "review_status",
                "type": "status",
                "title": "Review Status",
                "status": [
                    {"id": "favorite", "type": "checkbox", "value": True, "text": "Recommended"},
                ],
            },
            {"id": "sig_1", "type": "signature", "title": "Owner Signature"},
            {"id": "intro_html", "type": "html", "title": "Instructions"},
        ],
        viewable=True,
    )
    restricted_form = _make_form(
        11,
        "Private HR",
        "page",
        [
            {"id": "ssn", "type": "input", "input": "text", "title": "Secret SSN"},
        ],
        viewable=False,
    )

    category = TestEntities.get("CATEGORY", {"name": "Books"})
    category._key = _make_key("models", 1)
    category.properties.form._value = public_form
    category.properties.forms._value = [public_form, restricted_form]

    visible_page = TestEntities.get("PAGE", {"name": "Café \"Solaris\", Vol. 1"})
    visible_page._key = _make_key("instances", 101)
    visible_page.description = "Line 1\nLine 2 — 日本語"
    visible_page.properties.form._value = public_form
    visible_page.db["created"] = datetime(2026, 4, 1, 9, 30, tzinfo=UTC)
    visible_page.db["modified"] = datetime(2026, 5, 2, 14, 15, tzinfo=UTC)
    visible_page.db["submission"] = {
        "author": "=HYPERLINK(\"http://evil.example\")",
        "pages_count": 204.0,
        "read_date": datetime(2026, 4, 10, 0, 0, tzinfo=UTC),
        "start_time": "08:45",
        "favorite": True,
        "genre": "sci_fi",
        "tags": ["classic", "award"],
        "website": {"url": "https://example.com/solaris", "title": "Solaris"},
        "related": {"id": "p2", "name": "Stanisław Lem", "hash": "lem123"},
        "shop": {"name": "City Lights", "address": "261 Columbus Ave"},
        "editions": {
            "rows": [
                {"isbn": "978-0156027601", "year": 2002.0},
                {"isbn": "978-0571219704", "year": 2003.0},
            ]
        },
    }
    visible_page.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    restricted_page = TestEntities.get("PAGE", {"name": "Confidential Draft"})
    restricted_page._key = _make_key("instances", 102)
    restricted_page.description = "Top secret"
    restricted_page.properties.form._value = public_form
    restricted_page.allowed = lambda action, user=None: False  # type: ignore[method-assign]

    page_with_restricted_form = TestEntities.get("PAGE", {"name": "Mixed Access Page"})
    page_with_restricted_form._key = _make_key("instances", 103)
    page_with_restricted_form.description = "Visible metadata"
    page_with_restricted_form.properties.form._value = restricted_form
    page_with_restricted_form.db["submission"] = {"ssn": "123-45-6789"}
    page_with_restricted_form.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    exported = export_pages_csv(
        [visible_page, restricted_page, page_with_restricted_form],
        viewer,
        category=category,
    )

    assert exported.row_count == 2
    assert exported.truncated is False

    rows = _parse_csv(exported.content)
    headers = rows[0]
    assert headers == [
        "Name",
        "Description",
        "Author",
        "Pages",
        "Read Date",
        "Start Time",
        "Favorite",
        "Genre",
        "Tags",
        "Website",
        "Related Page",
        "Bookshop",
        "[Editions] ISBN",
        "[Editions] Year",
        "Review Status",
        "Created",
        "Modified",
    ]
    assert "Secret SSN" not in headers
    assert "Owner Signature" not in headers
    assert "Instructions" not in headers
    assert "Confidential Draft" not in exported.content
    assert "123-45-6789" not in exported.content

    first = dict(zip(headers, rows[1], strict=True))
    assert first["Name"] == 'Café "Solaris", Vol. 1'
    assert first["Description"] == "Line 1\nLine 2 — 日本語"
    assert first["Author"] == '\'=HYPERLINK("http://evil.example")'
    assert first["Pages"] == "204"
    assert first["Read Date"] == "2026-04-10"
    assert first["Start Time"] == "08:45"
    assert first["Favorite"] == "Yes"
    assert first["Genre"] == "Sci-Fi"
    assert first["Tags"] == "Classic; Award Winner"
    assert first["Website"] == "https://example.com/solaris"
    assert first["Related Page"] == "Stanisław Lem"
    assert first["Bookshop"] == "City Lights, 261 Columbus Ave"
    assert first["[Editions] ISBN"] == "978-0156027601; 978-0571219704"
    assert first["[Editions] Year"] == "2002; 2003"
    assert first["Review Status"] == "Recommended"
    assert first["Created"] == "2026-04-01 09:30"
    assert first["Modified"] == "2026-05-02 14:15"


def test_export_pages_csv_round_trips_with_csv_ingress_mapping():
    TestEntities.initialize(Entities)
    viewer = _make_viewer()

    form = _make_form(
        20,
        "Inventory",
        "page",
        [
            {"id": "sku", "type": "input", "input": "text", "title": "SKU"},
            {"id": "qty", "type": "input", "input": "number", "title": "Quantity"},
            {"id": "delta", "type": "input", "input": "number", "title": "Offset"},
            {"id": "phone", "type": "input", "input": "tel", "title": "Support Phone"},
            {"id": "formula_note", "type": "input", "input": "text", "title": "Formula Note"},
            {"id": "active_flag", "type": "checkbox", "title": "In Stock"},
            {
                "id": "tier",
                "type": "select",
                "title": "Tier",
                "options": [{"value": "gold", "label": "Gold"}],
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
    )
    category = TestEntities.get("CATEGORY", {"name": "Inventory"})
    category._key = _make_key("models", 2)
    category.properties.form._value = form
    category.properties.forms._value = [form]

    page = TestEntities.get("PAGE", {"name": "Widget Alpha"})
    page._key = _make_key("instances", 201)
    page.description = "Primary stock"
    page.properties.form._value = form
    page.db["submission"] = {
        "sku": "WID-100",
        "qty": 12.0,
        "delta": -12.5,
        "phone": "+15045550199",
        "formula_note": "=CMD()",
        "active_flag": True,
        "tier": "gold",
        "tags": ["pump_primary", "backup"],
    }
    page.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    exported = export_pages_csv([page], viewer, category=category)
    rows = _parse_csv(exported.content)
    exported_row = dict(zip(rows[0], rows[1], strict=True))
    assert exported_row["Offset"] == "-12.5"
    assert exported_row["Support Phone"] == "+15045550199"
    assert exported_row["Formula Note"] == "'=CMD()"
    assert exported_row["Tags"] == "Pump, Primary; Backup"

    parsed = process_csv(exported.content)
    assert parsed["delimiter"] == ","
    assert parsed["row_count"] == 1

    fake_ingress = SimpleNamespace(
        form=form,
        properties=SimpleNamespace(
            process_csv=SimpleNamespace(columns=parsed["columns"]),
            choose_type=SimpleNamespace(entity_type="page"),
            assign_columns=SimpleNamespace(section={}),
        ),
    )
    mapping = IngressMapping(fake_ingress)  # type: ignore[arg-type]
    guessed = {
        col["label"]: (mapping.guess_field(col_id) or {}).get("id")
        for col_id, col in parsed["columns"].items()
    }
    assert guessed["Name"] == "name"
    assert guessed["Description"] == "description"
    assert guessed["SKU"] == "sku"
    assert guessed["Quantity"] == "qty"
    assert guessed["Offset"] == "delta"
    assert guessed["Support Phone"] == "phone"
    assert guessed["In Stock"] == "active_flag"
    assert guessed["Tier"] == "tier"
    assert guessed["Tags"] == "tags"

    # Re-importing the exported cells with separator=";" preserves comma-bearing multi-select options,
    # negative numbers, and E.164 phones cleanly.
    reimported = TestEntities.get("PAGE", {"name": "Reimported Widget"})
    reimported.properties.form._value = form
    reimported.import_submission(
        {
            "sku": exported_row["SKU"],
            "qty": exported_row["Quantity"],
            "delta": exported_row["Offset"],
            "phone": exported_row["Support Phone"],
            "active_flag": exported_row["In Stock"],
            "tier": exported_row["Tier"],
            "tags": [exported_row["Tags"]],
        },
        SimpleNamespace(fuzzy_match=lambda _fid: False, separator=";"),
    )
    assert reimported.properties.submission.fields["delta"].value == -12.5
    assert reimported.properties.submission.fields["phone"].value == "+15045550199"
    assert reimported.properties.submission.fields["tags"].value == [
        "pump_primary",
        "backup",
    ]


def test_export_pages_csv_enforces_bounded_row_cap():
    TestEntities.initialize(Entities)
    viewer = _make_viewer()
    pages = []
    for idx in range(5):
        page = TestEntities.get("PAGE", {"name": f"Page {idx}"})
        page._key = _make_key("instances", 300 + idx)
        page.allowed = lambda action, user=None: True  # type: ignore[method-assign]
        pages.append(page)

    exported = export_pages_csv(pages, viewer, max_rows=2)
    assert exported.row_count == 2
    assert exported.truncated is True
    assert exported.max_rows == 2
    rows = _parse_csv(exported.content)
    assert len(rows) == 3  # header + 2 data rows


def test_export_tasks_csv_includes_task_fields_and_filters_restricted_data():
    TestEntities.initialize(Entities)
    viewer = _make_viewer()

    task_form = _make_form(
        30,
        "Inspection Checklist",
        "task",
        [
            {"id": "notes", "type": "textarea", "title": "Inspector Notes"},
            {"id": "passed", "type": "checkbox", "title": "Passed"},
            {"id": "steps", "type": "todo", "title": "Checklist"},
        ],
        viewable=True,
    )
    restricted_task_form = _make_form(
        31,
        "Restricted Audit",
        "task",
        [{"id": "finding", "type": "input", "input": "text", "title": "Secret Finding"}],
        viewable=False,
    )

    project = TestEntities.get("PROJECT", {"name": "Apiary Care"})
    project._key = _make_key("models", 3)
    model_visible = SimpleNamespace(
        form=task_form,
        allowed=lambda action, user=None: True,
    )
    model_restricted = SimpleNamespace(
        form=restricted_task_form,
        allowed=lambda action, user=None: True,
    )
    project.properties.model_tasks._value = [model_visible, model_restricted]

    hive_page = TestEntities.get("PAGE", {"name": "Hive North"})
    hive_page._key = _make_key("instances", 401)
    hive_page.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    assignee_page = TestEntities.get("PAGE", {"name": "Alex Rivera"})
    assignee_page._key = _make_key("instances", 402)
    assignee_page.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    hidden_assignee = TestEntities.get("PAGE", {"name": "Hidden Admin"})
    hidden_assignee._key = _make_key("instances", 403)
    hidden_assignee.allowed = lambda action, user=None: False  # type: ignore[method-assign]

    open_task = TestEntities.get("TASK", {"name": "Spring Check"})
    open_task._key = _make_key("instances", 501)
    open_task.db["completed"] = False
    open_task.db["due_date"] = datetime(2026, 6, 10, 0, 0, tzinfo=UTC)
    open_task.db["completed_on"] = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
    open_task.properties.page._value = hive_page
    open_task.properties.assigned_to._value = assignee_page
    open_task.properties.form._value = task_form
    open_task.db["submission"] = {
        "notes": "-check brood",
        "passed": False,
        "steps": {
            "items": [
                {"text": "Pack smoker", "checked": True},
                {"text": "Check queen", "checked": False},
            ]
        },
    }
    open_task.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    done_task = TestEntities.get("TASK", {"name": "Mite Treatment"})
    done_task._key = _make_key("instances", 502)
    done_task.db["completed"] = True
    done_task.db["due_date"] = datetime(2026, 5, 1, 0, 0, tzinfo=UTC)
    done_task.db["completed_on"] = datetime(2026, 5, 2, 0, 0, tzinfo=UTC)
    done_task.properties.page._value = hive_page
    done_task.properties.assigned_to._value = hidden_assignee
    done_task.properties.form._value = task_form
    done_task.db["submission"] = {"notes": "Complete", "passed": True}
    done_task.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    secret_task = TestEntities.get("TASK", {"name": "Secret Audit Task"})
    secret_task._key = _make_key("instances", 503)
    secret_task.properties.page._value = hive_page
    secret_task.properties.form._value = restricted_task_form
    secret_task.db["submission"] = {"finding": "DO NOT LEAK"}
    secret_task.allowed = lambda action, user=None: False  # type: ignore[method-assign]

    exported = export_tasks_csv(
        [open_task, done_task, secret_task],
        viewer,
        project=project,
    )
    assert exported.row_count == 2
    rows = _parse_csv(exported.content)
    headers = rows[0]
    assert headers == [
        "Page Name",
        "Task Name",
        "Status",
        "Due Date",
        "Completed On",
        "Assignee",
        "Inspector Notes",
        "Passed",
        "Checklist",
    ]
    assert "Secret Finding" not in headers
    assert "Secret Audit Task" not in exported.content
    assert "DO NOT LEAK" not in exported.content
    assert "Hidden Admin" not in exported.content

    row_open = dict(zip(headers, rows[1], strict=True))
    assert row_open["Page Name"] == "Hive North"
    assert row_open["Task Name"] == "Spring Check"
    assert row_open["Status"] == "Open"
    assert row_open["Due Date"] == "2026-06-10"
    assert row_open["Completed On"] == ""
    assert row_open["Assignee"] == "Alex Rivera"
    assert row_open["Inspector Notes"] == "'-check brood"
    assert row_open["Passed"] == "No"
    assert row_open["Checklist"] == "[x] Pack smoker; [ ] Check queen"

    row_done = dict(zip(headers, rows[2], strict=True))
    assert row_done["Status"] == "Completed"
    assert row_done["Completed On"] == "2026-05-02"
    assert row_done["Assignee"] == ""
    assert row_done["Passed"] == "Yes"


def test_export_document_markdown_and_html_cover_rich_blocks_and_sanitize():
    TestEntities.initialize(Entities)
    page = TestEntities.get("PAGE", {"name": "Field Guide"})
    page._key = _make_key("instances", 601)
    page.description = "Season checklist & notes"

    source_html = (
        "<h2>Overview</h2>"
        '<p>See <a href="https://example.com/guide">External Guide</a> and <strong>bold</strong>.</p>'
        "<table><thead><tr><th>Item</th><th>Qty</th></tr></thead>"
        "<tbody><tr><td>Frames</td><td>10</td></tr></tbody></table>"
        '<pre><code class="language-python">def check():\n    return True</code></pre>'
        '<ul data-type="taskList">'
        '<li data-type="taskItem" data-checked="true"><p>Pack smoker</p></li>'
        '<li data-type="taskItem" data-checked="false"><p>Inspect queen</p></li>'
        "</ul>"
        '<aside data-type="callout" data-callout="warning"><p>Wear veil</p></aside>'
        "<details><summary>Details</summary><p>Hidden note</p></details>"
        '<script>alert("xss")</script>'
        '<img src="https://storage.googleapis.com/private-bucket/secret.png" alt="secret">'
    )
    page.get_asset = lambda name: SimpleNamespace(name=name) if name == "document" else None  # type: ignore[method-assign]
    page.properties.document._source_html = source_html

    md = export_document_markdown(page)
    assert md is not None
    assert md.startswith("# Field Guide\n\n")
    assert "## Overview" in md
    assert "[External Guide](https://example.com/guide)" in md
    assert "| Item | Qty |" in md
    assert "| Frames | 10 |" in md
    assert "```python\ndef check():\n    return True\n```" in md
    assert "- [x] Pack smoker" in md
    assert "- [ ] Inspect queen" in md
    assert "> [!WARNING]\n> Wear veil" in md
    assert "<details>\n<summary>Details</summary>" in md
    assert "alert(" not in md
    assert "storage.googleapis.com" not in md

    html_doc = export_document_html(page)
    assert html_doc is not None
    assert html_doc.startswith("<!doctype html>")
    assert "<title>Field Guide</title>" in html_doc
    assert "Season checklist &amp; notes" in html_doc
    assert "<h2>Overview</h2>" in html_doc
    assert 'data-type="callout"' in html_doc
    assert 'data-type="taskList"' in html_doc
    assert "<script" not in html_doc
    assert "storage.googleapis.com" not in html_doc


def test_export_document_returns_none_when_absent_and_avoids_duplicate_h1():
    TestEntities.initialize(Entities)
    empty_page = TestEntities.get("PAGE", {"name": "Empty"})
    empty_page.get_asset = lambda _name: None  # type: ignore[method-assign]
    assert export_document_markdown(empty_page) is None
    assert export_document_html(empty_page) is None

    titled_page = TestEntities.get("PAGE", {"name": "Handbook"})
    titled_page.get_asset = lambda name: SimpleNamespace(name=name) if name == "document" else None  # type: ignore[method-assign]
    titled_page.properties.document._source_html = "<h1>Handbook</h1><p>Body text</p>"
    md = export_document_markdown(titled_page)
    assert md is not None
    assert md.count("# Handbook") == 1


@pytest.mark.unit
def test_document_export_preserves_images_and_sanitizes_mentions():
    raw_html = (
        '<p>Ping <span data-type="mention" data-label="Ada" data-href="/pages/u1">@Ada</span></p>'
        '<figure data-type="image"><img src="/assets/doc-1/image_hero.png" alt="Hero"/>'
        "<figcaption>System diagram</figcaption></figure>"
    )
    fake_doc_asset = SimpleNamespace(url="/assets/doc-1/document.html")
    fake_image = SimpleNamespace(url="/assets/doc-1/image_hero.png")
    fake_entity = SimpleNamespace(
        name="Architecture",
        assets={"image_hero": {"type": "image"}, "document": {"type": "html"}},
        get_asset=lambda name: (
            fake_doc_asset
            if name == "document"
            else (fake_image if name == "image_hero" else None)
        ),
        properties=SimpleNamespace(
            document=SimpleNamespace(source_html=raw_html, html=raw_html),
        ),
    )

    md_export = export_document_markdown(fake_entity)
    assert md_export is not None
    assert "![Hero](/assets/doc-1/image_hero.png" in md_export
    assert "System diagram" in md_export
    assert "/pages/u1" not in md_export

    html_export = export_document_html(fake_entity)
    assert html_export is not None
    assert "/assets/doc-1/image_hero.png" in html_export
    assert "<figcaption>System diagram</figcaption>" in html_export
    assert "/pages/u1" not in html_export


@pytest.mark.unit
def test_export_document_html_inlines_owned_images_as_data_uris():
    import json
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key

    png_bytes = b"\x89PNG\r\n\x1a\nfake-png-payload"
    page_row = DatastoreEntity(
        key=Key("instances", "pg-inline-img", project="test-project")
    )
    page_row.update(
        type="page",
        hash="pginlimg",
        name="Pump Schematic",
        assets=json.dumps(
            {"image_demo": {"type": "image", "path": "demo/image_demo.png"}}
        ),
    )
    page = Entities.PAGE(page_row)
    img_url = "/assets/pg-inline-img/image_demo.png"
    img_asset = SimpleNamespace(
        name="image_demo",
        url=img_url,
        path="demo/image_demo.png",
        get=lambda: png_bytes,
    )
    doc_asset = SimpleNamespace(name="document")
    page.get_asset = lambda name: (  # type: ignore[method-assign]
        doc_asset
        if name == "document"
        else (img_asset if name == "image_demo" else None)
    )
    page.properties.document._source_html = (
        f'<figure data-type="image"><img src="{img_url}" alt="Schematic">'
        "<figcaption>Pump A</figcaption></figure>"
    )

    html_doc = export_document_html(page)
    assert html_doc is not None
    assert "data:image/png;base64," in html_doc
    assert f'src="{img_url}"' not in html_doc
    assert "<figcaption>Pump A</figcaption>" in html_doc

    # Markdown remains lightweight text with clean asset paths.
    md = export_document_markdown(page)
    assert md is not None
    assert f'![Schematic]({img_url} "Pump A")' in md
