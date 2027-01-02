from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import httpx
import pytest



from lagniappe_mcp.errors import FileBoundaryError, TransportError
from lagniappe_mcp.adapter import LagniappeAdapter
from lagniappe_mcp.configuration import ConnectionConfig
from lagniappe_mcp.presentation import _success_result
from lagniappe_mcp.url_security import normalize_site_url
import lagniappe_mcp.files as file_module
from lagniappe_mcp.files import (
    OpenedFileBatch,
    ResumableUploader,
    upload_local_files,
)
from lagniappe_mcp.limits import (
    MAX_UPLOAD_FILE_BYTES,
    MAX_UPLOAD_FILES,
    MAX_UPLOAD_TOTAL_BYTES,
    MIN_UPLOAD_CHUNK_BYTES as FROZEN_MIN_UPLOAD_CHUNK_BYTES,
    UPLOAD_OPERATION_TIMEOUT_SECONDS as FROZEN_UPLOAD_OPERATION_TIMEOUT_SECONDS,
)


SESSION_URL = (
    "https://storage.googleapis.com/upload/storage/v1/b/example-bucket/o"
    "?uploadType=resumable&upload_id=opaque"
)
UPLOAD_BATCH_ID = "batch-aaaaaaaaaaaaaaaa"


@pytest.fixture(autouse=True)
def _compact_protocol_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep protocol-state fixtures tiny; dedicated tests restore the real floor."""
    monkeypatch.setattr(file_module, "MIN_UPLOAD_CHUNK_BYTES", 4)


def _contract(*, current_files: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    files = list(current_files or [])
    return {
        "uploads_supported": True,
        "limits": {
            "max_files": 5,
            "max_file_bytes": 1024,
            "max_total_file_bytes": 4096,
        },
        "upload_inventory": {
            "status": "finalized",
            "authoritative": True,
            "count": len(files),
            "files": files,
        },
    }


class _StorageClient:
    def __init__(self, outcomes: list[object]) -> None:
        self.outcomes = list(outcomes)
        self.requests: list[dict[str, Any]] = []

    async def send(
        self,
        request: httpx.Request,
        *,
        stream: bool,
        auth: object,
        follow_redirects: bool,
    ) -> httpx.Response:
        body = b"".join([chunk async for chunk in request.stream])
        self.requests.append(
            {
                "url": str(request.url),
                "headers": dict(request.headers),
                "body": body,
                "stream": stream,
                "auth": auth,
                "follow_redirects": follow_redirects,
            }
        )
        outcome = self.outcomes.pop(0)
        if outcome == "reset":
            raise httpx.ReadError("connection reset", request=request)
        if outcome == "cancel":
            raise asyncio.CancelledError
        status, headers = outcome
        return httpx.Response(status, headers=headers, request=request)


class _RESTClient:
    def __init__(
        self,
        storage: _StorageClient,
        *,
        plan_id: str = "plan-1",
        chunk_size: int = 4,
    ) -> None:
        self.storage_client = storage
        self.plan_id = plan_id
        self.chunk_size = chunk_size
        self.calls: list[tuple[str, str, Any]] = []

    async def request_json(
        self,
        method: str,
        target: str,
        *,
        body: Any = None,
        max_bytes: int = 0,
        timeout_seconds: float | None = None,
    ) -> tuple[Any, str | None]:
        self.calls.append((method, target, body))
        if target.endswith("/uploads"):
            declarations = body["files"]
            return (
                {
                    "plan_id": self.plan_id,
                    "upload_batch_id": UPLOAD_BATCH_ID,
                    "uploads": [
                        {
                            "index": index,
                            "filename": item["filename"],
                            "session_url": SESSION_URL.replace(
                                "opaque", f"opaque-{index}"
                            ),
                            "chunk_size": self.chunk_size,
                        }
                        for index, item in enumerate(declarations)
                    ],
                },
                "request-create",
            )
        if target.endswith("/uploads/finalize"):
            declarations = self.calls[0][2]["files"]
            return (
                {
                    "id": self.plan_id,
                    "uploads_pending": False,
                    "upload_batch_id": UPLOAD_BATCH_ID,
                    "files": [
                        {
                            "ref": "hash:abcdefghijkl",
                            "name": item["filename"],
                            "filename": item["filename"],
                            "mimetype": item["content_type"],
                            "size": item["size"],
                        }
                        for item in declarations
                    ],
                },
                "request-finalize",
            )
        raise AssertionError(target)


def test_opened_batch_rejects_duplicate_objects(
    tmp_path: Path,
) -> None:
    original = tmp_path / "original.txt"
    original.write_text("content")
    alias = tmp_path / "alias.txt"
    os.link(original, alias)
    with pytest.raises(FileBoundaryError) as duplicate_error:
        asyncio.run(
            OpenedFileBatch.open(
                [{"path": str(original)}, {"path": str(alias)}],
            )
        )
    assert duplicate_error.value.code == "duplicate_local_file"
    assert str(tmp_path) not in duplicate_error.value.render()


def test_opened_batch_rejects_invalid_or_non_regular_inputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    empty = tmp_path / "empty.txt"
    empty.touch()
    directory = tmp_path / "directory"
    directory.mkdir()
    fifo = tmp_path / "named-pipe"
    os.mkfifo(fifo)

    cases = (
        ([{"path": ""}], "invalid_local_path"),
        ([{"path": "invalid\x00path"}], "invalid_local_path"),
        ([{"path": "~lagniappe-user-that-does-not-exist/file.txt"}], "invalid_local_path"),
        ([{"path": "missing.txt"}], "unsafe_local_file"),
        ([{"path": str(empty)}], "empty_local_file"),
        ([{"path": str(directory)}], "invalid_local_file"),
        ([{"path": str(fifo)}], "invalid_local_file"),
    )
    for items, code in cases:
        with pytest.raises(FileBoundaryError) as caught:
            asyncio.run(OpenedFileBatch.open(items))
        assert caught.value.code == code
        assert str(tmp_path) not in caught.value.render()


def test_opened_batch_accepts_readable_regular_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    working = tmp_path / "working"
    working.mkdir()
    absolute = tmp_path / "absolute.txt"
    absolute.write_text("absolute content")
    relative = working / "relative.txt"
    relative.write_text("relative content")
    parent = tmp_path / "parent.txt"
    parent.write_text("parent content")
    home = tmp_path / "home"
    home.mkdir()
    home_file = home / "home.txt"
    home_file.write_text("home content")
    linked_target = tmp_path / "linked-target.txt"
    linked_target.write_text("linked content")
    linked = working / "linked.txt"
    linked.symlink_to(linked_target)
    linked_directory_target = tmp_path / "linked-directory-target"
    linked_directory_target.mkdir()
    through_link = linked_directory_target / "through-link.txt"
    through_link.write_text("through linked directory")
    linked_directory = working / "linked-directory"
    linked_directory.symlink_to(linked_directory_target, target_is_directory=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(working)

    with asyncio.Runner() as runner:
        batch = runner.run(
            OpenedFileBatch.open(
                [
                    {"path": str(absolute)},
                    {"path": relative.name},
                    {"path": "../parent.txt"},
                    {"path": "~/home.txt"},
                    {"path": linked.name},
                    {"path": "linked-directory/through-link.txt"},
                ]
            )
        )
    try:
        assert [opened.filename for opened in batch.files] == [
            "absolute.txt",
            "relative.txt",
            "parent.txt",
            "home.txt",
            "linked.txt",
            "through-link.txt",
        ]
        assert [
            os.pread(opened.fd, opened.size, 0) for opened in batch.files
        ] == [
            b"absolute content",
            b"relative content",
            b"parent content",
            b"home content",
            b"linked content",
            b"through linked directory",
        ]
        for index, opened in enumerate(batch.files):
            opened.verify_unchanged(index=index)
    finally:
        batch.close()


def test_upload_honors_chunks_and_returns_authoritative_inventory(
    tmp_path: Path,
) -> None:
    root = tmp_path / "approved"
    root.mkdir()
    selected = root / "payload.txt"
    selected.write_bytes(b"abcdefghij")
    storage = _StorageClient(
        [
            (308, {"Range": "bytes=0-3"}),
            (308, {"Range": "bytes=0-7"}),
            (200, {}),
        ]
    )
    rest = _RESTClient(storage)

    result = asyncio.run(
        upload_local_files(
            rest,
            plan_id="plan-1",
            file_items=[{"path": str(selected)}],
            contract=_contract(),
        )
    )

    assert [request["body"] for request in storage.requests] == [
        b"abcd",
        b"efgh",
        b"ij",
    ]
    assert [request["headers"]["content-range"] for request in storage.requests] == [
        "bytes 0-3/10",
        "bytes 4-7/10",
        "bytes 8-9/10",
    ]
    for request in storage.requests:
        assert request["auth"] is None
        assert request["follow_redirects"] is False
        assert "authorization" not in request["headers"]
        assert "cookie" not in request["headers"]
    assert len(rest.calls) == 2
    assert rest.calls[0][0:2] == ("POST", "plans/plan-1/uploads")
    assert rest.calls[1] == (
        "POST",
        "plans/plan-1/uploads/finalize",
        {"upload_batch_id": UPLOAD_BATCH_ID},
    )
    assert result["upload_inventory"] == result["plan"]["files"]
    assert result["upload_inventory"][0]["filename"] == "payload.txt"
    assert str(tmp_path) not in json.dumps(rest.calls)
    assert str(tmp_path) not in json.dumps(result)
    assert "upload_batch_id" not in json.dumps(result)


def test_upload_rejects_contract_count_before_opening_paths(tmp_path: Path) -> None:
    root = tmp_path / "approved"
    root.mkdir()
    storage = _StorageClient([])
    rest = _RESTClient(storage)
    requested = [{"path": str(root / f"missing-{index}")} for index in range(6)]

    with pytest.raises(FileBoundaryError) as error:
        asyncio.run(
            upload_local_files(
                rest,
                plan_id="plan-1",
                file_items=requested,
                contract=_contract(),
            )
        )

    assert error.value.code == "too_many_files"
    assert rest.calls == []
    assert storage.requests == []


def test_upload_rejects_server_limits_above_frozen_local_ceilings_before_open(
    tmp_path: Path,
) -> None:
    root = tmp_path / "approved"
    root.mkdir()
    requested = [{"path": str(root / "missing.bin")}]

    for field, value in (
        ("max_files", MAX_UPLOAD_FILES + 1),
        ("max_file_bytes", MAX_UPLOAD_FILE_BYTES + 1),
        ("max_total_file_bytes", MAX_UPLOAD_TOTAL_BYTES + 1),
    ):
        contract = _contract()
        contract["limits"][field] = value
        storage = _StorageClient([])
        rest = _RESTClient(storage)
        with pytest.raises(TransportError) as error:
            asyncio.run(
                upload_local_files(
                    rest,
                    plan_id="plan-1",
                    file_items=requested,
                    contract=contract,
                )
            )
        assert error.value.code == "invalid_contract"
        assert rest.calls == []
        assert storage.requests == []


def test_upload_rejects_a_chunk_below_the_frozen_efficiency_floor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "approved"
    root.mkdir()
    selected = root / "payload.bin"
    selected.write_bytes(b"content")
    monkeypatch.setattr(
        file_module,
        "MIN_UPLOAD_CHUNK_BYTES",
        FROZEN_MIN_UPLOAD_CHUNK_BYTES,
    )
    storage = _StorageClient([])
    rest = _RESTClient(storage, chunk_size=FROZEN_MIN_UPLOAD_CHUNK_BYTES - 1)

    with pytest.raises(TransportError) as error:
        asyncio.run(
            upload_local_files(
                rest,
                plan_id="plan-1",
                file_items=[{"path": str(selected)}],
                contract=_contract(),
            )
        )

    assert error.value.code == "invalid_upload_session"
    assert [target for _, target, _ in rest.calls] == ["plans/plan-1/uploads"]
    assert storage.requests == []


def test_oversized_file_is_rejected_before_descriptor_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "approved"
    root.mkdir()
    selected = root / "oversized.bin"
    selected.write_bytes(b"x" * 1025)
    storage = _StorageClient([])
    rest = _RESTClient(storage)

    def unexpected_read(*_args: object, **_kwargs: object) -> bytes:
        raise AssertionError("oversized descriptor must not be read")

    monkeypatch.setattr(file_module.os, "pread", unexpected_read)
    with pytest.raises(FileBoundaryError) as error:
        asyncio.run(
            upload_local_files(
                rest,
                plan_id="plan-1",
                file_items=[{"path": str(selected)}],
                contract=_contract(),
            )
        )

    assert error.value.code == "file_too_large"
    assert rest.calls == []
    assert storage.requests == []


def test_cancellation_during_byte_snapshot_closes_descriptors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "approved"
    root.mkdir()
    selected = root / "payload.bin"
    selected.write_bytes(b"x" * (3 * 64 * 1024))
    storage = _StorageClient([])
    rest = _RESTClient(storage)
    contract = _contract()
    contract["limits"] = {
        "max_files": 5,
        "max_file_bytes": 1024 * 1024,
        "max_total_file_bytes": 2 * 1024 * 1024,
    }
    original_read = file_module._read_descriptor_block
    read_descriptors: list[int] = []

    def recording_read(descriptor: int, **kwargs: Any) -> bytes:
        read_descriptors.append(descriptor)
        return original_read(descriptor, **kwargs)

    monkeypatch.setattr(file_module, "_read_descriptor_block", recording_read)

    async def cancel_during_snapshot() -> None:
        task = asyncio.create_task(
            upload_local_files(
                rest,
                plan_id="plan-1",
                file_items=[{"path": str(selected)}],
                contract=contract,
            )
        )
        while not read_descriptors:
            await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel_during_snapshot())

    with pytest.raises(OSError):
        os.fstat(read_descriptors[0])
    assert rest.calls == []
    assert storage.requests == []


def test_upload_recovers_only_after_a_verified_status_probe(tmp_path: Path) -> None:
    root = tmp_path / "approved"
    root.mkdir()
    selected = root / "payload.bin"
    selected.write_bytes(b"abcdefgh")
    storage = _StorageClient(
        [
            "reset",
            (308, {"Range": "bytes=0-1"}),
            (308, {"Range": "bytes=0-5"}),
            (200, {}),
        ]
    )
    rest = _RESTClient(storage)

    asyncio.run(
        upload_local_files(
            rest,
            plan_id="plan-1",
            file_items=[{"path": str(selected)}],
            contract=_contract(),
        )
    )

    assert [request["headers"]["content-range"] for request in storage.requests] == [
        "bytes 0-3/8",
        "bytes */8",
        "bytes 2-5/8",
        "bytes 6-7/8",
    ]
    assert [request["body"] for request in storage.requests] == [
        b"abcd",
        b"",
        b"cdef",
        b"gh",
    ]
    assert len(rest.calls) == 2


def test_upload_rejects_offset_regression_without_finalizing(tmp_path: Path) -> None:
    root = tmp_path / "approved"
    root.mkdir()
    selected = root / "payload.bin"
    selected.write_bytes(b"abcdefgh")
    storage = _StorageClient(
        [
            (308, {"Range": "bytes=0-3"}),
            (308, {"Range": "bytes=0-2"}),
        ]
    )
    rest = _RESTClient(storage)

    with pytest.raises(TransportError) as error:
        asyncio.run(
            upload_local_files(
                rest,
                plan_id="plan-1",
                file_items=[{"path": str(selected)}],
                contract=_contract(),
            )
        )

    assert error.value.code == "invalid_upload_offset"
    assert len(rest.calls) == 1


def test_upload_probe_cannot_skip_beyond_the_ambiguous_chunk(tmp_path: Path) -> None:
    root = tmp_path / "approved"
    root.mkdir()
    selected = root / "payload.bin"
    selected.write_bytes(b"abcdefgh")
    storage = _StorageClient(
        [
            "reset",
            (308, {"Range": "bytes=0-5"}),
        ]
    )
    rest = _RESTClient(storage)

    with pytest.raises(TransportError) as error:
        asyncio.run(
            upload_local_files(
                rest,
                plan_id="plan-1",
                file_items=[{"path": str(selected)}],
                contract=_contract(),
            )
        )

    assert error.value.code == "invalid_upload_offset"
    assert [request["headers"]["content-range"] for request in storage.requests] == [
        "bytes 0-3/8",
        "bytes */8",
    ]
    assert len(rest.calls) == 1


def test_post_session_recovery_failures_are_not_retryable_as_whole_tool_calls(
    tmp_path: Path,
) -> None:
    root = tmp_path / "approved"
    root.mkdir()
    selected = root / "payload.bin"
    selected.write_bytes(b"abcdefgh")
    cases = (
        (
            ["reset", (308, {}), "reset", (308, {}), "reset"],
            "upload_recovery_exhausted",
        ),
        ([(308, {}), (308, {}), (308, {})], "upload_no_progress"),
        (["reset", "reset", "reset", "reset"], "upload_probe_failed"),
    )

    for outcomes, code in cases:
        storage = _StorageClient(outcomes)
        rest = _RESTClient(storage)
        with pytest.raises(TransportError) as error:
            asyncio.run(
                upload_local_files(
                    rest,
                    plan_id="plan-1",
                    file_items=[{"path": str(selected)}],
                    contract=_contract(),
                )
            )
        assert error.value.code == code
        assert error.value.retryable is False
        assert [target for _, target, _ in rest.calls] == ["plans/plan-1/uploads"]


def test_upload_uses_one_total_wall_clock_deadline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert FROZEN_UPLOAD_OPERATION_TIMEOUT_SECONDS < 300
    root = tmp_path / "approved"
    root.mkdir()
    selected = root / "payload.bin"
    selected.write_bytes(b"abcdefgh")

    class SlowStorage(_StorageClient):
        async def send(self, *args: Any, **kwargs: Any) -> httpx.Response:
            await asyncio.sleep(0.1)
            return await super().send(*args, **kwargs)

    monkeypatch.setattr(file_module, "UPLOAD_OPERATION_TIMEOUT_SECONDS", 0.01)
    storage = SlowStorage([(200, {})])
    rest = _RESTClient(storage)

    with pytest.raises(TransportError) as error:
        asyncio.run(
            upload_local_files(
                rest,
                plan_id="plan-1",
                file_items=[{"path": str(selected)}],
                contract=_contract(),
            )
        )

    assert error.value.code == "upload_timeout"
    assert error.value.retryable is False
    assert [target for _, target, _ in rest.calls] == ["plans/plan-1/uploads"]


def test_upload_cancellation_and_partial_failure_never_finalize(
    tmp_path: Path,
) -> None:
    root = tmp_path / "approved"
    root.mkdir()
    first = root / "first.bin"
    second = root / "second.bin"
    first.write_bytes(b"a")
    second.write_bytes(b"b")

    cancelled = _RESTClient(_StorageClient(["cancel"]), chunk_size=4)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            upload_local_files(
                cancelled,
                plan_id="plan-1",
                file_items=[{"path": str(first)}],
                contract=_contract(),
            )
        )
    assert [target for _, target, _ in cancelled.calls] == ["plans/plan-1/uploads"]

    partial = _RESTClient(_StorageClient([(200, {}), (500, {})]), chunk_size=4)
    with pytest.raises(TransportError) as failed:
        asyncio.run(
            upload_local_files(
                partial,
                plan_id="plan-1",
                file_items=[{"path": str(first)}, {"path": str(second)}],
                contract=_contract(),
            )
        )
    assert failed.value.code == "upload_failed"
    assert [target for _, target, _ in partial.calls] == ["plans/plan-1/uploads"]


def test_ambiguous_finalization_reads_plan_state_without_replaying(
    tmp_path: Path,
) -> None:
    root = tmp_path / "approved"
    root.mkdir()
    selected = root / "payload.bin"
    selected.write_bytes(b"complete")
    storage = _StorageClient([(308, {"Range": "bytes=0-3"}), (200, {})])

    class AmbiguousFinalizeREST(_RESTClient):
        async def request_json(
            self,
            method: str,
            target: str,
            *,
            body: Any = None,
            max_bytes: int = 0,
            timeout_seconds: float | None = None,
        ) -> tuple[Any, str | None]:
            if target.endswith("/uploads/finalize"):
                self.calls.append((method, target, body))
                raise TransportError(
                    "api_timeout", "The finalization response was lost."
                )
            if method == "GET" and target == "plans/plan-1":
                self.calls.append((method, target, body))
                return (
                    {
                        "id": "plan-1",
                        "uploads_pending": False,
                        "upload_batch_id": UPLOAD_BATCH_ID,
                        "files": [
                            {
                                "ref": "hash:abcdefghijkl",
                                "name": "payload.bin",
                                "filename": "payload.bin",
                                "mimetype": "application/octet-stream",
                                "size": 8,
                            }
                        ],
                    },
                    "request-status",
                )
            return await super().request_json(
                method,
                target,
                body=body,
                max_bytes=max_bytes,
                timeout_seconds=timeout_seconds,
            )

    rest = AmbiguousFinalizeREST(storage)
    result = asyncio.run(
        upload_local_files(
            rest,
            plan_id="plan-1",
            file_items=[{"path": str(selected)}],
            contract=_contract(),
        )
    )

    assert result["plan"]["uploads_pending"] is False
    assert [call[:2] for call in rest.calls] == [
        ("POST", "plans/plan-1/uploads"),
        ("POST", "plans/plan-1/uploads/finalize"),
        ("GET", "plans/plan-1"),
    ]

    class MissingBatchREST(AmbiguousFinalizeREST):
        async def request_json(self, method: str, target: str, **kwargs: Any):
            value, request_id = await super().request_json(method, target, **kwargs)
            if method == "GET" and target == "plans/plan-1":
                value["files"] = []
            return value, request_id

    missing = MissingBatchREST(
        _StorageClient([(308, {"Range": "bytes=0-3"}), (200, {})])
    )
    with pytest.raises(TransportError) as unknown:
        asyncio.run(
            upload_local_files(
                missing,
                plan_id="plan-1",
                file_items=[{"path": str(selected)}],
                contract=_contract(),
            )
        )
    assert unknown.value.code == "upload_finalization_unknown"
    assert sum(target.endswith("/uploads/finalize") for _, target, _ in missing.calls) == 1


def test_ambiguous_finalization_rejects_same_metadata_from_replaced_batch(
    tmp_path: Path,
) -> None:
    root = tmp_path / "approved"
    root.mkdir()
    selected = root / "payload.bin"
    first_bytes = b"AAAA"
    replacement_bytes = b"BBBB"
    assert first_bytes != replacement_bytes
    assert len(first_bytes) == len(replacement_bytes)
    selected.write_bytes(first_bytes)
    storage = _StorageClient([(200, {})])

    class ReplacedBatchREST(_RESTClient):
        async def request_json(
            self,
            method: str,
            target: str,
            *,
            body: Any = None,
            max_bytes: int = 0,
            timeout_seconds: float | None = None,
        ) -> tuple[Any, str | None]:
            if target.endswith("/uploads/finalize"):
                self.calls.append((method, target, body))
                raise TransportError(
                    "api_timeout", "The finalization response was lost."
                )
            if method == "GET" and target == "plans/plan-1":
                self.calls.append((method, target, body))
                return (
                    {
                        "id": "plan-1",
                        "uploads_pending": False,
                        "upload_batch_id": "batch-bbbbbbbbbbbbbbbb",
                        # A racing caller used indistinguishable declaration
                        # metadata but its session received replacement_bytes.
                        "files": [
                            {
                                "ref": "hash:abcdefghijkl",
                                "name": "payload.bin",
                                "filename": "payload.bin",
                                "mimetype": "application/octet-stream",
                                "size": len(replacement_bytes),
                            }
                        ],
                    },
                    "request-status",
                )
            return await super().request_json(
                method,
                target,
                body=body,
                max_bytes=max_bytes,
            )

    rest = ReplacedBatchREST(storage, chunk_size=64)
    with pytest.raises(TransportError) as error:
        asyncio.run(
            upload_local_files(
                rest,
                plan_id="plan-1",
                file_items=[{"path": str(selected)}],
                contract=_contract(),
            )
        )

    assert error.value.code == "upload_finalization_unknown"
    assert UPLOAD_BATCH_ID not in error.value.render()
    assert [call[:2] for call in rest.calls] == [
        ("POST", "plans/plan-1/uploads"),
        ("POST", "plans/plan-1/uploads/finalize"),
        ("GET", "plans/plan-1"),
    ]


def test_replacing_path_after_open_still_uploads_the_open_descriptor(
    tmp_path: Path,
) -> None:
    root = tmp_path / "approved"
    root.mkdir()
    selected = root / "payload.bin"
    selected.write_bytes(b"original")
    replacement = root / "replacement.bin"
    replacement.write_bytes(b"replaced")
    storage = _StorageClient([(200, {})])

    with asyncio.run(OpenedFileBatch.open([{"path": str(selected)}])) as batch:
        os.replace(replacement, selected)
        asyncio.run(
            ResumableUploader(storage).upload(
                batch.files[0],
                index=0,
                session_url=SESSION_URL,
                chunk_size=64,
            )
        )

    assert storage.requests[0]["body"] == b"original"


def test_open_descriptor_rejects_same_size_rewrite_with_restored_mtime(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "approved"
    root.mkdir()
    selected = root / "payload.bin"
    selected.write_bytes(b"original")

    with asyncio.run(OpenedFileBatch.open([{"path": str(selected)}])) as batch:
        opened = batch.files[0]
        metadata = os.fstat(opened.fd)
        selected.write_bytes(b"changed!")
        os.utime(
            selected,
            ns=(metadata.st_atime_ns, metadata.st_mtime_ns),
            follow_symlinks=False,
        )
        # ctime resolution belongs to the host filesystem, not Python's _ns
        # representation. Exercise the metadata branch deterministically.
        current = os.fstat(opened.fd)
        from types import SimpleNamespace

        stat_values = {
            name: getattr(current, name) for name in dir(current) if name.startswith("st_")
        }
        stat_values["st_ctime_ns"] = opened.changed_ns + 1
        real_fstat = os.fstat
        monkeypatch.setattr(
            os, "fstat", lambda fd: SimpleNamespace(**stat_values)
            if fd == opened.fd else real_fstat(fd)
        )
        with pytest.raises(FileBoundaryError) as changed:
            opened.verify_unchanged(index=0)
        assert changed.value.code == "local_file_changed"


def test_rewritten_descriptor_with_identical_metadata_fails_content_identity_check(tmp_path, monkeypatch):
    selected = tmp_path / "payload.bin"
    selected.write_bytes(b"original")
    storage = _StorageClient([(200, {})])
    with asyncio.run(OpenedFileBatch.open([{"path": str(selected)}])) as batch:
        opened = batch.files[0]
        original_stat = os.fstat(opened.fd)
        selected.write_bytes(b"changed!")
        real_fstat = os.fstat
        monkeypatch.setattr(os, "fstat", lambda fd: original_stat
                            if fd == opened.fd else real_fstat(fd))
        opened.verify_unchanged(index=0)
        with pytest.raises(FileBoundaryError) as changed:
            asyncio.run(ResumableUploader(storage).upload(
                opened, index=0, session_url=SESSION_URL, chunk_size=64,
            ))
        assert changed.value.code == "local_file_changed"
        assert storage.requests == []


def test_unlinked_rewritten_descriptor_fails_content_identity_check(
    tmp_path: Path,
) -> None:
    root = tmp_path / "approved"
    root.mkdir()
    selected = root / "payload.bin"
    selected.write_bytes(b"original")
    replacement = root / "replacement.bin"
    replacement.write_bytes(b"new-path")
    storage = _StorageClient([(200, {})])

    with asyncio.run(OpenedFileBatch.open([{"path": str(selected)}])) as batch:
        opened = batch.files[0]
        metadata = os.fstat(opened.fd)
        selected.write_bytes(b"changed!")
        os.utime(
            selected,
            ns=(metadata.st_atime_ns, metadata.st_mtime_ns),
            follow_symlinks=False,
        )
        os.replace(replacement, selected)

        # A path replacement legitimately changes only ctime/link count from
        # the descriptor's perspective, so metadata alone cannot distinguish
        # this combined rewrite-and-unlink attack.
        opened.verify_unchanged(index=0)
        with pytest.raises(FileBoundaryError) as changed:
            asyncio.run(
                ResumableUploader(storage).upload(
                    opened,
                    index=0,
                    session_url=SESSION_URL,
                    chunk_size=64,
                )
            )

    assert changed.value.code == "local_file_changed"
    assert storage.requests == []


def test_complete_long_text_and_late_decision_survive_mcp_presentation():
    early_note = "Initial note: use the western route.\n"
    final_decision = "Final decision: use the eastern route — approved by Zoë.\n"
    full_text = early_note + "Routine site observation; no final decision.\n" * 550
    full_text += final_decision
    raw = {
        "hash": "hash:abcdefghijkl",
        "filename": "site-log.md",
        "mimetype": "text/markdown",
        "summary": "Earlier summary recommends the western route.",
        "content": full_text,
        "original_file": {
            "supported": False,
            "attached": False,
            "reason": "Text content is available directly.",
        },
    }
    # Any unexpected original download fails: this boundary needs no transport
    # operation when the complete extracted text is already present.
    adapter = LagniappeAdapter(
        ConnectionConfig(normalize_site_url("https://example.com"), "test-secret"),
        rest=object(),
    )

    projected = asyncio.run(adapter._project_file_result(raw, {}))
    rendered = _success_result(projected).model_dump(
        mode="json", by_alias=True, exclude_none=True
    )

    structured = rendered["structuredContent"]
    assert structured["hash"] == raw["hash"]
    assert structured["content"] == full_text
    assert structured["content"].endswith(final_decision)
    assert structured["summary"] == raw["summary"]
    assert structured["delivery"] == {"kind": "none"}
    assert structured["original_file"]["attached"] is False
    assert projected.media == ()
    assert len(rendered["content"]) == 1
    assert rendered["content"][0]["type"] == "text"
    assert json.loads(rendered["content"][0]["text"]) == structured
    assert raw["content"] == full_text


def test_opened_batch_skips_rehash_only_for_matching_private_spool(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import hashlib

    spool_dir = tmp_path / "spool"
    spool_dir.mkdir(mode=0o700)
    spool_file = spool_dir / "attachment.bin"
    payload = b"hello world" * 10
    spool_file.write_bytes(payload)
    meta = os.stat(spool_file, follow_symlinks=False)
    precomputed = file_module.PrecomputedFileHash(
        device=meta.st_dev,
        inode=meta.st_ino,
        mode=meta.st_mode,
        size=meta.st_size,
        modified_ns=meta.st_mtime_ns,
        changed_ns=meta.st_ctime_ns,
        link_count=meta.st_nlink,
        block_hashes=(hashlib.sha256(payload).digest(),),
    )

    calls = 0
    original_capture = file_module._capture_descriptor_hashes

    async def counting_capture(*args: Any, **kwargs: Any) -> tuple[bytes, ...]:
        nonlocal calls
        calls += 1
        return await original_capture(*args, **kwargs)

    monkeypatch.setattr(file_module, "_capture_descriptor_hashes", counting_capture)

    # Matching 0o700 spool skips _capture_descriptor_hashes completely.
    with asyncio.run(
        OpenedFileBatch.open(
            [{"path": str(spool_file)}],
            precomputed_hashes={str(spool_file): precomputed},
        )
    ) as batch:
        assert batch.files[0].block_hashes == precomputed.block_hashes
    assert calls == 0

    # Local-path caller (no precomputed_hashes) still runs full TOCTOU hashing.
    with asyncio.run(OpenedFileBatch.open([{"path": str(spool_file)}])) as batch:
        assert batch.files[0].block_hashes == precomputed.block_hashes
    assert calls == 1

    # Non-0o700 parent directory falls back to full TOCTOU hashing.
    os.chmod(spool_dir, 0o755)
    with asyncio.run(
        OpenedFileBatch.open(
            [{"path": str(spool_file)}],
            precomputed_hashes={str(spool_file): precomputed},
        )
    ) as batch:
        assert batch.files[0].block_hashes == precomputed.block_hashes
    assert calls == 2

    # Metadata mismatch falls back to full TOCTOU hashing.
    os.chmod(spool_dir, 0o700)
    stale = file_module.PrecomputedFileHash(
        device=meta.st_dev,
        inode=meta.st_ino,
        mode=meta.st_mode,
        size=meta.st_size + 1,
        modified_ns=meta.st_mtime_ns,
        changed_ns=meta.st_ctime_ns,
        link_count=meta.st_nlink,
        block_hashes=(),
    )
    with asyncio.run(
        OpenedFileBatch.open(
            [{"path": str(spool_file)}],
            precomputed_hashes={str(spool_file): stale},
        )
    ) as batch:
        assert batch.files[0].block_hashes == precomputed.block_hashes
    assert calls == 3


def test_upload_local_files_bound_parallelizes_uploads_and_cancels_on_failure(
    tmp_path: Path,
) -> None:
    root = tmp_path / "approved"
    root.mkdir()
    files = []
    for index in range(6):
        path = root / f"file-{index}.bin"
        path.write_bytes(f"data-{index}".encode())
        files.append({"path": str(path)})

    contract = _contract()
    contract["limits"]["max_files"] = 6

    class ParallelStorage(_StorageClient):
        def __init__(self, *, fail_url_suffix: str | None = None) -> None:
            super().__init__([])
            self.active = 0
            self.max_active = 0
            self.fail_url_suffix = fail_url_suffix
            self.cancelled = 0

        async def send(
            self,
            request: httpx.Request,
            *,
            stream: bool,
            auth: object,
            follow_redirects: bool,
        ) -> httpx.Response:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            try:
                body = b"".join([chunk async for chunk in request.stream])
                await asyncio.sleep(0.02)
                if self.fail_url_suffix and str(request.url).endswith(self.fail_url_suffix):
                    return httpx.Response(500, request=request)
                self.requests.append({"url": str(request.url), "body": body})
                return httpx.Response(200, request=request)
            except asyncio.CancelledError:
                self.cancelled += 1
                raise
            finally:
                self.active -= 1

    storage = ParallelStorage()
    rest = _RESTClient(storage, chunk_size=16)
    result = asyncio.run(
        upload_local_files(
            rest,
            plan_id="plan-1",
            file_items=files,
            contract=contract,
        )
    )
    assert len(result["upload_inventory"]) == 6
    assert 1 < storage.max_active <= file_module._UPLOAD_CONCURRENCY

    failing_storage = ParallelStorage(fail_url_suffix="opaque-1")
    failing_rest = _RESTClient(failing_storage, chunk_size=16)
    with pytest.raises(TransportError) as error:
        asyncio.run(
            upload_local_files(
                failing_rest,
                plan_id="plan-1",
                file_items=files,
                contract=contract,
            )
        )
    assert error.value.code == "upload_failed"
    assert [target for _, target, _ in failing_rest.calls] == ["plans/plan-1/uploads"]
    assert failing_storage.active == 0


def test_descriptor_chunk_stream_yields_between_blocks(tmp_path: Path) -> None:
    payload = b"a" * (file_module._READ_BLOCK_BYTES * 2 + 17)
    target = tmp_path / "large.bin"
    target.write_bytes(payload)

    async def scenario() -> tuple[bytes, int]:
        other_ticks = 0
        stop = False

        async def ticker() -> None:
            nonlocal other_ticks
            while not stop:
                other_ticks += 1
                await asyncio.sleep(0)

        with await OpenedFileBatch.open([{"path": str(target)}]) as batch:
            stream = file_module._DescriptorChunkStream(
                batch.files[0], 0, len(payload), index=0
            )
            task = asyncio.create_task(ticker())
            received = bytearray()
            async for chunk in stream:
                received.extend(chunk)
            stop = True
            await task
            return bytes(received), other_ticks

    received, other_ticks = asyncio.run(scenario())
    assert received == payload
    assert other_ticks >= 2
