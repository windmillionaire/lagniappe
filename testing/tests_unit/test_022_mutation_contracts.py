"""Executable entity mutation contract and ordering regressions."""

from datetime import datetime, UTC
from copy import deepcopy

from google.cloud import datastore
import pytest

from lagniappe.core.definitions import (
    MutationEffect,
    MutationEffectType,
    MutationIntent,
    MutationOperation,
    MutationPhase,
    MutationPlan,
)
from lagniappe.core.definitions.mutation_contracts import (
    ENTITY_MUTATION_CONTRACTS,
)
from lagniappe.core.entities import Entities
from lagniappe.core.entities.notification import Notification
from lagniappe.core.entities.deferred_job import DeferredJob
from lagniappe.core.entities.user import User
from lagniappe.core.mutations import (
    execute_mutation,
    plan_document_checkpoint,
    plan_document_parent_touch,
    plan_mutation,
    plan_root,
    registered_kinds,
)
from lagniappe.core.mutations import executor as mutation_executor
from lagniappe.core import mutations as mutation_planning
from lagniappe.core.mutations.delete import DeleteCollector, Survivor, _merge_survivors
from testing.utility import mutation_contracts
from testing.utility.test_entities import TestEntities


pytestmark = pytest.mark.unit


class SaveDB(dict):
    pass


def _writes(plan):
    return [
        effect
        for effect in plan.effects
        if effect.effect in {MutationEffectType.UPSERT, MutationEffectType.UNLINK}
    ]


def _saved_permission_form(monkeypatch, *, name, identity):
    """Use a valid saved empty definition while isolating its storage lookup."""
    row = datastore.Entity(key=datastore.Key("models", identity, project="test-project"))
    row.update(type="form", form_type="task", hash=identity, name=name,
               schema="[]", schema_format=1)
    form = Entities.FORM(row)
    form.properties.version.update()
    saved = deepcopy(form.db)
    monkeypatch.setattr(Entities, "fetch_one", lambda key, *, request: (
        Entities.FORM(deepcopy(saved)) if key == form.key else None
    ))
    return form


@pytest.mark.parametrize("report_first", [False, True])
def test_mutation_write_order_preserves_distinct_roots_and_dependencies(report_first):
    user = TestEntities.get("USER", {"hash": "ordered-report-user"})
    page = TestEntities.get("PAGE", {"hash": "ordered-file-page"})
    detached = TestEntities.get("FILE", {"hash": "ordered-detached-file"})
    attached = TestEntities.get("FILE", {"hash": "ordered-attached-file"})
    attached.page = page
    report = TestEntities.get("REPORT", {
        "hash": "ordered-report", "parent": user, "user": user,
    })
    roots = (report, detached, attached) if report_first else (detached, attached, report)

    plan = plan_mutation(MutationOperation.SAVE, *roots, registry=Entities)

    keys = [effect.entity.key for effect in _writes(plan)]
    assert len(keys) == len(set(keys))
    assert set(keys) == {detached.key, attached.key, page.key, report.key, user.key}
    assert keys.index(page.key) < keys.index(attached.key)


def test_report_save_does_not_touch_input_files(monkeypatch):
    user = TestEntities.get("USER", {"hash": "report-planner-user"})
    file = TestEntities.get("FILE", {"hash": "report-planner-file"})
    report = TestEntities.get("REPORT", {"hash": "report-planner", "parent": user, "user": user})
    report.input_files = [file]
    monkeypatch.setattr(Entities, "fetch", lambda *_args, **_kwargs: pytest.fail("Report save needs no file graph"))

    plan = plan_mutation(MutationOperation.SAVE, report, registry=Entities)

    writes = {effect.entity.key: effect for effect in _writes(plan)}
    assert set(writes) == {report.key, user.key}
    assert writes[report.key].property_mask is None
    assert writes[user.key].property_updates == ("modified",)
    assert all(effect.entity is not file for effect in plan.effects)


@pytest.mark.parametrize("kind", ["PAGE", "FORM"])
def test_permission_source_marker_is_consumed_only_after_durable_success(monkeypatch, kind):
    from lagniappe.core.tools.database import get as database_get

    source = (_saved_permission_form(monkeypatch, name="Permission source", identity="permission-source")
              if kind == "FORM" else TestEntities.get(kind, {"hash": "permission-source"}))
    source.properties.restricted_to.materialize(admin_only=True)
    assert source._permission_sources_changed is True
    monkeypatch.setattr(database_get, "entity", lambda key: deepcopy(source.db) if key == source.key else None)
    monkeypatch.setattr(
        database_get,
        "entities",
        lambda *keys: [deepcopy(source.db) for key in keys if key == source.key],
    )
    monkeypatch.setattr(database_get, "form_users", lambda *_forms: [])
    monkeypatch.setattr(Entities, "fetch", lambda *items, request: list(items))
    monkeypatch.setattr(mutation_executor, "execute_post_commit", lambda _plan: ([], []))
    plan = plan_mutation(MutationOperation.SAVE, source, registry=Entities)
    assert [effect.entity for effect in _writes(plan)] == [source]
    monkeypatch.setattr(mutation_executor.database_utility, "save_mutations",
                        lambda _writes, **kwargs: (_ for _ in ()).throw(RuntimeError("save failed")))
    with pytest.raises(RuntimeError, match="save failed"):
        execute_mutation(plan)
    assert source._permission_sources_changed is True
    monkeypatch.setattr(mutation_executor.database_utility, "save_mutations", lambda _writes, **kwargs: None)
    execute_mutation(plan)
    assert source._permission_sources_changed is False
    source.properties.restricted_to.materialize()
    assert source._permission_sources_changed is False


@pytest.mark.parametrize("mask", [None, ("modified",)])
def test_successful_save_consumes_guards_before_reusing_entity(monkeypatch, mask):
    source = TestEntities.get("PROJECT", {"hash": "guarded-working-entity"})
    source._form_additional_guards = [(source.key, {"name": "Original"})]
    attempted = []
    def save(_writes, **kwargs):
        attempted.append(kwargs.get("guards", []))
        if len(attempted) == 1:
            raise RuntimeError("Commit rejected")
    monkeypatch.setattr(mutation_executor.database_utility, "save_mutations", save)
    monkeypatch.setattr(mutation_executor, "execute_post_commit", lambda _plan: ([], []))
    with pytest.raises(RuntimeError, match="Commit rejected"):
        execute_mutation(plan_root(source, property_mask=mask))
    assert source._form_additional_guards
    execute_mutation(plan_root(source, property_mask=mask))
    assert source._form_additional_guards == []
    source.name = "Another edit"
    execute_mutation(plan_root(source, property_mask=mask))
    assert attempted[0] == attempted[1] == [(source.key, {"name": "Original"})]
    assert attempted[2] == []


@pytest.mark.parametrize("kind", ["PAGE", "FORM"])
def test_permission_save_reuses_resolved_collection_owner_keys(monkeypatch, kind):
    source = (_saved_permission_form(monkeypatch, name="Permission source", identity="owner-source")
              if kind == "FORM" else TestEntities.get(kind, {"name": "Permission source", "hash": "owner-source"}))
    category = TestEntities.get("CATEGORY", {"name": "Category", "hash": "owner-category"})
    other = TestEntities.get("PROJECT" if kind == "FORM" else "CATEGORY", {
        "name": "Other collection", "hash": "other-owner",
    })
    user = TestEntities.get("USER", {"name": "Viewer", "hash": "owner-user"})
    group = TestEntities.get("USER_GROUP", {"name": "Group", "hash": "owner-group"})
    if kind == "FORM":
        source.groups = [group]
    owners = [category, other, user, category]
    reads = []

    def resolved_owners(_source):
        reads.append(True)
        return list(owners)

    monkeypatch.setattr(
        type(source), "used_by" if kind == "FORM" else "page_list_owners",
        property(resolved_owners),
    )
    monkeypatch.setattr(
        Entities, "fetch",
        lambda *_args, **_kwargs: pytest.fail("already-resolved owners must be reused"),
    )
    source._restriction_owner_keys = ("stale-owner",)

    for current in ([category, other, user, category], [other], []):
        owners[:] = current
        plan = plan_mutation(MutationOperation.SAVE, source, registry=Entities)

        assert source._restriction_owner_keys == tuple(sorted({
            owner.urlsafe_key for owner in current
            if owner.entity_kind in {"category", "project"}
        }))
        assert "_restriction_owner_keys" not in source.db
        expected = {source.key, *(owner.key for owner in current)}
        if kind == "FORM":
            expected.add(group.key)
        assert {write.entity.key for write in _writes(plan)} == expected
    assert len(reads) == 3


@pytest.mark.parametrize("file_first", [True, False])
def test_full_page_save_wins_over_file_owner_touch_in_either_order(file_first, monkeypatch):
    monkeypatch.setattr(Entities, "fetch", lambda *entities, request: list(entities))
    page = TestEntities.get("PAGE", {
        "name": "Current contact", "hash": "root-contact",
        "model": {"name": "Contacts", "hash": "root-contacts"},
    })
    category = page.model
    old_page = TestEntities.get("PAGE", {"name": "Stale contact", "hash": page.hash})
    record = datastore.Entity(key=datastore.Key("files", "contact-file", project="test-project"))
    record.update(type="file", name="Contact card", hash="root-contact-file")
    file = Entities.FILE(record)
    file.page = old_page
    roots = (file, page) if file_first else (page, file)

    plan = plan_mutation(MutationOperation.SAVE, *roots, registry=Entities)
    write = next(effect for effect in _writes(plan) if effect.entity.key == page.key)
    refresh = next(
        effect for effect in plan.effects
        if effect.effect is MutationEffectType.CACHE_REFRESH and effect.entity.key == page.key
    )
    assert write.property_mask is None
    assert "file-owner" in write.reasons
    assert write.entity is page
    assert refresh.entity is page
    mutation_executor.prepare_durable_writes(plan)
    assert category.hash in write.entity.requires
    assert write.entity.name == "Current contact"


@pytest.mark.parametrize("note_first", [True, False])
def test_full_owner_save_supersedes_note_revision_invalidation(note_first, monkeypatch):
    from lagniappe.core.tools.cache import restrictions

    page = TestEntities.get("PAGE", {"name": "Saved owner", "hash": "note-full-owner"})
    author = TestEntities.get("USER", {"name": "Author", "hash": "note-full-author"})
    note = TestEntities.get("NOTE", {"parent": page, "user": author, "body": "Note"})
    roots = (note, page) if note_first else (page, note)
    plan = plan_mutation(MutationOperation.SAVE, *roots, registry=Entities)
    refreshed, invalidated = [], []
    monkeypatch.setattr(restrictions, "prepare_changes", lambda _entities: [])
    monkeypatch.setattr(restrictions, "dispatch_changes", lambda _changes: None)
    monkeypatch.setattr(mutation_executor.cache, "update", lambda *entities: refreshed.extend(entities))
    monkeypatch.setattr(mutation_executor.cache, "update_owner_projection", lambda *_entities: None)
    monkeypatch.setattr(mutation_executor.cache, "invalidate_revisions", lambda *entities: invalidated.extend(entities))
    _completed, errors = mutation_executor.execute_post_commit(plan)
    assert not errors
    assert page in refreshed
    assert invalidated == [author]


def test_scheduled_uncomplete_dispatch_is_planned_after_task_write():
    task = TestEntities.get(
        "TASK",
        {
            "name": "Durable scheduled dispatch",
            "hash": "mutation-uncomplete",
            "page": {"name": "Task page", "hash": "mutation-uncomplete-page"},
        },
    )
    task.db["scheduled_uncomplete_token"] = "token"
    task.db["scheduled_uncomplete_at"] = datetime(2026, 8, 25, tzinfo=UTC)
    task.add_mutation_intents(
        MutationIntent.dispatch_scheduled_uncomplete(
            task,
            reason="scheduled-task-uncompletion",
        )
    )

    plan = plan_mutation(MutationOperation.SAVE, task, registry=Entities)

    task_write = next(
        index
        for index, effect in enumerate(plan.effects)
        if effect.effect is MutationEffectType.UPSERT and effect.entity is task
    )
    dispatch = next(
        index
        for index, effect in enumerate(plan.effects)
        if effect.effect is MutationEffectType.SCHEDULED_UNCOMPLETE_DISPATCH
    )
    assert task_write < dispatch


def test_public_discovery_invalidation_runs_after_durable_write(monkeypatch):
    page = TestEntities.get(
        "PAGE",
        {"name": "Discoverable page", "hash": "discoverable-page"},
    )
    page.is_public = True
    page._db = SaveDB(page.db)
    events = []

    monkeypatch.setattr(
        mutation_executor.database_utility,
        "save_mutations",
        lambda _writes: events.append("datastore"),
    )
    monkeypatch.setattr(
        mutation_executor.cache,
        "update",
        lambda *_entities: events.append("entity-cache"),
    )
    monkeypatch.setattr(
        mutation_executor.cache,
        "update_owner_projection",
        lambda *_entities: None,
    )
    monkeypatch.setattr(
        mutation_executor.cache,
        "invalidate_public_discovery",
        lambda: events.append("public-discovery"),
    )

    outcome = execute_mutation(
        plan_mutation(MutationOperation.SAVE, page, registry=Entities)
    )

    assert events == ["datastore", "entity-cache", "public-discovery"]
    assert (
        MutationEffectType.PUBLIC_DISCOVERY_INVALIDATE
        in outcome.completed_effects
    )
    assert outcome.complete is True


def test_category_save_plans_public_discovery_invalidation():
    category = TestEntities.get(
        "CATEGORY",
        {"name": "Published category", "hash": "published-category"},
    )

    plan = plan_mutation(MutationOperation.SAVE, category, registry=Entities)

    discovery = [
        effect
        for effect in plan.effects
        if effect.effect is MutationEffectType.PUBLIC_DISCOVERY_INVALIDATE
    ]
    assert len(discovery) == 1
    assert discovery[0].reasons == ("category-save",)


def test_mutation_contract_registry_covers_persisted_entities_and_relations(capsys):
    assert mutation_contracts._registry_errors() == []
    assert registered_kinds() == frozenset(ENTITY_MUTATION_CONTRACTS)
    assert {"user", "page", "task", "file", "report"}.issubset(
        ENTITY_MUTATION_CONTRACTS
    )
    assert mutation_contracts.main(["--kind", "file", "--check"]) == 0
    output = capsys.readouterr().out
    assert "page -> page" in output
    assert "task -> task" in output


def test_save_plan_is_serializable_and_preserves_intents_until_commit(monkeypatch):
    page = TestEntities.get("PAGE", {"name": "Plan Page", "hash": "plan-page"})
    category = TestEntities.get(
        "CATEGORY", {"name": "Plan Category", "hash": "plan-category"}
    )
    intent = MutationIntent.touch(category, reason="plan-dependent-owner")
    page.add_mutation_intents(intent)
    page._db = SaveDB(page.db)
    category._db = SaveDB(category.db)
    plan = plan_mutation(MutationOperation.SAVE, page, registry=Entities)

    assert plan.operation is MutationOperation.SAVE
    writes = _writes(plan)
    assert [effect.entity for effect in writes] == [page, category]
    assert writes[0].property_mask is None
    assert writes[1].property_mask == ("modified",)
    assert [effect.effect for effect in writes] == [
        MutationEffectType.UPSERT,
        MutationEffectType.UPSERT,
    ]
    serialized = plan.to_dict()
    assert serialized["operation"] == "save"
    assert serialized["effects"][0]["reasons"] == ["explicit-root"]

    monkeypatch.setattr(
        mutation_executor.database_utility,
        "save_mutations",
        lambda _writes: (_ for _ in ()).throw(RuntimeError("datastore down")),
    )
    with pytest.raises(RuntimeError, match="datastore down"):
        execute_mutation(plan)
    assert page.mutation_intents == [intent]


def test_save_root_persists_full_exclusions_without_lifecycle_intents_or_cache(
    monkeypatch,
):
    task = TestEntities.get(
        "TASK",
        {
            "name": "Root-only task",
            "hash": "root-only-task",
            "page": {"name": "Root parent", "hash": "root-only-parent"},
        },
    )
    relation = TestEntities.get(
        "CATEGORY", {"name": "Pending relation", "hash": "pending-relation"}
    )
    intent = MutationIntent.touch(relation, reason="pending-intent")
    task.add_mutation_intents(intent)
    task._db = SaveDB(task.db)
    task.db["modified"] = "unchanged"
    plan = plan_root(task)

    events = []

    def save_mutations(writes):
        events.append(("database", list(writes)))

    monkeypatch.setattr(mutation_executor.database_utility, "save_mutations", save_mutations)
    monkeypatch.setattr(
        mutation_executor.cache,
        "update",
        lambda *entities: events.append(("cache", entities)),
    )

    outcome = Entities.save_root(task)

    writes = _writes(plan)
    assert len(writes) == 1
    assert writes[0].entity is task
    assert writes[0].property_updates == ()
    assert plan.to_dict()["effects"][0]["reasons"] == ["root-only-save"]
    assert task.db.exclude_from_indexes == task.exclude_from_index
    assert "default_submission" in task.db.exclude_from_indexes
    assert task.db["modified"] == "unchanged"
    assert task.mutation_intents == [intent]
    assert events == [("database", [(task, None)])]
    assert outcome.complete is True


def test_touch_uses_masked_root_save_and_only_updates_modified(monkeypatch):
    category = TestEntities.get(
        "CATEGORY", {"name": "Touched category", "hash": "touched-category"}
    )
    category._db = SaveDB(category.db)
    original = category.modified
    saved = []

    def save_mutations(writes):
        saved.extend(writes)

    monkeypatch.setattr(mutation_executor.database_utility, "save_mutations", save_mutations)

    outcome = Entities.touch(category)

    assert category.modified is not None
    assert category.modified != original
    assert category.db.exclude_from_indexes == category.exclude_from_index
    assert saved == [(category, ("modified",))]
    assert outcome.complete is True


def test_document_checkpoint_masks_parent_state_and_optionally_advances_lists(
    monkeypatch,
):
    page = TestEntities.get(
        "PAGE",
        {
            "name": "Document page",
            "hash": "document-page",
            "categories": [
                {"name": "Document category", "hash": "document-category"}
            ],
        },
    )
    page._db = SaveDB(page.db)
    history = TestEntities.get(
        "CATEGORY",
        {"name": "Document history intent", "hash": "document-history-intent"},
    )
    history._db = SaveDB(history.db)
    page.add_mutation_intents(
        MutationIntent.standard(history, reason="document-history")
    )
    saved = []
    monkeypatch.setattr(
        mutation_executor.database_utility,
        "save_mutations",
        lambda writes: saved.extend(writes),
    )
    monkeypatch.setattr(mutation_executor.cache, "update", lambda *_entities: None)

    original_modified = page.modified
    outcome = Entities.save_document_checkpoint(page)

    assert saved == [
        (page, ("assets", "document_history")),
        (history, None),
    ]
    assert page.modified == original_modified
    assert page.mutation_intents == []
    assert outcome.complete is True

    saved.clear()
    plan = plan_document_checkpoint(
        page,
        advance_parent=True,
        registry=Entities,
    )
    writes = {effect.entity.key: effect for effect in _writes(plan)}

    assert writes[page.key].property_mask == (
        "assets",
        "document_history",
        "modified",
    )
    assert writes[page.key].property_updates == ("modified",)
    assert writes["document-category"].property_mask == ("modified",)


def test_document_parent_touch_only_advances_parent_and_list_fingerprints(
    monkeypatch,
):
    page = TestEntities.get(
        "PAGE",
        {
            "name": "Touched document page",
            "hash": "touched-document-page",
            "categories": [
                {
                    "name": "Touched document category",
                    "hash": "touched-document-category",
                }
            ],
        },
    )
    page._db = SaveDB(page.db)
    saved = []
    refreshed = []
    invalidated = []
    monkeypatch.setattr(
        mutation_executor.database_utility,
        "save_mutations",
        lambda writes: saved.extend(writes),
    )
    monkeypatch.setattr(
        mutation_executor.cache,
        "update",
        lambda *entities: refreshed.extend(entities),
    )
    monkeypatch.setattr(
        mutation_executor.cache,
        "invalidate_revisions",
        lambda *entities: invalidated.extend(entities),
    )

    plan = plan_document_parent_touch(page, registry=Entities)
    writes = {effect.entity.key: effect for effect in _writes(plan)}
    outcome = Entities.advance_document_parent(page)

    assert writes[page.key].property_mask == ("modified",)
    assert "assets" not in writes[page.key].property_mask
    assert writes["touched-document-category"].property_mask == ("modified",)
    assert {
        (entity.key, property_mask)
        for entity, property_mask in saved
    } == {
        ("touched-document-page", ("modified",)),
        ("touched-document-category", ("modified",)),
    }
    assert [entity.key for entity in refreshed] == ["touched-document-page"]
    assert [entity.key for entity in invalidated] == ["touched-document-category"]
    assert outcome.complete is True


def test_notification_save_updates_projection_without_touching_user(monkeypatch):
    modified = datetime(2026, 7, 30, tzinfo=UTC)
    user = User(testing=True)
    user._key = "notification-user"
    user._db = SaveDB(
        {
            "type": "user",
            "name": "Notification User",
            "email": "notification@example.test",
            "hash": "notification-user-hash",
            "modified": modified,
        }
    )
    notification = Notification(testing=True)
    notification._key = "notification"
    notification.kind = "notification"
    notification.db["hash"] = "notification-hash"
    notification.parent = user
    notification.body = "Ready"
    saved = []

    monkeypatch.setattr(
        mutation_executor.database_utility,
        "save_mutations",
        lambda writes: saved.extend(writes),
    )
    cache_updates = []
    monkeypatch.setattr(
        mutation_executor.cache,
        "update",
        lambda *entities: cache_updates.extend(entities),
    )
    projection_updates = []
    aggregate_updates = []
    monkeypatch.setattr(
        mutation_executor.notification_service,
        "apply_ordinary_mutations",
        lambda **changes: aggregate_updates.append(changes) or {},
    )
    monkeypatch.setattr(
        mutation_executor.cache,
        "update_notification_projection",
        lambda **changes: projection_updates.append(changes),
    )

    outcome = Entities.save(notification)

    assert user.modified == modified
    assert saved == [(notification, None)]
    assert user not in cache_updates
    assert notification._notification_count_delta == 1
    assert aggregate_updates == [{"upserts": [notification], "deletes": []}]
    assert projection_updates == [{"upserts": [notification], "deletes": []}]
    assert outcome.complete is True

    failed_notification = Notification(testing=True)
    failed_notification._key = "failed-notification"
    failed_notification.kind = "notification"
    failed_notification.db["hash"] = "failed-notification-hash"
    failed_notification.parent = user
    failed_notification.body = "Durable despite Redis"
    monkeypatch.setattr(
        mutation_executor.cache,
        "update_notification_projection",
        lambda **_changes: (_ for _ in ()).throw(RuntimeError("redis unavailable")),
    )

    failed_outcome = Entities.save(failed_notification)

    assert saved[-1] == (failed_notification, None)
    assert failed_outcome.durable_committed is True
    assert failed_outcome.post_commit_complete is False
    assert failed_outcome.errors == ["redis unavailable"]


def test_job_save_updates_operation_projection_without_touching_relations(monkeypatch):
    modified = datetime(2026, 8, 5, tzinfo=UTC)
    user = User(testing=True)
    user._key = "operation-user"
    user._db = SaveDB(
        {
            "type": "user",
            "name": "Operation User",
            "email": "operation@example.test",
            "hash": "operation-user-hash",
            "modified": modified,
        }
    )
    notification = Notification(testing=True)
    notification._key = "operation-notification"
    notification.kind = "notification"
    notification.db["hash"] = "operation-notification-hash"
    notification.parent = user
    notification.body = "Working"
    notification_modified = notification.modified

    job = DeferredJob(testing=True)
    job._key = "operation-job"
    job.kind = "job"
    job.db["hash"] = "operation-job-hash"
    job.actor = user
    job.notification = notification
    job.status = "running"
    job.status_revision = 3

    saved = []
    monkeypatch.setattr(
        mutation_executor.database_utility,
        "save_mutations",
        lambda writes: saved.extend(writes),
    )
    monkeypatch.setattr(mutation_executor.cache, "update", lambda *_entities: None)
    projected = []
    monkeypatch.setattr(
        mutation_executor.cache,
        "update_operation_projection",
        lambda *jobs: projected.extend(jobs),
    )

    outcome = Entities.save(job)

    assert saved == [(job, None)]
    assert user.modified == modified
    assert notification.modified == notification_modified
    assert projected == [job]
    assert outcome.complete is True


def test_job_delete_removes_operation_projection_after_commit(monkeypatch):
    job = DeferredJob(testing=True)
    job._key = "deleted-operation-job"
    job.kind = "job"
    job.db["hash"] = "deleted-operation-job-hash"
    job.status = "succeeded"
    job.status_revision = 5
    deleted = []
    projected = []
    monkeypatch.setattr(
        mutation_executor.database_utility,
        "delete_entities",
        lambda entities: deleted.extend(entities),
    )
    monkeypatch.setattr(mutation_executor.cache, "delete", lambda _entities: None)
    monkeypatch.setattr(
        mutation_executor.cache,
        "delete_operation_projection",
        lambda *jobs: projected.extend(jobs),
    )

    outcome = Entities.delete(job)

    assert deleted == [job]
    assert projected == [job]
    assert outcome.complete is True


def test_mixed_delete_keeps_form_archive_atomic_and_deletes_other_root_once(monkeypatch):
    form_key = datastore.Key("models", "mixed-form", project="unit-project")
    form_row = datastore.Entity(key=form_key)
    form_row.update(type="form", form_type="task", name="Form", generation=0)
    form = Entities.FORM(form_row)
    other_row = datastore.Entity(key=datastore.Key("models", "mixed-category", project="unit-project"))
    other_row.update(type="category", name="Other root")
    other = Entities.CATEGORY(other_row)
    archive_row = datastore.Entity(key=datastore.Key("history", "archive", parent=form_key))
    archive_row.update(type="form_history", name="Archived Form", generation=0)
    archive = Entities.FORM_HISTORY(archive_row)
    guard = (form_key, mutation_executor.database_utility.ExactEntityState(dict(form_row)))
    archive._form_save_guard = guard
    plan = MutationPlan(MutationOperation.DELETE, [
        MutationEffect(MutationEffectType.UPSERT, MutationPhase.DURABLE, entity=archive),
        MutationEffect(MutationEffectType.DELETE, MutationPhase.DURABLE,
                       entity=form, reasons=("delete-cascade",)),
        MutationEffect(MutationEffectType.DELETE, MutationPhase.DURABLE,
                       entity=other, reasons=("delete-cascade",)),
    ])
    calls = []

    def save_mutations(writes, **options):
        calls.append(("save", list(writes), options))

    def delete_entities(entities):
        calls.append(("delete", list(entities)))

    monkeypatch.setattr(mutation_executor.database_utility, "save_mutations", save_mutations)
    monkeypatch.setattr(mutation_executor.database_utility, "delete_entities", delete_entities)

    from lagniappe.core.tools.database import get as database_get
    monkeypatch.setattr(database_get, "entity", lambda key: form_row if key == form.key else other_row)
    monkeypatch.setattr(
        database_get,
        "entities",
        lambda *keys: [form_row if key == form.key else other_row for key in keys],
    )
    outcome = execute_mutation(plan)

    assert calls == [
        ("save", [(archive, None)], {"guards": [(form.key, {"pending_form_change": None}), guard], "deletes": [form, other]}),
    ]
    assert outcome.complete is True
    assert outcome.completed_effects.count(MutationEffectType.DELETE) == 1


def test_save_executes_datastore_before_cache_and_reports_cache_failure(monkeypatch):
    entity = TestEntities.get(
        "CATEGORY", {"name": "Ordered Save", "hash": "ordered-save"}
    )
    entity._db = SaveDB(entity.db)
    events = []

    def save_mutations(writes):
        assert list(writes) == [(entity, None)]
        events.append("datastore")

    monkeypatch.setattr(mutation_executor.database_utility, "save_mutations", save_mutations)

    def fail_cache(*entities):
        events.append("cache")
        raise RuntimeError("redis down")

    monkeypatch.setattr(mutation_executor.cache, "update", fail_cache)

    outcome = Entities.save(entity)

    assert events == ["datastore", "cache"]
    assert outcome.durable_committed is True
    assert outcome.post_commit_complete is False
    assert outcome.errors == ["redis down"]


def test_each_explicit_save_argument_is_a_standard_root(monkeypatch):
    page = TestEntities.get("PAGE", {"name": "Root page", "hash": "root-page"})
    category = TestEntities.get(
        "CATEGORY", {"name": "Root category", "hash": "root-category"}
    )
    looked_up = []
    planner_for = mutation_planning.planner_for

    def lookup(entity):
        looked_up.append(entity)
        return planner_for(entity)

    monkeypatch.setattr(mutation_planning, "planner_for", lookup)

    plan = plan_mutation(
        MutationOperation.SAVE,
        page,
        category,
        registry=Entities,
    )

    writes = {effect.entity.key: effect for effect in _writes(plan)}
    assert writes[page.key].property_mask is None
    assert writes[category.key].property_mask is None
    assert writes[page.key].serialize_processes is True
    assert writes[category.key].serialize_processes is True
    assert looked_up == [page, category]


def test_existing_user_save_does_not_implicitly_mutate_canonical_page():
    user = TestEntities.get(
        "USER",
        {
            "name": "Existing user",
            "hash": "existing-user",
            "email": "existing@example.test",
            "page": {"name": "Existing user page", "hash": "existing-user-page"},
        },
    )

    plan = plan_mutation(MutationOperation.SAVE, user, registry=Entities)

    assert [effect.entity for effect in _writes(plan)] == [user]


def test_delete_survivor_merge_combines_relation_removals():
    page_a = TestEntities.get("PAGE", {"name": "A", "hash": "merge-page-a"})
    page_b = TestEntities.get("PAGE", {"name": "B", "hash": "merge-page-b"})
    task_a = TestEntities.get("TASK", {"name": "Shared", "hash": "shared-task"})
    task_b = TestEntities.get("TASK", {"name": "Shared", "hash": "shared-task"})
    task_b._key = task_a.key
    task_a.db["linked_pages"] = [page_b.key]
    task_b.db["linked_pages"] = [page_a.key]

    merged = _merge_survivors(
        [
            Survivor(task_a, {"linked_pages"}, {"modified"}, {"unlink-a"}),
            Survivor(task_b, {"linked_pages"}, {"modified"}, {"unlink-b"}),
        ]
    )

    assert len(merged) == 1
    assert merged[0].entity is task_a
    assert merged[0].properties == {"linked_pages"}
    assert task_a.db.get("linked_pages") is None


def test_file_delete_unlinks_task_references_and_list_owners(monkeypatch):
    page = TestEntities.get(
        "PAGE",
        {"name": "Attachment page", "hash": "attachment-page"},
    )
    task = TestEntities.get(
        "TASK",
        {
            "name": "Attachment task",
            "hash": "attachment-task",
            "page": {"name": page.name, "hash": page.hash},
        },
    )
    task.properties.page._value = page
    retained = TestEntities.get(
        "FILE",
        {"name": "Retained attachment", "hash": "retained-attachment"},
    )
    deleted = TestEntities.get(
        "FILE",
        {"name": "Deleted attachment", "hash": "deleted-attachment"},
    )
    task.files = [retained, deleted]

    history = Entities.TASK_HISTORY(testing=True)
    history._key = "attachment-history"
    history.kind = "task_history"
    history.created = datetime.now(UTC)
    history.task = task
    history.page = page
    history.linked_pages = []
    history.files = [deleted]

    linked = {task.key: task, history.key: history}

    def fetch_linked_tasks(*identifiers, request):
        assert request.depth.name == "NESTED"
        return [linked[key] for key in identifiers]

    monkeypatch.setattr("lagniappe.core.tools.database.get.file_references", lambda key: list(linked))
    monkeypatch.setattr(Entities, "fetch", fetch_linked_tasks)

    plan = plan_mutation(MutationOperation.DELETE, deleted, registry=Entities)
    writes = {effect.entity.key: effect for effect in _writes(plan)}
    deleted_entities = [
        effect.entity
        for effect in plan.effects
        if effect.effect is MutationEffectType.DELETE
    ]

    assert deleted_entities == [deleted]
    assert task.files == [retained]
    assert history.files == []
    assert deleted.task is task
    assert retained.task is task
    assert writes[task.key].property_mask == ("files", "modified")
    assert writes[history.key].property_mask == ("files",)
    assert writes[page.key].property_mask == ("modified",)

def test_unsaved_category_delete_does_not_query_all_pages(monkeypatch):
    category = TestEntities.get("CATEGORY", {"name": "Unsaved category"})
    monkeypatch.setattr(type(category), "key", property(lambda self: None))
    monkeypatch.setattr(
        "lagniappe.core.mutations.delete.database_get.pages",
        lambda *args, **kwargs: pytest.fail("Unsaved categories have no persisted pages"),
    )
    collector = DeleteCollector(Entities)
    collector.category_pages(category)
    assert collector.to_delete == []


def test_unsaved_document_checkpoint_keeps_noop_and_guards_dependents(monkeypatch):
    from types import SimpleNamespace

    document = SimpleNamespace(key=None, mutation_intents=())
    assert Entities.save_document_checkpoint(document, expected_state={}).complete

    owner = TestEntities.get("CATEGORY", {"name": "Saved history", "hash": "saved-owner"})
    document.mutation_intents = (MutationIntent.standard(owner, reason="history"),)
    monkeypatch.setattr(
        mutation_executor.database_utility, "save_mutations",
        lambda *args, **kwargs: pytest.fail("An unresolved guard cannot commit a dependent"),
    )
    with pytest.raises(ValueError, match="persisted key"):
        Entities.save_document_checkpoint(document, expected_state={})


def test_delete_collector_model_forms_handles_multi_model_project_and_category_secondary_forms(
    monkeypatch,
):
    form_a = TestEntities.get("FORM", {"name": "Model A Form", "hash": "frmdel0a"})
    form_b = TestEntities.get("FORM", {"name": "Shared Secondary Form", "hash": "frmdel0b"})
    project_spec = {"name": "Multi Model Project", "hash": "prjdel00"}
    model_a = TestEntities.get(
        "MODEL_TASK", {"name": "Model A", "hash": "moddel0a", "project": project_spec}
    )
    model_b = TestEntities.get(
        "MODEL_TASK", {"name": "Model B", "hash": "moddel0b", "project": project_spec}
    )
    category = TestEntities.get("CATEGORY", {"name": "Keeping Form B", "hash": "catdel0b"})
    model_a.properties.form._value = form_a
    model_a.db["form"] = form_a.key
    model_b.properties.form._value = form_b
    model_b.db["form"] = form_b.key
    category.db["forms"] = [form_b.key]

    class RawModel(dict):
        def __init__(self, entity):
            super().__init__(entity.db)
            self.key = entity.key

    monkeypatch.setattr(
        "lagniappe.core.mutations.delete.database_get.form_users",
        lambda *_forms: [RawModel(model_a), RawModel(model_b), RawModel(category)],
    )

    collector = DeleteCollector(Entities)
    assert collector.model_forms(model_a, model_b) == [form_a]


def test_delete_collector_page_tasks_touches_surviving_owners_and_deletes_moved_task_history(
    monkeypatch,
):
    page = TestEntities.get("PAGE", {"name": "Deleted Page", "hash": "pgdel001"})
    project = TestEntities.get("PROJECT", {"name": "Surviving Project", "hash": "prjdel01"})
    linked_page = TestEntities.get("PAGE", {"name": "Linked Page", "hash": "pgdel002"})
    task = TestEntities.get("TASK", {"name": "Moved Task", "hash": "tskdel01"})
    task.properties.page._value = page
    task.db["page"] = page.key
    task.properties.project._value = project
    task.db["project"] = project.key
    task.properties.assigned_to._value = None
    task.properties.linked_pages._value = [linked_page]
    task.db["linked_pages"] = [linked_page.key]

    moved_history = Entities.TASK_HISTORY(testing=True)
    moved_history._key = "moved-history-key"
    moved_history.kind = "task_history"
    moved_history.created = datetime.now(UTC)
    moved_history.task = task
    moved_history.page = linked_page
    moved_history.linked_pages = []

    class RawRow(dict):
        def __init__(self, entity):
            super().__init__(entity.db)
            self.key = entity.key

    by_key = {task.key: task, moved_history.key: moved_history}
    monkeypatch.setattr(
        "lagniappe.core.mutations.delete.database_get.page_notes", lambda _page: []
    )
    monkeypatch.setattr(
        "lagniappe.core.mutations.delete.database_get.mention_markers", lambda _doc: []
    )
    monkeypatch.setattr(
        "lagniappe.core.mutations.delete.database_get.tasks_referencing_page",
        lambda _page: [],
    )
    monkeypatch.setattr(
        "lagniappe.core.mutations.delete.database_get.referencing_pages",
        lambda _page, **_kw: [],
    )
    monkeypatch.setattr(
        "lagniappe.core.mutations.delete.database_get.page_files", lambda _key: []
    )
    monkeypatch.setattr(
        "lagniappe.core.mutations.delete.database_get.task_files", lambda _key: []
    )
    monkeypatch.setattr(
        "lagniappe.core.mutations.delete.database_get.page_tasks_with_history",
        lambda _page: [RawRow(task), RawRow(moved_history)],
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *items, request: [
            by_key[getattr(item, "key", item)]
            for item in items
            if getattr(item, "key", item) in by_key
        ],
    )

    plan = plan_mutation(MutationOperation.DELETE, page, registry=Entities)
    deleted_keys = {
        effect.entity.key
        for effect in plan.effects
        if effect.effect is MutationEffectType.DELETE
    }
    survivor_keys = {effect.entity.key for effect in _writes(plan)}

    assert deleted_keys == {page.key, task.key, moved_history.key}
    assert survivor_keys == {project.key, linked_page.key}


def test_delete_collector_batches_multi_task_files_and_multi_file_references(
    monkeypatch,
):
    page = TestEntities.get("PAGE", {"name": "Batch Page", "hash": "pgbat001"})
    task_a = TestEntities.get("TASK", {"name": "Task A", "hash": "tskbat01"})
    task_b = TestEntities.get("TASK", {"name": "Task B", "hash": "tskbat02"})
    survivor = TestEntities.get("TASK", {"name": "Surviving Task", "hash": "tskbat03"})
    survivor.properties.page._value = page
    survivor.db["page"] = page.key

    file_a = TestEntities.get("FILE", {"name": "File A", "hash": "filbat01"})
    file_b = TestEntities.get("FILE", {"name": "File B", "hash": "filbat02"})
    kept_file = TestEntities.get("FILE", {"name": "Kept File", "hash": "filbat03"})
    survivor.files = [file_a, file_b, kept_file]

    tasks_files_calls = []
    files_refs_calls = []
    fetch_calls = []

    def fake_tasks_files(task_keys):
        tasks_files_calls.append(list(task_keys))
        return [file_a.key, file_b.key]

    def fake_files_references(file_keys):
        files_refs_calls.append(list(file_keys))
        return [survivor.key]

    by_key = {
        file_a.key: file_a,
        file_b.key: file_b,
        survivor.key: survivor,
    }

    def fake_fetch(*items, request):
        fetch_calls.append((items, request.depth.name))
        return [by_key[item] for item in items if item in by_key]

    monkeypatch.setattr(
        "lagniappe.core.mutations.delete.database_get.tasks_files", fake_tasks_files
    )
    monkeypatch.setattr(
        "lagniappe.core.mutations.delete.database_get.files_references",
        fake_files_references,
    )
    monkeypatch.setattr(Entities, "fetch", fake_fetch)

    collector = DeleteCollector(Entities)
    collector.tasks_files([task_a, task_b])

    assert tasks_files_calls == [[task_a.key, task_b.key]]
    assert files_refs_calls == [[file_a.key, file_b.key]]
    assert fetch_calls == [
        ((file_a.key, file_b.key), "DIRECT"),
        ((survivor.key,), "NESTED"),
    ]
    assert {entity.key for entity in collector.to_delete} == {file_a.key, file_b.key}
    assert survivor.files == [kept_file]
    assert any(s.entity is survivor for s in collector.survivors)


@pytest.mark.unit
def test_delete_collector_cascades_mentions_and_task_references(monkeypatch):
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.tools.database import get as database_get

    def _make_key(kind: str, entity_id: str, *, parent: Key | None = None) -> Key:
        return Key(kind, entity_id, parent=parent, project="test-project")

    page_key = _make_key("instances", "page-del")
    page_row = DatastoreEntity(key=page_key)
    page_row.update(type="page", name="Doomed Page", active=True)
    page = Entities.PAGE(page_row)

    marker_key = _make_key("mention_markers", "m-1", parent=page_key)
    surviving_task_key = _make_key("instances", "task-keep")
    surviving_task_row = DatastoreEntity(key=surviving_task_key)
    surviving_task_row.update(
        type="task",
        name="Follow up",
        page=_make_key("instances", "other-page"),
        linked_pages=[page_key],
        assigned_to=page_key,
    )
    surviving_task = Entities.TASK(surviving_task_row)
    surviving_task.attach(
        {page.key: page},
        resolved_keys={page.key, surviving_task_row["page"]},
    )

    monkeypatch.setattr(
        database_get,
        "mention_markers",
        lambda doc: [marker_key] if doc.key == page_key else [],
    )
    monkeypatch.setattr(
        database_get,
        "tasks_referencing_page",
        lambda p: [surviving_task_row] if p.key == page_key else [],
    )
    monkeypatch.setattr(Entities, "fetch", lambda *rows, **_kw: [surviving_task])

    collector = DeleteCollector(Entities)
    collector.document_mentions(page)
    collector.page_task_references(page)

    assert any(item.key == marker_key for item in collector.to_delete)
    assert any(s.entity.key == surviving_task_key for s in collector.survivors)
    assert surviving_task.assigned_to is None
    assert page_key not in (surviving_task.db.get("linked_pages") or [])


@pytest.mark.unit
def test_delete_collector_category_pages_batches_multi_page_cascades_and_survivor_repairs(
    monkeypatch,
):
    from types import SimpleNamespace
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.tools.database import get as database_get

    def _key(kind: str, entity_id: str, *, parent: Key | None = None) -> Key:
        return Key(kind, entity_id, parent=parent, project="test-project")

    cat_del = TestEntities.get("CATEGORY", {"name": "Doomed Cat", "hash": "catdel01"})
    cat_keep = TestEntities.get("CATEGORY", {"name": "Keep Cat", "hash": "catkep01"})

    page_a = TestEntities.get("PAGE", {"name": "Page A", "hash": "pgbat101"})
    page_a.categories = [cat_del]
    page_b = TestEntities.get("PAGE", {"name": "Page B", "hash": "pgbat102"})
    page_b.categories = [cat_del]
    page_shared = TestEntities.get("PAGE", {"name": "Shared Page", "hash": "pgbat103"})
    page_shared.categories = [cat_del, cat_keep]
    page_shared.model = cat_del

    task_a = TestEntities.get("TASK", {"name": "Task A", "hash": "tskbat11"})
    task_a.properties.page._value = page_a
    task_a.db["page"] = page_a.key
    task_a.properties.assigned_to._value = None
    task_a.properties.project._value = None
    task_a.properties.linked_pages._value = []

    task_b = TestEntities.get("TASK", {"name": "Task B", "hash": "tskbat12"})
    task_b.properties.page._value = page_b
    task_b.db["page"] = page_b.key
    task_b.properties.assigned_to._value = None
    task_b.properties.project._value = None
    task_b.properties.linked_pages._value = []

    hist_key = _key("task_history", "hist-1")
    hist_row = DatastoreEntity(key=hist_key)
    hist_row.update(type="task_history", task=task_a.key, page=page_shared.key)
    hist = Entities.TASK_HISTORY(hist_row)
    hist.attach(
        {task_a.key: task_a, page_shared.key: page_shared},
        resolved_keys={task_a.key, page_shared.key},
    )

    file_a = TestEntities.get("FILE", {"name": "File A", "hash": "filbat11"})
    file_b = TestEntities.get("FILE", {"name": "File B", "hash": "filbat12"})
    marker_key = _key("mention_markers", "m-batch")

    surviving_task_key = _key("instances", "task-survive")
    surviving_task_row = DatastoreEntity(key=surviving_task_key)
    surviving_task_row.update(
        type="task",
        name="Surviving Task",
        page=page_shared.key,
        linked_pages=[page_a.key, page_b.key],
        assigned_to=page_b.key,
    )
    surviving_task = Entities.TASK(surviving_task_row)
    surviving_task.attach(
        {page_shared.key: page_shared, page_a.key: page_a, page_b.key: page_b},
        resolved_keys={page_shared.key, page_a.key, page_b.key},
    )

    ref_page_key = _key("instances", "page-ref")
    ref_page_row = DatastoreEntity(key=ref_page_key)
    ref_page_row.update(
        type="page",
        name="Referencing Page",
        active=True,
        linked_pages=[page_a.key, page_shared.key],
    )
    ref_page = Entities.PAGE(ref_page_row)
    ref_page.attach(
        {page_a.key: page_a, page_shared.key: page_shared},
        resolved_keys={page_a.key, page_shared.key},
    )

    class RawRow(dict):
        def __init__(self, entity):
            super().__init__(entity.db)
            self.key = entity.key

    calls: dict[str, list[object]] = {
        "pages_notes": [],
        "documents_mention_markers": [],
        "pages_tasks": [],
        "tasks_history": [],
        "tasks_files": [],
        "pages_references": [],
        "pages_files": [],
        "files_references": [],
    }

    monkeypatch.setattr(
        database_get,
        "pages",
        lambda _cat, **_kw: SimpleNamespace(
            results=[RawRow(page_a), RawRow(page_b), RawRow(page_shared)]
        ),
    )
    monkeypatch.setattr(
        database_get,
        "pages_notes",
        lambda keys: calls["pages_notes"].append(list(keys)) or [],
    )
    monkeypatch.setattr(
        database_get,
        "documents_mention_markers",
        lambda keys: calls["documents_mention_markers"].append(list(keys)) or [marker_key],
    )
    monkeypatch.setattr(
        database_get,
        "pages_tasks",
        lambda keys: calls["pages_tasks"].append(list(keys)) or [RawRow(task_a), RawRow(task_b)],
    )
    monkeypatch.setattr(
        database_get,
        "tasks_history",
        lambda keys: calls["tasks_history"].append(list(keys)) or [hist_row],
    )
    monkeypatch.setattr(
        database_get,
        "tasks_files",
        lambda keys: calls["tasks_files"].append(list(keys)) or [file_a.key],
    )
    monkeypatch.setattr(
        database_get,
        "pages_references",
        lambda keys: calls["pages_references"].append(list(keys)) or ([surviving_task_row], [ref_page_row]),
    )
    monkeypatch.setattr(
        database_get,
        "pages_files",
        lambda keys: calls["pages_files"].append(list(keys)) or [file_b.key],
    )
    monkeypatch.setattr(
        database_get,
        "files_references",
        lambda keys: calls["files_references"].append(list(keys)) or [],
    )
    monkeypatch.setattr(
        database_get,
        "file_references",
        lambda key: calls["files_references"].append([key]) or [],
    )
    monkeypatch.setattr(
        database_get,
        "page_tasks_with_history",
        lambda *_a, **_kw: pytest.fail("per-page task query should not run for multi-page batch"),
    )
    monkeypatch.setattr(
        database_get,
        "page_files",
        lambda *_a, **_kw: pytest.fail("per-page file query should not run for multi-page batch"),
    )

    by_key = {
        page_a.key: page_a,
        page_b.key: page_b,
        page_shared.key: page_shared,
        task_a.key: task_a,
        task_b.key: task_b,
        hist.key: hist,
        file_a.key: file_a,
        file_b.key: file_b,
        surviving_task.key: surviving_task,
        ref_page.key: ref_page,
    }
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *items, **_kw: [
            by_key[getattr(item, "key", item)]
            for item in items
            if getattr(item, "key", item) in by_key
        ],
    )

    collector = DeleteCollector(Entities)
    collector.category_pages(cat_del)

    # Every batched query ran exactly once for the two deleting pages.
    for name in (
        "pages_notes",
        "documents_mention_markers",
        "pages_tasks",
        "pages_references",
        "pages_files",
    ):
        assert len(calls[name]) == 1, name
        assert set(calls[name][0]) == {page_a.key, page_b.key}
    assert len(calls["tasks_history"]) == 1
    assert set(calls["tasks_history"][0]) == {task_a.key, task_b.key}
    assert len(calls["tasks_files"]) == 1
    assert set(calls["tasks_files"][0]) == {task_a.key, task_b.key}

    deleted_keys = {entity.key for entity in collector.to_delete}
    assert {
        page_a.key,
        page_b.key,
        task_a.key,
        task_b.key,
        hist.key,
        file_a.key,
        file_b.key,
        marker_key,
    } <= deleted_keys
    assert page_shared.key not in deleted_keys

    survivor_keys = {s.entity.key for s in collector.survivors}
    assert {page_shared.key, surviving_task.key, ref_page.key} <= survivor_keys
    assert page_shared.db.get("categories") == [cat_keep.key]
    assert page_shared.db.get("model") is None
    assert surviving_task.assigned_to is None
    assert "linked_pages" not in surviving_task.db
    assert ref_page.db.get("linked_pages") == [page_shared.key]


@pytest.mark.unit
def test_plan_delete_batches_multiple_root_pages_and_tasks(monkeypatch):
    page_a = TestEntities.get("PAGE", {"name": "Root A", "hash": "pgrta001"})
    page_b = TestEntities.get("PAGE", {"name": "Root B", "hash": "pgrtb002"})
    task_a = TestEntities.get("TASK", {"name": "Root Task A", "hash": "tskrta01"})
    task_b = TestEntities.get("TASK", {"name": "Root Task B", "hash": "tskrtb02"})

    batched_pages: list[list[object]] = []
    batched_tasks: list[list[object]] = []

    monkeypatch.setattr(
        DeleteCollector,
        "pages",
        lambda self, pages, *, force=False: batched_pages.append(list(pages)),
    )
    monkeypatch.setattr(
        DeleteCollector,
        "tasks",
        lambda self, tasks: batched_tasks.append(list(tasks)),
    )
    monkeypatch.setattr(
        DeleteCollector,
        "page",
        lambda *_a, **_kw: pytest.fail("single-page collector should not be called"),
    )

    plan_mutation(
        MutationOperation.DELETE,
        page_a,
        page_b,
        task_a,
        task_b,
        registry=Entities,
    )
    assert batched_pages == [[page_a, page_b]]
    assert batched_tasks == [[task_a, task_b]]


def test_delete_category_preserves_surviving_normal_and_restricted_models(monkeypatch):
    from types import SimpleNamespace
    from lagniappe.core.tools.database import get as database_get

    cat_del = TestEntities.get("CATEGORY", {"name": "Deleted extra", "hash": "catdelx"})
    cat_keep = TestEntities.get("CATEGORY", {"name": "Kept extra", "hash": "catkeepx"})
    normal_model = TestEntities.get("CATEGORY", {"name": "Normal model", "hash": "catnorm"})
    restricted_model = TestEntities.get("CATEGORY", {"name": "Restricted model", "hash": "catrest"})
    restricted_model.allowed = lambda *_a, **_kw: False

    normal_page = TestEntities.get("PAGE", {"name": "Normal page", "hash": "pgnorm"})
    normal_page.model = normal_model
    normal_page.db["categories"] = [cat_del.key]
    normal_page.properties.categories._value = [cat_del]
    normal_page.properties.categories._cache_attached_entities()

    restricted_page = TestEntities.get("PAGE", {"name": "Restricted page", "hash": "pgrest"})
    restricted_page.model = restricted_model
    restricted_page.db["categories"] = [cat_keep.key, cat_del.key]
    restricted_page.properties.categories._value = [cat_keep, cat_del]
    restricted_page.properties.categories._cache_attached_entities()

    by_key = {
        cat_del.key: cat_del,
        normal_page.key: normal_page,
        restricted_page.key: restricted_page,
    }
    monkeypatch.setattr(database_get, "filters", lambda _entity: [])
    monkeypatch.setattr(
        database_get,
        "pages",
        lambda *_a, **_kw: SimpleNamespace(results=[normal_page.key, restricted_page.key]),
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *items, **_kw: [
            by_key[getattr(item, "key", item)]
            for item in items
            if getattr(item, "key", item) in by_key
        ],
    )
    monkeypatch.setattr(
        Entities.CATEGORY,
        "get_uncategorized_pages",
        classmethod(lambda cls: pytest.fail("Surviving model must not fall back to Uncategorized Pages")),
    )

    plan_mutation(MutationOperation.DELETE, cat_del, registry=Entities)

    assert normal_page.model is normal_model
    assert normal_page.db.get("model") == normal_model.key
    assert "categories" not in normal_page.db
    assert normal_page.categories == [normal_model]
    assert normal_page.properties.categories.attached_entities == {}

    assert restricted_page.model is restricted_model
    assert restricted_page.db.get("model") == restricted_model.key
    assert restricted_page.db.get("categories") == [cat_keep.key]
    assert restricted_page.categories == [restricted_model, cat_keep]
    assert restricted_page.properties.categories.attached_entities == {cat_keep.key: cat_keep}


def test_delete_survivor_merge_handles_stale_duplicate_page_without_clearing_model():
    cat_del = TestEntities.get("CATEGORY", {"name": "Deleted extra", "hash": "catdupd"})
    cat_keep = TestEntities.get("CATEGORY", {"name": "Kept extra", "hash": "catdupk"})
    model = TestEntities.get("CATEGORY", {"name": "Surviving model", "hash": "catdupm"})

    canonical = TestEntities.get("PAGE", {"name": "Page", "hash": "pgdup1"})
    canonical.model = model
    canonical.db["categories"] = [cat_keep.key, cat_del.key]
    canonical.properties.categories._value = [cat_keep, cat_del]
    canonical.properties.categories._cache_attached_entities()

    stale_copy = Entities.PAGE(testing=True)
    stale_copy._key = canonical.key
    stale_copy.db["categories"] = [cat_keep.key]
    # Simulate an unloaded stale duplicate copy alongside the canonical entity.
    assert not stale_copy.properties.categories.is_set

    merged = _merge_survivors(
        [
            Survivor(canonical, {"categories", "model"}, {"modified"}, {"unlink-a"}),
            Survivor(stale_copy, {"categories", "model"}, {"modified"}, {"unlink-b"}),
        ]
    )

    assert len(merged) == 1
    assert merged[0].entity is canonical
    assert canonical.model is model
    assert canonical.db.get("model") == model.key
    assert canonical.db.get("categories") == [cat_keep.key]
    assert canonical.categories == [model, cat_keep]
    assert canonical.properties.categories.attached_entities == {cat_keep.key: cat_keep}


def test_delete_survivor_merge_does_not_invoke_task_files_setter():
    kept_file = TestEntities.get("FILE", {"name": "Kept", "hash": "filkept1"})
    removed_file = TestEntities.get("FILE", {"name": "Removed", "hash": "filrem1"})

    task_a = TestEntities.get("TASK", {"name": "Task", "hash": "tskmerge1"})
    task_a.db["files"] = [kept_file.key, removed_file.key]
    task_a.properties.files._value = [kept_file, removed_file]
    task_a.properties.files._cache_attached_entities()

    task_b = TestEntities.get("TASK", {"name": "Task", "hash": "tskmerge1"})
    task_b._key = task_a.key
    task_b.db["files"] = [kept_file.key]

    merged = _merge_survivors(
        [
            Survivor(task_a, {"files"}, {"modified"}, {"unlink-a"}),
            Survivor(task_b, {"files"}, {"modified"}, {"unlink-b"}),
        ]
    )

    assert len(merged) == 1
    assert merged[0].entity is task_a
    assert task_a.db.get("files") == [kept_file.key]
    assert task_a.properties.files.attached_entities == {kept_file.key: kept_file}
    assert task_a.mutation_intents == []
    assert "task" not in kept_file.db
