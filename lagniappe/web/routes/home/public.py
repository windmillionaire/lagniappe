"""Anonymous directory and crawler discovery endpoints."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue

from flask import Response, abort, make_response, redirect, render_template, request, url_for
from flask_login import current_user

from lagniappe import CONFIG
from lagniappe.core.definitions import Fetch, FetchReason
from lagniappe.core.entities import Entities
from lagniappe.core.exceptions import ValidationError, capture
from lagniappe.core.properties.page_public import normalize_public_slug
from lagniappe.core.tools import cache
from lagniappe.core.tools.database import public_slugs
from lagniappe.core.tools.email.notifications.links import absolute_url
from lagniappe.core.tools.site import public_pages
from lagniappe.web import responses

from . import home


@home.route("/public/", methods=["GET"])
def public_directory() -> ResponseReturnValue:
    snapshot = cache.cached_public_directory(
        public_pages.public_directory_snapshot
    )
    site_indexing = bool(snapshot.get("site_indexing", False))
    site_directory = bool(snapshot.get("site_directory", site_indexing))
    groups = list(snapshot["groups"]) if site_directory else []
    if CONFIG.PUBLIC_MANUAL:
        groups.append(public_pages.manual_directory_group())
    groups.sort(key=public_pages.directory_group_sort_key)

    home_intro = str(snapshot.get("home_intro") or "") if site_directory else ""
    home_links = (
        public_pages.render_home_links(snapshot.get("home_links") or ())
        if site_directory
        else []
    )
    feed_url = (
        url_for("home.public_feed")
        if site_directory and snapshot.get("feed_enabled", False)
        else None
    )
    has_content = any(group["pages"] for group in groups) or bool(
        site_directory and (home_intro or home_links)
    )
    if not has_content and not current_user.is_authenticated:
        return redirect(url_for("users.login"))

    indexing = site_indexing and has_content
    title = f"Public — {CONFIG.APP_NAME}"
    description = home_intro or f"Browse public pages from {CONFIG.APP_NAME}."
    metadata = {
        "canonical_url": absolute_url("/public/"),
        "title": title,
        "description": description,
        "robots": "index, follow" if indexing else "noindex, follow",
        "site_name": CONFIG.APP_NAME,
        "image": absolute_url(
            f"/images/logo-512x512.png?v={CONFIG.BUILD_ID}"
        ),
    }
    response = make_response(
        render_template(
            "public/index.html",
            groups=groups,
            has_content=has_content,
            metadata=metadata,
            login_url=url_for("users.login"),
            home_intro=home_intro,
            home_links=home_links,
            feed_url=feed_url,
        )
    )
    response.headers["X-Robots-Tag"] = metadata["robots"]
    return response


@home.route("/public/feed.xml", methods=["GET"])
def public_feed() -> ResponseReturnValue:
    snapshot = cache.cached_public_directory(
        public_pages.public_directory_snapshot
    )
    site_directory = bool(snapshot.get("site_directory", False))
    if not (site_directory and snapshot.get("feed_enabled", False)):
        abort(404)
    xml_text = cache.cached_public_feed(
        lambda: public_pages.atom_feed_xml(
            snapshot.get("feed_items", ()),
            feed_url=absolute_url("/public/feed.xml"),
            home_url=absolute_url("/public/"),
            title=CONFIG.APP_NAME,
            subtitle=str(snapshot.get("home_intro") or ""),
        )
    )
    etag_value = hashlib.sha256(xml_text.encode("utf-8")).hexdigest()[:32]
    etag = f'"{etag_value}"'
    robots_header = (
        "index, follow" if snapshot.get("site_indexing", False) else "noindex, follow"
    )
    if request.if_none_match.contains_weak(etag_value):
        response = make_response("", 304)
    else:
        response = Response(
            xml_text,
            mimetype="application/atom+xml; charset=utf-8",
        )
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = "public, max-age=900"
    response.headers["X-Robots-Tag"] = robots_header
    return response


@home.route("/public/<slug>", methods=["GET"])
def public_slug(slug: str) -> ResponseReturnValue:
    try:
        normalized = normalize_public_slug(slug)
    except ValidationError:
        abort(404)
    if not normalized or normalized != slug:
        abort(404)

    claim = public_slugs.get_claim(normalized)
    if not claim:
        abort(404)

    entity_kind = claim.get("entity_kind")
    entity_key = claim.get("entity_key")
    if entity_key is None:
        abort(404)

    if entity_kind == "page":
        page = Entities.fetch_one(entity_key, request=Fetch.direct())
        if (
            not isinstance(page, Entities.PAGE)
            or not page.active
            or not page.is_public
            or bool(page.restricted_to)
            or page.public_settings.get("slug") != normalized
        ):
            abort(404)
        return responses.public_document(page)

    if entity_kind == "file":
        file = Entities.fetch_one(
            entity_key,
            request=Fetch.nested(
                because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
            ),
        )
        if (
            not isinstance(file, Entities.FILE)
            or not file.active
            or not file.is_public
            or not file.is_publishable
            or bool(file.restricted_to)
            or file.public_settings.get("slug") != normalized
        ):
            abort(404)
        return responses.public_file(file)

    abort(404)


@home.route("/robots.txt", methods=["GET"])
def robots() -> ResponseReturnValue:
    indexing = public_pages.runtime_settings()["PUBLIC_PAGE_INDEXING"]
    content = public_pages.robots_text(
        indexing,
        sitemap_url=absolute_url("/sitemap.xml"),
        public_manual=bool(CONFIG.PUBLIC_MANUAL),
    )
    return Response(content, mimetype="text/plain")


@home.route("/sitemap.xml", methods=["GET"])
def sitemap() -> ResponseReturnValue:
    snapshot = cache.cached_public_directory(
        public_pages.public_directory_snapshot
    )
    if not snapshot["site_indexing"]:
        abort(404)
    include_directory = bool(
        (snapshot.get("site_directory", True) and snapshot["groups"])
        or CONFIG.PUBLIC_MANUAL
    )
    try:
        content = cache.cached_sitemap(
            lambda: public_pages.sitemap_xml(
                public_pages.discoverable_page_urls(snapshot)
                + (
                    public_pages.discoverable_manual_urls()
                    if CONFIG.PUBLIC_MANUAL
                    else []
                )
                + ([absolute_url("/public/")] if include_directory else [])
            ),
            public_manual=bool(CONFIG.PUBLIC_MANUAL),
        )
    except public_pages.SitemapLimitError as error:
        capture(error, context={"operation": "public-sitemap-generate"})
        abort(503)
    return Response(content, mimetype="application/xml")
