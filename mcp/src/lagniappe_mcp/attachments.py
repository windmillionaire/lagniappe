"""Bounded ChatGPT attachment spooling before the existing upload workflow."""

import asyncio
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from contextvars import ContextVar
import hashlib
import ipaddress
import mimetypes
import os
from pathlib import Path
import re
import socket
import tempfile
from typing import Protocol
import unicodedata
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from lagniappe_mcp.errors import AdapterError
from lagniappe_mcp.files import PrecomputedFileHash, _READ_BLOCK_BYTES
from lagniappe_mcp.limits import MAX_UPLOAD_FILES
from lagniappe_mcp.rest import _raw_chunks


class _ClientFactory(Protocol):
    def __call__(self, *, trust_env: bool, follow_redirects: bool) -> httpx.AsyncClient: ...


_MAX_REDIRECTS = 3
_ATTACHMENT_DOWNLOAD_CONCURRENCY = 4


class _ByteBudget:
    """Track total spooled bytes atomically across concurrent downloads."""

    def __init__(self, limit: int) -> None:
        self.remaining = limit
        self._consumed: dict[int, int] = {}

    def consume(self, index: int, amount: int) -> None:
        if amount > self.remaining:
            raise AdapterError(
                "file_too_large",
                "The attachment exceeds the remaining upload limit.",
            )
        self.remaining -= amount
        self._consumed[index] = self._consumed.get(index, 0) + amount

    def finalize(self, index: int, count: int) -> None:
        already = self._consumed.pop(index, 0)
        delta = count - already
        if delta > 0:
            self.consume(index, delta)

    def release(self, index: int) -> None:
        self.remaining += self._consumed.pop(index, 0)


class _RollingBlockHasher:
    """Compute fixed 64 KiB SHA-256 block digests matching files.py."""

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._digests: list[bytes] = []

    def update(self, chunk: bytes) -> None:
        view = memoryview(chunk)
        offset = 0
        while offset < len(view):
            needed = _READ_BLOCK_BYTES - len(self._buffer)
            take = min(needed, len(view) - offset)
            self._buffer.extend(view[offset : offset + take])
            offset += take
            if len(self._buffer) == _READ_BLOCK_BYTES:
                self._digests.append(hashlib.sha256(self._buffer).digest())
                self._buffer.clear()

    def finish(self) -> tuple[bytes, ...]:
        if self._buffer:
            self._digests.append(hashlib.sha256(self._buffer).digest())
            self._buffer.clear()
        return tuple(self._digests)


_ACTIVE_BUDGET: ContextVar[_ByteBudget | None] = ContextVar(
    "lagniappe_mcp_attachment_budget", default=None
)
_ACTIVE_HASH_SINK: ContextVar[dict[str, PrecomputedFileHash] | None] = ContextVar(
    "lagniappe_mcp_attachment_hashes", default=None
)


async def pinned_url(url: object) -> tuple[str, str]:
    """Validate every DNS answer, then connect to an IP with the original TLS name."""
    try:
        if not isinstance(url, str) or not 1 <= len(url) <= 8192:
            raise ValueError()
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in {None, 443}
            or "#" in url
            or "\\" in url
            or any(ord(char) <= 32 or ord(char) == 127 for char in url)
            or parsed.hostname.endswith(".")
            or "%" in parsed.netloc
        ):
            raise ValueError()
        hostname = parsed.hostname.encode("idna").decode("ascii")
        answers = await asyncio.wait_for(
            asyncio.get_running_loop().getaddrinfo(
                hostname, 443, type=socket.SOCK_STREAM
            ),
            5,
        )
        addresses = {ipaddress.ip_address(answer[4][0]) for answer in answers}
        if not addresses or any(
            not address.is_global
            or address.is_multicast
            or (
                isinstance(address, ipaddress.IPv6Address)
                and (
                    address.ipv4_mapped is not None
                    or address.sixtofour is not None
                    or address.teredo is not None
                )
            )
            for address in addresses
        ):
            raise ValueError()
        address = sorted(addresses, key=lambda value: (value.version, str(value)))[0]
        host = f"[{address}]" if address.version == 6 else str(address)
        return urlunsplit(
            ("https", host, parsed.path or "/", parsed.query, "")
        ), hostname
    except (ValueError, UnicodeError, OSError, TimeoutError):
        raise AdapterError(
            "unsafe_attachment_url",
            "The attachment download address could not be safely used. Reattach the file and try again.",
        ) from None


def attachment_name(item: Mapping[str, str], index: int, content_type: str) -> str:
    raw = item.get("file_name") or ""
    name = unicodedata.normalize("NFC", raw.replace("\\", "/").rsplit("/", 1)[-1])
    name = "".join(
        char for char in name if not unicodedata.category(char).startswith("C")
    )
    name = name.strip(" .")
    if not name or name in {".", ".."}:
        media_type = (
            (item.get("mime_type") or content_type).split(";", 1)[0].strip().casefold()
        )
        name = f"attachment-{index + 1}" + (
            mimetypes.guess_extension(media_type, strict=False) or ".bin"
        )
    # Match the local uploader's filename policy. Transport MIME hints never
    # override its extension-based declarations or the existing API validation.
    suffix = Path(name).suffix[:20]
    stem = name[: -len(suffix)] if suffix else name
    while len((stem + suffix).encode("utf-8")) > 240:
        stem = stem[:-1]
    return stem + suffix


async def download_attachment(
    item: Mapping[str, str], directory: Path, index: int, *,
    cap: int, client_factory: _ClientFactory = httpx.AsyncClient,
) -> tuple[Path, int]:
    current, seen = item["download_url"], set()
    for redirect_count in range(_MAX_REDIRECTS + 1):
        if current in seen:
            raise AdapterError(
                "attachment_redirect",
                "The attachment could not be downloaded. Reattach it and try again.",
            )
        seen.add(current)
        address_url, hostname = await pinned_url(current)
        # A fresh, credential-free pool for each host also prevents TLS-session
        # reuse between unrelated hosts sharing a resolved address.
        async with client_factory(trust_env=False, follow_redirects=False) as client:
            request = httpx.Request(
                "GET",
                address_url,
                headers={"Host": hostname, "Accept-Encoding": "identity"},
                extensions={
                    "sni_hostname": hostname,
                    "timeout": {"connect": 5, "read": 15, "write": 15, "pool": 5},
                },
            )
            response = None
            try:
                response = await client.send(
                    request, stream=True, auth=None, follow_redirects=False
                )
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if not location or redirect_count == _MAX_REDIRECTS:
                        raise AdapterError(
                            "attachment_redirect",
                            "The attachment exceeded the download redirect limit.",
                        )
                    current = urljoin(current, location)
                    continue
                if response.status_code in {401, 403, 404, 410}:
                    raise AdapterError(
                        "attachment_expired",
                        "The attachment link expired or is unavailable. Reattach the file to this conversation and retry the existing Plan.",
                        retryable=True,
                    )
                if response.status_code != 200 or response.headers.get(
                    "content-encoding", "identity"
                ).casefold() not in {"", "identity"}:
                    raise AdapterError(
                        "attachment_download_failed",
                        "The attachment host did not return an uncompressed file.",
                    )
                budget = _ACTIVE_BUDGET.get()
                hash_sink = _ACTIVE_HASH_SINK.get()
                declared = response.headers.get("content-length")
                if declared is not None and (
                    not re.fullmatch(r"[0-9]{1,20}", declared)
                    or int(declared) > cap
                    or (budget is not None and int(declared) > budget.remaining)
                ):
                    raise AdapterError(
                        "file_too_large",
                        "The attachment exceeds the remaining upload limit.",
                    )
                path = directory / attachment_name(
                    item, index, response.headers.get("content-type", "")
                )
                count = 0
                hasher = _RollingBlockHasher() if hash_sink is not None else None
                try:
                    with path.open("xb") as spool:
                        async for chunk in _raw_chunks(response):
                            if len(chunk) > cap - count:
                                raise AdapterError(
                                    "file_too_large",
                                    "The attachment exceeds the remaining upload limit.",
                                )
                            if budget is not None:
                                budget.consume(index, len(chunk))
                            count += len(chunk)
                            spool.write(chunk)
                            if hasher is not None:
                                hasher.update(chunk)
                            await asyncio.sleep(0)
                        if count == 0:
                            raise AdapterError(
                                "empty_attachment",
                                "Empty attachments cannot be uploaded.",
                            )
                        if declared is not None and count != int(declared):
                            raise AdapterError(
                                "attachment_incomplete",
                                "The attachment download was incomplete. Reattach it and retry.",
                                retryable=True,
                            )
                        if hash_sink is not None and hasher is not None:
                            spool.flush()
                            meta = os.fstat(spool.fileno())
                            hash_sink[str(path)] = PrecomputedFileHash(
                                device=meta.st_dev,
                                inode=meta.st_ino,
                                mode=meta.st_mode,
                                size=meta.st_size,
                                modified_ns=meta.st_mtime_ns,
                                changed_ns=meta.st_ctime_ns,
                                link_count=meta.st_nlink,
                                block_hashes=hasher.finish(),
                            )
                except BaseException:
                    if hash_sink is not None:
                        hash_sink.pop(str(path), None)
                    if budget is not None:
                        budget.release(index)
                    path.unlink(missing_ok=True)
                    raise
                return path, count
            except httpx.HTTPError:
                raise AdapterError(
                    "attachment_download_failed",
                    "The attachment download failed. Reattach the file and retry.",
                    retryable=True,
                ) from None
            finally:
                if response is not None:
                    await response.aclose()
    raise AdapterError(
        "attachment_redirect", "The attachment exceeded the download redirect limit."
    )


@asynccontextmanager
async def spool_attachments(
    items: list[dict[str, str]],
    *,
    max_file_bytes: int,
    max_total_bytes: int,
    hashes_out: dict[str, PrecomputedFileHash] | None = None,
) -> AsyncGenerator[list[dict[str, str]]]:
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_UPLOAD_FILES:
        raise AdapterError(
            "invalid_attachments",
            f"Choose between 1 and {MAX_UPLOAD_FILES} attachments.",
        )
    ids = [item["file_id"] for item in items]
    urls = [item["download_url"] for item in items]
    if len(set(ids)) != len(ids) or len(set(urls)) != len(urls):
        raise AdapterError(
            "duplicate_attachment", "An attachment was selected more than once."
        )
    with tempfile.TemporaryDirectory(prefix="lagniappe-mcp-") as temporary:
        budget = _ByteBudget(max_total_bytes)
        semaphore = asyncio.Semaphore(_ATTACHMENT_DOWNLOAD_CONCURRENCY)
        results: list[dict[str, str] | None] = [None] * len(items)
        budget_token = _ACTIVE_BUDGET.set(budget)
        hash_token = (
            _ACTIVE_HASH_SINK.set(hashes_out) if hashes_out is not None else None
        )
        try:
            async def fetch_one(index: int, item: dict[str, str]) -> None:
                async with semaphore:
                    directory = Path(temporary) / str(index)
                    directory.mkdir(mode=0o700)
                    cap = min(max_file_bytes, budget.remaining)
                    path, count = await download_attachment(
                        item, directory, index, cap=cap
                    )
                    budget.finalize(index, count)
                    results[index] = {"path": str(path)}

            tasks = [
                asyncio.create_task(fetch_one(index, item))
                for index, item in enumerate(items)
            ]
            try:
                await asyncio.gather(*tasks)
            except BaseException:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                raise
        finally:
            _ACTIVE_BUDGET.reset(budget_token)
            if hash_token is not None:
                _ACTIVE_HASH_SINK.reset(hash_token)
        yield [entry for entry in results if entry is not None]
