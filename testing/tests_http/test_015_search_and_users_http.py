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
