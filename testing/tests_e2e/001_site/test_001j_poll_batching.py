"""Polling retains fresh authorization while sharing independent durable reads."""

from urllib.parse import quote
from uuid import uuid4
import warnings

import pytest

from lagniappe.core.definitions import Fetch, General, Levels
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import utility
from lagniappe.web import app


pytestmark = pytest.mark.e2e


@pytest.fixture
def polling_client(monkeypatch):
    # CSRF is covered at its own HTTP boundary; this story isolates Datastore read batching
    # without launching Playwright.
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    identity = f"poll-batching-{uuid4().hex[:8]}"
    email = f"{identity}@example.test"
    access_group = Entities.USER_GROUP.create(f"Poll batching access {uuid4().hex[:8]}")
    access_group.db["permissions"] = {
        General.USERS.value: Levels.CREATE.value,
        General.MODELS.value: Levels.CREATE.value,
        General.FORMS.value: Levels.CREATE.value,
    }
    Entities.save(access_group)
    actor = Entities.USER.create(
        {
            "name": identity,
            "email": email,
            "groups": [access_group],
            "test_user": True,
        }
    )
    Entities.save(actor)
    client = app.test_client()
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message=r"datetime\.datetime\.utcnow\(\) is deprecated",
            category=DeprecationWarning,
            module=r"flask_login",
        )
        login = client.get(f"/users/login?test_user={quote(email)}")
    assert login.status_code == 302
    assert client.get("/").status_code == 200
    actor = Entities.USER.load(email)
    page = Entities.PAGE.create({"name": f"Poll batching {uuid4().hex[:8]}"})
    Entities.save(page)
    try:
        yield client, actor, page
    finally:
        if remaining := Entities.fetch_one(page.key, request=Fetch.direct()):
            Entities.delete(remaining)
        if remaining_actor := Entities.fetch_one(actor.key, request=Fetch.direct()):
            Entities.delete(remaining_actor)
        if remaining_group := Entities.fetch_one(access_group.key, request=Fetch.direct()):
            Entities.delete(remaining_group)


def _payload(page):
    return {
        "version": 1, "client_id": "poll-batching-check", "closed_documents": [],
        "subscriptions": [
            {"id": "page", "type": "entity", "key": page.urlsafe_key, "revision": page.fingerprint},
            {"id": "tasks", "type": "channel", "channel": "tasks", "revision": None},
        ],
    }


# An unchanged global Tasks revision requires a quiet site between requests.
@pytest.mark.e2e_serial
def test_poll_batches_auth_entities_and_channels(polling_client, monkeypatch):
    client, user, page = polling_client
    payload = _payload(page)
    utility.site_fingerprints(["/tasks/index"])
    calls = []
    original = utility.DATA.datastore.get_multi

    def lookup(keys, **kwargs):
        calls.append(set(keys))
        return original(keys, **kwargs)

    monkeypatch.setattr(utility.DATA.datastore, "get_multi", lookup)
    candidate = client.post("/l/poll", json=payload)
    assert candidate.status_code == 200
    # One auth/root/revision batch, then its shared direct relations. Nested
    # task/file authorization, where needed, remains an independent boundary.
    assert len(calls) == 2
    assert {user.key, user.page.key, page.key, utility.DATA.datastore.key("site", "tasks")} <= calls[0]
    assert candidate.json["results"][0]["status"] == "unchanged"
    assert candidate.json["results"][1]["status"] == "changed"
    payload["subscriptions"][1]["revision"] = candidate.json["results"][1]["revision"]
    unchanged = client.post("/l/poll", json=payload)
    assert all(result["status"] == "unchanged" for result in unchanged.json["results"])

    page.name = "Changed between polls"
    Entities.save(page)
    changed = client.post("/l/poll", json=payload)
    assert changed.json["results"][0]["status"] == "changed"
    assert changed.json["results"][0]["revision"] != payload["subscriptions"][0]["revision"]


@pytest.mark.parametrize("restriction", ["page", "page-form", "task-form", "user"])
def test_batched_poll_rechecks_permissions(polling_client, restriction):
    client, user, page = polling_client
    group = Entities.USER_GROUP.create(f"Poll restricted {uuid4().hex[:8]}")
    page_form = Entities.FORM.create({"name": "Poll Page access", "form-type": "page"})
    task_form = Entities.FORM.create({"name": "Poll Task access", "form-type": "task"})
    Entities.save(group, page_form, task_form)
    page.form = page_form
    Entities.save(page)
    task = Entities.TASK.create({"name": "Poll nested Task", "page": page, "form": task_form})
    Entities.save(task)
    original_groups = list(user.groups)
    try:
        payload = _payload(page)
        payload["subscriptions"].append({
            "id": "task", "type": "entity", "key": task.urlsafe_key, "revision": None,
        })
        before = client.post("/l/poll", json=payload)
        assert before.status_code == 200
        assert all(result["status"] != "unavailable" for result in before.json["results"])
        source = {"page": page, "page-form": page_form, "task-form": task_form, "user": user}[restriction]
        source.groups = [] if restriction == "user" else [group]
        Entities.save(source)
        after = client.post("/l/poll", json=payload)
        assert after.status_code == 200
        results = {result["id"]: result for result in after.json["results"]}
        assert results["task"]["status"] == "unavailable"
        if restriction != "task-form":
            assert results["page"]["status"] == "unavailable"
    finally:
        if restriction == "user":
            user.groups = original_groups
            Entities.save(user)
        Entities.delete(task)
        page.form = None
        page.groups = []
        Entities.save(page)
        Entities.delete(page_form, task_form, group)
