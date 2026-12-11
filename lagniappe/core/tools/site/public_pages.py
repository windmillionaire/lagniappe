"""Public-page discovery, document-image, and social metadata services."""

from collections import OrderedDict
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO
import json
import re
import threading
from typing import TYPE_CHECKING, Any, Literal, TypedDict, cast

if TYPE_CHECKING:
    from google.cloud.datastore import Entity as DatastoreEntity, Key
    from lagniappe import Config
    from lagniappe.core.definitions.asset import FileAsset, ImageAsset
    from lagniappe.core.entities.file import File
    from lagniappe.core.entities.page import Page
from urllib.parse import urlsplit
from xml.etree import ElementTree

from bs4 import BeautifulSoup
from PIL import Image, ImageOps

from config.public_pages import PublicPageSettings, normalize_public_page_settings
from lagniappe import CONFIG
from lagniappe.core.definitions import Fetch, FetchReason
from lagniappe.core.definitions.asset import ImageAsset as RuntimeImageAsset
from lagniappe.core.definitions.manual import MANUAL_SECTIONS
from lagniappe.core.entities import Entities
from lagniappe.core.exceptions import ValidationError, capture
from lagniappe.core.properties.page_public import normalize_public_settings
from lagniappe.core.tools.cache.core import cache
from lagniappe.core.tools.cache.keys import Keys
from lagniappe.core.tools.cache.public_discovery import (
    PUBLIC_DIRECTORY_SCHEMA,
    DirectoryGroup,
    DirectoryPage,
    DirectorySnapshot,
    FeedItem,
)
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import site as site_database
from lagniappe.core.tools.email.notifications.links import absolute_url
from lagniappe.core.tools.files.html import (
    SafeHTML,
    public_toc_headings,
    sanitize_public_document_html,
    strip_tags,
)
from lagniappe.core.tools.files.utility import verify_raster_image
from lagniappe.core.tools.mentions.content import sanitize_mentions


SITEMAP_URL_LIMIT = 50_000
PUBLIC_DIRECTORY_FALLBACK_ID = "public-pages"
PUBLIC_DIRECTORY_FALLBACK_NAME = "Public Pages"
PUBLIC_FILES_DIRECTORY_FALLBACK_ID = "public-files"
PUBLIC_FILES_DIRECTORY_FALLBACK_NAME = "Public Files"
MAX_PUBLIC_IMAGE_ALT = 500
PUBLIC_DOCUMENT_IMAGES_CACHE_LIMIT = 256
PUBLIC_DOCUMENT_IMAGES_TTL_SECONDS = 15 * 60
PUBLIC_RENDERED_DOCUMENT_CACHE_LIMIT = 64
PUBLIC_RENDERED_DOCUMENT_CACHE_MAX_BYTES = 8 * 1024 * 1024
PUBLIC_RENDERED_DOCUMENT_MAX_ENTRY_BYTES = 2 * 1024 * 1024
FILE_PREVIEW_ASSET_NAME = "public_preview"
FILE_PREVIEW_ASSET_REF = "file:public_preview"
FILE_PREVIEW_DOC_PREFIX = "page_doc:"
FILE_PREVIEW_SIBLING_PREFIX = "page_file:"
MAX_FILE_PREVIEW_BYTES = 10 * 1024 * 1024
MAX_FILE_PREVIEW_DIMENSION = 1600
MAX_FILE_PREVIEW_CHOICES = 24
_EPOCH_ISO = "1970-01-01T00:00:00Z"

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


class RenderedPublicLink(TypedDict):
    label: str
    url: str
    external: bool


class SitemapLimitError(RuntimeError):
    """A single sitemap cannot safely represent all discoverable pages."""


@dataclass(frozen=True)
class DocumentImage:
    """One page-owned image that is actually embedded in its document."""

    name: str
    url: str
    alt: str
    content_type: str
    fingerprint: str | None
    extension: str | None


def runtime_settings(
    config: Config = CONFIG,
    *,
    records: Mapping[Key, DatastoreEntity] | None = None,
    context_keys: Collection[Key] | None = None,
) -> PublicPageSettings:
    """Read live site discovery settings, falling back to deployed config."""
    fallback: dict[str, object] = {
        "PUBLIC_PAGE_INDEXING": getattr(config, "PUBLIC_PAGE_INDEXING", False)
    }
    for key in (
        "PUBLIC_DIRECTORY_ENABLED",
        "PUBLIC_FEED_ENABLED",
        "PUBLIC_HOME_INTRO",
        "PUBLIC_HOME_LINKS",
    ):
        if hasattr(config, key):
            fallback[key] = getattr(config, key)
    try:
        if records is not None and context_keys:
            public_key = site_database.key("public_pages")
            if public_key in context_keys:
                stored = records.get(public_key)
            else:
                stored = site_database.public_pages()
        else:
            stored = site_database.public_pages()
        return normalize_public_page_settings(stored, current_settings=fallback)
    except Exception as error:
        capture(error, context={"operation": "public-page-settings-read"})
        return normalize_public_page_settings(fallback)


def render_home_links(links: Iterable[Mapping[str, object]]) -> list[RenderedPublicLink]:
    """Attach external-target metadata to already-normalized public links."""
    rendered: list[RenderedPublicLink] = []
    for link in links:
        label = str(link.get("label") or "").strip()
        url = str(link.get("url") or "").strip()
        if not label or not url:
            continue
        rendered.append(
            {
                "label": label,
                "url": url,
                "external": url.startswith("https://"),
            }
        )
    return rendered


def public_home_links(settings: Mapping[str, object]) -> list[RenderedPublicLink]:
    """Return normalized public homepage/footer links with external-target metadata."""
    normalized = normalize_public_page_settings(settings)
    return render_home_links(normalized["PUBLIC_HOME_LINKS"])


def _same_asset_url(source, asset_url):
    source = urlsplit(str(source or ""))
    target = urlsplit(str(asset_url or ""))
    if not source.path or source.path != target.path:
        return False
    if source.netloc or target.netloc:
        return bool(source.netloc and source.netloc == target.netloc)
    return True


def _bounded_image_alt(value):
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
    assets = _page_image_assets(page)
    if not assets:
        return []

    raw_html = (
        document_html
        if document_html is not None
        else (page.properties.document.html or "")
    )
    soup = BeautifulSoup(raw_html, "html.parser")
    candidates = []
    seen = set()
    for node in soup.find_all("img"):
        source = node.get("src")
        match = next(
            (
                (name, asset)
                for name, asset in assets.items()
                if _same_asset_url(source, asset.url)
            ),
            None,
        )
        if not match or match[0] in seen:
            continue
        name, asset = match
        seen.add(name)
        candidates.append(
            DocumentImage(
                name=name,
                url=asset.url or "",
                alt=_bounded_image_alt(node.get("alt")),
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


def public_document_html(page: Page, image_url: Callable[[DocumentImage], str], *, public_origin: str | None = None) -> tuple[SafeHTML, list[DocumentImage]]:
    """Render anonymous-safe HTML with mentions and owned images transformed."""
    cache_key = _rendered_document_cache_key(page, public_origin)
    if cache_key is not None:
        cached = _read_rendered_document(cache_key)
        if cached is not None:
            return cached.document, list(cached.candidates)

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
    if cache_key is not None:
        toc = tuple(extract_public_toc(document))
        fallback_description = strip_tags(document)[:300].strip()
        compiled = _CompiledPublicDocument(
            document=document,
            candidates=tuple(candidates),
            toc=toc,
            fallback_description=fallback_description,
            size_bytes=len(document.encode()),
        )
        _store_rendered_document(cache_key, compiled)
    return document, candidates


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
    document, candidates = public_document_html(
        page,
        public_image_url,
        public_origin=canonical_url,
    )
    cache_key = _rendered_document_cache_key(page, canonical_url)
    compiled = _read_rendered_document(cache_key) if cache_key is not None else None
    if compiled is not None and compiled.document is document:
        toc = list(compiled.toc)
        fallback_description = compiled.fallback_description
    else:
        toc = extract_public_toc(document)
        fallback_description = strip_tags(document)[:300].strip()
    title = settings["title"] or page.name
    description = settings["description"] or fallback_description
    description = description or f"Public page: {title}"
    selected = next(
        (
            candidate
            for candidate in candidates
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
        "document": document,
        "toc": toc,
    }


class _PreparedImageUpload(BytesIO):
    """In-memory processed raster image ready for AssetMixin.save_asset()."""

    content_type: str
    filename: str

    def __init__(self, data: bytes, *, content_type: str, filename: str) -> None:
        super().__init__(data)
        self.content_type = content_type
        self.filename = filename


@dataclass(frozen=True)
class ResolvedFilePreview:
    """Resolved public preview image asset for a non-image File."""

    asset: FileAsset
    content_type: str
    alt: str
    fingerprint: str | None


def prepare_file_preview_upload(upload: object) -> _PreparedImageUpload:
    """Validate, EXIF-strip, and resize a custom File preview image for social cards."""
    stream = getattr(upload, "stream", upload)
    read_fn = getattr(stream, "read", None)
    if not callable(read_fn):
        raise ValidationError("Preview image upload could not be read.")
    seek_fn = getattr(stream, "seek", None)
    if callable(seek_fn):
        seek_fn(0)
    raw = read_fn(MAX_FILE_PREVIEW_BYTES + 1)
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        raise ValidationError("Preview image file is empty.")
    if len(raw) > MAX_FILE_PREVIEW_BYTES:
        raise ValidationError("Preview image must be 10 MB or smaller.")
    if verify_raster_image(raw) is None:
        raise ValidationError(
            "Preview image must be a PNG, JPEG, GIF, or WebP image."
        )
    try:
        with Image.open(BytesIO(raw)) as opened:
            image = ImageOps.exif_transpose(opened)
            has_alpha = image.mode in {"RGBA", "LA"} or (
                image.mode == "P" and "transparency" in image.info
            )
            converted = image.convert("RGBA" if has_alpha else "RGB")
            converted.thumbnail(
                (MAX_FILE_PREVIEW_DIMENSION, MAX_FILE_PREVIEW_DIMENSION),
                Image.Resampling.LANCZOS,
            )
            out = BytesIO()
            if has_alpha:
                converted.save(out, format="PNG", optimize=True)
                content_type = "image/png"
                filename = "preview.png"
            else:
                converted.save(
                    out, format="JPEG", quality=88, optimize=True, progressive=True
                )
                content_type = "image/jpeg"
                filename = "preview.jpg"
    except Exception as error:
        raise ValidationError(
            "Preview image could not be processed. Please upload a PNG, JPEG, GIF, or WebP image."
        ) from error
    return _PreparedImageUpload(
        out.getvalue(),
        content_type=content_type,
        filename=filename,
    )


def _loaded_owner_page(file: File) -> Page | None:
    owner_page = file.owner_page
    if owner_page is None:
        return None
    if not getattr(owner_page, "active", True):
        return None
    if getattr(owner_page, "db", None) is None and getattr(owner_page, "key", None) is not None:
        loaded = Entities.fetch_one(owner_page.key, request=Fetch.direct())
        if isinstance(loaded, Entities.PAGE) and loaded.active:
            return loaded
        return None
    return owner_page


def file_preview_images(file: File) -> list[dict[str, str]]:
    """Return selectable preview image options for a non-image publishable File."""
    if bool(file.properties.file.image):
        return []

    choices: list[dict[str, str]] = []
    seen: set[str] = set()

    def add_choice(name: str, url: str | None, alt: str) -> None:
        if not url or name in seen or len(choices) >= MAX_FILE_PREVIEW_CHOICES:
            return
        seen.add(name)
        choices.append({"name": name, "url": url, "alt": _bounded_image_alt(alt)})

    uploaded = file.get_asset(FILE_PREVIEW_ASSET_NAME)
    if isinstance(uploaded, RuntimeImageAsset) and uploaded.url:
        add_choice(FILE_PREVIEW_ASSET_REF, uploaded.url, "Uploaded preview")

    owner_page = _loaded_owner_page(file)
    if owner_page is not None:
        for doc_image in document_images(owner_page):
            add_choice(
                f"{FILE_PREVIEW_DOC_PREFIX}{doc_image.name}",
                doc_image.url,
                doc_image.alt or "Page document image",
            )
        siblings = sorted(
            (
                sibling
                for sibling in owner_page.files
                if isinstance(sibling, Entities.FILE)
                and sibling.key != file.key
                and getattr(sibling, "active", True)
                and bool(sibling.properties.file.image)
                and not getattr(sibling, "restricted_to", None)
            ),
            key=lambda sibling: (sibling.name or sibling.filename or "").casefold(),
        )
        for sibling in siblings:
            add_choice(
                f"{FILE_PREVIEW_SIBLING_PREFIX}{sibling.urlsafe_key}",
                sibling.preview,
                sibling.name or sibling.filename or "Page image",
            )

    return choices


def resolve_file_preview_image(file: File) -> ResolvedFilePreview | None:
    """Resolve the active public preview image asset for a non-image File, failing closed."""
    if bool(file.properties.file.image):
        return None
    settings = normalize_public_settings(file.public_settings)
    ref = settings["preview_image_asset"]
    if not ref:
        return None

    title = settings["title"] or file.name or file.filename or "Public File"
    if ref == FILE_PREVIEW_ASSET_REF:
        asset = file.get_asset(FILE_PREVIEW_ASSET_NAME)
        if not isinstance(asset, RuntimeImageAsset):
            return None
        return ResolvedFilePreview(
            asset=asset,
            content_type=asset.content_type,
            alt=f"Preview for {title}",
            fingerprint=asset.fingerprint or asset.generation,
        )

    owner_page = _loaded_owner_page(file)
    if owner_page is None or bool(getattr(owner_page, "restricted_to", None)):
        return None

    if ref.startswith(FILE_PREVIEW_DOC_PREFIX):
        asset_name = ref[len(FILE_PREVIEW_DOC_PREFIX) :]
        if not asset_name or asset_name not in document_image_names(owner_page):
            return None
        asset = owner_page.get_asset(asset_name)
        if not isinstance(asset, RuntimeImageAsset):
            return None
        alt = next(
            (
                candidate.alt
                for candidate in document_images(owner_page)
                if candidate.name == asset_name and candidate.alt
            ),
            f"Preview for {title}",
        )
        return ResolvedFilePreview(
            asset=asset,
            content_type=asset.content_type,
            alt=alt,
            fingerprint=asset.fingerprint or asset.generation,
        )

    if ref.startswith(FILE_PREVIEW_SIBLING_PREFIX):
        sibling_key = ref[len(FILE_PREVIEW_SIBLING_PREFIX) :]
        if not sibling_key:
            return None
        sibling = Entities.fetch_one(
            sibling_key,
            request=Fetch.nested(
                because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
            ),
        )
        if (
            not isinstance(sibling, Entities.FILE)
            or not getattr(sibling, "active", False)
            or not bool(sibling.properties.file.image)
            or bool(getattr(sibling, "restricted_to", None))
        ):
            return None
        sibling_owner = sibling.owner_page
        if sibling_owner is None or sibling_owner.key != owner_page.key:
            return None
        sibling_asset = sibling.file
        if sibling_asset is None:
            return None
        return ResolvedFilePreview(
            asset=sibling_asset,
            content_type=sibling.mimetype or sibling_asset.content_type or "image/jpeg",
            alt=_bounded_image_alt(sibling.name or sibling.filename)
            or f"Preview for {title}",
            fingerprint=sibling_asset.fingerprint
            or sibling_asset.generation
            or getattr(sibling, "fingerprint", None),
        )

    return None


def file_metadata(
    file: File,
    *,
    canonical_url: str,
    site_image_url: str,
    public_content_url: str,
    indexing: bool,
    public_preview_url: str | None = None,
    resolved_preview: ResolvedFilePreview | None = None,
) -> dict[str, object]:
    """Build privacy-safe canonical, robots, Open Graph, and Twitter metadata for a public File."""
    settings = normalize_public_settings(file.public_settings)
    title = settings["title"] or file.name or file.filename or "Public File"
    summary = (file.summary or "").strip()[:300].strip()
    description = settings["description"] or summary or f"Public file: {title}"
    is_image = bool(file.properties.file.image)
    if is_image:
        image = public_content_url
        image_alt = f"Preview for {title}"
        image_type = file.mimetype
        image_width: int | None = None
        image_height: int | None = None
        twitter_card = "summary_large_image"
    elif resolved_preview is not None and public_preview_url:
        image = public_preview_url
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
    }


def _manual_path(section):
    key = section["key"]
    return "/manual/" if key == "overview" else f"/manual/{key}"


def manual_metadata(section: Mapping[str, str], *, indexing: bool, app_name: str = CONFIG.APP_NAME) -> dict[str, object]:
    """Build public-safe search metadata for one full manual section."""
    path = _manual_path(section)
    name = section["name"]
    template = section.get("description") or f"Read the {name} section of the {{app_name}} manual."
    description = template.format(app_name=app_name)
    return {
        "path": path,
        "canonical_url": absolute_url(path),
        "title": f"{name} — {app_name} Manual",
        "description": description,
        "robots": "index, follow" if indexing else "noindex, follow",
    }


def discoverable_manual_urls() -> list[str]:
    """Return every canonical URL in the static public-manual catalog."""
    return [absolute_url(_manual_path(section)) for section in MANUAL_SECTIONS]


def manual_directory_group() -> DirectoryGroup:
    """Return the static manual as one directory group in authored order."""
    return {
        "id": "manual",
        "name": "Manual",
        "pages": [
            {
                "path": _manual_path(section),
                "title": section["name"],
                "description": None,
            }
            for section in MANUAL_SECTIONS
        ],
    }


def robots_text(indexing: bool, *, sitemap_url: str, public_manual: bool = False) -> str:
    """Return crawler rules that block the app while allowing public surfaces."""
    lines = [
        "User-agent: *",
        "Disallow: /",
        "Allow: /public/",
        "Allow: /pages/public/",
        "Allow: /files/public/",
        "Allow: /style.css",
        "Allow: /script.js",
        "Allow: /chunks/",
        "Allow: /fonts/",
        "Allow: /images/",
        "Allow: /favicon.ico",
    ]
    if public_manual:
        lines.extend(("Allow: /manual/", "Disallow: /manual/section/"))
    if indexing:
        lines.extend(("Allow: /sitemap.xml", f"Sitemap: {sitemap_url}"))
    return "\n".join(lines) + "\n"


def sitemap_xml(urls: Iterable[str]) -> str:
    """Build one deterministic URL-only sitemap, failing rather than truncating."""
    urls = sorted(set(urls))
    if len(urls) > SITEMAP_URL_LIMIT:
        raise SitemapLimitError(
            f"Public sitemap contains more than {SITEMAP_URL_LIMIT} URLs."
        )
    root = ElementTree.Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
    for url in urls:
        entry = ElementTree.SubElement(root, "url")
        ElementTree.SubElement(entry, "loc").text = url
    return ElementTree.tostring(root, encoding="unicode", xml_declaration=True)


def directory_page_sort_key(page: DirectoryPage) -> tuple[bool, int, str]:
    """Sort explicitly ordered pages first, then alphabetically by title."""
    order = page.get("order")
    return (order is None, order if order is not None else 0, page["title"].casefold())


def directory_group_sort_key(group: DirectoryGroup) -> tuple[bool, int, str]:
    """Float groups containing ordered pages ahead of alphabetical groups."""
    orders = [
        order
        for page in group["pages"]
        if (order := page.get("order")) is not None
    ]
    min_order = min(orders) if orders else None
    return (
        min_order is None,
        min_order if min_order is not None else 0,
        group["name"].casefold(),
    )


def _file_directory_kind(file_entity: File) -> str:
    if getattr(file_entity, "is_artifact", False):
        return "artifact"
    mimetype = str(getattr(file_entity, "mimetype", "") or "").casefold()
    if mimetype == "application/pdf":
        return "pdf"
    if mimetype.startswith("image/"):
        return "image"
    if mimetype.startswith("video/"):
        return "video"
    if mimetype.startswith("audio/"):
        return "audio"
    return "file"


def _iso_utc(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    if isinstance(value, str) and value.strip():
        try:
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return None


def _entity_feed_timestamps(entity: object, published_setting: str | None) -> tuple[str, str]:
    modified = _iso_utc(getattr(entity, "modified", None)) or _iso_utc(
        getattr(entity, "db", {}).get("modified")
    )
    created = _iso_utc(getattr(entity, "created", None)) or _iso_utc(
        getattr(entity, "db", {}).get("created")
    )
    published = _iso_utc(published_setting) or created or modified or _EPOCH_ISO
    updated = modified or published
    if updated < published:
        updated = published
    return published, updated


def atom_feed_xml(
    items: Iterable[FeedItem],
    *,
    feed_url: str,
    home_url: str,
    title: str,
    subtitle: str = "",
) -> str:
    """Build a valid RFC 4287 Atom 1.0 feed from public directory entries."""
    ordered = sorted(
        items,
        key=lambda item: (item["published"], item["updated"], item["path"]),
        reverse=True,
    )
    feed = ElementTree.Element("feed", xmlns="http://www.w3.org/2005/Atom")
    ElementTree.SubElement(feed, "id").text = home_url
    ElementTree.SubElement(feed, "title").text = title
    if subtitle.strip():
        ElementTree.SubElement(feed, "subtitle").text = subtitle.strip()
    ElementTree.SubElement(feed, "link", rel="alternate", href=home_url)
    ElementTree.SubElement(
        feed,
        "link",
        rel="self",
        type="application/atom+xml",
        href=feed_url,
    )
    feed_updated = (
        max(item["updated"] for item in ordered)
        if ordered
        else _iso_utc(datetime.now(UTC)) or _EPOCH_ISO
    )
    ElementTree.SubElement(feed, "updated").text = feed_updated

    for item in ordered:
        item_url = absolute_url(item["path"])
        entry = ElementTree.SubElement(feed, "entry")
        ElementTree.SubElement(entry, "id").text = item_url
        ElementTree.SubElement(entry, "title").text = item["title"] or item_url
        ElementTree.SubElement(entry, "link", rel="alternate", href=item_url)
        ElementTree.SubElement(entry, "published").text = item["published"]
        ElementTree.SubElement(entry, "updated").text = item["updated"]
        if item.get("summary"):
            ElementTree.SubElement(entry, "summary").text = item["summary"]

    return ElementTree.tostring(feed, encoding="unicode", xml_declaration=True)


def _public_entity_path(
    entity: Page | File,
    segment: str,
    settings: Mapping[str, object] | None = None,
) -> str:
    normalized = (
        settings
        if settings is not None
        else normalize_public_settings(getattr(entity, "public_settings", None))
    )
    slug = normalized.get("slug")
    if slug:
        return f"/public/{slug}"
    public_id = entity.db.get("public_id") or entity.public_id
    return f"/{segment}/public/{public_id}"


def public_page_path(page: Page) -> str:
    """Return the canonical path for a public Page (/public/<slug> or /pages/public/<id>)."""
    return _public_entity_path(page, "pages")


def public_file_path(file: File) -> str:
    """Return the canonical path for a public File (/public/<slug> or /files/public/<id>)."""
    return _public_entity_path(file, "files")


def _collect_discoverable_entry[EntityT: Page | File](
    entity: object,
    *,
    expected_kind: Literal["page", "file"],
    segment: str,
    site_indexing: bool,
    site_directory: bool,
    groups: dict[str, DirectoryGroup],
    sitemap_paths: list[str],
    feed_items: list[FeedItem],
    categories_fn: Callable[[EntityT], Iterable[Any]],
    fallback_group: tuple[str, str],
    kind_fn: Callable[[EntityT], str],
    extra_eligible: Callable[[object], bool] | None = None,
) -> None:
    settings = normalize_public_settings(getattr(entity, "public_settings", None))
    if (
        getattr(entity, "entity_kind", None) != expected_kind
        or not getattr(entity, "active", False)
        or not getattr(entity, "is_public", False)
        or (extra_eligible is not None and not extra_eligible(entity))
        or bool(getattr(entity, "restricted_to", None))
    ):
        return
    include_sitemap = site_indexing and settings["allow_indexing"]
    include_directory = site_directory and settings["show_in_directory"]
    if not include_sitemap and not include_directory:
        return
    typed_entity = cast("EntityT", entity)
    if not typed_entity.db.get("public_id"):
        return

    path = _public_entity_path(typed_entity, segment, settings=settings)
    if include_sitemap:
        sitemap_paths.append(path)
    if not include_directory:
        return

    selected_key = settings["directory_category"]
    selected = next(
        (
            category
            for category in categories_fn(typed_entity)
            if selected_key and category.urlsafe_key == selected_key
        ),
        None,
    )
    fallback_id, fallback_name = fallback_group
    group_id = f"category:{selected.urlsafe_key}" if selected else fallback_id
    group = groups.setdefault(
        group_id,
        {
            "id": group_id,
            "name": (selected.name if selected else None) or fallback_name,
            "pages": [],
        },
    )
    title = settings["title"] or typed_entity.name or ""
    kind = kind_fn(typed_entity)
    entry: DirectoryPage = {
        "path": path,
        "title": title,
        # Directory cards never derive an excerpt from document content.
        "description": settings["description"],
        "kind": kind,
    }
    if settings["directory_order"] is not None:
        entry["order"] = settings["directory_order"]
    group["pages"].append(entry)
    published, updated = _entity_feed_timestamps(typed_entity, settings["published_at"])
    feed_items.append(
        {
            "path": path,
            "title": title,
            "summary": settings["description"],
            "published": published,
            "updated": updated,
            "kind": kind,
        }
    )


def public_directory_snapshot() -> DirectorySnapshot:
    """Build the privacy-bounded catalog stored for anonymous directory reads."""
    live = normalize_public_page_settings(runtime_settings())
    site_directory = live["PUBLIC_DIRECTORY_ENABLED"]
    site_indexing = live["PUBLIC_PAGE_INDEXING"]
    snapshot: DirectorySnapshot = {
        "schema": PUBLIC_DIRECTORY_SCHEMA,
        "site_directory": site_directory,
        "site_indexing": site_indexing,
        "feed_enabled": bool(site_directory and live["PUBLIC_FEED_ENABLED"]),
        "home_intro": live["PUBLIC_HOME_INTRO"] if site_directory else "",
        "home_links": live["PUBLIC_HOME_LINKS"] if site_directory else [],
        "groups": [],
        "sitemap_paths": [],
        "feed_items": [],
    }
    if not site_directory and not site_indexing:
        return snapshot

    pages = Entities.fetch(
        *database_get.discoverable_page_rows(),
        request=Fetch.direct(),
    )
    groups: dict[str, DirectoryGroup] = {}
    sitemap_paths: list[str] = []
    feed_items: list[FeedItem] = []
    for page in pages:
        _collect_discoverable_entry(
            page,
            expected_kind="page",
            segment="pages",
            site_indexing=site_indexing,
            site_directory=site_directory,
            groups=groups,
            sitemap_paths=sitemap_paths,
            feed_items=feed_items,
            categories_fn=lambda p: p.categories,
            fallback_group=(
                PUBLIC_DIRECTORY_FALLBACK_ID,
                PUBLIC_DIRECTORY_FALLBACK_NAME,
            ),
            kind_fn=lambda _p: "page",
        )

    file_rows = database_get.discoverable_file_rows()
    files = (
        Entities.fetch(
            *file_rows,
            request=Fetch.nested(
                because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
            ),
        )
        if file_rows
        else []
    )
    for file_entity in files:
        _collect_discoverable_entry(
            file_entity,
            expected_kind="file",
            segment="files",
            site_indexing=site_indexing,
            site_directory=site_directory,
            groups=groups,
            sitemap_paths=sitemap_paths,
            feed_items=feed_items,
            categories_fn=lambda f: (
                owner_page.categories if (owner_page := f.owner_page) else ()
            ),
            fallback_group=(
                PUBLIC_FILES_DIRECTORY_FALLBACK_ID,
                PUBLIC_FILES_DIRECTORY_FALLBACK_NAME,
            ),
            kind_fn=_file_directory_kind,
            extra_eligible=lambda f: bool(getattr(f, "is_publishable", False)),
        )

    for group in groups.values():
        group["pages"].sort(key=directory_page_sort_key)
    snapshot["groups"] = sorted(
        groups.values(),
        key=directory_group_sort_key,
    )
    snapshot["sitemap_paths"] = sorted(set(sitemap_paths))
    snapshot["feed_items"] = sorted(
        feed_items,
        key=lambda item: (item["published"], item["updated"], item["path"]),
        reverse=True,
    )
    return snapshot


def discoverable_page_urls(snapshot: DirectorySnapshot) -> list[str]:
    """Return absolute indexable URLs from the shared public-discovery catalog."""
    if "sitemap_paths" in snapshot:
        return [absolute_url(path) for path in snapshot["sitemap_paths"]]
    return [
        absolute_url(page["path"])
        for group in snapshot["groups"]
        for page in group["pages"]
    ]
