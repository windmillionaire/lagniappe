"""Unit tests for fresh-install starter templates, Owner AI setup, and thinking escalation."""

from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace

from google.cloud.datastore import Entity as DatastoreEntity, Key
from google.genai import types
import pytest

from config.form_schema import normalize_form_schema
from lagniappe import CONFIG
from lagniappe.core.definitions import AI
from lagniappe.core.entities import Entities
from lagniappe.core.tools.ai import core as ai_core
from lagniappe.core.tools.ai import planner as ai_planner
from lagniappe.core.tools.ai.prompt import Prompt
from lagniappe.core.tools.database import core as database_core
from lagniappe.core.tools.database.get import urlsafe_key
from lagniappe.core.tools.site import starter_templates

pytestmark = pytest.mark.unit


class _FakeDatastore:
    """Minimal in-memory Datastore supporting transactions, keys, get, put, and delete."""

    def __init__(self) -> None:
        self.rows: dict[Key, DatastoreEntity] = {}
        self._next_id = 100

    def key(self, kind: str, identifier: int | str | None = None, *, parent: Key | None = None) -> Key:
        if identifier is None:
            return Key(kind, project="test-project", parent=parent)
        return Key(kind, identifier, project="test-project", parent=parent)

    def allocate_ids(self, partial: Key, count: int) -> list[Key]:
        allocated = []
        for _ in range(count):
            self._next_id += 1
            allocated.append(
                Key(
                    partial.kind,
                    self._next_id,
                    project="test-project",
                    parent=partial.parent,
                )
            )
        return allocated

    def entity(self, key: Key) -> DatastoreEntity:
        return DatastoreEntity(key)

    def get(self, key: Key) -> DatastoreEntity | None:
        return self.rows.get(key)

    def put(self, entity: DatastoreEntity) -> None:
        self.rows[entity.key] = entity

    def delete(self, key: Key) -> None:
        self.rows.pop(key, None)

    def transaction(self):
        return nullcontext()


def _install_fake_store(monkeypatch):
    store = _FakeDatastore()
    saved_entities: list[object] = []

    def fake_key(identifier: str) -> Key:
        return store.key("site", identifier)

    def fake_starter_marker() -> DatastoreEntity | None:
        return store.get(fake_key(starter_templates.STARTER_MARKER_ID))

    def fake_save(*entities):
        for entity in entities:
            if getattr(entity, "key", None) is None:
                parent = getattr(entity, "project", None)
                parent_key = getattr(parent, "key", None) if parent is not None else None
                kind = "models" if entity.kind in {"category", "project", "model", "form"} else "automations"
                entity.db.key = store.allocate_ids(store.key(kind, parent=parent_key), 1)[0]
                entity._key = entity.db.key
            store.put(entity.db)
            saved_entities.append(entity)
            for intent in getattr(entity, "_mutation_intents", []) or []:
                target = getattr(intent, "entity", None)
                if target is not None and target not in saved_entities:
                    if getattr(target, "key", None) is None:
                        parent = getattr(target, "project", None)
                        parent_key = getattr(parent, "key", None) if parent is not None else None
                        target.db.key = store.allocate_ids(
                            store.key("models", parent=parent_key), 1
                        )[0]
                        target._key = target.db.key
                    store.put(target.db)
                    saved_entities.append(target)

    def fake_fetch(*keys, request=None):
        results = []
        for k in keys:
            for entity in saved_entities:
                if getattr(entity, "key", None) == k:
                    results.append(entity)
                    break
        return results

    def fake_fetch_one(identifier, request=None):
        if not identifier:
            return None
        for entity in saved_entities:
            if getattr(entity, "key", None) is not None and urlsafe_key(entity.key) == identifier:
                return entity
        return None

    monkeypatch.setattr(database_core.DataServices, "datastore", property(lambda self: store))
    monkeypatch.setattr(starter_templates, "DATA", SimpleNamespace(datastore=store))
    monkeypatch.setattr(starter_templates.site_database, "key", fake_key)
    monkeypatch.setattr(starter_templates.site_database, "starter_templates", fake_starter_marker)
    monkeypatch.setattr(Entities, "save", fake_save)
    monkeypatch.setattr(Entities, "touch", lambda *a, **k: None)
    monkeypatch.setattr(Entities, "fetch", fake_fetch)
    monkeypatch.setattr(Entities, "fetch_one", fake_fetch_one)
    return store, saved_entities


def test_starter_catalog_schemas_roundtrip_cleanly():
    for category_spec in starter_templates.STARTER_CATEGORIES:
        schema = category_spec["form"]["schema"]
        assert normalize_form_schema(schema, form_type="page") == schema
    for project_spec in starter_templates.STARTER_PROJECTS:
        for model_spec in project_spec["model_tasks"]:
            if form_spec := model_spec.get("form"):
                schema = form_spec["schema"]
                assert normalize_form_schema(schema, form_type="task") == schema


def test_seed_fresh_install_starters_creates_templates_once_and_respects_testing_guard(monkeypatch):
    store, saved = _install_fake_store(monkeypatch)
    monkeypatch.setattr(CONFIG, "ENV", CONFIG.ENV)  # keep testing env

    # Under CONFIG.testing, default call is skipped so ordinary suites see an empty workspace.
    assert starter_templates.seed_fresh_install_starters() is False
    assert saved == []

    # Forced fresh seed creates Movies, Vehicles, Vehicle Maintenance, and Housecleaning.
    assert starter_templates.seed_fresh_install_starters(force=True) is True
    categories = [e for e in saved if isinstance(e, Entities.CATEGORY)]
    projects = [e for e in saved if isinstance(e, Entities.PROJECT)]
    models = [e for e in saved if isinstance(e, Entities.MODEL_TASK)]
    forms = [e for e in saved if isinstance(e, Entities.FORM)]

    assert [c.name for c in categories] == ["Movies", "Vehicles"]
    assert all(c.form is not None for c in categories)
    assert [p.name for p in projects] == ["Vehicle Maintenance", "Housecleaning"]
    assert len(models) == 8
    assert len(forms) == 8  # 2 page forms + 4 vehicle task forms + 2 housecleaning task forms
    assert all(not getattr(e, "ai_generated", False) for e in (*categories, *projects))

    # Re-running is a no-op (idempotent even if a user later deletes a starter).
    count_before = len(saved)
    assert starter_templates.seed_fresh_install_starters(force=True) is False
    assert len(saved) == count_before

    marker = store.get(store.key("site", starter_templates.STARTER_MARKER_ID))
    assert marker is not None
    assert marker["status"] == "seeded"
    assert marker["owner_seeded"] is False
    assert marker["welcome_dismissed"] is False
    assert [entry["slug"] for entry in marker["entities"]] == [
        "movies",
        "vehicles",
        "vehicle-maintenance",
        "housecleaning",
    ]


def test_owner_starter_setup_creates_automation_once_when_ai_enabled(monkeypatch):
    store, saved = _install_fake_store(monkeypatch)
    owner = SimpleNamespace(
        is_owner=True,
        key=store.key("users", "owner-1"),
        access=lambda level: level in {AI.ASK, AI.CREATE},
    )
    non_owner = SimpleNamespace(
        is_owner=False,
        key=store.key("users", "user-2"),
        access=lambda level: True,
    )

    # Without a fresh-install marker (e.g., upgraded existing site), never seeds an Automation.
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    assert starter_templates.ensure_owner_starter_setup(owner, force=True) is False

    # Seed fresh install first.
    assert starter_templates.seed_fresh_install_starters(force=True) is True

    # Non-owner never triggers Owner setup.
    assert starter_templates.ensure_owner_starter_setup(non_owner, force=True) is False

    # Owner first login with AI enabled creates the manual text-only Automation once.
    assert starter_templates.ensure_owner_starter_setup(owner, force=True) is True
    automations = [e for e in saved if isinstance(e, Entities.AUTOMATION)]
    assert len(automations) == 1
    auto = automations[0]
    assert auto.name == starter_templates.STARTER_AUTOMATION_NAME
    assert auto.trigger == "manual"
    assert auto.execution_mode == "review"
    assert auto.input_types == ["text"]
    assert auto.text_placeholder == starter_templates.STARTER_AUTOMATION_PLACEHOLDER
    assert auto.delivery == {"notify": True, "email_self": False, "skip_if_empty": False}

    # Subsequent login never duplicates it.
    assert starter_templates.ensure_owner_starter_setup(owner, force=True) is False
    assert len([e for e in saved if isinstance(e, Entities.AUTOMATION)]) == 1


def test_owner_starter_setup_skips_automation_when_ai_disabled(monkeypatch):
    store, saved = _install_fake_store(monkeypatch)
    owner = SimpleNamespace(
        is_owner=True,
        key=store.key("users", "owner-1"),
        access=lambda level: False,
    )
    assert starter_templates.seed_fresh_install_starters(force=True) is True
    monkeypatch.setattr(CONFIG, "AI_ENABLED", False)

    assert starter_templates.ensure_owner_starter_setup(owner, force=True) is False
    assert [e for e in saved if isinstance(e, Entities.AUTOMATION)] == []
    marker = store.get(store.key("site", starter_templates.STARTER_MARKER_ID))
    assert marker is not None and marker["owner_seeded"] is True


def test_starter_welcome_context_filters_deleted_entities_and_dismisses(monkeypatch):
    store, saved = _install_fake_store(monkeypatch)
    owner = SimpleNamespace(
        is_owner=True,
        key=store.key("users", "owner-1"),
        access=lambda level: level in {AI.ASK, AI.CREATE},
    )
    non_owner = SimpleNamespace(is_owner=False, access=lambda level: True)

    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    starter_templates.seed_fresh_install_starters(force=True)
    starter_templates.ensure_owner_starter_setup(owner, force=True)

    # Stub Entity.url so we stay offline without a Flask request context.
    monkeypatch.setattr(Entities.CATEGORY, "url", property(lambda self: f"/categories/{self.urlsafe_key}"))
    monkeypatch.setattr(Entities.PROJECT, "url", property(lambda self: f"/projects/{self.urlsafe_key}"))

    assert starter_templates.starter_welcome_context(non_owner) is None

    ctx = starter_templates.starter_welcome_context(owner)
    assert ctx is not None
    assert [link["slug"] for link in ctx["links"]] == [
        "movies",
        "vehicles",
        "vehicle-maintenance",
        "housecleaning",
    ]
    assert ctx["ai_enabled"] is True
    assert len(ctx["plan_suggestions"]) == 3
    assert ctx["automation_key"] is not None
    assert ctx["automation_name"] == starter_templates.STARTER_AUTOMATION_NAME

    # Deleting Movies removes it from both links and AI suggestions cleanly.
    movies = next(e for e in saved if isinstance(e, Entities.CATEGORY) and e.name == "Movies")
    saved.remove(movies)
    ctx_after_delete = starter_templates.starter_welcome_context(owner)
    assert ctx_after_delete is not None
    assert [link["slug"] for link in ctx_after_delete["links"]] == [
        "vehicles",
        "vehicle-maintenance",
        "housecleaning",
    ]
    assert len(ctx_after_delete["plan_suggestions"]) == 2

    # Disabling AI removes plan suggestions and automation shortcut while keeping links.
    monkeypatch.setattr(CONFIG, "AI_ENABLED", False)
    ctx_no_ai = starter_templates.starter_welcome_context(owner)
    assert ctx_no_ai is not None
    assert ctx_no_ai["ai_enabled"] is False
    assert ctx_no_ai["plan_suggestions"] == []
    assert ctx_no_ai["automation_key"] is None

    # Non-owner cannot dismiss; Owner dismissal hides welcome permanently and bumps home fingerprint.
    home_fp_before = store.get(store.key("site", "home"))["fingerprint"]
    assert starter_templates.dismiss_starter_welcome(non_owner) is False
    assert starter_templates.dismiss_starter_welcome(owner) is True
    assert store.get(store.key("site", "home"))["fingerprint"] != home_fp_before
    assert starter_templates.starter_welcome_context(owner) is None


def test_thinking_escalation_trigger_predicate():
    # Read-only tools stay LOW
    assert not ai_core._function_calls_require_thinking_escalation(
        [SimpleNamespace(name="search_entities", args={"query": "oil"})]
    )
    assert not ai_core._function_calls_require_thinking_escalation(
        [SimpleNamespace(name="get_guidelines", args={"task": "report_actions", "actions": ["create_note"]})]
    )
    # Design, schema, and structural action guidelines escalate
    assert ai_core._function_calls_require_thinking_escalation(
        [SimpleNamespace(name="get_guidelines", args={"task": "workspace_design"})]
    )
    assert ai_core._function_calls_require_thinking_escalation(
        [SimpleNamespace(name="get_guidelines", args={"task": "schema_evolution"})]
    )
    assert ai_core._function_calls_require_thinking_escalation(
        [SimpleNamespace(name="get_guidelines", args={"task": "report_actions", "actions": ["create_form", "create_category"]})]
    )
    assert ai_core._function_calls_require_thinking_escalation(
        [SimpleNamespace(name="get_guidelines", args={"task": "report_actions", "actions": ["create_artifact"]})]
    )
    # Multi-bundle tasks=[...] calls also escalate when relevant.
    assert not ai_core._function_calls_require_thinking_escalation(
        [SimpleNamespace(name="get_guidelines", args={"tasks": ["filing", "report_actions"], "actions": ["create_note"]})]
    )
    assert ai_core._function_calls_require_thinking_escalation(
        [SimpleNamespace(name="get_guidelines", args={"tasks": ["workspace_design", "report_actions"], "actions": ["create_page"]})]
    )
    assert ai_core._function_calls_require_thinking_escalation(
        [SimpleNamespace(name="get_guidelines", args={"tasks": ["filing", "report_actions"], "actions": ["create_category"]})]
    )


def test_tool_loop_escalates_thinking_on_workspace_design_and_validation_repair(monkeypatch):
    def _resp(*, text: str | None = None, function_calls=None):
        content = types.Content(role="model", parts=[types.Part.from_text(text=text or "")])
        return SimpleNamespace(
            function_calls=function_calls,
            candidates=[SimpleNamespace(content=content)],
            text=text,
            usage_metadata=None,
        )

    # Case 1: workspace_design guideline call clears LOW thinking_config on subsequent turns.
    seen_configs: list[types.GenerateContentConfig] = []
    responses = iter(
        [
            _resp(text='{"summary": "Ready", "actions": [], "issues": [], "confidence": 0.9, "file_usage": []}'),
        ]
    )

    def fake_request_text(self, stage, *, model, contents, config):
        seen_configs.append(config)
        return next(responses)

    monkeypatch.setattr(ai_core.GenAI, "_request_text", fake_request_text)
    monkeypatch.setattr(
        ai_core,
        "execute_function_calls",
        lambda calls, user, **kwargs: (
            [types.Part.from_function_response(name="get_guidelines", response={"ok": True})],
            [],
        ),
    )

    prompt = Prompt("Plan workspace", user=SimpleNamespace(), type="ai report")
    prompt.set_output_format("JSON")
    prompt.set_thinking_level("LOW")
    initial_config = types.GenerateContentConfig(
        thinking_config=types.ThinkingConfig(thinking_level="LOW"),
    )
    initial_resp = _resp(
        function_calls=[SimpleNamespace(name="get_guidelines", args={"task": "workspace_design"})]
    )

    result = ai_core.GenAI()._tool_loop(
        initial_resp,
        [],
        initial_config,
        prompt,
        "JSON",
        model="gemini-3.7-flash",
    )
    assert result["summary"] == "Ready"
    assert len(seen_configs) == 1
    assert seen_configs[0].thinking_config is None

    # Case 2: Read-only search_entities stays LOW, then validation_repair clears LOW.
    seen_configs.clear()
    repair_responses = iter(
        [
            _resp(text='{"bad": true}'),
            _resp(text='{"summary": "Fixed"}'),
        ]
    )
    monkeypatch.setattr(
        ai_core.GenAI,
        "_request_text",
        lambda self, stage, *, model, contents, config: (
            seen_configs.append(config),
            next(repair_responses),
        )[1],
    )
    attempts = 0

    def validator(payload):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ai_core.exceptions.AIException("Missing summary")
        return payload

    read_only_resp = _resp(
        function_calls=[SimpleNamespace(name="search_entities", args={"query": "movies"})]
    )
    repaired = ai_core.GenAI()._tool_loop(
        read_only_resp,
        [],
        initial_config,
        prompt,
        "JSON",
        model="gemini-3.7-flash",
        validator=validator,
        validation_retries=1,
    )
    assert repaired == {"summary": "Fixed"}
    assert len(seen_configs) == 2
    assert seen_configs[0].thinking_config is not None
    assert seen_configs[1].thinking_config is None


def test_planner_prompt_references_workspace_design_when_user_can_create(monkeypatch):
    user = SimpleNamespace(
        access=lambda level: level in {AI.ASK, AI.CREATE},
        has_permission=lambda *a, **k: True,
        key=Key("users", "owner", project="test-project"),
        hash="ownerhash123",
        name="Owner",
        page=SimpleNamespace(
            key=Key("instances", "owner-page", project="test-project"),
            hash="pagehash1234",
            name="Owner",
        ),
        properties=SimpleNamespace(restrictions=SimpleNamespace(category_edit_restrictions=True)),
        is_admin=True,
        is_owner=True,
    )
    monkeypatch.setattr(ai_planner, "allowed_report_actions", lambda u: ("create_category", "create_project", "create_form"))
    monkeypatch.setattr(ai_planner, "report_action_permission_context", lambda u, a: {})
    monkeypatch.setattr(ai_planner, "personal_page_reference", lambda u: {"hash": "hash:pagehash1234"})
    monkeypatch.setattr(ai_planner.dates, "user_today", lambda u: SimpleNamespace(date=lambda: SimpleNamespace(isoformat=lambda: "2026-11-30")))

    report = SimpleNamespace(
        instructions="Set up a way to track my recipes",
        db={},
        input_files=[],
        proposal=None,
        file_usage=[],
    )
    prompt = ai_planner.report_prompt(report, user)
    rendered = prompt.build()
    assert "workspace_design" in rendered
    assert prompt.thinking_level == "LOW"


def test_bump_fingerprint_matches_site_fingerprint_keys(monkeypatch):
    from lagniappe.core.tools.database import site as site_database
    from lagniappe.core.tools.database import utility as database_utility

    store = _FakeDatastore()
    monkeypatch.setattr(database_core.DATA, "_datastore_client", store)
    # Confirm site_database.bump_fingerprint writes the exact same key that
    # database_utility.site_fingerprint_keys("/") reads, even when KINDS.site
    # is prefixed (e.g. "test-site" during E2E runs), without pre-reading Datastore.
    expected_key = database_utility.site_fingerprint_keys(("/",))["/"]
    get_calls = 0
    original_get = store.get

    def tracked_get(key):
        nonlocal get_calls
        get_calls += 1
        return original_get(key)

    monkeypatch.setattr(store, "get", tracked_get)
    first = site_database.bump_fingerprint("home")
    assert get_calls == 0
    row = original_get(expected_key)
    assert row is not None
    assert row["fingerprint"] == first
    second = site_database.bump_fingerprint("home")
    assert get_calls == 0
    assert second != first
    assert original_get(expected_key)["fingerprint"] == second
