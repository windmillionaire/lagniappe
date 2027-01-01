"""Offline HTTP contracts for search-index quick-create/permissions, restriction worker retries, REST help, and file upload AI gates."""

from __future__ import annotations

import io
from types import SimpleNamespace
from urllib.parse import quote
from uuid import uuid4

import pytest
from flask import session as flask_session
from flask_wtf.csrf import generate_csrf
from google.cloud import datastore

from lagniappe import CONFIG
from lagniappe.core import exceptions
from lagniappe.core.definitions import AI, Action, Resource, Restriction
from lagniappe.core.entities import Entities
from lagniappe.core.entities.category import UNCATEGORIZED_PAGES_NAME
from lagniappe.core.tools import cache as cache_store
from lagniappe.core.tools.ai import external_api
from lagniappe.core.tools.auth import agent_api as agent_auth
from lagniappe.core.tools.cache import details as cache_details
from lagniappe.core.tools.cache import query as cache_query
from lagniappe.core.tools.cache import restrictions as restriction_worker
from lagniappe.core.tools.cache.keys import Search
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import utility as database_utility
from lagniappe.core.tools.email.notifications import presence
from lagniappe.reference import get_topic
from lagniappe.web import app as flask_app
from lagniappe.web import auth as web_auth
from lagniappe.web.routes.files import main as file_routes
from testing.utility.mock_restrictions import MockRestrictions
from testing.utility.test_entities import TestEntities


pytestmark = pytest.mark.http


@pytest.fixture(autouse=True)
def _silence_site_activity(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(presence, "record_site_activity", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(cache_store, "get_owner_projection", lambda: None)


def _make_key(kind: str, entity_id: int | str) -> datastore.Key:
    return datastore.Key(kind, entity_id, project="test-project")


def _csrf_headers(client) -> dict[str, str]:
    with client.session_transaction() as sess, flask_app.test_request_context("/"):
        token = generate_csrf()
        sess["csrf_token"] = flask_session["csrf_token"]
    return {
        "X-CSRFToken": token,
        "X-Lagniappe-Request": "true",
    }


def _make_user(
    monkeypatch: pytest.MonkeyPatch,
    *,
    entity_id: int,
    name: str,
    email: str,
    admin: bool = False,
    owner: bool = False,
    ai_access: str = "NONE",
    permissions: dict[str, str] | None = None,
    groups: list[dict] | None = None,
    page_key: datastore.Key | None = None,
):
    TestEntities.initialize(Entities)
    resolved_page_key = page_key or _make_key("instances", entity_id + 10_000)
    page_spec = {"name": f"{name} Page", "hash": f"puser{entity_id}"}
    spec: dict[str, object] = {
        "name": name,
        "email": email,
        "admin": admin,
        "owner": owner,
        "ai_access": ai_access,
        "page": page_spec,
    }
    if permissions is not None:
        spec["permissions"] = permissions
    if groups is not None:
        spec["groups"] = groups
    user = TestEntities.get("USER", spec)
    user._key = _make_key("users", entity_id)
    user.db["email"] = email
    user.db["admin"] = admin
    user.db["owner"] = owner
    user.db["ai_access"] = ai_access
    user.db["page"] = resolved_page_key
    user.page._key = resolved_page_key
    return user


def test_quick_create_command_requires_opt_in_and_create_permission(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    owner = _make_user(
        monkeypatch,
        entity_id=101,
        name="Quick Create Owner",
        email="quick-create-owner@example.test",
        owner=True,
        admin=True,
    )
    viewer = _make_user(
        monkeypatch,
        entity_id=102,
        name="Quick Create Viewer",
        email="quick-create-viewer@example.test",
        groups=[{"name": "Models View Only", "hash": "grpview1", "permissions": {"models": "VIEW"}}],
    )
    query = f"test-quick-create-project-{uuid4().hex[:8]}"

    monkeypatch.setattr(cache_store, "kind_search", lambda *_args, **_kwargs: [])

    with MockRestrictions().patch_cache():
        monkeypatch.setattr(
            web_auth, "_load_request_context", lambda *_args, **_kwargs: (owner, None)
        )
        owner_client = authenticated_http_client(owner)
        opted_in = owner_client.get(
            f"/l/search-index/project?q={quote(query)}&creatable=true"
        )
        assert opted_in.status_code == 200, opted_in.get_data(as_text=True)
        assert f"Add New Project: {query}" in opted_in.get_json()["results"]

        lookup_only = owner_client.get(f"/l/search-index/project?q={quote(query)}")
        assert lookup_only.status_code == 200, lookup_only.get_data(as_text=True)
        lookup_html = lookup_only.get_json()["results"]
        assert "Add New Project" not in lookup_html
        assert "No Results" in lookup_html

        monkeypatch.setattr(
            web_auth, "_load_request_context", lambda *_args, **_kwargs: (viewer, None)
        )
        viewer_client = authenticated_http_client(viewer)
        denied = viewer_client.get(
            f"/l/search-index/project?q={quote(query)}&creatable=true"
        )
        assert denied.status_code == 200, denied.get_data(as_text=True)
        denied_html = denied.get_json()["results"]
        assert "Add New Project" not in denied_html
        assert "No Results" in denied_html


def test_category_search_permission_filter_returns_editable_categories(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    TestEntities.initialize(Entities)
    allowed = TestEntities.get("CATEGORY", {"name": "ACL Create Allowed", "hash": "aclallow1"})
    allowed._key = _make_key("models", 201)
    denied = TestEntities.get("CATEGORY", {"name": "ACL Create Denied", "hash": "acldeny1"})
    denied._key = _make_key("models", 202)

    user = _make_user(
        monkeypatch,
        entity_id=204,
        name="Single Category Editor",
        email="single-category-editor@example.test",
        permissions={
            allowed.hash: "EDIT",
            denied.hash: "VIEW",
        },
        groups=[
            {
                "name": "Single Category Edit Group",
                "hash": "grpedit1",
                "permissions": {
                    allowed.hash: "EDIT",
                    denied.hash: "VIEW",
                },
            }
        ],
    )

    mock_restrictions = MockRestrictions(
        kind_overrides={
            allowed.hash: {
                "id": allowed.urlsafe_key,
                "name": allowed.name,
                "kind": "category",
                "hash": allowed.hash,
            },
            denied.hash: {
                "id": denied.urlsafe_key,
                "name": denied.name,
                "kind": "category",
                "hash": denied.hash,
            },
        }
    )

    candidates = [
        {
            "id": allowed.urlsafe_key,
            "name": allowed.name,
            "kind": "category",
            "details": {"id": allowed.urlsafe_key, "name": allowed.name, "kind": "category", "hash": allowed.hash},
        },
        {
            "id": denied.urlsafe_key,
            "name": denied.name,
            "kind": "category",
            "details": {"id": denied.urlsafe_key, "name": denied.name, "kind": "category", "hash": denied.hash},
        },
    ]
    observed_restrictions: list[object] = []

    def fake_kind_search(query, kind, restrictions, belongs_to, **_kwargs):
        assert kind == "category"
        assert query == "acl"
        observed_restrictions.append(restrictions)
        if restrictions is Restriction.UNRESTRICTED:
            return candidates
        allowed_hashes = set(restrictions or ())
        return [row for row in candidates if row["details"]["hash"] in allowed_hashes]

    monkeypatch.setattr(cache_store, "kind_search", fake_kind_search)
    monkeypatch.setattr(
        web_auth, "_load_request_context", lambda *_args, **_kwargs: (user, None)
    )

    with mock_restrictions.patch_cache():
        client = authenticated_http_client(user)
        response = client.get("/l/search-index/category?q=acl&permission=edit")

    assert response.status_code == 200, response.get_data(as_text=True)
    assert observed_restrictions == [[allowed.hash]]
    html = response.get_json()["results"]
    assert allowed.name in html
    assert denied.name not in html


# @template nav.html::index_results
def test_preselected_categories_require_current_edit_access(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    permissions = {"catkeep": "EDIT", "catmatch": "EDIT", "catold": "VIEW"}
    user = _make_user(
        monkeypatch,
        entity_id=205,
        name="Category Editor",
        email="editor@example.test",
        permissions=permissions,
        groups=[{"name": "Editors", "hash": "grpedit", "permissions": permissions}],
    )
    details = {
        key: {"hash": key, "id": f"id-{key}", "name": name, "kind": "category"}
        for key, name in (
            ("catkeep", "Still editable"),
            ("catmatch", "Matching category"),
            ("catold", "Former selection"),
        )
    }
    restrictions = MockRestrictions(kind_overrides=details)

    def search(query):
        if query._ids:
            assert set(query._ids) == {
                Search.category.value.format("id-catkeep"),
                Search.category.value.format("id-catold"),
            }
            assert "@name:" not in query.query_string()
            assert "catkeep" in query.query_string() and "catold" not in query.query_string()
            key = "catkeep"
        else:
            assert "@name:Matching" in query.query_string()
            key = "catmatch"
        row = details[key]
        doc = SimpleNamespace(
            id=Search.category.value.format(row["id"]),
            kind="category",
            name=row["name"],
            details_key=key,
        )
        return SimpleNamespace(docs=[doc])

    monkeypatch.setattr(cache_query.cache, "search", search)
    monkeypatch.setattr(cache_details, "_load_cached_details", restrictions.get_details_by_hash)
    monkeypatch.setattr(web_auth, "_load_request_context", lambda *_args, **_kw: (user, None))
    with restrictions.patch_cache():
        response = authenticated_http_client(user).get(
            "/l/search-index/category",
            query_string={
                "q": "Matching",
                "permission": "edit",
                "preload": ["catold", "catkeep", "catkeep", "catmatch"],
            },
        )
    assert response.status_code == 200
    html = response.get_json()["results"]
    assert "Former selection" not in html and "id-catold" not in html
    assert html.count('data-id="id-catkeep"') == 1
    assert html.count('data-id="id-catmatch"') == 1
    assert html.index("Still editable") < html.index("Matching category")


# @template nav.html::index_results
def test_preselected_administrators_must_still_be_eligible(monkeypatch, authenticated_http_client):
    owner = _make_user(
        monkeypatch, entity_id=210, name="Site Owner", email="owner@example.test",
        owner=True, admin=True,
    )
    monkeypatch.setattr(web_auth, "_load_request_context", lambda *_args, **_kw: (owner, None))
    details = {
        key: {"hash": key, "name": key, "kind": "user", "id": f"id-{key}"}
        for key in ("Eligible", "Promoted", "Public")
    }
    pages = {}
    for key, detail in details.items():
        page = SimpleNamespace(
            urlsafe_key=detail["id"],
            user=SimpleNamespace(is_admin=key == "Promoted", is_public=key == "Public"),
        )
        pages[page.urlsafe_key] = page

    def search(query, *, kind, only_hashes=(), **_kwargs):
        assert kind == "user"
        return [{**details[key], "details": details[key]} for key in only_hashes]

    monkeypatch.setattr(cache_store, "kind_search", search)
    monkeypatch.setattr(Entities, "PAGE", SimpleNamespace)
    monkeypatch.setattr(Entities, "fetch", lambda *ids, **_kw: [pages[key] for key in ids])
    with MockRestrictions(kind_overrides=details).patch_cache():
        response = authenticated_http_client(owner).get(
            "/l/search-index/administrator",
            query_string={"q": "other", "preload": list(details)},
        )
    assert response.status_code == 200
    html = response.get_json()["results"]
    assert "id-Eligible" in html
    assert "id-Promoted" not in html and "id-Public" not in html


def test_page_quick_create_uses_visible_uncategorized_pages_category(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    owner = _make_user(
        monkeypatch,
        entity_id=301,
        name="Page Quick Creator",
        email="page-quick-creator@example.test",
        owner=True,
        admin=True,
    )
    viewer = _make_user(
        monkeypatch,
        entity_id=302,
        name="Page View Only",
        email="page-view-only@example.test",
        groups=[{"name": "Models View Only", "hash": "grpview2", "permissions": {"models": "VIEW"}}],
    )

    next_id = 1000
    saved_rows: dict[datastore.Key, datastore.Entity] = {}
    saved_categories: dict[str, object] = {}
    saved_pages: dict[str, object] = {}

    def fake_create_key(kind, parent=None):
        nonlocal next_id
        next_id += 1
        return _make_key(str(kind), next_id)

    def fake_create_entity(key, exclude_from_indexes=()):
        return datastore.Entity(key=key, exclude_from_indexes=tuple(exclude_from_indexes))

    def fake_save_entity(entity):
        saved_rows[entity.key] = entity.db
        if entity.kind == "category":
            saved_categories[entity.name] = entity
        elif entity.kind == "page":
            saved_pages[entity.urlsafe_key] = entity

    monkeypatch.setattr(database_utility, "create_key", fake_create_key)
    monkeypatch.setattr(database_utility, "create_entity", fake_create_entity)
    monkeypatch.setattr(cache_store, "check_hash", lambda _value: False)
    monkeypatch.setattr(
        database_get,
        "entity",
        lambda key: saved_rows.get(key),
    )
    monkeypatch.setattr(
        database_get,
        "category_by_name",
        lambda name: saved_categories[name].db if name in saved_categories else None,
    )
    monkeypatch.setattr(
        Entities.CATEGORY,
        "save",
        lambda self, *_args, **_kwargs: fake_save_entity(self),
    )
    monkeypatch.setattr(
        Entities.PAGE,
        "save",
        lambda self, *_args, **_kwargs: fake_save_entity(self),
    )

    monkeypatch.setattr(
        web_auth, "_load_request_context", lambda *_args, **_kwargs: (owner, None)
    )
    owner_client = authenticated_http_client(owner)
    headers = _csrf_headers(owner_client)

    first = owner_client.post(
        "/l/search-index/page/create",
        data={"name": f"Quick Page One {uuid4().hex[:8]}"},
        headers=headers,
    )
    second = owner_client.post(
        "/l/search-index/page/create",
        data={"name": f"Quick Page Two {uuid4().hex[:8]}"},
        headers=headers,
    )

    assert first.status_code == 200, first.get_data(as_text=True)
    assert second.status_code == 200, second.get_data(as_text=True)

    first_page = saved_pages[first.get_json()["option"]["id"]]
    second_page = saved_pages[second.get_json()["option"]["id"]]
    assert first_page.model.name == UNCATEGORIZED_PAGES_NAME
    assert first_page.model.reserved is False
    assert second_page.model.key == first_page.model.key
    assert len(saved_categories) == 1

    monkeypatch.setattr(
        web_auth, "_load_request_context", lambda *_args, **_kwargs: (viewer, None)
    )
    viewer_client = authenticated_http_client(viewer)
    viewer_headers = _csrf_headers(viewer_client)
    assert viewer.has_permission(Resource.MODELS, Action.CREATE) is False
    denied = viewer_client.post(
        "/l/search-index/page/create",
        data={"name": "Unauthorized Page"},
        headers=viewer_headers,
    )
    assert denied.status_code == 403


def test_restriction_worker_retries_and_continues(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    from google.oauth2 import id_token

    assert (
        http_client.post(
            "/process/reconcile-restrictions", json={"source_key": "form"}
        ).status_code
        == 401
    )

    def verify_token(token, request, audience):
        assert token == "restriction-worker-test"
        assert audience.endswith("/process/reconcile-restrictions")
        return {
            "iss": "https://accounts.google.com",
            "email": CONFIG.INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL,
        }

    monkeypatch.setattr(id_token, "verify_oauth2_token", verify_token)
    headers = {"Authorization": "Bearer restriction-worker-test"}
    assert (
        http_client.post(
            "/process/reconcile-restrictions", headers=headers, json={"offset": 0}
        ).status_code
        == 400
    )

    payload = {"source_key": "form", "owner_keys": ["category"]}
    remaining = {**payload, "cursor": "next", "offset": 0}
    received = []
    queued = []

    def continue_batch(source_key, cursor=None, offset=0, revision=None, owner_keys=None):
        received.append((source_key, cursor, offset, revision, owner_keys))
        return remaining

    monkeypatch.setattr(restriction_worker, "reconcile_batch", continue_batch)
    monkeypatch.setattr(restriction_worker, "enqueue", queued.append)
    response = http_client.post(
        "/process/reconcile-restrictions", headers=headers, json=payload
    )
    assert response.status_code == 200 and response.json == {"success": True}
    assert received == [("form", None, 0, None, ["category"])]
    assert queued == [remaining]

    error = RuntimeError("Cache unavailable")
    captured = []

    def unavailable(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(restriction_worker, "reconcile_batch", unavailable)
    monkeypatch.setattr(exceptions, "capture", lambda exc, **_kwargs: captured.append(exc))
    response = http_client.post(
        "/process/reconcile-restrictions",
        headers=headers,
        json={"source_key": "form"},
    )
    assert response.status_code == 503 and response.json == {
        "success": False,
        "retry": True,
    }
    assert captured == [error]
    assert queued == [remaining]


def test_rest_help_lookup_is_plan_free_and_uses_canonical_sources(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    actor = SimpleNamespace(
        name="Help API Actor",
        hash="helpactor123",
        urlsafe_key=f"help-actor-{uuid4().hex}",
        key=_make_key("users", 401),
        is_public=False,
        is_authenticated=True,
        db={"timezone": "UTC"},
    )
    monkeypatch.setattr(
        agent_auth,
        "authenticate_credential",
        lambda _token: (actor, {"active": True}),
    )
    monkeypatch.setattr(
        external_api,
        "create_plan",
        lambda *_args, **_kwargs: pytest.fail("help must not create a plan"),
    )

    response = http_client.post(
        "/api/v1/tools/get_help",
        headers={"Authorization": "Bearer test-help"},
        json={"arguments": {"topic_id": "ai_email"}},
    )
    assert response.status_code == 200
    result = response.get_json()["result"]["topics"][0]
    assert result["id"] == "ai_email"
    assert result["markdown"] == get_topic("ai_email").markdown
    assert result["url"] == "/help/ai_email"


def test_page_editor_without_ai_create_is_rejected_before_batch_summary(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    page_key = _make_key("instances", 501)
    actor = _make_user(
        monkeypatch,
        entity_id=502,
        name="Page Editor Without AI Create",
        email="page-editor-no-ai@example.test",
        ai_access="NONE",
        groups=[{"name": "Models Edit", "hash": "grpedit2", "permissions": {"models": "EDIT"}}],
        page_key=page_key,
    )
    page = TestEntities.get("PAGE", {"name": "Editor Own Page"})
    page._key = page_key
    monkeypatch.setattr(
        type(page),
        "allowed",
        lambda self, action, user=None: action in {Action.VIEW, Action.EDIT},
    )

    assert page.allowed(Action.EDIT, user=actor) is True
    assert actor.access(AI.CREATE) is False

    monkeypatch.setattr(web_auth, "authenticated_user", lambda: actor)
    monkeypatch.setattr(file_routes, "authenticated_user", lambda: actor)
    monkeypatch.setattr(
        web_auth,
        "_load_request_context",
        lambda *_args, **_kwargs: (actor, page),
    )
    monkeypatch.setattr(
        Entities,
        "FILE",
        lambda *_args, **_kwargs: pytest.fail(
            "Upload must reject missing AI.CREATE before creating files or batch summary"
        ),
    )
    monkeypatch.setattr(
        Entities,
        "save",
        lambda *_args, **_kwargs: pytest.fail(
            "Upload must reject missing AI.CREATE before saving entities"
        ),
    )

    client = authenticated_http_client(actor)
    headers = _csrf_headers(client)
    response = client.post(
        f"/files/{page.urlsafe_key}/upload",
        data={
            "summarize": "on",
            "file-upload": [
                (io.BytesIO(b"one"), "one.txt"),
                (io.BytesIO(b"two"), "two.txt"),
            ],
        },
        content_type="multipart/form-data",
        headers=headers,
    )

    assert response.status_code == 403


@pytest.mark.http
def test_delete_group_fails_closed_sole_restricted_page_to_admin_only(
    monkeypatch, authenticated_http_client
):
    from types import SimpleNamespace
    from flask import session as flask_session
    from flask_wtf.csrf import generate_csrf
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.tools.database import get as database_get
    from lagniappe.web import app as flask_app

    def _make_key(kind: str, entity_id: str) -> Key:
        return Key(kind, entity_id, project="test-users-http")

    admin_row = DatastoreEntity(key=_make_key("users", "admin-del-grp"))
    admin_row.update(type="user", email="admin@example.invalid", name="Admin", admin=True)
    admin = Entities.USER(admin_row)

    group_key = _make_key("models", "grp-1")
    group_row = DatastoreEntity(key=group_key)
    group_row.update(type="group", name="Field Ops", hash="grp-hash-1")
    group = Entities.GROUP(group_row)

    page_key = _make_key("instances", "page-1")
    page_row = DatastoreEntity(key=page_key)
    page_row.update(
        type="page",
        name="Sensitive Plan",
        hash="sensitive-page-hash",
        groups=[group_key],
        restricted_to=["grp-hash-1"],
    )
    page = Entities.PAGE(page_row)
    page.properties.groups._value = [group]

    deleted = []
    saved = []
    from lagniappe.core.mutations import executor as mutation_executor
    monkeypatch.setattr(
        web_auth,
        "_load_request_context",
        lambda key=None, **_kw: (admin, group if key == group.urlsafe_key else None),
    )
    monkeypatch.setattr(
        database_get,
        "users",
        lambda **_kw: SimpleNamespace(results=[]),
    )
    monkeypatch.setattr(database_get, "groups", lambda **_kw: [])
    monkeypatch.setattr(
        database_get,
        "restricted_by_group",
        lambda *_args, **_kw: [page_row],
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *rows, **_kw: [page] if rows else [],
    )
    monkeypatch.setattr(
        mutation_executor.database_utility,
        "delete_entities",
        lambda items: deleted.extend(items),
    )
    monkeypatch.setattr(
        mutation_executor.database_utility,
        "save_mutations",
        lambda items, **_kw: saved.extend(entity for entity, _mask in items),
    )
    monkeypatch.setattr(mutation_executor, "execute_post_commit", lambda _plan: ([], []))

    with flask_app.test_request_context():
        csrf_token = generate_csrf()
        raw_csrf = flask_session["csrf_token"]
    client = authenticated_http_client(admin, session_values={"csrf_token": raw_csrf})

    resp = client.delete(
        f"/users/delete-group/{group.urlsafe_key}",
        headers={"X-CSRFToken": csrf_token},
    )
    assert resp.status_code == 200
    assert group in deleted
    assert page in saved
    assert list(page.properties.groups.value) == []
    assert page.properties.restricted_to.stored == ["admin"]


def test_user_groups_blocks_non_admin_and_cross_kind_deletes(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    delegated = _make_user(
        monkeypatch,
        entity_id=801,
        name="Users Delegate",
        email="delegate@example.test",
        permissions={"users": "DELETE", "models": "DELETE"},
    )
    admin = _make_user(
        monkeypatch,
        entity_id=802,
        name="Admin User",
        email="admin-kind@example.test",
        admin=True,
    )
    group_row = datastore.Entity(key=_make_key("models", 810))
    group_row.update({"type": "group", "name": "Ops", "hash": "opshash"})
    group = Entities.USER_GROUP(group_row)
    page_row = datastore.Entity(key=_make_key("instances", 811))
    page_row.update({"type": "page", "name": "Protected", "hash": "prothash"})
    page = Entities.PAGE(page_row)
    public_group_row = datastore.Entity(key=_make_key("models", 812))
    public_group_row.update({"type": "public_group", "name": "public", "hash": "pubhash"})
    public_group = Entities.PUBLIC_GROUP(public_group_row)

    by_urlsafe = {
        group.urlsafe_key: group,
        page.urlsafe_key: page,
        public_group.urlsafe_key: public_group,
    }
    monkeypatch.setattr(
        Entities,
        "delete",
        lambda *_a, **_kw: pytest.fail("Rejected requests must not delete entities"),
    )

    monkeypatch.setattr(
        web_auth,
        "_load_request_context",
        lambda key=None, **_kw: (delegated, by_urlsafe.get(key)),
    )
    delegate_client = authenticated_http_client(delegated)
    headers = _csrf_headers(delegate_client)
    assert (
        delegate_client.delete(
            f"/users/delete-group/{group.urlsafe_key}", headers=headers
        ).status_code
        == 403
    )
    assert (
        delegate_client.get(
            f"/users/group-permissions/{group.urlsafe_key}", headers=headers
        ).status_code
        == 403
    )
    assert (
        delegate_client.delete(
            f"/categories/{page.urlsafe_key}/delete", headers=headers
        ).status_code
        == 404
    )

    monkeypatch.setattr(
        web_auth,
        "_load_request_context",
        lambda key=None, **_kw: (admin, by_urlsafe.get(key)),
    )
    admin_client = authenticated_http_client(admin)
    admin_headers = _csrf_headers(admin_client)
    assert (
        admin_client.delete(
            f"/users/delete-group/{page.urlsafe_key}", headers=admin_headers
        ).status_code
        == 404
    )
    assert (
        admin_client.delete(
            f"/users/delete-group/{public_group.urlsafe_key}", headers=admin_headers
        ).status_code
        == 404
    )


@pytest.mark.http
def test_help_index_filters_admin_and_ai_categories_by_role_and_config(
    monkeypatch, authenticated_http_client
):
    from datetime import UTC, datetime
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe import CONFIG
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.user import User

    def _make_user(ident: int, *, name: str, email: str, is_admin: bool = False):
        page_row = DatastoreEntity(
            Key("instances", f"help-up-{ident}", project="test-users-http")
        )
        page_row.update(
            {"type": "page", "name": name, "hash": f"hup{ident:04d}", "active": True}
        )
        user_row = DatastoreEntity(
            Key("users", f"help-u-{ident}", project="test-users-http")
        )
        user_row.update(
            {
                "name": name,
                "email": email,
                "hash": f"huh{ident:04d}",
                "active": True,
                "owner": is_admin,
                "admin": is_admin,
                "public": False,
                "page": page_row.key,
                "last_login": datetime(2026, 12, 18, 8, 0, tzinfo=UTC),
            }
        )
        user = User(user_row)
        user._testing = True
        user.properties.groups._value = []
        user.properties.permissions._value = {}
        user.properties.page._value = Page(page_row)
        return user

    member = _make_user(10, name="Member", email="member@example.com")
    admin = _make_user(11, name="Admin", email="admin@example.com", is_admin=True)

    monkeypatch.setattr(CONFIG, "AI_ENABLED", False, raising=False)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", False, raising=False)
    monkeypatch.setattr(
        web_auth, "_load_request_context", lambda *_a, **_kw: (member, None)
    )
    client = authenticated_http_client(member)
    resp = client.get("/help/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'id="help-site_administration"' not in html
    assert 'id="help-ai_and_automation"' not in html
    assert 'id="help-getting_started"' in html

    # External-only mode keeps external/plan help topics visible without built-in AI topics.
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True, raising=False)
    ext_resp = client.get("/help/")
    assert ext_resp.status_code == 200
    ext_html = ext_resp.get_data(as_text=True)
    assert 'id="help-ai_and_automation"' in ext_html
    assert "/help/external_connectors" in ext_html
    assert "/help/external_ai" in ext_html
    assert "/help/ai_tools" in ext_html
    assert "/help/automations" not in ext_html
    assert "/help/ai_email" not in ext_html

    # Direct topic URLs remain readable for signed-in users as documented.
    direct = client.get("/help/site_settings")
    assert direct.status_code == 200

    monkeypatch.setattr(CONFIG, "AI_ENABLED", True, raising=False)
    monkeypatch.setattr(
        web_auth, "_load_request_context", lambda *_a, **_kw: (admin, None)
    )
    admin_client = authenticated_http_client(admin)
    admin_resp = admin_client.get("/help/")
    assert admin_resp.status_code == 200
    admin_html = admin_resp.get_data(as_text=True)
    assert 'id="help-site_administration"' in admin_html
    assert 'id="help-ai_and_automation"' in admin_html
    assert "/help/automations" in admin_html


@pytest.mark.http
def test_nav_menu_includes_help_topics_and_help_macros_embed_target_blank(
    monkeypatch, authenticated_http_client
):
    from datetime import UTC, datetime
    from bs4 import BeautifulSoup
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.user import User
    from lagniappe.reference import get_topic
    from lagniappe.web import app as flask_app

    page_row = DatastoreEntity(
        Key("instances", "help-nav-up-40", project="test-users-http")
    )
    page_row.update({"type": "page", "name": "Owner", "hash": "hnav40", "active": True})
    user_row = DatastoreEntity(Key("users", "help-nav-u-40", project="test-users-http"))
    user_row.update(
        {
            "name": "Owner",
            "email": "owner@example.com",
            "hash": "hunav40",
            "active": True,
            "owner": True,
            "admin": True,
            "public": False,
            "page": page_row.key,
            "last_login": datetime(2026, 12, 18, 8, 0, tzinfo=UTC),
        }
    )
    admin = User(user_row)
    admin._testing = True
    admin.properties.groups._value = []
    admin.properties.permissions._value = {}
    admin.properties.page._value = Page(page_row)
    monkeypatch.setattr(
        web_auth, "_load_request_context", lambda *_a, **_kw: (admin, None)
    )
    client = authenticated_http_client(admin)
    resp = client.get("/help/")
    assert resp.status_code == 200
    soup = BeautifulSoup(resp.get_data(as_text=True), "html.parser")
    nav_help = soup.select_one("a[href='/help/'][role='menuitem']")
    assert nav_help is not None
    assert nav_help.select("span")[-1].get_text(strip=True) == "Help"

    with flask_app.test_request_context("/help/search"):
        macro = flask_app.jinja_env.get_template("help/macros.html").module.body
        embedded_html = str(macro(get_topic("search"), embedded=True))
        embedded_soup = BeautifulSoup(embedded_html, "html.parser")
        manual_link = embedded_soup.select_one("a[href='/manual/']")
        all_topics_link = embedded_soup.select_one("a[data-help-index]")
        assert manual_link is not None and manual_link.get("target") == "_blank"
        assert all_topics_link is not None and all_topics_link.get("target") == "_blank"

    nav_resp = client.get("/help/navigation")
    assert nav_resp.status_code == 200
    nav_soup = BeautifulSoup(nav_resp.get_data(as_text=True), "html.parser")
    toc = nav_soup.select_one("nav[data-role='help-toc']")
    assert toc is not None
    toc_links = toc.select("a[href^='#help-section-']")
    assert len(toc_links) >= 3
    for link in toc_links:
        target_id = str(link["href"]).removeprefix("#")
        assert nav_soup.select_one(f".help-section#{target_id}") is not None
    assert nav_soup.select(".help-section h3")
    assert nav_soup.select(".help-section table thead th")

    modal_resp = client.get("/reference/section/navigation")
    assert modal_resp.status_code == 200
    modal_soup = BeautifulSoup(modal_resp.get_data(as_text=True), "html.parser")
    assert modal_soup.select_one("nav[data-role='help-toc']") is None
    assert not modal_soup.select(".help-section[id]")
    assert modal_soup.select(".help-section h4")


@pytest.mark.http
def test_curated_help_triggers_exist_and_all_topics_resolve():
    from pathlib import Path
    from lagniappe.reference import get_topic, topics

    repo_root = Path(__file__).resolve().parents[2]
    search_roots = [
        repo_root / "lagniappe" / "web" / "templates",
        repo_root / "src" / "script",
    ]
    corpus = "\n".join(
        path.read_text(encoding="utf-8", errors="ignore")
        for root in search_roots
        for path in root.rglob("*")
        if path.is_file() and path.suffix in {".html", ".ts", ".mjs"}
    )
    for topic_id in (
        "documents",
        "task_history",
        "task_scheduling",
        "offline",
        "search",
        "external_ai",
    ):
        assert f'"{topic_id}"' in corpus or f"'{topic_id}'" in corpus
    assert "navigation" in topics()
    for topic_id in topics():
        assert get_topic(topic_id).id == topic_id


def test_users_create_validates_groups_and_page_ownership(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    from lagniappe.core.entities import index as entity_index
    from lagniappe.core.tools.auth import references as auth_references
    from lagniappe.web.routes.users import main as users_main

    creator = _make_user(
        monkeypatch,
        entity_id=701,
        name="Delegated Creator",
        email="creator@example.test",
        permissions={"users": "CREATE", "models": "EDIT"},
    )
    admin = _make_user(
        monkeypatch,
        entity_id=702,
        name="Admin Creator",
        email="admin-creator@example.test",
        admin=True,
    )
    priv_row = datastore.Entity(key=_make_key("models", 710))
    priv_row.update(
        {"type": "group", "name": "Admins", "hash": "privgrp", "permissions": {"models": "DELETE"}}
    )
    privileged_group = Entities.USER_GROUP(priv_row)

    pub_row = datastore.Entity(key=_make_key("models", 711))
    pub_row.update({"type": "public_group", "name": "public", "hash": "pubgrp"})
    public_group = Entities.PUBLIC_GROUP(pub_row)

    existing_owner = _make_user(
        monkeypatch,
        entity_id=703,
        name="Victim",
        email="victim@example.test",
    )
    owned_row = datastore.Entity(key=_make_key("instances", 720))
    owned_row.update({"type": "page", "name": "Victim Page", "hash": "victimp", "user": existing_owner.key})
    owned_page = Entities.PAGE(owned_row)

    restricted_row = datastore.Entity(key=_make_key("instances", 721))
    restricted_row.update(
        {"type": "page", "name": "Restricted Page", "hash": "restrp", "restricted_to": ["admin"]}
    )
    restricted_page = Entities.PAGE(restricted_row)

    unowned_row = datastore.Entity(key=_make_key("instances", 722))
    unowned_row.update({"type": "page", "name": "Unowned Page", "hash": "unownedp"})
    unowned_page = Entities.PAGE(unowned_row)
    unowned_page.properties.form._value = None
    unowned_page.properties.categories._value = []
    unowned_page.properties.model._value = None
    restricted_page.properties.form._value = None
    owned_page.properties.form._value = None

    by_key = {
        entity.key: entity
        for entity in (
            privileged_group,
            public_group,
            owned_page,
            restricted_page,
            unowned_page,
        )
    }

    def fake_fetch(*identifiers, **_kw):
        found = []
        for ident in identifiers:
            key = database_get.datastore_key(ident)
            if key in by_key:
                found.append(by_key[key])
        return found

    monkeypatch.setattr(auth_references.Entities, "fetch", fake_fetch)
    monkeypatch.setattr(database_get, "user", lambda _email: None)
    monkeypatch.setattr(entity_index, "UserIndex", lambda: SimpleNamespace())
    monkeypatch.setattr(
        users_main.responses,
        "rows",
        lambda new_user, _idx: ({"groups": [g.hash for g in new_user.groups], "page": new_user.page.hash}, 200),
    )
    saved_users = []
    monkeypatch.setattr(
        Entities.USER,
        "save",
        lambda self, *_a, **_kw: saved_users.append(self),
    )
    users_model_row = datastore.Entity(key=_make_key("models", 799))
    users_model_row.update({"type": "users", "name": "Users", "hash": "users", "reserved": True})
    users_model = Entities.USERS(users_model_row)
    monkeypatch.setattr(Entities.USERS, "get", classmethod(lambda cls: users_model))
    new_user_key = _make_key("users", 750)
    monkeypatch.setattr(
        "lagniappe.core.entities.entity.database_utility.create_key",
        lambda *_a, **_kw: new_user_key,
    )
    monkeypatch.setattr(
        "lagniappe.core.entities.entity.database_utility.create_entity",
        lambda key, **_kw: datastore.Entity(key=key),
    )
    monkeypatch.setattr(database_get, "entity", lambda _k: None)

    # Non-admin holding delegable users:CREATE cannot attach groups.
    monkeypatch.setattr(web_auth, "_load_request_context", lambda *_a, **_kw: (creator, None))
    creator_client = authenticated_http_client(creator)
    headers = _csrf_headers(creator_client)
    resp_group = creator_client.post(
        "/users/create",
        data={
            "name": "Escalated",
            "email": "esc@example.test",
            "group": privileged_group.urlsafe_key,
        },
        headers=headers,
    )
    assert resp_group.status_code == 403

    # Non-admin cannot hijack another user's page or attach a restricted page.
    resp_owned = creator_client.post(
        "/users/create",
        data={
            "name": "Hijack",
            "email": "hijack@example.test",
            "page": owned_page.urlsafe_key,
        },
        headers=headers,
    )
    assert resp_owned.status_code == 422
    assert owned_page.db["user"] == existing_owner.key

    resp_restricted = creator_client.post(
        "/users/create",
        data={
            "name": "Restricted",
            "email": "restr@example.test",
            "page": restricted_page.urlsafe_key,
        },
        headers=headers,
    )
    assert resp_restricted.status_code == 422

    # Admin cannot attach an already-owned page, wrong-kind group, or PublicGroup.
    monkeypatch.setattr(web_auth, "_load_request_context", lambda *_a, **_kw: (admin, None))
    admin_client = authenticated_http_client(admin)
    admin_headers = _csrf_headers(admin_client)
    assert (
        admin_client.post(
            "/users/create",
            data={
                "name": "Admin Hijack",
                "email": "ahijack@example.test",
                "page": owned_page.urlsafe_key,
            },
            headers=admin_headers,
        ).status_code
        == 422
    )
    assert (
        admin_client.post(
            "/users/create",
            data={
                "name": "Bad Group",
                "email": "badgrp@example.test",
                "group": unowned_page.urlsafe_key,
            },
            headers=admin_headers,
        ).status_code
        == 422
    )
    assert (
        admin_client.post(
            "/users/create",
            data={
                "name": "Public Group",
                "email": "pubgrp@example.test",
                "group": public_group.urlsafe_key,
            },
            headers=admin_headers,
        ).status_code
        == 422
    )
    assert not saved_users

    # Admin can still adopt an unowned page and assign a valid UserGroup.
    created_resp = admin_client.post(
        "/users/create",
        data={
            "name": "Valid User",
            "email": "valid@example.test",
            "page": unowned_page.urlsafe_key,
            "group": privileged_group.urlsafe_key,
        },
        headers=admin_headers,
    )
    assert created_resp.status_code == 200, created_resp.get_data(as_text=True)
    assert created_resp.get_json() == {"groups": ["privgrp"], "page": "unownedp"}
    assert len(saved_users) == 1
    assert saved_users[0].page is unowned_page


def test_delete_file_route_accepts_file_and_ingress_and_rejects_other_kinds(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    admin = _make_user(
        monkeypatch,
        entity_id=760,
        name="File Admin",
        email="file-admin@example.test",
        permissions={"admin": "ALL"},
        groups=[{"name": "Admin", "hash": "admin", "permissions": {"admin": "ALL"}}],
    )
    file_entity = TestEntities.get(
        "FILE",
        {"name": "Uploaded Doc", "hash": "filedel1", "owner": None},
    )
    ingress_entity = TestEntities.get(
        "INGRESS",
        {"name": "sample_data.csv", "hash": "ingdel1"},
    )
    page_entity = TestEntities.get(
        "PAGE",
        {"name": "Not a file", "hash": "pagedel1"},
    )
    for entity in (file_entity, ingress_entity, page_entity):
        monkeypatch.setattr(entity, "allowed", lambda *_a, **_kw: True)

    entities_by_key = {
        file_entity.urlsafe_key: file_entity,
        ingress_entity.urlsafe_key: ingress_entity,
        page_entity.urlsafe_key: page_entity,
    }
    deleted = []
    monkeypatch.setattr(Entities, "delete", lambda entity: deleted.append(entity))
    monkeypatch.setattr(
        web_auth,
        "_load_request_context",
        lambda key, **_kw: (admin, entities_by_key.get(key)),
    )

    client = authenticated_http_client(admin)
    headers = _csrf_headers(client)

    assert (
        client.delete(f"/files/{file_entity.urlsafe_key}/delete", headers=headers).status_code
        == 200
    )
    assert (
        client.delete(f"/files/{ingress_entity.urlsafe_key}/delete", headers=headers).status_code
        == 200
    )
    assert (
        client.delete(f"/files/{page_entity.urlsafe_key}/delete", headers=headers).status_code
        == 404
    )
    assert deleted == [file_entity, ingress_entity]
