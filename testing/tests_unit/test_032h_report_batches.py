"""Report batches share working entities and atomically publish their receipts."""
from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace

import pytest
from google.cloud.datastore import Entity as StoredEntity, Key

from lagniappe.core.definitions import MutationOperation, MutationEffectType
from lagniappe.core.entities import Entities
from lagniappe.core.exceptions import MutationConflict, ValidationError
from lagniappe.core.tools.ai.external.presentation import public_execution_receipt
from lagniappe.core.tools.ai.reporting.entity_updates import prepare_entity_updates
from lagniappe.core.tools.ai.reporting.execution import batch as batches, runner
from lagniappe.core.tools.ai.reporting.execution.actions.base import ReportActionAdapter
from lagniappe.core.tools.cache import documents
from lagniappe.core.tools.document_crdt import append_fragment
from lagniappe.core.properties.common_assets import Document
from lagniappe.core.mutations import plan_mutation
from lagniappe.core.tools.database import utility as database_utility
from testing.utility.ai_report_fakes import _patch_fake_keys, _test_file, _test_user
from testing.utility.test_entities import TestEntities

pytestmark = pytest.mark.unit


def clone(item):
    result = type(item)(dict(item.test_spec)) if getattr(item, "_testing", False) else type(item)(item.key)
    result._key = item.key
    result._db = deepcopy(item.db)
    if hasattr(item, "test_spec"):
        result.test_spec = dict(item.test_spec)
    for relation in item.relations:
        if relation.attached_entities:
            result.properties[relation.id].attach(item.related_entities)
    if item.entity_kind == "report":
        result.result = deepcopy(item.result)
        result.proposal = deepcopy(item.proposal)
        result.status, result.pending = item.status, item.pending
    if item.entity_kind in {"page", "project"}:
        result.properties.document._html = item.properties.document._html
        result.properties.document._ydoc = item.properties.document._ydoc
    return result


def setup_case(monkeypatch, actions, initial=()):
    _patch_fake_keys(monkeypatch)
    actor = _test_user("batch-owner")
    report = TestEntities.get("REPORT", {
        "name": "Batch report", "hash": "batch-report", "parent": actor,
        "user": actor, "status": "ready", "pending": False,
        "proposal": {"summary": "Batch changes", "confidence": 1, "actions": actions},
    })
    state = SimpleNamespace(report=report, actor=actor, rows={}, commits=[], events=[], reads=[], fail=None)
    for item in (*initial, report):
        state.rows[item.urlsafe_key] = clone(item)

    def fetch(identifier, **kwargs):
        if hasattr(identifier, "db"):
            return identifier
        state.reads.append(identifier)
        key = getattr(identifier, "name", identifier)
        return clone(state.rows[key]) if key in state.rows else None

    def save(*entities):
        edits = [item for item in entities if item.entity_kind != "report"]
        if edits and state.fail == "before":
            state.fail = None
            raise MutationConflict("Rejected test batch")
        staged = list(entities)
        for intent in state.report.mutation_intents:
            if intent.entity is not None and intent.entity not in staged:
                staged.append(intent.entity)
        # Copy the complete write set before accepting any of it.
        rows = {item.urlsafe_key: clone(item) for item in staged}
        state.rows.update(rows)
        state.commits.append(tuple(staged))
        state.events.append("commit" if edits or state.report.mutation_intents else "report")
        if edits and state.fail in {"after", "replaced"}:
            if state.fail == "replaced":
                state.rows[state.report.urlsafe_key].db["execution_commit"] = "another-commit"
            state.fail = None
            raise TimeoutError("Lost commit response")

    monkeypatch.setattr(Entities, "fetch_one", fetch)
    monkeypatch.setattr(Entities, "save", save)
    return state


def create(kind, name, **data):
    return {"id": name, "type": "create_" + kind, "data": {"name": name, **data}}


def test_reviewed_form_fields_and_custom_ids_survive_execution(monkeypatch):
    page_fields = [
        {"id": "field_text", "type": "text", "title": "Notes"},
        {"id": "items", "type": "table", "title": "Items", "columns": [
            {"id": "col_item", "type": "input"}, {"id": "col_count", "type": "number"},
        ]},
    ]
    task_fields = [
        {"id": "checklist", "type": "todo", "title": "Checklist"},
        {"id": "sign_here", "type": "signature", "title": "Sign here"},
    ]
    state = setup_case(monkeypatch, [
        create("form", "page-form", form_type="page", schema=page_fields),
        create("form", "task-form", form_type="task", schema=task_fields),
    ])
    proposed = deepcopy(state.report.proposal)
    result = runner.run_report(state.report, state.actor)
    assert result["status"] == "complete", state.report.error
    page, task = [state.rows[row["entity"]["id"]] for row in result["actions"]]
    assert [(field["id"], field["type"]) for field in page.schema] == [("field_text", "input"), ("items", "table")]
    assert [(col["id"], col["input"]) for col in page.schema[1]["columns"]] == [("col_item", "text"), ("col_count", "number")]
    assert task.schema == task_fields
    assert state.report.proposal == proposed


def test_create_batch_reserves_one_key_per_output_and_reuses_receipts(monkeypatch):
    actions = []
    for i in range(10):
        actions.extend([create("page", f"page{i}"),
                        create("task", f"task{i}a", page_action=f"page{i}"),
                        create("task", f"task{i}b", page_action=f"page{i}")])
    state = setup_case(monkeypatch, actions)
    allocate = database_utility.create_keys
    reservations = []

    def reserve(kind, parent, count):
        keys = allocate(kind, parent, count)
        reservations.append(keys)
        return keys

    monkeypatch.setattr(database_utility, "create_keys", reserve)
    monkeypatch.setattr(database_utility, "create_key", lambda *_: pytest.fail("Construction allocated an extra key"))
    result = runner.run_report(state.report, state.actor)
    assert result["status"] == "complete", state.report.error
    assert [len(keys) for keys in reservations] == [30]
    assert {record["output_key"] for record in result["actions"]} == {key.name for key in reservations[0]}
    for i in range(10):
        page_id = result["actions"][i * 3]["entity"]["id"]
        for record in result["actions"][i * 3 + 1:i * 3 + 3]:
            assert state.rows[record["entity"]["id"]].page.urlsafe_key == page_id
    assert runner.run_report(state.report, state.actor) == result
    assert len(reservations) == 1


def test_create_key_batches_are_bounded_and_keep_parent_groups_separate(monkeypatch):
    actions = [create("project", "first"), create("project", "second"),
               create("model_task", "first_model", project_action="first"),
               create("model_task", "second_model", project_action="second")]
    actions.extend(create("page", f"page{i}") for i in range(60))
    actions.append({**create("page", "skipped"), "skip": True})
    state = setup_case(monkeypatch, actions)
    allocate = database_utility.create_keys
    calls = []

    def reserve(kind, parent, count):
        calls.append((kind, parent, count))
        return allocate(kind, parent, count)

    monkeypatch.setattr(database_utility, "create_keys", reserve)
    result = runner.run_report(state.report, state.actor)
    assert result["status"] == "complete", state.report.error
    assert sum(count for _, _, count in calls) == 64
    assert max(count for _, _, count in calls) <= 50
    parents = {parent.name for kind, parent, count in calls if kind == "model"}
    assert parents == {result["actions"][i]["output_key"] for i in (0, 1)}
    assert result["actions"][-1]["status"] == "skipped"


def test_report_inputs_isolate_attachment_changes_from_retries(monkeypatch):
    _patch_fake_keys(monkeypatch)
    page = TestEntities.get("PAGE", {"hash": "input-owner-page"})
    task = TestEntities.get("TASK", {"hash": "input-owner-task"})
    task.page = page
    file = _test_file("batch-input.pdf")
    file.move_to(task)
    file._mutation_intents = []
    target = TestEntities.get("PAGE", {"hash": "input-destination"})
    workspace = batches.WorkingEntities()

    staged = workspace.copy_input(file)
    assert staged is workspace.copy_input(file)
    assert staged.task is not task
    assert staged.task.page is not page
    assert staged.task.files == [staged]
    staged.summary = "Uncommitted summary"
    staged.move_to(target)

    assert file.summary is None
    assert file.owner is task
    assert task.files == [file]
    assert file.mutation_intents == []
    retried = batches.WorkingEntities().copy_input(file)
    assert retried.owner.key == task.key
    assert retried.task.files == [retried]
    assert retried.summary is None


def test_dependent_creations_share_one_commit(monkeypatch):
    actions = [create("project", "project"), create("model_task", "model", project_action="project"),
               create("form", "form", form_type="task", schema=[{"id": "notes", "type": "textarea", "title": "Notes"}]),
               {"id": "assign_form", "type": "update_model_task", "data": {"entity": "$model", "changes": {"form": "$form"}}},
               {"id": "describe", "type": "update_project", "data": {"entity": "$project", "changes": {"description": "Shared project"}}},
               create("model_task", "second_model", project_action="project"),
               create("category", "category")]
    for i in range(3):
        actions.extend([create("page", f"page{i}", category_action="category"),
                        create("task", f"task{i}", page_action=f"page{i}", project_action="project", model_action="model", submission={"notes": "Keep"})])
    state = setup_case(monkeypatch, actions)
    prepare_entity_updates(state.report.proposal, state.actor)
    result = runner.run_report(state.report, state.actor)
    assert result["status"] == "complete", state.report.error
    commits = [items for items in state.commits if len(items) > 1]
    assert len(commits) == 1
    items = commits[0]
    assert len({item.key for item in items}) == len(items)
    form = next(item for item in items if item.entity_kind == "form")
    model = next(item for item in items if item.entity_kind == "model" and item.name == "model")
    assert sorted(item.order for item in items if item.entity_kind == "model") == [1, 2]
    assert model.form.key == form.key
    tasks = [item for item in items if item.entity_kind == "task"]
    assert len(tasks) == 3
    assert all(task.model is model and task.form is form for task in tasks)
    assert all(task.submission == {"notes": "Keep"} for task in tasks)
    assert state.rows[state.report.urlsafe_key].result["status"] == "complete"
    assert runner.run_report(state.report, state.actor) == result
    assert len([items for items in state.commits if len(items) > 1]) == 1


def test_updates_reuse_loaded_entities_and_merge_final_state(monkeypatch):
    project = TestEntities.get("PROJECT", {"name": "Original", "hash": "original-project", "description": "Keep"})
    project.description = "Keep"
    state = setup_case(monkeypatch, [], (project,))
    workspace = batches.WorkingEntities()
    first = workspace.resolve(project.urlsafe_key)
    assert workspace.resolve(project.urlsafe_key) is first
    assert len(state.reads) == 1
    revised = clone(first)
    revised.name = "Revised"
    workspace.remember(revised)
    assert workspace.resolve(project.urlsafe_key) is revised
    assert revised.description == "Keep"
    assert len(state.reads) == 1
    state.rows["short-reference"] = clone(project)
    assert workspace.resolve("short-reference") is revised
    assert workspace.resolve("short-reference").name == "Revised"
    assert len(state.reads) == 2
    from lagniappe.core.tools.ai.reporting.entity_updates import _comparison
    assert _comparison({"id": project.urlsafe_key, "name": ""}, workspace) == project.urlsafe_key


def test_shared_category_form_patches_merge_without_full_owner_save(monkeypatch):
    def make(kind, name):
        row = StoredEntity(key=Key("models", name, project="test-project"))
        row.update(type=kind, name=name, hash=name)
        return getattr(Entities, kind.upper())(row)
    category = make("category", "shared-category")
    pages, forms, actions = [], [], []
    for i in range(2):
        page, form = make("page", f"page{i}"), make("form", f"form{i}")
        page.model = category
        form.form_type = "page"
        form.schema = [{"id": "notes", "type": "textarea", "title": "Notes"}]
        pages.append(page)
        forms.append(form)
        actions.append({"id": f"update{i}", "type": "update_page", "data": {
            "entity": page.urlsafe_key, "changes": {"form": form.urlsafe_key, "submission": {"notes": f"Notes {i}"}},
        }})
    state = setup_case(monkeypatch, actions, (category, *pages, *forms))
    prepare_entity_updates(state.report.proposal, state.actor)
    assert runner.run_report(state.report, state.actor)["status"] == "complete", state.report.error
    saved_pages = [item for item in state.commits[-1] if item.entity_kind == "page"]
    assert len(saved_pages) == 2
    assert saved_pages[0].model is saved_pages[1].model
    plan = plan_mutation(MutationOperation.SAVE, *saved_pages, registry=Entities)
    write = next(effect for effect in plan.effects if effect.effect is MutationEffectType.UPSERT and effect.entity.key == category.key)
    assert set(write.property_mask) == {"forms", "modified"}
    assert set(write.entity.properties.forms.keys) == {form.key for form in forms}


@pytest.mark.parametrize("failure", ["before", "after", "replaced"])
def test_batch_failure_and_ambiguous_commit_do_not_duplicate_creations(monkeypatch, failure):
    state = setup_case(monkeypatch, [create("project", "first"), create("project", "second")])
    state.fail = failure
    if failure == "replaced":
        from lagniappe.core.tools.deferred_jobs.errors import DeferredJobInfrastructureError
        with pytest.raises(DeferredJobInfrastructureError, match="Another batch"):
            runner.run_report(state.report, state.actor)
        saved = state.rows[state.report.urlsafe_key]
        assert saved.result["status"] == "complete"
        assert saved.db["execution_commit"] == "another-commit"
        state.report = clone(saved)
    result = runner.run_report(state.report, state.actor)
    if failure == "before":
        assert result["status"] == "failed"
        assert not any(item.entity_kind == "project" for item in state.rows.values())
        assert result["actions"][1]["status"] == "pending"
        receipt = public_execution_receipt(state.report, state.actor)
        first, second = receipt["actions"]
        assert first["id"] == "first" and first["status"] == "failed"
        assert "batch" in first["reason"] and "changed" in first["reason"]
        assert "Rejected test batch" not in str(receipt)
        assert "reason" not in second
        result = runner.run_report(state.report, state.actor)
    assert result["status"] == "complete", state.report.error
    assert all("failure" not in row for row in result["actions"])
    assert sorted(item.name for item in state.rows.values() if item.entity_kind == "project") == ["first", "second"]
    assert len([items for items in state.commits if len(items) > 1]) == 1


@pytest.mark.parametrize("message,status", [
    ("You do not have permission to edit private-target.", "failed"),
    ("Referenced entity not found: private-target", "skipped"),
])
def test_get_plan_explains_action_failures_and_dependent_skips(monkeypatch, message, status):
    state = setup_case(monkeypatch, [
        create("project", "first"), {**create("project", "second"), "depends_on": ["first"]},
    ])

    def reject(*args, **kwargs):
        raise ValidationError(message)

    monkeypatch.setattr(ReportActionAdapter, "apply", reject)
    runner.run_report(state.report, state.actor)
    receipt = public_execution_receipt(state.report, state.actor)
    first, second = receipt["actions"]
    assert first["status"] == status
    assert ("permissions" if status == "failed" else "references") in first["reason"]
    if status == "skipped":
        assert second["status"] == "skipped" and "earlier action" in second["reason"]
    else:
        assert second["status"] == "pending" and "reason" not in second
    assert "private-target" not in str(receipt)


def test_documents_upload_before_combined_commit_and_publish_after(monkeypatch):
    actions = [create("category", "category")]
    for i in range(10):
        actions.extend([create("page", f"page{i}", category_action="category"),
                        {"id": f"doc{i}", "type": "append_page_document", "data": {"page": f"$page{i}", "document_markdown": f"Document {i}", "document": f"<p>Document {i}</p>"}}])
    state = setup_case(monkeypatch, actions)
    submitted = deepcopy(state.report.proposal)

    def upload(document, *, html, ydoc):
        state.events.append("upload")
        document._html, document._ydoc = html, ydoc
        document.entity.assets["document"] = {"type": "html", "path": f"document-{len(state.events)}", "fingerprint": hashlib.md5(html.encode()).hexdigest()}
        document.entity.db["assets"] = json.dumps(document.entity.assets)

    monkeypatch.setattr(Document, "save", upload)
    monkeypatch.setattr(documents, "publish_document_checkpoint", lambda *_args, **_kwargs: state.events.append("publish"))
    result = runner.run_report(state.report, state.actor)
    assert result["status"] == "complete", state.report.error
    assert state.events == ["report", *(["upload"] * 10), "commit", *(["publish"] * 10), "report"]
    pages = [item for item in state.rows.values() if item.entity_kind == "page"]
    assert len(pages) == 10
    assert all(page.assets.get("document") for page in pages)
    assert len([items for items in state.commits if len(items) > 1]) == 1
    assert state.report.proposal == submitted
    assert state.rows[state.report.urlsafe_key].proposal == submitted
    assert runner.run_report(state.report, state.actor) == result
    assert len([items for items in state.commits if len(items) > 1]) == 1


def test_batch_boundaries_resume_without_replaying_completed_work(monkeypatch):
    state = setup_case(monkeypatch, [create("project", "first"), create("project", "second"), create("project", "third")])
    monkeypatch.setattr(batches, "MAX_BATCH_ACTIONS", 2)
    original = ReportActionAdapter.apply
    def fail_third(adapter, action, *args, **kwargs):
        if action["id"] == "third":
            raise RuntimeError("Interrupted preparation")
        return original(adapter, action, *args, **kwargs)
    monkeypatch.setattr(ReportActionAdapter, "apply", fail_third)
    result = runner.run_report(state.report, state.actor)
    assert [record["status"] for record in result["actions"]] == ["complete", "complete", "failed"]
    first_ids = {key for key, item in state.rows.items() if item.entity_kind == "project"}
    monkeypatch.setattr(ReportActionAdapter, "apply", original)
    # Simulate another process loading the saved report before Retry.
    report = clone(state.rows[state.report.urlsafe_key])
    state.report = report
    assert runner.run_report(report, state.actor)["status"] == "complete"
    assert first_ids <= {key for key, item in state.rows.items() if item.entity_kind == "project"}
    assert len([item for item in state.rows.values() if item.entity_kind == "project"]) == 3


def test_lost_intermediate_commit_resumes_from_saved_receipt(monkeypatch):
    from lagniappe.core.tools.deferred_jobs.errors import DeferredJobInfrastructureError
    state = setup_case(monkeypatch, [create("project", "first"), create("project", "second"), create("project", "third")])
    monkeypatch.setattr(batches, "MAX_BATCH_ACTIONS", 2)
    state.fail = "after"
    with pytest.raises(DeferredJobInfrastructureError, match="batch was saved"):
        runner.run_report(state.report, state.actor)
    saved = state.rows[state.report.urlsafe_key]
    assert [record["status"] for record in saved.result["actions"]] == ["complete", "complete", "pending"]
    state.report = clone(saved)
    assert runner.run_report(state.report, state.actor)["status"] == "complete"
    assert sorted(item.name for item in state.rows.values() if item.entity_kind == "project") == ["first", "second", "third"]


def test_document_publication_retries_without_reapplying_changes(monkeypatch):
    from lagniappe.core.tools.deferred_jobs.errors import DeferredJobInfrastructureError
    actions = [create("category", "category"), create("page", "page", category_action="category", document="<p>Keep</p>")]
    state = setup_case(monkeypatch, actions)
    def upload(document, *, html, ydoc):
        document._html, document._ydoc = html, ydoc
        document.entity.assets["document"] = {"type": "html", "path": "uploaded", "fingerprint": hashlib.md5(html.encode()).hexdigest()}
        document.entity.db["assets"] = json.dumps(document.entity.assets)
    monkeypatch.setattr(Document, "save", upload)
    monkeypatch.setattr(documents, "publish_document_checkpoint", lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("Redis unavailable")))
    with pytest.raises(DeferredJobInfrastructureError, match="publication"):
        runner.run_report(state.report, state.actor)
    saved = state.rows[state.report.urlsafe_key]
    assert saved.result["status"] == "complete"
    assert len(saved.db["execution_documents"]) == 1
    assert len([items for items in state.commits if len(items) > 1]) == 1
    monkeypatch.setattr(documents, "publish_document_checkpoint", lambda *_args, **_kwargs: None)
    state.report = clone(saved)
    assert runner.run_report(state.report, state.actor)["status"] == "complete"
    assert state.rows[state.report.urlsafe_key].db["execution_documents"] == []
    assert len([items for items in state.commits if len(items) > 1]) == 1


def test_concurrent_document_edit_rejects_uncommitted_batch(monkeypatch):
    baseline, _ = append_fragment(None, "<p>Original</p>", "baseline")
    pages = [TestEntities.get("PAGE", {"name": f"Existing {i}", "hash": f"existing-document-{i}"}) for i in range(2)]
    actions = [create("project", "project")]
    for i, page in enumerate(pages):
        page.properties.document._html = "<p>Original</p>"
        page.properties.document._ydoc = baseline
        actions.append({"id": f"append{i}", "type": "append_page_document",
                        "data": {"page": page.urlsafe_key, "document": "<p>Additional</p>"}})
    state = setup_case(monkeypatch, actions, pages)
    def upload(document, *, html, ydoc):
        document._html, document._ydoc = html, ydoc
        state.events.append("upload")
    def current(_id, *, seed, reconcile):
        assert reconcile is False
        changed = state.events.count("upload") == 2 and _id == pages[1].properties.document.sync_id
        return {**seed, "updates": [{"update": "concurrent"}] if changed else []}
    monkeypatch.setattr(Document, "save", upload)
    monkeypatch.setattr(documents, "current_document_state", current)
    monkeypatch.setattr(documents, "publish_document_checkpoint", lambda *_args, **_kwargs: pytest.fail("Rejected document must not publish"))
    result = runner.run_report(state.report, state.actor)
    assert result["status"] == "failed"
    assert "Document changed" in state.report.error
    assert not any(item.entity_kind == "project" for item in state.rows.values())
    assert all(state.rows[page.urlsafe_key].properties.document.ydoc == baseline for page in pages)
    assert state.rows[state.report.urlsafe_key].db["execution_documents"] == []
    assert state.report.mutation_intents == []


def test_linked_page_from_earlier_update_does_not_poison_later_actions_or_task_restrictions(monkeypatch):
    def make(kind, name):
        row = StoredEntity(key=Key("models", name, project="test-project"))
        row.update(type=kind, name=name, hash=name)
        return getattr(Entities, kind.upper())(row)

    category = make("category", "world-category")
    page_form = make("form", "location-form")
    page_form.form_type = "page"
    page_form.schema = [{"id": "notes", "type": "textarea", "title": "Notes"}]
    page_form.db["restricted_to"] = ["group-editors"]

    hub_page = make("page", "hub-page")
    hub_page.model = category
    hub_page.form = page_form

    target_page = make("page", "target-page")
    target_page.model = category
    target_page.form = page_form

    # Simulate Fetch.direct() on hub_page: its linked_pages contain a depth-0
    # target_page whose form/model keys exist in db but are not yet loaded.
    shallow_target = make("page", "target-page")
    shallow_target._db = deepcopy(target_page.db)
    assert not shallow_target.properties.form.is_set
    hub_page.linked_pages = [shallow_target]

    existing_task = make("task", "existing-task")
    existing_task.page = hub_page

    actions = [
        {
            "id": "update_hub",
            "type": "update_page",
            "data": {"entity": hub_page.urlsafe_key, "changes": {"description": "Hub overview"}},
        },
        {
            "id": "update_target",
            "type": "update_page",
            "data": {"entity": target_page.urlsafe_key, "changes": {"submission": {"notes": "Updated lore"}}},
        },
        {
            "id": "move_existing",
            "type": "move_task",
            "data": {"task": existing_task.urlsafe_key, "to_page": target_page.urlsafe_key},
        },
        create("task", "created-task", page=target_page.urlsafe_key),
    ]
    state = setup_case(monkeypatch, actions, (category, page_form, hub_page, target_page, existing_task))
    # Preserve the shallow linked_page on the stored hub_page row (clone() copies attached relations).
    state.rows[hub_page.urlsafe_key].linked_pages = [shallow_target]

    prepare_entity_updates(state.report.proposal, state.actor)
    result = runner.run_report(state.report, state.actor)

    assert result["status"] == "complete", state.report.error
    assert [row["status"] for row in result["actions"]] == ["complete"] * 4

    committed = state.commits[-1]
    saved_hub = next(item for item in committed if item.key == hub_page.key)
    saved_target = next(item for item in committed if item.key == target_page.key)
    saved_tasks = [item for item in committed if item.entity_kind == "task"]

    assert saved_target.submission == {"notes": "Updated lore"}
    assert saved_hub.linked_pages == [saved_target]
    assert len(saved_tasks) == 2
    for task in saved_tasks:
        assert task.page is saved_target
        assert task.page.properties.form.is_set
        assert task.page.form.key == page_form.key
        # Post-commit restriction diffing reads task.restricted_to -> page.form.
        assert task.restricted_to == {"page_form": ["group-editors"]}


def test_resolve_hydrates_cached_shallow_entity_in_place_without_losing_staged_edits(monkeypatch):
    def make(kind, name):
        row = StoredEntity(key=Key("models", name, project="test-project"))
        row.update(type=kind, name=name, hash=name)
        return getattr(Entities, kind.upper())(row)

    category = make("category", "hydrated-category")
    page_form = make("form", "hydrated-form")
    page_form.form_type = "page"
    page_form.db["restricted_to"] = ["group-dm"]

    staged_page = make("page", "staged-page")
    staged_page.db["model"] = category.key
    staged_page.db["form"] = page_form.key
    staged_page.description = "Staged edit"
    assert not staged_page.properties.form.is_set

    workspace = batches.WorkingEntities()
    workspace.remember(staged_page)

    hydrated_calls = []

    def fake_fetch_one(identifier, *, request):
        hydrated_calls.append((identifier, request))
        if identifier is staged_page:
            staged_page.attach({category.key: category, page_form.key: page_form})
            return staged_page
        return None

    monkeypatch.setattr(Entities, "fetch_one", fake_fetch_one)

    resolved = workspace.resolve(staged_page.urlsafe_key)

    assert resolved is staged_page
    assert len(hydrated_calls) == 1
    assert staged_page.description == "Staged edit"
    assert staged_page.properties.form.is_set
    assert staged_page.restricted_to == {"page_form": ["group-dm"]}
