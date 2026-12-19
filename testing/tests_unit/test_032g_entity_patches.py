"""Cohesive patches validate selected changes and preserve omitted fields."""
from copy import deepcopy
from datetime import datetime, UTC
import json
from types import SimpleNamespace

from google.cloud.datastore import Key, Entity as DatastoreEntity
import pytest

from lagniappe.core.entities import Entities
from lagniappe.core.exceptions import MutationConflict, ValidationError
from lagniappe.core.tools.database import utility as database_utility
from lagniappe.core.tools.entity_patches import prepare_patch
from lagniappe.core.tools.ai.reporting.entity_updates import (
    execute_update_action, prepare_update_action, review_update_action,
)
from testing.utility.ai_report_fakes import _test_user, _permissioned_user

pytestmark = pytest.mark.unit


def entity(kind, name):
    row = DatastoreEntity(key=Key("activity", name, project="test-project"))
    row["name"] = name
    row["hash"] = name
    result = getattr(Entities, kind)(row)
    result.kind = result.entity_kind
    result.name = name
    return result


def case():
    actor = _test_user("patch-owner")
    page = entity("PAGE", "page")
    form = entity("FORM", "old-form")
    form.form_type = "task"
    form.schema = [{"id": "answer", "type": "input", "input": "text", "title": "Answer"}, {"id": "kept", "type": "input", "input": "text", "title": "Keep"}]
    task = entity("TASK", "task")
    task.page = page
    task.form = form
    task.description = "Long original description"
    task.submission = {"answer": "old answer", "kept": "preserve me"}
    task.due_date = datetime(2026, 10, 1, tzinfo=UTC)
    task.db["history"] = True
    task.db["scheduled_uncomplete_token"] = "keep-token"
    return actor, task, form, page


@pytest.mark.parametrize("view", ["default", "edit"])
def test_bulk_detail_reads_match_single_records_and_hide_inaccessible_slots(monkeypatch, view):
    from lagniappe.core.tools.ai import functions, references
    from lagniappe.core.tools.database import get as database_get

    actor, task, form, page = case()
    task.db["hash"], form.db["hash"] = "task00000001", "form00000001"
    hidden = entity("FORM", "private00001")
    monkeypatch.setattr(hidden, "allowed", lambda *_args, **_kwargs: False)
    for kind in ("page", "task", "form"):
        monkeypatch.setattr(f"lagniappe.core.entities.{kind}.url_for", lambda endpoint, **kw: f"/{endpoint}/{kw['key']}")
    records = {record.key: record for record in (task, form, hidden, page)}
    lookup = {record.hash: {"id": record.urlsafe_key} for record in records.values()}
    monkeypatch.setattr(references.cache, "get_details_by_hash", lambda hashes: {h: lookup[h] for h in hashes if h in lookup})
    loads = []

    def fetch_keys(keys):
        if keys:
            loads.append(list(keys))
        return [records[key] for key in reversed(keys) if key in records]

    monkeypatch.setattr(database_get, "entities", fetch_keys)
    ids = [f"hash:{r.hash}" for r in (task, hidden, form, task)] + ["hash:missing00001"]
    results, _ = functions.execute_registered_tool("get_entities", {"ids": ids, "view": view}, actor)
    assert set(loads[0]) == {task.key, hidden.key, form.key}
    from lagniappe.core.tools.ai.function_definitions.get_entity import hoist_entity_form_schema

    single, _ = functions.execute_registered_tool("get_entity", {"id": ids[0], "view": view}, actor)
    other, _ = functions.execute_registered_tool("get_entity", {"id": ids[2], "view": view}, actor)
    assert "error" not in single and "error" not in other
    expected_schemas = {}
    hoisted_single = hoist_entity_form_schema(deepcopy(single), expected_schemas)
    hoisted_other = hoist_entity_form_schema(deepcopy(other), expected_schemas)
    assert expected_schemas == {"hash:form00000001": form.schema}
    assert results == {
        "results": [
            {"entity": hoisted_single}, {"error": "Entity unavailable"}, {"entity": hoisted_other},
            {"entity": hoisted_single}, {"error": "Entity unavailable"},
        ],
        "schemas": expected_schemas,
    }
    singleton, _ = functions.execute_registered_tool("get_entities", {"ids": ids[:1], "view": view}, actor)
    assert singleton == {"results": [{"entity": hoisted_single}], "schemas": expected_schemas}

    def damaged_record(*_args):
        raise ValueError("Private stored data")

    monkeypatch.setattr(task, "to_ai", damaged_record)
    mixed, _ = functions.execute_registered_tool("get_entities", {"ids": [ids[0], ids[2]], "view": view}, actor)
    assert mixed == {"results": [{"error": "Entity details could not be read"}, {"entity": other}]}


@pytest.mark.parametrize("size", [8, 13, 20])
def test_bulk_reads_fetch_distinct_entity_roots_together(monkeypatch, size):
    from lagniappe.core.tools.ai.functions import execute_registered_tool
    from lagniappe.core.tools.database import get as database_get

    forms = [entity("FORM", f"form{i:08d}") for i in range(size)]
    records = {form.key: form for form in forms}
    root_reads = []

    def fetch_keys(keys):
        roots = [key for key in keys if key in records]
        if roots:
            root_reads.append(roots)
        return [records[key] for key in reversed(roots)]

    monkeypatch.setattr(database_get, "entities", fetch_keys)
    monkeypatch.setattr("lagniappe.core.entities.form.url_for", lambda endpoint, **kw: f"/forms/{kw['key']}")
    result, _ = execute_registered_tool("get_entities", {"ids": [f.urlsafe_key for f in forms]}, _test_user("reader"))
    assert [row["entity"]["hash"] for row in result["results"]] == [f"hash:{f.hash}" for f in forms]
    assert len(root_reads) == 1 and set(root_reads[0]) == set(records)


@pytest.mark.parametrize("ids", [[], "hash:task00000001", [None], [""], ["hash:task00000001"] * 21])
def test_invalid_bulk_requests_stop_before_resolving_references(monkeypatch, ids):
    from lagniappe.core.tools.ai import functions, references

    monkeypatch.setattr(references.cache, "get_details_by_hash", lambda *_: pytest.fail("unexpected lookup"))
    result, _ = functions.execute_registered_tool("get_entities", {"ids": ids}, _test_user("reader"))
    assert "error" in result


def test_task_patch_preserves_omitted_values_and_source():
    actor, task, form, page = case()
    original = deepcopy(task.db)
    prepared = prepare_patch(task, {"description": "Short", "submission": {"answer": "new answer"}}, actor)
    assert task.db == original
    assert prepared.entity.key == task.key
    assert prepared.entity.description == "Short"
    assert prepared.entity.submission == {"answer": "new answer", "kept": "preserve me"}
    assert prepared.entity.form.key == form.key
    assert prepared.entity.page.key == page.key
    assert prepared.entity.due_date == task.due_date
    assert prepared.entity.db["history"] is True
    assert prepared.entity.db["scheduled_uncomplete_token"] == "keep-token"
    assert prepared.guards == ()
    assert prepared.before["description"] == "Long original description"
    assert prepared.after["description"] == "Short"


def test_reassignment_requires_complete_values_and_reviews_removals():
    actor, task, form, page = case()
    target = entity("FORM", "target-form")
    target.form_type = "task"
    target.schema = [{"id": "summary", "type": "input", "input": "text", "title": "Summary"}]
    for patch in ({"form": target}, {"form": target, "submission": {}}):
        with pytest.raises(ValidationError, match="complete|every"):
            prepare_patch(task, patch, actor)
    prepared = prepare_patch(task, {"form": target, "submission": {"summary": "Migrated"}, "description": "Short"}, actor)
    assert prepared.removed_values == {"answer": "old answer", "kept": "preserve me"}
    assert prepared.entity.submission == {"summary": "Migrated"}
    assert prepared.entity.form.key == target.key
    assert task.form.key == form.key
    assert task.description == "Long original description"
    assert {item.key for item in prepared.forms} == {form.key, target.key}


def test_patch_rejects_completed_locked_invalid_and_unauthorized_targets():
    actor, task, form, page = case()
    original = deepcopy(task.db)
    with pytest.raises(ValidationError, match="unknown"):
        prepare_patch(task, {"description": "Short", "submission": {"missing": "value"}}, actor)
    assert task.db == original
    task.completed = True
    with pytest.raises(ValidationError, match="Completed"):
        prepare_patch(task, {"name": "Changed"}, actor)
    task.completed = False
    form.db["pending_form_change"] = "pending"
    with pytest.raises(ValidationError, match="Wait"):
        prepare_patch(task, {"name": "Changed"}, actor)
    form.db.pop("pending_form_change")
    with pytest.raises(ValidationError, match="permission"):
        prepare_patch(task, {"name": "Changed"}, None)
    with pytest.raises(ValidationError, match="cannot be cleared"):
        prepare_patch(task, {"name": None}, actor)


def test_model_and_project_patches_preserve_defaults_and_validate_order():
    actor, task, form, page = case()
    project = entity("PROJECT", "project")
    first, second = entity("MODEL_TASK", "first"), entity("MODEL_TASK", "second")
    for index, model in enumerate((first, second), 1):
        model.project, model.form, model.order = project, form, index
    project.properties.model_tasks._value = [first, second]
    changed = prepare_patch(first, {"name": "Renamed"}, actor)
    assert changed.entity.form.key == form.key
    assert first.name == "first"
    ordered = prepare_patch(project, {"model_tasks": [second, first]}, actor)
    assert [(model.name, model.order) for model in ordered.writes[1:]] == [("second", 1), ("first", 2)]
    assert (first.order, second.order) == (1, 2)
    assert [item["name"] for item in ordered.before["model_tasks"]] == ["first", "second"]
    assert [item["name"] for item in ordered.after["model_tasks"]] == ["second", "first"]
    with pytest.raises(ValidationError, match="exactly once"):
        prepare_patch(project, {"model_tasks": [first, first]}, actor)


def test_page_patch_preserves_omitted_membership():
    actor, task, form, page = case()
    category = entity("CATEGORY", "category")
    page.model = category
    original = deepcopy(page.db)
    prepared = prepare_patch(page, {"description": "New description"}, actor)
    assert prepared.entity.model.key == category.key
    assert page.db == original


def test_patch_validates_classification_assignee_and_explicit_clears():
    actor, task, form, page = case()
    project, other = entity("PROJECT", "project"), entity("PROJECT", "other")
    model = entity("MODEL_TASK", "model")
    model.project = project
    task.model, task.project = model, project
    with pytest.raises(ValidationError, match="model task"):
        prepare_patch(task, {"project": other}, actor)
    moved = prepare_patch(task, {"project": other, "model": None}, actor)
    assert moved.entity.project.key == other.key
    assert moved.entity.model is None
    with pytest.raises(ValidationError, match="linked to a user"):
        prepare_patch(task, {"assigned_to": page}, actor)
    cleared = prepare_patch(task, {"form": None, "submission": {}, "description": None, "due_date": None}, actor)
    assert cleared.entity.form is None
    assert not cleared.entity.submission
    assert cleared.entity.description is None
    assert cleared.entity.due_date is None
    assert task.form.key == form.key


def test_page_form_registration_is_detached_and_pending_checklist_stays_unchecked():
    actor, task, form, page = case()
    category = entity("CATEGORY", "category")
    page.model = category
    target = entity("FORM", "page-form")
    target.form_type = "page"
    target.schema = [{"id": "pending", "type": "checkbox", "title": "Pending"}]
    prepared = prepare_patch(page, {"form": target, "submission": {"pending": False}}, actor)
    assert prepared.entity.submission == {"pending": False}
    assert not category.forms
    assert not page.form
    assert any(intent.reason == "page-category-form-registration" for intent in prepared.entity.mutation_intents)


def test_page_form_registration_preserves_unloaded_category_forms(monkeypatch):
    actor, _task, _form, page = case()
    category = entity("CATEGORY", "shallow-category")
    original = entity("FORM", "original-page-form")
    target = entity("FORM", "added-page-form")
    for form in (original, target):
        form.form_type = "page"
        form.schema = [{"id": "notes", "type": "textarea", "title": "Notes"}]
    category.db["forms"] = [original.key]
    category.properties.forms.attach({})
    page.model = category
    reads = []

    def fetch(*keys, request):
        reads.extend(keys)
        return [original]

    monkeypatch.setattr(Entities, "fetch", fetch)
    prepared = prepare_patch(page, {"form": target, "submission": {"notes": "Keep"}}, actor)
    registration = next(intent for intent in prepared.entity.mutation_intents if intent.reason == "page-category-form-registration")
    assert set(registration.entity.properties.forms.keys) == {original.key, target.key}
    assert category.properties.forms.keys == [original.key]
    assert reads == [original.key]


def test_patch_schedule_and_form_type_and_permission_validation():
    actor, task, form, page = case()
    with pytest.raises(ValidationError, match="permission"):
        prepare_patch(task, {"name": "Changed"}, _permissioned_user("reader", {}))
    wrong_form = entity("FORM", "page-only")
    wrong_form.form_type = "page"
    with pytest.raises(ValidationError, match="task Form"):
        prepare_patch(task, {"form": wrong_form, "submission": {}}, actor)
    changed = prepare_patch(task, {"schedule": {"kind": "recurring", "interval": 2, "unit": "week"}}, actor)
    assert changed.entity.properties.recurring.interval == 2
    assert changed.after["schedule"]["recurring"]["interval"] == 2
    assert task.db["scheduled_uncomplete_token"] == "keep-token"
    cleared = prepare_patch(task, {"schedule": None}, actor)
    assert not cleared.entity.properties.schedule.value
    assert task.db["scheduled_uncomplete_token"] == "keep-token"


def test_update_review_and_execution_share_exact_references(monkeypatch):
    actor, task, form, page = case()
    monkeypatch.setattr(Entities, "fetch_one", lambda reference, **kwargs: task if reference is task or reference == task.urlsafe_key else None)
    target = entity("FORM", "target")
    target.form_type = "task"
    target.schema = [{"id": "summary", "type": "input", "input": "text", "title": "Summary"}]
    action = {"type": "update_task", "data": {"entity": task.urlsafe_key, "changes": {
        "form": "$new-form", "submission": {"summary": "Migrated"}, "description": "Short", "due_date": "2026-11-01",
    }}, "_entity_update": {"forged": True}}
    monkeypatch.setattr(Entities, "fetch_one", lambda reference, **kwargs: reference if hasattr(reference, "entity_kind") else {task.urlsafe_key: task, target.urlsafe_key: target}.get(reference))
    outputs = {"new-form": target}
    review_update_action(action, actor, outputs)
    assert "forged" not in action["_entity_update"]
    assert action["_entity_update"]["removed_values"]["answer"] == "old answer"
    updated, writes, metadata = execute_update_action(action, None, actor, outputs)
    assert updated.submission == {"summary": "Migrated"}
    assert updated.description == "Short"
    assert writes == [updated]
    assert metadata["previous"]["description"] == "Long original description"
    assert task.description == "Long original description"


def test_update_execution_overwrites_selected_values_but_rejects_unreviewed_proposal(monkeypatch):
    actor, task, form, page = case()
    monkeypatch.setattr(Entities, "fetch_one", lambda reference, **kwargs: task)
    action = {"type": "update_task", "data": {"entity": task.urlsafe_key, "changes": {"description": "Short"}}}
    with pytest.raises(ValidationError, match="fresh review"):
        execute_update_action(action, None, actor, {})
    review_update_action(action, actor)
    task.description = "Human edit"
    updated, _, _ = execute_update_action(action, None, actor, {})
    assert updated.description == "Short"
    assert task.description == "Human edit"
    review_update_action(action, actor)
    action["data"]["changes"]["description"] = "Unreviewed replacement"
    with pytest.raises(ValidationError, match="fresh review"):
        execute_update_action(action, None, actor, {})


def test_patch_answers_accepts_unset_schema_field_and_reports_unknown_field_ids():
    actor, task, form, _page = case()
    # Add an optional schema field not present in task.db["submission"].
    form.set_schema([
        *form.schema,
        {"id": "optional_reason", "type": "textarea", "title": "Reason"},
    ])
    task.db["submission"] = {"answer": "old answer"}
    patched = prepare_patch(task, {"submission": {"optional_reason": "Added later"}}, actor)
    assert patched.entity.submission == {"answer": "old answer", "optional_reason": "Added later"}

    with pytest.raises(ValidationError, match=r"bad_field.*Valid fields:.*optional_reason"):
        prepare_patch(task, {"submission": {"bad_field": "oops"}}, actor)


def test_update_category_and_delete_actions_enforce_permissions_and_guards(monkeypatch):
    from lagniappe.core.entities.category import UNCATEGORIZED_PAGES_NAME
    from lagniappe.core.tools.ai.reporting.execution.actions.entities import _delete_entity
    from lagniappe.core.tools.ai.reporting.execution.actions.recovery import (
        ACTION_APPLIED,
        ACTION_NOT_APPLIED,
        _inspect_action_applied,
    )

    actor = _test_user("cat-admin")
    category = entity("CATEGORY", "old-cat")
    category.name = "Old Name"
    category.description = "Old desc"
    page_form = entity("FORM", "cat-page-form")
    page_form.form_type = "page"
    task_form = entity("FORM", "cat-task-form")
    task_form.form_type = "task"

    patched = prepare_patch(
        category,
        {"name": "New Name", "description": "New desc", "form": page_form},
        actor,
    )
    assert patched.entity.name == "New Name"
    assert patched.entity.description == "New desc"
    assert patched.entity.form.key == page_form.key

    with pytest.raises(ValidationError, match="page Form"):
        prepare_patch(category, {"form": task_form}, actor)

    uncat = entity("CATEGORY", "uncat")
    uncat.name = UNCATEGORIZED_PAGES_NAME
    with pytest.raises(ValidationError, match="Uncategorized Pages cannot be renamed"):
        prepare_patch(uncat, {"name": "Renamed"}, actor)

    # Delete actions flush batch, enforce reserved guards, and call Entities.delete.
    deleted = []
    flushed = []
    monkeypatch.setattr(Entities, "delete", lambda item, **kwargs: deleted.append(item))
    monkeypatch.setattr(Entities, "save", lambda *items: None)
    batch = SimpleNamespace(indices=[0], commit=lambda: flushed.append(True))

    created = {category.urlsafe_key: category, uncat.urlsafe_key: uncat}
    _, writes, metadata = _delete_entity(
        {"type": "delete_category", "data": {"entity": category.urlsafe_key}},
        None,
        actor,
        created,
        {"batch": batch},
    )
    assert writes == []
    assert metadata["deleted"] is True
    assert flushed == [True]
    assert deleted == [category]

    with pytest.raises(ValidationError, match="Uncategorized Pages cannot be deleted"):
        _delete_entity(
            {"type": "delete_category", "data": {"entity": uncat.urlsafe_key}},
            None,
            actor,
            created,
            {},
        )

    personal = entity("PAGE", "personal-page")
    personal.properties.user._value = actor
    with pytest.raises(ValidationError, match="personal pages cannot be deleted"):
        _delete_entity(
            {"type": "delete_page", "data": {"entity": personal.urlsafe_key}},
            None,
            actor,
            {personal.urlsafe_key: personal},
            {},
        )

    # Recovery treats missing entity as applied for delete_* and present as not-applied.
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.reporting.execution.actions.recovery._fetch_report_entity",
        lambda _ref: None,
    )
    assert (
        _inspect_action_applied(
            {"type": "delete_category"},
            None,
            actor,
            {"expected": {"entity": category.urlsafe_key}},
        )
        == ACTION_APPLIED
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.reporting.execution.actions.recovery._fetch_report_entity",
        lambda _ref: category,
    )
    assert (
        _inspect_action_applied(
            {"type": "delete_category"},
            None,
            actor,
            {"expected": {"entity": category.urlsafe_key}},
        )
        == ACTION_NOT_APPLIED
    )


def test_update_missing_dependencies_never_fall_back_to_entity_lookup(monkeypatch):
    actor, task, form, page = case()
    reads = []
    def fetch(reference, **kwargs):
        reads.append(reference)
        return task
    monkeypatch.setattr(Entities, "fetch_one", fetch)
    action = {"type": "update_task", "data": {"entity": "$created-task", "changes": {"description": "Short"}}}
    with pytest.raises(ValidationError, match="no successful output"):
        prepare_update_action(action, actor)
    assert reads == []
    review_update_action(action, actor, {"created-task": task})
    with pytest.raises(ValidationError, match="no successful output"):
        execute_update_action(action, None, actor, {})
    assert reads == []


def test_proposal_prepares_new_forms_and_model_order(monkeypatch):
    from lagniappe.core.tools.ai.reporting.entity_updates import prepare_entity_updates
    actor, task, old_form, page = case()
    project = entity("PROJECT", "project")
    first = entity("MODEL_TASK", "first")
    first.project, first.order = project, 1
    project.properties.model_tasks._value = [first]
    entities = {item.urlsafe_key: item for item in (task, project, first)}
    monkeypatch.setattr(Entities, "fetch_one", lambda reference, **kwargs: reference if hasattr(reference, "entity_kind") else entities.get(reference))
    proposal = {"actions": [
        {"id": "form", "type": "create_form", "data": {"name": "New Form", "form_type": "task", "schema": [{"id": "summary", "type": "input", "input": "text", "title": "Summary"}]}},
        {"id": "model", "type": "create_model_task", "data": {"name": "Second", "project": project.urlsafe_key, "form_action": "form"}},
        {"id": "order", "type": "update_project", "data": {"entity": project.urlsafe_key, "changes": {"model_tasks": ["$model", first.urlsafe_key]}}},
        {"id": "migrate", "type": "update_task", "data": {"entity": task.urlsafe_key, "changes": {"form": "$form", "model": "$model", "submission": {"summary": "Migrated"}, "description": "Short"}}},
    ]}
    prepare_entity_updates(proposal, actor)
    assert proposal["actions"][2]["depends_on"] == ["model"]
    assert proposal["actions"][2]["_entity_update"]["after"]["model_tasks"] == ["$model", first.urlsafe_key]
    assert proposal["actions"][3]["_entity_update"]["after"]["form"] == "$form"
    assert task.description == "Long original description"
    assert project.model_tasks == [first]


def test_proposal_orders_models_on_a_new_project():
    from lagniappe.core.tools.ai.reporting.entity_updates import prepare_entity_updates
    proposal = {"actions": [
        {"id": "project", "type": "create_project", "data": {"name": "New Project"}},
        {"id": "first", "type": "create_model_task", "data": {"name": "First", "project_action": "project"}},
        {"id": "second", "type": "create_model_task", "data": {"name": "Second", "project_action": "project"}},
        {"id": "order", "type": "update_project", "data": {"entity": "$project", "changes": {"model_tasks": ["$second", "$first"]}}},
    ]}
    prepare_entity_updates(proposal, _test_user("new-project-owner"))
    assert proposal["actions"][-1]["depends_on"] == ["first", "second"]
    assert proposal["actions"][-1]["_entity_update"]["after"]["model_tasks"] == ["$second", "$first"]


def test_correction_snapshot_and_approval_reject_changed_source(monkeypatch):
    from lagniappe.core.tools.ai.reporting.corrections import link_correction, approve_correction
    from lagniappe.core.entities.ai_report import REPORT_FORMAT_VERSION
    actor = _test_user("correction-owner")
    source, correction = entity("REPORT", "source"), entity("REPORT", "correction")
    for report in (source, correction):
        report.format_version = REPORT_FORMAT_VERSION
        report.user = actor
        report.parent = actor
        report.input_files = []
        report.pending = False
    source.status = "failed"
    source.proposal = {"summary": "Original", "actions": []}
    source.result = {"status": "failed", "actions": [{"id": "created", "status": "complete"}]}
    link_correction(correction, source, actor)
    assert not source.db.get("superseded_by")
    monkeypatch.setattr(Entities, "fetch_one", lambda *args, **kwargs: source)
    saved = []
    monkeypatch.setattr(Entities, "save", lambda *items: saved.extend(items))
    source.result = {"status": "complete", "actions": []}
    with pytest.raises(ValidationError, match="original execution changed"):
        approve_correction(correction, actor)
    assert not saved
    source.result = deepcopy(correction.db["correction"]["result"])
    approve_correction(correction, actor)
    assert source.db["superseded_by"] == correction.urlsafe_key
    assert saved == [source, correction]
    assert source._form_additional_guards[0][0] == source.key


@pytest.mark.parametrize("skip_form", [False, True])
def test_form_creation_and_task_update_batch_preserves_dependencies_and_retry(monkeypatch, skip_form):
    from lagniappe.core.tools.ai.reporting.entity_updates import prepare_entity_updates
    from lagniappe.core.tools.ai.reporting.execution.runner import run_report
    from lagniappe.core.tools.database import utility as database_utility
    from lagniappe.core.entities.ai_report import REPORT_FORMAT_VERSION
    actor, task, old_form, page = case()
    report = entity("REPORT", "migration-report")
    report.format_version, report.user, report.parent = REPORT_FORMAT_VERSION, actor, actor
    report.status, report.pending, report.input_files = "ready", False, []
    store = {item.urlsafe_key: item for item in (task, old_form, page, report)}
    def fetch(reference, **kwargs):
        return reference if hasattr(reference, "entity_kind") else store.get(reference)
    monkeypatch.setattr(Entities, "fetch_one", fetch)
    writes = []
    def save(*items):
        writes.append(items)
        for item in items:
            store[item.urlsafe_key] = item
    monkeypatch.setattr(Entities, "save", save)
    from lagniappe.core.tools.database import get as database_get
    monkeypatch.setattr(database_get, "entity", lambda key, **kwargs: next((item.db for item in store.values() if item.key == key), None))
    keys = iter(range(100, 200))
    monkeypatch.setattr(database_utility, "create_keys", lambda kind, parent, count: [Key("activity", str(next(keys)), project="test-project") for _ in range(count)])
    report.proposal = {"summary": "Migrate", "confidence": 1, "actions": [
        {"id": "form", "type": "create_form", "data": {"name": "New", "form_type": "task", "schema": [{"id": "summary", "type": "input", "input": "text", "title": "Summary"}]}},
        {"id": "migrate", "type": "update_task", "depends_on": ["form"], "data": {"entity": task.urlsafe_key, "changes": {"form": "$form", "submission": {"summary": "Migrated"}, "description": "Short"}}},
    ]}
    prepare_entity_updates(report.proposal, actor)
    report.proposal["actions"][0]["skip"] = skip_form
    result = run_report(report, actor)
    assert result["status"] == "complete", [record.get("error") for record in result["actions"]]
    current = store[task.urlsafe_key]
    if skip_form:
        assert result["actions"][1]["status"] == "skipped"
        assert current.description == "Long original description"
    else:
        assert result["actions"][1]["status"] == "complete", result["actions"][1].get("error")
        assert current.submission == {"summary": "Migrated"}
        assert current.description == "Short"
        assert current.db["history"] is True
        assert current.due_date == task.due_date
        batches = [batch for batch in writes if any(item.entity_kind == "task" for item in batch)]
        assert len(batches) == 1
        assert any(item.entity_kind == "form" for item in batches[0])
        count = sum(any(item.entity_kind == "form" for item in batch) for batch in writes)
        assert run_report(report, actor)["status"] == "complete"
        assert sum(any(item.entity_kind == "form" for item in batch) for batch in writes) == count


@pytest.mark.parametrize("version", [None, 1])
def test_obsolete_report_execution_stops_before_workspace_writes(monkeypatch, version):
    from lagniappe.core.tools.ai.reporting.execution.runner import run_report
    actor = _test_user("obsolete-owner")
    report = entity("REPORT", "obsolete")
    report.format_version = version
    report.proposal = {"summary": "Old", "actions": [{"type": "create_page", "data": {"name": "Must not create"}}]}
    def unexpected(*args, **kwargs):
        pytest.fail("Obsolete report reached a write")
    monkeypatch.setattr(Entities, "save", unexpected)
    with pytest.raises(ValidationError, match="no longer available"):
        run_report(report, actor)


@pytest.mark.parametrize("new_models", [False, True])
def test_promotion_eight_task_migration_preserves_identity_and_orders_models(monkeypatch, new_models):
    from lagniappe.core.tools.ai.reporting.entity_updates import prepare_entity_updates
    from lagniappe.core.tools.ai.reporting.execution.runner import run_report
    from lagniappe.core.tools.database import get as database_get
    from lagniappe.core.entities.ai_report import REPORT_FORMAT_VERSION
    from lagniappe.core.properties import common_entity
    monkeypatch.setattr(common_entity.cache, "check_hash", lambda *_args, **_kwargs: False)
    actor, first_task, old_form, page = case()
    project = entity("PROJECT", "promotion")
    labels = ["Readiness", "Discovery", "Outreach", "Results"]
    models = [entity("MODEL_TASK", label.lower()) for label in labels]
    for i, model in enumerate(models):
        model.project, model.order = project, 4 - i
    project.properties.model_tasks._value = [] if new_models else list(reversed(models))
    tasks = [first_task]
    for i in range(1, 8):
        task = entity("TASK", f"promotion-task-{i}")
        task.page, task.form, task.description = page, old_form, "Long source detail"
        task.submission = {"answer": f"Evidence {i}", "kept": "Notes"}
        task.due_date = first_task.due_date
        task.db["history"] = True
        tasks.append(task)
    for task in tasks:
        task.db["assets"] = '{"attachment": {"path": "keep-original"}}'
    baseline = {task.urlsafe_key: deepcopy(dict(task.db)) for task in tasks}
    report = entity("REPORT", "promotion-report")
    report.format_version, report.user, report.parent = REPORT_FORMAT_VERSION, actor, actor
    report.status, report.pending, report.input_files = "ready", False, []
    store = {item.urlsafe_key: item for item in [*tasks, old_form, page, project, report, *([] if new_models else models)]}
    monkeypatch.setattr(Entities, "fetch_one", lambda reference, **kwargs: reference if hasattr(reference, "entity_kind") else store.get(reference))
    monkeypatch.setattr(database_get, "entity", lambda key, **kwargs: next((item.db for item in store.values() if item.key == key), None))
    keys = iter(range(300, 400))
    monkeypatch.setattr(database_utility, "create_keys", lambda kind, parent, count: [Key("activity", str(next(keys)), project="test-project") for _ in range(count)])
    saved_commit = None
    def save(*items):
        nonlocal saved_commit
        # Enforce the database preconditions before accepting any batch writes.
        for item in items:
            for key, expected in getattr(item, "_form_additional_guards", []):
                current = next((saved.db for saved in store.values() if saved.key == key), None)
                actual = {"execution_commit": saved_commit} if key == report.key else current
                if actual is None or any(actual.get(name) != value for name, value in expected.items()):
                    raise MutationConflict("Saved state changed while saving; reload and retry.")
        for item in items:
            item._form_additional_guards = []
            store[item.urlsafe_key] = item
            item.db.setdefault("hash", "saved-" + item.key.name)
        saved_commit = report.db.get("execution_commit")
        # Model lists are datastore relationships in production; refresh the fake cache.
        current_project = store[project.urlsafe_key]
        current_project.properties.model_tasks._value = sorted([item for item in store.values() if item.entity_kind == "model" and item.project.key == project.key], key=lambda item: item.order)
    monkeypatch.setattr(Entities, "save", save)
    actions = []
    model_refs = []
    for i, label in enumerate(labels):
        actions.append({"id": f"form{i}", "type": "create_form", "data": {"name": label + " Form", "form_type": "task", "schema": [{"id": "notes", "type": "textarea", "title": "Notes"}, {"id": "steps", "type": "todo", "title": "Pending steps"}]}})
        if new_models:
            actions.append({"id": f"model{i}", "type": "create_model_task", "data": {"name": label, "project": project.urlsafe_key, "form_action": f"form{i}"}})
            model_refs.append(f"$model{i}")
        else:
            actions.append({"id": f"model{i}", "type": "update_model_task", "data": {"entity": models[i].urlsafe_key, "changes": {"name": label, "form": f"$form{i}"}}})
            model_refs.append(models[i].urlsafe_key)
    actions.append({"id": "order", "type": "update_project", "data": {"entity": project.urlsafe_key, "changes": {"name": "Promotion workflow", "description": "Reusable promotion process", "model_tasks": model_refs}}})
    for index, (task, stage) in enumerate(zip(tasks, [0, 1, 1, 2, 2, 2, 3, 3], strict=True)):
        actions.append({"id": f"task{index}", "type": "update_task", "data": {"entity": task.urlsafe_key, "changes": {"model": model_refs[stage], "form": f"$form{stage}", "submission": {"notes": task.description, "steps": {"items": [{"text": "Follow up", "checked": False}]}}, "description": labels[stage]}}})
    report.proposal = {"summary": "Generalize Promotion", "confidence": 1, "actions": actions}
    prepare_entity_updates(report.proposal, actor)
    result = run_report(report, actor)
    assert report.status == "complete", report.error
    assert all(record["status"] == "complete" for record in result["actions"]), [(record["id"], record.get("error")) for record in result["actions"] if record["status"] != "complete"]
    assert store[project.urlsafe_key].name == "Promotion workflow"
    assert [model.name for model in store[project.urlsafe_key].model_tasks] == labels
    assert sum(item.entity_kind == "form" for item in store.values()) == 5
    for task in tasks:
        current = store[task.urlsafe_key]
        assert current.key == task.key
        assert current.due_date == task.due_date
        assert current.db["history"] is True
        assert current.db["assets"] == baseline[task.urlsafe_key]["assets"]
        assert current.submission["steps"]["items"][0]["checked"] is False
        assert current.description in labels
        assert current.form.key == current.model.form.key


def test_completed_task_movement_remains_a_distinct_supported_operation(monkeypatch):
    from lagniappe.core.tools.ai.reporting.execution.actions.entities import _move_task
    actor, task, form, page = case()
    task.completed = True
    target = entity("PAGE", "destination")
    store = {item.urlsafe_key: item for item in [task, page, target]}
    monkeypatch.setattr(Entities, "fetch_one", lambda reference, **kwargs: reference if hasattr(reference, "entity_kind") else store.get(reference))
    result, writes, receipt = _move_task({"data": {"task": task.urlsafe_key, "to_page": target.urlsafe_key}}, None, actor, {})
    assert result.key == task.key
    assert result.page.key == target.key
    assert result.completed is True
    assert receipt["previous"]["page"]["id"] == page.urlsafe_key


def test_edit_view_preserves_complete_descriptions_and_deduplicates_schema(monkeypatch):
    from lagniappe.core.tools.ai.function_definitions.get_entity import execute_get_entity, edit_entity
    actor, task, form, page = case()
    import importlib
    for module in ("form", "page", "task"):
        monkeypatch.setattr(importlib.import_module("lagniappe.core.entities." + module), "url_for", lambda endpoint, **kwargs: "/entity/" + kwargs["key"])
    task.description = "Complete detailed description. " * 200
    monkeypatch.setattr(Entities, "fetch_one", lambda reference, **kwargs: reference if hasattr(reference, "entity_kind") else task)
    result = execute_get_entity({"id": task.urlsafe_key, "view": "edit"}, actor)
    assert result["description"] == task.description
    assert "task_description" not in result
    assert result["answers"] == {"answer": "old answer", "kept": "preserve me"}
    assert "Answer" not in result and "Keep" not in result
    assert "form" in result["editable_fields"]
    schemas = {}
    for _ in range(2):
        row = edit_entity(task, actor, schemas)
        assert "schema" not in row["form"]
        assert "Form" not in row
    assert list(schemas.values()) == [form.schema]
    task.completed = True
    assert edit_entity(task, actor)["editable_fields"] == []


@pytest.mark.parametrize("with_form", [False, True])
def test_model_edit_view_only_reads_supported_properties(monkeypatch, with_form):
    from lagniappe.core.tools.ai.function_definitions.get_entity import execute_get_entity
    import importlib

    actor, task, form, page = case()
    project = entity("PROJECT", "model-project")
    model = entity("MODEL_TASK", "model")
    model.project = project
    model.form = form if with_form else None
    for module in ("form", "project"):
        monkeypatch.setattr(importlib.import_module("lagniappe.core.entities." + module), "url_for", lambda endpoint, **kwargs: "/entity/" + kwargs["key"])
    monkeypatch.setattr(Entities, "fetch_one", lambda reference, **kwargs: reference if hasattr(reference, "entity_kind") else model)

    result = execute_get_entity({"id": model.urlsafe_key, "view": "edit"}, actor)
    assert result["editable_fields"] == ["form", "name"]
    assert "description" not in result
    assert "answers" not in result
    if with_form:
        assert result["form"]["schema"] == form.schema
        assert result["form"]["hash"] == "hash:old-form"
    else:
        assert "form" not in result


@pytest.mark.parametrize("description", ["Corrected file description", None])
def test_file_patch_preserves_original_and_checks_owner_permission(description):
    page = entity("PAGE", "file-page")
    actor = _permissioned_user("file-editor", {page.hash: "EDIT"})
    file = entity("FILE", "original-file")
    file.page = page
    file.filename = "original.txt"
    file.summary = "Original description"
    file.properties.summarize.enabled = True
    file.properties.summarize.complete = True
    file.properties.summarize.retrieval_terms = ["baseline", "measurement"]
    file.properties.extract.enabled = True
    original = deepcopy(file.db)

    prepared = prepare_patch(file, {"description": description}, actor)
    updated = prepared.entity
    assert file.db == original
    assert updated.key == file.key
    assert updated.page.key == page.key
    assert updated.name == file.name
    assert updated.filename == "original.txt"
    assert updated.summary == description
    assert updated.properties.summarize.search is bool(description)
    assert updated.properties.summarize.enabled is True
    assert updated.properties.summarize.complete is True
    assert updated.properties.summarize.retrieval_terms == ["baseline", "measurement"]
    assert updated.properties.extract.enabled is True
    assert prepared.before["description"] == "Original description"
    assert prepared.after["description"] == description
    assert prepared.writes == (updated,)
    renamed = prepare_patch(file, {"name": "Readable name"}, actor).entity
    assert renamed.name == "Readable name"
    assert renamed.summary == file.summary
    for changes in ({"name": ""}, {"filename": "replacement.txt"}):
        with pytest.raises(ValidationError):
            prepare_patch(file, changes, actor)
    actor.permissions = {page.hash: "VIEW"}
    with pytest.raises(ValidationError, match="permission"):
        prepare_patch(file, {"description": "Unauthorized"}, actor)
    assert file.db == original


def test_file_edit_read_review_execution_and_recovery(monkeypatch):
    from lagniappe.core.tools.ai.function_definitions.get_entity import execute_get_entity
    from lagniappe.core.tools.ai.reporting.execution.actions.recovery import _inspect_action_applied, ACTION_APPLIED, ACTION_DRIFTED
    from lagniappe.core.entities import file as file_module, page as page_module

    page = entity("PAGE", "file-page")
    actor = _permissioned_user("file-editor", {page.hash: "EDIT"})
    file = entity("FILE", "original-file")
    file.page = page
    file.summary = "Full original description. " * 100
    store = {file.urlsafe_key: file}
    monkeypatch.setattr(Entities, "fetch_one", lambda reference, **kwargs: reference if hasattr(reference, "entity_kind") else store.get(reference))
    for module in (file_module, page_module):
        monkeypatch.setattr(module, "url_for", lambda endpoint, **kwargs: "/entity/" + kwargs["key"])
    result = execute_get_entity({"id": file.urlsafe_key, "view": "edit"}, actor)
    assert result["description"] == file.summary
    assert result["editable_fields"] == ["description", "name"]
    action = {"type": "update_file", "data": {"entity": file.urlsafe_key, "changes": {"description": "Corrected"}}}
    review_update_action(action, actor)
    assert action["_entity_update"]["before"]["description"] == file.summary
    assert action["_entity_update"]["display_after"]["description"] == "Corrected"
    actor.permissions = {page.hash: "VIEW"}
    assert execute_get_entity({"id": file.urlsafe_key, "view": "edit"}, actor)["editable_fields"] == []
    with pytest.raises(ValidationError, match="permission"):
        execute_update_action(action, None, actor, {})
    actor.permissions = {page.hash: "EDIT"}
    updated, writes, receipt = execute_update_action(action, None, actor, {})
    assert writes == [updated]
    assert updated.summary == "Corrected"
    store[file.urlsafe_key] = updated
    record = {"entity": {"id": file.urlsafe_key}, "expected": {"entity": file.urlsafe_key, "entity_update_after": receipt["entity_update_after"]}}
    report = SimpleNamespace(result={"actions": []})
    assert _inspect_action_applied(action, report, actor, record) == ACTION_APPLIED
    updated.summary = "Later human edit"
    assert _inspect_action_applied(action, report, actor, record) == ACTION_DRIFTED


@pytest.mark.parametrize("with_upload", [False, True])
def test_existing_file_metadata_plan_runs_with_or_without_new_uploads(monkeypatch, with_upload):
    from lagniappe.core.entities.ai_report import REPORT_FORMAT_VERSION
    from lagniappe.core.tools import cache
    from lagniappe.core.tools.ai.external.validation import validate_external_proposal
    from lagniappe.core.tools.ai.reporting.execution.runner import run_report
    from lagniappe.core.tools.database import get as database_get

    actor = _test_user("file-plan-owner")
    page = entity("PAGE", "aaaaaaaaaaaa")
    file = entity("FILE", "bbbbbbbbbbbb")
    file.page, file.summary, file.filename = page, "Old description", "original.txt"
    upload = entity("FILE", "cccccccccccc")
    report = entity("REPORT", "file-plan")
    report.format_version, report.user, report.parent = REPORT_FORMAT_VERSION, actor, actor
    report.instructions = "Correct the existing description and file any new evidence."
    report.status, report.pending, report.input_files = "ready", False, [upload] if with_upload else []
    store = {item.urlsafe_key: item for item in (file, page, upload, report)}
    details = {item.hash: {"id": item.urlsafe_key, "kind": item.entity_kind} for item in (file, page, upload)}
    monkeypatch.setattr(cache, "get_details_by_hash", lambda hashes: {key: details[key] for key in hashes if key in details})
    monkeypatch.setattr(Entities, "fetch_one", lambda reference, **kwargs: reference if hasattr(reference, "entity_kind") else store.get(reference))
    monkeypatch.setattr(Entities, "fetch", lambda *references, **kwargs: [reference if hasattr(reference, "entity_kind") else store[reference] for reference in references])
    monkeypatch.setattr(database_get, "entity", lambda key, **kwargs: next((item.db for item in store.values() if item.key == key), None))
    writes = []

    def save(*items):
        writes.extend(items)
        store.update({item.urlsafe_key: item for item in items})

    monkeypatch.setattr(Entities, "save", save)
    proposal = {"summary": "Correct the file description.", "confidence": 1, "actions": [
        {"id": "edit", "type": "update_file", "data": {"entity": "hash:bbbbbbbbbbbb", "changes": {"description": "Corrected existing evidence"}}},
    ]}
    usage = []
    if with_upload:
        usage = [{"file": "hash:cccccccccccc", "usage": "organize"}]
        proposal["actions"].extend([
            {"id": "summary", "type": "summarize_file", "data": {"file": "hash:cccccccccccc", "summary": "New measurement evidence", "retrieval_terms": ["measurement", "baseline"]}},
            {"id": "attach", "type": "attach_file", "data": {"file": "hash:cccccccccccc", "entity": "hash:aaaaaaaaaaaa"}},
        ])
    report.proposal = validate_external_proposal(proposal, report, actor, file_usage=usage)
    assert file.summary == "Old description"
    assert report.proposal["actions"][0]["_entity_update"]["before"]["description"] == "Old description"
    result = run_report(report, actor)
    assert result["status"] == "complete", [record.get("error") for record in result["actions"]]
    assert all(record["status"] == "complete" for record in result["actions"])
    updated = store[file.urlsafe_key]
    assert updated.summary == "Corrected existing evidence"
    assert updated.page.key == page.key
    assert updated.filename == "original.txt"
    if with_upload:
        assert store[upload.urlsafe_key].page.key == page.key
        assert store[upload.urlsafe_key].summary == "New measurement evidence"
    count = len(writes)
    assert run_report(report, actor)["status"] == "complete"
    assert len(writes) == count


@pytest.mark.parametrize("source_origin,correction_origin", [("api", "web"), ("web", "api")])
def test_corrections_share_evidence_across_origins_and_fence_source_retries(monkeypatch, source_origin, correction_origin):
    from lagniappe.core.tools.ai.reporting.corrections import link_correction, save_correction, approve_correction
    from lagniappe.core.tools.ai.report_history import _other_report_references
    from lagniappe.core.entities.ai_report import REPORT_FORMAT_VERSION
    actor = _test_user("owner")
    source, correction = entity("REPORT", "evidence-source"), entity("REPORT", "evidence-correction")
    file = entity("FILE", "evidence")
    for report in [source, correction]:
        report.format_version, report.user, report.parent = REPORT_FORMAT_VERSION, actor, actor
        report.pending, report.status = False, "complete"
    source.input_files, source.origin, correction.origin = [file], source_origin, correction_origin
    source.proposal = {"summary": "Source execution", "actions": []}
    source.result = {"status": "failed", "actions": [{"status": "complete", "type": "create_task"}]}
    saved = []
    monkeypatch.setattr(Entities, "save", lambda *items: saved.append(items))
    store = {item.urlsafe_key: item for item in [source, correction]}
    monkeypatch.setattr(Entities, "fetch_one", lambda reference, **kwargs: store.get(reference))
    with pytest.raises(ValidationError, match="you created"):
        link_correction(correction, source, _test_user("another-user"))
    link_correction(correction, source, actor)
    save_correction(correction, source)
    assert not source.db.get("superseded_by")
    assert correction.urlsafe_key in source.db["correction_children"]
    assert set(file.db["report_refs"]) == set(store)
    assert {key for key, _ in correction._form_additional_guards} == {source.key, file.key}
    assert _other_report_references(file, source)
    approve_correction(correction, actor)
    assert source.db["superseded_by"] == correction.urlsafe_key
    approve_correction(correction, actor)  # Approval delivery is idempotent.
    assert len(saved) == 2
    store.pop(source.urlsafe_key)
    assert not _other_report_references(file, correction)


@pytest.mark.parametrize("owner_kind", ["page", "task"])
def test_create_correction_preserves_owned_evidence_and_guards(monkeypatch, owner_kind):
    from lagniappe.core.definitions import MutationEffectType
    from lagniappe.core.entities.ai_report import AIReport
    from lagniappe.core.tools.ai.external.plans import create_plan
    from lagniappe.core.tools.database import get as database_get

    actor = entity("USER", "evidence-owner")
    page = entity("PAGE", "evidence-page")
    form = entity("FORM", "evidence-form")
    form.db["restricted_to"] = ["crew"]
    page.form = form
    task = entity("TASK", "evidence-task")
    task.page = page
    file = entity("FILE", "owned-evidence")
    setattr(file, owner_kind, page if owner_kind == "page" else task)
    file.db.pop("task_page", None)  # Older rows rely on the Task for their Page.
    file.db["report_refs"] = ["earlier-reference"]
    monkeypatch.setattr(database_get, "entity", lambda key: None)
    source = AIReport.create({
        "user": actor, "status": "complete", "input_files": [file],
        "proposal": {"summary": "Original", "actions": []},
        "result": {"status": "complete", "actions": []},
    }, key=Key("activity", "source", parent=actor.key))
    source.db["process"] = json.dumps(source.get_process("process"))
    rows = {item.key: item.db for item in (source, file, page, task, form, actor)}
    monkeypatch.setattr(database_get, "entities", lambda keys: [deepcopy(rows[key]) for key in keys if key in rows])
    monkeypatch.setattr(database_utility, "create_key", lambda kind, parent: Key("activity", "correction", parent=parent.key))
    plans = []

    def capture_plan(plan):
        plans.append(plan)
        return SimpleNamespace(post_commit_complete=True)

    monkeypatch.setattr("lagniappe.core.entities.execute_mutation", capture_plan)
    correction = create_plan(actor, revises_plan_id=source.urlsafe_key)

    writes = {effect.entity.key: effect.entity for effect in plans[0].effects
              if effect.effect is MutationEffectType.UPSERT}
    assert correction.input_files == [writes[file.key]]
    assert writes[file.key].owner.key == (page.key if owner_kind == "page" else task.key)
    assert writes[file.key].restricted_to == {"page_form": ["crew"]}
    assert writes[file.key].db["report_refs"] == ["earlier-reference", source.urlsafe_key, correction.urlsafe_key]
    assert writes[source.key].db["correction_children"] == [correction.urlsafe_key]
    assert page.key in writes
    assert dict(correction._form_additional_guards) == {source.key: source.db, file.key: file.db}


def test_update_recovery_accepts_later_completion_but_rejects_unrelated_drift(monkeypatch):
    from lagniappe.core.tools.ai.reporting.execution.actions.recovery import _inspect_action_applied, ACTION_APPLIED, ACTION_DRIFTED
    from lagniappe.core.tools.ai.reporting.execution.actions.completed_tasks import _task_state_fingerprint
    from lagniappe.core.tools.ai.reporting.execution.actions.task_completion import _completion_state
    from lagniappe.core.tools.entity_patches import _projection
    actor, task, form, page = case()
    before = _projection(task)
    task.due_date = datetime(2026, 11, 1, tzinfo=UTC)
    task.completed = True
    records = [
        {"id": "edit", "type": "update_task", "status": "complete", "entity": {"id": task.urlsafe_key}, "expected": {"entity": task.urlsafe_key, "entity_update_after": before}},
        {"id": "done", "type": "complete_task", "status": "complete", "entity": {"id": task.urlsafe_key}, "expected": {"entity": task.urlsafe_key, "completion_state": _completion_state(task), "task_state_fingerprint": _task_state_fingerprint(task)}},
    ]
    report = SimpleNamespace(result={"actions": records})
    monkeypatch.setattr(Entities, "fetch_one", lambda reference, **kwargs: task)
    assert _inspect_action_applied({"type": "update_task"}, report, actor, records[0]) == ACTION_APPLIED
    task.description = "Unrelated later edit"
    assert _inspect_action_applied({"type": "update_task"}, report, actor, records[0]) == ACTION_DRIFTED


def test_correction_snapshot_excludes_nested_long_values_from_datastore_indexes():
    from google.cloud.datastore.helpers import entity_to_protobuf, entity_from_protobuf
    from lagniappe.core.tools.ai.reporting.corrections import link_correction
    from lagniappe.core.entities.ai_report import REPORT_FORMAT_VERSION
    actor = _test_user("snapshot-owner")
    source, correction = entity("REPORT", "snapshot-source"), entity("REPORT", "snapshot-correction")
    source.format_version, source.user, source.parent = REPORT_FORMAT_VERSION, actor, actor
    source.status, source.pending = "complete", False
    long_text = "Long answer and migrated task detail. " * 100
    source.proposal = {"summary": "Source", "answer_html": long_text, "actions": [
        {"type": "update_task", "data": {"changes": {"description": long_text}}}
    ]}
    source.result = {"status": "complete", "actions": [{"status": "skipped", "note": long_text}]}
    source.input_files = []
    link_correction(correction, source, actor)
    correction.db.exclude_from_indexes = correction.exclude_from_index
    encoded = entity_to_protobuf(correction.db)
    snapshot = encoded.properties["correction"]
    assert snapshot.exclude_from_indexes
    proposal = snapshot.entity_value.properties["proposal"].entity_value
    answer = proposal.properties["answer_html"]
    assert len(answer.string_value.encode()) > 1500
    assert answer.exclude_from_indexes
    action = proposal.properties["actions"].array_value.values[0].entity_value
    description = action.properties["data"].entity_value.properties["changes"].entity_value.properties["description"]
    assert description.exclude_from_indexes
    result = snapshot.entity_value.properties["result"].entity_value
    note = result.properties["actions"].array_value.values[0].entity_value.properties["note"]
    assert note.exclude_from_indexes
    restored = entity_from_protobuf(encoded)
    assert restored["correction"]["proposal"] == source.proposal
    assert restored["correction"]["result"] == source.result


def test_editable_page_exposes_round_trip_markdown_only_in_edit_view(monkeypatch):
    from lagniappe.core.tools.ai.function_definitions.get_entity import execute_get_entity
    from lagniappe.core.definitions import Action
    from lagniappe.core.tools.files.html import render_markdown, sanitize_html

    actor, _task, _form, page = case()
    monkeypatch.setattr("lagniappe.core.entities.page.url_for", lambda endpoint, **kwargs: "/pages/test")
    source = ('<h2>Reading</h2><p>Visit <a href="/notes">notes</a>.</p>'
              '<ul><li>One</li><li>Two</li></ul>'
              '<table><thead><tr><th>Name</th></tr></thead><tbody><tr><td>First</td></tr></tbody></table>')
    monkeypatch.setattr(Entities, "fetch_one", lambda *_args, **_kwargs: page)
    monkeypatch.setattr(page.properties.document, "_source_html", source)
    monkeypatch.setattr(page, "allowed", lambda *_args, **_kwargs: True)
    assert "page_document_markdown" not in execute_get_entity({"id": page.urlsafe_key}, actor)
    result = execute_get_entity({"id": page.urlsafe_key, "view": "edit"}, actor)
    assert result["page_document_markdown_complete"] is True
    text = result["page_document_markdown"]
    assert "## Reading" in text and "[notes](/notes)" in text and "| First |" in text
    assert render_markdown(text) == sanitize_html(source)
    monkeypatch.setattr(page, "allowed", lambda action, *args, **kwargs: action == Action.VIEW)
    assert "page_document_markdown" not in execute_get_entity({"id": page.urlsafe_key, "view": "edit"}, actor)


def test_edit_projection_identifies_partial_rich_and_oversized_documents():
    from lagniappe.core.tools.ai.page_document import document_edit_projection, MAX_EDIT_MARKDOWN_BYTES
    table = '<table><tbody><tr><td colspan="2">Spanning</td></tr></tbody></table>'
    assert document_edit_projection(table, has_snapshot=True) == {
        "page_document_markdown": table,
        "page_document_markdown_complete": True,
        "page_document_markdown_truncated": False,
    }
    link = '<p><a href="/notes" target="_self" rel="external">Link</a></p>'
    assert not document_edit_projection(link, has_snapshot=True)["page_document_markdown_complete"]
    partial = document_edit_projection('<p>Keep this</p><img src="/image">', has_snapshot=True)
    assert partial["page_document_markdown_complete"] is False
    assert partial["page_document_markdown"] == "Keep this"
    large = document_edit_projection("<p>" + "界" * MAX_EDIT_MARKDOWN_BYTES + "</p>", has_snapshot=True)
    assert large["page_document_markdown_truncated"] is True
    assert large["page_document_markdown_complete"] is False
    assert len(large["page_document_markdown"].encode()) <= MAX_EDIT_MARKDOWN_BYTES
    assert not document_edit_projection(None, has_snapshot=True)["page_document_markdown_complete"]


def test_prepare_entity_updates_reuses_loaded_by_id_without_refetching(monkeypatch):
    from lagniappe.core.tools.ai.reporting.entity_updates import prepare_entity_updates
    from lagniappe.core.tools.ai.reporting.execution.actions import references as action_references

    actor, _task, _form, page = case()
    monkeypatch.setattr(page, "allowed", lambda *_args, **_kwargs: True)
    page.properties.categories._value = []
    page.properties.form._value = None
    monkeypatch.setattr(
        action_references,
        "_fetch_report_entity",
        lambda *_args, **_kwargs: pytest.fail("should reuse loaded_by_id"),
    )
    proposal = {
        "summary": "Update page",
        "confidence": 1.0,
        "actions": [
            {
                "id": "u1",
                "type": "update_page",
                "data": {
                    "entity": page.urlsafe_key,
                    "changes": {"description": "Updated synopsis"},
                },
            }
        ],
    }
    prepared = prepare_entity_updates(
        proposal, actor, loaded_by_id={page.urlsafe_key: page}
    )
    assert prepared["actions"][0]["_entity_update"]["after"]["description"] == "Updated synopsis"


def test_prepare_page_image_actions_verifies_unique_sources_in_action_order(monkeypatch):
    from lagniappe.core.tools.ai.reporting import page_images

    actor, _task, _form, page_a = case()
    page_b = entity("PAGE", "page-b")
    page_c = entity("PAGE", "page-c")
    file_1 = entity("FILE", "file-1")
    file_2 = entity("FILE", "file-2")
    for record in (page_a, page_b, page_c, file_1, file_2):
        monkeypatch.setattr(record, "allowed", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(page_a, "get_asset", lambda *_a, **_k: None)
    monkeypatch.setattr(page_b, "get_asset", lambda *_a, **_k: SimpleNamespace(path="old.jpg"))
    monkeypatch.setattr(page_c, "get_asset", lambda *_a, **_k: None)

    verified = []

    def fake_verify(source):
        verified.append(source.urlsafe_key)
        return b"bytes", "image/png" if source is file_1 else "image/jpeg"

    monkeypatch.setattr(page_images, "read_and_verify_page_image_file", fake_verify)
    loaded = {r.urlsafe_key: r for r in (page_a, page_b, page_c, file_1, file_2)}
    proposal = {
        "summary": "Set posters",
        "confidence": 1.0,
        "actions": [
            {"id": "a1", "type": "set_page_image", "data": {"page": page_a.urlsafe_key, "file": file_1.urlsafe_key}},
            {"id": "a2", "type": "set_page_image", "data": {"page": page_b.urlsafe_key, "file": file_2.urlsafe_key}},
            {"id": "a3", "type": "set_page_image", "data": {"page": page_c.urlsafe_key, "file": file_1.urlsafe_key}},
        ],
    }
    page_images.prepare_page_image_actions(proposal, actor, loaded_by_id=loaded)
    assert sorted(verified) == sorted([file_1.urlsafe_key, file_2.urlsafe_key])
    assert proposal["actions"][0]["_page_image"] == {"replaces_existing": False, "content_type": "image/png"}
    assert proposal["actions"][1]["_page_image"] == {"replaces_existing": True, "content_type": "image/jpeg"}
    assert proposal["actions"][2]["_page_image"] == {"replaces_existing": False, "content_type": "image/png"}


@pytest.mark.unit
def test_reopen_task_followed_by_update_task_simulates_and_wires_dependency(monkeypatch):
    from datetime import UTC, datetime
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.ai.reporting import entity_updates

    page_row = DatastoreEntity(Key("instances", 10, project="test-project"))
    page_row.update(
        {"type": "page", "name": "Pump Room", "hash": "pumproom0001", "active": True}
    )
    page = Entities.PAGE(page_row)

    task_row = DatastoreEntity(Key("instances", 11, project="test-project"))
    task_row.update(
        {
            "type": "task",
            "name": "Pump Inspection",
            "hash": "pumpinsp0001",
            "active": True,
            "completed": True,
            "completed_on": datetime(2026, 12, 1, tzinfo=UTC),
            "due_date": datetime(2026, 12, 1, tzinfo=UTC),
            "page": page.key,
        }
    )
    task = Entities.TASK(task_row)
    task.attach({page.key: page}, resolved_keys={page.key})
    task.allowed = lambda action, user=None: True  # type: ignore[method-assign]
    user = SimpleNamespace(
        key="u1",
        is_authenticated=True,
        is_admin=True,
        is_owner=True,
        has_permission=lambda _entity, _action: True,
    )

    monkeypatch.setattr(
        entity_updates.Entities,
        "fetch",
        staticmethod(lambda *ids, **_kw: [task]),
    )

    proposal = {
        "summary": "Reopen and rename task",
        "actions": [
            {"id": "reopen_1", "type": "reopen_task", "data": {"task": task.urlsafe_key}},
            {
                "id": "update_1",
                "type": "update_task",
                "data": {
                    "entity": task.urlsafe_key,
                    "changes": {"name": "Pump Inspection v2"},
                },
            },
        ],
    }

    entity_updates.prepare_entity_updates(proposal, user)  # type: ignore[arg-type]
    update_action = proposal["actions"][1]
    assert "reopen_1" in (update_action.get("depends_on") or [])
    assert update_action["_entity_update"]["after"]["name"] == "Pump Inspection v2"


@pytest.mark.unit
def test_copy_entity_preserves_reopen_completion_transition_for_same_batch_update():
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.entity_patches import _copy_entity
    from lagniappe.core.tools.forms.definitions import (
        _completion_projection,
        validate_completion_write,
    )

    task_row = DatastoreEntity(Key("instances", 905, project="test-project"))
    task_row.update({"type": "task", "name": "Pump", "completed": False})
    task = Entities.TASK(task_row)
    persisted = {
        "completed": True,
        "completed_submission": {"version": 1},
        "completed_on": None,
    }
    task._completion_transition = {"action": "reopen", "envelope": {"version": 1}}
    task._completion_write_guards = [(task.key, _completion_projection(persisted))]

    copied = _copy_entity(task)
    assert copied._completion_transition == task._completion_transition
    assert copied._completion_write_guards == task._completion_write_guards
    validate_completion_write(copied, persisted)
