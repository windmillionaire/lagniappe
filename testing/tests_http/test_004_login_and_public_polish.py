"""Offline HTTP tests for public-page snippet safety, login notice, and demo guest mode."""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest
from flask import render_template_string

from lagniappe import CONFIG
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import get as database_get
from lagniappe.web import app
from lagniappe.web.routes.users import login as login_routes


pytestmark = pytest.mark.http


def _extract_csrf_token(html: str) -> str:
    match = re.search(r'<input id="token" type="hidden" value="([^"]+)"', html)
    assert match is not None, "Expected CSRF token hidden input in rendered HTML"
    return match.group(1)


def _stub_login_page_state(monkeypatch: pytest.MonkeyPatch, *, owner_setup: bool = False) -> None:
    monkeypatch.setattr(Entities.PUBLIC_GROUP, "enabled", lambda: False)
    monkeypatch.setattr(login_routes, "_owner_requires_first_login", lambda: owner_setup)


class _FakeDemoUser:
    def __init__(
        self,
        record: dict[str, object] | None = None,
        *,
        email: str = "demo@example.test",
        is_admin: bool = False,
        is_owner: bool = False,
    ) -> None:
        resolved_email = str((record or {}).get("email") or email)
        self.email = resolved_email
        self.name = "Demo Guest"
        self.hash = "demo-guest-hash"
        self.urlsafe_key = "demo-user-key"
        self.page = SimpleNamespace(urlsafe_key="demo-user-page-key")
        self.is_authenticated = True
        self.is_active = True
        self.is_anonymous = False
        self.is_admin = bool((record or {}).get("is_admin", is_admin))
        self.is_owner = bool((record or {}).get("is_owner", is_owner))
        self.invalidate_cache = False
        self.db: dict[str, object] = {}

    def get_id(self) -> str:
        return self.email


def test_offline_banner_in_base_layout_carries_data_nosnippet():
    with app.test_request_context("/offline-banner-check"):
        rendered = render_template_string(
            '{% extends "layouts/base.html" %}{% block content %}<p>Body</p>{% endblock %}'
        )

    banner_match = re.search(
        r'<section[^>]*data-role="upstream-unavailable"[^>]*>',
        rendered,
    )
    assert banner_match is not None
    assert "data-nosnippet" in banner_match.group(0)


def test_login_notice_is_absent_by_default_and_renders_safely_when_configured(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    _stub_login_page_state(monkeypatch, owner_setup=False)
    monkeypatch.setattr(CONFIG, "LOGIN_NOTICE", "")
    monkeypatch.setattr(CONFIG, "DEMO_GUEST_EMAIL", "")

    default_response = http_client.get("/users/login")
    assert default_response.status_code == 200
    default_html = default_response.get_data(as_text=True)
    assert 'data-role="login-notice"' not in default_html
    assert 'data-role="demo-guest-form"' not in default_html

    monkeypatch.setattr(
        CONFIG,
        "LOGIN_NOTICE",
        (
            "Explore [public pages](/public/) or [docs](https://example.test/docs).\n"
            "<script>alert(1)</script> [blocked](javascript:alert(1)) [proto](//evil.test)"
        ),
    )
    configured_response = http_client.get("/users/login")
    assert configured_response.status_code == 200
    html = configured_response.get_data(as_text=True)
    assert 'data-role="login-notice"' in html
    assert 'href="/public/"' in html
    assert ">public pages</a>" in html
    assert 'href="https://example.test/docs"' in html
    assert 'target="_blank" rel="noopener noreferrer"' in html
    assert "<br>" in html
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "javascript:alert(1)" in html
    assert 'href="javascript:alert(1)"' not in html
    assert 'href="//evil.test"' not in html

    # Initial owner setup suppresses the optional login notice.
    _stub_login_page_state(monkeypatch, owner_setup=True)
    setup_response = http_client.get("/users/login")
    assert setup_response.status_code == 200
    assert 'data-role="login-notice"' not in setup_response.get_data(as_text=True)


def test_demo_login_is_disabled_by_default_and_refuses_privileged_accounts(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    _stub_login_page_state(monkeypatch, owner_setup=False)
    monkeypatch.setattr(CONFIG, "DEMO_GUEST_EMAIL", "")

    login_html = http_client.get("/users/login").get_data(as_text=True)
    token = _extract_csrf_token(login_html)

    disabled = http_client.post("/users/demo-login", data={"csrf_token": token})
    assert disabled.status_code == 404

    # Configuring the owner email as demo guest must not expose the button or allow login.
    monkeypatch.setattr(CONFIG, "DEMO_GUEST_EMAIL", CONFIG.ADMIN_EMAIL.casefold())
    owner_html = http_client.get("/users/login").get_data(as_text=True)
    assert 'data-role="demo-guest-form"' not in owner_html
    refused_owner = http_client.post("/users/demo-login", data={"csrf_token": token})
    assert refused_owner.status_code == 403

    # A database user promoted to admin must also be rejected at login time.
    monkeypatch.setattr(CONFIG, "DEMO_GUEST_EMAIL", "demo-admin@example.test")
    monkeypatch.setattr(
        database_get,
        "user",
        lambda email: {"email": email, "is_admin": True},
    )
    monkeypatch.setattr(Entities, "USER", _FakeDemoUser)
    refused_admin = http_client.post("/users/demo-login", data={"csrf_token": token})
    assert refused_admin.status_code == 403


def test_demo_guest_login_enforces_read_only_guard_and_clean_logout(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    demo_email = "demo@example.test"
    demo_user = _FakeDemoUser(email=demo_email)
    recorded_logins: list[tuple[str, str | None]] = []

    _stub_login_page_state(monkeypatch, owner_setup=False)
    monkeypatch.setattr(CONFIG, "DEMO_GUEST_EMAIL", demo_email)
    monkeypatch.setattr(
        database_get,
        "user",
        lambda email: {"email": email} if email == demo_email else None,
    )
    monkeypatch.setattr(Entities, "USER", _FakeDemoUser)
    monkeypatch.setattr(
        login_routes,
        "record_login",
        lambda user, provider=None: recorded_logins.append((user.email, provider)),
    )
    monkeypatch.setattr(
        app.login_manager,
        "_user_callback",
        lambda identifier: demo_user if identifier == demo_email else None,
    )

    # Render /users/login with the secondary demo button and valid CSRF token.
    login_response = http_client.get("/users/login")
    assert login_response.status_code == 200
    login_html = login_response.get_data(as_text=True)
    assert 'data-role="demo-guest-form"' in login_html
    assert 'action="/users/demo-login"' in login_html
    token = _extract_csrf_token(login_html)

    # Missing CSRF token is still rejected.
    csrf_missing = http_client.post("/users/demo-login")
    assert csrf_missing.status_code == 400
    assert csrf_missing.headers["X-Lagniappe-CSRF"] == "invalid"

    # Valid demo sign-in redirects home, sets demo session flag, and omits remember cookie.
    signed_in = http_client.post(
        "/users/demo-login",
        data={"csrf_token": token, "next": "/pages/example"},
    )
    assert signed_in.status_code == 302
    assert signed_in.headers["Location"] == "/pages/example"
    assert recorded_logins == [(demo_email, "demo-guest")]
    set_cookies = signed_in.headers.getlist("Set-Cookie")
    assert not any("remember_token=" in cookie for cookie in set_cookies)

    with http_client.session_transaction() as client_session:
        assert client_session.get("_user_id") == demo_email
        assert client_session.get(CONFIG.LOGIN_DEMO_GUEST_KEY) is True

    # GET requests remain allowed.
    ping = http_client.get("/l/ping")
    assert ping.status_code == 200

    # Mutating HTTP methods are blocked across the app with 403.
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        blocked_json = http_client.open(
            "/l/site-settings/public-pages",
            method=method,
            headers={
                "X-CSRFToken": token,
                "X-Lagniappe-Request": "true",
            },
            json={"PUBLIC_PAGE_INDEXING": True},
        )
        assert blocked_json.status_code == 403
        assert blocked_json.json == {
            "success": False,
            "error": "Demo accounts are read-only.",
        }

    blocked_html = http_client.post(
        "/l/site-settings/public-pages",
        data={"csrf_token": token, "PUBLIC_PAGE_INDEXING": "true"},
    )
    assert blocked_html.status_code == 403
    assert "Demo accounts are read-only." in blocked_html.get_data(as_text=True)

    # Session timezone updates succeed in cookie session without saving the shared Datastore user.
    monkeypatch.setattr(Entities, "fetch", lambda *_args, **_kwargs: ())
    monkeypatch.setattr(
        Entities,
        "save_root",
        lambda *_args, **_kwargs: pytest.fail("Demo guest must not persist Datastore writes"),
    )
    session_update = http_client.post(
        "/l/update-session",
        headers={"X-CSRFToken": token, "X-Lagniappe-Request": "true"},
        json={"timezone": "UTC"},
    )
    assert session_update.status_code == 200
    assert session_update.json == {"userHash": "demo-guest-hash"}

    # Read-only browser POST endpoints (/l/poll, /l/refresh) pass the demo-guest guard,
    # while document mutations (/l/sync) remain blocked with 403.
    poll_response = http_client.post(
        "/l/poll",
        headers={"X-CSRFToken": token, "X-Lagniappe-Request": "true"},
        json={"version": 1, "client_id": "demo-client", "subscriptions": []},
    )
    assert poll_response.status_code == 200
    assert poll_response.get_json() == {"version": 1, "results": []}

    refresh_response = http_client.post(
        "/l/refresh",
        headers={"X-CSRFToken": token, "X-Lagniappe-Request": "true"},
        json={"view": {}, "targets": []},
    )
    assert refresh_response.status_code != 403

    # Analytics tracking beacons also pass the demo-guest guard without 403 console noise.
    from lagniappe.web.routes.analytics import main as analytics_routes

    tracked_events: list[dict[str, object]] = []
    monkeypatch.setattr(analytics_routes, "enabled", lambda: True)
    monkeypatch.setattr(
        analytics_routes, "_save_event", lambda data: tracked_events.append(data)
    )
    track_response = http_client.post(
        "/analytics/track",
        headers={"X-CSRFToken": token, "X-Lagniappe-Request": "true"},
        json={"action": "view", "path": "/pages/example"},
    )
    assert track_response.status_code == 200
    assert len(tracked_events) == 1

    sync_blocked = http_client.post(
        "/l/sync",
        headers={"X-CSRFToken": token, "X-Lagniappe-Request": "true"},
        json={"updates": []},
    )
    assert sync_blocked.status_code == 403
    assert sync_blocked.json == {
        "success": False,
        "error": "Demo accounts are read-only.",
    }

    # Even after _load_request_context falls back and re-seeds the session, the demo flag stays set.
    with http_client.session_transaction() as client_session:
        assert client_session.get(CONFIG.LOGIN_DEMO_GUEST_KEY) is True

    # Logout remains allowed, skips Datastore cache invalidation write, and clears demo session state.
    monkeypatch.setattr(
        login_routes,
        "_mark_logout_cache_invalidation",
        lambda: pytest.fail("Demo guest logout must not mutate the shared user entity"),
    )
    logged_out = http_client.post(
        "/users/logout",
        headers={"X-CSRFToken": token, "X-Lagniappe-Request": "true"},
    )
    assert logged_out.status_code == 200
    assert logged_out.json == {"success": True, "redirect": "/users/login"}

    with http_client.session_transaction() as client_session:
        assert client_session.get("_user_id") is None
        assert client_session.get(CONFIG.LOGIN_DEMO_GUEST_KEY) is None


def test_public_manual_sections_render_cleanly_including_all_mcp_clients(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    from bs4 import BeautifulSoup
    from lagniappe.core.definitions.manual import MANUAL_SECTIONS

    monkeypatch.setattr(CONFIG, "PUBLIC_MANUAL", True)
    for section in MANUAL_SECTIONS:
        response = http_client.get(f"/manual/section/{section['key']}")
        assert response.status_code == 200, f"Failed rendering manual section {section['key']}"
        html = response.get_data(as_text=True)
        soup = BeautifulSoup(html, "html.parser")
        assert len(soup.find_all("h1")) == 1, f"Expected one <h1> in manual section {section['key']}"
        levels = [int(tag.name[1]) for tag in soup.find_all(re.compile(r"^h[1-6]$"))]
        for previous, following in zip(levels, levels[1:], strict=False):
            assert following <= previous + 1, (
                f"Heading hierarchy skipped level in {section['key']}: {levels}"
            )
        assert 'href="/help/' not in html
        if section["key"] == "ai":
            assert 'data-section="mcp"' in html
        elif section["key"] == "mcp":
            for role in (
                "external-ai-chatgpt-setup",
                "external-ai-codex-setup",
                "external-ai-claude-setup",
                "external-ai-antigravity-setup",
                "external-ai-pi-setup",
            ):
                assert f'data-role="{role}"' in html
            assert "Account Settings → External agent API → Manage AI connections" in html
            assert "developers.openai.com/plugins" not in html
        elif section["key"] == "under-the-hood":
            assert "cloud APIs, OAuth rules, cloud APIs" not in html
        elif section["key"] == "personalization":
            assert "<code>-update</code>" not in html
            assert "./setup.sh update" in html
        elif section["key"] == "installation":
            assert 'data-role="ai-assisted-install"' in html
            assert "./setup.sh --agent" in html
            assert "documentation/INSTALL_WITH_AI.md" in html
            assert "Assistant Playbook" in html

    from lagniappe.core.tools.site import public_pages

    monkeypatch.setattr(
        public_pages,
        "runtime_settings",
        lambda *_a, **_k: {"PUBLIC_PAGE_INDEXING": False},
    )
    overview_page = http_client.get("/manual/")
    assert overview_page.status_code == 200
    overview_html = overview_page.get_data(as_text=True)
    assert "<h1" in overview_html
    assert "organizes knowledge, checklists, forms, projects, and AI tools" in overview_html
    assert 'content="private, internal, non-indexed"' in overview_html

    monkeypatch.setattr(
        public_pages,
        "runtime_settings",
        lambda *_a, **_k: {"PUBLIC_PAGE_INDEXING": True},
    )
    indexable_overview = http_client.get("/manual/")
    assert indexable_overview.status_code == 200
    indexable_html = indexable_overview.get_data(as_text=True)
    assert '<meta name="robots" content="index, follow">' in indexable_html
    assert 'content="private, internal, non-indexed"' not in indexable_html


def test_public_directory_places_ordered_group_before_manual(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    from lagniappe.core.tools import cache

    snapshot = {
        "schema": 1,
        "site_indexing": True,
        "groups": [
            {
                "id": "public-pages",
                "name": "Public Pages",
                "pages": [
                    {
                        "path": "/pages/public/welcome",
                        "title": "Why Lagniappe?",
                        "description": "Overview and tour.",
                        "order": 1,
                    },
                    {
                        "path": "/pages/public/about",
                        "title": "About",
                        "description": None,
                    },
                ],
            },
            {
                "id": "category:z-cat",
                "name": "Zebra",
                "pages": [
                    {
                        "path": "/pages/public/zebra",
                        "title": "Zebra Notes",
                        "description": None,
                    }
                ],
            },
        ],
    }
    monkeypatch.setattr(CONFIG, "PUBLIC_MANUAL", True)
    monkeypatch.setattr(cache, "cached_public_directory", lambda _builder: snapshot)

    response = http_client.get("/public/")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert html.index("Public Pages") < html.index("Manual") < html.index("Zebra")
    assert html.index("Why Lagniappe?") < html.index("About")


def test_readonly_page_and_project_templates_hide_empty_document_tab(
    monkeypatch: pytest.MonkeyPatch,
):
    from types import SimpleNamespace

    from flask import g, render_template

    from lagniappe.core.definitions import Action, Resource

    def _fake_entity(kind: str, *, can_edit: bool, has_document: bool):
        return SimpleNamespace(
            urlsafe_key=f"fake-{kind}-key",
            key=f"fake-{kind}-key",
            fingerprint="fp-1",
            hash="hash12345678",
            name=f"Sample {kind.title()}",
            description="",
            modified=SimpleNamespace(isoformat=lambda: "2026-11-24T00:00:00+00:00"),
            readonly=not can_edit,
            image=None,
            user=None,
            form=None,
            has_notes=False,
            properties=SimpleNamespace(filters=SimpleNamespace(preload=[])),
            categories=[],
            model=SimpleNamespace(name="Samples"),
            is_public=False,
            public_id=None,
            db={},
            autofill_revision="rev-1",
            deferred_job=None,
            sync_ids={
                "document": {
                    "id": "hash12345678:document",
                    "fingerprint": "doc-fp" if has_document else None,
                }
            },
            allowed=lambda action, **_kw: can_edit if action == Action.EDIT else False,
            get_asset=lambda name: {"path": "doc.html"} if (has_document and name == "document") else None,
        )

    fake_user = SimpleNamespace(
        urlsafe_key="viewer-user-key",
        page=SimpleNamespace(key="other-user-page"),
        is_public=False,
        is_owner=False,
        is_admin=False,
        is_authenticated=True,
        is_active=True,
        is_anonymous=False,
        hash="viewer-hash",
        authorization_fingerprint="auth-fp",
        properties=SimpleNamespace(
            starred=SimpleNamespace(keys=set()),
            restrictions=SimpleNamespace(user_assign_restrictions=False),
        ),
        access=lambda _tier: False,
    )
    from lagniappe.web import deferred_autofill
    from lagniappe.web.start import jinja as web_jinja

    monkeypatch.setattr(Resource, "allowed", lambda self, _action, **_kw: False)
    monkeypatch.setattr(web_jinja.cache, "get_owner_projection", lambda: {})
    monkeypatch.setattr(deferred_autofill, "authenticated_user", lambda: fake_user)
    monkeypatch.setattr(deferred_autofill, "active_lock", lambda _entity: None)
    monkeypatch.setattr(deferred_autofill.DeferredJobs, "statuses", lambda *_a, **_k: {})

    with app.test_request_context("/"):
        g._login_user = fake_user
        for template_name, var_name, kind in (
            ("pages/page.html", "page", "page"),
            ("projects/project.html", "project", "project"),
        ):
            empty_ro = render_template(
                template_name,
                **{
                    var_name: _fake_entity(kind, can_edit=False, has_document=False),
                    "focus_task": None,
                    "public_context": None,
                },
            )
            assert 'lp-show="document:active"' not in empty_ro
            assert 'data-widget="CollaborativeDocument"' not in empty_ro

            populated_ro = render_template(
                template_name,
                **{
                    var_name: _fake_entity(kind, can_edit=False, has_document=True),
                    "focus_task": None,
                    "public_context": None,
                },
            )
            assert 'lp-show="document:active"' in populated_ro
            assert 'data-widget="CollaborativeDocument"' in populated_ro

            empty_editable = render_template(
                template_name,
                **{
                    var_name: _fake_entity(kind, can_edit=True, has_document=False),
                    "focus_task": None,
                    "public_context": None,
                },
            )
            assert 'lp-show="document:active"' in empty_editable
            assert 'data-widget="CollaborativeDocument"' in empty_editable


def test_signed_out_manual_ai_hides_account_details(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    monkeypatch.setattr(CONFIG, "PUBLIC_MANUAL", True)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(
        CONFIG,
        "AI_EMAIL_PUBLIC",
        {"enabled": True, "addresses": {"ai": "secret-inbox@example.com"}},
    )

    response = http_client.get("/manual/ai")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'data-section="mcp"' in html
    assert 'data-role="ai-email-account-details"' not in html
    assert 'data-role="external-ai-account-details"' not in html
    assert "secret-inbox@example.com" not in html

    mcp_response = http_client.get("/manual/mcp")
    assert mcp_response.status_code == 200
    mcp_html = mcp_response.get_data(as_text=True)
    assert 'data-role="external-ai-generic-details"' in mcp_html
    assert 'data-role="external-ai-account-details"' not in mcp_html
    assert "secret-inbox@example.com" not in mcp_html


def test_help_index_and_article_navigation(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    from lagniappe import reference
    from lagniappe.core.definitions import Resource

    anonymous = http_client.get("/help/")
    assert anonymous.status_code == 302
    assert "/users/login" in anonymous.headers["Location"]

    signed_in_user = SimpleNamespace(
        email="reader@example.test",
        name="Reader",
        hash="reader-hash",
        urlsafe_key="reader-key",
        page=SimpleNamespace(key="reader-page", urlsafe_key="reader-page-key"),
        is_public=False,
        is_owner=False,
        is_admin=False,
        is_authenticated=True,
        is_active=True,
        is_anonymous=False,
        invalidate_cache=False,
        properties=SimpleNamespace(
            starred=SimpleNamespace(keys=set()),
            restrictions=SimpleNamespace(user_assign_restrictions=False),
        ),
        access=lambda _tier: False,
        allowed=lambda *_a, **_k: False,
        get_id=lambda: "reader@example.test",
    )
    monkeypatch.setattr(Resource, "allowed", lambda *_a, **_k: False)
    monkeypatch.setattr(
        "lagniappe.web.auth._load_session_user_context",
        lambda *_a, **_k: (signed_in_user, None),
    )

    index_response = http_client.get("/help/")
    assert index_response.status_code == 200
    index_html = index_response.get_data(as_text=True)
    assert "<h1" in index_html
    assert "Help Topics" in index_html
    external_topics = {"ai_tools", "external_ai", "external_connectors", "html_artifacts"}
    for topic in reference.topics().values():
        hide_ai_group = (
            topic.category == "ai_and_automation"
            and not CONFIG.AI_ENABLED
            and (not CONFIG.EXTERNAL_AI_ENABLED or topic.id not in external_topics)
        )
        if topic.category == "site_administration" or hide_ai_group:
            assert f'href="{topic.url}"' not in index_html
        else:
            assert f'href="{topic.url}"' in index_html

    # External-only mode shows external connector/plan help topics without built-in AI Email/Automations.
    with monkeypatch.context() as ext_only:
        ext_only.setattr(CONFIG, "AI_ENABLED", False)
        ext_only.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
        ext_index = http_client.get("/help/").get_data(as_text=True)
        assert 'href="/help/external_connectors"' in ext_index
        assert 'href="/help/external_ai"' in ext_index
        assert 'href="/help/ai_tools"' in ext_index
        assert 'href="/help/ai_email"' not in ext_index
        assert 'href="/help/automations"' not in ext_index

    article_response = http_client.get("/help/backups_archives")
    assert article_response.status_code == 200
    article_html = article_response.get_data(as_text=True)
    assert "Help Topics" in article_html
    assert "Related topics" in article_html
    assert 'href="/help/"' in article_html
    assert "All help topics" in article_html
    assert 'href="/manual/"' in article_html
    assert 'content="private, internal, non-indexed"' in article_html


def test_demo_guest_permissions_and_ui_surface_are_strictly_read_only(
    monkeypatch: pytest.MonkeyPatch,
):
    from lagniappe.core.definitions import AI, Action, Resource
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.user import User

    demo_email = "demo@example.test"
    monkeypatch.setattr(CONFIG, "DEMO_GUEST_EMAIL", demo_email)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)

    demo_user = User(testing=True)
    demo_user._db = {
        "email": demo_email,
        "name": "Demo",
        "admin": False,
        "owner": False,
        "public": False,
        "ai_access": AI.CREATE.name,
        "permissions": '{"models": "VIEW", "forms": "VIEW", "demo-page-hash": "ALL"}',
    }

    demo_page = Page(testing=True)
    demo_page._db = {
        "name": "Demo",
        "hash": "demo-page-hash",
        "kind": "page",
        "requires": ["demo-page-hash"],
    }
    demo_page._related_entities = {}
    demo_page.properties.user._value = demo_user

    assert demo_user.is_demo_guest is True
    assert demo_user.access(AI.ASK) is False
    assert demo_user.access(AI.CREATE) is False
    assert demo_user.has_permission(demo_page, Action.VIEW) is True
    assert demo_user.has_permission(demo_page, Action.EDIT) is False
    assert demo_user.has_permission(demo_page, Action.CREATE) is False
    assert demo_page.allowed(Action.VIEW, user=demo_user) is True
    assert demo_page.allowed(Action.EDIT, user=demo_user) is False
    assert Resource.MODELS.allowed(Action.VIEW, user=demo_user) is True
    assert Resource.MODELS.allowed(Action.EDIT, user=demo_user) is False
    assert Resource.FORMS.allowed(Action.EDIT, user=demo_user) is False

    # Task quick-add error box uses w-auto so horizontal margins never overflow the card.
    with app.test_request_context("/demo-task-tab"):
        fake_page = SimpleNamespace(
            urlsafe_key="page-key",
            allowed=lambda action: action == Action.EDIT,
        )
        rendered_tasks = render_template_string(
            '{% from "pages/tasks.html" import task_tab %}{{ task_tab(page) }}',
            page=fake_page,
        )
    assert 'data-role="quick-add-error"' in rendered_tasks
    assert "w-auto mx-4 mt-2 sm:mx-6" in rendered_tasks

    # Read-only demo page omits task quick-add entirely.
    with app.test_request_context("/demo-task-tab-readonly"):
        readonly_page = SimpleNamespace(
            urlsafe_key="page-key",
            allowed=lambda action: action == Action.VIEW,
        )
        rendered_readonly_tasks = render_template_string(
            '{% from "pages/tasks.html" import task_tab %}{{ task_tab(page) }}',
            page=readonly_page,
        )
    assert 'data-role="task-quick-add"' not in rendered_readonly_tasks


def test_site_settings_includes_public_pages_payload(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    from lagniappe.core.tools.database import migrations as database_migrations
    from lagniappe.core.tools.database import site as site_database
    from lagniappe.core.tools.site import public_pages as public_page_service
    from lagniappe.web import auth
    from lagniappe.web.routes.home import site as site_routes

    owner = _FakeDemoUser(email="owner@example.com", is_admin=True, is_owner=True)
    owner.has_permission = lambda *_args, **_kwargs: True  # type: ignore[attr-defined]
    owner.authorization_fingerprint = "fp-owner"  # type: ignore[attr-defined]
    monkeypatch.setattr(auth, "_load_request_context", lambda *_a, **_k: (owner, {}))
    monkeypatch.setattr(auth, "authenticated_user", lambda: owner)
    monkeypatch.setattr(site_routes, "current_user", owner)
    with http_client.session_transaction() as client_session:
        client_session[auth.LOGIN_USER_KEY] = owner.email

    monkeypatch.setattr(site_database, "image", lambda: None)
    monkeypatch.setattr(
        site_routes,
        "load_ai_settings_payload",
        lambda **_kwargs: ({}, {}),
    )
    monkeypatch.setattr(
        site_routes,
        "load_deployment_settings",
        lambda **_kwargs: {},
    )
    monkeypatch.setattr(
        site_routes,
        "_administrator_payload",
        lambda: ([], []),
    )
    monkeypatch.setattr(
        database_migrations,
        "get_migration_status",
        lambda: {"status": "current"},
    )
    monkeypatch.setattr(
        public_page_service,
        "runtime_settings",
        lambda **_kwargs: {"PUBLIC_PAGE_INDEXING": True},
    )

    response = http_client.get(
        "/l/site-settings",
        headers={"X-Lagniappe-Request": "true"},
    )
    assert response.status_code == 200
    assert response.json["public_pages"] == {"PUBLIC_PAGE_INDEXING": True}


def test_document_templates_declare_automatic_color_scheme_under_strict_csp(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    from pathlib import Path
    from bs4 import BeautifulSoup

    _stub_login_page_state(monkeypatch, owner_setup=False)
    monkeypatch.setattr(CONFIG, "GOOGLE_SIGNIN_ENABLED", True)
    login_response = http_client.get("/users/login?next=%2Fpages%2Fcheck")
    assert login_response.status_code == 200
    login_html = login_response.get_data(as_text=True)
    assert '<meta name="color-scheme" content="light dark">' in login_html
    assert 'media="(prefers-color-scheme: light)" content="#ffffff"' in login_html
    assert 'media="(prefers-color-scheme: dark)" content="#11151b"' in login_html

    soup = BeautifulSoup(login_html, "html.parser")
    google_slot = soup.select_one("#google-signin-method")
    assert google_slot is not None
    slot_classes = set(google_slot.get("class") or [])
    assert {"[color-scheme:light]", "h-11", "items-center"}.issubset(slot_classes)
    for wrapper in google_slot.select(":scope > div"):
        assert "h-10" in (wrapper.get("class") or [])
    themes = {
        node.get("data-theme"): node.get("data-state")
        for node in google_slot.select(".g_id_signin")
    }
    assert themes == {
        "outline": "/pages/check",
        "filled_black": "/pages/check",
    }

    monkeypatch.setattr(type(CONFIG), "production", property(lambda _self: True))
    monkeypatch.setattr(login_routes.identity_platform, "google_provider_enabled", lambda: True)
    prod_login_response = http_client.get("/users/login?next=%2Fpages%2Fcheck")
    assert prod_login_response.status_code == 200
    prod_soup = BeautifulSoup(prod_login_response.get_data(as_text=True), "html.parser")
    gsi_script = prod_soup.select_one('script[src="https://accounts.google.com/gsi/client"]')
    assert gsi_script is not None
    assert gsi_script.has_attr("defer")
    assert not gsi_script.has_attr("async")

    csp = login_response.headers.get("Content-Security-Policy", "")
    script_src = next(
        (part.strip() for part in csp.split(";") if part.strip().startswith("script-src ")),
        "",
    )
    style_src_elem = next(
        (
            part.strip()
            for part in csp.split(";")
            if part.strip().startswith("style-src-elem ")
        ),
        "",
    )
    assert "'unsafe-inline'" not in script_src
    assert "'unsafe-inline'" not in style_src_elem

    with app.test_request_context("/color-scheme-check"):
        for layout in ("layouts/base.html", "layouts/stripped.html"):
            rendered = render_template_string(
                f'{{% extends "{layout}" %}}{{% block content %}}<p>Body</p>{{% endblock %}}'
            )
            assert '<meta name="color-scheme" content="light dark">' in rendered

    for template_path in (
        "lagniappe/web/templates/public/base.html",
        "lagniappe/web/templates/oauth/connection.html",
        "lagniappe/web/templates/users/logged_in.html",
        "lagniappe/web/static/404.html",
    ):
        source = Path(template_path).read_text(encoding="utf-8")
        assert '<meta name="color-scheme" content="light dark">' in source, (
            f"Missing color-scheme meta tag in {template_path}"
        )

    for public_template in (
        "lagniappe/web/templates/public/index.html",
        "lagniappe/web/templates/public/public.html",
        "lagniappe/web/templates/public/file.html",
    ):
        source = Path(public_template).read_text(encoding="utf-8")
        assert "{% extends 'public/base.html' %}" in source, (
            f"Expected {public_template} to extend public/base.html"
        )


# @template common.html::autofill
# @style button.autofill button.actionRow button.submit
def test_autofill_macro_renders_single_row_mobile_cancel_icon_on_right():
    from bs4 import BeautifulSoup
    from flask import render_template_string

    with app.test_request_context("/autofill-macro-check"):
        rendered = render_template_string(
            "{% from 'common.html' import autofill %}{{ autofill(enabled=True) }}"
        )
    soup = BeautifulSoup(rendered, "html.parser")
    action_row = soup.select_one("[data-role='autofill-submit-group']")
    assert action_row is not None
    row_classes = set(action_row.get("class") or [])
    assert {"flex", "flex-row", "shrink-0"}.issubset(row_classes)

    buttons = action_row.select(":scope > button")
    assert [button.get("data-role") for button in buttons] == [
        "autofill-submit",
        "cancel-autofill",
    ]
    cancel = buttons[1]
    assert cancel.get("aria-label") == "Cancel Autofill"
    assert cancel.get("data-kind") == "default"
    cancel_classes = set(cancel.get("class") or [])
    assert {"min-h-11", "w-11", "shrink-0", "action-button-secondary"}.issubset(
        cancel_classes
    )
    close_icon = cancel.select_one("span.sm\\:hidden [data-icon='close']")
    assert close_icon is not None
    desktop_label = cancel.select_one("span.hidden.sm\\:inline")
    assert desktop_label is not None and desktop_label.get_text(strip=True) == "Cancel Autofill"


# @template table.html::table
# @style table.thead.expandButton
def test_index_table_header_renders_full_width_toggle_only_for_index_tables():
    from bs4 import BeautifulSoup

    column = SimpleNamespace(
        field="name",
        title="Name",
        label="Name",
        ordering="string",
        icon="text",
        schema=None,
    )

    def _render(*, embedded: bool = False, card: bool = False) -> BeautifulSoup:
        parent = SimpleNamespace(
            is_filter=False,
            route="/pages/rows",
            append=None,
            table=SimpleNamespace(
                embedded=embedded,
                kind="page",
                preload={"selected": ["name"], "columns": []},
                columns=[column],
                fields={"name": column},
            ),
        )
        with app.test_request_context("/categories/test"):
            html = render_template_string(
                '{% from "table.html" import table %}{{ table([], parent, card=card) }}',
                parent=parent,
                card=card,
            )
        return BeautifulSoup(html, "html.parser")

    index_soup = _render()
    expand_btn = index_soup.select_one(
        'thead tr[data-role="column-header"] th[data-column="selector"] button[data-role="table-expand"]'
    )
    assert expand_btn is not None
    assert expand_btn.get("data-active") == "false"
    assert expand_btn.get("aria-pressed") == "false"
    assert expand_btn.get("aria-label") == "Expand to full width"
    assert expand_btn.get("title") == "Expand to full width"
    assert "table-expand-toggle" in (expand_btn.get("class") or [])
    assert expand_btn.select_one('.icon[data-icon="maximize"]') is not None
    assert expand_btn.select_one('.icon[data-icon="minimize"]') is not None

    card_soup = _render(card=True)
    assert card_soup.select_one('th[data-column="selector"]') is not None
    assert card_soup.select_one('button[data-role="table-expand"]') is None

    embedded_soup = _render(embedded=True)
    assert embedded_soup.select_one('button[data-role="table-expand"]') is None


def test_login_identity_records_analytics_login_event(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    from lagniappe.web.routes.analytics import main as analytics_routes

    email = "password-member@example.test"
    member = _FakeDemoUser(email=email)
    member.name = "Password Member"
    recorded_events: list[dict[str, object]] = []

    _stub_login_page_state(monkeypatch, owner_setup=False)
    monkeypatch.setattr(
        CONFIG,
        "IDENTITY_PLATFORM_CONFIG",
        {"projectId": "lagniappe-test-project"},
    )
    monkeypatch.setattr(analytics_routes, "enabled", lambda: True)
    monkeypatch.setattr(
        analytics_routes,
        "_save_event",
        lambda data: recorded_events.append(data),
    )

    login_html = http_client.get("/users/login").get_data(as_text=True)
    token = _extract_csrf_token(login_html)
    remote = {"REMOTE_ADDR": "2001:db8::4401"}

    # Unverified email must return 403 and must not record a login event.
    monkeypatch.setattr(
        login_routes.identity_platform,
        "verify_identity_token",
        lambda _token, _project_id: {
            "email": email,
            "email_verified": False,
        },
    )
    unverified = http_client.post(
        "/users/login-identity",
        json={"authResult": "id-token-unverified", "remember": False},
        headers={"X-CSRFToken": token},
        environ_base=remote,
    )
    assert unverified.status_code == 403
    assert unverified.json == {"success": False, "requires_verification": True}
    assert recorded_events == []

    # Verified email/password login establishes the session and records identity-password telemetry.
    monkeypatch.setattr(
        login_routes.identity_platform,
        "verify_identity_token",
        lambda _token, _project_id: {
            "email": email,
            "email_verified": True,
            "name": "Password Member",
        },
    )
    monkeypatch.setattr(
        login_routes,
        "verify_user",
        lambda candidate_email, *_args, **_kwargs: (
            member if candidate_email == email else None
        ),
    )
    signed_in = http_client.post(
        "/users/login-identity",
        json={"authResult": "id-token-valid", "remember": False},
        headers={"X-CSRFToken": token},
        environ_base=remote,
    )
    assert signed_in.status_code == 200
    assert signed_in.json == {"success": True, "redirect": "/"}
    with http_client.session_transaction() as client_session:
        assert client_session.get("_user_id") == email

    assert len(recorded_events) == 1
    assert recorded_events[0]["action"] == "login"
    assert recorded_events[0]["route_prefix"] == "users"
    assert recorded_events[0]["path"] == "/users/login-identity"
    assert recorded_events[0]["user_email"] == email
    assert recorded_events[0]["navigation_type"] == "identity-password"


@pytest.mark.http
def test_public_page_preview_route_and_visibility_upload(
    monkeypatch, authenticated_http_client
):
    from datetime import UTC, datetime
    import io
    import json
    from flask import session as flask_session
    from flask_wtf.csrf import generate_csrf
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from PIL import Image
    from lagniappe.core.definitions.asset import ImageAsset
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.site import public_documents
    from lagniappe.web import app as flask_app
    from lagniappe.web import auth, public_visibility
    from lagniappe.web.routes.pages import main as pages_main

    def _ds_row(kind: str, entity_id: str, data: dict[str, object]) -> DatastoreEntity:
        row = DatastoreEntity(key=Key(kind, entity_id, project="test-public-preview"))
        row.update(data)
        return row

    admin = Entities.USER(
        _ds_row(
            "users",
            "admin-pub-prev",
            {
                "type": "user",
                "email": "admin-pub-prev@example.invalid",
                "name": "Admin",
                "hash": "hash-admin-pub-prev",
                "admin": True,
            },
        )
    )
    page = Entities.PAGE(
        _ds_row(
            "instances",
            "pub-preview-pg",
            {
                "type": "page",
                "name": "Showcase",
                "active": True,
                "public": True,
                "public_id": "showcase1",
                "public_settings": json.dumps({"preview_image_asset": "page:photo"}),
                "modified": datetime.now(UTC),
            },
        )
    )
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), color=(40, 120, 220)).save(buf, format="PNG")
    png_data = buf.getvalue()

    photo_asset = ImageAsset(
        {
            "path": "pages/pub-preview-pg/photo.png",
            "visibility": "private",
            "fingerprint": "fp-showcase-1",
            "size": len(png_data),
        },
        name="image",
        entity=page,
    )
    monkeypatch.setattr(photo_asset, "get", lambda: png_data)
    monkeypatch.setattr(
        page,
        "get_asset",
        lambda name: photo_asset if name == "image" else None,
    )
    monkeypatch.setattr(
        pages_main,
        "_fetch_public_page",
        lambda pid: page if pid == "showcase1" else None,
    )

    client = flask_app.test_client()
    resp = client.get("/pages/public/showcase1/preview")
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.mimetype == "image/png"
    assert resp.data == png_data

    # Unknown public_id fails closed
    assert client.get("/pages/public/missing/preview").status_code == 404

    # PUT /pages/<key>/visibility accepts custom preview-image-upload
    saved_assets = []

    def fake_save_asset(stream, name, asset_type, **_kw):
        saved_assets.append((name, asset_type, len(stream.read())))
        asset = ImageAsset(
            {
                "path": "pages/pub-preview-pg/public_preview.jpg",
                "visibility": "private",
                "fingerprint": "fp-uploaded-1",
            },
            name=name,
            entity=page,
        )
        page.assets[name] = {
            "path": asset.path,
            "visibility": "private",
            "type": "image",
            "fingerprint": "fp-uploaded-1",
        }
        return asset

    monkeypatch.setattr(page, "save_asset", fake_save_asset)
    monkeypatch.setattr(
        page,
        "get_asset",
        lambda name: ImageAsset(page.assets[name], name=name, entity=page)
        if name in page.assets
        else (photo_asset if name == "image" else None),
    )
    monkeypatch.setattr(ImageAsset, "url", property(lambda self: f"/assets/{self.name}"))
    monkeypatch.setattr(
        auth,
        "_load_request_context",
        lambda key=None, **_kw: (admin, page if key == page.urlsafe_key else None),
    )
    monkeypatch.setattr(
        public_visibility,
        "save_visibility_with_slug_retry",
        lambda current, *, apply_fn, **_kw: (
            (current, None)
            if apply_fn(current).error is None
            else (None, apply_fn(current).error)
        ),
    )
    monkeypatch.setattr(public_documents, "document_images", lambda _p, **_kw: [])
    page.properties.files._value = []
    page.properties.categories._value = []

    with flask_app.test_request_context():
        csrf_token = generate_csrf()
        raw_csrf = flask_session["csrf_token"]
    auth_client = authenticated_http_client(
        admin, session_values={"csrf_token": raw_csrf}
    )
    put_resp = auth_client.put(
        f"/pages/{page.urlsafe_key}/visibility",
        data={
            "visibility": "public",
            "public-settings-present": "true",
            "preview-image-upload": (io.BytesIO(png_data), "card.png"),
        },
        content_type="multipart/form-data",
        headers={"X-CSRFToken": csrf_token},
    )
    assert put_resp.status_code == 200
    assert (
        saved_assets and saved_assets[0][0] == public_documents.PAGE_PREVIEW_ASSET_NAME
    )
    assert (
        page.public_settings["preview_image_asset"]
        == public_documents.PAGE_PREVIEW_ASSET_REF
    )
    body = put_resp.get_data(as_text=True)
    assert 'data-allow-preview-upload="true"' in body
    assert 'data-has-uploaded-preview="true"' in body
