"""Offline HTTP contract tests for saved filters, filter-impact checks, and page backlinks."""

from __future__ import annotations

from datetime import UTC, datetime
import json

from bs4 import BeautifulSoup
from flask import session
from flask_wtf.csrf import generate_csrf
from google.cloud.datastore import Entity as DatastoreEntity
from google.cloud.datastore import Key
import pytest

from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import utility as database_utility
from lagniappe.core.tools.forms import filter_impact
from lagniappe.core.tools.polling import projections as polling_projections
from lagniappe.web import app as flask_app
from lagniappe.web import auth, deferred_autofill

pytestmark = pytest.mark.http


def _make_key(kind: str, entity_id: str | int) -> Key:
    return Key(kind, entity_id, project="test-saved-filters-http")


def _ds_row(kind: str, entity_id: str, data: dict[str, object]) -> DatastoreEntity:
    row = DatastoreEntity(key=_make_key(kind, entity_id))
    row.update(data)
    return row


def _make_admin(entity_id: str = "admin-filters"):
    return Entities.USER(
        _ds_row(
            "users",
            entity_id,
            {
                "type": "user",
                "email": f"{entity_id}@example.invalid",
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


def test_saved_filter_save_with_name_rename_and_bar_hydration(
    monkeypatch, authenticated_http_client
):
    admin = _make_admin()
    category = Entities.CATEGORY(
        _ds_row(
            "models",
            "cat-flt",
            {
                "type": "category",
                "name": "Ops",
                "hash": "cat-flt-hash",
                "modified": datetime.now(UTC),
            },
        )
    )
    saved_filter = Entities.FILTER(
        _ds_row(
            "filters",
            "flt-1",
            {
                "type": "filter",
                "name": "Original",
                "hash": "flt-1-hash",
                "parent": category.key,
                "definitions": json.dumps({"version": 1, "conditions": []}),
                "modified": datetime.now(UTC),
            },
        )
    )
    saved_filter.properties.parent._value = category
    saved_filter.properties.related._value = []
    monkeypatch.setattr(
        polling_projections, "filter_revision", lambda *_a, **_kw: "rev-1"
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
    monkeypatch.setattr(Entities, "fetch", lambda *items, **_kw: list(items))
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
