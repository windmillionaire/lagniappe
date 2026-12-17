"""Offline HTTP contract tests for Wave 1 (3.0.0) cohesion fixes."""

from __future__ import annotations

from types import SimpleNamespace

from flask import session
from flask_wtf.csrf import generate_csrf
from google.cloud.datastore import Entity as DatastoreEntity
from google.cloud.datastore import Key
import pytest

from lagniappe.core.entities import Entities
from lagniappe.core.properties.form_inputs import EmailInput, TimeInput
from lagniappe.core.tools.database import get as database_get
from lagniappe.web import app as flask_app
from lagniappe.web import auth, responses
from lagniappe.web.routes.forms import main as forms_main

pytestmark = pytest.mark.http


def _make_key(kind: str, entity_id: str | int) -> Key:
    return Key(kind, entity_id, project="offline-cohesion-http")


def _make_admin(entity_id: str = "admin-1"):
    row = DatastoreEntity(key=_make_key("users", entity_id))
    row.update(type="user", email="admin@example.invalid", name="Admin", admin=True)
    return Entities.USER(row)


def test_form_restrictions_blocks_when_form_has_public_exposure(
    monkeypatch, authenticated_http_client
):
    form_row = DatastoreEntity(key=_make_key("models", "pub-form"))
    form_row.update(type="form", name="Public Form", form_type="page", schema=[])
    form = Entities.FORM(form_row)
    admin = _make_admin()

    saves = []
    monkeypatch.setattr(Entities, "save", lambda *items, **_kw: saves.extend(items))
    monkeypatch.setattr(
        auth,
        "_load_request_context",
        lambda key=None, **_kw: (admin, form if key == form.urlsafe_key else None),
    )
    monkeypatch.setattr(forms_main, "authenticated_user", lambda: admin)
    monkeypatch.setattr(forms_main, "_form_has_public_exposure", lambda _form: True)

    with flask_app.test_request_context():
        csrf_token = generate_csrf()
        raw_csrf = session["csrf_token"]
    client = authenticated_http_client(admin, session_values={"csrf_token": raw_csrf})

    resp = client.put(
        f"/forms/{form.urlsafe_key}/restrictions",
        data={"admin": "true"},
        headers={"X-CSRFToken": csrf_token},
    )
    assert resp.status_code == 422
    assert "public" in resp.get_data(as_text=True).lower()
    assert saves == []


def test_delete_group_fails_closed_sole_restricted_page_to_admin_only(
    monkeypatch, authenticated_http_client
):
    admin = _make_admin()
    group_key = _make_key("models", "grp-1")
    group_row = DatastoreEntity(key=group_key)
    group_row.update(type="group", name="Field Ops", hash="grp-hash-1")
    group = Entities.GROUP(group_row)

    page_key = _make_key("instances", "page-1")
    page_row = DatastoreEntity(key=page_key)
    page_row.update(
        type="page",
        name="Sensitive Plan",
        groups=[group_key],
        restricted_to=["grp-hash-1"],
    )
    page = Entities.PAGE(page_row)
    page.properties.groups._value = [group]

    deleted = []
    saved = []
    monkeypatch.setattr(
        auth,
        "_load_request_context",
        lambda key=None, **_kw: (admin, group if key == group.urlsafe_key else None),
    )
    monkeypatch.setattr(
        database_get,
        "users",
        lambda **_kw: SimpleNamespace(results=[]),
    )
    monkeypatch.setattr(
        database_get,
        "restricted_by_group",
        lambda *_args, **_kw: [page_row],
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *rows, **_kw: [page] if rows else [],
    )
    monkeypatch.setattr(Entities, "delete", lambda *items, **_kw: deleted.extend(items))
    monkeypatch.setattr(Entities, "save", lambda *items, **_kw: saved.extend(items))

    with flask_app.test_request_context():
        csrf_token = generate_csrf()
        raw_csrf = session["csrf_token"]
    client = authenticated_http_client(admin, session_values={"csrf_token": raw_csrf})

    resp = client.delete(
        f"/users/delete-group/{group.urlsafe_key}",
        headers={"X-CSRFToken": csrf_token},
    )
    assert resp.status_code == 200
    assert group in deleted
    assert page in saved
    assert list(page.properties.groups.value) == []
    assert page.properties.restricted_to.stored == ["admin"]


def test_cell_response_emits_sort_value_header():
    page_row = DatastoreEntity(key=_make_key("instances", "p-cell"))
    page_row.update(type="page", name="Cell Page")
    page = Entities.PAGE(page_row)
    email_field = EmailInput({"id": "email", "label": "Email"}, entity=page)
    email_field.value = "ada@example.com"

    with flask_app.test_request_context():
        resp = responses.cell(email_field, page)
        assert resp.status_code == 200
        assert resp.headers.get("X-Lagniappe-Sort-Value") == '"ada@example.com"'

        time_field = TimeInput({"id": "time", "label": "Time"}, entity=page)
        time_field.validate_submission("14:30")
        time_resp = responses.cell(time_field, page)
        assert time_resp.status_code == 200
        assert time_resp.headers.get("X-Lagniappe-Sort-Value") == '"1900-01-01T14:30:00"'
        assert "02:30 PM" in time_resp.get_data(as_text=True)


def test_signature_thumbnail_trims_transparent_whitespace_and_cell_parity(
    monkeypatch, http_client
):
    from io import BytesIO
    from PIL import Image, ImageDraw
    from flask import get_template_attribute
    from lagniappe.core.definitions.asset import ImageAsset
    from lagniappe.web.routes.assets import main as assets_main
    from lagniappe.web import table_renderer

    # Wide transparent signature canvas with strokes only in the left corner.
    canvas = Image.new("RGBA", (600, 160), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.line([(24, 40), (144, 96)], fill=(0, 0, 0, 255), width=3)
    buf = BytesIO()
    canvas.save(buf, format="PNG")
    sig_bytes = buf.getvalue()

    task_row = DatastoreEntity(key=_make_key("instances", "t-sig"))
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
    with flask_app.test_request_context("/"):
        render_cell = get_template_attribute("cell.html", "format_table_cell")
        jinja_html = " ".join(
            str(render_cell(sig_field, task, None, None)).split()
        )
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


def test_time_and_internal_link_filter_badges_render_cleanly():
    """Time filter float timestamps and Link(in) entity badges render without crashing."""
    from datetime import datetime

    from flask import get_template_attribute
    from lagniappe.core.entities.condition import Condition
    from lagniappe.web.start.formatters import format_time

    ts = datetime.strptime("18:15", "%H:%M").timestamp()
    assert format_time(ts) == "06:15 PM"
    assert format_time(None) == ""
    assert format_time(False) == ""
    assert format_time("07:30") == "07:30"

    form_row = DatastoreEntity(key=_make_key("models", "frm-w1-bdg"))
    form_row.update(
        type="form",
        hash="frmw1bdg",
        name="Badge Form",
        form_type="page",
        schema=[
            {"id": "t1", "type": "input", "input": "time", "title": "Time"},
            {"id": "l1", "type": "link", "location": "in", "title": "Related Page"},
        ],
    )
    form = Entities.FORM(form_row)
    target_row = DatastoreEntity(key=_make_key("instances", "pg-w1-fil1"))
    target_row.update(type="page", hash="pgw1fil1", name="Files", active=True)
    target = Entities.PAGE(target_row)

    time_cond = Condition()
    time_cond.entity = form
    time_cond.field = "t1"
    time_cond.set_value(["18:15"], default_comparator="EQUALS")

    link_cond = Condition()
    link_cond.entity = form
    link_cond.field = "l1"
    link_cond.entity_map[target.hash] = target
    link_cond.set_value([target.hash], default_comparator="EQUALS")

    with flask_app.test_request_context("/"):
        render_badge = get_template_attribute("badge.html", "badge")
        time_html = str(render_badge(time_cond.details))
        link_html = str(render_badge(link_cond.details))

    assert time_cond.value == ts
    assert "06:15 PM" in time_html
    assert "Files" in link_html
    assert target.hash not in link_html


def test_messages_template_aligns_responsive_breakpoints_at_sm():
    """Messages layout uses sm: breakpoints consistently with styles.entity.cards."""
    source = flask_app.jinja_loader.get_source(flask_app.jinja_env, "messages/index.html")[0]
    assert "md:hidden" not in source
    assert "md:block" not in source
    assert "md:inline" not in source
    assert "sm:hidden" in source
    assert "sm:block" in source
    assert "sm:inline" in source
