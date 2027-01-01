from copy import deepcopy
from datetime import datetime, timedelta, UTC
import json
from types import SimpleNamespace

from google.cloud.datastore import Entity, Key
import pytest

from lagniappe.core.tools.database import migrations, utility


pytestmark = pytest.mark.unit


def test_file_page_migration_backfills_task_ancestry_and_preserves_staging():
    from lagniappe.core.tools.database.core import KINDS
    from lagniappe.core.tools.database.migration_steps.v2_0_file_pages import migrate_file_pages

    page = _entity(KINDS.instances.value, "file-page", {"type": "page", "hash": "page", "requires": ["page", "models"]})
    other_page = _entity(KINDS.instances.value, "other-file-page", {"type": "page", "hash": "other-page"})
    task = _entity(KINDS.instances.value, "file-task", {"type": "task", "hash": "task", "page": page.key, "requires": ["page", "models"]})
    history = _entity(KINDS.history.value, "file-history", {"type": "task_history", "task": task.key})
    direct = _entity(KINDS.files.value, "direct", {"type": "file", "hash": "direct", "page": page.key, "task_page": other_page.key})
    owned = _entity(KINDS.files.value, "owned", {"type": "file", "hash": "owned", "task": task.key, "description": "Preserved", "active": False})
    historical = _entity(KINDS.files.value, "historical", {"type": "file", "hash": "historical", "task": history.key})
    mirrored = _entity(KINDS.files.value, "mirrored", {"type": "file", "hash": "mirrored", "task": task.key, "page": page.key})
    stale_ancestry = _entity(KINDS.files.value, "stale-ancestry", {
        "type": "file", "hash": "stale-ancestry", "task": task.key, "task_page": other_page.key,
    })
    canonical = _entity(KINDS.files.value, "canonical", {
        "type": "file", "hash": "canonical", "task": task.key, "task_page": page.key,
        "requires": ["canonical", "models", "page", "task"],
    })
    canonical.exclude_from_indexes.add("task_page")
    indexed_ancestry = _entity(KINDS.files.value, "indexed-ancestry", {
        "type": "file", "hash": "indexed-ancestry", "task": task.key, "task_page": page.key,
        "requires": ["indexed-ancestry", "models", "page", "task"], "description": "Preserved exclusion",
    })
    indexed_ancestry.exclude_from_indexes.add("description")
    staged = _entity(KINDS.files.value, "staged", {"type": "file", "hash": "staged", "report_user": _key(KINDS.users.value, "uploader")})
    staged_ancestry = _entity(KINDS.files.value, "staged-ancestry", {
        "type": "file", "hash": "staged-ancestry", "report_user": staged["report_user"],
        "task_page": page.key, "requires": ["staged-ancestry", "page"],
    })
    broken = _entity(KINDS.files.value, "broken", {"type": "file", "hash": "broken", "task": _key(KINDS.instances.value, "missing")})
    conflict = _entity(KINDS.files.value, "conflict", {"type": "file", "hash": "conflict", "task": task.key, "page": other_page.key})
    ingress = _entity(KINDS.files.value, "ingress", {"type": "ingress", "hash": "ingress"})
    datastore = _Datastore([page, other_page, task, history, direct, owned, historical, mirrored,
                            stale_ancestry, canonical, indexed_ancestry, staged, staged_ancestry, broken, conflict, ingress])
    context = migrations.MigrationContext(datastore.query_factory, datastore.write, datastore)

    result = migrate_file_pages(context)

    assert result["changed"] == 7 and result["failed"] == 2
    for file in (owned, historical, mirrored, stale_ancestry, canonical, indexed_ancestry):
        assert datastore.rows[file.key]["task_page"] == page.key
        assert datastore.rows[file.key]["task"] == task.key
        assert "page" not in datastore.rows[file.key]
        assert "task_page" in datastore.rows[file.key].exclude_from_indexes
    assert datastore.rows[owned.key]["description"] == "Preserved"
    assert datastore.rows[owned.key]["active"] is False
    assert set(datastore.rows[owned.key]["requires"]) == {"owned", "models", "task", "page"}
    assert datastore.rows[direct.key]["page"] == page.key
    assert "task" not in datastore.rows[direct.key]
    assert "task_page" not in datastore.rows[direct.key]
    assert datastore.rows[canonical.key] == canonical
    assert dict(datastore.rows[indexed_ancestry.key]) == dict(indexed_ancestry)
    assert datastore.rows[indexed_ancestry.key].exclude_from_indexes == {"description", "task_page"}
    assert datastore.rows[staged.key] == staged
    assert datastore.rows[staged_ancestry.key] == {
        "type": "file", "hash": "staged-ancestry", "report_user": staged["report_user"],
        "requires": ["staged-ancestry", "models"],
    }
    assert datastore.rows[broken.key] == broken
    assert datastore.rows[conflict.key] == conflict
    assert datastore.rows[ingress.key] == ingress
    assert result["errors"][0]["url"] == f"/files/{migrations.encode_urlsafe_key(broken.key)}"
    assert result["errors"][1]["url"] == f"/files/{migrations.encode_urlsafe_key(conflict.key)}"
    assert migrate_file_pages(context)["changed"] == 0


def test_canonical_restrictions_migration_preserves_local_settings_and_inheritance():
    from lagniappe.core.tools.database.core import KINDS
    from lagniappe.core.tools.database.migration_steps.v2_0_file_pages import migrate_canonical_restrictions

    group = _entity(KINDS.models.value, "local-group", {"type": "group", "hash": "local"})
    form = _entity(KINDS.models.value, "local-form", {"type": "form", "groups": [group.key]})
    admin = _entity(KINDS.instances.value, "admin-page", {"type": "page", "restricted_to": ["owner"], "groups": [group.key]})
    mixed = _entity(KINDS.instances.value, "mixed-page", {"type": "page", "restricted_to": ["owner", "z", "a", "z"]})
    inherited = _entity(KINDS.instances.value, "inherited-page", {"type": "page", "form": form.key})
    task = _entity(KINDS.instances.value, "unchanged-task", {"type": "task", "restricted_to": ["owner"]})
    datastore = _Datastore([group, form, admin, mixed, inherited, task])
    context = migrations.MigrationContext(datastore.query_factory, datastore.write, datastore)

    result = migrate_canonical_restrictions(context)

    assert result["changed"] == 3 and result["failed"] == 0
    assert datastore.rows[form.key]["restricted_to"] == ["local"]
    assert datastore.rows[admin.key]["restricted_to"] == ["admin"]
    assert datastore.rows[mixed.key]["restricted_to"] == ["a", "z"]
    assert "restricted_to" not in datastore.rows[inherited.key]
    assert datastore.rows[task.key] == task
    assert migrate_canonical_restrictions(context)["changed"] == 0


@pytest.mark.parametrize("group_type", ["group", "public_group"])
@pytest.mark.parametrize(
    ("step_module", "step_name"),
    [
        ("lagniappe.core.tools.database.migration_steps.v2_0_permissions", "migrate_local_restrictions"),
        ("lagniappe.core.tools.database.migration_steps.v2_0_file_pages", "migrate_canonical_restrictions"),
    ],
)
def test_restriction_migrations_ignore_group_rows_in_users_kind(group_type, step_module, step_name):
    import importlib
    from lagniappe.core.tools.database.core import KINDS

    runner = getattr(importlib.import_module(step_module), step_name)
    users_kind_group = _entity(KINDS.users.value, "wrong-kind-group", {"type": group_type, "hash": "wrong"})
    form = _entity(KINDS.models.value, "form-ref", {"type": "form", "groups": [users_kind_group.key]})
    datastore = _Datastore([users_kind_group, form])
    context = migrations.MigrationContext(datastore.query_factory, datastore.write, datastore)

    result = runner(context)

    assert result["changed"] == 0
    assert result["failed"] == 1
    assert "restricted_to" not in datastore.rows[form.key]


def _key(kind, identifier):
    return Key(kind, identifier, project="migration-test")


def _entity(kind, identifier, data):
    entity = Entity(key=_key(kind, identifier))
    entity.update(data)
    return entity


class _Clock:
    def __init__(self):
        self.value = datetime(2026, 7, 14, tzinfo=UTC)

    def __call__(self):
        return self.value

    def advance(self, seconds=1):
        self.value += timedelta(seconds=seconds)
        return self.value


class _Transaction:
    def __init__(self, datastore):
        self.datastore = datastore

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def put(self, entity):
        self.datastore.put(entity)


class _Datastore:
    def __init__(self, rows=()):
        self.rows = {row.key: row for row in rows}
        self.records = {}
        self.write_sizes = []

    def key(self, kind, identifier):
        return _key(kind, identifier)

    def get(self, key, transaction=None):
        return self.records.get(key) or self.rows.get(key)

    def get_multi(self, keys, missing=None):
        records = [self.get(key) for key in keys]
        if missing is not None:
            missing.extend(key for key, record in zip(keys, records, strict=True) if record is None)
        return [record for record in records if record is not None]

    def entity(self, *, key, exclude_from_indexes=()):
        return Entity(key=key, exclude_from_indexes=exclude_from_indexes)

    def put(self, entity):
        self.records[entity.key] = entity

    def transaction(self):
        return _Transaction(self)

    def write(self, *entities):
        self.write_sizes.append(len(entities))
        for entity in entities:
            self.rows[entity.key] = entity

    def query_factory(self, kind):
        datastore = self
        kind_name = getattr(kind, "value", kind)

        class _Query:
            def fetch_iter(self):
                return iter(
                    row
                    for row in datastore.rows.values()
                    if row.key.kind == kind_name
                )

        return _Query()


class _ContendedTransaction:
    def __init__(self, datastore):
        self.datastore = datastore
        self.pending = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.datastore.attempts += 1
        if self.datastore.attempts <= self.datastore.aborted_attempts:
            raise migrations.google_exceptions.Aborted("transaction contention")
        if self.pending is not None:
            self.datastore.put(self.pending)
        return False

    def put(self, entity):
        self.pending = entity


class _ContendedDatastore(_Datastore):
    def __init__(self, *, aborted_attempts):
        super().__init__()
        self.aborted_attempts = aborted_attempts
        self.attempts = 0

    def transaction(self):
        return _ContendedTransaction(self)


def _result(definition, *, changed=0, repaired=0, skipped=0, failed=0):
    errors = []
    if failed:
        errors.append({"key": "row", "message": "repair required"})
    return {
        "id": definition.id,
        "label": definition.label,
        "examined": changed + skipped + failed,
        "changed": changed,
        "repaired": repaired,
        "skipped": skipped,
        "failed": failed,
        "repairs": [],
        "errors": errors,
    }


def _definition(sequence, migration_id, runner, *, version="1.0", legacy=()):
    return migrations.MigrationDefinition(
        sequence=sequence,
        id=migration_id,
        introduced_in=version,
        label=f"Migration {migration_id}",
        runner=runner,
        legacy_audit_keys=legacy,
    )


def test_database_initialize_only_marks_new_content_stores_as_fresh(monkeypatch):
    scenario = {"reserved": False, "content_kind": None}
    initialized = []
    seeded = []

    class StartupDatastore:
        def key(self, kind):
            return _key(kind, "partial")

        def allocate_ids(self, _partial, count):
            return [_key(migrations.KINDS.models.value, f"seed-{index}") for index in range(count)]

        def put_multi(self, entities):
            seeded.append(tuple(entities))

    class StartupQuery:
        def __init__(self, kind):
            self.kind = kind

        def filter(self, _filter):
            return self

        def fetch_all(self):
            return [object()] if scenario["reserved"] else []

        def fetch_one(self):
            return object() if self.kind is scenario["content_kind"] else None

    monkeypatch.setattr(
        utility,
        "DATA",
        SimpleNamespace(
            initialize=lambda: initialized.append(True),
            datastore=StartupDatastore(),
        ),
    )
    monkeypatch.setattr(utility, "Query", StartupQuery)

    assert utility.initialize() is True
    assert len(seeded) == 1

    scenario["content_kind"] = migrations.KINDS.instances
    assert utility.initialize() is False
    assert len(seeded) == 2

    scenario.update(reserved=True, content_kind=None)
    assert utility.initialize() is False
    assert len(seeded) == 2
    assert initialized == [True, True, True]


def test_scan_kind_is_copy_on_write_chunked_and_failure_isolated():
    rows = [
        _entity(
            "instances",
            f"row-{index}",
            {
                "type": "example",
                "active": False,
                "canonical": index == 0,
            },
        )
        for index in range(205)
    ]
    datastore = _Datastore(rows)
    heartbeats = []
    context = migrations.MigrationContext(
        datastore.query_factory,
        datastore.write,
        datastore,
        lambda: heartbeats.append(True),
    )
    result = {
        "id": "TEST-001",
        "label": "Canonical test rows",
        "examined": 0,
        "changed": 0,
        "skipped": 0,
        "failed": 0,
        "errors": [],
    }

    def transform(candidate):
        if candidate.key.name == "row-1":
            candidate["canonical"] = "partial"
            raise migrations.MigrationDataError("repair required")
        if candidate.get("canonical") is True:
            return False
        candidate["canonical"] = True
        return True

    migrations.scan_kind(
        result,
        context,
        "instances",
        lambda row: row.get("type") == "example",
        transform,
    )

    assert result["examined"] == 205
    assert result["changed"] == 203
    assert result["skipped"] == 1
    assert result["failed"] == 1
    assert datastore.rows[_key("instances", "row-1")]["canonical"] is False
    assert datastore.write_sizes == [98, 100, 5]
    assert len(heartbeats) == 3


def test_no_registered_migrations_is_a_noop_success():
    datastore = _Datastore()

    status = migrations.run_data_migrations(datastore=datastore, catalog=())

    assert status == {
        "status": "current",
        "current_version": migrations.CONFIG.VERSION,
        "updates_available": False,
        "cache_refresh_allowed": True,
        "counts": {
            "complete": 0,
            "pending": 0,
            "running": 0,
            "failed": 0,
            "interrupted": 0,
            "blocked": 0,
            "audit_error": 0,
            "total": 0,
        },
        "active_run_id": None,
        "migrations": [],
    }
    assert datastore.records == {}


def test_form_schema_transform_is_idempotent_and_preserves_history_membership():
    form = _entity(
        migrations.KINDS.models.value,
        "form-1",
        {
            "type": "form",
            "form_type": "page",
            "schema": json.dumps([{"id": "notes", "type": "textarea"}]),
        },
    )
    history = _entity(
        migrations.KINDS.history.value,
        "history-1",
        {
            "type": "form_history",
            "schema": json.dumps([{"id": "notes", "type": "textarea"}]),
        },
    )

    assert migrations.canonicalize_form_schema_record(form) is True
    assert migrations.canonicalize_form_schema_record(history, snapshot=True) is True
    assert [field["id"] for field in json.loads(form["schema"])] == ["notes"]
    assert [field["id"] for field in json.loads(history["schema"])] == ["notes"]
    assert form["schema_format"] == history["schema_format"] == 1
    assert migrations.canonicalize_form_schema_record(form) is False
    assert migrations.canonicalize_form_schema_record(history, snapshot=True) is False


def test_form_schema_transform_repairs_invalid_legacy_fields():
    row = _entity(
        migrations.KINDS.models.value,
        "form-legacy",
        {
            "type": "form",
            "schema": json.dumps(
                [
                    {
                        "id": "items",
                        "type": "table",
                        "columns": [
                            {"id": "legacy-notes", "type": "textarea"},
                            {"id": "quantity", "type": "number"},
                        ],
                    }
                ]
            ),
        },
    )
    repairs = []

    assert migrations.canonicalize_form_schema_record(row, repairs=repairs) is True

    columns = json.loads(row["schema"])[0]["columns"]
    assert [column["id"] for column in columns] == ["quantity"]
    assert repairs == [
        "Removed invalid schema data: Schema field 'legacy-notes' has "
        "unsupported type 'textarea'"
    ]


def test_form_schema_transform_rejects_unreadable_rows_without_mutation():
    row = _entity(
        migrations.KINDS.models.value,
        "form-bad",
        {"type": "form", "schema": "not-json"},
    )
    before = dict(row)

    with pytest.raises(migrations.MigrationDataError, match="not valid JSON"):
        migrations.canonicalize_form_schema_record(row)

    assert dict(row) == before


def test_asset_generation_migration_backfills_legacy_descriptors(monkeypatch):
    page = _entity(
        migrations.KINDS.instances.value,
        "page-1",
        {
            "type": "page",
            "assets": json.dumps(
                {
                    "document": {
                        "type": "html",
                        "path": "page-1_document.html",
                    }
                }
            ),
        },
    )
    site_image = _entity(
        migrations.KINDS.site.value,
        "image",
        {"logo.png": "logo.png", "version": 2},
    )
    datastore = _Datastore([page, site_image])

    class Blob:
        generation = 41

        def reload(self):
            return None

    bucket = SimpleNamespace(blob=lambda _path: Blob())
    monkeypatch.setattr(
        migrations,
        "DATA",
        SimpleNamespace(
            bucket=lambda visibility: bucket,
            public_bucket=bucket,
        ),
    )
    result = migrations._run_asset_generation_migration(
        migrations.MigrationContext(
            datastore.query_factory,
            datastore.write,
            datastore,
        )
    )

    assert result["changed"] == 2
    assert json.loads(datastore.rows[page.key]["assets"])["document"][
        "generation"
    ] == "41"
    assert datastore.rows[site_image.key]["asset_generations"] == {
        "logo.png": "41"
    }


def test_registered_form_schema_migration_scans_forms_and_history():
    rows = [
        _entity(
            migrations.KINDS.models.value,
            "form-1",
            {
                "type": "form",
                "form_type": "task",
                "schema": json.dumps([{"id": "task-notes", "type": "textarea"}]),
            },
        ),
        _entity(
            migrations.KINDS.history.value,
            "history-1",
            {
                "type": "form_history",
                "schema": json.dumps([{"id": "old-notes", "type": "textarea"}]),
            },
        ),
        _entity(
            migrations.KINDS.models.value,
            "legacy-form",
            {
                "type": "form",
                "schema": json.dumps(
                    [
                        {
                            "id": "items",
                            "type": "table",
                            "columns": [
                                {"id": "legacy-notes", "type": "textarea"}
                            ],
                        }
                    ]
                ),
            },
        ),
        _entity(
            migrations.KINDS.models.value,
            "category-1",
            {"type": "category", "name": "Not a form"},
        ),
    ]
    datastore = _Datastore(rows)
    clock = _Clock()

    status = migrations.run_data_migrations(
        query_factory=datastore.query_factory,
        writer=datastore.write,
        datastore=datastore,
        now=clock,
        run_id_factory=lambda: "form-schema-run",
    )

    migration = status["migrations"][0]
    assert status["status"] == "current"
    assert migration["state"] == "complete"
    assert migration["latest_attempt"]["totals"] == {
        "examined": 3,
        "changed": 3,
        "repaired": 1,
        "skipped": 0,
        "failed": 0,
    }
    assert migration["latest_attempt"]["repairs"] == [
        {
            "key": rows[2].key.to_legacy_urlsafe().decode(),
            "message": (
                "Removed invalid schema data: Schema field 'legacy-notes' has "
                "unsupported type 'textarea'"
            ),
            "url": f"/forms/{rows[2].key.to_legacy_urlsafe().decode()}",
            "link_label": "Open form",
        }
    ]


def test_form_schema_migration_links_unreadable_row_failure_to_form():
    row = _entity(
        migrations.KINDS.models.value,
        "unreadable-form",
        {"type": "form", "schema": "not-json"},
    )
    datastore = _Datastore([row])
    status = migrations.run_data_migrations(
        query_factory=datastore.query_factory,
        writer=datastore.write,
        datastore=datastore,
        now=_Clock(),
        run_id_factory=lambda: "form-schema-failed-run",
    )

    migration = status["migrations"][0]
    assert status["status"] == "failed"
    assert migration["state"] == "failed"
    assert migration["latest_attempt"]["errors"] == [
        {
            "key": row.key.to_legacy_urlsafe().decode(),
            "message": "schema is not valid JSON",
            "url": f"/forms/{row.key.to_legacy_urlsafe().decode()}",
            "link_label": "Open form",
        }
    ]


def test_catalog_rejects_identity_and_order_errors():
    def runner(_context):
        return {}

    valid = _definition(1, "ONE", runner)

    with pytest.raises(ValueError, match="duplicate migration id"):
        migrations.validate_catalog((valid, _definition(2, "ONE", runner)))
    with pytest.raises(ValueError, match="strictly increasing"):
        migrations.validate_catalog((valid, _definition(0, "TWO", runner)))
    with pytest.raises(ValueError, match="introduced version"):
        migrations.validate_catalog(
            (
                migrations.MigrationDefinition(
                    sequence=1,
                    id="BAD",
                    introduced_in="",
                    label="Bad",
                    runner=runner,
                ),
            )
        )


def test_ordered_runner_checkpoints_completion_and_resumes_after_failure():
    datastore = _Datastore()
    clock = _Clock()
    calls = []
    fail_second = [True]

    def runner(migration_id, *, fail=False):
        def run(_context):
            calls.append(migration_id)
            definition = next(item for item in catalog if item.id == migration_id)
            should_fail = fail and fail_second[0]
            return _result(definition, changed=0 if should_fail else 1, failed=int(should_fail))

        return run

    catalog = (
        _definition(1, "ONE", runner("ONE"), version="1.0"),
        _definition(2, "TWO", runner("TWO", fail=True), version="1.1"),
        _definition(3, "THREE", runner("THREE"), version="1.2"),
    )

    first = migrations.run_data_migrations(
        datastore=datastore,
        catalog=catalog,
        now=clock,
        run_id_factory=lambda: "run-1",
    )

    assert first["status"] == "failed"
    assert calls == ["ONE", "TWO"]
    assert [item["state"] for item in first["migrations"]] == [
        "complete",
        "failed",
        "blocked",
    ]

    fail_second[0] = False
    clock.advance()
    second = migrations.run_data_migrations(
        datastore=datastore,
        catalog=catalog,
        now=clock,
        run_id_factory=lambda: "run-2",
    )

    assert second["status"] == "current"
    assert calls == ["ONE", "TWO", "TWO", "THREE"]
    assert [len(item["attempts"]) for item in second["migrations"]] == [1, 2, 1]


def test_status_reads_completed_migrations_across_builds_and_blocks_after_failure(monkeypatch):
    datastore = _Datastore()
    clock = _Clock()
    calls = []
    definition = None

    def runner(_context):
        calls.append(True)
        return _result(definition, changed=1)

    definition = _definition(1, "PINNED", runner, version="1.5")
    monkeypatch.setattr(migrations.CONFIG, "VERSION", "1.5")
    monkeypatch.setattr(migrations.CONFIG, "BUILD_ID", "build-old")
    migrations.run_data_migrations(
        datastore=datastore,
        catalog=(definition,),
        now=clock,
        run_id_factory=lambda: "old-run",
    )

    monkeypatch.setattr(migrations.CONFIG, "VERSION", "2.0")
    monkeypatch.setattr(migrations.CONFIG, "BUILD_ID", "build-new")
    revised_definition = _definition(1, "PINNED", runner, version="2.0")
    status = migrations.get_migration_status(
        datastore=datastore,
        catalog=(revised_definition,),
        now=clock,
    )

    assert status["status"] == "current"
    assert status["current_version"] == "2.0"
    assert status["migrations"][0]["introduced_in"] == "2.0"
    assert status["migrations"][0]["completed_version"] == "1.5"
    assert status["migrations"][0]["completed_build_id"] == "build-old"
    migrations.run_data_migrations(
        datastore=datastore,
        catalog=(revised_definition,),
        now=clock,
    )
    assert len(calls) == 1


def test_saved_file_migration_failures_gain_links_without_rewriting_history(monkeypatch):
    file = _entity(migrations.KINDS.files.value, "conflict", {
        "type": "file", "name": "Invoice <original>",
    })
    missing_key = _key(migrations.KINDS.files.value, "deleted")
    identifier = migrations.encode_urlsafe_key(file.key)
    missing_identifier = migrations.encode_urlsafe_key(missing_key)
    definition = next(item for item in migrations.MIGRATION_CATALOG if item.id == "FIL-001")
    attempt = {
        "status": "failed", "totals": {"failed": 5}, "repairs": [],
        "errors": [
            {"key": identifier, "message": "File has multiple owners"},
            {"key": identifier, "message": "Another issue with the same file"},
            {"key": missing_identifier, "message": "File owner is missing"},
            {"key": "files:query", "message": "Query failed"},
            {"key": identifier, "message": "Already linked", "url": "/files/existing", "link_label": "Existing link"},
        ],
    }
    ledger = _entity(migrations.KINDS.site.value, f"data-migration:{definition.id}", {
        "ledger_schema": migrations.LEDGER_SCHEMA_VERSION,
        "migration_id": definition.id, "sequence": definition.sequence,
        "state": "failed", "attempts": json.dumps([attempt]),
    })
    datastore = _Datastore([file])
    datastore.put(ledger)
    before = deepcopy(datastore.records)
    batches = []
    get_multi = datastore.get_multi

    def record_batch(keys, **kwargs):
        batches.append(list(keys))
        return get_multi(keys, **kwargs)

    monkeypatch.setattr(datastore, "get_multi", record_batch)
    status = migrations.get_migration_status(datastore=datastore, catalog=(definition,))
    assert status["status"] == "failed"
    assert status["cache_refresh_allowed"] is False
    view = status["migrations"][0]
    errors = view["latest_attempt"]["errors"]
    assert errors == view["attempts"][-1]["errors"]
    assert errors[0]["url"] == errors[1]["url"] == f"/files/{identifier}"
    assert errors[0]["link_label"] == errors[1]["link_label"] == "Invoice <original>"
    assert errors[0]["message"] == attempt["errors"][0]["message"]
    assert errors[2]["url"] == f"/files/{missing_identifier}"
    assert errors[2]["link_label"] == "Open file"
    assert errors[3:] == attempt["errors"][3:]
    assert batches[-1] == [file.key, missing_key]
    assert len(batches) == 2  # Ledger batch, then one deduplicated file-name batch.
    assert datastore.records == before
    assert datastore.rows[file.key] == file

    # New attempts already carry their link metadata and need no extra file reads.
    ledger["attempts"] = json.dumps([view["latest_attempt"]])
    batches.clear()
    migrations.get_migration_status(datastore=datastore, catalog=(definition,))
    assert len(batches) == 1


def test_runner_rejects_concurrent_lease_and_recovers_interrupted_attempt():
    datastore = _Datastore()
    clock = _Clock()
    calls = []
    definition = None

    def runner(_context):
        calls.append(True)
        return _result(definition, changed=1)

    definition = _definition(1, "LEASED", runner)
    status_key = datastore.key(
        migrations.KINDS.site.value,
        "data-migration:LEASED",
    )
    status_record = datastore.entity(key=status_key, exclude_from_indexes=("attempts",))
    status_record.update(
        {
            "ledger_schema": 1,
            "migration_id": "LEASED",
            "sequence": 1,
            "introduced_in": "1.0",
            "label": definition.label,
            "state": "running",
            "attempts": "[]",
            "active_run_id": "old-run",
            "active_started_at": clock().isoformat(),
            "active_version": "0.9",
            "active_build_id": "old-build",
        }
    )
    datastore.put(status_record)
    control = datastore.entity(
        key=datastore.key(migrations.KINDS.site.value, "data-migrations-control")
    )
    control.update(
        {
            "run_id": "old-run",
            "active_migration_id": "LEASED",
            "lease_expires_at": (clock() + timedelta(seconds=600)).isoformat(),
        }
    )
    datastore.put(control)

    concurrent = migrations.run_data_migrations(
        datastore=datastore,
        catalog=(definition,),
        now=clock,
        run_id_factory=lambda: "new-run",
    )
    assert concurrent["status"] == "running"
    assert calls == []

    clock.advance(601)
    recovered = migrations.run_data_migrations(
        datastore=datastore,
        catalog=(definition,),
        now=clock,
        run_id_factory=lambda: "new-run",
    )
    assert recovered["status"] == "current"
    assert [attempt["status"] for attempt in recovered["migrations"][0]["attempts"]] == [
        "interrupted",
        "complete",
    ]
    assert calls == [True]

    def lose_lease(_context):
        raise migrations.MigrationLeaseLost("lease replaced")

    lost_datastore = _Datastore()
    lost_definition = _definition(1, "LOST", lose_lease)
    lost = migrations.run_data_migrations(
        datastore=lost_datastore,
        catalog=(lost_definition,),
        now=clock,
        run_id_factory=lambda: "lost-run",
    )
    assert lost["status"] == "failed"
    assert lost["migrations"][0]["state"] == "interrupted"


def test_legacy_audit_projects_as_completed():
    datastore = _Datastore()
    clock = _Clock()
    legacy_key = datastore.key(migrations.KINDS.site.value, "legacy-set")
    legacy = datastore.entity(key=legacy_key, exclude_from_indexes=("runs",))
    legacy["runs"] = json.dumps(
        [
            {
                "run_id": "legacy-run",
                "started_at": clock().isoformat(),
                "finished_at": clock().isoformat(),
                "version": "0.5",
                "build_id": "legacy-build",
                "status": "complete",
                "migrations": [
                    {
                        "id": "LEGACY",
                        "label": "Legacy",
                        "examined": 2,
                        "changed": 1,
                        "skipped": 1,
                        "failed": 0,
                        "errors": [],
                    }
                ],
            }
        ]
    )
    datastore.put(legacy)
    calls = []
    first = None
    second = None

    def first_runner(_context):
        calls.append("legacy")
        return _result(first)

    def second_runner(_context):
        calls.append("new")
        return _result(second, changed=1)

    first = _definition(1, "LEGACY", first_runner, version="0.5", legacy=("legacy-set",))
    second = _definition(2, "NEW", second_runner, version="1.0")
    catalog = (first, second)

    projected = migrations.get_migration_status(
        datastore=datastore,
        catalog=catalog,
        now=clock,
    )
    assert projected["migrations"][0]["state"] == "complete"
    assert projected["migrations"][0]["source"] == "legacy-audit"

    completed = migrations.run_data_migrations(
        datastore=datastore,
        catalog=catalog,
        now=clock,
        run_id_factory=lambda: "new-run",
    )
    assert completed["status"] == "current"
    assert calls == ["new"]
    assert datastore.get(
        datastore.key(migrations.KINDS.site.value, "data-migration:LEGACY")
    )[
        "completion_source"
    ] == "legacy-audit"


def test_migration_status_rejects_malformed_ledger():
    datastore = _Datastore()
    definition = _definition(1, "BROKEN", lambda _context: None)
    key = datastore.key(migrations.KINDS.site.value, "data-migration:BROKEN")
    record = datastore.entity(key=key, exclude_from_indexes=("attempts",))
    record.update(
        {
            "ledger_schema": 1,
            "migration_id": "BROKEN",
            "sequence": 99,
            "introduced_in": "1.0",
            "state": "complete",
            "attempts": json.dumps({"not": "a list"}),
        }
    )
    datastore.put(record)

    status = migrations.get_migration_status(
        datastore=datastore,
        catalog=(definition,),
        now=_Clock(),
    )

    assert status["status"] == "audit-error"
    assert status["migrations"][0]["state"] == "audit-error"
    assert "sequence" in status["migrations"][0]["audit_error"]


def test_fresh_install_baselines_catalog_without_running_steps():
    datastore = _Datastore()
    calls = []
    definition = _definition(1, "BASELINE", lambda _context: calls.append(True))
    clock = _Clock()

    assert migrations.initialize_fresh_install(
        False,
        datastore=datastore,
        catalog=(definition,),
        now=clock,
    ) is False
    assert migrations.get_migration_status(
        datastore=datastore,
        catalog=(definition,),
        now=clock,
    )["status"] == "pending"
    assert migrations.initialize_fresh_install(
        True,
        datastore=datastore,
        catalog=(definition,),
        now=clock,
    )
    assert migrations.initialize_fresh_install(
        True,
        datastore=datastore,
        catalog=(definition,),
        now=clock,
    )

    status = migrations.get_migration_status(
        datastore=datastore,
        catalog=(definition,),
        now=clock,
    )
    assert status["status"] == "current"
    assert status["migrations"][0]["source"] == "fresh-install"
    assert status["migrations"][0]["attempts"] == []
    assert calls == []


def test_fresh_install_retries_transaction_contention(monkeypatch):
    datastore = _ContendedDatastore(aborted_attempts=2)
    definition = _definition(1, "BASELINE", lambda _context: None)
    sleeps = []
    monkeypatch.setattr(migrations.time, "sleep", sleeps.append)

    assert migrations.initialize_fresh_install(
        True,
        datastore=datastore,
        catalog=(definition,),
        now=_Clock(),
    )

    assert datastore.attempts == 3
    assert sleeps == [0.05, 0.1]
    assert migrations.get_migration_status(
        datastore=datastore,
        catalog=(definition,),
        now=_Clock(),
    )["status"] == "current"


def test_attempt_history_retains_only_the_latest_five_runs():
    datastore = _Datastore()
    clock = _Clock()
    definition = None

    def runner(_context):
        return _result(definition, failed=1)

    definition = _definition(1, "RETRY", runner)
    for index in range(7):
        migrations.run_data_migrations(
            datastore=datastore,
            catalog=(definition,),
            now=clock,
            run_id_factory=lambda index=index: f"run-{index}",
        )
        clock.advance()

    status = migrations.get_migration_status(
        datastore=datastore,
        catalog=(definition,),
        now=clock,
    )
    assert [attempt["run_id"] for attempt in status["migrations"][0]["attempts"]] == [
        "run-2",
        "run-3",
        "run-4",
        "run-5",
        "run-6",
    ]


@pytest.mark.unit
def test_plk_001_migration_backfills_page_linked_pages_idempotently():
    import json
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from config.datastore import encode_urlsafe_key
    from lagniappe.core.tools.database.core import KINDS
    from lagniappe.core.tools.database.migration_steps.v3_0_page_links import (
        migrate_page_links,
    )

    def _make_key(kind: str, entity_id: str) -> Key:
        return Key(kind, entity_id, project="test-project")

    def _ds_row(kind: str, entity_id: str, data: dict[str, object]) -> DatastoreEntity:
        row = DatastoreEntity(key=_make_key(kind, entity_id))
        row.update(data)
        return row

    class _FakeMigrationDatastore:
        def __init__(self, rows=()):
            self.rows = {row.key: row for row in rows}
            self.writes = []

        def query_factory(self, kind):
            kind_name = kind.value if hasattr(kind, "value") else str(kind)

            class _Query:
                def __init__(self, items):
                    self._items = items

                def fetch_iter(self):
                    return iter(self._items)

            return _Query(
                [row for row in self.rows.values() if row.key.kind == kind_name]
            )

        def write(self, *entities):
            for entity in entities:
                self.rows[entity.key] = entity
                self.writes.append(entity.key)

    assert any(
        entry.id == "PLK-001" and entry.introduced_in == "3.0"
        for entry in migrations.MIGRATION_CATALOG
    )

    target_a = _ds_row(KINDS.instances.value, "pg-a", {"type": "page", "active": True})
    target_b = _ds_row(KINDS.instances.value, "pg-b", {"type": "page", "active": True})
    user_page = _ds_row(
        KINDS.instances.value, "pg-user", {"type": "page", "active": True}
    )
    user_row = _ds_row(
        KINDS.users.value, "u-1", {"type": "user", "page": user_page.key}
    )
    deleted_key = _make_key(KINDS.instances.value, "pg-deleted")

    source_key = _make_key(KINDS.instances.value, "pg-src")
    source_page = _ds_row(
        KINDS.instances.value,
        "pg-src",
        {
            "type": "page",
            "active": True,
            "submission": json.dumps(
                {
                    "ref_a": {"id": encode_urlsafe_key(target_a.key), "kind": "page"},
                    "ref_self": {"id": encode_urlsafe_key(source_key), "kind": "page"},
                    "ref_gone": {"id": encode_urlsafe_key(deleted_key), "kind": "page"},
                    "tbl": {
                        "rows": [
                            {
                                "col_b": {
                                    "id": encode_urlsafe_key(target_b.key),
                                    "kind": "page",
                                },
                                "col_u": {
                                    "id": encode_urlsafe_key(user_row.key),
                                    "kind": "user",
                                },
                            }
                        ]
                    },
                }
            ),
        },
    )
    source_page.exclude_from_indexes.add("linked_pages")
    stale_page = _ds_row(
        KINDS.instances.value,
        "pg-stale",
        {
            "type": "page",
            "active": True,
            "linked_pages": [deleted_key],
            "submission": json.dumps({}),
        },
    )

    datastore = _FakeMigrationDatastore(
        [target_a, target_b, user_page, user_row, source_page, stale_page]
    )
    context = migrations.MigrationContext(
        datastore.query_factory, datastore.write, datastore
    )

    first = migrate_page_links(context)
    assert first["failed"] == 0
    assert first["changed"] == 2
    assert datastore.rows[source_page.key]["linked_pages"] == [
        target_a.key,
        target_b.key,
        user_page.key,
    ]
    assert "linked_pages" not in datastore.rows[source_page.key].exclude_from_indexes
    assert "linked_pages" not in datastore.rows[stale_page.key]

    # Idempotent on second run
    second = migrate_page_links(context)
    assert second["failed"] == 0
    assert second["changed"] == 0


@pytest.mark.unit
def test_ths_001_migration_backfills_task_history_timestamps_idempotently():
    from datetime import UTC, date, datetime

    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key

    from lagniappe.core.tools.database.core import KINDS
    from lagniappe.core.tools.database.migration_steps.v3_0_task_history_timestamps import (
        migrate_task_history_timestamps,
    )

    def _history_row(
        entity_id: str, data: dict[str, object], *, exclude: tuple[str, ...] = ()
    ) -> DatastoreEntity:
        parent = Key(KINDS.instances.value, "task-1", project="test-project")
        key = Key(KINDS.history.value, entity_id, parent=parent, project="test-project")
        row = DatastoreEntity(key=key, exclude_from_indexes=exclude)
        row.update(data)
        return row

    class _FakeMigrationDatastore:
        def __init__(self, rows=()):
            self.rows = {row.key: row for row in rows}
            self.writes = []

        def query_factory(self, kind):
            kind_name = kind.value if hasattr(kind, "value") else str(kind)

            class _Query:
                def __init__(self, items):
                    self._items = items

                def fetch_iter(self):
                    return iter(self._items)

            return _Query(
                [row for row in self.rows.values() if row.key.kind == kind_name]
            )

        def write(self, *entities):
            for entity in entities:
                self.rows[entity.key] = entity
                self.writes.append(entity.key)

    assert any(
        entry.id == "THS-001" and entry.introduced_in == "3.0"
        for entry in migrations.MIGRATION_CATALOG
    )

    t1 = datetime(2025, 5, 10, 14, 30, tzinfo=UTC)
    t2 = datetime(2025, 6, 1, 9, 0, tzinfo=UTC)

    missing_completed = _history_row(
        "h-1", {"type": "task_history", "created": t1}
    )
    missing_created = _history_row(
        "h-2",
        {"type": "task_history", "completed_on": date(2025, 5, 12)},
        exclude=("completed_on",),
    )
    missing_both = _history_row(
        "h-3", {"type": "task_history", "name": "Legacy"}
    )
    already_clean = _history_row(
        "h-4",
        {"type": "task_history", "completed_on": t2, "created": t2},
    )
    form_history = _history_row(
        "fh-1", {"type": "form_history", "name": "Form v1"}
    )

    datastore = _FakeMigrationDatastore(
        [missing_completed, missing_created, missing_both, already_clean, form_history]
    )
    context = migrations.MigrationContext(
        datastore.query_factory, datastore.write, datastore
    )

    first = migrate_task_history_timestamps(context)
    assert first["failed"] == 0
    assert first["examined"] == 4
    assert first["changed"] == 3
    assert datastore.rows[missing_completed.key]["completed_on"] == t1
    assert datastore.rows[missing_completed.key]["created"] == t1
    assert datastore.rows[missing_created.key]["completed_on"] == datetime(
        2025, 5, 12, 0, 0, tzinfo=UTC
    )
    assert datastore.rows[missing_created.key]["created"] == datetime(
        2025, 5, 12, 0, 0, tzinfo=UTC
    )
    assert "completed_on" not in datastore.rows[missing_created.key].exclude_from_indexes
    assert "created" not in datastore.rows[missing_created.key].exclude_from_indexes
    assert datastore.rows[missing_both.key]["completed_on"] == datetime(
        1970, 1, 1, tzinfo=UTC
    )
    assert datastore.rows[missing_both.key]["created"] == datetime(
        1970, 1, 1, tzinfo=UTC
    )
    # Unrelated form_history untouched
    assert "completed_on" not in datastore.rows[form_history.key]

    # Idempotent on second run
    second = migrate_task_history_timestamps(context)
    assert second["failed"] == 0
    assert second["changed"] == 0

