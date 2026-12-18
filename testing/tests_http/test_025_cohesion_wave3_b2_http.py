"""Offline HTTP contract tests for Wave 3, Bucket 2 (3.0.0) cohesion upgrades."""

from __future__ import annotations

from datetime import datetime, timedelta, UTC
from types import SimpleNamespace

from bs4 import BeautifulSoup
from flask import session
from flask_wtf.csrf import generate_csrf
from google.cloud.datastore import Entity as DatastoreEntity
from google.cloud.datastore import Key
import pytest

from lagniappe.core.definitions import Action
from lagniappe.core.entities import Entities
from lagniappe.core.tools.automations import runner as automation_runner
from lagniappe.core.tools.database import automations as database_automations
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.deferred_jobs.service import DeferredJobs
from lagniappe.web import app as flask_app
from lagniappe.web import auth
from lagniappe.web.routes.tasks import main as tasks_main

pytestmark = pytest.mark.http


def _make_key(kind: str, entity_id: str | int, *, parent: Key | None = None) -> Key:
    if parent is not None:
        return Key(
            *parent.flat_path,
            kind,
            entity_id,
            project="offline-cohesion-wave3-b2-http",
        )
    return Key(kind, entity_id, project="offline-cohesion-wave3-b2-http")


def _ds_row(
    kind: str,
    entity_id: str,
    data: dict[str, object],
    *,
    parent: Key | None = None,
) -> DatastoreEntity:
    row = DatastoreEntity(key=_make_key(kind, entity_id, parent=parent))
    row.update(data)
    return row


def _make_user(entity_id: str, *, name: str = "Admin", admin: bool = True):
    now = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
    page_row = _ds_row(
        "instances",
        f"page-{entity_id}",
        {
            "type": "page",
            "name": name,
            "hash": f"page-hash-{entity_id}",
            "active": True,
            "created": now,
            "modified": now,
        },
    )
    user = Entities.USER(
        _ds_row(
            "users",
            entity_id,
            {
                "type": "user",
                "email": f"{entity_id}@example.invalid",
                "name": name,
                "hash": f"hash-{entity_id}",
                "admin": admin,
                "public": False,
                "demo_guest": False,
                "page": page_row.key,
                "created": now,
                "modified": now,
            },
        )
    )
    page = Entities.PAGE(page_row)
    user.attach({page.key: page}, resolved_keys={page.key})
    return user, page


def _csrf_pair():
    with flask_app.test_request_context():
        token = generate_csrf()
        raw = session["csrf_token"]
    return token, raw


def _login(monkeypatch, authenticated_http_client, user, entity=None):
    monkeypatch.setattr(
        auth,
        "_load_request_context",
        lambda *_a, **_kw: (user, entity),
    )
    token, raw = _csrf_pair()
    client = authenticated_http_client(user, session_values={"csrf_token": raw})
    return client, {"X-CSRFToken": token}


def test_task_change_due_date_supports_exact_undo_restore_and_completed_flag(
    monkeypatch, authenticated_http_client
):
    admin, admin_page = _make_user("admin-undo-1")
    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    original_due = now + timedelta(days=1)
    task = Entities.TASK(
        _ds_row(
            "instances",
            "task-undo-1",
            {
                "type": "task",
                "name": "Inspect pump",
                "hash": "task-undo-hash",
                "active": True,
                "completed": False,
                "page": admin_page.key,
                "assigned_to": admin_page.key,
                "due_date": original_due,
                "created": now,
                "modified": now,
            },
        )
    )
    task.attach({admin_page.key: admin_page}, resolved_keys={admin_page.key})

    saved = []
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        staticmethod(
            lambda key, **_kw: task
            if key in {task.urlsafe_key, task.key, task}
            else None
        ),
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        staticmethod(lambda *items, **_kw: list(items)),
    )
    monkeypatch.setattr(
        task, "save", lambda: saved.append((task.due_date, task.postponed_from))
    )
    monkeypatch.setattr(database_get, "user_task_count", lambda _page: 1)
    monkeypatch.setattr(task, "allowed", lambda _action, user=None: True)

    client, headers = _login(monkeypatch, authenticated_http_client, admin, entity=task)

    # 1. Postpone to tomorrow sets postponed_from.
    res_postpone = client.put(
        f"/tasks/{task.urlsafe_key}/change-due-date",
        data={"newDueDate": "tomorrow", "scope": "all"},
        headers=headers,
    )
    assert res_postpone.status_code == 200
    assert task.postponed_from == original_due

    # 2. Undo restore brings back exact prior due date and clears postponed_from.
    res_undo = client.put(
        f"/tasks/{task.urlsafe_key}/change-due-date",
        data={
            "restore": "true",
            "restoreDueDate": "2026-12-19",
            "restorePostponedFrom": "",
            "scope": "all",
        },
        headers=headers,
    )
    assert res_undo.status_code == 200
    payload = res_undo.get_json()
    assert "html" in payload
    assert task.postponed_from is None
    assert task.due_date is not None
    assert task.due_date.strftime("%Y-%m-%d") in {"2026-12-19", "2026-12-20"}

    # 3. _home_task_response includes authoritative completed & recurring flags on removed responses.
    task.completed = True
    with flask_app.test_request_context("/"):
        monkeypatch.setattr(
            "lagniappe.web.responses.current_user",
            SimpleNamespace(page=admin_page),
        )
        res_done, status_done = tasks_main._home_task_response(task, scope="due")
        assert status_done == 200
        done_json = res_done.get_json()
        assert done_json["removed"] is True
        assert done_json["completed"] is True
        assert done_json["recurring"] is False

        # Recurring tasks stay completed=True while queued to reopen, so recurring=True suppresses Undo.
        task.properties.schedule.update(
            {"recurring": "true", "interval": "1", "unit": "day"}
        )
        res_rec, status_rec = tasks_main._home_task_response(task, scope="due")
        assert status_rec == 200
        rec_json = res_rec.get_json()
        assert rec_json["removed"] is True
        assert rec_json["completed"] is True
        assert rec_json["recurring"] is True
        task.properties.schedule.clear()

    # 4. PUT /tasks/<key>/complete undo (completed=false, restore=true) restores due_date into "due" scope.
    monkeypatch.setattr(task, "uncomplete", lambda **_kw: setattr(task, "completed", False))
    today_iso = datetime.now(UTC).strftime("%Y-%m-%d")
    res_undo_complete = client.put(
        f"/tasks/{task.urlsafe_key}/complete",
        data={
            "completed": "false",
            "restore": "true",
            "restoreDueDate": today_iso,
            "restorePostponedFrom": "",
            "scope": "due",
        },
        headers=headers,
    )
    assert res_undo_complete.status_code == 200
    undo_complete_json = res_undo_complete.get_json()
    assert "html" in undo_complete_json
    assert undo_complete_json.get("removed") is None
    assert task.completed is False
    assert task.due_date is not None


def test_automation_endpoints_expose_deferred_operation_key_and_revision(
    monkeypatch, authenticated_http_client
):
    from lagniappe import CONFIG

    admin, _ = _make_user("admin-auto-op")
    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    report = Entities.REPORT(
        _ds_row(
            "instances",
            "report-auto-1",
            {
                "type": "report",
                "name": "Run report",
                "user": admin.key,
                "parent": admin.key,
                "status": "pending",
                "note": "Gathering tasks…",
                "created": now,
                "modified": now,
            },
        )
    )
    report.deferred_job = {"key": "op-key-42", "revision": 3}
    automation = Entities.AUTOMATION(
        _ds_row(
            "automations",
            "auto-op-1",
            {
                "type": "automation",
                "name": "Morning Digest",
                "hash": "auto-hash-1",
                "prompt": "Summarize tasks",
                "user": admin.key,
                "parent": admin.key,
                "trigger": "manual",
                "execution_mode": "answer_only",
                "enabled": True,
                "last_status": "running",
                "active_report_key": report.urlsafe_key,
                "created": now,
                "modified": now,
            },
            parent=admin.key,
        )
    )
    automation.properties.user._value = admin
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(admin, "access", lambda *_a, **_kw: True)
    monkeypatch.setattr(
        automation, "allowed", lambda action, user=None: action in {Action.VIEW, Action.EDIT, Action.DELETE}
    )

    by_key = {
        automation.urlsafe_key: automation,
        report.urlsafe_key: report,
    }
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        staticmethod(lambda key, **_kw: by_key.get(key)),
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        staticmethod(lambda *items, **_kw: list(items)),
    )
    monkeypatch.setattr(
        DeferredJobs,
        "statuses",
        staticmethod(
            lambda keys, _user: [
                {
                    "key": keys[0],
                    "revision": 5,
                    "phase_label": "Analyzing workspace",
                    "elapsed_seconds": 14,
                    "recovering": False,
                    "error": None,
                }
            ]
        ),
    )
    monkeypatch.setattr(
        automation_runner,
        "start_automation_run",
        lambda *_a, **_kw: (report, True),
    )
    monkeypatch.setattr(
        database_automations,
        "automation_reports",
        lambda *_a, **_kw: SimpleNamespace(results=[], next_cursor=None),
    )

    client, headers = _login(monkeypatch, authenticated_http_client, admin)

    # 1. POST /automations/<key>/run returns operation_key and operation_revision.
    res_run = client.post(
        f"/automations/{automation.urlsafe_key}/run",
        json={},
        headers=headers,
    )
    assert res_run.status_code == 200
    run_data = res_run.get_json()
    assert run_data["operation_key"] == "op-key-42"
    assert run_data["operation_revision"] == 3

    # 2. GET /automations/<key>/status includes operation.key and operation.revision.
    res_status = client.get(f"/automations/{automation.urlsafe_key}/status")
    assert res_status.status_code == 200
    status_data = res_status.get_json()
    assert status_data["operation"]["key"] == "op-key-42"
    assert status_data["operation"]["revision"] == 5

    # 3. GET /automations/<key> stamps data-operation-key and data-operation-revision on [lp-view].
    res_view = client.get(f"/automations/{automation.urlsafe_key}")
    assert res_view.status_code == 200
    soup = BeautifulSoup(res_view.get_data(as_text=True), "html.parser")
    view_el = soup.select_one("[lp-view]")
    assert view_el is not None
    assert view_el["data-operation-key"] == "op-key-42"
    assert view_el["data-operation-revision"] == "5"
