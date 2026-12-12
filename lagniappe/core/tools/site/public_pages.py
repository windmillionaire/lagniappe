"""Site settings, public URLs, directory, Atom feed, crawler rules and sitemap."""

from collections.abc import Callable, Collection, Iterable, Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal, TypedDict, cast
from xml.etree import ElementTree

if TYPE_CHECKING:
    from google.cloud.datastore import Entity as DatastoreEntity, Key
    from lagniappe import Config
    from lagniappe.core.entities.file import File
    from lagniappe.core.entities.page import Page

from config.public_pages import PublicPageSettings, normalize_public_page_settings
from lagniappe import CONFIG
from lagniappe.core.definitions import Fetch, FetchReason
from lagniappe.core.definitions.manual import MANUAL_SECTIONS
from lagniappe.core.entities import Entities
from lagniappe.core.exceptions import capture
from lagniappe.core.properties.page_public import normalize_public_settings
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


SITEMAP_URL_LIMIT = 50_000
PUBLIC_DIRECTORY_FALLBACK_ID = "public-pages"
PUBLIC_DIRECTORY_FALLBACK_NAME = "Public Pages"
PUBLIC_FILES_DIRECTORY_FALLBACK_ID = "public-files"
PUBLIC_FILES_DIRECTORY_FALLBACK_NAME = "Public Files"
_EPOCH_ISO = "1970-01-01T00:00:00Z"


class RenderedPublicLink(TypedDict):
    label: str
    url: str
    external: bool


class SitemapLimitError(RuntimeError):
    """A single sitemap cannot safely represent all discoverable pages."""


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
