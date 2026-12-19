"""Offline HTTP contract tests for report rerun, contextual Ask AI, and Home AI surfaces."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

from bs4 import BeautifulSoup
from flask import g, session
from flask_wtf.csrf import generate_csrf
from google.cloud.datastore import Entity as DatastoreEntity
from google.cloud.datastore import Key
import pytest

from lagniappe import CONFIG
from lagniappe.core.definitions import AI, Action, DeferredJobStatus
from lagniappe.core.entities import Entities
from lagniappe.core.entities.ai_report import REPORT_FORMAT_VERSION
from lagniappe.core.properties.home import ToolsList
from lagniappe.core.tools.automations import runner as automation_runner
from lagniappe.core.tools.database import automations as database_automations
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.deferred_jobs.service import DeferredJobs
from lagniappe.web import app as flask_app
from lagniappe.web import auth as web_auth

pytestmark = pytest.mark.http


def _make_key(kind: str, ident: int | str, parent: Key | None = None) -> Key:
    if parent is not None:
        return Key(*parent.flat_path, kind, ident, project="test-reports-ai-http")
    return Key(kind, ident, project="test-reports-ai-http")


def _ds_row(
    kind: str,
    entity_id: str | int,
    data: dict[str, object],
    *,
    parent: Key | None = None,
) -> DatastoreEntity:
    row = DatastoreEntity(key=_make_key(kind, entity_id, parent=parent))
    row.update(data)
    return row


def _make_user(ident: int = 1001, *, name: str = "Casey", ai_tier=AI.CREATE):
    now = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
    page_row = _ds_row(
        "instances",
        f"page-{ident}",
        {
            "type": "page",
            "name": name,
            "hash": f"pagehash{ident:04d}",
            "active": True,
            "created": now,
            "modified": now,
        },
    )
    user = Entities.USER(
        _ds_row(
            "users",
            ident,
            {
                "type": "user",
                "name": name,
                "email": f"{name.lower()}@example.test",
                "hash": f"userhash{ident:04d}",
                "admin": True,
                "owner": True,
                "public": False,
                "demo_guest": False,
                "active": True,
                "ai_access": ai_tier.value,
                "page": page_row.key,
                "created": now,
                "modified": now,
            },
        )
    )
    page = Entities.PAGE(page_row)
    user.attach({page.key: page}, resolved_keys={page.key})
    user.access = ai_tier.implies  # type: ignore[method-assign]
    return user, page


def _make_report(
    ident: int,
    *,
    parent_key: Key,
    user_key: Key,
    name: str = "Report",
    status: str = "complete",
    origin: str = "web",
    instructions: str = "",
    pending: bool = False,
    created: datetime | None = None,
):
    now = created or datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
    row = _ds_row(
        "activity",
        ident,
        {
            "type": "report",
            "name": name,
            "hash": f"rep{ident:09d}",
            "format_version": REPORT_FORMAT_VERSION,
            "user": user_key,
            "parent": parent_key,
            "origin": origin,
            "instructions": instructions,
            "status": status,
            "pending": pending,
            "created": now,
            "modified": now,
        },
        parent=parent_key,
    )
    report = Entities.REPORT(row)
    report.status = status
    report.pending = pending
    report.properties.parent._key = parent_key
    report.properties.user._key = user_key
    return report


def _managed_client(monkeypatch, authenticated_http_client, *, ai_tier=AI.CREATE):
    user, _page = _make_user(1001, ai_tier=ai_tier)
    monkeypatch.setattr(
        web_auth, "_load_request_context", lambda *_a, **_kw: (user, None)
    )
    with flask_app.test_request_context():
        token = generate_csrf()
        raw = session["csrf_token"]
    client = authenticated_http_client(user, session_values={"csrf_token": raw})
    return user, client, {"X-CSRFToken": token}


def test_rerun_report_starts_prompt_only_report_and_blocks_automation(
    monkeypatch, authenticated_http_client
):
    user, client, headers = _managed_client(monkeypatch, authenticated_http_client)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)

    page = Entities.PAGE(
        _ds_row(
            "instances",
            7001,
            {
                "type": "page",
                "name": "Pump Room",
                "hash": "page00000001",
                "active": True,
            },
        )
    )
    page.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    source_report = _make_report(
        5001,
        parent_key=user.key,
        user_key=user.key,
        name="Pump Status",
        instructions="Summarize pump tasks",
        status="complete",
        origin="web",
    )
    source_report.db["input_files"] = ["should-not-be-copied"]
    source_report.db["scope"] = {
        "kind": "page",
        "key": page.urlsafe_key,
        "hash": "hash:page00000001",
        "name": "Pump Room",
    }

    created_reports = []

    def fake_create(data, **_kw):
        rep = _make_report(
            5099,
            parent_key=user.key,
            user_key=user.key,
            name=str(data.get("name") or ""),
            instructions=str(data.get("instructions") or ""),
            status="pending",
            pending=True,
        )
        rep.db["input_files"] = list(data.get("input_files") or [])
        created_reports.append(rep)
        return rep

    def fake_fetch_one(identifier, **_kw):
        if identifier in {source_report.urlsafe_key, source_report.key}:
            return source_report
        if identifier == page.urlsafe_key:
            return page
        return None

    monkeypatch.setattr(Entities.REPORT, "create", staticmethod(fake_create))
    monkeypatch.setattr(Entities, "fetch_one", staticmethod(fake_fetch_one))
    monkeypatch.setattr(Entities, "save", staticmethod(lambda *items, **_kw: None))
    monkeypatch.setattr(
        DeferredJobs,
        "start",
        staticmethod(
            lambda spec: (
                SimpleNamespace(
                    urlsafe_key="job-1",
                    idempotency_key="op-1",
                    status=DeferredJobStatus.QUEUED.value,
                ),
                None,
            )
        ),
    )

    resp = client.post(
        f"/tools/reports/{source_report.urlsafe_key}/rerun",
        data={"response_mode": "json"},
        headers={**headers, "X-Lagniappe-Request": "1"},
    )
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["ok"] is True
    assert payload["report_url"].startswith("/tools/reports/")

    assert len(created_reports) == 1
    assert created_reports[0].instructions == "Summarize pump tasks"
    assert created_reports[0].db["input_files"] == []
    assert created_reports[0].db["scope"]["hash"] == "hash:page00000001"

    source_report.origin = "automation"
    blocked = client.post(
        f"/tools/reports/{source_report.urlsafe_key}/rerun",
        data={"response_mode": "json"},
        headers=headers,
    )
    assert blocked.status_code == 422


def test_delete_automation_report_from_home_delegates_to_automation_runner(
    monkeypatch, authenticated_http_client
):
    user, client, headers = _managed_client(monkeypatch, authenticated_http_client)
    auto_row = _ds_row(
        "automations",
        2001,
        {"type": "automation", "name": "Daily Watch", "user": user.key, "prompt": "Check"},
    )
    automation = Entities.AUTOMATION(auto_row)
    automation.properties.user._key = user.key

    report = _make_report(
        2002,
        parent_key=automation.key,
        user_key=user.key,
        name="Daily Watch",
        status="ready",
        origin="automation",
    )
    report.db["automation_manifest"] = {"automation_key": automation.urlsafe_key}

    delegated = []

    def fake_fetch_one(identifier, **_kw):
        if identifier == report.urlsafe_key:
            return report
        if identifier == automation.urlsafe_key:
            return automation
        return None

    monkeypatch.setattr(Entities, "fetch_one", staticmethod(fake_fetch_one))
    monkeypatch.setattr(Entities, "touch", staticmethod(Mock()))
    monkeypatch.setattr(
        automation_runner,
        "delete_automation_run",
        lambda auto, rep_key: delegated.append((auto.urlsafe_key, rep_key)) or True,
    )

    resp = client.delete(f"/tools/reports/{report.urlsafe_key}", headers=headers)
    assert resp.status_code == 200
    assert delegated == [(automation.urlsafe_key, report.urlsafe_key)]


def test_tools_list_merges_needs_review_automation_reports(monkeypatch):
    user, _page = _make_user(1002, name="Dana")
    web_report = _make_report(
        3001,
        parent_key=user.key,
        user_key=user.key,
        name="Manual Plan",
        status="complete",
        origin="web",
        created=datetime(2026, 12, 17, 10, 0, tzinfo=UTC),
    )
    web_report.proposal = {
        "summary": "Done",
        "actions": [{"type": "create_task", "data": {}}],
    }

    auto_report = _make_report(
        3002,
        parent_key=_make_key("automations", 3000),
        user_key=user.key,
        name="Auto Plan",
        status="ready",
        origin="automation",
        created=datetime(2026, 12, 18, 10, 0, tzinfo=UTC),
    )
    auto_report.proposal = {
        "summary": "Needs approval",
        "actions": [{"type": "create_task", "data": {}}],
    }

    monkeypatch.setattr(
        database_get,
        "ai_reports",
        lambda *_a, **_kw: SimpleNamespace(results=[web_report.db], next_cursor=None),
    )
    monkeypatch.setattr(
        database_automations,
        "user_automations",
        lambda _u: [
            {"last_status": "needs_review", "last_report_key": auto_report.urlsafe_key}
        ],
    )

    def fake_fetch(*items, **_kw):
        out = []
        for item in items:
            if item is web_report.db:
                out.append(web_report)
            elif item == auto_report.urlsafe_key:
                out.append(auto_report)
            elif item is user:
                out.append(user)
        return out

    monkeypatch.setattr(Entities, "fetch", staticmethod(fake_fetch))

    tools = ToolsList(user=user, filters=["active"])
    assert [r.name for r in tools.list] == ["Auto Plan", "Manual Plan"]
    assert tools.counts == {"active": 1, "executed": 1, "answers": 0}


def test_contextual_ask_ai_stores_scope_and_enforces_view_permission(
    monkeypatch, authenticated_http_client
):
    user, client, headers = _managed_client(monkeypatch, authenticated_http_client)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)

    visible_page = Entities.PAGE(
        _ds_row(
            "instances",
            4001,
            {
                "type": "page",
                "name": "Generator Room",
                "hash": "genroom00001",
                "active": True,
            },
        )
    )
    visible_page.allowed = lambda action, user=None: action is Action.VIEW  # type: ignore[method-assign]

    secret_page = Entities.PAGE(
        _ds_row(
            "instances",
            4002,
            {
                "type": "page",
                "name": "Secret Room",
                "hash": "secret000001",
                "active": True,
            },
        )
    )
    secret_page.allowed = lambda action, user=None: False  # type: ignore[method-assign]

    created = []

    def fake_create(data, **_kw):
        rep = _make_report(
            4099,
            parent_key=user.key,
            user_key=user.key,
            name=str(data.get("name") or ""),
            instructions=str(data.get("instructions") or ""),
            status="pending",
            pending=True,
        )
        created.append(rep)
        return rep

    def fake_fetch_one(identifier, **_kw):
        if identifier == visible_page.urlsafe_key:
            return visible_page
        if identifier == secret_page.urlsafe_key:
            return secret_page
        return None

    monkeypatch.setattr(Entities.REPORT, "create", staticmethod(fake_create))
    monkeypatch.setattr(Entities, "fetch_one", staticmethod(fake_fetch_one))
    monkeypatch.setattr(Entities, "save", staticmethod(lambda *items, **_kw: None))
    monkeypatch.setattr(
        DeferredJobs,
        "start",
        staticmethod(
            lambda spec: (
                SimpleNamespace(urlsafe_key="job-2", idempotency_key="op-2"),
                None,
            )
        ),
    )

    resp = client.post(
        "/tools/ai",
        data={
            "instructions": "List open tasks here",
            "scope_key": visible_page.urlsafe_key,
            "response_mode": "json",
        },
        headers=headers,
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["report_url"].startswith("/tools/reports/")
    assert created[0].db["scope"] == {
        "kind": "page",
        "key": visible_page.urlsafe_key,
        "hash": "hash:genroom00001",
        "name": "Generator Room",
    }

    denied = client.post(
        "/tools/ai",
        data={
            "instructions": "Read secret page",
            "scope_key": secret_page.urlsafe_key,
            "response_mode": "json",
        },
        headers=headers,
    )
    assert denied.status_code == 422


def test_ai_email_address_surfaces_in_home_tools_when_enabled(monkeypatch):
    user, _page = _make_user(1005, name="Elena")
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(
        CONFIG,
        "AI_EMAIL_PUBLIC",
        {"enabled": True, "addresses": {"ai": "ai@mail.example.test"}},
    )

    with flask_app.test_request_context("/"):
        g._login_user = user
        monkeypatch.setattr(web_auth, "current_user", user)
        macro = flask_app.jinja_env.get_template("home/tools.html").module.create_report
        rendered = macro()
        soup = BeautifulSoup(rendered, "html.parser")
        hint = soup.select_one("[data-role='home-ai-email-hint']")
        assert hint is not None
        assert "ai@mail.example.test" in hint.get_text()
        copy_btn = hint.select_one("[data-copy-text='ai@mail.example.test']")
        assert copy_btn is not None


def test_report_scope_embedded_datastore_entity_renders_kind_label_not_none(
    monkeypatch, authenticated_http_client
):
    user, client, _headers = _managed_client(monkeypatch, authenticated_http_client)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)

    embedded_scope = DatastoreEntity()
    embedded_scope.update(
        {
            "kind": "page",
            "key": "page-key-1",
            "hash": "hash:page00000001",
            "name": "Bayou Pump Station A",
        }
    )
    assert embedded_scope.kind is None

    report = _make_report(
        9201,
        parent_key=user.key,
        user_key=user.key,
        name="Scoped Plan",
        instructions="Summarize station",
        status="complete",
        origin="web",
    )
    report.proposal = {"summary": "All good", "answer_markdown": "OK", "actions": []}
    report.db["scope"] = embedded_scope

    monkeypatch.setattr(
        Entities,
        "fetch_one",
        staticmethod(
            lambda ident, **_kw: report if ident == report.urlsafe_key else None
        ),
    )

    resp = client.get(f"/tools/reports/{report.urlsafe_key}")
    assert resp.status_code == 200
    soup = BeautifulSoup(resp.get_data(as_text=True), "html.parser")
    badge = soup.select_one("[data-role='report-scope-badge']")
    assert badge is not None
    text = " ".join(badge.get_text().split())
    assert "None" not in text
    assert "Page: Bayou Pump Station A" in text
