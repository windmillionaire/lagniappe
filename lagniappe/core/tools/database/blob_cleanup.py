"""Parallel inline and Cloud Tasks-backed post-commit Cloud Storage blob cleanup."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Literal, Protocol, TypedDict
from uuid import uuid4

from flask import has_request_context, url_for
from google.api_core import exceptions as google_exceptions

from lagniappe import CONFIG
from lagniappe.core import exceptions
from lagniappe.core.tools.services import task_queue

from . import assets as storage_assets
from .core import DATA, DataServices

ASYNC_BLOB_DELETE_THRESHOLD = 5
BLOB_DELETE_TASK_CHUNK_SIZE = 100
BLOB_DELETE_MAX_TASK_ITEMS = 200
BLOB_DELETE_WORKERS = 8
MAX_BLOB_PATH_LENGTH = 1024
ALLOWED_VISIBILITIES = frozenset({"private", "public"})


class GenerationBlobDelete(TypedDict):
    """Exact blob generation deletion entry safe for Cloud Tasks serialization."""

    path: str
    visibility: Literal["private", "public"]
    generation: int


def validate_blob_path(value: object) -> str | None:
    """Return a normalized relative Cloud Storage path, or None if invalid."""
    if not isinstance(value, str):
        return None
    path = value.strip()
    if (
        not path
        or len(path) > MAX_BLOB_PATH_LENGTH
        or path.startswith("/")
        or "\\" in path
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in path)
        or ".." in path.split("/")
    ):
        return None
    return path


def normalize_generation_delete(item: object) -> GenerationBlobDelete | None:
    """Validate and normalize one generation-qualified blob delete payload."""
    if not isinstance(item, dict):
        return None
    path = validate_blob_path(item.get("path"))
    visibility = item.get("visibility")
    raw_generation = item.get("generation")
    if (
        path is None
        or not isinstance(visibility, str)
        or visibility not in ALLOWED_VISIBILITIES
        or isinstance(raw_generation, bool)
    ):
        return None
    if isinstance(raw_generation, int):
        generation = raw_generation
    elif isinstance(raw_generation, str) and raw_generation.strip().isdigit():
        generation = int(raw_generation.strip())
    else:
        return None
    if generation < 0:
        return None
    return {
        "path": path,
        "visibility": "public" if visibility == "public" else "private",
        "generation": generation,
    }


def _dedupe_paths(paths: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for raw in paths:
        if not raw or not isinstance(raw, str):
            continue
        if raw not in seen:
            seen.add(raw)
            result.append(raw)
    return result


def _dedupe_generation_deletes(
    items: Sequence[GenerationBlobDelete],
) -> list[GenerationBlobDelete]:
    seen: set[tuple[str, str, int]] = set()
    result: list[GenerationBlobDelete] = []
    for item in items:
        normalized = normalize_generation_delete(item)
        if normalized is None:
            continue
        key = (normalized["visibility"], normalized["path"], normalized["generation"])
        if key not in seen:
            seen.add(key)
            result.append(normalized)
    return result


def _resolve_worker_endpoint() -> str | None:
    if not getattr(CONFIG, "TASK_QUEUE_ENABLED", CONFIG.production):
        return None
    if not has_request_context():
        return None
    try:
        return url_for("process.delete_blobs", _external=True)
    except RuntimeError:
        return None


class _BlobBucket(Protocol):
    def delete_blobs(
        self, blobs: list[str], *, on_error: Callable[[object], None] | None = None
    ) -> object: ...


class _BlobDeleteChunk(TypedDict):
    private_paths: list[str]
    public_paths: list[str]
    generation_deletes: list[GenerationBlobDelete]


def _chunk_operations(
    private_paths: Sequence[str],
    public_paths: Sequence[str],
    generation_deletes: Sequence[GenerationBlobDelete],
) -> list[_BlobDeleteChunk]:
    tagged: list[tuple[Literal["private", "public", "gen"], str | GenerationBlobDelete]] = [
        ("private", path) for path in private_paths
    ]
    tagged.extend(("public", path) for path in public_paths)
    tagged.extend(("gen", item) for item in generation_deletes)

    chunks: list[_BlobDeleteChunk] = []
    for offset in range(0, len(tagged), BLOB_DELETE_TASK_CHUNK_SIZE):
        batch = tagged[offset : offset + BLOB_DELETE_TASK_CHUNK_SIZE]
        chunk_private = [
            val for kind, val in batch if kind == "private" and isinstance(val, str)
        ]
        chunk_public = [
            val for kind, val in batch if kind == "public" and isinstance(val, str)
        ]
        chunk_gen = [
            val for kind, val in batch if kind == "gen" and isinstance(val, dict)
        ]
        if chunk_private or chunk_public or chunk_gen:
            chunks.append(
                {
                    "private_paths": chunk_private,
                    "public_paths": chunk_public,
                    "generation_deletes": chunk_gen,
                }
            )
    return chunks


def _enqueue_blob_cleanup(
    endpoint: str,
    private_paths: Sequence[str],
    public_paths: Sequence[str],
    generation_deletes: Sequence[GenerationBlobDelete],
) -> tuple[list[str], list[str], list[GenerationBlobDelete]]:
    fallback_private: list[str] = []
    fallback_public: list[str] = []
    fallback_gen: list[GenerationBlobDelete] = []

    for chunk in _chunk_operations(private_paths, public_paths, generation_deletes):
        payload: dict[str, object] = {}
        if chunk["private_paths"]:
            payload["private_paths"] = chunk["private_paths"]
        if chunk["public_paths"]:
            payload["public_paths"] = chunk["public_paths"]
        if chunk["generation_deletes"]:
            payload["generation_deletes"] = chunk["generation_deletes"]
        enqueued = False
        try:
            task_identity = task_queue.create_task(
                endpoint,
                payload,
                task_id=f"delete-blobs-{uuid4().hex}",
                dispatch_deadline_seconds=300,
            )
            enqueued = bool(task_identity)
        except Exception as error:
            exceptions.capture(
                error,
                context={
                    "operation": "enqueue-blob-delete",
                    "count": (
                        len(chunk["private_paths"])
                        + len(chunk["public_paths"])
                        + len(chunk["generation_deletes"])
                    ),
                },
            )
        if not enqueued:
            fallback_private.extend(chunk["private_paths"])
            fallback_public.extend(chunk["public_paths"])
            fallback_gen.extend(chunk["generation_deletes"])

    return fallback_private, fallback_public, fallback_gen


def _delete_bucket_paths(bucket: _BlobBucket, paths: Sequence[str]) -> list[str]:
    if not paths:
        return []
    errors: list[str] = []

    def record_error(error: object) -> None:
        errors.append(str(error))

    delete_one = getattr(bucket, "delete_blob", None)
    if len(paths) == 1 or not callable(delete_one):
        bucket.delete_blobs(list(paths), on_error=record_error)
        return errors

    def _remove(path: str) -> str | None:
        try:
            delete_one(path)
            return None
        except google_exceptions.NotFound:
            return None
        except Exception as error:
            return str(error)

    workers = min(BLOB_DELETE_WORKERS, len(paths))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for failure in executor.map(_remove, paths):
            if failure is not None:
                errors.append(failure)
    return errors


def _delete_generation_items(
    items: Sequence[GenerationBlobDelete],
) -> list[str]:
    if not items:
        return []
    errors: list[str] = []

    def _remove(item: GenerationBlobDelete) -> str | None:
        try:
            storage_assets.delete_file_generation(
                item["path"],
                item["visibility"],
                item["generation"],
            )
            return None
        except Exception as error:
            return str(error)

    if len(items) == 1:
        failure = _remove(items[0])
        if failure is not None:
            errors.append(failure)
        return errors

    workers = min(BLOB_DELETE_WORKERS, len(items))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for failure in executor.map(_remove, items):
            if failure is not None:
                errors.append(failure)
    return errors


def delete_blobs(
    private_paths: Sequence[str] = (),
    public_paths: Sequence[str] = (),
    *,
    generation_deletes: Sequence[GenerationBlobDelete] = (),
    allow_async: bool = True,
    data_services: DataServices | None = None,
) -> list[str]:
    """Delete post-commit storage blobs, offloading large batches to Cloud Tasks."""
    private = _dedupe_paths(private_paths)
    public = _dedupe_paths(public_paths)
    gen_deletes = _dedupe_generation_deletes(generation_deletes)

    total = len(private) + len(public) + len(gen_deletes)
    if total == 0:
        return []

    if allow_async and total > ASYNC_BLOB_DELETE_THRESHOLD:
        endpoint = _resolve_worker_endpoint()
        if endpoint:
            private, public, gen_deletes = _enqueue_blob_cleanup(
                endpoint, private, public, gen_deletes
            )
            if not private and not public and not gen_deletes:
                return []

    services = data_services if data_services is not None else DATA
    errors: list[str] = []
    if private:
        errors.extend(_delete_bucket_paths(services.private_bucket, private))
    if public:
        errors.extend(_delete_bucket_paths(services.public_bucket, public))
    if gen_deletes:
        errors.extend(_delete_generation_items(gen_deletes))
    return errors
