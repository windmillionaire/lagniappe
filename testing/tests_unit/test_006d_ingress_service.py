"""Durable ingress transitions, cursor commits, and progress contracts."""

import json
from copy import deepcopy
from datetime import datetime, UTC
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from lagniappe.core.definitions import (
    CONFIGURATION_STAGES,
    INGRESS_TRANSITIONS,
    IngressFormatError,
    IngressMutationPlan,
    IngressStage,
    IngressTransitionError,
)
from lagniappe.core.entities import Entities
from lagniappe.core.properties.file_ingress import Stage
from lagniappe.core.tools import ingress as ingress_tools
from lagniappe.core.tools.database import ingress as database_ingress
from testing.utility.test_entities import TestEntities


pytestmark = pytest.mark.unit


def _ingress(*, stage="PROCESS_CSV", highest="PROCESS_CSV", rows=None):
    entity = TestEntities.get(
        "INGRESS",
        {"hash": "durable_ingress", "name": "Durable Import"},
    )
    rows = list(rows or [])
    entity.save_asset = lambda content, *_args, **_kwargs: SimpleNamespace(
        get=lambda: content
    )
    entity.properties.rows._asset = rows
    entity.get_process("workflow").update(
        {
            "current": stage,
            "highest_completed": highest,
            "configuration_revision": 3,
            "process_csv": {
                "columns": {"name": {"label": "Name", "type": "string"}},
                "row_count": len(rows),
                "column_count": 1,
                "delimiter": ",",
                "complete": True,
            },
        }
    )
    entity.get_process("execution").update(
        {
            "status": "idle",
            "cursor": 0,
            "total_rows": len(rows),
            "dispatch_sequence": 0,
        }
    )
    return entity


def test_transition_table_covers_every_ingress_stage():
    stages = set(CONFIGURATION_STAGES)
    stages.update(
        {
            INGRESS_TRANSITIONS["start"][1],
            INGRESS_TRANSITIONS["finish"][1],
        }
    )
    assert stages == set(IngressStage)
    assert INGRESS_TRANSITIONS["create"] == (None, IngressStage.PROCESS_CSV)


def test_property_stage_facade_uses_durable_workflow():
    entity = _ingress(stage="CHOOSE_TYPE")
    assert isinstance(entity.stage, Stage)
    assert entity.stage.name == "CHOOSE_TYPE"
    entity.properties.stage.value = IngressStage.CHOOSE_PARENT
    assert entity.get_process("workflow")["current"] == "CHOOSE_PARENT"


def test_service_rejects_unversioned_records_and_future_navigation():
    entity = _ingress()
    entity.db.pop("ingress_format")
    with pytest.raises(IngressFormatError, match="upload the CSV file again"):
        ingress_tools.IngressService(entity).progress()

    entity.db["ingress_format"] = 1
    service = ingress_tools.IngressService(entity)
    with pytest.raises(IngressTransitionError, match="Cannot navigate"):
        service.navigate(IngressStage.CHOOSE_FORM)


def test_configuration_change_invalidates_downstream_and_locks_after_start():
    entity = _ingress(
        stage="CHOOSE_TYPE", highest="VERIFY_IMPORT", rows=[{"name": "A"}]
    )
    for stage in CONFIGURATION_STAGES[1:]:
        entity.properties.get(stage.name.lower()).section = {"complete": True}
    service = ingress_tools.IngressService(entity)

    service.update_current({"entity-type": "page"}, save=False)

    assert service.workflow["configuration_revision"] == 4
    assert service.workflow["highest_completed"] == "PROCESS_CSV"
    assert entity.properties.choose_parent.section == {}
    assert entity.properties.completed.section == {}

    service.workflow["current"] = "VERIFY_IMPORT"
    service.workflow["highest_completed"] = "ASSIGN_COLUMNS"
    service.start()
    progress = service.progress().to_dict()
    assert progress["stage"] == "IMPORTING"
    assert progress["run_status"] == "queued"
    assert progress["actions"] == ["stop"]
    with pytest.raises(IngressTransitionError, match="cannot change"):
        service.update_stage(IngressStage.CHOOSE_TYPE, {"entity-type": "task"})


def test_testing_batch_commits_ordered_results_and_finishes(monkeypatch):
    entity = _ingress(
        stage="IMPORTING",
        highest="VERIFY_IMPORT",
        rows=[{"name": "A"}, {"name": "B"}],
    )
    execution = entity.get_process("execution")
    execution.update({"status": "queued", "total_rows": 2})
    service = ingress_tools.IngressService(entity)

    def plan(planner, row):
        result = {
            "row": json.dumps(row),
            "idempotency_key": f"row:{planner.row_index}",
        }
        return IngressMutationPlan(
            planner.row_index,
            result["idempotency_key"],
            result,
        )

    monkeypatch.setattr(ingress_tools.IngressMutationPlanner, "plan", plan)

    first = service.run_batch(limit=1)
    assert first.state == "queued"
    assert first.processed == 1
    assert entity.results == [
        {"row": json.dumps({"name": "A"}), "idempotency_key": "row:0"}
    ]

    second = service.run_batch(limit=1)
    assert second.state == "completed"
    assert second.processed == 2
    expected_results = [
        {"row": json.dumps({"name": "A"}), "idempotency_key": "row:0"},
        {"row": json.dumps({"name": "B"}), "idempotency_key": "row:1"},
    ]
    assert entity.results == expected_results
    assert service.stage == IngressStage.COMPLETED
    assert service.progress().to_dict()["actions"] == ["delete_imported"]

    duplicate = service.run_batch(limit=1)
    assert duplicate.state == "completed"
    assert duplicate.results == ()
    assert entity.results == expected_results


def test_failed_batch_restarts_from_committed_cursor(monkeypatch):
    entity = _ingress(
        stage="IMPORTING",
        highest="VERIFY_IMPORT",
        rows=[{"name": "A"}, {"name": "B"}],
    )
    entity.get_process("execution").update(
        {"status": "queued", "cursor": 1, "total_rows": 2}
    )
    entity.properties.results._asset = [{"row": "A"}]
    service = ingress_tools.IngressService(entity)

    monkeypatch.setattr(
        ingress_tools.IngressMutationPlanner,
        "plan",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("storage down")),
    )
    monkeypatch.setattr(
        ingress_tools.exceptions, "capture", lambda *_args, **_kwargs: None
    )

    with pytest.raises(RuntimeError, match="storage down"):
        service.run_batch(limit=1)
    assert service.run_status == "failed"
    assert service.cursor == 1
    assert entity.results == [{"row": "A"}]
    assert "failed" in service.execution["error"].lower()
    assert "storage down" not in service.execution["error"]

    service.restart()
    assert service.run_status == "queued"
    assert service.cursor == 1
    assert entity.results == [{"row": "A"}]
    assert "error" not in service.execution


def test_history_failure_after_task_allocation_does_not_commit_partial_row(monkeypatch):
    entity = _ingress(stage="IMPORTING", highest="VERIFY_IMPORT", rows=[{"name": "Target"}])
    entity.get_process("execution")["status"] = "queued"
    entity.properties.choose_type.entity_type = "task"
    entity.properties.verify_import.index_from = "name"
    entity.properties.assign_columns.section["name"] = "task_name"
    entity.form = TestEntities.get("FORM", {"name": "Import form"})
    entity.form.form_type = "task"
    entity.form.schema = []
    page = TestEntities.get("PAGE", {"name": "Target"})
    allocated = []

    def allocate(planner, data):
        task = TestEntities.get("TASK", {"name": "Imported"}, page=page)
        task.form = data["form"]
        allocated.append(task)
        return task

    planner_type = ingress_tools.IngressMutationPlanner
    monkeypatch.setattr(planner_type, "_new_task", allocate)
    monkeypatch.setattr(planner_type, "Entities", SimpleNamespace(PAGE=lambda _key: page))
    monkeypatch.setattr(ingress_tools.files, "find_page", lambda *_args, **_kwargs: {
        "id": page.key, "warnings": [], "errors": [],
    })
    history = planner_type._set_history
    monkeypatch.setattr(planner_type, "_set_history", Mock(side_effect=RuntimeError("history unavailable")))
    monkeypatch.setattr(ingress_tools.exceptions, "capture", lambda *_args, **_kwargs: None)
    service = ingress_tools.IngressService(entity)
    commit = Mock(wraps=service._commit_row)
    monkeypatch.setattr(service, "_commit_row", commit)

    with pytest.raises(RuntimeError, match="history unavailable"):
        service.run_batch(limit=1)
    assert len(allocated) == 1  # The failure happened after a Task was staged.
    commit.assert_not_called()
    assert service.run_status == "failed"
    assert service.cursor == 0
    assert entity.results == []
    assert "history unavailable" not in service.execution["error"]

    monkeypatch.setattr(planner_type, "_set_history", history)
    service.restart()
    result = service.run_batch(limit=1)
    assert result.state == "completed"
    assert result.processed == 1
    assert len(entity.results) == 1
    assert entity.results[0]["entity"] == allocated[1].details
    assert not entity.results[0].get("errors")
    commit.assert_called_once()


def test_mutation_planner_preallocates_stable_entity_and_history_keys():
    created = []

    class Entity:
        entity_kind = None

        def __init__(self, key):
            self.key = key
            self.completed = None
            self.updated = None

        def update(self, data):
            self.updated = data

    class Factory:
        def __init__(self, kind):
            self.kind = kind

        def __call__(self, key):
            entity = Entity(key)
            entity.entity_kind = self.kind
            created.append(entity)
            return entity

    service = SimpleNamespace(
        entity_key=lambda kind, role, parent=None: (
            f"{getattr(parent, 'key', parent)}/{kind}:{role}"
            if parent is not None
            else f"{kind}:{role}"
        ),
        idempotency_key=lambda role: f"ingress:{role}",
    )
    source = SimpleNamespace()
    first = ingress_tools.IngressMutationPlanner(source, row_index=4, service=service)
    first.Entities = SimpleNamespace(PAGE=Factory("page"), TASK=Factory("task"))
    page = first._new_page({"name": "Ada"})
    task = first._new_task({"name": "Follow Up"})
    history_key = first._history_key("completion", parent=task)

    second = ingress_tools.IngressMutationPlanner(source, row_index=4, service=service)
    second.Entities = first.Entities
    next_row = ingress_tools.IngressMutationPlanner(
        source, row_index=5, service=service
    )
    next_row.Entities = first.Entities
    next_task = next_row._new_task({"name": "Follow Up"})

    assert page.key == second._deterministic_key("page", "entity")
    assert task.key == second._deterministic_key("task", "entity")
    assert task.key != next_task.key
    assert history_key == second._history_key("completion", parent=task)
    assert history_key.startswith(f"{task.key}/task_history:")
    assert page.updated == {"name": "Ada"}
    assert task.updated == {"name": "Follow Up"}


class FakeMutation:
    def __init__(self, entity):
        self.upsert = entity
        self._update = None
        self.property_mask = SimpleNamespace(paths=[])

    @property
    def update(self):
        return self._update

    @update.setter
    def update(self, entity):
        self._update = entity
        self.upsert = None


class FakeTransaction:
    def __init__(self, entity):
        self.entity = deepcopy(entity)
        self.saved = []
        self.mutations = []
        self.fail_commit = False

    def __enter__(self):
        self.saved = []
        self.mutations = []
        return self

    def __exit__(self, exc_type, *_args):
        if exc_type is None and self.saved:
            self.commit()
        return False

    def commit(self):
        if self.fail_commit:
            raise RuntimeError("commit unavailable")
        for entity in self.saved:
            if entity.get("type") == "ingress":
                self.entity = deepcopy(entity)

    def put(self, entity):
        self.saved.append(entity)
        self.mutations.append(FakeMutation(entity))


class FakeDatastore:
    def __init__(self, entity):
        self.transaction_instance = FakeTransaction(entity)
        self.records = {}

    def transaction(self):
        return self.transaction_instance

    def get(self, key, transaction=None):
        if transaction is not None:
            assert transaction is self.transaction_instance
        if key == "ingress" or key == getattr(self.transaction_instance.entity, "key", None):
            return deepcopy(self.transaction_instance.entity)
        return deepcopy(self.records.get(key))

    def get_multi(self, keys, missing=None, transaction=None):
        from google.cloud.datastore import Entity as DatastoreEntity

        if transaction is not None:
            assert transaction is self.transaction_instance
        found = []
        for key in keys:
            row = self.get(key, transaction=transaction)
            if row is None:
                if missing is not None:
                    missing.append(DatastoreEntity(key=key))
            else:
                found.append(row)
        return found


def _database(monkeypatch, execution):
    from lagniappe.core.tools.database import get as database_get
    from lagniappe.core.tools.database import utility as database_utility

    entity = {
        "type": "ingress",
        "ingress_format": 1,
        "workflow": json.dumps({"current": "IMPORTING"}),
        "execution": json.dumps(execution),
    }
    datastore = FakeDatastore(entity)
    fake_data = SimpleNamespace(datastore=datastore)
    monkeypatch.setattr(database_ingress, "DATA", fake_data)
    monkeypatch.setattr(database_get, "DATA", fake_data)
    monkeypatch.setattr(database_utility, "DATA", fake_data)
    monkeypatch.setattr(database_ingress, "_ingress_key", lambda _value: "ingress")
    monkeypatch.setattr(
        database_ingress,
        "update_site_fingerprints",
        lambda *_entities: [],
    )
    return entity, datastore


@pytest.fixture
def stored_import(monkeypatch):
    """Use the real result assets, mutation plan and row transaction with local I/O."""
    from google.cloud import datastore
    from lagniappe.core.tools.database import assets
    from lagniappe.core.tools.ingress import service

    objects = {}
    uploads = []
    reads = []
    retired = []
    row, database = _database(monkeypatch, {"cursor": 0, "status": "queued"})
    raw = datastore.Entity(key=datastore.Key("instances", "import", project="test"))
    raw.update(row, hash="csv", name="Import")
    monkeypatch.setattr(database_ingress, "_ingress_key", lambda _value: raw.key)
    transaction = database.transaction_instance
    transaction.entity = raw

    def save(body, path, content_type, visibility):
        assert path not in objects and visibility == "private"
        generation = str(len(uploads) + 1)
        uploads.append(json.loads(body))
        objects[path] = (generation, body)
        return SimpleNamespace(generation=generation, size=len(body))

    def read(path, visibility, *, generation):
        assert visibility == "private" and objects[path][0] == generation
        reads.append(path)
        return objects[path][1]

    def discard(path, visibility, generation):
        assert visibility == "private" and objects[path][0] == generation
        del objects[path]
        return True

    def after_commit(plan):
        for effect in plan.effects:
            if effect.path:
                assert effect.path not in transaction.entity.get("assets", "")
                retired.append(effect.path)
                del objects[effect.path]

    def worker(results):
        entity = Entities.INGRESS(deepcopy(transaction.entity))
        entity.get_process("execution")["total_rows"] = len(results)
        entity.properties.rows._asset = results
        return ingress_tools.IngressService(entity)

    monkeypatch.setattr(assets, "save_text", save)
    monkeypatch.setattr(assets, "get_text", read)
    monkeypatch.setattr(assets, "delete_file_generation", discard)
    monkeypatch.setattr(service, "execute_post_commit", after_commit)
    monkeypatch.setattr(Entities, "fetch_one", lambda entity, **kwargs: entity)
    monkeypatch.setattr(ingress_tools.exceptions, "capture", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        ingress_tools.IngressMutationPlanner, "plan",
        lambda self, row: IngressMutationPlan(self.row_index, str(self.row_index), row),
    )
    return SimpleNamespace(
        worker=worker, transaction=transaction, datastore=database, objects=objects,
        uploads=uploads, reads=reads, retired=retired,
    )


def test_results_persist_across_workers_and_flush_the_final_partial_block(stored_import):
    store = stored_import
    rows = [{"entity": {"id": str(i)}} for i in range(53)]
    rows[12] = {"row": "Bad date", "errors": ["Invalid date"]}
    rows[27]["warnings"] = ["Check this value"]
    rows[51]["history"] = ["Completed"]

    assert store.worker(rows).run_batch(limit=24).processed == 24
    assert not store.uploads
    assert "result_tail" in store.transaction.entity.exclude_from_indexes
    assert store.worker(rows).entity.results == rows[:24]
    assert store.worker(rows).run_batch(limit=3).processed == 27
    assert store.uploads == [rows[:25]]
    assert store.worker(rows).entity.results == rows[:27]

    store.reads.clear()
    assert store.worker(rows).run_batch().processed == 52
    assert store.worker(rows).run_batch().state == "completed"
    assert not store.reads
    assert store.uploads == [rows[:25], rows[25:50], rows[50:]]
    assert "result_tail" not in store.transaction.entity
    completed = store.worker(rows).entity
    assert completed.results == rows
    assert completed.results == rows
    assert len(store.reads) == 3
    assert completed.remove_results_for_entities("0", "52") == 2
    assert len(completed.mutation_intents) == 3
    assert set(completed.assets) == {"results"}
    assert Entities.INGRESS(deepcopy(completed.db)).results == rows[1:-1]


@pytest.mark.parametrize("interruption", ["abort", "lost-ack"])
def test_import_retry_commits_the_page_and_result_once(
    stored_import,
    monkeypatch,
    interruption,
):
    from google.api_core.exceptions import Aborted
    from google.cloud import datastore
    from lagniappe.core.tools.ingress import service

    store = stored_import
    rows = [{"entity": {"id": "garden"}}]
    page_key = datastore.Key("instances", "garden", project="test")
    owner = datastore.Key("users", "ada", project="test")
    user = datastore.Entity(key=owner)
    user.update(type="user", hash="ada", name="Ada")

    def plan(planner, row):
        raw = datastore.Entity(key=page_key)
        raw.update(type="page", hash="garden", name="Garden", user=owner)
        page = Entities.PAGE(raw)
        page.properties.user.attach({owner: Entities.USER(user)})
        return IngressMutationPlan(planner.row_index, "garden", row, (page,))

    monkeypatch.setattr(ingress_tools.IngressMutationPlanner, "plan", plan)
    post_commit = Mock(wraps=service.execute_post_commit)
    monkeypatch.setattr(service, "execute_post_commit", post_commit)
    transaction = store.transaction
    commit = transaction.commit
    persisted = []

    def interrupted_commit():
        if not any(entity.key == page_key for entity in transaction.saved):
            return commit()  # Leave failure-status writes alone.
        if interruption == "abort" and attempt.call_count == 1:
            raise Aborted("contention")
        commit()
        persisted.append(deepcopy(transaction.saved))
        if interruption == "lost-ack" and attempt.call_count == 1:
            raise TimeoutError("commit response lost")

    attempt = Mock(side_effect=interrupted_commit)
    monkeypatch.setattr(transaction, "commit", attempt)
    worker = store.worker(rows)
    if interruption == "abort":
        result = worker.run_batch()
        assert (result.state, result.processed, result.results) == (
            "completed",
            1,
            tuple(rows),
        )
    else:
        with pytest.raises(TimeoutError, match="commit response lost"):
            worker.run_batch()

    retry = store.worker(rows).run_batch()
    assert (retry.state, retry.processed, retry.results) == ("completed", 1, ())
    if interruption == "abort":
        assert attempt.call_count == 2
        post_commit.assert_called_once()
    else:
        # A lost response prevents the original worker from running its callback.
        assert attempt.call_count == 1
        post_commit.assert_not_called()
    [writes] = persisted
    [page] = [entity for entity in writes if entity["type"] == "page"]
    assert (page.key, page["name"], page["user"]) == (page_key, "Garden", owner)
    assert store.worker(rows).entity.results == rows
    assert store.uploads == [rows]
    assert len(store.objects) == 1
    assert not store.retired


def test_rejected_worker_cannot_overwrite_the_winning_block(stored_import):
    store = stored_import
    rows = [{"row": str(i)} for i in range(25)]
    store.worker(rows).run_batch(limit=24)
    other = store.worker([*rows[:-1], {"row": "losing attempt"}])
    assert store.worker(rows).run_batch().state == "completed"
    assert other.run_batch().reason == "cursor"
    assert len(store.uploads) == 2
    assert len(store.objects) == 1
    assert store.worker(rows).entity.results == rows


def test_failed_block_upload_preserves_the_previous_cursor_and_pending_rows(
    stored_import, monkeypatch,
):
    from lagniappe.core.tools.database import assets

    store = stored_import
    rows = [{"row": str(i)} for i in range(26)]
    store.worker(rows).run_batch(limit=24)
    with monkeypatch.context() as patch:
        patch.setattr(assets, "save_text", Mock(side_effect=TimeoutError("offline")))
        with pytest.raises(TimeoutError):
            store.worker(rows).run_batch()
    failed = store.worker(rows)
    assert failed.cursor == 24 and failed.run_status == "failed"
    assert failed.entity.results == rows[:24]
    monkeypatch.setattr(failed, "save", lambda: store.transaction.entity.update(
        execution=json.dumps(failed.execution)
    ))
    failed.restart()
    assert store.worker(rows).run_batch().state == "completed"
    assert store.worker(rows).entity.results == rows


@pytest.mark.parametrize("committed", [False, True], ids=["before-commit", "lost-ack"])
def test_block_cleanup_checks_the_durable_cursor_after_timeout(
    stored_import, monkeypatch, committed,
):
    store = stored_import
    rows = [{"row": "pending"}, {"row": "last"}]
    store.worker(rows).run_batch(limit=1)
    commit = database_ingress.commit_ingress_row

    def timeout(*args, **kwargs):
        if committed:
            commit(*args, **kwargs)
        raise TimeoutError("no response")

    monkeypatch.setattr(database_ingress, "commit_ingress_row", timeout)
    with pytest.raises(TimeoutError):
        store.worker(rows).run_batch()
    reloaded = store.worker(rows)
    if committed:
        assert reloaded.run_status == "completed"
        assert reloaded.entity.results == rows
        assert len(store.objects) == 1
    else:
        assert reloaded.run_status == "failed"
        assert reloaded.entity.results == rows[:1]
        assert not store.objects


def test_resume_legacy_results_hides_uncommitted_slot_and_spills_wide_row(stored_import):
    store = stored_import
    rows = [{"row": "first"}, {"row": "x" * 70000}, {"row": "last"}]
    entity = store.worker(rows).entity
    entity.properties.results.save_slots([rows[0], {"row": "stale"}])
    store.transaction.entity.update(
        assets=entity.db["assets"], execution=json.dumps({"cursor": 1, "status": "queued"}),
    )
    assert store.worker(rows).entity.results == rows[:1]
    assert store.worker(rows).run_batch(limit=1).processed == 2
    assert "result_tail" not in store.transaction.entity
    assert store.uploads[-1] == [rows[1]]
    assert store.worker(rows).entity.results == rows[:2]
    store.worker(rows).run_batch()
    assert store.worker(rows).entity.results == rows


def test_large_workflow_leaves_room_for_other_ingress_properties(stored_import):
    store = stored_import
    store.transaction.entity["workflow"] = json.dumps({
        "current": "IMPORTING", "columns": "x" * (970 * 1024),
    })
    rows = [{"row": "y" * (60 * 1024)}, {"row": "last"}]
    store.worker(rows).run_batch(limit=1)
    assert "result_tail" not in store.transaction.entity
    assert store.worker(rows).entity.results == rows[:1]


def test_result_groups_keep_order_and_retire_parts_only_after_commit(stored_import):
    store = stored_import
    rows = [{"row": str(i)} for i in range(626)]
    for _ in range(24):
        store.worker(rows).run_batch()
    assert len(store.objects) == 24
    assert store.worker(rows).run_batch().processed == 625
    assert len(store.retired) == 24
    assert len(store.objects) == 1
    assert store.worker(rows).entity.results == rows[:625]
    assert store.worker(rows).run_batch().state == "completed"
    assert store.worker(rows).entity.results == rows
    assert len(store.objects) == 2


def test_ingress_fingerprint_tracks_committed_cursor_and_status_independently(monkeypatch):
    now = datetime(2026, 7, 16, tzinfo=UTC)
    row, datastore = _database(monkeypatch, {"status": "queued", "cursor": 0, "total_rows": 3})
    candidate = SimpleNamespace(key="ingress", db=dict(row))

    def fingerprint():
        entity = Entities.INGRESS(testing=True)
        entity.db.update(datastore.transaction_instance.entity)
        assert entity.modified == now
        return entity.fingerprint

    assert database_ingress.commit_ingress_row("ingress", 0, candidate, (), now)["committed"]
    first = fingerprint()
    assert database_ingress.commit_ingress_row("ingress", 1, candidate, (), now)["committed"]
    second = fingerprint()
    assert first != second
    assert database_ingress.update_ingress_status("ingress", "stopped", now)["updated"]
    assert fingerprint() != second


def test_ingress_row_retry_keeps_generator_writes_and_masks(monkeypatch):
    from google.api_core.exceptions import Aborted

    entity, datastore = _database(monkeypatch, {"status": "queued", "cursor": 0})
    candidate = SimpleNamespace(key="ingress", db=dict(entity))
    page = SimpleNamespace(key="page", db={"type": "page", "name": "Garden"})
    transaction = datastore.transaction_instance
    original_put = transaction.put
    attempts = []

    def put(raw):
        if raw["type"] == "ingress":
            attempts.append(raw)
            if len(attempts) == 1:
                raise Aborted("contention")
        original_put(raw)

    monkeypatch.setattr(transaction, "put", put)
    plan = ((item, iter(["name"])) for item in (page,))
    result = database_ingress.commit_ingress_row(
        "ingress", 0, candidate, plan, datetime.now(UTC)
    )
    assert len(attempts) == 2
    assert result["execution"]["cursor"] == 1
    assert transaction.saved == [page.db, candidate.db]
    assert transaction.mutations[0].property_mask.paths == ["name"]


def test_ingress_row_commit_rejects_duplicate_cursor(monkeypatch):
    now = datetime(2026, 7, 16, tzinfo=UTC)
    entity, datastore = _database(
        monkeypatch,
        {"status": "queued", "cursor": 0},
    )
    candidate = SimpleNamespace(key="ingress", db=dict(entity))
    committed = database_ingress.commit_ingress_row(
        "ingress", 0, candidate, ((candidate, None),), now
    )
    assert committed["committed"] is True
    assert committed["execution"]["cursor"] == 1

    duplicate = SimpleNamespace(key="ingress", db=dict(committed["entity"]))
    rejected = database_ingress.commit_ingress_row(
        "ingress", 0, duplicate, ((duplicate, None),), now
    )
    assert rejected["committed"] is False
    assert rejected["reason"] == "cursor"
    assert rejected["execution"]["cursor"] == 1
    assert datastore.transaction_instance.saved == []
    assert json.loads(datastore.transaction_instance.entity["execution"])["cursor"] == 1


def test_ingress_stop_is_durable_and_preserves_current_row_boundary(monkeypatch):
    now = datetime(2026, 7, 16, tzinfo=UTC)
    entity, datastore = _database(
        monkeypatch,
        {
            "status": "running",
            "cursor": 0,
            "lease_token": "lease-one",
            "lease_expires": "legacy-lease",
        },
    )
    stopped = database_ingress.update_ingress_status("ingress", "stopped", now)
    assert stopped["execution"]["status"] == "stopped"
    assert "lease_token" not in stopped["execution"]
    assert "lease_expires" not in stopped["execution"]
    assert json.loads(datastore.transaction_instance.entity["execution"]) == {
        "status": "stopped", "cursor": 0
    }

    candidate = SimpleNamespace(key="ingress", db=dict(entity))
    committed = database_ingress.commit_ingress_row(
        "ingress", 0, candidate, ((candidate, None),), now
    )
    assert committed["committed"] is False
    assert committed["reason"] == "state"
    assert committed["execution"]["cursor"] == 0
    assert datastore.transaction_instance.saved == []


def test_ingress_row_commit_requires_expected_cursor_and_applies_masks(monkeypatch):
    now = datetime(2026, 7, 16, tzinfo=UTC)
    entity, datastore = _database(
        monkeypatch,
        {"status": "queued", "cursor": 2},
    )
    candidate = SimpleNamespace(key="ingress", db=dict(entity))
    dependent = SimpleNamespace(
        key="category",
        db={"type": "category", "modified": now},
    )
    rejected = database_ingress.commit_ingress_row(
        "ingress", 1, candidate, ((candidate, None),), now
    )
    assert rejected["committed"] is False
    assert rejected["reason"] == "cursor"
    assert datastore.transaction_instance.saved == []
    assert json.loads(datastore.transaction_instance.entity["execution"])["cursor"] == 2

    committed = database_ingress.commit_ingress_row(
        "ingress",
        2,
        candidate,
        ((candidate, None), (dependent, ("modified",))),
        now,
    )
    assert committed["committed"] is True
    assert committed["execution"]["cursor"] == 3
    mutation = datastore.transaction_instance.mutations[0]
    assert mutation.upsert is None
    assert mutation.update is dependent.db
    assert mutation.property_mask.paths == ["modified"]
    stored = deepcopy(datastore.transaction_instance.entity)
    assert json.loads(stored["execution"])["cursor"] == 3
    assert stored["modified"] == now

    datastore.transaction_instance.fail_commit = True
    with pytest.raises(RuntimeError, match="commit unavailable"):
        database_ingress.commit_ingress_row(
            "ingress", 3, candidate, ((candidate, None),), now
        )
    assert datastore.transaction_instance.entity == stored


def test_ingress_status_update_is_cursor_checked(monkeypatch):
    now = datetime(2026, 7, 16, tzinfo=UTC)
    _entity, datastore = _database(
        monkeypatch,
        {"status": "queued", "cursor": 1},
    )
    stale = database_ingress.update_ingress_status(
        "ingress",
        "failed",
        now,
        expected_cursor=0,
        error="failed",
    )
    assert stale["updated"] is False
    assert stale["reason"] == "cursor"
    assert datastore.transaction_instance.saved == []

    updated = database_ingress.update_ingress_status(
        "ingress",
        "failed",
        now,
        expected_cursor=1,
        error="failed",
    )
    assert updated["updated"] is True
    assert updated["execution"]["status"] == "failed"
    assert updated["execution"]["cursor"] == 1
    assert updated["execution"]["error"] == "failed"
    assert json.loads(datastore.transaction_instance.entity["execution"]) == {
        "status": "failed", "cursor": 1, "error": "failed"
    }


def test_finalize_process_csv_accepts_tsv_and_rejects_plain_text():
    for mimetype in ("text/csv", "text/tab-separated-values"):
        entity = _ingress(stage="PROCESS_CSV", rows=[{"name": "Row 1"}])
        entity.mimetype = mimetype
        service = ingress_tools.IngressService(entity)
        assert service.finalize() is True
        assert entity.properties.process_csv.error is None

    plain = _ingress(stage="PROCESS_CSV", rows=[{"name": "Row 1"}])
    plain.mimetype = "text/plain"
    service = ingress_tools.IngressService(plain)
    assert service.finalize() is False
    assert plain.properties.process_csv.error == "File must be a CSV or TSV file."


def _raw_datastore_entity(key, data=None):
    from google.cloud.datastore import Entity as DatastoreEntity

    raw = DatastoreEntity(key=key)
    if data:
        raw.update(data)
    return raw


def _real_task_ingress(rows, *, combine_history=True, form=None, model=None, project=None):
    from google.cloud.datastore import Key

    if form is None:
        form = Entities.FORM(
            _raw_datastore_entity(
                Key("models", "daily-form", project="test-proj"),
                {
                    "type": "form",
                    "name": "Daily Routine",
                    "form_type": "task",
                    "generation": 0,
                    "version": "v0",
                    "schema": json.dumps(
                        [
                            {
                                "id": "sleep",
                                "type": "input",
                                "input": "number",
                                "title": "Sleep (hrs)",
                            },
                            {
                                "id": "notes",
                                "type": "textarea",
                                "title": "Notes",
                            },
                        ]
                    ),
                },
            )
        )

    entity = Entities.INGRESS(
        _raw_datastore_entity(
            Key("ingress", "hist-import", project="test-proj"),
            {
                "type": "ingress",
                "hash": "hist_import_hash",
                "name": "Daily Import",
                "active": True,
                "requires": ["site"],
                "ingress_format": 1,
            },
        )
    )
    entity.form = form
    if project is not None:
        entity.project = project
    if model is not None:
        entity.model = model
    entity.save_asset = lambda content, *_args, **_kwargs: SimpleNamespace(
        get=lambda: content
    )
    entity.properties.rows._asset = list(rows)
    entity.get_process("workflow").update(
        {
            "current": "IMPORTING",
            "highest_completed": "VERIFY_IMPORT",
            "configuration_revision": 1,
            "process_csv": {
                "columns": {
                    "col-page": {"label": "Page Name", "type": "string"},
                    "col-task": {"label": "Task Name", "type": "string"},
                    "col-completed": {"label": "Completed On", "type": "date"},
                    "col-due": {"label": "Due Date", "type": "date"},
                    "col-sleep": {"label": "Sleep (hrs)", "type": "number"},
                    "col-notes": {"label": "Notes", "type": "string"},
                },
                "row_count": len(rows),
                "column_count": 6,
                "delimiter": ",",
                "complete": True,
            },
            "choose_type": {"entity-type": "task", "complete": True},
            "choose_parent": {"task-name": "Daily Routine", "complete": True},
            "choose_form": {"form-choice": "existing-form", "complete": True},
            "assign_columns": {
                "col-page": "name",
                "col-task": "task_name",
                "col-completed": "completed_on",
                "col-due": "due_date",
                "col-sleep": "sleep",
                "col-notes": "notes",
                "complete": True,
            },
            "verify_import": {
                "index-from": "name",
                "index-to": "name",
                "index-field-choice": "name",
                "fuzzy-page": True,
                "combine-history": combine_history,
                "complete": True,
            },
        }
    )
    entity.get_process("execution").update(
        {
            "status": "queued",
            "cursor": 0,
            "total_rows": len(rows),
            "dispatch_sequence": 1,
        }
    )
    return entity, form


def test_completed_task_import_captures_valid_completion_and_parents_history(monkeypatch):
    from google.cloud.datastore import Key
    from lagniappe.core.properties import common_entity
    from lagniappe.core.tools.database import get as db_get
    from lagniappe.core.tools.database import utility as db_util
    from lagniappe.core.tools.forms import definitions as form_definitions

    monkeypatch.setattr(common_entity.cache, "check_hash", lambda _h: False)

    page = Entities.PAGE(
        _raw_datastore_entity(
            Key("instances", "maya-page", project="test-proj"),
            {"type": "page", "name": "Maya Wellstring", "hash": "maya_hash"},
        )
    )

    rows = [
        {
            "col-page": "Maya Wellstring",
            "col-task": "Daily Routine",
            "col-completed": "2026-01-05",
            "col-due": "",
            "col-sleep": "7.5",
            "col-notes": "Solid night",
        }
    ]
    ingress_entity, form = _real_task_ingress(rows, combine_history=False)
    service = ingress_tools.IngressService(ingress_entity)

    monkeypatch.setattr(
        ingress_tools.planner.files,
        "find_page",
        lambda *_a, **_kw: {"id": page.urlsafe_key, "warnings": [], "errors": []},
    )
    monkeypatch.setattr(
        ingress_tools.IngressMutationPlanner,
        "_load_task_page",
        lambda self, _pid: page,
    )
    monkeypatch.setattr(db_get, "entity", lambda key: None)
    monkeypatch.setattr(db_util, "create_entity", lambda key: _raw_datastore_entity(key))
    monkeypatch.setattr(
        form_definitions.database_get,
        "entities",
        lambda *keys: [],
    )
    monkeypatch.setattr(
        ingress_tools.service.database_utility,
        "create_named_key",
        lambda kind, name, parent=None: Key(
            kind,
            name,
            parent=getattr(parent, "key", parent),
            project="test-proj",
        ),
    )

    planner = ingress_tools.IngressMutationPlanner(
        ingress_entity, row_index=0, service=service
    )
    plan = planner.plan(rows[0])

    assert not plan.result.get("errors")
    assert len(plan.entities) == 1
    task = plan.entities[0]
    assert isinstance(task, Entities.TASK)
    assert task.completed is True
    assert task.properties.submission.value["sleep"] == 7.5
    assert task.db.get("completed_submission") is not None
    # Verify completion passes the durable write boundary validator.
    form_definitions.validate_completion_write(task, None)


def test_combine_history_groups_rows_into_one_task_and_parents_snapshots(monkeypatch):
    from google.cloud.datastore import Key
    from lagniappe.core.properties import common_entity
    from lagniappe.core.tools.database import get as db_get
    from lagniappe.core.tools.database import utility as db_util
    from lagniappe.core.tools.forms import definitions as form_definitions

    monkeypatch.setattr(common_entity.cache, "check_hash", lambda _h: False)

    page = Entities.PAGE(
        _raw_datastore_entity(
            Key("instances", "maya-page", project="test-proj"),
            {"type": "page", "name": "Maya Wellstring", "hash": "maya_hash"},
        )
    )

    rows = [
        {
            "col-page": "Maya Wellstring",
            "col-task": "Daily Routine",
            "col-completed": "2026-01-01",
            "col-due": "",
            "col-sleep": "7.0",
            "col-notes": "Day 1",
        },
        {
            "col-page": "Maya Wellstring",
            "col-task": "Daily Routine",
            "col-completed": "2026-01-03",
            "col-due": "",
            "col-sleep": "8.2",
            "col-notes": "Day 3",
        },
        {
            "col-page": "Maya Wellstring",
            "col-task": "Daily Routine",
            "col-completed": "2026-01-02",
            "col-due": "2026-01-10",
            "col-sleep": "6.4",
            "col-notes": "Day 2",
        },
    ]
    ingress_entity, form = _real_task_ingress(rows, combine_history=True)
    service = ingress_tools.IngressService(ingress_entity)

    store: dict[Key, Entities.TASK | Entities.TASK_HISTORY] = {}

    def fake_create_named_key(kind, name, parent=None):
        parent_key = getattr(parent, "key", parent)
        return Key(kind, name, parent=parent_key, project="test-proj")

    def fake_fetch_one(identifier, *, request=None):
        key = getattr(identifier, "key", identifier)
        stored = store.get(key)
        if stored is None:
            return None
        clone = Entities.TASK(_raw_datastore_entity(stored.key, deepcopy(dict(stored.db))))
        clone.properties.form.attach({form.key: form})
        clone.properties.page.attach({page.key: page})
        return clone

    monkeypatch.setattr(
        ingress_tools.planner.files,
        "find_page",
        lambda *_a, **_kw: {"id": page.urlsafe_key, "warnings": [], "errors": []},
    )
    monkeypatch.setattr(
        ingress_tools.IngressMutationPlanner,
        "_load_task_page",
        lambda self, _pid: page,
    )
    monkeypatch.setattr(
        ingress_tools.planner,
        "page_task_roots",
        lambda _p: [],
    )
    monkeypatch.setattr(db_get, "entity", lambda key: store[key].db if key in store else None)
    monkeypatch.setattr(db_util, "create_entity", lambda key: _raw_datastore_entity(key))
    monkeypatch.setattr(
        ingress_tools.service.database_utility,
        "create_named_key",
        fake_create_named_key,
    )
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        staticmethod(fake_fetch_one),
    )
    monkeypatch.setattr(
        form_definitions.database_get,
        "entities",
        lambda *keys: [store[k].db for k in keys if k in store],
    )

    saved_histories: list[Entities.TASK_HISTORY] = []
    for idx, row in enumerate(rows):
        planner = ingress_tools.IngressMutationPlanner(
            ingress_entity, row_index=idx, service=service
        )
        plan = planner.plan(row)
        assert not plan.result.get("errors"), plan.result
        task = plan.entities[0]
        persisted = store.get(task.key)
        form_definitions.validate_completion_write(
            task, persisted.db if persisted else None
        )
        for hist in task.new_history_created:
            form_definitions.validate_completion_write(hist, None)
            assert hist.key is not None and hist.key.parent == task.key
            assert hist.name == "Daily Routine"
            saved_histories.append(hist)
            store[hist.key] = hist
        store[task.key] = task

    tasks = [e for e in store.values() if isinstance(e, Entities.TASK)]
    assert len(tasks) == 1
    final_task = tasks[0]
    assert final_task.completed is False
    assert final_task.due_date == datetime(2026, 1, 10, tzinfo=UTC)
    assert len(saved_histories) == 3
    by_day = {
        h.completed_on.strftime("%Y-%m-%d"): h.properties.submission.value
        for h in saved_histories
    }
    assert by_day == {
        "2026-01-01": {"sleep": 7.0, "notes": "Day 1"},
        "2026-01-02": {"sleep": 6.4, "notes": "Day 2"},
        "2026-01-03": {"sleep": 8.2, "notes": "Day 3"},
    }


def test_combine_history_appends_to_existing_open_task_and_safe_delete(monkeypatch):
    from google.cloud.datastore import Key
    from lagniappe.core.properties import common_entity
    from lagniappe.core.tools.database import get as db_get
    from lagniappe.core.tools.database import utility as db_util
    from lagniappe.core.tools.forms import definitions as form_definitions

    monkeypatch.setattr(common_entity.cache, "check_hash", lambda _h: False)

    page = Entities.PAGE(
        _raw_datastore_entity(
            Key("instances", "maya-page", project="test-proj"),
            {"type": "page", "name": "Maya Wellstring", "hash": "maya_hash"},
        )
    )

    rows = [
        {
            "col-page": "Maya Wellstring",
            "col-task": "Daily Routine",
            "col-completed": "2026-04-01",
            "col-due": "",
            "col-sleep": "7.8",
            "col-notes": "Gen 1 entry",
        },
        {
            "col-page": "Maya Wellstring",
            "col-task": "Daily Routine",
            "col-completed": "2026-04-02",
            "col-due": "",
            "col-sleep": "8.1",
            "col-notes": "Gen 1 entry 2",
        },
    ]
    ingress_entity, form = _real_task_ingress(rows, combine_history=True)
    form.generation = 1
    service = ingress_tools.IngressService(ingress_entity)

    existing_task = Entities.TASK(
        _raw_datastore_entity(
            Key("instances", "preexisting-task", project="test-proj"),
            {
                "type": "task",
                "name": "Daily Routine",
                "completed": False,
                "due_date": datetime(2026, 12, 19, tzinfo=UTC),
                "form": form.key,
                "page": page.key,
                "generation": 1,
            },
        )
    )
    existing_task.properties.form.attach({form.key: form})
    existing_task.properties.page.attach({page.key: page})

    store = {existing_task.key: existing_task}

    def fake_create_named_key(kind, name, parent=None):
        parent_key = getattr(parent, "key", parent)
        return Key(kind, name, parent=parent_key, project="test-proj")

    def fake_fetch_one(identifier, *, request=None):
        key = getattr(identifier, "key", identifier)
        stored = store.get(key)
        if stored is None:
            return None
        clone = Entities.TASK(_raw_datastore_entity(stored.key, deepcopy(dict(stored.db))))
        clone.properties.form.attach({form.key: form})
        clone.properties.page.attach({page.key: page})
        return clone

    monkeypatch.setattr(
        ingress_tools.planner.files,
        "find_page",
        lambda *_a, **_kw: {"id": page.urlsafe_key, "warnings": [], "errors": []},
    )
    monkeypatch.setattr(
        ingress_tools.IngressMutationPlanner,
        "_load_task_page",
        lambda self, _pid: page,
    )
    monkeypatch.setattr(
        ingress_tools.planner,
        "page_task_roots",
        lambda _p: [existing_task],
    )
    monkeypatch.setattr(db_get, "entity", lambda key: store[key].db if key in store else None)
    monkeypatch.setattr(db_util, "create_entity", lambda key: _raw_datastore_entity(key))
    monkeypatch.setattr(
        ingress_tools.service.database_utility,
        "create_named_key",
        fake_create_named_key,
    )
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        staticmethod(fake_fetch_one),
    )
    monkeypatch.setattr(
        form_definitions.database_get,
        "entities",
        lambda *keys: [store[k].db for k in keys if k in store],
    )

    appended_histories = []
    results = []
    for idx, row in enumerate(rows):
        planner = ingress_tools.IngressMutationPlanner(
            ingress_entity, row_index=idx, service=service
        )
        plan = planner.plan(row)
        assert not plan.result.get("errors"), plan.result
        assert plan.result["appended"] is True
        assert len(plan.result["history_keys"]) == 1
        task = plan.entities[0]
        assert task.key == existing_task.key
        assert task.completed is False
        assert task.due_date == datetime(2026, 12, 19, tzinfo=UTC)
        assert len(task.new_history_created) == 1
        hist = task.new_history_created[0]
        assert hist.generation == 1
        assert hist.key.parent == existing_task.key
        appended_histories.append(hist)
        store[hist.key] = hist
        store[task.key] = task
        results.append(plan.result)

    # Verify Delete Imported removes ONLY the appended history entries, NOT the pre-existing Task.
    ingress_entity.properties.results._asset = list(results)
    ingress_entity.get_process("execution")["cursor"] = len(results)
    deleted_entities = []
    by_urlsafe = {h.urlsafe_key: h for h in appended_histories}
    by_urlsafe[existing_task.urlsafe_key] = existing_task

    monkeypatch.setattr(
        Entities,
        "fetch",
        staticmethod(lambda *ids, **_kw: [by_urlsafe[i] for i in ids if i in by_urlsafe]),
    )
    monkeypatch.setattr(
        Entities,
        "delete",
        staticmethod(lambda *ents: deleted_entities.extend(ents)),
    )

    removed_count = ingress_entity.delete_imported_entities()
    assert removed_count == 2
    assert all(isinstance(e, Entities.TASK_HISTORY) for e in deleted_entities)
    assert existing_task not in deleted_entities
    assert ingress_entity.results == []


def test_ingress_commit_rejects_active_form_migration_and_cleans_temp_attrs(
    stored_import, monkeypatch,
):
    from google.cloud import datastore
    from lagniappe.core.exceptions import ValidationError

    store = stored_import
    form_key = datastore.Key("models", "migrating-form", project="test")
    page_key = datastore.Key("instances", "page-1", project="test")
    persisted_form = datastore.Entity(key=form_key)
    persisted_form.update(
        type="form",
        hash="form1",
        name="Survey",
        generation=1,
        pending_form_change=json.dumps({"id": "chg-1", "phase": "applying"}),
    )
    store.datastore.records[form_key] = persisted_form

    planned_page = {}

    def plan(planner, row):
        raw = datastore.Entity(key=page_key)
        raw.update(
            type="page",
            hash="page1",
            name="Garden",
            form=form_key,
            generation=1,
            submission=json.dumps({"field": "value"}),
        )
        page = Entities.PAGE(raw)
        page._mutation_persisted_row = None
        page._completion_persisted_row = None
        page._completion_persisted_forms = {form_key: persisted_form}
        planned_page["entity"] = page
        return IngressMutationPlan(planner.row_index, "row:0", row, (page,))

    monkeypatch.setattr(ingress_tools.IngressMutationPlanner, "plan", plan)
    rows = [{"row": "first"}]
    worker = store.worker(rows)

    with pytest.raises(ValidationError, match="being updated"):
        worker.run_batch()

    page = planned_page["entity"]
    assert not hasattr(page, "_mutation_persisted_row")
    assert not hasattr(page, "_completion_persisted_row")
    assert not hasattr(page, "_completion_persisted_forms")
    assert worker.cursor == 0
    assert worker.run_status == "failed"
    assert not store.objects
    assert not any(e.get("type") == "page" for e in store.transaction.saved)
    assert json.loads(store.transaction.entity["execution"])["cursor"] == 0


@pytest.mark.parametrize("race_kind", ["form_generation", "completed_task_edit"])
def test_ingress_commit_checks_guards_in_transaction_and_discards_block(
    stored_import, monkeypatch, race_kind,
):
    from google.cloud import datastore
    from lagniappe.core.exceptions import MutationConflict
    from lagniappe.core.tools.database import assets
    from lagniappe.core.tools.forms import definitions as form_definitions

    store = stored_import
    form_key = datastore.Key("models", "task-form", project="test")
    page_key = datastore.Key("instances", "page-1", project="test")
    task_key = datastore.Key("instances", "grouped-task", project="test")

    persisted_form = datastore.Entity(key=form_key)
    persisted_form.update(type="form", hash="f1", name="Daily", generation=1)
    persisted_page = datastore.Entity(key=page_key)
    persisted_page.update(type="page", hash="p1", name="Maya")
    persisted_task = datastore.Entity(key=task_key)
    persisted_task.update(
        type="task",
        hash="t1",
        name="Daily Routine",
        page=page_key,
        form=form_key,
        generation=1,
        completed=False,
        submission=json.dumps({"sleep": 7}),
    )
    store.datastore.records[form_key] = persisted_form
    store.datastore.records[page_key] = persisted_page
    store.datastore.records[task_key] = persisted_task

    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda ident, **_kw: (
            Entities.TASK(deepcopy(store.datastore.records[ident]))
            if ident == task_key
            else ident
        ),
    )
    monkeypatch.setattr(
        form_definitions.database_get,
        "entities",
        lambda *keys: [
            deepcopy(store.datastore.records[k])
            for k in keys
            if k in store.datastore.records
        ],
    )

    discarded_attempts = []
    monkeypatch.setattr(
        assets,
        "delete_file_generation",
        lambda path, visibility, generation: (
            discarded_attempts.append((path, generation))
            or store.objects.pop(path, None) is not None
        ),
    )

    planned_task = {}

    def plan(planner, row):
        form = Entities.FORM(deepcopy(persisted_form))
        page = Entities.PAGE(deepcopy(persisted_page))
        task = Entities.TASK(deepcopy(persisted_task))
        task.properties.form.attach({form_key: form})
        task.properties.page.attach({page_key: page})
        task._form_attempt_assets = [
            {"path": "attempt/file.png", "visibility": "private", "generation": "99"}
        ]
        if race_kind == "completed_task_edit":
            task.db["submission"] = json.dumps({"sleep": 8})
        planned_task["entity"] = task
        return IngressMutationPlan(planner.row_index, "row:0", row, (task,))

    monkeypatch.setattr(ingress_tools.IngressMutationPlanner, "plan", plan)

    original_commit_row = database_ingress.commit_ingress_row

    def racing_commit(*args, **kwargs):
        if race_kind == "form_generation":
            store.datastore.records[form_key]["generation"] = 2
        else:
            store.datastore.records[task_key]["completed"] = True
            store.datastore.records[task_key]["submission"] = json.dumps({"sleep": 9})
        return original_commit_row(*args, **kwargs)

    monkeypatch.setattr(database_ingress, "commit_ingress_row", racing_commit)

    worker = store.worker([{"row": "entry"}])
    with pytest.raises(MutationConflict):
        worker.run_batch()

    assert worker.cursor == 0
    assert worker.run_status == "failed"
    assert not store.objects
    assert ("attempt/file.png", "99") in discarded_attempts
    assert not hasattr(planned_task["entity"], "_mutation_persisted_row")
    assert json.loads(store.transaction.entity["execution"])["cursor"] == 0
    assert not any(e.get("type") == "task" for e in store.transaction.saved)


def test_ingress_run_batch_discards_block_on_conflict_even_if_cursor_advanced(
    stored_import, monkeypatch,
):
    from lagniappe.core.exceptions import MutationConflict

    store = stored_import

    def conflict_commit(*_args, **_kwargs):
        # Simulate another worker advancing the cursor before fail_run reads it.
        store.transaction.entity["execution"] = json.dumps(
            {"cursor": 1, "status": "queued", "total_rows": 1}
        )
        raise MutationConflict("Saved state changed while saving; reload and retry.")

    monkeypatch.setattr(database_ingress, "commit_ingress_row", conflict_commit)
    worker = store.worker([{"row": "entry"}])

    with pytest.raises(MutationConflict):
        worker.run_batch()

    assert worker.cursor == 1
    assert not store.objects
