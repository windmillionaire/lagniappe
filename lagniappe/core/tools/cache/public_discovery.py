"""Revisioned Redis caches for anonymous public discovery surfaces."""

from collections.abc import Callable
from typing import NotRequired, TypedDict, cast

import json

from redis.exceptions import WatchError

from lagniappe.core.exceptions import capture

from .core import cache
from .keys import Keys


from config.public_pages import PublicHomeLink


class DirectoryPage(TypedDict):
    path: str
    title: str
    description: NotRequired[str | None]
    order: NotRequired[int | None]
    kind: NotRequired[str]


class DirectoryGroup(TypedDict):
    id: str
    name: str
    pages: list[DirectoryPage]


class FeedItem(TypedDict):
    path: str
    title: str
    summary: str | None
    published: str
    updated: str
    kind: str


class DirectorySnapshot(TypedDict):
    schema: int
    site_directory: bool
    site_indexing: bool
    feed_enabled: bool
    home_intro: str
    home_links: list[PublicHomeLink]
    groups: list[DirectoryGroup]
    sitemap_paths: list[str]
    feed_items: list[FeedItem]


PUBLIC_DIRECTORY_SCHEMA = 3
PUBLIC_DIRECTORY_TTL_SECONDS = 15 * 60
PUBLIC_FEED_TTL_SECONDS = 15 * 60
SITEMAP_TTL_SECONDS = 60 * 60
PUBLIC_DISCOVERY_EPOCH_TTL_SECONDS = 7 * 24 * 60 * 60


def _sitemap_cache_key(public_manual):
    return f"{Keys.SITEMAP.value}:MANUAL:{int(bool(public_manual))}"


def _decode_directory(value: str | bytes) -> DirectorySnapshot | None:
    if isinstance(value, bytes):
        value = value.decode("utf-8")
    try:
        snapshot = json.loads(value)
    except (TypeError, ValueError, UnicodeDecodeError):
        return None
    if (
        not isinstance(snapshot, dict)
        or snapshot.get("schema") != PUBLIC_DIRECTORY_SCHEMA
        or not isinstance(snapshot.get("site_directory"), bool)
        or not isinstance(snapshot.get("site_indexing"), bool)
        or not isinstance(snapshot.get("feed_enabled"), bool)
        or not isinstance(snapshot.get("home_intro"), str)
        or not isinstance(snapshot.get("home_links"), list)
        or not isinstance(snapshot.get("groups"), list)
        or not isinstance(snapshot.get("sitemap_paths"), list)
        or not all(isinstance(path, str) for path in snapshot["sitemap_paths"])
        or not isinstance(snapshot.get("feed_items"), list)
    ):
        return None
    for link in snapshot["home_links"]:
        if (
            not isinstance(link, dict)
            or not isinstance(link.get("label"), str)
            or not isinstance(link.get("url"), str)
        ):
            return None
    for group in snapshot["groups"]:
        if (
            not isinstance(group, dict)
            or not isinstance(group.get("id"), str)
            or not isinstance(group.get("name"), str)
            or not isinstance(group.get("pages"), list)
        ):
            return None
        for page in group["pages"]:
            if (
                not isinstance(page, dict)
                or not isinstance(page.get("path"), str)
                or not isinstance(page.get("title"), str)
                or (
                    page.get("description") is not None
                    and not isinstance(page.get("description"), str)
                )
                or (
                    page.get("order") is not None
                    and (
                        isinstance(page.get("order"), bool)
                        or not isinstance(page.get("order"), int)
                    )
                )
                or (
                    page.get("kind") is not None
                    and not isinstance(page.get("kind"), str)
                )
            ):
                return None
    for item in snapshot["feed_items"]:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("path"), str)
            or not isinstance(item.get("title"), str)
            or (
                item.get("summary") is not None
                and not isinstance(item.get("summary"), str)
            )
            or not isinstance(item.get("published"), str)
            or not isinstance(item.get("updated"), str)
            or not isinstance(item.get("kind"), str)
        ):
            return None
    return cast(DirectorySnapshot, snapshot)  # Every nested field is validated above.


def _cached_revision[T: (str, DirectorySnapshot)](
    key: str,
    builder: Callable[[], T],
    *,
    ttl: int,
    encode: Callable[[T], str],
    decode: Callable[[str | bytes], T | None],
    operation: str,
) -> T:
    try:
        cached = cache.redis.get(key)
    except Exception as error:
        capture(error, context={"operation": f"{operation}-read"})
        return builder()
    if cached:
        decoded = decode(cached)
        if decoded is not None:
            return decoded

    for _attempt in range(2):
        value: T | None = None
        builder_failed = False
        try:
            with cache.redis.pipeline() as pipe:
                pipe.watch(Keys.PUBLIC_DISCOVERY_EPOCH.value)
                try:
                    value = builder()
                except Exception:
                    builder_failed = True
                    raise
                pipe.multi()
                pipe.setex(key, ttl, encode(value))
                pipe.execute()
                return value
        except WatchError:
            continue
        except Exception as error:
            if builder_failed:
                raise
            capture(error, context={"operation": f"{operation}-publish"})
            return value if value is not None else builder()
    return builder()


def cached_public_directory(
    builder: Callable[[], DirectorySnapshot],
) -> DirectorySnapshot:
    """Return a privacy-bounded public catalog, rebuilding it after its TTL."""
    return _cached_revision(
        Keys.PUBLIC_DIRECTORY.value,
        builder,
        ttl=PUBLIC_DIRECTORY_TTL_SECONDS,
        encode=lambda value: json.dumps(value, separators=(",", ":"), sort_keys=True),
        decode=_decode_directory,
        operation="public-directory-cache",
    )


def cached_public_feed(builder: Callable[[], str]) -> str:
    """Return cached Atom XML, publishing newly built XML only for a stable epoch."""
    return _cached_revision(
        Keys.PUBLIC_FEED.value,
        builder,
        ttl=PUBLIC_FEED_TTL_SECONDS,
        encode=lambda value: value,
        decode=lambda value: (
            value.decode("utf-8") if isinstance(value, bytes) else value
        ),
        operation="public-feed-cache",
    )


def cached_sitemap(builder: Callable[[], str], *, public_manual: bool = False) -> str:
    """Return cached XML, publishing newly built XML only for a stable epoch."""
    return _cached_revision(
        _sitemap_cache_key(public_manual),
        builder,
        ttl=SITEMAP_TTL_SECONDS,
        encode=lambda value: value,
        decode=lambda value: (
            value.decode("utf-8") if isinstance(value, bytes) else value
        ),
        operation="public-sitemap-cache",
    )


def invalidate_public_discovery() -> bool:
    """Expire cached discovery outputs without blocking the durable mutation."""
    from lagniappe.core.tools.site import public_documents

    public_documents.clear_rendered_document_cache()
    try:
        with cache.redis.pipeline() as pipe:
            pipe.incr(Keys.PUBLIC_DISCOVERY_EPOCH.value)
            pipe.expire(
                Keys.PUBLIC_DISCOVERY_EPOCH.value,
                PUBLIC_DISCOVERY_EPOCH_TTL_SECONDS,
            )
            pipe.delete(
                Keys.PUBLIC_DIRECTORY.value,
                Keys.PUBLIC_FEED.value,
                _sitemap_cache_key(False),
                _sitemap_cache_key(True),
            )
            pipe.execute()
        return True
    except Exception as error:
        capture(error, context={"operation": "public-discovery-invalidate"})
        return False
