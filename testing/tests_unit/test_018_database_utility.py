from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from google.auth.credentials import AnonymousCredentials
from google.cloud.datastore import Client, Entity, Key, helpers
from google.cloud.datastore_v1.types import RunAggregationQueryResponse, RunQueryResponse

from lagniappe import CONFIG
from lagniappe.core.tools.database import get, utility
from lagniappe.core.definitions import Restriction
from lagniappe.core.tools.database import filter as database_filter
from lagniappe.core.tools.database.filter import Filter, Query, Results


def test_create_keys_retains_kind_parent_and_numeric_ids(monkeypatch):
    client = Client(project="unit-project", credentials=AnonymousCredentials())
    calls = []

    def allocate(partial, count):
        calls.append((partial, count))
        return [partial.completed_key(i + 101) for i in range(count)]

    monkeypatch.setattr(client, "allocate_ids", allocate)
    monkeypatch.setattr(utility, "DATA", SimpleNamespace(datastore=client))
    parent = client.key(utility.KINDS.project.value, 42)
    keys = utility.create_keys("model", parent, 3)
    assert len(calls) == 1
    assert [key.id for key in keys] == [101, 102, 103]
    assert all(key.parent == parent and key.kind == utility.KINDS.model.value for key in keys)
    assert utility.create_key("page", None).parent is None
    assert calls[-1][1] == 1
    for count in (0, 51):
        with pytest.raises(ValueError):
            utility.create_keys("page", None, count)
    assert len(calls) == 2


@pytest.fixture
def reference_datastore(monkeypatch):
    """Run real query construction against an explicit Datastore RPC boundary."""
    client = Client(project="unit-project", credentials=AnonymousCredentials())
    rows = {}
    queries = []
    lookups = []

    def matches(row, predicate):
        if predicate._pb.HasField("composite_filter"):
            branch = predicate.composite_filter
            values = [matches(row, item) for item in branch.filters]
            return any(values) if branch.op.name == "OR" else all(values)
        field = predicate.property_filter
        # Reference selection must happen in Datastore, not after a type scan.
        assert field.property.name in {"form", "forms"}
        assert field.op.name == "IN"
        keys = {helpers.key_from_protobuf(value.key_value._pb)
                for value in field.value.array_value.values}
        value = row.get(field.property.name)
        return bool(keys.intersection(value if isinstance(value, list) else [value]))

    def run_query(request, **kwargs):
        from google.cloud.datastore_v1.types import Query as QueryProto

        query = QueryProto(request["query"])
        queries.append(query)
        found = [row for row in rows.values() if matches(row, query.filter)]
        return RunQueryResponse(batch={
            "entity_results": [{"entity": helpers.entity_to_protobuf(row)} for row in found],
            "more_results": "NO_MORE_RESULTS",
        })

    def lookup(keys):
        lookups.append(list(keys))
        return [rows[key] for key in keys if key in rows]

    client._datastore_api_internal = SimpleNamespace(run_query=Mock(side_effect=run_query))
    monkeypatch.setattr(database_filter, "DATA", SimpleNamespace(datastore=client))
    monkeypatch.setattr(get, "DATA", SimpleNamespace(datastore=SimpleNamespace(get_multi=lookup)))

    def add(name, kind="category", parent=None, **values):
        row = Entity(client.key(get.KINDS.models.value, name, parent=parent))
        row.update(type=kind, **values)
        rows[row.key] = row
        return row

    return SimpleNamespace(client=client, add=add, queries=queries, lookups=lookups)


def test_form_users_filters_references_and_preserves_owner_set(reference_datastore):
    db = reference_datastore
    form = SimpleNamespace(key=db.client.key("models", "requested"))
    other = db.client.key("models", "other")
    primary = db.add("primary", form=form.key)
    secondary = db.add("secondary", form=other, forms=[form.key])
    both = db.add("both", form=form.key, forms=[form.key], active=False, reserved=True)
    project = db.add("project", kind="project")
    model = db.add("model", kind="model", parent=project.key, form=form.key)
    model_two = db.add("model-two", kind="model", parent=project.key, form=form.key)
    db.add("unrelated", form=other)
    db.add("not-an-owner", kind="form", form=form.key)

    result = get.form_users(form)

    assert {row.key for row in result} == {
        primary.key, secondary.key, both.key, model.key, model_two.key, project.key,
    }
    assert len(result) == 6
    assert next(row for row in result if row.key == both.key)["active"] is False
    assert len(db.queries) == 1
    assert db.lookups == [[project.key]]


@pytest.mark.parametrize(("count", "query_count"), [(15, 1), (25, 2), (31, 3)])
def test_form_users_bounds_batches_and_deduplicates_owners(reference_datastore, count, query_count):
    from math import prod

    db = reference_datastore
    forms = [SimpleNamespace(key=db.client.key("models", f"form-{i}")) for i in range(count)]
    owners = [db.add(f"owner-{i}", form=form.key) for i, form in enumerate(forms)]
    repeated = db.add("repeated", forms=[form.key for form in forms])
    project = db.add("project", kind="project")
    model = db.add("model", kind="model", parent=project.key,
                   form=forms[0].key, forms=[forms[-1].key])

    result = get.form_users(*forms, forms[0])

    assert {row.key for row in result} == {
        *(row.key for row in owners), repeated.key, model.key, project.key,
    }
    assert len(result) == count + 3
    assert len(db.queries) == query_count
    assert db.lookups == [[project.key]]
    def disjunctions(predicate):
        if predicate._pb.HasField("property_filter"):
            return len(predicate.property_filter.value.array_value.values)
        branches = predicate.composite_filter
        counts = [disjunctions(branch) for branch in branches.filters]
        return sum(counts) if branches.op.name == "OR" else prod(counts)

    assert all(0 < disjunctions(query.filter) <= 30 for query in db.queries)


def test_form_users_empty_input_does_not_read(reference_datastore):
    assert get.form_users() == []
    assert reference_datastore.queries == []
    assert reference_datastore.lookups == []


@pytest.mark.parametrize("revision", ["new", "legacy"])
def test_cache_acknowledgement_is_revision_checked_and_masked(monkeypatch, revision):
    from contextlib import nullcontext
    from copy import deepcopy
    from google.cloud.datastore import Entity
    from google.cloud.datastore.batch import Batch
    from google.api_core.exceptions import Aborted

    key = Key("users", "actor", project="unit-project")
    row = Entity(key)
    row.update(invalidate_cache=True, admin=True, permissions="new permissions")
    if revision != "legacy":
        row["cache_invalidation_revision"] = revision
    transaction = Batch(SimpleNamespace(project="unit-project", namespace=None, database=None))
    transaction.begin()
    reads = []

    def get_row(requested, **kwargs):
        assert requested == key and kwargs["transaction"] is transaction
        reads.append(requested)
        if len(reads) == 1:
            raise Aborted("concurrent permission mutation")
        return deepcopy(row)

    monkeypatch.setattr(utility, "DATA", SimpleNamespace(datastore=SimpleNamespace(
        transaction=lambda: nullcontext(transaction), get=get_row,
    )))
    assert utility.acknowledge_user_cache(key, "superseded") is False
    assert transaction.mutations == []
    assert utility.acknowledge_user_cache(key, revision) is True
    mutation, = transaction.mutations
    assert list(mutation.property_mask.paths) == ["invalidate_cache"]
    assert mutation.update.properties["invalidate_cache"].boolean_value is False
    assert mutation.update.properties["admin"].boolean_value is True
    assert row["invalidate_cache"] is True  # the request snapshot was never saved
    row["invalidate_cache"] = False
    assert utility.acknowledge_user_cache(key, "superseded") is True
    assert len(transaction.mutations) == 1


@pytest.mark.unit
def test_empty_results_has_no_items_or_cursor():
    results = get._empty_results()

    assert list(results) == []
    assert results.next_cursor is None


@pytest.mark.unit
def test_results_use_normal_list_indexing_and_keep_cursor_metadata():
    results = Results(["first", "second", "third"], "next-page")

    assert results[0] == "first"
    assert results[-1] == "third"
    assert results[1:] == ["second", "third"]
    assert list(results) == ["first", "second", "third"]
    assert results.next_cursor == "next-page"


@pytest.mark.unit
def test_filter_preserves_explicit_deny_all_through_composition():
    denied = Filter().requires([])

    assert denied
    assert denied.is_denied
    assert denied.build() is not None
    assert not Filter().requires(Restriction.UNRESTRICTED)

    allowed_branch = Filter().eq("type", "page")
    mixed = Filter().any_of(denied, allowed_branch)
    assert not mixed.is_denied
    assert mixed.build() is not None

    only_denied = Filter().eq("active", True).any_of(
        Filter().requires([]),
        Filter(),
    )
    assert only_denied.is_denied
    assert only_denied.build() is not None


@pytest.mark.unit
def test_denied_query_terminals_do_not_create_datastore_query(monkeypatch):
    class Datastore:
        def query(self, **kwargs):
            raise AssertionError(f"Denied query reached Datastore: {kwargs}")

    monkeypatch.setattr(
        database_filter,
        "DATA",
        SimpleNamespace(datastore=Datastore()),
    )

    def denied_query():
        return Query("instances").filter(Filter().requires([]))

    results = denied_query().limit(25).cursor("cursor").fetch()
    assert list(results) == []
    assert results.next_cursor is None
    assert denied_query().fetch_all() == []
    assert denied_query().fetch_one() is None
    assert list(denied_query().fetch_iter()) == []
    assert denied_query().count() == 0


@pytest.fixture
def aggregation_datastore(monkeypatch):
    client = Client(project="unit-project", credentials=AnonymousCredentials())
    client._datastore_api_internal = SimpleNamespace(
        run_query=Mock(side_effect=AssertionError("Counting must not download entity keys.")),
        run_aggregation_query=Mock(),
    )
    monkeypatch.setattr(database_filter, "DATA", SimpleNamespace(datastore=client))
    return client


@pytest.mark.unit
@pytest.mark.parametrize("count", [0, 4, 1_000_000])
def test_query_count_uses_aggregation_without_fetching_entities(aggregation_datastore, count):
    client = aggregation_datastore
    api = client._datastore_api
    api.run_aggregation_query.return_value = RunAggregationQueryResponse(
        batch={
            "aggregation_results": [{"aggregate_properties": {"total": {"integer_value": count}}}],
            "more_results": "NO_MORE_RESULTS",
        },
    )
    parent = client.key("pages", "parent")
    query = (
        Query("instances", ancestor=parent)
        .filter(Filter().eq("type", "task").eq("active", True))
        .order("-modified").limit(1).cursor("ignored-for-count")
    )

    result = query.count()

    assert result == count
    assert type(result) is int  # The SDK decodes a zero count as 0.0.
    api.run_query.assert_not_called()
    api.run_aggregation_query.assert_called_once()
    request = api.run_aggregation_query.call_args.kwargs["request"]
    aggregation = request["aggregation_query"]
    assert len(aggregation.aggregations) == 1
    assert aggregation.aggregations[0].alias == "total"
    assert aggregation.aggregations[0]._pb.WhichOneof("operator") == "count"
    nested = aggregation.nested_query
    assert nested.kind[0].name == "instances"
    assert [item.property.name for item in nested.projection] == ["__key__"]
    assert nested.order[0].property.name == "modified"
    assert nested.order[0].direction.name == "DESCENDING"
    assert not nested._pb.HasField("limit")
    assert nested.start_cursor == b""
    def property_filters(filter):
        if filter._pb.HasField("property_filter"):
            yield filter.property_filter
        else:
            assert filter.composite_filter.op.name == "AND"
            for child in filter.composite_filter.filters:
                yield from property_filters(child)

    filters = {item.property.name: item for item in property_filters(nested.filter)}
    assert set(filters) == {
        "__key__", "type", "active",
    }
    assert filters["type"].op.name == "EQUAL"
    assert filters["type"].value.string_value == "task"
    assert filters["active"].op.name == "EQUAL"
    assert filters["active"].value.boolean_value is True
    ancestor = filters["__key__"]
    assert ancestor.op.name == "HAS_ANCESTOR"
    assert ancestor.value.key_value.path[-1].name == "parent"


@pytest.mark.unit
def test_query_count_propagates_aggregation_failure(aggregation_datastore):
    api = aggregation_datastore._datastore_api
    api.run_aggregation_query.side_effect = RuntimeError("Aggregation unavailable")

    with pytest.raises(RuntimeError, match="Aggregation unavailable"):
        Query("instances").count()

    api.run_query.assert_not_called()


@pytest.mark.unit
def test_groups_with_denied_hashes_does_not_query_datastore(monkeypatch):
    class Datastore:
        def query(self, **kwargs):
            raise AssertionError(f"Denied group query reached Datastore: {kwargs}")

    monkeypatch.setattr(
        database_filter,
        "DATA",
        SimpleNamespace(datastore=Datastore()),
    )

    assert get.groups([]) == []


@pytest.mark.unit
def test_save_persists_user_and_users_fingerprint_record(monkeypatch):
    saved = []

    class Datastore:
        def key(self, *parts):
            return parts

        def entity(self, key):
            return {"key": key}

        def get_multi(self, keys, missing=None):
            raise AssertionError("update_site_fingerprints must not pre-read Datastore")

        def put_multi(self, entities):
            saved.append(entities)

    user = SimpleNamespace(key=("users", "user-1"), db={"type": "user"})

    monkeypatch.setattr(utility, "DATA", SimpleNamespace(datastore=Datastore()))
    monkeypatch.setattr(utility.uuid, "uuid4", lambda: "users-fingerprint")

    utility.save(user)

    assert saved == [
        [
            {"type": "user"},
            {"key": ("site", "users"), "fingerprint": "users-fingerprint"},
        ]
    ]


@pytest.mark.unit
def test_save_raw_persists_datastore_entities_without_typed_save_hooks(
    monkeypatch,
):
    saved = []

    class Datastore:
        def key(self, *parts):
            return parts

        def entity(self, key):
            return {"key": key}

        def get_multi(self, keys, missing=None):
            raise AssertionError("update_site_fingerprints must not pre-read Datastore")

        def put_multi(self, entities):
            saved.append(entities)

    class RawEntity(dict):
        key = ("instances", "task-1")

    task = RawEntity(type="task", completed=True)

    monkeypatch.setattr(utility, "DATA", SimpleNamespace(datastore=Datastore()))
    monkeypatch.setattr(utility.uuid, "uuid4", lambda: "tasks-fingerprint")

    utility.save_raw(task)

    assert saved == [
        [
            task,
            {"key": ("site", "tasks"), "fingerprint": "tasks-fingerprint"},
        ]
    ]


@pytest.mark.unit
def test_update_site_fingerprints_upserts_missing_users_fingerprint(monkeypatch):
    generated = iter(["users-fingerprint"])

    class Datastore:
        def key(self, *parts):
            return parts

        def entity(self, key):
            return {"key": key}

        def get_multi(self, keys, missing=None):
            raise AssertionError("update_site_fingerprints must not pre-read Datastore")

    monkeypatch.setattr(utility, "DATA", SimpleNamespace(datastore=Datastore()))
    monkeypatch.setattr(utility.uuid, "uuid4", lambda: next(generated))

    records = utility.update_site_fingerprints({"type": "user"})

    assert records == [{"key": ("site", "users"), "fingerprint": "users-fingerprint"}]


@pytest.mark.unit
def test_site_fingerprints_batch_reads_only_resolved_paths(monkeypatch):
    class Record(dict):
        def __init__(self, key, **values):
            super().__init__(values)
            self.key = key

    loaded = []
    saved = []
    existing = Record(("site", "home"), fingerprint="home-current")

    class Datastore:
        def key(self, *parts):
            return parts

        def get_multi(self, keys, missing=None):
            loaded.append(keys)
            missing.append(Record(("site", "tasks")))
            return [existing]

        def put_multi(self, entities):
            saved.extend(entities)

    monkeypatch.setattr(utility, "DATA", SimpleNamespace(datastore=Datastore()))
    monkeypatch.setattr(utility.uuid, "uuid4", lambda: "tasks-created")

    fingerprints = utility.site_fingerprints(
        ("/", "/tasks/index", "/unmapped/index", "/tasks/index")
    )

    assert loaded == [[("site", "home"), ("site", "tasks")]]
    assert fingerprints == {
        "/": "home-current",
        "/tasks/index": "tasks-created",
    }
    assert [record.key for record in saved] == [("site", "tasks")]


def test_site_fingerprints_reuses_supplied_records(monkeypatch):
    client = Client(project="unit-project", credentials=AnonymousCredentials())
    saved = []
    client.get_multi = Mock(side_effect=AssertionError("Already read with auth roots"))
    client.put_multi = saved.extend
    monkeypatch.setattr(utility, "DATA", SimpleNamespace(datastore=client))
    existing = Entity(client.key("site", "pages"))
    existing["fingerprint"] = "current"
    revisions = utility.site_fingerprints(
        ["/pages/index", "/tasks/index", "/pages/index"],
        records={existing.key: existing},
    )
    assert revisions["/pages/index"] == "current"
    assert len(saved) == 1 and saved[0].key == client.key("site", "tasks")
    assert saved[0]["fingerprint"] == revisions["/tasks/index"]
    assert utility.site_fingerprints([], records={}) == {}


@pytest.mark.unit
def test_notification_save_and_delete_skip_site_fingerprints(monkeypatch):
    fingerprinted = []
    saved = []

    class Batch:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def put(self, entity):
            saved.append(("put", entity))

        def delete(self, key):
            saved.append(("delete", key))

    datastore = SimpleNamespace(batch=Batch)
    monkeypatch.setattr(utility, "DATA", SimpleNamespace(datastore=datastore))
    monkeypatch.setattr(
        utility,
        "update_site_fingerprints",
        lambda *entities: fingerprinted.extend(entities) or [],
    )
    notification = SimpleNamespace(
        key=("activity", "notification"),
        db={"type": "notification"},
    )

    utility.save_mutations(((notification, None),))
    utility.delete_entities((notification,))

    assert fingerprinted == []
    assert saved == [
        ("put", notification.db),
        ("delete", notification.key),
    ]


@pytest.mark.unit
def test_save_mutations_applies_property_masks_and_fingerprints(monkeypatch):
    class Mutation:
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

    class Batch:
        def __init__(self):
            self.mutations = []

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def put(self, entity):
            self.mutations.append(Mutation(entity))

    batch = Batch()
    datastore = SimpleNamespace(batch=lambda: batch)
    full = SimpleNamespace(key=("instances", "full"), db={"type": "page"})
    masked = SimpleNamespace(
        key=("instances", "masked"),
        db={"type": "category", "modified": "now"},
    )
    document = SimpleNamespace(
        key=("instances", "document"),
        db={
            "type": "page",
            "assets": {"document": {"fingerprint": "next"}},
            "document_history": True,
        },
    )
    deferred_reference = SimpleNamespace(
        key=("instances", "deferred-reference"),
        db={"type": "page", "deferred_job": '{"key":"operation"}'},
    )
    notes_hint = SimpleNamespace(
        key=("instances", "notes-hint"),
        db={"type": "page", "has_notes": False, "notes_checked_revision": "observed"},
    )
    fingerprint = {"type": "site", "fingerprint": "next"}
    fingerprinted = []

    monkeypatch.setattr(utility, "DATA", SimpleNamespace(datastore=datastore))
    monkeypatch.setattr(
        utility,
        "update_site_fingerprints",
        lambda *entities: fingerprinted.extend(entities) or [fingerprint],
    )

    utility.save_mutations(
        (
            (full, None),
            (masked, ("modified", "forms")),
            (document, ("assets", "document_history")),
            (deferred_reference, ("deferred_job",)),
            (notes_hint, ("has_notes", "notes_checked_revision")),
        )
    )

    assert fingerprinted == [full.db, masked.db]
    assert batch.mutations[0].upsert is full.db
    assert batch.mutations[0].update is None
    assert batch.mutations[0].property_mask.paths == []
    assert batch.mutations[1].upsert is None
    assert batch.mutations[1].update is masked.db
    assert batch.mutations[1].property_mask.paths == ["modified", "forms"]
    assert batch.mutations[2].update is document.db
    assert batch.mutations[2].property_mask.paths == [
        "assets",
        "document_history",
    ]
    assert batch.mutations[3].update is deferred_reference.db
    assert batch.mutations[3].property_mask.paths == ["deferred_job"]
    assert batch.mutations[4].update is notes_hint.db
    assert batch.mutations[4].property_mask.paths == ["has_notes", "notes_checked_revision"]
    assert batch.mutations[5].upsert is fingerprint


@pytest.mark.unit
@pytest.mark.parametrize("source_changed", [False, True])
def test_form_archive_and_deletion_share_the_guarded_transaction(monkeypatch, source_changed):
    from contextlib import nullcontext
    from copy import deepcopy
    from google.cloud.datastore import Entity
    from google.cloud.datastore.batch import Batch
    from lagniappe.core.exceptions import MutationConflict

    form_key = Key("models", "form", project="unit-project")
    form_row = Entity(form_key)
    form_row.update(type="form", schema="saved schema", generation=0)
    form = SimpleNamespace(key=form_key, db=form_row)
    archive_key = Key("history", "archive", parent=form_key)
    archive_row = Entity(archive_key)
    archive_row.update(type="form_history", schema="saved schema", generation=0)
    archive = SimpleNamespace(key=archive_key, db=archive_row)
    fingerprint = Entity(Key("site", "forms", project="unit-project"))
    fingerprint["fingerprint"] = "after-deletion"
    persisted = deepcopy(form_row)
    if source_changed:
        persisted["requires"] = ["new restriction"]

    transaction = Batch(SimpleNamespace(project="unit-project", namespace=None, database=None))
    transaction.begin()
    opened, reads, fingerprinted = [], [], []

    def open_transaction():
        opened.append(transaction)
        return nullcontext(transaction)

    def get_rows(keys, **kwargs):
        assert keys == [form_key] and kwargs["transaction"] is transaction
        reads.extend(keys)
        return [deepcopy(persisted)]

    monkeypatch.setattr(utility, "DATA", SimpleNamespace(datastore=SimpleNamespace(
        transaction=open_transaction, get_multi=get_rows,
    )))
    monkeypatch.setattr(utility, "update_site_fingerprints", lambda *rows: (
        fingerprinted.extend(rows) or [fingerprint]
    ))
    guards = [(form_key, utility.ExactEntityState(dict(form_row)))]
    if source_changed:
        with pytest.raises(MutationConflict):
            utility.save_mutations(((archive, None),), guards=guards, deletes=(form,))
        assert transaction.mutations == []
    else:
        utility.save_mutations(((archive, None),), guards=guards, deletes=(form,))
        upserts = [
            mutation.upsert for mutation in transaction.mutations
            if mutation._pb.WhichOneof("operation") == "upsert"
        ]
        deleted = [
            mutation.delete for mutation in transaction.mutations
            if mutation._pb.WhichOneof("operation") == "delete"
        ]
        assert {row.key.path[-1].name for row in upserts} == {"archive", "forms"}
        assert upserts[0].properties["schema"].string_value == "saved schema"
        assert len(deleted) == 1 and deleted[0].path[-1].name == "form"
        assert len(transaction.mutations) == 3
    assert opened == [transaction]
    assert reads == [form_key]
    assert fingerprinted == [archive_row, form_row]


@pytest.mark.unit
@pytest.mark.parametrize("kind", ["page", "form"])
@pytest.mark.parametrize("changed,mask", [(True, None), (False, None), (True, ("modified",))])
def test_permission_source_save_invalidates_tasks_without_descendant_writes(monkeypatch, kind, changed, mask):
    from contextlib import nullcontext

    source = SimpleNamespace(key="permission-source", db={"type": kind}, _permission_sources_changed=changed)
    saved, fingerprints = [], []
    batch = SimpleNamespace(put=lambda row: saved.append(row))
    monkeypatch.setattr(utility, "DATA", SimpleNamespace(datastore=SimpleNamespace(batch=lambda: nullcontext(batch))))
    monkeypatch.setattr(utility, "_put_mutation", lambda _batch, row, _mask: saved.append(row))
    monkeypatch.setattr(utility, "update_site_fingerprints", lambda *rows: fingerprints.extend(rows) or [])
    utility.save_mutations(((source, mask),))
    assert saved == [source.db]
    assert fingerprints == [source.db] + ([{"type": "task"}] if changed and mask is None else [])


@pytest.mark.unit
def test_database_aware_urlsafe_key_round_trip():
    from config.datastore import decode_urlsafe_key, encode_urlsafe_key

    key = Key(
        "instances",
        "page-1",
        project=CONFIG.GOOGLE_CLOUD_PROJECT,
        namespace="owner-space",
        database="current-db",
    )
    decoded = decode_urlsafe_key(encode_urlsafe_key(key))
    assert decoded.flat_path == key.flat_path
    assert decoded.project == key.project
    assert decoded.namespace == key.namespace
    assert decoded.database == "current-db"

    explicit_default = Key(
        "instances",
        "page-2",
        project=CONFIG.GOOGLE_CLOUD_PROJECT,
        namespace="owner-space",
        database="(default)",
    )
    default_decoded = decode_urlsafe_key(encode_urlsafe_key(explicit_default))
    assert default_decoded.flat_path == explicit_default.flat_path
    assert default_decoded.project == explicit_default.project
    assert default_decoded.namespace == explicit_default.namespace
    assert default_decoded.database is None


@pytest.mark.unit
def test_datastore_key_decodes_without_runtime_rebinding():
    from config.datastore import encode_urlsafe_key

    source = Key("instances", "page-1", project="source-proj1", database="source-db")
    decoded = get.datastore_key(encode_urlsafe_key(source))
    assert decoded == source
    assert get.datastore_key("not-a-key") is None
    assert get.datastore_key(source) is source
    holder = SimpleNamespace(key=source)
    assert get.datastore_key(holder) is source


@pytest.mark.unit
def test_get_entities_chunks_get_multi_at_datastore_limit(monkeypatch):
    calls: list[int] = []

    def fake_get_multi(keys):
        calls.append(len(keys))
        return [SimpleNamespace(key=k) for k in keys]

    monkeypatch.setattr(
        get, "DATA", SimpleNamespace(datastore=SimpleNamespace(get_multi=fake_get_multi))
    )
    keys = [Key("instances", f"item-{i}", project="unit") for i in range(2350)]
    rows = get.entities(keys)
    assert len(rows) == 2350
    assert calls == [1000, 1000, 350]


@pytest.mark.unit
def test_save_mutations_and_delete_entities_chunk_batches_at_500(monkeypatch):
    batch_sizes: list[int] = []

    class FakeBatch:
        def __init__(self):
            self.count = 0

        def put(self, _row):
            self.count += 1

        def delete(self, _key):
            self.count += 1

    def make_batch():
        batch = FakeBatch()

        class _Ctx:
            def __enter__(self):
                return batch

            def __exit__(self, *_exc):
                batch_sizes.append(batch.count)
                return False

        return _Ctx()

    put_multi_sizes: list[int] = []
    monkeypatch.setattr(
        utility,
        "DATA",
        SimpleNamespace(
            datastore=SimpleNamespace(
                batch=make_batch,
                put_multi=lambda rows: put_multi_sizes.append(len(rows)),
            )
        ),
    )
    monkeypatch.setattr(utility, "update_site_fingerprints", lambda *rows: [])

    entities = [
        SimpleNamespace(
            key=Key("instances", f"e-{i}", project="unit"),
            db={"type": "task"},
        )
        for i in range(1120)
    ]

    utility.save_mutations([(e, None) for e in entities])
    assert batch_sizes == [500, 500, 120]

    batch_sizes.clear()
    utility.delete_entities(entities)
    assert batch_sizes == [500, 500, 120]

    utility.save_raw(*(SimpleNamespace(key=e.key) for e in entities))
    assert put_multi_sizes == [500, 500, 120]


@pytest.mark.unit
def test_guarded_mutations_chunk_within_500_preserving_form_archive_and_leaf_order(
    monkeypatch,
):
    from lagniappe.core.exceptions import MutationConflict

    tx_log: list[dict[str, object]] = []
    rows_by_key: dict[Key, dict[str, object]] = {}

    class FakeTx:
        def __init__(self):
            self.writes: list[Key] = []
            self.fps: list[Key] = []
            self.deletes: list[Key] = []
            self.guard_keys: list[Key] = []

        def put(self, row):
            key = row.key
            if key.kind == "site":
                self.fps.append(key)
            else:
                self.writes.append(key)

        def delete(self, key):
            self.deletes.append(key)

    def make_tx():
        tx = FakeTx()

        class _Ctx:
            def __enter__(self):
                return tx

            def __exit__(self, exc_type, *_exc):
                if exc_type is None:
                    tx_log.append(
                        {
                            "writes": list(tx.writes),
                            "fps": list(tx.fps),
                            "deletes": list(tx.deletes),
                            "guards": list(tx.guard_keys),
                            "total": len(tx.writes) + len(tx.fps) + len(tx.deletes),
                        }
                    )
                return False

        return _Ctx()

    def get_multi(keys, missing=None, transaction=None):
        found = []
        for k in keys:
            if transaction is not None:
                transaction.guard_keys.append(k)
            if k in rows_by_key:
                row = Entity(k)
                row.update(rows_by_key[k])
                found.append(row)
            elif missing is not None:
                missing.append(k)
        return found

    def make_entity_obj(kind: str, name: str, *, entity_type: str | None = None, parent=None, **data):
        k = Key(kind, name, parent=parent, project="unit")
        row = Entity(k)
        row.update(type=entity_type or kind, **data)
        rows_by_key[k] = dict(row)
        return SimpleNamespace(key=k, entity_kind=entity_type or kind, db=row)

    monkeypatch.setattr(
        utility,
        "DATA",
        SimpleNamespace(
            datastore=SimpleNamespace(
                transaction=make_tx,
                get_multi=get_multi,
                key=lambda *parts: Key(*parts, project="unit"),
                entity=lambda key: Entity(key),
            )
        ),
    )
    monkeypatch.setattr(utility, "_put_mutation", lambda tx, row, _mask: tx.put(row))

    form = make_entity_obj("models", "form-1", entity_type="form", generation=0)
    archive = make_entity_obj(
        "history", "hist-1", entity_type="form_history", parent=form.key, form=form.key
    )
    survivor = make_entity_obj("instances", "survivor-1", entity_type="page")
    pages = [
        make_entity_obj("instances", f"page-{i}", entity_type="page")
        for i in range(510)
    ]
    leaves = [
        make_entity_obj("files", f"file-{i}", entity_type="file")
        for i in range(520)
    ]
    guards = [
        (form.key, utility.ExactEntityState(dict(form.db))),
        (survivor.key, {"type": "page"}),
    ]

    utility.save_mutations(
        [(survivor, None), (archive, None)],
        guards=guards,
        deletes=[*pages, *leaves, form],
    )

    assert len(tx_log) >= 5
    # Every transaction stays strictly within Datastore's 500-entity mutation limit.
    assert all(entry["total"] <= 500 for entry in tx_log)
    # Leaves delete before parents, writes before parent deletes, and Form+FormHistory last.
    first_leaf_idx = next(
        idx for idx, entry in enumerate(tx_log) if any(k.kind == "files" for k in entry["deletes"])
    )
    write_idx = next(
        idx for idx, entry in enumerate(tx_log) if survivor.key in entry["writes"]
    )
    first_parent_idx = next(
        idx for idx, entry in enumerate(tx_log) if any(k.kind == "instances" for k in entry["deletes"])
    )
    form_idx = next(
        idx for idx, entry in enumerate(tx_log) if form.key in entry["deletes"]
    )
    assert first_leaf_idx < write_idx < first_parent_idx < form_idx
    # Form deletion and its FormHistory archive commit in the exact same transaction.
    assert archive.key in tx_log[form_idx]["writes"]
    assert form.key in tx_log[form_idx]["guards"]
    assert survivor.key not in tx_log[form_idx]["guards"]
    # Every leaf batch checked guards before deleting leaves.
    for entry in tx_log[:write_idx]:
        assert form.key in entry["guards"]
        assert survivor.key in entry["guards"]

    # Direct _save_guarded_mutations enforces the 500-entity cap as well.
    oversized = [make_entity_obj("instances", f"over-{i}", entity_type="page") for i in range(501)]
    with pytest.raises(ValueError, match="limit is 500"):
        utility._save_guarded_mutations([(e, None) for e in oversized], [], guards)

    # Guard conflict aborts before deleting a single leaf.
    tx_log.clear()
    rows_by_key[form.key]["generation"] = 99
    with pytest.raises(MutationConflict):
        utility.save_mutations(
            [(survivor, None), (archive, None)],
            guards=guards,
            deletes=[*pages, *leaves, form],
        )
    assert tx_log == []


@pytest.mark.unit
def test_filter_enforces_30_disjunction_dnf_limit():
    h15 = [f"h-{i}" for i in range(15)]
    h16 = [f"h-{i}" for i in range(16)]
    h29 = [f"h-{i}" for i in range(29)]
    h30 = [f"h-{i}" for i in range(30)]
    assigned = Key("instances", "user-page", project="unit")

    # 2-branch OR * 15 = 30 (allowed), * 16 = 32 (rejected).
    page_ok = Filter().any_of(
        Filter().eq("type", "page").eq("categories", assigned),
        Filter().eq("type", "page").eq("model", assigned),
    ).requires(h15)
    assert page_ok.disjunction_count() == 30
    assert page_ok.build() is not None

    page_over = Filter().any_of(
        Filter().eq("type", "page").eq("categories", assigned),
        Filter().eq("type", "page").eq("model", assigned),
    ).requires(h16)
    assert page_over.disjunction_count() == 32
    with pytest.raises(ValueError, match="limit is 30"):
        page_over.build()

    # assigned_to OR branch adds 1: 29 + 1 = 30 (allowed), 30 + 1 = 31 (rejected).
    task_ok = Filter().eq("type", "task").any_of(
        Filter().requires(h29),
        Filter().eq("assigned_to", assigned),
    )
    assert task_ok.disjunction_count() == 30
    assert task_ok.build() is not None

    task_over = Filter().eq("type", "task").any_of(
        Filter().requires(h30),
        Filter().eq("assigned_to", assigned),
    )
    assert task_over.disjunction_count() == 31
    with pytest.raises(ValueError, match="limit is 30"):
        task_over.build()

    # Product of two IN lists: 6 * 6 = 36 (rejected).
    in_product = Filter().contains("a", [1, 2, 3, 4, 5, 6]).contains("b", [1, 2, 3, 4, 5, 6])
    assert in_product.disjunction_count() == 36
    with pytest.raises(ValueError, match="limit is 30"):
        in_product.build()

    # Denied branches do not inflate the count.
    assert Filter().any_of(Filter().requires([]), Filter().eq("type", "page")).disjunction_count() == 1


@pytest.mark.unit
@pytest.mark.parametrize("hash_count", [16, 30, 45])
def test_permission_scoped_queries_respect_30_disjunction_limit(monkeypatch, hash_count):
    from datetime import UTC, datetime, timedelta

    hashes = [f"grant-{i}" for i in range(hash_count)]
    cat_key = Key("models", "cat-1", project="unit")
    assigned_key = Key("instances", "assignee", project="unit")
    base_time = datetime(2026, 9, 1, 12, tzinfo=UTC)

    def row(kind: str, name: str, minutes_ago: int, **data):
        item = Entity(Key(kind, name, project="unit"))
        item.update(modified=base_time - timedelta(minutes=minutes_ago), **data)
        return item

    # Every row is matched by real Filter.disjunction_count() + local evaluation.
    store = {
        get.KINDS.users.value: [
            row("users", f"u-{i}", i, hash=f"grant-{i}" if i % 2 == 0 else f"other-{i}")
            for i in range(50)
        ],
        get.KINDS.models.value: [
            row("models", f"g-{i}", i, type="group", active=True, requires=[f"grant-{i % hash_count}"])
            for i in range(20)
        ] + [
            row("models", f"m-{i}", i, type="category", active=True, reserved=(i == 0), requires=[f"grant-{i % hash_count}"])
            for i in range(20)
        ],
        get.KINDS.instances.value: [
            row(
                "instances",
                f"p-{i}",
                i,
                type="page",
                active=True,
                categories=[cat_key],
                requires=[f"grant-{i % hash_count}" if i % 2 == 0 else "unmatched"],
            )
            for i in range(40)
        ] + [
            row(
                "instances",
                f"t-{i}",
                i,
                type="task",
                active=True,
                completed=False,
                due_date=base_time + timedelta(hours=i),
                assigned_to=assigned_key if i == 3 else None,
                requires=[f"grant-{i % hash_count}" if i % 3 == 0 else "unmatched"],
            )
            for i in range(40)
        ],
    }

    executed_filters: list[tuple[str, int]] = []

    def _matches(item: Entity, filt: Filter) -> bool:
        if filt.is_denied:
            return False
        for cond in filt._conditions:
            val = item.get(cond.property_name)
            if cond.operator == "=":
                if isinstance(val, list):
                    if cond.value not in val:
                        return False
                elif val != cond.value:
                    return False
            elif cond.operator == "IN":
                values = cond.value
                if isinstance(val, list):
                    if not any(v in values for v in val):
                        return False
                elif val not in values:
                    return False
            elif cond.operator == ">=":
                if val is None or val < cond.value:
                    return False
            elif cond.operator == "<":
                if val is None or val >= cond.value:
                    return False
            elif cond.operator == "<=" and (val is None or val > cond.value):
                return False
        if filt._requires is not None:
            req = item.get("requires") or []
            if not any(r in filt._requires for r in req):
                return False
        return not (
            filt._or_groups
            and not any(_matches(item, g) for g in filt._or_groups if g and not g.is_denied)
        )

    class FakeQuery:
        def __init__(self, kind):
            self._kind = kind.value if hasattr(kind, "value") else kind
            self._filter = Filter()
            self._order = "-modified"
            self._limit = None
            self._cursor = None

        def filter(self, f):
            self._filter = f
            return self

        def order(self, *props):
            if props:
                self._order = props[0]
            return self

        def limit(self, n):
            self._limit = n
            return self

        def cursor(self, c):
            self._cursor = c
            return self

        def _execute(self):
            count = self._filter.disjunction_count()
            assert count <= 30
            executed_filters.append((self._kind, count))
            # Calling build() exercises the hard guard directly too.
            self._filter.build()
            rows = [r for r in store[self._kind] if _matches(r, self._filter)]
            descending = self._order.startswith("-")
            field = self._order[1:] if descending else self._order
            rows.sort(key=lambda r: r.get(field) or base_time, reverse=descending)
            start = int(self._cursor) if self._cursor else 0
            if self._limit:
                page = rows[start : start + self._limit]
                next_c = str(start + self._limit) if start + self._limit < len(rows) else None
                return Results(page, next_c)
            return Results(rows[start:], None)

        def fetch(self):
            return self._execute()

        def fetch_all(self):
            return self._execute().results

    monkeypatch.setattr(get, "Query", FakeQuery)

    # Unpaginated groups & models deduplicate cleanly across chunks.
    grp_rows = get.groups(hashes=hashes)
    assert len(grp_rows) == 20
    mod_rows = get.models("category", limit=None, hashes=hashes)
    assert len(mod_rows) == 19  # excludes reserved=True

    # Paginated users returns deterministic, non-overlapping pages.
    u_page1 = get.users(hashes=hashes, limit=10)
    expected_u_page1 = 8 if hash_count == 16 else 10
    assert len(u_page1.results) == expected_u_page1
    if hash_count == 16:
        assert u_page1.next_cursor is None
    else:
        assert u_page1.next_cursor is not None
        u_page2 = get.users(start_cursor=u_page1.next_cursor, hashes=hashes, limit=10)
        assert {r.key for r in u_page1.results}.isdisjoint({r.key for r in u_page2.results})

    # Paginated models & recent_pages never exceed 30 disjunctions.
    m_page = get.models("category", limit=5, hashes=hashes)
    assert len(m_page.results) == 5
    rp_page = get.recent_pages(limit=5, hashes=hashes)
    assert len(rp_page.results) == 5

    # pages() splits at 16 (2 * 16 = 32 > 30) and paginates deterministically.
    p_page1 = get.pages(cat_key, limit=7, hashes=hashes)
    p_page2 = get.pages(cat_key, start_cursor=p_page1.next_cursor, limit=7, hashes=hashes)
    assert len(p_page1.results) == 7
    assert {r.key for r in p_page1.results}.isdisjoint({r.key for r in p_page2.results})
    if hash_count >= 16:
        assert p_page1.next_cursor is None or p_page1.next_cursor.startswith("scan:")
    p_all = get.pages(cat_key, limit=None, hashes=hashes)
    assert len(p_all.results) == 20

    # tasks() with assigned_to splits at 30 (30 + 1 = 31 > 30) and keeps assigned task.
    t_page = get.tasks(limit=20, hashes=hashes, assigned_to=assigned_key)
    assert any(r.key.name == "t-3" for r in t_page.results)
    t_all = get.tasks(limit=None, hashes=hashes, assigned_to=assigned_key)
    assert any(r.key.name == "t-3" for r in t_all.results)
    assert len(t_all.results) == len({r.key for r in t_all.results})

    due = get.due_tasks(hashes=hashes, assigned_to=assigned_key, before=base_time + timedelta(days=5))
    assert any(r.key.name == "t-3" for r in due)
    open_assigned = get.open_assigned_tasks(hashes=hashes, assigned_to=assigned_key)
    assert len(open_assigned) == len(t_all.results)
    assert all(count <= 30 for _kind, count in executed_filters)
