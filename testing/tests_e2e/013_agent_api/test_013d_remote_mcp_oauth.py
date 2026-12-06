"""Browser E2E contracts for Remote MCP OAuth loopback consent and connection revocation."""

import base64
from copy import deepcopy
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import threading
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest

from config.remote_mcp import (
    CLIENT_ID,
    REDIRECT_URI,
)
from lagniappe import CONFIG
from lagniappe.core.tools.ai import external_api
from lagniappe.core.tools.auth import remote_mcp as auth
from lagniappe.core.tools import cache as cache_store
from lagniappe.core.tools.cache import rate_limit as rate_limiter


pytestmark = pytest.mark.e2e
ISSUER = "https://lagniappe.test"
VERIFIER = "v" * 43


class Actor:
    email = "pilot@example.com"
    name = "Pilot"
    hash = "abcdefghijkl"
    key = "oauth-pilot-user"
    urlsafe_key = "oauth-pilot-user"
    is_authenticated = True
    is_active = True
    is_public = False
    is_demo_guest = False

    def __init__(self, db=None):
        self.db = db if db is not None else {"timezone": "UTC"}
        self.page = SimpleNamespace(urlsafe_key="pilot-personal-page")

    def get_id(self):
        return self.urlsafe_key


@pytest.fixture
def pilot(monkeypatch):
    from lagniappe.web import app

    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "APP_URL", ISSUER)
    monkeypatch.setattr(CONFIG, "CUSTOM_DOMAIN", "")
    monkeypatch.setattr(CONFIG, "MCP_RESOURCE", "https://pilot.run.app/mcp")
    monkeypatch.setattr(
        CONFIG,
        "MCP_SERVICE_ACCOUNT",
        "lagniappe-mcp@pilot-project.iam.gserviceaccount.com",
    )
    config = {**auth.settings(), "client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI}
    monkeypatch.setattr(auth.Entities, "USER", Actor)
    actor, rows = Actor(), {}
    monkeypatch.setattr(
        auth.Entities,
        "fetch_one",
        lambda key, **kwargs: actor if key == actor.key else None,
    )
    monkeypatch.setattr(app.login_manager, "_user_callback", lambda _: actor)
    monkeypatch.setattr(auth, "client_metadata", lambda client_id: {})

    def atomic(operation):
        staged = deepcopy(rows)
        result = operation(
            SimpleNamespace(
                get=lambda key: deepcopy(staged.get(key)),
                put=lambda key, value: staged.__setitem__(key, deepcopy(dict(value))),
            )
        )
        rows.clear()
        rows.update(staged)
        return result

    monkeypatch.setattr(auth.store, "atomic", atomic)
    monkeypatch.setattr(auth.store, "read", lambda key: deepcopy(rows.get(key)))
    monkeypatch.setattr(
        auth.store,
        "read_many",
        lambda names: {name: deepcopy(rows[name]) for name in names if name in rows},
    )
    monkeypatch.setattr(
        auth.store,
        "read_grant_and_user",
        lambda name, key: (deepcopy(rows.get(name)), key),
    )
    monkeypatch.setattr(
        external_api,
        "personal_page_reference",
        lambda _: {
            "kind": "page",
            "hash": "hash:abcdefghijkl",
            "name": "Personal",
            "url": "/pages/personal",
            "can_view": True,
            "can_edit": True,
        },
    )
    parameters = {
        "client_id": config["client_id"],
        "redirect_uri": config["redirect_uri"],
        "resource": config["resource"],
        "response_type": "code",
        "state": "state-not-in-login-url",
        "code_challenge_method": "S256",
        "code_challenge": base64.urlsafe_b64encode(
            hashlib.sha256(VERIFIER.encode()).digest()
        )
        .decode()
        .rstrip("="),
    }
    client = app.test_client()
    address = uuid4().hex[:24]
    client_ip = "2001:db8:" + ":".join(
        address[offset : offset + 4] for offset in range(0, 24, 4)
    )
    client.environ_base["REMOTE_ADDR"] = client_ip
    limiter_keys = {
        scope: cache_store.Keys.RATE_LIMIT.value.format(
            scope, hashlib.sha256(identifier.encode()).hexdigest()[:16]
        )
        for scope, identifier in (
            ("remote-mcp-oauth", client_ip),
            ("remote-mcp-envelope", client_ip),
            ("agent-api-general", f"{actor.urlsafe_key}:{client_ip}"),
            ("google-signin", client_ip),
        )
    }
    try:
        yield SimpleNamespace(
            config=config,
            actor=actor,
            rows=rows,
            parameters=parameters,
            client=client,
            limiter_keys=limiter_keys,
        )
    finally:
        rate_limiter.cache.redis.delete(*limiter_keys.values())


def _login(pilot):
    with pilot.client.session_transaction(base_url=ISSUER) as session:
        session["_user_id"] = pilot.actor.get_id()
        session["_fresh"] = True


def _open(pilot, method, path, **kwargs):
    if method == "POST" and path in {"/oauth/authorize", "/oauth/connection"}:
        kwargs["headers"] = {"Referer": ISSUER + path, **kwargs.get("headers", {})}
    return pilot.client.open(path, method=method, base_url=ISSUER, **kwargs)


def _consent_page(pilot):
    result = _open(pilot, "GET", "/oauth/authorize", query_string=pilot.parameters)
    assert result.status_code == 303 and result.location == "/oauth/authorize"
    page = _open(pilot, "GET", "/oauth/authorize")
    return _consent_fields(page)


def _consent_fields(page):
    return {
        name: re.search(r'name="' + name + r'" value="([^"]+)"', page.text).group(1)
        for name in ("csrf_token", "pending", "user_id")
    }


@pytest.fixture
def codex_loopback():
    callbacks = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            target = urlsplit(self.path)
            if target.path != "/callback":
                self.send_error(404)
                return
            callbacks.append(parse_qs(target.query))
            body = b"Codex callback received"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/callback", callbacks
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


@pytest.mark.parametrize("decision", ["allow", "deny"])
def test_codex_native_consent_reaches_loopback_and_shows_submit_progress(
    pilot, browser, codex_loopback, decision
):
    from playwright.sync_api import expect
    from config.remote_mcp import CODEX_CLIENT_ID

    callback_url, callbacks = codex_loopback
    pilot.parameters.update(client_id=CODEX_CLIENT_ID, redirect_uri=callback_url)
    _login(pilot)
    _consent_page(pilot)
    decisions, progress, browser_errors = [], [], []
    before = deepcopy(pilot.rows)
    with browser.new_context(service_workers="block") as context:
        page = context.new_page()
        page.on(
            "console",
            lambda message: (
                browser_errors.append(message.text) if message.type == "error" else None
            ),
        )
        page.on("requestfailed", lambda request: browser_errors.append(request.failure))
        page.expose_function(
            "recordConsentProgress", lambda value: progress.append(value)
        )

        def serve_application(route):
            request = route.request
            parsed = urlsplit(request.url)
            if request.method == "POST" and parsed.path == "/oauth/authorize":
                decisions.append(parse_qs(request.post_data)["decision"])
            kwargs = {}
            if request.post_data is not None:
                kwargs.update(
                    data=request.post_data,
                    content_type=request.headers.get("content-type"),
                )
            response = _open(
                pilot,
                request.method,
                parsed.path + ("?" + parsed.query if parsed.query else ""),
                **kwargs,
            )
            try:
                route.fulfill(
                    status=response.status_code,
                    headers=dict(response.headers),
                    body=response.data,
                )
            finally:
                response.close()

        context.route(ISSUER + "/**", serve_application)
        page.goto(ISSUER + "/oauth/authorize")
        # The extra observer runs after the product's submit handler and
        # records visible DOM state before the native navigation replaces it.
        page.evaluate("""() => document.addEventListener('submit', () => {
            const button = document.querySelector('button[aria-busy="true"]');
            const icon = button.querySelector('[data-role="icon"]');
            window.recordConsentProgress({busy: button.getAttribute('aria-busy'),
                visible: icon.getBoundingClientRect().width > 0,
                icon: icon.textContent});
        })""")
        page.get_by_role(
            "button", name="Allow" if decision == "allow" else "Cancel", exact=True
        ).click()
        expect(page, str(browser_errors)).to_have_url(
            re.compile("^" + re.escape(callback_url) + r"\?")
        )
        expect(page.locator("body")).to_have_text("Codex callback received")
        assert decisions == [[decision]]
        assert len(progress) == 1 and progress[0]["busy"] == "true"
        assert progress[0]["visible"] and progress[0]["icon"]
        assert len(callbacks) == 1 and callbacks[0]["iss"] == [ISSUER]
        assert callbacks[0]["state"] == [pilot.parameters["state"]]
        if decision == "allow":
            assert len(callbacks[0]["code"]) == 1
        else:
            assert callbacks[0]["error"] == ["access_denied"]
            assert "code" not in callbacks[0]
            assert pilot.rows.keys() == before.keys()


def test_remote_mcp_oauth_connection_management_and_revocation_browser(pilot, browser):
    from playwright.sync_api import expect
    from config.remote_mcp import CODEX_CLIENT_ID

    _login(pilot)

    def _mint_tokens(client_id, redirect_uri):
        pilot.parameters.update(client_id=client_id, redirect_uri=redirect_uri)
        form = _consent_page(pilot)
        allowed = _open(
            pilot, "POST", "/oauth/authorize", data={**form, "decision": "allow"}
        )
        assert allowed.status_code == 303
        code = parse_qs(urlsplit(allowed.location).query)["code"][0]
        token_response = _open(
            pilot,
            "POST",
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "resource": pilot.config["resource"],
                "redirect_uri": redirect_uri,
                "code": code,
                "code_verifier": VERIFIER,
            },
        )
        assert token_response.status_code == 200, token_response.text
        return (
            token_response.json["access_token"],
            token_response.json["refresh_token"],
        )

    chatgpt_access, chatgpt_refresh = _mint_tokens(
        pilot.config["client_id"], pilot.config["redirect_uri"]
    )
    codex_access, codex_refresh = _mint_tokens(
        CODEX_CLIENT_ID, "http://127.0.0.1:54321/callback"
    )
    assert auth.authenticate_access(chatgpt_access)[0] is pilot.actor
    assert auth.authenticate_access(codex_access)[0] is pilot.actor

    revocations, browser_errors = [], []
    with browser.new_context(service_workers="block") as context:
        page = context.new_page()
        page.on(
            "console",
            lambda message: (
                browser_errors.append(message.text) if message.type == "error" else None
            ),
        )
        ignored_page_errors = {
            "Transition was skipped",
            "Transition was aborted because of invalid state. ViewTransition opt-in disabled",
        }
        page.on(
            "pageerror",
            lambda error: (
                None
                if str(error) in ignored_page_errors
                else browser_errors.append(str(error))
            ),
        )
        page.on("requestfailed", lambda request: browser_errors.append(request.failure))

        def serve_application(route):
            request = route.request
            parsed = urlsplit(request.url)
            if request.method == "POST" and parsed.path == "/oauth/connection":
                revocations.append(parse_qs(request.post_data).get("client_id"))
            kwargs = {}
            if request.post_data is not None:
                kwargs.update(
                    data=request.post_data,
                    content_type=request.headers.get("content-type"),
                )
            response = _open(
                pilot,
                request.method,
                parsed.path + ("?" + parsed.query if parsed.query else ""),
                **kwargs,
            )
            try:
                route.fulfill(
                    status=response.status_code,
                    headers=dict(response.headers),
                    body=response.data,
                )
            finally:
                response.close()

        context.route(ISSUER + "/**", serve_application)
        page.goto(ISSUER + "/oauth/connection")

        expect(
            page.get_by_role("heading", name="AI connections", exact=True)
        ).to_be_visible()
        expect(page.locator("body")).to_contain_text(pilot.actor.email)
        expect(page.locator("body")).to_contain_text("ChatGPT is connected.")
        expect(page.locator("body")).to_contain_text("Codex is connected.")
        revoke_codex = page.get_by_role(
            "button", name="Revoke Codex access", exact=True
        )
        revoke_chatgpt = page.get_by_role(
            "button", name="Revoke ChatGPT access", exact=True
        )
        expect(revoke_codex).to_be_visible()
        expect(revoke_chatgpt).to_be_visible()
        expect(
            page.get_by_role("link", name="Return to Lagniappe", exact=True)
        ).to_be_visible()

        # Revoke Codex in the browser UI; ChatGPT stays active.
        with page.expect_navigation():
            revoke_codex.click()
        expect(page.locator("body")).to_contain_text("Codex is not connected.")
        expect(revoke_codex).to_have_count(0)
        expect(page.locator("body")).to_contain_text("ChatGPT is connected.")
        expect(revoke_chatgpt).to_be_visible()

        # Reload with a fresh GET to confirm persisted revoked state.
        page.goto(ISSUER + "/oauth/connection")
        expect(page.locator("body")).to_contain_text("Codex is not connected.")
        expect(revoke_codex).to_have_count(0)
        expect(revoke_chatgpt).to_be_visible()

        with pytest.raises(auth.OAuthError):
            auth.authenticate_access(codex_access)
        codex_refresh_rejected = _open(
            pilot,
            "POST",
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": CODEX_CLIENT_ID,
                "resource": pilot.config["resource"],
                "refresh_token": codex_refresh,
            },
        )
        assert codex_refresh_rejected.status_code == 400
        assert codex_refresh_rejected.json == {"error": "invalid_grant"}
        assert auth.authenticate_access(chatgpt_access)[0] is pilot.actor

        # Revoke ChatGPT as well and verify reload + token/refresh rejection.
        with page.expect_navigation():
            revoke_chatgpt.click()
        expect(page.locator("body")).to_contain_text("ChatGPT is not connected.")
        expect(revoke_chatgpt).to_have_count(0)

        page.goto(ISSUER + "/oauth/connection")
        expect(page.locator("body")).to_contain_text("ChatGPT is not connected.")
        expect(page.locator("body")).to_contain_text("Codex is not connected.")
        expect(revoke_chatgpt).to_have_count(0)
        expect(revoke_codex).to_have_count(0)

        with pytest.raises(auth.OAuthError):
            auth.authenticate_access(chatgpt_access)
        chatgpt_refresh_rejected = _open(
            pilot,
            "POST",
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": pilot.config["client_id"],
                "resource": pilot.config["resource"],
                "refresh_token": chatgpt_refresh,
            },
        )
        assert chatgpt_refresh_rejected.status_code == 400
        assert chatgpt_refresh_rejected.json == {"error": "invalid_grant"}
        assert revocations == [[CODEX_CLIENT_ID], [pilot.config["client_id"]]]
        assert browser_errors == []
