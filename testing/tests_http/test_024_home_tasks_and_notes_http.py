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
    overdue_task = Entities.TASK(
        _ds_row(
            "instances",
            "task-overdue",
            {
                "type": "task",
                "name": "Overdue task",
                "hash": "task-overdue-hash",
                "active": True,
                "completed": False,
                "page": admin_page.key,
                "assigned_to": admin_page.key,
                "due_date": now - timedelta(days=2),
                "created": now - timedelta(days=3),
                "modified": now - timedelta(days=2),
            },
        )
    )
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
    for task in (overdue_task, due_task, undated_task):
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
    monkeypatch.setattr(database_get, "user_task_count", lambda _page: 3)

    query_calls = []

    def fake_home_tasks(scope, *, start_cursor=None, **_kw):
        query_calls.append((scope, start_cursor))
        if scope == "overdue":
            return SimpleNamespace(
                results=[overdue_task],
                next_cursor="ov-next" if start_cursor is None else None,
            )
        if scope == "unscheduled":
            return SimpleNamespace(results=[undated_task], next_cursor=None)
        return SimpleNamespace(results=[due_task], next_cursor=None)

    monkeypatch.setattr(database_get, "home_tasks", fake_home_tasks)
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
    assert widget_due["data-has-more"] == "false"
    assert widget_due["data-has-back"] == "false"
    assert [li["data-name"] for li in soup_due.select("[lp-entity]")] == [
        "Due soon task"
    ]
    assert soup_due.select_one("a[href='/tasks/index']") is not None
    assert soup_due.select_one("[data-role='task-pagination']") is None
    assert [
        lbl.get_text(strip=True) for lbl in soup_due.select("[data-role='task-scope']")
    ] == ["Overdue", "Due Soon", "No Due Date"]

    # Legacy ?scope=all falls back to Due Soon.
    res_legacy = client.get("/l/get/tasks?scope=all")
    assert res_legacy.status_code == 200
    soup_legacy = BeautifulSoup(res_legacy.get_data(as_text=True), "html.parser")
    assert soup_legacy.select_one("[data-widget='HomeTaskList']")["data-scope"] == "due"

    # Overdue page 1 exposes Next pagination control with scope + cursor.
    res_overdue = client.get("/l/get/tasks?scope=overdue")
    assert res_overdue.status_code == 200
    soup_ov = BeautifulSoup(res_overdue.get_data(as_text=True), "html.parser")
    widget_ov = soup_ov.select_one("[data-widget='HomeTaskList']")
    assert widget_ov["data-scope"] == "overdue"
    assert widget_ov["data-has-more"] == "true"
    assert widget_ov["data-has-back"] == "false"
    assert [li["data-name"] for li in soup_ov.select("[lp-entity]")] == [
        "Overdue task"
    ]
    next_btn = soup_ov.select_one("button[lp-control='next']")
    assert next_btn is not None
    assert "scope=overdue" in next_btn["data-route"]
    assert "cursor=ov-next" in next_btn["data-route"]
    assert soup_ov.select_one("button[lp-control='previous']") is None

    # Overdue page 2 exposes Previous pagination control with scope preserved.
    res_overdue_p2 = client.get("/l/get/tasks?scope=overdue&cursor=ov-next")
    assert res_overdue_p2.status_code == 200
    soup_ov2 = BeautifulSoup(res_overdue_p2.get_data(as_text=True), "html.parser")
    widget_ov2 = soup_ov2.select_one("[data-widget='HomeTaskList']")
    assert widget_ov2["data-has-more"] == "false"
    assert widget_ov2["data-has-back"] == "true"
    prev_btn = soup_ov2.select_one("button[lp-control='previous']")
    assert prev_btn is not None
    assert "scope=overdue" in prev_btn["data-route"]
    assert soup_ov2.select_one("button[lp-control='next']") is None

    res_unscheduled = client.get("/l/get/tasks?scope=unscheduled")
    assert res_unscheduled.status_code == 200
    soup_uns = BeautifulSoup(res_unscheduled.get_data(as_text=True), "html.parser")
    assert (
        soup_uns.select_one("[data-widget='HomeTaskList']")["data-scope"]
        == "unscheduled"
    )
    assert [li["data-name"] for li in soup_uns.select("[lp-entity]")] == ["Backlog task"]

    # Non-admin users without global Task View permission still get All Active Tasks link.
    member, member_page = _make_user("member-scope", name="Member", admin=False)
    member_client, _member_headers = _login(monkeypatch, authenticated_http_client, member)
    monkeypatch.setattr(database_get, "user_open_tasks", lambda _page: [])
    res_member = member_client.get("/l/get/tasks?scope=due")
    assert res_member.status_code == 200
    soup_member = BeautifulSoup(res_member.get_data(as_text=True), "html.parser")
    assert soup_member.select_one("a[href='/tasks/index']") is not None


def test_home_task_response_respects_active_scope(monkeypatch):
    from lagniappe.core.tools.tasks import scheduling

    admin, admin_page = _make_user("admin-task-scope", name="Admin", admin=True)
    today_start = datetime(2026, 12, 18, 0, 0, tzinfo=UTC)
    due_soon_end = datetime(2026, 12, 26, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(
        scheduling,
        "home_task_window_bounds",
        lambda _user=None: (today_start, due_soon_end),
    )

    def _task(task_id: str, name: str, due_date):
        entity = Entities.TASK(
            _ds_row(
                "instances",
                task_id,
                {
                    "type": "task",
                    "name": name,
                    "active": True,
                    "completed": False,
                    "page": admin_page.key,
                    "assigned_to": admin_page.key,
                    "due_date": due_date,
                    "created": today_start,
                    "modified": today_start,
                },
            )
        )
        entity.attach({admin_page.key: admin_page}, resolved_keys={admin_page.key})
        return entity

    overdue = _task("task-scope-ov", "Late item", today_start - timedelta(days=1))
    due_today = _task("task-scope-due", "Today item", today_start + timedelta(hours=10))
    far_future = _task("task-scope-far", "Future item", due_soon_end + timedelta(days=2))
    undated = _task("task-scope-1", "Loose item", None)
    monkeypatch.setattr(database_get, "user_task_count", lambda _page: 4)

    with flask_app.test_request_context("/"):
        monkeypatch.setattr(
            "lagniappe.web.responses.current_user",
            SimpleNamespace(page=admin_page, is_admin=True),
        )
        monkeypatch.setattr(
            "lagniappe.web.responses.get_template_attribute",
            lambda _tpl, _macro: lambda t: f"<li data-key='{t.urlsafe_key}'>{t.name}</li>",
        )

        # Undated task: visible only in unscheduled.
        due_res, status_due = tasks_main._home_task_response(undated, scope="due")
        assert status_due == 200
        assert due_res.get_json()["removed"] is True
        assert due_res.get_json()["scheduled"] is False
        assert due_res.get_json()["overdue"] is False

        ov_undated, _ = tasks_main._home_task_response(undated, scope="overdue")
        assert ov_undated.get_json()["removed"] is True

        uns_res, status_uns = tasks_main._home_task_response(
            undated, scope="unscheduled"
        )
        assert status_uns == 200
        assert "html" in uns_res.get_json()

        # Overdue task: visible in overdue, removed (with overdue=True) in due.
        ov_res, _ = tasks_main._home_task_response(overdue, scope="overdue")
        assert "html" in ov_res.get_json()
        ov_in_due, _ = tasks_main._home_task_response(overdue, scope="due")
        assert ov_in_due.get_json()["removed"] is True
        assert ov_in_due.get_json()["overdue"] is True

        # Due-today task: visible in due (and legacy "all"), removed in overdue.
        today_in_due, _ = tasks_main._home_task_response(due_today, scope="due")
        assert "html" in today_in_due.get_json()
        today_in_legacy, _ = tasks_main._home_task_response(due_today, scope="all")
        assert "html" in today_in_legacy.get_json()
        today_in_ov, _ = tasks_main._home_task_response(due_today, scope="overdue")
        assert today_in_ov.get_json()["removed"] is True
        assert today_in_ov.get_json()["overdue"] is False

        # Far-future task: removed in both overdue and due.
        far_in_due, _ = tasks_main._home_task_response(far_future, scope="due")
        assert far_in_due.get_json()["removed"] is True
        assert far_in_due.get_json()["scheduled"] is True
        assert far_in_due.get_json()["overdue"] is False


def test_task_change_due_date_supports_exact_undo_restore_and_completed_flag(
    monkeypatch, authenticated_http_client
):
    admin, admin_page = _make_user("admin-undo-1")
    now = datetime.now(UTC)
    original_due = now + timedelta(days=1)
    restore_iso = original_due.strftime("%Y-%m-%d")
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
        data={"newDueDate": "tomorrow", "scope": "due"},
        headers=headers,
    )
    assert res_postpone.status_code == 200
    assert task.postponed_from == original_due

    # 2. Undo restore brings back exact prior due date and clears postponed_from.
    res_undo = client.put(
        f"/tasks/{task.urlsafe_key}/change-due-date",
        data={
            "restore": "true",
            "restoreDueDate": restore_iso,
            "restorePostponedFrom": "",
            "scope": "due",
        },
        headers=headers,
    )
    assert res_undo.status_code == 200
    payload = res_undo.get_json()
    assert "html" in payload
    assert task.postponed_from is None
    assert task.due_date is not None
    assert task.due_date.strftime("%Y-%m-%d") in {
        restore_iso,
        (original_due + timedelta(days=1)).strftime("%Y-%m-%d"),
    }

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
