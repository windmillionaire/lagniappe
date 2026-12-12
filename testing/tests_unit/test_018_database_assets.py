from concurrent.futures import ThreadPoolExecutor
import datetime
from io import BytesIO
from threading import Event
from types import SimpleNamespace

import pytest

from config import storage as storage_contract
from config.storage import (
    configure_recovery_bucket,
    recovery_bucket_name,
    storage_bucket_names,
)
from lagniappe.core import exceptions
from lagniappe.core.tools.site import images as site_image
from lagniappe.core.tools.database import assets
from lagniappe.core.tools.database import core
from lagniappe.core.tools.database import site as site_database
from lagniappe.core.definitions import (
    FILE_CONSUMER_CAPABILITIES,
    FileConsumer,
    FileConsumerLimitError,
    enforce_file_consumer,
    known_file_size,
)

_DATA_SERVICES_INITIALIZE = core.DataServices.initialize


@pytest.mark.unit
def test_text_reads_and_version_copies_use_recorded_generation(monkeypatch):
    from lagniappe.core.definitions.asset import HTMLAsset

    calls = []
    class Blob:
        def download_as_text(self, **kwargs):
            calls.append(("download", kwargs))
            return "<p>Recorded version</p>"

        def exists(self):
            return True

    class Bucket:
        def blob(self, path, **kwargs):
            calls.append(("blob", path, kwargs))
            return Blob()

        def copy_blob(self, source, destination, path, **kwargs):
            calls.append(("copy", path, kwargs))
            return "copied"

    monkeypatch.setattr(assets, "DATA", SimpleNamespace(bucket=lambda visibility: Bucket()))
    asset = HTMLAsset({"path": "old.html", "generation": "123"})
    assert asset.get() == "<p>Recorded version</p>"
    assert calls == [("blob", "old.html", {"generation": 123}), ("download", {"encoding": "utf-8-sig"})]
    calls.clear()
    assert assets.copy_file("old.html", "private", "named.html", "private", source_generation="123") == "copied"
    assert calls == [("blob", "old.html", {"generation": 123}), ("copy", "named.html", {"source_generation": 123})]
    calls.clear()
    assert assets.get_text("legacy.html", "private") == "<p>Recorded version</p>"
    assert calls[0] == ("blob", "legacy.html", {})


@pytest.mark.unit
def test_download_file_passes_optional_byte_range(monkeypatch):
    calls = []

    class Blob:
        def download_as_bytes(self, **kwargs):
            calls.append(kwargs)
            return b"chunk"

    class Bucket:
        def blob(self, path):
            calls.append({"path": path})
            return Blob()

    monkeypatch.setattr(
        assets,
        "DATA",
        SimpleNamespace(bucket=lambda visibility: Bucket()),
    )

    assert (
        assets.download_file("files/source.pdf", "private", start=10, end=19)
        == b"chunk"
    )
    assert calls == [
        {"path": "files/source.pdf"},
        {"start": 10, "end": 19},
    ]


@pytest.mark.unit
def test_file_size_reloads_blob_metadata(monkeypatch):
    calls = []

    class Blob:
        size = None

        def reload(self):
            calls.append("reload")
            self.size = 4096

    class Bucket:
        def blob(self, path, **options):
            calls.append({"path": path, **options})
            return Blob()

    monkeypatch.setattr(
        assets,
        "DATA",
        SimpleNamespace(bucket=lambda visibility: Bucket()),
    )

    assert assets.file_size("files/source.pdf", "private") == 4096
    assert calls == [{"path": "files/source.pdf"}, "reload"]
    calls.clear()
    assert assets.file_size("files/source.pdf", "private", generation="17") == 4096
    assert calls == [{"path": "files/source.pdf", "generation": 17}, "reload"]


@pytest.mark.unit
def test_missing_binary_generation_does_not_fall_back_to_latest(monkeypatch):
    from lagniappe.core.definitions.asset import ImageAsset

    def blob(path, *, generation=None):
        assert path == "image.jpeg"
        assert generation == 7

        def missing():
            raise assets.google_exceptions.NotFound("generation deleted")

        return SimpleNamespace(download_as_bytes=missing)

    monkeypatch.setattr(
        assets, "DATA", SimpleNamespace(bucket=lambda _: SimpleNamespace(blob=blob))
    )
    image = ImageAsset({"path": "image.jpeg", "generation": "7"}, name="image")
    assert image.get() is None


@pytest.mark.unit
def test_missing_blob_download_and_size_return_none(monkeypatch):
    calls = []

    class Blob:
        def download_as_bytes(self, **kwargs):
            calls.append(("download", kwargs))
            raise assets.google_exceptions.NotFound("missing")

        def reload(self):
            calls.append(("reload",))
            raise assets.google_exceptions.NotFound("missing")

    class Bucket:
        def blob(self, path):
            calls.append(("blob", path))
            return Blob()

    monkeypatch.setattr(
        assets,
        "DATA",
        SimpleNamespace(bucket=lambda visibility: Bucket()),
    )

    assert assets.download_file("missing.jpeg", "private") is None
    assert assets.file_size("missing.jpeg", "private") is None
    assert calls == [
        ("blob", "missing.jpeg"),
        ("download", {}),
        ("blob", "missing.jpeg"),
        ("reload",),
    ]


@pytest.mark.unit
def test_delete_file_ignores_missing_blob(monkeypatch):
    calls = []

    class Blob:
        def delete(self):
            calls.append("delete")
            raise assets.google_exceptions.NotFound("missing")

    class Bucket:
        def blob(self, path):
            calls.append(("blob", path))
            return Blob()

    monkeypatch.setattr(
        assets,
        "DATA",
        SimpleNamespace(bucket=lambda visibility: Bucket()),
    )

    assets.delete_file("missing.jpeg", "private")
    assert calls == [("blob", "missing.jpeg"), "delete"]


@pytest.mark.unit
def test_save_file_returns_uploaded_blob_metadata_without_extra_reload(monkeypatch):
    calls = []

    class Blob:
        size = None

        def upload_from_file(self, file, content_type=None):
            data = file.read()
            calls.append(("upload", data, content_type))
            self.size = 2048

        def reload(self):
            raise AssertionError("save_file must not issue an extra reload after upload")

    class Bucket:
        def __init__(self):
            self.blob_instance = Blob()

        def blob(self, path):
            calls.append(("blob", path))
            return self.blob_instance

    bucket = Bucket()
    monkeypatch.setattr(
        assets,
        "DATA",
        SimpleNamespace(bucket=lambda visibility: bucket),
    )
    upload = SimpleNamespace(
        seek=lambda position: calls.append(("seek", position)),
        read=lambda: b"hello",
    )

    blob = assets.save_file(upload, "files/source.pdf", "application/pdf", "private")

    assert blob is bucket.blob_instance
    assert blob.size == 2048
    assert calls == [
        ("blob", "files/source.pdf"),
        ("seek", 0),
        ("upload", b"hello", "application/pdf"),
    ]


@pytest.mark.unit
def test_save_file_preserves_direct_upload_source_when_requested(monkeypatch):
    captured = {}
    copied = object()

    def copy_upload(upload, path, visibility, content_type, *, delete_source):
        captured.update(
            {
                "upload": upload,
                "path": path,
                "visibility": visibility,
                "content_type": content_type,
                "delete_source": delete_source,
            }
        )
        return copied

    monkeypatch.setattr(assets, "copy_direct_upload_file", copy_upload)
    upload = SimpleNamespace(
        lagniappe_direct_upload=True,
        lagniappe_preserve_source=True,
    )

    assert (
        assets.save_file(upload, "files/source.pdf", "application/pdf", "private")
        is copied
    )
    assert captured == {
        "upload": upload,
        "path": "files/source.pdf",
        "visibility": "private",
        "content_type": "application/pdf",
        "delete_source": False,
    }


@pytest.mark.unit
def test_direct_upload_file_read_sample_uses_bounded_range():
    calls = []

    class Blob:
        size = 1024 * 1024

        def download_as_bytes(self, **kwargs):
            calls.append(kwargs)
            return b"sample"

    upload = assets.DirectUploadFile(
        {},
        {
            "path": "tmp/uploads/upload-id/large-video.mp4",
            "filename": "large-video.mp4",
            "content_type": "application/octet-stream",
        },
        Blob(),
    )

    assert upload.read_sample(100_000) == b"sample"
    assert calls == [{"start": 0, "end": 8191}]


@pytest.mark.unit
def test_file_consumer_limits_use_metadata_before_reading():
    limit = FILE_CONSUMER_CAPABILITIES[FileConsumer.AI_INLINE].max_bytes

    class Oversized:
        size = limit + 1
        filename = "oversized.pdf"

        def read(self):
            raise AssertionError("size rejection must happen before content is read")

    with pytest.raises(
        FileConsumerLimitError,
        match=r"oversized\.pdf is too large.*Maximum size is 30 MB",
    ) as error:
        enforce_file_consumer(
            Oversized(),
            FileConsumer.AI_INLINE,
            filename="oversized.pdf",
        )

    assert error.value.size == limit + 1
    assert error.value.max_bytes == limit
    assert FILE_CONSUMER_CAPABILITIES[FileConsumer.AI_REPORT].max_bytes is None
    assert (
        enforce_file_consumer(
            Oversized(),
            FileConsumer.AI_REPORT,
            filename="oversized.pdf",
        )
        == limit + 1
    )

    stream = SimpleNamespace(
        content_length=0,
        stream=BytesIO(b"known without a read"),
    )
    stream.stream.seek(4)
    assert known_file_size(stream) == len(b"known without a read")
    assert stream.stream.tell() == 4


@pytest.mark.unit
def test_direct_upload_full_read_requires_named_bounded_consumer():
    downloads = []

    class Blob:
        size = 12

        def download_as_bytes(self, **kwargs):
            downloads.append(kwargs)
            return b"small upload"

    upload = assets.DirectUploadFile(
        {},
        {
            "path": "tmp/uploads/upload-id/small.pdf",
            "filename": "small.pdf",
            "content_type": "application/pdf",
        },
        Blob(),
    )

    with pytest.raises(FileConsumerLimitError, match="require a named file consumer"):
        upload.read()
    assert downloads == []

    enforce_file_consumer(upload, FileConsumer.AI_INLINE, filename=upload.filename)
    assert upload.read() == b"small upload"
    assert downloads == [{}]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("record", "payload", "expected"),
    [
        ({"content_type": "image/jpeg"}, {"content_type": "image/png"}, "image/png"),
        ({"content_type": "application/pdf"}, {}, "application/pdf"),
        ({"content_type": 17}, {}, "application/octet-stream"),
    ],
)
def test_direct_upload_exposes_a_string_content_type(record, payload, expected):
    upload = assets.DirectUploadFile(record, payload, None)
    assert upload.content_type == upload.lagniappe_content_type == expected


@pytest.mark.unit
def test_storage_cors_origins_include_configured_urls():
    config = SimpleNamespace(
        APP_URL="https://app.example.com/some/path",
        CUSTOM_DOMAIN="custom.example.com",
        BASE_URL="http://127.0.0.1:5050",
        local=True,
    )

    assert storage_contract.expected_storage_cors_origins(config) == [
        "http://127.0.0.1:5050",
        "https://app.example.com",
        "https://custom.example.com",
    ]


@pytest.mark.unit
def test_storage_bucket_names_match_runtime_contract():
    settings = {
        "GIBBERISH": "stable-secret",
        "PREFIX": "test-",
    }
    names = storage_bucket_names(settings)
    recovery = recovery_bucket_name(settings)

    assert set(names) == {"history", "private", "public"}
    assert all(name.startswith("test-") for name in names.values())
    assert all(len(name) == 37 for name in names.values())
    assert names["public"].startswith("test-public-")
    assert recovery.startswith("test-recovery-")
    assert len(recovery) == 37
    assert recovery not in names.values()


@pytest.mark.unit
def test_configure_recovery_bucket_removes_cors_and_is_idempotent():
    lifecycle = [{"action": {"type": "Delete"}, "condition": {"age": 365}}]

    class Bucket:
        storage_class = "NEARLINE"
        cors = [{"origin": ["https://runtime.example.test"]}]
        lifecycle_rules = lifecycle
        retention_period = 86400
        soft_delete_policy = SimpleNamespace(retention_duration_seconds=604800)
        iam_configuration = SimpleNamespace(uniform_bucket_level_access_enabled=False)
        patches = 0

        def patch(self):
            self.patches += 1

    bucket = Bucket()

    assert configure_recovery_bucket(bucket) is True
    assert bucket.storage_class == "STANDARD"
    assert bucket.cors == []
    assert bucket.iam_configuration.uniform_bucket_level_access_enabled is True
    assert bucket.lifecycle_rules is lifecycle
    assert bucket.retention_period == 86400
    assert bucket.soft_delete_policy.retention_duration_seconds == 604800
    assert bucket.patches == 1
    assert configure_recovery_bucket(bucket) is False
    assert bucket.patches == 1


@pytest.mark.unit
def test_expected_storage_cors_shape():
    config = SimpleNamespace(
        APP_URL="https://app.example.com",
        CUSTOM_DOMAIN=None,
        local=False,
    )

    assert storage_contract.expected_storage_cors(config) == [
        {
            "origin": ["https://app.example.com"],
            "method": ["GET", "HEAD", "POST", "PUT"],
            "responseHeader": [
                "Content-Type",
                "Content-Range",
                "Range",
                "X-Goog-Resumable",
                "X-Goog-Meta-*",
            ],
            "maxAgeSeconds": 3600,
        }
    ]


@pytest.mark.unit
def test_storage_cors_comparison_is_order_insensitive():
    left = [
        {
            "origin": ["https://b.example", "https://a.example"],
            "method": ["PUT", "GET"],
            "responseHeader": ["Range", "Content-Type"],
            "maxAgeSeconds": 3600,
        }
    ]
    right = [
        {
            "origin": ["https://a.example", "https://b.example"],
            "method": ["GET", "PUT"],
            "responseHeader": ["Content-Type", "Range"],
            "maxAgeSeconds": 3600,
        }
    ]

    assert storage_contract._normalized_cors(left) == storage_contract._normalized_cors(right)


@pytest.mark.unit
def test_configure_bucket_is_idempotent():
    config = SimpleNamespace(
        APP_URL="https://app.example.com",
        CUSTOM_DOMAIN=None,
        local=False,
    )
    expected = storage_contract.expected_storage_cors(config)

    class Bucket:
        storage_class = "STANDARD"
        versioning_enabled = True
        lifecycle_rules = [
            {
                "action": {"type": "Delete"},
                "condition": {"daysSinceNoncurrentTime": 98},
            },
            {"action": {"type": "Delete"}, "condition": {"age": 30, "matchesPrefix": ["tmp/uploads/"]}},
        ]
        cors = [
            {
                "origin": list(reversed(expected[0]["origin"])),
                "method": list(reversed(expected[0]["method"])),
                "responseHeader": list(reversed(expected[0]["responseHeader"])),
                "maxAgeSeconds": expected[0]["maxAgeSeconds"],
            }
        ]
        iam_configuration = SimpleNamespace(uniform_bucket_level_access_enabled=True)

        def patch(self):
            raise AssertionError("patch should not be called")

    assert storage_contract.configure_storage_bucket(Bucket(), config=config) is False


@pytest.mark.unit
def test_configure_bucket_repairs_cors_drift():
    config = SimpleNamespace(
        APP_URL="https://app.example.com",
        CUSTOM_DOMAIN=None,
        local=False,
    )
    patches = []

    class Bucket:
        storage_class = "STANDARD"
        versioning_enabled = True
        lifecycle_rules = [
            {
                "action": {"type": "Delete"},
                "condition": {"daysSinceNoncurrentTime": 98},
            }
        ]
        cors = []
        iam_configuration = SimpleNamespace(uniform_bucket_level_access_enabled=False)

        def patch(self):
            patches.append(
                {
                    "cors": self.cors,
                    "uniform": (
                        self.iam_configuration.uniform_bucket_level_access_enabled
                    ),
                }
            )

    bucket = Bucket()

    assert storage_contract.configure_storage_bucket(bucket, config=config) is True
    assert bucket.cors == storage_contract.expected_storage_cors(config)
    assert bucket.iam_configuration.uniform_bucket_level_access_enabled is True
    assert patches == [{"cors": bucket.cors, "uniform": True}]


@pytest.mark.unit
def test_configure_bucket_enables_versioning_and_reconciles_noncurrent_lifecycle():
    config = SimpleNamespace(
        APP_URL="https://app.example.com",
        CUSTOM_DOMAIN=None,
        local=False,
    )
    lifecycle = [
        {"action": {"type": "Delete"}, "condition": {"age": 365}},
        {
            "action": {"type": "Delete"},
            "condition": {"daysSinceNoncurrentTime": 7},
        },
        {
            "action": {"type": "Delete"},
            "condition": {
                "daysSinceNoncurrentTime": 30,
                "matchesPrefix": ["user-owned/"],
            },
        },
    ]
    patches = []

    class Bucket:
        storage_class = "NEARLINE"
        versioning_enabled = False
        cors = storage_contract.expected_storage_cors(config)
        lifecycle_rules = lifecycle
        retention_period = 86400
        soft_delete_policy = SimpleNamespace(retention_duration_seconds=604800)
        iam_configuration = SimpleNamespace(uniform_bucket_level_access_enabled=True)

        def patch(self):
            patches.append(self.storage_class)

    bucket = Bucket()

    assert storage_contract.configure_storage_bucket(bucket, config=config) is True
    assert bucket.storage_class == storage_contract.BUCKET_DEFAULT_STORAGE_CLASS
    assert bucket.versioning_enabled is True
    assert bucket.lifecycle_rules == [
        {"action": {"type": "Delete"}, "condition": {"age": 365}},
        {
            "action": {"type": "Delete"},
            "condition": {
                "daysSinceNoncurrentTime": 30,
                "matchesPrefix": ["user-owned/"],
            },
        },
        {
            "action": {"type": "Delete"},
            "condition": {"daysSinceNoncurrentTime": 98},
        },
        {"action": {"type": "Delete"}, "condition": {"age": 30, "matchesPrefix": ["tmp/uploads/"]}},
    ]
    assert bucket.retention_period == 86400
    assert bucket.soft_delete_policy.retention_duration_seconds == 604800
    assert patches == ["STANDARD"]


@pytest.mark.unit
def test_configure_bucket_retries_transient_patch_failure(monkeypatch):
    config = SimpleNamespace(
        APP_URL="https://app.example.com",
        CUSTOM_DOMAIN=None,
        local=False,
    )
    sleeps = []
    warnings = []
    patch_attempts = []
    monkeypatch.setattr(
        storage_contract.time,
        "sleep",
        lambda delay: sleeps.append(delay),
    )
    monkeypatch.setattr(
        storage_contract.LOGGER,
        "warning",
        lambda *args, **kwargs: warnings.append((args, kwargs)),
    )

    class Bucket:
        storage_class = "STANDARD"
        versioning_enabled = True
        lifecycle_rules = [
            {
                "action": {"type": "Delete"},
                "condition": {"daysSinceNoncurrentTime": 98},
            }
        ]
        cors = []
        iam_configuration = SimpleNamespace(uniform_bucket_level_access_enabled=True)

        def patch(self):
            patch_attempts.append(self.cors)
            if len(patch_attempts) == 1:
                raise core.exceptions.ServiceUnavailable(
                    "Cloud Storage temporarily unavailable"
                )

    bucket = Bucket()

    assert storage_contract.configure_storage_bucket(bucket, config=config) is True
    assert bucket.cors == storage_contract.expected_storage_cors(config)
    assert len(patch_attempts) == 2
    assert sleeps == [storage_contract.BUCKET_CONFIG_RETRY_DELAYS[0]]
    assert warnings[0][1]["exc_info"] is True


@pytest.mark.unit
def test_shared_storage_client_is_instrumented_before_first_use(monkeypatch):
    from lagniappe.core.tools import measurements

    data = core.DataServices()
    client = object()
    instrumenting, release = Event(), Event()
    monkeypatch.setattr(type(core.CONFIG), "google_credentials", property(lambda self: None))
    monkeypatch.setattr(core.CONFIG, "EXPERIMENTS_ENABLED", True)
    monkeypatch.setattr(core.CONFIG, "EXPERIMENTS_DIAGNOSTICS", "summary")
    monkeypatch.setattr(core.DataServices, "initialize", _DATA_SERVICES_INITIALIZE)
    monkeypatch.setattr(core.datastore, "Client", lambda **kwargs: object())
    monkeypatch.setattr(core.storage, "Client", lambda **kwargs: client)
    monkeypatch.setattr(measurements, "instrument_datastore", lambda client: None)

    def instrument_storage(_client):
        instrumenting.set()
        assert release.wait(5)

    monkeypatch.setattr(measurements, "instrument_storage", instrument_storage)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(lambda: data.storage)
        try:
            assert instrumenting.wait(5)
            concurrent = pool.submit(lambda: data.storage)
            # A previously published client would skip initialization entirely.
            with pytest.raises(TimeoutError):
                concurrent.result(timeout=0.1)
        finally:
            release.set()
        assert first.result() is concurrent.result() is client


@pytest.mark.unit
def test_data_services_initialize_uses_shared_adc(monkeypatch):
    # Keep this ADC-construction contract independent of the checkout's optional
    # SDK instrumentation, which has its own real-wrapper behavior tests.
    monkeypatch.setattr(core.CONFIG, "EXPERIMENTS_ENABLED", False)
    credentials = object()
    datastore_clients = []
    storage_clients = []
    monkeypatch.setattr(
        type(core.CONFIG),
        "google_credentials",
        property(lambda self: credentials),
    )
    monkeypatch.setattr(
        core.datastore,
        "Client",
        lambda **kwargs: datastore_clients.append(kwargs) or object(),
    )
    monkeypatch.setattr(
        core.storage,
        "Client",
        lambda **kwargs: storage_clients.append(kwargs) or object(),
    )
    monkeypatch.setattr(
        core.DataServices,
        "initialize",
        _DATA_SERVICES_INITIALIZE,
    )

    data = core.DataServices()
    data._datastore_client = None
    data._storage_client = None
    data.initialize()
    data.initialize()

    expected = {
        "project": core.CONFIG.GOOGLE_CLOUD_PROJECT,
        "credentials": credentials,
    }
    assert datastore_clients == [expected]
    assert storage_clients == [expected]


@pytest.mark.unit
def test_signed_url_uses_remote_iam_signing(monkeypatch):
    from lagniappe.core.tools.database import assets

    calls = []
    blob = SimpleNamespace(
        generate_signed_url=lambda **kwargs: (
            calls.append(kwargs) or "https://storage.example.test/signed"
        )
    )
    monkeypatch.setattr(
        assets.DATA,
        "_private_bucket",
        SimpleNamespace(blob=lambda path: blob),
    )
    monkeypatch.setattr(
        assets,
        "CONFIG",
        SimpleNamespace(
            google_credentials="adc",
            RUNTIME_SERVICE_ACCOUNT_EMAIL="runtime@project-1.iam.gserviceaccount.com",
            google_access_token=lambda: "fresh-token",
        ),
    )

    assert (
        assets.get_signed_url(
            "private/file.txt",
            expires_in=900,
            response_disposition="attachment",
            response_type="text/plain",
        )
        == "https://storage.example.test/signed"
    )
    assert calls == [
        {
            "version": "v4",
            "expiration": datetime.timedelta(seconds=900),
            "method": "GET",
            "credentials": "adc",
            "service_account_email": ("runtime@project-1.iam.gserviceaccount.com"),
            "access_token": "fresh-token",
            "response_disposition": "attachment",
            "response_type": "text/plain",
        }
    ]
    assets.get_signed_url("private/file.txt", generation=17)
    assert calls[1]["generation"] == "17"
    assert calls[1]["expiration"] == datetime.timedelta(hours=1)


@pytest.mark.unit
def test_runtime_storage_only_reads_setup_provisioned_buckets():
    bucket = SimpleNamespace(name="public-bucket")
    calls = []

    class Storage:
        def get_bucket(self, name):
            calls.append(("get", name))
            if name.endswith("missing"):
                raise core.exceptions.NotFound("missing")
            return bucket

        def create_bucket(self, name):
            raise AssertionError("runtime must not create buckets")

    data = core.DataServices()
    data._storage_client = Storage()
    data._public_bucket = None

    assert data._create_bucket("public-bucket") is bucket
    assert data.bucket("public") is bucket
    assert calls == [
        ("get", f"{core.PREFIX}public-bucket"),
        ("get", f"{core.PREFIX}{core.CONFIG.PUBLIC_BUCKET}"),
    ]

    with pytest.raises(RuntimeError, match="Rerun setup with the installer"):
        data._create_bucket("missing")


@pytest.mark.unit
def test_test_cleanup_deletes_objects_without_deleting_buckets():
    deleted = []

    class Blob:
        def __init__(self, name):
            self.name = name

        def delete(self):
            deleted.append(self.name)

    class Bucket:
        def __init__(self, name):
            self.name = name

        def list_blobs(self):
            return [Blob(f"{self.name}/one"), Blob(f"{self.name}/two")]

        def delete(self, **kwargs):
            raise AssertionError("test cleanup must preserve buckets")

    class Storage:
        def get_bucket(self, name):
            return Bucket(name)

    data = core.DataServices()
    data._datastore_client = object()
    data._storage_client = Storage()
    data._history_bucket = object()
    data._private_bucket = object()
    data._public_bucket = object()
    data.initialize = lambda: None

    data.delete_buckets()

    assert len(deleted) == 6
    assert all(name.startswith(core.PREFIX) for name in deleted)
    assert data._history_bucket is None
    assert data._private_bucket is None
    assert data._public_bucket is None


@pytest.mark.unit
def test_create_direct_upload_session_uses_private_tmp_object(monkeypatch):
    calls = []

    class Blob:
        def __init__(self, path):
            self.path = path

        def create_resumable_upload_session(self, **kwargs):
            calls.append({"path": self.path, **kwargs})
            return "https://storage.example/session"

    class Bucket:
        def blob(self, path):
            return Blob(path)

    monkeypatch.setattr(assets.uuid, "uuid4", lambda: SimpleNamespace(hex="abc123"))
    monkeypatch.setattr(assets, "DATA", SimpleNamespace(private_bucket=Bucket()))

    session = assets.create_direct_upload_session(
        "unsafe name.csv",
        content_type="text/csv",
        size="42",
        input_name="ingress-file",
        origin="https://app.example.com",
    )
    payload = assets.load_direct_upload_token(session["token"])

    assert session["session_url"] == "https://storage.example/session"
    assert session["chunk_size"] == assets.DIRECT_UPLOAD_CHUNK_SIZE
    assert payload == {
        "path": "tmp/uploads/abc123/unsafe_name.csv",
        "visibility": "private",
        "filename": "unsafe name.csv",
        "content_type": "text/csv",
        "size": 42,
        "input_name": "ingress-file",
    }
    assert calls == [
        {
            "path": "tmp/uploads/abc123/unsafe_name.csv",
            "content_type": "text/csv",
            "size": 42,
            "origin": "https://app.example.com",
            "if_generation_match": 0,
        }
    ]


@pytest.mark.unit
def test_verify_direct_upload_rejects_bad_token():
    with pytest.raises(assets.DirectUploadError, match="Invalid direct upload token"):
        assets.verify_direct_upload({"token": "not-valid"})


def _direct_upload_token(**overrides):
    payload = {
        "path": "tmp/uploads/upload-1/file.txt",
        "visibility": "private",
        "filename": "file.txt",
        "content_type": "text/plain",
        "size": 10,
        "input_name": "file-upload",
    }
    payload.update(overrides)
    return assets._direct_upload_serializer().dumps(payload)


@pytest.mark.unit
def test_direct_upload_token_expires():
    with pytest.raises(assets.DirectUploadError, match="token expired"):
        assets.load_direct_upload_token(_direct_upload_token(), max_age=-1)


@pytest.mark.unit
def test_verify_direct_upload_rejects_mismatched_size(monkeypatch):
    class Blob:
        size = 9
        content_type = "text/plain"
        generation = "7"

        def reload(self):
            pass

    class Bucket:
        def blob(self, path):
            return Blob()

    monkeypatch.setattr(assets, "DATA", SimpleNamespace(bucket=lambda name: Bucket()))

    with pytest.raises(assets.DirectUploadError, match="size mismatch"):
        assets.verify_direct_upload(
            {
                "token": _direct_upload_token(),
                "input_name": "file-upload",
                "path": "tmp/uploads/upload-1/file.txt",
                "generation": "7",
            }
        )


@pytest.mark.unit
def test_verify_direct_upload_rejects_mismatched_content_type(monkeypatch):
    class Blob:
        size = 10
        content_type = "image/png"
        generation = "7"

        def reload(self):
            pass

    class Bucket:
        def blob(self, path):
            return Blob()

    monkeypatch.setattr(assets, "DATA", SimpleNamespace(bucket=lambda name: Bucket()))

    with pytest.raises(assets.DirectUploadError, match="content type mismatch"):
        assets.verify_direct_upload(
            {
                "token": _direct_upload_token(),
                "input_name": "file-upload",
                "path": "tmp/uploads/upload-1/file.txt",
                "generation": "7",
            }
        )


@pytest.mark.unit
def test_verify_direct_upload_rejects_generation_mismatch(monkeypatch):
    class Blob:
        size = 10
        content_type = "text/plain"
        generation = "7"

        def reload(self):
            pass

    class Bucket:
        def blob(self, path):
            return Blob()

    monkeypatch.setattr(assets, "DATA", SimpleNamespace(bucket=lambda name: Bucket()))

    with pytest.raises(assets.DirectUploadError, match="generation mismatch"):
        assets.verify_direct_upload(
            {
                "token": _direct_upload_token(),
                "input_name": "file-upload",
                "path": "tmp/uploads/upload-1/file.txt",
                "generation": "8",
            }
        )


@pytest.mark.unit
def test_verified_direct_upload_pins_generation_for_later_cleanup(monkeypatch):
    calls = []

    class Blob:
        size = 10
        content_type = "text/plain"
        generation = "7"

        def reload(self):
            pass

        def delete(self, **options):
            calls.append(options)
            if int(options["if_generation_match"]) != int(self.generation):
                raise assets.google_exceptions.PreconditionFailed("replaced")

    blob = Blob()
    monkeypatch.setattr(
        assets,
        "DATA",
        SimpleNamespace(
            bucket=lambda _name: SimpleNamespace(blob=lambda _path: blob)
        ),
    )
    record = {
        "token": _direct_upload_token(),
        "input_name": "file-upload",
        "path": "tmp/uploads/upload-1/file.txt",
    }

    assets.verify_direct_upload(record)
    assert record["generation"] == "7"

    blob.generation = "8"
    assert assets.delete_direct_upload(record) is False
    assert calls == [{"if_generation_match": 7}]


@pytest.mark.unit
def test_copy_direct_upload_file_copies_and_deletes_temp_object(monkeypatch):
    calls = []

    class Blob:
        size = 10
        content_type = "text/plain"
        generation = "7"

        def reload(self):
            pass

        def delete(self, **options):
            calls.append(("delete-source", options))

    class CopiedBlob:
        content_type = "text/plain"
        generation = "11"

        def patch(self, **options):
            calls.append(("patch-copy", options))

    class Bucket:
        def __init__(self, name):
            self.name = name

        def blob(self, path):
            calls.append(("blob", self.name, path))
            return Blob()

        def copy_blob(self, blob, destination_bucket, path, **options):
            calls.append(
                (
                    "copy",
                    self.name,
                    destination_bucket.name,
                    path,
                    blob,
                    options,
                )
            )
            return CopiedBlob()

    monkeypatch.setattr(
        assets,
        "DATA",
        SimpleNamespace(bucket=lambda name: Bucket(name)),
    )

    upload = assets.verify_direct_upload(
        {
            "token": _direct_upload_token(),
            "input_name": "file-upload",
            "path": "tmp/uploads/upload-1/file.txt",
            "generation": "7",
        }
    )
    copied = assets.copy_direct_upload_file(
        upload,
        "entity_file.txt",
        "private",
        content_type="application/pdf",
    )

    assert upload.lagniappe_saved_blob is copied
    assert copied.content_type == "application/pdf"
    assert calls[:3] == [
        ("blob", "private", "tmp/uploads/upload-1/file.txt"),
        (
            "copy",
            "private",
            "private",
            "entity_file.txt",
            upload.blob,
            {
                "source_generation": 7,
                "if_source_generation_match": 7,
                "if_generation_match": 0,
            },
        ),
        ("patch-copy", {"if_generation_match": 11}),
    ]
    assert calls[3:] == [("delete-source", {"if_generation_match": 7})]

    calls.clear()
    assets.copy_direct_upload_file(
        upload,
        "entity_file.txt",
        "private",
        content_type="application/pdf",
        delete_source=False,
    )
    assert all(call[0] != "delete-source" for call in calls)


@pytest.mark.unit
@pytest.mark.parametrize("source_state", ["missing", "replaced", "unavailable"])
def test_copy_direct_upload_cleanup_preserves_replacements_and_reports_failures(
    monkeypatch, source_state
):
    deletions = []
    cleanup_errors = {
        "missing": assets.google_exceptions.NotFound("already removed"),
        "replaced": assets.google_exceptions.PreconditionFailed("source replaced"),
        "unavailable": assets.google_exceptions.ServiceUnavailable("storage unavailable"),
    }

    class SourceBlob:
        generation = "7"

        def delete(self, **options):
            deletions.append(options)
            raise cleanup_errors[source_state]

    copied = SimpleNamespace(generation="11", content_type="text/plain")
    bucket = SimpleNamespace(copy_blob=lambda *_args, **_kwargs: copied)
    monkeypatch.setattr(
        assets, "DATA", SimpleNamespace(bucket=lambda _visibility: bucket)
    )
    upload = SimpleNamespace(blob=SourceBlob(), visibility="private")

    if source_state == "unavailable":
        with pytest.raises(assets.google_exceptions.ServiceUnavailable):
            assets.copy_direct_upload_file(upload, "entity_file.txt", "private")
    else:
        assert assets.copy_direct_upload_file(
            upload, "entity_file.txt", "private"
        ) is copied

    assert deletions == [{"if_generation_match": 7}]
    assert upload.lagniappe_saved_blob is copied
    assert upload.lagniappe_saved_destination == {
        "path": "entity_file.txt", "visibility": "private", "generation": "11"
    }


@pytest.mark.unit
def test_copy_direct_upload_registers_destination_before_metadata_patch(monkeypatch):
    class SourceBlob:
        generation = "7"

    class CopiedBlob:
        content_type = "application/octet-stream"
        generation = "11"

        def patch(self, **_options):
            raise RuntimeError("metadata patch failed")

    copied = CopiedBlob()
    bucket = SimpleNamespace(copy_blob=lambda *_args, **_kwargs: copied)
    monkeypatch.setattr(
        assets,
        "DATA",
        SimpleNamespace(bucket=lambda _visibility: bucket),
    )
    upload = SimpleNamespace(
        blob=SourceBlob(),
        visibility="private",
        lagniappe_saved_blob=None,
        lagniappe_saved_destination=None,
    )

    with pytest.raises(RuntimeError, match="metadata patch failed"):
        assets.copy_direct_upload_file(
            upload,
            "filehash_attempt.pdf",
            "private",
            content_type="application/pdf",
            delete_source=False,
        )

    assert upload.lagniappe_saved_blob is copied
    assert upload.lagniappe_saved_destination == {
        "path": "filehash_attempt.pdf",
        "visibility": "private",
        "generation": "11",
    }


@pytest.mark.unit
def test_direct_upload_attempt_path_is_unique_and_validated():
    upload = SimpleNamespace(lagniappe_asset_nonce="a" * 32)
    assert assets.direct_upload_destination_path("filehash_file.pdf", upload) == (
        f"filehash_file_{'a' * 32}.pdf"
    )
    assert assets.direct_upload_destination_path(
        "extensionless",
        upload,
    ) == f"extensionless_{'a' * 32}"
    assert assets.direct_upload_destination_path(
        "ordinary.pdf",
        SimpleNamespace(),
    ) == "ordinary.pdf"

    upload.lagniappe_asset_nonce = "../unsafe"
    with pytest.raises(assets.DirectUploadError, match="identity is invalid"):
        assets.direct_upload_destination_path("ordinary.pdf", upload)


@pytest.mark.unit
def test_delete_file_generation_never_deletes_a_replacement(monkeypatch):
    calls = []

    class Blob:
        def __init__(self, replaced=False):
            self.replaced = replaced

        def delete(self, **options):
            calls.append(options)
            if self.replaced:
                raise assets.google_exceptions.PreconditionFailed("replaced")

    current = Blob()
    monkeypatch.setattr(
        assets,
        "DATA",
        SimpleNamespace(
            bucket=lambda _visibility: SimpleNamespace(blob=lambda _path: current)
        ),
    )
    assert assets.delete_file_generation("attempt.pdf", "private", "17") is True
    assert calls == [{"if_generation_match": 17}]

    current = Blob(replaced=True)
    assert assets.delete_file_generation("attempt.pdf", "private", 17) is False
    assert calls[-1] == {"if_generation_match": 17}


@pytest.mark.unit
def test_delete_direct_upload_is_idempotent_and_generation_conditional(monkeypatch):
    calls = []

    class Blob:
        generation = "7"

        def delete(self, **options):
            calls.append(options)

    current = Blob()
    monkeypatch.setattr(
        assets,
        "DATA",
        SimpleNamespace(
            bucket=lambda _visibility: SimpleNamespace(blob=lambda _path: current)
        ),
    )
    record = {
        "token": _direct_upload_token(),
        "path": "tmp/uploads/upload-1/file.txt",
        "input_name": "file-upload",
        "generation": "7",
    }

    assert assets.delete_direct_upload(record) is True
    assert calls == [{"if_generation_match": 7}]

    def missing(**_options):
        raise assets.google_exceptions.NotFound("already gone")

    current.delete = missing
    assert assets.delete_direct_upload(record) is True

    def replaced(**_options):
        raise assets.google_exceptions.PreconditionFailed("replaced")

    current.delete = replaced
    assert assets.delete_direct_upload(record) is False


@pytest.mark.unit
def test_save_site_image_persists_version_without_mutating_input(monkeypatch):
    saved = []

    class Datastore:
        def key(self, *parts):
            return parts

        def get(self, key):
            return {"version": 4}

        def entity(self, key):
            return {}

        def put(self, entity):
            saved.append(dict(entity))

    monkeypatch.setattr(site_database, "DATA", SimpleNamespace(datastore=Datastore()))

    image_data = {"favicon-32x32.png": "favicon-32x32.png"}
    site_database.save_image(image_data)

    assert image_data == {"favicon-32x32.png": "favicon-32x32.png"}
    assert saved == [{"favicon-32x32.png": "favicon-32x32.png", "version": 5}]


@pytest.mark.unit
def test_upload_site_image_rejects_unknown_format_before_opening_storage(monkeypatch):
    class UnusedStorage:
        @property
        def public_bucket(self):
            pytest.fail("Invalid site images must not open a bucket")

    monkeypatch.setattr(assets, "DATA", UnusedStorage())
    with pytest.raises(ValueError, match=r"\.png or \.ico"):
        assets.upload_site_image("site.webp", b"image data")


@pytest.mark.unit
def test_site_image_rejects_oversized_input_before_decode():
    upload = SimpleNamespace(
        filename="oversized.png",
        size=100 * 1024 * 1024 + 1,
        stream=SimpleNamespace(
            seek=lambda *_args: (_ for _ in ()).throw(
                AssertionError("oversized image must not be decoded")
            )
        ),
    )

    with pytest.raises(
        exceptions.SiteImageError,
        match=r"oversized\.png is too large for site image processing",
    ):
        site_image.create_site_image(upload)


@pytest.mark.unit
def test_save_site_deployment_persists_canonical_payload_and_prunes_old_keys(
    monkeypatch,
):
    saved = []

    class Datastore:
        def key(self, *parts):
            return parts

        def get(self, key):
            return {
                "version": 2,
                "instance_class": "F2",
                "scaling_type": "automatic",
                "unrelated": "remove-me",
            }

        def entity(self, key):
            return {}

        def put(self, entity):
            saved.append(dict(entity))

    monkeypatch.setattr(site_database, "DATA", SimpleNamespace(datastore=Datastore()))

    deployment_data = {
        "DEPLOY_SCALING_TYPE": "basic",
        "DEPLOY_WORKER_COUNT": "2",
        "DEPLOY_INSTANCE_CLASS": "B2",
        "DEPLOY_MAX_INSTANCES": "1",
        "DEPLOY_MIN_INSTANCES": "0",
        "DEPLOY_MIN_IDLE_INSTANCES": "1",
        "DEPLOY_IDLE_TIMEOUT": "15m",
    }
    site_database.save_deployment(deployment_data)

    assert deployment_data == {
        "DEPLOY_SCALING_TYPE": "basic",
        "DEPLOY_WORKER_COUNT": "2",
        "DEPLOY_INSTANCE_CLASS": "B2",
        "DEPLOY_MAX_INSTANCES": "1",
        "DEPLOY_MIN_INSTANCES": "0",
        "DEPLOY_MIN_IDLE_INSTANCES": "1",
        "DEPLOY_IDLE_TIMEOUT": "15m",
    }
    assert saved == [
        {
            "DEPLOY_SCALING_TYPE": "basic",
            "DEPLOY_INSTANCE_CLASS": "B2",
            "DEPLOY_MAX_INSTANCES": "1",
            "DEPLOY_MIN_INSTANCES": "0",
            "DEPLOY_IDLE_TIMEOUT": "15m",
            "version": 3,
        }
    ]


@pytest.mark.unit
def test_save_site_ai_persists_canonical_payload_and_prunes_old_keys(monkeypatch):
    saved = []

    class Datastore:
        def key(self, *parts):
            return parts

        def get(self, key):
            return {
                "version": 2,
                "AI_MODEL": "old-primary",
                "unrelated": "remove-me",
            }

        def entity(self, key):
            return {}

        def put(self, entity):
            saved.append(dict(entity))

    monkeypatch.setattr(site_database, "DATA", SimpleNamespace(datastore=Datastore()))

    ai_data = {
        "AI_MODEL": "gemini-3.5-flash",
        "AI_UTILITY_MODEL": "gemini-3.1-flash-lite",
        "AI_IMAGE_MODEL": "gemini-3.1-flash-image",
        "AI_LOCATION": "global",
        "AI_AUTO_EXECUTE": True,
        "unrelated": "ignored",
    }
    site_database.save_ai(ai_data)

    assert ai_data["unrelated"] == "ignored"
    assert saved == [
        {
            "AI_MODEL": "gemini-3.5-flash",
            "AI_UTILITY_MODEL": "gemini-3.1-flash-lite",
            "AI_IMAGE_MODEL": "gemini-3.1-flash-image",
            "AI_LOCATION": "global",
            "AI_AUTO_EXECUTE": True,
            "version": 3,
        }
    ]


@pytest.mark.unit
def test_save_site_public_pages_persists_canonical_payload(monkeypatch):
    saved = []

    class Datastore:
        def key(self, *parts):
            return parts

        def get(self, key):
            return {"version": 7, "PUBLIC_PAGE_INDEXING": False, "old": True}

        def entity(self, key):
            return {}

        def put(self, entity):
            saved.append(dict(entity))

    monkeypatch.setattr(site_database, "DATA", SimpleNamespace(datastore=Datastore()))

    site_database.save_public_pages(
        {"PUBLIC_PAGE_INDEXING": True, "unrelated": "ignored"}
    )

    assert saved == [{"PUBLIC_PAGE_INDEXING": True, "version": 8}]


@pytest.mark.unit
def test_uploads_and_copy_skip_redundant_gcs_round_trips(monkeypatch):
    calls = []

    class Blob:
        def __init__(self, path):
            self.path = path
            self.generation = None
            self.size = None

        def upload_from_file(self, file_obj, content_type=None):
            data = file_obj.read()
            calls.append(("upload_from_file", self.path, content_type, data))
            self.generation = 101
            self.size = len(data)

        def upload_from_string(self, data, content_type=None):
            calls.append(("upload_from_string", self.path, content_type, data))
            self.generation = 202
            self.size = len(data)

        def reload(self):
            raise AssertionError("upload helpers must not trigger an extra blob.reload()")

        def exists(self):
            raise AssertionError("copy_file must not pre-check exists() before copy_blob()")

    class Bucket:
        def __init__(self, name):
            self.name = name

        def blob(self, path, **kwargs):
            return Blob(path)

        def copy_blob(self, source, destination, path, **kwargs):
            calls.append(("copy_blob", source.path, path, kwargs))
            if source.path == "missing.txt":
                raise assets.google_exceptions.NotFound("missing")
            return SimpleNamespace(name=path, generation=303)

    public_bucket = Bucket("public")
    private_bucket = Bucket("private")
    monkeypatch.setattr(
        assets,
        "DATA",
        SimpleNamespace(
            bucket=lambda vis: public_bucket if vis == "public" else private_bucket,
            public_bucket=public_bucket,
        ),
    )

    uploaded_file = assets.save_file(BytesIO(b"hello"), "a.bin", "application/octet-stream", "private")
    assert uploaded_file.generation == 101
    assert uploaded_file.size == 5

    uploaded_text = assets.save_text("<p>hi</p>", "doc.html", "text/html", "private")
    assert uploaded_text.generation == 202

    site_img = assets.upload_site_image("icon.png", b"\x89PNG")
    assert site_img == {"path": "icon.png", "generation": "202"}

    assert assets.copy_file("missing.txt", "private", "dest.txt", "private") is None
    copied = assets.copy_file("present.txt", "private", "dest.txt", "private", source_generation="9")
    assert copied.generation == 303


@pytest.mark.unit
def test_document_save_populates_source_html_without_gcs_redownload():
    from lagniappe.core.properties.common_assets import Document

    saved_calls = []

    class FakeOwner:
        entity_kind = "page"
        hash = "page-1"
        db = {}

        def __init__(self):
            self.assets = {}
            self.intents = []

        def save_asset(self, content, name, asset_type, isolated=False):
            saved_calls.append((name, asset_type, content, isolated))
            self.assets[name] = {"path": f"{name}.{asset_type}", "type": asset_type}
            return SimpleNamespace(path=f"{name}.{asset_type}")

        def get_asset(self, name):
            raise AssertionError("source_html must not re-read GCS immediately after Document.save()")

        def add_mutation_intents(self, *intents):
            self.intents.extend(intents)

    owner = FakeOwner()
    doc = Document(entity=owner)

    doc.save(html="  <p>Hello world</p>  ", ydoc="ydoc-v1")
    assert doc.source_html == "<p>Hello world</p>"

    doc.save(html="", ydoc="ydoc-v2")
    assert doc.source_html is None

    doc.save(html=None, ydoc="ydoc-v3")
    assert doc.source_html is None


@pytest.mark.unit
def test_page_image_consumer_and_verify_raster_image():
    from PIL import Image

    from lagniappe.core.definitions.file_consumers import MIB
    from lagniappe.core.tools.files.utility import verify_raster_image
    from lagniappe.core.tools.http import PAGE_IMAGE_POLICY

    capability = FILE_CONSUMER_CAPABILITIES[FileConsumer.PAGE_IMAGE]
    assert capability.max_bytes == 10 * MIB
    assert capability.materializes_full_object is True
    assert PAGE_IMAGE_POLICY.schemes == frozenset({"https"})
    assert PAGE_IMAGE_POLICY.max_bytes == 10 * MIB
    assert PAGE_IMAGE_POLICY.verify_raster is True

    for fmt, expected_mime in (
        ("JPEG", "image/jpeg"),
        ("PNG", "image/png"),
        ("GIF", "image/gif"),
        ("WEBP", "image/webp"),
    ):
        buf = BytesIO()
        Image.new("RGB", (4, 4), color=(10, 20, 30)).save(buf, format=fmt)
        raw = buf.getvalue()
        assert verify_raster_image(raw) == expected_mime
        stream = BytesIO(raw)
        stream.seek(2)
        assert verify_raster_image(stream) == expected_mime
        assert stream.tell() == 2

    bmp_buf = BytesIO()
    Image.new("RGB", (4, 4), color=(10, 20, 30)).save(bmp_buf, format="BMP")
    assert verify_raster_image(bmp_buf.getvalue()) is None
    assert verify_raster_image(b'<svg xmlns="http://www.w3.org/2000/svg"></svg>') is None
    assert verify_raster_image(b"<html>not an image</html>") is None
    assert verify_raster_image(b"\x89PNG\r\n\x1a\ncorrupt") is None


@pytest.mark.unit
def test_save_asset_isolated_preserves_visibility_and_content_type(monkeypatch):
    from werkzeug.datastructures import FileStorage

    from lagniappe.core.mixins.assets import AssetMixin

    saved = []

    def fake_save_file(content, path, content_type, visibility):
        saved.append((path, content_type, visibility))
        return SimpleNamespace(size=4, generation="77")

    monkeypatch.setattr(assets, "save_file", fake_save_file)

    class DummyEntity(AssetMixin):
        hash = "pagehash123"
        key = None

        def __init__(self):
            self.db = {}
            self._assets = None

    entity = DummyEntity()
    png_upload = FileStorage(
        stream=BytesIO(b"\x89PNG"),
        filename="photo.png",
        content_type="image/png",
    )
    asset = entity.save_asset(
        png_upload, "image", "image", visibility="public", isolated=True
    )
    assert asset is not None
    assert asset.path.endswith(".png")
    assert asset.content_type == "image/png"
    assert asset.visibility.value == "public"
    assert saved == [(asset.path, "image/png", "public")]

    # Replacing an existing asset with isolated=True picks up the new content type.
    webp_upload = FileStorage(
        stream=BytesIO(b"RIFF"),
        filename="photo.webp",
        content_type="image/webp",
    )
    second = entity.save_asset(webp_upload, "image", "image", isolated=True)
    assert second is not None
    assert second.path != asset.path
    assert second.path.endswith(".webp")
    assert second.content_type == "image/webp"
    assert second.visibility.value == "public"
