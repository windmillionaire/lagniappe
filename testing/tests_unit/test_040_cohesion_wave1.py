"""Regression tests for Wave 1 (3.0.0) cross-subsystem cohesion fixes."""

from __future__ import annotations

from datetime import datetime
import io
import json
from types import SimpleNamespace
import zipfile

from google.cloud.datastore import Entity as DatastoreEntity
from google.cloud.datastore import Key
import pytest

from lagniappe.core.definitions import (
    FetchReason,
    FilterOptions,
)
from lagniappe.core.entities import Entities
from lagniappe.core.entities.condition import Condition
from lagniappe.core.mutations.delete import DeleteCollector
from lagniappe.core.properties import (
    form_checkbox,
    form_links,
    form_todo,
    home as home_props,
)
from lagniappe.core.tools import exports as export_tools
from lagniappe.core.tools.ai.reporting.execution.actions.documents import (
    document_source_quote,
)
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.files import extract as extract_tools
from lagniappe.core.tools.ingress import planner as ingress_planner
from lagniappe.core.tools.links import preview as link_preview
from lagniappe.core.tools.site import cache_rebuild
from lagniappe.core.tools.tasks import combine as combine_tools

pytestmark = pytest.mark.unit


def _make_key(kind: str, entity_id: str | int, *, parent: Key | None = None) -> Key:
    return Key(kind, entity_id, parent=parent, project="offline-cohesion-test")


def _make_docx_bytes(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr(
            "word/document.xml",
            (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body>"
                "</w:document>"
            ),
        )
    return buf.getvalue()


def test_starred_list_upgrades_file_and_task_with_nested_permission_fetch(monkeypatch):
    file_key = _make_key("instances", "file-1")
    file_row = DatastoreEntity(key=file_key)
    file_row.update(type="file", name="Spec.pdf", active=True)
    file_entity = Entities.FILE(file_row)

    page_key = _make_key("instances", "page-1")
    page_row = DatastoreEntity(key=page_key)
    page_row.update(type="page", name="Overview", active=True)
    page_entity = Entities.PAGE(page_row)

    key_map = {page_key: page_entity, file_key: file_entity}
    fetch_requests = []

    def fake_fetch(*items, request=None, **kwargs):
        fetch_requests.append((list(items), request))
        return [key_map.get(item, item) for item in items]

    monkeypatch.setattr(Entities, "fetch", fake_fetch)

    user_row = DatastoreEntity(key=_make_key("users", "u1"))
    user_row.update(type="user", name="Ada", admin=True, starred=[page_key, file_key])
    user = Entities.USER(user_row)
    starred = home_props.StarredList(entity=user, user=user)

    items = starred.list
    assert len(items) == 2
    assert len(fetch_requests) == 2
    assert fetch_requests[1][0] == [file_entity]
    assert fetch_requests[1][1].reason == FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION


def test_combine_tasks_rejects_cross_page_assigned_or_linked_tasks():
    page_a_row = DatastoreEntity(key=_make_key("instances", "page-a"))
    page_a_row.update(type="page", name="Page A")
    page_a = Entities.PAGE(page_a_row)

    page_b_key = _make_key("instances", "page-b")
    model_key = _make_key("models", "model-1")

    def _task(key_id: str, owner_key: Key):
        row = DatastoreEntity(key=_make_key("instances", key_id))
        row.update(type="task", name=key_id, page=owner_key, model=model_key)
        return Entities.TASK(row)

    primary = _task("t1", page_a.key)
    foreign = _task("t2", page_b_key)
    sibling = _task("t3", page_a.key)

    assert combine_tools._compatible(foreign, primary, page_a) is False
    assert combine_tools._compatible(primary, foreign, page_a) is False
    assert combine_tools._compatible(primary, sibling, page_a) is True


def test_import_validation_for_checkbox_bookmark_todo_table_and_textarea():
    page_row = DatastoreEntity(key=_make_key("instances", "p-import"))
    page_row.update(type="page", name="Import Page")
    page = Entities.PAGE(page_row)

    checkbox = form_checkbox.Checkbox({"id": "c1", "label": "Done"}, entity=page)
    for falsy in ("false", "0", "no"):
        checkbox.validate_import(falsy)
        assert checkbox.value is False
    for truthy in ("true", "yes"):
        checkbox.validate_import(truthy)
        assert checkbox.value is True

    bookmark = form_links.Bookmark({"id": "b1", "label": "Site"}, entity=page)
    bookmark.validate_import("https://example.com/docs")
    assert bookmark.value == {
        "url": "https://example.com/docs",
        "title": "https://example.com/docs",
    }

    todo = form_todo.TodoList({"id": "td1", "label": "Steps"}, entity=page)
    todo.validate_import("[x] Draft spec; [ ] Review\n[X] Ship")
    assert todo.value == {
        "items": [
            {"checked": True, "text": "Draft spec"},
            {"checked": False, "text": "Review"},
            {"checked": True, "text": "Ship"},
        ]
    }

    # Table ingress retains rows when an optional sub-column is unmapped,
    # and Textarea merges multiple source columns cleanly.
    form_row = DatastoreEntity(key=_make_key("models", "form-ing"))
    form_row.update(
        type="form",
        name="Import Form",
        schema=[
            {
                "id": "tbl",
                "type": "table",
                "label": "Items",
                "columns": [
                    {"id": "col_a", "type": "input", "input": "text", "label": "Item"},
                    {"id": "col_b", "type": "input", "input": "text", "label": "Note"},
                ],
            },
            {"id": "notes", "type": "textarea", "label": "Notes"},
        ],
    )
    form = Entities.FORM(form_row)
    ingress_stub = SimpleNamespace(
        form=form,
        properties=SimpleNamespace(
            verify_import=SimpleNamespace(
                field_map={"col_a": ["c1", "c2"], "col_b": [], "notes": ["n1", "n2"]},
                column_map={},
            ),
            assign_columns=SimpleNamespace(field_map={}, column_map={}),
            choose_type=SimpleNamespace(entity_type="page"),
        ),
    )
    planner = ingress_planner.IngressMutationPlanner(ingress_stub, row_index=0)
    result: dict[str, object] = {}
    values = planner._get_to_validate(
        {"c1": "Widget", "c2": "Gadget", "n1": "Hello", "n2": "World"},
        result,
    )
    assert values["tbl"] == [[["Widget"], None], [["Gadget"], None]]
    assert values["notes"] == "Hello World"
    assert not result.get("warnings")


def test_file_extract_and_summarize_options_and_ooxml_extraction():
    file_row = DatastoreEntity(key=_make_key("instances", "f-docx"))
    file_row.update(
        kind="file",
        type="file",
        hash="f-docx-hash",
        requires=["models"],
        name="Quarterly Plan.docx",
        filename="Quarterly Plan.docx",
        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        assets=json.dumps({"file": {"type": "file", "path": "plan.docx", "size": 512}}),
    )
    file_entity = Entities.FILE(file_row)

    assert file_entity.properties.text.is_ooxml_file is True
    assert file_entity.properties.text.extractable is True

    # Extract defaults search=True and supports retry-extract clearing previous error.
    file_entity.properties.extract.error = "Transient error"
    changed = file_entity.properties.extract.update({"enable-extract": "on", "retry-extract": "on"})
    assert changed is True
    assert file_entity.properties.extract.search is True
    assert not file_entity.properties.extract.error

    # Summarize indexes retrieval_terms into keywords when search=True and supports retry.
    file_entity.properties.summarize.error = "Timeout"
    assert file_entity.properties.summarize.update({"enable-summarize": "on", "retry-summarize": "on"}) is True
    assert not file_entity.properties.summarize.error
    file_entity.properties.summarize.search = True
    file_entity.properties.summarize.retrieval_terms = ["budget", "Q4 forecast"]
    assert file_entity.properties.summarize.cache_key == "keywords"
    assert file_entity.properties.summarize.cache_value == "budget Q4 forecast"
    assert file_entity.to_cache["keywords"] == "budget Q4 forecast"
    file_entity.properties.summarize.search = False
    assert not file_entity.properties.summarize.cache_value
    assert "keywords" not in file_entity.to_cache

    from lagniappe.core.tools.cache import query as cache_query

    terms = cache_query._build_term_list("forecast", expanded=True, allow_help=False)
    assert "(@keywords:forecast*)" in terms[0]

    # OOXML extraction runs locally without calling Document AI.
    docx_bytes = _make_docx_bytes("Launch checklist ready")
    fake_file_asset = SimpleNamespace(size=len(docx_bytes), get=lambda: docx_bytes, uri="gs://unused")
    saved_text = []
    file_entity.get_asset = lambda name: fake_file_asset if name == "file" else None
    file_entity.save_asset = lambda value, name, *_a, **_kw: saved_text.append((name, value))
    extract_prop = extract_tools.ocr_file(file_entity)
    assert extract_prop.complete is True
    assert saved_text
    assert saved_text[0][0] == "text"
    assert "Launch checklist ready" in str(saved_text[0][1])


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
            fake_doc_asset if name == "document" else (fake_image if name == "image_hero" else None)
        ),
        properties=SimpleNamespace(
            document=SimpleNamespace(source_html=raw_html, html=raw_html),
        ),
    )

    md_export = export_tools.export_document_markdown(fake_entity)
    assert md_export is not None
    assert "![Hero](/assets/doc-1/image_hero.png" in md_export
    assert "System diagram" in md_export
    assert "/pages/u1" not in md_export

    html_export = export_tools.export_document_html(fake_entity)
    assert html_export is not None
    assert "/assets/doc-1/image_hero.png" in html_export
    assert "<figcaption>System diagram</figcaption>" in html_export
    assert "/pages/u1" not in html_export


def test_link_preview_public_slug_and_file_summary_fallback(monkeypatch):
    page_key = _make_key("instances", "pub-1")
    page_row = DatastoreEntity(key=page_key)
    page_row.update(
        type="page",
        name="Public Handbook",
        description="Team guide",
        active=True,
        public=True,
        public_settings={"slug": "handbook", "title": "Public Handbook", "description": "Team guide"},
    )
    public_page = Entities.PAGE(page_row)

    monkeypatch.setattr(
        link_preview.public_slugs,
        "get_claim",
        lambda slug: {"entity_kind": "page", "entity_key": page_key} if slug == "handbook" else None,
    )
    monkeypatch.setattr(
        link_preview.Entities,
        "fetch_one",
        lambda key, **_kwargs: public_page if key == page_key else None,
    )
    preview_public = link_preview._public_slug_route_preview("handbook")
    assert preview_public["entity"] is public_page
    assert preview_public["title"] == "Public Handbook"
    assert preview_public["description"] == "Team guide"

    # Internal file preview falls back to AI summary when description is empty.
    file_row = DatastoreEntity(key=_make_key("instances", "f-1"))
    file_row.update(type="file", name="Report.pdf", description="", summary="Quarterly summary", active=True)
    file_entity = Entities.FILE(file_row)
    admin_row = DatastoreEntity(key=_make_key("users", "admin-1"))
    admin_row.update(type="user", name="Admin", admin=True)
    admin = Entities.USER(admin_row)

    monkeypatch.setattr(
        link_preview.Entities,
        "fetch_one",
        lambda key, **_kwargs: file_entity if key == "f-key" else None,
    )
    from urllib.parse import urlparse

    preview_file = link_preview._internal_preview(urlparse("/files/f-key"), user=admin)
    assert preview_file["description"] == "Quarterly summary"


def test_automation_source_quote_and_cache_rebuild_user_url():
    report = SimpleNamespace(
        origin="automation",
        automation_manifest={"automation_name": "Weekly Digest"},
    )
    quote = document_source_quote(report, "2026-12-17")
    assert "Automation: Weekly Digest" in quote
    assert "2026-12-17" in quote

    page_key = _make_key("instances", 42)
    user_row = DatastoreEntity(key=_make_key("users", 7))
    user_row.update(type="user", name="Sam", page=page_key)
    entry = cache_rebuild._record_error(user_row, RuntimeError("broken"))
    assert entry["url"] == f"/pages/{cache_rebuild.encode_urlsafe_key(page_key)}"


def test_time_input_link_out_and_table_subcolumn_filters():
    # FormFilters exposes Table sub-columns with LIST filter options.
    form_row = DatastoreEntity(key=_make_key("models", "form-tbl"))
    form_row.update(
        type="form",
        name="Order",
        hash="form-tbl-hash",
        schema=[
            {
                "id": "items",
                "type": "table",
                "label": "Line Items",
                "columns": [
                    {"id": "sku", "type": "input", "input": "text", "label": "SKU"},
                    {"id": "qty", "type": "input", "input": "number", "label": "Qty"},
                ],
            },
            {"id": "start", "type": "input", "input": "time", "label": "Start"},
            {"id": "url", "type": "link", "link": "out", "label": "Website"},
        ],
    )
    form = Entities.FORM(form_row)
    fields = form.properties.filters.fields
    assert "sku" in fields
    assert fields["sku"].field_options is FilterOptions.LIST.value
    assert "qty" in fields

    # TimeInput condition parses HH:MM cleanly via set_value() matching TimeInput.filter_value.
    time_cond = Condition()
    time_cond.entity = form
    time_cond.field = "start"
    time_cond.set_value(["09:30"], default_comparator="EQUALS")
    assert time_cond.value == datetime.strptime("09:30", "%H:%M").timestamp()

    # Link(out) accepts plain string filter terms without throwing TypeError.
    link_cond = Condition()
    link_cond.entity = form
    link_cond.field = "url"
    link_cond.set_value(["example.com"], default_comparator="CONTAINS")
    assert link_cond.value == "example.com"


def test_delete_collector_cascades_mentions_and_task_references(monkeypatch):
    page_key = _make_key("instances", "page-del")
    page_row = DatastoreEntity(key=page_key)
    page_row.update(type="page", name="Doomed Page", active=True)
    page = Entities.PAGE(page_row)

    marker_key = _make_key("mention_markers", "m-1", parent=page_key)
    surviving_task_key = _make_key("instances", "task-keep")
    surviving_task_row = DatastoreEntity(key=surviving_task_key)
    surviving_task_row.update(
        type="task",
        name="Follow up",
        page=_make_key("instances", "other-page"),
        linked_pages=[page_key],
        assigned_to=page_key,
    )
    surviving_task = Entities.TASK(surviving_task_row)

    monkeypatch.setattr(database_get, "mention_markers", lambda doc: [marker_key] if doc.key == page_key else [])
    monkeypatch.setattr(database_get, "tasks_referencing_page", lambda p: [surviving_task_row] if p.key == page_key else [])
    monkeypatch.setattr(Entities, "fetch", lambda *rows, **_kw: [surviving_task])

    collector = DeleteCollector(Entities)
    collector.document_mentions(page)
    collector.page_task_references(page)

    assert any(item.key == marker_key for item in collector.to_delete)
    assert any(s.entity.key == surviving_task_key for s in collector.survivors)
    assert surviving_task.assigned_to is None
    assert page_key not in (surviving_task.db.get("linked_pages") or [])


def test_link_in_filter_details_resolves_entities():
    from lagniappe.core.entities.condition import Condition

    form_row = DatastoreEntity(key=_make_key("models", "frm-link-in"))
    form_row.update(
        type="form",
        hash="frmlink1",
        name="Link Form",
        form_type="page",
        schema=[
            {"id": "link-in", "type": "link", "location": "in", "title": "Related Page"},
            {"id": "link-out", "type": "link", "location": "out", "title": "External"},
        ],
    )
    form = Entities.FORM(form_row)

    target_row = DatastoreEntity(key=_make_key("instances", "pg-files"))
    target_row.update(type="page", hash="pgfiles1", name="Files", active=True)
    target_page = Entities.PAGE(target_row)

    second_row = DatastoreEntity(key=_make_key("instances", "pg-arch"))
    second_row.update(type="page", hash="pgarch01", name="Architecture", active=True)
    second_page = Entities.PAGE(second_row)

    single = Condition()
    single.entity = form
    single.field = "link-in"
    single.entity_map[target_page.hash] = target_page
    single.set_value([target_page.hash], default_comparator="EQUALS")
    single_details = single.details
    assert single_details["entity"]["name"] == "Files"

    multi = Condition()
    multi.entity = form
    multi.field = "link-in"
    multi.entity_map[target_page.hash] = target_page
    multi.entity_map[second_page.hash] = second_page
    multi.set_value([target_page.hash, second_page.hash], default_comparator="IN")
    multi_details = multi.details
    assert {item["name"] for item in multi_details["or"]} == {"Files", "Architecture"}

    external = Condition()
    external.entity = form
    external.field = "link-out"
    external.set_value(["Alpha Telemetry"], default_comparator="SUBSTRING")
    ext_details = external.details
    assert "entity" not in ext_details
    assert ext_details["value"] == "Alpha Telemetry"


def test_form_submission_transitive_visibility_hides_nested_status_trigger():
    form_row = DatastoreEntity(key=_make_key("models", "frm-cascade"))
    form_row.update(
        type="form",
        hash="frmcasc1",
        name="Cascade Form",
        form_type="task",
        schema=[
            {"id": "a", "type": "checkbox", "title": "Gate A"},
            {
                "id": "b",
                "type": "checkbox",
                "title": "Gate B",
                "visibility": [{"id": "a", "type": "checkbox", "checked": True}],
            },
            {
                "id": "c",
                "type": "checkbox",
                "title": "Gate C",
                "visibility": [{"id": "b", "type": "checkbox", "checked": True}],
            },
            {
                "id": "st",
                "type": "status",
                "status": [{"id": "c", "type": "checkbox", "checked": True, "text": "Escalated"}],
            },
        ],
    )
    form = Entities.FORM(form_row)
    task_row = DatastoreEntity(key=_make_key("instances", "tsk-cascade"))
    task_row.update(
        type="task",
        hash="tskcasc1",
        name="Cascade Task",
        submission=json.dumps({"a": False, "b": True, "c": True}),
    )
    task = Entities.TASK(task_row)
    task.properties.form._value = form

    assert task.properties.submission.is_visible("a") is True
    assert task.properties.submission.is_visible("b") is False
    assert task.properties.submission.is_visible("c") is False
    assert task.properties.submission.fields["st"].value == []

    task.properties.submission.value = {"a": True, "b": True, "c": True}
    task.properties.submission._fields = None
    assert task.properties.submission.is_visible("c") is True
    assert task.properties.submission.fields["st"].value == ["Escalated"]


def test_export_document_html_inlines_owned_images_as_data_uris():
    from types import SimpleNamespace
    from lagniappe.core.tools.exports import export_document_html, export_document_markdown

    png_bytes = b"\x89PNG\r\n\x1a\nfake-png-payload"
    page_row = DatastoreEntity(key=_make_key("instances", "pg-inline-img"))
    page_row.update(
        type="page",
        hash="pginlimg",
        name="Pump Schematic",
        assets=json.dumps({"image_demo": {"type": "image", "path": "demo/image_demo.png"}}),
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
    page.get_asset = lambda name: doc_asset if name == "document" else (img_asset if name == "image_demo" else None)  # type: ignore[method-assign]
    page.properties.document._source_html = (
        f'<figure data-type="image"><img src="{img_url}" alt="Schematic"><figcaption>Pump A</figcaption></figure>'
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
