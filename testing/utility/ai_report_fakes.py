"""Shared AI-report characterization helpers and lightweight fakes."""

import json
from types import SimpleNamespace

from lagniappe.core.entities import entity as entity_module
from lagniappe.core.definitions import MutationIntent
from lagniappe.core.tools.ai.reporting.execution import runner as report_runner
from testing.utility.test_entities import TestEntities


def _attach_report_process(report):
    report.db = {}
    report.key = FakeKey(report.urlsafe_key)
    report.mutation_intents = []
    report.available = True
    class Process:
        def begin_execution(self, result=None):
            report.status = "running"
            report.pending = True
            report.error = None
            if result is not None:
                report.result = result

        def complete_execution(self, result):
            report.status = "complete"
            report.pending = False
            report.error = None
            report.result = result

        def fail(self, message, result=None):
            report.status = "failed"
            report.pending = False
            report.error = message
            if result is not None:
                report.result = result

    report.properties = SimpleNamespace(process=Process())
    return report


def _with_validator(generate):
    def wrapped(prompt, *, validator=None, validation_retries=0):
        result = generate(prompt)
        return validator(result) if validator else result

    return wrapped


class FakeKey:
    def __init__(self, name):
        self.name = name

    def to_legacy_urlsafe(self):
        return self.name.encode("utf-8")

    def __hash__(self):
        return hash(self.name)

    def __eq__(self, other):
        return getattr(other, "name", other) == self.name


def _patch_fake_keys(monkeypatch):
    from contextlib import nullcontext
    from lagniappe.core.tools.cache import documents
    from lagniappe.core.tools.ai.reporting.execution.actions import documents as document_actions

    monkeypatch.setattr(documents, "document_write_lock", lambda *_: nullcontext())
    monkeypatch.setattr(document_actions, "document_write_lock", lambda *_: nullcontext())
    monkeypatch.setattr(documents, "current_document_state", lambda _id, *, seed, **_kwargs: {**seed, "updates": []})
    monkeypatch.setattr(documents, "publish_document_checkpoint", lambda *_args, **_kwargs: None)
    counter = {"value": 0}

    def create_key(kind, parent=None):
        counter["value"] += 1
        return FakeKey(f"{kind}-{counter['value']}")

    monkeypatch.setattr(entity_module.database_utility, "create_key", create_key)
    monkeypatch.setattr(entity_module.database_utility, "create_keys", lambda kind, parent, count: [create_key(kind, parent) for _ in range(count)])
    datastore_key = entity_module.database_get.datastore_key
    monkeypatch.setattr(entity_module.database_get, "datastore_key", lambda value: value if isinstance(value, FakeKey) else datastore_key(value))
    get_entity = entity_module.database_get.entity
    monkeypatch.setattr(entity_module.database_get, "entity", lambda value: None if isinstance(value, FakeKey) else get_entity(value))
    get_entities = entity_module.database_get.entities

    def fake_entities(*keys):
        real_keys = []
        for key in keys:
            if isinstance(key, (list, set)):
                real_keys.extend(item for item in key if item and not isinstance(item, FakeKey))
            elif key and not isinstance(key, FakeKey):
                real_keys.append(key)
        return get_entities(*real_keys) if real_keys else []

    monkeypatch.setattr(entity_module.database_get, "entities", fake_entities)
    monkeypatch.setattr(
        entity_module.database_get,
        "urlsafe_key",
        lambda key: getattr(key, "name", str(key)),
    )
    monkeypatch.setattr(
        "lagniappe.core.properties.common_entity.cache.check_hash",
        lambda value, **kwargs: False,
    )
    monkeypatch.setattr(
        "lagniappe.core.entities.page.database_get.page_tasks",
        lambda page: [],
    )
    monkeypatch.setattr(
        report_runner.Entities.CATEGORY,
        "get_uncategorized_pages",
        lambda: TestEntities.get(
            "CATEGORY",
            {"name": "Uncategorized Pages", "hash": "uncategorized"},
        ),
    )


def _test_file(name="scan.pdf", mimetype="application/pdf"):
    file = TestEntities.get(
        "FILE",
        {
            "name": name.rsplit(".", 1)[0],
            "filename": name,
            "mimetype": mimetype,
            "hash": name.replace(".", "-"),
            "assets": {"file": {"type": "file", "path": name}},
        },
    )
    file.filename = name
    file.mimetype = mimetype
    return file


def _patch_task_file_add(monkeypatch):
    def add_task_file(field, attached_file):
        current = list(getattr(field, "_value", []) or [])
        if attached_file not in current:
            current.insert(0, attached_file)
        field._value = current
        field.entity.db[field.id] = [item.key for item in current]

        if field.entity.entity_kind == "task_history":
            return True
        attached_file.task = field.entity

        field.entity.add_mutation_intents(
            MutationIntent.patch(
                attached_file,
                "task",
                "requires",
                property_updates=("requires", "modified"),
                reason="task-file-mirror",
            )
        )
        return True

    monkeypatch.setattr(
        "lagniappe.core.properties.task_related.TaskFiles.add",
        add_task_file,
    )


def _fetch_one_from(entities):
    def fetch_one(identifier, *, request):
        if hasattr(identifier, "db"):
            return identifier
        return entities.get(identifier)

    return fetch_one


def _fetch_from(entities):
    fetch_one = _fetch_one_from(entities)

    def fetch(*identifiers, request):
        return [
            entity for identifier in identifiers
            if (entity := fetch_one(identifier, request=request)) is not None
        ]

    return fetch


def _test_user(hash_value):
    return TestEntities.get(
        "USER",
        {
            "name": "Owner",
            "hash": hash_value,
            "owner": True,
            "page": {"name": "Owner Page", "hash": f"{hash_value}-page"},
        },
    )


def _permissioned_user(hash_value, permissions):
    return TestEntities.get(
        "USER",
        {
            "name": "Permissioned User",
            "hash": hash_value,
            "permissions": permissions,
            "page": {"name": "Permissioned Page", "hash": f"{hash_value}-page"},
        },
    )


def _prompt_context(prompt, label):
    for block in prompt.context_blocks:
        if block["label"] == label:
            return block["value"]
    raise AssertionError(f"Missing prompt context block: {label}")


def _prompt_context_json(prompt, label):
    value = _prompt_context(prompt, label).strip()
    if value.startswith("```") and value.endswith("```"):
        value = value.split("\n", 1)[1].rsplit("\n", 1)[0]
    return json.loads(value)


def _response_action_schemas(prompt):
    variants = prompt.response_schema["properties"]["actions"]["items"]["anyOf"]
    return {
        variant["properties"]["type"]["enum"][0]: variant
        for variant in variants
    }


def _assert_repair_prompt_contract(prompt, *, invalid_proposal, allowed_actions):
    assert prompt.allowed_actions == tuple(allowed_actions)
    assert prompt.output_format["type"] == "JSON"
    assert _prompt_context(prompt, "Validation Error").strip()
    assert _prompt_context_json(prompt, "Allowed Actions") == list(allowed_actions)
    assert _prompt_context_json(prompt, "Invalid Proposal Json") == invalid_proposal
    assert prompt.response_schema["required"] == [
        "summary",
        "confidence",
        "issues",
        "actions",
    ]
    assert tuple(_response_action_schemas(prompt)) == tuple(allowed_actions)
    assert prompt.audit()["duplicate_headings"] == []

def _recovery_store(monkeypatch, *initial):
    stored = {entity.urlsafe_key: entity for entity in initial}
    saves = []

    def save(*entities):
        saves.append(tuple(entities))
        for entity in entities:
            if getattr(entity, "entity_kind", None) != "report":
                stored[entity.urlsafe_key] = entity

    def fetch_one(identifier, *, request):
        if hasattr(identifier, "db"):
            return identifier
        return stored.get(identifier)

    monkeypatch.setattr(report_runner.Entities, "save", save)
    monkeypatch.setattr(report_runner.Entities, "fetch_one", fetch_one)
    monkeypatch.setattr(report_runner.Entities, "fetch", _fetch_from(stored))
    return stored, saves


__all__ = (
    "FakeKey",
    "_assert_repair_prompt_contract",
    "_attach_report_process",
    "_fetch_from",
    "_fetch_one_from",
    "_patch_fake_keys",
    "_patch_task_file_add",
    "_permissioned_user",
    "_prompt_context",
    "_prompt_context_json",
    "_recovery_store",
    "_response_action_schemas",
    "_test_file",
    "_test_user",
    "_with_validator",
)
