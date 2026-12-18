"""Unit tests for public page publishing, link rewriting, and OG preview resolution."""

from __future__ import annotations

import json
from types import SimpleNamespace

from google.cloud.datastore import Entity as DatastoreEntity
from google.cloud.datastore import Key
import pytest

from lagniappe.core.definitions.asset import ImageAsset
from lagniappe.core.entities import Entities
from lagniappe.core.tools.site import public_documents

pytestmark = pytest.mark.unit


def _ds_row(kind: str, entity_id: str, data: dict[str, object]) -> DatastoreEntity:
    row = DatastoreEntity(key=Key(kind, entity_id, project="test-public-publishing"))
    row.update(data)
    return row


def test_public_document_link_rewriting_and_private_warnings(monkeypatch):
    pub_page = Entities.PAGE(
        _ds_row(
            "instances",
            "pub-pg",
            {
                "type": "page",
                "name": "Published Guide",
                "active": True,
                "public": True,
                "public_id": "pub123",
                "public_settings": json.dumps({"slug": "published-guide"}),
            },
        )
    )
    priv_page = Entities.PAGE(
        _ds_row(
            "instances",
            "priv-pg",
            {
                "type": "page",
                "name": "Internal Roadmap",
                "active": True,
                "public": False,
            },
        )
    )
    pub_file = Entities.FILE(
        _ds_row(
            "files",
            "pub-file",
            {
                "type": "file",
                "name": "Report.pdf",
                "filename": "Report.pdf",
                "mimetype": "application/pdf",
                "page": pub_page.key,
                "active": True,
                "public": True,
                "public_id": "filepub9",
                "public_settings": json.dumps({}),
            },
        )
    )
    pub_file.properties.page._value = pub_page
    monkeypatch.setattr(type(pub_file), "is_publishable", property(lambda _self: True))
    restricted_page = Entities.PAGE(
        _ds_row(
            "instances",
            "sec-pg",
            {
                "type": "page",
                "name": "Board Minutes",
                "active": True,
                "public": False,
                "restricted_to": ["admin"],
            },
        )
    )

    by_key = {
        pub_page.key: pub_page,
        priv_page.key: priv_page,
        pub_file.key: pub_file,
        restricted_page.key: restricted_page,
    }
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *keys, request=None, **_kw: [by_key[k] for k in keys if k in by_key],
    )

    html = (
        f'<p>See <a href="/pages/{pub_page.urlsafe_key}#intro">the guide</a>, '
        f'<a href="/pages/{pub_page.urlsafe_key}?tab=document">example.test/pages/{pub_page.urlsafe_key}?tab=document</a>, '
        f'<a href="https://example.test/files/{pub_file.urlsafe_key}">PDF report</a>, '
        f'<a href="/pages/{priv_page.urlsafe_key}?tab=document">example.test/pages/{priv_page.urlsafe_key}?tab=document</a>, '
        f'<a href="/pages/{restricted_page.urlsafe_key}">minutes</a>, and '
        f'<a href="https://external.example/docs">external</a>.</p>'
    )
    rewritten = public_documents._rewrite_public_document_links(
        html, public_origin="https://example.test"
    )
    assert 'href="/public/published-guide#intro">the guide</a>' in rewritten
    assert 'href="/public/published-guide">Published Guide</a>' in rewritten
    assert 'href="/files/public/filepub9"' in rewritten
    assert f'href="/pages/{priv_page.urlsafe_key}' not in rewritten
    assert restricted_page.urlsafe_key not in rewritten
    assert "minutes" in rewritten
    assert 'href="https://external.example/docs"' in rewritten

    # Private link warnings respect actor Action.VIEW permission and prefer target name over raw pasted URLs.
    actor = Entities.USER(
        _ds_row("users", "member-1", {"type": "user", "name": "Member", "admin": False})
    )
    monkeypatch.setattr(priv_page, "allowed", lambda action, user=None: True)
    monkeypatch.setattr(restricted_page, "allowed", lambda action, user=None: False)

    host_page = SimpleNamespace(
        properties=SimpleNamespace(document=SimpleNamespace(html=html))
    )
    warnings = public_documents.private_internal_links(
        host_page, actor, public_origin="https://example.test"
    )
    assert len(warnings) == 2
    assert warnings[0] == {
        "label": "Internal Roadmap",
        "kind": "page",
        "url": f"/pages/{priv_page.urlsafe_key}",
    }
    assert warnings[1] == {"label": "minutes", "kind": "page", "url": ""}


def test_public_page_preview_image_choices_and_fail_closed_resolution(monkeypatch):
    page = Entities.PAGE(
        _ds_row(
            "instances",
            "og-page",
            {
                "type": "page",
                "name": "Release Overview",
                "active": True,
                "public": True,
                "public_id": "ogpage1",
                "public_settings": json.dumps({"preview_image_asset": "page:photo"}),
            },
        )
    )
    photo_asset = ImageAsset(
        {
            "path": "pages/og-page/photo.jpg",
            "visibility": "private",
            "fingerprint": "fp-photo-123456",
        },
        name="image",
        entity=page,
    )
    custom_asset = ImageAsset(
        {
            "path": "pages/og-page/preview.jpg",
            "visibility": "private",
            "fingerprint": "fp-custom-654321",
        },
        name=public_documents.PAGE_PREVIEW_ASSET_NAME,
        entity=page,
    )
    monkeypatch.setattr(
        ImageAsset, "url", property(lambda self: f"/assets/{self.name}")
    )
    monkeypatch.setattr(
        page,
        "get_asset",
        lambda name: photo_asset
        if name == "image"
        else (
            custom_asset
            if name == public_documents.PAGE_PREVIEW_ASSET_NAME
            else None
        ),
    )

    attached_img = Entities.FILE(
        _ds_row(
            "files",
            "img-1",
            {
                "type": "file",
                "name": "Diagram.png",
                "filename": "Diagram.png",
                "mimetype": "image/png",
                "active": True,
                "page": page.key,
            },
        )
    )
    attached_img.properties.page._value = page
    attached_img.properties.file._value = ImageAsset(
        {
            "path": "files/img-1/diagram.png",
            "visibility": "private",
            "fingerprint": "fp-file-999999",
        },
        name="file",
        entity=attached_img,
    )
    from lagniappe.core.properties.file_entity import Preview as FilePreviewProp

    monkeypatch.setattr(
        FilePreviewProp, "value", property(lambda _self: "/assets/diagram")
    )
    restricted_img = Entities.FILE(
        _ds_row(
            "files",
            "img-sec",
            {
                "type": "file",
                "name": "Secret.png",
                "filename": "Secret.png",
                "mimetype": "image/png",
                "active": True,
                "page": page.key,
                "restricted_to": ["admin"],
            },
        )
    )
    restricted_img.properties.page._value = page
    page.properties.files._value = [attached_img, restricted_img]
    monkeypatch.setattr(public_documents, "document_images", lambda _page, **_kw: [])

    choices = public_documents.page_preview_images(page)
    choice_names = [c["name"] for c in choices]
    assert choice_names == [
        public_documents.PAGE_PREVIEW_ASSET_REF,
        public_documents.PAGE_PHOTO_PREVIEW_REF,
        f"{public_documents.PAGE_FILE_PREVIEW_PREFIX}{attached_img.urlsafe_key}",
    ]

    # Page Photo resolves
    resolved_photo = public_documents.resolve_page_preview_image(page)
    assert resolved_photo is not None
    assert resolved_photo.asset is photo_asset

    # Uploaded custom preview resolves
    page.public_settings = {
        "preview_image_asset": public_documents.PAGE_PREVIEW_ASSET_REF
    }
    resolved_custom = public_documents.resolve_page_preview_image(page)
    assert resolved_custom is not None
    assert resolved_custom.asset is custom_asset

    # Attached unrestricted image file resolves; restricted fails closed
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda key, **_kw: attached_img
        if key == attached_img.urlsafe_key
        else (restricted_img if key == restricted_img.urlsafe_key else None),
    )
    page.public_settings = {
        "preview_image_asset": f"{public_documents.PAGE_FILE_PREVIEW_PREFIX}{attached_img.urlsafe_key}"
    }
    resolved_file = public_documents.resolve_page_preview_image(page)
    assert resolved_file is not None
    assert resolved_file.content_type == "image/png"

    page.public_settings = {
        "preview_image_asset": f"{public_documents.PAGE_FILE_PREVIEW_PREFIX}{restricted_img.urlsafe_key}"
    }
    assert public_documents.resolve_page_preview_image(page) is None
