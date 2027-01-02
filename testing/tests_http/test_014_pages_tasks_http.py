"""Offline HTTP contract tests for page/task validation, permissions, notes ETag, and task-list validation.

Covers HTTP-layer contracts downshifted from ``005_pages`` and ``006_tasks``:
- Typed form submission validation (422 without saving) for Page and Task updates
- Forged hidden internal-link targets on Page updates (422 without saving)
- Non-group reference rejection on Page view-access updates (422 without saving)
- Page form-state rendering without loading Page tasks across task states
- Empty-notes discovery changing Page ETag without advancing ``modified`` (200 -> 200 -> 304)
- Forbidden Task view ETag stability under ``If-None-Match`` and forbidden history/combine routes
- Forged hidden File keys on Task update and Page file upload (422 without mutation)
- Scope-bound signed attachment claims on Task file upload and Task creation
- Task-list stale-session recovery, experiment batched/unbatched parity, post-root-read race,
  and deferred-job boundary / mid-render race handling
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, UTC
import io
import json
from types import SimpleNamespace
from typing import Any, cast

from bs4 import BeautifulSoup
from flask import session as flask_session
from flask_wtf.csrf import generate_csrf
from google.cloud import datastore
from google.cloud.datastore import query as datastore_query
import pytest

from lagniappe import CONFIG
from lagniappe.core.definitions import Action, Fetch, FetchReason
from lagniappe.core.entities import Entities
from lagniappe.core.mutations import executor as mutation_executor
from lagniappe.core.properties.user_groups import get_view_hashes
from lagniappe.core.tools import cache as cache_tools
from lagniappe.core.tools.cache import details as cache_details
from lagniappe.core.tools.database import assets as database_assets
from lagniappe.core.tools.database import core as database_core
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import task_history
from lagniappe.core.tools.deferred_jobs.service import DeferredJobs
from lagniappe.core.tools.polling import task_lists
from lagniappe.web import app as flask_app
from lagniappe.web import responses
from lagniappe.web.auth import LOGIN_USER_KEY, LOGIN_USER_PAGE_KEY
from lagniappe.web.pagination import HistoryLinks


pytestmark = pytest.mark.http

_PROJECT = "test-project"

INTERNAL_LINKS_SCHEMA = [
    {
        "id": "top_link",
        "type": "link",
        "title": "Top link",
        "location": "in",
    },
    {
        "id": "with_rows",
        "type": "table",
        "title": "With rows",
        "columns": [
            {
                "id": "row_rel",
                "type": "link",
                "title": "Related",
                "location": "in",
            }
        ],
    },
]


class _FakeMutation:
    def __init__(self, entity: datastore.Entity) -> None:
        self.upsert = entity
        self.update: datastore.Entity | None = None
        self.property_mask = SimpleNamespace(paths=[])


class _InMemoryWriter:
    def __init__(self, store: _InMemoryDatastore) -> None:
        self._store = store
        self.mutations: list[_FakeMutation] = []
        self._deletes: list[datastore.Key] = []

    def __enter__(self) -> _InMemoryWriter:
        return self

    def __exit__(self, exc_type, _exc, _tb) -> None:
        if exc_type is not None:
            return
        for mutation in self.mutations:
            entity = mutation.update if mutation.update is not None else mutation.upsert
            entity_key = entity.key
            assert entity_key is not None
            paths = list(mutation.property_mask.paths)
            if paths:
                existing = self._store._rows.get(entity_key)
                if existing is None:
                    raise KeyError(f"Masked update target missing: {entity_key}")
                updated = _clone_row(existing)
                for field in paths:
                    if field in entity:
                        updated[field] = deepcopy(entity[field])
                    else:
                        updated.pop(field, None)
                self._store._rows[entity_key] = updated
            else:
                self._store._rows[entity_key] = _clone_row(entity)
        for key in self._deletes:
            self._store._rows.pop(key, None)

    def put(self, entity: datastore.Entity) -> None:
        self.mutations.append(_FakeMutation(entity))

    def delete(self, key: datastore.Key) -> None:
        self._deletes.append(key)


def _clone_row(row: datastore.Entity) -> datastore.Entity:
    copy = datastore.Entity(
        key=row.key,
        exclude_from_indexes=tuple(getattr(row, "exclude_from_indexes", ()) or ()),
    )
    for field, value in row.items():
        copy[field] = deepcopy(value)
    return copy


def _matches_ancestor(key: datastore.Key, ancestor: datastore.Key) -> bool:
    current = key.parent
    while current is not None:
        if current == ancestor:
            return True
        current = current.parent
    return False


def _matches_filter(row: datastore.Entity, flt: object) -> bool:
    if isinstance(flt, datastore_query.And):
        return all(_matches_filter(row, sub) for sub in flt.filters)
    if isinstance(flt, datastore_query.Or):
        return any(_matches_filter(row, sub) for sub in flt.filters)
    if isinstance(flt, datastore_query.PropertyFilter):
        prop = flt.property_name
        op = flt.operator
        target = flt.value
        if prop == "__key__":
            val = row.key
        elif prop not in row:
            return False
        else:
            val = row[prop]
        values = val if isinstance(val, list) else [val]
        if op == "=":
            return any(item == target for item in values)
        if op == "!=":
            return all(item != target for item in values)
        if op == "IN":
            return any(item in target for item in values)
        if op == "NOT_IN":
            return all(item not in target for item in values)
        if op == "<":
            return any(item is not None and item < target for item in values)
        if op == "<=":
            return any(item is not None and item <= target for item in values)
        if op == ">":
            return any(item is not None and item > target for item in values)
        if op == ">=":
            return any(item is not None and item >= target for item in values)
    return True


class _InMemoryQueryResult:
    def __init__(self, rows: list[datastore.Entity]) -> None:
        self._rows = rows
        self.pages = iter([rows])
        self.next_page_token = None

    def __iter__(self):
        return iter(self._rows)


class _InMemoryQuery:
    def __init__(
        self,
        store: _InMemoryDatastore,
        *,
        kind: str | None = None,
        ancestor: datastore.Key | None = None,
    ) -> None:
        self._store = store
        self._kind = kind
        self._ancestor = ancestor
        self._filters: list[object] = []
        self.order: list[str] = []
        self.projection: list[str] = []
        self.distinct_on: list[str] = []
        self._keys_only = False

    def add_filter(self, *, filter: object) -> _InMemoryQuery:
        self._filters.append(filter)
        return self

    def keys_only(self) -> None:
        self._keys_only = True

    def fetch(self, *, start_cursor=None, limit: int | None = None, read_time=None):
        rows: list[datastore.Entity] = []
        for row in self._store._rows.values():
            row_key = row.key
            if row_key is None:
                continue
            if self._kind is not None and row_key.kind != self._kind:
                continue
            if self._ancestor is not None and not _matches_ancestor(
                row_key, self._ancestor
            ):
                continue
            if not all(_matches_filter(row, flt) for flt in self._filters):
                continue
            rows.append(
                datastore.Entity(key=row_key) if self._keys_only else _clone_row(row)
            )
        if limit is not None:
            rows = rows[:limit]
        return _InMemoryQueryResult(rows)


class _InMemoryDatastore:
    """In-memory Datastore client for faithful offline Flask route tests."""

    def __init__(self) -> None:
        self._rows: dict[datastore.Key, datastore.Entity] = {}
        self._next_id = 1000
        self.get_multi_calls: list[set[datastore.Key]] = []
        self.on_get_multi = None

    def key(self, *flat_path: object, parent: datastore.Key | None = None) -> datastore.Key:
        return datastore.Key(*flat_path, parent=parent, project=_PROJECT)

    def entity(
        self,
        key: datastore.Key | None = None,
        exclude_from_indexes: tuple[str, ...] = (),
    ) -> datastore.Entity:
        return datastore.Entity(key=key, exclude_from_indexes=exclude_from_indexes)

    def allocate_ids(self, partial: datastore.Key, count: int) -> list[datastore.Key]:
        allocated: list[datastore.Key] = []
        prefix = tuple(partial.flat_path)
        for _ in range(count):
            self._next_id += 1
            allocated.append(datastore.Key(*prefix, self._next_id, project=_PROJECT))
        return allocated

    def get(self, key: datastore.Key, transaction=None) -> datastore.Entity | None:
        row = self._rows.get(key)
        return _clone_row(row) if row is not None else None

    def get_multi(
        self,
        keys: list[datastore.Key],
        missing: list[datastore.Entity] | None = None,
        transaction=None,
    ) -> list[datastore.Entity]:
        self.get_multi_calls.append(set(keys))
        found: list[datastore.Entity] = []
        for key in keys:
            row = self._rows.get(key)
            if row is not None:
                found.append(_clone_row(row))
            elif missing is not None:
                missing.append(datastore.Entity(key=key))
        if self.on_get_multi is not None:
            self.on_get_multi(keys, found)
        return found

    def put(self, entity: datastore.Entity) -> None:
        entity_key = entity.key
        assert entity_key is not None
        self._rows[entity_key] = _clone_row(entity)

    def put_multi(self, entities: list[datastore.Entity]) -> None:
        for entity in entities:
            entity_key = entity.key
            assert entity_key is not None
            self._rows[entity_key] = _clone_row(entity)

    def delete(self, key: datastore.Key) -> None:
        self._rows.pop(key, None)

    def delete_multi(self, keys: list[datastore.Key]) -> None:
        for key in keys:
            self._rows.pop(key, None)

    def batch(self) -> _InMemoryWriter:
        return _InMemoryWriter(self)

    def transaction(self) -> _InMemoryWriter:
        return _InMemoryWriter(self)

    def query(
        self,
        *,
        kind: str | None = None,
        ancestor: datastore.Key | None = None,
    ) -> _InMemoryQuery:
        return _InMemoryQuery(self, kind=kind, ancestor=ancestor)


class _InMemoryBlob:
    def __init__(self, bucket: _InMemoryBucket, path: str) -> None:
        self._bucket = bucket
        self.name = path
        self.generation = 1
        self.size = 0
        self.content_type = "application/octet-stream"

    def upload_from_file(self, stream, content_type=None, **_kwargs) -> None:
        data = stream.read()
        self._bucket._blobs[self.name] = data
        self.size = len(data)
        self.content_type = content_type or "application/octet-stream"

    def upload_from_string(self, data, content_type=None, **_kwargs) -> None:
        raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        self._bucket._blobs[self.name] = raw
        self.size = len(raw)
        self.content_type = content_type or "application/octet-stream"

    def exists(self) -> bool:
        return self.name in self._bucket._blobs

    def download_as_bytes(self) -> bytes:
        return self._bucket._blobs[self.name]

    def delete(self) -> None:
        self._bucket._blobs.pop(self.name, None)

    def reload(self) -> None:
        data = self._bucket._blobs.get(self.name, b"")
        self.size = len(data)


class _InMemoryBucket:
    def __init__(self) -> None:
        self._blobs: dict[str, bytes] = {}

    def blob(self, path: str) -> _InMemoryBlob:
        return _InMemoryBlob(self, path)


@pytest.fixture
def offline_env(monkeypatch: pytest.MonkeyPatch):
    """Wire real Entities and Flask routes onto an in-memory Datastore and Storage."""
    monkeypatch.setattr(CONFIG, "GOOGLE_CLOUD_PROJECT", _PROJECT)
    ds = _InMemoryDatastore()
    private_bucket = _InMemoryBucket()
    public_bucket = _InMemoryBucket()
    history_bucket = _InMemoryBucket()

    monkeypatch.setattr(database_core.DATA, "_datastore_client", ds)
    monkeypatch.setattr(database_core.DATA, "_private_bucket", private_bucket)
    monkeypatch.setattr(database_core.DATA, "_public_bucket", public_bucket)
    monkeypatch.setattr(database_core.DATA, "_history_bucket", history_bucket)

    # Post-commit cache and search projections are not live Redis in offline HTTP tests.
    seen_hashes: set[str] = set()

    def _check_hash(candidate: str) -> bool:
        if candidate in seen_hashes:
            return True
        seen_hashes.add(candidate)
        return False

    monkeypatch.setattr(cache_tools, "check_hash", _check_hash)
    monkeypatch.setattr("lagniappe.core.tools.cache.utility.check_hash", _check_hash)
    monkeypatch.setattr(cache_details, "_load_cached_details", lambda _hashes: {})
    monkeypatch.setattr(cache_tools, "update", lambda *_a, **_kw: None)
    monkeypatch.setattr(cache_tools, "delete", lambda *_a, **_kw: None)
    monkeypatch.setattr(cache_tools, "invalidate_revisions", lambda *_a, **_kw: None)
    monkeypatch.setattr(cache_tools, "update_owner_projection", lambda *_a, **_kw: None)
    monkeypatch.setattr(cache_tools, "get_owner_projection", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        "lagniappe.core.tools.cache.owner.get_owner_projection",
        lambda *_a, **_kw: None,
    )
    monkeypatch.setattr(cache_tools, "clear_document", lambda *_a, **_kw: None)
    monkeypatch.setattr(cache_tools, "delete_entity_from_search", lambda *_a, **_kw: None)
    monkeypatch.setattr(cache_tools, "invalidate_public_discovery", lambda *_a, **_kw: None)
    monkeypatch.setattr(cache_tools, "update_operation_projection", lambda *_a, **_kw: None)
    monkeypatch.setattr(cache_tools, "delete_operation_projection", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        "lagniappe.core.tools.cache.restrictions.prepare_changes",
        lambda *_a, **_kw: [],
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.cache.restrictions.dispatch_changes",
        lambda *_a, **_kw: None,
    )
    monkeypatch.setattr(
        mutation_executor.database_utility,
        "delete_blobs",
        lambda private_paths, public_paths: [],
    )
    monkeypatch.setattr(
        database_assets,
        "cleanup_rejected_attempt",
        lambda *_a, **_kw: None,
    )
    monkeypatch.setattr(
        database_get,
        "page_tasks",
        lambda page: [
            _clone_row(row)
            for row in ds._rows.values()
            if row.get("type") == "task"
            and (
                row.get("page") == page.key
                or page.key in (row.get("linked_pages") or [])
            )
        ],
    )
    monkeypatch.setattr(
        database_get,
        "page_notes",
        lambda page: [
            _clone_row(row)
            for row in ds._rows.values()
            if row.get("type") == "note"
            and row.get("scope") == "page"
            and row.key is not None
            and row.key.parent == page.key
        ],
    )
    monkeypatch.setattr(
        database_get,
        "page_files",
        lambda page: [
            _clone_row(row)
            for row in ds._rows.values()
            if row.get("type") == "file" and row.get("page") == page.key
        ],
    )
    monkeypatch.setattr(
        database_get,
        "user",
        lambda email: next(
            (
                _clone_row(row)
                for row in ds._rows.values()
                if row.get("type") == "user" and row.get("email") == email
            ),
            None,
        ),
    )
    monkeypatch.setattr(
        database_get,
        "discoverable_file_rows",
        lambda: [
            _clone_row(row)
            for row in ds._rows.values()
            if row.get("type") == "file" and row.get("public")
        ],
    )
    monkeypatch.setattr(
        DeferredJobs,
        "statuses",
        lambda keys, _actor, jobs_out=None: [],
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.email.notifications.presence.record_site_activity",
        lambda *_a, **_kw: None,
    )

    # Seed the reserved Users model and site revision channels + quiet scheduler control.
    users_model = Entities.USERS.create({"name": "Users"})
    users_model.save()
    users_model_key = users_model.key
    assert users_model_key is not None
    monkeypatch.setattr(
        database_get,
        "reserved",
        lambda kind=None: (
            _clone_row(ds._rows[users_model_key])
            if kind == "users"
            else {"users": _clone_row(ds._rows[users_model_key])}
        ),
    )

    now_fp = datetime.now(UTC).isoformat()
    for channel in task_lists.CONTENT_CHANNELS:
        channel_row = datastore.Entity(ds.key("site", channel))
        channel_row["fingerprint"] = f"fp-{channel}-{now_fp}"
        ds.put(channel_row)

    control_row = datastore.Entity(
        ds.key(task_lists.KINDS.site.value, "deferred-jobs-control")
    )
    control_row.update(
        schema_version=2,
        tracked_jobs=[],
        active_jobs=0,
        desired_state="paused",
        generation=40,
    )
    ds.put(control_row)

    users_by_email: dict[str, Any] = {}

    def _create_group(name: str, permissions: dict[str, str]):
        group = Entities.USER_GROUP.create(name)
        group.properties.permissions.value = dict(permissions)
        group.db["views"] = get_view_hashes(permissions)
        group.save()
        loaded = Entities.fetch_one(group.key, request=Fetch.direct())
        assert loaded is not None
        return loaded

    def _create_user(
        *,
        name: str,
        email: str,
        owner: bool = False,
        admin: bool = False,
        groups: list | None = None,
        permissions: dict | None = None,
    ):
        user_page = Entities.PAGE.create(
            {"name": name, "model": users_model, "categories": []}
        )
        user_page.save()
        user = Entities.USER.create(
            {
                "name": name,
                "email": email,
                "page": user_page,
                "admin": admin,
                "groups": groups or [],
            }
        )
        if owner:
            user.db["owner"] = True
        if groups:
            user.properties.permissions.create()
        if permissions:
            user.db["permissions"] = json.dumps(permissions)
        user.save()
        user_page.db["user"] = user.key
        user_page.save()
        loaded = Entities.fetch_one(user.key, request=Fetch.direct())
        assert loaded is not None
        users_by_email[email] = loaded
        return loaded

    def _load_user(email: str):
        cached = users_by_email.get(email)
        if cached is None:
            return None
        return Entities.fetch_one(cached.key, request=Fetch.direct())

    # Flask-Login attaches login_manager dynamically onto the Flask app instance.
    monkeypatch.setattr(
        cast(Any, flask_app).login_manager, "_user_callback", _load_user
    )

    def _client_for(user, *, seed_session: bool = True):
        client = flask_app.test_client()
        with client.session_transaction() as sess:
            sess["_user_id"] = user.get_id()
            sess["_fresh"] = True
            if seed_session:
                sess[LOGIN_USER_KEY] = user.urlsafe_key
                sess[LOGIN_USER_PAGE_KEY] = user.page.urlsafe_key
        return client

    def _csrf_headers(client) -> dict[str, str]:
        with client.session_transaction() as sess, flask_app.test_request_context("/"):
            token = generate_csrf()
            sess["csrf_token"] = flask_session["csrf_token"]
        return {
            "X-CSRFToken": token,
            "X-Lagniappe-Request": "true",
        }

    return SimpleNamespace(
        ds=ds,
        control_key=control_row.key,
        create_group=_create_group,
        create_user=_create_user,
        client_for=_client_for,
        csrf_headers=_csrf_headers,
    )


# --- Chunk 5 (005_pages) HTTP downshifts ---


@pytest.mark.parametrize("entity_kind", ["PAGE", "TASK"])
def test_invalid_typed_submission_returns_error_without_saving(
    offline_env, entity_kind: str
):
    """Server rejects invalid typed form inputs with 422 text/plain and leaves DB unchanged."""
    owner = offline_env.create_user(
        name="Owner", email="typed-owner@example.test", owner=True, admin=True
    )
    category = Entities.CATEGORY.create({"name": f"Typed validation {entity_kind}"})
    category.save()
    form = Entities.FORM.create(
        {
            "name": f"Typed validation {entity_kind}",
            "form-type": entity_kind.lower(),
            "schema": [
                {"id": "note", "type": "input", "input": "text", "title": "Note"},
                *[
                    {"id": kind, "type": "input", "input": kind, "title": kind.title()}
                    for kind in ("email", "time", "date", "number")
                ],
            ],
        }
    )
    form.save()
    page = Entities.PAGE.create(
        {
            "name": f"Typed validation page {entity_kind}",
            "model": category,
            "categories": [],
            **({"form": form} if entity_kind == "PAGE" else {}),
        }
    )
    page.save()
    entity = (
        page
        if entity_kind == "PAGE"
        else Entities.TASK.create(
            {"name": "Typed validation task", "page": page, "form": form}
        )
    )
    answers = {
        "note": "Keep this",
        "email": "ada@example.com",
        "time": "09:30",
        "date": "2026-09-19",
        "number": "0",
    }
    entity.form_submission(cast(Any, answers))
    entity.save()
    page.remember_empty_notes()

    before = Entities.fetch_one(entity.key, request=Fetch.direct())
    assert before is not None
    saved = dict(before.db)
    assert saved["submission"]

    client = offline_env.client_for(owner)
    headers = offline_env.csrf_headers(client)
    payload = {
        **answers,
        "note": "Do not save",
        "name": entity.name,
        "category": category.urlsafe_key,
        "form": form.urlsafe_key,
        "form-generation": str(form.generation),
        "active": "TaskForm",
        "form-revision": before.autofill_revision,
    }
    route = "pages" if entity_kind == "PAGE" else "tasks"

    for field, invalid in (
        ("email", "not-an-email"),
        ("time", "25:99"),
        ("date", "2026-02-30"),
        ("number", "NaN"),
    ):
        response = client.put(
            f"/{route}/{entity.urlsafe_key}/update",
            data={**payload, field: invalid},
            headers=headers,
        )
        body = response.get_data(as_text=True)
        assert response.status_code == 422, (field, body)
        assert response.headers["Content-Type"].startswith("text/plain")
        assert field.title() in body
        after = Entities.fetch_one(entity.key, request=Fetch.root())
        assert after is not None
        assert dict(after.db) == saved


@pytest.mark.parametrize("race", [False, True], ids=["lost-response", "concurrent-retry"])
def test_home_completion_retry_preserves_the_next_occurrence(offline_env, monkeypatch, race):
    """Losing a successful PUT response must not complete the next daily task."""
    from lagniappe.web.routes.tasks import main as task_routes

    monkeypatch.setattr(database_get, "user_task_count", lambda page: 1)
    owner, _, task, _ = _task_list_fixture(offline_env, email="daily-retry@example.test")
    task.due_date = datetime.now(UTC)
    task.properties.scheduled.section.update({"mode": "daily"})
    task.save()
    # Match the completion route's load depth before simulating a stale read.
    original = Entities.fetch_one(
        task.key, request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS)
    )
    client = offline_env.client_for(owner)
    headers = offline_env.csrf_headers(client)
    path = f"/tasks/{task.urlsafe_key}/complete"
    data = {
        "completed": "true",
        "operation_id": "a" * 32,
        "expected_occurrence": task.fingerprint,
    }

    first = client.put(path, data=data, headers=headers)
    assert first.status_code == 200, first.get_data(as_text=True)
    reopened = Entities.fetch_one(task.key, request=Fetch.direct())
    assert isinstance(reopened, Entities.TASK)
    assert not reopened.completed
    assert reopened.due_date > task.due_date
    assert len(database_get.task_history(task)) == 1

    with monkeypatch.context() as patch:
        if race:
            # A second request read the original row just before the first commit.
            patch.setattr(task_routes, "load_route_entity", lambda *a, **kw: original)
        retry = client.put(path, data=data, headers=headers)
    assert retry.status_code == 200, retry.get_data(as_text=True)
    assert len(database_get.task_history(task)) == 1
    assert retry.get_json() == first.get_json()
    after = Entities.fetch_one(task.key, request=Fetch.root())
    assert after is not None and after.db == reopened.db

    # A new click on a stale tab, a reused ID, and an old unguarded offline
    # command must never complete the current occurrence.
    for stale in (
        {**data, "operation_id": "b" * 32},
        {**data, "expected_occurrence": reopened.fingerprint},
        {"completed": "true", "offline": "True"},
    ):
        rejected = client.put(path, data=stale, headers=headers)
        assert rejected.status_code == 409
        assert rejected.get_json()["code"] == "stale_occurrence"
    assert len(database_get.task_history(task)) == 1

    next_click = {**data, "expected_occurrence": reopened.fingerprint, "operation_id": "b" * 32}
    assert client.put(path, data=next_click, headers=headers).status_code == 200
    assert len(database_get.task_history(task)) == 2
    # Even after the receipt is replaced, the old fingerprint fences a late retry.
    assert client.put(path, data=data, headers=headers).status_code == 409
    assert len(database_get.task_history(task)) == 2


def test_personal_home_task_creation_persists_recurring_schedule(offline_env, monkeypatch):
    """POST /tasks/<page>/personal persists recurring schedule both online and via offline replay."""
    monkeypatch.setattr(database_get, "user_task_count", lambda page: 1)
    owner, _, _, _ = _task_list_fixture(offline_env, email="home-recurring@example.test")
    client = offline_env.client_for(owner)
    headers = offline_env.csrf_headers(client)
    today_iso = datetime.now(UTC).strftime("%Y-%m-%d")

    # 1. Online personal task creation applies recurring schedule.
    online_resp = client.post(
        f"/tasks/{owner.page.urlsafe_key}/personal",
        data={
            "name": "Home daily check",
            "due-date": today_iso,
            "recurring": "true",
            "interval": "1",
            "unit": "day",
            "scope": "due",
        },
        headers=headers,
    )
    assert online_resp.status_code == 200, online_resp.get_data(as_text=True)
    online_payload = online_resp.get_json()
    soup = BeautifulSoup(online_payload["html"], "html.parser")
    created_key = soup.select_one("[lp-entity]")["data-key"]
    created = Entities.fetch_one(created_key, request=Fetch.direct())
    assert isinstance(created, Entities.TASK)
    assert created.properties.schedule.active is not None
    assert created.properties.schedule.active.section_id == "recurring"
    assert created.schedule["recurring"]["interval"] == 1
    assert created.schedule["recurring"]["unit"] == "day"

    # 2. Offline-id idempotent personal task creation also applies recurring schedule once.
    offline_data = {
        "name": "Offline daily check",
        "due-date": today_iso,
        "recurring": "true",
        "interval": "2",
        "unit": "day",
        "offline-id": "offline-rec-task-1",
        "scope": "due",
    }
    first = client.post(
        f"/tasks/{owner.page.urlsafe_key}/personal",
        data=offline_data,
        headers=headers,
    )
    assert first.status_code == 200, first.get_data(as_text=True)
    second = client.post(
        f"/tasks/{owner.page.urlsafe_key}/personal",
        data=offline_data,
        headers=headers,
    )
    assert second.status_code == 200
    soup2 = BeautifulSoup(first.get_json()["html"], "html.parser")
    soup3 = BeautifulSoup(second.get_json()["html"], "html.parser")
    assert soup2.select_one("[lp-entity]")["data-key"] == soup3.select_one("[lp-entity]")["data-key"]
    offline_task = Entities.fetch_one(
        soup2.select_one("[lp-entity]")["data-key"], request=Fetch.direct()
    )
    assert isinstance(offline_task, Entities.TASK)
    assert offline_task.properties.schedule.active is not None
    assert offline_task.schedule["recurring"]["interval"] == 2
    assert offline_task.schedule["recurring"]["unit"] == "day"


@pytest.mark.parametrize("delete_target", ["destination", "task"])
def test_moved_task_history_follows_task_through_page_deletion(offline_env, delete_target):
    """The original page on a snapshot is historical, even after that page is deleted."""
    owner, source, task, _ = _task_list_fixture(offline_env, email="moved-history@example.test")
    destination = Entities.PAGE.create(
        {"name": "Destination", "model": source.model, "categories": []}
    )
    destination.save()
    before_move = task.create_history_entry(completed_on=datetime.now(UTC))
    task.save()
    snapshot = offline_env.ds.get(before_move.key)
    assert snapshot is not None and snapshot["page"] == source.key

    stayed = Entities.TASK.create({"page": source, "name": "Stays on source"})
    stayed_history = stayed.create_history_entry(completed_on=datetime.now(UTC))
    stayed.save()
    assert offline_env.ds.get(stayed_history.key) is not None

    client = offline_env.client_for(owner)
    headers = offline_env.csrf_headers(client)
    move = client.put(
        f"/tasks/{task.urlsafe_key}/move", data={"page": destination.urlsafe_key}, headers=headers
    )
    assert move.status_code == 200, move.get_data(as_text=True)
    moved = Entities.fetch_one(
        task.key, request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS)
    )
    assert isinstance(moved, Entities.TASK) and moved.db["page"] == destination.key
    after_move = moved.create_history_entry(completed_on=datetime.now(UTC))
    moved.save()

    deleted = client.delete(f"/pages/{source.urlsafe_key}/delete", headers=headers)
    assert deleted.status_code == 200, deleted.get_data(as_text=True)
    for key in (source.key, stayed.key, stayed_history.key):
        assert offline_env.ds.get(key) is None
    assert offline_env.ds.get(before_move.key) == snapshot
    assert {row.key for row in database_get.task_history(moved)} == {before_move.key, after_move.key}
    history = client.get(f"/tasks/{task.urlsafe_key}/history")
    assert history.status_code == 200, history.get_data(as_text=True)
    assert "2 completions" in history.get_data(as_text=True)

    path = (
        f"/pages/{destination.urlsafe_key}/delete"
        if delete_target == "destination"
        else f"/tasks/{task.urlsafe_key}/delete"
    )
    deleted = client.delete(path, headers=headers)
    assert deleted.status_code == 200, deleted.get_data(as_text=True)
    assert (offline_env.ds.get(destination.key) is None) == (delete_target == "destination")
    for key in (task.key, before_move.key, after_move.key):
        assert offline_env.ds.get(key) is None


def test_history_links_bind_the_original_snapshot_to_the_destination():
    links = HistoryLinks("viewer", "task", 10)
    now = datetime.now(UTC)
    cursor = task_history.HistoryCursor(now, 101, False, b"boundary")
    token = links.encode(2, cursor)
    assert token and links.decode(2, token) == cursor
    assert links.decode(1, token) is None
    assert links.decode(2, "x" + token) is None
    assert HistoryLinks("other", "task", 10).decode(2, token) is None
    assert HistoryLinks("viewer", "other", 10).decode(2, token) is None
    assert HistoryLinks("viewer", "task", 20).decode(2, token) is None
    expired = task_history.HistoryCursor(now - timedelta(minutes=16), 101, True, b"old")
    assert links.decode(2, links.encode(2, expired)) is None


def test_task_history_navigation_round_trips_signed_cursors(offline_env, monkeypatch):
    owner, _, task, _ = _task_list_fixture(offline_env, email="pages-history@example.test")
    now = datetime.now(UTC)
    entry = task.create_history_entry(completed_on=now)
    task.save()
    row = offline_env.ds.get(entry.key)
    forward = task_history.HistoryCursor(now, 101, False, b"next")
    back = task_history.HistoryCursor(now, 101, True, b"next")
    calls = []

    def fetch_page(key, *, page, page_size, cursor):
        assert key == task.key and page_size == 10
        calls.append((page, cursor))
        return [row], task_history.HistoryPagination(
            101, page, 11, previous=back if page > 1 else None, following=forward,
        )

    monkeypatch.setattr(task_history, "fetch_page", fetch_page)
    client = offline_env.client_for(owner)
    path = f"/tasks/{task.urlsafe_key}/history"

    def navigate(url, direction):
        response = client.get(url)
        assert response.status_code == 200
        button = BeautifulSoup(response.data, "html.parser").select_one(
            f'[aria-label="{direction} history page"]'
        )
        assert button and "cursor=" in button["data-route"]
        return button["data-route"]

    second = navigate(path, "Next")
    first = navigate(second, "Previous")
    navigate(first, "Next")
    navigate(f"{path}?page=2&cursor=invalid", "Previous")
    assert calls == [(1, None), (2, forward), (1, back), (2, None)]


def test_task_update_rejects_get_requests(offline_env):
    """/tasks/<key>/update only accepts PUT so CSRF-exempt GET requests never mutate tasks."""
    owner, _page, task, _form = _task_list_fixture(
        offline_env, email="task-update-get@example.test"
    )
    rules = list(flask_app.url_map.iter_rules("tasks.update"))
    assert rules
    for rule in rules:
        methods = rule.methods or set()
        assert "PUT" in methods
        assert "GET" not in methods
        assert "HEAD" not in methods

    before = Entities.fetch_one(task.key, request=Fetch.direct())
    assert before is not None
    saved = dict(before.db)

    client = offline_env.client_for(owner)
    # Flask's static_url_path="" catches unmatched GET paths with 404 instead of
    # dispatching tasks.update; non-GET methods (e.g. POST) receive 405 directly.
    matched_endpoint, _matched_values = flask_app.url_map.bind("localhost").match(
        f"/tasks/{task.urlsafe_key}/update", method="GET"
    )
    assert matched_endpoint != "tasks.update"

    get_response = client.get(f"/tasks/{task.urlsafe_key}/update?role=complete-toggle")
    assert get_response.status_code in {404, 405}

    post_response = client.post(
        f"/tasks/{task.urlsafe_key}/update",
        headers=offline_env.csrf_headers(client),
    )
    assert post_response.status_code == 405

    after = Entities.fetch_one(task.key, request=Fetch.direct())
    assert after is not None
    assert dict(after.db) == saved


def test_page_submission_rejects_hidden_internal_link_target(offline_env):
    """A forged internal-link ID must not bypass the picker's visibility filter."""
    category = Entities.CATEGORY.create({"name": "ACL Editable Category"})
    category.save()
    hidden_category = Entities.CATEGORY.create({"name": "Hidden File Category"})
    hidden_category.save()
    hidden_page = Entities.PAGE.create(
        {"name": "Hidden Owner Page", "model": hidden_category, "categories": []}
    )
    hidden_page.save()
    hidden_file = Entities.FILE.create(
        page=hidden_page,
        data={"name": "Hidden File", "filename": "secret.txt", "mimetype": "text/plain"},
    )
    hidden_file.save()

    form = Entities.FORM.create(
        {
            "name": "Submitted reference internal links",
            "form-type": "page",
            "schema": INTERNAL_LINKS_SCHEMA,
        }
    )
    form.save()
    page = Entities.PAGE.create(
        {
            "name": "Submitted reference internal-link page",
            "description": "Reject hidden link targets.",
            "categories": [],
            "model": category,
            "form": form,
        }
    )
    page.save()

    group = offline_env.create_group(
        "Single Category Editor Group",
        {
            category.hash: "EDIT",
            "forms": "VIEW",
        },
    )
    actor = offline_env.create_user(
        name="Single Category Editor",
        email="single-cat@example.test",
        groups=[group],
    )

    loaded_page = Entities.fetch_one(page.key, request=Fetch.direct())
    loaded_form = Entities.fetch_one(form.key, request=Fetch.direct())
    loaded_hidden = Entities.fetch_one(hidden_file.key, request=Fetch.direct())
    assert loaded_page is not None and loaded_form is not None and loaded_hidden is not None
    assert loaded_page.allowed(Action.EDIT, user=actor)
    assert loaded_form.allowed(Action.VIEW, user=actor)
    assert not loaded_hidden.allowed(Action.VIEW, user=actor)

    before_state = (
        loaded_page.db.get("submission"),
        loaded_page.modified,
        loaded_page.fingerprint,
    )
    client = offline_env.client_for(actor)
    headers = offline_env.csrf_headers(client)

    response = client.put(
        f"/pages/{page.urlsafe_key}/update",
        data={
            "name": page.name,
            "description": page.description,
            "category": category.urlsafe_key,
            "form": form.urlsafe_key,
            "top_link": hidden_file.urlsafe_key,
            "form-generation": str(form.generation),
            "form-revision": loaded_page.autofill_revision,
        },
        headers=headers,
    )
    assert response.status_code == 422
    assert response.get_data(as_text=True) == "One or more selected items are unavailable."

    after = Entities.fetch_one(page.key, request=Fetch.direct())
    assert after is not None
    assert (after.db.get("submission"), after.modified, after.fingerprint) == before_state


def test_page_restrictions_reject_non_group_references(offline_env):
    """PUT /pages/<key>/view-access rejects non-UserGroup keys without mutating saved restrictions."""
    owner = offline_env.create_user(
        name="Owner", email="restrictions-owner@example.test", owner=True, admin=True
    )
    group = offline_env.create_group(
        "Models View Only Group", {"models": "VIEW"}
    )
    category = Entities.CATEGORY.create({"name": "Restriction validation"})
    category.save()
    page = Entities.PAGE.create(
        {"name": "Validate restrictions", "model": category, "categories": []}
    )
    page.groups = [group]
    page.save()

    before = Entities.fetch_one(page.key, request=Fetch.root())
    assert before is not None
    modified = before.modified

    client = offline_env.client_for(owner)
    headers = offline_env.csrf_headers(client)
    response = client.put(
        f"/pages/{page.urlsafe_key}/view-access",
        data={"group-key": page.urlsafe_key},
        headers=headers,
    )
    assert response.status_code == 422
    assert response.get_data(as_text=True) == "One or more selected items are unavailable."

    saved = Entities.fetch_one(page.key, request=Fetch.root())
    assert saved is not None
    assert saved.modified == modified
    assert saved.db["restricted_to"] == [group.hash]

    view_response = client.get(f"/pages/{page.urlsafe_key}/view-access")
    assert view_response.status_code == 200
    assert group.name in view_response.get_data(as_text=True)


# @template pages/info.html::info_form
@pytest.mark.parametrize("task_state", ["none", "active", "completed"])
def test_page_form_state_does_not_load_task_collection(
    offline_env, monkeypatch: pytest.MonkeyPatch, task_state: str
):
    """Page form state survives active/completed Tasks without querying page_tasks."""
    owner = offline_env.create_user(
        name="Owner", email=f"autofill-{task_state}@example.test", owner=True, admin=True
    )
    category = Entities.CATEGORY.create({"name": f"Page form state {task_state}"})
    category.save()
    form = Entities.FORM.create(
        {
            "name": f"Page form state schema {task_state}",
            "form-type": "page",
            "schema": [
                {"id": "input-textab12", "type": "input", "input": "text", "title": "Text Field"}
            ],
        }
    )
    form.save()
    page = Entities.PAGE.create(
        {
            "name": f"Page form state {task_state}",
            "model": category,
            "categories": [],
            "form": form,
        }
    )
    page.save()
    if task_state != "none":
        task = Entities.TASK.create({"name": "Unrelated Task", "page": page})
        if task_state == "completed":
            task.complete(user=owner)
        task.save()

    task_queries: list[datastore.Key] = []
    original = database_get.page_tasks

    def record_page_tasks(target):
        if target.key == page.key:
            task_queries.append(target.key)
        return original(target)

    monkeypatch.setattr(database_get, "page_tasks", record_page_tasks)
    client = offline_env.client_for(owner)
    response = client.get(f"/pages/{page.urlsafe_key}")
    assert response.status_code == 200

    widget = BeautifulSoup(response.get_data(as_text=True), "html.parser").select_one(
        "[data-widget='PageInfo']"
    )
    assert widget is not None
    state = json.loads(str(widget["data-form-state"]))
    assert state["revision"]
    assert state["operation"] is None
    assert state["reviews"] == []
    assert task_queries == [], "Page form validation must not query its Tasks"


def test_empty_notes_discovery_changes_page_etag_without_touching_modified(offline_env):
    """Discovering empty notes updates Page ETag while preserving modified, then serves 304."""
    owner = offline_env.create_user(
        name="Owner", email="notes-etag@example.test", owner=True, admin=True
    )
    category = Entities.CATEGORY.create({"name": "Notes ETag Category"})
    category.save()
    page = Entities.PAGE.create(
        {"name": "Notes presence", "model": category, "categories": []}
    )
    Entities.save(page)
    stale = Entities.fetch_one(page.key, request=Fetch.root())
    assert stale is not None
    original_revision = stale.modified

    client = offline_env.client_for(owner)
    path = f"/pages/{page.urlsafe_key}"
    notes_path = f"/pages/{page.urlsafe_key}/notes"

    before = client.get(path)
    assert before.status_code == 200, before.get_data(as_text=True)
    before_etag = before.headers["ETag"]

    empty = client.get(notes_path)
    assert empty.status_code == 200
    current = Entities.fetch_one(page.key, request=Fetch.root())
    assert current is not None
    assert current.has_notes is False
    assert current.modified == original_revision

    after = client.get(path, headers={"If-None-Match": before_etag})
    assert after.status_code == 200
    assert after.headers["ETag"] != before_etag

    unchanged = client.get(path, headers={"If-None-Match": after.headers["ETag"]})
    assert unchanged.status_code == 304


# --- Chunk 6 (006_tasks) HTTP downshifts ---


def test_task_route_403_preserves_etag_and_rejects_if_none_match(offline_env):
    """GET /tasks/<key> without access returns 403 even with matching If-None-Match ETag."""
    category = Entities.CATEGORY.create({"name": "Restricted Task Category"})
    category.save()
    page = Entities.PAGE.create(
        {"name": "Restricted Task Page", "model": category, "categories": []}
    )
    page.save()
    task = Entities.TASK.create({"name": "Secret Task Name", "page": page})
    task.save()
    blocked_user = offline_env.create_user(
        name="No Access", email="blocked-task@example.test"
    )

    client = offline_env.client_for(blocked_user)
    first = client.get(f"/tasks/{task.urlsafe_key}")
    assert first.status_code == 403
    assert task.name not in first.get_data(as_text=True)
    blocked_etag = first.headers.get("ETag")
    assert isinstance(blocked_etag, str) and blocked_etag

    revalidated = client.get(
        f"/tasks/{task.urlsafe_key}",
        headers={"If-None-Match": blocked_etag},
    )
    assert revalidated.status_code == 403
    assert revalidated.headers.get("ETag") == blocked_etag
    assert task.name not in revalidated.get_data(as_text=True)


@pytest.mark.parametrize(
    "suffix", ["history", "history/latest-submission", "combine"]
)
def test_task_history_routes_are_forbidden_without_permission(
    offline_env, suffix: str
):
    """Task history and combine routes return 403 without permission and leak no task title."""
    category = Entities.CATEGORY.create({"name": "History Perm Category"})
    category.save()
    page = Entities.PAGE.create(
        {"name": "History Perm Page", "model": category, "categories": []}
    )
    page.save()
    task = Entities.TASK.create({"name": "Private History Task", "page": page})
    task.save()
    blocked_user = offline_env.create_user(
        name="Blocked", email=f"blocked-{suffix.replace('/', '-')}@example.test"
    )

    client = offline_env.client_for(blocked_user)
    response = client.get(f"/tasks/{task.urlsafe_key}/{suffix}")
    assert response.status_code == 403
    assert task.name not in response.get_data(as_text=True)


def test_combine_tasks_route_returns_409_on_mutation_conflict(offline_env, monkeypatch):
    """PUT /tasks/<key>/combine surfaces retryable MutationConflict as HTTP 409."""
    from lagniappe.core import exceptions
    from lagniappe.core.tools.tasks import combine as task_combine

    category = Entities.CATEGORY.create({"name": "Combine Conflict Category"})
    category.save()
    page = Entities.PAGE.create(
        {"name": "Combine Conflict Page", "model": category, "categories": []}
    )
    page.save()
    primary = Entities.TASK.create({"name": "Primary Task", "page": page})
    primary.save()
    secondary = Entities.TASK.create({"name": "Secondary Task", "page": page})
    secondary.save()

    def _conflict(*_args, **_kwargs):
        raise exceptions.MutationConflict(
            "Saved state changed while saving; reload and retry."
        )

    owner = offline_env.create_user(
        name="Owner", email="combine-owner@example.test", owner=True, admin=True
    )
    monkeypatch.setattr(task_combine, "combine_tasks", _conflict)
    client = offline_env.client_for(owner)
    headers = offline_env.csrf_headers(client)
    response = client.put(
        f"/tasks/{primary.urlsafe_key}/combine?page={page.urlsafe_key}",
        data={"task": secondary.urlsafe_key},
        headers=headers,
    )
    assert response.status_code == 409
    assert "reload and retry" in response.get_data(as_text=True)


def test_forged_hidden_file_key_cannot_be_linked_to_editable_task_or_page(offline_env):
    """Forged hidden File keys are rejected on both task update and page upload without mutation."""
    editable_category = Entities.CATEGORY.create({"name": "Editable Category"})
    editable_category.save()
    hidden_category = Entities.CATEGORY.create({"name": "Hidden Category"})
    hidden_category.save()
    hidden_page = Entities.PAGE.create(
        {"name": "Hidden Page", "model": hidden_category, "categories": []}
    )
    hidden_page.save()
    hidden_file = Entities.FILE.create(
        page=hidden_page,
        data={"name": "Hidden Attachment", "filename": "secret.txt", "mimetype": "text/plain"},
    )
    hidden_file.save()

    page = Entities.PAGE.create(
        {
            "name": "Submitted reference forgery page",
            "description": "Submitted reference authorization coverage.",
            "categories": [],
            "model": editable_category,
            "form": None,
        }
    )
    page.save()
    task = Entities.TASK.create(
        {
            "name": "Submitted reference forgery task",
            "description": "Must reject hidden File keys.",
            "page": page,
            "form": None,
            "model": None,
            "project": None,
            "assigned_to": None,
            "due_date": None,
        }
    )
    task.save()

    group = offline_env.create_group(
        "One Category Group", {editable_category.hash: "EDIT"}
    )
    actor = offline_env.create_user(
        name="One Category Actor", email="one-cat@example.test", groups=[group]
    )

    loaded_page = Entities.fetch_one(page.key, request=Fetch.direct())
    loaded_task = Entities.fetch_one(task.key, request=Fetch.direct())
    loaded_file = Entities.fetch_one(hidden_file.key, request=Fetch.direct())
    assert loaded_page is not None and loaded_task is not None and loaded_file is not None
    assert loaded_page.allowed(Action.EDIT, user=actor)
    assert loaded_task.allowed(Action.EDIT, user=actor)
    assert not loaded_file.allowed(Action.VIEW, user=actor)

    before = {
        "file_task": loaded_file.db.get("task"),
        "file_page": loaded_file.db.get("page"),
        "file_task_page": loaded_file.db.get("task_page"),
        "file_requires": tuple(cast(list[object], loaded_file.db.get("requires") or [])),
        "file_modified": loaded_file.modified,
        "task_files": tuple(cast(list[object], loaded_task.db.get("files") or [])),
        "task_modified": loaded_task.modified,
    }
    forged_assets = json.dumps({"forged": loaded_file.details})

    client = offline_env.client_for(actor)
    headers = offline_env.csrf_headers(client)

    task_response = client.put(
        f"/tasks/{task.urlsafe_key}/update",
        data={
            "active": "TaskSettings",
            "name": task.name,
            "description": task.description,
            "assets": forged_assets,
        },
        headers=headers,
    )
    assert task_response.status_code == 422
    assert (
        task_response.get_data(as_text=True)
        == "One or more selected items are unavailable."
    )

    page_response = client.post(
        f"/files/{page.urlsafe_key}/upload",
        data={"existing-file": hidden_file.urlsafe_key},
        headers=headers,
    )
    assert page_response.status_code == 422
    assert (
        page_response.get_data(as_text=True)
        == "Upload a new File or move it from File Info."
    )

    after_file = Entities.fetch_one(hidden_file.key, request=Fetch.direct())
    after_task = Entities.fetch_one(task.key, request=Fetch.direct())
    assert after_file is not None and after_task is not None
    assert {
        "file_task": after_file.db.get("task"),
        "file_page": after_file.db.get("page"),
        "file_task_page": after_file.db.get("task_page"),
        "file_requires": tuple(cast(list[object], after_file.db.get("requires") or [])),
        "file_modified": after_file.modified,
        "task_files": tuple(cast(list[object], after_task.db.get("files") or [])),
        "task_modified": after_task.modified,
    } == before
    assert not after_file.allowed(Action.VIEW, user=actor)


def test_new_task_attachment_claim_is_required_and_scope_bound(offline_env):
    """Task attachment upload mints a scope-bound claim required to attach on task create."""
    category = Entities.CATEGORY.create({"name": "Attachment Claim Category"})
    category.save()
    upload_page = Entities.PAGE.create(
        {"name": "Upload Scope Page", "model": category, "categories": []}
    )
    other_page = Entities.PAGE.create(
        {"name": "Other Scope Page", "model": category, "categories": []}
    )
    upload_page.save()
    other_page.save()

    group = offline_env.create_group(
        "Claim Category Group", {category.hash: "EDIT"}
    )
    actor = offline_env.create_user(
        name="Claim Actor", email="claim-actor@example.test", groups=[group]
    )
    outsider = offline_env.create_user(
        name="Claim Outsider", email="claim-outsider@example.test"
    )

    client = offline_env.client_for(actor)
    headers = offline_env.csrf_headers(client)

    upload_response = client.post(
        f"/tasks/{upload_page.urlsafe_key}/upload-file",
        data={
            "assets": "{}",
            "mimetype": "text/plain",
            "task-file": (io.BytesIO(b"claim-bound attachment"), "claim.txt"),
        },
        headers=headers,
        content_type="multipart/form-data",
    )
    assert upload_response.status_code == 200
    uploaded = upload_response.get_json()
    assert uploaded is not None
    asset = next(iter(uploaded["assets"].values()))
    assert asset["attachment_claim"]

    uploaded_file = Entities.fetch_one(asset["id"], request=Fetch.direct())
    assert uploaded_file is not None
    assert uploaded_file.allowed(Action.VIEW, user=actor)
    assert not uploaded_file.allowed(Action.VIEW, user=outsider)

    unclaimed_assets = {
        key: {k: v for k, v in item.items() if k != "attachment_claim"}
        for key, item in uploaded["assets"].items()
    }
    missing_claim = client.post(
        f"/tasks/{upload_page.urlsafe_key}/create",
        data={
            "name": "Unclaimed attachment task",
            "description": "Must not be created.",
            "assets": json.dumps(unclaimed_assets),
        },
        headers=headers,
    )
    assert missing_claim.status_code == 422
    assert (
        missing_claim.get_data(as_text=True)
        == "One or more selected items are unavailable."
    )

    wrong_scope = client.post(
        f"/tasks/{other_page.urlsafe_key}/create",
        data={
            "name": "Wrong-scope attachment task",
            "description": "Must not be created.",
            "assets": json.dumps(uploaded["assets"]),
        },
        headers=headers,
    )
    assert wrong_scope.status_code == 422
    assert (
        wrong_scope.get_data(as_text=True)
        == "One or more selected items are unavailable."
    )

    accepted = client.post(
        f"/tasks/{upload_page.urlsafe_key}/create",
        data={
            "name": "Claim-authorized attachment task",
            "description": "Created with a scope-bound upload claim.",
            "assets": json.dumps(uploaded["assets"]),
        },
        headers=headers,
    )
    assert accepted.status_code == 200

    linked_file = Entities.fetch_one(asset["id"], request=Fetch.direct())
    assert linked_file is not None
    assert linked_file.task is not None
    assert linked_file.task.name == "Claim-authorized attachment task"
    assert linked_file.task.page is not None
    assert linked_file.task.page.key == upload_page.key
    assert linked_file.db.get("page") is None
    assert linked_file.db.get("task_page") == upload_page.key
    assert linked_file.allowed(Action.VIEW, user=actor)


def _task_list_fixture(offline_env, *, email: str):
    owner = offline_env.create_user(
        name="Owner", email=email, owner=True, admin=True
    )
    category = Entities.CATEGORY.create({"name": f"Task list category {email}"})
    category.save()
    page = Entities.PAGE.create(
        {"name": "Conditional Tasks", "model": category, "categories": []}
    )
    Entities.save(page)
    form = Entities.FORM.create({"name": "Task form before", "form-type": "task"})
    Entities.save(form)
    task = Entities.TASK.create({"name": "Task before", "page": page, "form": form})
    Entities.save(task)
    return owner, page, task, form


def test_task_list_stale_session_discards_preload_and_recovers(offline_env):
    """Stale LOGIN_USER_PAGE_KEY discards preloaded validation state, repairs session, and recovers."""
    owner, page, _task, _form = _task_list_fixture(
        offline_env, email="stale-session@example.test"
    )
    client = offline_env.client_for(owner)
    path = f"/pages/{page.urlsafe_key}/tasks"
    etag = client.get(path).headers["ETag"]
    validation_keys = set(task_lists.snapshot_keys())

    # Corrupt the cached session page key so session context preload mismatches.
    with client.session_transaction() as sess:
        sess[LOGIN_USER_PAGE_KEY] = page.urlsafe_key

    offline_env.ds.get_multi_calls.clear()
    fallback = client.get(path, headers={"If-None-Match": etag})
    assert fallback.status_code == 200
    assert b"Task before" in fallback.data
    assert validation_keys in offline_env.ds.get_multi_calls

    with client.session_transaction() as sess:
        assert sess[LOGIN_USER_PAGE_KEY] == owner.page.urlsafe_key

    refreshed_etag = client.get(path).headers["ETag"]
    offline_env.ds.get_multi_calls.clear()
    unchanged = client.get(path, headers={"If-None-Match": refreshed_etag})
    assert unchanged.status_code == 304
    assert len(offline_env.ds.get_multi_calls) == 2


def test_experiments_compare_task_list_paths_without_changing_content_or_access(
    offline_env, monkeypatch: pytest.MonkeyPatch
):
    """Batched and unbatched experiment task-list paths return identical HTML, ETag, and 403."""
    owner, page, _task, _form = _task_list_fixture(
        offline_env, email="exp-owner@example.test"
    )
    blocked_user = offline_env.create_user(
        name="Blocked", email="exp-blocked@example.test"
    )
    client = offline_env.client_for(owner)
    blocked = offline_env.client_for(blocked_user)
    path = f"/pages/{page.urlsafe_key}/tasks"
    header = "X-Lagniappe-Experiments-Task-List"

    monkeypatch.setattr(CONFIG, "EXPERIMENTS_ENABLED", True)
    batched = client.get(path, headers={header: "batched"})
    unbatched = client.get(path, headers={header: "unbatched"})
    assert batched.status_code == unbatched.status_code == 200
    assert b"Task before" in batched.data
    assert batched.data == unbatched.data
    assert batched.headers["ETag"] == unbatched.headers["ETag"]
    etag = batched.headers["ETag"]

    for enabled, variant, expected_calls in (
        (True, "unbatched", 3),
        (True, "batched", 2),
        (True, "unknown", 2),
        (False, "unbatched", 2),
    ):
        monkeypatch.setattr(CONFIG, "EXPERIMENTS_ENABLED", enabled)
        offline_env.ds.get_multi_calls.clear()
        response = client.get(path, headers={header: variant, "If-None-Match": etag})
        assert response.status_code == 304 and response.data == b""
        assert len(offline_env.ds.get_multi_calls) == expected_calls

    monkeypatch.setattr(CONFIG, "EXPERIMENTS_ENABLED", True)
    for variant in ("batched", "unbatched"):
        denied = blocked.get(path, headers={header: variant, "If-None-Match": etag})
        assert denied.status_code == 403 and b"Task before" not in denied.data


def test_task_list_detects_change_after_batched_root_read(offline_env):
    """A mutation right after the batched root lookup disables ETag caching with Cache-Control: no-store."""
    owner, page, _task, form = _task_list_fixture(
        offline_env, email="root-race@example.test"
    )
    client = offline_env.client_for(owner)
    path = f"/pages/{page.urlsafe_key}/tasks"
    raced = False

    def change_after_roots(keys, _found):
        nonlocal raced
        if not raced and page.key in keys and set(task_lists.snapshot_keys()) <= set(keys):
            raced = True
            form.name = "Changed after batched root read"
            Entities.save(form)

    offline_env.ds.on_get_multi = change_after_roots
    try:
        response = client.get(path)
    finally:
        offline_env.ds.on_get_multi = None

    assert raced and response.status_code == 200
    assert b"Changed after batched root read" in response.data
    assert "ETag" not in response.headers
    assert response.headers["Cache-Control"] == "no-store"

    settled = client.get(path)
    assert settled.status_code == 200 and settled.headers.get("ETag")


def test_task_list_job_boundaries_and_render_race(
    offline_env, monkeypatch: pytest.MonkeyPatch
):
    """Scheduler generation bumps, active jobs, and mid-render changes disable unsafe quiet 304 reuse."""
    owner, page, _task, _form = _task_list_fixture(
        offline_env, email="job-race@example.test"
    )
    client = offline_env.client_for(owner)
    path = f"/pages/{page.urlsafe_key}/tasks"
    control_row = offline_env.ds._rows[offline_env.control_key]

    before = client.get(path)
    assert before.status_code == 200, before.get_data(as_text=True)
    etag = before.headers["ETag"]

    control_row["generation"] += 2
    after_job = client.get(path, headers={"If-None-Match": etag})
    assert after_job.status_code == 200 and after_job.headers["ETag"] != etag
    etag = after_job.headers["ETag"]

    control_row.update(
        tracked_jobs=["unrelated-job"], active_jobs=1, desired_state="enabled"
    )
    busy = client.get(path, headers={"If-None-Match": etag})
    assert busy.status_code == 200

    calls: list[bool] = []
    original_query = database_get.page_tasks

    def record_query(*args, **kwargs):
        calls.append(True)
        return original_query(*args, **kwargs)

    with monkeypatch.context() as busy_check:
        busy_check.setattr(database_get, "page_tasks", record_query)
        unchanged = client.get(path, headers={"If-None-Match": busy.headers["ETag"]})
        assert unchanged.status_code == 304 and calls

    control_row.update(
        tracked_jobs=[], active_jobs=0, desired_state="paused", generation=44
    )
    original_render = responses.page_tasks

    def raced_render(target_page):
        response = original_render(target_page)
        control_row["generation"] += 1
        return response

    with monkeypatch.context() as race:
        race.setattr(responses, "page_tasks", raced_render)
        raced = client.get(path)
        assert raced.status_code == 200
        assert "ETag" not in raced.headers
        assert raced.headers["Cache-Control"] == "no-store"

    settled = client.get(path)
    assert settled.status_code == 200 and settled.headers.get("ETag")
    assert (
        client.get(path, headers={"If-None-Match": settled.headers["ETag"]}).status_code
        == 304
    )


@pytest.mark.http
def test_page_files_renders_permission_filtered_from_tasks_section(
    monkeypatch, authenticated_http_client
):
    from datetime import UTC, datetime
    from bs4 import BeautifulSoup
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities.file import File
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.task import Task
    from lagniappe.core.entities.user import User
    from lagniappe.web import app as flask_app
    from lagniappe.web import auth as web_auth

    def _make_key(kind: str, ident: str) -> Key:
        return Key(kind, ident, project="test-page-files-http")

    viewer_page_row = DatastoreEntity(_make_key("instances", "up-50"))
    viewer_page_row.update(
        {"type": "page", "name": "Viewer", "hash": "uphash0050", "active": True}
    )
    viewer_row = DatastoreEntity(_make_key("users", "u-50"))
    viewer_row.update(
        {
            "name": "Viewer",
            "email": "viewer@example.com",
            "hash": "uhash0050",
            "active": True,
            "owner": False,
            "admin": False,
            "public": False,
            "page": viewer_page_row.key,
            "last_login": datetime(2026, 12, 18, 8, 0, tzinfo=UTC),
        }
    )
    viewer = User(viewer_row)
    viewer._testing = True
    viewer.properties.groups._value = []
    viewer.properties.permissions._value = {}
    viewer.properties.page._value = Page(viewer_page_row)

    page_row = DatastoreEntity(_make_key("instances", "pg-50"))
    page_row.update({"type": "page", "name": "Pump House", "hash": "pg50"})
    page = Page(page_row)
    page.properties.files._value = []
    page.properties.form._value = None

    visible_task_row = DatastoreEntity(_make_key("instances", "t-50"))
    visible_task_row.update({"type": "task", "name": "Inspect Valve", "page": page.key})
    visible_task = Task(visible_task_row)
    visible_task.properties.page._value = page
    visible_task.properties.form._value = None
    visible_task.allowed = lambda *_a, **_k: True  # type: ignore[method-assign]

    hidden_task_row = DatastoreEntity(_make_key("instances", "t-51"))
    hidden_task_row.update({"type": "task", "name": "Secret Audit", "page": page.key})
    hidden_task = Task(hidden_task_row)
    hidden_task.allowed = lambda *_a, **_k: False  # type: ignore[method-assign]

    file_row = DatastoreEntity(_make_key("files", "f-50"))
    file_row.update(
        {"type": "file", "name": "valve-photo.pdf", "task": visible_task.key}
    )
    task_file = File(file_row)
    task_file.properties.task._value = visible_task
    task_file.allowed = lambda *_a, **_k: True  # type: ignore[method-assign]

    monkeypatch.setattr(
        database_get, "page_tasks", lambda _p: [visible_task_row, hidden_task_row]
    )
    monkeypatch.setattr(
        database_get,
        "tasks_files",
        lambda keys: [file_row] if visible_task.key in keys else [],
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        staticmethod(
            lambda *items, **_k: [
                visible_task
                if i is visible_task_row
                else hidden_task
                if i is hidden_task_row
                else task_file
                if i is file_row
                else i
                for i in items
            ]
        ),
    )
    monkeypatch.setattr(
        web_auth, "_load_request_context", lambda *_a, **_kw: (viewer, None)
    )
    authenticated_http_client(viewer)
    with flask_app.test_request_context(f"/pages/{page.urlsafe_key}/files"):
        html, status = responses.page_files(page)
    assert status == 200
    soup = BeautifulSoup(html, "html.parser")
    section = soup.select_one("[data-role='task-files-section']")
    assert section is not None
    assert "From tasks" in section.get_text()
    assert "valve-photo.pdf" in section.get_text()
    assert "Inspect Valve" in section.get_text()
    assert "Secret Audit" not in section.get_text()
    assert soup.select_one("[data-role='empty']") is None


def test_task_history_view_and_data_etag_and_permissions_http(
    monkeypatch, authenticated_http_client
):
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.task import Task
    from lagniappe.core.entities.user import User
    from lagniappe.core.tools.forms import history_series
    from lagniappe.web import auth as web_auth
    from lagniappe.web.routes.tasks import main as tasks_routes

    def _make_key(kind: str, ident: str) -> Key:
        return Key(kind, ident, project="test-history-view-http")

    owner_page_row = DatastoreEntity(_make_key("instances", "up-60"))
    owner_page_row.update(
        {"type": "page", "name": "Owner", "hash": "uphash0060", "active": True}
    )
    owner_row = DatastoreEntity(_make_key("users", "u-60"))
    owner_row.update(
        {
            "name": "Owner",
            "email": "owner@example.com",
            "hash": "uhash0060",
            "active": True,
            "owner": True,
            "admin": True,
            "public": False,
            "page": owner_page_row.key,
            "last_login": datetime(2026, 12, 18, 8, 0, tzinfo=UTC),
        }
    )
    owner = User(owner_row)
    owner._testing = True
    owner.properties.groups._value = []
    owner.properties.permissions._value = {}
    owner.properties.page._value = Page(owner_page_row)

    page_row = DatastoreEntity(_make_key("instances", "pg-60"))
    page_row.update({"type": "page", "name": "Daily Routines", "hash": "pg60"})
    page = Page(page_row)

    task_row = DatastoreEntity(_make_key("instances", "t-60"))
    task_row.update(
        {
            "type": "task",
            "name": "Morning Weigh-in",
            "hash": "thash0060",
            "page": page.key,
            "completed": True,
            "modified": datetime(2026, 12, 18, 12, 0, tzinfo=UTC),
        }
    )
    task = Task(task_row)
    task.properties.page._value = page
    task.properties.project._value = None
    task.properties.form._value = None

    allowed_state = {"view": True, "edit": True}
    task.allowed = (  # type: ignore[method-assign]
        lambda action, *_a, **_k: allowed_state["edit"]
        if action == Action.EDIT
        else allowed_state["view"]
    )

    sample_payload = {
        "task": {
            "key": task.urlsafe_key,
            "hash": task.hash,
            "name": task.name,
            "completed": True,
        },
        "total": 1,
        "loaded": 1,
        "truncated": False,
        "limit": 2000,
        "has_current": True,
        "timezone": "UTC",
        "columns": [
            {
                "id": "completed_on",
                "field_id": "completed_on",
                "title": "Completed",
                "ordering": "date",
                "kind": "builtin",
                "field_type": "date",
                "selected": True,
                "generations": [],
                "form_key": None,
            }
        ],
        "generations": [],
        "rows": [
            {
                "key": task.urlsafe_key,
                "current": True,
                "can_inspect": True,
                "has_form": False,
                "generation": 0,
                "completed_on": 1797595200,
                "completed_date": "2026-12-18",
                "completed_display": "Dec 18, 2026",
                "completed_by": "Owner",
                "name": "Morning Weigh-in",
                "description": "",
                "files": 0,
                "values": {},
            }
        ],
        "etag": "etag0123456789abcdef0123",
    }

    monkeypatch.setattr(
        tasks_routes,
        "build_task_history_series",
        lambda *_a, **_kw: sample_payload,
    )
    monkeypatch.setattr(
        history_series,
        "build_task_history_series",
        lambda *_a, **_kw: sample_payload,
    )
    monkeypatch.setattr(
        tasks_routes,
        "load_route_entity",
        lambda entity, **_kw: entity,
    )
    monkeypatch.setattr(
        web_auth,
        "_load_request_context",
        lambda *_a, **_kw: (owner, task),
    )

    client = authenticated_http_client(owner)

    # 1. Expanded Task History HTML view renders cleanly with breadcrumb and chart/table hosts
    view_res = client.get(f"/tasks/{task.urlsafe_key}/history/view")
    assert view_res.status_code == 200
    soup = BeautifulSoup(view_res.get_data(as_text=True), "html.parser")
    view_root = soup.select_one("[lp-view][data-kind='task_history']")
    assert view_root is not None
    assert view_root.get("data-data-url") == f"/tasks/{task.urlsafe_key}/history/data"
    assert soup.select_one("#task-history-table[data-aggregatable='true']") is not None
    assert soup.select_one("[data-role='history-charts-host']") is not None
    assert "Daily Routines" in soup.get_text()
    assert "Morning Weigh-in" in soup.get_text()

    # 2. Compact /history/data endpoint returns JSON + ETag and honors If-None-Match -> 304
    data_res = client.get(f"/tasks/{task.urlsafe_key}/history/data")
    assert data_res.status_code == 200
    assert data_res.headers.get("ETag") == '"etag0123456789abcdef0123"'
    assert "private" in (data_res.headers.get("Cache-Control") or "")
    body = data_res.get_json()
    assert body["total"] == 1
    assert body["has_current"] is True

    revalidated = client.get(
        f"/tasks/{task.urlsafe_key}/history/data",
        headers={"If-None-Match": '"etag0123456789abcdef0123"'},
    )
    assert revalidated.status_code == 304

    # 3. Inline /history drawer renders Expand link even when only current completion exists
    monkeypatch.setattr(
        task,
        "history_page",
        lambda **_kw: ([], SimpleNamespace(total=0, page=1, total_pages=1, previous=None, following=None)),
    )
    inline_res = client.get(f"/tasks/{task.urlsafe_key}/history")
    assert inline_res.status_code == 200
    inline_soup = BeautifulSoup(inline_res.get_data(as_text=True), "html.parser")
    expand_link = inline_soup.select_one("a[data-role='history-expand']")
    assert expand_link is not None
    assert expand_link.get("href") == f"/tasks/{task.urlsafe_key}/history/view"
    assert "(1)" in expand_link.get_text()

    # 4. View permission is strictly enforced (403 when disallowed)
    allowed_state["view"] = False
    assert client.get(f"/tasks/{task.urlsafe_key}/history/view").status_code == 403
    assert client.get(f"/tasks/{task.urlsafe_key}/history/data").status_code == 403
