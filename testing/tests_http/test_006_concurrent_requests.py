"""Threaded requests preserve authenticated identity, access and mutation headers."""

from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier

from flask import session
from flask_login import current_user
from google.cloud.datastore import Entity, Key
import pytest

from lagniappe import CONFIG
from lagniappe.core.definitions import Action
from lagniappe.core.entities import Entities
from lagniappe.core.tools.cache import notification_state
from lagniappe.core.tools.email.notifications import presence
from lagniappe.web import app


@pytest.mark.http
def test_overlapping_sessions_preserve_page_access_and_notification_headers(monkeypatch):
    def row(kind, name, **fields):
        record = Entity(key=Key(kind, name, project="offline"))
        record.update(type=kind, hash=name, name=name, **fields)
        return record

    page = Entities.PAGE(row("page", "private", requires=["private"]))
    users = [
        Entities.USER(row("user", name, email=f"{name}@example.test"))
        for name in ("member", "outsider")
    ]
    users[0].permissions = {page.hash: "VIEW"}
    users[1].permissions = {}
    by_email = {user.get_id(): user for user in users}
    monkeypatch.setattr(app.login_manager, "_user_callback", by_email.get)
    monkeypatch.setattr(presence, "record_site_activity", lambda _key: None)
    overlap = Barrier(2, timeout=5)

    def view():
        actor = current_user._get_current_object()
        count = 3 if actor.name == "member" else 7
        notification_state.record(actor, dict(generation=actor.name, revision=1, count=count))
        overlap.wait()
        return (
            {"actor": current_user.name, "session": session[CONFIG.LOGIN_USER_KEY]},
            200 if current_user.has_permission(page, Action.VIEW) else 403,
        )

    monkeypatch.setitem(app.view_functions, "users.login_agent", view)

    def request_as(actor):
        client = app.test_client()
        with client.session_transaction() as state:
            state["_user_id"] = actor.get_id()
            state[CONFIG.LOGIN_USER_KEY] = actor.urlsafe_key
        response = client.get("/users/agent-login")
        return response.status_code, response.json, json.loads(response.headers["X-Lagniappe-Notification-State"])

    with ThreadPoolExecutor(max_workers=2) as threads:
        responses = list(threads.map(request_as, users))
    for actor, (status, count), response in zip(users, [(200, 3), (403, 7)], responses, strict=True):
        assert response == (
            status,
            {"actor": actor.name, "session": actor.urlsafe_key},
            {"generation": actor.name, "revision": 1, "count": count},
        )
