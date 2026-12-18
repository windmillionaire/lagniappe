"""Unit contracts for runtime-safe site administration services."""

from datetime import datetime, UTC
from types import SimpleNamespace
from unittest.mock import Mock

from google.cloud.datastore import Entity as DatastoreEntity, Key
import pytest

from lagniappe.core.definitions import FetchDepth, FetchReason
from lagniappe.core.definitions.manual import MANUAL_SECTIONS
from lagniappe.core.entities.group import UserGroup
from lagniappe.core.entities.page import Page
from lagniappe.core.entities.user import User
from lagniappe.core.entities.task import Task
from lagniappe.core.exceptions import UnloadedRelationError
from lagniappe.core.tools.site import admin as site_admin
from lagniappe.core.tools.site import cache_rebuild
from lagniappe.core.tools.site import images as site_images
from lagniappe.core.tools.site import recovery
from lagniappe.core.tools.site import public_documents, public_files, public_pages


pytestmark = pytest.mark.unit


def _public_page(document, *, assets=None, settings=None, **values):
    assets = assets or {}
    page = SimpleNamespace(
        properties=SimpleNamespace(document=SimpleNamespace(html=document)),
        assets={name: {"type": "image"} for name in assets},
        public_settings=settings or {},
        name=values.pop("name", "Public Page"),
        active=values.pop("active", True),
        is_public=values.pop("is_public", True),
        entity_kind=values.pop("entity_kind", "page"),
        db=values.pop("db", {"public_id": "public-id"}),
        categories=values.pop("categories", []),
        **values,
    )
    page.get_asset = lambda name: assets.get(name)
    return page


def test_public_page_runtime_settings_prefer_live_datastore_and_fail_closed(
    monkeypatch,
):
    config = SimpleNamespace(PUBLIC_PAGE_INDEXING=False)
    monkeypatch.setattr(
        public_pages.site_database,
        "public_pages",
        lambda: {"PUBLIC_PAGE_INDEXING": True, "version": 3},
    )
    assert public_pages.runtime_settings(config=config)["PUBLIC_PAGE_INDEXING"] is True

    monkeypatch.setattr(
        public_pages.site_database,
        "public_pages",
        lambda: (_ for _ in ()).throw(RuntimeError("Datastore unavailable")),
    )
    monkeypatch.setattr(public_pages, "capture", lambda *_args, **_kwargs: None)
    assert public_pages.runtime_settings(config=config)["PUBLIC_PAGE_INDEXING"] is False


def test_public_document_images_only_include_embedded_page_assets():
    first = SimpleNamespace(
        url="/assets/page/image_first.png",
        content_type="image/png",
        fingerprint="first",
        extension="png",
    )
    unused = SimpleNamespace(
        url="/assets/page/image_unused.jpg",
        content_type="image/jpeg",
        fingerprint="unused",
        extension="jpg",
    )
    page = _public_page(
        '<p><img src="/assets/page/image_first.png" alt="First"></p>'
        '<img src="https://example.com/external.jpg">',
        assets={"image_first": first, "image_unused": unused},
    )

    candidates = public_documents.document_images(page)

    assert [(image.name, image.alt) for image in candidates] == [
        ("image_first", "First")
    ]


def test_public_image_index_reads_each_url_once_and_preserves_first_matches():
    class Image:
        content_type = "image/png"
        extension = "png"
        fingerprint = "fp"

        def __init__(self, url):
            self.source = url
            self.reads = 0

        @property
        def url(self):
            self.reads += 1
            return self.source

    assets = {
        "image_first": Image("/assets/one.png?v=old"),
        "image_alias": Image("/assets/one.png#fragment"),
        "image_second": Image("https://cdn.test/assets/two.png"),
    }
    page = _public_page(
        '<img src="https://other.test/assets/one.png" alt="Wrong host">'
        '<img src="/assets/two.png" alt="Missing host">'
        '<img src="//cdn.test/assets/two.png?v=2" alt="Two">'
        '<img src="/assets/one.png?v=new" alt="One">'
        '<img src="/assets/one.png" alt="Repeated">',
        assets=assets,
    )

    html, images = public_documents.public_document_html(
        page, lambda image: f"/pages/public/public-id/images/{image.name}.png",
    )

    assert [(image.name, image.alt) for image in images] == [
        ("image_second", "Two"), ("image_first", "One"),
    ]
    assert images[1].url == "/assets/one.png?v=old"
    assert all(asset.reads == 1 for asset in assets.values())
    assert html.count("<img") == 3
    assert html.count("/pages/public/public-id/images/image_first.png") == 2
    assert "Repeated" in html


def test_public_document_images_skips_document_html_when_no_image_assets():
    class ExplosiveDocument:
        @property
        def html(self):
            raise AssertionError("document.html must not be downloaded when no image_* assets exist")

    page = SimpleNamespace(
        assets={"document": {"type": "html", "path": "doc.html"}},
        get_asset=lambda _name: None,
        properties=SimpleNamespace(document=ExplosiveDocument()),
    )

    assert public_documents.document_images(page) == []


def test_public_document_image_names_cache_avoids_repeated_html_reads_and_honors_changes(
    monkeypatch,
):
    public_documents.clear_document_image_cache()
    redis_store: dict[str, str] = {}

    class FakeRedis:
        def get(self, key):
            value = redis_store.get(key)
            return value.encode("utf-8") if value is not None else None

        def setex(self, key, _ttl, value):
            redis_store[key] = value

    monkeypatch.setattr(public_documents.cache, "_redis", FakeRedis())

    html_reads = 0
    current_html = (
        '<p><img src="/assets/page/image_first.png" alt="First">'
        '<img src="/assets/page/image_second.png" alt="Second"></p>'
    )
    current_fingerprint = "doc-fp-v1"

    class CountingDocument:
        @property
        def fingerprint(self):
            return current_fingerprint

        @property
        def html(self):
            nonlocal html_reads
            html_reads += 1
            return current_html

    first = SimpleNamespace(
        url="/assets/page/image_first.png",
        content_type="image/png",
        fingerprint="first",
        extension="png",
    )
    second = SimpleNamespace(
        url="/assets/page/image_second.png",
        content_type="image/png",
        fingerprint="second",
        extension="png",
    )
    unused = SimpleNamespace(
        url="/assets/page/image_unused.png",
        content_type="image/png",
        fingerprint="unused",
        extension="png",
    )
    assets_map = {
        "image_first": first,
        "image_second": second,
        "image_unused": unused,
    }
    page = SimpleNamespace(
        urlsafe_key="page-public-cache-test",
        assets={name: {"type": "image"} for name in assets_map},
        get_asset=lambda name: assets_map.get(name),
        properties=SimpleNamespace(document=CountingDocument()),
    )

    try:
        # Initial page render parses HTML once and warms both local LRU and Redis.
        assert [img.name for img in public_documents.document_images(page)] == [
            "image_first",
            "image_second",
        ]
        assert html_reads == 1

        # Subsequent image requests hit local LRU with zero HTML reads.
        assert public_documents.document_image_names(page) == frozenset(
            {"image_first", "image_second"}
        )
        assert public_documents.document_image_names(page) == frozenset(
            {"image_first", "image_second"}
        )
        assert html_reads == 1

        # Another Gunicorn worker (empty local LRU) hits Redis with zero HTML reads.
        public_documents.clear_document_image_cache()
        assert public_documents.document_image_names(page) == frozenset(
            {"image_first", "image_second"}
        )
        assert html_reads == 1

        # Deleting an asset removes it immediately even before document fingerprint changes.
        assets_map.pop("image_second")
        page.assets.pop("image_second")
        assert public_documents.document_image_names(page) == frozenset({"image_first"})
        assert html_reads == 1

        # Editing the document changes document.fingerprint and invalidates old allowlist.
        current_html = "<p>No images left</p>"
        current_fingerprint = "doc-fp-v2"
        assert public_documents.document_image_names(page) == frozenset()
        assert html_reads == 2
        assert public_documents.document_image_names(page) == frozenset()
        assert html_reads == 2
    finally:
        public_documents.clear_document_image_cache()


def test_public_file_preview_scans_once_and_skips_known_missing_images(monkeypatch):
    from lagniappe.core.definitions.asset import ImageAsset

    monkeypatch.setattr(public_documents.cache, "_redis", None)
    asset = ImageAsset(
        {"path": "diagram.png", "visibility": "public", "fingerprint": "img-v1"},
        name="image_1",
    )
    assets = {"image_1": asset}
    page = _public_page(
        f'<img src="{asset.url}" alt="Diagram">',
        assets=assets,
        urlsafe_key="preview-owner",
    )
    document = page.properties.document
    document.fingerprint = "doc-v1"
    file = SimpleNamespace(
        name="Guide",
        properties=SimpleNamespace(file=SimpleNamespace(image=False)),
        owner_page=page,
        public_settings={"preview_image_asset": "page_doc:image_1"},
    )
    scans = Mock(wraps=public_documents.document_images)
    monkeypatch.setattr(public_documents, "document_images", scans)
    public_documents.clear_document_image_cache()
    try:
        preview = public_files.resolve_file_preview_image(file)
        assert preview is not None and preview.asset is asset
        assert preview.alt == "Diagram"
        assert scans.call_count == 1

        # The asset still exists, but the new revision no longer embeds it.
        document.html = "<p>Text only</p>"
        document.fingerprint = "doc-v2"
        assert public_files.resolve_file_preview_image(file) is None
        assert public_files.resolve_file_preview_image(file) is None
        assert scans.call_count == 2

        document.html = f'<img src="{asset.url}">'
        document.fingerprint = "doc-v3"
        preview = public_files.resolve_file_preview_image(file)
        assert preview is not None and preview.alt == "Preview for Guide"
        assert scans.call_count == 3

        # A cached name alone cannot authorize a different asset at the same key.
        assets["image_1"] = ImageAsset(
            {"path": "replacement.png", "visibility": "public"}, name="image_1"
        )
        assert public_files.resolve_file_preview_image(file) is None
    finally:
        public_documents.clear_document_image_cache()


def test_public_document_rewrites_only_embedded_page_images():
    asset = SimpleNamespace(
        url="/assets/page/image_first.png",
        content_type="image/png",
        fingerprint="first",
        extension="png",
    )
    page = _public_page(
        '<p><img src="/assets/page/image_first.png" alt="First"></p>'
        '<img src="https://example.com/external.jpg">',
        assets={"image_first": asset},
    )

    html, candidates = public_documents.public_document_html(
        page,
        lambda image: f"/pages/public/public-id/images/{image.name}.png",
    )

    assert "/pages/public/public-id/images/image_first.png" in html
    assert "https://example.com/external.jpg" not in html
    assert [image.name for image in candidates] == ["image_first"]

    forged, _ = public_documents.public_document_html(
        page,
        lambda image: (
            f"https://attacker.test/pages/public/public-id/images/{image.name}.png"
        ),
        public_origin="https://site.test/pages/public/public-id",
    )

    assert "<img" not in forged


def test_public_metadata_uses_safe_fallbacks_and_selected_document_image(monkeypatch):
    asset = SimpleNamespace(
        url="/assets/page/image_first.png",
        content_type="image/png",
        fingerprint="first",
        extension="png",
    )
    page = _public_page(
        '<p>A document-only description.</p><img src="/assets/page/image_first.png" alt="Diagram">',
        assets={"image_first": asset},
        settings={"preview_image_asset": "image_first"},
        name="Internal Name",
        description="Must not leak",
    )

    result = public_documents.metadata(
        page,
        canonical_url="https://site.test/pages/public/id",
        site_image_url="https://site.test/images/logo.png",
        public_image_url=lambda image: (
            f"https://site.test/pages/public/public-id/images/{image.name}.png"
        ),
        indexing=True,
    )

    assert result["title"] == "Internal Name"
    assert result["description"] == "A document-only description."
    assert "Must not leak" not in result.values()
    assert result["image"] == (
        "https://site.test/pages/public/public-id/images/image_first.png"
    )
    assert result["image_alt"] == "Diagram"
    assert result["robots"] == "index, follow"


def test_rendered_public_document_lru_caches_html_toc_and_invalidates_on_changes(
    monkeypatch,
):
    public_documents.clear_document_image_cache()
    monkeypatch.setattr(public_documents.cache, "_redis", None)

    html_reads = 0
    sanitize_calls = 0
    metadata_calls = 0
    soup_calls = 0
    current_html = (
        "<h1>Title</h1><h2>One</h2><p>First body copy.</p>"
        '<h2>Two</h2><img src="/assets/page/image_first.png" alt="Fig 1">'
        "<h2>Three</h2>"
    )
    current_fingerprint: str | None = "doc-fp-1"
    current_generation: str | None = "gen-1"

    orig_sanitize = public_documents.sanitize_public_document_html
    orig_metadata = public_documents._extract_public_metadata
    orig_soup = public_documents.BeautifulSoup

    def tracked_sanitize(*args, **kwargs):
        nonlocal sanitize_calls
        sanitize_calls += 1
        return orig_sanitize(*args, **kwargs)

    def tracked_metadata(*args, **kwargs):
        nonlocal metadata_calls
        metadata_calls += 1
        return orig_metadata(*args, **kwargs)

    def tracked_soup(*args, **kwargs):
        nonlocal soup_calls
        soup_calls += 1
        return orig_soup(*args, **kwargs)

    monkeypatch.setattr(public_documents, "sanitize_public_document_html", tracked_sanitize)
    monkeypatch.setattr(public_documents, "_extract_public_metadata", tracked_metadata)
    monkeypatch.setattr(public_documents, "BeautifulSoup", tracked_soup)
    cache_key = Mock(wraps=public_documents._rendered_document_cache_key)
    lookup = Mock(wraps=public_documents._RENDERED_DOCUMENT_CACHE.get)
    monkeypatch.setattr(public_documents, "_rendered_document_cache_key", cache_key)
    monkeypatch.setattr(public_documents._RENDERED_DOCUMENT_CACHE, "get", lookup)

    class _TrackedDocument:
        @property
        def fingerprint(self):
            return current_fingerprint

        @property
        def html(self):
            nonlocal html_reads
            html_reads += 1
            return current_html

    asset = SimpleNamespace(
        url="/assets/page/image_first.png",
        content_type="image/png",
        fingerprint="img-fp-1",
        extension="png",
    )
    assets_map: dict[str, object] = {"image_first": asset}
    page = SimpleNamespace(
        urlsafe_key="page-rendered-cache-1",
        public_id="pub1",
        name="Article",
        description="",
        public_settings={"allow_indexing": True},
        properties=SimpleNamespace(document=_TrackedDocument()),
        assets={
            "image_first": {
                "type": "image",
                "path": "page_image_first.png",
                "visibility": "private",
                "fingerprint": "img-fp-1",
            }
        },
        get_asset=lambda name: (
            SimpleNamespace(generation=current_generation)
            if name == "document"
            else assets_map.get(name)
        ),
    )

    def render_meta(origin="https://site.test/public/article"):
        return public_documents.metadata(
            page,
            canonical_url=origin,
            site_image_url="https://site.test/images/logo.png",
            public_image_url=lambda image: (
                f"{origin.split('/public/')[0]}/pages/public/{page.public_id}/images/{image.name}.png"
            ),
            indexing=True,
        )

    try:
        # 1. Cold render compiles once and shares one BeautifulSoup parse for ToC + fallback description.
        first = render_meta()
        assert cache_key.call_count == lookup.call_count == 1
        assert html_reads == 1
        assert sanitize_calls == 1
        assert metadata_calls == 1
        assert soup_calls == 2  # 1 in document_images() + 1 shared in _extract_public_metadata()
        assert len(first["toc"]) == 3
        assert "First body copy." in first["description"]

        # 2. Warm render hits LRU with zero GCS reads and zero HTML/BS4/nh3 work.
        second = render_meta()
        assert cache_key.call_count == lookup.call_count == 2
        assert second["document"] == first["document"]
        assert second["toc"] == first["toc"]
        assert html_reads == 1
        assert sanitize_calls == 1
        assert metadata_calls == 1
        assert soup_calls == 2

        # 3. Live SEO settings update immediately without invalidating the document body cache.
        page.public_settings = {
            "allow_indexing": False,
            "title": "Custom SEO Title",
            "description": "Custom SEO Summary",
        }
        updated_meta = render_meta()
        assert updated_meta["title"] == "Custom SEO Title"
        assert updated_meta["description"] == "Custom SEO Summary"
        assert updated_meta["robots"] == "noindex, follow"
        assert html_reads == 1
        assert sanitize_calls == 1

        # 4. Editing document version invalidates cleanly.
        current_html = "<h1>Title</h1><h2>One</h2><p>Revised copy.</p>"
        current_fingerprint = "doc-fp-2"
        page.public_settings = {"allow_indexing": True}
        revised = render_meta()
        assert "Revised copy." in revised["description"]
        assert html_reads == 2
        assert sanitize_calls == 2

        # 5. Changing an image asset descriptor invalidates cleanly.
        page.assets["image_first"]["fingerprint"] = "img-fp-2"
        render_meta()
        assert html_reads == 3

        # 6. Changing canonical origin or public_id invalidates cleanly.
        render_meta(origin="https://other.test/public/article")
        assert html_reads == 4
        page.public_id = "pub2"
        render_meta()
        assert html_reads == 5

        # 7. Oversized entries skip storage but reuse metadata within each render.
        monkeypatch.setattr(public_documents._RENDERED_DOCUMENT_CACHE, "_max_entry_bytes", 1)
        current_fingerprint = "doc-too-large"
        for expected in (6, 7):
            assert "Revised copy." in render_meta()["description"]
            assert html_reads == metadata_calls == expected

        # 8. Unversioned documents bypass the cache cleanly.
        reads_before = lookup.call_count
        current_fingerprint = None
        current_generation = None
        render_meta()
        render_meta()
        assert html_reads == metadata_calls == 9
        assert lookup.call_count == reads_before
    finally:
        public_documents.clear_document_image_cache()


def test_public_manual_metadata_and_urls_are_canonical(monkeypatch):
    monkeypatch.setattr(
        public_pages,
        "absolute_url",
        lambda path: f"https://site.test{path}",
    )

    overview = public_pages.manual_metadata(
        MANUAL_SECTIONS[0],
        indexing=True,
        app_name="Demo",
    )
    forms_section = next(s for s in MANUAL_SECTIONS if s["key"] == "forms")
    forms = public_pages.manual_metadata(
        forms_section,
        indexing=False,
        app_name="Demo",
    )

    assert overview == {
        "path": "/manual/",
        "canonical_url": "https://site.test/manual/",
        "title": "Overview — Demo Manual",
        "description": "Learn how Demo organizes knowledge, checklists, forms, projects, and AI tools in one collaborative workspace.",
        "robots": "index, follow",
    }
    assert forms == {
        "path": "/manual/forms",
        "canonical_url": "https://site.test/manual/forms",
        "title": "Forms — Demo Manual",
        "description": "Compare page and task forms, try a conditional question, and learn how to change a form that already has answers.",
        "robots": "noindex, follow",
    }

    urls = public_pages.discoverable_manual_urls()
    assert len(urls) == len(MANUAL_SECTIONS)
    assert urls[0] == "https://site.test/manual/"
    assert "https://site.test/manual/overview" not in urls
    assert "https://site.test/manual/security" in urls
    assert not any("/manual/section/" in url for url in urls)


def test_robots_text_allows_public_surface_and_advertises_enabled_sitemap():
    disabled = public_pages.robots_text(
        False,
        sitemap_url="https://site.test/sitemap.xml",
        public_manual=True,
    )
    enabled = public_pages.robots_text(
        True,
        sitemap_url="https://site.test/sitemap.xml",
        public_manual=True,
    )
    private_manual = public_pages.robots_text(
        True,
        sitemap_url="https://site.test/sitemap.xml",
        public_manual=False,
    )

    assert "Disallow: /" in disabled
    assert "Allow: /public/" in disabled
    assert "Allow: /pages/public/" in disabled
    assert "Allow: /manual/" in disabled
    assert "Disallow: /manual/section/" in disabled
    assert "Sitemap:" not in disabled
    assert "Sitemap: https://site.test/sitemap.xml" in enabled
    assert "Allow: /manual/" not in private_manual


def test_sitemap_xml_is_sorted_deduped_and_fails_closed_at_limit(monkeypatch):
    xml = public_pages.sitemap_xml(
        ["https://site.test/z", "https://site.test/a", "https://site.test/z"]
    )
    assert xml.index("https://site.test/a") < xml.index("https://site.test/z")
    assert xml.count("https://site.test/z") == 1

    monkeypatch.setattr(public_pages, "SITEMAP_URL_LIMIT", 1)
    with pytest.raises(public_pages.SitemapLimitError):
        public_pages.sitemap_xml(["https://site.test/a", "https://site.test/b"])


def test_public_directory_snapshot_groups_safe_metadata_and_avoids_documents(
    monkeypatch,
):
    alpha = SimpleNamespace(urlsafe_key="alpha-key", name="Alpha")
    fetch_requests = []
    pages = [
        _public_page(
            "document must not be read",
            name="Zulu",
            settings={
                "title": "A public title",
                "description": "An explicit public description.",
                "directory_category": "alpha-key",
            },
            categories=[alpha],
            db={"public_id": "included"},
        ),
        _public_page(
            "private document text",
            name="Fallback Page",
            settings={"directory_category": "detached-key"},
            categories=[alpha],
            db={"public_id": "fallback"},
        ),
        _public_page("", active=False, db={"public_id": "inactive"}),
        _public_page(
            "",
            settings={"allow_indexing": False},
            db={"public_id": "opted-out"},
        ),
        _public_page(
            "",
            name="Unlisted Indexable",
            settings={"allow_indexing": True, "show_in_directory": False},
            db={"public_id": "unlisted-indexable"},
        ),
        _public_page(
            "",
            name="Home Only",
            settings={"allow_indexing": False, "show_in_directory": True},
            db={"public_id": "home-only"},
        ),
        _public_page("", entity_kind="project", db={"public_id": "wrong-kind"}),
    ]
    monkeypatch.setattr(
        public_pages.database_get,
        "discoverable_page_rows",
        lambda: ["candidate"],
    )
    monkeypatch.setattr(
        public_pages.database_get,
        "discoverable_file_rows",
        lambda: [],
    )
    monkeypatch.setattr(
        public_pages.Entities,
        "fetch",
        lambda *_rows, request: fetch_requests.append(request) or pages,
    )
    monkeypatch.setattr(
        public_pages,
        "runtime_settings",
        lambda: {"PUBLIC_PAGE_INDEXING": True},
    )

    snapshot = public_pages.public_directory_snapshot()

    assert snapshot == {
        "schema": 3,
        "site_directory": True,
        "site_indexing": True,
        "feed_enabled": False,
        "home_intro": "",
        "home_links": [],
        "groups": [
            {
                "id": "category:alpha-key",
                "name": "Alpha",
                "pages": [
                    {
                        "path": "/pages/public/included",
                        "title": "A public title",
                        "description": "An explicit public description.",
                        "kind": "page",
                    }
                ],
            },
            {
                "id": "public-pages",
                "name": "Public Pages",
                "pages": [
                    {
                        "path": "/pages/public/fallback",
                        "title": "Fallback Page",
                        "description": None,
                        "kind": "page",
                    },
                    {
                        "path": "/pages/public/home-only",
                        "title": "Home Only",
                        "description": None,
                        "kind": "page",
                    },
                ],
            },
        ],
        "sitemap_paths": [
            "/pages/public/fallback",
            "/pages/public/included",
            "/pages/public/unlisted-indexable",
        ],
        "feed_items": [
            {
                "path": "/pages/public/included",
                "title": "A public title",
                "summary": "An explicit public description.",
                "published": "1970-01-01T00:00:00Z",
                "updated": "1970-01-01T00:00:00Z",
                "kind": "page",
            },
            {
                "path": "/pages/public/home-only",
                "title": "Home Only",
                "summary": None,
                "published": "1970-01-01T00:00:00Z",
                "updated": "1970-01-01T00:00:00Z",
                "kind": "page",
            },
            {
                "path": "/pages/public/fallback",
                "title": "Fallback Page",
                "summary": None,
                "published": "1970-01-01T00:00:00Z",
                "updated": "1970-01-01T00:00:00Z",
                "kind": "page",
            },
        ],
    }
    assert "document" not in str(snapshot).lower()
    assert [request.depth for request in fetch_requests] == [FetchDepth.DIRECT]


def test_public_directory_snapshot_orders_pinned_pages_and_groups_first(monkeypatch):
    alpha = SimpleNamespace(urlsafe_key="alpha-key", name="Alpha")
    pages = [
        _public_page(
            "",
            name="Aardvark Guide",
            settings={"directory_category": "alpha-key"},
            categories=[alpha],
            db={"public_id": "alpha-plain"},
        ),
        _public_page(
            "",
            name="Why Lagniappe?",
            settings={"directory_order": 1},
            db={"public_id": "welcome"},
        ),
        _public_page(
            "",
            name="Approach to AI",
            settings={"directory_order": 2},
            db={"public_id": "ai"},
        ),
        _public_page(
            "",
            name="About",
            settings={},
            db={"public_id": "about"},
        ),
    ]
    monkeypatch.setattr(public_pages.database_get, "discoverable_page_rows", lambda: ["row"])
    monkeypatch.setattr(public_pages.database_get, "discoverable_file_rows", lambda: [])
    monkeypatch.setattr(public_pages.Entities, "fetch", lambda *_rows, request: pages)
    monkeypatch.setattr(public_pages, "runtime_settings", lambda: {"PUBLIC_PAGE_INDEXING": True})

    snapshot = public_pages.public_directory_snapshot()

    assert [group["name"] for group in snapshot["groups"]] == ["Public Pages", "Alpha"]
    assert [page["title"] for page in snapshot["groups"][0]["pages"]] == [
        "Why Lagniappe?",
        "Approach to AI",
        "About",
    ]
    assert snapshot["groups"][0]["pages"][0]["order"] == 1
    assert "order" not in snapshot["groups"][0]["pages"][2]


def test_public_directory_snapshot_skips_page_query_when_discovery_is_off(
    monkeypatch,
):
    monkeypatch.setattr(
        public_pages,
        "runtime_settings",
        lambda: {"PUBLIC_PAGE_INDEXING": False},
    )
    monkeypatch.setattr(
        public_pages.database_get,
        "discoverable_page_rows",
        lambda: (_ for _ in ()).throw(AssertionError("unexpected page query")),
    )

    assert public_pages.public_directory_snapshot() == {
        "schema": 3,
        "site_directory": False,
        "site_indexing": False,
        "feed_enabled": False,
        "home_intro": "",
        "home_links": [],
        "groups": [],
        "sitemap_paths": [],
        "feed_items": [],
    }


def test_public_directory_snapshot_handles_independent_site_switches(monkeypatch):
    pages = [
        _public_page(
            "",
            name="Both",
            settings={
                "allow_indexing": True,
                "show_in_directory": True,
                "published_at": "2026-12-08T10:00:00Z",
            },
            db={"public_id": "both"},
        ),
        _public_page(
            "",
            name="Index Only",
            settings={"allow_indexing": True, "show_in_directory": False},
            db={"public_id": "idx"},
        ),
    ]
    monkeypatch.setattr(public_pages.database_get, "discoverable_page_rows", lambda: ["row"])
    monkeypatch.setattr(public_pages.database_get, "discoverable_file_rows", lambda: [])
    monkeypatch.setattr(public_pages.Entities, "fetch", lambda *_rows, request: pages)

    # Directory on, indexing off: populates groups/feed, omits sitemap.
    monkeypatch.setattr(
        public_pages,
        "runtime_settings",
        lambda: {
            "PUBLIC_DIRECTORY_ENABLED": True,
            "PUBLIC_PAGE_INDEXING": False,
            "PUBLIC_FEED_ENABLED": True,
            "PUBLIC_HOME_INTRO": "Welcome",
            "PUBLIC_HOME_LINKS": [{"label": "GitHub", "url": "https://github.com/example"}],
        },
    )
    dir_only = public_pages.public_directory_snapshot()
    assert dir_only["site_directory"] is True
    assert dir_only["site_indexing"] is False
    assert dir_only["feed_enabled"] is True
    assert dir_only["home_intro"] == "Welcome"
    assert [p["path"] for p in dir_only["groups"][0]["pages"]] == ["/pages/public/both"]
    assert dir_only["sitemap_paths"] == []
    assert [i["path"] for i in dir_only["feed_items"]] == ["/pages/public/both"]

    # Directory off, indexing on: populates sitemap, omits groups/feed/intro.
    monkeypatch.setattr(
        public_pages,
        "runtime_settings",
        lambda: {
            "PUBLIC_DIRECTORY_ENABLED": False,
            "PUBLIC_PAGE_INDEXING": True,
            "PUBLIC_FEED_ENABLED": True,
            "PUBLIC_HOME_INTRO": "Welcome",
            "PUBLIC_HOME_LINKS": [{"label": "GitHub", "url": "https://github.com/example"}],
        },
    )
    idx_only = public_pages.public_directory_snapshot()
    assert idx_only["site_directory"] is False
    assert idx_only["site_indexing"] is True
    assert idx_only["feed_enabled"] is False
    assert idx_only["home_intro"] == ""
    assert idx_only["home_links"] == []
    assert idx_only["groups"] == []
    assert idx_only["feed_items"] == []
    assert idx_only["sitemap_paths"] == ["/pages/public/both", "/pages/public/idx"]


def test_public_directory_snapshot_skips_missing_db_public_id_and_defers_owner_page(
    monkeypatch,
):
    class NoFallbackPage:
        entity_kind = "page"
        active = True
        is_public = True
        restricted_to = None
        name = "No DB ID"
        db: dict[str, object] = {}
        public_settings = {"allow_indexing": True, "show_in_directory": True}
        categories: list[object] = []

        @property
        def public_id(self):
            raise AssertionError("snapshot must not fall back to entity.public_id")

    class SitemapOnlyFile:
        entity_kind = "file"
        active = True
        is_public = True
        is_publishable = True
        restricted_to = None
        name = "Guide.pdf"
        db = {"public_id": "file-idx"}
        public_settings = {"allow_indexing": True, "show_in_directory": False}

        @property
        def owner_page(self):
            raise AssertionError("sitemap-only files must not touch owner_page")

    monkeypatch.setattr(
        public_pages.database_get, "discoverable_page_rows", lambda: ["page-row"]
    )
    monkeypatch.setattr(
        public_pages.database_get, "discoverable_file_rows", lambda: ["file-row"]
    )
    monkeypatch.setattr(
        public_pages.Entities,
        "fetch",
        lambda *rows, request: [NoFallbackPage()]
        if rows == ("page-row",)
        else [SitemapOnlyFile()],
    )
    monkeypatch.setattr(
        public_pages,
        "runtime_settings",
        lambda: {
            "PUBLIC_DIRECTORY_ENABLED": True,
            "PUBLIC_PAGE_INDEXING": True,
            "PUBLIC_FEED_ENABLED": True,
        },
    )

    snapshot = public_pages.public_directory_snapshot()
    assert snapshot["groups"] == []
    assert snapshot["feed_items"] == []
    assert snapshot["sitemap_paths"] == ["/files/public/file-idx"]


def test_extract_public_toc_and_atom_feed_xml(monkeypatch):
    from lagniappe.core.tools.files.html import sanitize_public_document_html

    rendered = sanitize_public_document_html(
        "<h1>Title</h1>"
        "<h2>Main</h2>"
        "<p>Intro</p>"
        "<h2>Overview</h2>"
        "<h3>Overview</h3>"
        "<details><summary>Toggle</summary><h2>Hidden Heading</h2></details>"
        "<h3>Final Notes!</h3>",
        [],
        heading_anchors=True,
    )
    toc = public_documents.extract_public_toc(rendered)
    assert toc == [
        {"id": "main-2", "text": "Main", "level": 2},
        {"id": "overview", "text": "Overview", "level": 2},
        {"id": "overview-2", "text": "Overview", "level": 3},
        {"id": "final-notes", "text": "Final Notes!", "level": 3},
    ]
    assert 'id="main-2"' in str(rendered)
    assert 'id="overview"' in str(rendered)
    assert 'id="overview-2"' in str(rendered)
    assert 'id="final-notes"' in str(rendered)
    assert "Hidden Heading" in str(rendered)
    assert 'id="hidden-heading"' not in str(rendered)

    # Multi-H1 documents keep all H1–H3 headings so non-title H1s are never dropped.
    multi_h1 = sanitize_public_document_html(
        "<h1>Why Not React?</h1>"
        "<h2>My Background</h2>"
        "<h2>Components vs. Components</h2>"
        "<h3>Deep Dive</h3>"
        "<h1>The End</h1>",
        [],
        heading_anchors=True,
    )
    assert public_documents.extract_public_toc(multi_h1) == [
        {"id": "why-not-react", "text": "Why Not React?", "level": 1},
        {"id": "my-background", "text": "My Background", "level": 2},
        {"id": "components-vs-components", "text": "Components vs. Components", "level": 2},
        {"id": "deep-dive", "text": "Deep Dive", "level": 3},
        {"id": "the-end", "text": "The End", "level": 1},
    ]

    # H1-only documents and mid-document H1s also stay in the ToC.
    only_h1 = sanitize_public_document_html(
        "<h1>Part One</h1><h1>Part Two</h1><h1>Part Three</h1>",
        [],
        heading_anchors=True,
    )
    assert [item["text"] for item in public_documents.extract_public_toc(only_h1)] == [
        "Part One",
        "Part Two",
        "Part Three",
    ]
    mid_h1 = sanitize_public_document_html(
        "<h2>Intro</h2><h1>Appendix</h1><h2>Notes</h2>",
        [],
        heading_anchors=True,
    )
    assert [
        (item["text"], item["level"])
        for item in public_documents.extract_public_toc(mid_h1)
    ] == [("Intro", 2), ("Appendix", 1), ("Notes", 2)]

    monkeypatch.setattr(public_pages, "absolute_url", lambda path: f"https://site.test{path}")
    xml = public_pages.atom_feed_xml(
        [
            {
                "path": "/pages/public/older",
                "title": "Older",
                "summary": None,
                "published": "2026-12-01T00:00:00Z",
                "updated": "2026-12-02T00:00:00Z",
                "kind": "page",
            },
            {
                "path": "/pages/public/newer",
                "title": "Newer",
                "summary": "Short summary",
                "published": "2026-12-09T00:00:00Z",
                "updated": "2026-12-09T01:00:00Z",
                "kind": "page",
            },
        ],
        feed_url="https://site.test/public/feed.xml",
        home_url="https://site.test/public/",
        title="Lagniappe",
        subtitle="Self-deployed workspace",
    )
    assert 'xmlns="http://www.w3.org/2005/Atom"' in xml
    assert "<subtitle>Self-deployed workspace</subtitle>" in xml
    assert xml.index("<title>Newer</title>") < xml.index("<title>Older</title>")
    assert "<summary>Short summary</summary>" in xml


def test_public_slug_claims_stale_recovery_release_and_snapshot_paths(monkeypatch):
    from contextlib import nullcontext
    from io import BytesIO
    import json
    from google.cloud import datastore
    from PIL import Image
    from lagniappe.core.definitions.asset import FileAsset, ImageAsset
    from lagniappe.core.entities import Entities
    from lagniappe.core.mutations.executor import _release_deleted_public_slugs
    from lagniappe.core.tools.database import public_slugs
    from lagniappe.core.tools.database import core as database_core
    from testing.utility.test_entities import TestEntities

    store: dict[tuple[str, object], dict[str, object]] = {}

    class FakeEntity(dict):
        def __init__(self, key, exclude_from_indexes=()):
            super().__init__()
            self.key = key
            self.exclude_from_indexes = set(exclude_from_indexes)

    class FakeDatastore:
        def key(self, kind, ident):
            return datastore.Key(kind, ident, project="test-project")

        def entity(self, key, exclude_from_indexes=()):
            return FakeEntity(key, exclude_from_indexes=exclude_from_indexes)

        def transaction(self):
            return nullcontext()

        def get(self, key):
            return store.get((key.kind, key.id_or_name))

        def put(self, entity):
            store[(entity.key.kind, entity.key.id_or_name)] = entity

        def delete(self, key):
            store.pop((key.kind, key.id_or_name), None)

    fake_ds = FakeDatastore()
    monkeypatch.setattr(public_slugs, "DATA", SimpleNamespace(datastore=fake_ds))
    monkeypatch.setattr(database_core, "DATA", SimpleNamespace(datastore=fake_ds))

    page_a_key = fake_ds.key("instances", 10)
    page_b_key = fake_ds.key("instances", 20)
    owner_a_row = fake_ds.entity(page_a_key)
    owner_a_row["active"] = True
    owner_a_row["public_settings"] = json.dumps({"slug": "why-app-engine"})
    fake_ds.put(owner_a_row)

    # Initial claim succeeds and re-claiming by same owner is idempotent.
    public_slugs.claim_slug(
        "why-app-engine",
        entity_key=page_a_key,
        entity_kind="page",
        public_id="puba",
    )
    public_slugs.claim_slug(
        "why-app-engine",
        entity_key=page_a_key,
        entity_kind="page",
        public_id="puba",
    )
    assert public_slugs.get_claim("why-app-engine")["entity_key"] == page_a_key

    # Conflicting live owner raises PublicSlugConflictError.
    with pytest.raises(public_slugs.PublicSlugConflictError):
        public_slugs.claim_slug(
            "why-app-engine",
            entity_key=page_b_key,
            entity_kind="page",
            public_id="pubb",
        )

    # Wrong owner cannot release another entity's claim.
    public_slugs.release_slug("why-app-engine", entity_key=page_b_key)
    assert public_slugs.get_claim("why-app-engine") is not None

    # Stale claim (owner cleared slug or deleted) can be reclaimed cleanly.
    owner_a_row["public_settings"] = json.dumps({"slug": None})
    public_slugs.claim_slug(
        "why-app-engine",
        entity_key=page_b_key,
        entity_kind="page",
        public_id="pubb",
    )
    assert public_slugs.get_claim("why-app-engine")["entity_key"] == page_b_key

    # Deleting an entity with a slug releases its claim via _release_deleted_public_slugs.
    deleted_page = SimpleNamespace(
        entity_kind="page",
        key=page_b_key,
        db={"public_settings": json.dumps({"slug": "why-app-engine"})},
    )
    _release_deleted_public_slugs([deleted_page])
    assert public_slugs.get_claim("why-app-engine") is None

    # prepare_file_preview_upload strips EXIF, resizes >1600px, keeps alpha PNG / opaque JPEG, rejects invalid.
    opaque = Image.new("RGB", (2000, 1000), color=(20, 80, 140))
    opaque_buf = BytesIO()
    opaque.save(opaque_buf, format="JPEG")
    prepared_jpg = public_files.prepare_file_preview_upload(BytesIO(opaque_buf.getvalue()))
    assert prepared_jpg.content_type == "image/jpeg"
    with Image.open(prepared_jpg) as out_jpg:
        assert max(out_jpg.size) == 1600

    alpha = Image.new("RGBA", (320, 200), color=(10, 20, 30, 128))
    alpha_buf = BytesIO()
    alpha.save(alpha_buf, format="PNG")
    prepared_png = public_files.prepare_file_preview_upload(BytesIO(alpha_buf.getvalue()))
    assert prepared_png.content_type == "image/png"

    with pytest.raises(Exception, match="PNG, JPEG, GIF, or WebP"):
        public_files.prepare_file_preview_upload(BytesIO(b"<svg><script>alert(1)</script></svg>"))
    with pytest.raises(Exception, match="empty"):
        public_files.prepare_file_preview_upload(BytesIO(b""))

    # file_preview_images & resolve_file_preview_image cover custom upload, doc images, sibling image, and IDOR guard.
    TestEntities.initialize(Entities)
    owner_page = TestEntities.get("PAGE", {"name": "Owner Page"})
    owner_page._key = fake_ds.key("instances", 501)
    owner_page.db["active"] = True
    other_page = TestEntities.get("PAGE", {"name": "Other Page"})
    other_page._key = fake_ds.key("instances", 502)
    other_page.db["active"] = True

    doc_img = ImageAsset({"path": "doc_1.png", "visibility": "private", "fingerprint": "fpdoc"}, name="image_1", entity=owner_page)
    owner_page.test_spec["assets"] = {"image_1": doc_img}
    monkeypatch.setattr(
        public_documents,
        "document_images",
        lambda p: [
            public_documents.DocumentImage(
                name="image_1",
                url="/assets/owner/image_1.png",
                alt="Hero diagram",
                content_type="image/png",
                fingerprint="fpdoc",
                extension="png",
            )
        ] if p is owner_page else [],
    )
    sibling = TestEntities.get("FILE", {"name": "Cover Photo"})
    sibling._key = fake_ds.key("files", 601)
    sibling.db["active"] = True
    sibling.mimetype = "image/png"
    sibling.filename = "cover.png"
    sibling.db["page"] = owner_page.key
    sibling.properties.page._value = owner_page
    sibling_asset = FileAsset({"path": "files/cover.png", "visibility": "private", "fingerprint": "fpsib"}, name="file", entity=sibling)
    sibling.test_spec["assets"] = {"file": sibling_asset}

    foreign_sibling = TestEntities.get("FILE", {"name": "Other Cover"})
    foreign_sibling._key = fake_ds.key("files", 602)
    foreign_sibling.db["active"] = True
    foreign_sibling.mimetype = "image/png"
    foreign_sibling.filename = "other.png"
    foreign_sibling.db["page"] = other_page.key
    foreign_sibling.properties.page._value = other_page
    foreign_sibling.test_spec["assets"] = {
        "file": FileAsset({"path": "files/other.png", "visibility": "private"}, name="file", entity=foreign_sibling)
    }

    artifact = TestEntities.get("FILE", {"name": "Interactive Tool"})
    artifact._key = fake_ds.key("files", 600)
    artifact.db["active"] = True
    artifact.mimetype = "text/html"
    artifact.filename = "tool.html"
    artifact.db["page"] = owner_page.key
    artifact.properties.page._value = owner_page
    custom_asset = ImageAsset({"path": "files/custom_preview.jpg", "visibility": "private", "fingerprint": "fpcust"}, name="public_preview", entity=artifact)
    artifact.test_spec["assets"] = {"public_preview": custom_asset}
    owner_page.properties.files._value = [artifact, sibling]

    choices = public_files.file_preview_images(artifact)
    assert [c["name"] for c in choices] == [
        "file:public_preview",
        "page_doc:image_1",
        f"page_file:{sibling.urlsafe_key}",
    ]

    artifact.public_settings = {"preview_image_asset": "file:public_preview"}
    assert public_files.resolve_file_preview_image(artifact).fingerprint == "fpcust"

    artifact.public_settings = {"preview_image_asset": "page_doc:image_1"}
    assert public_files.resolve_file_preview_image(artifact).fingerprint == "fpdoc"

    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda key, **_kw: sibling if key == sibling.urlsafe_key else (foreign_sibling if key == foreign_sibling.urlsafe_key else None),
    )
    artifact.public_settings = {"preview_image_asset": f"page_file:{sibling.urlsafe_key}"}
    assert public_files.resolve_file_preview_image(artifact).fingerprint == "fpsib"

    # IDOR guard: sibling from another page is rejected.
    artifact.public_settings = {"preview_image_asset": f"page_file:{foreign_sibling.urlsafe_key}"}
    assert public_files.resolve_file_preview_image(artifact) is None

    # Restricted owner page fails closed for doc & sibling images.
    owner_page.db["restricted_to"] = ["admin"]
    artifact.public_settings = {"preview_image_asset": "page_doc:image_1"}
    assert public_files.resolve_file_preview_image(artifact) is None


def test_discoverable_page_urls_use_cached_directory_snapshot(monkeypatch):
    monkeypatch.setattr(
        public_pages,
        "absolute_url",
        lambda path: f"https://site.test{path}",
    )
    snapshot = {
        "groups": [
            {
                "pages": [
                    {
                        "path": "/pages/public/home-only",
                        "title": "Home Only",
                        "description": None,
                    }
                ]
            }
        ],
        "sitemap_paths": [
            "/pages/public/included",
            "/pages/public/unlisted-indexable",
        ],
    }
    assert public_pages.discoverable_page_urls(snapshot) == [
        "https://site.test/pages/public/included",
        "https://site.test/pages/public/unlisted-indexable",
    ]
    assert public_pages.discoverable_page_urls({"groups": snapshot["groups"]}) == [
        "https://site.test/pages/public/home-only"
    ]


def test_manual_directory_group_preserves_authored_section_order():
    group = public_pages.manual_directory_group()

    assert group["name"] == "Manual"
    assert [page["title"] for page in group["pages"]] == [
        section["name"] for section in MANUAL_SECTIONS
    ]
    assert group["pages"][0]["path"] == "/manual/"
    assert all(page["description"] is None for page in group["pages"])


def test_deployment_settings_merge_live_values_over_runtime_defaults(monkeypatch):
    config = SimpleNamespace(
        **{key: value for key, value in site_admin.DEFAULT_DEPLOYMENT_SETTINGS.items()}
    )
    config.DEPLOY_MAX_INSTANCES = "5"
    monkeypatch.setattr(
        site_admin.site_database,
        "deployment",
        lambda: {
            "DEPLOY_MAX_INSTANCES": "7",
            "DEPLOY_MIN_IDLE_INSTANCES": "2",
            "DEPLOY_WORKER_COUNT": "12",
            "version": 2,
        },
    )
    settings = site_admin.load_deployment_settings(config=config)
    assert settings["DEPLOY_MAX_INSTANCES"] == "7"
    assert settings["DEPLOY_MIN_INSTANCES"] == "2"
    assert "DEPLOY_MIN_IDLE_INSTANCES" not in settings
    assert "DEPLOY_WORKER_COUNT" not in settings
    assert "version" not in settings


def test_ai_settings_payload_normalizes_runtime_settings_against_discovery(monkeypatch):
    config = SimpleNamespace(
        GOOGLE_CLOUD_PROJECT="demo-project",
        google_credentials="credentials",
    )
    settings = {"AI_LOCATION": "global", "AI_MODEL": "primary"}
    options = {"text": [{"id": "primary"}], "image": []}
    discovered = []
    monkeypatch.setattr(
        site_admin,
        "discover_model_options",
        lambda **kwargs: discovered.append(kwargs) or options,
    )
    monkeypatch.setattr(
        site_admin,
        "normalize_ai_settings",
        lambda values, **_kwargs: dict(values),
    )

    normalized, returned_options = site_admin.load_ai_settings_payload(
        settings,
        config=config,
    )

    assert normalized == settings
    assert returned_options is options
    assert discovered[0]["current_settings"] is settings


def test_site_updates_return_the_migration_report(monkeypatch):
    report = {"status": "current", "counts": {"complete": 2}}
    monkeypatch.setattr(
        site_admin.database_migrations,
        "run_data_migrations",
        lambda: report,
    )

    assert site_admin.run_site_updates() is report


def test_cache_rebuild_is_blocked_until_migrations_are_current(monkeypatch):
    report = {"status": "pending", "cache_refresh_allowed": False}
    monkeypatch.setattr(
        site_admin.database_migrations,
        "get_migration_status",
        lambda: report,
    )
    monkeypatch.setattr(
        cache_rebuild.cache,
        "delete_cache",
        lambda: (_ for _ in ()).throw(AssertionError("blocked rebuild deleted cache")),
    )

    result = cache_rebuild.rebuild_application_cache()

    assert result.rebuilt is False
    assert result.migration_status is report


@pytest.mark.parametrize("chunk_size", [0, -1])
def test_cache_rebuild_rejects_invalid_size_before_clearing(monkeypatch, chunk_size):
    monkeypatch.setattr(
        cache_rebuild.database_migrations,
        "get_migration_status",
        lambda: {"status": "current", "cache_refresh_allowed": True},
    )
    monkeypatch.setattr(
        cache_rebuild.cache,
        "delete_cache",
        lambda: pytest.fail("invalid rebuild must not clear the cache"),
    )
    for name in ("all_models", "all_instances", "all_files", "all_users"):
        monkeypatch.setattr(
            cache_rebuild.database_get,
            name,
            lambda: pytest.fail("invalid rebuild must not scan stored entities"),
        )

    with pytest.raises(ValueError, match="positive"):
        cache_rebuild.rebuild_application_cache(chunk_size=chunk_size)


def test_cache_rebuild_rehydrates_entities_in_bounded_chunks(monkeypatch):
    report = {"status": "current", "cache_refresh_allowed": True}
    deleted = []
    fetches = []
    updates = []
    monkeypatch.setattr(
        cache_rebuild.database_migrations,
        "get_migration_status",
        lambda: report,
    )
    monkeypatch.setattr(
        cache_rebuild.cache, "delete_cache", lambda: deleted.append(True)
    )
    monkeypatch.setattr(
        cache_rebuild.database_get, "all_models", lambda: iter(["one", "two"])
    )
    monkeypatch.setattr(
        cache_rebuild.database_get, "all_instances", lambda: iter(["three"])
    )
    monkeypatch.setattr(cache_rebuild.database_get, "all_files", lambda: iter(()))
    monkeypatch.setattr(cache_rebuild.database_get, "all_users", lambda: iter(()))
    monkeypatch.setattr(
        cache_rebuild.Entities,
        "fetch",
        lambda *keys, request: (
            fetches.append((list(keys), request)) or [f"loaded:{key}" for key in keys]
        ),
    )
    monkeypatch.setattr(
        cache_rebuild.cache,
        "update",
        lambda *entities, update: updates.append((list(entities), update)),
    )

    result = cache_rebuild.rebuild_application_cache(chunk_size=2)

    assert result.rebuilt is True
    assert deleted == [True]
    assert [keys for keys, _request in fetches] == [["one", "two"], ["three"]]
    assert all(request.depth is FetchDepth.NESTED for _keys, request in fetches)
    assert all(
        request.reason is FetchReason.CACHE_REBUILD_MATERIALIZATION
        for _keys, request in fetches
    )
    assert updates == [(["loaded:one", "loaded:two"], False), (["loaded:three"], False)]


def _stored_entity(entity_class, key, **values):
    now = datetime.now(UTC)
    entity = entity_class(testing=True)
    entity._key = key
    entity._db = {
        "active": True,
        "created": now,
        "hash": values.pop("hash"),
        "kind": entity.entity_kind,
        "modified": now,
        "name": values.pop("name"),
        "requires": values.pop("requires", [entity.entity_kind]),
        "type": entity.entity_kind,
        **values,
    }
    return entity


def _cache_rows(monkeypatch, rows, stored):
    monkeypatch.setattr(cache_rebuild.database_migrations, "get_migration_status",
                        lambda: {"status": "current", "cache_refresh_allowed": True})
    monkeypatch.setattr(cache_rebuild.cache, "delete_cache", lambda: None)
    monkeypatch.setattr(cache_rebuild.database_get, "all_models", lambda: iter(()))
    monkeypatch.setattr(cache_rebuild.database_get, "all_instances", lambda: iter(rows))
    monkeypatch.setattr(cache_rebuild.database_get, "all_files", lambda: iter(()))
    monkeypatch.setattr(cache_rebuild.database_get, "all_users", lambda: iter(()))
    monkeypatch.setattr(cache_rebuild.database_get, "entities",
                        lambda keys: [stored[key] for key in keys if key in stored])


@pytest.mark.parametrize("missing_type", [False, True])
def test_cache_rebuild_reports_bad_records_and_continues(monkeypatch, missing_type):
    project = "cache-rebuild-unit-test"
    good = _stored_entity(Page, Key("page", "good", project=project), hash="good", name="Good page")
    bad = _stored_entity(Task, Key("task", "bad", project=project), hash="bad", name="Orphan task")
    bad_key = bad.urlsafe_key
    if missing_type:
        bad = DatastoreEntity(key=bad.key)
        bad.update({"kind": "task", "name": "Orphan task"})
    later = _stored_entity(Page, Key("page", "later", project=project), hash="later", name="Later page")
    _cache_rows(monkeypatch, [good, bad, later], {e.key: e for e in [good, bad, later]})
    cached = {}
    captured = []
    def update(*entities, update):
        projections = {e.key: dict(e.to_cache) for e in entities}
        cached.update(projections)
    monkeypatch.setattr(cache_rebuild.cache, "update", update)
    monkeypatch.setattr(cache_rebuild, "capture", lambda error, **kwargs: captured.append(error))
    result = cache_rebuild.rebuild_application_cache(chunk_size=2)
    assert result.rebuilt
    assert set(cached) == {good.key, later.key}
    assert result.cache_status["status"] == "partial"
    assert result.cache_status["processed"] == 2
    assert result.cache_status["failed"] == 1
    detail = result.cache_status["errors"][0]
    assert detail["url"] == f"/tasks/{bad_key}"
    assert detail["link_label"] == "Orphan task"
    if missing_type:
        assert "type" in detail["message"].casefold()
    else:
        assert "page" in detail["message"].casefold()
        assert "required" in detail["message"].casefold()
    assert len(captured) == 1


@pytest.mark.parametrize("wrapped", [False, True])
def test_cache_rebuild_does_not_hide_provider_failures(monkeypatch, wrapped):
    _cache_rows(monkeypatch, ["one"], {})
    monkeypatch.setattr(cache_rebuild.Entities, "fetch", lambda *args, **kwargs: ["one"])
    def unavailable(*args, **kwargs):
        try:
            raise ConnectionError("Redis unavailable")
        except ConnectionError as error:
            if wrapped:
                raise ValueError("Projection unavailable") from error
            raise
    monkeypatch.setattr(cache_rebuild.cache, "update", unavailable)
    with pytest.raises(ValueError if wrapped else ConnectionError, match="unavailable"):
        cache_rebuild.rebuild_application_cache()


def test_cache_rebuild_recalculates_restrictions_after_form_deletion(monkeypatch):
    project = "cache-rebuild-unit-test"
    form_key = Key("form", "deleted", project=project)
    page = _stored_entity(Page, Key("page", "stale", project=project),
                          hash="stale", name="Page with deleted form", form=form_key,
                          restricted_to=["staff"])
    task = _stored_entity(Task, Key("task", "child", project=project),
                          hash="child", name="Child task", page=page.key)
    _cache_rows(monkeypatch, [page, task], {page.key: page, task.key: task})
    with pytest.raises(UnloadedRelationError, match="page.form must be loaded"):
        _ = page.restricted_to
    cached = {}
    def update(*entities, update):
        cached.update({e.key: dict(e.to_cache) for e in entities})
    monkeypatch.setattr(cache_rebuild.cache, "update", update)
    result = cache_rebuild.rebuild_application_cache(chunk_size=1)
    assert result.cache_status["failed"] == 0
    assert result.cache_status["processed"] == 2
    assert page.form is None
    assert page.db["form"] == form_key
    assert page.restricted_to == {"page": ["staff"]}
    assert task.restricted_to == {"page": ["staff"]}
    assert cached[page.key]["restricted_to_page"] == "staff"
    assert cached[task.key]["restricted_to_page"] == "staff"
    assert "restricted_to_page_form" not in cached[page.key]


def test_unloaded_optional_form_is_not_mistaken_for_a_deleted_form(monkeypatch):
    from lagniappe.core.mixins import related
    page = _stored_entity(Page, Key("page", "unloaded", project="cache-rebuild-unit-test"),
                          hash="unloaded", name="Unloaded Form", form="not-fetched")
    captured = []
    monkeypatch.setattr(related, "capture_unloaded_relation", lambda *args, **kwargs: captured.append(True))
    assert page.form is None
    assert captured == [True]
    assert not page.properties.form.is_set
    with pytest.raises(UnloadedRelationError, match="page.form must be loaded"):
        _ = page.restricted_to


def test_cache_rebuild_materializes_nested_relations_across_batch_boundaries(
    monkeypatch,
):
    project = "cache-rebuild-unit-test"
    group_key = Key("group", "grouped-viewers", project=project)
    user_key = Key("user", "grouped-user", project=project)
    page_key = Key("page", "grouped-user-page", project=project)
    group = _stored_entity(
        UserGroup,
        group_key,
        name="Grouped Viewers",
        hash="grouped-viewers",
        permissions="{}",
    )
    user = _stored_entity(
        User,
        user_key,
        name="Grouped User",
        hash="grouped-user",
        groups=[group_key],
        page=page_key,
        permissions="{}",
    )
    page = _stored_entity(
        Page,
        page_key,
        name="Grouped User Page",
        hash="grouped-user-page",
        user=user_key,
    )
    stored = {entity.key: entity for entity in (group, user, page)}
    projections = {}

    monkeypatch.setattr(
        cache_rebuild.database_migrations,
        "get_migration_status",
        lambda: {"status": "current", "cache_refresh_allowed": True},
    )
    monkeypatch.setattr(cache_rebuild.cache, "delete_cache", lambda: None)
    monkeypatch.setattr(cache_rebuild.database_get, "all_models", lambda: iter([group]))
    monkeypatch.setattr(
        cache_rebuild.database_get, "all_instances", lambda: iter([page])
    )
    monkeypatch.setattr(cache_rebuild.database_get, "all_files", lambda: iter(()))
    monkeypatch.setattr(cache_rebuild.database_get, "all_users", lambda: iter([user]))
    monkeypatch.setattr(
        cache_rebuild.database_get,
        "entities",
        lambda keys: [stored[key] for key in keys if key in stored],
    )

    def materialize(*entities, update):
        assert update is False
        for entity in entities:
            projections[entity.key] = dict(entity.to_cache)

    monkeypatch.setattr(cache_rebuild.cache, "update", materialize)

    result = cache_rebuild.rebuild_application_cache(chunk_size=1)

    assert result.rebuilt is True
    assert page.user is user
    assert user.groups == [group]
    assert projections[page_key]["requires"] == "users,grouped-viewers"


def test_recovery_snapshot_merges_live_settings(monkeypatch):
    persisted = {"SECRET_KEY": "application-secret"}
    monkeypatch.setattr(
        recovery.site_database,
        "deployment",
        lambda: {"DEPLOY_MAX_INSTANCES": "4"},
    )
    monkeypatch.setattr(
        recovery.site_database,
        "ai",
        lambda: {"AI_MODEL": "live-model"},
    )
    monkeypatch.setattr(
        recovery.site_database,
        "public_pages",
        lambda: {"PUBLIC_PAGE_INDEXING": True},
    )
    monkeypatch.setattr(recovery, "read_recovery_redis_ca", lambda _settings: "ca")
    monkeypatch.setattr(
        recovery,
        "build_recovery_snapshot",
        lambda settings, **kwargs: {
            **settings,
            **kwargs["deployment_settings"],
            **kwargs["ai_settings"],
            **kwargs["public_page_settings"],
        },
    )

    snapshot = recovery.load_recovery_snapshot(persisted)

    assert snapshot["SECRET_KEY"] == "application-secret"
    assert snapshot["DEPLOY_MAX_INSTANCES"] == "4"
    assert snapshot["AI_MODEL"] == "live-model"
    assert snapshot["PUBLIC_PAGE_INDEXING"] is True


def test_recovery_snapshot_failures_use_safe_public_messages(monkeypatch):
    monkeypatch.setattr(
        recovery.site_database,
        "deployment",
        lambda: (_ for _ in ()).throw(ConnectionError("provider unavailable")),
    )

    with pytest.raises(recovery.RecoverySnapshotUnavailable) as error:
        recovery.load_recovery_snapshot({"SECRET_KEY": "application-secret"})

    assert "No settings were downloaded" in error.value.public_message
    assert "application-secret" not in error.value.public_message


def test_create_ico_file_embeds_all_expected_favicon_sizes():
    from io import BytesIO
    from PIL import IcoImagePlugin, Image

    source = Image.new("RGBA", (256, 256), color=(32, 96, 180, 192))
    ico_bytes = site_images.create_ico_file(source)

    with Image.open(BytesIO(ico_bytes)) as ico:
        assert isinstance(ico, IcoImagePlugin.IcoImageFile)
        assert ico.ico.sizes() == {(16, 16), (32, 32), (48, 48)}


def test_generate_site_images_produces_expected_icons_ico_and_splash_screens():
    from io import BytesIO
    from PIL import IcoImagePlugin, Image

    source = Image.new("RGBA", (256, 256), color=(32, 96, 180, 192))
    generated = site_images.generate_site_images(source)

    expected_png_sizes = {
        "favicon-16x16.png": (16, 16),
        "favicon-32x32.png": (32, 32),
        "apple-touch-icon.png": (180, 180),
        "logo-192x192.png": (192, 192),
        "logo-512x512.png": (512, 512),
        "logo-144x144.png": (144, 144),
        "logo-72x72.png": (72, 72),
        "logo-96x96.png": (96, 96),
        "splash-1242x2688.png": (1242, 2688),
        "splash-1170x2532.png": (1170, 2532),
        "splash-1242x2208.png": (1242, 2208),
        "splash-1125x2436.png": (1125, 2436),
        "splash-828x1792.png": (828, 1792),
        "splash-2048x2732.png": (2048, 2732),
        "splash-1668x2388.png": (1668, 2388),
        "splash-1536x2048.png": (1536, 2048),
    }

    assert set(generated) == set(expected_png_sizes) | {"favicon.ico"}

    with Image.open(BytesIO(generated["favicon.ico"])) as ico:
        assert isinstance(ico, IcoImagePlugin.IcoImageFile)
        assert ico.ico.sizes() == {(16, 16), (32, 32), (48, 48)}

    for filename, expected_size in expected_png_sizes.items():
        with Image.open(BytesIO(generated[filename])) as image:
            assert image.format == "PNG"
            assert image.size == expected_size
            if not filename.startswith("splash-"):
                assert image.mode == "RGBA"


@pytest.mark.unit
def test_cache_rebuild_record_error_uses_user_page_url():
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.tools.site import cache_rebuild

    page_key = Key("instances", 42, project="test-project")
    user_row = DatastoreEntity(key=Key("users", 7, project="test-project"))
    user_row.update(type="user", name="Sam", page=page_key)
    entry = cache_rebuild._record_error(user_row, RuntimeError("broken"))
    assert entry["url"] == f"/pages/{cache_rebuild.encode_urlsafe_key(page_key)}"


@pytest.mark.unit
def test_email_configuration_status_redacts_secrets(monkeypatch):
    from lagniappe import CONFIG
    from lagniappe.core.tools.site import health as site_health

    monkeypatch.setattr(
        CONFIG,
        "AUTH_EMAIL_CONFIG",
        {
            "provider": "smtp",
            "service": "Postmark",
            "host": "smtp.postmarkapp.com",
            "port": 587,
            "security": "starttls",
            "username": "secret-user",
            "password": "super-secret-password",
            "senderEmail": "noreply@example.com",
            "senderName": "Lagniappe",
        },
        raising=False,
    )
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True, raising=False)
    monkeypatch.setattr(
        CONFIG,
        "AI_EMAIL_PUBLIC",
        {"enabled": True, "addresses": {"ai": "ai@mail.example.com"}},
        raising=False,
    )

    status = site_health.email_configuration_status()
    assert status["smtp_configured"] is True
    assert status["smtp_host"] == "smtp.postmarkapp.com"
    assert status["smtp_sender"] == "noreply@example.com"
    assert status["ai_email_enabled"] is True
    assert status["ai_email_address"] == "ai@mail.example.com"
    assert "super-secret-password" not in repr(status)
    assert "secret-user" not in repr(status)
