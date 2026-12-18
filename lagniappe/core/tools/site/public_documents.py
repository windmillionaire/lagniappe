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
    from lagniappe.core.definitions.asset import FileAsset
    from lagniappe.core.entities.entity import Entity
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.user import User

from bs4 import BeautifulSoup, Tag

from lagniappe import CONFIG
from lagniappe.core.definitions import Action, Fetch, FetchReason
from lagniappe.core.definitions.asset import ImageAsset
from lagniappe.core.entities import Entities
from lagniappe.core.properties.page_public import normalize_public_settings
from lagniappe.core.tools.cache.byte_lru import ByteLRU
from lagniappe.core.tools.cache.core import cache
from lagniappe.core.tools.cache.keys import Keys
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.files.html import (
    SafeHTML,
    public_toc_headings,
    sanitize_public_document_html,
)
from lagniappe.core.tools.mentions.content import sanitize_mentions


MAX_PUBLIC_IMAGE_ALT = 500
PAGE_PREVIEW_ASSET_NAME = "public_preview"
PAGE_PREVIEW_ASSET_REF = "page:public_preview"
PAGE_PHOTO_PREVIEW_REF = "page:photo"
PAGE_FILE_PREVIEW_PREFIX = "page_file:"
MAX_PAGE_PREVIEW_CHOICES = 24
PUBLIC_DOCUMENT_IMAGES_CACHE_LIMIT = 256
PUBLIC_DOCUMENT_IMAGES_TTL_SECONDS = 15 * 60
PUBLIC_RENDERED_DOCUMENT_CACHE_LIMIT = 64
PUBLIC_RENDERED_DOCUMENT_CACHE_MAX_BYTES = 8 * 1024 * 1024
PUBLIC_RENDERED_DOCUMENT_MAX_ENTRY_BYTES = 2 * 1024 * 1024

_INTERNAL_LINK_RE = re.compile(r"^/(pages|files)/([A-Za-z0-9_-]+)$")
_EXCLUDED_LINK_SEGMENTS = frozenset(
    {
        "public",
        "index",
        "rows",
        "new",
        "create",
        "delete",
        "upload",
        "download",
        "preview",
        "search",
    }
)

_DOCUMENT_IMAGE_NAMES_LOCK = threading.Lock()
_DOCUMENT_IMAGE_NAMES_CACHE: OrderedDict[tuple[str, str], frozenset[str]] = OrderedDict()

type _RenderedDocumentCacheKey = tuple[
    str,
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


_RENDERED_DOCUMENT_CACHE = ByteLRU[_RenderedDocumentCacheKey, _CompiledPublicDocument](
    size_of=lambda compiled: compiled.size_bytes,
    max_bytes=PUBLIC_RENDERED_DOCUMENT_CACHE_MAX_BYTES,
    max_entry_bytes=PUBLIC_RENDERED_DOCUMENT_MAX_ENTRY_BYTES,
    max_entries=PUBLIC_RENDERED_DOCUMENT_CACHE_LIMIT,
)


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


@dataclass(frozen=True)
class ResolvedPagePreview:
    """Resolved non-document public preview image asset for a Page."""

    asset: FileAsset
    content_type: str
    alt: str
    fingerprint: str | None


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
    _RENDERED_DOCUMENT_CACHE.clear()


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


def _public_discovery_epoch() -> str:
    redis_client = cache._redis
    if redis_client is None:
        return "0"
    try:
        raw = redis_client.get(Keys.PUBLIC_DISCOVERY_EPOCH.value)
    except Exception:
        return "0"
    if raw is None:
        return "0"
    return raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)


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
        _public_discovery_epoch(),
        (parsed_origin.scheme, parsed_origin.netloc),
        image_signature,
    )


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
            return cached.intersection(assets.keys())
    return frozenset(image.name for image in document_images(page))


def document_image(page: Page, name: str) -> DocumentImage | None:
    """Resolve one embedded image, skipping the parse for a known missing name."""
    if cache_key := _document_image_cache_key(page):
        cached = _read_cached_image_names(cache_key)
        if cached is not None and name not in cached:
            return None
    return next((image for image in document_images(page) if image.name == name), None)


def page_preview_images(page: Page) -> list[dict[str, str]]:
    """Return selectable preview image options for a Page (upload, photo, doc images, image files)."""
    choices: list[dict[str, str]] = []
    seen: set[str] = set()

    def add_choice(name: str, url: str | None, alt: str) -> None:
        if not url or name in seen or len(choices) >= MAX_PAGE_PREVIEW_CHOICES:
            return
        seen.add(name)
        choices.append({"name": name, "url": url, "alt": bounded_image_alt(alt)})

    uploaded = page.get_asset(PAGE_PREVIEW_ASSET_NAME) if hasattr(page, "get_asset") else None
    if isinstance(uploaded, ImageAsset) and uploaded.url:
        add_choice(PAGE_PREVIEW_ASSET_REF, uploaded.url, "Uploaded preview")

    photo = page.get_asset("image") if hasattr(page, "get_asset") else None
    if isinstance(photo, ImageAsset) and photo.url:
        add_choice(PAGE_PHOTO_PREVIEW_REF, photo.url, "Page photo")

    for doc_image in document_images(page):
        add_choice(doc_image.name, doc_image.url, doc_image.alt or "Document image")

    page_files = (
        getattr(page, "files", ()) or ()
        if getattr(page, "key", None) is not None
        else ()
    )
    attached_images = sorted(
        (
            attached
            for attached in page_files
            if isinstance(attached, Entities.FILE)
            and getattr(attached, "active", True)
            and bool(attached.properties.file.image)
            and not getattr(attached, "restricted_to", None)
        ),
        key=lambda attached: (attached.name or attached.filename or "").casefold(),
    )
    for attached in attached_images:
        add_choice(
            f"{PAGE_FILE_PREVIEW_PREFIX}{attached.urlsafe_key}",
            attached.preview,
            attached.name or attached.filename or "Page file",
        )

    return choices


def resolve_page_preview_image(page: Page) -> ResolvedPagePreview | None:
    """Resolve a non-document public preview image asset for a Page, failing closed."""
    if bool(getattr(page, "restricted_to", None)):
        return None
    settings = normalize_public_settings(page.public_settings)
    ref = settings["preview_image_asset"]
    if not ref:
        return None

    title = settings["title"] or page.name or "Public Page"
    if ref == PAGE_PREVIEW_ASSET_REF:
        asset = page.get_asset(PAGE_PREVIEW_ASSET_NAME)
        if not isinstance(asset, ImageAsset):
            return None
        return ResolvedPagePreview(
            asset=asset,
            content_type=asset.content_type,
            alt=f"Preview for {title}",
            fingerprint=asset.fingerprint or asset.generation,
        )

    if ref == PAGE_PHOTO_PREVIEW_REF:
        asset = page.get_asset("image")
        if not isinstance(asset, ImageAsset):
            return None
        return ResolvedPagePreview(
            asset=asset,
            content_type=asset.content_type,
            alt=f"Preview for {title}",
            fingerprint=asset.fingerprint or asset.generation,
        )

    if ref.startswith(PAGE_FILE_PREVIEW_PREFIX):
        file_key = ref[len(PAGE_FILE_PREVIEW_PREFIX) :]
        if not file_key:
            return None
        attached = Entities.fetch_one(
            file_key,
            request=Fetch.nested(
                because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
            ),
        )
        if (
            not isinstance(attached, Entities.FILE)
            or not getattr(attached, "active", False)
            or not bool(attached.properties.file.image)
            or bool(getattr(attached, "restricted_to", None))
        ):
            return None
        attached_owner = attached.owner_page
        if attached_owner is None or attached_owner.key != page.key:
            return None
        attached_asset = attached.file
        if attached_asset is None:
            return None
        return ResolvedPagePreview(
            asset=attached_asset,
            content_type=attached.mimetype or attached_asset.content_type or "image/jpeg",
            alt=bounded_image_alt(attached.name or attached.filename)
            or f"Preview for {title}",
            fingerprint=attached_asset.fingerprint
            or attached_asset.generation
            or getattr(attached, "fingerprint", None),
        )

    return None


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


def _allowed_internal_hosts(public_origin: str | None) -> set[str]:
    hosts: set[str] = set()
    custom_domain = getattr(CONFIG, "CUSTOM_DOMAIN", None)
    normalized_custom = (
        f"https://{custom_domain.strip()}"
        if isinstance(custom_domain, str)
        and custom_domain.strip()
        and "://" not in custom_domain
        else custom_domain
    )
    for candidate in (
        public_origin,
        getattr(CONFIG, "SITE_URL", None),
        getattr(CONFIG, "APP_URL", None),
        normalized_custom,
    ):
        if not candidate:
            continue
        parsed = urlsplit(str(candidate))
        if parsed.netloc:
            hosts.add(parsed.netloc.lower())
    return hosts


def _is_raw_internal_url_text(
    text: str, kind: str, raw_key: str, allowed_hosts: set[str]
) -> bool:
    cleaned = text.strip()
    if not cleaned:
        return False
    candidate = (
        cleaned
        if cleaned.startswith(("/", "http://", "https://"))
        else f"https://{cleaned}"
    )
    parsed = _parse_internal_href(candidate, allowed_hosts)
    return parsed is not None and parsed[0] == kind and parsed[1] == raw_key


def _canonical_public_target_label(target: Entity | None, public_url: str) -> str:
    if target is None:
        return public_url
    raw_settings = getattr(target, "public_settings", None)
    custom_title = (
        str(raw_settings.get("title") or "").strip()
        if isinstance(raw_settings, Mapping)
        else ""
    )
    if custom_title:
        return custom_title
    name = str(getattr(target, "name", "") or "").strip()
    if name:
        return name
    filename = str(getattr(target, "filename", "") or "").strip()
    return filename or public_url


def _parse_internal_href(
    href: object, allowed_hosts: set[str]
) -> tuple[str, str, str] | None:
    if not isinstance(href, str) or not href.strip():
        return None
    try:
        parsed = urlsplit(href.strip())
    except ValueError:
        return None
    if (parsed.scheme or parsed.netloc) and (
        parsed.scheme not in {"http", "https"}
        or parsed.netloc.lower() not in allowed_hosts
    ):
        return None
    path = parsed.path.rstrip("/")
    match = _INTERNAL_LINK_RE.fullmatch(path)
    if not match:
        return None
    section, raw_key = match.group(1), match.group(2)
    if raw_key.lower() in _EXCLUDED_LINK_SEGMENTS:
        return None
    kind = "page" if section == "pages" else "file"
    return kind, raw_key, parsed.fragment


def _canonical_public_target_url(target: Entity | None, fragment: str = "") -> str | None:
    if target is None or not getattr(target, "active", True):
        return None
    if getattr(target, "restricted_to", None):
        return None
    if not getattr(target, "is_public", False):
        return None
    public_id = getattr(target, "public_id", None)
    if not isinstance(public_id, str) or not public_id:
        return None

    slug = (getattr(target, "public_settings", None) or {}).get("slug")
    base_url: str | None = None
    if isinstance(target, Entities.PAGE):
        base_url = f"/public/{slug}" if slug else f"/pages/public/{public_id}"
    elif isinstance(target, Entities.FILE) and getattr(target, "is_publishable", False):
        base_url = f"/public/{slug}" if slug else f"/files/public/{public_id}"
    if not base_url:
        return None
    return f"{base_url}#{fragment}" if fragment else base_url


def _resolve_internal_link_targets(
    raw_keys: list[str],
) -> dict[str, Entity]:
    key_by_raw: dict[str, object] = {}
    unique_keys = []
    seen = set()
    for raw_key in raw_keys:
        if raw_key in key_by_raw:
            continue
        parsed_key = database_get.datastore_key(raw_key)
        if parsed_key is None:
            continue
        key_by_raw[raw_key] = parsed_key
        if parsed_key not in seen:
            seen.add(parsed_key)
            unique_keys.append(parsed_key)
    if not unique_keys:
        return {}
    try:
        fetched = Entities.fetch(
            *unique_keys,
            request=Fetch.nested(
                because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
            ),
        )
    except Exception:
        return {}
    by_key = {
        entity.key: entity
        for entity in fetched
        if entity is not None and getattr(entity, "key", None) is not None
    }
    return {
        raw_key: entity
        for raw_key, ds_key in key_by_raw.items()
        if (entity := by_key.get(ds_key)) is not None
    }


def _rewrite_public_document_links(
    content: str, *, public_origin: str | None = None
) -> str:
    """Rewrite published internal links to /public/<slug> and unwrap private ones."""
    if not content or "<a" not in content.lower():
        return content
    if "/pages/" not in content and "/files/" not in content:
        return content

    allowed_hosts = _allowed_internal_hosts(public_origin)
    soup = BeautifulSoup(content, "html.parser")
    matched: list[tuple[Tag, str, str, str]] = []
    for anchor in soup.find_all("a"):
        parsed = _parse_internal_href(anchor.get("href"), allowed_hosts)
        if parsed is None:
            continue
        kind, raw_key, fragment = parsed
        matched.append((anchor, kind, raw_key, fragment))
    if not matched:
        return content

    targets = _resolve_internal_link_targets([raw_key for _, _, raw_key, _ in matched])
    for anchor, kind, raw_key, fragment in matched:
        target = targets.get(raw_key)
        public_url = _canonical_public_target_url(target, fragment)
        if public_url:
            anchor["href"] = public_url
            if _is_raw_internal_url_text(
                anchor.get_text(" ", strip=True), kind, raw_key, allowed_hosts
            ):
                anchor.string = _canonical_public_target_label(target, public_url)
        else:
            anchor.unwrap()
    return str(soup)


def private_internal_links(
    page: Page,
    actor: User | None = None,
    *,
    public_origin: str | None = None,
) -> list[dict[str, str]]:
    """Return internal /pages/ or /files/ links in a Page doc whose targets are private."""
    raw_html = page.properties.document.html or ""
    if not raw_html or "<a" not in raw_html.lower():
        return []
    if "/pages/" not in raw_html and "/files/" not in raw_html:
        return []

    allowed_hosts = _allowed_internal_hosts(public_origin)
    soup = BeautifulSoup(raw_html, "html.parser")
    found: list[tuple[str, str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for anchor in soup.find_all("a"):
        parsed = _parse_internal_href(anchor.get("href"), allowed_hosts)
        if parsed is None:
            continue
        kind, raw_key, _fragment = parsed
        if (kind, raw_key) in seen_pairs:
            continue
        seen_pairs.add((kind, raw_key))
        text = " ".join(anchor.get_text(" ", strip=True).split())[:120]
        found.append((kind, raw_key, text))
    if not found:
        return []

    targets = _resolve_internal_link_targets([raw_key for _, raw_key, _ in found])
    results: list[dict[str, str]] = []
    for kind, raw_key, link_text in found:
        target = targets.get(raw_key)
        if _canonical_public_target_url(target) is not None:
            continue
        can_view = bool(
            target is not None
            and actor is not None
            and target.allowed(Action.VIEW, user=actor)
        )
        if can_view and target is not None:
            target_name = str(getattr(target, "name", "") or "").strip()
            prefer_name = _is_raw_internal_url_text(
                link_text, kind, raw_key, allowed_hosts
            )
            label = (
                (target_name or link_text)
                if prefer_name
                else (link_text or target_name or f"Private {kind}")
            )
            url = f"/{'pages' if kind == 'page' else 'files'}/{target.urlsafe_key}"
        else:
            label = link_text or f"Private {kind}"
            url = ""
        results.append({"label": label, "kind": kind, "url": url})
    return results


def _compiled_public_document(
    page: Page, image_url: Callable[[DocumentImage], str], public_origin: str | None,
) -> _CompiledPublicDocument:
    """Return the same compiled result whether or not the LRU retains it."""
    cache_key = _rendered_document_cache_key(page, public_origin)
    if cache_key is not None:
        cached = _RENDERED_DOCUMENT_CACHE.get(cache_key)
        if cached is not None:
            return cached

    raw_html = page.properties.document.html or ""
    content = sanitize_mentions(raw_html)
    content = _rewrite_public_document_links(content, public_origin=public_origin)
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
    toc, fallback_description = _extract_public_metadata(document)
    compiled = _CompiledPublicDocument(
        document=document,
        candidates=tuple(candidates),
        toc=toc,
        fallback_description=fallback_description,
        size_bytes=len(document.encode()),
    )
    if cache_key is not None:
        _RENDERED_DOCUMENT_CACHE.set(cache_key, compiled)
    return compiled


def _extract_public_toc_from_soup(soup: BeautifulSoup) -> list[TocHeading]:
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


def _extract_public_metadata(document: SafeHTML) -> tuple[tuple[TocHeading, ...], str]:
    """Parse sanitized public HTML once for both ToC headings and fallback description."""
    raw = str(document or "")
    if not raw:
        return (), ""
    soup = BeautifulSoup(raw, "html.parser")
    toc = (
        tuple(_extract_public_toc_from_soup(soup))
        if ("<h1" in raw or "<h2" in raw or "<h3" in raw)
        else ()
    )
    description = re.sub(r"\s+", " ", soup.get_text(separator=" ")).strip()[:300].strip()
    return toc, description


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
    return _extract_public_toc_from_soup(BeautifulSoup(raw, "html.parser"))


def metadata(
    page: Page,
    *,
    canonical_url: str,
    site_image_url: str,
    public_image_url: Callable[[DocumentImage], str],
    indexing: bool,
    public_preview_url: Callable[[ResolvedPagePreview], str] | None = None,
) -> dict[str, object]:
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
    resolved_preview = (
        resolve_page_preview_image(page)
        if selected is None and public_preview_url is not None
        else None
    )
    if selected is not None:
        image = public_image_url(selected)
        image_alt = selected.alt or f"Preview for {title}"
        image_type = selected.content_type
        image_width: int | None = None
        image_height: int | None = None
        twitter_card = "summary_large_image"
    elif resolved_preview is not None and public_preview_url is not None:
        image = public_preview_url(resolved_preview)
        image_alt = resolved_preview.alt or f"Preview for {title}"
        image_type = resolved_preview.content_type
        image_width = None
        image_height = None
        twitter_card = "summary_large_image"
    else:
        image = site_image_url
        image_alt = f"{CONFIG.APP_NAME} site image"
        image_type = "image/png"
        image_width = 512
        image_height = 512
        twitter_card = "summary"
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
        "image_type": image_type,
        "image_width": image_width,
        "image_height": image_height,
        "twitter_card": twitter_card,
        "document": compiled.document,
        "toc": list(compiled.toc),
    }
