"""Check recovery copies at the Cloud Storage SDK's HTTP boundary, offline."""

import hashlib
from io import BytesIO
import json
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qsl, urlsplit

from google.api_core.exceptions import NotFound
from google.cloud import storage
from google.cloud.datastore import Entity, Key
import pytest
from requests import Response
from urllib3 import HTTPResponse

from config.datastore import encode_urlsafe_key
from installer.data_lifecycle.recovery_set import capture_assets
from installer.data_lifecycle.restore_in_place import restore_generation_bound_assets


pytestmark = pytest.mark.tooling


class _VersionedStorage:
    """Serve metadata, single-range reads and copies from an in-memory version history."""

    def __init__(self):
        self.versions = {}
        self.copies = []

    def send(self, request, **_kwargs):
        url = urlsplit(request.url)
        path = url.path.split("/storage/v1", 1)[1]
        source, _, target = path.partition("/copyTo")
        params = dict(parse_qsl(url.query))
        if target:
            assert request.method == "POST"
            self.copies.append(params)
            generation = params.get("sourceGeneration")
        else:
            assert request.method == "GET"
            generation = params.get("generation")

        versions = self.versions.get(source, {})
        # Omitting the selector must actually read the latest version.
        version = (
            int(generation) if generation is not None else max(versions, default=0)
        )
        response = Response()
        response.request = request
        response.url = request.url
        response.headers["Content-Type"] = "application/json"
        if version not in versions:
            response.status_code = 404
            response.raw = BytesIO(b'{"error":{"message":"Missing generation"}}')
            return response

        data = versions[version]
        if params.get("alt") == "media":
            assert params["ifGenerationMatch"] == str(version)
            assert request.headers["Range"] == f"bytes=0-{len(data) - 1}"
            response.status_code = 206
            response.headers["X-Goog-Generation"] = str(version)
            response.headers["Content-Type"] = "application/octet-stream"
            response.headers["Content-Range"] = f"bytes 0-{len(data) - 1}/{len(data)}"
            response.raw = HTTPResponse(
                body=BytesIO(data), headers=response.headers, preload_content=False
            )
            return response

        if target:
            destination = self.versions.setdefault(target, {})
            version = max(destination, default=0) + 1
            destination[version] = data
        response.status_code = 200
        metadata = {"generation": str(version), "size": str(len(data))}
        response.raw = BytesIO(json.dumps(metadata).encode())
        return response


@pytest.fixture
def recovery(monkeypatch, request):
    from config import SETTINGS
    from config.storage import storage_bucket_names

    monkeypatch.setitem(SETTINGS.APP, "GIBBERISH", "restore-assets-test")
    service = _VersionedStorage()
    client = storage.Client.create_anonymous_client()
    request.addfinalizer(client.close)
    monkeypatch.setattr(client._http, "send", service.send)
    live = client.bucket(storage_bucket_names(SETTINGS.APP)["private"])
    backup = client.bucket("offline-recovery")
    name = "documents/page.html"
    live_versions = {7: b"saved", 8: b"newer"}
    service.versions[live.blob(name).path] = live_versions

    key = Key("instances", "page", project="offline-project")
    owner = Entity(key)
    owner["assets"] = json.dumps({"document": {"path": name, "generation": "7"}})
    database = SimpleNamespace(
        project=key.project,
        database="",
        get_multi=Mock(return_value=[owner]),
        put_multi=Mock(),
    )
    catalog = {}
    context = SimpleNamespace(
        bucket=backup,
        recovery_bucket=backup.name,
        storage=client,
        load_json_object=lambda name: (catalog, None),
        datastore_client=lambda name: database,
    )
    asset = {
        "role": "private",
        "path": name,
        "generation": "7",
        "owners": [{"key": encode_urlsafe_key(key), "name": "document"}],
    }

    def capture():
        catalog["assets"] = capture_assets(
            context, "snapshot", [asset], {"private": live}
        )
        return catalog["assets"][0]

    def restore():
        return restore_generation_bound_assets(
            context, {"assets_uri": f"gs://{backup.name}/assets.json"}
        )

    return SimpleNamespace(
        capture=capture,
        restore=restore,
        database=database,
        key=key,
        live=live_versions,
        copies=service.copies,
        backup=lambda name: service.versions[backup.blob(name).path],
    )


def test_capture_and_restore_select_recorded_generations(recovery):
    asset = recovery.capture()
    backup = recovery.backup(asset["recovery_object"])
    assert asset["sha256"] == hashlib.sha256(b"saved").hexdigest()
    assert asset["recovery_generation"] == "1"
    assert backup == {1: b"saved"}
    backup[2] = b"other"

    assert recovery.restore() == {"assets": 1, "owners": 1}
    capture, restore = recovery.copies
    assert capture["sourceGeneration"] == capture["ifSourceGenerationMatch"] == "7"
    assert capture["ifGenerationMatch"] == "0"
    assert restore["sourceGeneration"] == restore["ifSourceGenerationMatch"] == "1"
    assert "ifGenerationMatch" not in restore
    assert recovery.live == {7: b"saved", 8: b"newer", 9: b"saved"}
    recovery.database.get_multi.assert_called_once()
    [lookup_keys] = recovery.database.get_multi.call_args.args
    assert len(lookup_keys) == 1 and lookup_keys[0].flat_path == recovery.key.flat_path
    recovery.database.put_multi.assert_called_once()
    [owner] = recovery.database.put_multi.call_args.args[0]
    assert owner.key.flat_path == recovery.key.flat_path
    assert json.loads(owner["assets"])["document"] == {
        "path": "documents/page.html",
        "generation": "9",
    }


def test_capture_stops_if_only_a_newer_live_version_exists(recovery):
    del recovery.live[7]
    with pytest.raises(NotFound):
        recovery.capture()
    assert recovery.copies == []
    recovery.database.put_multi.assert_not_called()


def test_restore_stops_if_only_a_newer_backup_version_exists(recovery):
    asset = recovery.capture()
    backup = recovery.backup(asset["recovery_object"])
    del backup[1]
    backup[2] = b"other"
    with pytest.raises(NotFound):
        recovery.restore()
    assert len(recovery.copies) == 1
    assert recovery.live == {7: b"saved", 8: b"newer"}
    recovery.database.put_multi.assert_not_called()
