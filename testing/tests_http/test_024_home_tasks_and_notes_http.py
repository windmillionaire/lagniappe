"""Offline HTTP contract tests for Home task scopes, undo restore, and inline note edits."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from types import SimpleNamespace

from bs4 import BeautifulSoup
from flask import session
from flask_wtf.csrf import generate_csrf
from google.cloud.datastore import Entity as DatastoreEntity
from google.cloud.datastore import Key
import pytest

from lagniappe.core.definitions import Resource, Restriction
from lagniappe.core.definitions.asset import ImageAsset
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import utility as database_utility
from lagniappe.core.tools.polling import projections as polling_projections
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
            project="test-home-tasks-notes-http",
        )
    return Key(kind, entity_id, project="test-home-tasks-notes-http")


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


def _make_user(
    entity_id: str,
    *,
    name: str = "Admin",
    admin: bool = True,
    public: bool = False,
    demo_guest: bool = False,
):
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
                "public": public,
                "demo_guest": demo_guest,
                "page": page_row.key,
                "created": now,
                "modified": now,
            },
        )
    )
    page = Entities.PAGE(page_row)
    user.attach({page.key: page}, resolved_keys={page.key})
    user.properties.restrictions._state = {
        "task": Restriction.UNRESTRICTED,
        "category_edit": Restriction.UNRESTRICTED if admin else [],
    }
    user.properties.restrictions._value = user.properties.restrictions._state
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


def test_home_tasks_get_supports_scope_query_param(
    monkeypatch, authenticated_http_client
):
    admin, admin_page = _make_user("admin-scope", name="Admin", admin=True)
    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    due_task = Entities.TASK(
        _ds_row(
            "instances",
            "task-due",
            {
                "type": "task",
                "name": "Due soon task",
                "hash": "task-due-hash",
                "active": True,
                "completed": False,
                "page": admin_page.key,
                "assigned_to": admin_page.key,
                "due_date": now + timedelta(days=1),
                "created": now,
                "modified": now,
            },
        )
    )
    undated_task = Entities.TASK(
        _ds_row(
            "instances",
            "task-undated",
            {
                "type": "task",
                "name": "Backlog task",
                "hash": "task-undated-hash",
                "active": True,
                "completed": False,
                "page": admin_page.key,
                "assigned_to": admin_page.key,
                "due_date": None,
                "created": now,
                "modified": now,
            },
        )
    )
    for task in (due_task, undated_task):
        task.attach({admin_page.key: admin_page}, resolved_keys={admin_page.key})

    monkeypatch.setattr(
        database_utility,
        "site_fingerprint_keys",
        lambda paths: {p: _make_key("site", p) for p in paths},
    )
    monkeypatch.setattr(
        database_utility,
        "site_fingerprints",
        lambda paths, records=None: {p: "fp-1" for p in paths},
    )
    monkeypatch.setattr(
        polling_projections,
        "channel_revisions",
        lambda channels, _user, fingerprint_loader=None: {c: "rev-1" for c in channels},
    )
    monkeypatch.setattr(database_get, "user_task_count", lambda _page: 2)
    monkeypatch.setattr(database_get, "due_tasks", lambda **_kw: [due_task])
    monkeypatch.setattr(
        database_get,
        "open_assigned_tasks",
        lambda **_kw: [due_task, undated_task],
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        staticmethod(lambda *items, **_kw: list(items)),
    )

    client, _headers = _login(monkeypatch, authenticated_http_client, admin)

    res_due = client.get("/l/get/tasks?scope=due")
    assert res_due.status_code == 200
    soup_due = BeautifulSoup(res_due.get_data(as_text=True), "html.parser")
    widget_due = soup_due.select_one("[data-widget='HomeTaskList']")
    assert widget_due is not None
    assert widget_due["data-scope"] == "due"
    assert [li["data-name"] for li in soup_due.select("[lp-entity]")] == [
        "Due soon task"
    ]
    assert soup_due.select_one("a[href='/tasks/index']") is not None
    assert [
        lbl.get_text(strip=True) for lbl in soup_due.select("[data-role='task-scope']")
    ] == ["Due Soon", "All", "No Due Date"]

    res_all = client.get("/l/get/tasks?scope=all")
    assert res_all.status_code == 200
    soup_all = BeautifulSoup(res_all.get_data(as_text=True), "html.parser")
    assert soup_all.select_one("[data-widget='HomeTaskList']")["data-scope"] == "all"
    assert [li["data-name"] for li in soup_all.select("[lp-entity]")] == [
        "Due soon task",
        "Backlog task",
    ]

    res_unscheduled = client.get("/l/get/tasks?scope=unscheduled")
    assert res_unscheduled.status_code == 200
    soup_uns = BeautifulSoup(res_unscheduled.get_data(as_text=True), "html.parser")
    assert (
        soup_uns.select_one("[data-widget='HomeTaskList']")["data-scope"]
        == "unscheduled"
    )
    assert [li["data-name"] for li in soup_uns.select("[lp-entity]")] == ["Backlog task"]


def test_home_task_response_respects_active_scope(monkeypatch):
    admin, admin_page = _make_user("admin-task-scope", name="Admin", admin=True)
    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    undated = Entities.TASK(
        _ds_row(
            "instances",
            "task-scope-1",
            {
                "type": "task",
                "name": "Loose item",
                "active": True,
                "completed": False,
                "page": admin_page.key,
                "assigned_to": admin_page.key,
                "due_date": None,
                "created": now,
                "modified": now,
            },
        )
    )
    undated.attach({admin_page.key: admin_page}, resolved_keys={admin_page.key})
    monkeypatch.setattr(database_get, "user_task_count", lambda _page: 1)

    with flask_app.test_request_context("/"):
        monkeypatch.setattr(
            "lagniappe.web.responses.current_user",
            SimpleNamespace(page=admin_page, is_admin=True),
        )
        monkeypatch.setattr(
            "lagniappe.web.responses.get_template_attribute",
            lambda _tpl, _macro: lambda t: f"<li data-key='{t.urlsafe_key}'>{t.name}</li>",
        )

        due_res, status_due = tasks_main._home_task_response(undated, scope="due")
        assert status_due == 200
        assert due_res.get_json()["removed"] is True

        all_res, status_all = tasks_main._home_task_response(undated, scope="all")
        assert status_all == 200
        assert "html" in all_res.get_json()
        assert "removed" not in all_res.get_json()

        uns_res, status_uns = tasks_main._home_task_response(
            undated, scope="unscheduled"
        )
        assert status_uns == 200
        assert "html" in uns_res.get_json()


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
            SimpleNamespace(page=admin_page, is_admin=True),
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
    monkeypatch.setattr(
        task, "uncomplete", lambda **_kw: setattr(task, "completed", False)
    )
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


def test_patch_note_enforces_permissions_visibility_and_photo_rules(
    monkeypatch, authenticated_http_client
):
    author, _ = _make_user("author-1", name="Author", admin=False)
    other, _ = _make_user("other-1", name="Other", admin=False)
    admin, _ = _make_user("admin-1", name="Admin", admin=True)
    demo, _ = _make_user("demo-1", name="Demo", admin=False, demo_guest=True)

    now = datetime(2026, 12, 18, 11, 0, tzinfo=UTC)
    home_note = Entities.NOTE(
        _ds_row(
            "activity",
            "note-home-1",
            {
                "type": "note",
                "parent": author.key,
                "user": author.key,
                "body": "Initial thought",
                "visibility": "private",
                "scope": "home",
                "created": now,
                "modified": now,
            },
            parent=author.key,
        )
    )
    home_note.attach({author.key: author}, resolved_keys={author.key})

    photo_note = Entities.NOTE(
        _ds_row(
            "activity",
            "note-photo-1",
            {
                "type": "note",
                "parent": author.key,
                "user": author.key,
                "body": "Caption",
                "visibility": "private",
                "scope": "home",
                "assets": json.dumps(
                    {
                        "photo": {
                            "type": "image",
                            "path": "assets/photo.png",
                            "visibility": "private",
                            "fingerprint": "fp-note-photo-1",
                        }
                    }
                ),
                "created": now,
                "modified": now,
            },
            parent=author.key,
        )
    )
    photo_note.attach({author.key: author}, resolved_keys={author.key})
    monkeypatch.setattr(
        ImageAsset, "url", property(lambda self: f"/assets/{self.name}.png")
    )

    notes_by_key = {
        home_note.urlsafe_key: home_note,
        photo_note.urlsafe_key: photo_note,
    }
    saved_notes = []

    monkeypatch.setattr(
        Entities,
        "fetch_one",
        staticmethod(lambda key, **_kw: notes_by_key.get(key)),
    )
    monkeypatch.setattr(
        Entities,
        "save",
        staticmethod(lambda entity: saved_notes.append(entity)),
    )

    # 1. Missing note -> 404.
    client_author, headers = _login(monkeypatch, authenticated_http_client, author)
    assert (
        client_author.patch(
            "/l/notes/missing-key", json={"body": "x"}, headers=headers
        ).status_code
        == 404
    )

    # 2. Other non-admin user -> 403.
    client_other, headers_other = _login(monkeypatch, authenticated_http_client, other)
    assert (
        client_other.patch(
            f"/l/notes/{home_note.urlsafe_key}",
            json={"body": "Hijack"},
            headers=headers_other,
        ).status_code
        == 403
    )

    # 3. Demo guest -> 403.
    client_demo, headers_demo = _login(monkeypatch, authenticated_http_client, demo)
    assert (
        client_demo.patch(
            f"/l/notes/{home_note.urlsafe_key}",
            json={"body": "Demo edit"},
            headers=headers_demo,
        ).status_code
        == 403
    )

    # 4. Author cannot make a Home note "everyone" without site edit permission.
    client_author, headers_author = _login(
        monkeypatch, authenticated_http_client, author
    )
    monkeypatch.setattr(Resource.SITE, "allowed", lambda _action, user=None: False)
    assert (
        client_author.patch(
            f"/l/notes/{home_note.urlsafe_key}",
            json={"body": "Updated", "visibility": "everyone"},
            headers=headers_author,
        ).status_code
        == 403
    )

    # 5. Author cannot clear body on text-only note -> 422.
    res_empty = client_author.patch(
        f"/l/notes/{home_note.urlsafe_key}",
        json={"body": "   ", "visibility": "private"},
        headers=headers_author,
    )
    assert res_empty.status_code == 422

    # 6. Author successfully updates text note.
    res_ok = client_author.patch(
        f"/l/notes/{home_note.urlsafe_key}",
        json={"body": "Refined thought", "visibility": "private"},
        headers=headers_author,
    )
    assert res_ok.status_code == 200
    assert home_note.body == "Refined thought"
    assert home_note in saved_notes
    soup = BeautifulSoup(res_ok.get_data(as_text=True), "html.parser")
    assert soup.select_one("[data-role='note-body']").text == "Refined thought"
    assert soup.select_one("[data-action='edit-note']") is not None
    assert (
        soup.select_one("[data-action='promote-note'][data-promote='task']") is not None
    )
    promote_buttons = soup.select("[data-role='note-promote-actions'] button")
    assert len(promote_buttons) >= 1
    assert all("lp-badge" in btn.get("class", []) for btn in promote_buttons)
    promote_icons = soup.select("[data-role='note-promote-actions'] .icon")
    assert len(promote_icons) == len(promote_buttons)
    assert all("icon-base" in icon.get("class", []) for icon in promote_icons)

    # 7. Photo note can clear text body and preserves photo (omits promote chips when body empty).
    res_photo = client_author.patch(
        f"/l/notes/{photo_note.urlsafe_key}",
        json={"body": "", "visibility": "private"},
        headers=headers_author,
    )
    assert res_photo.status_code == 200
    assert not photo_note.body
    soup_photo = BeautifulSoup(res_photo.get_data(as_text=True), "html.parser")
    assert soup_photo.select_one("img") is not None
    assert soup_photo.select_one("[data-role='note-promote-actions']") is None

    # 8. Admin can edit another user's Home note and switch visibility to everyone.
    client_admin, headers_admin = _login(monkeypatch, authenticated_http_client, admin)
    monkeypatch.setattr(Resource.SITE, "allowed", lambda _action, user=None: True)
    res_admin = client_admin.patch(
        f"/l/notes/{home_note.urlsafe_key}",
        json={"body": "Admin edit", "visibility": "everyone"},
        headers=headers_admin,
    )
    assert res_admin.status_code == 200
    assert home_note.visibility == "everyone"
