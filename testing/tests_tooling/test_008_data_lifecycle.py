"""Provider-neutral contracts for setup-owned backup and portable archives."""

from datetime import date, datetime, UTC
import hashlib
import json
import os
from types import SimpleNamespace
import zipfile

from google.cloud.datastore import Entity, Key
from google.cloud.datastore.helpers import GeoPoint
import pytest

from config.datastore import decode_urlsafe_key, encode_urlsafe_key
from installer.data_lifecycle import archive as archive_module
from installer.data_lifecycle import backup as backup_module
from installer.data_lifecycle import restore as restore_module
from installer.data_lifecycle import restore_in_place
from installer.data_lifecycle import restore_support
from installer.data_lifecycle.archive import _root_manifest, _write_bundle
from installer.data_lifecycle.assets import AssetCollector
from installer.data_lifecycle.backup import create_backup, delete_backup, list_backups
from installer.data_lifecycle.html import OfflineHTMLBuilder, sanitize_stored_html
from installer.data_lifecycle.import_planner import ImportPlanner
from installer.data_lifecycle.portable import (
    DecodedEntity,
    MissingReference,
    PortableReference,
    ShardWriter,
    ValueCodec,
    canonical_json,
    parse_reference_string,
    portable_name,
    reference_string,
    unportable_name,
)
from installer.data_lifecycle.provider import (
    BACKUP_FORMAT,
    BACKUP_ROOT_PREFIX,
    BackupManifest,
    DataLifecycleError,
    ProviderContext,
    backup_root_uri,
    parse_gs_uri,
    require_uri_below,
    validate_backup_id,
    validate_database_id,
)
from installer.data_lifecycle.recovery_set import capture_assets, inventory_database
from installer.data_lifecycle.staging import _query_pages, portable_records, stage_database
from installer.data_lifecycle.state import ArchiveState, LifecycleCheckpoint, secure_directory
from installer.data_lifecycle.validation import file_descriptor, validate_archive
from installer.errors import ProviderNotFound, ProviderTimeout


pytestmark = pytest.mark.tooling
BACKUP_ID = "20260823T120000Z-deadbeef"
PROJECT_ID = "project-demo1"
BUCKET = "recovery-demo1"
OPERATION = f"projects/{PROJECT_ID}/databases/(default)/operations/export-1"


def _manifest(**overrides):
    root = backup_root_uri(BUCKET, BACKUP_ID)
    values = {
        "format": BACKUP_FORMAT,
        "schema_version": 3,
        "status": "complete",
        "backup_id": BACKUP_ID,
        "root_uri": root,
        "project_id": PROJECT_ID,
        "application_version": "0.3.0",
        "source_database_id": "(default)",
        "database_mode": "datastore-mode",
        "database_location": "nam5",
        "operation_name": OPERATION,
        "export_output_prefix": f"{root}/datastore/export-1",
        "export_metadata_uri": f"{root}/datastore/export-1/export-1.overall_export_metadata",
        "export_started_at": "2026-08-23T12:00:00Z",
        "export_completed_at": "2026-08-23T12:01:00Z",
        "snapshot_time": "2026-08-23T12:00:00Z",
        "consistency": "point-in-time",
        "inventory_uri": f"{root}/inventory.json",
        "inventory_sha256": "a" * 64,
        "entity_count": 0,
        "assets_uri": f"{root}/assets.json",
        "assets_sha256": "b" * 64,
        "asset_count": 0,
        "tool_version": "0.3.0",
    }
    values.update(overrides)
    return BackupManifest(**values)


def _record(
    semantic_type="page",
    portable_id="abc123def456",
    properties=None,
    *,
    children=None,
    ancestors=None,
):
    roles = {
        "user": "users",
        "group": "models",
        "public_group": "models",
        "project": "models",
        "category": "models",
        "users": "models",
        "model": "models",
        "form": "models",
        "page": "instances",
        "task": "instances",
        "file": "files",
        "filter": "filters",
        "note": "activity",
        "report": "activity",
        "message_conversation": "message_conversations",
    }
    record = {
        "identity": {
            "type": semantic_type,
            "id": portable_id,
            "namespace": "",
            "kind_role": roles.get(semantic_type, "instances"),
            "ancestors": list(ancestors or []),
        },
        "exclude_from_indexes": [],
        "properties": properties or {"name": "Archived page"},
    }
    if children:
        record["children"] = children
    return record


class _Blob:
    def __init__(self, name, payload=b"", *, generation=1, exists=True, content_type=None):
        self.name = name
        self.payload = payload
        self.generation = generation
        self._exists = exists
        self.size = len(payload)
        self.content_type = content_type
        self.deleted = []

    def exists(self):
        return self._exists

    def reload(self):
        if not self._exists:
            raise FileNotFoundError(self.name)

    def download_as_text(self, encoding="utf-8"):
        return self.payload.decode(encoding)

    def download_as_bytes(self, start=0, end=None, **_kwargs):
        if not self._exists:
            raise FileNotFoundError(self.name)
        return self.payload[start : None if end is None else end + 1]

    def upload_from_string(self, value, **_kwargs):
        if self._exists:
            raise AssertionError("create-only upload attempted to overwrite")
        self.payload = value.encode() if isinstance(value, str) else value
        self.size = len(self.payload)
        self._exists = True

    def delete(self, **kwargs):
        self.deleted.append(kwargs)
        self._exists = False


class _Bucket:
    def __init__(self, blobs=()):
        self.blobs = {blob.name: blob for blob in blobs}

    def blob(self, name, generation=None):
        blob = self.blobs.setdefault(name, _Blob(name, exists=False))
        if generation is not None and str(blob.generation) != str(generation):
            return _Blob(name, exists=False, generation=generation)
        return blob

    def list_blobs(self, prefix):
        return [blob for name, blob in sorted(self.blobs.items()) if name.startswith(prefix) and blob._exists]

    def copy_blob(self, source, destination_bucket, destination_name, **kwargs):
        assert kwargs["source_generation"] == int(source.generation)
        assert kwargs["if_source_generation_match"] == int(source.generation)
        copied = _Blob(
            destination_name,
            source.payload,
            generation=10,
            content_type=source.content_type,
        )
        destination_bucket.blobs[destination_name] = copied
        return copied


def test_identifiers_and_storage_paths_are_strict():
    assert validate_backup_id(BACKUP_ID) == BACKUP_ID
    assert validate_database_id("archive-db") == "archive-db"
    assert parse_gs_uri(f"gs://{BUCKET}/safe/object") == (BUCKET, "safe/object")
    assert require_uri_below(
        f"{backup_root_uri(BUCKET, BACKUP_ID)}/datastore/object",
        backup_root_uri(BUCKET, BACKUP_ID),
    ).endswith("/datastore/object")
    for invalid in ("validate", "20260823T120000Z-DEADBEEF", "../backup"):
        with pytest.raises(DataLifecycleError):
            validate_backup_id(invalid)
    for invalid in ("abc", "Uppercase", "1234", "00000000-0000-0000-0000-000000000000"):
        with pytest.raises(DataLifecycleError):
            validate_database_id(invalid, allow_default=False)
    for invalid in ("https://bucket/object", f"gs://{BUCKET}/../object", f"gs://{BUCKET}"):
        with pytest.raises(DataLifecycleError):
            parse_gs_uri(invalid)


def test_manifest_validation_rejects_foreign_or_uncontained_artifacts():
    valid = _manifest().as_dict()
    assert BackupManifest.from_dict(
        valid,
        expected_project=PROJECT_ID,
        expected_backup_id=BACKUP_ID,
        expected_bucket=BUCKET,
    ).backup_id == BACKUP_ID
    direct_output = {
        **valid,
        "export_output_prefix": f"{valid['root_uri']}/datastore",
        "export_metadata_uri": (
            f"{valid['root_uri']}/datastore/datastore.overall_export_metadata"
        ),
    }
    assert BackupManifest.from_dict(
        direct_output,
        expected_project=PROJECT_ID,
        expected_backup_id=BACKUP_ID,
        expected_bucket=BUCKET,
    ).export_output_prefix.endswith("/datastore")
    with pytest.raises(DataLifecycleError, match="different Google Cloud project"):
        BackupManifest.from_dict(valid, expected_project="another-proj1")
    escaped = {**valid, "export_metadata_uri": f"gs://{BUCKET}/elsewhere/file.overall_export_metadata"}
    with pytest.raises(DataLifecycleError, match="outside"):
        BackupManifest.from_dict(escaped, expected_bucket=BUCKET)
    with pytest.raises(DataLifecycleError, match="unsupported fields"):
        BackupManifest.from_dict({**valid, "credential": "secret"})


def test_provider_context_always_uses_default_database_and_recovery_bucket():
    settings = SimpleNamespace(
        APP={
            "GOOGLE_CLOUD_PROJECT": PROJECT_ID,
            "DATASTORE_DATABASE_ID": "archive-db",
            "VERSION": "0.3.0",
            "GIBBERISH": "stable-secret",
            "PREFIX": "test-",
        },
        GCLOUD_CONFIG={"PROJECT": "wrong-project"},
    )
    context = ProviderContext.from_settings(settings, gcloud=lambda *_args, **_kwargs: {})
    assert context.project_id == PROJECT_ID
    assert context.database_id == "(default)"
    assert context.recovery_bucket.startswith("test-recovery-")


def test_maintenance_version_probe_uses_nonfailing_version_list():
    calls = []
    versions = [
        {"id": "current", "servingStatus": "SERVING"},
        {"id": "maintenance-test", "servingStatus": "SERVING"},
    ]

    def gcloud(arguments, *, timeout):
        calls.append((arguments, timeout))
        return versions

    context = ProviderContext(
        PROJECT_ID,
        "(default)",
        BUCKET,
        "0.3.0",
        gcloud=gcloud,
    )

    assert context.version_exists("maintenance-test") is True
    assert context.version_exists("missing-version") is False
    assert all(call[0][:3] == ["app", "versions", "list"] for call in calls)
    assert all("describe" not in call[0] for call in calls)


def test_lifecycle_requires_completed_asset_generation_migration(monkeypatch):
    from config import SETTINGS
    from config.data_migrations import ASSET_GENERATION_MIGRATION_ID

    records = {}

    class Client:
        def key(self, kind, identifier):
            return kind, identifier

        def get(self, key):
            return records.get(key)

    client = Client()
    client_arguments = {}

    def client_factory(**kwargs):
        client_arguments.update(kwargs)
        return client

    context = ProviderContext(
        PROJECT_ID,
        "(default)",
        BUCKET,
        "0.3.0",
        datastore_client_factory=client_factory,
    )
    monkeypatch.setattr(SETTINGS, "APP", {"PREFIX": "test-"})
    key = (
        "test-site",
        f"data-migration:{ASSET_GENERATION_MIGRATION_ID}",
    )

    with pytest.raises(DataLifecycleError, match="select Apply Updates"):
        context.require_asset_generation_migration()
    assert client_arguments == {"project": PROJECT_ID, "database": ""}

    records[key] = {
        "ledger_schema": 1,
        "migration_id": ASSET_GENERATION_MIGRATION_ID,
        "state": "complete",
    }
    assert context.require_asset_generation_migration() == records[key]


def test_restore_cache_invalidation_uses_setup_redis_connection(monkeypatch):
    from config import SETTINGS

    observed = {}

    class RedisClient:
        def flushdb(self):
            observed["flushed"] = True

    monkeypatch.setattr(
        SETTINGS,
        "APP",
        {
            "REDIS_HOST": "redis.example.test",
            "REDIS_PORT": 16379,
            "REDIS_PASSWORD": "test-password",
            "REDIS_TLS": False,
        },
    )

    def redis_client(**options):
        observed["options"] = options
        return RedisClient()

    monkeypatch.setattr("redis.Redis", redis_client)
    context = ProviderContext(PROJECT_ID, "(default)", BUCKET, "0.3.0")

    context.invalidate_cache()

    assert observed["flushed"] is True
    assert observed["options"] == {
        "host": "redis.example.test",
        "port": 16379,
        "password": "test-password",
        "socket_connect_timeout": 10,
        "socket_timeout": 30,
    }


def test_queue_snapshot_preserves_full_task_definitions():
    class TasksClient:
        def __init__(self):
            self.request = None
            self.calls = 0

        def queue_path(self, project, location, queue):
            return f"projects/{project}/locations/{location}/queues/{queue}"

        def list_tasks(self, *, request):
            self.request = request
            self.calls += 1
            parent = request["parent"]
            return [
                {
                    "name": f"{parent}/tasks/task-b",
                    "scheduleTime": "2026-08-24T12:00:00Z",
                    "httpRequest": {
                        "url": "https://example.test/process/jobs",
                        "body": "eyJqb2Jfa2V5IjoiYWIifQ==",
                    },
                },
                {
                    "name": f"{parent}/tasks/task-a",
                    "httpRequest": {
                        "url": "https://example.test/process/uncomplete-task",
                        "body": "eyJrZXkiOiJhYSJ9",
                    },
                },
            ]

    bucket = _Bucket()
    client = TasksClient()
    context = ProviderContext(
        PROJECT_ID,
        "(default)",
        BUCKET,
        "0.3.0",
        storage_client=SimpleNamespace(bucket=lambda _name: bucket),
        cloud_tasks_client=client,
    )
    plan = {
        "restore_id": "20260823-deadbeef",
        "queue": "lagniappe-tasks",
        "queue_location": "us-central1",
    }
    snapshot = restore_module.capture_queue_snapshot(
        context,
        plan,
        captured_at=datetime(2026, 8, 23, 12, tzinfo=UTC),
    )

    assert client.request["response_view"] == 2
    assert client.request["page_size"] == 1000
    payload = json.loads(bucket.blob(snapshot["object_name"]).download_as_text())
    assert snapshot["task_count"] == 2
    assert snapshot["sha256"]
    assert [task["name"].rsplit("/", 1)[-1] for task in payload["tasks"]] == [
        "task-a",
        "task-b",
    ]
    assert payload["tasks"][1]["httpRequest"]["body"] == "eyJqb2Jfa2V5IjoiYWIifQ=="
    resumed = restore_module.capture_queue_snapshot(
        context,
        plan,
        captured_at=datetime(2026, 8, 23, 12, 30, tzinfo=UTC),
    )
    assert resumed == snapshot
    assert client.calls == 1


def test_cutover_waits_for_dispatched_task_attempts_to_settle():
    observations = iter(
        [
            [{"name": "task-a", "dispatchCount": 1, "responseCount": 0}],
            [{"name": "task-a", "dispatchCount": 1, "responseCount": 1}],
        ]
    )
    delays = []
    context = ProviderContext(
        PROJECT_ID,
        "(default)",
        BUCKET,
        "0.3.0",
        sleep=delays.append,
    )
    context.list_queue_tasks = lambda _queue, _location: next(observations)

    context.wait_for_no_inflight_tasks("lagniappe-tasks", "us-central1")

    assert delays == [1]


def test_operation_polling_resumes_and_reports_provider_failure(monkeypatch):
    states = iter(
        [
            ProviderTimeout("transient poll timeout"),
            {"done": False},
            {"done": True, "metadata": {"common": {"state": "SUCCESSFUL"}}},
        ]
    )
    delays = []
    context = ProviderContext(
        PROJECT_ID,
        "(default)",
        BUCKET,
        "0.3",
        sleep=delays.append,
    )

    def operation(*_args, **_kwargs):
        result = next(states)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(context, "operation", operation)
    assert context.wait_for_operation(OPERATION)["done"] is True
    assert delays == [1, 2]
    monkeypatch.setattr(context, "operation", lambda *_args, **_kwargs: {"done": True, "error": {"message": "denied"}})
    with pytest.raises(DataLifecycleError, match="denied"):
        context.wait_for_operation(OPERATION)


def test_database_creation_uses_current_operation_gcloud_contract():
    calls = []

    def gcloud(arguments, *, timeout):
        calls.append((arguments, timeout))
        return {
            "name": f"projects/{PROJECT_ID}/databases/scratch-db/operations/create-1",
        }

    context = ProviderContext(
        PROJECT_ID,
        "(default)",
        BUCKET,
        "0.3.0",
        gcloud=gcloud,
    )

    result = context.create_database(
        "scratch-db", "nam5", delete_protection=False
    )

    arguments, timeout = calls[0]
    assert result["name"].endswith("/operations/create-1")
    assert arguments[:3] == ["firestore", "databases", "create"]
    assert "--no-delete-protection" in arguments
    assert "--async" not in arguments
    assert timeout == 120


def test_database_import_uses_export_output_prefix():
    calls = []

    def gcloud(arguments, *, timeout):
        calls.append((arguments, timeout))
        return {"name": OPERATION}

    context = ProviderContext(
        PROJECT_ID,
        "(default)",
        BUCKET,
        "0.3.0",
        gcloud=gcloud,
    )
    output_prefix = f"gs://{BUCKET}/recovery-set/datastore/export-1"

    operation, _payload = context.start_import(output_prefix, "scratch-db")

    arguments, timeout = calls[0]
    assert operation == OPERATION
    assert arguments[:5] == [
        "firestore",
        "import",
        output_prefix,
        "--database=scratch-db",
        "--async",
    ]
    assert ".overall_export_metadata" not in arguments[2]
    assert timeout == 120


def test_secure_directory_and_checkpoint_exact_resume(tmp_path):
    private = secure_directory(tmp_path / "private")
    if os.name != "nt":
        assert private.stat().st_mode & 0o077 == 0
    checkpoint = LifecycleCheckpoint(PROJECT_ID, ["archive"], state_root=private)
    checkpoint.start(BACKUP_ID, backup_id=BACKUP_ID)
    checkpoint.update("export-started", provider_operation=OPERATION)
    resumed = LifecycleCheckpoint(PROJECT_ID, ["archive"], state_root=private)
    assert resumed.load()["provider_operation"] == OPERATION
    different = LifecycleCheckpoint(PROJECT_ID, ["archive", BACKUP_ID], state_root=private)
    assert different.load() is None


def test_archive_state_is_private_transactional_and_resumable(tmp_path):
    path = tmp_path / "private" / "archive.sqlite3"
    with ArchiveState(path) as state:
        state.set_metadata("cursor", {"page": 2})
        with pytest.raises(RuntimeError), state.transaction() as connection:
            connection.execute("INSERT INTO warnings VALUES('x', 'test', '{}')")
            raise RuntimeError("rollback")
        assert state.connection.execute("SELECT COUNT(*) FROM warnings").fetchone()[0] == 0
    with ArchiveState(path) as resumed:
        assert resumed.get_metadata("cursor") == {"page": 2}
    if os.name != "nt":
        assert path.stat().st_mode & 0o077 == 0


def _backup_context():
    root_name = f"{BACKUP_ROOT_PREFIX}/{BACKUP_ID}/datastore"
    metadata = _Blob(f"{root_name}/datastore.overall_export_metadata", b"metadata")
    data = _Blob(f"{root_name}/all_namespaces/all_kinds/output-0", b"data")
    manifest = _Blob(f"{BACKUP_ROOT_PREFIX}/{BACKUP_ID}/manifest.json", exists=False)
    bucket = _Bucket([metadata, data, manifest])
    context = SimpleNamespace(
        project_id=PROJECT_ID,
        database_id="(default)",
        recovery_bucket=BUCKET,
        application_version="0.3.0",
        bucket=bucket,
        starts=0,
        expected_snapshot=datetime(2026, 8, 23, 12, tzinfo=UTC),
        uploads=[],
        require_asset_generation_migration=lambda database: database == "(default)",
    )

    def start_export(output, *, snapshot_time):
        assert output == f"gs://{BUCKET}/{BACKUP_ROOT_PREFIX}/{BACKUP_ID}/datastore"
        assert snapshot_time == context.expected_snapshot
        context.starts += 1
        return OPERATION, {"name": OPERATION}

    context.start_export = start_export
    context.wait_for_operation = lambda _name: {
        "done": True,
        "metadata": {
            "common": {
                "state": "SUCCESSFUL",
                "startTime": "2026-08-23T12:00:00Z",
                "endTime": "2026-08-23T12:01:00Z",
            },
            "outputUrl": f"gs://{BUCKET}/{metadata.name}",
        },
    }
    context.list_objects = lambda prefix: bucket.list_blobs(prefix)
    context.database = lambda: {"type": "DATASTORE_MODE", "locationId": "nam5"}
    context.datastore_client = lambda _database: _ScanClient(
        {
            ("", "__namespace__"): [
                _entity(Key("__namespace__", 1, project=PROJECT_ID), value=1)
            ],
            ("", "__kind__"): [],
        }
    )

    def upload(name, payload):
        context.uploads.append(name)
        blob = bucket.blob(name)
        blob.upload_from_string(json.dumps(payload))
        return blob

    context.upload_json_create_only = upload
    context.load_json_object = lambda name: (json.loads(bucket.blob(name).download_as_text()), bucket.blob(name))
    return context


def test_backup_resumes_provider_operation_and_publishes_manifest_last(tmp_path):
    context = _backup_context()
    checkpoint = LifecycleCheckpoint(PROJECT_ID, ["backup", "create"], state_root=tmp_path)
    completed_wait = context.wait_for_operation
    interrupted = False

    def interrupt_once(operation):
        nonlocal interrupted
        if not interrupted:
            interrupted = True
            raise KeyboardInterrupt
        return completed_wait(operation)

    context.wait_for_operation = interrupt_once
    with pytest.raises(KeyboardInterrupt):
        create_backup(
            context,
            backup_id=BACKUP_ID,
            checkpoint=checkpoint,
            snapshot_time=datetime(2026, 8, 23, 12, tzinfo=UTC),
        )
    assert context.starts == 1
    assert checkpoint.load()["provider_operation"] == OPERATION
    manifest = create_backup(context, backup_id=BACKUP_ID, checkpoint=checkpoint)
    assert manifest.backup_id == BACKUP_ID
    assert context.starts == 1
    assert context.uploads[-1] == f"{BACKUP_ROOT_PREFIX}/{BACKUP_ID}/manifest.json"
    assert checkpoint.load() is None
    fresh = LifecycleCheckpoint(
        PROJECT_ID,
        ["backup", "create", "repeat"],
        state_root=tmp_path / "repeat-state",
    )
    assert create_backup(context, backup_id=BACKUP_ID, checkpoint=fresh) == manifest
    assert context.starts == 1
    assert fresh.load() is None


def test_backup_selects_completed_whole_minute_without_runtime_action(tmp_path):
    context = _backup_context()
    context.expected_snapshot = datetime(2026, 8, 23, 11, 59, tzinfo=UTC)
    context.now = lambda: datetime(
        2026, 8, 23, 12, 0, 20, tzinfo=UTC
    )
    checkpoint = LifecycleCheckpoint(
        PROJECT_ID,
        ["backup", "create", "live"],
        state_root=tmp_path / "live-state",
    )

    manifest = create_backup(context, backup_id=BACKUP_ID, checkpoint=checkpoint)

    assert manifest.snapshot_time == "2026-08-23T11:59:00Z"


def test_backup_listing_ignores_invalid_incomplete_and_foreign_objects():
    valid = _manifest()
    blobs = [
        _Blob(f"{BACKUP_ROOT_PREFIX}/{BACKUP_ID}/manifest.json", json.dumps(valid.as_dict()).encode()),
        _Blob(f"{BACKUP_ROOT_PREFIX}/incomplete/datastore/chunk", b"x"),
        _Blob(f"{BACKUP_ROOT_PREFIX}/bad-id/manifest.json", b"{}"),
    ]
    context = SimpleNamespace(
        project_id=PROJECT_ID,
        recovery_bucket=BUCKET,
        list_objects=lambda _prefix: blobs,
    )
    assert list_backups(context) == [valid]


def test_backup_delete_requires_typed_confirmation_and_manifest_first():
    manifest_blob = _Blob(
        f"{BACKUP_ROOT_PREFIX}/{BACKUP_ID}/manifest.json",
        json.dumps(_manifest().as_dict()).encode(),
        generation=7,
    )
    data_blob = _Blob(f"{BACKUP_ROOT_PREFIX}/{BACKUP_ID}/datastore/chunk", b"x")
    context = SimpleNamespace(
        project_id=PROJECT_ID,
        recovery_bucket=BUCKET,
        list_objects=lambda _prefix: [data_blob, manifest_blob],
    )
    deletion_order = []
    manifest_delete = manifest_blob.delete
    data_delete = data_blob.delete

    def delete_manifest(**kwargs):
        deletion_order.append(manifest_blob.name)
        manifest_delete(**kwargs)

    def delete_data(**kwargs):
        deletion_order.append(data_blob.name)
        data_delete(**kwargs)

    manifest_blob.delete = delete_manifest
    data_blob.delete = delete_data
    with pytest.raises(DataLifecycleError, match="cancelled"):
        delete_backup(BACKUP_ID, context, confirm=lambda _prompt: "no")
    assert deletion_order == []
    assert delete_backup(
        BACKUP_ID,
        context,
        confirm=lambda _prompt: "DELETE",
    )
    assert deletion_order == [manifest_blob.name, data_blob.name]
    assert manifest_blob.deleted == [{"if_generation_match": 7}]
    assert data_blob.deleted == [{}]


def test_automatic_backup_preparation_uses_scratch_then_v3(monkeypatch, tmp_path):
    native = f"projects/{PROJECT_ID}/locations/nam5/backups/native-1"
    calls = []
    checkpoint = LifecycleCheckpoint(
        PROJECT_ID,
        ["backup", "prepare", "native-1"],
        state_root=tmp_path / "native-state",
    )
    monkeypatch.setattr(
        backup_module,
        "LifecycleCheckpoint",
        lambda *_args, **_kwargs: checkpoint,
    )
    monkeypatch.setattr(backup_module, "new_backup_id", lambda: BACKUP_ID)
    manifest = _manifest()

    def create_recovery_set(context, **kwargs):
        calls.append(("create-backup", kwargs))
        return manifest

    monkeypatch.setattr(backup_module, "create_backup", create_recovery_set)

    class Context:
        project_id = PROJECT_ID

        def json_command(self, arguments):
            if arguments == ["firestore", "backups", "list"]:
                return [{"name": native}]
            assert arguments[:3] == ["firestore", "backups", "describe"]
            assert "--backup=native-1" in arguments
            assert "--location=nam5" in arguments
            return {
                "state": "READY",
                "database": f"projects/{PROJECT_ID}/databases/(default)",
                "snapshotTime": "2026-08-23T12:00:00Z",
            }

        def start_native_backup_restore(self, source, destination):
            calls.append(("restore", source, destination))
            return OPERATION, {"name": OPERATION}

        def wait_for_operation(self, operation, *, database_id):
            calls.append(("wait", operation, database_id))

        def disable_database_delete_protection(self, database_id):
            calls.append(("unprotect", database_id))

        def delete_database(self, database_id):
            calls.append(("delete", database_id))

    result = backup_module.prepare_automatic_backup("native-1", context=Context())

    scratch = calls[0][2]
    assert result == manifest
    assert calls[0] == ("restore", native, scratch)
    assert calls[1] == ("wait", OPERATION, scratch)
    assert calls[2][0] == "create-backup"
    assert calls[2][1]["source_database_id"] == scratch
    assert calls[2][1]["point_in_time_read"] is False
    assert calls[-2:] == [("unprotect", scratch), ("delete", scratch)]
    assert not checkpoint.path.exists()


def test_portable_names_and_reference_strings_are_lossless():
    for value in ("simple", "UPPER / café", "ref:literal"):
        assert unportable_name(portable_name(value)) == value
    reference = PortableReference("page", "abc123", "Owner Space")
    encoded_reference = reference_string(reference)
    assert encoded_reference.startswith("ref:")
    assert parse_reference_string(encoded_reference) == reference
    codec = ValueCodec(string_normalizer=lambda value, _path: reference if value == "source-key" else value)
    encoded = codec.encode({"source-key": "source-key", "literal": "ref:page:abc123"})
    assert "ref:" in next(key for key in encoded if key.startswith("ref:"))
    assert encoded["literal"] == "literal:ref:page:abc123"


def test_value_codec_round_trips_every_supported_value():
    key = Key("users", "one", project=PROJECT_ID)
    nested = Entity(key=key, exclude_from_indexes=("secret",))
    nested.update({"value": 1})
    codec = ValueCodec(reference_resolver=lambda _key: PortableReference("user", "userhash"))
    value = {
        "none": None,
        "bool": True,
        "integer": 1,
        "float": 1.5,
        "datetime": datetime(2026, 8, 23, 12, tzinfo=UTC),
        "date": date(2026, 8, 23),
        "bytes": b"\x00archive",
        "point": GeoPoint(1.25, -2.5),
        "key": key,
        "entity": nested,
        "missing": MissingReference("file", "f" * 64, "missing-1"),
        "list": ["literal:already", "ref:literal"],
    }
    encoded = codec.encode(value)
    assert encoded["datetime"] == {"$datetime": "2026-08-23T12:00:00Z"}
    assert encoded["date"] == {"$date": "2026-08-23"}
    assert encoded["bytes"] == {"$bytes": "AGFyY2hpdmU="}
    assert encoded["point"] == {
        "$geopoint": {"latitude": 1.25, "longitude": -2.5}
    }
    assert encoded["key"] == {"$ref": {"type": "user", "id": "userhash"}}
    assert encoded["missing"] == {
        "$missing_ref": {
            "type": "file",
            "digest": "f" * 64,
            "warning_id": "missing-1",
        }
    }
    assert encoded["entity"] == {
        "$entity": {
            "exclude_from_indexes": ["secret"],
            "properties": {"value": 1},
        }
    }
    assert encoded["list"] == ["literal:literal:already", "literal:ref:literal"]
    decoded = ValueCodec().decode(encoded)
    assert codec.encode(decoded) == encoded
    assert isinstance(decoded["entity"], DecodedEntity)
    with pytest.raises(DataLifecycleError, match="Non-string map key"):
        codec.encode({1: "invalid"})


def test_shard_writer_enforces_count_bytes_and_ordering(tmp_path, monkeypatch):
    from installer.data_lifecycle import portable

    monkeypatch.setattr(portable, "MAX_SHARD_RECORDS", 2)
    records = [_record(portable_id=f"abc123def45{number}") for number in range(3)]
    descriptors = ShardWriter(tmp_path).write_type("page", records)
    assert [item["count"] for item in descriptors] == [2, 1]
    assert all(item["bytes"] == len((tmp_path / item["path"]).read_bytes()) for item in descriptors)
    with pytest.raises(DataLifecycleError, match="strictly identity-sorted"):
        ShardWriter(tmp_path / "bad").write_type("page", reversed(records))


def test_import_planner_is_source_independent_and_resolves_two_pass_references(tmp_path):
    user = _record("user", "userhash0001", {"name": "Owner"})
    user_reference = PortableReference("user", "userhash0001")
    page = _record(
        "page",
        "pagehash0001",
        {
            "owner": user_reference.as_tag(),
            "by_owner": {reference_string(user_reference): True},
            "literal": {"literal:ref:user:userhash0001": True},
        },
    )
    planned = ImportPlanner(target_prefix="test-").plan([page, user])
    assert planned["recipe"] == "lagniappe-target-key/v1"
    assert planned["identity_count"] == 2
    assert PROJECT_ID not in canonical_json(planned).decode()
    missing = _record("page", "pagehash0002", {"owner": PortableReference("user", "missinghash1").as_tag()})
    with pytest.raises(DataLifecycleError, match="unresolved"):
        ImportPlanner().plan([missing])
    bundle = tmp_path / "bundle"
    manifest = _archive_bundle(bundle, records=[user, page])
    planner = ImportPlanner(target_prefix="test-")
    assert planner.plan_bundle(bundle) == planned
    output = tmp_path / "bundle.zip"
    archive_module._publish_zip(bundle, output, manifest)
    assert planner.plan_bundle(output) == planned
    (bundle / "README.md").write_text("changed")
    with pytest.raises(DataLifecycleError, match="size mismatch|checksum mismatch"):
        planner.plan_bundle(bundle)


class _PageIterator:
    def __init__(self, rows):
        self.pages = iter([rows] if rows else [])
        self.next_page_token = None


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def keys_only(self):
        return self

    def fetch(self, **_kwargs):
        return _PageIterator(self.rows)


class _ScanClient:
    def __init__(self, rows):
        self.rows = rows

    def query(self, kind, namespace=None):
        return _Query(self.rows.get((namespace or "", kind), []))


def test_recovery_scan_follows_short_and_empty_pages_with_snapshot():
    snapshot = datetime(2026, 1, 1, tzinfo=UTC)
    pages = {None: ([1], b"a"), b"a": ([], b"b"), b"b": ([2], None)}

    def fetch(*, limit, start_cursor, read_time):
        assert limit == 250 and read_time == snapshot
        rows, token = pages[start_cursor]
        return SimpleNamespace(pages=iter([rows]), next_page_token=token)

    query = SimpleNamespace(fetch=fetch)
    assert list(_query_pages(query, read_time=snapshot)) == [[1], [2]]
    pages[b"b"] = ([], b"a")
    with pytest.raises(DataLifecycleError, match="repeated"):
        list(_query_pages(query, read_time=snapshot))


def test_recovery_inventory_uses_one_read_time_and_requires_asset_generations():
    snapshot = datetime(2026, 8, 24, 12, tzinfo=UTC)
    page = _entity(
        Key("instances", "page", project=PROJECT_ID),
        type="page",
        assets={
            "document": {
                "path": "documents/page.html",
                "visibility": "private",
                "generation": "7",
            }
        },
    )
    rows = {
        ("", "__namespace__"): [_entity(Key("__namespace__", 1, project=PROJECT_ID))],
        ("", "__kind__"): [_entity(Key("__kind__", "instances", project=PROJECT_ID))],
        ("", "instances"): [page],
    }
    inventory, assets = inventory_database(_ScanClient(rows), snapshot_time=snapshot)
    assert inventory["snapshot_time"] == "2026-08-24T12:00:00Z"
    assert inventory["entity_count"] == 1
    assert assets[0]["generation"] == "7"

    page["assets"]["document"].pop("generation")
    with pytest.raises(DataLifecycleError, match="generation is missing"):
        inventory_database(_ScanClient(rows), snapshot_time=snapshot)


def test_recovery_inventory_keeps_both_owners_across_an_empty_page():
    snapshot = datetime(2026, 8, 24, 12, tzinfo=UTC)
    first, last = [
        _entity(
            Key("instances", name, project=PROJECT_ID),
            type="page",
            assets={"document": {"path": "shared.html", "generation": "7"}},
        )
        for name in ("first", "last")
    ]
    pages = {
        "__namespace__": {None: ([], None)},
        "__kind__": {
            None: ([_entity(Key("__kind__", "instances", project=PROJECT_ID))], None)
        },
        "instances": {None: ([first], b"a"), b"a": ([], b"b"), b"b": ([last], None)},
    }

    def query(kind, namespace=None):
        def fetch(*, limit, start_cursor, read_time):
            assert read_time == snapshot
            rows, token = pages[kind][start_cursor]
            return SimpleNamespace(pages=iter([rows]), next_page_token=token)

        return SimpleNamespace(keys_only=lambda: None, fetch=fetch)

    inventory, assets = inventory_database(
        SimpleNamespace(query=query), snapshot_time=snapshot
    )
    assert inventory["entity_count"] == 2
    [shared] = assets
    assert shared["owners"] == [
        {"key": encode_urlsafe_key(page.key), "name": "document"}
        for page in (first, last)
    ]


def test_recovery_inventory_includes_uploaded_file_asset_generations():
    snapshot = datetime(2026, 8, 24, 12, tzinfo=UTC)
    uploaded_file = _entity(
        Key("instances", "file", project=PROJECT_ID),
        type="file",
        filename="notes.txt",
        assets=json.dumps(
            {
                "file": {
                    "type": "file",
                    "path": "files/notes.txt",
                    "generation": "11",
                    "size": 42,
                },
                "text": {
                    "type": "text",
                    "path": "files/notes_text.txt",
                    "generation": "12",
                },
            }
        ),
    )
    rows = {
        ("", "__namespace__"): [_entity(Key("__namespace__", 1, project=PROJECT_ID))],
        ("", "__kind__"): [_entity(Key("__kind__", "instances", project=PROJECT_ID))],
        ("", "instances"): [uploaded_file],
    }

    _inventory, assets = inventory_database(_ScanClient(rows), snapshot_time=snapshot)

    assert [(asset["path"], asset["generation"]) for asset in assets] == [
        ("files/notes.txt", "11"),
        ("files/notes_text.txt", "12"),
    ]
    assert all(asset["owners"][0]["name"] in {"file", "text"} for asset in assets)


def test_capture_recovery_assets_copies_exact_generation_create_only():
    source = _Bucket([_Blob("documents/page.html", b"hello", generation=7)])
    recovery = _Bucket()
    context = SimpleNamespace(bucket=recovery)
    assets = [
        {
            "role": "private",
            "path": "documents/page.html",
            "generation": "7",
            "owners": [{"key": "owner", "name": "document"}],
        }
    ]
    captured = capture_assets(
        context,
        BACKUP_ID,
        assets,
        {"private": source},
    )
    assert captured[0]["sha256"] == hashlib.sha256(b"hello").hexdigest()
    assert captured[0]["recovery_generation"] == "10"
    recovery_blob = recovery.blob(captured[0]["recovery_object"])
    assert recovery_blob.payload == b"hello"
    recovery_blob.payload = b"conflict"
    recovery_blob.size = len(recovery_blob.payload)
    with pytest.raises(DataLifecycleError, match="copy conflicts"):
        capture_assets(context, BACKUP_ID, assets, {"private": source})


def test_restore_requeues_only_durable_scheduled_uncompletion():
    task = _entity(
        Key("instances", "task", project=PROJECT_ID),
        type="task",
        completed=True,
        active=True,
        schedule={"frequency": "weekly"},
    )

    class Client(_ScanClient):
        def __init__(self):
            super().__init__({("", "instances"): [task]})
            self.written = []

        def put_multi(self, entities):
            self.written.extend(entities)

    client = Client()
    queued = []
    context = SimpleNamespace(
        datastore_client=lambda database: client,
        create_scheduled_uncomplete_task=lambda *args, **kwargs: queued.append(
            (args, kwargs)
        ),
    )
    result = restore_in_place.reconcile_scheduled_uncomplete_tasks(
        context,
        {
            "kind_prefix": "",
            "queue": "lagniappe-tasks",
            "queue_location": "us-central1",
            "app_url": "https://example.test",
            "runtime_service_account": f"runtime@{PROJECT_ID}.iam.gserviceaccount.com",
        },
        now=datetime(2026, 8, 24, 12, tzinfo=UTC),
    )
    assert result == {"queued": 1, "backfilled": 1}
    assert len(queued) == 1
    assert queued[0][1]["token"] == task["scheduled_uncomplete_token"]
    assert task["scheduled_uncomplete_at"] == datetime(
        2026, 8, 24, 12, tzinfo=UTC
    )


def test_restore_assets_rebinds_owner_to_new_generation(monkeypatch):
    from config import SETTINGS
    from config.storage import storage_bucket_names

    monkeypatch.setitem(SETTINGS.APP, "GIBBERISH", "restore-assets-test")
    owner_key = Key("instances", "page", project=PROJECT_ID)
    owner = _entity(
        owner_key,
        type="page",
        assets={
            "document": {
                "path": "documents/page.html",
                "generation": "7",
            }
        },
    )
    recovery_name = "lagniappe-data/v3/recovery-sets/source/assets/object"
    recovery = _Bucket([_Blob(recovery_name, b"hello", generation=9)])
    target = _Bucket()
    catalog_name = f"{BACKUP_ROOT_PREFIX}/{BACKUP_ID}/assets.json"
    catalog = {
        "asset_count": 1,
        "assets": [
            {
                "role": "private",
                "path": "documents/page.html",
                "generation": "7",
                "size": 5,
                "sha256": hashlib.sha256(b"hello").hexdigest(),
                "recovery_object": recovery_name,
                "recovery_generation": "9",
                "owners": [
                    {"key": encode_urlsafe_key(owner_key), "name": "document"}
                ],
            }
        ],
    }
    recovery.blob(catalog_name).upload_from_string(json.dumps(catalog))

    class Client:
        project = PROJECT_ID
        database = ""

        def get_multi(self, keys):
            assert [key.flat_path for key in keys] == [owner_key.flat_path]
            assert keys[0].database == self.database
            return [owner]

        def put_multi(self, entities):
            assert entities == [owner]
            assert entities[0].key.database == self.database

    private_name = storage_bucket_names(SETTINGS.APP)["private"]
    context = SimpleNamespace(
        recovery_bucket=BUCKET,
        bucket=recovery,
        storage=SimpleNamespace(
            bucket=lambda name: target if name == private_name else _Bucket()
        ),
        load_json_object=lambda name: (catalog, recovery.blob(name)),
        datastore_client=lambda database: Client(),
    )
    result = restore_in_place.restore_generation_bound_assets(
        context,
        {"assets_uri": f"gs://{BUCKET}/{catalog_name}"},
    )
    assert result == {"assets": 1, "owners": 1}
    assert owner["assets"]["document"]["generation"] == "10"
    assert target.blob("documents/page.html").payload == b"hello"


def test_restore_assets_and_tasks_and_normalize_chunk_at_500(monkeypatch):
    from config import SETTINGS
    from config.storage import storage_bucket_names

    monkeypatch.setitem(SETTINGS.APP, "GIBBERISH", "restore-chunk-test")
    count = 1120
    owners = {}
    assets = []
    recovery = _Bucket()
    target = _Bucket()
    payload = b"x"
    digest = hashlib.sha256(payload).hexdigest()
    for i in range(count):
        owner_key = Key("instances", f"page-{i}", project=PROJECT_ID, database="")
        owners[owner_key] = _entity(
            owner_key,
            type="page",
            assets={"document": {"path": f"docs/{i}.html", "generation": "1"}},
        )
        rec_name = f"lagniappe-data/v3/recovery-sets/source/assets/{i}"
        recovery.blob(rec_name).upload_from_string(payload)
        recovery.blob(rec_name).generation = 5
        assets.append(
            {
                "role": "private",
                "path": f"docs/{i}.html",
                "generation": "1",
                "size": len(payload),
                "sha256": digest,
                "recovery_object": rec_name,
                "recovery_generation": "5",
                "owners": [{"key": encode_urlsafe_key(owner_key), "name": "document"}],
            }
        )
    catalog = {"asset_count": count, "assets": assets}
    get_sizes = []
    put_sizes = []

    class AssetClient:
        project = PROJECT_ID
        database = ""

        def get(self, _key):
            raise AssertionError("restore_generation_bound_assets must batch get_multi")

        def get_multi(self, keys):
            get_sizes.append(len(keys))
            return [owners[k] for k in keys if k in owners]

        def put_multi(self, entities):
            put_sizes.append(len(entities))

    private_name = storage_bucket_names(SETTINGS.APP)["private"]
    context = SimpleNamespace(
        recovery_bucket=BUCKET,
        bucket=recovery,
        storage=SimpleNamespace(
            bucket=lambda name: target if name == private_name else _Bucket()
        ),
        load_json_object=lambda name: (catalog, recovery.blob(name)),
        datastore_client=lambda _database: AssetClient(),
    )
    result = restore_in_place.restore_generation_bound_assets(
        context, {"assets_uri": f"gs://{BUCKET}/assets.json"}
    )
    assert result == {"assets": count, "owners": count}
    assert get_sizes == [500, 500, 120]
    assert put_sizes == [500, 500, 120]

    tasks = [
        _entity(
            Key("instances", f"task-{i}", project=PROJECT_ID),
            type="task",
            completed=True,
            active=True,
            schedule={"frequency": "weekly"},
        )
        for i in range(count)
    ]
    task_put_sizes = []

    class TaskClient(_ScanClient):
        project = PROJECT_ID
        database = ""

        def put_multi(self, entities):
            task_put_sizes.append(len(entities))

    task_context = SimpleNamespace(
        datastore_client=lambda _database: TaskClient({("", "instances"): tasks}),
        create_scheduled_uncomplete_task=lambda *args, **kwargs: None,
    )
    reconcile_result = restore_in_place.reconcile_scheduled_uncomplete_tasks(
        task_context,
        {
            "kind_prefix": "",
            "queue": "lagniappe-tasks",
            "queue_location": "us-central1",
            "app_url": "https://example.test",
            "runtime_service_account": f"runtime@{PROJECT_ID}.iam.gserviceaccount.com",
        },
        now=datetime(2026, 8, 24, 12, tzinfo=UTC),
    )
    assert reconcile_result == {"queued": count, "backfilled": count}
    assert task_put_sizes == [500, 500, 120]

    # Direct helper check ensures >500 single-page writes and deletes chunk at 500.
    helper_puts = []
    helper_deletes = []
    helper_client = SimpleNamespace(
        put_multi=lambda rows: helper_puts.append(len(rows)),
        delete_multi=lambda keys: helper_deletes.append(len(keys)),
    )
    restore_support._put_multi_chunked(helper_client, tasks)
    restore_support._delete_multi_chunked(helper_client, [t.key for t in tasks])
    assert helper_puts == [500, 500, 120]
    assert helper_deletes == [500, 500, 120]


@pytest.mark.parametrize("key_database", [None, "(default)"])
def test_restore_default_database_writes_use_client_partition(key_database):
    explicit_default_key = Key(
        "instances",
        "page",
        project=PROJECT_ID,
        database=key_database,
    )
    row = _entity(
        explicit_default_key,
        type="page",
        deferred_job=json.dumps({"key": "stale-job"}),
    )
    rows = {
        ("", "__namespace__"): [
            _entity(Key("__namespace__", 1, project=PROJECT_ID), value=1)
        ],
        ("", "__kind__"): [
            _entity(Key("__kind__", "instances", project=PROJECT_ID), value="instances")
        ],
        ("", "instances"): [row],
    }

    class RestoreClient(_ScanClient):
        project = PROJECT_ID
        database = ""

        def __init__(self, values):
            super().__init__(values)
            self.written = []

        def put_multi(self, entities):
            assert all(entity.key.database == self.database for entity in entities)
            self.written.extend(entities)

        def delete_multi(self, _keys):
            raise AssertionError("default-database write fixture should not delete records")

    client = RestoreClient(rows)
    counts = restore_module.normalize_restored_database(
        client,
        project_id=PROJECT_ID,
        source_database_id="(default)",
        target_database_id="(default)",
    )
    assert counts["entities_written"] == 1
    assert row.key.database == ""
    assert "deferred_job" not in row


def _entity(key, **values):
    row = Entity(key=key)
    row.update(values)
    return row


def _user_id(email):
    normalized = str(email).strip().casefold()
    return f"user-email-{hashlib.sha256(normalized.encode('utf-8')).hexdigest()}"


def test_staging_selects_durable_types_and_builds_typed_identity_map(tmp_path):
    user = _entity(
        Key("users", "owner", project=PROJECT_ID, database="scratch-db"),
        type="user",
        email="Owner@Example.com",
    )
    reserved_users = _entity(
        Key("models", 2, project=PROJECT_ID, database="scratch-db"),
        type="users",
        reserved=True,
    )
    excluded = _entity(Key("activity", "notice", project=PROJECT_ID, database="scratch-db"), type="notification")
    unknown = _entity(Key("future", "one", project=PROJECT_ID, database="scratch-db"), type="future")
    meta_project = PROJECT_ID
    kinds = ["users", "models", "activity", "analytics", "site", "future"]
    rows = {
        ("", "__namespace__"): [_entity(Key("__namespace__", 1, project=meta_project), value=1)],
        ("", "__kind__"): [_entity(Key("__kind__", kind, project=meta_project), value=kind) for kind in kinds],
        ("", "users"): [user],
        ("", "models"): [reserved_users],
        ("", "activity"): [excluded],
        ("", "analytics"): [
            _entity(Key("analytics", "event", project=meta_project), type="analytics")
        ],
        ("", "site"): [
            _entity(Key("site", "settings", project=meta_project), type="settings")
        ],
        ("", "future"): [unknown],
    }
    with ArchiveState(tmp_path / "stage.sqlite3") as state:
        counts = stage_database(
            _ScanClient(rows),
            state,
            source_project=PROJECT_ID,
            source_database="(default)",
        )
        assert counts["included"] == 2
        assert "missing-hash:users" not in counts
        assert counts["unknown-kind:future"] == 1
        assert "unknown-kind:analytics" not in counts
        assert "unknown-kind:site" not in counts
        assert "excluded-type:notification" not in counts
        records = portable_records(state)
        assert {record["identity"]["type"] for record in records} == {"user", "users"}
        user_record = next(record for record in records if record["identity"]["type"] == "user")
        assert user_record["identity"]["id"] == _user_id("owner@example.com")
        reserved = next(record for record in records if record["identity"]["type"] == "users")
        assert reserved["identity"]["reserved_role"] == "users"


def test_staging_replaces_source_and_scratch_keys_recursively(tmp_path):
    scratch_user = Key("users", "owner", project=PROJECT_ID, database="scratch-db")
    source_user = Key("users", "owner", project=PROJECT_ID, database="source-db")
    scratch_page = Key("instances", "page", project=PROJECT_ID, database="scratch-db")
    user = _entity(scratch_user, type="user", email="owner@example.com")
    page = _entity(
        scratch_page,
        type="page",
        hash="pagehash0001",
        owner=scratch_user,
        owner_string=encode_urlsafe_key(source_user),
        json_contract=json.dumps(
            {
                encode_urlsafe_key(source_user): "ref:literal",
                "owner": encode_urlsafe_key(source_user),
            }
        ),
    )
    kinds = ["users", "instances"]
    rows = {
        ("", "__namespace__"): [_entity(Key("__namespace__", 1, project=PROJECT_ID), value=1)],
        ("", "__kind__"): [_entity(Key("__kind__", kind, project=PROJECT_ID), value=kind) for kind in kinds],
        ("", "users"): [user],
        ("", "instances"): [page],
    }
    with ArchiveState(tmp_path / "stage.sqlite3") as state:
        stage_database(_ScanClient(rows), state, source_project=PROJECT_ID, source_database="source-db")
        page_record = next(item for item in portable_records(state) if item["identity"]["type"] == "page")
        user_id = _user_id("owner@example.com")
        assert page_record["properties"]["owner"] == {"$ref": {"type": "user", "id": user_id}}
        assert page_record["properties"]["owner_string"] == {"$ref": {"type": "user", "id": user_id}}
        contract = json.loads(page_record["properties"]["json_contract"])
        assert contract == {
            "owner": f"ref:user:{user_id}",
            f"ref:user:{user_id}": "literal:ref:literal",
        }
        ImportPlanner().plan(portable_records(state))
        payload = canonical_json(page_record).decode()
        assert encode_urlsafe_key(scratch_user) not in payload
        assert encode_urlsafe_key(source_user) not in payload


def test_history_and_messages_are_nested_and_replanned_under_their_owners(tmp_path):
    partition = {"project": PROJECT_ID, "database": "scratch-db"}
    actor_key = Key("users", "actor", **partition)
    recipient_key = Key("users", "recipient", **partition)
    task_key = Key("instances", "task", **partition)
    page_key = Key("instances", "page", **partition)
    history_key = Key("instances", "task", "history", 17, **partition)
    pinned_history_key = Key("instances", "page", "history", 18, **partition)
    automatic_history_key = Key("instances", "page", "history", 19, **partition)
    conversation_key = Key("message_conversations", "source-thread", **partition)
    message_key = Key(
        "message_conversations", "source-thread", "messages", 4, **partition
    )
    rows = {
        ("", "__namespace__"): [
            _entity(Key("__namespace__", 1, project=PROJECT_ID), value=1)
        ],
        ("", "__kind__"): [
            _entity(Key("__kind__", kind, project=PROJECT_ID), value=kind)
            for kind in ("users", "instances", "history", "message_conversations", "messages")
        ],
        ("", "users"): [
            _entity(actor_key, type="user", email="actor@example.com"),
            _entity(recipient_key, type="user", email="recipient@example.com"),
        ],
        ("", "instances"): [
            _entity(task_key, type="task", hash="taskhash0001", name="Task"),
            _entity(page_key, type="page", hash="pagehash0001", name="Page"),
        ],
        ("", "history"): [
            _entity(
                history_key,
                type="task_history",
                task=task_key,
                name="Completed task",
            ),
            _entity(
                pinned_history_key,
                type="document_history",
                hash=encode_urlsafe_key(pinned_history_key),
                name="Approved version",
                assets={
                    "document": {
                        "path": "page/history/approved.html",
                        "generation": "7",
                        "visibility": "history",
                        "type": "html",
                    }
                },
            ),
            _entity(
                automatic_history_key,
                type="document_history",
                hash=encode_urlsafe_key(automatic_history_key),
                name="",
            ),
        ],
        ("", "message_conversations"): [
            _entity(
                conversation_key,
                type="message_conversation",
                participants=[actor_key, recipient_key],
            )
        ],
        ("", "messages"): [
            _entity(
                message_key,
                type="message",
                conversation=conversation_key,
                sender=actor_key,
                recipient=recipient_key,
                operation_id="send-001",
                body="Hello",
            )
        ],
    }
    with ArchiveState(tmp_path / "nested.sqlite3") as state:
        stage_database(
            _ScanClient(rows),
            state,
            source_project=PROJECT_ID,
            source_database="source-db",
        )
        records = portable_records(state)
        assert list(state.connection.execute("SELECT * FROM warnings")) == []

    task = next(record for record in records if record["identity"]["type"] == "task")
    conversation = next(
        record
        for record in records
        if record["identity"]["type"] == "message_conversation"
    )
    page = next(record for record in records if record["identity"]["type"] == "page")
    history = task["children"]["task_history"][0]
    pinned_history = page["children"]["document_history"][0]
    message = conversation["children"]["message"][0]
    assert history["key"] == {"id": 17}
    assert message["key"] == {"id": 4}
    assert "hash" not in history["properties"]
    assert "hash" not in pinned_history["properties"]
    assert pinned_history["properties"]["name"] == "Approved version"
    assert set(pinned_history["properties"]["assets"]) == {"document"}
    assert len(page["children"]["document_history"]) == 1
    assert "hash" not in message["properties"]
    assert conversation["identity"]["id"].startswith("conversation-")

    plan = ImportPlanner(target_prefix="test-").plan(records)
    history_plan = next(
        row for row in plan["entities"] if row["identity"].get("type") == "task_history"
    )
    message_plan = next(
        row for row in plan["entities"] if row["identity"].get("type") == "message"
    )
    document_history_plan = next(
        row
        for row in plan["entities"]
        if row["identity"].get("type") == "document_history"
    )
    task_plan = next(
        row for row in plan["entities"] if row["identity"].get("type") == "task"
    )
    conversation_plan = next(
        row
        for row in plan["entities"]
        if row["identity"].get("type") == "message_conversation"
    )
    page_plan = next(
        row for row in plan["entities"] if row["identity"].get("type") == "page"
    )
    assert history_plan["target_key"].startswith(task_plan["target_key"] + "/")
    assert message_plan["target_key"].startswith(conversation_plan["target_key"] + "/")
    assert document_history_plan["target_key"].startswith(page_plan["target_key"] + "/")
    assert history_plan["target_key"].endswith("/test-history:id:17")
    assert document_history_plan["target_key"].endswith("/test-history:id:18")
    assert plan["identity_count"] == 8
    payload = canonical_json(records).decode()
    assert "source-thread" not in payload
    assert "scratch-db" not in payload and "source-db" not in payload


def test_staging_handles_excluded_ancestors_and_orphaned_children(tmp_path):
    partition = {"project": PROJECT_ID, "database": "scratch-db"}
    automation_key = Key("automations", 501, **partition)
    deleted_user_key = Key("users", 502, **partition)
    deleted_task_key = Key("instances", 504, **partition)

    automation_report_key = Key("automations", 501, "activity", 601, **partition)
    deleted_user_report_key = Key("users", 502, "activity", 602, **partition)
    orphan_doc_history_key = Key("instances", 503, "history", 701, **partition)
    orphan_task_history_key = Key("instances", 504, "history", 702, **partition)

    rows = {
        ("", "__namespace__"): [
            _entity(Key("__namespace__", 1, project=PROJECT_ID), value=1)
        ],
        ("", "__kind__"): [
            _entity(Key("__kind__", kind, project=PROJECT_ID), value=kind)
            for kind in ("automations", "activity", "history")
        ],
        ("", "automations"): [
            _entity(automation_key, type="automation", name="Weekly digest")
        ],
        ("", "activity"): [
            _entity(
                automation_report_key,
                type="report",
                hash="reportauto01",
                summary="Automation report",
                parent=automation_key,
            ),
            _entity(
                deleted_user_report_key,
                type="report",
                hash="reportuser01",
                summary="Old user report",
                parent=deleted_user_key,
            ),
        ],
        ("", "history"): [
            _entity(
                orphan_doc_history_key,
                type="document_history",
                hash=encode_urlsafe_key(orphan_doc_history_key),
                name="Pinned on deleted page",
                assets={
                    "document": {
                        "path": "deleted/doc.html",
                        "generation": "9",
                        "visibility": "history",
                        "type": "html",
                    }
                },
            ),
            _entity(
                orphan_task_history_key,
                type="task_history",
                task=deleted_task_key,
                name="Completed on deleted task",
            ),
        ],
    }

    with ArchiveState(tmp_path / "orphans.sqlite3") as state:
        stage_database(
            _ScanClient(rows),
            state,
            source_project=PROJECT_ID,
            source_database="source-db",
        )
        records = portable_records(state)
        assets_rows = list(state.connection.execute("SELECT * FROM assets"))
        warnings = archive_module._warnings(state)

    assert [r["identity"]["id"] for r in records] == ["reportauto01", "reportuser01"]
    assert all(r["identity"]["ancestors"] == [] for r in records)
    assert assets_rows == []

    categories = {w.get("category"): w.get("count") for w in warnings if w.get("category")}
    assert "unknown-kind:automations" not in categories
    assert categories["omitted-ancestor:report"] == 2
    assert categories["orphaned-child:document_history"] == 1
    assert categories["orphaned-child:task_history"] == 1

    bundle = tmp_path / "orphans-bundle"
    _archive_bundle(bundle, records=records, warnings=warnings)
    assert validate_archive(bundle)["status"] == "degraded"
    readme = (bundle / "README.md").read_text(encoding="utf-8")
    assert "2 report record(s) were archived without an unavailable or excluded parent link." in readme
    assert "1 orphaned document_history record(s) were omitted" in readme
    assert "1 orphaned task_history record(s) were omitted" in readme


def test_staging_accepts_reserved_hashes_and_nested_child_references(tmp_path):
    partition = {"project": PROJECT_ID, "database": "scratch-db"}
    reserved_users_key = Key("models", 101, **partition)
    task_key = Key("instances", 102, **partition)
    history_key = Key("instances", 102, "history", 103, **partition)
    report_key = Key("activity", 104, **partition)

    rows = {
        ("", "__namespace__"): [
            _entity(Key("__namespace__", 1, project=PROJECT_ID), value=1)
        ],
        ("", "__kind__"): [
            _entity(Key("__kind__", kind, project=PROJECT_ID), value=kind)
            for kind in ("models", "instances", "history", "activity")
        ],
        ("", "models"): [
            _entity(
                reserved_users_key,
                type="users",
                reserved=True,
                hash="legacyhash01",
                name="Users",
            )
        ],
        ("", "instances"): [
            _entity(task_key, type="task", hash="taskhash0102", name="Live task")
        ],
        ("", "history"): [
            _entity(
                history_key,
                type="task_history",
                task=task_key,
                hash="legacyhist01",
                name="Completed once",
            )
        ],
        ("", "activity"): [
            _entity(
                report_key,
                type="report",
                hash="reportref001",
                summary="Created completed task",
                result=json.dumps({"history": encode_urlsafe_key(history_key)}),
            )
        ],
    }

    with ArchiveState(tmp_path / "reserved-nested.sqlite3") as state:
        stage_database(
            _ScanClient(rows),
            state,
            source_project=PROJECT_ID,
            source_database="source-db",
        )
        records = portable_records(state)
        warnings = archive_module._warnings(state)

    users_record = next(r for r in records if r["identity"]["type"] == "users")
    assert users_record["identity"]["reserved_role"] == "users"
    assert users_record["identity"]["id"].startswith("key-")

    task_record = next(r for r in records if r["identity"]["type"] == "task")
    assert "hash" not in task_record["children"]["task_history"][0]["properties"]

    report_record = next(r for r in records if r["identity"]["type"] == "report")
    assert "missing:task_history:" in report_record["properties"]["result"]
    assert encode_urlsafe_key(history_key) not in report_record["properties"]["result"]

    bundle = tmp_path / "reserved-nested-bundle"
    _archive_bundle(bundle, records=records, warnings=warnings)
    assert validate_archive(bundle)["status"] == "degraded"


def test_staging_scrubs_deleted_and_excluded_key_tokens_inside_text_and_json(tmp_path):
    partition = {"project": PROJECT_ID, "database": "scratch-db"}
    deleted_page_key = Key("instances", 801, project=PROJECT_ID)
    excluded_automation_key = Key("automations", 802, project=PROJECT_ID)
    report_key = Key("activity", 803, **partition)
    deleted_token = encode_urlsafe_key(deleted_page_key)
    excluded_token = encode_urlsafe_key(excluded_automation_key)

    rows = {
        ("", "__namespace__"): [
            _entity(Key("__namespace__", 1, project=PROJECT_ID), value=1)
        ],
        ("", "__kind__"): [
            _entity(Key("__kind__", kind, project=PROJECT_ID), value=kind)
            for kind in ("activity",)
        ],
        ("", "activity"): [
            _entity(
                report_key,
                type="report",
                hash="reportscrub1",
                summary=f"Link /pages/{deleted_token} and ref:see {excluded_token}",
                direct_key_text=deleted_token,
                proposal=json.dumps(
                    {
                        "target": deleted_token,
                        "automation_url": f"/automations/{excluded_token}",
                    }
                ),
            )
        ],
    }

    with ArchiveState(tmp_path / "scrub.sqlite3") as state:
        stage_database(
            _ScanClient(rows),
            state,
            source_project=PROJECT_ID,
            source_database="(default)",
        )
        records = portable_records(state)
        warnings = archive_module._warnings(state)

    report = records[0]
    assert "$missing_ref" in report["properties"]["direct_key_text"]
    proposal_json = report["properties"]["proposal"]
    assert deleted_token not in proposal_json
    assert excluded_token not in proposal_json
    assert "missing:unknown:" in proposal_json
    assert deleted_token not in report["properties"]["summary"]
    assert excluded_token not in report["properties"]["summary"]

    bundle = tmp_path / "scrub-bundle"
    _archive_bundle(bundle, records=records, warnings=warnings)
    assert validate_archive(bundle)["status"] == "degraded"


class _AssetBucket:
    def __init__(self, payloads):
        self.payloads = payloads

    def blob(self, name):
        payload = self.payloads.get(name)
        return _Blob(name, payload or b"", generation=4, exists=payload is not None, content_type="application/octet-stream")


def test_asset_collection_is_generation_bound_resumable_and_deduplicated(tmp_path):
    with ArchiveState(tmp_path / "assets.sqlite3") as state:
        owner = canonical_json(
            {"type": "file", "id": "filehash0001", "namespace": ""}
        ).decode()
        for logical_id, logical_name, source_path in (
            ("logical-1", "first.bin", "one"),
            ("logical-2", "second.bin", "two"),
            ("logical-3", "missing.bin", "missing"),
        ):
            state.connection.execute(
                "INSERT INTO assets(logical_id,state,owner,logical_name,asset_type,required,source_role,source_path) "
                "VALUES(?, 'pending', ?, ?, 'file', 0, 'private', ?)",
                (logical_id, owner, logical_name, source_path),
            )
        state.connection.commit()
        collector = AssetCollector(
            state,
            tmp_path / "bundle",
            {"private": _AssetBucket({"one": b"same bytes", "two": b"same bytes"})},
        )
        descriptors, warnings = collector.collect()
        available = [item for item in descriptors if item["status"] == "available"]
        assert len({item["path"] for item in available}) == 1
        assert all(item["generation"] == "4" for item in available)
        assert len(warnings) == 1
        assert state.connection.execute(
            "SELECT COUNT(*) FROM warnings WHERE code='asset-unavailable'"
        ).fetchone()[0] == 1

        collector.buckets["private"].payloads["missing"] = b"now available"
        descriptors, warnings = collector.collect()
        assert warnings == []
        assert all(item["status"] == "available" for item in descriptors)
        assert state.connection.execute(
            "SELECT COUNT(*) FROM warnings WHERE code='asset-unavailable'"
        ).fetchone()[0] == 0
    with ArchiveState(tmp_path / "documents.sqlite3") as state:
        owner = canonical_json(
            {"type": "page", "id": "pagehash0001", "namespace": ""}
        ).decode()
        for logical_id, name, asset_type, source_path in (
            ("a" * 64, "document", "html", "source/document.html"),
            ("b" * 64, "photo", "image", "source/photo.png"),
        ):
            state.connection.execute(
                "INSERT INTO assets(logical_id,state,owner,logical_name,asset_type,required,source_role,source_path) "
                "VALUES(?, 'pending', ?, ?, ?, 1, 'private', ?)",
                (logical_id, owner, name, asset_type, source_path),
            )
        state.connection.commit()
        bundle = tmp_path / "document-bundle"
        collector = AssetCollector(
            state,
            bundle,
            {
                "private": _AssetBucket(
                    {
                        "source/document.html": b"<p><img src='source/photo.png'></p>",
                        "source/photo.png": b"image bytes",
                    }
                )
            },
        )
        descriptors, warnings = collector.collect()
        assert warnings == []
        document = next(item for item in descriptors if item["name"] == "document")
        canonical = (bundle / document["canonical_document"]).read_text()
        assert "source/photo.png" not in canonical
        assert "assets/sha256" in canonical


def test_recovery_asset_bucket_preserves_original_generation_identity(tmp_path):
    class RecoveryBlob(_Blob):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.generation_matches = []

        def download_as_bytes(self, *args, if_generation_match=None, **kwargs):
            self.generation_matches.append(if_generation_match)
            return super().download_as_bytes(*args, **kwargs)

    recovery_name = "lagniappe-data/v3/recovery-sets/backup/assets/document"
    recovery_blob = RecoveryBlob(
        recovery_name,
        b"<p>saved document</p>",
        generation=10,
        content_type="text/html",
    )
    bucket = archive_module._RecoveryAssetBucket(
        SimpleNamespace(bucket=_Bucket([recovery_blob])),
        "private",
        "runtime-private-bucket",
        {
            ("documents/page.html", "7"): {
                "generation": "7",
                "recovery_generation": "10",
                "recovery_object": recovery_name,
            }
        },
    )
    with ArchiveState(tmp_path / "recovery-assets.sqlite3") as state:
        owner = canonical_json(
            {"type": "page", "id": "pagehash0001", "namespace": ""}
        ).decode()
        state.connection.execute(
            "INSERT INTO assets(logical_id,state,owner,logical_name,asset_type,required,"
            "source_role,source_path,generation) "
            "VALUES(?, 'pending', ?, 'document', 'html', 1, 'private', ?, ?)",
            ("a" * 64, owner, "documents/page.html", "7"),
        )
        state.connection.commit()
        descriptors, warnings = AssetCollector(
            state,
            tmp_path / "recovery-bundle",
            {"private": bucket},
        ).collect()

    assert warnings == []
    assert descriptors[0]["generation"] == "7"
    assert recovery_blob.generation_matches == [10]
    assert (
        tmp_path / "recovery-bundle" / descriptors[0]["path"]
    ).read_bytes() == b"<p>saved document</p>"


def test_html_sanitizer_removes_active_and_remote_content():
    source = "<script>alert(1)</script><a href='https://example.com'>remote</a><a href='ref:page:abc123'>local</a><img src='javascript:alert(1)'>"
    sanitized = sanitize_stored_html(
        source,
        page_path="site/page/current/index.html",
        identities={("", "page", "abc123")},
    )
    assert "script" not in sanitized
    assert "https://" not in sanitized
    assert "javascript:" not in sanitized
    assert "../abc123/index.html" in sanitized


def test_html_sanitizer_preserves_editor_blocks_and_blocks_unsafe_markup():
    source = (
        "<aside data-type='callout' data-callout='tip' onclick='alert(1)'>"
        "<p>Keep this tip</p></aside>"
        "<aside data-type='callout' data-callout='bogus'><p>Fallback note</p></aside>"
        "<details open onclick='evil()'><summary>Toggle heading</summary><p>Hidden detail</p></details>"
        "<ul data-type='taskList'>"
        "<li data-type='taskItem' data-checked='true'><label><input type='checkbox' checked><span></span></label><div><p>Done step</p></div></li>"
        "<li data-type='taskItem' data-checked='false'><label><input type='checkbox'><span></span></label><div><p>Next step</p></div></li>"
        "</ul>"
        "<pre><code class='language-prompt evil-class'>Summarize the attached PDF.</code></pre>"
        "<pre><code class='language-python'>print(42)</code></pre>"
        "<table><thead><tr><th colspan='2'>Header</th><th colspan='999'>Wide</th></tr></thead>"
        "<tbody><tr><td rowspan='2'>Cell A</td><td>Cell B</td></tr></tbody></table>"
        "<figure data-type='image' style='width: 50%; float: right; margin-left: 1rem; background: url(https://evil.example/a.png)'>"
        "<img src='local.png' alt='Diagram' style='width: 100%; expression(alert(1))'>"
        "<figcaption>Figure caption</figcaption></figure>"
        "<figure data-type='image'><img src='https://evil.example/remote.png' alt='Remote'></figure>"
        "<p><img src='missing-asset:asset-123' alt='Missing'></p>"
    )
    sanitized = sanitize_stored_html(
        source,
        page_path="site/page/current/index.html",
        identities=set(),
        assets={"local.png": "assets/sha256/ab/abcdef/local.png"},
    )
    assert "onclick" not in sanitized
    assert "evil" not in sanitized
    assert "https://" not in sanitized
    assert "<input" not in sanitized
    assert "<label" not in sanitized
    assert 'data-callout="tip"' in sanitized
    assert 'data-callout="note"' in sanitized
    assert "<details open" in sanitized
    assert "<summary>Toggle heading</summary>" in sanitized
    assert 'data-type="taskList"' in sanitized
    assert 'data-checked="true"' in sanitized
    assert 'data-checked="false"' in sanitized
    assert 'data-language="prompt"' in sanitized
    assert 'class="language-prompt"' in sanitized
    assert 'data-language="python"' in sanitized
    assert 'colspan="2"' in sanitized
    assert 'colspan="999"' not in sanitized
    assert 'rowspan="2"' in sanitized
    assert 'class="table-scroll"' in sanitized
    assert "../../../assets/sha256/ab/abcdef/local.png" in sanitized
    assert "width: 50%; float: right; margin-left: 1rem" in sanitized
    assert "Figure caption" in sanitized
    assert "[Unavailable image]" in sanitized
    assert sanitized.count("<figure") == 1


def test_html_archive_renders_owner_sections_and_local_navigation(tmp_path):
    project = _record(
        "project",
        "project00001",
        {
            "name": "House project",
            "description": "Project description",
            "hash": "project00001",
            "requires": ["models", "project00001"],
        },
    )
    model = _record(
        "model",
        "model0000001",
        {
            "name": "Monthly review",
            "project": {"$ref": {"type": "project", "id": "project00001"}},
        },
    )
    category = _record(
        "category",
        "category0001",
        {"name": "Recovery Pages"},
    )
    page = _record(
        "page",
        "pagehash0001",
        {
            "name": "Task test",
            "description": "Human-readable page description",
            "model": {"$ref": {"type": "category", "id": "category0001"}},
            "created": {"$datetime": "2026-08-23T12:00:00Z"},
            "hash": "pagehash0001",
            "requires": ["models", "pagehash0001", "category0001"],
        },
    )
    page_task = _record(
        "task",
        "taskhash0001",
        {
            "name": "Completed page task",
            "completed": True,
            "page": {"$ref": {"type": "page", "id": "pagehash0001"}},
            "completed_by": {
                "$ref": {"type": "page", "id": "profile000001"}
            },
            "completed_on": {"$datetime": "2026-08-23T12:30:00Z"},
        },
    )
    tracked_task = _record(
        "task",
        "taskhash0002",
        {
            "name": "Tracked model task",
            "completed": False,
            "model": {"$ref": {"type": "model", "id": "model0000001"}},
            "project": {"$ref": {"type": "project", "id": "project00001"}},
        },
    )
    attached_file = _record(
        "file",
        "filehash0001",
        {
            "name": "Baseline attachment",
            "pages": [
                {"$ref": {"type": "page", "id": "pagehash0001"}},
                {"$ref": {"type": "task", "id": "taskhash0001"}},
            ],
        },
    )
    reserved_users = _record(
        "users",
        "reservedusers",
        {"name": "Users", "reserved": True},
    )
    reserved_users["identity"]["reserved_role"] = "users"
    reserved_form = _record(
        "form",
        "reservedform1",
        {"name": "User", "reserved": True},
    )
    reserved_form["identity"]["reserved_role"] = "form"
    profile_page = _record(
        "page",
        "profile000001",
        {
            "name": "Owner profile",
            "model": {"$ref": {"type": "users", "id": "reservedusers"}},
        },
    )
    records = [
        project,
        model,
        category,
        page,
        page_task,
        tracked_task,
        attached_file,
        reserved_users,
        reserved_form,
        profile_page,
        _record(
            "message_conversation",
            "conversation-" + "a" * 64,
            {"name": "Private conversation"},
            children={
                "message": [
                    {
                        "key": {"id": 1},
                        "exclude_from_indexes": ["body"],
                        "properties": {"body": "Private message"},
                    }
                ]
            },
        ),
    ]
    result = OfflineHTMLBuilder(
        tmp_path,
        backup_id=BACKUP_ID,
        created_at="2026-08-23T12:00:00Z",
        consistency="eventually consistent",
        warnings=[
            {
                "id": "site-notice",
                "code": "unknown-kind",
                "category": "unknown-kind:site",
                "count": 12,
            }
        ],
    ).build(records)
    assert result["pages"] == 5
    index = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    search = (tmp_path / "site" / "search-index.js").read_text(encoding="utf-8")
    category_page = (
        tmp_path / "site" / "category" / "category0001" / "index.html"
    ).read_text(encoding="utf-8")
    archived_page = (
        tmp_path / "site" / "page" / "pagehash0001" / "index.html"
    ).read_text(encoding="utf-8")
    messages_index = (tmp_path / "site" / "messages" / "index.html").read_text(encoding="utf-8")
    conversation = (
        tmp_path
        / "site"
        / "message_conversation"
        / ("conversation-" + "a" * 64)
        / "index.html"
    ).read_text(encoding="utf-8")
    assert "Categories" in index and "Recovery Pages" in index
    assert "Private messages" in index
    assert "Projects (1)" not in index
    assert "Tracked model task" not in index
    assert "1 conversion notice category was recorded" in index
    assert "No archived file failed to download" in index
    assert "Users" not in index and "Owner profile" not in index
    assert not (tmp_path / "site" / "project").exists()
    assert not (tmp_path / "site" / "model").exists()
    assert not (tmp_path / "site" / "task").exists()
    assert not (tmp_path / "site" / "file").exists()
    assert not (tmp_path / "site" / "users").exists()
    assert not (tmp_path / "site" / "form").exists()
    assert not (tmp_path / "site" / "page" / "profile000001").exists()
    assert "Task test" in category_page
    assert "1 completed task" in category_page and "1 file" in category_page
    assert "Completed page task" in archived_page
    assert "Owner profile" in archived_page and "Unavailable reference" not in archived_page
    assert "Baseline attachment" in archived_page
    assert "data-root='../../'" in archived_page
    for human_page in (index, category_page, archived_page):
        assert "requires" not in human_page
        assert "$datetime" not in human_page
        assert ">hash<" not in human_page
    assert index.count("<script") == 1 and "addEventListener" in search
    assert "Private conversation" in messages_index
    assert "sensitive private content" in conversation
    assert "Messages (1)" in conversation and "Private message" in conversation
    assert "Lagniappe archive" in conversation


def _archive_bundle(root, *, records=None, assets=None, warnings=None):
    root.mkdir(parents=True, exist_ok=True)
    backup = _manifest()
    records = list(records or [_record()])
    assets = list(assets or [])
    warnings = list(warnings or [])
    created = "2026-08-23T12:02:00Z"
    catalog, html_result = _write_bundle(
        root,
        backup=backup,
        records=records,
        assets=assets,
        warnings=warnings,
        asset_window={"started_at": created, "completed_at": created, "consistency": "recovery-set-generations"},
        created_at=created,
    )
    manifest = _root_manifest(
        root,
        backup=backup,
        catalog=catalog,
        warnings=warnings,
        html_result=html_result,
        created_at=created,
    )
    (root / "manifest.json").write_text(json.dumps(manifest, sort_keys=True) + "\n")
    return manifest


def test_archive_validation_accepts_canonical_directory_and_zip(tmp_path):
    bundle = tmp_path / "bundle"
    manifest = _archive_bundle(bundle)
    assert validate_archive(bundle)["entities"] == 1
    output = tmp_path / "bundle.zip"
    archive_module._publish_zip(bundle, output, manifest)
    with zipfile.ZipFile(output) as published:
        assert published.namelist()[-1] == "manifest.json"
    assert validate_archive(output)["archive_id"] == BACKUP_ID


def test_archive_readme_explains_conversion_notices(tmp_path):
    bundle = tmp_path / "notices-bundle"
    warnings = [
        {
            "id": "analytics",
            "code": "unknown-kind",
            "category": "unknown-kind:analytics",
            "count": 1,
        },
        {
            "id": "history-identity",
            "code": "invalid-hash",
            "category": "invalid-hash:document_history",
            "count": 5,
        },
        {
            "id": "site",
            "code": "unknown-kind",
            "category": "unknown-kind:site",
            "count": 12,
        },
        {
            "id": "notification",
            "code": "excluded-type",
            "category": "excluded-type:notification",
            "count": 1,
        },
        {
            "id": "history-excluded",
            "code": "excluded-type",
            "category": "excluded-type:document_history",
            "count": 5,
        },
        {
            "id": "missing-ref-1",
            "code": "missing-reference",
            "category": "missing-reference:report:1",
            "count": 1,
        },
        {
            "id": "missing-ref-2",
            "code": "missing-reference",
            "category": "missing-reference:page:2",
            "count": 3,
        },
    ]
    manifest = _archive_bundle(bundle, warnings=warnings)
    readme = (bundle / "README.md").read_text(encoding="utf-8")

    assert manifest["archive_status"] == "degraded"
    assert "Status: `complete with 6 conversion notice categories`" in readme
    assert "not a count of missing files" in readme
    assert "1 operational analytics record was omitted" in readme
    assert "12 internal site/configuration records were omitted" in readme
    assert "1 transient notification record was intentionally omitted" in readme
    assert "same 5 omitted document-history records" in readme
    assert "5 historical document revisions were intentionally omitted" in readme
    assert "4 references to previously deleted or omitted records were converted to unavailable markers." in readme
    assert validate_archive(bundle)["status"] == "degraded"


def test_archive_validation_counts_children_without_separate_identity_pages(tmp_path):
    bundle = tmp_path / "nested-bundle"
    task = _record(
        "task",
        "taskhash0001",
        {
            "name": "Task",
            "page": {"$ref": {"type": "page", "id": "pagehash0001"}},
        },
        children={
            "task_history": [
                {
                    "key": {"id": 17},
                    "exclude_from_indexes": [],
                    "properties": {"name": "Completed task"},
                }
            ]
        },
    )
    page = _record(
        "page",
        "pagehash0001",
        {"name": "Page"},
        children={
            "document_history": [
                {
                    "key": {"id": 18},
                    "exclude_from_indexes": [],
                    "properties": {"name": "Approved version"},
                }
            ]
        },
    )
    manifest = _archive_bundle(bundle, records=[task, page])
    assert manifest["counts"]["entities"] == 4
    assert manifest["counts"]["pages"] == 3
    assert validate_archive(bundle)["entities"] == 4
    page_page = (bundle / "site" / "page" / "pagehash0001" / "index.html").read_text(encoding="utf-8")
    assert "Task history (1)" in page_page and "Completed task" in page_page
    assert "Pinned document versions (1)" in page_page
    assert "Approved version" in page_page
    assert (bundle / "site" / "uncategorized" / "index.html").is_file()
    assert not (bundle / "site" / "task").exists()
    assert not (bundle / "site" / "task_history").exists()


def test_html_archive_renders_content_first_pages_tasks_notes_files_and_search(tmp_path):
    bundle = tmp_path / "rich-bundle"
    page_doc_html = (
        "<h2>Equipment Charter</h2>"
        "<aside data-type='callout' data-callout='warning'><p>Review quarterly.</p></aside>"
        "<details open><summary>Milestones</summary><p>See <a href='ref:page:targetpage01'>Target Page</a>.</p></details>"
        "<pre><code class='language-prompt'>Draft the weekly status summary.</code></pre>"
        "<ul data-type='taskList'><li data-type='taskItem' data-checked='true'><p>Flush coils</p></li></ul>"
    )
    page_doc_bytes = page_doc_html.encode("utf-8")
    page_doc_sha = hashlib.sha256(page_doc_bytes).hexdigest()
    page_doc_path = f"assets/sha256/{page_doc_sha[:2]}/{page_doc_sha}/document.html"
    page_canonical = f"data/documents/page/{page_doc_sha}/document.html"

    sig_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
    sig_sha = hashlib.sha256(sig_bytes).hexdigest()
    sig_path = f"assets/sha256/{sig_sha[:2]}/{sig_sha}/sig-field.png"

    spec_bytes = b"%PDF-1.4\n%spec\n"
    spec_sha = hashlib.sha256(spec_bytes).hexdigest()
    spec_path = f"assets/sha256/{spec_sha[:2]}/{spec_sha}/chiller-spec.pdf"

    task_photo_bytes = b"\x89PNG\r\n\x1a\n" + b"\x01" * 16
    task_photo_sha = hashlib.sha256(task_photo_bytes).hexdigest()
    task_photo_path = f"assets/sha256/{task_photo_sha[:2]}/{task_photo_sha}/gauge-reading.png"

    for rel, data in (
        (page_doc_path, page_doc_bytes),
        (page_canonical, page_doc_bytes),
        (sig_path, sig_bytes),
        (spec_path, spec_bytes),
        (task_photo_path, task_photo_bytes),
    ):
        (bundle / rel).parent.mkdir(parents=True, exist_ok=True)
        (bundle / rel).write_bytes(data)

    page_schema = [
        {"id": "input-code", "type": "input", "input": "text", "title": "Asset Code", "required": True},
        {"id": "input-rank", "type": "input", "input": "number", "title": "Priority Rank"},
        {"id": "input-date", "type": "input", "input": "date", "title": "Inspect Date"},
        {"id": "textarea-notes", "type": "textarea", "title": "Field Notes"},
        {"id": "check-verified", "type": "checkbox", "title": "Verified"},
        {
            "id": "select-tags",
            "type": "select",
            "title": "Tags",
            "multiple": True,
            "options": [
                {"value": "opt_hvac", "label": "HVAC System"},
                {"value": "opt_urgent", "label": "High Priority"},
            ],
        },
        {
            "id": "radio-tier",
            "type": "radio",
            "title": "Service Tier",
            "options": [{"value": "gold", "label": "Gold Plan"}],
        },
        {"id": "link-related", "type": "link", "location": "in", "title": "Related Page"},
        {"id": "link-vendor", "type": "link", "location": "out", "title": "Vendor Portal"},
        {"id": "bookmark-manual", "type": "bookmark", "title": "Manual"},
        {"id": "loc-site", "type": "location", "title": "Site Location"},
        {"id": "todo-steps", "type": "todo", "title": "Inspection Steps"},
        {
            "id": "table-parts",
            "type": "table",
            "title": "Parts List",
            "columns": [
                {"id": "col-part", "type": "input", "input": "text", "title": "Part"},
                {"id": "col-qty", "type": "input", "input": "number", "title": "Qty"},
                {"id": "col-ref", "type": "link", "location": "in", "title": "Linked"},
                {"id": "col-ok", "type": "checkbox", "title": "In Stock"},
            ],
        },
        {
            "id": "status-ready",
            "type": "status",
            "title": "Readiness",
            "status": [{"id": "check-verified", "type": "checkbox", "checked": True, "text": "Ready for Signoff"}],
        },
        {"id": "html-banner", "type": "html", "title": "Instructions"},
    ]
    task_schema = [
        {"id": "select-outcome", "type": "select", "title": "Outcome", "options": [{"value": "pass", "label": "Passed Inspection"}]},
        {"id": "todo-checks", "type": "todo", "title": "Checklist"},
        {"id": "sig-field", "type": "signature", "title": "Inspector Signature"},
    ]

    page_form = _record(
        "form",
        "formpage0001",
        {
            "name": "Equipment Inspection Form",
            "description": "Structured inspection fields.",
            "form_type": "page",
            "schema": json.dumps(page_schema),
        },
    )
    task_form = _record(
        "form",
        "formtask0001",
        {
            "name": "Task Signoff Form",
            "form_type": "task",
            "schema": json.dumps(task_schema),
        },
    )
    category_primary = _record("category", "catprimary01", {"name": "Equipment"})
    category_secondary = _record("category", "catsecond001", {"name": "Safety"})
    target_page = _record(
        "page",
        "targetpage01",
        {
            "name": "Target Page",
            "model": {"$ref": {"type": "category", "id": "catprimary01"}},
        },
    )
    page_submission = {
        "input-code": "literal:ref:HVAC-01",
        "input-rank": 1.0,
        "input-date": "2026-08-23T00:00:00Z",
        "textarea-notes": "Line one\nLine two",
        "check-verified": True,
        "select-tags": ["opt_hvac", "opt_urgent"],
        "radio-tier": "gold",
        "link-related": {"id": "ref:page:targetpage01", "name": "Target Page"},
        "link-vendor": {"url": "https://vendor.example/portal", "title": "Vendor Docs"},
        "bookmark-manual": {"url": "https://manual.example/guide", "title": "Owner Guide"},
        "loc-site": {"name": "North Plant", "address": "100 Main St, Austin, TX", "address2": "Bay 4"},
        "todo-steps": {
            "items": [
                {"text": "Check filter", "checked": True},
                {"text": "Log pressure", "checked": False},
            ]
        },
        "table-parts": {
            "rows": [
                {
                    "col-part": "Belt A",
                    "col-qty": 2.0,
                    "col-ref": {"id": "ref:page:targetpage01", "name": "Target Page"},
                    "col-ok": True,
                }
            ]
        },
    }
    page = _record(
        "page",
        "equippage001",
        {
            "name": "Chiller Unit 1",
            "description": "Main roof chiller.",
            "model": {"$ref": {"type": "category", "id": "catprimary01"}},
            "categories": [{"$ref": {"type": "category", "id": "catsecond001"}}],
            "form": {"$ref": {"type": "form", "id": "formpage0001"}},
            "submission": json.dumps(page_submission),
            "assets": {
                "document": {
                    "$asset": {"logical_id": "asset-page-doc", "name": "document", "type": "html"}
                }
            },
        },
    )
    page_file = _record(
        "file",
        "filepage0001",
        {
            "name": "Chiller Spec Sheet",
            "filename": "chiller-spec.pdf",
            "page": {"$ref": {"type": "page", "id": "equippage001"}},
            "assets": {
                "file": {"$asset": {"logical_id": "asset-page-spec", "name": "file", "type": "file"}}
            },
        },
    )
    task_file = _record(
        "file",
        "filetask0001",
        {
            "name": "Gauge Reading",
            "filename": "gauge-reading.png",
            "task": {"$ref": {"type": "task", "id": "taskrich0001"}},
            "assets": {
                "file": {"$asset": {"logical_id": "asset-task-photo", "name": "file", "type": "file"}}
            },
        },
    )
    page_note = _record(
        "note",
        "notehash0001",
        {
            "body": "Replaced intake gasket during summer check.",
            "parent": {"$ref": {"type": "page", "id": "equippage001"}},
            "scope": "page",
            "visibility": "everyone",
            "created": {"$datetime": "2026-08-23T11:00:00Z"},
        },
    )
    ancestor_note = _record(
        "note",
        "notehash0002",
        {
            "body": "Ancestor-linked follow-up note.",
            "scope": "page",
            "visibility": "private",
            "created": {"$datetime": "2026-08-22T09:00:00Z"},
        },
        ancestors=[{"$ref": {"type": "page", "id": "equippage001"}}],
    )
    home_note = _record(
        "note",
        "notehome0001",
        {
            "body": "Remember to winterize east wing piping.",
            "scope": "home",
            "visibility": "everyone",
            "created": {"$datetime": "2026-08-24T08:00:00Z"},
        },
    )
    project = _record(
        "project",
        "projrich0001",
        {
            "name": "Facility Overhaul",
            "description": "Annual modernization.",
        },
    )
    task = _record(
        "task",
        "taskrich0001",
        {
            "name": "Quarterly Signoff",
            "completed": True,
            "page": {"$ref": {"type": "page", "id": "equippage001"}},
            "project": {"$ref": {"type": "project", "id": "projrich0001"}},
            "form": {"$ref": {"type": "form", "id": "formtask0001"}},
            "submission": json.dumps(
                {
                    "select-outcome": "pass",
                    "todo-checks": {"items": [{"text": "Seal verified", "checked": True}]},
                    "sig-field": "sig-field",
                }
            ),
            "assets": {
                "sig-field": {
                    "$asset": {"logical_id": "asset-task-sig", "name": "sig-field", "type": "image"}
                }
            },
        },
        children={
            "task_history": [
                {
                    "key": {"id": 101},
                    "exclude_from_indexes": [],
                    "properties": {
                        "name": "Q2 Signoff",
                        "completed_on": {"$datetime": "2026-06-01T15:00:00Z"},
                        "submission": json.dumps(
                            {
                                "select-outcome": "pass",
                                "todo-checks": {"items": [{"text": "Q2 seal check", "checked": True}]},
                            }
                        ),
                    },
                },
                {
                    "key": {"id": 102},
                    "exclude_from_indexes": [],
                    "properties": {
                        "name": "Legacy Q1 Signoff",
                        "submission": json.dumps({"legacy_meter": "412 kWh"}),
                    },
                },
            ]
        },
    )
    assets = [
        {
            "logical_id": "asset-page-doc",
            "entity": {"namespace": "", "type": "page", "id": "equippage001"},
            "name": "document",
            "type": "html",
            "status": "available",
            "generation": "1",
            "media_type": "text/html",
            "size": len(page_doc_bytes),
            "sha256": page_doc_sha,
            "path": page_doc_path,
            "canonical_document": page_canonical,
        },
        {
            "logical_id": "asset-task-sig",
            "entity": {"namespace": "", "type": "task", "id": "taskrich0001"},
            "name": "sig-field",
            "type": "image",
            "status": "available",
            "generation": "1",
            "media_type": "image/png",
            "size": len(sig_bytes),
            "sha256": sig_sha,
            "path": sig_path,
        },
        {
            "logical_id": "asset-page-spec",
            "entity": {"namespace": "", "type": "file", "id": "filepage0001"},
            "name": "file",
            "type": "file",
            "status": "available",
            "generation": "1",
            "media_type": "application/pdf",
            "size": len(spec_bytes),
            "sha256": spec_sha,
            "path": spec_path,
        },
        {
            "logical_id": "asset-task-photo",
            "entity": {"namespace": "", "type": "file", "id": "filetask0001"},
            "name": "file",
            "type": "file",
            "status": "available",
            "generation": "1",
            "media_type": "image/png",
            "size": len(task_photo_bytes),
            "sha256": task_photo_sha,
            "path": task_photo_path,
        },
    ]

    manifest = _archive_bundle(
        bundle,
        records=[
            page_form,
            task_form,
            category_primary,
            category_secondary,
            target_page,
            page,
            page_file,
            task_file,
            page_note,
            ancestor_note,
            home_note,
            project,
            task,
        ],
        assets=assets,
    )

    # Full offline archive validation (directory + ZIP) guarantees zero outbound URLs and zero broken links.
    assert validate_archive(bundle)["status"] == "clean"
    zip_path = tmp_path / "rich-bundle.zip"
    archive_module._publish_zip(bundle, zip_path, manifest)
    assert validate_archive(zip_path)["status"] == "clean"

    page_html = (bundle / "site" / "page" / "equippage001" / "index.html").read_text(encoding="utf-8")
    # Form answers
    assert "Form answers" in page_html
    assert "Equipment Inspection Form" in page_html
    assert "ref:HVAC-01" in page_html and "literal:ref:" not in page_html
    assert "<dd>1</dd>" in page_html
    assert "August 23, 2026" in page_html
    assert "Line one\nLine two" in page_html
    assert "HVAC System" in page_html and "High Priority" in page_html
    assert "Gold Plan" in page_html
    assert "../targetpage01/index.html" in page_html
    assert "Vendor Docs" in page_html and "https://vendor.example/portal" in page_html
    assert 'href="https://' not in page_html and "href='https://" not in page_html
    assert "Owner Guide" in page_html and "https://manual.example/guide" in page_html
    assert "North Plant, 100 Main St, Bay 4, Austin, TX" in page_html
    assert "1 of 2 complete" in page_html and "Check filter" in page_html and "Log pressure" in page_html
    assert "Parts List" in page_html and "Belt A" in page_html and "In Stock" in page_html
    assert "Ready for Signoff" in page_html
    # 2.10.0 Page Document
    assert "Equipment Charter" in page_html
    assert 'data-callout="warning"' in page_html
    assert "<details open" in page_html
    assert 'data-language="prompt"' in page_html
    assert 'data-type="taskList"' in page_html and "Flush coils" in page_html
    # Inline Tasks (with Project tag pill, task answers, signature, task file preview, collapsible history)
    assert "Tasks (1)" in page_html
    assert "Quarterly Signoff" in page_html
    assert "<span class='pill'>Facility Overhaul</span>" in page_html
    assert "Passed Inspection" in page_html
    assert "Seal verified" in page_html
    assert sig_path in page_html
    assert "Gauge Reading" in page_html and task_photo_path in page_html
    assert "Task history (2)" in page_html
    assert "Q2 seal check" in page_html
    assert "legacy meter" in page_html and "412 kWh" in page_html
    # Inline Page Notes & Page Files (FIL-001 singular page link)
    assert "Notes (2)" in page_html
    assert page_html.count("Replaced intake gasket during summer check.") == 1
    assert "Ancestor-linked follow-up note." in page_html
    assert "Files (1)" in page_html
    assert "Chiller Spec Sheet" in page_html and "Download chiller-spec.pdf" in page_html
    assert spec_path in page_html
    assert "Safety" in page_html

    secondary_cat_html = (bundle / "site" / "category" / "catsecond001" / "index.html").read_text(encoding="utf-8")
    assert "Chiller Unit 1" in secondary_cat_html
    assert "class='active' aria-current='page'" in secondary_cat_html

    home_notes_html = (bundle / "site" / "notes" / "index.html").read_text(encoding="utf-8")
    assert "Home notes" in home_notes_html
    assert "Remember to winterize east wing piping." in home_notes_html

    # Non-content internal entity types should not emit separate pages.
    assert not (bundle / "site" / "project").exists()
    assert not (bundle / "site" / "form").exists()
    assert not (bundle / "site" / "task").exists()
    assert not (bundle / "site" / "file").exists()

    search_js = (bundle / "site" / "search-index.js").read_text(encoding="utf-8")
    assert "HVAC System" in search_js
    assert "Check filter" in search_js
    assert "Review quarterly" in search_js
    assert "Facility Overhaul" in search_js
    assert "Chiller Spec Sheet" in search_js
    assert "Gauge Reading" in search_js
    assert "winterize east wing" in search_js
    assert "ref:page:targetpage01" not in search_js


def test_archive_validation_rejects_traversal_extra_files_bad_checksums_and_keys(tmp_path):
    bundle = tmp_path / "bundle"
    manifest = _archive_bundle(bundle)
    (bundle / "extra.txt").write_text("extra")
    with pytest.raises(DataLifecycleError, match="inventory mismatch"):
        validate_archive(bundle)
    (bundle / "extra.txt").unlink()
    (bundle / "README.md").write_text("changed")
    with pytest.raises(DataLifecycleError, match="size mismatch|checksum mismatch"):
        validate_archive(bundle)
    token = encode_urlsafe_key(Key("users", "owner", project=PROJECT_ID))
    (bundle / "README.md").write_text(f"source {token}")
    descriptor = file_descriptor(bundle / "README.md", bundle)
    manifest["files"] = [descriptor if item["path"] == "README.md" else item for item in manifest["files"]]
    (bundle / "manifest.json").write_text(json.dumps(manifest, sort_keys=True) + "\n")
    with pytest.raises(DataLifecycleError, match="Datastore key token"):
        validate_archive(bundle)
    unsafe = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(unsafe, "w") as archive:
        archive.writestr("../escape", b"x")
        archive.writestr("manifest.json", b"{}")
    with pytest.raises(DataLifecycleError, match="Unsafe archive path"):
        validate_archive(unsafe)


def test_archive_build_publishes_manifest_last_and_retains_failed_scratch_state(tmp_path, monkeypatch):
    real_checkpoint = LifecycleCheckpoint

    def checkpoint(project_id, command, output_target=None):
        return real_checkpoint(project_id, command, output_target=output_target, state_root=tmp_path / "state")

    monkeypatch.setattr(archive_module, "LifecycleCheckpoint", checkpoint)
    monkeypatch.setattr(archive_module, "load_backup", lambda *_args: (_manifest(), object()))
    monkeypatch.setattr(archive_module, "stage_database", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(archive_module, "portable_records", lambda _state: [_record()])
    monkeypatch.setattr(archive_module, "_recovery_buckets", lambda _context, _backup: {})

    class Collector:
        started_at = "2026-08-23T12:02:00Z"
        completed_at = "2026-08-23T12:02:01Z"

        def __init__(self, *_args, **_kwargs):
            pass

        def collect(self):
            return [], []

    monkeypatch.setattr(archive_module, "AssetCollector", Collector)

    class Context:
        project_id = PROJECT_ID
        deleted = False
        fail_cleanup = True
        database_payload = None
        monotonic = staticmethod(lambda: 0)
        sleep = staticmethod(lambda _delay: None)

        def database(self, database_id):
            if self.database_payload is None:
                raise ProviderNotFound("absent")
            assert self.database_payload["name"].endswith(f"/databases/{database_id}")
            return self.database_payload

        def create_database(self, database_id, location, **_kwargs):
            self.pending_database = {
                "name": f"projects/{PROJECT_ID}/databases/{database_id}",
                "type": "DATASTORE_MODE",
                "locationId": location,
            }
            return {
                "name": f"projects/{PROJECT_ID}/databases/{database_id}/operations/create-1"
            }

        def start_import(self, uri, database):
            assert uri == _manifest().export_output_prefix
            assert database.startswith("lag-archive-")
            return OPERATION, {}

        def wait_for_operation(self, *_args, **_kwargs):
            if hasattr(self, "pending_database"):
                self.database_payload = self.pending_database
                del self.pending_database
            return {"done": True}

        def datastore_client(self, *_args):
            return object()

        def delete_database(self, *_args):
            if self.fail_cleanup:
                raise RuntimeError("cleanup unavailable")
            self.deleted = True
            self.database_payload = None
            return {}

    context = Context()
    output = tmp_path / "published"
    with pytest.raises(DataLifecycleError, match="cleanup failed"):
        archive_module.build_archive(BACKUP_ID, output=output, context=context)
    assert validate_archive(output)["archive_id"] == BACKUP_ID
    assert list((tmp_path / "state" / "archive-work").rglob("staging.sqlite3"))
    context.fail_cleanup = False
    assert archive_module.build_archive(BACKUP_ID, output=output, context=context) == output.resolve()
    assert context.deleted is True
    assert not list((tmp_path / "state" / "archive-work").rglob("staging.sqlite3"))


class _RestoreContext:
    project_id = PROJECT_ID
    database_id = "(default)"
    application_version = "0.3.0"
    recovery_bucket = BUCKET

    def __init__(self):
        self.database_ids = {"(default)"}

    def require_asset_generation_migration(self, database_id):
        assert database_id == "(default)"
        return {"migration_id": "AST-001", "state": "complete"}

    def database(self, database_id=None):
        if database_id not in {None, "(default)"}:
            raise AssertionError("restore preflight must list databases")
        return {"type": "DATASTORE_MODE", "locationId": "nam5"}

    def datastore_client(self, database_id):
        assert database_id == "(default)"
        return SimpleNamespace(get_multi=lambda keys: [])

    def json_command(self, arguments):
        if arguments[:3] == ["firestore", "databases", "list"]:
            return [
                {
                    "name": f"projects/{PROJECT_ID}/databases/{database_id}",
                    "databaseId": database_id,
                }
                for database_id in sorted(self.database_ids)
            ]
        if arguments[:3] == ["tasks", "queues", "describe"]:
            if arguments[3] == "lagniappe-tasks":
                return {"state": "RUNNING"}
            raise ProviderNotFound("absent")
        if arguments[:3] == ["scheduler", "jobs", "describe"]:
            return {"state": "PAUSED"}
        if arguments[:3] == ["app", "services", "describe"]:
            return {"id": "default"}
        if arguments[:3] == ["app", "versions", "list"]:
            return [{"id": "current"}]
        if arguments[:3] == ["firestore", "indexes", "composite"]:
            return []
        raise AssertionError(arguments)


def test_restore_normalizes_persisted_keys_before_cache_rebuild():
    source_key = Key(
        "instances",
        "linked-page",
        project=PROJECT_ID,
        database="source-db",
    )
    target_key = Key(
        "instances",
        "restored-page",
        project=PROJECT_ID,
        database="target-db",
    )
    embedded = Entity(key=source_key)
    embedded["value"] = "embedded"
    row = _entity(
        target_key,
        type="page",
        parent=source_key,
        related=[source_key],
        embedded=embedded,
        submission=json.dumps(
            {
                "link": {
                    "id": encode_urlsafe_key(source_key),
                    "hash": "linkedpage01",
                    "name": "Linked page",
                },
                "ordinary_field": {"id": "input-ab12", "name": "Input"},
            }
        ),
    )
    rows = {
        ("", "__namespace__"): [
            _entity(Key("__namespace__", 1, project=PROJECT_ID), value=1)
        ],
        ("", "__kind__"): [
            _entity(Key("__kind__", "instances", project=PROJECT_ID), value="instances")
        ],
        ("", "instances"): [row],
    }

    class RestoreClient(_ScanClient):
        def __init__(self, values):
            super().__init__(values)
            self.writes = []

        def put_multi(self, values):
            self.writes.extend(values)

        def delete_multi(self, _keys):
            raise AssertionError("durable restore fixture should not delete records")

    client = RestoreClient(rows)
    counts = restore_module.normalize_restored_database(
        client,
        project_id=PROJECT_ID,
        source_database_id="source-db",
        target_database_id="target-db",
    )
    assert counts == {
        "entities_scanned": 1,
        "entities_written": 1,
        "native_keys": 3,
        "serialized_ids": 1,
        "deferred_records_deleted": 0,
        "deferred_references_cleared": 0,
    }
    assert row["parent"].database == "target-db"
    assert row["related"][0].database == "target-db"
    assert row["embedded"].key.database == "target-db"
    submission = json.loads(row["submission"])
    rebound = decode_urlsafe_key(submission["link"]["id"])
    assert rebound.database == "target-db"
    assert submission["ordinary_field"]["id"] == "input-ab12"

    repeated = restore_module.normalize_restored_database(
        client,
        project_id=PROJECT_ID,
        source_database_id="source-db",
        target_database_id="target-db",
    )
    assert repeated["entities_written"] == 0
    assert repeated["native_keys"] == 0
    assert repeated["serialized_ids"] == 0


def test_restore_discards_deferred_execution_state():
    def target_key(kind, name):
        return Key(kind, name, project=PROJECT_ID, database="target-db")

    page = _entity(
        target_key("instances", "page"),
        type="page",
        deferred_job=json.dumps({"key": "stale-job"}),
    )
    report = _entity(
        target_key("activity", "report"),
        type="report",
        process=json.dumps(
            {
                "report": {
                    "status": "running",
                    "deferred-job": {"key": "stale-job"},
                }
            }
        ),
    )
    job = _entity(target_key("jobs", "job"), type="job", status="running")
    lock = _entity(target_key("job_locks", "lock"), type="job_lock")
    control = _entity(target_key("site", "deferred-jobs-control"), active_jobs=1)
    rows = {
        ("", "__namespace__"): [
            _entity(Key("__namespace__", 1, project=PROJECT_ID), value=1)
        ],
        ("", "__kind__"): [
            _entity(Key("__kind__", kind, project=PROJECT_ID), value=kind)
            for kind in ("activity", "instances", "job_locks", "jobs", "site")
        ],
        ("", "activity"): [report],
        ("", "instances"): [page],
        ("", "job_locks"): [lock],
        ("", "jobs"): [job],
        ("", "site"): [control],
    }

    class RestoreClient(_ScanClient):
        def __init__(self, values):
            super().__init__(values)
            self.writes = []
            self.deleted = []

        def put_multi(self, values):
            self.writes.extend(values)

        def delete_multi(self, keys):
            self.deleted.extend(keys)
            deleted = set(keys)
            for row_key, values in self.rows.items():
                if row_key[1] not in {"__kind__", "__namespace__"}:
                    self.rows[row_key] = [row for row in values if row.key not in deleted]

    client = RestoreClient(rows)
    counts = restore_module.normalize_restored_database(
        client,
        project_id=PROJECT_ID,
        source_database_id="target-db",
        target_database_id="target-db",
        kind_prefix="",
    )
    assert counts["deferred_records_deleted"] == 3
    assert counts["deferred_references_cleared"] == 2
    assert counts["native_keys"] == 0
    assert {key.kind for key in client.deleted} == {"job_locks", "jobs", "site"}
    assert "deferred_job" not in page
    assert "deferred-job" not in json.loads(report["process"])["report"]

    repeated = restore_module.normalize_restored_database(
        client,
        project_id=PROJECT_ID,
        source_database_id="target-db",
        target_database_id="target-db",
        kind_prefix="",
    )
    assert repeated["deferred_records_deleted"] == 0
    assert repeated["deferred_references_cleared"] == 0
    assert repeated["entities_written"] == 0


def test_in_place_restore_rejects_legacy_named_database_checkpoint(tmp_path):
    for complete in (False, True):
        checkpoint = LifecycleCheckpoint(
            PROJECT_ID,
            ["restore", BACKUP_ID],
            state_root=tmp_path / f"legacy-restore-state-{complete}",
        )
        checkpoint.start(
            "legacy-restore",
            backup_id=BACKUP_ID,
            plan={
                "restore_id": "legacy-restore",
                "backup_id": BACKUP_ID,
                "project_id": PROJECT_ID,
                "application_version": "0.3.0",
                "old_database": "(default)",
                "target_database": "lag-restore-legacy",
            },
        )
        if complete:
            checkpoint.finish()
        context = SimpleNamespace(
            project_id=PROJECT_ID,
            application_version="0.3.0",
        )

        with pytest.raises(DataLifecycleError, match="Legacy named-database"):
            restore_module.restore_backup(
                BACKUP_ID,
                context=context,
                checkpoint=checkpoint,
                confirmation=lambda _prompt: pytest.fail(
                    "legacy checkpoints must fail before confirmation"
                ),
            )


def test_restore_dry_run_is_deterministic_and_read_only(monkeypatch, capsys):
    monkeypatch.setattr(restore_in_place, "load_backup", lambda *_args: (_manifest(), object()))
    monkeypatch.setattr(
        restore_in_place,
        "_load_catalog",
        lambda *_args: {"entities": [], "entity_count": 0},
    )
    monkeypatch.setenv("FLASK_ENV", "production")
    from config import SETTINGS

    monkeypatch.setitem(SETTINGS.APP, "RESOURCE_REGION", "us-central1")
    monkeypatch.setitem(SETTINGS.APP, "TASK_QUEUE_NAME", "lagniappe-tasks")
    monkeypatch.setitem(SETTINGS.APP, "REDIS_HOST", "127.0.0.1")
    monkeypatch.setitem(SETTINGS.APP, "REDIS_PORT", 6379)
    monkeypatch.setitem(SETTINGS.APP, "REDIS_PASSWORD", "configured")
    monkeypatch.setitem(SETTINGS.APP, "APP_URL", "https://example.test")
    account = f"runtime@{PROJECT_ID}.iam.gserviceaccount.com"
    monkeypatch.setitem(SETTINGS.APP, "RUNTIME_SERVICE_ACCOUNT_EMAIL", account)
    monkeypatch.setitem(SETTINGS.APP, "INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL", account)
    monkeypatch.setitem(SETTINGS.APP, "ADMIN_EMAIL", "owner@example.test")
    first = restore_module.restore_plan(BACKUP_ID, context=_RestoreContext())
    second = restore_module.restore_plan(BACKUP_ID, context=_RestoreContext())
    assert first == second
    assert first["target_database"] == "(default)"
    assert first["safety_database"].startswith("lag-safety-")
    assert first["queue"] == "lagniappe-tasks"
    assert first["provider_observations"]["reconciler_state"] == "PAUSED"
    assert "target_queue" not in first
    assert any("purge the configured" in step for step in first["sequence"])

    occupied = _RestoreContext()
    occupied.database_ids.add(first["safety_database"])
    with pytest.raises(DataLifecycleError, match="safety database already exists"):
        restore_module.restore_plan(BACKUP_ID, context=occupied)

    result = restore_module.restore_backup(
        BACKUP_ID,
        dry_run=True,
        context=_RestoreContext(),
    )
    assert result == first
    assert (
        "Dry run complete. No provider or application resources were changed."
        in (dry_run_output := capsys.readouterr().out)
    )
    assert "Restore plan" in dry_run_output
    assert "Proposed recovery sequence" in dry_run_output


def test_target_validation_requires_owner_and_reserved_models():
    class Query:
        def __init__(self, rows):
            self.rows = rows

        def add_filter(self, *, filter):
            self.rows = [
                row
                for row in self.rows
                if row.get(filter.property_name) == filter.value
            ]
            return self

        def fetch(self, *, limit):
            return self.rows[:limit]

    class Client:
        def __init__(self, values):
            self.values = values

        def query(self, *, kind):
            return Query(self.values.get(kind, []))

    rows = {
        "models": [
            {"reserved": True, "type": "form"},
            {"reserved": True, "type": "users"},
        ],
        "users": [
            {"owner": True, "email": "owner@example.com"},
            {"owner": False, "email": "person@example.com"},
        ],
    }
    result = restore_module.validate_restored_database(
        Client(rows), owner_email="OWNER@example.com"
    )
    assert result["reserved_models"] == 2
    assert result["owners"] == 1
    with pytest.raises(DataLifecycleError, match="site owner"):
        restore_module.validate_restored_database(
            Client({**rows, "users": []}), owner_email="owner@example.com"
        )


@pytest.fixture
def in_place_restore(monkeypatch, tmp_path):
    """Run restore orchestration against local journals and simulated providers."""
    plan = {
        "restore_id": "restore-id",
        "backup_id": BACKUP_ID,
        "project_id": PROJECT_ID,
        "application_version": "0.3.0",
        "consistency": "point-in-time",
        "old_database": "(default)",
        "target_database": "(default)",
        "safety_database": "lag-safety-test",
        "backup_source_database": "(default)",
        "queue": "lagniappe-tasks",
        "queue_location": "us-central1",
        "reconciler": "lagniappe-deferred-jobs-reconciler",
        "maintenance_version": "maintenance",
        "runtime_service_account": f"runtime@{PROJECT_ID}.iam.gserviceaccount.com",
        "original_traffic": {"current": 1.0},
        "traffic_split_by": "random",
        "export_output_prefix": "gs://recovery-demo1/export/output-prefix",
        "assets_uri": "gs://recovery-demo1/assets.json",
        "kind_prefix": "",
        "owner_email": "owner@example.com",
        "app_url": "https://example.test",
        "merge": {
            "snapshot_entities": 4,
            "overwritten": 3,
            "restored_missing": 1,
            "live_only": "preserved",
        },
        "provider_observations": {
            "queue_state": "RUNNING",
            "reconciler_state": "ENABLED",
        },
        "sequence": [],
    }

    class Context:
        project_id = PROJECT_ID
        database_id = "(default)"
        recovery_bucket = BUCKET
        application_version = "0.3.0"
        create_scheduled_uncomplete_task = ProviderContext.create_scheduled_uncomplete_task

        def __init__(self):
            self.calls = []
            self.versions = {"current"}
            self.bucket = _Bucket()
            self.cache_failure = False
            self.tasks = {}
            self.database = _ScanClient({})

        def version_exists(self, version):
            return version in self.versions

        def deploy_maintenance_version(self, version, account):
            self.calls.append(("deploy-maintenance", version, account))
            self.versions.add(version)

        def pause_scheduler(self, job, location):
            self.calls.append(("pause-scheduler", job, location))

        def resume_scheduler(self, job, location):
            self.calls.append(("resume-scheduler", job, location))

        def pause_queue(self, queue, location):
            self.calls.append(("pause-queue", queue, location))

        def resume_queue(self, queue, location):
            self.calls.append(("resume-queue", queue, location))

        def set_traffic(self, allocations, *, split_by):
            self.calls.append(("traffic", allocations, split_by))

        def wait_for_no_inflight_tasks(self, queue, location):
            self.calls.append(("settled", queue, location))

        def sleep(self, seconds):
            self.calls.append(("sleep", seconds))

        def list_queue_tasks(self, _queue, _location):
            return []

        def purge_queue(self, queue, location):
            self.calls.append(("purge", queue, location))
            self.tasks.clear()

        def wait_for_empty_queue(self, queue, location):
            self.calls.append(("empty", queue, location))
            if self.tasks:
                raise ProviderTimeout("Paused queue still contains tasks")

        def start_clone(self, database, *, snapshot_time):
            self.calls.append(("clone", database, snapshot_time))
            return "clone-operation", {}

        def start_import(self, uri, database):
            self.calls.append(("import", uri, database))
            return "import-operation", {}

        def wait_for_operation(self, operation, *, database_id):
            self.calls.append(("wait", operation, database_id))

        def datastore_client(self, database):
            self.calls.append(("client", database))
            return self.database

        def invalidate_cache(self):
            self.calls.append(("invalidate-cache",))
            if self.cache_failure:
                raise OSError("cache unavailable")

        def disable_database_delete_protection(self, database):
            self.calls.append(("unprotect", database))

        def delete_database(self, database):
            self.calls.append(("delete", database))

        def upload_json_create_only(self, object_name, payload):
            blob = self.bucket.blob(object_name)
            blob.upload_from_string(json.dumps(payload), if_generation_match=0)
            return blob

        def upload_json_replace(self, object_name, payload):
            blob = self.bucket.blob(object_name)
            blob.payload = json.dumps(payload).encode()
            blob.generation += 1
            return blob

        def load_json_object(self, object_name):
            blob = self.bucket.blob(object_name)
            return json.loads(blob.download_as_text()), blob

        def list_objects(self, prefix):
            return self.bucket.list_blobs(prefix)

    context = Context()
    monkeypatch.setattr(restore_in_place, "restore_plan", lambda *_args, **_kwargs: plan)
    monkeypatch.setattr(
        restore_in_place,
        "_safety_snapshot_time",
        lambda _context: datetime(2026, 8, 24, 12, tzinfo=UTC),
    )
    monkeypatch.setattr(
        restore_in_place,
        "_publish_safety_assets",
        lambda *_args: {"object_name": "safety-assets.json", "asset_count": 0},
    )
    monkeypatch.setattr(
        restore_in_place,
        "restore_generation_bound_assets",
        lambda *_args: {"assets": 2, "owners": 1},
    )
    monkeypatch.setattr(
        restore_in_place,
        "normalize_restored_database",
        lambda *_args, **_kwargs: {"entities_scanned": 4},
    )
    def validate(*_args, **_kwargs):
        context.calls.append(("validate",))
        return {"owners": 1, "reserved_models": 2}

    monkeypatch.setattr(restore_in_place, "validate_restored_database", validate)
    checkpoint = LifecycleCheckpoint(
        PROJECT_ID, ["restore", BACKUP_ID], state_root=tmp_path / "restore-state"
    )
    return plan, context, checkpoint


@pytest.mark.parametrize("cache_failure", [False, True], ids=["success", "cache-retry"])
def test_in_place_restore_is_confirmed_resumable_and_has_no_rollback(
    monkeypatch, tmp_path, capsys, cache_failure, in_place_restore
):
    """The released restore is resumable and has no automatic rollback path."""
    plan, context, checkpoint = in_place_restore
    context.cache_failure = cache_failure

    def reconcile(*_args, **_kwargs):
        context.calls.append(("reconcile-tasks",))
        return {"queued": 1, "backfilled": 0}

    monkeypatch.setattr(restore_in_place, "reconcile_scheduled_uncomplete_tasks", reconcile)
    with pytest.raises(DataLifecycleError, match="confirmation"):
        restore_module.restore_backup(
            BACKUP_ID,
            context=context,
            checkpoint=checkpoint,
            confirmation=lambda _prompt: "no",
        )
    assert context.calls == []

    confirmation_prompts = []
    if cache_failure:
        with pytest.raises(OSError, match="cache unavailable"):
            restore_module.restore_backup(
                BACKUP_ID,
                context=context,
                checkpoint=checkpoint,
                confirmation=lambda prompt: confirmation_prompts.append(prompt) or "RESTORE",
            )
        state = checkpoint.load()
        assert state["target_validated"] is True
        assert not state.get("cache_invalidated")
        assert not state.get("scheduled_tasks_reconciled")
        assert not state.get("traffic_restored")
        assert not state.get("queue_resumed")
        assert ("reconcile-tasks",) not in context.calls
        assert ("traffic", plan["original_traffic"], "random") not in context.calls
        assert ("resume-queue", "lagniappe-tasks", "us-central1") not in context.calls
        assert ("delete", "lag-safety-test") not in context.calls
        assert confirmation_prompts == ["? Confirm restore [Type RESTORE to continue] "]
        confirmation_prompts.clear()
        context.cache_failure = False

    restored = restore_module.restore_backup(
        BACKUP_ID,
        context=context,
        checkpoint=checkpoint,
        confirmation=lambda prompt: confirmation_prompts.append(prompt) or "RESTORE",
    )
    assert restored == plan
    assert confirmation_prompts == ["? Confirm restore [Type RESTORE to continue] "]
    assert "Deploying the restore maintenance version" in capsys.readouterr().out
    assert checkpoint.load()["status"] == "complete"
    assert ("import", plan["export_output_prefix"], "(default)") in context.calls
    assert ("resume-queue", "lagniappe-tasks", "us-central1") in context.calls
    assert ("invalidate-cache",) in context.calls
    assert (
        context.calls.index(("validate",))
        < context.calls.index(("invalidate-cache",))
        < context.calls.index(("reconcile-tasks",))
        < context.calls.index(("traffic", plan["original_traffic"], "random"))
        < context.calls.index(("resume-queue", "lagniappe-tasks", "us-central1"))
    )
    assert ("delete", "lag-safety-test") in context.calls
    assert context.calls.count(("validate",)) == 1
    assert context.calls.count(("import", plan["export_output_prefix"], "(default)")) == 1
    assert not hasattr(restore_module, "rollback_restore")
    assert "rollback_restore" not in restore_module.__all__

    calls = list(context.calls)
    assert restore_module.restore_backup(
        BACKUP_ID,
        context=context,
        checkpoint=checkpoint,
        confirmation=lambda _prompt: (_ for _ in ()).throw(AssertionError()),
    ) == plan
    assert context.calls == calls

    recovered_checkpoint = LifecycleCheckpoint(
        PROJECT_ID,
        ["restore", BACKUP_ID],
        state_root=tmp_path / "recovered-restore-state",
    )
    monkeypatch.setattr(
        restore_in_place,
        "LifecycleCheckpoint",
        lambda *_args, **_kwargs: recovered_checkpoint,
    )
    assert restore_module.restore_backup(
        BACKUP_ID,
        context=context,
        confirmation=lambda _prompt: (_ for _ in ()).throw(AssertionError()),
    ) == plan
    assert recovered_checkpoint.load()["status"] == "complete"
    assert context.calls == calls


def test_restore_retries_unverified_purge_before_selecting_safety_point(
    monkeypatch, in_place_restore
):
    plan, context, checkpoint = in_place_restore
    options = {"context": context, "checkpoint": checkpoint, "confirmation": lambda _: "RESTORE"}
    purge = context.purge_queue

    def delayed_purge(queue, location):
        purge(queue, location)
        context.tasks["old"] = "still pending"

    with monkeypatch.context() as patch:
        patch.setattr(context, "purge_queue", delayed_purge)
        with pytest.raises(ProviderTimeout):
            restore_module.restore_backup(BACKUP_ID, **options)
    state = checkpoint.load()
    assert state["queue_purged"] is True
    assert not state.get("queue_purge_verified")
    assert not state.get("safety_snapshot_time")

    context.tasks.clear()
    with monkeypatch.context() as patch:
        def interrupt_before_snapshot(_context):
            raise OSError("No safety point yet")

        patch.setattr(restore_in_place, "_safety_snapshot_time", interrupt_before_snapshot)
        with pytest.raises(OSError, match="No safety point yet"):
            restore_module.restore_backup(BACKUP_ID, **options)
    assert checkpoint.load()["queue_purge_verified"] is True
    journal = restore_in_place._remote_restore_for_backup(context, BACKUP_ID)
    assert journal["state"]["queue_purge_verified"] is True
    assert not journal["state"].get("safety_snapshot_time")

    assert restore_module.restore_backup(BACKUP_ID, **options) == plan
    assert context.calls.count(("purge", plan["queue"], plan["queue_location"])) == 1
    assert context.calls.count(("empty", plan["queue"], plan["queue_location"])) == 2


@pytest.mark.parametrize("resume_from", ["local", "remote", "older-journal"])
def test_restore_resume_preserves_recreated_tasks(
    monkeypatch, tmp_path, in_place_restore, resume_from
):
    from google.api_core.exceptions import AlreadyExists
    from google.cloud.tasks_v2 import CloudTasksClient

    plan, context, checkpoint = in_place_restore
    task = _entity(
        Key("instances", "scheduled", project=PROJECT_ID),
        type="task",
        completed=True,
        schedule={"frequency": "weekly"},
        scheduled_uncomplete_token="token",
        scheduled_uncomplete_at=datetime(2026, 8, 24, 12, tzinfo=UTC),
    )
    context.database = _ScanClient({("", "instances"): [task]})

    def create_task(*, request):
        delivery = request["task"]
        if delivery["name"] in context.tasks:
            raise AlreadyExists("Delivery already scheduled")
        context.tasks[delivery["name"]] = delivery
        # Simulate an interruption after acceptance but before the journal update.
        raise OSError("Lost task creation response")

    context.cloud_tasks_client = SimpleNamespace(
        queue_path=CloudTasksClient.queue_path,
        task_path=CloudTasksClient.task_path,
        create_task=create_task,
    )
    with pytest.raises(OSError, match="Lost task creation response"):
        restore_module.restore_backup(
            BACKUP_ID, context=context, checkpoint=checkpoint, confirmation=lambda _: "RESTORE"
        )
    assert len(context.tasks) == 1
    scheduled = dict(context.tasks)
    assert not checkpoint.load().get("scheduled_tasks_reconciled")

    if resume_from != "local":
        if resume_from == "older-journal":
            journal = restore_in_place._remote_restore_for_backup(context, BACKUP_ID)
            journal["state"].pop("queue_purge_verified", None)
            name = next(name for name in context.bucket.blobs if name.endswith("/journal.json"))
            context.upload_json_replace(name, journal)
        checkpoint = LifecycleCheckpoint(
            PROJECT_ID, ["restore", BACKUP_ID], state_root=tmp_path / "fresh-checkout"
        )
        monkeypatch.setattr(restore_in_place, "LifecycleCheckpoint", lambda *_a, **_kw: checkpoint)

    restore_module.restore_backup(
        BACKUP_ID, context=context, confirmation=lambda _: "RESTORE",
        checkpoint=checkpoint if resume_from == "local" else None,
    )
    assert context.tasks == scheduled
    assert context.calls.count(("purge", plan["queue"], plan["queue_location"])) == 1
    assert context.calls.count(("empty", plan["queue"], plan["queue_location"])) == 1
    assert ("traffic", plan["original_traffic"], "random") in context.calls
    assert ("resume-queue", plan["queue"], plan["queue_location"]) in context.calls
    assert ("resume-scheduler", plan["reconciler"], plan["queue_location"]) in context.calls
    assert checkpoint.load()["status"] == "complete"


def test_lifecycle_cli_routes_nested_commands_and_read_only_boundaries():
    from installer.__main__ import _local_only, _parser, _read_only

    parser = _parser()
    backup_list = parser.parse_args(["backup", "list"])
    archive_validate = parser.parse_args(["archive", "validate", "bundle.zip"])
    restore_dry = parser.parse_args(["restore", BACKUP_ID, "--dry-run"])
    backup_create = parser.parse_args(["backup", "create"])
    backup_prepare = parser.parse_args(["backup", "prepare", "automatic-id"])
    assert _read_only(backup_list)
    assert _read_only(archive_validate) and _local_only(archive_validate)
    assert _read_only(restore_dry)
    assert not _read_only(backup_create)
    assert not _read_only(backup_prepare)
    assert backup_prepare.backup_id == "automatic-id"
