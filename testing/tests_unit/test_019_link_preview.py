from types import SimpleNamespace

from google.cloud.datastore import Key
import pytest

from lagniappe.core.entities import Entities
from lagniappe.core.definitions import Action
from lagniappe.core.tools.files.constants import ARTIFACT_MIMETYPE
from lagniappe.core.tools.http import HTML_METADATA_POLICY, OutboundResult, OutboundStatus
from lagniappe.core.tools.links import preview as link_preview
from lagniappe.core.tools.database import get as database_get
from testing.utility.test_entities import TestUser as UtilityTestUser


class PreviewEntity(SimpleNamespace):
    def allowed(self, action, user=None):
        assert action is Action.VIEW
        assert user is not None
        return self.is_allowed


def _entity(kind="project", allowed=True):
    return PreviewEntity(
        kind=kind,
        name="Preview Target",
        description="A target description",
        is_allowed=allowed,
    )


def _project(allowed=True):
    project = _entity(kind="project", allowed=allowed)
    project.model_tasks = [SimpleNamespace(urlsafe_key="model-key", name="Inspections")]
    return project


def test_internal_preview_returns_allowed_entity_metadata(monkeypatch):
    entity = _entity()
    monkeypatch.setattr(
        link_preview.Entities,
        "fetch_one",
        lambda key, request: entity if key == "project-key" else None,
    )

    preview = link_preview.preview_for_url(
        "/projects/project-key?from=editor#notes",
        user=object(),
        base_url="https://app.test/",
    )

    assert preview == {
        "title": "Preview Target",
        "description": "A target description",
        "url": "/projects/project-key?from=editor#notes",
        "display_url": "/projects/project-key?from=editor#notes",
        "kind": "project",
        "internal": True,
    }


@pytest.mark.parametrize("kind", ["task", "file"])
def test_task_preview_loads_page_form_before_permission_check(monkeypatch, kind):
    def stored(entity_type, name):
        entity = entity_type(Key(entity_type.entity_kind, name, project="preview-unit-test"))
        entity._db = {"name": name, "hash": name, "kind": entity.entity_kind,
                     "type": entity.entity_kind, "requires": ["pages"]}
        return entity

    form = stored(Entities.FORM, "Members form")
    form.db["restricted_to"] = ["members"]
    page = stored(Entities.PAGE, "Preview page")
    page.form = form
    task = stored(Entities.TASK, "Preview Target")
    task.page = page
    entity = task
    if kind == "file":
        entity = stored(Entities.FILE, "Preview Target")
        entity.task = task
    viewer = UtilityTestUser(owner=False, permissions={"pages": "EDIT"})
    viewer.db["belongs_to"] = ["members"]
    page.properties.form.unset()
    page.properties.form._attached = {}
    original_fetch = link_preview.Entities.fetch_one
    def fetch(key, *, request):
        return original_fetch(entity, request=request)
    monkeypatch.setattr(link_preview.Entities, "fetch_one", fetch)
    monkeypatch.setattr(database_get, "entities", lambda keys: [form for key in keys if key == form.key])
    preview = link_preview.preview_for_url(f"/{kind}s/item", user=viewer, base_url="https://app.test/")
    assert preview["title"] == "Preview Target"
    assert page.form is form
    viewer.db["belongs_to"] = []
    denied = link_preview.preview_for_url(f"/{kind}s/item", user=viewer, base_url="https://app.test/")
    assert denied["title"] == "Access Restricted"


def test_internal_status_preview_uses_project_permission(monkeypatch):
    project = _project()
    monkeypatch.setattr(
        link_preview.CONFIG,
        "CUSTOM_DOMAIN",
        "lagniappe.site",
        raising=False,
    )
    monkeypatch.setattr(
        link_preview.Entities,
        "fetch_one",
        lambda key, request: project if key == "project-key" else None,
    )

    preview = link_preview.preview_for_url(
        "https://lagniappe.site/projects/project-key/status/model-key?completed=true",
        user=object(),
        base_url="https://app.test/",
    )

    assert preview == {
        "title": "Completed Inspections",
        "description": "Preview Target task status",
        "url": "/projects/project-key/status/model-key?completed=true",
        "display_url": "/projects/project-key/status/model-key?completed=true",
        "kind": "project",
        "internal": True,
    }
    tab_preview = link_preview.preview_for_url(
        "https://lagniappe.site/projects/project-key?tab=tasks&model=model-key",
        user=object(),
        base_url="https://app.test/",
    )
    assert tab_preview == {
        "title": "Inspections",
        "description": "Preview Target task status",
        "url": "/projects/project-key?tab=tasks&model=model-key",
        "display_url": "/projects/project-key?tab=tasks&model=model-key",
        "kind": "project",
        "internal": True,
    }
    project.is_allowed = False
    denied = link_preview.preview_for_url(
        "https://lagniappe.site/projects/project-key/status/model-key?completed=true",
        user=object(),
        base_url="https://app.test/",
    )
    assert denied["title"] == "Access Restricted"
    assert "Inspections" not in str(denied)
    assert "Preview Target" not in str(denied)


def test_internal_preview_hides_missing_or_forbidden_entities(monkeypatch):
    monkeypatch.setattr(link_preview.Entities, "fetch_one", lambda key, request: None)

    missing = link_preview.preview_for_url(
        "/projects/missing-key",
        user=object(),
        base_url="https://app.test/",
    )
    assert missing["title"] == "Access Restricted"
    assert missing["description"] == "You do not have access to preview this link."

    forbidden = _entity(allowed=False)
    monkeypatch.setattr(
        link_preview.Entities, "fetch_one", lambda key, request: forbidden
    )

    denied = link_preview.preview_for_url(
        "/projects/forbidden-key",
        user=object(),
        base_url="https://app.test/",
    )
    assert denied["title"] == "Access Restricted"
    assert denied["description"] == "You do not have access to preview this link."


def test_public_file_and_page_previews_resolve_published_entities(monkeypatch):
    def stored(entity_type, name):
        entity = entity_type(Key(entity_type.entity_kind, name, project="preview-unit-test"))
        entity._db = {
            "name": name,
            "hash": name,
            "kind": entity.entity_kind,
            "type": entity.entity_kind,
            "requires": ["pages"],
            "active": True,
        }
        return entity

    owner_page = stored(Entities.PAGE, "Guide Page")
    owner_page.db["public"] = True
    owner_page.db["public_id"] = "page42"
    owner_page.db["description"] = "Private internal notes"
    owner_page.db["public_settings"] = {
        "title": "Published Guide",
        "description": "Public guide summary",
    }
    owner_page.form = None

    public_file = stored(Entities.FILE, "Checklist")
    public_file.page = owner_page
    public_file.db["mimetype"] = ARTIFACT_MIMETYPE
    public_file.db["public"] = True
    public_file.db["public_id"] = "39fe2608"
    public_file.db["summary"] = "Interactive checklist artifact"
    public_file.db["public_settings"] = {"title": "Interactive Checklist"}

    public_pdf = stored(Entities.FILE, "Guide PDF")
    public_pdf.page = owner_page
    public_pdf.db["mimetype"] = "application/pdf"
    public_pdf.properties.preview._value = "https://storage.test/guide.pdf"
    public_pdf.db["public"] = True
    public_pdf.db["public_id"] = "pdf456"
    public_pdf.db["summary"] = "Downloadable PDF guide"

    viewer = UtilityTestUser(owner=False, permissions={})
    monkeypatch.setattr(
        link_preview.CONFIG,
        "CUSTOM_DOMAIN",
        "lagniappe.site",
        raising=False,
    )
    monkeypatch.setattr(
        link_preview.database_get,
        "public_files",
        lambda pid: (
            [public_file]
            if pid == "39fe2608"
            else [public_pdf]
            if pid == "pdf456"
            else []
        ),
    )
    monkeypatch.setattr(
        link_preview.database_get,
        "public_pages",
        lambda pid: [owner_page] if pid == "page42" else [],
    )
    original_fetch = link_preview.Entities.fetch
    monkeypatch.setattr(
        link_preview.Entities,
        "fetch",
        lambda *entities, request: original_fetch(*entities, request=request),
    )

    file_preview = link_preview.preview_for_url(
        "/files/public/39fe2608",
        user=viewer,
        base_url="https://app.test/",
    )
    assert file_preview == {
        "title": "Interactive Checklist",
        "description": "Interactive checklist artifact",
        "url": "/files/public/39fe2608",
        "display_url": "/files/public/39fe2608",
        "kind": "file",
        "internal": True,
    }

    domain_file_preview = link_preview.preview_for_url(
        "https://lagniappe.site/files/public/39fe2608/content",
        user=viewer,
        base_url="https://app.test/",
    )
    assert domain_file_preview["title"] == "Interactive Checklist"
    assert domain_file_preview["url"] == "/files/public/39fe2608/content"

    # Artifact files do not expose /download, while publishable non-artifact files do.
    artifact_download = link_preview.preview_for_url(
        "/files/public/39fe2608/download",
        user=viewer,
        base_url="https://app.test/",
    )
    assert artifact_download["title"] == "Access Restricted"

    pdf_download = link_preview.preview_for_url(
        "/files/public/pdf456/download",
        user=viewer,
        base_url="https://app.test/",
    )
    assert pdf_download["title"] == "Guide PDF"
    assert pdf_download["description"] == "Downloadable PDF guide"

    # Public page links resolve their published metadata.
    page_preview = link_preview.preview_for_url(
        "/pages/public/page42",
        user=viewer,
        base_url="https://app.test/",
    )
    assert page_preview == {
        "title": "Published Guide",
        "description": "Public guide summary",
        "url": "/pages/public/page42",
        "display_url": "/pages/public/page42",
        "kind": "page",
        "internal": True,
    }

    # Unpublished or restricted public links remain Access Restricted.
    public_file.db["public"] = False
    public_file.properties.is_public.unset()
    unpublished = link_preview.preview_for_url(
        "/files/public/39fe2608",
        user=viewer,
        base_url="https://app.test/",
    )
    assert unpublished["title"] == "Access Restricted"

    public_file.db["public"] = True
    public_file.properties.is_public.unset()
    owner_page.db["restricted_to"] = ["members"]
    owner_page.properties.restricted_to.unset()
    public_file.properties.restricted_to.unset()
    restricted_file = link_preview.preview_for_url(
        "/files/public/39fe2608",
        user=viewer,
        base_url="https://app.test/",
    )
    restricted_page = link_preview.preview_for_url(
        "/pages/public/page42",
        user=viewer,
        base_url="https://app.test/",
    )
    assert restricted_file["title"] == "Access Restricted"
    assert restricted_page["title"] == "Access Restricted"


def test_external_preview_maps_metadata_and_falls_back(monkeypatch):
    def fetch(url, policy, *, headers):
        assert url == "https://example.com/articles/one"
        assert policy is HTML_METADATA_POLICY
        return OutboundResult(
            OutboundStatus.OK,
            body=b'<title>Example Title</title><meta name="description" content="Example summary">',
            final_url=url,
        )

    monkeypatch.setattr(link_preview, "fetch_user_content", fetch)

    preview = link_preview.preview_for_url(
        "https://example.com/articles/one#section",
        user=object(),
        base_url="https://app.test/",
    )

    assert preview["title"] == "Example Title"
    assert preview["description"] == "Example summary"
    assert preview["display_url"] == "example.com/articles/one"
    assert preview["kind"] == "external"
    assert preview["internal"] is False
    assert preview["url"] == "https://example.com/articles/one"

    for response in (
        OutboundResult(OutboundStatus.OK, body=b"<html></html>"),
        OutboundResult(OutboundStatus.TIMEOUT),
    ):
        monkeypatch.setattr(link_preview, "fetch_user_content", lambda *a, response=response, **kw: response)
        fallback = link_preview.preview_for_url(
            "https://www.example.org/",
            user=object(),
            base_url="https://app.test/",
        )

        assert fallback["title"] == "example.org"
        assert fallback["description"] is None


def test_external_preview_rejects_unsafe_urls(monkeypatch):
    for url in [
        "javascript:alert(1)",
        "https://user:password@example.com/",
        "http://localhost/",
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://169.254.169.254/latest/meta-data/",
    ]:
        with pytest.raises(link_preview.PreviewError):
            link_preview.preview_for_url(
                url,
                user=object(),
                base_url="https://app.test/",
            )

    monkeypatch.setattr(
        link_preview,
        "fetch_user_content",
        lambda *args, **kwargs: OutboundResult(
            OutboundStatus.REJECTED,
            final_url="http://127.0.0.1/",
        ),
    )

    with pytest.raises(link_preview.PreviewError):
        link_preview.preview_for_url(
            "https://example.com/",
            user=object(),
            base_url="https://app.test/",
        )

    monkeypatch.setattr(
        link_preview,
        "fetch_user_content",
        lambda *args, **kwargs: OutboundResult(
            OutboundStatus.OK,
            body=b"<html><title>Sign in</title></html>",
            media_type="text/html",
            http_status=200,
            size=36,
            redirect_count=1,
            final_url="https://example.com/users/login?next=/projects/key",
        ),
    )

    restricted = link_preview.preview_for_url(
        "https://example.com/elsewhere",
        user=object(),
        base_url="https://app.test/",
    )
    assert restricted["title"] == "Access Restricted"


@pytest.mark.unit
def test_link_preview_public_slug_and_file_summary_fallback(monkeypatch):
    from urllib.parse import urlparse
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities import Entities

    def _make_key(kind: str, entity_id: str) -> Key:
        return Key(kind, entity_id, project="test-project")

    page_key = _make_key("instances", "pub-1")
    page_row = DatastoreEntity(key=page_key)
    page_row.update(
        type="page",
        name="Public Handbook",
        description="Team guide",
        active=True,
        public=True,
        public_settings={
            "slug": "handbook",
            "title": "Public Handbook",
            "description": "Team guide",
        },
    )
    public_page = Entities.PAGE(page_row)

    monkeypatch.setattr(
        link_preview.public_slugs,
        "get_claim",
        lambda slug: (
            {"entity_kind": "page", "entity_key": page_key}
            if slug == "handbook"
            else None
        ),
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
    file_row.update(
        type="file",
        name="Report.pdf",
        description="",
        summary="Quarterly summary",
        active=True,
    )
    file_entity = Entities.FILE(file_row)
    admin_row = DatastoreEntity(key=_make_key("users", "admin-1"))
    admin_row.update(type="user", name="Admin", admin=True)
    admin = Entities.USER(admin_row)

    monkeypatch.setattr(
        link_preview.Entities,
        "fetch_one",
        lambda key, **_kwargs: file_entity if key == "f-key" else None,
    )

    preview_file = link_preview._internal_preview(urlparse("/files/f-key"), user=admin)
    assert preview_file["description"] == "Quarterly summary"
