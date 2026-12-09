"""Offline HTTP tests for public File publishing, permissions, serving, and restriction guards."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from flask_wtf.csrf import generate_csrf
from google.cloud import datastore

from lagniappe.core.definitions import Action
from lagniappe.core.definitions.asset import FileAsset
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import assets as database_assets
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.files.constants import ARTIFACT_MIMETYPE
from lagniappe.core.tools.site import public_pages as public_page_service
from lagniappe.web import app as flask_app
from lagniappe.web import auth as web_auth
from lagniappe.web.routes.files import main as file_routes
from lagniappe.web.routes.pages import main as page_routes
from testing.utility.test_entities import TestEntities


pytestmark = pytest.mark.http


def _make_key(kind: str, entity_id: int) -> datastore.Key:
    return datastore.Key(kind, entity_id, project="test-project")


def _make_actor(
    *,
    is_admin: bool = False,
    is_public: bool = False,
    can_publish: bool = False,
    page_key: datastore.Key | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        is_authenticated=True,
        is_active=True,
        is_admin=is_admin,
        is_owner=is_admin,
        is_public=is_public,
        key=_make_key("users", 1),
        page=SimpleNamespace(key=page_key or _make_key("instances", 999)),
        can_publish=can_publish,
        permissions={"models": "PUBLISH" if can_publish else "EDIT"},
        groups=[],
        db={},
        access=lambda *_args, **_kwargs: False,
    )


def _wire_page_and_file(
    monkeypatch: pytest.MonkeyPatch,
    *,
    mimetype: str = ARTIFACT_MIMETYPE,
    filename: str = "timeline.html",
    content: bytes = b"<h1>Hello</h1><script>void 0</script>",
    restricted: bool = False,
    via_task: bool = False,
    page_can_publish: bool = True,
    page_can_edit: bool = True,
):
    TestEntities.initialize(Entities)
    page = TestEntities.get("PAGE", {"name": "Secret Owner Page"})
    page._key = _make_key("instances", 101)
    if restricted:
        page.db["restricted_to"] = ["admin"]

    def page_allowed(self, action, user=None):
        if action is Action.PUBLISH:
            return page_can_publish
        if action is Action.EDIT:
            return page_can_edit
        return True

    monkeypatch.setattr(type(page), "allowed", page_allowed)
    page.properties.categories._value = []

    task = None
    if via_task:
        task = TestEntities.get("TASK", {"name": "Owner Task"})
        task._key = _make_key("instances", 102)
        task.db["page"] = page.key
        task.properties.page._value = page

    file = TestEntities.get("FILE", {"name": "Interactive Timeline"})
    file._key = _make_key("files", 201)
    file.mimetype = mimetype
    file.filename = filename
    if via_task and task is not None:
        file.db["task"] = task.key
        file.db["task_page"] = page.key
        file.properties.task._value = task
        file.properties.task_page._value = page
    else:
        file.db["page"] = page.key
        file.properties.page._value = page

    asset = FileAsset(
        {"size": len(content), "path": f"files/{filename}", "visibility": "private"},
        name="file",
        entity=file,
    )
    monkeypatch.setattr(asset, "get", lambda: content)
    monkeypatch.setattr(
        type(file),
        "get_asset",
        lambda self, name: asset if name == "file" else None,
    )
    return page, task, file, asset


def test_file_and_task_allowed_preserve_publish_without_downgrading_to_edit(
    monkeypatch: pytest.MonkeyPatch,
):
    page, task, file, _asset = _wire_page_and_file(
        monkeypatch,
        via_task=True,
        page_can_publish=False,
        page_can_edit=True,
    )
    editor = _make_actor(can_publish=False)
    assignee = _make_actor(can_publish=False, page_key=_make_key("instances", 555))
    assert task is not None
    task.db["assigned_to"] = assignee.page.key

    # Editors and task assignees can EDIT, but MUST NOT pass Action.PUBLISH.
    assert task.allowed(Action.EDIT, user=editor) is True
    assert task.allowed(Action.PUBLISH, user=editor) is False
    assert task.allowed(Action.EDIT, user=assignee) is True
    assert task.allowed(Action.PUBLISH, user=assignee) is False
    assert file.allowed(Action.EDIT, user=editor) is True
    assert file.allowed(Action.PUBLISH, user=editor) is False
    assert file.allowed(Action.PUBLISH, user=assignee) is False

    # Public users cannot publish even if page allows PUBLISH.
    monkeypatch.setattr(type(page), "allowed", lambda self, action, user=None: True)
    public_actor = _make_actor(is_public=True, can_publish=True)
    assert file.allowed(Action.PUBLISH, user=public_actor) is False

    # Publisher on owning Page passes Action.PUBLISH on both Task and File.
    publisher = _make_actor(can_publish=True)
    assert task.allowed(Action.PUBLISH, user=publisher) is True
    assert file.allowed(Action.PUBLISH, user=publisher) is True

    # Unattached/report-only files cannot be published.
    orphan = TestEntities.get("FILE", {"name": "Report Attachment"})
    orphan.db["report_user"] = _make_key("users", 1)
    assert orphan.allowed(Action.PUBLISH, user=_make_actor(is_admin=True)) is False


def test_restricted_entities_and_public_visibility_are_mutually_exclusive(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    page, _task, file, _asset = _wire_page_and_file(
        monkeypatch,
        restricted=True,
        page_can_publish=True,
    )
    actor = _make_actor(is_admin=True, can_publish=True)
    monkeypatch.setattr(web_auth, "authenticated_user", lambda: actor)
    monkeypatch.setattr(file_routes, "authenticated_user", lambda: actor)
    monkeypatch.setattr(page_routes, "authenticated_user", lambda: actor)
    monkeypatch.setattr(file_routes, "abort_public_user_action", lambda: None)

    with http_client.session_transaction() as sess, flask_app.test_request_context("/"):
        csrf_token = generate_csrf()
        from flask import session as req_session

        sess["csrf_token"] = req_session["csrf_token"]
    csrf_headers = {"X-CSRFToken": csrf_token}

    # 1. Restricted file cannot be published (422).
    monkeypatch.setattr(
        web_auth,
        "_load_request_context",
        lambda *args, **kwargs: (actor, file),
    )
    resp = http_client.put(
        "/files/file-key/visibility",
        data={"visibility": "public"},
        headers=csrf_headers,
    )
    assert resp.status_code == 422
    assert "restricted" in resp.get_data(as_text=True).lower()
    assert file.is_public is False

    # 2. Restricted page cannot be published (422).
    monkeypatch.setattr(
        web_auth,
        "_load_request_context",
        lambda *args, **kwargs: (actor, page),
    )
    resp_page = http_client.put(
        "/pages/page-key/visibility",
        data={"visibility": "public"},
        headers=csrf_headers,
    )
    assert resp_page.status_code == 422
    assert "restricted" in resp_page.get_data(as_text=True).lower()
    assert page.is_public is False

    # 3. Restricting a public page returns 422.
    page.db.pop("restricted_to", None)
    page.db["public"] = True
    monkeypatch.setattr(database_get, "discoverable_file_rows", lambda: [])
    resp_restrict_page = http_client.put(
        "/pages/page-key/view-access",
        data={"admin": "on"},
        headers=csrf_headers,
    )
    assert resp_restrict_page.status_code == 422
    assert "private" in resp_restrict_page.get_data(as_text=True).lower()

    # 4. Restricting a page that owns a public file returns 422.
    page.db["public"] = False
    file.db["public"] = True
    monkeypatch.setattr(
        database_get,
        "discoverable_file_rows",
        lambda: [{"type": "file", "active": True, "page": page.key}],
    )
    resp_restrict_files = http_client.put(
        "/pages/page-key/view-access",
        data={"admin": "on"},
        headers=csrf_headers,
    )
    assert resp_restrict_files.status_code == 422
    assert "public files" in resp_restrict_files.get_data(as_text=True).lower()

    # 5. Moving a public file onto a restricted page returns 422.
    restricted_target = TestEntities.get("PAGE", {"name": "Restricted Target"})
    restricted_target._key = _make_key("instances", 303)
    restricted_target.db["restricted_to"] = ["admin"]
    monkeypatch.setattr(
        web_auth,
        "_load_request_context",
        lambda *args, **kwargs: (actor, file),
    )
    monkeypatch.setattr(
        file_routes.SubmittedReferenceResolver,
        "one",
        lambda self, *_args, **_kwargs: restricted_target,
    )
    resp_move = http_client.put(
        "/files/file-key/update",
        data={"owner-control": "true", "owner-key": "restricted-target-key"},
        headers=csrf_headers,
    )
    assert resp_move.status_code == 422
    assert "private" in resp_move.get_data(as_text=True).lower()


def test_public_artifact_serving_sandbox_headers_and_no_owner_leakage(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    html = b"<style>h1{color:teal}</style><h1>Artifact</h1><script>void 0</script>"
    page, _task, file, _asset = _wire_page_and_file(
        monkeypatch,
        mimetype=ARTIFACT_MIMETYPE,
        filename="sandbox.html",
        content=html,
    )
    file.db["public"] = True
    file.db["public_id"] = "art123"
    file.db["active"] = True

    monkeypatch.setattr(database_get, "public_files", lambda pid: [file] if pid == "art123" else [])
    monkeypatch.setattr(Entities, "fetch", lambda *items, **kwargs: list(items))
    monkeypatch.setattr(
        public_page_service,
        "runtime_settings",
        lambda: {"PUBLIC_PAGE_INDEXING": True},
    )

    view = http_client.get("/files/public/art123")
    assert view.status_code == 200
    body = view.get_data(as_text=True)
    assert 'src="/files/public/art123/content"' in body
    assert "max-w-7xl" in body
    assert 'sandbox="allow-scripts allow-forms allow-downloads"' in body
    assert 'referrerpolicy="no-referrer"' in body
    assert 'data-role="public-download"' not in body
    assert 'data-role="public-footer"' not in body
    assert "Secret Owner Page" not in body
    assert view.headers["X-Robots-Tag"] == "index, follow"

    content_resp = http_client.get("/files/public/art123/content")
    assert content_resp.status_code == 200
    assert content_resp.data == html
    assert content_resp.content_type == "text/html; charset=utf-8"
    policy = content_resp.headers["Content-Security-Policy"].split("; ")
    assert "sandbox allow-scripts allow-forms allow-downloads" in policy
    assert "default-src 'none'" in policy
    assert "form-action 'none'" in policy
    assert "frame-ancestors 'self'" in policy
    assert content_resp.headers["Referrer-Policy"] == "no-referrer"
    assert content_resp.headers["Cache-Control"] == "no-store"

    # Artifacts are view-only on public routes.
    assert http_client.get("/files/public/art123/download").status_code == 404

    # Fail closed if owner page becomes restricted.
    page.db["restricted_to"] = ["admin"]
    assert http_client.get("/files/public/art123").status_code == 404
    assert http_client.get("/files/public/art123/content").status_code == 404


def test_public_pdf_range_streaming_download_robots_and_directory_discovery(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    pdf_bytes = b"%PDF-1.7\n" + (b"0123456789" * 20)
    page, _task, file, _asset = _wire_page_and_file(
        monkeypatch,
        mimetype="application/pdf",
        filename="guide.pdf",
        content=pdf_bytes,
    )
    file.db["public"] = True
    file.db["public_id"] = "pdf456"
    file.db["active"] = True

    monkeypatch.setattr(database_get, "public_files", lambda pid: [file] if pid == "pdf456" else [])
    monkeypatch.setattr(Entities, "fetch", lambda *items, **kwargs: list(items))
    monkeypatch.setattr(
        public_page_service,
        "runtime_settings",
        lambda: {"PUBLIC_PAGE_INDEXING": True},
    )
    monkeypatch.setattr(
        database_assets,
        "download_file",
        lambda path, visibility, start=None, end=None: (
            pdf_bytes[start : end + 1]
            if start is not None and end is not None
            else pdf_bytes
        ),
    )

    view = http_client.get("/files/public/pdf456")
    assert view.status_code == 200
    html = view.get_data(as_text=True)
    assert 'data-widget="PDFPreview"' in html
    assert "max-w-5xl" in html
    assert 'data-url="/files/public/pdf456/content"' in html
    assert 'href="/files/public/pdf456/download"' in html
    assert 'data-role="public-footer"' in html
    assert 'href="/public/"' in html
    assert 'meta name="pdf-worker-src"' in html
    assert "Secret Owner Page" not in html

    head_resp = http_client.head("/files/public/pdf456/content")
    assert head_resp.status_code == 200
    assert head_resp.headers["Accept-Ranges"] == "bytes"
    assert head_resp.headers["Content-Length"] == str(len(pdf_bytes))

    range_resp = http_client.get(
        "/files/public/pdf456/content",
        headers={"Range": "bytes=0-15"},
    )
    assert range_resp.status_code == 206
    assert range_resp.data == pdf_bytes[:16]
    assert range_resp.headers["Content-Range"] == f"bytes 0-15/{len(pdf_bytes)}"

    download_resp = http_client.get("/files/public/pdf456/download")
    assert download_resp.status_code == 200
    assert download_resp.data == pdf_bytes
    assert download_resp.headers["Content-Disposition"] == 'attachment; filename="guide.pdf"'

    # robots.txt allows /files/public/ and directory snapshot includes the public file.
    robots = public_page_service.robots_text(
        True, sitemap_url="https://example.test/sitemap.xml"
    )
    assert "Allow: /files/public/" in robots

    monkeypatch.setattr(database_get, "discoverable_page_rows", lambda: [])
    monkeypatch.setattr(database_get, "discoverable_file_rows", lambda: [file])
    snapshot = public_page_service.public_directory_snapshot()
    assert len(snapshot["groups"]) == 1
    assert snapshot["groups"][0]["name"] == "Public Files"
    assert snapshot["groups"][0]["pages"][0]["path"] == "/files/public/pdf456"

    # Restricted owner page excludes file from directory snapshot.
    page.db["restricted_to"] = ["admin"]
    restricted_snapshot = public_page_service.public_directory_snapshot()
    assert restricted_snapshot["groups"] == []


def test_ingress_file_view_renders_without_publishable_attribute(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    from lagniappe.web import responses as web_responses

    TestEntities.initialize(Entities)
    ingress = TestEntities.get(
        "INGRESS",
        {
            "name": "Import Batch.csv",
            "filename": "import-batch.csv",
            "mimetype": "text/csv",
            "type": "ingress",
            "stage": "process_csv",
        },
    )
    ingress._key = _make_key("files", 505)
    actor = TestEntities.get("USER", {"name": "Admin", "email": "admin@example.test"})
    actor._key = _make_key("users", 1)
    actor._db["email"] = "admin@example.test"
    actor._db["admin"] = True

    from flask_login import login_user

    with flask_app.test_request_context("/files/ingress-key"):
        login_user(actor)
        body, status = web_responses.file_page(ingress)

    assert status == 200
    assert "Import Batch.csv" in body
    assert 'data-default-tab="ingress"' in body


def test_file_and_page_views_lazy_load_publishing_settings_on_demand(
    monkeypatch: pytest.MonkeyPatch,
):
    from flask_login import login_user
    from lagniappe.web import responses as web_responses

    page, _task, file, _asset = _wire_page_and_file(
        monkeypatch,
        mimetype="application/pdf",
        filename="guide.pdf",
        content=b"%PDF-1.4\n%%EOF\n",
    )
    actor = TestEntities.get("USER", {"name": "Admin", "email": "admin@example.test"})
    actor._key = _make_key("users", 1)
    actor._db["email"] = "admin@example.test"
    actor._db["admin"] = True
    actor.properties.page._value = page

    monkeypatch.setattr(
        public_page_service,
        "document_images",
        lambda _p: pytest.fail("document_images() should not run on initial Page view"),
    )
    monkeypatch.setattr(
        public_page_service,
        "runtime_settings",
        lambda **_kw: pytest.fail("runtime_settings() should not run on initial view"),
    )

    with flask_app.test_request_context("/files/file-key"):
        login_user(actor)
        file_body, file_status = web_responses.file_page(file)

    assert file_status == 200
    assert 'lp-show="preview:DocumentSettings"' in file_body
    assert 'data-widget="DocumentSettings"' in file_body
    assert "lp-load" in file_body
    assert "data-public-settings=" not in file_body
    assert "data-preview-images=" not in file_body

    # On-demand settings endpoint hydrates the loaded form
    monkeypatch.setattr(
        public_page_service,
        "runtime_settings",
        lambda **_kw: {"PUBLIC_PAGE_INDEXING": True},
    )
    with flask_app.test_request_context("/files/file-key/visibility"):
        login_user(actor)
        vis_body, vis_status = web_responses.file_visibility_settings(file)

    assert vis_status == 200
    assert "loaded" in vis_body
    assert "data-public-settings=" in vis_body
    assert "data-directory-categories=" in vis_body

    monkeypatch.setattr(
        public_page_service,
        "document_images",
        lambda _p: [
            public_page_service.DocumentImage(
                name="image_1",
                url="/assets/page/image_1.png",
                alt="Diagram 1",
                content_type="image/png",
                fingerprint="fp1",
                extension="png",
            )
        ],
    )
    with flask_app.test_request_context("/pages/page-key/visibility"):
        login_user(actor)
        page_vis_body, page_vis_status = web_responses.page_document_settings(page)

    assert page_vis_status == 200
    assert "loaded" in page_vis_body
    assert "data-preview-images=" in page_vis_body
    assert "Diagram 1" in page_vis_body


# @template files/status/results.html::results_header
# @style button.submit
def test_ingress_results_delete_all_button_uses_action_button_icon_slot():
    from bs4 import BeautifulSoup, Tag
    from flask import render_template_string

    imported_file = SimpleNamespace(
        results=[{"entity": {"id": "page-1", "name": "Murder Party", "kind": "page"}}]
    )
    with flask_app.test_request_context("/files/ingress-results"):
        html = render_template_string(
            "{% from 'files/status/results.html' import results_header %}"
            "{{ results_header('Importing', 'In progress', file) }}",
            file=imported_file,
        )

    soup = BeautifulSoup(html, "html.parser")
    button = soup.select_one('button[data-role="delete-imported"]')
    assert isinstance(button, Tag)
    assert button.get("data-kind") == "delete"
    assert "action-button" in (button.get("class") or [])

    direct_children = [child for child in button.children if isinstance(child, Tag)]
    assert [child.get("data-role") for child in direct_children] == ["icon", "text"]

    icon_slot, text_slot = direct_children
    assert icon_slot.get("data-visible") == "true"
    assert icon_slot.get("aria-hidden") == "true"
    assert icon_slot.select_one('.icon[data-icon="trash.active"]') is not None
    assert text_slot.get_text(strip=True) == "Delete All"

    empty_file = SimpleNamespace(results=[{"row": "{}", "errors": ["Bad row"]}])
    with flask_app.test_request_context("/files/ingress-results"):
        empty_html = render_template_string(
            "{% from 'files/status/results.html' import results_header %}"
            "{{ results_header('Importing', 'In progress', file) }}",
            file=empty_file,
        )

    assert BeautifulSoup(empty_html, "html.parser").select_one(
        'button[data-role="delete-imported"]'
    ) is None


# @template files/stages.html::stage
def test_ingress_stages_omit_importing_row_after_completion():
    from bs4 import BeautifulSoup
    from flask import render_template_string
    from lagniappe.core.definitions import CONFIGURATION_STAGES, IngressStage

    TestEntities.initialize(Entities)

    def _make_ingress(current: IngressStage, *, run_status: str) -> object:
        ingress = TestEntities.get(
            "INGRESS",
            {"name": "Movies.csv", "filename": "movies.csv", "mimetype": "text/csv", "type": "ingress"},
        )
        ingress.db["ingress_format"] = 1
        workflow: dict[str, object] = {
            "current": current.name,
            "highest_completed": current.name,
            "configuration_revision": 1,
            "choose_type": {"entity_type": "page", "complete": True},
        }
        for config_stage in CONFIGURATION_STAGES:
            workflow.setdefault(config_stage.name.lower(), {})["complete"] = True
        if current == IngressStage.COMPLETED:
            workflow["completed"] = {"complete": True}
        ingress.get_process("workflow").update(workflow)
        ingress.get_process("execution").update(
            {"status": run_status, "cursor": 2, "total_rows": 2, "dispatch_sequence": 1}
        )
        return ingress

    importing_file = _make_ingress(IngressStage.IMPORTING, run_status="queued")
    with flask_app.test_request_context("/files/ingress-stages"):
        importing_html = render_template_string(
            "{% from 'files/stages.html' import stage %}"
            "{% for s in stages %}{{ stage(file, s) }}{% endfor %}",
            file=importing_file,
            stages=list(IngressStage),
        )
    importing_soup = BeautifulSoup(importing_html, "html.parser")
    assert "Import Data" in importing_soup.get_text()
    assert importing_soup.select_one('[data-process="IMPORTING"][data-visible="true"]') is not None
    assert importing_soup.select_one('.icon[data-icon="spinner"]') is not None

    completed_file = _make_ingress(IngressStage.COMPLETED, run_status="completed")
    with flask_app.test_request_context("/files/ingress-stages"):
        completed_html = render_template_string(
            "{% from 'files/stages.html' import stage %}"
            "{% for s in stages %}{{ stage(file, s) }}{% endfor %}",
            file=completed_file,
            stages=list(IngressStage),
        )
    completed_soup = BeautifulSoup(completed_html, "html.parser")
    assert "Import Data" not in completed_soup.get_text()
    assert "Import Complete" in completed_soup.get_text()
    assert completed_soup.select_one('[data-process="IMPORTING"]') is None
    assert len(completed_soup.select('.icon[data-icon="success"]')) == len(CONFIGURATION_STAGES) + 1


def test_public_directory_defaults_badges_and_public_page_footer(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    from bs4 import BeautifulSoup
    from lagniappe import CONFIG
    from lagniappe.core.tools import cache as core_cache
    from lagniappe.core.tools.files.html import SafeHTML

    snapshot = {
        "schema": 2,
        "site_indexing": True,
        "groups": [
            {
                "id": "category:cat-1",
                "name": "Lagniappe",
                "pages": [
                    {
                        "path": "/pages/public/about1",
                        "title": "About Lagniappe",
                        "description": "Overview essay",
                        "kind": "page",
                        "order": 1,
                    },
                    {
                        "path": "/files/public/alt1",
                        "title": "Lagniappe Alternatives",
                        "description": "Interactive comparison",
                        "kind": "artifact",
                        "order": 2,
                    },
                ],
            },
            {
                "id": "public-files",
                "name": "Public Files",
                "pages": [
                    {
                        "path": "/files/public/pdf1",
                        "title": "Field Guide",
                        "description": None,
                        "kind": "pdf",
                    }
                ],
            },
        ],
        "sitemap_paths": [
            "/files/public/alt1",
            "/files/public/pdf1",
            "/pages/public/about1",
            "/pages/public/unlisted-indexable",
        ],
    }
    monkeypatch.setattr(
        core_cache,
        "cached_public_directory",
        lambda _builder: snapshot,
    )
    monkeypatch.setattr(CONFIG, "PUBLIC_MANUAL", True)

    dir_resp = http_client.get("/public/")
    assert dir_resp.status_code == 200
    soup = BeautifulSoup(dir_resp.get_data(as_text=True), "html.parser")
    h1 = soup.select_one("h1")
    assert h1 is not None
    assert h1.get_text(strip=True) == CONFIG.APP_NAME

    details_by_name = {
        detail.select_one("summary").get_text(" ", strip=True): detail
        for detail in soup.select("details")
        if detail.select_one("summary") is not None
    }
    lagniappe_group = next(
        detail for label, detail in details_by_name.items() if label.startswith("Lagniappe ")
    )
    files_group = next(
        detail for label, detail in details_by_name.items() if label.startswith("Public Files ")
    )
    manual_group = next(
        detail for label, detail in details_by_name.items() if label.startswith("Manual ")
    )
    assert lagniappe_group.has_attr("open")
    assert files_group.has_attr("open")
    assert not manual_group.has_attr("open")
    assert "2 items" in lagniappe_group.select_one("summary").get_text(" ", strip=True)
    assert "1 file" in files_group.select_one("summary").get_text(" ", strip=True)

    # Regular pages carry no badge; interactive artifacts and PDFs carry subtle type badges.
    about_link = lagniappe_group.select_one('a[href="/pages/public/about1"]')
    assert about_link is not None
    assert about_link.select_one('[data-role="directory-item-kind"]') is None
    alt_link = lagniappe_group.select_one('a[href="/files/public/alt1"]')
    assert alt_link is not None
    assert alt_link.select_one('[data-role="directory-item-kind"]').get_text(strip=True) == "Interactive"
    pdf_link = files_group.select_one('a[href="/files/public/pdf1"]')
    assert pdf_link is not None
    assert pdf_link.select_one('[data-role="directory-item-kind"]').get_text(strip=True) == "PDF"

    # Public document footer appears when discovery or public manual is enabled, and hides when both are off.
    page, _task, _file, _asset = _wire_page_and_file(monkeypatch)
    page.db["public"] = True
    page.db["public_id"] = "pubdoc1"
    page.db["active"] = True
    monkeypatch.setattr(database_get, "public_pages", lambda pid: [page] if pid == "pubdoc1" else [])
    monkeypatch.setattr(Entities, "fetch", lambda *items, **kwargs: list(items))
    monkeypatch.setattr(
        public_page_service,
        "public_document_html",
        lambda *_args, **_kwargs: (SafeHTML("<p>Hello world</p>"), []),
    )

    monkeypatch.setattr(
        public_page_service,
        "runtime_settings",
        lambda: {"PUBLIC_PAGE_INDEXING": True},
    )
    monkeypatch.setattr(CONFIG, "PUBLIC_MANUAL", False)
    pub_on = http_client.get("/pages/public/pubdoc1")
    assert pub_on.status_code == 200
    pub_on_soup = BeautifulSoup(pub_on.get_data(as_text=True), "html.parser")
    footer = pub_on_soup.select_one('footer[data-role="public-footer"]')
    assert footer is not None
    footer_link = footer.select_one('a[href="/public/"]')
    assert footer_link is not None
    assert f"More from {CONFIG.APP_NAME}" in footer_link.get_text(" ", strip=True)

    monkeypatch.setattr(
        public_page_service,
        "runtime_settings",
        lambda: {"PUBLIC_PAGE_INDEXING": False},
    )
    pub_off = http_client.get("/pages/public/pubdoc1")
    assert pub_off.status_code == 200
    assert 'data-role="public-footer"' not in pub_off.get_data(as_text=True)


def test_page_and_file_visibility_routes_persist_show_in_directory_independently(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    page, _task, file, _asset = _wire_page_and_file(
        monkeypatch,
        mimetype=ARTIFACT_MIMETYPE,
        filename="checklist.html",
        content=b"<h1>Checklist</h1>",
    )
    page.db["public_id"] = "pubpg1"
    file.db["public_id"] = "pubfl1"
    actor = _make_actor(is_admin=True, can_publish=True)
    monkeypatch.setattr(web_auth, "authenticated_user", lambda: actor)
    monkeypatch.setattr(file_routes, "authenticated_user", lambda: actor)
    monkeypatch.setattr(page_routes, "authenticated_user", lambda: actor)
    monkeypatch.setattr(file_routes, "abort_public_user_action", lambda: None)
    monkeypatch.setattr(Entities, "save", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        public_page_service,
        "runtime_settings",
        lambda **_kwargs: {"PUBLIC_PAGE_INDEXING": True},
    )
    monkeypatch.setattr(public_page_service, "document_images", lambda _p: [])

    with http_client.session_transaction() as sess, flask_app.test_request_context("/"):
        csrf_token = generate_csrf()
        from flask import session as req_session

        sess["csrf_token"] = req_session["csrf_token"]
    csrf_headers = {"X-CSRFToken": csrf_token}

    # Page: indexable for search, hidden from /public/ homepage.
    monkeypatch.setattr(
        web_auth,
        "_load_request_context",
        lambda *args, **kwargs: (actor, page),
    )
    resp_page = http_client.put(
        "/pages/page-key/visibility",
        data={
            "visibility": "public",
            "public-settings-present": "true",
            "allow-indexing": "true",
            "public-title": "Direct Link Guide",
        },
        headers=csrf_headers,
    )
    assert resp_page.status_code == 200
    assert page.is_public is True
    assert page.public_settings["allow_indexing"] is True
    assert page.public_settings["show_in_directory"] is False

    # File: shown on /public/ homepage, opted out of search indexing.
    monkeypatch.setattr(
        web_auth,
        "_load_request_context",
        lambda *args, **kwargs: (actor, file),
    )
    resp_file = http_client.put(
        "/files/file-key/visibility",
        data={
            "visibility": "public",
            "public-settings-present": "true",
            "show-in-directory": "true",
            "public-title": "Checklist Demo",
        },
        headers=csrf_headers,
    )
    assert resp_file.status_code == 200
    assert file.is_public is True
    assert file.public_settings["allow_indexing"] is False
    assert file.public_settings["show_in_directory"] is True
