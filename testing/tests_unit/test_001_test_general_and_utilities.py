"""Unit tests for general infrastructure and core utility functions."""

from types import SimpleNamespace
from typing import get_args, get_type_hints
from uuid import UUID

from flask import Flask, g
import pytest
import sentry_sdk
from lagniappe import CONFIG
from lagniappe.core import exceptions as core_exceptions
from lagniappe.core.definitions import (
    Action,
    Fetch,
    FetchDepth,
    FetchReason,
    MutationEffectType,
    Restriction,
)
from lagniappe.core.definitions import identifiers
from lagniappe.core.entities import Entities
from lagniappe.core import entities as entities_module
from lagniappe.core.mutations import delete as delete_module
from lagniappe.core.mutations import executor as mutation_executor
from lagniappe.core.exceptions import entity_load as entity_load_module
from lagniappe.core.exceptions import unloaded_relations as unloaded_relations_module
from lagniappe.core.exceptions import UnloadedRelationError
from lagniappe.core.mixins.related import RelatedEntityListMixin, RelatedEntityMixin
from lagniappe.core.properties.base_db import DBProperty
from lagniappe.core.tools import diagnostics
from lagniappe.core.tools.auth import agent_access
from lagniappe.core.tools.auth import context as user_context
from lagniappe.core.tools.database.filter import Filter
from lagniappe.core.tools.files import html as html_tools
from lagniappe.core.tools.tasks import ordering
from testing.utility.test_entities import TestEntities, TestUser as _TestUser

pytestmark = pytest.mark.unit


class _TraceListRelation(RelatedEntityListMixin, DBProperty):
    _id = "items"
    _label = "Items"


class _TraceSingleRelation(RelatedEntityMixin, DBProperty):
    _id = "owner"
    _label = "Owner"


def test_error_capture_can_wait_for_sentry_delivery(monkeypatch):
    error = ValueError("terminal failure")
    captured = []
    flushed = []
    monkeypatch.setattr(
        core_exceptions,
        "CONFIG",
        SimpleNamespace(capture_errors=True),
    )
    monkeypatch.setattr(sentry_sdk, "capture_exception", captured.append)
    monkeypatch.setattr(
        sentry_sdk,
        "flush",
        lambda *, timeout: flushed.append(timeout),
    )

    core_exceptions.capture(error, wait_for_delivery=True)

    assert captured == [error]
    assert flushed == [2.0]


def test_error_context_sanitizer_redacts_nested_secrets_and_bounds_payloads():
    context = {
        "password": "top-level-secret",
        "nested": [
            {
                "apiKey": "nested-secret",
                "detail": "request failed with password=inline-secret",
                "authorization_note": "Bearer bearer-secret",
                "quoted_detail": 'password="quoted secret value"',
                "refreshTokens": ["plural-token-secret"],
                "input_tokens": 42,
            }
        ],
        "private_material": (
            "-----BEGIN PRIVATE KEY-----\nprivate-key-secret\n-----END PRIVATE KEY-----"
        ),
        "body": {"safe-looking": "body-secret"},
        "long_text": "x" * 700,
        "many": list(range(40)),
        "large_mapping": {f"field_{index}": index for index in range(40)},
    }

    sanitized = core_exceptions.sanitize_error_context(context)
    serialized = repr(sanitized)

    for secret in (
        "top-level-secret",
        "nested-secret",
        "inline-secret",
        "quoted secret value",
        "bearer-secret",
        "plural-token-secret",
        "private-key-secret",
        "body-secret",
    ):
        assert secret not in serialized
    assert sanitized["password"] == "[REDACTED]"
    assert sanitized["nested"][0]["apiKey"] == "[REDACTED]"
    assert sanitized["nested"][0]["refreshTokens"] == "[REDACTED]"
    assert sanitized["nested"][0]["input_tokens"] == 42
    assert sanitized["body"] == "[REDACTED]"
    assert sanitized["long_text"].endswith("… [truncated]")
    assert len(sanitized["many"]) == 25
    assert sanitized["large_mapping"]["_truncated_items"] == 15


def test_error_context_sanitizer_replaces_urls_with_bounded_metadata():
    context = {
        "URL": (
            "HTTPS://private-user:private-password@Example.COM:8443/secret/path"
            "?signed=private-query#private-fragment"
        ),
        "nested": {"url": "http://[invalid-host"},
    }

    sanitized = core_exceptions.sanitize_error_context(context)
    serialized = repr(sanitized)

    for secret in (
        "private-user",
        "private-password",
        "secret/path",
        "private-query",
        "private-fragment",
    ):
        assert secret not in serialized
    assert sanitized["URL"] == {
        "parseable": True,
        "has_path": True,
        "has_query": True,
        "has_fragment": True,
        "has_credentials": True,
        "scheme": "https",
        "host": "example.com",
        "port": 8443,
    }
    assert sanitized["nested"]["url"] == {
        "parseable": False,
        "has_path": False,
        "has_query": False,
        "has_fragment": False,
        "has_credentials": False,
    }


def test_request_info_uses_bounded_structural_allowlist():
    app = Flask("request-privacy-test")

    @app.post("/items/<item_key>")
    def update_item(item_key):
        return item_key

    query = "&".join(
        [
            "search=query-secret",
            "password=password-secret",
            "repeated=one",
            "repeated=two",
            *(f"field_{index}=value-{index}" for index in range(30)),
        ]
    )
    with app.test_request_context(
        f"/items/private-route-value?{query}",
        method="POST",
        json={
            "password": "json-secret",
            "document": "document-secret",
        },
        headers={
            "Accept": "application/json",
            "Authorization": "Bearer authorization-secret",
            "Cookie": "session=cookie-secret",
            "User-Agent": "Lagniappe Privacy Test",
            "X-Api-Key": "header-secret",
            "X-Lagniappe-Request": "true",
            "X-Unlisted": "unlisted-secret",
        },
    ):
        info = core_exceptions.extract_request_info()

    serialized = repr(info)
    for secret in (
        "query-secret",
        "password-secret",
        "private-route-value",
        "json-secret",
        "document-secret",
        "authorization-secret",
        "cookie-secret",
        "header-secret",
        "unlisted-secret",
    ):
        assert secret not in serialized
    assert info["method"] == "POST"
    assert info["endpoint"] == "update_item"
    assert info["route"] == "/items/<item_key>"
    assert info["route_parameters"] == ["item_key"]
    assert info["query_parameters"]["field_count"] == 33
    assert len(info["query_parameters"]["fields"]) == 25
    assert info["query_parameters"]["truncated"] is True
    assert {"Accept", "User-Agent", "X-Lagniappe-Request"} <= info["headers"].keys()
    assert "url" not in info
    assert "view_args" not in info
    assert "form" not in info
    assert "json" not in info
    assert "files" not in info
    assert info["body_metadata"]["content_type"] == "application/json"


def test_sentry_event_sanitizer_removes_sdk_request_payloads():
    event = {
        "request": {
            "url": "https://example.test/items/private-id?token=query-secret",
            "method": "POST",
            "query_string": "token=query-secret",
            "data": {"document": "request-body-secret"},
            "cookies": {"session": "cookie-secret"},
            "headers": {
                "Accept": "application/json",
                "Authorization": "Bearer authorization-secret",
                "User-Agent": "Lagniappe Privacy Test",
                "X-Api-Key": "header-secret",
            },
        },
        "user": {"email": "private@example.test"},
        "contexts": {
            "auth": {
                "password": "context-secret",
                "email": "nested-email-secret@example.test",
            }
        },
        "exception": {
            "values": [
                {
                    "value": "failed with password=exception-secret",
                    "stacktrace": {
                        "frames": [
                            {
                                "filename": "example.py",
                                "vars": {"secret": "frame-secret"},
                            }
                        ]
                    },
                }
            ]
        },
        "spans": [
            {
                "description": "provider request",
                "data": {
                    "prompt": "prompt-secret",
                    "http.response.status_code": 500,
                },
            }
        ],
    }

    sanitized = core_exceptions.sanitize_sentry_event(event)
    serialized = repr(sanitized)

    for secret in (
        "private-id",
        "query-secret",
        "request-body-secret",
        "cookie-secret",
        "authorization-secret",
        "header-secret",
        "private@example.test",
        "context-secret",
        "nested-email-secret@example.test",
        "exception-secret",
        "frame-secret",
        "prompt-secret",
    ):
        assert secret not in serialized
    assert sanitized["request"] == {
        "method": "POST",
        "headers": {
            "Accept": "application/json",
            "User-Agent": "Lagniappe Privacy Test",
        },
    }
    assert "user" not in sanitized
    assert sanitized["contexts"]["auth"]["password"] == "[REDACTED]"
    assert sanitized["spans"][0]["data"]["prompt"] == "[REDACTED]"
    assert sanitized["spans"][0]["data"]["http.response.status_code"] == 500


def test_error_capture_sanitizes_context_without_duplicate_request(monkeypatch):
    class Scope:
        def __init__(self):
            self.contexts = {}
            self.extras = {}

        def set_context(self, key, value):
            self.contexts[key] = value

        def set_extra(self, key, value):
            self.extras[key] = value

    class ScopeManager:
        def __init__(self, scope):
            self.scope = scope

        def __enter__(self):
            return self.scope

        def __exit__(self, *_args):
            return False

    error = ValueError("terminal failure")
    scope = Scope()
    captured = []
    request_extractions = []
    monkeypatch.setattr(
        core_exceptions,
        "CONFIG",
        SimpleNamespace(capture_errors=True),
    )
    monkeypatch.setattr(
        core_exceptions,
        "extract_request_info",
        lambda: request_extractions.append(True),
    )
    monkeypatch.setattr(sentry_sdk, "new_scope", lambda: ScopeManager(scope))
    monkeypatch.setattr(sentry_sdk, "capture_exception", captured.append)

    core_exceptions.capture(
        error,
        {
            "request": {
                "method": "POST",
                "query_parameters": {"field_count": 2},
                "body_metadata": {"content_type": "application/json"},
            },
            "api_token": "capture-secret",
            "detail": "password=inline-secret",
        },
    )

    assert captured == [error]
    assert request_extractions == []
    assert scope.contexts == {
        "request": {
            "method": "POST",
            "query_parameters": {"field_count": 2},
            "body_metadata": {"content_type": "application/json"},
        }
    }
    assert scope.extras["api_token"] == "[REDACTED]"
    assert "inline-secret" not in scope.extras["detail"]


def test_entities_initialized():
    """Verify Entities registry is initialized by unit-test conftest."""
    assert hasattr(Entities, "PROJECT")
    assert hasattr(Entities, "PAGE")
    assert hasattr(Entities, "TASK")
    assert hasattr(Entities, "_load")
    assert not hasattr(Entities, "load")
    assert not hasattr(Entities, "get")


def test_registry_types_match_runtime_classes_including_aliases():
    from lagniappe.core.entities import EntityRegistry, types as registered

    annotations = get_type_hints(EntityRegistry, localns={"registered": registered})
    declared = {name: get_args(value)[0] for name, value in annotations.items()}
    members = {name: member.value for name, member in registered.EntityType.__members__.items()}
    assert declared == members
    assert {name: getattr(Entities, name) for name in members} == declared


def test_entities_delete_accepts_batch_and_dedupes(monkeypatch):
    class DB(dict):
        pass

    class Modified:
        def update(self):
            return None

    def entity(key):
        return SimpleNamespace(
            key=key,
            kind="file",
            entity_kind="file",
            assets={},
            db=DB(),
            properties={"modified": Modified()},
            exclude_from_index=frozenset(),
        )

    first = entity("first")
    second = entity("second")
    child = entity("child")
    update = entity("update")
    captured = {}

    class Planner:
        def collect(self, root, collector):
            collector.delete(root)
            collector.delete(child)
            if root is first:
                collector.repair(update, reason="dependent-owner")

    events = []

    def database_delete(to_delete):
        events.append("delete")
        captured["delete"] = to_delete

    monkeypatch.setattr(delete_module, "delete_planner_for", lambda _entity: Planner())
    monkeypatch.setattr(mutation_executor.database_utility, "delete_entities", database_delete)
    monkeypatch.setattr(
        mutation_executor.database_utility,
        "save_mutations",
        lambda writes: (
            events.append("survivors"),
            captured.setdefault("save", list(writes)),
        ),
    )
    monkeypatch.setattr(
        mutation_executor.cache,
        "delete",
        lambda to_delete: (
            events.append("cache-delete"),
            captured.setdefault("cache_delete", to_delete),
        ),
    )
    monkeypatch.setattr(
        mutation_executor.cache,
        "update",
        lambda *entities: events.append("cache-refresh"),
    )

    outcome = Entities.delete(first, second)

    assert list(captured["delete"]) == [first, child, second]
    assert list(captured["cache_delete"]) == [first, child, second]
    assert captured["save"] == [(update, ("modified",))]
    assert events == [
        "survivors",
        "delete",
        "cache-refresh",
        "cache-delete",
    ]
    assert outcome.complete is True


def test_collect_entities_deletes_user_and_page_together(monkeypatch):
    user = Entities.USER(testing=True)
    user._key = "delete-user"
    user.kind = "user"
    user.name = "Delete User"

    page = Entities.PAGE(testing=True)
    page._key = "delete-user-page"
    page.kind = "page"
    page.name = "Delete User Page"

    users_model = Entities.USERS(testing=True)
    users_model._key = "users-model"
    users_model.kind = "users"
    users_model.name = "Users"
    users_model.db["reserved"] = True

    page.model = users_model
    user.page = page

    assert page.model is users_model
    assert page.categories == []

    monkeypatch.setattr(delete_module.DeleteCollector, "page_tasks", lambda *_: None)
    monkeypatch.setattr(delete_module.DeleteCollector, "page_task_references", lambda *_: None)
    monkeypatch.setattr(delete_module.DeleteCollector, "page_page_references", lambda *_: None)
    monkeypatch.setattr(delete_module.DeleteCollector, "page_files", lambda *_: None)
    monkeypatch.setattr(delete_module.DeleteCollector, "page_notes", lambda *_: None)
    monkeypatch.setattr(delete_module.DeleteCollector, "document_mentions", lambda *_: None)
    monkeypatch.setattr(delete_module.DeleteCollector, "user_notes", lambda *_: None)
    monkeypatch.setattr(delete_module.DeleteCollector, "user_messages", lambda *_: None)

    collector = delete_module.DeleteCollector(Entities)
    collector.collect(page)

    assert collector.to_delete == [user, page]
    assert collector.survivors == []

    collector = delete_module.DeleteCollector(Entities)
    collector.collect(user)

    assert collector.to_delete == [user, page]
    assert collector.survivors == []

    stored_user = Entities.USER(testing=True)
    stored_user._key = "stored-user"
    stored_page = Entities.PAGE(testing=True)
    stored_page._key = "stored-page"
    stored_page.db["user"] = stored_user.key
    monkeypatch.setattr(
        entities_module.Entities,
        "fetch_one",
        lambda key, *, request: stored_user,
    )

    collector = delete_module.DeleteCollector(Entities)
    collector.collect(stored_page)

    assert collector.to_delete == [stored_user, stored_page]
    assert collector.survivors == []


def test_collect_user_delete_can_preserve_page(monkeypatch):
    monkeypatch.setattr(delete_module.DeleteCollector, "user_notes", lambda *_: None)
    monkeypatch.setattr(delete_module.DeleteCollector, "user_messages", lambda *_: None)

    users_model = Entities.USERS(testing=True)
    users_model._key = "preserve-users-model"
    users_model.kind = "users"
    users_model.name = "Users"
    users_model.db["reserved"] = True

    uncategorized = Entities.CATEGORY(testing=True)
    uncategorized._key = "preserve-uncategorized"
    uncategorized.kind = "category"
    uncategorized.name = "Uncategorized Pages"
    monkeypatch.setattr(
        Entities.CATEGORY,
        "get_uncategorized_pages",
        lambda: uncategorized,
    )

    user = Entities.USER(testing=True)
    user._key = "preserve-user"
    user.kind = "user"
    user.name = "Preserved Page User"

    page = Entities.PAGE(testing=True)
    page._key = "preserved-user-page"
    page.kind = "page"
    page.name = "Preserved User Page"
    page.model = users_model
    page.categories = []
    user.page = page

    collector = delete_module.DeleteCollector(
        Entities,
        preserve_user_pages=True,
    )
    collector.collect(user)

    assert collector.to_delete == [user]
    assert [survivor.entity for survivor in collector.survivors] == [
        page,
        users_model,
    ]
    assert collector.search_deletes == [("user", page)]
    assert page.user is None
    assert page.model is uncategorized
    assert page.categories == [uncategorized]

    category = Entities.CATEGORY(testing=True)
    category._key = "preserve-existing-category"
    category.kind = "category"
    category.name = "Existing Category"

    categorized_user = Entities.USER(testing=True)
    categorized_user._key = "preserve-categorized-user"
    categorized_user.kind = "user"
    categorized_user.name = "Categorized User"

    categorized_page = Entities.PAGE(testing=True)
    categorized_page._key = "preserved-categorized-page"
    categorized_page.kind = "page"
    categorized_page.name = "Preserved Categorized Page"
    categorized_page.model = users_model
    categorized_page.categories = [category]
    categorized_user.page = categorized_page

    plan = delete_module.plan_delete(
        categorized_user,
        registry=Entities,
        preserve_user_pages=True,
    )

    assert categorized_page.user is None
    assert categorized_page.model is None
    assert categorized_page.categories == [category]
    assert any(
        effect.effect is MutationEffectType.DELETE and effect.entity is categorized_user
        for effect in plan.effects
    )
    assert any(
        effect.effect is MutationEffectType.UNLINK and effect.entity is categorized_page
        for effect in plan.effects
    )
    assert any(
        effect.effect is MutationEffectType.CACHE_SEARCH_DELETE
        and effect.entity is categorized_page
        and effect.cache_kind == "user"
        for effect in plan.effects
    )


def test_collect_task_delete_updates_task_list_owners(monkeypatch):
    page = TestEntities.get("PAGE", {"name": "Task Page", "hash": "tskownerpg"})
    project = TestEntities.get(
        "PROJECT",
        {"name": "Task Project", "hash": "tskownerprj"},
    )
    assigned_page = TestEntities.get(
        "PAGE",
        {"name": "Assigned Page", "hash": "tskownerasg"},
    )
    linked_page = TestEntities.get(
        "PAGE",
        {"name": "Linked Page", "hash": "tskownerlnk"},
    )
    task = TestEntities.get(
        "TASK",
        {
            "name": "Delete Owner Task",
            "hash": "tskowner",
            "page": {"name": page.name, "hash": page.hash},
            "project": {"name": project.name, "hash": project.hash},
        },
    )
    task.properties.page._value = page
    task.properties.project._value = project
    task.properties.assigned_to._value = assigned_page
    task.properties.linked_pages._value = [linked_page]

    monkeypatch.setattr(delete_module.DeleteCollector, "task_files", lambda *_: None)
    monkeypatch.setattr(delete_module.database_get, "task_history", lambda *_: [])
    collector = delete_module.DeleteCollector(Entities)
    collector.collect(task)

    assert collector.to_delete == [task]
    assert [survivor.entity for survivor in collector.survivors] == [
        page,
        project,
        assigned_page,
        linked_page,
    ]
    assert all(
        survivor.property_updates == {"modified"} for survivor in collector.survivors
    )


def test_collect_form_delete_updates_form_users(monkeypatch):
    form = TestEntities.get("FORM", {"name": "Deleted Form", "hash": "formowner"})
    category = TestEntities.get(
        "CATEGORY",
        {"name": "Form Category", "hash": "formownercat"},
    )
    project = TestEntities.get(
        "PROJECT",
        {"name": "Form Project", "hash": "formownerprj"},
    )

    monkeypatch.setattr(
        entities_module.database_get,
        "form_users",
        lambda *forms: [category, project],
    )
    monkeypatch.setattr(
        entities_module.Entities,
        "fetch",
        lambda *identifiers, request: [category, project],
    )

    collector = delete_module.DeleteCollector(Entities)
    collector.collect(form)

    assert collector.to_delete == [form]
    assert [survivor.entity for survivor in collector.survivors] == [
        category,
        project,
    ]


def test_current_user_prefers_explicit_user():
    explicit = _TestUser(owner=False)
    CONFIG.TEST_CURRENT_USER = _TestUser(owner=True)

    assert user_context.current_context_user(explicit) is explicit


def test_current_user_uses_config_test_user_without_request():
    configured = _TestUser(owner=False)
    CONFIG.TEST_CURRENT_USER = configured

    assert user_context.current_context_user() is configured


def test_current_user_prefers_flask_user_over_config(monkeypatch):
    app = Flask(__name__)
    request_user = _TestUser(owner=False)
    CONFIG.TEST_CURRENT_USER = _TestUser(owner=True)
    monkeypatch.setattr(user_context, "current_user", request_user)

    with app.test_request_context("/demo", method="GET"):
        assert user_context.current_context_user() is request_user


def test_current_user_prefers_agent_api_user_over_flask_user(monkeypatch):
    app = Flask(__name__)
    bearer_user = _TestUser(owner=True)
    browser_user = _TestUser(owner=False)
    monkeypatch.setattr(user_context, "current_user", browser_user)

    with app.test_request_context("/api/v1/demo", method="GET"):
        g.agent_api_user = bearer_user

        assert user_context.current_context_user() is bearer_user


def test_property_defaults_to_config_test_user():
    configured = _TestUser(owner=False)
    CONFIG.TEST_CURRENT_USER = configured
    entity = SimpleNamespace(db={})

    prop = _TraceSingleRelation(entity=entity)

    assert prop.user is configured


def test_agent_access_config_and_user_helpers(monkeypatch):
    monkeypatch.setattr(CONFIG, "AGENT_ACCESS_ENABLED", False, raising=False)
    monkeypatch.setattr(CONFIG, "AGENT_ACCESS_CODE", "secret-code", raising=False)
    monkeypatch.setattr(
        CONFIG, "AGENT_ACCESS_EMAIL", "Agent@Example.COM", raising=False
    )
    monkeypatch.setattr(CONFIG, "AGENT_ACCESS_NAME", "Review Agent", raising=False)

    assert not agent_access.enabled()

    monkeypatch.setattr(CONFIG, "AGENT_ACCESS_ENABLED", "False", raising=False)
    assert not agent_access.enabled()

    monkeypatch.setattr(CONFIG, "AGENT_ACCESS_ENABLED", "True", raising=False)
    monkeypatch.setattr(CONFIG, "AGENT_ACCESS_CODE", " ", raising=False)
    assert not agent_access.enabled()

    monkeypatch.setattr(CONFIG, "AGENT_ACCESS_CODE", "secret-code", raising=False)
    monkeypatch.setattr(CONFIG, "AGENT_ACCESS_EMAIL", " ", raising=False)
    assert not agent_access.enabled()

    monkeypatch.setattr(
        CONFIG, "AGENT_ACCESS_EMAIL", "Agent@Example.COM", raising=False
    )
    monkeypatch.setattr(CONFIG, "AGENT_ACCESS_ENABLED", True, raising=False)

    assert agent_access.enabled()
    assert agent_access.code_matches(" secret-code ")
    assert not agent_access.code_matches("wrong-code")


def test_agent_access_user_helper_creates_or_loads_user_with_groups(monkeypatch):
    monkeypatch.setattr(
        CONFIG, "AGENT_ACCESS_EMAIL", "Agent@Example.COM", raising=False
    )
    monkeypatch.setattr(CONFIG, "AGENT_ACCESS_NAME", "Review Agent", raising=False)

    events = []
    existing_user = None

    class FakeUser:
        def __init__(self, db, groups=None, permissions=None):
            self.db = db
            self.groups = groups or []
            self.page = SimpleNamespace(hash="agent-page")
            self._permissions = dict(permissions or db.get("permissions", {}))
            self.last_login = None

        @property
        def permissions(self):
            return self._permissions

        @permissions.setter
        def permissions(self, value):
            self._permissions = value
            self.db["permissions"] = value

        def has_permission(self, resource, action=Action.ALL):
            return Action[self.permissions.get(resource.hash)].implies(action)

        def save(self):
            events.append(
                (
                    "save",
                    self.db["email"],
                    [group.name for group in self.groups],
                    dict(self.permissions),
                    self.last_login is not None,
                )
            )

    class FakeUserFactory:
        def __call__(self, db):
            events.append(("load", db["email"]))
            return FakeUser(db)

        def create(self, data):
            events.append(("create", data))
            return FakeUser(data, permissions={"agent-page": "EDIT"})

    class FakeEntities:
        USER = FakeUserFactory()

        @staticmethod
        def fetch_one(db, *, request):
            events.append(
                ("load-user", db["email"], request.depth is FetchDepth.NESTED)
            )
            return FakeUser(db, [SimpleNamespace(name="Assigned Group")])

    def fake_get_user(email):
        events.append(("get", email))
        return existing_user

    monkeypatch.setattr(agent_access.database_get, "user", fake_get_user)
    monkeypatch.setattr(agent_access, "Entities", FakeEntities)

    created = agent_access.get_or_create_user()

    assert created.db == {
        "email": "agent@example.com",
        "name": "Review Agent",
    }
    assert created.groups == []
    assert created.permissions == {"agent-page": "EDIT"}
    assert events == [
        ("get", "agent@example.com"),
        ("create", {"email": "agent@example.com", "name": "Review Agent"}),
        ("save", "agent@example.com", [], {"agent-page": "EDIT"}, True),
    ]

    events.clear()
    existing_user = {"email": "agent@example.com", "name": "Existing Agent"}

    loaded = agent_access.get_or_create_user()

    assert loaded.db == existing_user
    assert [group.name for group in loaded.groups] == ["Assigned Group"]
    assert loaded.permissions == {"agent-page": "EDIT"}
    assert events == [
        ("get", "agent@example.com"),
        ("load-user", "agent@example.com", True),
        (
            "save",
            "agent@example.com",
            ["Assigned Group"],
            {"agent-page": "EDIT"},
            True,
        ),
    ]


def test_testing_entity_allowed_uses_real_permissions():
    entity = TestEntities.get(
        "CATEGORY",
        {"name": "Locked Category", "hash": "locked", "requires": ["locked"]},
    )
    user = _TestUser(owner=False, permissions={})

    assert entity._testing is True
    assert entity.allowed(Action.VIEW, user=user) is False


def test_entities_fetch_root_reuses_typed_entity_without_database_fetch(monkeypatch):
    entity = TestEntities.get(
        "CATEGORY",
        {"name": "Loaded Category", "hash": "loaded-category"},
    )

    def fail_database_read(keys):
        raise AssertionError(f"unexpected database read for {keys!r}")

    monkeypatch.setattr(entities_module.database_get, "entities", fail_database_read)

    assert Entities.fetch_one(entity, request=Fetch.root()) is entity


def test_related_attach_caches_attached_entity_map():
    page = TestEntities.get(
        "PAGE",
        {"name": "Attach Cache Page", "hash": "attach-cache-page"},
    )
    category = TestEntities.get(
        "CATEGORY",
        {"name": "Attach Cache Category", "hash": "attach-cache-category"},
    )
    page.db["model"] = category.key

    page.properties.model.attach({category.key: category})

    assert page.properties.model.attached_entities == {category.key: category}


def test_entities_fetch_reuses_cached_attached_relations(monkeypatch):
    page = TestEntities.get(
        "PAGE",
        {"name": "Loaded Page", "hash": "loaded-page"},
    )
    category = TestEntities.get(
        "CATEGORY",
        {"name": "Loaded Category", "hash": "loaded-category"},
    )
    extra = TestEntities.get(
        "CATEGORY",
        {"name": "Extra Category", "hash": "extra-category"},
    )
    form = TestEntities.get(
        "FORM",
        {"name": "Loaded Form", "hash": "loaded-form"},
    )

    category.db["form"] = form.key
    category.properties.form.attach({form.key: form})
    page.model = category
    page.db["categories"] = [extra.key]
    page.properties.categories.attach({extra.key: extra})

    def fail_database_read(keys):
        if keys:
            raise AssertionError(f"unexpected database read for {keys!r}")
        return []

    monkeypatch.setattr(entities_module.database_get, "entities", fail_database_read)

    assert Entities.fetch(page, request=Fetch.direct()) == [page]


def test_entities_fetch_preserves_explicit_root_over_shallow_attached_copy(monkeypatch):
    authoritative_page = TestEntities.get(
        "PAGE",
        {
            "name": "Authoritative Page",
            "hash": "authoritative-page",
            "model": {"name": "Loaded Model", "hash": "loaded-model"},
        },
    )
    shallow_page = TestEntities.get(
        "PAGE",
        {"name": "Shallow Page", "hash": "shallow-page"},
    )
    shallow_page.db["hash"] = authoritative_page.key
    shallow_page.db["model"] = authoritative_page.model.key
    shallow_page.properties.model.unset()

    task = TestEntities.get(
        "TASK",
        {
            "name": "Task With Shallow Page",
            "hash": "task-with-shallow-page",
        },
    )
    task.page = shallow_page

    def fail_database_read(keys):
        if keys:
            raise AssertionError(f"unexpected database read for {keys!r}")
        return []

    monkeypatch.setattr(entities_module.database_get, "entities", fail_database_read)

    loaded = Entities.fetch(task, authoritative_page, request=Fetch.direct())

    assert loaded == [task, authoritative_page]
    assert task.page is authoritative_page
    assert task.page.model.name == "Loaded Model"


def test_fetch_requires_registered_reason_for_nested_depth():
    assert Fetch.root().depth is FetchDepth.ROOT
    assert Fetch.direct().depth is FetchDepth.DIRECT

    nested = Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS)
    assert nested.depth is FetchDepth.NESTED
    assert nested.reason is FetchReason.TASK_SAVE_REQUIREMENTS

    with pytest.raises(ValueError, match="registered FetchReason"):
        Fetch(FetchDepth.NESTED)
    with pytest.raises(ValueError, match="registered FetchReason"):
        Fetch.nested(because="unregistered-reason")
    with pytest.raises(ValueError, match="Only nested"):
        Fetch(FetchDepth.DIRECT, FetchReason.TASK_SAVE_REQUIREMENTS)


@pytest.mark.parametrize(
    ("fetch", "expected_calls", "has_category", "has_form"),
    [
        (Fetch.root(), [], False, False),
        (Fetch.direct(), [["fetch-category"]], True, False),
        (
            Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
            [["fetch-category"], ["fetch-form"]],
            True,
            True,
        ),
    ],
)
@pytest.mark.parametrize("identifier_kind", ["typed", "key"])
def test_entities_fetch_applies_total_depth_to_key_and_typed_entity(
    monkeypatch,
    fetch,
    expected_calls,
    has_category,
    has_form,
    identifier_kind,
):
    page = TestEntities.get(
        "PAGE",
        {"name": "Fetch Page", "hash": "fetch-page"},
    )
    category = TestEntities.get(
        "CATEGORY",
        {"name": "Fetch Category", "hash": "fetch-category"},
    )
    form = TestEntities.get(
        "FORM",
        {"name": "Fetch Form", "hash": "fetch-form"},
    )
    page.db["model"] = category.key
    category.db["form"] = form.key

    entities = {page.key: page, category.key: category, form.key: form}
    calls = []

    monkeypatch.setattr(
        entities_module.database_get,
        "datastore_key",
        lambda identifier: identifier,
    )

    def load_entities(keys):
        calls.append(list(keys))
        return [entities[key] for key in keys if key in entities]

    monkeypatch.setattr(entities_module.database_get, "entities", load_entities)

    identifier = page if identifier_kind == "typed" else page.key
    assert Entities.fetch(identifier, request=fetch) == [page]
    root_calls = [] if identifier_kind == "typed" else [[page.key]]
    assert calls == root_calls + expected_calls
    assert (page.model is category) is has_category
    if has_form:
        assert category.form is form
    else:
        assert category.properties.form.is_set is False


def test_entities_fetch_attaches_survivors_from_fully_resolved_relation(monkeypatch):
    page = TestEntities.get(
        "PAGE",
        {"name": "Page With Deleted Category", "hash": "page-stale-category"},
    )
    category = TestEntities.get(
        "CATEGORY",
        {"name": "Surviving Category", "hash": "surviving-category"},
    )
    model = TestEntities.get(
        "CATEGORY",
        {"name": "Page Model", "hash": "page-model"},
    )
    deleted_key = "deleted-category"
    page.db["model"] = model.key
    page.db["categories"] = [category.key, deleted_key]
    calls = []

    def load_entities(keys):
        calls.append(list(keys))
        return [entity for entity in (model, category) if entity.key in keys]

    monkeypatch.setattr(entities_module.database_get, "entities", load_entities)

    assert Entities.fetch(page, request=Fetch.direct()) == [page]
    assert len(calls) == 1
    assert set(calls[0]) == {model.key, category.key, deleted_key}
    assert page.categories == [model, category]


def test_entities_fetch_batches_unresolved_roots_once(monkeypatch):
    first = TestEntities.get(
        "CATEGORY",
        {"name": "First Root", "hash": "first-root"},
    )
    second = TestEntities.get(
        "FORM",
        {"name": "Second Root", "hash": "second-root"},
    )
    entities = {first.key: first, second.key: second}
    calls = []

    monkeypatch.setattr(
        entities_module.database_get,
        "datastore_key",
        lambda identifier: identifier,
    )

    def load_entities(keys):
        calls.append(list(keys))
        return [entities[key] for key in reversed(keys)]

    monkeypatch.setattr(entities_module.database_get, "entities", load_entities)

    loaded = Entities.fetch(first.key, second.key, request=Fetch.root())

    assert loaded == [first, second]
    assert calls == [[first.key, second.key]]


@pytest.mark.parametrize(
    "fetch",
    [
        Fetch.root(),
        Fetch.direct(),
        Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
    ],
    ids=["root", "direct", "nested"],
)
@pytest.mark.parametrize(
    "key_before_typed", [False, True], ids=["typed-first", "key-first"]
)
def test_entities_fetch_deduplicates_mixed_roots_and_skips_missing(
    monkeypatch, fetch, key_before_typed
):
    first = TestEntities.get(
        "CATEGORY",
        {"name": "Typed Root", "hash": "typed-root"},
    )
    second = TestEntities.get(
        "FORM",
        {"name": "Stored Root", "hash": "stored-root"},
    )
    missing = "missing-root"
    calls = []

    monkeypatch.setattr(
        entities_module.database_get,
        "datastore_key",
        lambda identifier: identifier,
    )

    def load_entities(keys):
        if keys:
            calls.append(list(keys))
        return [second] if second.key in keys else []

    monkeypatch.setattr(entities_module.database_get, "entities", load_entities)

    loaded = Entities.fetch(
        first.key if key_before_typed else first,
        second.key,
        second.key,
        first.key,
        first,
        missing,
        request=fetch,
    )

    assert loaded == [first, second]
    assert loaded[0] is first
    assert calls == [[second.key, missing]]


def test_entities_fetch_root_does_not_attach_cross_root_relations(monkeypatch):
    page = TestEntities.get(
        "PAGE",
        {"name": "Partial Root Page", "hash": "partial-root-page"},
    )
    model = TestEntities.get(
        "CATEGORY",
        {"name": "Root Model", "hash": "root-model"},
    )
    other = TestEntities.get(
        "CATEGORY",
        {"name": "Unloaded Category", "hash": "unloaded-category"},
    )
    page.db["model"] = model.key
    page.db["categories"] = [other.key]
    page.properties.model.unset()
    page.properties.categories.unset()

    monkeypatch.setattr(
        entities_module.database_get,
        "entities",
        lambda keys: (_ for _ in ()).throw(
            AssertionError(f"unexpected database read for {keys!r}")
        ),
    )

    assert Entities.fetch(page, model, request=Fetch.root()) == [page, model]
    assert page.properties.model.is_set is False
    assert page.properties.categories.is_set is False


def test_entities_fetch_root_keys_do_not_attach_cross_root_relations(monkeypatch):
    from google.cloud.datastore import Entity as DatastoreEntity, Key

    model_key = Key("models", "key-root-model", project="test-project")
    page_key = Key("instances", "key-root-page", project="test-project")
    model_row = DatastoreEntity(key=model_key)
    model_row.update({"type": "category", "name": "Key Root Model", "hash": "key-root-model"})
    page_row = DatastoreEntity(key=page_key)
    page_row.update({
        "type": "page",
        "name": "Key Root Page",
        "hash": "key-root-page",
        "model": model_key,
    })
    rows = {page_key: page_row, model_key: model_row}

    monkeypatch.setattr(
        entities_module.database_get,
        "entities",
        lambda keys: [rows[k] for k in keys if k in rows],
    )

    loaded = Entities.fetch(page_key, model_key, request=Fetch.root())
    assert [entity.key for entity in loaded] == [page_key, model_key]
    assert loaded[0].properties.model.is_set is False


def test_reference_details_does_not_derive_requirements_from_unloaded_relations():
    page = TestEntities.get(
        "PAGE",
        {"name": "Shallow Reference Page", "hash": "shallow-reference-page"},
    )
    page.db["model"] = "unloaded-model"
    page.db.pop("requires", None)

    details = page.reference_details

    assert details["name"] == "Shallow Reference Page"
    assert "requires" not in details
    assert page.properties.model.is_set is False


def test_entities_fetch_reuses_attached_direct_relations(monkeypatch):
    page = TestEntities.get(
        "PAGE",
        {"name": "Attached Page", "hash": "attached-page"},
    )
    category = TestEntities.get(
        "CATEGORY",
        {"name": "Attached Category", "hash": "attached-category"},
    )
    page.db["model"] = category.key
    page.properties.model.attach({category.key: category})

    def fail_database_read(keys):
        if keys:
            raise AssertionError(f"unexpected database read for {keys!r}")
        return []

    monkeypatch.setattr(entities_module.database_get, "entities", fail_database_read)

    assert Entities.fetch(page, request=Fetch.direct()) == [page]
    assert page.model is category


def test_entities_fetch_one_returns_entity_or_none(monkeypatch):
    form = TestEntities.get(
        "FORM",
        {"name": "One Form", "hash": "one-form"},
    )
    monkeypatch.setattr(
        entities_module.database_get,
        "datastore_key",
        lambda identifier: identifier,
    )
    monkeypatch.setattr(
        entities_module.database_get,
        "entities",
        lambda keys: [form] if form.key in keys else [],
    )

    assert Entities.fetch_one(form.key, request=Fetch.root()) is form
    assert Entities.fetch_one("missing-form", request=Fetch.root()) is None


def test_record_entity_load_trace_uses_request_context(monkeypatch):
    app = Flask(__name__)
    monkeypatch.setattr(
        entity_load_module, "CONFIG", SimpleNamespace(DEBUG_TRACING=True)
    )
    monkeypatch.setattr(entity_load_module, "_trace_caller", lambda: "demo.py:1 caller")

    with app.test_request_context("/demo", method="GET"):
        entity_load_module.record_entity_load_trace(
            primary={},
            secondary={
                "model-1": SimpleNamespace(kind="models", name="Task Model"),
                "page-1": SimpleNamespace(kind="instances", name="Caleb Page"),
            },
            related={"model-2": SimpleNamespace(kind="models", name="Page Model")},
            first_batch_key_count=2,
            related_key_count=1,
        )

        assert g.entity_loads == [
            {
                "operation": "load",
                "caller": "demo.py:1 caller",
                "primary": [],
                "secondary": ["models:Task Model", "instances:Caleb Page"],
                "related": ["models:Page Model"],
                "first_batch_keys": 2,
                "related_batch_keys": 1,
                "first_batch_calls": 1,
                "related_batch_calls": 1,
                "db_reads": 2,
            }
        ]


def test_record_entity_load_trace_skips_no_database_work(monkeypatch):
    app = Flask(__name__)
    monkeypatch.setattr(
        entity_load_module, "CONFIG", SimpleNamespace(DEBUG_TRACING=True)
    )

    with app.test_request_context("/demo", method="GET"):
        entity_load_module.record_entity_load_trace(
            primary={"category-1": SimpleNamespace(kind="category", name="Projects")},
            secondary={},
            related={},
            first_batch_key_count=0,
            related_key_count=0,
        )

        assert not hasattr(g, "entity_loads")


def test_record_entity_load_trace_includes_fetch_scope(monkeypatch):
    app = Flask(__name__)
    monkeypatch.setattr(
        entity_load_module, "CONFIG", SimpleNamespace(DEBUG_TRACING=True)
    )
    monkeypatch.setattr(entity_load_module, "_trace_caller", lambda: "auth.py:1")

    with app.test_request_context("/tasks/demo", method="GET"):
        entity_load_module.record_entity_load_trace(
            primary={},
            secondary={"task": SimpleNamespace(kind="task", name="Demo")},
            related={},
            first_batch_key_count=1,
            related_key_count=0,
            fetch_depth="NESTED",
            fetch_reason="report-route-projection",
            fetch_stage="roots",
        )

        assert g.entity_loads[0]["fetch_depth"] == "NESTED"
        assert g.entity_loads[0]["fetch_reason"] == "report-route-projection"
        assert g.entity_loads[0]["fetch_stage"] == "roots"


def test_print_entity_load_trace_outputs_request_summary(monkeypatch, capsys):
    app = Flask(__name__)
    monkeypatch.setattr(
        entity_load_module, "CONFIG", SimpleNamespace(DEBUG_TRACING=True)
    )

    with app.test_request_context("/categories/demo?cursor=abc", method="GET"):
        g.entity_loads = [
            {
                "operation": "get",
                "caller": "lagniappe/web/auth.py:59 wrapped",
                "primary": ["category:Books"],
                "secondary": [],
                "related": [],
                "first_batch_keys": 1,
                "related_batch_keys": 0,
                "first_batch_calls": 1,
                "related_batch_calls": 0,
                "db_reads": 1,
            },
            {
                "operation": "load",
                "caller": "lagniappe/core/entities/index.py:42 pages",
                "primary": [],
                "secondary": ["models:Task Model", "instances:Caleb Page"],
                "related": ["models:Page Model"],
                "first_batch_keys": 2,
                "related_batch_keys": 1,
                "first_batch_calls": 1,
                "related_batch_calls": 1,
                "db_reads": 2,
            },
            {
                "operation": "load",
                "primary": [],
                "secondary": [],
                "related": [],
                "first_batch_keys": 0,
                "related_batch_keys": 0,
                "first_batch_calls": 0,
                "related_batch_calls": 0,
            },
        ]

        entity_load_module.print_entity_load_trace(SimpleNamespace(status_code=200))
        assert g.entity_load_trace_printed is True

    output = capsys.readouterr().out
    assert (
        "[entity-loads] GET /categories/demo?cursor=abc "
        "status=200 endpoint=- rule=-: "
        "2 entity calls, 3 db reads, 3 first-batch keys, 1 related keys"
    ) in output
    assert (
        "[entity-loads]   #1 get caller=lagniappe/web/auth.py:59 wrapped "
        "primary=category:Books secondary=- related=-"
    ) in output
    assert (
        "[entity-loads]   #2 load caller=lagniappe/core/entities/index.py:42 pages "
        "primary=- secondary=models:Task Model, instances:Caleb Page "
        "related=models:Page Model"
    ) in output


def test_related_list_value_reports_unloaded_relation_without_loading(monkeypatch):
    captured = []
    monkeypatch.setattr(
        unloaded_relations_module,
        "CONFIG",
        SimpleNamespace(CAPTURE_UNLOADED_RELATIONS=True, STRICT_RELATION_LOADS=False),
    )
    monkeypatch.setattr(
        unloaded_relations_module,
        "capture",
        lambda error, context=None, level="error": captured.append(
            (error, context, level)
        ),
    )

    entity = SimpleNamespace(
        entity_kind="page",
        kind="page",
        name="Demo Page",
        id="page-1",
        hash="page-hash",
        urlsafe_key="page-key",
        db={"items": [SimpleNamespace(kind="task", name="Follow-up")]},
    )
    prop = _TraceListRelation(entity=entity)

    assert prop.value == []
    assert prop.value == []

    assert len(captured) == 1
    error, context, level = captured[0]
    assert isinstance(error, UnloadedRelationError)
    assert level == "warning"
    assert context["relation_type"] == "list"
    assert context["fallback"] == []
    assert context["entity"]["kind"] == "page"
    assert context["property"]["id"] == "items"
    assert context["keys"] == ["task:Follow-up"]
    assert (
        "test_related_list_value_reports_unloaded_relation_without_loading"
        in (context["caller"])
    )


def test_related_single_value_reports_unloaded_relation_without_loading(monkeypatch):
    captured = []
    monkeypatch.setattr(
        unloaded_relations_module,
        "CONFIG",
        SimpleNamespace(CAPTURE_UNLOADED_RELATIONS=True, STRICT_RELATION_LOADS=False),
    )
    monkeypatch.setattr(
        unloaded_relations_module,
        "capture",
        lambda error, context=None, level="error": captured.append(
            (error, context, level)
        ),
    )
    app = Flask(__name__)

    entity = SimpleNamespace(
        entity_kind="task",
        kind="task",
        name="Write summary",
        id="task-1",
        hash="task-hash",
        urlsafe_key="task-key",
        db={"owner": SimpleNamespace(kind="page", id="page-1")},
    )
    prop = _TraceSingleRelation(entity=entity)

    with app.test_request_context("/tasks/demo", method="GET"):
        assert prop.value is None
        assert prop.value is None
        assert not prop.is_set

    assert len(captured) == 1
    error, context, level = captured[0]
    assert isinstance(error, UnloadedRelationError)
    assert level == "warning"
    assert context["relation_type"] == "single"
    assert context["fallback"] is None
    assert context["entity"]["kind"] == "task"
    assert context["property"]["id"] == "owner"
    assert context["keys"] == ["page:page-1"]
    assert context["request"]["path"] == "/tasks/demo"


def test_related_value_strict_mode_raises_after_reporting(monkeypatch):
    captured = []
    monkeypatch.setattr(
        unloaded_relations_module,
        "CONFIG",
        SimpleNamespace(CAPTURE_UNLOADED_RELATIONS=False, STRICT_RELATION_LOADS=True),
    )
    monkeypatch.setattr(
        unloaded_relations_module,
        "capture",
        lambda error, context=None, level="error": captured.append(
            (error, context, level)
        ),
    )

    entity = SimpleNamespace(
        entity_kind="category",
        kind="category",
        name="Contacts",
        id="category-1",
        hash="category-hash",
        urlsafe_key="category-key",
        db={"owner": SimpleNamespace(kind="form", id="form-1")},
    )
    prop = _TraceSingleRelation(entity=entity)

    with pytest.raises(UnloadedRelationError, match="category.owner"):
        _ = prop.value

    assert len(captured) == 1
    error, context, level = captured[0]
    assert isinstance(error, UnloadedRelationError)
    assert level == "warning"
    assert context["property"]["id"] == "owner"
    assert context["keys"] == ["form:form-1"]


def test_print_entity_load_trace_prints_once_per_request(monkeypatch, capsys):
    app = Flask(__name__)
    monkeypatch.setattr(
        entity_load_module, "CONFIG", SimpleNamespace(DEBUG_TRACING=True)
    )

    with app.test_request_context("/categories/demo", method="GET"):
        g.entity_loads = [
            {
                "operation": "load",
                "primary": ["user:Caleb Wright"],
                "secondary": [],
                "related": [],
                "first_batch_keys": 1,
                "related_batch_keys": 0,
                "first_batch_calls": 1,
                "related_batch_calls": 0,
                "db_reads": 1,
            },
        ]

        entity_load_module.print_entity_load_trace()
        entity_load_module.print_entity_load_trace()

    output = capsys.readouterr().out
    assert output.count("[entity-loads] GET /categories/demo") == 1


def test_strip_tags():
    """Test html_tools.strip_tags removes HTML tags correctly."""
    assert html_tools.strip_tags("<p>Hello <b>World</b></p>") == "Hello World"
    assert html_tools.strip_tags("Plain text") == "Plain text"
    assert html_tools.strip_tags(123) == 123  # Non-string input returned as is

    assert html_tools.strip_tags("") == ""
    assert html_tools.strip_tags("   ") == ""
    assert html_tools.strip_tags("<p></p>") == ""
    assert html_tools.strip_tags("<p> </p>") == ""

    multiline = "  First line\n\n  Indented\ttext  with spaces\nLast line\n"
    assert html_tools.strip_tags(multiline) == (
        "First line Indented text with spaces Last line"
    )
    assert html_tools.strip_tags(multiline, preserve_whitespace=True) == multiline
    assert html_tools.strip_tags(
        f"<p>{multiline}</p><script>discard()</script>", preserve_whitespace=True
    ) == multiline
    assert html_tools.strip_tags(None, preserve_whitespace=True) is None


def test_timed_config_disabled(monkeypatch, capsys):
    monkeypatch.setattr(diagnostics, "CONFIG", SimpleNamespace(DEBUG_TRACING=False))

    @diagnostics.timed
    def sample(value):
        return value + 1

    assert sample(2) == 3
    assert capsys.readouterr().out == ""


def test_timed_config_enabled(monkeypatch, capsys):
    monkeypatch.setattr(diagnostics, "CONFIG", SimpleNamespace(DEBUG_TRACING=True))

    @diagnostics.timed
    def sample(value):
        return value + 1

    assert sample(2) == 3

    output = capsys.readouterr().out
    assert "[timing]" in output
    assert "sample" in output
    assert "ms" in output


def test_timed_parameterized_preserves_metadata(capsys):
    @diagnostics.timed(enabled=True, label="custom-timer")
    def named_function():
        """Timer metadata should survive decoration."""
        return "done"

    assert named_function() == "done"
    assert named_function.__name__ == "named_function"
    assert named_function.__doc__ == "Timer metadata should survive decoration."

    output = capsys.readouterr().out
    assert "[timing] custom-timer:" in output


def _timed_profile_helper(value):
    return sum(i * i for i in range(value))


def test_timed_profiles_project_calls(capsys):
    @diagnostics.timed(enabled=True, profile=True, label="profiled", limit=20)
    def profiled():
        return _timed_profile_helper(5)

    assert profiled() == 30

    output = capsys.readouterr().out
    assert "[timing] profiled:" in output
    assert (
        "[timing] project calls by cumulative time "
        "(includes child/dependency calls) (limit=20)"
    ) in output
    assert "[timing] raw calls by cumulative time" not in output
    assert "[timing] cum_ms  self_ms  calls  function" in output
    assert "_timed_profile_helper" in output


def test_timed_project_filter_excludes_local_dependency_paths():
    project_file = diagnostics.PROJECT_ROOT / "lagniappe" / "web" / "auth.py"
    dependency_file = (
        diagnostics.PROJECT_ROOT
        / "venv"
        / "lib"
        / "python3.15"
        / "site-packages"
        / "google"
        / "api_core"
        / "retry.py"
    )

    assert (
        diagnostics._profile_location(str(project_file), 59, "wrapped", True)
        == "lagniappe/web/auth.py:59 wrapped"
    )
    assert (
        diagnostics._profile_location(str(dependency_file), 287, "retry", True) is None
    )
    assert "venv/lib" in diagnostics._profile_location(
        str(dependency_file), 287, "retry", False
    )


def test_timed_profile_rows_use_total_calls(monkeypatch):
    project_file = diagnostics.PROJECT_ROOT / "lagniappe" / "demo.py"
    stats = {
        (str(project_file), 7, "recursive"): (1, 2, 0.003, 0.010, {}),
    }

    monkeypatch.setattr(
        diagnostics.pstats,
        "Stats",
        lambda _profiler: SimpleNamespace(stats=stats),
    )

    rows = diagnostics._profile_rows(object(), limit=10, min_ms=0, project_only=True)

    assert rows == [
        {
            "cum_ms": 10.0,
            "self_ms": 3.0,
            "calls": "2",
            "location": "lagniappe/demo.py:7 recursive",
        }
    ]


def test_timed_prints_when_wrapped_function_raises(capsys):
    @diagnostics.timed(enabled=True, label="explode")
    def explode():
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        explode()

    output = capsys.readouterr().out
    assert "[timing] explode:" in output


def test_timed_prints_request_label_without_entity_trace(monkeypatch, capsys):
    app = Flask(__name__)
    monkeypatch.setattr(diagnostics, "CONFIG", SimpleNamespace(DEBUG_TRACING=True))

    with app.test_request_context("/categories/demo?cursor=abc", method="GET"):
        g.entity_loads = [
            {
                "operation": "load",
                "primary": [],
                "secondary": ["models:Task Model"],
                "related": [],
                "first_batch_keys": 1,
                "related_batch_keys": 0,
                "first_batch_calls": 1,
                "related_batch_calls": 0,
                "db_reads": 1,
            },
        ]

        @diagnostics.timed(label="route-timer")
        def route():
            return "ok"

        assert route() == "ok"

    output = capsys.readouterr().out
    assert "[timing] GET /categories/demo?cursor=abc route-timer:" in output
    assert "[entity-loads]" not in output


def test_short_hash_and_uuid(monkeypatch):
    """Test hash and uuid utility functions."""
    assert identifiers.short_hash("test") == "9f86d081884c"

    monkeypatch.setattr(
        identifiers.uuid,
        "uuid4",
        lambda: UUID("12345678-abcd-4abc-8abc-1234567890ab"),
    )
    assert identifiers.short_uuid() == "12345678"


def test_sort_tasks():
    """Test ordering.sort_tasks sorts by due_date then modified."""
    from unittest.mock import MagicMock
    from datetime import datetime

    d1 = datetime(2025, 1, 1)
    d2 = datetime(2025, 1, 2)
    m1 = datetime(2025, 1, 10)
    m2 = datetime(2025, 1, 11)

    t1 = MagicMock(due_date=d1, modified=m1)
    t2 = MagicMock(due_date=d2, modified=m1)
    t3 = MagicMock(due_date=None, modified=m1)
    t4 = MagicMock(due_date=None, modified=m2)

    # Expected order: t1 (earliest due), t2 (later due), t4 (no due, latest modified), t3 (no due, older modified)
    tasks = [t3, t1, t4, t2]
    sorted_tasks = ordering.sort_tasks(tasks)
    assert sorted_tasks == [t1, t2, t4, t3]


def test_database_filter_requires_rejects_invalid_hashes_type():
    assert Filter().requires(Restriction.UNRESTRICTED).build() is None

    with pytest.raises(
        TypeError,
        match="hashes must be Restriction.UNRESTRICTED or a list",
    ):
        Filter().requires("models")

    with pytest.raises(
        TypeError,
        match="hashes must be Restriction.UNRESTRICTED or a list",
    ):
        Filter().requires(False)
    with pytest.raises(
        TypeError,
        match="hashes must be Restriction.UNRESTRICTED or a list",
    ):
        Filter().requires(None)


def test_sentry_filter_drops_only_expected_ai_document_page_limit():
    from lagniappe.core.exceptions.request import filter_sentry_event

    expected = {
        "exception": {
            "values": [
                {
                    "type": "ClientError",
                    "value": (
                        "The document contains 1203 pages which exceeds the "
                        "supported page limit of 1000."
                    ),
                }
            ]
        }
    }
    unrelated = {
        "exception": {
            "values": [
                {
                    "type": "ClientError",
                    "value": "A different provider request was invalid.",
                }
            ]
        },
        "user": {"email": "private@example.test"},
    }

    assert filter_sentry_event(expected, {}) is None
    filtered = filter_sentry_event(unrelated, {})
    assert filtered is not None
    assert "user" not in filtered


def test_streamed_sentry_spans_keep_timing_and_route_without_request_or_ai_content():
    from lagniappe.core.exceptions.request import sanitize_sentry_span

    span = {
        "trace_id": "trace", "span_id": "span", "is_segment": True,
        "status": "ok", "start_timestamp": 1.0, "end_timestamp": 1.5,
        "name": "GET /files/private-name?code=private-code",
        "attributes": {
            "sentry.op": "http.server", "http.route": "/files/<key>",
            "http.response.status_code": 200, "gen_ai.usage.input_tokens": 12,
            "url.full": "https://example.test/files/private-name",
            "http.request.header.authorization": ["Bearer private-token"],
            "gen_ai.input.messages": ["private prompt"],
        },
    }
    safe = sanitize_sentry_span(span, {})
    assert safe["name"] == "/files/<key>"
    assert safe["end_timestamp"] == 1.5 and safe["trace_id"] == "trace"
    assert safe["attributes"] == {
        "sentry.op": "http.server", "http.route": "/files/<key>",
        "http.response.status_code": 200, "gen_ai.usage.input_tokens": 12,
    }
    span["attributes"] = {"sentry.op": "db.query"}
    assert sanitize_sentry_span(span, {})["name"] == "db.query"


@pytest.mark.unit
def test_extract_entity_from_traceback_formats_entity_and_handles_repr_error(monkeypatch):
    from lagniappe.core.exceptions import frames as frames_module

    class DummyEntity:
        def __init__(self, name):
            self.db = {"name": name}

    def raise_with_entity(entity):
        raise RuntimeError("boom")

    try:
        raise_with_entity(DummyEntity("Sample"))
    except RuntimeError as exc:
        formatted = frames_module.extract_entity_from_traceback(exc.__traceback__)
    assert formatted is not None
    assert "<DummyEntity>" in formatted
    assert "Sample" in formatted

    # Classes/functions/modules in SKIP_TYPES are ignored.
    try:
        raise_with_entity(DummyEntity)
    except RuntimeError as exc:
        assert frames_module.extract_entity_from_traceback(exc.__traceback__) is None

    # Broken reprs / Jinja Undefined errors never crash debug extraction.
    monkeypatch.setattr(
        frames_module,
        "safe_repr",
        lambda _value: (_ for _ in ()).throw(RuntimeError("repr failed")),
    )
    try:
        raise_with_entity(DummyEntity("Broken"))
    except RuntimeError as exc:
        fallback = frames_module.extract_entity_from_traceback(exc.__traceback__)
    assert fallback == "<Unable to repr: DummyEntity>"
