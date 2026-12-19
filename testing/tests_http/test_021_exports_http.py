"""Offline HTTP route and template tests for in-app CSV and document exports."""

from __future__ import annotations

import csv
from datetime import UTC, datetime
import io
import json
from types import SimpleNamespace

from bs4 import BeautifulSoup
from flask import g, render_template, render_template_string, url_for
from google.cloud import datastore
import pytest

from lagniappe.core.definitions import Action, Restriction
from lagniappe.core.entities import Entities
from lagniappe.core.tools import exports as export_tools
from lagniappe.core.tools.database import get as database_get
from lagniappe.web import app as flask_app
from lagniappe.web import auth as web_auth
from lagniappe.web import deferred_autofill
from lagniappe.web import responses as web_responses
from lagniappe.web.routes.categories import main as category_routes
from lagniappe.web.routes.filters import main as filter_routes
from lagniappe.web.routes.projects import tasks as project_task_routes
from testing.utility.test_entities import TestEntities


pytestmark = pytest.mark.http


def _make_key(kind: str, entity_id: int) -> datastore.Key:
    return datastore.Key(kind, entity_id, project="test-exports-http")


def _make_user(
    *,
    is_admin: bool = False,
    is_demo_guest: bool = False,
    can_view: bool = True,
) -> SimpleNamespace:
    restrictions = SimpleNamespace(
        unrestricted_pages=lambda _cat: Restriction.UNRESTRICTED,
        task=Restriction.UNRESTRICTED,
    )
    user = SimpleNamespace(
        is_authenticated=True,
        is_active=True,
        is_admin=is_admin,
        is_owner=is_admin,
        is_public=False,
        is_demo_guest=is_demo_guest,
        can_publish=False,
        permissions={},
        groups=[],
        timezone="UTC",
        db={"timezone": "UTC"},
        key=_make_key("users", 1),
        page=SimpleNamespace(key=_make_key("instances", 999)),
        authorization_fingerprint="auth-fp",
        properties=SimpleNamespace(restrictions=restrictions),
        access=lambda *_args, **_kwargs: can_view,
        has_permission=lambda *_args, **_kwargs: can_view,
    )
    user._get_current_object = lambda: user
    return user


def _wire_auth(
    monkeypatch: pytest.MonkeyPatch,
    *,
    user: SimpleNamespace,
    entity_map: dict[str, object],
) -> None:
    monkeypatch.setattr(web_auth, "current_user", user)
    monkeypatch.setattr(category_routes, "current_user", user)
    monkeypatch.setattr(project_task_routes, "current_user", user)
    monkeypatch.setattr(filter_routes, "current_user", user)
    monkeypatch.setattr(
        web_auth,
        "_load_request_context",
        lambda key=None, **_kwargs: (
            user,
            entity_map.get(str(key)) if key is not None else None,
        ),
    )


def _parse_csv(body: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(body.decode("utf-8"))))


def test_category_export_csv_route_enforces_permissions_and_headers(
    monkeypatch: pytest.MonkeyPatch,
):
    TestEntities.initialize(Entities)
    user = _make_user()

    form = TestEntities.get("FORM", {"name": "Recipe"})
    form._key = _make_key("models", 10)
    form.db["hash"] = "recipeform"
    form.form_type = "page"
    form.schema = [{"id": "prep", "type": "input", "input": "text", "title": "Prep Time"}]
    form.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    category = TestEntities.get("CATEGORY", {"name": "Recipes"})
    category._key = _make_key("models", 1)
    category.properties.form._value = form
    category.properties.forms._value = [form]
    category.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    visible_page = TestEntities.get("PAGE", {"name": "Gumbo"})
    visible_page._key = _make_key("instances", 101)
    visible_page.description = "Dark roux"
    visible_page.properties.form._value = form
    visible_page.db["submission"] = {"prep": "=45m"}
    visible_page.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    private_page = TestEntities.get("PAGE", {"name": "Secret Recipe"})
    private_page._key = _make_key("instances", 102)
    private_page.allowed = lambda action, user=None: False  # type: ignore[method-assign]

    monkeypatch.setattr(
        database_get,
        "pages",
        lambda *_args, **_kwargs: SimpleNamespace(
            results=[visible_page.key, private_page.key],
            next_cursor=None,
        ),
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *keys, **_kwargs: [visible_page, private_page],
    )
    _wire_auth(monkeypatch, user=user, entity_map={category.urlsafe_key: category})

    with flask_app.test_client() as client:
        response = client.get(f"/categories/{category.urlsafe_key}/export.csv")
        assert response.status_code == 200
        assert response.headers["Content-Type"] == "text/csv; charset=utf-8"
        assert response.headers["Content-Disposition"] == 'attachment; filename="recipes.csv"'
        assert response.headers["Cache-Control"] == "no-store"
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["X-Lagniappe-Export-Row-Count"] == "1"
        assert response.headers["X-Lagniappe-Export-Truncated"] == "false"

        rows = _parse_csv(response.data)
        assert rows[0] == ["Name", "Description", "Prep Time", "Created", "Modified"]
        assert rows[1][0] == "Gumbo"
        assert rows[1][2] == "'=45m"
        assert b"Secret Recipe" not in response.data

        category.allowed = lambda action, user=None: False  # type: ignore[method-assign]
        denied = client.get(f"/categories/{category.urlsafe_key}/export.csv")
        assert denied.status_code == 403


def test_project_export_csv_route_supports_full_and_model_scoped_exports(
    monkeypatch: pytest.MonkeyPatch,
):
    TestEntities.initialize(Entities)
    user = _make_user()

    project = TestEntities.get("PROJECT", {"name": "Home Maintenance"})
    project._key = _make_key("models", 2)
    project.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    model_a = Entities.MODEL_TASK(testing=True)
    model_a._key = _make_key("models", 21)
    model_a.db["name"] = "Filter Change"
    model_a.properties.project._value = project
    model_a.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    model_b = Entities.MODEL_TASK(testing=True)
    model_b._key = _make_key("models", 22)
    model_b.db["name"] = "Roof Check"
    model_b.properties.project._value = project
    model_b.allowed = lambda action, user=None: True  # type: ignore[method-assign]
    project.properties.model_tasks._value = [model_a, model_b]

    page = TestEntities.get("PAGE", {"name": "Main House"})
    page._key = _make_key("instances", 201)
    page.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    task_a = TestEntities.get("TASK", {"name": "Swap HVAC Filter"})
    task_a._key = _make_key("instances", 301)
    task_a.db["active"] = True
    task_a.db["completed"] = True
    task_a.db["completed_on"] = datetime(2026, 6, 1, tzinfo=UTC)
    task_a.properties.page._value = page
    task_a.properties.model._value = model_a
    task_a.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    task_b = TestEntities.get("TASK", {"name": "Inspect Shingles"})
    task_b._key = _make_key("instances", 302)
    task_b.db["active"] = True
    task_b.db["completed"] = False
    task_b.properties.page._value = page
    task_b.properties.model._value = model_b
    task_b.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    class _FakeQuery:
        def __init__(self, _kind):
            pass

        def filter(self, _f):
            return self

        def order(self, _field):
            return self

        def limit(self, _n):
            return self

        def cursor(self, _c):
            return self

        def fetch(self):
            return SimpleNamespace(results=[task_a.key, task_b.key], next_cursor=None)

    monkeypatch.setattr(export_tools, "Query", _FakeQuery)
    monkeypatch.setattr(Entities, "fetch", lambda *keys, **_kwargs: [task_a, task_b])
    monkeypatch.setattr(
        project_task_routes,
        "_project_model",
        lambda _proj, key, **_kwargs: model_a if key == model_a.urlsafe_key else None,
    )
    _wire_auth(monkeypatch, user=user, entity_map={project.urlsafe_key: project})

    with flask_app.test_client() as client:
        all_resp = client.get(f"/projects/{project.urlsafe_key}/export.csv")
        assert all_resp.status_code == 200
        assert (
            all_resp.headers["Content-Disposition"]
            == 'attachment; filename="home-maintenance.csv"'
        )
        assert all_resp.headers["X-Lagniappe-Export-Row-Count"] == "2"

        model_resp = client.get(
            f"/projects/{project.urlsafe_key}/export.csv?model={model_a.urlsafe_key}&completed=true"
        )
        assert model_resp.status_code == 200
        assert (
            model_resp.headers["Content-Disposition"]
            == 'attachment; filename="home-maintenance-filter-change.csv"'
        )
        rows = _parse_csv(model_resp.data)
        assert len(rows) == 2
        assert rows[1][1] == "Swap HVAC Filter"
        assert rows[1][2] == "Completed"

        bad_completed = client.get(
            f"/projects/{project.urlsafe_key}/export.csv?completed=maybe"
        )
        assert bad_completed.status_code == 400

        missing_model = client.get(
            f"/projects/{project.urlsafe_key}/export.csv?model=nonexistent"
        )
        assert missing_model.status_code == 404


def test_saved_and_live_filter_export_csv_routes(monkeypatch: pytest.MonkeyPatch):
    TestEntities.initialize(Entities)
    user = _make_user()

    category = TestEntities.get("CATEGORY", {"name": "Plants"})
    category._key = _make_key("models", 5)
    category.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    visible_page = TestEntities.get("PAGE", {"name": "Fern"})
    visible_page._key = _make_key("instances", 501)
    visible_page.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    hidden_page = TestEntities.get("PAGE", {"name": "Hidden Orchid"})
    hidden_page._key = _make_key("instances", 502)
    hidden_page.allowed = lambda action, user=None: False  # type: ignore[method-assign]

    saved_filter = Entities.FILTER(testing=True)
    saved_filter._key = _make_key("filters", 51)
    saved_filter.db["name"] = "Green"
    saved_filter.properties.parent._value = category
    saved_filter.allowed = lambda action, user=None: True  # type: ignore[method-assign]
    fake_compiled = SimpleNamespace(definitions=[], related=[])
    saved_filter.compile = lambda _viewer=None: fake_compiled  # type: ignore[method-assign]

    class _FakeFilterCache:
        def __init__(self, _parent):
            pass

        def update(self, queue=True):
            return None

        def query(self, _compiled):
            return [visible_page, hidden_page]

    monkeypatch.setattr(filter_routes, "FilterCache", _FakeFilterCache)
    monkeypatch.setattr(
        filter_routes,
        "_compiled_from_request",
        lambda _entity: fake_compiled,
    )
    monkeypatch.setattr(Entities, "fetch", lambda *items, **_kwargs: list(items))
    _wire_auth(
        monkeypatch,
        user=user,
        entity_map={
            saved_filter.urlsafe_key: saved_filter,
            category.urlsafe_key: category,
        },
    )

    with flask_app.test_client() as client:
        saved_resp = client.get(f"/filters/{saved_filter.urlsafe_key}/export.csv")
        assert saved_resp.status_code == 200
        assert (
            saved_resp.headers["Content-Disposition"]
            == 'attachment; filename="plants-filtered.csv"'
        )
        assert b"Fern" in saved_resp.data
        assert b"Hidden Orchid" not in saved_resp.data

        contract = json.dumps({"version": 1, "conditions": []})
        live_resp = client.get(
            f"/filters/{category.urlsafe_key}/test/export.csv",
            query_string={"contract": contract},
        )
        assert live_resp.status_code == 200
        assert b"Fern" in live_resp.data
        assert b"Hidden Orchid" not in live_resp.data


def test_page_and_project_document_export_routes(monkeypatch: pytest.MonkeyPatch):
    TestEntities.initialize(Entities)
    user = _make_user()

    page = TestEntities.get("PAGE", {"name": "Runbook"})
    page._key = _make_key("instances", 601)
    page.allowed = lambda action, user=None: True  # type: ignore[method-assign]
    page.get_asset = lambda name: SimpleNamespace(name=name, fingerprint="doc-fp") if name == "document" else None  # type: ignore[method-assign]
    page.properties.document._source_html = "<h2>Steps</h2><p>Check gauges.</p>"

    empty_page = TestEntities.get("PAGE", {"name": "No Doc"})
    empty_page._key = _make_key("instances", 602)
    empty_page.allowed = lambda action, user=None: True  # type: ignore[method-assign]
    empty_page.get_asset = lambda _name: None  # type: ignore[method-assign]

    project = TestEntities.get("PROJECT", {"name": "Release Plan"})
    project._key = _make_key("models", 603)
    project.allowed = lambda action, user=None: True  # type: ignore[method-assign]
    project.get_asset = lambda name: SimpleNamespace(name=name, fingerprint="doc-fp") if name == "document" else None  # type: ignore[method-assign]
    project.properties.document._source_html = "<p>Ship 2.11.0</p>"

    _wire_auth(
        monkeypatch,
        user=user,
        entity_map={
            page.urlsafe_key: page,
            empty_page.urlsafe_key: empty_page,
            project.urlsafe_key: project,
        },
    )

    with flask_app.test_client() as client:
        md_resp = client.get(f"/pages/{page.urlsafe_key}/document/export?format=md")
        assert md_resp.status_code == 200
        assert md_resp.headers["Content-Type"] == "text/markdown; charset=utf-8"
        assert md_resp.headers["Content-Disposition"] == 'attachment; filename="runbook.md"'
        assert md_resp.headers["Cache-Control"] == "no-store"
        assert b"# Runbook" in md_resp.data
        assert b"## Steps" in md_resp.data

        html_resp = client.get(f"/pages/{page.urlsafe_key}/document/export?format=html")
        assert html_resp.status_code == 200
        assert html_resp.headers["Content-Type"] == "text/html; charset=utf-8"
        assert html_resp.headers["Content-Disposition"] == 'attachment; filename="runbook.html"'
        assert b"<!doctype html>" in html_resp.data
        assert b"<h2>Steps</h2>" in html_resp.data

        bad_fmt = client.get(f"/pages/{page.urlsafe_key}/document/export?format=pdf")
        assert bad_fmt.status_code == 400

        missing_doc = client.get(f"/pages/{empty_page.urlsafe_key}/document/export")
        assert missing_doc.status_code == 404

        proj_md = client.get(f"/projects/{project.urlsafe_key}/document/export")
        assert proj_md.status_code == 200
        assert proj_md.headers["Content-Disposition"] == 'attachment; filename="release-plan.md"'
        assert b"Ship 2.11.0" in proj_md.data

        page.allowed = lambda action, user=None: False  # type: ignore[method-assign]
        denied = client.get(f"/pages/{page.urlsafe_key}/document/export")
        assert denied.status_code == 403


def test_export_actions_render_in_menus_and_saved_filter_payload(
    monkeypatch: pytest.MonkeyPatch,
):
    TestEntities.initialize(Entities)
    viewer = _make_user(is_demo_guest=True)

    page = TestEntities.get("PAGE", {"name": "Read Only Doc"})
    page._key = _make_key("instances", 701)
    page.allowed = lambda action, user=None: action is Action.VIEW  # type: ignore[method-assign]
    page.get_asset = lambda name: SimpleNamespace(name=name, fingerprint="doc-fp") if name == "document" else None  # type: ignore[method-assign]
    page.properties.categories._value = []
    page.properties.model._value = SimpleNamespace(name="Notes")

    project = TestEntities.get("PROJECT", {"name": "Read Only Project"})
    project._key = _make_key("models", 702)
    project.allowed = lambda action, user=None: action is Action.VIEW  # type: ignore[method-assign]
    project.get_asset = lambda name: SimpleNamespace(name=name, fingerprint="doc-fp") if name == "document" else None  # type: ignore[method-assign]

    category = TestEntities.get("CATEGORY", {"name": "Catalog"})
    category._key = _make_key("models", 703)
    category.allowed = lambda action, user=None: action in {Action.VIEW, Action.RESTRICTED}  # type: ignore[method-assign]

    saved_filter = Entities.FILTER(testing=True)
    saved_filter._key = _make_key("filters", 704)
    saved_filter.db["name"] = "Saved"
    saved_filter.properties.parent._value = category
    saved_filter.allowed = lambda action, user=None: action is Action.VIEW  # type: ignore[method-assign]
    saved_filter._definitions = []
    saved_filter._conditions = []

    page_without_doc = TestEntities.get("PAGE", {"name": "Read Only Blank"})
    page_without_doc._key = _make_key("instances", 705)
    page_without_doc.allowed = lambda action, user=None: action is Action.VIEW  # type: ignore[method-assign]
    page_without_doc.get_asset = lambda _name: None  # type: ignore[method-assign]
    page_without_doc.properties.categories._value = []
    page_without_doc.properties.model._value = SimpleNamespace(name="Notes")

    with flask_app.test_request_context("/"):
        g._login_user = viewer
        monkeypatch.setattr(web_auth, "current_user", viewer)
        monkeypatch.setattr(deferred_autofill, "authenticated_user", lambda: viewer)
        monkeypatch.setattr(
            deferred_autofill, "form_state", lambda *_args, **_kwargs: None
        )
        monkeypatch.setitem(
            flask_app.jinja_env.globals, "form_state", lambda *_args, **_kwargs: None
        )
        page.properties.document._html = "<p>Read-only body</p>"
        page.properties.files._value = []
        page._tasks = []
        page._completed = []
        page_without_doc.properties.files._value = []
        page_without_doc._tasks = []
        page_without_doc._completed = []
        project.properties.document._html = "<p>Project doc</p>"
        project.properties.model_tasks._value = []

        page_html = render_template("pages/page.html", page=page, is_starred=lambda _e: False)
        assert url_for("pages.export_document", key=page.urlsafe_key, format="md") in page_html
        assert url_for("pages.export_document", key=page.urlsafe_key, format="html") in page_html
        assert "Download document (.md)" in page_html
        assert "Download document (.html)" in page_html

        blank_page_html = render_template(
            "pages/page.html", page=page_without_doc, is_starred=lambda _e: False
        )
        assert "Download document (.md)" not in blank_page_html
        assert "Page actions" not in blank_page_html

        project_html = render_template(
            "projects/project.html",
            project=project,
            tasks_index=None,
            is_starred=lambda _e: False,
        )
        assert url_for("projects.export_csv", key=project.urlsafe_key) in project_html
        assert url_for("projects.export_document", key=project.urlsafe_key, format="md") in project_html
        assert url_for("projects.export_document", key=project.urlsafe_key, format="html") in project_html

        category_html = render_template(
            "categories/index.html",
            index=SimpleNamespace(
                entity=category,
                table=SimpleNamespace(
                    columns=[], fields={}, kind="page", embedded=False, preload={}
                ),
                is_filter=False,
                route="",
                append=None,
                lazy_pagination=False,
            ),
            pages=[],
            is_starred=lambda _e: False,
        )
        assert url_for("categories.export_csv", key=category.urlsafe_key) in category_html
        assert "Export CSV" in category_html
        assert 'data-role="export-filtered-csv"' in category_html

        model_task = Entities.MODEL_TASK(testing=True)
        model_task._key = _make_key("models", 706)
        model_task.db["name"] = "Monthly Check"
        model_task.db["hash"] = "modelhash706"
        model_task.properties.project._value = project
        model_task.allowed = lambda action, user=None: action is Action.VIEW  # type: ignore[method-assign]
        model_html = render_template_string(
            '{% from "projects/model_tasks.html" import model_task with context %}'
            "{{ model_task(t) }}",
            t=model_task,
        )
        export_href = url_for(
            "projects.export_csv", key=project.urlsafe_key, model=model_task.urlsafe_key
        )
        viewer_soup = BeautifulSoup(model_html, "html.parser")
        viewer_menu = viewer_soup.select_one(
            '[data-menu-anchor] > [lp-menu="title"]'
        )
        assert viewer_menu is not None
        viewer_trigger = viewer_menu.select_one('[data-role="menu-trigger"]')
        assert viewer_trigger is not None
        assert viewer_trigger["aria-label"] == "Model task actions"
        viewer_download = viewer_menu.select_one(
            '[data-role="menu-items"] > a[data-menu-item][download]'
        )
        assert viewer_download is not None
        assert viewer_download["href"] == export_href
        viewer_download_label = viewer_download.select_one(":scope > span:last-child")
        assert viewer_download_label is not None
        assert viewer_download_label.get_text(strip=True) == "Export tasks CSV"
        assert viewer_menu.select_one('[data-role="menu-items"] > [lp-delete]') is None
        viewer_nav = viewer_soup.select_one('nav[data-nav="modelhash706"]')
        assert viewer_nav is not None
        assert viewer_nav.get_text(strip=True) == ""
        assert viewer_nav.find_all(["a", "button"]) == []

        model_task.allowed = lambda action, user=None: action in (  # type: ignore[method-assign]
            Action.VIEW,
            Action.EDIT,
            Action.DELETE,
        )
        editable_html = render_template_string(
            '{% from "projects/model_tasks.html" import model_task with context %}'
            "{{ model_task(t) }}",
            t=model_task,
        )
        editable_soup = BeautifulSoup(editable_html, "html.parser")
        editable_menu = editable_soup.select_one(
            '[data-menu-anchor] > [lp-menu="title"]'
        )
        assert editable_menu is not None
        assert editable_menu.select_one(
            f'[data-role="menu-items"] > a[data-menu-item][href="{export_href}"]'
        ) is not None
        editable_delete = editable_menu.select_one(
            '[data-role="menu-items"] > button[data-menu-item][lp-control="delete"][lp-delete]'
        )
        assert editable_delete is not None
        editable_delete_label = editable_delete.select_one(":scope > span:last-child")
        assert editable_delete_label is not None
        assert editable_delete_label.get_text(strip=True) == "Delete"
        editable_nav = editable_soup.select_one('nav[data-nav="modelhash706"]')
        assert editable_nav is not None
        assert len(editable_nav.select('button[data-role="move-model"]')) == 2
        assert editable_nav.select("a[download], [lp-delete]") == []

        serialized = web_responses._serialize_bar_filter(saved_filter)
        assert serialized["export_url"] == url_for(
            "filters.export_csv", key=saved_filter.urlsafe_key
        )


@pytest.mark.http
def test_ingress_template_supports_projects_models_and_create_editors(
    monkeypatch, authenticated_http_client
):
    from datetime import UTC, datetime
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities.form import Form
    from lagniappe.core.entities.model_task import ModelTask
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.project import Project
    from lagniappe.core.entities.user import User

    def _make_key(kind: str, ident: str) -> Key:
        return Key(kind, ident, project="test-exports-http")

    page_row = DatastoreEntity(_make_key("instances", "up-60"))
    page_row.update(
        {"type": "page", "name": "Editor", "hash": "uphash0060", "active": True}
    )
    editor_row = DatastoreEntity(_make_key("users", "u-60"))
    editor_row.update(
        {
            "name": "Editor",
            "email": "editor@example.com",
            "hash": "uhash0060",
            "active": True,
            "owner": False,
            "admin": False,
            "public": False,
            "page": page_row.key,
            "last_login": datetime(2026, 12, 18, 8, 0, tzinfo=UTC),
        }
    )
    editor = User(editor_row)
    editor._testing = True
    editor.properties.groups._value = []
    editor.properties.permissions._value = {}
    editor.properties.page._value = Page(page_row)
    editor.permissions = {"models": "CREATE", "forms": "VIEW"}

    project_row = DatastoreEntity(_make_key("models", "proj-60"))
    project_row.update({"type": "project", "name": "Pump Overhaul", "hash": "proj60"})
    project = Project(project_row)
    project.allowed = lambda *_a, **_k: True  # type: ignore[method-assign]

    form_row = DatastoreEntity(_make_key("forms", "form-60"))
    form_row.update(
        {
            "type": "form",
            "name": "Checklist",
            "form_type": "task",
            "schema": [
                {"id": "input-1", "type": "input", "input": "text", "title": "Meter ID"}
            ],
        }
    )
    task_form = Form(form_row)
    task_form.allowed = lambda *_a, **_k: True  # type: ignore[method-assign]

    model_row = DatastoreEntity(_make_key("models", "mt-60"))
    model_row.update({"type": "model", "name": "Monthly Inspection", "hash": "mt60"})
    model_task = ModelTask(model_row)
    model_task.properties.project._value = project
    model_task.properties.form._value = task_form
    model_task.allowed = lambda *_a, **_k: True  # type: ignore[method-assign]
    project.properties.model_tasks._value = [model_task]

    def _fetch_one(key, **_k):
        if key == project.urlsafe_key:
            return project
        if key == model_task.urlsafe_key:
            return model_task
        return None

    monkeypatch.setattr(Entities, "fetch_one", staticmethod(_fetch_one))
    monkeypatch.setattr(
        web_auth, "_load_request_context", lambda *_a, **_kw: (editor, None)
    )
    client = authenticated_http_client(editor)

    proj_resp = client.get(f"/files/ingress/template?project={project.urlsafe_key}")
    assert proj_resp.status_code == 200
    assert (
        proj_resp.get_data(as_text=True)
        == "Name,Task Name,Due Date,Completed On,Meter ID\r\n"
    )

    model_resp = client.get(f"/files/ingress/template?model={model_task.urlsafe_key}")
    assert model_resp.status_code == 200
    assert (
        'filename="monthly-inspection-import-template.csv"'
        in model_resp.headers["Content-Disposition"]
    )
    assert (
        model_resp.get_data(as_text=True)
        == "Name,Task Name,Due Date,Completed On,Meter ID\r\n"
    )
