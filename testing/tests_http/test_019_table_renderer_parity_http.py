"""Parity and contract tests for the direct Python table row renderer."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
import json
from pathlib import Path
from types import SimpleNamespace

from bs4 import BeautifulSoup
from flask_login import login_user
from google.cloud.datastore import Entity as DsEntity, Key
import pytest

from lagniappe.core.entities import Entities
from lagniappe.core.properties.schema import SCHEMA_FORMAT_VERSION
from lagniappe.web import app, responses
from lagniappe.web.table_renderer import render_table_rows, render_table_rows_batch


pytestmark = pytest.mark.http


class _NormalizedDOM(HTMLParser):
    """Canonicalize HTML tree, normalizing whitespace and JSON data-* attrs."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.events: list[tuple[object, ...]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        normalized: list[tuple[str, object]] = []
        for name, value in sorted(attrs):
            if name in ("data-sort-value", "data-edit-value") and value is not None:
                normalized.append((name, json.loads(value)))
            else:
                normalized.append((name, value))
        self.events.append(("start", tag, tuple(normalized)))

    def handle_endtag(self, tag: str) -> None:
        self.events.append(("end", tag))

    def handle_data(self, data: str) -> None:
        stripped = " ".join(data.split())
        if stripped:
            self.events.append(("text", stripped))


def _canonical_dom(html: str) -> list[tuple[object, ...]]:
    parser = _NormalizedDOM()
    parser.feed(html)
    parser.close()
    return parser.events


def _render_jinja_fallback_rows(entities: list, parent: object, *, card: bool = False) -> str:
    """Render via table.html::rows Jinja macro without the Python fast path."""
    saved = app.jinja_env.globals.pop("render_table_rows", None)
    try:
        tpl = app.jinja_env.get_template("table.html")
        return str(tpl.module.rows(entities, parent, card=card))
    finally:
        if saved is not None:
            app.jinja_env.globals["render_table_rows"] = saved


def _render_jinja_fallback_row(entity: object, parent: object) -> str:
    tpl = app.jinja_env.get_template("table.html")
    return str(tpl.module.row(entity, parent))


def _row(kind: str, entity_type: str, item_id: int, **fields: object) -> DsEntity:
    rec = DsEntity(key=Key(kind, item_id, project="offline"))
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    rec.update(
        type=entity_type,
        hash=f"{entity_type}{item_id:08x}",
        name=fields.pop("name", f"{entity_type}-{item_id}"),
        active=True,
        created=now,
        modified=fields.pop("modified", now),
        requires=fields.pop("requires", ["models"]),
        **fields,
    )
    return rec


FULL_SCHEMA = [
    {"id": "name", "type": "input", "input": "text", "title": "Name"},
    {"id": "description", "type": "textarea", "title": "Description"},
    {"id": "f-text", "type": "input", "input": "text", "title": "Director"},
    {"id": "f-num", "type": "input", "input": "number", "title": "Year"},
    {"id": "f-area", "type": "textarea", "title": "Notes"},
    {"id": "f-check", "type": "checkbox", "title": "Watched"},
    {
        "id": "f-select",
        "type": "select",
        "multiple": True,
        "title": "Genre",
        "options": [
            {"value": "g1", "label": "Sci-Fi"},
            {"value": "g2", "label": "Drama"},
        ],
    },
    {
        "id": "f-radio",
        "type": "radio",
        "title": "Rating",
        "options": [
            {"value": "r1", "label": "Great"},
            {"value": "r2", "label": "Good"},
        ],
    },
    {"id": "f-link-out", "type": "link", "location": "out", "title": "Trailer"},
    {"id": "f-link-in", "type": "link", "location": "in", "title": "Related"},
    {"id": "f-email", "type": "input", "input": "email", "title": "Contact"},
    {"id": "f-tel", "type": "input", "input": "tel", "title": "Phone"},
    {"id": "f-date", "type": "input", "input": "date", "title": "Released"},
    {"id": "f-time", "type": "input", "input": "time", "title": "Showtime"},
    {
        "id": "f-table",
        "type": "table",
        "title": "Cast",
        "columns": [
            {"id": "c-actor", "type": "input", "input": "text", "title": "Actor"},
        ],
    },
]


def _build_category_fixture(*, admin: bool):
    user = Entities.USER(
        _row(
            "users",
            "user",
            1,
            name="Tester",
            email="tester@example.test",
            admin=admin,
            owner=admin,
        )
    )
    if not admin:
        user.permissions = {"models": "VIEW", "forms": "VIEW", "pages": "VIEW"}

    form = Entities.FORM(
        _row(
            "models",
            "form",
            10,
            name="Movie & Film",
            form_type="page",
            schema=json.dumps(FULL_SCHEMA),
            schema_format=SCHEMA_FORMAT_VERSION,
            generation=2,
            version="v2",
        )
    )
    category = Entities.CATEGORY(
        _row("models", "category", 20, name="Movies", form=form.key, forms=[])
    )
    category.properties.form.attach({form.key: form})
    category.properties.forms.attach({})

    key_map = {category.key: category, form.key: form}
    linked_page_ref = {
        "id": category.urlsafe_key,
        "kind": "category",
        "name": "Related <Cat>",
        "hash": category.hash,
    }
    full_sub = {
        "f-text": "The Director <One>",
        "f-num": 1999,
        "f-area": "Multi-line & escaped 'notes'",
        "f-check": True,
        "f-select": ["g1", "g2"],
        "f-radio": "r1",
        "f-link-out": {"url": "https://example.test/v?a=1&b=2", "title": "Watch & Play"},
        "f-link-in": linked_page_ref,
        "f-email": "studio@example.test",
        "f-tel": "+15551234567",
        "f-date": "2026-06-15T12:00:00+00:00",
        "f-time": "19:30",
        "f-table": {"rows": [{"c-actor": "Actor A"}, {"c-actor": "Actor B"}]},
    }
    sparse_sub = {
        "f-check": False,
        "f-num": 0,
    }
    p1 = Entities.PAGE(
        _row(
            "instances",
            "page",
            101,
            name="The <Matrix> & 'Friends'",
            description="Classic sci-fi",
            model=category.key,
            categories=[category.key],
            form=form.key,
            submission=json.dumps(full_sub),
            generation=2,
            requires=["models", category.hash],
            assets=json.dumps(
                {"image": {"type": "image", "visibility": "private", "path": "p101_image.webp"}}
            ),
        )
    )
    p2 = Entities.PAGE(
        _row(
            "instances",
            "page",
            102,
            name="Sparse Movie",
            model=category.key,
            categories=[category.key],
            form=form.key,
            submission=json.dumps(sparse_sub),
            generation=2,
            requires=["models", category.hash],
        )
    )
    p3 = Entities.PAGE(
        _row(
            "instances",
            "page",
            103,
            name="No Form Page",
            model=category.key,
            categories=[category.key],
            requires=["models", category.hash],
        )
    )
    for page in (p1, p2, p3):
        page.properties.model.attach(key_map)
        page.properties.categories.attach(key_map)
        page.properties.form.attach(key_map)
        page.properties.groups.attach({})
        page.properties.user.attach({})
        page.properties.files.attach({})

    return user, category, [p1, p2, p3]


@pytest.mark.parametrize("admin", [False, True], ids=["readonly", "admin"])
@pytest.mark.parametrize("embedded", [False, True], ids=["index", "embedded"])
def test_category_pages_python_renderer_matches_jinja_macros(admin, embedded):
    user, category, pages = _build_category_fixture(admin=admin)
    with app.test_request_context(f"/categories/{category.urlsafe_key}/rows"):
        login_user(user)
        idx = category.index(user=user)
        idx.table.embedded = embedded
        parent = SimpleNamespace(
            table=idx.table,
            is_filter=False,
            route=idx.route,
            lazy_pagination=True,
            append=f"/categories/{category.urlsafe_key}/rows?cursor=next" if not embedded else None,
        )

        # Render fresh copies for Jinja vs Python so in-memory caches cannot cross-contaminate.
        _, _, fresh_pages = _build_category_fixture(admin=admin)
        python_html = str(render_table_rows(pages, parent))
        jinja_html = _render_jinja_fallback_rows(fresh_pages, parent)

        assert _canonical_dom(python_html) == _canonical_dom(jinja_html)
        if not embedded:
            assert 'data-lazy="true"' in python_html

        # Verify single delete button contract: never inside td[data-column="name"].
        if admin and not embedded:
            assert python_html.count("lp-delete") == len(pages)
        else:
            assert "lp-delete" not in python_html


# @template table.html::table
def test_sorting_fixture_matches_rendered_columns_and_serialized_values():
    """Keep the JS sorter's input in sync with the real table template and rows."""
    user, category, _ = _build_category_fixture(admin=False)
    form = category.form
    pages = []
    for offset, (name, number, time) in enumerate(
        [
            ("morning", 10, "09:15"),
            ("blank", None, None),
            ("evening", 0, "23:45"),
            ("midnight", 2, "00:00"),
        ]
    ):
        page = Entities.PAGE(
            _row(
                "instances",
                "page",
                200 + offset,
                name=name,
                model=category.key,
                categories=[category.key],
                form=form.key,
                generation=2,
                submission=json.dumps({"f-num": number, "f-time": time}),
            )
        )
        for prop in ("model", "categories", "form", "groups", "user", "files"):
            page.properties.get(prop).attach({category.key: category, form.key: form})
        pages.append(page)

    with app.test_request_context(f"/categories/{category.urlsafe_key}/rows"):
        login_user(user)
        index = category.index(user=user)
        parent = SimpleNamespace(
            table=index.table, is_filter=False, route=index.route, append=None
        )
        template = app.jinja_env.get_template("table.html")
        rendered = BeautifulSoup(
            str(template.module.table(pages, parent)), "html.parser"
        )

    # Project only the attributes consumed by TableSorting. Keep raw JSON strings
    # so that a missing attribute, a quoted number and a numeric zero stay distinct.
    fixture = Path(__file__).parents[1] / "fixtures" / "table_sort_rows.html"
    expected = BeautifulSoup(fixture.read_text(encoding="utf-8"), "html.parser")
    columns = ("f-num", "f-time")

    def attributes(table, selector, attribute):
        return [
            (cell["data-column"], cell.get(attribute))
            for cell in table.select(selector)
            if cell.get("data-column") in columns
        ]

    assert attributes(rendered, "th", "data-ordering") == attributes(
        expected, "th", "data-ordering"
    )
    names = {page.urlsafe_key: page.name for page in pages}
    assert [
        (names[row["data-key"]], attributes(row, "td", "data-sort-value"))
        for row in rendered.select("tbody tr[data-key]")
    ] == [
        (row["data-key"], attributes(row, "td", "data-sort-value"))
        for row in expected.select("tbody tr[data-key]")
    ]


def test_empty_card_filter_and_batch_row_parity():
    user, category, pages = _build_category_fixture(admin=True)
    with app.test_request_context(f"/categories/{category.urlsafe_key}/rows"):
        login_user(user)
        idx = category.index(user=user)

        for is_filter, card in ((False, False), (False, True), (True, False)):
            parent = SimpleNamespace(
                table=idx.table,
                is_filter=is_filter,
                route=idx.route,
                append=None,
            )
            assert _canonical_dom(str(render_table_rows([], parent, card=card))) == (
                _canonical_dom(_render_jinja_fallback_rows([], parent, card=card))
            )

        parent = SimpleNamespace(table=idx.table, is_filter=False, route=idx.route, append=None)
        batch = render_table_rows_batch(pages, parent)
        _, _, fresh_pages = _build_category_fixture(admin=True)
        for py_row, page in zip(batch, fresh_pages, strict=True):
            assert _canonical_dom(py_row) == _canonical_dom(
                _render_jinja_fallback_row(page, parent)
            )


def test_tasks_and_users_python_renderer_matches_jinja_macros():
    now = datetime.now(UTC)
    admin_page = Entities.PAGE(_row("instances", "page", 200, name="Admin"))
    admin = Entities.USER(
        _row(
            "users",
            "user",
            1,
            name="Admin",
            email="admin@example.test",
            page=admin_page.key,
            admin=True,
            owner=True,
        )
    )
    admin.properties.page.attach({admin_page.key: admin_page})
    user_page = Entities.PAGE(_row("instances", "page", 201, name="Alice User"))
    member = Entities.USER(
        _row(
            "users",
            "user",
            2,
            name="Alice User",
            email="alice@example.test",
            page=user_page.key,
            is_public=False,
        )
    )
    member.properties.page.attach({user_page.key: user_page})
    member.properties.groups.attach({})

    project = Entities.PROJECT(_row("models", "project", 30, name="Alpha Project"))
    model_task = Entities.MODEL_TASK(
        _row("models", "model", 31, name="Review Step", project=project.key)
    )
    model_task.properties.project.attach({project.key: project})
    task_page = Entities.PAGE(_row("instances", "page", 202, name="Target Page"))
    t_past = Entities.TASK(
        _row(
            "instances",
            "task",
            301,
            name="Overdue Task",
            page=task_page.key,
            project=project.key,
            model=model_task.key,
            due_date=now - timedelta(days=2),
            completed=False,
        )
    )
    t_future = Entities.TASK(
        _row(
            "instances",
            "task",
            302,
            name="Upcoming Task",
            page=task_page.key,
            project=project.key,
            model=model_task.key,
            due_date=now + timedelta(days=2),
            completed=True,
        )
    )
    tmap = {task_page.key: task_page, project.key: project, model_task.key: model_task}
    for task in (t_past, t_future):
        task.properties.page.attach(tmap)
        task.properties.project.attach(tmap)
        task.properties.model.attach(tmap)
        task.properties.form.attach({})
        task.properties.categories.attach({})
        task.properties.groups.attach({})
        task.properties.assigned_to.attach({})
        task.properties.assigned_by.attach({})
        task.properties.completed_by.attach({})
        task.properties.linked_pages.attach({})
        task.properties.files.attach({})

    with app.test_request_context("/tasks/rows"):
        login_user(admin)
        task_index = Entities.TASK_INDEX(user=admin) if hasattr(Entities, "TASK_INDEX") else None
        if task_index is None:
            from lagniappe.core.entities.index import TaskIndex, UserIndex

            task_index = TaskIndex(user=admin)
            user_index = UserIndex(user=admin)
        else:
            from lagniappe.core.entities.index import UserIndex

            user_index = UserIndex(user=admin)

        task_parent = SimpleNamespace(
            table=task_index.table, is_filter=False, route="/tasks/rows", append=None
        )
        assert _canonical_dom(str(render_table_rows([t_past, t_future], task_parent))) == (
            _canonical_dom(_render_jinja_fallback_rows([t_past, t_future], task_parent))
        )

        user_parent = SimpleNamespace(
            table=user_index.table, is_filter=False, route="/users/rows", append=None
        )
        assert _canonical_dom(str(render_table_rows([member], user_parent))) == (
            _canonical_dom(_render_jinja_fallback_rows([member], user_parent))
        )

        # responses.rows wraps in <table>...</table>
        wrapped, status = responses.rows([t_past], task_parent)
        assert status == 200
        assert wrapped.startswith("<table><tbody ")
        assert wrapped.endswith("</tbody></table>")


def test_pagination_options_default_and_clamping():
    from lagniappe.web.pagination import DEFAULT_LIMIT, MAX_LIMIT, pagination_options

    with app.test_request_context("/categories/k/rows"):
        assert pagination_options() == {"cursor": None, "limit": DEFAULT_LIMIT}
        assert pagination_options(default_limit=None) == {"cursor": None}

    with app.test_request_context("/categories/k/rows?cursor=abc&limit=50"):
        assert pagination_options(default_limit=None) == {
            "cursor": "abc",
            "limit": 50,
        }

    with app.test_request_context("/categories/k/rows?cursor=abc&limit=9999"):
        assert pagination_options(default_limit=None) == {
            "cursor": "abc",
            "limit": MAX_LIMIT,
        }

    with app.test_request_context("/categories/k/rows?cursor=abc&limit=-5"):
        assert pagination_options(default_limit=None) == {"cursor": "abc"}


def test_table_renderer_escapes_untrusted_html_identically_to_jinja():
    user, category, pages = _build_category_fixture(admin=True)
    payload = "<script>alert('x')</script>\"&'"
    pages[0].db["name"] = payload
    pages[0].db["description"] = payload
    pages[0].db["submission"] = {
        "director": payload,
        "notes": payload,
        "homepage": f"https://example.com/?q={payload}",
        "contact": f"{payload}@example.com",
    }

    with app.test_request_context(f"/categories/{category.urlsafe_key}/rows"):
        login_user(user)
        idx = category.index(user=user)
        parent = SimpleNamespace(
            table=idx.table, is_filter=False, route=idx.route, append=None
        )
        python_html = str(render_table_rows([pages[0]], parent))

        _, _, fresh_pages = _build_category_fixture(admin=True)
        fresh_pages[0].db["name"] = payload
        fresh_pages[0].db["description"] = payload
        fresh_pages[0].db["submission"] = dict(pages[0].db["submission"])
        jinja_html = _render_jinja_fallback_rows([fresh_pages[0]], parent)

        assert "<script>" not in python_html
        assert _canonical_dom(python_html) == _canonical_dom(jinja_html)


@pytest.mark.parametrize(
    ("is_filter", "card", "expect_prefetch"),
    [
        (False, False, True),
        (True, False, False),
        (False, True, False),
    ],
    ids=["index-prefetch", "filter-no-prefetch", "card-no-prefetch"],
)
def test_undefined_entities_preserves_lp_prefetch_parity(
    is_filter, card, expect_prefetch
):
    from jinja2 import Undefined

    user, category, _ = _build_category_fixture(admin=True)
    with app.test_request_context("/tasks/"):
        login_user(user)
        idx = category.index(user=user)
        parent = SimpleNamespace(
            table=idx.table,
            is_filter=is_filter,
            route="/tasks/rows",
            append=None,
        )

        # Direct call with jinja2.Undefined matches Jinja fallback identically.
        undef = Undefined(name="tasks")
        python_html = str(render_table_rows(undef, parent, card=card))
        jinja_html = _render_jinja_fallback_rows(undef, parent, card=card)
        assert _canonical_dom(python_html) == _canonical_dom(jinja_html)
        assert ("lp-prefetch" in python_html) is expect_prefetch

        # Full template macro invocation where `tasks` is omitted from context
        # (how tasks/index.html, forms/index.html, and users/index.html render).
        tpl = app.jinja_env.from_string(
            "{% from 'table.html' import table %}{{ table(tasks, parent, card=card) }}"
        )
        rendered_table = tpl.render(parent=parent, card=card)
        tbody_fragment = rendered_table[rendered_table.index("<tbody") :]
        assert ("lp-prefetch" in tbody_fragment) is expect_prefetch

        # Explicit empty list or None must not emit lp-prefetch.
        assert "lp-prefetch" not in str(render_table_rows([], parent, card=card))
        assert "lp-prefetch" not in str(render_table_rows(None, parent, card=card))


def test_format_field_value_emits_field_kind_parity_for_links_iterables_and_fallbacks():
    """WB-BUG-1: _format_field_value must read field_obj.kind, not dataclasses.field."""
    from lagniappe.web.table_renderer import _ColumnSpec, _TableRenderContext

    user, category, pages = _build_category_fixture(admin=True)
    page = pages[0]

    class _FallbackValue:
        def __str__(self) -> str:
            return "Fallback Label"

    cases = [
        (
            "link",
            SimpleNamespace(
                id="ext-link",
                kind="page",
                icon="link",
                is_entity_valued=False,
                column_value={"url": "https://example.com/docs", "title": "Docs"},
            ),
            'data-kind="page"',
        ),
        (
            "iterable",
            SimpleNamespace(
                id="tags",
                kind="form",
                icon="",
                is_entity_valued=False,
                column_value=["Alpha", "Beta"],
            ),
            'data-kind="form"',
        ),
        (
            "fallback",
            SimpleNamespace(
                id="custom-obj",
                kind="task",
                icon="",
                is_entity_valued=False,
                column_value=_FallbackValue(),
            ),
            'data-kind="task"',
        ),
    ]

    with app.test_request_context(f"/categories/{category.urlsafe_key}/rows"):
        login_user(user)
        idx = category.index(user=user)
        parent = SimpleNamespace(
            table=idx.table, is_filter=False, route=idx.route, append=None
        )
        ctx = _TableRenderContext(parent)
        cell_tpl = app.jinja_env.get_template("cell.html")

        for label, field_obj, expected_kind_attr in cases:
            col = _ColumnSpec(
                field_id=field_obj.id,
                label_escaped=label.title(),
                icon=field_obj.icon,
                is_compact=False,
                is_textarea=False,
                is_exists_ordering=False,
                link=False,
                parent=False,
                col_obj=SimpleNamespace(link=False, parent=False),
            )
            python_html = ctx._format_field_value(field_obj, page, col, False)
            jinja_html = str(
                cell_tpl.module.format_table_cell(field_obj, page, col, parent)
            )
            assert expected_kind_attr in python_html, f"{label}: missing {expected_kind_attr}"
            assert _canonical_dom(python_html) == _canonical_dom(jinja_html), label


@pytest.mark.http
def test_cell_response_emits_sort_value_header():
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.properties.form_inputs import EmailInput, TimeInput
    from lagniappe.web import responses

    page_row = DatastoreEntity(
        key=Key("instances", "p-cell", project="test-table-parity")
    )
    page_row.update(type="page", name="Cell Page")
    page = Entities.PAGE(page_row)
    email_field = EmailInput({"id": "email", "label": "Email"}, entity=page)
    email_field.value = "ada@example.com"

    with app.test_request_context():
        resp = responses.cell(email_field, page)
        assert resp.status_code == 200
        assert resp.headers.get("X-Lagniappe-Sort-Value") == '"ada@example.com"'

        time_field = TimeInput({"id": "time", "label": "Time"}, entity=page)
        time_field.validate_submission("14:30")
        time_resp = responses.cell(time_field, page)
        assert time_resp.status_code == 200
        assert (
            time_resp.headers.get("X-Lagniappe-Sort-Value") == '"1900-01-01T14:30:00"'
        )
        assert "02:30 PM" in time_resp.get_data(as_text=True)


@pytest.mark.http
def test_signature_thumbnail_trims_transparent_whitespace_and_cell_parity(
    monkeypatch, http_client
):
    from io import BytesIO
    from flask import get_template_attribute
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from PIL import Image, ImageDraw
    from lagniappe.core.definitions.asset import ImageAsset
    from lagniappe.web import auth, table_renderer
    from lagniappe.web.routes.assets import main as assets_main

    # Wide transparent signature canvas with strokes only in the left corner.
    canvas = Image.new("RGBA", (600, 160), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.line([(24, 40), (144, 96)], fill=(0, 0, 0, 255), width=3)
    buf = BytesIO()
    canvas.save(buf, format="PNG")
    sig_bytes = buf.getvalue()

    task_row = DatastoreEntity(
        key=Key("instances", "t-sig", project="test-table-parity")
    )
    task_row.update(
        type="task",
        name="Signed Task",
        hash="sig-task-hash",
        fingerprint="task-v1",
    )
    task = Entities.TASK(task_row)
    task.allowed = lambda *_args, **_kw: True
    actor = SimpleNamespace(
        is_authenticated=True,
        is_public=False,
        hash="viewer-sig",
        fingerprint="user-v1",
        authorization_fingerprint="perm-v1",
    )
    asset = ImageAsset(
        {
            "path": "private/t-sig/sig.png",
            "visibility": "private",
            "content_type": "image/png",
            "large": False,
            "size": len(sig_bytes),
            "generation": "101",
            "fingerprint": "md5-sig-thumb",
        },
        name="signature",
    )
    monkeypatch.setattr(asset, "get", lambda: sig_bytes)
    monkeypatch.setattr(
        task,
        "get_asset",
        lambda name: asset if name.split(".")[0] == "signature" else None,
    )
    monkeypatch.setattr(auth, "_load_request_context", lambda *_a, **_kw: (actor, task))
    monkeypatch.setattr(assets_main, "load_route_entity", lambda entity, **_kw: entity)

    sig_url = f"/assets/{task.urlsafe_key}/signature.png"
    full_resp = http_client.get(sig_url)
    thumb_resp = http_client.get(f"{sig_url}?thumb=signature")
    assert full_resp.status_code == 200
    assert thumb_resp.status_code == 200
    assert thumb_resp.mimetype == "image/webp"
    assert thumb_resp.headers["ETag"] != full_resp.headers["ETag"]
    with Image.open(BytesIO(thumb_resp.data)) as cropped:
        assert cropped.format == "WEBP"
        # Trimmed width is much narrower than the 600px source canvas (approx 150px wide).
        assert cropped.width < 220
        assert cropped.height <= 80

    # Verify cell.html and table_renderer.py emit identical signature preview markup.
    sig_field = SimpleNamespace(
        id="sig-1",
        icon="signature",
        column_value=sig_url,
        is_entity_valued=False,
    )
    col = table_renderer._ColumnSpec(
        field_id="sig-1",
        label_escaped="Signature",
        icon="signature",
        is_compact=False,
        is_textarea=False,
        is_exists_ordering=False,
        link=False,
        parent=False,
        col_obj=SimpleNamespace(link=False, parent=False),
    )
    with app.test_request_context("/"):
        render_cell = get_template_attribute("cell.html", "format_table_cell")
        jinja_html = " ".join(str(render_cell(sig_field, task, None, None)).split())
        parent_stub = SimpleNamespace(
            table=SimpleNamespace(embedded=False, fields={}, kind="task"),
            is_filter=False,
            route="",
            append=None,
        )
        py_html = " ".join(
            table_renderer._TableRenderContext(parent_stub)
            ._format_field_value(sig_field, task, col, False)
            .split()
        )
    assert f'src="{sig_url}?thumb=signature"' in jinja_html
    assert "dark:invert" in jinja_html
    assert jinja_html == py_html

