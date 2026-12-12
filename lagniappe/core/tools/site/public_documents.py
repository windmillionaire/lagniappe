"""Compile public documents and identify the page images embedded in them."""

from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
import json
import re
import threading
from typing import TYPE_CHECKING, TypedDict, cast
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from lagniappe.core.definitions.asset import ImageAsset
    from lagniappe.core.entities.page import Page

from bs4 import BeautifulSoup

from lagniappe import CONFIG
from lagniappe.core.properties.page_public import normalize_public_settings
from lagniappe.core.tools.cache.core import cache
from lagniappe.core.tools.cache.keys import Keys
from lagniappe.core.tools.files.html import (
    SafeHTML,
    public_toc_headings,
    sanitize_public_document_html,
    strip_tags,
)
from lagniappe.core.tools.mentions.content import sanitize_mentions


MAX_PUBLIC_IMAGE_ALT = 500
PUBLIC_DOCUMENT_IMAGES_CACHE_LIMIT = 256
PUBLIC_DOCUMENT_IMAGES_TTL_SECONDS = 15 * 60
PUBLIC_RENDERED_DOCUMENT_CACHE_LIMIT = 64
PUBLIC_RENDERED_DOCUMENT_CACHE_MAX_BYTES = 8 * 1024 * 1024
PUBLIC_RENDERED_DOCUMENT_MAX_ENTRY_BYTES = 2 * 1024 * 1024

_DOCUMENT_IMAGE_NAMES_LOCK = threading.Lock()
_DOCUMENT_IMAGE_NAMES_CACHE: OrderedDict[tuple[str, str], frozenset[str]] = OrderedDict()

type _RenderedDocumentCacheKey = tuple[
    str,
    str,
    str,
    tuple[str, str],
    tuple[tuple[str, str, str, str, str], ...],
]


@dataclass(frozen=True)
class _CompiledPublicDocument:
    """Cached sanitized public HTML and derived metadata for an immutable document revision."""

    document: SafeHTML
    candidates: tuple[DocumentImage, ...]
    toc: tuple[TocHeading, ...]
    fallback_description: str
    size_bytes: int


_RENDERED_DOCUMENT_LOCK = threading.Lock()
_RENDERED_DOCUMENT_CACHE: OrderedDict[
    _RenderedDocumentCacheKey, _CompiledPublicDocument
] = OrderedDict()
_RENDERED_DOCUMENT_TOTAL_BYTES = 0


class TocHeading(TypedDict):
    id: str
    text: str
    level: int


@dataclass(frozen=True)
class DocumentImage:
    """One page-owned image that is actually embedded in its document."""

    name: str
    url: str
    alt: str
    content_type: str
    fingerprint: str | None
    extension: str | None


def _asset_url_key(value: object) -> tuple[str, str] | None:
    """Match embedded assets by authority and path, ignoring version queries."""
    try:
        parsed = urlsplit(str(value or ""))
    except ValueError:
        return None
    return (parsed.netloc, parsed.path) if parsed.path else None


def bounded_image_alt(value: object) -> str:
    value = re.sub(r"[\x00-\x1f\x7f]", "", str(value or "")).strip()
    return value[:MAX_PUBLIC_IMAGE_ALT]


def _page_image_assets(page: Page) -> dict[str, ImageAsset]:
    assets: dict[str, ImageAsset] = {}
    for name, definition in page.assets.items():
        if not name.startswith("image_") or definition.get("type") != "image":
            continue
        asset = page.get_asset(name)
        if asset:
            assets[name] = cast("ImageAsset", asset)
    return assets


def _document_image_cache_key(page: Page) -> tuple[str, str] | None:
    page_key = getattr(page, "urlsafe_key", None)
    document = getattr(getattr(page, "properties", None), "document", None)
    doc_fingerprint = getattr(document, "fingerprint", None)
    if (
        isinstance(page_key, str)
        and page_key
        and isinstance(doc_fingerprint, str)
        and doc_fingerprint
    ):
        return (page_key, doc_fingerprint)
    return None


def clear_rendered_document_cache() -> None:
    """Clear the in-process rendered public document LRU cache."""
    global _RENDERED_DOCUMENT_TOTAL_BYTES
    with _RENDERED_DOCUMENT_LOCK:
        _RENDERED_DOCUMENT_CACHE.clear()
        _RENDERED_DOCUMENT_TOTAL_BYTES = 0


def clear_document_image_cache() -> None:
    """Clear the in-process public document image allowlist and rendered caches."""
    with _DOCUMENT_IMAGE_NAMES_LOCK:
        _DOCUMENT_IMAGE_NAMES_CACHE.clear()
    clear_rendered_document_cache()


def _document_version_token(page: Page) -> str | None:
    document = getattr(getattr(page, "properties", None), "document", None)
    doc_fingerprint = getattr(document, "fingerprint", None)
    doc_asset = page.get_asset("document") if hasattr(page, "get_asset") else None
    doc_generation = getattr(doc_asset, "generation", None)
    parts = [
        part
        for raw in (doc_generation, doc_fingerprint)
        if (part := (str(raw).strip() if raw is not None else ""))
    ]
    return ":".join(parts) if parts else None


def _rendered_document_cache_key(
    page: Page, public_origin: str | None
) -> _RenderedDocumentCacheKey | None:
    if not public_origin:
        return None
    page_key = getattr(page, "urlsafe_key", None)
    public_id = getattr(page, "public_id", None) or getattr(page, "db", {}).get(
        "public_id"
    )
    doc_version = _document_version_token(page)
    if (
        not isinstance(page_key, str)
        or not page_key
        or not isinstance(public_id, str)
        or not public_id
        or not doc_version
    ):
        return None
    parsed_origin = urlsplit(str(public_origin))
    if not parsed_origin.scheme or not parsed_origin.netloc:
        return None
    raw_assets = getattr(page, "assets", None)
    image_signature = (
        tuple(
            sorted(
                (
                    str(name),
                    str(definition.get("path") or ""),
                    str(definition.get("visibility") or ""),
                    str(definition.get("fingerprint") or ""),
                    str(definition.get("generation") or ""),
                )
                for name, definition in raw_assets.items()
                if isinstance(name, str)
                and name.startswith("image_")
                and isinstance(definition, Mapping)
                and definition.get("type") == "image"
            )
        )
        if isinstance(raw_assets, Mapping)
        else ()
    )
    return (
        page_key,
        public_id,
        doc_version,
        (parsed_origin.scheme, parsed_origin.netloc),
        image_signature,
    )


def _read_rendered_document(
    cache_key: _RenderedDocumentCacheKey,
) -> _CompiledPublicDocument | None:
    with _RENDERED_DOCUMENT_LOCK:
        cached = _RENDERED_DOCUMENT_CACHE.get(cache_key)
        if cached is not None:
            _RENDERED_DOCUMENT_CACHE.move_to_end(cache_key)
        return cached


def _store_rendered_document(
    cache_key: _RenderedDocumentCacheKey,
    compiled: _CompiledPublicDocument,
) -> None:
    global _RENDERED_DOCUMENT_TOTAL_BYTES
    size = compiled.size_bytes
    if (
        size <= 0
        or size > PUBLIC_RENDERED_DOCUMENT_MAX_ENTRY_BYTES
        or size > PUBLIC_RENDERED_DOCUMENT_CACHE_MAX_BYTES
    ):
        return
    with _RENDERED_DOCUMENT_LOCK:
        existing = _RENDERED_DOCUMENT_CACHE.pop(cache_key, None)
        if existing is not None:
            _RENDERED_DOCUMENT_TOTAL_BYTES -= existing.size_bytes
        while _RENDERED_DOCUMENT_CACHE and (
            len(_RENDERED_DOCUMENT_CACHE) >= PUBLIC_RENDERED_DOCUMENT_CACHE_LIMIT
            or _RENDERED_DOCUMENT_TOTAL_BYTES + size
            > PUBLIC_RENDERED_DOCUMENT_CACHE_MAX_BYTES
        ):
            _, evicted = _RENDERED_DOCUMENT_CACHE.popitem(last=False)
            _RENDERED_DOCUMENT_TOTAL_BYTES -= evicted.size_bytes
        _RENDERED_DOCUMENT_CACHE[cache_key] = compiled
        _RENDERED_DOCUMENT_TOTAL_BYTES += size


def _store_local_image_names(
    cache_key: tuple[str, str], names: frozenset[str]
) -> None:
    with _DOCUMENT_IMAGE_NAMES_LOCK:
        _DOCUMENT_IMAGE_NAMES_CACHE[cache_key] = names
        _DOCUMENT_IMAGE_NAMES_CACHE.move_to_end(cache_key)
        while len(_DOCUMENT_IMAGE_NAMES_CACHE) > PUBLIC_DOCUMENT_IMAGES_CACHE_LIMIT:
            _DOCUMENT_IMAGE_NAMES_CACHE.popitem(last=False)


def _read_cached_image_names(cache_key: tuple[str, str]) -> frozenset[str] | None:
    with _DOCUMENT_IMAGE_NAMES_LOCK:
        cached = _DOCUMENT_IMAGE_NAMES_CACHE.get(cache_key)
        if cached is not None:
            _DOCUMENT_IMAGE_NAMES_CACHE.move_to_end(cache_key)
            return cached

    redis_client = cache._redis
    if redis_client is None:
        return None
    redis_key = Keys.PUBLIC_DOCUMENT_IMAGES.value.format(*cache_key)
    try:
        raw = redis_client.get(redis_key)
    except Exception:
        return None
    if not raw:
        return None
    try:
        decoded = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
        parsed = json.loads(decoded)
    except (TypeError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(parsed, list) or not all(
        isinstance(item, str) for item in parsed
    ):
        return None
    names = frozenset(parsed)
    _store_local_image_names(cache_key, names)
    return names


def _store_cached_image_names(
    cache_key: tuple[str, str], names: frozenset[str]
) -> None:
    _store_local_image_names(cache_key, names)
    redis_client = cache._redis
    if redis_client is None:
        return
    redis_key = Keys.PUBLIC_DOCUMENT_IMAGES.value.format(*cache_key)
    try:
        redis_client.setex(
            redis_key,
            PUBLIC_DOCUMENT_IMAGES_TTL_SECONDS,
            json.dumps(sorted(names)),
        )
    except Exception:
        return


def document_images(page: Page, *, document_html: str | None = None) -> list[DocumentImage]:
    """Return unique page-owned document images in their document order."""
    by_url: dict[tuple[str, str], tuple[str, ImageAsset, str]] = {}
    for name, asset in _page_image_assets(page).items():
        url = asset.url or ""
        if key := _asset_url_key(url):
            # The first asset wins when several names share a URL.
            by_url.setdefault(key, (name, asset, url))
    if not by_url:
        return []

    raw_html = (
        document_html
        if document_html is not None
        else (page.properties.document.html or "")
    )
    soup = BeautifulSoup(raw_html, "html.parser")
    candidates = []
    for node in soup.find_all("img"):
        key = _asset_url_key(node.get("src"))
        # Only the first occurrence supplies alt text and document order.
        match = by_url.pop(key, None) if key is not None else None
        if match is None:
            continue
        name, asset, url = match
        candidates.append(
            DocumentImage(
                name=name,
                url=url,
                alt=bounded_image_alt(node.get("alt")),
                content_type=asset.content_type,
                fingerprint=asset.fingerprint,
                extension=asset.extension,
            )
        )
    if cache_key := _document_image_cache_key(page):
        _store_cached_image_names(
            cache_key, frozenset(image.name for image in candidates)
        )
    return candidates


def document_image_names(page: Page) -> frozenset[str]:
    """Return the set of page-owned image asset names referenced by the document.

    Uses a content-addressed cache keyed by ``(page.urlsafe_key, document.fingerprint)``
    (in-process LRU + Redis) so multi-image public page loads do not re-download
    and BeautifulSoup-parse the full document HTML from GCS on every image request.
    """
    assets = _page_image_assets(page)
    if not assets:
        return frozenset()
    if cache_key := _document_image_cache_key(page):
        cached = _read_cached_image_names(cache_key)
        if cached is not None:
            return cached & assets.keys()
    return frozenset(image.name for image in document_images(page))


def _validated_public_image_url(page, candidate, image_url, public_origin):
    value = image_url(candidate)
    parsed = urlsplit(str(value or ""))
    public_id = getattr(page, "public_id", None) or getattr(page, "db", {}).get(
        "public_id"
    )
    name = candidate.name
    if candidate.extension:
        name = f"{name}.{candidate.extension}"
    expected_path = f"/pages/public/{public_id}/images/{name}"
    expected_origin = urlsplit(str(public_origin or ""))
    if (
        not public_id
        or parsed.scheme not in {"", "http", "https"}
        or parsed.username
        or parsed.password
        or parsed.path != expected_path
        or parsed.query
        or parsed.fragment
        or (
            parsed.netloc
            and (
                not expected_origin.netloc
                or (parsed.scheme, parsed.netloc)
                != (expected_origin.scheme, expected_origin.netloc)
            )
        )
    ):
        return None
    return str(value)


def _compiled_public_document(
    page: Page, image_url: Callable[[DocumentImage], str], public_origin: str | None,
) -> _CompiledPublicDocument:
    """Return the same compiled result whether or not the LRU retains it."""
    cache_key = _rendered_document_cache_key(page, public_origin)
    if cache_key is not None:
        cached = _read_rendered_document(cache_key)
        if cached is not None:
            return cached

    raw_html = page.properties.document.html or ""
    content = sanitize_mentions(raw_html)
    candidates = document_images(page, document_html=raw_html)
    image_sources = []
    for candidate in candidates:
        rewritten = _validated_public_image_url(
            page,
            candidate,
            image_url,
            public_origin,
        )
        if rewritten:
            image_sources.append((candidate.url, rewritten))
    document = sanitize_public_document_html(
        content, image_sources, heading_anchors=True
    )
    compiled = _CompiledPublicDocument(
        document=document,
        candidates=tuple(candidates),
        toc=tuple(extract_public_toc(document)),
        fallback_description=strip_tags(document)[:300].strip(),
        size_bytes=len(document.encode()),
    )
    if cache_key is not None:
        _store_rendered_document(cache_key, compiled)
    return compiled


def public_document_html(
    page: Page, image_url: Callable[[DocumentImage], str], *, public_origin: str | None = None,
) -> tuple[SafeHTML, list[DocumentImage]]:
    """Render anonymous-safe HTML with mentions and owned images transformed."""
    compiled = _compiled_public_document(page, image_url, public_origin)
    return compiled.document, list(compiled.candidates)


def extract_public_toc(document: SafeHTML) -> list[TocHeading]:
    """Read anchored top-level public ToC headings from sanitized public HTML."""
    raw = str(document or "")
    if not raw or ("<h1" not in raw and "<h2" not in raw and "<h3" not in raw):
        return []

    soup = BeautifulSoup(raw, "html.parser")
    headings: list[TocHeading] = []
    for tag in public_toc_headings(soup):
        heading_id = str(tag.get("id") or "").strip()
        if not heading_id:
            continue
        text = " ".join(tag.get_text(" ", strip=True).split())
        if not text:
            continue
        headings.append(
            {
                "id": heading_id,
                "text": text,
                "level": int(tag.name[1]),
            }
        )
    return headings


def metadata(page: Page, *, canonical_url: str, site_image_url: str, public_image_url: Callable[[DocumentImage], str], indexing: bool) -> dict[str, object]:
    """Build privacy-safe canonical, robots, Open Graph, and Twitter metadata."""
    settings = normalize_public_settings(page.public_settings)
    compiled = _compiled_public_document(page, public_image_url, canonical_url)
    title = settings["title"] or page.name
    description = settings["description"] or compiled.fallback_description
    description = description or f"Public page: {title}"
    selected = next(
        (
            candidate
            for candidate in compiled.candidates
            if candidate.name == settings["preview_image_asset"]
        ),
        None,
    )
    image = public_image_url(selected) if selected else site_image_url
    image_alt = (selected.alt if selected else "") or (
        f"Preview for {title}" if selected else f"{CONFIG.APP_NAME} site image"
    )
    return {
        "canonical_url": canonical_url,
        "title": title,
        "description": description,
        "robots": (
            "index, follow"
            if indexing and settings["allow_indexing"]
            else "noindex, follow"
        ),
        "site_name": CONFIG.APP_NAME,
        "image": image,
        "image_alt": image_alt,
        "image_type": selected.content_type if selected else "image/png",
        "image_width": None if selected else 512,
        "image_height": None if selected else 512,
        "twitter_card": "summary_large_image" if selected else "summary",
        "document": compiled.document,
        "toc": list(compiled.toc),
    }
