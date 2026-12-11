"""Construct the process-global Flask application during module import.

Boot sequence: Sentry (prod only) -> Flask app + CSRF -> initialize_app
(cache, database, AI, entities, jinja, errors, blueprints) -> LoginManager.
The after_request hook adds security headers and
the X-Lagniappe-Invalidate-Cache header that triggers service worker
cache clearing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flask import Response
    from flask.sessions import SessionMixin
    from flask.typing import ResponseReturnValue
    from lagniappe import Config

from datetime import timedelta
import json
import os
import re
from urllib.parse import urlsplit

from flask import Flask, abort, g, jsonify, request, session
from flask.sessions import SecureCookieSessionInterface
from flask_wtf.csrf import CSRFProtect

from lagniappe import CONFIG
from lagniappe.core.exceptions.request import SENTRY_DATA_COLLECTION, filter_sentry_event, sanitize_sentry_span
from lagniappe.core.tools import cache

from . import auth
from .start import initialize_app


SENTRY_LOADED = False

if CONFIG.capture_errors:
    import sentry_sdk
    import logging
    from sentry_sdk.integrations.logging import LoggingIntegration
    from sentry_sdk.integrations.google_genai import GoogleGenAIIntegration

    sentry_sdk.init(
        dsn=CONFIG.SENTRY_DSN,
        data_collection=SENTRY_DATA_COLLECTION,
        traces_sample_rate=CONFIG.SENTRY_TRACES_SAMPLE_RATE,
        profile_session_sample_rate=CONFIG.SENTRY_PROFILE_SESSION_SAMPLE_RATE,
        profile_lifecycle="trace",
        before_send=filter_sentry_event,
        before_send_span=sanitize_sentry_span,
        integrations=[GoogleGenAIIntegration(), LoggingIntegration(level=None, event_level=logging.ERROR)],
    )
    SENTRY_LOADED = True


def configure_flask_security(flask_app: Flask, runtime_config: Config = CONFIG) -> None:
    """Apply the stable Flask session, cookie, and runtime-mode contract."""
    flask_app.config.update(
        USE_SESSION_FOR_NEXT=True,
        SECRET_KEY=runtime_config.SECRET_KEY,
        SESSION_COOKIE_SECURE=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_HTTPONLY=True,
        REMEMBER_COOKIE_SECURE=True,
        REMEMBER_COOKIE_SAMESITE="Lax",
        REMEMBER_COOKIE_HTTPONLY=True,
        REMEMBER_COOKIE_DURATION=timedelta(days=30),
        PERMANENT_SESSION_LIFETIME=timedelta(days=1),
    )
    flask_app.debug = runtime_config.development
    flask_app.testing = runtime_config.testing


class _PublicCacheAwareSessionInterface(SecureCookieSessionInterface):
    """Avoid emitting Vary: Cookie or Set-Cookie on session-independent public cache responses."""

    def save_session(
        self, app: Flask, session: SessionMixin, response: Response
    ) -> None:
        if g.get("PUBLIC_CACHE_RESPONSE"):
            if not session.modified:
                return
            response.headers["Cache-Control"] = "private, no-cache"
        super().save_session(app, session, response)


app = Flask(
    __name__, static_url_path="", static_folder="static", template_folder="templates"
)
app.session_interface = _PublicCacheAwareSessionInterface()
configure_flask_security(app)

from .experiments import initialize_measurements
initialize_measurements(app, CONFIG)

csrf = CSRFProtect()
csrf.init_app(app)
_initialize_services = not (
    CONFIG.testing and os.environ.get("LAGNIAPPE_OFFLINE_WEB_TEST") == "1"
)
initialize_app(app, csrf, initialize_services=_initialize_services)

GOOGLE_IDENTITY_BASE = "https://accounts.google.com/gsi/"
GOOGLE_IDENTITY_SCRIPT = f"{GOOGLE_IDENTITY_BASE}client"
GOOGLE_IDENTITY_STYLE = f"{GOOGLE_IDENTITY_BASE}style"
SCRIPT_SRC = f"script-src 'self' {GOOGLE_IDENTITY_SCRIPT}"
CONNECT_SRC = f"connect-src 'self' https://*.googleapis.com {GOOGLE_IDENTITY_BASE}"
STORAGE_SRC = "https://storage.googleapis.com"

if SENTRY_LOADED and CONFIG.SENTRY_JS_DSN:
    sentry_dsn = urlsplit(CONFIG.SENTRY_JS_DSN)
    if sentry_dsn.scheme in {"http", "https"} and sentry_dsn.hostname:
        sentry_host = sentry_dsn.hostname
        if ":" in sentry_host:
            sentry_host = f"[{sentry_host}]"
        if sentry_dsn.port:
            sentry_host = f"{sentry_host}:{sentry_dsn.port}"
        CONNECT_SRC += f" {sentry_dsn.scheme}://{sentry_host}"

CSP = "; ".join(
    [
        "default-src 'self'",
        SCRIPT_SRC,
        f"style-src 'self' {GOOGLE_IDENTITY_STYLE}",
        f"style-src-elem 'self' {GOOGLE_IDENTITY_STYLE}",
        "style-src-attr 'unsafe-inline'",
        f"img-src 'self' blob: data: {STORAGE_SRC}",
        f"media-src 'self' {STORAGE_SRC}",
        "font-src 'self'",
        CONNECT_SRC,
        (f"frame-src 'self' https://www.youtube-nocookie.com {GOOGLE_IDENTITY_BASE}"),
        "frame-ancestors 'self'",
        "worker-src 'self' blob:",
        "manifest-src 'self'",
        "base-uri 'self'",
        "form-action 'self'",
    ]
)

ARTIFACT_CSP = "; ".join(
    (
        "sandbox allow-scripts allow-forms allow-downloads",
        "default-src 'none'",
        "script-src 'unsafe-inline'",
        "script-src-attr 'none'",
        "style-src 'unsafe-inline'",
        "img-src data: blob:",
        "font-src data:",
        "media-src data: blob:",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'self'",
    )
)


def _client_cache_invalidation_requested():
    invalidate = bool(session.get(CONFIG.LOGIN_INVALIDATE_CACHE_KEY))
    if invalidate and not session.get("_user_id"):
        session.pop(CONFIG.LOGIN_INVALIDATE_CACHE_KEY, None)
    return invalidate


DEMO_GUEST_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
DEMO_GUEST_ALLOWED_WRITE_ENDPOINTS = frozenset(
    {
        "users.logout",
        "internal.update_session",
        "internal.validate_user",
        "internal.poll",
        "internal.refresh",
        "analytics.track",
    }
)


@app.before_request
def clear_request_notification_state() -> None:
    """Start every request without a stale post-commit projection result."""
    cache.clear_recorded_notification_states()
    cache.clear_request_owner_projection()


@app.before_request
def enforce_demo_guest_read_only() -> ResponseReturnValue | None:
    """Block mutating HTTP requests while signed in as the read-only demo guest."""
    if request.method in DEMO_GUEST_SAFE_METHODS:
        return None
    if not auth.is_demo_guest_session():
        return None
    if request.endpoint in DEMO_GUEST_ALLOWED_WRITE_ENDPOINTS:
        return None

    message = "Demo accounts are read-only."
    wants_json = (
        request.headers.get("X-Lagniappe-Request") == "true"
        or request.is_json
        or request.accept_mimetypes["application/json"]
        > request.accept_mimetypes["text/html"]
    )
    if wants_json:
        return jsonify({"success": False, "error": message}), 403
    abort(403, message)


def _is_prefetch_request() -> bool:
    """Return True when the request is a browser speculative prefetch."""
    sec_purpose = request.headers.get("Sec-Purpose", "").lower()
    purpose = request.headers.get("Purpose", "").lower()
    return "prefetch" in sec_purpose or "prefetch" in purpose


_PUBLIC_CACHE_ENDPOINTS = frozenset(
    {
        "internal.speculation_rules",
        "home.public_feed",
        "pages.public_image",
        "files.public_preview",
    }
)


@app.after_request
def record_authenticated_site_activity(response: Response) -> Response:
    """Keep a coarse Redis activity hint without adding browser requests."""
    if (
        request.endpoint in _PUBLIC_CACHE_ENDPOINTS
        or request.endpoint == "static"
        or _is_prefetch_request()
        or auth.is_demo_guest_session()
    ):
        return response
    user_key = session.get(CONFIG.LOGIN_USER_KEY) if session.get("_user_id") else None
    if user_key:
        from lagniappe.core.tools.email.notifications import presence

        presence.record_site_activity(user_key)
    return response


@app.after_request
def add_lagniappe_headers(response: Response) -> Response:
    """Add security headers, ETag fingerprinting, and cache invalidation flag."""
    preserve_public_cache = (
        request.endpoint in _PUBLIC_CACHE_ENDPOINTS
        and response.status_code in {200, 304}
        and "Cache-Control" in response.headers
    )
    if preserve_public_cache:
        g.PUBLIC_CACHE_RESPONSE = True
    cache_control = (
        response.headers.get("Cache-Control", "public, max-age=3600")
        if preserve_public_cache
        else ("no-store" if g.get("NO_CACHE") else "private, no-cache")
    )
    headers = {
        "Strict-Transport-Security": "max-age=31536000; includeSubDomains; preload",
        "X-Frame-Options": "SAMEORIGIN",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Cache-Control": cache_control,
        "Content-Security-Policy": CSP,
    }

    if g.get("artifact_preview"):
        headers["Content-Security-Policy"] = ARTIFACT_CSP
        headers["Referrer-Policy"] = "no-referrer"
        headers["Cross-Origin-Opener-Policy"] = "same-origin"

    if google_style_nonce := g.get("google_style_nonce"):
        # Authorize only this response's GIS button stylesheet; keep arbitrary
        # inline style elements and scripts blocked by the existing policy.
        for directive in ("style-src", "style-src-elem"):
            headers["Content-Security-Policy"] = headers[
                "Content-Security-Policy"
            ].replace(
                f"{directive} 'self'",
                f"{directive} 'self' 'nonce-{google_style_nonce}'",
            )

    if request.blueprint in {"oauth", "oauth_metadata"}:
        # Flask-WTF verifies the HTTPS same-origin Referer on consent POSTs.
        # Cross-origin redirects to ChatGPT must not receive one.
        headers["Referrer-Policy"] = "same-origin"
        if CONFIG.AI_ENABLED and CONFIG.EXTERNAL_AI_ENABLED and CONFIG.MCP_RESOURCE:
            # Browsers enforce form-action on the POST's redirect chain,
            # including the native client's ephemeral loopback listener.
            destinations = (
                "https://chatgpt.com https://antigravity.google https://claude.ai "
                "http://127.0.0.1:*/callback http://localhost:*/callback"
            )
            headers["Content-Security-Policy"] = CSP.replace(
                "form-action 'self'", "form-action 'self' " + destinations
            )

    if not g.get("NO_CACHE") and getattr(g, "fingerprint", False):
        headers["ETag"] = f'"{g.fingerprint}"'

    entity_revisions = list(getattr(g, "ENTITY_RESPONSE_REVISIONS", {}).values())
    if entity_revisions:
        headers["X-Lagniappe-Entity-Revisions"] = json.dumps(
            entity_revisions, separators=(",", ":")
        )

    if not preserve_public_cache:
        notification_state = getattr(g, "NOTIFICATION_STATE", None)
        if notification_state is None and not _is_prefetch_request():
            user_key = session.get(CONFIG.LOGIN_USER_KEY)
            if user_key:
                notification_state = cache.take_recorded_notification_state(user_key)
        if notification_state is not None:
            headers["X-Lagniappe-Notification-State"] = json.dumps(
                notification_state,
                separators=(",", ":"),
            )

        cache_revision = session.get(CONFIG.LOGIN_INVALIDATE_CACHE_KEY)
        invalidation_requested = _client_cache_invalidation_requested()
        if invalidation_requested:
            # Cache Storage deletion cannot clear the browser's separate HTTP cache.
            # This transient command must never become reusable response metadata.
            headers["Cache-Control"] = "no-store"
            headers["X-Lagniappe-Invalidate-Cache"] = "True"
            headers["X-Lagniappe-Cache-Revision"] = str(cache_revision)

        if (
            request.method == "GET"
            and response.status_code == 200
            and response.mimetype == "text/html"
            and session.get("_user_id")
            and session.get(CONFIG.LOGIN_USER_KEY)
            and not g.get("NO_CACHE")
            and not g.get("artifact_preview")
            and request.blueprint not in {"oauth", "oauth_metadata"}
            and not invalidation_requested
        ):
            headers["Speculation-Rules"] = (
                f'"/l/speculation-rules.json?v={CONFIG.BUILD_ID}"'
            )

    if getattr(CONFIG, "DEBUG_TRACING", False):
        from lagniappe.core.exceptions.entity_load import print_entity_load_trace

        print_entity_load_trace(response)

    response.headers.update(headers)
    return response
