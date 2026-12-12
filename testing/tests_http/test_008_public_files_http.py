"""Offline HTTP tests for public File publishing, permissions, serving, and restriction guards."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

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
from lagniappe.web.routes.assets import main as asset_routes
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
    page.properties.files._value = []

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
    page, _task, file, asset = _wire_page_and_file(
        monkeypatch,
        mimetype=ARTIFACT_MIMETYPE,
        filename="sandbox.html",
        content=html,
    )
    asset.fingerprint = "11112222333344445555666677778888"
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
    assert 'src="/files/public/art123/content?v=111122223333"' in body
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
    etag_v1 = content_resp.headers["ETag"]
    assert etag_v1 == '"11112222333344445555666677778888"'
    policy = content_resp.headers["Content-Security-Policy"].split("; ")
    assert "sandbox allow-scripts allow-forms allow-downloads" in policy
    assert "default-src 'none'" in policy
    assert "form-action 'none'" in policy
    assert "frame-ancestors 'self'" in policy
    assert content_resp.headers["Referrer-Policy"] == "no-referrer"
    assert content_resp.headers["Cache-Control"] == "no-store"

    not_modified = http_client.get(
        "/files/public/art123/content",
        headers={"If-None-Match": etag_v1},
    )
    assert not_modified.status_code == 304
    assert not_modified.headers["ETag"] == etag_v1

    # Updating the artifact content fingerprint updates both ?v= and ETag.
    html_v2 = b"<style>h1{color:coral}</style><h1>Artifact v2</h1><script>void 0</script>"
    asset.fingerprint = "aaaabbbbccccddddeeeeffff00001111"
    monkeypatch.setattr(asset, "get", lambda: html_v2)

    view_v2 = http_client.get("/files/public/art123")
    assert view_v2.status_code == 200
    assert 'src="/files/public/art123/content?v=aaaabbbbcccc"' in view_v2.get_data(as_text=True)

    content_v2 = http_client.get(
        "/files/public/art123/content",
        headers={"If-None-Match": etag_v1},
    )
    assert content_v2.status_code == 200
    assert content_v2.data == html_v2
    assert content_v2.headers["ETag"] == '"aaaabbbbccccddddeeeeffff00001111"'

    # Artifacts are view-only on public routes.
    assert http_client.get("/files/public/art123/download").status_code == 404

    # Fail closed if owner page becomes restricted.
    page.db["restricted_to"] = ["admin"]
    assert http_client.get("/files/public/art123").status_code == 404
    assert http_client.get("/files/public/art123/content").status_code == 404


def test_published_file_redirects_only_ranges_above_the_clipped_limit(
    monkeypatch: pytest.MonkeyPatch, http_client,
):
    content = b"abcdefghijklmnopqrstuvwx"
    page, _, file, asset = _wire_page_and_file(
        monkeypatch, mimetype="video/mp4", filename="sample.mp4", content=content,
    )
    file.db.update(public=True, public_id="sample", active=True)
    asset.generation = "17"
    monkeypatch.setattr(database_get, "public_files", lambda pid: [file])
    monkeypatch.setattr(Entities, "fetch", lambda *items, **kwargs: list(items))
    monkeypatch.setattr(asset_routes, "LARGE_ASSET_BYTES", 8)
    sign = Mock(return_value="https://storage.example.test/signed")
    read = Mock(side_effect=lambda path, visibility, *, start, end, generation: content[start : end + 1])
    monkeypatch.setattr(database_assets, "get_signed_url", sign)
    monkeypatch.setattr(database_assets, "download_file", read)
    path = "/files/public/sample/content"

    for header in ("bytes=0-", "bytes=1-9", "bytes=-9"):
        response = http_client.get(path, headers={"Range": header})
        assert response.status_code == 302
        assert response.location == sign.return_value
        assert response.headers["Cache-Control"] == "no-store"
        sign.assert_called_once_with(
            asset.path, generation="17", response_type="video/mp4",
            response_disposition='inline; filename="file.mp4"',
        )
        sign.reset_mock()

    assert http_client.get(path, headers={"Range": "bytes=24-"}).status_code == 416
    head = http_client.head(path, headers={"Range": "bytes=0-"})
    assert head.status_code == 200 and head.content_length == len(content)
    read.assert_not_called()

    for header, start, end in (("bytes=0-7", 0, 7), ("bytes=16-99", 16, 23), ("bytes=-3", 21, 23)):
        response = http_client.get(path, headers={"Range": header})
        assert response.status_code == 206
        assert response.data == content[start : end + 1]
        assert response.headers["Content-Range"] == f"bytes {start}-{end}/{len(content)}"
        read.assert_called_once_with(asset.path, "private", start=start, end=end, generation="17")
        read.reset_mock()

    page.db["restricted_to"] = ["admin"]
    assert http_client.get(path, headers={"Range": "bytes=0-"}).status_code == 404
    sign.assert_not_called()
    read.assert_not_called()


def test_large_range_checks_access_before_metadata_and_redirect(
    monkeypatch: pytest.MonkeyPatch, http_client,
):
    page, _, file, asset = _wire_page_and_file(
        monkeypatch, mimetype="video/mp4", filename="sample.mp4",
    )
    asset.size = None
    asset.generation = "17"
    reader = _make_actor()
    reader.can_read = False
    monkeypatch.setattr(type(page), "allowed", lambda self, action, user=None: user.can_read)
    monkeypatch.setattr(web_auth, "_load_request_context", lambda *a, **kw: (reader, file))
    monkeypatch.setattr(Entities, "fetch", lambda *items, **kwargs: list(items))
    size = Mock(return_value=40 * 1024 * 1024)
    sign = Mock(return_value="https://storage.example.test/signed")
    read = Mock()
    monkeypatch.setattr(database_assets, "file_size", size)
    monkeypatch.setattr(database_assets, "get_signed_url", sign)
    monkeypatch.setattr(database_assets, "download_file", read)
    path = f"/assets/{file.urlsafe_key}/file"
    headers = {"Range": "bytes=0-"}

    assert http_client.get(path, headers=headers).status_code == 403
    size.assert_not_called()
    sign.assert_not_called()
    reader.can_read = True
    response = http_client.get(path, headers=headers)
    assert response.status_code == 302 and response.location == sign.return_value
    size.assert_called_once_with(asset.path, "private", generation="17")
    asset.visibility = "public"
    response = http_client.get(path, headers=headers)
    assert response.status_code == 302 and response.location == f"{asset.url}?generation=17"
    sign.assert_called_once()
    read.assert_not_called()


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
        lambda path, visibility, start=None, end=None, *, generation=None: (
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
    monkeypatch.setattr(
        public_page_service,
        "document_images",
        lambda _p: [],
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


def test_ingress_template_download_and_ai_import_card(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    from bs4 import BeautifulSoup
    from flask import render_template_string
    from google.cloud.datastore import Entity, Key

    from lagniappe.core.entities import Entities
    from lagniappe.web import auth

    TestEntities.initialize(Entities)
    form = TestEntities.get(
        "FORM",
        {
            "hash": "http_tpl_form",
            "name": "Equipment Log",
        },
    )
    form.form_type = "page"
    form.schema = [
        {"id": "input-code0001", "type": "input", "input": "text", "title": "Serial"},
        {"id": "sig-sign00001", "type": "signature", "title": "Sign"},
    ]
    form_key = "form-key-1"
    cat_key = "cat-key-1"
    category = TestEntities.get("CATEGORY", {"hash": "http_tpl_cat", "name": "Tools"})
    category.form = None
    monkeypatch.setattr(form, "allowed", lambda *_a, **_kw: True)
    monkeypatch.setattr(category, "allowed", lambda *_a, **_kw: True)

    def _fetch_one(key, **_kw):
        if key == form_key:
            return form
        if key == cat_key:
            return category
        return None

    monkeypatch.setattr(Entities, "fetch_one", staticmethod(_fetch_one))

    editor_record = Entity(key=Key("users", "editor", project="offline"))
    editor_record.update(type="user", email="editor@example.invalid", name="Editor")
    editor = Entities.USER(editor_record)
    editor.permissions = {"forms": "VIEW"}

    admin_record = Entity(key=Key("users", "admin", project="offline"))
    admin_record.update(type="user", email="admin@example.invalid", name="Admin", admin=True)
    admin = Entities.USER(admin_record)

    active = {"user": editor}
    monkeypatch.setattr(auth, "_load_request_context", lambda _key=None, **_kw: (active["user"], None))

    editor_client = authenticated_http_client(editor)
    assert (
        editor_client.get(
            f"/files/ingress/template?form={form_key}",
            headers={"Accept": "application/json"},
        ).status_code
        == 403
    )

    active["user"] = admin
    admin_client = authenticated_http_client(admin)

    missing_param = admin_client.get(
        "/files/ingress/template",
        headers={"Accept": "application/json"},
    )
    assert missing_param.status_code in {400, 422}

    form_resp = admin_client.get(f"/files/ingress/template?form={form_key}")
    assert form_resp.status_code == 200
    assert form_resp.headers["Content-Type"].startswith("text/csv")
    assert 'filename="equipment-log-import-template.csv"' in form_resp.headers["Content-Disposition"]
    assert form_resp.get_data(as_text=True) == "Name,Description,Document,Serial\r\n"

    cat_resp = admin_client.get(f"/files/ingress/template?category={cat_key}")
    assert cat_resp.status_code == 200
    assert 'filename="tools-import-template.csv"' in cat_resp.headers["Content-Disposition"]
    assert cat_resp.get_data(as_text=True) == "Name,Description,Document\r\n"

    with flask_app.test_request_context("/admin"):
        card_html = render_template_string(
            "{% import 'home/ingress.html' as ingress %}{{ ingress.ai_import_card() }}"
        )
    soup = BeautifulSoup(card_html, "html.parser")
    assert "Import from another tool with AI" in soup.get_text()
    assert 'get_guidelines(task="import_migration")' in soup.get_text()
    assert soup.select_one('[data-role="manual-command-copy"]') is not None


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
    assert isinstance(page.public_settings.get("published_at"), str)
    assert page.public_settings["published_at"].endswith("Z")
    assert isinstance(file.public_settings.get("published_at"), str)
    assert file.public_settings["published_at"].endswith("Z")

    # Updating an already-public page preserves its original published_at timestamp.
    original_published_at = page.public_settings["published_at"]
    monkeypatch.setattr(
        web_auth,
        "_load_request_context",
        lambda *args, **kwargs: (actor, page),
    )
    resp_page_update = http_client.put(
        "/pages/page-key/visibility",
        data={
            "visibility": "public",
            "public-settings-present": "true",
            "allow-indexing": "true",
            "show-in-directory": "true",
            "public-title": "Direct Link Guide Updated",
        },
        headers=csrf_headers,
    )
    assert resp_page_update.status_code == 200
    assert page.public_settings["published_at"] == original_published_at


def test_public_home_intro_links_atom_feed_and_public_page_toc(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    import xml.etree.ElementTree as ET
    from bs4 import BeautifulSoup
    from lagniappe import CONFIG
    from lagniappe.core.tools import cache as core_cache
    from lagniappe.core.tools.files.html import sanitize_public_document_html

    snapshot = {
        "schema": 3,
        "site_directory": True,
        "site_indexing": False,
        "feed_enabled": True,
        "home_intro": "Essays and notes built with Lagniappe.",
        "home_links": [
            {"label": "GitHub", "url": "https://github.com/example/lagniappe"},
            {"label": "Manual", "url": "/manual/"},
            {"label": "Email", "url": "mailto:hello@example.test"},
        ],
        "groups": [
            {
                "id": "public-pages",
                "name": "Public Pages",
                "pages": [
                    {
                        "path": "/pages/public/essay1",
                        "title": "Why App Engine",
                        "description": "Architecture walkthrough",
                        "kind": "page",
                    }
                ],
            }
        ],
        "sitemap_paths": [],
        "feed_items": [
            {
                "id": "page:essay1",
                "path": "/pages/public/essay1",
                "title": "Why App Engine",
                "summary": "Architecture walkthrough",
                "published": "2026-12-01T12:00:00Z",
                "updated": "2026-12-05T15:30:00Z",
            }
        ],
    }
    monkeypatch.setattr(core_cache, "cached_public_directory", lambda _builder: snapshot)
    monkeypatch.setattr(core_cache, "cached_public_feed", lambda builder: builder())
    monkeypatch.setattr(CONFIG, "PUBLIC_MANUAL", False)

    # /public/ renders intro, links, feed alternate link, and noindex when indexing is off.
    dir_resp = http_client.get("/public/")
    assert dir_resp.status_code == 200
    assert dir_resp.headers["X-Robots-Tag"] == "noindex, follow"
    dir_soup = BeautifulSoup(dir_resp.get_data(as_text=True), "html.parser")
    intro = dir_soup.select_one('[data-role="public-home-intro"]')
    assert intro is not None
    assert intro.get_text(strip=True) == "Essays and notes built with Lagniappe."
    meta_desc = dir_soup.select_one('meta[name="description"]')
    og_desc = dir_soup.select_one('meta[property="og:description"]')
    assert meta_desc is not None and meta_desc.get("content") == "Essays and notes built with Lagniappe."
    assert og_desc is not None and og_desc.get("content") == "Essays and notes built with Lagniappe."
    alt_feed = dir_soup.select_one('link[rel="alternate"][type="application/atom+xml"]')
    assert alt_feed is not None and alt_feed.get("href") == "/public/feed.xml"

    nav = dir_soup.select_one('nav[data-role="public-home-links"]')
    assert nav is not None
    gh = nav.select_one('a[href="https://github.com/example/lagniappe"]')
    manual = nav.select_one('a[href="/manual/"]')
    email = nav.select_one('a[href="mailto:hello@example.test"]')
    rss = nav.select_one('a[data-role="public-feed-link"]')
    assert gh is not None and gh.get("target") == "_blank" and gh.get("rel") == ["noopener", "noreferrer"]
    assert manual is not None and manual.get("target") is None
    assert email is not None and email.get("target") is None
    assert rss is not None and rss.get("href") == "/public/feed.xml"

    # /public/feed.xml returns valid Atom 1.0 with ETag, Cache-Control, and 304 support.
    feed_resp = http_client.get("/public/feed.xml")
    assert feed_resp.status_code == 200
    assert feed_resp.content_type == "application/atom+xml; charset=utf-8"
    assert feed_resp.headers["Cache-Control"] == "public, max-age=900"
    assert feed_resp.headers["X-Robots-Tag"] == "noindex, follow"
    etag = feed_resp.headers["ETag"]
    assert etag.startswith('"') and etag.endswith('"')

    atom_ns = {"atom": "http://www.w3.org/2005/Atom"}
    root = ET.fromstring(feed_resp.get_data(as_text=True))
    assert root.tag == "{http://www.w3.org/2005/Atom}feed"
    assert root.findtext("atom:title", namespaces=atom_ns) == CONFIG.APP_NAME
    assert root.findtext("atom:subtitle", namespaces=atom_ns) == "Essays and notes built with Lagniappe."
    entries = root.findall("atom:entry", namespaces=atom_ns)
    assert len(entries) == 1
    assert entries[0].findtext("atom:title", namespaces=atom_ns) == "Why App Engine"
    assert entries[0].findtext("atom:published", namespaces=atom_ns) == "2026-12-01T12:00:00Z"

    not_modified = http_client.get("/public/feed.xml", headers={"If-None-Match": etag})
    assert not_modified.status_code == 304
    assert not_modified.data == b""
    assert not_modified.headers["ETag"] == etag
    assert not_modified.headers["Cache-Control"] == "public, max-age=900"

    # Feed returns 404 when disabled or when public homepage is disabled.
    snapshot["feed_enabled"] = False
    assert http_client.get("/public/feed.xml").status_code == 404
    snapshot["feed_enabled"] = True
    snapshot["site_directory"] = False
    assert http_client.get("/public/feed.xml").status_code == 404

    # Public document width, automatic ToC (>= 3 H2/H3), and footer links/RSS.
    page, _task, _file, _asset = _wire_page_and_file(monkeypatch)
    page.db["public"] = True
    page.db["public_id"] = "tocdoc1"
    page.db["active"] = True
    monkeypatch.setattr(database_get, "public_pages", lambda pid: [page] if pid == "tocdoc1" else [])
    monkeypatch.setattr(Entities, "fetch", lambda *items, **kwargs: list(items))
    monkeypatch.setattr(
        public_page_service,
        "runtime_settings",
        lambda: {
            "PUBLIC_DIRECTORY_ENABLED": True,
            "PUBLIC_PAGE_INDEXING": False,
            "PUBLIC_FEED_ENABLED": True,
            "PUBLIC_HOME_INTRO": "Essays and notes built with Lagniappe.",
            "PUBLIC_HOME_LINKS": snapshot["home_links"],
        },
    )

    # Fewer than 3 headings: max-w-5xl measure, no ToC rendered.
    monkeypatch.setattr(
        public_page_service,
        "public_document_html",
        lambda *_args, **_kwargs: (
            sanitize_public_document_html(
                "<h2>One</h2><p>Alpha</p><h2>Two</h2><p>Beta</p>",
                [],
                heading_anchors=True,
            ),
            [],
        ),
    )
    short_resp = http_client.get("/pages/public/tocdoc1")
    assert short_resp.status_code == 200
    short_html = short_resp.get_data(as_text=True)
    assert "max-w-5xl" in short_html
    assert "min-[88rem]:max-w-[84rem]" not in short_html
    assert 'data-role="public-toc"' not in short_html
    assert 'data-role="public-toc-mobile"' not in short_html

    # 3+ top-level H2/H3 headings (plus a heading inside <details> that must be skipped).
    monkeypatch.setattr(
        public_page_service,
        "public_document_html",
        lambda *_args, **_kwargs: (
            sanitize_public_document_html(
                "<h2>Intro</h2><p>First</p>"
                "<h3>Details</h3><p>Second</p>"
                "<h2>Details</h2><p>Third</p>"
                "<details><summary>More</summary><h2>Hidden Heading</h2></details>",
                [],
                heading_anchors=True,
            ),
            [],
        ),
    )
    long_resp = http_client.get("/pages/public/tocdoc1")
    assert long_resp.status_code == 200
    long_soup = BeautifulSoup(long_resp.get_data(as_text=True), "html.parser")
    nav_inner = long_soup.select_one("nav.main-nav > div")
    assert nav_inner is not None
    assert "min-[88rem]:max-w-[84rem]" in (nav_inner.get("class") or [])
    assert long_soup.select_one('link[rel="alternate"][type="application/atom+xml"]') is not None
    desktop_toc = long_soup.select_one('nav[data-role="public-toc"]')
    mobile_toc = long_soup.select_one('details[data-role="public-toc-mobile"]')
    assert desktop_toc is not None
    assert mobile_toc is not None
    toc_targets = [
        (a.get("data-toc-target"), a.get("href"), a.get_text(strip=True))
        for a in desktop_toc.select("a[data-toc-target]")
    ]
    assert [
        (a.get("data-toc-target"), a.get("href"), a.get_text(strip=True))
        for a in mobile_toc.select("a")
    ] == toc_targets
    assert toc_targets == [
        ("intro", "#intro", "Intro"),
        ("details", "#details", "Details"),
        ("details-2", "#details-2", "Details"),
    ]

    # Multi-H1 documents keep H1s in the ToC with relative indentation and preserve text-align.
    monkeypatch.setattr(
        public_page_service,
        "public_document_html",
        lambda *_args, **_kwargs: (
            sanitize_public_document_html(
                '<h1>Why Not React?</h1>'
                '<blockquote><p style="text-align: right">— Neon</p></blockquote>'
                '<h2>My Background</h2>'
                '<h3>Early Days</h3>'
                '<h1>The End</h1>',
                [],
                heading_anchors=True,
            ),
            [],
        ),
    )
    multi_h1_resp = http_client.get("/pages/public/tocdoc1")
    assert multi_h1_resp.status_code == 200
    multi_soup = BeautifulSoup(multi_h1_resp.get_data(as_text=True), "html.parser")
    quote_p = multi_soup.select_one("#content blockquote p")
    assert quote_p is not None and quote_p.get("style") == "text-align:right"
    multi_links = multi_soup.select('nav[data-role="public-toc"] a[data-toc-target]')
    assert [(a.get("data-toc-target"), a.get_text(strip=True)) for a in multi_links] == [
        ("why-not-react", "Why Not React?"),
        ("my-background", "My Background"),
        ("early-days", "Early Days"),
        ("the-end", "The End"),
    ]
    assert "pl-3" in (multi_links[0].get("class") or [])
    assert "pl-6" in (multi_links[1].get("class") or [])
    assert "pl-8" in (multi_links[2].get("class") or [])
    assert "pl-3" in (multi_links[3].get("class") or [])
    content = long_soup.select_one("#content")
    assert content is not None
    assert content.select_one("h2#intro") is not None
    assert content.select_one("h3#details") is not None
    assert content.select_one("h2#details-2") is not None
    assert "Hidden Heading" not in desktop_toc.get_text()
    top_link = desktop_toc.select_one('a[data-role="public-toc-top"]')
    assert top_link is not None
    assert top_link.get("href") == "#main"
    assert mobile_toc.select_one('a[data-role="public-toc-top"]') is None

    footer = long_soup.select_one('footer[data-role="public-footer"]')
    assert footer is not None
    footer_links = footer.select_one('nav[data-role="public-footer-links"]')
    assert footer_links is not None
    assert footer_links.select_one('a[href="https://github.com/example/lagniappe"]') is not None
    assert footer_links.select_one('a[href="/manual/"]') is not None
    assert footer_links.select_one('a[data-role="public-feed-link"]') is not None


def test_site_settings_public_pages_route_persists_split_settings_and_validates_links(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    import json
    from lagniappe.core.tools import cache as core_cache
    from lagniappe.core.tools.database import site as site_database
    from lagniappe.web.routes.home import site as site_routes

    actor = _make_actor(is_admin=True, can_publish=True)
    actor.email = "owner@example.test"
    actor.has_permission = lambda *_args, **_kwargs: True
    actor.authorization_fingerprint = "fp-owner"
    monkeypatch.setattr(web_auth, "_load_request_context", lambda *_a, **_k: (actor, {}))
    monkeypatch.setattr(web_auth, "authenticated_user", lambda: actor)
    monkeypatch.setattr(site_routes, "current_user", actor)

    saved: list[dict[str, object]] = []
    invalidations: list[bool] = []
    monkeypatch.setattr(
        public_page_service,
        "runtime_settings",
        lambda **_kwargs: {
            "PUBLIC_DIRECTORY_ENABLED": False,
            "PUBLIC_PAGE_INDEXING": False,
            "PUBLIC_FEED_ENABLED": False,
            "PUBLIC_HOME_INTRO": "",
            "PUBLIC_HOME_LINKS": [],
        },
    )
    monkeypatch.setattr(site_database, "save_public_pages", lambda payload: saved.append(dict(payload)))
    monkeypatch.setattr(
        core_cache,
        "invalidate_public_discovery",
        lambda: invalidations.append(True),
    )

    with http_client.session_transaction() as sess, flask_app.test_request_context("/"):
        csrf_token = generate_csrf()
        from flask import session as req_session

        sess["csrf_token"] = req_session["csrf_token"]
        sess[web_auth.LOGIN_USER_KEY] = actor.email
    csrf_headers = {"X-CSRFToken": csrf_token, "X-Lagniappe-Request": "true"}

    # Invalid link URL returns 422 and does not persist.
    invalid_resp = http_client.post(
        "/l/site-settings/public-pages",
        data={
            "PUBLIC_DIRECTORY_ENABLED": "true",
            "PUBLIC_PAGE_INDEXING": "false",
            "PUBLIC_FEED_ENABLED": "false",
            "PUBLIC_HOME_INTRO": "Hello",
            "PUBLIC_HOME_LINKS": json.dumps(
                [{"label": "Bad", "url": "javascript:alert(1)"}]
            ),
        },
        headers=csrf_headers,
    )
    assert invalid_resp.status_code == 422
    assert saved == []
    assert invalidations == []

    # Valid split payload persists and invalidates public discovery cache.
    valid_resp = http_client.post(
        "/l/site-settings/public-pages",
        data={
            "PUBLIC_DIRECTORY_ENABLED": "true",
            "PUBLIC_PAGE_INDEXING": "false",
            "PUBLIC_FEED_ENABLED": "true",
            "PUBLIC_HOME_INTRO": "Field notes and public guides.",
            "PUBLIC_HOME_LINKS": json.dumps(
                [
                    {"label": "GitHub", "url": "https://github.com/example/lagniappe"},
                    {"label": "Manual", "url": "/manual/"},
                ]
            ),
        },
        headers=csrf_headers,
    )
    assert valid_resp.status_code == 200
    expected = {
        "PUBLIC_DIRECTORY_ENABLED": True,
        "PUBLIC_PAGE_INDEXING": False,
        "PUBLIC_FEED_ENABLED": True,
        "PUBLIC_HOME_INTRO": "Field notes and public guides.",
        "PUBLIC_HOME_LINKS": [
            {"label": "GitHub", "url": "https://github.com/example/lagniappe"},
            {"label": "Manual", "url": "/manual/"},
        ],
    }
    assert valid_resp.json["public_pages"] == expected
    assert saved == [expected]
    assert invalidations == [True]


def test_public_slugs_serve_redirect_claim_preserve_private_and_release(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    from bs4 import BeautifulSoup
    from lagniappe.core.tools.database import public_slugs
    from lagniappe.core.tools.files.html import sanitize_public_document_html

    page, _task, file, _asset = _wire_page_and_file(
        monkeypatch,
        mimetype=ARTIFACT_MIMETYPE,
        filename="alternatives.html",
        content=b"<h1>Alternatives</h1>",
    )
    page.db["active"] = True
    page.db["public_id"] = "pgslug1"
    file.db["active"] = True
    file.db["public_id"] = "flslug1"
    actor = _make_actor(is_admin=True, can_publish=True)
    monkeypatch.setattr(web_auth, "authenticated_user", lambda: actor)
    monkeypatch.setattr(file_routes, "authenticated_user", lambda: actor)
    monkeypatch.setattr(page_routes, "authenticated_user", lambda: actor)
    monkeypatch.setattr(file_routes, "abort_public_user_action", lambda: None)
    monkeypatch.setattr(Entities, "save", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        public_page_service,
        "runtime_settings",
        lambda **_kwargs: {
            "PUBLIC_DIRECTORY_ENABLED": True,
            "PUBLIC_PAGE_INDEXING": True,
        },
    )
    monkeypatch.setattr(public_page_service, "document_images", lambda _p: [])
    monkeypatch.setattr(
        public_page_service,
        "public_document_html",
        lambda *_args, **_kwargs: (
            sanitize_public_document_html("<p>Slugged article</p>", [], heading_anchors=True),
            [],
        ),
    )

    claims: dict[str, dict[str, object]] = {}

    def fake_claim(slug, *, entity_key, entity_kind, public_id=None):
        existing = claims.get(slug)
        if existing and existing["entity_key"] != entity_key:
            raise public_slugs.PublicSlugConflictError("That public URL slug is already in use.")
        claims[slug] = {
            "entity_key": entity_key,
            "entity_kind": entity_kind,
            "public_id": public_id or "",
        }

    def fake_release(slug, *, entity_key):
        existing = claims.get(slug)
        if existing and existing["entity_key"] == entity_key:
            claims.pop(slug, None)

    monkeypatch.setattr(public_slugs, "claim_slug", fake_claim)
    monkeypatch.setattr(public_slugs, "release_slug", fake_release)
    monkeypatch.setattr(public_slugs, "get_claim", lambda slug: claims.get(slug))

    with http_client.session_transaction() as sess, flask_app.test_request_context("/"):
        csrf_token = generate_csrf()
        from flask import session as req_session

        sess["csrf_token"] = req_session["csrf_token"]
    csrf_headers = {"X-CSRFToken": csrf_token}

    # 1. Publish Page with custom slug.
    monkeypatch.setattr(web_auth, "_load_request_context", lambda *_a, **_k: (actor, page))
    resp_page = http_client.put(
        "/pages/page-key/visibility",
        data={
            "visibility": "public",
            "public-settings-present": "true",
            "allow-indexing": "true",
            "show-in-directory": "true",
            "public-slug": "Why-App-Engine",
            "public-title": "Why App Engine?",
        },
        headers=csrf_headers,
    )
    assert resp_page.status_code == 200
    assert page.public_settings["slug"] == "why-app-engine"
    assert 'data-url="/public/why-app-engine"' in resp_page.get_data(as_text=True)
    assert claims["why-app-engine"]["entity_kind"] == "page"

    # 2. Reserved slug rejected with 422.
    bad_slug = http_client.put(
        "/pages/page-key/visibility",
        data={
            "visibility": "public",
            "public-settings-present": "true",
            "public-slug": "feed",
        },
        headers=csrf_headers,
    )
    assert bad_slug.status_code == 422
    assert "reserved" in bad_slug.get_data(as_text=True).lower()

    # 3. File cannot steal Page's slug (422), then claims its own slug.
    monkeypatch.setattr(web_auth, "_load_request_context", lambda *_a, **_k: (actor, file))
    conflict_file = http_client.put(
        "/files/file-key/visibility",
        data={
            "visibility": "public",
            "public-settings-present": "true",
            "public-slug": "why-app-engine",
        },
        headers=csrf_headers,
    )
    assert conflict_file.status_code == 422
    assert "already in use" in conflict_file.get_data(as_text=True).lower()

    resp_file = http_client.put(
        "/files/file-key/visibility",
        data={
            "visibility": "public",
            "public-settings-present": "true",
            "allow-indexing": "true",
            "show-in-directory": "true",
            "public-slug": "alternatives",
            "public-title": "Lagniappe Alternatives",
        },
        headers=csrf_headers,
    )
    assert resp_file.status_code == 200
    assert file.public_settings["slug"] == "alternatives"
    assert 'data-url="/public/alternatives"' in resp_file.get_data(as_text=True)

    # 4. Serving /public/<slug> and 302 redirects from default public ID URLs.
    monkeypatch.setattr(database_get, "public_pages", lambda pid: [page] if pid == "pgslug1" else [])
    monkeypatch.setattr(database_get, "public_files", lambda pid: [file] if pid == "flslug1" else [])
    monkeypatch.setattr(Entities, "fetch", lambda *items, **_kw: list(items))
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda key, **_kw: page if key == page.key else (file if key == file.key else None),
    )

    page_redirect = http_client.get("/pages/public/pgslug1")
    assert page_redirect.status_code == 302
    assert page_redirect.headers["Location"] == "/public/why-app-engine"

    slug_page_resp = http_client.get("/public/why-app-engine")
    assert slug_page_resp.status_code == 200
    page_soup = BeautifulSoup(slug_page_resp.get_data(as_text=True), "html.parser")
    canonical = page_soup.select_one('link[rel="canonical"]')
    assert canonical is not None and canonical.get("href", "").endswith("/public/why-app-engine")

    file_redirect = http_client.get("/files/public/flslug1")
    assert file_redirect.status_code == 302
    assert file_redirect.headers["Location"] == "/public/alternatives"

    slug_file_resp = http_client.get("/public/alternatives")
    assert slug_file_resp.status_code == 200
    file_soup = BeautifulSoup(slug_file_resp.get_data(as_text=True), "html.parser")
    file_canonical = file_soup.select_one('link[rel="canonical"]')
    assert file_canonical is not None and file_canonical.get("href", "").endswith("/public/alternatives")

    # 5. Toggling Page private preserves slug reservation while returning 404 on both routes.
    monkeypatch.setattr(web_auth, "_load_request_context", lambda *_a, **_k: (actor, page))
    private_resp = http_client.put(
        "/pages/page-key/visibility",
        data={
            "visibility": "private",
            "public-settings-present": "true",
            "public-slug": "why-app-engine",
        },
        headers=csrf_headers,
    )
    assert private_resp.status_code == 200
    assert page.is_public is False
    assert page.public_settings["slug"] == "why-app-engine"
    assert "why-app-engine" in claims
    assert http_client.get("/public/why-app-engine").status_code == 404
    assert http_client.get("/pages/public/pgslug1").status_code == 404

    # 6. Clearing slug releases the claim.
    clear_resp = http_client.put(
        "/pages/page-key/visibility",
        data={
            "visibility": "private",
            "public-settings-present": "true",
            "public-slug": "",
        },
        headers=csrf_headers,
    )
    assert clear_resp.status_code == 200
    assert page.public_settings["slug"] is None
    assert "why-app-engine" not in claims

    # 7. Restricted owner page fails closed for /public/<file_slug> and /files/public/<id>.
    page.db["restricted_to"] = ["admin"]
    assert http_client.get("/public/alternatives").status_code == 404
    assert http_client.get("/files/public/flslug1").status_code == 404


def test_public_file_preview_image_picker_upload_serving_and_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    from io import BytesIO
    import json
    from bs4 import BeautifulSoup
    from PIL import Image
    from lagniappe.core.definitions.asset import ImageAsset
    from lagniappe.core.mixins.assets import AssetMixin

    page, _task, file, main_asset = _wire_page_and_file(
        monkeypatch,
        mimetype=ARTIFACT_MIMETYPE,
        filename="explorer.html",
        content=b"<h1>Explorer</h1>",
    )
    page.db["active"] = True
    page.db["public"] = False  # Owning page is PRIVATE!
    file.db["active"] = True
    file.db["public"] = True
    file.db["public_id"] = "artprev1"

    # Exercise real AssetMixin storage for page/file preview assets while keeping main_asset mocked.
    monkeypatch.setattr(type(page), "assets", AssetMixin.assets)
    monkeypatch.setattr(type(page), "get_asset", AssetMixin.get_asset)
    monkeypatch.setattr(type(file), "assets", AssetMixin.assets)
    monkeypatch.setattr(
        type(file),
        "get_asset",
        lambda self, name: main_asset if name == "file" else AssetMixin.get_asset(self, name),
    )

    # Build real PNG bytes for owning page doc image and custom upload.
    doc_png = BytesIO()
    Image.new("RGBA", (120, 80), color=(40, 120, 200, 255)).save(doc_png, format="PNG")
    doc_png_bytes = doc_png.getvalue()

    upload_jpg = BytesIO()
    Image.new("RGB", (200, 120), color=(200, 60, 40)).save(upload_jpg, format="JPEG")
    upload_jpg_bytes = upload_jpg.getvalue()

    stored_blobs: dict[str, bytes] = {}
    deleted_blobs: list[tuple[str, str]] = []

    def fake_save_file(content, path, content_type, visibility):
        content.seek(0)
        data = content.read()
        stored_blobs[path] = data
        return SimpleNamespace(size=len(data), generation="1")

    def fake_download_file(path, visibility, **_kwargs):
        return stored_blobs.get(path)

    def fake_delete_file(path, visibility):
        stored_blobs.pop(path, None)
        deleted_blobs.append((path, visibility))

    monkeypatch.setattr(database_assets, "save_file", fake_save_file)
    monkeypatch.setattr(database_assets, "download_file", fake_download_file)
    monkeypatch.setattr(database_assets, "delete_file", fake_delete_file)

    doc_asset = ImageAsset(
        {"path": "page_image_1.png", "visibility": "private", "fingerprint": "docfp12345678", "size": len(doc_png_bytes)},
        name="image_1",
        entity=page,
    )
    stored_blobs["page_image_1.png"] = doc_png_bytes
    page.assets["image_1"] = doc_asset.definition
    page.db["assets"] = json.dumps(page.assets)
    monkeypatch.setattr(
        public_page_service,
        "document_images",
        lambda p: [
            public_page_service.DocumentImage(
                name="image_1",
                url="/assets/page/image_1.png",
                alt="Chart preview",
                content_type="image/png",
                fingerprint="docfp12345678",
                extension="png",
            )
        ] if p is page else [],
    )
    monkeypatch.setattr(
        public_page_service,
        "document_image_names",
        lambda p: frozenset({"image_1"}) if p is page else frozenset(),
    )

    actor = _make_actor(is_admin=True, can_publish=True)
    actor.authorization_fingerprint = "fp-admin"
    monkeypatch.setattr(web_auth, "authenticated_user", lambda: actor)
    monkeypatch.setattr(file_routes, "authenticated_user", lambda: actor)
    monkeypatch.setattr(file_routes, "abort_public_user_action", lambda: None)
    monkeypatch.setattr(web_auth, "_load_request_context", lambda *_a, **_k: (actor, file))
    from lagniappe.core.tools.database import site as site_database

    monkeypatch.setattr(site_database, "key", lambda name: _make_key("site", 1))
    monkeypatch.setattr(Entities, "save", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        public_page_service,
        "runtime_settings",
        lambda **_kwargs: {
            "PUBLIC_DIRECTORY_ENABLED": True,
            "PUBLIC_PAGE_INDEXING": True,
        },
    )
    monkeypatch.setattr(database_get, "public_files", lambda pid: [file] if pid == "artprev1" else [])
    monkeypatch.setattr(Entities, "fetch", lambda *items, **_kw: list(items))

    with http_client.session_transaction() as sess, flask_app.test_request_context("/"):
        csrf_token = generate_csrf()
        from flask import session as req_session

        sess["csrf_token"] = req_session["csrf_token"]
    csrf_headers = {"X-CSRFToken": csrf_token}

    # 1. GET /files/<key>/visibility exposes upload flag and owning page's image option.
    settings_resp = http_client.get("/files/file-key/visibility")
    assert settings_resp.status_code == 200
    settings_html = settings_resp.get_data(as_text=True)
    assert 'data-allow-preview-upload="true"' in settings_html
    assert "page_doc:image_1" in settings_html

    # 2. Pick owning page document image (works even though owning page is PRIVATE, no leakage).
    pick_resp = http_client.put(
        "/files/file-key/visibility",
        data={
            "visibility": "public",
            "public-settings-present": "true",
            "preview-image-asset": "page_doc:image_1",
        },
        headers=csrf_headers,
    )
    assert pick_resp.status_code == 200
    assert file.public_settings["preview_image_asset"] == "page_doc:image_1"

    public_view = http_client.get("/files/public/artprev1")
    assert public_view.status_code == 200
    soup = BeautifulSoup(public_view.get_data(as_text=True), "html.parser")
    og_img = soup.select_one('meta[property="og:image"]')
    tw_card = soup.select_one('meta[name="twitter:card"]')
    assert og_img is not None and "/files/public/artprev1/preview?v=docfp1234567" in og_img.get("content", "")
    assert tw_card is not None and tw_card.get("content") == "summary_large_image"
    assert "Secret Owner Page" not in public_view.get_data(as_text=True)

    preview_resp = http_client.get("/files/public/artprev1/preview")
    assert preview_resp.status_code == 200
    assert preview_resp.mimetype == "image/png"
    assert preview_resp.data == doc_png_bytes
    assert preview_resp.headers["Cache-Control"] == "public, max-age=300"
    assert "Cookie" not in preview_resp.headers.get("Vary", "")
    assert "Set-Cookie" not in preview_resp.headers
    preview_etag = preview_resp.headers["ETag"]
    assert preview_etag.startswith('"') and preview_etag.endswith('"')

    preview_304 = http_client.get(
        "/files/public/artprev1/preview",
        headers={"If-None-Match": preview_etag},
    )
    assert preview_304.status_code == 304
    assert preview_304.data == b""
    assert preview_304.headers["ETag"] == preview_etag
    assert preview_304.headers["Cache-Control"] == "public, max-age=300"
    assert "Cookie" not in preview_304.headers.get("Vary", "")

    head_preview = http_client.head("/files/public/artprev1/preview")
    assert head_preview.status_code == 200
    assert head_preview.headers["Content-Length"] == str(len(doc_png_bytes))
    assert head_preview.headers["ETag"] == preview_etag
    assert head_preview.headers["Cache-Control"] == "public, max-age=300"

    # 3. Invalid custom upload (SVG) is rejected with 422.
    bad_upload = http_client.put(
        "/files/file-key/visibility",
        data={
            "visibility": "public",
            "public-settings-present": "true",
            "preview-image-upload": (BytesIO(b"<svg></svg>"), "bad.svg", "image/svg+xml"),
        },
        content_type="multipart/form-data",
        headers=csrf_headers,
    )
    assert bad_upload.status_code == 422
    assert "PNG, JPEG, GIF, or WebP" in bad_upload.get_data(as_text=True)

    # 4. Valid custom preview upload saves asset, selects file:public_preview, and serves via /preview.
    upload_resp = http_client.put(
        "/files/file-key/visibility",
        data={
            "visibility": "public",
            "public-settings-present": "true",
            "preview-image-upload": (BytesIO(upload_jpg_bytes), "cover.jpg", "image/jpeg"),
        },
        content_type="multipart/form-data",
        headers=csrf_headers,
    )
    assert upload_resp.status_code == 200
    assert file.public_settings["preview_image_asset"] == "file:public_preview"
    assert 'data-has-uploaded-preview="true"' in upload_resp.get_data(as_text=True)

    custom_preview = http_client.get("/files/public/artprev1/preview")
    assert custom_preview.status_code == 200
    assert custom_preview.mimetype == "image/jpeg"
    assert len(custom_preview.data) > 0

    # 5. Fails closed when file becomes private or owning page becomes restricted.
    file.db["public"] = False
    assert http_client.get("/files/public/artprev1/preview").status_code == 404
    file.db["public"] = True
    page.db["restricted_to"] = ["admin"]
    assert http_client.get("/files/public/artprev1/preview").status_code == 404
    page.db.pop("restricted_to", None)

    # 6. Removing uploaded preview cleans up blob and clears preview_image_asset.
    remove_resp = http_client.put(
        "/files/file-key/visibility",
        data={
            "visibility": "public",
            "public-settings-present": "true",
            "preview-image-asset": "file:public_preview",
            "remove-preview-image": "true",
        },
        headers=csrf_headers,
    )
    assert remove_resp.status_code == 200
    assert file.public_settings["preview_image_asset"] is None
    assert "public_preview" not in file.assets
    assert len(deleted_blobs) == 1
    assert http_client.get("/files/public/artprev1/preview").status_code == 404


def test_public_image_lru_cache_etag_headers_and_revocation(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    from lagniappe import CONFIG
    from lagniappe.core.definitions.asset import ImageAsset
    from lagniappe.core.tools import cache as core_cache
    from lagniappe.core.tools.email.notifications import presence

    page, _task, _file, _asset = _wire_page_and_file(monkeypatch)
    page.db["public"] = True
    page.db["public_id"] = "pubimg1"
    page.db["active"] = True

    img_v1 = b"\x89PNG\r\n\x1a\nv1-diagram-bytes"
    img_v2 = b"\x89PNG\r\n\x1a\nv2-updated-diagram-bytes"
    stored_blobs = {1001: img_v1, 1002: img_v2}
    download_calls = []

    def blob(path, *, generation=None):
        def download_as_bytes():
            download_calls.append((path, generation))
            return stored_blobs[generation if generation is not None else 1002]

        return SimpleNamespace(download_as_bytes=download_as_bytes)

    monkeypatch.setattr(
        database_assets, "DATA", SimpleNamespace(bucket=lambda _: SimpleNamespace(blob=blob))
    )
    monkeypatch.setattr(
        database_get,
        "public_pages",
        lambda pid: [page] if pid == "pubimg1" else [],
    )
    monkeypatch.setattr(Entities, "fetch", lambda *items, **_kw: list(items))
    monkeypatch.setattr(
        public_page_service,
        "document_image_names",
        lambda p: frozenset({"image_1"}) if p is page else frozenset(),
    )

    doc_asset = ImageAsset(
        {
            "path": "page_image_1.png",
            "visibility": "private",
            "generation": "1001",
            "fingerprint": "fp-v1",
            "size": len(img_v1),
        },
        name="image_1",
        entity=page,
    )
    page.test_spec["assets"] = {"image_1": doc_asset}

    # First GET downloads from GCS and warms the in-process LRU with public caching headers.
    first = http_client.get("/pages/public/pubimg1/images/image_1.png")
    assert first.status_code == 200
    assert first.mimetype == "image/png"
    assert first.data == img_v1
    assert first.headers["Cache-Control"] == "public, max-age=300"
    assert "Cookie" not in first.headers.get("Vary", "")
    assert "Set-Cookie" not in first.headers
    etag_v1 = first.headers["ETag"]
    assert etag_v1.startswith('"') and etag_v1.endswith('"')
    assert download_calls == [("page_image_1.png", 1001)]

    # Second GET hits the in-process LRU without downloading from GCS again.
    second = http_client.get("/pages/public/pubimg1/images/image_1.png")
    assert second.status_code == 200
    assert second.data == img_v1
    assert second.headers["ETag"] == etag_v1
    assert second.headers["Cache-Control"] == "public, max-age=300"
    assert len(download_calls) == 1

    # Conditional GET (strong and weak ETag) short-circuits to 304 without downloading.
    for validator in (etag_v1, f"W/{etag_v1}"):
        not_modified = http_client.get(
            "/pages/public/pubimg1/images/image_1.png",
            headers={"If-None-Match": validator},
        )
        assert not_modified.status_code == 304
        assert not_modified.data == b""
        assert not_modified.headers["ETag"] == etag_v1
        assert not_modified.headers["Cache-Control"] == "public, max-age=300"
        assert "Cookie" not in not_modified.headers.get("Vary", "")
    assert len(download_calls) == 1

    # HEAD returns Content-Length, ETag, and public Cache-Control without downloading.
    head_resp = http_client.head("/pages/public/pubimg1/images/image_1.png")
    assert head_resp.status_code == 200
    assert head_resp.data == b""
    assert head_resp.headers["Content-Length"] == str(len(img_v1))
    assert head_resp.headers["ETag"] == etag_v1
    assert head_resp.headers["Cache-Control"] == "public, max-age=300"
    assert len(download_calls) == 1

    # Even when a signed-in visitor fetches a public image, session headers and
    # notification state stay isolated from the publicly cacheable response.
    notif_reads: list[str] = []
    activity_calls: list[str] = []
    monkeypatch.setattr(
        core_cache,
        "take_recorded_notification_state",
        lambda key: (notif_reads.append(key), {"unread": 3})[1],
    )
    monkeypatch.setattr(
        presence,
        "record_site_activity",
        lambda key: activity_calls.append(key),
    )
    signed_in_client = flask_app.test_client()
    with signed_in_client.session_transaction() as sess:
        sess.permanent = True
        sess["_user_id"] = "admin@example.test"
        sess[CONFIG.LOGIN_USER_KEY] = "user-key-1"
    signed_in_resp = signed_in_client.get("/pages/public/pubimg1/images/image_1.png")
    assert signed_in_resp.status_code == 200
    assert signed_in_resp.headers["Cache-Control"] == "public, max-age=300"
    assert "X-Lagniappe-Notification-State" not in signed_in_resp.headers
    assert "Set-Cookie" not in signed_in_resp.headers
    assert "Cookie" not in signed_in_resp.headers.get("Vary", "")
    assert notif_reads == []
    assert activity_calls == []

    # Updating the blob version invalidates both the LRU key and ETag immediately.
    doc_asset_v2 = ImageAsset(
        {
            "path": "page_image_1.png",
            "visibility": "private",
            "generation": "1002",
            "fingerprint": "fp-v2",
            "size": len(img_v2),
        },
        name="image_1",
        entity=page,
    )
    page.test_spec["assets"] = {"image_1": doc_asset_v2}
    updated = http_client.get(
        "/pages/public/pubimg1/images/image_1.png",
        headers={"If-None-Match": etag_v1},
    )
    assert updated.status_code == 200
    assert updated.data == img_v2
    assert updated.headers["ETag"] != etag_v1
    assert download_calls == [("page_image_1.png", 1001), ("page_image_1.png", 1002)]

    # Revoking public access or adding a restriction fails closed immediately, even when warm.
    page.db["public"] = False
    revoked_private = http_client.get("/pages/public/pubimg1/images/image_1.png")
    assert revoked_private.status_code == 404
    assert revoked_private.headers["Cache-Control"] == "private, no-cache"

    page.db["public"] = True
    page.db["restricted_to"] = ["admin"]
    revoked_restricted = http_client.get("/pages/public/pubimg1/images/image_1.png")
    assert revoked_restricted.status_code == 404
    assert revoked_restricted.headers["Cache-Control"] == "private, no-cache"


def test_public_binary_cache_bounds_eviction_and_unversioned_bypass(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    from lagniappe.core.definitions.asset import ImageAsset
    from lagniappe.web import responses

    lru = responses._PublicBinaryCache(max_bytes=10, max_entry_bytes=6)
    lru.set(("gs://b/a", "1"), b"12345")
    lru.set(("gs://b/b", "1"), b"abcde")
    assert lru.total_bytes == 10

    # Reading "a" refreshes its recency so inserting "c" evicts "b", not "a".
    assert lru.get(("gs://b/a", "1")) == b"12345"
    lru.set(("gs://b/c", "1"), b"xyz")
    assert lru.get(("gs://b/b", "1")) is None
    assert lru.get(("gs://b/a", "1")) == b"12345"
    assert lru.get(("gs://b/c", "1")) == b"xyz"
    assert lru.total_bytes == 8

    # Oversize and empty payloads are ignored without evicting warm entries.
    lru.set(("gs://b/big", "1"), b"0123456")
    lru.set(("gs://b/empty", "1"), b"")
    assert lru.get(("gs://b/big", "1")) is None
    assert lru.get(("gs://b/a", "1")) == b"12345"
    assert lru.total_bytes == 8

    # Overwriting an existing key updates byte accounting without double-counting.
    lru.set(("gs://b/c", "1"), b"xy")
    assert lru.total_bytes == 7

    # Assets lacking both generation and fingerprint bypass the LRU and omit ETag.
    page, _task, _file, _asset = _wire_page_and_file(monkeypatch)
    page.db["public"] = True
    page.db["public_id"] = "pubimg2"
    page.db["active"] = True
    downloads = 0

    def fake_download(_path: str, _visibility: str) -> bytes:
        nonlocal downloads
        downloads += 1
        return f"raw-v{downloads}".encode()

    monkeypatch.setattr(database_assets, "download_file", fake_download)
    monkeypatch.setattr(
        database_get,
        "public_pages",
        lambda pid: [page] if pid == "pubimg2" else [],
    )
    monkeypatch.setattr(Entities, "fetch", lambda *items, **_kw: list(items))
    monkeypatch.setattr(
        public_page_service,
        "document_image_names",
        lambda p: frozenset({"image_1"}) if p is page else frozenset(),
    )
    unversioned = ImageAsset(
        {"path": "unversioned.png", "visibility": "private"},
        name="image_1",
        entity=page,
    )
    page.test_spec["assets"] = {"image_1": unversioned}

    r1 = http_client.get("/pages/public/pubimg2/images/image_1.png")
    r2 = http_client.get("/pages/public/pubimg2/images/image_1.png")
    assert r1.status_code == 200 and r1.data == b"raw-v1"
    assert r2.status_code == 200 and r2.data == b"raw-v2"
    assert r1.headers["Cache-Control"] == "public, max-age=300"
    assert "ETag" not in r1.headers
    assert downloads == 2
