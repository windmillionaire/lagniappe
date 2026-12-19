"""Unit tests for parallel inline and Cloud Tasks-backed GCS blob cleanup."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from google.api_core import exceptions as google_exceptions

from lagniappe.core.tools.database import blob_cleanup

pytestmark = pytest.mark.unit


def test_validate_blob_path_and_normalize_generation_delete():
    assert blob_cleanup.validate_blob_path("files/a/b.png") == "files/a/b.png"
    assert blob_cleanup.validate_blob_path("  temp/report-1.txt ") == "temp/report-1.txt"
    for invalid in (
        None,
        123,
        "",
        "   ",
        "/leading/slash.txt",
        "../escape.txt",
        "a/../b.txt",
        "back\\slash.txt",
        "bad\x00byte.txt",
        "a" * (blob_cleanup.MAX_BLOB_PATH_LENGTH + 1),
    ):
        assert blob_cleanup.validate_blob_path(invalid) is None, invalid

    assert blob_cleanup.normalize_generation_delete(
        {"path": "temp/u1.jpg", "visibility": "private", "generation": "42"}
    ) == {"path": "temp/u1.jpg", "visibility": "private", "generation": 42}
    assert blob_cleanup.normalize_generation_delete(
        {"path": "public/u2.jpg", "visibility": "public", "generation": 0}
    ) == {"path": "public/u2.jpg", "visibility": "public", "generation": 0}

    for invalid in (
        "not-a-dict",
        {"path": "/abs", "visibility": "private", "generation": 1},
        {"path": "ok.txt", "visibility": "other", "generation": 1},
        {"path": "ok.txt", "visibility": "private", "generation": True},
        {"path": "ok.txt", "visibility": "private", "generation": -1},
        {"path": "ok.txt", "visibility": "private", "generation": "abc"},
    ):
        assert blob_cleanup.normalize_generation_delete(invalid) is None, invalid


def test_delete_blobs_inline_parallel_handles_not_found_and_reports_errors():
    deleted: list[str] = []

    class FakeBucket:
        def delete_blob(self, path: str) -> None:
            if path == "missing.txt":
                raise google_exceptions.NotFound("already gone")
            if path == "boom.txt":
                raise RuntimeError("transient 503")
            deleted.append(path)

        def delete_blobs(self, paths, on_error=None) -> None:
            for path in paths:
                deleted.append(f"bulk:{path}")

    fake_data = SimpleNamespace(private_bucket=FakeBucket(), public_bucket=FakeBucket())

    # Single path uses bucket.delete_blobs (preserves single-call behavior).
    errors = blob_cleanup.delete_blobs(
        ["single.txt"], [], allow_async=False, data_services=fake_data
    )
    assert errors == []
    assert deleted == ["bulk:single.txt"]

    # Multiple paths run in parallel via delete_blob, treating 404 as idempotent.
    deleted.clear()
    errors = blob_cleanup.delete_blobs(
        ["a.txt", "a.txt", "missing.txt", "boom.txt", "b.txt"],
        [],
        allow_async=False,
        data_services=fake_data,
    )
    assert set(deleted) == {"a.txt", "b.txt"}
    assert errors == ["transient 503"]


def test_delete_blobs_falls_back_to_bucket_delete_blobs_when_delete_blob_absent():
    seen: list[list[str]] = []

    class BulkOnlyBucket:
        def delete_blobs(self, paths, on_error=None) -> None:
            seen.append(list(paths))

    fake_data = SimpleNamespace(private_bucket=BulkOnlyBucket(), public_bucket=BulkOnlyBucket())
    errors = blob_cleanup.delete_blobs(
        ["p1.txt", "p2.txt", "p3.txt"],
        ["pub1.txt"],
        allow_async=False,
        data_services=fake_data,
    )
    assert errors == []
    assert seen == [["p1.txt", "p2.txt", "p3.txt"], ["pub1.txt"]]


def test_delete_blobs_enqueues_chunked_cloud_tasks_above_threshold(monkeypatch):
    enqueued: list[tuple[str, dict[str, object]]] = []
    inline_deleted: list[str] = []

    class FakeBucket:
        def delete_blob(self, path: str) -> None:
            inline_deleted.append(path)

        def delete_blobs(self, paths, on_error=None) -> None:
            inline_deleted.extend(paths)

    fake_data = SimpleNamespace(private_bucket=FakeBucket(), public_bucket=FakeBucket())
    monkeypatch.setattr(
        blob_cleanup, "CONFIG", SimpleNamespace(TASK_QUEUE_ENABLED=True, production=True)
    )
    monkeypatch.setattr(blob_cleanup, "has_request_context", lambda: True)
    monkeypatch.setattr(
        blob_cleanup,
        "url_for",
        lambda endpoint, **_kw: f"https://example.test/{endpoint.replace('.', '/')}",
    )
    monkeypatch.setattr(
        blob_cleanup.task_queue,
        "create_task",
        lambda endpoint, payload, **_kw: enqueued.append((endpoint, dict(payload)))
        or "task-id",
    )

    private_paths = [f"files/p-{i}.bin" for i in range(105)]
    public_paths = [f"public/pub-{i}.jpg" for i in range(5)]
    gen_deletes: list[blob_cleanup.GenerationBlobDelete] = [
        {"path": "temp/up-1.png", "visibility": "private", "generation": 11},
        {"path": "temp/up-2.png", "visibility": "public", "generation": 12},
    ]

    errors = blob_cleanup.delete_blobs(
        private_paths,
        public_paths,
        generation_deletes=gen_deletes,
        allow_async=True,
        data_services=fake_data,
    )

    assert errors == []
    assert inline_deleted == []
    assert len(enqueued) == 2
    assert enqueued[0][0].endswith("/process/delete_blobs")
    first_count = (
        len(enqueued[0][1].get("private_paths", []))
        + len(enqueued[0][1].get("public_paths", []))
        + len(enqueued[0][1].get("generation_deletes", []))
    )
    second_count = (
        len(enqueued[1][1].get("private_paths", []))
        + len(enqueued[1][1].get("public_paths", []))
        + len(enqueued[1][1].get("generation_deletes", []))
    )
    assert first_count == 100
    assert second_count == 12


def test_delete_blobs_falls_back_inline_when_cloud_task_enqueue_fails(monkeypatch):
    inline_deleted: list[str] = []
    gen_deleted: list[tuple[str, str, int]] = []
    captured: list[Exception] = []

    class FakeBucket:
        def delete_blob(self, path: str) -> None:
            inline_deleted.append(path)

        def delete_blobs(self, paths, on_error=None) -> None:
            inline_deleted.extend(paths)

    fake_data = SimpleNamespace(private_bucket=FakeBucket(), public_bucket=FakeBucket())
    monkeypatch.setattr(
        blob_cleanup, "CONFIG", SimpleNamespace(TASK_QUEUE_ENABLED=True, production=True)
    )
    monkeypatch.setattr(blob_cleanup, "has_request_context", lambda: True)
    monkeypatch.setattr(
        blob_cleanup,
        "url_for",
        lambda endpoint, **_kw: "https://example.test/process/delete-blobs",
    )
    monkeypatch.setattr(
        blob_cleanup.task_queue,
        "create_task",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("queue unavailable")),
    )
    monkeypatch.setattr(
        blob_cleanup.exceptions,
        "capture",
        lambda error, **_kw: captured.append(error),
    )
    monkeypatch.setattr(
        blob_cleanup.storage_assets,
        "delete_file_generation",
        lambda path, vis, gen: gen_deleted.append((path, vis, gen)),
    )

    paths = [f"files/f-{i}.txt" for i in range(6)]
    gen_deletes: list[blob_cleanup.GenerationBlobDelete] = [
        {"path": "temp/g.txt", "visibility": "private", "generation": 99}
    ]
    errors = blob_cleanup.delete_blobs(
        paths,
        [],
        generation_deletes=gen_deletes,
        allow_async=True,
        data_services=fake_data,
    )

    assert errors == []
    assert len(captured) == 1
    assert set(inline_deleted) == set(paths)
    assert gen_deleted == [("temp/g.txt", "private", 99)]
