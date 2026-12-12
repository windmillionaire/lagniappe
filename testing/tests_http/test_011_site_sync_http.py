"""Offline HTTP contract tests for site environment, login, monitoring, and polling.

Downshifted from ``001_site`` and ``010_sync`` E2E modules so pure HTTP,
CSRF, cookie, rate-limit, SSR template, and document-poll projection contracts
run directly against Flask ``test_client()`` without Chromium or live cloud I/O.
"""

from __future__ import annotations

import builtins
from datetime import datetime, UTC
import importlib
import json
import re
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock
from urllib.parse import parse_qs, quote, urlsplit
from uuid import uuid4

from bs4 import BeautifulSoup
from flask import g, render_template
from jinja2 import Undefined
from markupsafe import Markup
import pytest

from config import Environment
from lagniappe import CONFIG
from lagniappe.core.definitions import Action, Resource
from lagniappe.core.entities import Entities
from lagniappe.core.entities.page import Page
from lagniappe.core.entities.project import Project
from lagniappe.core.entities.user import User as UserEntity
from lagniappe.core.tools.cache import documents
from lagniappe.core.tools.database import assets as storage_assets
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import utility as database_utility
from lagniappe.core.tools.email import smtp as auth_email
from lagniappe.core.tools.email.notifications import presence as notification_presence
from lagniappe.core.tools.files.html import sanitize_html
from lagniappe.core.tools.services import identity_platform
from lagniappe.web import CSP, app
from lagniappe.web import auth as web_auth
from lagniappe.web.routes.home import poll as poll_routes
from lagniappe.web.routes.users import login as login_routes
from lagniappe.web.start.jinja import render_safe_html


pytestmark = pytest.mark.http


@pytest.fixture(autouse=True)
def _stub_site_activity_presence(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent after-request presence pings from attempting live Redis writes."""
    monkeypatch.setattr(
        notification_presence,
        "record_site_activity",
        lambda *_args, **_kwargs: None,
    )


def _fake_user(
    *,
    email: str = "owner@example.test",
    name: str = "Owner",
    user_hash: str = "owner-hash",
    urlsafe_key: str = "owner-key",
    page_key: str = "owner-page-key",
    is_admin: bool = True,
    is_owner: bool = True,
    is_public: bool = False,
    invalidate_cache: bool = False,
    db: dict[str, object] | None = None,
) -> UserEntity:
    user = UserEntity(testing=True)
    user._db = {
        "email": email,
        "name": name,
        "hash": user_hash,
        "admin": is_admin,
        "owner": is_owner,
        "public": is_public,
        "invalidate_cache": invalidate_cache,
        **(db or {}),
    }
    user._test_urlsafe_key = urlsafe_key  # type: ignore[attr-defined]
    user._test_page = SimpleNamespace(  # type: ignore[attr-defined]
        urlsafe_key=page_key,
        key=page_key,
    )
    user.properties.page._value = user._test_page  # type: ignore[attr-defined]
    return user


def _patch_user_key_property(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        UserEntity,
        "urlsafe_key",
        property(lambda self: getattr(self, "_test_urlsafe_key", "test-user-key")),
    )


def _stub_login_page(
    monkeypatch: pytest.MonkeyPatch,
    *,
    owner_setup: bool = False,
    public_group_enabled: bool = False,
) -> None:
    monkeypatch.setattr(Entities.PUBLIC_GROUP, "enabled", lambda: public_group_enabled)
    monkeypatch.setattr(login_routes, "_owner_requires_first_login", lambda: owner_setup)


def _csrf_token(client) -> str:
    token_response = client.get("/l/token")
    assert token_response.status_code == 200
    return token_response.get_data(as_text=True)


def _extract_login_csrf_token(html: str) -> str:
    match = re.search(r'id="token" type="hidden" value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


class _InMemoryDocumentRedis:
    """Minimal in-memory Redis implementation for collaborative document polling."""

    def __init__(self) -> None:
        self.strings: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
        self.hashes: dict[str, dict[str, str]] = {}

    def get(self, key: str) -> str | None:
        return self.strings.get(key)

    def getex(self, key: str, ex: int | None = None) -> str | None:
        return self.strings.get(key)

    def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self.strings[key] = value
        return True

    def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            found = False
            if key in self.strings:
                self.strings.pop(key, None)
                found = True
            if key in self.sets:
                self.sets.pop(key, None)
                found = True
            if key in self.hashes:
                self.hashes.pop(key, None)
                found = True
            if found:
                removed += 1
        return removed

    def sadd(self, key: str, *members: str) -> int:
        bucket = self.sets.setdefault(key, set())
        before = len(bucket)
        bucket.update(members)
        return len(bucket) - before

    def srem(self, key: str, *members: str) -> int:
        bucket = self.sets.get(key)
        if not bucket:
            return 0
        before = len(bucket)
        bucket.difference_update(members)
        return before - len(bucket)

    def smembers(self, key: str) -> builtins.set[str]:
        return set(self.sets.get(key, set()))

    def expire(self, key: str, seconds: int) -> bool:
        return key in self.strings or key in self.sets or key in self.hashes

    def hset(self, key: str, field: str, value: str) -> int:
        bucket = self.hashes.setdefault(key, {})
        existed = field in bucket
        bucket[field] = value
        return 0 if existed else 1

    def hexpire(self, key: str, seconds: int, *fields: str) -> list[int]:
        bucket = self.hashes.get(key, {})
        return [1 if field in bucket else -2 for field in fields]

    def hdel(self, key: str, *fields: str) -> int:
        bucket = self.hashes.get(key)
        if not bucket:
            return 0
        removed = 0
        for field in fields:
            if field in bucket:
                bucket.pop(field, None)
                removed += 1
        return removed

    def hmget(self, key: str, fields: list[str]) -> list[str | None]:
        bucket = self.hashes.get(key, {})
        return [bucket.get(field) for field in fields]

    def pipeline(self) -> _InMemoryDocumentPipeline:
        return _InMemoryDocumentPipeline(self)


class _InMemoryDocumentPipeline:
    def __init__(self, store: _InMemoryDocumentRedis) -> None:
        self._store = store
        self._buffered = True
        self._commands: list[tuple[str, tuple[object, ...], dict[str, object]]] = []

    def __enter__(self) -> _InMemoryDocumentPipeline:
        return self

    def __exit__(self, *_args: object) -> None:
        self._commands.clear()

    def watch(self, *_keys: str) -> None:
        self._buffered = False

    def multi(self) -> None:
        self._buffered = True
        self._commands.clear()

    def get(self, key: str) -> str | None:
        if not self._buffered:
            return self._store.get(key)
        self._commands.append(("get", (key,), {}))
        return None

    def getex(self, key: str, ex: int | None = None) -> _InMemoryDocumentPipeline:
        self._commands.append(("getex", (key,), {"ex": ex}))
        return self

    def set(self, key: str, value: str, ex: int | None = None) -> _InMemoryDocumentPipeline:
        self._commands.append(("set", (key, value), {"ex": ex}))
        return self

    def sadd(self, key: str, *members: str) -> _InMemoryDocumentPipeline:
        self._commands.append(("sadd", (key, *members), {}))
        return self

    def srem(self, key: str, *members: str) -> _InMemoryDocumentPipeline:
        self._commands.append(("srem", (key, *members), {}))
        return self

    def smembers(self, key: str) -> _InMemoryDocumentPipeline:
        self._commands.append(("smembers", (key,), {}))
        return self

    def expire(self, key: str, seconds: int) -> _InMemoryDocumentPipeline:
        self._commands.append(("expire", (key, seconds), {}))
        return self

    def hset(self, key: str, field: str, value: str) -> _InMemoryDocumentPipeline:
        self._commands.append(("hset", (key, field, value), {}))
        return self

    def hexpire(self, key: str, seconds: int, *fields: str) -> _InMemoryDocumentPipeline:
        self._commands.append(("hexpire", (key, seconds, *fields), {}))
        return self

    def hdel(self, key: str, *fields: str) -> _InMemoryDocumentPipeline:
        self._commands.append(("hdel", (key, *fields), {}))
        return self

    def execute(self) -> list[object]:
        results = [
            getattr(self._store, method)(*args, **kwargs)
            for method, args, kwargs in self._commands
        ]
        self._commands.clear()
        return results


# ---------------------------------------------------------------------------
# 001a_environment downshifts
# ---------------------------------------------------------------------------


def test_dynamic_etag_changes_with_deployment_identity(monkeypatch: pytest.MonkeyPatch):
    """Backend/template-only deploys must invalidate dynamic response ETags."""
    user = SimpleNamespace(authorization_fingerprint="viewer")
    monkeypatch.setenv("GAE_DEPLOYMENT_ID", "deployment-a")
    first = web_auth._etag_fingerprint("resource", user)

    monkeypatch.setenv("GAE_DEPLOYMENT_ID", "deployment-b")
    second = web_auth._etag_fingerprint("resource", user)

    assert first != second


def test_timezone_update_preserves_permissions_and_cache_revision(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    """POST /l/update-session saves only the masked timezone property."""
    _patch_user_key_property(monkeypatch)
    stale_snapshot = _fake_user(
        email="timezone-mask@example.test",
        name="Timezone HTTP",
        user_hash="tz-hash",
        urlsafe_key="tz-user-key",
        page_key="tz-page-key",
        is_admin=False,
        is_owner=False,
        invalidate_cache=False,
        db={"cache_invalidation_revision": "stale-rev"},
    )
    persisted_row: dict[str, object] = {
        "email": "timezone-mask@example.test",
        "admin": True,
        "invalidate_cache": True,
        "cache_invalidation_revision": "live-rev-42",
    }
    captured_masks: list[tuple[str, ...]] = []

    def fake_save_root(entity, *, property_mask=None):
        assert property_mask is not None
        captured_masks.append(tuple(property_mask))
        for field in property_mask:
            persisted_row[field] = entity.db.get(field)

    monkeypatch.setattr(Entities, "save_root", fake_save_root)
    client = authenticated_http_client(stale_snapshot)
    token = _csrf_token(client)

    response = client.post(
        "/l/update-session",
        json={"timezone": "UTC"},
        headers={"X-CSRFToken": token, "X-Lagniappe-Request": "true"},
    )

    assert response.status_code == 200
    assert response.get_json() == {"userHash": "tz-hash"}
    assert captured_masks == [("timezone",)]
    assert persisted_row["timezone"] == "UTC"
    assert persisted_row["admin"] is True
    assert persisted_row["invalidate_cache"] is True
    assert persisted_row["cache_invalidation_revision"] == "live-rev-42"


def test_update_session_rejects_invalid_timezone_and_location_atomically(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    """Invalid timezone or location payloads fail 422 without saving partial state."""
    _patch_user_key_property(monkeypatch)
    actor = _fake_user(
        email="session-validate@example.test",
        user_hash="validate-hash",
        urlsafe_key="validate-user-key",
        page_key="validate-page-key",
        db={"timezone": "America/Chicago"},
    )
    saved_calls: list[tuple[object, tuple[str, ...] | None]] = []
    monkeypatch.setattr(
        Entities,
        "save_root",
        lambda entity, property_mask=None: saved_calls.append((entity, property_mask)),
    )

    client = authenticated_http_client(actor)
    token = _csrf_token(client)
    headers = {
        "Content-Type": "application/json",
        "X-CSRFToken": token,
        "X-Lagniappe-Request": "true",
    }
    invalid_payloads = [
        "{",
        json.dumps({"timezone": "Mars/Olympus"}),
        json.dumps({"location": "not-an-object"}),
        json.dumps({"location": {"latitude": True, "longitude": 1}}),
        '{"location":{"latitude":1e999,"longitude":1}}',
        json.dumps(
            {
                "timezone": "UTC",
                "location": {"latitude": 91, "longitude": -90},
            }
        ),
    ]

    statuses = [
        client.post("/l/update-session", data=raw, headers=headers).status_code
        for raw in invalid_payloads
    ]

    assert statuses == [422] * len(invalid_payloads)
    assert actor.db["timezone"] == "America/Chicago"
    assert saved_calls == []
    with client.session_transaction() as client_session:
        assert "timezone" not in client_session
        assert "location" not in client_session

    valid = client.post(
        "/l/update-session",
        data=json.dumps(
            {
                "timezone": "UTC",
                "location": {
                    "latitude": 29.9511,
                    "longitude": -90.0715,
                    "ignored": "not persisted",
                },
            }
        ),
        headers=headers,
    )
    assert valid.status_code == 200
    assert actor.db["timezone"] == "UTC"
    assert len(saved_calls) == 1
    assert saved_calls[0][1] == ("timezone",)
    with client.session_transaction() as client_session:
        assert client_session["timezone"] == "UTC"
        stored_location = json.loads(client_session["location"])
        assert stored_location == {"latitude": 29.9511, "longitude": -90.0715}
        assert "ignored" not in stored_location


def test_privacy_policy_and_reporting_privacy_notice_are_public(http_client):
    """Anonymous visitors can load both public privacy policy documents."""
    privacy = http_client.get("/privacy-policy")
    assert privacy.status_code == 200
    privacy_html = privacy.get_data(as_text=True)
    privacy_soup = BeautifulSoup(privacy_html, "html.parser")
    assert privacy_soup.title is not None
    assert (privacy_soup.title.string or "").strip() == "Privacy Policy"
    privacy_text = " ".join(privacy_soup.get_text(" ").split())
    assert "Who This Policy Is For" in privacy_text
    assert "does not contact the Lagniappe project" in privacy_text
    assert "Optional Analytics and Error Reporting" in privacy_text

    reporting = http_client.get("/reporting_privacy")
    assert reporting.status_code == 200
    reporting_html = reporting.get_data(as_text=True)
    reporting_soup = BeautifulSoup(reporting_html, "html.parser")
    assert reporting_soup.title is not None
    assert (
        reporting_soup.title.string or ""
    ).strip() == "Error-Reporting Privacy Notice"
    reporting_text = " ".join(reporting_soup.get_text(" ").split())
    assert "Lagniappe Maintainer Error-Reporting Privacy Notice" in reporting_text
    assert "Maintainer error reporting is off by default" in reporting_text
    assert "Caleb Wright" in reporting_text
    assert "privacy@lagniappe.site" in reporting_text
    assert "Retention and deletion" in reporting_text
    assert "supplies a Sentry DSN" in reporting_text


# ---------------------------------------------------------------------------
# 001b_login downshifts
# ---------------------------------------------------------------------------


# @template users/login.html::button
# @template users/login.html::heading
# @template users/login.html::subheading
# @template users/login.html::guidance
# @template users/login.html::success
# @style login.heading
# @style login.subheading
# @style login.guidance
# @style login.error
# @style login.success
# @style form.login
def test_login_page_renders_all_workflow_forms_and_style_contracts(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    """Login template renders all 8 workflow forms, buttons, errors, and confirmations."""
    _stub_login_page(monkeypatch, owner_setup=False)

    response = http_client.get("/users/login")
    assert response.status_code == 200
    soup = BeautifulSoup(response.get_data(as_text=True), "html.parser")
    assert soup.title is not None and (soup.title.string or "").strip() != ""

    form_ids = (
        "ownerSetup",
        "authMethod",
        "emailCheck",
        "signIn",
        "firstTimeSetup",
        "forgotPassword",
        "resetPassword",
        "verifyEmail",
    )
    for form_id in form_ids:
        form = soup.select_one(f"#{form_id}")
        assert form is not None, f"Missing login form #{form_id}"
        classes = set(form.get("class") or [])
        assert "max-w-md" in classes
        assert "rounded-lg" in classes
        headings = form.find_all("h1", recursive=False)
        assert len(headings) == 1
        assert "text-2xl" in set(headings[0].get("class") or [])

    action_buttons = soup.select(
        "#ownerSetup button[data-role='signin'], "
        "#emailCheck button[data-role='signin'], "
        "#firstTimeSetup button[data-role='signin'], "
        "#signIn button[data-role='signin'], "
        "#forgotPassword button[data-role='reset-password-email'], "
        "#resetPassword button[data-role='reset-password'], "
        "#verifyEmail button[data-role='signin']"
    )
    assert len(action_buttons) == 7
    assert soup.select("#signIn button[data-role='create']") == []
    for button in action_buttons:
        assert len(button.find_all(True, attrs={"data-role": "icon"}, recursive=False)) == 1
        assert len(button.find_all(True, attrs={"data-role": "text"}, recursive=False)) == 1

    errors = soup.select("[data-role='error']")
    assert len(errors) == 9
    for error in errors:
        classes = set(error.get("class") or [])
        assert "bg-delete-bg" in classes
        assert "border-delete-default" in classes

    confirmations = soup.select("[data-role='success']")
    assert len(confirmations) == 6
    for confirmation in confirmations:
        assert confirmation.get("data-kind") == "user"
        classes = set(confirmation.get("class") or [])
        assert "bg-kind-bg" in classes
        assert "border-kind-default" in classes


def test_stale_preloaded_session_keys_fall_back_to_flask_login_user(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    """Mismatched preloaded session user keys heal back to Flask-Login's actor."""
    _patch_user_key_property(monkeypatch)
    owner = _fake_user(
        email="owner-session@example.test",
        user_hash="owner-session-hash",
        urlsafe_key="owner-session-key",
        page_key="owner-session-page-key",
    )
    stale = _fake_user(
        email="stale-other@example.test",
        user_hash="stale-hash",
        urlsafe_key="stale-user-key",
        page_key="stale-page-key",
    )
    monkeypatch.setattr(Entities, "fetch", lambda *_ids, **_kw: [stale])

    cache_keys = ("restrictions", "belongs_to", "assign", "create_pages")
    client = authenticated_http_client(
        owner,
        session_values={
            CONFIG.LOGIN_USER_KEY: stale.urlsafe_key,
            CONFIG.LOGIN_USER_PAGE_KEY: stale.page.urlsafe_key,
            **{key: ["stale"] for key in cache_keys},
        },
    )
    token = _csrf_token(client)

    response = client.post(
        "/l/update-session",
        json={},
        headers={"X-CSRFToken": token},
    )
    assert response.status_code == 200
    assert response.get_json()["userHash"] == owner.hash
    with client.session_transaction() as client_session:
        assert client_session[CONFIG.LOGIN_USER_KEY] == owner.urlsafe_key
        assert client_session[CONFIG.LOGIN_USER_PAGE_KEY] == owner.page.urlsafe_key
        for key in cache_keys:
            assert key not in client_session


def test_login_google_buttons_carry_safe_next_state_and_safe_auth_errors(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    """Login SSR carries safe internal next targets and rejects external URLs."""
    _stub_login_page(monkeypatch, owner_setup=False)
    monkeypatch.setattr(CONFIG, "GOOGLE_SIGNIN_ENABLED", True)

    target = "/pages/public-target?from=public#notes"
    safe = http_client.get(f"/users/login?next={quote(target, safe='')}")
    assert safe.status_code == 200
    safe_soup = BeautifulSoup(safe.get_data(as_text=True), "html.parser")
    safe_method = safe_soup.select_one("#google-signin-method")
    safe_owner = safe_soup.select_one("#google-signin-owner")
    assert safe_method is not None and safe_method.get("data-state") == target
    assert safe_owner is not None and safe_owner.get("data-state") == target

    unsafe = http_client.get("/users/login?next=https%3A%2F%2Fevil.example%2Fpage")
    assert unsafe.status_code == 200
    unsafe_soup = BeautifulSoup(unsafe.get_data(as_text=True), "html.parser")
    unsafe_method = unsafe_soup.select_one("#google-signin-method")
    assert unsafe_method is not None and unsafe_method.get("data-state") is None

    for code, expected in (
        (
            "google-not-registered",
            "That Google account does not have access to this site. "
            "Contact the site owner if you think this is a mistake.",
        ),
        (
            "google-user-disabled",
            "This account is disabled and cannot sign in. "
            "Contact the site owner if you think this is a mistake.",
        ),
    ):
        error_page = http_client.get(f"/users/login?authError={code}")
        assert error_page.status_code == 200
        soup = BeautifulSoup(error_page.get_data(as_text=True), "html.parser")
        error_box = soup.select_one("#authMethod [data-role='error']")
        assert error_box is not None
        assert error_box.get_text(strip=True) == expected
        assert "hidden" not in set(error_box.get("class") or [])
        assert "USER_DISABLED" not in error_box.get_text()


def test_auth_action_url_preserves_safe_login_destination(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    """Password-reset email links retain the safe session next destination."""
    _stub_login_page(monkeypatch, owner_setup=False)
    target = "/tasks/index?from=email#details"
    delivered: dict[str, str] = {}
    monkeypatch.setattr(CONFIG, "GOOGLE_LOGIN_URI", "https://login.example.test")
    monkeypatch.setattr(auth_email, "check_auth_email_connection", lambda: True)
    monkeypatch.setattr(
        identity_platform,
        "generate_email_action_code",
        lambda *_args, **_kwargs: "code-1",
    )
    monkeypatch.setattr(
        auth_email,
        "send_auth_email",
        lambda recipient, subject, text_body, html_body: delivered.update(
            {
                "recipient": recipient,
                "subject": subject,
                "text_body": text_body,
                "html_body": html_body,
            }
        ),
    )

    with http_client.session_transaction() as client_session:
        client_session["next"] = target
    login_response = http_client.get("/users/login")
    csrf_token = _extract_login_csrf_token(login_response.get_data(as_text=True))

    response = http_client.post(
        "/users/send-password-reset-email",
        json={"email": "reset@example.test"},
        headers={"X-CSRFToken": csrf_token},
        environ_base={"REMOTE_ADDR": f"2001:db8::{uuid4().hex}"},
    )

    assert response.status_code == 200
    url_match = re.search(r"https://\S+", delivered["text_body"])
    assert url_match is not None
    action_url = urlsplit(url_match.group())
    assert action_url.scheme == "https"
    assert action_url.netloc == "login.example.test"
    assert action_url.path == "/users/login"
    assert parse_qs(action_url.query) == {
        "mode": ["resetPassword"],
        "oobCode": ["code-1"],
        "next": [target],
    }


def test_google_signin_enforces_double_submit_csrf_before_provider_auth(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    """Google callback enforces cookie/body double-submit CSRF before touching provider auth."""
    monkeypatch.setattr(CONFIG, "GOOGLE_SIGNIN_ENABLED", True)

    missing_cookie = http_client.post(
        "/users/google-signin",
        data={"g_csrf_token": "body-token"},
    )
    assert missing_cookie.status_code == 400
    assert "No CSRF token in Cookie" in missing_cookie.get_data(as_text=True)

    http_client.set_cookie("g_csrf_token", "cookie-token")

    missing_body = http_client.post("/users/google-signin", data={})
    assert missing_body.status_code == 400
    assert "No CSRF token in post body" in missing_body.get_data(as_text=True)

    mismatch = http_client.post(
        "/users/google-signin",
        data={"g_csrf_token": "different-token"},
    )
    assert mismatch.status_code == 400
    assert "Failed to verify double submit cookie" in mismatch.get_data(as_text=True)

    matched = http_client.post(
        "/users/google-signin",
        data={"g_csrf_token": "cookie-token"},
    )
    assert matched.status_code == 400
    assert "No credential provided" in matched.get_data(as_text=True)
    set_cookies = matched.headers.getlist("Set-Cookie")
    assert not any(cookie.startswith("session=") for cookie in set_cookies)
    assert not any(cookie.startswith("remember_token=") for cookie in set_cookies)


# @template users/login.html::google_signin
@pytest.mark.parametrize("owner_setup", [False, True], ids=["ordinary", "owner"])
def test_google_signin_uses_response_specific_style_nonces(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
    owner_setup: bool,
):
    """Google styles receive a fresh CSP nonce without allowing arbitrary styles."""
    _stub_login_page(monkeypatch, owner_setup=owner_setup)
    monkeypatch.setattr(CONFIG, "ENV", Environment.PRODUCTION)
    monkeypatch.setattr(CONFIG, "CAPTURE_ERRORS", False)
    monkeypatch.setattr(CONFIG, "GOOGLE_SIGNIN_ENABLED", True)
    monkeypatch.setattr(identity_platform, "google_provider_enabled", lambda: True)

    response = http_client.get("/users/login")
    next_response = http_client.get("/users/login")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    nonce_match = re.search(r'nonce="([^"]+)"', html)
    next_match = re.search(r'nonce="([^"]+)"', next_response.get_data(as_text=True))
    assert nonce_match is not None and next_match is not None
    nonce = nonce_match.group(1)
    assert len(nonce) >= 32
    assert nonce != next_match.group(1)

    policy = {
        parts[0]: parts[1:]
        for directive in response.headers["Content-Security-Policy"].split(";")
        if (parts := directive.split())
    }
    for directive in ("style-src", "style-src-elem"):
        assert f"'nonce-{nonce}'" in policy[directive]
        assert "'unsafe-inline'" not in policy[directive]
    assert not any(value.startswith("'nonce-") for value in policy["script-src"])


# @template users/login.html::google_signin
def test_login_hides_google_when_provider_is_disabled(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    """Production login omits Google controls when the live provider is off."""
    _stub_login_page(monkeypatch, owner_setup=False)
    monkeypatch.setattr(CONFIG, "ENV", Environment.PRODUCTION)
    monkeypatch.setattr(CONFIG, "CAPTURE_ERRORS", False)
    monkeypatch.setattr(CONFIG, "GOOGLE_SIGNIN_ENABLED", True)
    monkeypatch.setattr(identity_platform, "google_provider_enabled", lambda: False)

    response = http_client.get("/users/login")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "google-signin-method" not in html
    assert "google-signin-owner" not in html
    assert "accounts.google.com/gsi/client" not in html
    assert response.headers["Content-Security-Policy"] == CSP
    assert 'data-role="show-email-check"' in html

    _stub_login_page(monkeypatch, owner_setup=True)
    owner_response = http_client.get("/users/login")
    owner_html = owner_response.get_data(as_text=True)
    password_setup_class = re.search(
        r'data-role="owner-password-setup"\s+class="([^"]*)"',
        owner_html,
    )

    assert owner_response.status_code == 200
    assert "google-signin-owner" not in owner_html
    assert password_setup_class is not None
    assert "hidden" not in password_setup_class.group(1).split()
    assert 'data-role="back-to-owner-google"' not in owner_html


def test_google_signin_setting_disables_ui_and_callback(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    """The persisted opt-out hides Google and rejects direct callback posts."""
    _stub_login_page(monkeypatch, owner_setup=False)
    monkeypatch.setattr(CONFIG, "ENV", Environment.PRODUCTION)
    monkeypatch.setattr(CONFIG, "GOOGLE_SIGNIN_ENABLED", False)
    monkeypatch.setattr(
        identity_platform,
        "google_provider_enabled",
        lambda: pytest.fail("disabled intent must skip live provider lookup"),
    )

    response = http_client.get("/users/login")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "google-signin-method" not in html
    assert "accounts.google.com/gsi/client" not in html
    assert 'data-role="show-email-check"' in html

    http_client.set_cookie("g_csrf_token", "csrf-token")
    callback = http_client.post(
        "/users/google-signin",
        data={
            "credential": "unused-google-credential",
            "g_csrf_token": "csrf-token",
            "state": "/tasks/index?from=google",
        },
    )
    location = urlsplit(callback.headers["Location"])

    assert callback.status_code == 302
    assert location.path == "/users/login"
    assert parse_qs(location.query) == {"next": ["/tasks/index?from=google"]}


def test_delegated_bootstrap_admin_requires_exact_google_email_and_closes_after_owner_login(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    """Only the exact saved installer can use the temporary Google-only window."""
    login_module = importlib.import_module("lagniappe.web.routes.users.login")
    installer_email = "installer@business.example"
    monkeypatch.setattr(CONFIG, "BOOTSTRAP_ADMIN_EMAIL", installer_email)
    monkeypatch.setattr(CONFIG, "ADMIN_EMAIL", "owner@business.example")
    monkeypatch.setattr(login_module, "_owner_requires_first_login", lambda: True)
    monkeypatch.setattr(login_module, "ensure_owner_starter_setup", lambda _u: None)

    assert login_module._bootstrap_admin_allowed(installer_email.upper())
    assert not login_module._bootstrap_admin_allowed(
        "installer+similar@business.example"
    )

    created: list[dict[str, object]] = []

    class BootstrapUser:
        last_login = None

        def save(self) -> None:
            return None

    fake_user = BootstrapUser()
    monkeypatch.setattr(login_module.database_get, "user", lambda _email: None)
    monkeypatch.setattr(
        login_module,
        "Entities",
        type(
            "BootstrapEntities",
            (),
            {
                "USER": type(
                    "BootstrapUserFactory",
                    (),
                    {
                        "create": staticmethod(
                            lambda data: created.append(dict(data)) or fake_user
                        )
                    },
                ),
                "PUBLIC_GROUP": type(
                    "ClosedPublicGroup",
                    (),
                    {"enabled": staticmethod(lambda: False)},
                ),
            },
        ),
    )

    assert (
        login_module.verify_user(
            installer_email, "Installer", None, allow_bootstrap_admin=False
        )
        is None
    )
    assert created == []
    assert (
        login_module.verify_user(
            installer_email, "Installer", None, allow_bootstrap_admin=True
        )
        is fake_user
    )
    assert created == [
        {
            "email": installer_email,
            "name": "Installer",
            "picture": None,
            "admin": True,
        }
    ]

    created.clear()
    assert (
        login_module.verify_user(
            "wrong@business.example",
            "Wrong Installer",
            None,
            allow_bootstrap_admin=True,
        )
        is None
    )
    monkeypatch.setattr(login_module, "_owner_requires_first_login", lambda: False)
    assert not login_module._bootstrap_admin_allowed(installer_email)
    assert (
        login_module.verify_user(
            installer_email, "Installer", None, allow_bootstrap_admin=True
        )
        is None
    )
    assert created == []

    response = http_client.get("/users/login")
    assert installer_email not in response.get_data(as_text=True)


@pytest.mark.parametrize(
    ("provider_code", "expected_auth_error"),
    [
        ("USER_DISABLED", "google-user-disabled"),
        ("OPERATION_NOT_ALLOWED", None),
    ],
)
def test_google_provider_rejections_return_safely(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
    provider_code: str,
    expected_auth_error: str | None,
):
    """Known provider rejections return to login without a raw error page."""
    _stub_login_page(monkeypatch, owner_setup=False)
    monkeypatch.setattr(CONFIG, "GOOGLE_SIGNIN_ENABLED", True)
    monkeypatch.setattr(
        database_get,
        "user",
        lambda email: {"email": email} if email == CONFIG.ADMIN_EMAIL.lower() else None,
    )
    monkeypatch.setattr(
        identity_platform,
        "verify_google_credential",
        lambda *_args, **_kwargs: {
            "sub": "google-user-1",
            "email": CONFIG.ADMIN_EMAIL,
            "email_verified": True,
        },
    )

    def reject_exchange(*_args, **_kwargs):
        raise identity_platform.IdentityPlatformError(
            "provider rejected credential",
            provider_code=provider_code,
        )

    monkeypatch.setattr(
        identity_platform,
        "exchange_google_credential",
        reject_exchange,
    )
    http_client.set_cookie("g_csrf_token", "csrf-token")

    response = http_client.post(
        "/users/google-signin",
        data={
            "credential": "google-credential",
            "g_csrf_token": "csrf-token",
            "state": "/tasks/index?from=google",
        },
    )
    location = urlsplit(response.headers["Location"])
    query = parse_qs(location.query)

    assert response.status_code == 302
    assert location.path == "/users/login"
    assert query["next"] == ["/tasks/index?from=google"]
    if expected_auth_error:
        assert query["authError"] == [expected_auth_error]
    else:
        assert "authError" not in query
    assert provider_code not in response.headers["Location"]


def test_check_user_status_endpoint_does_not_enumerate_and_routes_first_time_setup(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    """/users/check-user-status avoids account enumeration and routes new users."""
    monkeypatch.setattr(Entities.PUBLIC_GROUP, "enabled", lambda: False)
    records = {
        "first-time@example.test": {"email": "first-time@example.test", "last_login": None},
        "returning@example.test": {
            "email": "returning@example.test",
            "last_login": datetime(2026, 9, 1, tzinfo=UTC),
        },
    }
    monkeypatch.setattr(database_get, "user", lambda email: records.get(email))
    monkeypatch.setattr(
        Entities,
        "USER",
        lambda row: SimpleNamespace(last_login=row.get("last_login")),
    )

    unknown = http_client.get("/users/check-user-status?email=unknown@example.test")
    assert unknown.status_code == 200
    assert unknown.headers["Content-Type"].startswith("application/json")
    assert unknown.get_json() == {"success": True, "next": "signin"}

    first_time = http_client.get("/users/check-user-status?email=first-time@example.test")
    assert first_time.status_code == 200
    assert first_time.get_json() == {"success": True, "next": "first_time_setup"}

    returning = http_client.get("/users/check-user-status?email=returning@example.test")
    assert returning.status_code == 200
    assert returning.get_json() == {"success": True, "next": "signin"}

    missing = http_client.get("/users/check-user-status")
    assert missing.status_code == 400


def test_csrf_failure_is_identified_for_targeted_retry(authenticated_http_client):
    """Flask-WTF CSRF failures emit X-Lagniappe-CSRF: invalid for frontend retry."""
    actor = _fake_user()
    client = authenticated_http_client(actor)

    response = client.post(
        "/users/logout",
        json={},
        headers={
            "X-CSRFToken": "stale-token",
            "X-Lagniappe-Request": "true",
        },
    )

    assert response.status_code == 400
    assert response.headers.get("X-Lagniappe-CSRF") == "invalid"
    assert response.get_data(as_text=True)


def test_login_identity_returns_rate_limit_response(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    """/users/login-identity returns 429 with Retry-After after 20 failed attempts."""
    _stub_login_page(monkeypatch, owner_setup=False)
    monkeypatch.setattr(
        identity_platform,
        "verify_identity_token",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ValueError("invalid token")),
    )

    login_html = http_client.get("/users/login").get_data(as_text=True)
    csrf_token = _extract_login_csrf_token(login_html)
    remote = {"REMOTE_ADDR": f"2001:db8::{uuid4().hex}"}

    limited = None
    for index in range(25):
        response = http_client.post(
            "/users/login-identity",
            json={"authResult": f"invalid-token-{index}"},
            headers={"X-CSRFToken": csrf_token},
            environ_base=remote,
        )
        if response.status_code == 429:
            limited = response
            break
        assert response.status_code == 401

    assert limited is not None
    assert limited.headers.get("Retry-After") is not None
    assert limited.get_json()["success"] is False


@pytest.mark.filterwarnings(
    "ignore:datetime\\.datetime\\.utcnow\\(\\) is deprecated:DeprecationWarning:flask_login"
)
def test_login_sets_hardened_auth_cookies_and_honors_state_redirect(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    """Test login issues Secure/HttpOnly/SameSite=Lax session and remember cookies."""
    _patch_user_key_property(monkeypatch)
    actor = _fake_user(
        email="cookies@example.test",
        urlsafe_key="cookies-user-key",
        page_key="cookies-page-key",
        db={"test_user": True},
    )
    monkeypatch.setattr(
        database_get,
        "user",
        lambda email: actor._db if email == actor.email else None,
    )
    monkeypatch.setattr(Entities, "USER", lambda _row: actor)
    monkeypatch.setattr(login_routes, "record_login", lambda *_args, **_kwargs: None)

    assert actor.email is not None
    response = http_client.get(
        f"/users/login?test_user={quote(actor.email)}",
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["Content-Type"].startswith("text/html")
    assert response.headers["Location"] == "/"

    set_cookies = response.headers.getlist("Set-Cookie")
    session_cookie = next(
        cookie for cookie in set_cookies if cookie.startswith("session=")
    )
    remember_cookie = next(
        cookie for cookie in set_cookies if cookie.startswith("remember_token=")
    )
    for cookie in (session_cookie, remember_cookie):
        assert "Secure" in cookie
        assert "HttpOnly" in cookie
        assert "SameSite=Lax" in cookie

    target = "/tasks/index?from=google"
    state_response = http_client.get(
        f"/users/login?test_user={quote(actor.email)}&state={quote(target, safe='')}",
        follow_redirects=False,
    )
    assert state_response.status_code == 302
    assert state_response.headers["Location"] == target


# ---------------------------------------------------------------------------
# 001e_entity_lifecycle downshift
# ---------------------------------------------------------------------------


def test_safe_html_filter_rejects_untyped_values():
    """render_safe_html accepts SafeHTML and refuses raw strings, Markup, None, Undefined."""
    safe = sanitize_html("<strong>safe</strong>")
    assert render_safe_html(safe) == Markup("<strong>safe</strong>")

    hostile = "<script>secret-value</script>"
    for value in (hostile, Markup(hostile), None, Undefined(name=hostile)):
        with pytest.raises(TypeError) as error:
            render_safe_html(cast(Any, value))
        assert "secret-value" not in str(error.value)


# ---------------------------------------------------------------------------
# 001f_edited_entities & 001j_poll_batching downshifts
# ---------------------------------------------------------------------------


def _poll(client, token: str, subscriptions: list[dict[str, object]]):
    return client.post(
        "/l/poll",
        json={
            "version": 1,
            "client_id": "poll-contract-test",
            "subscriptions": subscriptions,
            "closed_documents": [],
        },
        headers={"X-CSRFToken": token, "X-Lagniappe-Request": "true"},
    )


def test_ingress_poll_detects_completion_within_one_batch(monkeypatch, authenticated_http_client):
    _patch_user_key_property(monkeypatch)
    client = authenticated_http_client(_fake_user())
    token = _csrf_token(client)
    key = "import-key"
    modified = datetime(2026, 7, 16, tzinfo=UTC)
    execution = {"cursor": 1, "total_rows": 2, "status": "queued"}
    monkeypatch.setattr(Entities.INGRESS, "urlsafe_key", property(lambda self: key))
    monkeypatch.setattr(Entities.INGRESS, "allowed", lambda self, action, user: True)
    extra_read = Mock(side_effect=AssertionError("Poll must use the loaded ingress row"))
    monkeypatch.setattr(database_get, "entity", extra_read)
    monkeypatch.setattr(database_get, "entities", extra_read)

    def fetch(*identifiers, **_kwargs):
        if key not in identifiers:
            return []
        ingress = Entities.INGRESS(testing=True)
        ingress.db.update(modified=modified, execution=json.dumps(execution))
        return [ingress]

    monkeypatch.setattr(Entities, "fetch", fetch)
    descriptor = {"id": "import", "type": "ingress", "key": key, "revision": None}
    midway = _poll(client, token, [descriptor]).get_json()["results"][0]
    descriptor["revision"] = midway["revision"]
    execution.update(cursor=2, status="completed")
    finished = _poll(client, token, [descriptor]).get_json()["results"][0]
    assert finished["status"] == "changed"
    assert finished["payload"] == {"refresh": True}
    descriptor["revision"] = finished["revision"]
    assert _poll(client, token, [descriptor]).get_json()["results"][0]["status"] == "unchanged"
    extra_read.assert_not_called()


def test_poll_endpoint_batches_entity_channel_permissions_and_validation_errors(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    """/l/poll handles entity/channel states, unavailable access, and 422 rejections."""
    _patch_user_key_property(monkeypatch)
    owner = _fake_user(
        email="poll-owner@example.test",
        urlsafe_key="poll-owner-key",
        page_key="poll-owner-page",
    )
    blocked = _fake_user(
        email="poll-blocked@example.test",
        urlsafe_key="poll-blocked-key",
        page_key="poll-blocked-page",
        is_admin=False,
        is_owner=False,
    )
    modified = datetime(2026, 9, 19, 12, 0, tzinfo=UTC)
    target_page = SimpleNamespace(
        urlsafe_key="poll-page-key",
        fingerprint="fp-current",
        modified=modified,
        sync_ids={"document": {"id": "poll-page-key:document"}},
        allowed=lambda _action, user=None: getattr(user, "email", None) == owner.email,
    )

    monkeypatch.setattr(database_get, "datastore_key", lambda value: value)
    monkeypatch.setattr(database_get, "urlsafe_key", lambda value: value)
    monkeypatch.setattr(database_get, "entities", lambda _keys: [])
    monkeypatch.setattr(
        database_utility,
        "site_fingerprint_keys",
        lambda paths: {path: f"site-key:{path}" for path in paths},
    )
    monkeypatch.setattr(
        poll_routes,
        "_channel_revisions",
        lambda channels, _user, **_kw: {channel: f"{channel}-rev-1" for channel in channels},
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *identifiers, **_kw: [
            target_page for identifier in identifiers if identifier == target_page.urlsafe_key
        ],
    )

    owner_client = authenticated_http_client(owner)
    owner_token = _csrf_token(owner_client)

    descriptor = {
        "id": "entity-under-test",
        "type": "entity",
        "key": target_page.urlsafe_key,
        "revision": target_page.fingerprint,
    }
    current = _poll(owner_client, owner_token, [descriptor])
    assert current.status_code == 200
    assert current.get_json() == {
        "version": 1,
        "results": [
            {
                "id": "entity-under-test",
                "type": "entity",
                "status": "unchanged",
                "revision": "fp-current",
                "poll_after_ms": 15000,
            }
        ],
    }

    stale = _poll(owner_client, owner_token, [{**descriptor, "revision": "stale"}])
    assert stale.status_code == 200
    assert stale.get_json()["results"][0] == {
        "id": "entity-under-test",
        "type": "entity",
        "status": "changed",
        "revision": "fp-current",
        "poll_after_ms": 15000,
        "payload": {
            "fingerprint": "fp-current",
            "modified": modified.isoformat(),
        },
    }

    channel = _poll(
        owner_client,
        owner_token,
        [{"id": "home-channel", "type": "channel", "channel": "home", "revision": None}],
    ).get_json()["results"][0]
    assert channel["status"] == "changed"
    assert channel["payload"] == {"refresh": True}

    unchanged_channel = _poll(
        owner_client,
        owner_token,
        [
            {
                "id": "home-channel",
                "type": "channel",
                "channel": "home",
                "revision": channel["revision"],
            }
        ],
    ).get_json()["results"][0]
    assert unchanged_channel["status"] == "unchanged"

    # Blocked user sees unavailable.
    blocked_client = authenticated_http_client(blocked)
    blocked_token = _csrf_token(blocked_client)
    inaccessible = _poll(blocked_client, blocked_token, [descriptor])
    assert inaccessible.status_code == 200
    assert inaccessible.get_json()["results"][0]["status"] == "unavailable"

    # Re-authenticate owner for 422 contract rejections.
    owner_client = authenticated_http_client(owner)
    owner_token = _csrf_token(owner_client)

    duplicate = _poll(owner_client, owner_token, [descriptor, descriptor])
    assert duplicate.status_code == 422

    malformed_document = _poll(
        owner_client,
        owner_token,
        [
            {
                "id": "invalid-document",
                "type": "document",
                "key": target_page.urlsafe_key,
                "sync_id": target_page.sync_ids["document"]["id"],
                "generation": None,
                "revision": "not-an-integer",
                "presence_digest": None,
            }
        ],
    )
    assert malformed_document.status_code == 422
    assert malformed_document.get_json() == {
        "error": "Invalid polling request.",
        "code": "invalid_poll_contract",
        "path": "subscriptions[0].revision",
        "reason": "type",
    }

    malformed_revision = _poll(
        owner_client,
        owner_token,
        [{**descriptor, "revision": {"nested": True}}],
    )
    assert malformed_revision.status_code == 422

    retired_notification_channel = _poll(
        owner_client,
        owner_token,
        [
            {
                "id": "notifications",
                "type": "channel",
                "channel": "notifications",
                "revision": None,
            }
        ],
    )
    assert retired_notification_channel.status_code == 422

    oversized = _poll(
        owner_client,
        owner_token,
        [
            {
                "id": f"entity-{index}",
                "type": "entity",
                "key": f"entity-{index}",
                "revision": "same",
            }
            for index in range(65)
        ],
    )
    assert oversized.status_code == 422


def test_poll_preserves_validation_anonymous_redirect_missing_entity_and_stale_session_recovery(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
    http_client,
):
    """/l/poll recovers stale session page keys, validates {}, redirects anonymous, and reports missing entities."""
    _patch_user_key_property(monkeypatch)
    actor = _fake_user(
        email="poll-recover@example.test",
        urlsafe_key="poll-recover-user",
        page_key="poll-recover-canonical-page",
        db={"page": "poll-recover-canonical-page"},
    )
    page_exists = {"present": True}
    target_page = SimpleNamespace(
        urlsafe_key="poll-recover-target",
        fingerprint="fp-1",
        modified=datetime(2026, 9, 19, tzinfo=UTC),
        allowed=lambda _action, user=None: True,
    )

    monkeypatch.setattr(database_get, "datastore_key", lambda value: value)
    monkeypatch.setattr(database_get, "urlsafe_key", lambda value: value)
    monkeypatch.setattr(database_get, "entities", lambda _keys: [])
    monkeypatch.setattr(
        database_utility,
        "site_fingerprint_keys",
        lambda paths: {path: f"site:{path}" for path in paths},
    )
    monkeypatch.setattr(
        poll_routes,
        "_channel_revisions",
        lambda channels, _user, **_kw: {channel: "rev-1" for channel in channels},
    )

    def fake_fetch(*identifiers, **_kw):
        results = []
        for identifier in identifiers:
            if identifier == actor.urlsafe_key:
                results.append(actor)
            elif identifier == target_page.urlsafe_key and page_exists["present"]:
                results.append(target_page)
        return results

    monkeypatch.setattr(Entities, "fetch", fake_fetch)

    client = authenticated_http_client(
        actor,
        session_values={
            CONFIG.LOGIN_USER_KEY: actor.urlsafe_key,
            CONFIG.LOGIN_USER_PAGE_KEY: target_page.urlsafe_key,
        },
    )
    token = _csrf_token(client)
    payload = {
        "version": 1,
        "client_id": "poll-batching-check",
        "closed_documents": [],
        "subscriptions": [
            {
                "id": "page",
                "type": "entity",
                "key": target_page.urlsafe_key,
                "revision": target_page.fingerprint,
            },
            {
                "id": "tasks",
                "type": "channel",
                "channel": "tasks",
                "revision": None,
            },
        ],
    }

    recovered = client.post(
        "/l/poll",
        json=payload,
        headers={"X-CSRFToken": token, "X-Lagniappe-Request": "true"},
    )
    assert recovered.status_code == 200
    with client.session_transaction() as client_session:
        assert client_session[CONFIG.LOGIN_USER_PAGE_KEY] == actor.page.urlsafe_key

    empty = client.post(
        "/l/poll",
        json={},
        headers={"X-CSRFToken": token, "X-Lagniappe-Request": "true"},
    )
    assert empty.status_code == 422

    anon_token = _csrf_token(http_client)
    anonymous = http_client.post(
        "/l/poll",
        json={},
        headers={"X-CSRFToken": anon_token, "X-Lagniappe-Request": "true"},
    )
    assert anonymous.status_code == 302
    assert anonymous.headers["Location"].endswith("/users/login")

    page_exists["present"] = False
    missing = client.post(
        "/l/poll",
        json=payload,
        headers={"X-CSRFToken": token, "X-Lagniappe-Request": "true"},
    )
    assert missing.status_code == 200
    assert missing.get_json()["results"][0]["status"] == "unavailable"


# ---------------------------------------------------------------------------
# 001g_optional_monitoring downshifts (disabled / missing-dsn)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("layout", ["page", "login"])
@pytest.mark.parametrize("monitoring", ["disabled", "missing-dsn"])
def test_optional_monitoring_disabled_and_missing_dsn_omit_sentry_script(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
    layout: str,
    monitoring: str,
):
    """Disabled or DSN-less monitoring emits no /sentry.js tag or Sentry CSP origin."""
    monkeypatch.setattr(CONFIG, "ENV", Environment.PRODUCTION)
    monkeypatch.setattr(CONFIG, "CAPTURE_ERRORS", monitoring != "disabled")
    monkeypatch.setattr(
        CONFIG,
        "SENTRY_JS_DSN",
        "" if monitoring == "missing-dsn" else "https://public@errors.example.test/1",
    )
    monkeypatch.setattr(CONFIG, "GOOGLE_SIGNIN_ENABLED", False)

    if layout == "login":
        _stub_login_page(monkeypatch, owner_setup=False)
        response = http_client.get("/users/login")
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert "/sentry.js" not in html
        assert "sentry" not in response.headers.get("Content-Security-Policy", "").lower()
        assert "Sign in with email" in html
        return

    fake_user = _fake_user()
    fake_page = SimpleNamespace(
        urlsafe_key="monitoring-page-key",
        key="monitoring-page-key",
        fingerprint="fp-1",
        hash="page-hash-1",
        name="Monitoring Probe Page",
        description="",
        modified=SimpleNamespace(isoformat=lambda: "2026-11-24T00:00:00+00:00"),
        readonly=False,
        image=None,
        user=None,
        form=None,
        has_notes=False,
        properties=SimpleNamespace(
            filters=SimpleNamespace(preload=[]),
            categories=SimpleNamespace(column_value=[]),
            form=SimpleNamespace(column_value=None),
        ),
        categories=[],
        model=SimpleNamespace(name="Samples"),
        is_public=False,
        public_id=None,
        db={},
        sync_ids={"document": {"id": "page-hash-1:document", "fingerprint": None}},
        allowed=lambda _action, **_kw: True,
        get_asset=lambda _name: None,
    )
    from lagniappe.web import deferred_autofill
    from lagniappe.web.start import jinja as web_jinja

    _patch_user_key_property(monkeypatch)
    fake_user.properties.starred._keys = []  # type: ignore[attr-defined]
    fake_page.autofill_revision = "rev-1"
    fake_page.deferred_job = None
    monkeypatch.setattr(Resource, "allowed", lambda *_a, **_k: False)
    monkeypatch.setattr(web_jinja.cache, "get_owner_projection", lambda: {})
    monkeypatch.setattr(deferred_autofill, "active_lock", lambda _entity: None)
    monkeypatch.setattr(deferred_autofill.DeferredJobs, "statuses", lambda *_a, **_k: {})
    with app.test_request_context("/pages/monitoring-page-key"):
        g._login_user = fake_user
        html = render_template(
            "pages/page.html",
            page=fake_page,
            focus_task=None,
            public_context=None,
        )
    assert "/sentry.js" not in html
    assert 'aria-label="Page actions"' in html


# ---------------------------------------------------------------------------
# 010d_document_poll downshifts (all 2 defs / 8 cases)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("entity_type", [Page, Project], ids=["page", "project"])
@pytest.mark.parametrize("legacy_html", [False, True], ids=["ydoc", "legacy-html"])
def test_document_poll_loads_storage_only_on_cache_miss(
    monkeypatch: pytest.MonkeyPatch,
    entity_type: type[Page] | type[Project],
    legacy_html: bool,
):
    """Cold document polls seed once from Storage; warm polls stay in cache until evicted."""
    store = _InMemoryDocumentRedis()
    cache_shim = SimpleNamespace(
        redis=store,
        pipeline=store.pipeline,
        hmget=store.hmget,
    )
    monkeypatch.setattr(documents, "cache", cache_shim)

    identity = f"test-poll-{uuid4().hex}"
    sync_id = f"{identity}:document"
    client_id = f"{identity}:client"
    viewer = SimpleNamespace(details={"hash": identity, "name": "Poll viewer"})
    monkeypatch.setattr(poll_routes, "authenticated_user", lambda: viewer)

    stored_assets: dict[str, dict[str, str]] = {
        "document": {"type": "html", "path": "saved.html", "fingerprint": "saved"},
    }
    if not legacy_html:
        stored_assets["snapshot"] = {"type": "ydoc", "path": "saved.ydoc"}
    get_text = Mock(
        return_value="<p>Saved legacy document</p>" if legacy_html else "saved-ydoc"
    )
    monkeypatch.setattr(storage_assets, "get_text", get_text)

    def fresh_entity():
        entity = entity_type(testing=True)
        entity.db.update(hash=identity, assets=json.dumps(stored_assets))
        entity.modified = datetime(2026, 9, 19, tzinfo=UTC)
        entity.allowed = Mock(return_value=True)
        return entity

    descriptor = {
        "id": f"document:{sync_id}",
        "type": "document",
        "sync_id": sync_id,
        "generation": None,
        "revision": 0,
        "presence_digest": None,
    }
    document_key = documents.Sync.DOCUMENTS.key(sync_id)
    presence_key = documents.Sync.PRESENCE.key(sync_id)
    try:
        cold = poll_routes._document_result(descriptor, fresh_entity(), client_id)
        assert cold["status"] == "changed"
        snapshot = cold["payload"]
        assert snapshot["mode"] == "snapshot"
        assert snapshot["ydoc"] == (None if legacy_html else "saved-ydoc")
        assert snapshot["markup"] == (
            "<p>Saved legacy document</p>" if legacy_html else None
        )
        get_text.assert_called_once_with(
            "saved.html" if legacy_html else "saved.ydoc",
            "private",
        )

        descriptor.update(
            {
                key: snapshot[key]
                for key in ("generation", "revision", "presence_digest")
            }
        )
        get_text.reset_mock()
        for _ in range(3):
            entity = fresh_entity()
            warm = poll_routes._document_result(descriptor, entity, client_id)
            assert warm == {
                "id": descriptor["id"],
                "type": "document",
                "status": "unchanged",
                "revision": 0,
                "poll_after_ms": 2_000,
            }
            entity.allowed.assert_called_once_with(Action.VIEW, user=viewer)
        get_text.assert_not_called()

        store.delete(document_key)
        recovered = poll_routes._document_result(descriptor, fresh_entity(), client_id)
        assert recovered["status"] == "changed"
        assert recovered["payload"]["generation"] != snapshot["generation"]
        assert recovered["payload"]["mode"] == "snapshot"
        assert recovered["payload"]["ydoc"] == snapshot["ydoc"]
        assert recovered["payload"]["markup"] == snapshot["markup"]
        get_text.assert_called_once_with(
            "saved.html" if legacy_html else "saved.ydoc",
            "private",
        )
    finally:
        documents.close_presence(client_id, [sync_id])
        store.delete(document_key, presence_key)


@pytest.mark.parametrize(
    "unavailable",
    ["missing", "forbidden", "wrong-document", "no-document"],
)
def test_document_poll_rejects_unavailable_documents_before_loading_state(
    monkeypatch: pytest.MonkeyPatch,
    unavailable: str,
):
    """Unavailable documents never touch Redis or load durable document storage."""
    viewer = SimpleNamespace(details={"hash": "viewer"})
    monkeypatch.setattr(poll_routes, "authenticated_user", lambda: viewer)
    read_cache = Mock(
        side_effect=AssertionError("Unavailable documents must not read Redis.")
    )
    monkeypatch.setattr(poll_routes.cache, "poll_document", read_cache)
    load_seed = Mock(
        side_effect=AssertionError("Unavailable documents must not load Storage.")
    )
    entity = SimpleNamespace(
        allowed=Mock(return_value=unavailable != "forbidden"),
        state=load_seed,
        sync_ids={}
        if unavailable == "no-document"
        else {
            "document": {
                "id": "other:document"
                if unavailable == "wrong-document"
                else "page:document"
            }
        },
    )
    descriptor = {
        "id": "document:page",
        "type": "document",
        "sync_id": "page:document",
        "generation": None,
        "revision": 0,
        "presence_digest": None,
    }

    result = poll_routes._document_result(
        descriptor,
        None if unavailable == "missing" else entity,
        "client",
    )

    assert result == {
        "id": "document:page",
        "type": "document",
        "status": "unavailable",
        "poll_after_ms": 2_000,
    }
    if unavailable != "missing":
        entity.allowed.assert_called_once_with(Action.VIEW, user=viewer)
    read_cache.assert_not_called()
    load_seed.assert_not_called()
