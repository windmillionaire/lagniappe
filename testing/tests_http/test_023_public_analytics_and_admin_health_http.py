"""Offline HTTP contract tests for public analytics grouping and admin site health/inventory."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from bs4 import BeautifulSoup
from flask import session as flask_session
from flask_wtf.csrf import generate_csrf
from google.cloud.datastore import Entity as DatastoreEntity
from google.cloud.datastore import Key
import pytest

from lagniappe import CONFIG
from lagniappe.core.definitions import AI
from lagniappe.core.entities import Entities
from lagniappe.core.entities.page import Page
from lagniappe.core.entities.user import User
from lagniappe.core.tools import cache as cache_tools
from lagniappe.core.tools.database import utility as database_utility
from lagniappe.core.tools.email import smtp as smtp_tools
from lagniappe.core.tools.email.notifications import presence as email_presence
from lagniappe.core.tools.site import health as site_health
from lagniappe.web import app as flask_app
from lagniappe.web import auth as web_auth
from lagniappe.web.routes.analytics import main as analytics_main

pytestmark = pytest.mark.http


def _make_key(kind: str, ident: int | str) -> Key:
    return Key(kind, ident, project="test-analytics-health-http")


def _ds_row(kind: str, entity_id: str, data: dict[str, object]) -> DatastoreEntity:
    row = DatastoreEntity(key=_make_key(kind, entity_id))
    row.update(data)
    return row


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

    monkeypatch.setattr(
        database_utility,
        "site_fingerprints",
        lambda paths, **_kw: {path: "site-fp-1" for path in paths},
    )
    monkeypatch.setattr(email_presence, "record_site_activity", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        analytics_main.analytics_database, "events", lambda **_kw: events
    )
    monkeypatch.setattr(
        analytics_main.analytics_database, "count_events", lambda **_kw: len(events)
    )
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
    monkeypatch.setattr(cache_tools, "cached_public_directory", lambda _fn: snapshot)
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


def test_admin_public_inventory_health_and_email_test_routes(
    monkeypatch, authenticated_http_client
):
    monkeypatch.setattr(database_utility, "site_fingerprint", lambda *_a, **_k: None)
    page_row = DatastoreEntity(_make_key("instances", "up-20"))
    page_row.update({"type": "page", "name": "Owner", "hash": "uphash0020", "active": True})
    user_row = DatastoreEntity(_make_key("users", "u-20"))
    user_row.update(
        {
            "name": "Owner",
            "email": "owner@example.com",
            "hash": "uhash0020",
            "active": True,
            "owner": True,
            "admin": True,
            "public": False,
            "page": page_row.key,
            "ai_access": AI.CREATE.name,
            "last_login": datetime(2026, 12, 18, 8, 0, tzinfo=UTC),
        }
    )
    admin = User(user_row)
    admin._testing = True
    admin.properties.groups._value = []
    admin.properties.permissions._value = {}
    page_row["user"] = admin.key
    page = Page(page_row)
    page.properties.user._value = admin
    admin.properties.page._value = page

    monkeypatch.setattr(
        web_auth, "_load_request_context", lambda *_a, **_kw: (admin, None)
    )
    with flask_app.test_request_context():
        token = generate_csrf()
        raw = flask_session["csrf_token"]
    client = authenticated_http_client(admin, session_values={"csrf_token": raw})
    headers = {"X-CSRFToken": token, "X-Lagniappe-Request": "true"}

    monkeypatch.setattr(
        site_health,
        "public_inventory",
        lambda: [
            {
                "key": "p1",
                "kind": "page",
                "name": "Handbook",
                "slug": "handbook",
                "public_url": "/public/handbook",
                "workspace_url": "/pages/p1?tab=document",
                "listed": False,
                "blocked_by_restriction": False,
            }
        ],
    )
    inv_resp = client.get("/l/site-public-inventory", headers=headers)
    assert inv_resp.status_code == 200, inv_resp.get_data(as_text=True)
    inv_json = inv_resp.get_json()
    assert len(inv_json["items"]) == 1
    assert inv_json["items"][0]["slug"] == "handbook"

    monkeypatch.setattr(
        site_health,
        "run_workspace_health_check",
        lambda: {
            "orphaned_group_refs": [
                {
                    "kind": "page",
                    "key": "p2",
                    "name": "Stale",
                    "url": "/pages/p2",
                    "dead_count": 1,
                }
            ],
            "never_logged_in_users": [],
            "unused_forms": [],
            "paused_automations": [],
            "email_status": {"smtp_configured": True},
        },
    )
    health_resp = client.get("/l/site-health", headers=headers)
    assert health_resp.status_code == 200
    assert len(health_resp.get_json()["health"]["orphaned_group_refs"]) == 1

    monkeypatch.setattr(
        site_health,
        "repair_orphaned_group_references",
        lambda: {"repaired_entities": 1, "repaired_users": 0, "repaired_groups": 0},
    )
    repair_resp = client.post(
        "/l/site-health/repair-groups",
        json={},
        headers=headers,
    )
    assert repair_resp.status_code == 200
    assert repair_resp.get_json()["repair"]["repaired_entities"] == 1

    send_mock = Mock(return_value=True)
    monkeypatch.setattr(smtp_tools, "send_email", send_mock)
    test_email_resp = client.post(
        "/l/site-email-test",
        json={},
        headers=headers,
    )
    assert test_email_resp.status_code == 200
    assert test_email_resp.get_json()["recipient"] == "owner@example.com"
    send_mock.assert_called_once()
