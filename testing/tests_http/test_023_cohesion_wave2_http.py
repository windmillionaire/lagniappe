"""Offline HTTP contract tests for Wave 2 (3.0.0) cohesion upgrades."""

from __future__ import annotations

from datetime import datetime, timedelta, UTC
import io
import json

from bs4 import BeautifulSoup
from flask import session
from flask_wtf.csrf import generate_csrf
from google.cloud.datastore import Entity as DatastoreEntity
from google.cloud.datastore import Key
from PIL import Image
import pytest

from lagniappe import CONFIG
from lagniappe.core.definitions.asset import ImageAsset
from lagniappe.core.entities import Entities
from lagniappe.core.tools import cache as cache_tools
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.forms import filter_impact
from lagniappe.core.tools.site import public_documents
from lagniappe.web import app as flask_app
from lagniappe.web import auth, public_visibility
from lagniappe.web.routes.analytics import main as analytics_main
from lagniappe.web.routes.pages import main as pages_main

pytestmark = pytest.mark.http


def _make_key(kind: str, entity_id: str | int) -> Key:
    return Key(kind, entity_id, project="offline-cohesion-wave2-http")


def _ds_row(kind: str, entity_id: str, data: dict[str, object]) -> DatastoreEntity:
    row = DatastoreEntity(key=_make_key(kind, entity_id))
    row.update(data)
    return row


def _make_admin(entity_id: str = "admin-w2"):
    return Entities.USER(
        _ds_row(
            "users",
            entity_id,
            {
                "type": "user",
                "email": "admin-w2@example.invalid",
                "name": "Admin",
                "hash": f"hash-{entity_id}",
                "admin": True,
            },
        )
    )


def _csrf_pair():
    with flask_app.test_request_context():
        token = generate_csrf()
        return token, session["csrf_token"]


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), color=(40, 120, 220)).save(buf, format="PNG")
    return buf.getvalue()


def test_saved_filter_save_with_name_rename_and_bar_hydration(
    monkeypatch, authenticated_http_client
):
    from lagniappe.core.tools.polling import projections as polling_projections
    from lagniappe.core.tools.database import utility as database_utility

    admin = _make_admin()
    category = Entities.CATEGORY(
        _ds_row(
            "models",
            "cat-w2",
            {
                "type": "category",
                "name": "Ops",
                "hash": "cat-w2-hash",
                "modified": datetime.now(UTC),
            },
        )
    )
    saved_filter = Entities.FILTER(
        _ds_row(
            "filters",
            "flt-w2",
            {
                "type": "filter",
                "name": "Original",
                "hash": "flt-w2-hash",
                "parent": category.key,
                "definitions": json.dumps({"version": 1, "conditions": []}),
                "modified": datetime.now(UTC),
            },
        )
    )
    saved_filter.properties.parent._value = category
    saved_filter.properties.related._value = []
    monkeypatch.setattr(
        polling_projections, "filter_revision", lambda *_a, **_kw: "rev-w2"
    )
    monkeypatch.setattr(
        database_utility, "site_fingerprint", lambda *_a, **_kw: "site-fp"
    )

    saved_entities = []
    monkeypatch.setattr(
        Entities, "save", lambda *items, **_kw: saved_entities.extend(items)
    )
    monkeypatch.setattr(
        auth,
        "_load_request_context",
        lambda key=None, **_kw: (
            admin,
            category
            if key == category.urlsafe_key
            else (saved_filter if key == saved_filter.urlsafe_key else None),
        ),
    )

    csrf_token, raw_csrf = _csrf_pair()
    client = authenticated_http_client(admin, session_values={"csrf_token": raw_csrf})

    # PATCH /filters/<key>/rename
    resp = client.patch(
        f"/filters/{saved_filter.urlsafe_key}/rename",
        json={"name": "  Q4 Priority  "},
        headers={"X-CSRFToken": csrf_token},
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    payload = resp.get_json()
    assert payload["filter"]["name"] == "Q4 Priority"
    assert saved_filter.name == "Q4 Priority"

    # GET /filters/<filter_key>?format=bar hydrates saved key & name
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *items, **_kw: list(items),
    )
    saved_filter._definitions = []
    monkeypatch.setattr(saved_filter, "compile", lambda _u=None: None)
    resp_bar = client.get(f"/filters/{saved_filter.urlsafe_key}?format=bar")
    assert resp_bar.status_code == 200, resp_bar.get_data(as_text=True)
    bar_payload = resp_bar.get_json()
    assert bar_payload["key"] == saved_filter.urlsafe_key
    assert bar_payload["name"] == "Q4 Priority"
    assert bar_payload["conditions"] == []

    # GET /filters/<category_key>/test?mode=bar&contract=... hydrates ad-hoc ?fc= URL contract
    contract_json = json.dumps(
        {
            "version": 1,
            "conditions": [
                {
                    "source_id": category.hash,
                    "field": "name",
                    "comparator": "substring",
                    "values": ["Ops"],
                }
            ],
        }
    )
    resp_adhoc = client.get(
        f"/filters/{category.urlsafe_key}/test",
        query_string={"mode": "bar", "contract": contract_json},
    )
    assert resp_adhoc.status_code == 200, resp_adhoc.get_data(as_text=True)
    adhoc_payload = resp_adhoc.get_json()
    assert len(adhoc_payload["conditions"]) == 1
    assert "key" not in adhoc_payload


def test_form_filter_impact_route_returns_privacy_safe_payload(
    monkeypatch, authenticated_http_client
):
    admin = _make_admin()
    form = Entities.FORM(
        _ds_row(
            "models",
            "form-imp",
            {
                "type": "form",
                "name": "Intake",
                "form_type": "page",
                "schema": [
                    {"id": "f1", "type": "input", "input": "text", "title": "Code"}
                ],
            },
        )
    )
    monkeypatch.setattr(
        auth,
        "_load_request_context",
        lambda key=None, **_kw: (admin, form if key == form.urlsafe_key else None),
    )
    monkeypatch.setattr(
        filter_impact,
        "inspect_saved_filter_impact",
        lambda _form, _schema, actor=None: {
            "affected_total": 2,
            "affected": [
                {
                    "key": "f-key",
                    "name": "Active Codes",
                    "parent_name": "Ops",
                    "action": "delete",
                    "dropped_fields": ["Code"],
                    "pruned_options": [],
                }
            ],
            "restricted_count": 1,
        },
    )

    csrf_token, raw_csrf = _csrf_pair()
    client = authenticated_http_client(admin, session_values={"csrf_token": raw_csrf})

    resp = client.post(
        f"/forms/{form.urlsafe_key}/filter-impact",
        json={"schema": []},
        headers={"X-CSRFToken": csrf_token},
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    data = resp.get_json()
    assert data["affected_total"] == 2
    assert data["restricted_count"] == 1
    assert data["affected"][0]["name"] == "Active Codes"


def test_public_page_preview_route_and_visibility_upload(
    monkeypatch, authenticated_http_client
):
    admin = _make_admin()
    page = Entities.PAGE(
        _ds_row(
            "instances",
            "pub-preview-pg",
            {
                "type": "page",
                "name": "Showcase",
                "active": True,
                "public": True,
                "public_id": "showcase1",
                "public_settings": json.dumps({"preview_image_asset": "page:photo"}),
                "modified": datetime.now(UTC),
            },
        )
    )
    png_data = _png_bytes()
    photo_asset = ImageAsset(
        {
            "path": "pages/pub-preview-pg/photo.png",
            "visibility": "private",
            "fingerprint": "fp-showcase-1",
            "size": len(png_data),
        },
        name="image",
        entity=page,
    )
    monkeypatch.setattr(photo_asset, "get", lambda: png_data)
    monkeypatch.setattr(
        page,
        "get_asset",
        lambda name: photo_asset if name == "image" else None,
    )
    monkeypatch.setattr(pages_main, "_fetch_public_page", lambda pid: page if pid == "showcase1" else None)

    client = flask_app.test_client()
    resp = client.get("/pages/public/showcase1/preview")
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.mimetype == "image/png"
    assert resp.data == png_data

    # Unknown public_id fails closed
    assert client.get("/pages/public/missing/preview").status_code == 404

    # PUT /pages/<key>/visibility accepts custom preview-image-upload
    saved_assets = []

    def fake_save_asset(stream, name, asset_type, **_kw):
        saved_assets.append((name, asset_type, len(stream.read())))
        asset = ImageAsset(
            {
                "path": "pages/pub-preview-pg/public_preview.jpg",
                "visibility": "private",
                "fingerprint": "fp-uploaded-1",
            },
            name=name,
            entity=page,
        )
        page.assets[name] = {
            "path": asset.path,
            "visibility": "private",
            "type": "image",
            "fingerprint": "fp-uploaded-1",
        }
        return asset

    monkeypatch.setattr(page, "save_asset", fake_save_asset)
    monkeypatch.setattr(
        page,
        "get_asset",
        lambda name: ImageAsset(page.assets[name], name=name, entity=page)
        if name in page.assets
        else (photo_asset if name == "image" else None),
    )
    monkeypatch.setattr(ImageAsset, "url", property(lambda self: f"/assets/{self.name}"))
    monkeypatch.setattr(
        auth,
        "_load_request_context",
        lambda key=None, **_kw: (admin, page if key == page.urlsafe_key else None),
    )
    monkeypatch.setattr(
        public_visibility,
        "save_visibility_with_slug_retry",
        lambda current, *, apply_fn, **_kw: (
            (current, None) if apply_fn(current).error is None else (None, apply_fn(current).error)
        ),
    )
    monkeypatch.setattr(
        public_documents,
        "document_images",
        lambda _p, **_kw: [],
    )
    monkeypatch.setattr(
        public_documents,
        "private_internal_links",
        lambda _p, _a, **_kw: [],
    )
    page.properties.files._value = []
    page.properties.categories._value = []

    csrf_token, raw_csrf = _csrf_pair()
    auth_client = authenticated_http_client(
        admin, session_values={"csrf_token": raw_csrf}
    )
    put_resp = auth_client.put(
        f"/pages/{page.urlsafe_key}/visibility",
        data={
            "visibility": "public",
            "public-settings-present": "true",
            "preview-image-upload": (io.BytesIO(png_data), "card.png"),
        },
        content_type="multipart/form-data",
        headers={"X-CSRFToken": csrf_token},
    )
    assert put_resp.status_code == 200
    assert saved_assets and saved_assets[0][0] == public_documents.PAGE_PREVIEW_ASSET_NAME
    assert page.public_settings["preview_image_asset"] == public_documents.PAGE_PREVIEW_ASSET_REF
    body = put_resp.get_data(as_text=True)
    assert 'data-allow-preview-upload="true"' in body
    assert 'data-has-uploaded-preview="true"' in body


def test_analytics_public_id_grouping_clickable_top_pages_and_public_hub_tracking(
    monkeypatch, authenticated_http_client
):
    assert analytics_main.ROUTE_ICON_KEYS["public"] == "public"
    assert analytics_main.ROUTE_KINDS["public"] == "page"

    now = datetime(2026, 12, 17, 15, tzinfo=UTC)
    events = [
        {
            "created": now - timedelta(hours=2),
            "action": "public_view",
            "route_prefix": "public",
            "path": "/public/old-slug",
            "page_title": "Old Title",
            "public_id": "pid-99",
            "visitor_hash": "v1",
        },
        {
            "created": now,
            "action": "public_view",
            "route_prefix": "public",
            "path": "/public/new-slug",
            "page_title": "New Title",
            "public_id": "pid-99",
            "visitor_hash": "v2",
        },
        {
            "created": now,
            "action": "view",
            "route_prefix": "pages",
            "path": "//evil.example/phish",
            "page_title": "Spoof",
        },
    ]
    dashboard = analytics_main._dashboard(events, period="7d", now=now)
    assert len(dashboard["top_pages"]) == 2
    grouped = dashboard["top_pages"][0]
    assert grouped["count"] == 2
    assert grouped["path"] == "/public/new-slug"
    assert grouped["title"] == "New Title"
    assert grouped["href"] == "/public/new-slug"
    assert grouped["is_public"] is True
    # Protocol-relative path must not become a clickable href.
    assert dashboard["top_pages"][1]["href"] is None
    public_group = next(g for g in dashboard["groups"] if g["prefix"] == "public")
    assert public_group["icon"] == "public"

    from types import SimpleNamespace

    owner = Entities.USER(
        _ds_row(
            "users",
            "owner-ana",
            {
                "type": "user",
                "name": "Owner",
                "email": "owner@example.invalid",
                "hash": "owner-ana-hash",
                "admin": True,
                "owner": True,
                "permissions": "{}",
            },
        )
    )
    owner.properties.page._value = SimpleNamespace(
        urlsafe_key="owner-page-key",
        key=_ds_row("instances", "owner-page-key", {}).key,
    )
    from lagniappe.core.tools.database import utility as database_utility
    from lagniappe.core.tools.email.notifications import presence as email_presence

    monkeypatch.setattr(
        database_utility,
        "site_fingerprints",
        lambda paths, **_kw: {path: "site-fp-1" for path in paths},
    )
    monkeypatch.setattr(email_presence, "record_site_activity", lambda *_a, **_kw: None)
    monkeypatch.setattr(analytics_main.analytics_database, "events", lambda **_kw: events)
    monkeypatch.setattr(analytics_main.analytics_database, "count_events", lambda **_kw: len(events))
    monkeypatch.setattr(CONFIG, "ANALYTICS", True)
    monkeypatch.setattr(CONFIG, "AI_OBSERVABILITY", False)
    owner_client = authenticated_http_client(owner)
    analytics_resp = owner_client.get(
        "/analytics/?period=7d&tab=activity",
        headers={"X-Lagniappe-Request": "true"},
    )
    assert analytics_resp.status_code == 200
    analytics_soup = BeautifulSoup(analytics_resp.get_data(as_text=True), "html.parser")
    public_summary = analytics_soup.select_one(
        '[data-role="analytics-prefix"][data-prefix="public"] summary'
    )
    assert public_summary is not None
    assert public_summary.select_one('[data-icon="public"]') is not None
    top_link = analytics_soup.select_one('[data-role="analytics-top-page-link"]')
    assert top_link is not None
    assert top_link.get("href") == "/public/new-slug"
    assert top_link.get("target") == "_blank"

    # Public hub /public/ includes analytics meta + script only when CONFIG.ANALYTICS=True
    snapshot = {
        "site_indexing": True,
        "site_directory": True,
        "groups": [
            {
                "id": "cat1",
                "name": "Docs",
                "pages": [
                    {
                        "title": "Guide",
                        "path": "/public/new-slug",
                        "description": "Intro",
                        "kind": "page",
                    }
                ],
            }
        ],
        "home_intro": "Welcome",
        "home_links": [],
        "feed_enabled": False,
    }
    monkeypatch.setattr(
        cache_tools, "cached_public_directory", lambda _fn: snapshot
    )
    client = flask_app.test_client()

    monkeypatch.setattr(CONFIG, "ANALYTICS", True)
    resp_on = client.get("/public/")
    assert resp_on.status_code == 200
    html_on = resp_on.get_data(as_text=True)
    assert '<meta name="analytics" content="true">' in html_on
    assert '<meta name="analytics-action" content="public_view">' in html_on
    assert "/script.js" in html_on
    assert 'id="token"' in html_on

    monkeypatch.setattr(CONFIG, "ANALYTICS", False)
    resp_off = client.get("/public/")
    assert resp_off.status_code == 200
    html_off = resp_off.get_data(as_text=True)
    assert '<meta name="analytics" content="false">' in html_off
    assert "/script.js" not in html_off


def test_page_info_referenced_by_filters_by_permission(
    monkeypatch, authenticated_http_client
):
    member = Entities.USER(
        _ds_row(
            "users",
            "member-ref",
            {
                "type": "user",
                "email": "member@example.invalid",
                "name": "Member",
                "hash": "member-ref-hash",
                "admin": False,
                "ai_access": "none",
            },
        )
    )
    member.properties.groups._value = []
    member.properties.page._value = None
    monkeypatch.setattr(member, "has_permission", lambda *_a, **_kw: True)
    target = Entities.PAGE(
        _ds_row(
            "instances",
            "target-ref",
            {
                "type": "page",
                "name": "Core Policy",
                "hash": "core-pol-hash",
                "active": True,
                "modified": datetime.now(UTC),
            },
        )
    )
    visible_ref = Entities.PAGE(
        _ds_row(
            "instances",
            "ref-visible",
            {
                "type": "page",
                "name": "Onboarding Guide",
                "hash": "onboard-hash",
                "active": True,
            },
        )
    )
    hidden_ref = Entities.PAGE(
        _ds_row(
            "instances",
            "ref-hidden",
            {
                "type": "page",
                "name": "Executive Memo",
                "hash": "exec-hash",
                "active": True,
                "restricted_to": ["admin"],
            },
        )
    )
    monkeypatch.setattr(target, "allowed", lambda action, user=None: True)
    monkeypatch.setattr(visible_ref, "allowed", lambda action, user=None: True)
    monkeypatch.setattr(hidden_ref, "allowed", lambda action, user=None: False)
    target.properties.categories._value = []

    monkeypatch.setattr(
        database_get,
        "referencing_pages",
        lambda p, **_kw: [visible_ref.db, hidden_ref.db] if p.key == target.key else [],
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *rows, request=None, **_kw: [
            visible_ref
            if getattr(r, "key", r) == visible_ref.key
            else hidden_ref
            for r in rows
        ],
    )
    monkeypatch.setattr(
        auth,
        "_load_request_context",
        lambda key=None, **_kw: (member, target if key == target.urlsafe_key else None),
    )

    from lagniappe.core.tools.database import utility as database_utility
    from lagniappe.web import deferred_autofill

    monkeypatch.setattr(
        database_utility,
        "create_named_key",
        lambda kind, name, **_kw: _make_key(str(kind), str(name)),
    )
    monkeypatch.setattr(deferred_autofill, "form_state", lambda *_a, **_kw: {})
    monkeypatch.setattr(deferred_autofill, "form_fingerprint", lambda _p, _u: "fp-1")
    client = authenticated_http_client(member)
    resp = client.get(f"/pages/{target.urlsafe_key}/info/replace")
    assert resp.status_code == 200, resp.get_data(as_text=True)
    soup = BeautifulSoup(resp.get_json()["html"], "html.parser")
    section = soup.select_one('[data-role="referenced-by"]')
    assert section is not None
    text = section.get_text(" ", strip=True)
    assert "Referenced by" in text
    assert "Onboarding Guide" in text
    assert "Executive Memo" not in text

    # When no referencing pages exist, the section is omitted entirely.
    monkeypatch.setattr(database_get, "referencing_pages", lambda p, **_kw: [])
    resp_empty = client.get(f"/pages/{target.urlsafe_key}/info/replace")
    assert resp_empty.status_code == 200
    soup_empty = BeautifulSoup(resp_empty.get_json()["html"], "html.parser")
    assert soup_empty.select_one('[data-role="referenced-by"]') is None
