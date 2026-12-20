"""Offline HTTP contract tests for Phase 6 backend wire & conflict alignment.

Covers:
- Unified HTTP 409 conflict envelopes with explicit ``conflict_kind`` discriminator
  (``revision``, ``offline_fingerprint``, ``generation``, ``lock``) +
  ``X-Lagniappe-Entity-Revisions`` headers.
- ``conflict_response()`` hydrating Tasks with ``Fetch.nested(TASK_SAVE_REQUIREMENTS)``.
- ``POST /tasks/<key>/personal`` deduplicating retries via ``offline-id``
  (including concurrent pre-read miss race and overly long ID rejection).
- Offline accepted replay alignment on ``pages.update`` and ``tasks.update``
  (minimal ``{"ok": true}`` + revisions header + sync notification).
- ``responses.page_info()`` / ``responses.page_task()`` top-level ``generation``,
  ``migration_notice``, and ``meta``; removal of ``data-operation-bootstrap``;
  removal of unused ``schema``/``submission`` from ``responses.user_settings()``.
- ``POST /l/refresh`` falling back cleanly on saved ``Filter`` views.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from typing import Any, cast

from flask_login import login_user
import pytest

from lagniappe.core.definitions import Fetch, FetchReason
from lagniappe.core.entities import Entities
from lagniappe.core.entities.task import MAX_OFFLINE_TASK_ID_LENGTH, Task
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.filters.contract import CompiledFilter
from lagniappe.web import app as flask_app
from lagniappe.web import deferred_autofill
from testing.tests_http.test_014_pages_tasks_http import (
    offline_env as offline_env,
)


pytestmark = pytest.mark.http


def _create_page_and_task_fixture(offline_env):
    owner = offline_env.create_user(
        name="Wire Contract Owner",
        email="wire-owner@example.test",
        owner=True,
        admin=True,
    )
    category = Entities.CATEGORY.create(
        {"name": "Wire Category", "description": "Initial description"}
    )
    category.save()
    extra_category = Entities.CATEGORY.create({"name": "Secondary Wire Category"})
    extra_category.save()

    page_form = Entities.FORM.create(
        {
            "name": "Wire Page Form",
            "form-type": "page",
            "schema": [
                {"id": "summary", "type": "input", "input": "text", "title": "Summary"}
            ],
        }
    )
    page_form.save()
    task_form = Entities.FORM.create(
        {
            "name": "Wire Task Form",
            "form-type": "task",
            "schema": [
                {"id": "notes", "type": "input", "input": "text", "title": "Notes"}
            ],
        }
    )
    task_form.save()

    page = Entities.PAGE.create(
        {
            "name": "Wire Page",
            "description": "Page description",
            "model": category,
            "categories": [extra_category],
            "form": page_form,
        }
    )
    page.form_submission(cast(Any, {"summary": "Initial page summary"}))
    page.save()

    task = Entities.TASK.create(
        {
            "name": "Wire Task",
            "page": page,
            "form": task_form,
        }
    )
    task.form_submission(cast(Any, {"notes": "Initial task notes"}))
    task.save()
    return owner, category, extra_category, page_form, task_form, page, task


def _parsed_entity_revisions(response) -> list[dict[str, Any]]:
    raw = response.headers.get("X-Lagniappe-Entity-Revisions")
    assert raw is not None
    parsed = json.loads(raw)
    assert isinstance(parsed, list)
    return parsed


def test_unified_409_conflict_envelopes_for_page_and_task_updates(
    offline_env, monkeypatch: pytest.MonkeyPatch
):
    owner, category, extra_category, page_form, _task_form, page, task = (
        _create_page_and_task_fixture(offline_env)
    )
    client = offline_env.client_for(owner)
    headers = offline_env.csrf_headers(client)

    # 1. Offline fingerprint conflict on Page -> HTTP 409 + offline_fingerprint + meta/generation/migration_notice
    page_offline = client.put(
        f"/pages/{page.urlsafe_key}/update",
        data={
            "name": page.name,
            "description": page.description,
            "category": extra_category.urlsafe_key,
            "form": page_form.urlsafe_key,
            "summary": "Offline page edit",
            "form-generation": str(page.generation),
            "form-revision": page.autofill_revision,
            "offline": "True",
            "offline-fingerprint": "stale-page-fingerprint",
        },
        headers=headers,
    )
    assert page_offline.status_code == 409
    page_payload = page_offline.get_json()
    assert page_payload["conflict"] is True
    assert page_payload["conflict_kind"] == "offline_fingerprint"
    assert page_payload["generation"] == page.generation
    assert page_payload["migration_notice"] == []
    assert page_payload["meta"] == {
        "name": page.name,
        "description": page.description,
        "form": page_form.urlsafe_key,
        "categories": sorted([category.urlsafe_key, extra_category.urlsafe_key]),
    }
    assert "data-operation-bootstrap" not in page_payload["html"]
    assert any(
        item["key"] == page.urlsafe_key for item in _parsed_entity_revisions(page_offline)
    )

    # 2. Offline fingerprint conflict on Task -> HTTP 409 + offline_fingerprint + generation/migration_notice
    task_offline = client.put(
        f"/tasks/{task.urlsafe_key}/update",
        data={
            "active": "TaskForm",
            "notes": "Offline task edit",
            "form-generation": str(task.generation),
            "form-revision": task.autofill_revision,
            "offline": "True",
            "offline-fingerprint": "stale-task-fingerprint",
        },
        headers=headers,
    )
    assert task_offline.status_code == 409
    task_payload = task_offline.get_json()
    assert task_payload["conflict"] is True
    assert task_payload["conflict_kind"] == "offline_fingerprint"
    assert task_payload["generation"] == task.generation
    assert task_payload["migration_notice"] == []
    assert "data-operation-bootstrap" not in task_payload["html"]
    assert any(
        item["key"] == task.urlsafe_key for item in _parsed_entity_revisions(task_offline)
    )

    # 3. Stale form-revision conflict -> HTTP 409 + revision + Task hydrated with TASK_SAVE_REQUIREMENTS
    observed_fetches: list[tuple[object, object]] = []
    real_fetch_one = Entities.fetch_one

    def spy_fetch_one(identifier, *args, **kwargs):
        observed_fetches.append((identifier, kwargs.get("request")))
        return real_fetch_one(identifier, *args, **kwargs)

    monkeypatch.setattr(Entities, "fetch_one", spy_fetch_one)
    task_revision = client.put(
        f"/tasks/{task.urlsafe_key}/update",
        data={
            "active": "TaskForm",
            "notes": "Stale revision edit",
            "form-generation": str(task.generation),
            "form-revision": "outdated-revision",
        },
        headers=headers,
    )
    assert task_revision.status_code == 409
    rev_payload = task_revision.get_json()
    assert rev_payload["conflict"] is True
    assert rev_payload["conflict_kind"] == "revision"
    expected_task_request = Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS)
    assert any(
        identifier == task.key and req == expected_task_request
        for identifier, req in observed_fetches
    )

    # 4. Stale form-generation conflict -> HTTP 409 + generation (PUT), while PATCH remains 422
    page_gen = client.put(
        f"/pages/{page.urlsafe_key}/update",
        data={
            "name": page.name,
            "description": page.description,
            "category": extra_category.urlsafe_key,
            "form": page_form.urlsafe_key,
            "summary": "Stale generation edit",
            "form-generation": str(page.generation + 9),
            "form-revision": page.autofill_revision,
        },
        headers=headers,
    )
    assert page_gen.status_code == 409
    gen_payload = page_gen.get_json()
    assert gen_payload["conflict"] is True
    assert gen_payload["conflict_kind"] == "generation"
    assert gen_payload["generation"] == page.generation

    patch_gen = client.patch(
        f"/pages/{page.urlsafe_key}/patch",
        json={
            "schema_id": "summary",
            "value": "Stale inline edit",
            "form_generation": page.generation + 9,
        },
        headers=headers,
    )
    assert patch_gen.status_code == 422

    # 5. Lock conflict -> HTTP 409 + already_running + conflict_kind="lock" (no conflict: True)
    monkeypatch.setattr(
        deferred_autofill,
        "active_lock",
        lambda _entity: {
            "locked": True,
            "blocks_edit": True,
            "scope": "form-change",
            "operation": "op-lock-1",
            "revision": 3,
        },
    )
    locked = client.put(
        f"/pages/{page.urlsafe_key}/update",
        data={
            "name": page.name,
            "form": page_form.urlsafe_key,
            "summary": "Blocked by lock",
            "form-generation": str(page.generation),
            "form-revision": page.autofill_revision,
        },
        headers=headers,
    )
    assert locked.status_code == 409
    lock_payload = locked.get_json()
    assert lock_payload["already_running"] is True
    assert lock_payload["conflict_kind"] == "lock"
    assert "conflict" not in lock_payload


def test_personal_task_offline_id_deduplicates_retries_and_races(
    offline_env, monkeypatch: pytest.MonkeyPatch
):
    owner = offline_env.create_user(
        name="Personal Task Owner",
        email="personal-offline@example.test",
        owner=True,
        admin=True,
    )
    monkeypatch.setattr(
        database_get,
        "user_task_count",
        lambda page: sum(
            1
            for row in offline_env.ds._rows.values()
            if row.get("type") == "task"
            and row.get("active", True)
            and not row.get("completed", False)
            and (row.get("page") == page.key or row.get("assigned_to") == page.key)
        ),
    )
    client = offline_env.client_for(owner)
    headers = offline_env.csrf_headers(client)

    due = (datetime.now(UTC) + timedelta(days=1)).strftime("%Y-%m-%d")
    payload = {
        "name": "Queued personal task",
        "description": "Created while offline",
        "due-date": due,
        "offline": "True",
        "offline-id": "personal-task-uuid-1",
    }
    route = f"/tasks/{owner.page.urlsafe_key}/personal"

    first = client.post(route, data=payload, headers=headers)
    second = client.post(route, data=payload, headers=headers)
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.get_json()["html"] == second.get_json()["html"]

    task_rows = [
        row for row in offline_env.ds._rows.values() if row.get("type") == "task"
    ]
    assert len(task_rows) == 1
    expected_key = Task.offline_key(owner.page, owner, "personal-task-uuid-1")
    assert task_rows[0].key == expected_key

    # Concurrent race: pre-read misses, guarded mutation conflicts, and retry returns existing task.
    real_fetch_one = Entities.fetch_one
    missed = {"once": False}

    def racy_fetch_one(identifier, *args, **kwargs):
        if identifier == expected_key and not missed["once"]:
            missed["once"] = True
            return None
        return real_fetch_one(identifier, *args, **kwargs)

    monkeypatch.setattr(Entities, "fetch_one", racy_fetch_one)
    raced = client.post(route, data=payload, headers=headers)
    assert raced.status_code == 200
    assert raced.get_json()["html"] == first.get_json()["html"]
    task_rows_after_race = [
        row for row in offline_env.ds._rows.values() if row.get("type") == "task"
    ]
    assert len(task_rows_after_race) == 1

    # Overly long offline-id values are rejected cleanly with 422.
    invalid = client.post(
        route,
        data={**payload, "offline-id": "x" * (MAX_OFFLINE_TASK_ID_LENGTH + 1)},
        headers=headers,
    )
    assert invalid.status_code == 422


def test_offline_accepted_replays_align_page_and_task_envelopes(offline_env):
    owner, _category, extra_category, page_form, _task_form, page, task = (
        _create_page_and_task_fixture(offline_env)
    )
    client = offline_env.client_for(owner)
    headers = offline_env.csrf_headers(client)

    page_ok = client.put(
        f"/pages/{page.urlsafe_key}/update",
        data={
            "name": page.name,
            "description": page.description,
            "category": extra_category.urlsafe_key,
            "form": page_form.urlsafe_key,
            "summary": "Accepted offline page edit",
            "form-generation": str(page.generation),
            "form-revision": page.autofill_revision,
            "offline": "True",
            "offline-fingerprint": page.fingerprint,
        },
        headers=headers,
    )
    assert page_ok.status_code == 200
    assert page_ok.get_json() == {"ok": True}
    assert any(
        item["key"] == page.urlsafe_key for item in _parsed_entity_revisions(page_ok)
    )

    task_ok = client.put(
        f"/tasks/{task.urlsafe_key}/update",
        data={
            "active": "TaskForm",
            "notes": "Accepted offline task edit",
            "form-generation": str(task.generation),
            "form-revision": task.autofill_revision,
            "offline": "True",
            "offline-fingerprint": task.fingerprint,
        },
        headers=headers,
    )
    assert task_ok.status_code == 200
    assert task_ok.get_json() == {"ok": True}
    assert any(
        item["key"] == task.urlsafe_key for item in _parsed_entity_revisions(task_ok)
    )

    notifications = [
        row.get("body")
        for row in offline_env.ds._rows.values()
        if row.get("type") == "notification"
    ]
    assert "Offline page update synced." in notifications
    assert "Offline task update synced." in notifications


def test_user_settings_omits_unused_schema_and_submission_and_refresh_drops_filters(
    offline_env,
):
    owner, category, _extra, page_form, _task_form, _page, _task = (
        _create_page_and_task_fixture(offline_env)
    )
    member = offline_env.create_user(
        name="Wire Member",
        email="wire-member@example.test",
    )
    member_page = Entities.fetch_one(member.page, request=Fetch.direct())
    assert member_page is not None
    member_page.form = page_form
    member_page.save()

    client = offline_env.client_for(owner)
    headers = offline_env.csrf_headers(client)

    settings_get = client.get(
        f"/pages/{member.page.urlsafe_key}/user-settings/replace",
        headers=headers,
    )
    assert settings_get.status_code == 200
    get_payload = settings_get.get_json()
    assert "html" in get_payload
    assert "schema" not in get_payload
    assert "submission" not in get_payload

    settings_put = client.put(
        f"/pages/{member.page.urlsafe_key}/update",
        data={
            "role": "user-settings",
            "name": "Renamed Wire Member",
            "email": member.email,
        },
        headers=headers,
    )
    assert settings_put.status_code == 200, settings_put.get_data(as_text=True)
    put_payload = settings_put.get_json()
    assert "html" in put_payload
    assert "schema" not in put_payload
    assert "submission" not in put_payload

    with flask_app.test_request_context("/"):
        login_user(owner)
        saved_filter = Entities.FILTER.create(
            category,
            CompiledFilter(
                definitions=(),
                contract={"version": 1, "conditions": []},
                related=(),
            ),
        )
        saved_filter.name = "Saved Wire Filter"
        saved_filter.save()

    refreshed = client.post(
        "/l/refresh",
        json={
            "view": {"key": saved_filter.urlsafe_key, "hash": saved_filter.hash},
            "targets": [{"id": "table", "rows": []}],
        },
        headers=headers,
    )
    assert refreshed.status_code == 200
    assert refreshed.get_json()["targets"] == [{"id": "table", "fallback": True}]


def test_user_page_reassignment_redirects_hides_unviewable_category_and_surfaces_my_page_tasks(
    offline_env, monkeypatch
):
    from bs4 import BeautifulSoup
    from lagniappe.core.tools import cache as cache_tools
    from testing.utility.mock_restrictions import MockRestrictions

    owner = offline_env.create_user(
        name="Reassign Owner",
        email="reassign-owner@example.test",
        owner=True,
        admin=True,
    )
    staff_group = Entities.USER_GROUP.create({"name": "Staff Only"})
    staff_group.save()
    adopters = Entities.CATEGORY.create({"name": "Adopters"})
    adopters.save()

    open_form = Entities.FORM.create(
        {
            "name": "Adoption Agreement",
            "form-type": "task",
            "schema": [{"id": "notes", "type": "text", "label": "Notes"}],
        }
    )
    open_form.save()
    restricted_form = Entities.FORM.create(
        {
            "name": "Internal Screening",
            "form-type": "task",
            "schema": [{"id": "score", "type": "text", "label": "Score"}],
        }
    )
    restricted_form.groups = [staff_group]
    restricted_form.save()

    target_page = Entities.PAGE.create(
        {"name": "Marcus Reed", "model": adopters}
    )
    target_page.save()

    due_soon = datetime.now(UTC) + timedelta(days=2)
    visible_task = Entities.TASK.create(
        {
            "name": "Adoption Agreement",
            "page": target_page,
            "form": open_form,
            "due_date": due_soon,
        }
    )
    visible_task.save()
    hidden_task = Entities.TASK.create(
        {
            "name": "Internal Screening",
            "page": target_page,
            "form": restricted_form,
            "due_date": due_soon,
        }
    )
    hidden_task.save()

    member = offline_env.create_user(
        name="Test Account",
        email="reassigned-adopter@example.test",
    )
    original_page_key = member.page.urlsafe_key
    original_auth_fp = member.authorization_fingerprint

    deleted_search_entries: list[tuple[str, str]] = []
    real_delete_search = cache_tools.delete_entity_from_search

    def _spy_delete_search(kind, entity, *args, **kwargs):
        deleted_search_entries.append((kind, entity.urlsafe_key))
        return real_delete_search(kind, entity, *args, **kwargs)

    monkeypatch.setattr(cache_tools, "delete_entity_from_search", _spy_delete_search)

    owner_client = offline_env.client_for(owner)
    owner_headers = offline_env.csrf_headers(owner_client)

    reassign_resp = owner_client.put(
        f"/pages/{original_page_key}/update",
        data={
            "role": "user-settings",
            "name": member.name,
            "email": member.email,
            "reassign-page": target_page.urlsafe_key,
        },
        headers=owner_headers,
    )
    assert reassign_resp.status_code == 200, reassign_resp.get_data(as_text=True)
    assert reassign_resp.get_json() == {
        "redirect": f"/pages/{target_page.urlsafe_key}"
    }
    assert ("page", target_page.urlsafe_key) in deleted_search_entries
    assert ("user", original_page_key) in deleted_search_entries

    reloaded_member = Entities.USER.load(member.email)
    assert reloaded_member is not None
    assert reloaded_member.page.key == target_page.key
    assert reloaded_member.invalidate_cache is True
    assert reloaded_member.authorization_fingerprint != original_auth_fp

    # Simulate production Redis ENTITY_HASHES where user pages have kind == "user".
    with MockRestrictions(
        kind_overrides={
            target_page.hash: {
                "hash": target_page.hash,
                "kind": "user",
                "requires": ["users"],
            },
            adopters.hash: {
                "hash": adopters.hash,
                "kind": "category",
                "requires": ["models"],
            },
        }
    ).patch_cache():
        member_client = offline_env.client_for(reloaded_member)

        # 1. Unviewable category breadcrumb is hidden on the reassigned My Page header.
        page_resp = member_client.get(f"/pages/{target_page.urlsafe_key}")
        assert page_resp.status_code == 200, page_resp.get_data(as_text=True)
        page_soup = BeautifulSoup(page_resp.get_data(as_text=True), "html.parser")
        header_nav = page_soup.select_one("nav[data-nav='view']")
        assert header_nav is not None
        assert header_nav.select("a[data-kind='category']") == []
        assert "Adopters" not in header_nav.get_text()

        # 2. Home Tasks shows the viewable My Page task and filters the badge count to 1.
        home_tasks_resp = member_client.get("/l/get/tasks?scope=due")
        assert home_tasks_resp.status_code == 200, home_tasks_resp.get_data(as_text=True)
        home_soup = BeautifulSoup(
            home_tasks_resp.get_data(as_text=True), "html.parser"
        )
        badge = home_soup.select_one("[data-role='user-task-count']")
        assert badge is not None
        assert badge.get_text(strip=True) == "1"
        task_names = [li["data-name"] for li in home_soup.select("[lp-entity]")]
        assert task_names == ["Adoption Agreement"]

        # 3. Active Tasks index also shows the viewable My Page task and hides the restricted one.
        index_rows_resp = member_client.get("/tasks/rows")
        assert index_rows_resp.status_code == 200, index_rows_resp.get_data(as_text=True)
        index_text = index_rows_resp.get_data(as_text=True)
        assert "Adoption Agreement" in index_text
        assert "Internal Screening" not in index_text

    # 4. Removing the user still returns {"reload": True}.
    remove_resp = owner_client.put(
        f"/pages/{target_page.urlsafe_key}/update",
        data={
            "role": "user-settings",
            "name": target_page.name,
            "email": member.email,
            "remove-user": "true",
        },
        headers=owner_headers,
    )
    assert remove_resp.status_code == 200, remove_resp.get_data(as_text=True)
    assert remove_resp.get_json() == {"reload": True}
