"""Direct contracts for web startup, CSRF, authentication, and headers."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
import io
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from flask import Flask, session
from werkzeug.test import EnvironBuilder

from lagniappe import CONFIG
from lagniappe.core.definitions.asset import FileAsset
from lagniappe.core.entities import Entities
from lagniappe.core.tools.files.constants import ARTIFACT_MIMETYPE
from lagniappe.core.tools.ai import external_api
from lagniappe.core.tools.auth import agent_api as agent_auth
from lagniappe.web import CSP, app, configure_flask_security
from lagniappe.web import auth as web_auth
from lagniappe.web.routes.api import main as agent_routes
from lagniappe.web.routes.assets import main as asset_routes
from lagniappe.web.start import blueprints as blueprint_start
from lagniappe.web.start import login as login_start
from testing.utility.test_entities import TestEntities


pytestmark = pytest.mark.http


class Sentinel:
    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return f"Sentinel({self.name!r})"


class RecorderApp:
    def __init__(self, bindings, *, expose_google_endpoint=True):
        self.bindings = bindings
        self.expose_google_endpoint = expose_google_endpoint
        self.registrations = []
        self.view_functions = {}

    def register_blueprint(self, blueprint, **options):
        self.registrations.append((blueprint, options.get("url_prefix")))
        if blueprint is self.bindings["oauth"]:
            for name in ("oauth.token", "oauth.revoke"):
                self.view_functions[name] = self.bindings[name]
        if blueprint is self.bindings["users"] and self.expose_google_endpoint:
            self.view_functions["users.login_google"] = self.bindings[
                "users.login_google"
            ]


class RecorderCSRF:
    def __init__(self):
        self.exemptions = []

    def exempt(self, target):
        self.exemptions.append(target)
        return target


def _wiring_recorders(*, expose_google_endpoint=True):
    bindings = {
        registration.binding: Sentinel(registration.binding)
        for registration in blueprint_start.BLUEPRINT_REGISTRATIONS
    }
    bindings["users.login_google"] = Sentinel("users.login_google")
    bindings["oauth.token"] = Sentinel("oauth.token")
    bindings["oauth.revoke"] = Sentinel("oauth.revoke")
    app_recorder = RecorderApp(
        bindings,
        expose_google_endpoint=expose_google_endpoint,
    )
    return app_recorder, RecorderCSRF(), bindings


def _open_request(
    method,
    path,
    *,
    headers=None,
    json=None,
    data=None,
    cookies=(),
    session_values=None,
):
    client = app.test_client()
    for name, value in cookies:
        client.set_cookie(name, value)
    if session_values:
        with client.session_transaction() as client_session:
            client_session.update(session_values)
    return client.open(
        path,
        method=method,
        headers=headers,
        json=json,
        data=data,
    )


@pytest.mark.parametrize(
    ("analytics", "ai_observability", "analytics_enabled"),
    (
        (False, False, False),
        (True, False, True),
        (False, True, True),
    ),
)
def test_blueprint_registration_and_csrf_exemption_policy(
    analytics,
    ai_observability,
    analytics_enabled,
):
    app_recorder, csrf_recorder, bindings = _wiring_recorders()
    runtime_config = SimpleNamespace(
        ANALYTICS=analytics,
        AI_OBSERVABILITY=ai_observability,
    )

    blueprint_start.initialize(
        app_recorder,
        csrf_recorder,
        binding_factory=lambda config: bindings,
        runtime_config=runtime_config,
    )

    expected_registrations = [
        (bindings[registration.binding], registration.url_prefix)
        for registration in blueprint_start.BLUEPRINT_REGISTRATIONS
        if registration.binding != "analytics" or analytics_enabled
    ]
    assert app_recorder.registrations == expected_registrations
    assert len({target for target, _prefix in app_recorder.registrations}) == len(
        app_recorder.registrations
    )

    assert [
        (exemption.target_kind, exemption.target, exemption.rationale)
        for exemption in blueprint_start.CSRF_EXEMPTIONS
    ] == [
        ("view", "oauth.token", "Public OAuth code/PKCE or refresh-token proof; browser sessions are not authentication"),
        ("view", "oauth.revoke", "Opaque OAuth token possession; browser sessions are not authentication"),
        (
            "blueprint",
            "process",
            "Google OIDC service-account validation",
        ),
        (
            "blueprint",
            "testing",
            "Hosted-E2E OIDC and run-bound session gate",
        ),
        ("blueprint", "webhooks", "Provider signature verification"),
        (
            "blueprint",
            "api_family",
            "Bearer-only external API authentication",
        ),
        (
            "blueprint",
            "api",
            "Bearer-only external API authentication",
        ),
        (
            "view",
            "users.login_google",
            "Google double-submit cookie/body token",
        ),
    ]
    assert csrf_recorder.exemptions == [
        bindings[exemption.target] for exemption in blueprint_start.CSRF_EXEMPTIONS
    ]
    assert bindings["users"] not in csrf_recorder.exemptions
    assert bindings["analytics"] not in csrf_recorder.exemptions


def test_blueprint_policy_rejects_invalid_bindings_and_exemptions():
    runtime_config = SimpleNamespace(ANALYTICS=False, AI_OBSERVABILITY=False)

    app_recorder, csrf_recorder, bindings = _wiring_recorders()
    del bindings["home"]
    with pytest.raises(RuntimeError, match="Missing blueprint binding: home"):
        blueprint_start.apply_blueprint_policy(
            app_recorder,
            csrf_recorder,
            bindings,
            runtime_config,
        )

    app_recorder, csrf_recorder, bindings = _wiring_recorders()
    duplicate_registration = (
        *blueprint_start.BLUEPRINT_REGISTRATIONS,
        blueprint_start.BLUEPRINT_REGISTRATIONS[0],
    )
    with pytest.raises(ValueError, match="Duplicate blueprint registration target"):
        blueprint_start.apply_blueprint_policy(
            app_recorder,
            csrf_recorder,
            bindings,
            runtime_config,
            registrations=duplicate_registration,
        )

    duplicate_exemption = (
        *blueprint_start.CSRF_EXEMPTIONS,
        blueprint_start.CSRF_EXEMPTIONS[0],
    )
    with pytest.raises(ValueError, match="Duplicate CSRF exemption target"):
        blueprint_start.apply_blueprint_policy(
            app_recorder,
            csrf_recorder,
            bindings,
            runtime_config,
            exemptions=duplicate_exemption,
        )

    missing_rationale = (
        replace(blueprint_start.CSRF_EXEMPTIONS[0], rationale=" "),
        *blueprint_start.CSRF_EXEMPTIONS[1:],
    )
    with pytest.raises(ValueError, match="CSRF exemption requires a rationale"):
        blueprint_start.apply_blueprint_policy(
            app_recorder,
            csrf_recorder,
            bindings,
            runtime_config,
            exemptions=missing_rationale,
        )

    app_recorder, csrf_recorder, bindings = _wiring_recorders(
        expose_google_endpoint=False
    )
    with pytest.raises(RuntimeError, match="view endpoint is unavailable"):
        blueprint_start.apply_blueprint_policy(
            app_recorder,
            csrf_recorder,
            bindings,
            runtime_config,
        )


def test_csrf_exempt_surfaces_reach_replacement_authentication_gates(
    monkeypatch,
):
    monkeypatch.setattr(CONFIG, "HOSTED_E2E", False, raising=False)
    monkeypatch.setattr(CONFIG, "AI_EMAIL_CONFIG", None)
    monkeypatch.setattr(CONFIG, "GOOGLE_SIGNIN_ENABLED", True)
    route_owned_responses = (
        ("/process/jobs", 401, "Unauthorized"),
        ("/testing/session", 404, None),
        ("/webhooks/resend/ai-email", 404, None),
        ("/api", 405, None),
        ("/api/v1/plans", 401, None),
    )
    for path, expected_status, expected_text in route_owned_responses:
        response = _open_request("POST", path, json={})
        assert response.status_code == expected_status
        assert response.headers.get("X-Lagniappe-CSRF") is None
        if expected_text is not None:
            assert response.get_data(as_text=True) == expected_text

    family_response = _open_request("POST", "/api", json={})
    assert family_response.json["error"]["code"] == "method_not_allowed"
    assert family_response.headers["X-Request-ID"] == family_response.json["request_id"]

    logout_response = _open_request("POST", "/users/logout", json={})
    assert logout_response.status_code == 400
    assert logout_response.headers["X-Lagniappe-CSRF"] == "invalid"

    google_response = _open_request(
        "POST",
        "/users/google-signin",
        data={"g_csrf_token": "google-token"},
        cookies=(("g_csrf_token", "google-token"),),
    )
    assert google_response.status_code == 400
    assert "No credential provided" in google_response.get_data(as_text=True)
    assert google_response.headers.get("X-Lagniappe-CSRF") is None


@pytest.mark.parametrize(("reason", "status"), [("active", 503), ("terminal", 204)])
def test_resend_webhook_retries_only_unfinished_duplicates(monkeypatch, reason, status):
    from svix.webhooks import Webhook

    from lagniappe.core.tools.database import ai_email as email_database
    from lagniappe.core.tools.email import ai as ai_email

    secret = "whsec_dGVzdC1zZWNyZXQ="
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(
        CONFIG,
        "AI_EMAIL_CONFIG",
        {
            "enabled": True,
            "resend": {
                "webhookSecret": secret,
                "inboundApiKey": "re_test_inbound",
                "sendingApiKey": "re_test_send",
            },
        },
    )
    monkeypatch.setattr(
        email_database,
        "claim_ai_email_event",
        lambda *_args: {"claimed": False, "reason": reason},
    )
    monkeypatch.setattr(
        ai_email,
        "ResendAIEmailClient",
        lambda *_args: pytest.fail("A duplicate must not retrieve the email again"),
    )
    body = '{"type":"email.received","data":{"email_id":"email-1"}}'
    now = datetime.now(UTC)
    response = _open_request(
        "POST",
        "/webhooks/resend/ai-email",
        data=body,
        headers={
            "svix-id": "event-1",
            "svix-timestamp": str(int(now.timestamp())),
            "svix-signature": Webhook(secret).sign("event-1", now, body),
        },
    )
    assert response.status_code == status
    assert response.data == b""


def test_resend_email_automation_reply_retry_reuses_completed_report(monkeypatch):
    from copy import deepcopy
    from google.cloud.datastore import Entity as DatastoreEntity, Key
    from svix.webhooks import Webhook

    from lagniappe.core.definitions import AI
    from lagniappe.core.entities import Entities
    from lagniappe.core.entities.automation import Automation
    from lagniappe.core.properties.automation import normalize_inputs
    from lagniappe.core.tools.automations import runner as automation_runner
    from lagniappe.core.tools.automations import targets as automation_targets
    from lagniappe.core.tools.cache import rate_limit
    from lagniappe.core.tools.database import ai_email as email_database
    from lagniappe.core.tools.database import get as database_get
    from lagniappe.core.tools.database import utility as database_utility
    from lagniappe.core.tools.email import ai as ai_email

    secret = "whsec_dGVzdC1zZWNyZXQ="
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(
        CONFIG,
        "AI_EMAIL_CONFIG",
        {
            "provider": "resend",
            "enabled": True,
            "domain": "inbound.example.com",
            "resend": {
                "webhookSecret": secret,
                "inboundApiKey": "re_test_inbound",
                "sendingApiKey": "re_test_send",
                "senderEmail": "noreply@inbound.example.com",
                "senderName": "Lagniappe",
                "domainId": "d1",
                "webhookId": "w1",
            },
        },
    )

    claims = {}
    reports = {}
    starts = []
    replies = []

    class ClaimStore:
        def key(self, kind, name, parent=None):
            return kind, name, parent

        def transaction(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get(self, key, transaction=None):
            return claims.get(key)

        def put(self, record):
            claims[record.key] = record

    class ClaimEntity(dict):
        def __init__(self, key, exclude_from_indexes=()):
            super().__init__()
            self.key = key
            self.exclude_from_indexes = set(exclude_from_indexes)

    monkeypatch.setattr(email_database, "Entity", ClaimEntity)
    monkeypatch.setattr(email_database.DATA, "_datastore_client", ClaimStore())
    monkeypatch.setattr(
        rate_limit, "check_limit", lambda *_args: {"allowed": True, "retry_after": 0}
    )

    user_row = DatastoreEntity(Key("users", 101, project="test-project"))
    user_row.update(
        {"type": "user", "hash": "email-auto-user", "active": True, "email": "alice@example.com"}
    )
    user = Entities.USER(user_row)
    monkeypatch.setattr(type(user), "access", lambda self, level: level in {AI.ASK, AI.CREATE})

    auto_row = DatastoreEntity(Key("automations", 202, project="test-project"))
    auto_row.update({"type": "automation", "hash": "digest-auto"})
    automation = Automation(auto_row)
    automation.name = "Digest"
    automation.user = user
    automation.trigger = "manual"
    automation.inputs = normalize_inputs([])
    automation.execution_mode = "answer_only"
    automation.enabled = True
    monkeypatch.setattr(Automation, "allowed", lambda self, action, user=None: True)
    monkeypatch.setattr(database_get, "user", lambda _email: user.key)
    monkeypatch.setattr(
        automation_targets, "find_user_automation_by_slug", lambda _u, _s: automation
    )
    monkeypatch.setattr(
        database_utility,
        "create_named_key",
        lambda kind, name, parent=None: (
            Key("site", name, project="test-project")
            if kind == "site"
            else Key("activity", name, parent=automation.key, project="test-project")
        ),
    )

    def fetch_one(identifier, *, request):
        if identifier == user.key:
            return user
        if identifier in reports:
            return Entities.REPORT(deepcopy(reports[identifier].db))
        return None

    def claim_run(auto, actor, report, *, auto_execute, target_run_at, resume_existing=False):
        starts.append(report.key)
        # Complete the run before the outbound reply fails transiently.
        report.status = "complete"
        report.pending = False
        reports[report.key] = report
        return report, True

    monkeypatch.setattr(Entities, "fetch_one", fetch_one)
    monkeypatch.setattr(automation_runner, "_claim_run", claim_run)
    monkeypatch.setattr(
        ai_email, "report_url", lambda rep: f"https://app.test/reports/{rep.urlsafe_key}"
    )

    class FlakyClient:
        def __init__(self, *_args):
            pass

        def retrieve_received_email(self, email_id):
            return {
                "id": email_id,
                "from": "alice@example.com",
                "to": ["ai+digest@inbound.example.com"],
                "subject": "Run digest",
                "text": "Summary please.",
                "headers": {},
            }

        def list_received_attachments(self, _email_id):
            return []

        def send_email(self, payload, *, idempotency_key):
            replies.append((payload, idempotency_key))
            if len(replies) == 1:
                raise ai_email.AIEmailProviderError("Resend timeout")
            return {"id": "sent-ok"}

    monkeypatch.setattr(ai_email, "ResendAIEmailClient", FlakyClient)
    body = '{"type":"email.received","data":{"email_id":"email-auto-1"}}'
    now = datetime.now(UTC)
    headers = {
        "svix-id": "event-auto-1",
        "svix-timestamp": str(int(now.timestamp())),
        "svix-signature": Webhook(secret).sign("event-auto-1", now, body),
    }

    first = _open_request("POST", "/webhooks/resend/ai-email", data=body, headers=headers)
    second = _open_request("POST", "/webhooks/resend/ai-email", data=body, headers=headers)

    assert first.status_code == 503
    assert second.status_code == 204
    assert len(starts) == 1
    assert len(reports) == 1
    assert len(replies) == 2
    assert replies[0][1] == replies[1][1]
    assert replies[1][0]["subject"] == "Automation started: Digest"


def test_flask_security_configuration_and_session_cookie_attributes():
    flask_app = Flask("security-wiring")
    runtime_config = SimpleNamespace(
        SECRET_KEY="test-security-secret",
        development=True,
        testing=True,
    )
    configure_flask_security(flask_app, runtime_config)

    assert flask_app.config["USE_SESSION_FOR_NEXT"] is True
    assert flask_app.config["SECRET_KEY"] == "test-security-secret"
    assert flask_app.config["SESSION_COOKIE_SECURE"] is True
    assert flask_app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert flask_app.config["SESSION_COOKIE_SAMESITE"] == "Lax"
    assert flask_app.config["REMEMBER_COOKIE_SECURE"] is True
    assert flask_app.config["REMEMBER_COOKIE_HTTPONLY"] is True
    assert flask_app.config["REMEMBER_COOKIE_SAMESITE"] == "Lax"
    assert flask_app.config["REMEMBER_COOKIE_DURATION"] == timedelta(days=30)
    assert flask_app.config["PERMANENT_SESSION_LIFETIME"] == timedelta(days=1)
    assert flask_app.debug is True
    assert flask_app.testing is True

    @flask_app.get("/")
    def write_session():
        session.permanent = True
        session["security-contract"] = True
        return "ok"

    response = flask_app.test_client().get("/")
    session_cookie = response.headers["Set-Cookie"]
    assert "Secure" in session_cookie
    assert "HttpOnly" in session_cookie
    assert "SameSite=Lax" in session_cookie


def test_login_manager_wiring_and_anonymous_redirect():
    class LoginManagerRecorder:
        def __init__(self):
            self.init_call = None
            self.login_view = None
            self.loader = None

        def init_app(self, flask_app, *, add_context_processor):
            self.init_call = (flask_app, add_context_processor)

        def user_loader(self, callback):
            self.loader = callback
            return callback

    fake_app = Sentinel("flask-app")
    manager = LoginManagerRecorder()
    login_start.initialize(fake_app, manager_factory=lambda: manager)

    assert manager.init_call == (fake_app, False)
    assert manager.login_view == "users.login"
    assert manager.loader.__self__ is Entities.USER
    assert manager.loader.__func__ is Entities.USER.load.__func__

    assert app.login_manager.login_view == "users.login"
    response = app.test_client().get("/users/index")
    assert response.status_code == 302
    location = urlsplit(response.headers["Location"])
    assert location.path == "/users/login"
    assert parse_qs(location.query) == {"next": ["/users/index"]}


def test_common_security_headers():
    with app.test_request_context("/security-wiring"):
        response = app.process_response(app.make_response("ok"))

    assert response.headers["Strict-Transport-Security"] == (
        "max-age=31536000; includeSubDomains; preload"
    )
    assert response.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert response.headers["Content-Security-Policy"] == CSP
    assert response.headers["Cache-Control"] == "private, no-cache"


def test_interactive_preview_requires_file_access_and_has_its_own_sandbox(monkeypatch, http_client):
    html = b"<style>button {color: red}</style><button>Timeline</button><script>void 0</script>"
    TestEntities.initialize(Entities)
    file = TestEntities.get("FILE", {"name": "Timeline"})
    file.mimetype = ARTIFACT_MIMETYPE
    file.filename = "timeline.html"
    reads = []
    asset = FileAsset({"size": len(html), "fingerprint": "0123456789abcdef0123456789abcdef"}, name="file", entity=file)
    monkeypatch.setattr(asset, "get", lambda: reads.append(True) or html)
    monkeypatch.setattr(type(file), "get_asset", lambda self, name: asset if name == "file" else None)
    actor = SimpleNamespace(is_authenticated=True, can_view=False)
    monkeypatch.setattr(web_auth, "_load_request_context", lambda *args, **kwargs: (actor, file))
    monkeypatch.setattr(type(file), "allowed", lambda self, action, user: user.can_view)
    path = "/files/artifact-key/artifact-preview"

    denied = http_client.get(path)
    assert denied.status_code == 403
    assert not reads
    actor.can_view = True
    preview = http_client.get(path)
    assert preview.status_code == 200
    assert preview.data == html
    assert preview.content_type == "text/html; charset=utf-8"
    assert preview.headers["ETag"] == '"0123456789abcdef0123456789abcdef"'
    policy = preview.headers["Content-Security-Policy"].split("; ")
    assert "sandbox allow-scripts allow-forms allow-downloads" in policy
    assert "default-src 'none'" in policy
    assert "script-src 'unsafe-inline'" in policy
    assert "form-action 'none'" in policy
    assert "frame-ancestors 'self'" in policy
    assert preview.headers["Cache-Control"] == "no-store"
    assert preview.headers["Referrer-Policy"] == "no-referrer"

    monkeypatch.setattr(asset_routes, "load_route_entity", lambda entity, **kwargs: entity)
    assert http_client.head("/assets/artifact-key/file").status_code == 404
    download = http_client.get("/files/artifact-key/download")
    assert download.status_code == 200
    assert download.headers["Content-Disposition"] == 'attachment; filename="timeline.html"'
    assert download.data == html

    file.mimetype = "text/html"
    assert http_client.get(path).status_code == 404
    assert reads == [True, True]


def test_create_artifact_submits_a_single_action_on_a_draft_plan(monkeypatch, http_client):
    actor = SimpleNamespace(is_public=False, urlsafe_key="artifact-api-actor")
    report = SimpleNamespace(status="draft")
    monkeypatch.setattr(agent_auth, "authenticate_credential", lambda token: (actor, {}))
    monkeypatch.setattr(agent_routes, "_load_plan", lambda plan_id: report)
    monkeypatch.setattr(agent_routes, "_submission_receipt", lambda report: {"status": report.status})
    submissions = []

    def submit(plan, user, data, *, request_id, draft_only):
        assert plan is report and user is actor and draft_only
        submissions.append(data)
        return SimpleNamespace(status="ready")

    monkeypatch.setattr(external_api, "submit_plan_request", submit)
    path = "/api/v1/plans/artifact-draft/artifacts"
    html = "<button>Timeline</button><script>void 0</script>"
    body = {"page": "hash:foodhistory1", "name": "Sandwiches", "html": html}
    assert http_client.post(path, json=body).status_code == 401
    headers = {"Authorization": "Bearer valid-key"}
    response = http_client.post(path, json=body, headers=headers)
    assert response.status_code == 200
    assert response.json == {"status": "ready"}
    payload, = submissions
    assert payload["file_usage"] == []
    action, = payload["proposal"]["actions"]
    assert action["type"] == "create_artifact"
    assert action["data"] == {
        "page": body["page"], "name": body["name"], "artifact_html": html,
    }
    report.status = "ready"
    assert http_client.post(path, json=body, headers=headers).status_code == 409
    assert len(submissions) == 1


def test_update_artifact_patch_submits_html_or_edits_and_validates_envelope(
    monkeypatch, http_client
):
    actor = SimpleNamespace(is_public=False, urlsafe_key="artifact-api-actor")
    report = SimpleNamespace(status="draft", instructions="", files=[])
    monkeypatch.setattr(agent_auth, "authenticate_credential", lambda token: (actor, {}))
    monkeypatch.setattr(agent_routes, "_load_plan", lambda plan_id: report)
    monkeypatch.setattr(external_api, "report_file_references", lambda plan: [])
    monkeypatch.setattr(
        agent_routes,
        "_submission_receipt",
        lambda submitted: {"status": submitted.status, "proposal_fingerprint": "f" * 64},
    )
    submissions = []

    def submit(plan, user, data, *, request_id, draft_only):
        assert plan is report and user is actor and draft_only
        submissions.append(data)
        return SimpleNamespace(status="ready", output_kind="proposal")

    monkeypatch.setattr(external_api, "submit_plan_request", submit)
    path = "/api/v1/plans/artifact-draft/artifacts"
    headers = {"Authorization": "Bearer valid-key"}

    assert http_client.patch(path, json={"file": "hash:artifact1234", "html": "<p>v2</p>"}).status_code == 401
    assert http_client.patch(path, json={"file": "hash:artifact1234"}, headers=headers).status_code == 422
    assert (
        http_client.patch(
            path,
            json={
                "file": "hash:artifact1234",
                "html": "<p>v2</p>",
                "edits": [{"old_text": "a", "new_text": "b"}],
            },
            headers=headers,
        ).status_code
        == 422
    )
    assert (
        http_client.patch(
            path,
            json={"file": "hash:artifact1234", "html": "<p>v2</p>", "extra": True},
            headers=headers,
        ).status_code
        == 422
    )

    resp_html = http_client.patch(
        path,
        json={
            "file": "hash:artifact1234",
            "name": "Timeline v2",
            "html": "<h1>Timeline v2</h1>",
            "require_review": True,
        },
        headers=headers,
    )
    assert resp_html.status_code == 200
    assert submissions[-1]["instructions"] == "Update interactive HTML artifact"
    assert submissions[-1]["require_review"] is True
    assert submissions[-1]["proposal"]["actions"] == [
        {
            "id": "artifact",
            "type": "update_artifact",
            "data": {
                "file": "hash:artifact1234",
                "name": "Timeline v2",
                "artifact_html": "<h1>Timeline v2</h1>",
            },
        }
    ]

    report.instructions = "Tweak heading"
    resp_edits = http_client.patch(
        path,
        json={
            "file": "hash:artifact1234",
            "edits": [{"old_text": "v1", "new_text": "v2"}],
        },
        headers=headers,
    )
    assert resp_edits.status_code == 200
    assert "instructions" not in submissions[-1]
    assert submissions[-1]["proposal"]["actions"] == [
        {
            "id": "artifact",
            "type": "update_artifact",
            "data": {
                "file": "hash:artifact1234",
                "edits": [{"old_text": "v1", "new_text": "v2"}],
            },
        }
    ]

    report.status = "ready"
    assert (
        http_client.patch(
            path,
            json={"file": "hash:artifact1234", "html": "<p>v3</p>"},
            headers=headers,
        ).status_code
        == 409
    )
    assert len(submissions) == 2


@pytest.mark.parametrize("path", ("/api", "/api/v1"))
def test_external_api_authentication_and_header_contract(monkeypatch, path):
    actor = SimpleNamespace(is_public=False, urlsafe_key="security-wiring-actor")
    monkeypatch.setattr(
        agent_auth,
        "authenticate_credential",
        lambda token: (
            (actor, {"active": True})
            if token == "valid-key"
            else (_ for _ in ()).throw(
                agent_auth.AgentAPICredentialError("invalid")
            )
        ),
    )
    unauthorized = _open_request(
        "GET",
        path,
        headers={"X-Request-ID": "client-request-1"},
        session_values={"_user_id": "browser-session@example.test"},
    )
    assert unauthorized.status_code == 401
    assert unauthorized.headers["WWW-Authenticate"] == ('Bearer realm="Lagniappe API"')
    assert unauthorized.headers["Cache-Control"] == "no-store"
    assert unauthorized.headers["X-Request-ID"] == "client-request-1"
    assert unauthorized.headers["X-Lagniappe-Build-ID"] == CONFIG.BUILD_ID
    assert unauthorized.json["request_id"] == "client-request-1"

    invalid_id = "invalid request id"
    replaced = _open_request(
        "GET",
        path,
        headers={"X-Request-ID": invalid_id},
    )
    assert replaced.status_code == 401
    assert replaced.headers["X-Request-ID"]
    assert replaced.headers["X-Request-ID"] != invalid_id
    assert replaced.headers["X-Request-ID"] == replaced.json["request_id"]

    authorized = _open_request(
        "GET",
        path,
        headers={
            "Authorization": "Bearer valid-key",
            "X-Request-ID": "success-request-1",
        },
    )
    assert authorized.status_code == 200
    assert authorized.headers["Cache-Control"] == "no-store"
    assert authorized.headers["X-Request-ID"] == "success-request-1"
    assert authorized.headers["X-Lagniappe-Build-ID"] == CONFIG.BUILD_ID
    assert authorized.headers.get("WWW-Authenticate") is None


def test_external_api_bounds_json_without_a_declared_content_length(monkeypatch):
    actor = SimpleNamespace(is_public=False, urlsafe_key="bounded-body-actor")
    monkeypatch.setattr(
        agent_auth,
        "authenticate_credential",
        lambda _token: (actor, {"active": True}),
    )
    max_json_body_bytes = external_api.MAX_PROPOSAL_BYTES + 64 * 1024
    body = b'{"padding":"' + (
        b"x" * max_json_body_bytes
    ) + b'"}'

    builder = EnvironBuilder(
        path="/api/v1/plans",
        method="POST",
        headers={
            "Authorization": "Bearer valid-key",
            "Content-Type": "application/json",
        },
        input_stream=io.BytesIO(body),
    )
    environ = builder.get_environ()
    environ.pop("CONTENT_LENGTH", None)
    environ["wsgi.input_terminated"] = True
    response = app.test_client().open(environ)

    assert response.status_code == 413
    assert response.json["error"] == {
        "code": "request_too_large",
        "message": "Request body is too large.",
    }


def test_home_tasks_etag_and_poll_revision_share_the_authenticated_snapshot(monkeypatch, http_client):
    from datetime import UTC, datetime
    from flask import g, url_for
    from google.cloud.datastore import Entity, Key
    from lagniappe.core.tools.database import utility
    from lagniappe.core.tools.polling.projections import channel_revision
    from lagniappe.web import auth, responses
    from lagniappe.web.routes.home import main

    actor = SimpleNamespace(
        is_authenticated=True, is_public=False, modified=datetime(2026, 1, 1, tzinfo=UTC),
        fingerprint="user-v1", authorization_fingerprint="permissions-v1",
    )
    with app.test_request_context():
        route = url_for("internal.get", kind="tasks")
    key = Key("site", "tasks", project="offline")
    current = Entity(key=key)
    current["fingerprint"] = "tasks-v1"
    reads = []
    monkeypatch.setattr(utility.DATA, "_datastore_client", SimpleNamespace(key=lambda kind, name: Key(kind, name, project="offline")))

    def load(*, context_keys):
        reads.append(context_keys)
        g.request_context_records = {key: current}
        return actor, None

    monkeypatch.setattr(auth, "_load_request_context", load)
    monkeypatch.setattr(auth, "authenticated_user", lambda: actor)
    monkeypatch.setattr(main, "authenticated_user", lambda: actor)
    monkeypatch.setattr(responses, "home_section", lambda section: ("rendered", 200))
    with http_client.session_transaction() as client_session:
        client_session[auth.LOGIN_USER_KEY] = "user"
    first = http_client.get(route)
    assert first.status_code == 200
    assert first.headers["X-Lagniappe-Poll-Revision"] == channel_revision(
        "tasks", actor, site_fingerprints={"/tasks/index": "tasks-v1"},
    )
    headers = {"If-None-Match": first.headers["ETag"]}
    assert http_client.get(route, headers=headers).status_code == 304
    current["fingerprint"] = "tasks-v2"
    changed = http_client.get(route, headers=headers)
    assert changed.status_code == 200
    assert changed.headers["X-Lagniappe-Poll-Revision"] != first.headers["X-Lagniappe-Poll-Revision"]
    # Every request, including the 304, rechecks the live record with auth.
    assert reads == [(key,)] * 3


def test_stage_list_selection_preserves_project_membership_and_view_permission(monkeypatch):
    from google.cloud.datastore import Entity, Key
    from lagniappe.web.routes.projects import tasks

    project_key = Key("models", "project", project="offline")
    other_project_key = Key("models", "other", project="offline")
    record = Entity(key=project_key)
    record.update(type="project", hash="project-hash")
    project = Entities.PROJECT(record)
    stage = Entity(key=Key("models", "stage", parent=project_key))
    stage.update(type="model", project=project_key, hash="stage-hash", requires=["project-hash"])
    monkeypatch.setattr(tasks.database_get, "model_tasks", lambda _project: [stage])

    user_record = Entity(key=Key("users", "reader", project="offline"))
    user_record.update(type="user", email="reader@example.invalid")
    actor = Entities.USER(user_record)
    monkeypatch.setattr(tasks, "authenticated_user", lambda: actor)
    stage_key = stage.key.to_legacy_urlsafe().decode()
    assert tasks._project_model(project, stage_key, from_stage_list=True) is None
    actor.permissions = {"project-hash": "VIEW"}
    assert tasks._project_model(project, stage_key, from_stage_list=True) is project.model_tasks[0]

    foreign_key = Key("models", "stage", parent=other_project_key).to_legacy_urlsafe().decode()
    assert tasks._project_model(project, foreign_key, from_stage_list=True) is None
    assert tasks._project_model(project, "invalid", from_stage_list=True) is None


@pytest.mark.parametrize("stored,expected", [({}, True), ({"AI_AUTO_EXECUTE": False}, False)])
def test_home_ai_display_uses_settings_from_the_session_lookup(monkeypatch, stored, expected):
    from flask import g
    from google.cloud.datastore import Key
    from lagniappe.web import ai_display

    key = Key("site", "ai", project="offline")
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "AI_AUTO_EXECUTE", True, raising=False)
    monkeypatch.setattr(ai_display.site, "key", lambda _: key)
    with app.test_request_context("/"):
        assert ai_display.home_ai_context_keys() == (key,)
        g.request_context_records = {key: stored} if stored else {}
        assert ai_display.auto_execute_site_enabled() is expected

    with app.test_request_context("/", headers={"If-None-Match": '"cached"'}):
        assert ai_display.home_ai_context_keys() == ()


def test_personal_page_fingerprint_and_template_share_one_setting_per_request(monkeypatch):
    from lagniappe.web import ai_display
    from lagniappe.web.routes.pages.main import _user_settings_fingerprint

    values = iter([False, True])
    monkeypatch.setattr(ai_display, "site_auto_execute_enabled", lambda: next(values))
    template_setting = app.jinja_env.globals["auto_execute_site_enabled"]
    for enabled in (False, True):
        with app.test_request_context("/"):
            assert _user_settings_fingerprint(SimpleNamespace(fingerprint="page"), None) == f"page:{int(enabled)}"
            assert template_setting() is enabled


def test_page_notes_load_only_other_authors_and_preserve_visibility(monkeypatch):
    from flask import g
    from google.cloud.datastore import Entity, Key
    from lagniappe.web.routes.pages import notes

    def row(kind, name, **fields):
        record = Entity(key=Key(kind, name, project="offline"))
        record.update(type=kind, name=name, hash=name, **fields)
        return record

    page = Entities.PAGE(row("page", "page"))
    viewer = Entities.USER(row("user", "viewer", email="viewer@example.invalid"))
    other = row("user", "other", email="other@example.invalid")
    data = [
        row("note", name, parent=page.key, user=user, visibility=visibility, scope="page")
        for name, user, visibility in (
            ("mine", viewer.key, "private"),
            ("hidden", other.key, "private"),
            ("shared", other.key, "everyone"),
        )
    ]
    monkeypatch.setattr(notes.database_get, "page_notes", lambda _page: data)
    monkeypatch.setattr(notes.responses, "page_notes", lambda items, _page: [(n.name, n.user.name) for n in items])
    viewer.permissions = {page.hash: "VIEW"}
    page.db["requires"] = [page.hash]
    reads = []

    def read(keys):
        if keys:
            reads.append(set(keys))
        return [other] if other.key in keys else []

    monkeypatch.setattr(notes.database_get, "entities", read)
    with app.test_request_context():
        g._login_user = viewer
        assert notes.get_notes.__wrapped__(page.urlsafe_key, entity=page) == [("mine", "viewer"), ("shared", "other")]
    assert reads == [{other.key}]


def test_page_visibility_retries_once_on_mutation_conflict_and_returns_409_when_persistent(
    monkeypatch,
):
    from google.cloud.datastore import Entity, Key
    from lagniappe.core import exceptions
    from lagniappe.core.definitions import Action
    from lagniappe.web.routes.pages import main as pages_main

    def _make_page(fp: str):
        row = Entity(key=Key("page", "pub-page", project="offline"))
        row.update(
            type="page",
            name="Public Page",
            hash="pubpage",
            public=False,
            public_id="existingpub123",
            fingerprint=fp,
        )
        page = Entities.PAGE(row)
        page.allowed = lambda action, **_kw: action == Action.PUBLISH
        return page

    stale_page = _make_page("fp-stale")
    fresh_page = _make_page("fp-fresh")
    monkeypatch.setattr(
        pages_main.Entities,
        "fetch_one",
        lambda _key, **_kw: fresh_page,
    )
    monkeypatch.setattr(
        pages_main.responses,
        "page_document_settings",
        lambda entity: ({"entity": entity}, 200),
    )

    # First conflict recovers on reload; persistent conflict returns 409 instead of 500.
    saves = iter([exceptions.MutationConflict("concurrent sync"), None])

    def _save_first_conflict(*entities):
        outcome = next(saves)
        if outcome is not None:
            raise outcome

    monkeypatch.setattr(pages_main.Entities, "save", _save_first_conflict)
    with app.test_request_context(
        f"/pages/{stale_page.urlsafe_key}/visibility",
        method="PUT",
        data={"visibility": "public", "public-settings-present": "false"},
    ):
        response = pages_main.visibility.__wrapped__(stale_page.urlsafe_key, entity=stale_page)
        assert response[1] == 200
        assert response[0]["entity"] is fresh_page

    def _always_conflict(*_entities):
        raise exceptions.MutationConflict("persistent conflict")

    monkeypatch.setattr(pages_main.Entities, "save", _always_conflict)
    with app.test_request_context(
        f"/pages/{stale_page.urlsafe_key}/visibility",
        method="PUT",
        data={"visibility": "public", "public-settings-present": "false"},
    ):
        response = pages_main.visibility.__wrapped__(stale_page.urlsafe_key, entity=stale_page)
        assert response.status_code == 409
        assert "Please try again" in response.get_data(as_text=True)


def test_task_view_etag_includes_rendered_page_fingerprint(http_client, monkeypatch):
    from datetime import UTC, datetime
    from google.cloud.datastore import Entity, Key
    from lagniappe.web import auth
    from lagniappe.web.routes.tasks import main as tasks_main

    actor = SimpleNamespace(
        is_authenticated=True,
        is_public=False,
        fingerprint="user-v1",
        authorization_fingerprint="perm-v1",
        page=None,
    )
    page_row = Entity(key=Key("pages", "parent-page", project="offline"))
    page_row.update(
        type="page",
        name="Parent",
        hash="page1",
        modified=datetime(2026, 1, 1, tzinfo=UTC),
        fingerprint="page-v1",
    )
    page = Entities.PAGE(page_row)
    page.allowed = lambda *_args, **_kw: True

    task_row = Entity(key=Key("instances", "focus-task", project="offline"))
    task_row.update(
        type="task",
        name="Task",
        hash="task1",
        page=page_row.key,
        modified=datetime(2026, 1, 1, tzinfo=UTC),
        fingerprint="task-v1",
    )
    task = Entities.TASK(task_row)
    task.properties.page._value = page
    task.allowed = lambda *_args, **_kw: True

    monkeypatch.setattr(auth, "_load_request_context", lambda *_a, **_kw: (actor, task))
    monkeypatch.setattr(auth, "authenticated_user", lambda: actor)
    monkeypatch.setattr(tasks_main, "authenticated_user", lambda: actor)
    monkeypatch.setattr(tasks_main.Entities, "fetch_one", lambda *_a, **_kw: page)
    monkeypatch.setattr(
        tasks_main, "_load_page_settings_relations", lambda target, **_kw: target
    )
    monkeypatch.setattr(
        tasks_main.deferred_autofill,
        "form_fingerprint",
        lambda entity, _user: entity.fingerprint,
    )
    monkeypatch.setattr(
        tasks_main,
        "_page_view_fingerprint",
        lambda target, _user: target.db["fingerprint"],
    )
    monkeypatch.setattr(
        tasks_main.responses,
        "page",
        lambda target, focus_task=None: (f"page:{target.db['fingerprint']}", 200),
    )

    url = f"/tasks/{task.urlsafe_key}"
    first = http_client.get(url)
    assert first.status_code == 200
    assert first.headers["Cache-Control"] == "private, no-cache"
    etag = first.headers["ETag"]

    unchanged = http_client.get(url, headers={"If-None-Match": etag})
    assert unchanged.status_code == 304

    # Updating the rendered parent page must bust the Task view ETag.
    page.db["fingerprint"] = "page-v2"
    updated = http_client.get(url, headers={"If-None-Match": etag})
    assert updated.status_code == 200
    assert updated.headers["ETag"] != etag


def test_foreign_asset_key_is_missing_before_session_lookup(http_client, monkeypatch):
    from google.cloud.datastore import Key
    from config.datastore import encode_urlsafe_key

    looked_up = []

    def session_context(identifier, **kwargs):
        looked_up.append(identifier)
        return SimpleNamespace(is_authenticated=True), None

    monkeypatch.setattr(web_auth, "_load_session_user_context", session_context)
    foreign = encode_urlsafe_key(Key("instances", 1, project="other-installation"))
    local = encode_urlsafe_key(Key("instances", 1, project=CONFIG.GOOGLE_CLOUD_PROJECT))
    for key in (foreign, local):
        assert http_client.get(f"/assets/{key}/image.jpg").status_code == 404
    assert looked_up == [None, local]


def test_foreign_context_entity_keys_are_filtered_in_auth_poll_sync_and_refresh(
    http_client, monkeypatch
):
    from flask import session as flask_session
    from flask_wtf.csrf import generate_csrf
    from google.cloud.datastore import Entity, Key
    from config.datastore import encode_urlsafe_key
    from lagniappe.core.tools.database import get as database_get
    from lagniappe.core.tools.database import utility as database_utility

    foreign = encode_urlsafe_key(Key("instances", 9, project="other-installation"))
    local_key = Key("instances", 10, project=CONFIG.GOOGLE_CLOUD_PROJECT)
    local = encode_urlsafe_key(local_key)
    user_key = Key("users", "local-u", project=CONFIG.GOOGLE_CLOUD_PROJECT)
    user_page_key = Key("instances", "local-up", project=CONFIG.GOOGLE_CLOUD_PROJECT)
    user_row = Entity(key=user_key)
    user_row.update(
        {
            "type": "user",
            "name": "Local User",
            "email": "local@example.test",
            "hash": "local-u-hash",
            "page": user_page_key,
            "admin": True,
            "permissions": "{}",
            "invalidate_cache": False,
            "groups": [],
        }
    )
    local_row = Entity(key=local_key)
    local_row.update(
        {
            "type": "page",
            "name": "Local Page",
            "hash": "local-page-hash",
            "requires": ["models"],
            "active": True,
        }
    )
    user_page_row = Entity(key=user_page_key)
    user_page_row.update(
        {
            "type": "page",
            "name": "Local User Page",
            "hash": "local-up-hash",
            "user": user_key,
            "requires": ["users"],
            "active": True,
        }
    )
    local_rows = {
        user_key: user_row,
        user_page_key: user_page_row,
        local_key: local_row,
    }
    queried_keys: list[Key] = []

    def fake_get_entities(*items):
        batch = items[0] if len(items) == 1 and isinstance(items[0], list) else items
        result = []
        for item in batch:
            key = database_get.datastore_key(item)
            if key is None:
                continue
            queried_keys.append(key)
            if key.project != CONFIG.GOOGLE_CLOUD_PROJECT:
                raise RuntimeError("Foreign-project key reached Datastore get_multi")
            if key in local_rows:
                result.append(local_rows[key])
        return result

    monkeypatch.setattr(database_get, "entities", fake_get_entities)
    monkeypatch.setattr(database_get, "entity", lambda item: local_rows.get(database_get.datastore_key(item)))
    monkeypatch.setattr(database_utility, "site_fingerprint_keys", lambda paths: {})
    monkeypatch.setattr(database_utility, "site_fingerprints", lambda paths, **_kw: {})
    monkeypatch.setattr(
        "lagniappe.core.tools.email.notifications.presence.record_site_activity",
        lambda *_a, **_kw: None,
    )
    monkeypatch.setattr(
        app.login_manager,
        "_user_callback",
        lambda ident: Entities.USER(user_row) if ident == "local@example.test" else None,
    )

    with app.test_request_context("/"):
        csrf_token = generate_csrf()
        raw_csrf = flask_session["csrf_token"]
    with http_client.session_transaction() as sess:
        sess["_user_id"] = "local@example.test"
        sess["_fresh"] = True
        sess["csrf_token"] = raw_csrf
        sess[web_auth.LOGIN_USER_KEY] = encode_urlsafe_key(user_key)
        sess[web_auth.LOGIN_USER_PAGE_KEY] = encode_urlsafe_key(user_page_key)
    headers = {"X-CSRFToken": csrf_token}

    poll_resp = http_client.post(
        "/l/poll",
        json={
            "version": 1,
            "client_id": "tab-1",
            "subscriptions": [
                {"id": "s-foreign", "type": "entity", "key": foreign, "revision": "r1"},
                {"id": "s-local", "type": "entity", "key": local, "revision": "r1"},
            ],
        },
        headers=headers,
    )
    assert poll_resp.status_code == 200, poll_resp.get_data(as_text=True)
    by_id = {entry["id"]: entry for entry in poll_resp.get_json()["results"]}
    assert by_id["s-foreign"]["status"] == "unavailable"
    assert by_id["s-local"]["status"] == "changed"
    assert all(key.project == CONFIG.GOOGLE_CLOUD_PROJECT for key in queried_keys)
    assert local_key in queried_keys

    queried_keys.clear()
    sync_resp = http_client.post(
        "/l/sync",
        json={
            "client_id": "tab-1",
            "updates": [
                {
                    "key": foreign,
                    "sync_id": "doc-foreign:document",
                    "generation": "g1",
                    "revision": 0,
                    "save": False,
                }
            ],
        },
        headers=headers,
    )
    assert sync_resp.status_code == 422
    assert "unavailable" in sync_resp.get_data(as_text=True)
    assert all(key.project == CONFIG.GOOGLE_CLOUD_PROJECT for key in queried_keys)

    queried_keys.clear()
    refresh_resp = http_client.post(
        "/l/refresh",
        json={
            "view": {"key": foreign},
            "targets": [{"id": "tasks", "rows": []}],
        },
        headers=headers,
    )
    assert refresh_resp.status_code == 200
    assert refresh_resp.get_json()["targets"] == [{"id": "tasks", "fallback": True}]
    assert all(key.project == CONFIG.GOOGLE_CLOUD_PROJECT for key in queried_keys)


def test_document_history_and_asset_redirect_caching_headers(http_client, monkeypatch):
    from google.cloud.datastore import Entity, Key
    from lagniappe.core.definitions.asset import FileAsset, ImageAsset
    from lagniappe.web import auth
    from lagniappe.web.routes.assets import editor as assets_editor
    from lagniappe.web.routes.assets import main as assets_main

    actor = SimpleNamespace(
        is_authenticated=True,
        is_public=False,
        fingerprint="user-v1",
        authorization_fingerprint="perm-v1",
    )
    page_row = Entity(key=Key("pages", "doc-page", project="offline"))
    page_row.update(type="page", name="Doc", hash="docpage", fingerprint="doc-v1")
    page = Entities.PAGE(page_row)
    page.allowed = lambda *_args, **_kw: True

    monkeypatch.setattr(auth, "_load_request_context", lambda *_a, **_kw: (actor, page))
    monkeypatch.setattr(assets_editor, "load_route_entity", lambda entity, **_kw: entity)
    monkeypatch.setattr(assets_main, "load_route_entity", lambda entity, **_kw: entity)
    monkeypatch.setattr(assets_editor.database_get, "document_history", lambda _entity: [])

    # Dead /document/state route is removed.
    assert "assets.get_document_state" not in app.view_functions

    # Document history list & unpinned confirmation must be no-store without ETag.
    history_resp = http_client.get(f"/assets/{page.urlsafe_key}/document/history")
    assert history_resp.status_code == 200
    assert history_resp.headers["Cache-Control"] == "no-store"
    assert "ETag" not in history_resp.headers

    unpinned_resp = http_client.get(
        f"/assets/{page.urlsafe_key}/document/history/unpinned"
    )
    assert unpinned_resp.status_code == 200
    assert unpinned_resp.headers["Cache-Control"] == "no-store"
    assert "ETag" not in unpinned_resp.headers

    # Large-asset signed-URL 302 and small FileAsset must emit no-store without ETag,
    # while small ImageAsset keeps ETag validation.
    large_image = ImageAsset(
        {
            "path": "private/hero.png",
            "visibility": "private",
            "large": True,
        },
        name="hero",
    )
    small_image = ImageAsset(
        {
            "path": "private/thumb.png",
            "visibility": "private",
            "large": False,
        },
        name="thumb",
    )
    small_file = FileAsset(
        {
            "path": "private/report.pdf",
            "visibility": "private",
            "large": False,
        },
        name="report",
    )
    monkeypatch.setattr(small_image, "get", lambda: b"png-bytes")
    monkeypatch.setattr(small_file, "get", lambda: b"pdf-bytes")
    monkeypatch.setattr(
        assets_main.database_assets,
        "get_signed_url",
        lambda *_a, **_kw: "https://storage.example/signed?exp=1",
    )
    asset_map = {"hero": large_image, "thumb": small_image, "report": small_file}
    monkeypatch.setattr(page, "get_asset", lambda name: asset_map.get(name))

    redirect_resp = http_client.get(f"/assets/{page.urlsafe_key}/hero")
    assert redirect_resp.status_code == 302
    assert redirect_resp.headers["Cache-Control"] == "no-store"
    assert "ETag" not in redirect_resp.headers

    file_resp = http_client.get(f"/assets/{page.urlsafe_key}/report")
    assert file_resp.status_code == 200
    assert file_resp.headers["Cache-Control"] == "no-store"
    assert "ETag" not in file_resp.headers

    image_resp = http_client.get(f"/assets/{page.urlsafe_key}/thumb")
    assert image_resp.status_code == 200
    assert image_resp.headers["Cache-Control"] == "private, no-cache"
    assert "ETag" in image_resp.headers


def test_private_image_asset_etag_survives_deploys_and_page_edits_but_invalidates_on_change_or_revocation(
    http_client, monkeypatch
):
    from google.cloud.datastore import Entity, Key
    from lagniappe.core.definitions.asset import ImageAsset
    from lagniappe.web import auth
    from lagniappe.web.routes.assets import main as assets_main

    starred = SimpleNamespace(keys=set())
    actor = SimpleNamespace(
        is_authenticated=True,
        is_public=False,
        hash="viewer-1",
        fingerprint="user-v1",
        authorization_fingerprint="perm-v1",
        properties=SimpleNamespace(starred=starred),
    )
    page_row = Entity(key=Key("pages", "poster-page", project="offline"))
    page_row.update(type="page", name="Poster Movie", hash="poster123456", fingerprint="page-v1")
    page = Entities.PAGE(page_row)
    can_view = True
    page.allowed = lambda *_args, **_kw: can_view

    reads = []
    current_asset: ImageAsset | None = ImageAsset(
        {
            "path": "private/poster-v1.jpg",
            "visibility": "private",
            "large": False,
            "size": 1200,
            "generation": "101",
            "fingerprint": "md5-poster-v1",
        },
        name="image",
    )

    def read_v1():
        reads.append("v1")
        return b"poster-v1-bytes"

    monkeypatch.setattr(current_asset, "get", read_v1)
    monkeypatch.setattr(
        page,
        "get_asset",
        lambda name: current_asset if name.split(".")[0] == "image" else None,
    )
    monkeypatch.setattr(auth, "_load_request_context", lambda *_a, **_kw: (actor, page))
    monkeypatch.setattr(assets_main, "load_route_entity", lambda entity, **_kw: entity)

    url = f"/assets/{page.urlsafe_key}/image.jpg"
    first = http_client.get(url)
    assert first.status_code == 200
    assert first.headers["Cache-Control"] == "private, no-cache"
    assert first.data == b"poster-v1-bytes"
    etag = first.headers["ETag"]
    assert etag
    assert reads == ["v1"]

    # Backend deploy, frontend build bump, Page edits, and starring must keep returning 304 without reading GCS.
    monkeypatch.setenv("GAE_DEPLOYMENT_ID", "deploy-999")
    monkeypatch.setattr(CONFIG, "BUILD_ID", "build-999")
    page.db["fingerprint"] = "page-v2"
    starred.keys.add(page.key)
    after_deploy_and_edit = http_client.get(url, headers={"If-None-Match": etag})
    assert after_deploy_and_edit.status_code == 304
    assert reads == ["v1"]

    # Replacing the image changes content identity and serves fresh bytes with a new ETag.
    next_asset = ImageAsset(
        {
            "path": "private/poster-v2.jpg",
            "visibility": "private",
            "large": False,
            "size": 1400,
            "generation": "202",
            "fingerprint": "md5-poster-v2",
        },
        name="image",
    )
    monkeypatch.setattr(next_asset, "get", lambda: reads.append("v2") or b"poster-v2-bytes")
    current_asset = next_asset
    replaced = http_client.get(url, headers={"If-None-Match": etag})
    assert replaced.status_code == 200
    assert replaced.data == b"poster-v2-bytes"
    new_etag = replaced.headers["ETag"]
    assert new_etag and new_etag != etag
    assert reads == ["v1", "v2"]

    # Changing viewer authorization invalidates the ETag immediately.
    actor.authorization_fingerprint = "perm-v2"
    reauthed = http_client.get(url, headers={"If-None-Match": new_etag})
    assert reauthed.status_code == 200
    assert reauthed.headers["ETag"] != new_etag
    auth_etag = reauthed.headers["ETag"]

    # Revoking VIEW permission aborts 403 before 304 even with a matching ETag.
    can_view = False
    denied = http_client.get(url, headers={"If-None-Match": auth_etag})
    assert denied.status_code == 403

    # Removing the image returns 404 instead of 304.
    can_view = True
    current_asset = None
    removed = http_client.get(url, headers={"If-None-Match": auth_etag})
    assert removed.status_code == 404


def test_private_image_thumbnail_resizes_to_webp_caches_separately_and_table_cell_uses_it(
    http_client, monkeypatch
):
    from io import BytesIO
    from flask import get_template_attribute
    from google.cloud.datastore import Entity, Key
    from PIL import Image
    from lagniappe.core.definitions.asset import ImageAsset
    from lagniappe.web import auth
    from lagniappe.web.routes.assets import main as assets_main

    buf = BytesIO()
    Image.new("RGB", (600, 900), color=(40, 90, 160)).save(buf, format="JPEG", quality=95)
    large_poster_bytes = buf.getvalue()

    actor = SimpleNamespace(
        is_authenticated=True,
        is_public=False,
        hash="viewer-thumb",
        fingerprint="user-v1",
        authorization_fingerprint="perm-v1",
    )
    page_row = Entity(key=Key("pages", "thumb-page", project="offline"))
    page_row.update(type="page", name="Thumb Movie", hash="thumb1234567", fingerprint="page-v1")
    page = Entities.PAGE(page_row)
    page.allowed = lambda *_args, **_kw: True

    reads = []
    asset = ImageAsset(
        {
            "path": "private/poster.jpg",
            "visibility": "private",
            "large": False,
            "size": len(large_poster_bytes),
            "generation": "777",
            "fingerprint": "md5-thumb-poster",
        },
        name="image",
    )
    current_bytes = large_poster_bytes
    monkeypatch.setattr(asset, "get", lambda: reads.append(1) or current_bytes)
    monkeypatch.setattr(
        page,
        "get_asset",
        lambda name: asset if name.split(".")[0] == "image" else None,
    )
    monkeypatch.setattr(auth, "_load_request_context", lambda *_a, **_kw: (actor, page))
    monkeypatch.setattr(assets_main, "load_route_entity", lambda entity, **_kw: entity)

    full_url = f"/assets/{page.urlsafe_key}/image.jpg"
    thumb_url = f"{full_url}?thumb=1"

    full_resp = http_client.get(full_url)
    assert full_resp.status_code == 200
    assert full_resp.mimetype == "image/jpeg"
    assert full_resp.data == large_poster_bytes

    thumb_resp = http_client.get(thumb_url)
    assert thumb_resp.status_code == 200
    assert thumb_resp.mimetype == "image/webp"
    assert thumb_resp.headers["Cache-Control"] == "private, no-cache"
    assert thumb_resp.headers["ETag"] != full_resp.headers["ETag"]
    with Image.open(BytesIO(thumb_resp.data)) as resized:
        assert resized.format == "WEBP"
        assert resized.size == (160, 240)
    assert len(reads) == 2

    # Thumbnail ETag returns 304 without reading GCS again, even across deploys/page edits.
    monkeypatch.setenv("GAE_DEPLOYMENT_ID", "deploy-thumb-2")
    page.db["fingerprint"] = "page-v2"
    thumb_304 = http_client.get(thumb_url, headers={"If-None-Match": thumb_resp.headers["ETag"]})
    assert thumb_304.status_code == 304
    assert len(reads) == 2

    # Corrupt/unparseable bytes fall back cleanly to the original bytes and mimetype.
    current_bytes = b"not-an-image"
    fallback_resp = http_client.get(thumb_url)
    assert fallback_resp.status_code == 200
    assert fallback_resp.mimetype == "image/jpeg"
    assert fallback_resp.data == b"not-an-image"

    # Table cell appends ?thumb=1 only for same-origin /assets/ URLs.
    with app.test_request_context("/"):
        render_cell = get_template_attribute("cell.html", "format_table_cell")
        private_html = render_cell(
            SimpleNamespace(id="image", icon="image", column_value=full_url),
            SimpleNamespace(name="Thumb Movie"),
            None,
            None,
        )
        public_html = render_cell(
            SimpleNamespace(
                id="image",
                icon="image",
                column_value="https://storage.googleapis.com/bucket/poster.jpg",
            ),
            SimpleNamespace(name="Thumb Movie"),
            None,
            None,
        )
    assert f'src="{thumb_url}"' in private_html
    assert 'src="https://storage.googleapis.com/bucket/poster.jpg"' in public_html


def test_remote_mcp_envelope_rate_limit_allows_shared_broker_headroom(monkeypatch):
    from config.remote_mcp import USER_TOKEN_HEADER
    from lagniappe.core.tools.auth import remote_mcp as remote_auth
    from lagniappe.web.routes.api import http as api_http

    actor = SimpleNamespace(is_public=False, urlsafe_key="mcp-actor")
    recorded_limits: list[tuple[str, int, int]] = []

    def fake_rate_limit(scope, _key, limit, window):
        recorded_limits.append((scope, limit, window))

    monkeypatch.setattr(api_http, "rate_limit", fake_rate_limit)
    monkeypatch.setattr(
        remote_auth,
        "authenticate_envelope",
        lambda _w, _u: (actor, {"active": True}),
    )

    resp = _open_request(
        "GET",
        "/api/v1",
        headers={
            "Authorization": "Bearer workload-jwt",
            USER_TOKEN_HEADER: "lgmo_a_" + "x" * 43,
        },
    )
    assert resp.status_code == 200
    assert recorded_limits == [
        ("remote-mcp-envelope", *api_http.REMOTE_MCP_ENVELOPE_RATE_LIMIT),
        ("agent-api-general", *api_http.GENERAL_RATE_LIMIT),
    ]
    assert api_http.REMOTE_MCP_ENVELOPE_RATE_LIMIT[0] > api_http.GENERAL_RATE_LIMIT[0]

    # Remote MCP authenticated 2xx responses emit X-Lagniappe-MCP-Metadata on
    # non-/me routes too so warm-cache tool calls detect deployment drift.
    from lagniappe.web.routes.api.main import remote_mcp_metadata_digest

    with app.test_request_context("/api/v1"):
        expected_digest = remote_mcp_metadata_digest()
    digest = resp.headers.get("X-Lagniappe-MCP-Metadata")
    assert digest == expected_digest
    assert digest is not None and len(digest) == 64


def test_speculation_rules_header_endpoint_and_prefetch_activity_guard(monkeypatch):
    from flask import g
    from lagniappe.core.tools import cache as core_cache
    from lagniappe.core.tools.email.notifications import presence

    rules_resp = _open_request("GET", "/l/speculation-rules.json")
    assert rules_resp.status_code == 200
    assert rules_resp.mimetype == "application/speculationrules+json"
    assert rules_resp.headers["Cache-Control"] == "public, max-age=3600"
    payload = rules_resp.get_json(force=True)
    assert payload["tag"] == "workspace-nav-prefetch"
    assert "prerender" not in payload
    assert len(payload["prefetch"]) == 1
    assert payload["prefetch"][0]["eagerness"] in {"conservative", "moderate"}
    clauses = payload["prefetch"][0]["where"]["and"]
    assert {"not": {"href_matches": "/users/logout"}} in clauses
    assert {"not": {"href_matches": "/l/*"}} in clauses
    assert {"not": {"selector_matches": "[download]"}} in clauses

    activity_calls: list[str] = []
    notif_reads: list[str] = []
    monkeypatch.setattr(presence, "record_site_activity", lambda key: activity_calls.append(key))
    monkeypatch.setattr(
        core_cache,
        "take_recorded_notification_state",
        lambda key: (notif_reads.append(key), None)[1],
    )

    # Authenticated HTML GET emits Speculation-Rules and records normal activity.
    with app.test_request_context("/pages/sample", method="GET"):
        session["_user_id"] = "user-1"
        session[CONFIG.LOGIN_USER_KEY] = "user-key-1"
        html_resp = app.process_response(
            app.make_response(("<html></html>", 200, {"Content-Type": "text/html"}))
        )
    assert html_resp.headers["Speculation-Rules"] == f'"/l/speculation-rules.json?v={CONFIG.BUILD_ID}"'
    assert activity_calls == ["user-key-1"]
    assert notif_reads == ["user-key-1"]

    # Sec-Purpose: prefetch skips both site activity and notification-state consumption.
    activity_calls.clear()
    notif_reads.clear()
    with app.test_request_context(
        "/pages/sample", method="GET", headers={"Sec-Purpose": "prefetch"}
    ):
        session["_user_id"] = "user-1"
        session[CONFIG.LOGIN_USER_KEY] = "user-key-1"
        prefetch_resp = app.process_response(
            app.make_response(("<html></html>", 200, {"Content-Type": "text/html"}))
        )
    assert prefetch_resp.status_code == 200
    assert activity_calls == []
    assert notif_reads == []

    # Anonymous HTML, NO_CACHE HTML, and JSON responses do not emit Speculation-Rules.
    with app.test_request_context("/public", method="GET"):
        anon_resp = app.process_response(
            app.make_response(("<html></html>", 200, {"Content-Type": "text/html"}))
        )
    assert "Speculation-Rules" not in anon_resp.headers

    with app.test_request_context("/pages/sample", method="GET"):
        session["_user_id"] = "user-1"
        session[CONFIG.LOGIN_USER_KEY] = "user-key-1"
        g.NO_CACHE = True
        no_cache_resp = app.process_response(
            app.make_response(("<html></html>", 200, {"Content-Type": "text/html"}))
        )
    assert "Speculation-Rules" not in no_cache_resp.headers

    with app.test_request_context("/l/poll", method="GET"):
        session["_user_id"] = "user-1"
        session[CONFIG.LOGIN_USER_KEY] = "user-key-1"
        json_resp = app.process_response(
            app.make_response(("{}", 200, {"Content-Type": "application/json"}))
        )
    assert "Speculation-Rules" not in json_resp.headers


def test_page_tasks_fingerprint_matches_permission_etag_with_starred_state(
    http_client, monkeypatch
):
    from datetime import UTC, datetime
    from google.cloud.datastore import Entity, Key
    from lagniappe.core.tools.polling import task_lists
    from lagniappe.web import auth, deferred_autofill
    from lagniappe.web.routes.pages import main as pages_main

    page_row = Entity(key=Key("pages", "quiet-page", project="offline"))
    page_row.update(
        type="page",
        name="Quiet Page",
        hash="quiet1",
        modified=datetime(2026, 1, 1, tzinfo=UTC),
        fingerprint="page-v1",
    )
    page = Entities.PAGE(page_row)
    page.allowed = lambda *_args, **_kw: True

    actor = SimpleNamespace(
        is_authenticated=True,
        is_public=False,
        urlsafe_key="actor-key",
        fingerprint="user-v1",
        authorization_fingerprint="perm-v1",
        properties=SimpleNamespace(starred=SimpleNamespace(keys=(page.key,))),
    )

    monkeypatch.setattr(auth, "_load_request_context", lambda *_a, **_kw: (actor, page))
    monkeypatch.setattr(task_lists, "snapshot_keys", lambda: ())
    monkeypatch.setattr(
        task_lists,
        "quiet_snapshot",
        lambda *_a, **_kw: ("cat", "proj", "page", "task", "form", "user", 40),
    )
    monkeypatch.setattr(
        task_lists,
        "quiet_fingerprint",
        lambda *_a, **_kw: "quiet-fp-v1",
    )
    monkeypatch.setattr(
        deferred_autofill,
        "prepare_form_states",
        lambda *_a, **_kw: None,
    )
    monkeypatch.setattr(
        deferred_autofill,
        "finish_task_list_validation",
        lambda *_a, **_kw: None,
    )
    monkeypatch.setattr(
        pages_main.responses,
        "page_tasks",
        lambda _page: ("<ul><li>Task</li></ul>", 200),
    )
    # Initial GET renders full body and attaches the starred entity ETag.
    page._tasks = []
    page._completed = []
    url = f"/pages/{page.urlsafe_key}/tasks"
    first = http_client.get(url)
    assert first.status_code == 200
    etag = first.headers["ETag"]

    # Repeat GET with If-None-Match must hit the quiet fast path without
    # calling prepare_form_states or querying page.tasks.
    def forbidden_prepare(*_a, **_kw):
        raise AssertionError("Quiet 304 fell through to prepare_form_states")

    monkeypatch.setattr(deferred_autofill, "prepare_form_states", forbidden_prepare)
    unchanged = http_client.get(url, headers={"If-None-Match": etag})
    assert unchanged.status_code == 304


def test_offline_home_and_page_note_replay_deduplicates_by_offline_id(
    authenticated_http_client, monkeypatch
):
    from flask import session
    from flask_wtf.csrf import generate_csrf
    from google.cloud.datastore import Entity, Key
    from lagniappe.core import exceptions as core_exceptions
    from lagniappe.core import mutations as core_mutations
    from lagniappe.core.entities import note as note_module
    from lagniappe.core.tools import cache
    from lagniappe.core.tools.database import assets as database_assets
    from lagniappe.core.tools.database import utility as database_utility
    from lagniappe.web import auth
    from lagniappe.web.routes.home import main as home_main
    from lagniappe.web.routes.pages import notes as page_notes_route

    user_row = Entity(key=Key("users", "author-1", project="offline"))
    user_row.update(
        type="user",
        name="Author",
        email="author@example.test",
        hash="usr000000001",
    )
    actor = Entities.USER(user_row)
    actor._is_authenticated = True
    actor.allowed = lambda *_a, **_kw: True

    page_row = Entity(key=Key("pages", "page-1", project="offline"))
    page_row.update(type="page", name="Field Page", hash="pge000000001")
    page = Entities.PAGE(page_row)
    page.allowed = lambda *_a, **_kw: True

    stored: dict[Key, note_module.Note] = {}
    writes = []
    uploads = []
    blobs = {}

    def save_photo(content, path, content_type, visibility):
        uploads.append(path)
        data = content.read()
        blobs[path] = (str(len(uploads)), data)
        return SimpleNamespace(size=len(data), generation=len(uploads))

    def read_photo(path, visibility, *, generation):
        current = blobs.get(path)
        return current[1] if current and current[0] == generation else None

    def fake_named_key(kind, identifier, parent=None):
        parent_key = getattr(parent, "key", parent)
        return Key(kind, identifier, parent=parent_key, project="offline")

    def fake_fetch_one(identifier, **_kw):
        return stored.get(identifier)

    def fake_plan_mutation(_op, *entities, **_kw):
        return entities

    def fake_execute_mutation(plan, *, guards=None):
        (note_entity,) = plan
        assert guards == [(note_entity.key, None)]
        if note_entity.key in stored:
            raise core_exceptions.MutationConflict("Already exists")
        stored[note_entity.key] = note_entity
        writes.append(note_entity)
        return None

    monkeypatch.setattr(auth, "_load_request_context", lambda *_a, **_kw: (actor, page))
    monkeypatch.setattr(auth, "authenticated_user", lambda: actor)
    monkeypatch.setattr(home_main, "authenticated_user", lambda: actor)
    monkeypatch.setattr(page_notes_route, "authenticated_user", lambda: actor)
    monkeypatch.setattr(cache, "check_hash", lambda _hash: False)
    monkeypatch.setattr(database_assets, "save_file", save_photo)
    monkeypatch.setattr(database_assets, "download_file", read_photo)
    monkeypatch.setattr(database_assets, "delete_file", lambda path, visibility: blobs.pop(path))
    monkeypatch.setattr(database_utility, "create_named_key", fake_named_key)
    monkeypatch.setattr(
        database_utility, "create_entity", lambda key: Entity(key=key)
    )
    monkeypatch.setattr(Entities, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(core_mutations, "plan_mutation", fake_plan_mutation)
    monkeypatch.setattr(core_mutations, "execute_mutation", fake_execute_mutation)
    monkeypatch.setattr(
        home_main.responses,
        "new_note",
        lambda note, surface="home": (f"{surface}:{note.urlsafe_key}:{note.body}", 200),
    )
    monkeypatch.setattr(
        page_notes_route.responses,
        "new_note",
        lambda note, surface="page": (f"{surface}:{note.urlsafe_key}:{note.body}", 200),
    )

    with app.test_request_context():
        csrf_token = generate_csrf()
        raw_csrf = session["csrf_token"]
    client = authenticated_http_client(actor, session_values={"csrf_token": raw_csrf})
    headers = {"X-CSRFToken": csrf_token}

    payload = {
        "body": "Queued home note",
        "visibility": "private",
        "offline": "True",
        "offline-id": "client-note-uuid-1",
    }

    def post_home_note():
        return client.post(
            "/l/activity/notes",
            data={**payload, "note-file": (io.BytesIO(b"queued photo"), "note.jpg")},
            headers=headers,
        )

    first = post_home_note()
    second = post_home_note()
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.text == second.text
    assert len(writes) == 1
    assert len(uploads) == 1

    # Concurrent race where initial pre-read misses still deduplicates via MutationConflict.
    race_key = note_module.Note.offline_key(actor, actor, "home", "client-note-uuid-1")
    pre_read_calls = {"count": 0}

    def racy_fetch_one(identifier, **_kw):
        pre_read_calls["count"] += 1
        if pre_read_calls["count"] == 1:
            return None
        return stored.get(identifier)

    monkeypatch.setattr(Entities, "fetch_one", racy_fetch_one)
    raced = post_home_note()
    assert raced.status_code == 200
    assert raced.text == first.text
    assert race_key in stored
    assert len(writes) == 1
    # A new reader must still resolve the committed generation after conflict cleanup.
    saved_photo = note_module.Note(stored[race_key].db).photo
    assert saved_photo.get() == b"queued photo"
    assert len(uploads) == 2 and uploads[0] != uploads[1]
    assert set(blobs) == {saved_photo.path}

    # Page note offline replay is equally idempotent and isolated from Home notes.
    monkeypatch.setattr(Entities, "fetch_one", fake_fetch_one)
    page_first = client.post(
        f"/pages/{page.urlsafe_key}/notes", data=payload, headers=headers
    )
    page_second = client.post(
        f"/pages/{page.urlsafe_key}/notes", data=payload, headers=headers
    )
    assert page_first.status_code == 200
    assert page_second.status_code == 200
    assert page_first.text == page_second.text
    assert len(writes) == 2

    # Overly long offline-id values are rejected cleanly.
    bad = client.post(
        "/l/activity/notes",
        data={**payload, "offline-id": "x" * (note_module.MAX_OFFLINE_NOTE_ID_LENGTH + 1)},
        headers=headers,
    )
    assert bad.status_code == 422


def test_form_restrictions_route_requires_admin_permissions(
    monkeypatch, authenticated_http_client
):
    from flask import session
    from flask_wtf.csrf import generate_csrf
    from google.cloud.datastore import Entity, Key

    from lagniappe.web import auth
    from lagniappe.web.routes.forms import main as forms_main

    form_key = Key("forms", "restricted-form", project="offline")
    form_record = Entity(key=form_key)
    form_record.update(type="form", name="Intake", hash="form-hash", form_type="page")
    form = Entities.FORM(form_record)
    saves: list[object] = []
    monkeypatch.setattr(form, "save", lambda: saves.append(form))
    monkeypatch.setattr(
        form.properties.restricted_to,
        "materialize",
        lambda *, admin_only=False: None,
    )

    editor_record = Entity(key=Key("users", "editor", project="offline"))
    editor_record.update(type="user", email="editor@example.invalid", name="Editor")
    editor = Entities.USER(editor_record)
    editor.permissions = {"forms": "CREATE"}

    admin_record = Entity(key=Key("users", "admin", project="offline"))
    admin_record.update(type="user", email="admin@example.invalid", name="Admin", admin=True)
    admin = Entities.USER(admin_record)

    active_user = {"current": editor}
    monkeypatch.setattr(
        auth,
        "_load_request_context",
        lambda key=None, **_kw: (active_user["current"], form if key == form.urlsafe_key else None),
    )
    monkeypatch.setattr(forms_main, "authenticated_user", lambda: active_user["current"])
    monkeypatch.setattr(forms_main, "_form_has_public_exposure", lambda _form: False)

    with app.test_request_context():
        csrf_token = generate_csrf()
        raw_csrf = session["csrf_token"]
    headers = {"X-CSRFToken": csrf_token}

    editor_client = authenticated_http_client(editor, session_values={"csrf_token": raw_csrf})
    denied = editor_client.put(
        f"/forms/{form.urlsafe_key}/restrictions",
        data={"admin": "true"},
        headers=headers,
    )
    assert denied.status_code == 403
    assert saves == []

    active_user["current"] = admin
    admin_client = authenticated_http_client(admin, session_values={"csrf_token": raw_csrf})
    allowed = admin_client.put(
        f"/forms/{form.urlsafe_key}/restrictions",
        data={"admin": "true"},
        headers=headers,
    )
    assert allowed.status_code == 200
    assert saves == [form]


def test_delete_model_route_requires_delete_permission(
    monkeypatch, authenticated_http_client
):
    from flask import session
    from flask_wtf.csrf import generate_csrf
    from google.cloud.datastore import Entity, Key

    from lagniappe.web import auth
    from lagniappe.web.routes.projects import tasks as project_tasks

    project_key = Key("models", "project", project="offline")
    project_record = Entity(key=project_key)
    project_record.update(type="project", name="Ops", hash="project-hash")
    project = Entities.PROJECT(project_record)

    stage_record = Entity(key=Key("models", "stage", parent=project_key))
    stage_record.update(type="model", name="Stage 1", project=project_key, hash="stage-hash", order=0)
    stage = Entities.MODEL_TASK(stage_record)
    project.properties.model_tasks._value = [stage]

    deleted: list[object] = []
    saved: list[tuple[object, ...]] = []
    monkeypatch.setattr(project_tasks, "_project_model", lambda _proj, _key: stage)
    monkeypatch.setattr(Entities, "delete", lambda entity: deleted.append(entity))
    monkeypatch.setattr(Entities, "save", lambda *entities: saved.append(entities))

    editor_record = Entity(key=Key("users", "model-editor", project="offline"))
    editor_record.update(type="user", email="editor@example.invalid", name="Editor")
    editor = Entities.USER(editor_record)
    editor.permissions = {"models": "EDIT"}

    deleter_record = Entity(key=Key("users", "model-deleter", project="offline"))
    deleter_record.update(type="user", email="deleter@example.invalid", name="Deleter")
    deleter = Entities.USER(deleter_record)
    deleter.permissions = {"models": "DELETE"}

    active_user = {"current": editor}
    monkeypatch.setattr(
        auth,
        "_load_request_context",
        lambda key=None, **_kw: (active_user["current"], project if key == project.urlsafe_key else None),
    )

    with app.test_request_context():
        csrf_token = generate_csrf()
        raw_csrf = session["csrf_token"]
    headers = {"X-CSRFToken": csrf_token}

    editor_client = authenticated_http_client(editor, session_values={"csrf_token": raw_csrf})
    denied = editor_client.delete(
        f"/projects/{project.urlsafe_key}/delete-model/{stage.urlsafe_key}",
        headers=headers,
    )
    assert denied.status_code == 403
    assert deleted == []

    active_user["current"] = deleter
    deleter_client = authenticated_http_client(deleter, session_values={"csrf_token": raw_csrf})
    allowed = deleter_client.delete(
        f"/projects/{project.urlsafe_key}/delete-model/{stage.urlsafe_key}",
        headers=headers,
    )
    assert allowed.status_code == 200
    assert deleted == [stage]
    assert saved == [(project,)]


def test_page_image_response_acknowledges_entity_revision(
    monkeypatch, authenticated_http_client
):
    import json
    from datetime import UTC, datetime
    from flask import session
    from flask_wtf.csrf import generate_csrf
    from google.cloud.datastore import Entity, Key

    from lagniappe.web import auth, responses

    page_key = Key("models", "page-photo", project="offline")
    record = Entity(key=page_key)
    record.update(
        type="page",
        name="Photo Page",
        hash="page-photo-hash",
        modified=datetime(2026, 1, 2, tzinfo=UTC),
    )
    page = Entities.PAGE(record)
    monkeypatch.setattr(page.properties.image, "delete", lambda: None)
    monkeypatch.setattr(page, "save", lambda: None)
    monkeypatch.setattr(
        responses,
        "get_template_attribute",
        lambda _template, _macro: lambda _entity: "<form>photo</form>",
    )

    admin_record = Entity(key=Key("users", "photo-admin", project="offline"))
    admin_record.update(type="user", email="photo-admin@example.invalid", name="Admin", admin=True)
    admin = Entities.USER(admin_record)
    monkeypatch.setattr(
        auth,
        "_load_request_context",
        lambda key=None, **_kw: (admin, page if key == page.urlsafe_key else None),
    )

    with app.test_request_context():
        csrf_token = generate_csrf()
        raw_csrf = session["csrf_token"]
    client = authenticated_http_client(admin, session_values={"csrf_token": raw_csrf})
    response = client.delete(
        f"/assets/{page.urlsafe_key}/remove-page-image",
        headers={"X-CSRFToken": csrf_token},
    )

    assert response.status_code == 200
    revisions = json.loads(response.headers["X-Lagniappe-Entity-Revisions"])
    assert revisions == [
        {
            "key": page.urlsafe_key,
            "fingerprint": page.fingerprint,
            "modified": page.modified.isoformat(),
        }
    ]


def test_offline_indicator_and_api_key_modal_use_accessible_markup():
    from pathlib import Path
    from types import SimpleNamespace
    from flask import render_template_string
    from flask_login import login_user

    actor = SimpleNamespace(
        email="a11y@example.invalid",
        name="A11y User",
        hash="a11y-hash",
        urlsafe_key="a11y-user",
        page=SimpleNamespace(urlsafe_key="a11y-page"),
        is_authenticated=True,
        is_active=True,
        is_anonymous=False,
        is_public=False,
        is_admin=True,
        is_owner=True,
        is_demo_guest=False,
        invalidate_cache=False,
        get_id=lambda: "a11y@example.invalid",
    )

    with app.test_request_context("/"):
        login_user(actor)
        nav_html = render_template_string(
            "{% from 'nav.html' import navbar %}{{ navbar() }}"
        )

    assert '<button type="button"' in nav_html
    assert 'data-role="offline"' in nav_html
    assert '<div data-role="offline"' not in nav_html
    assert 'tabindex="-1"' in nav_html
    assert 'aria-label="Offline status"' in nav_html

    info_template = (
        Path(__file__).resolve().parents[2]
        / "lagniappe"
        / "web"
        / "templates"
        / "pages"
        / "info.html"
    ).read_text(encoding="utf-8")
    assert (
        '<dialog id="modal"\n'
        '                          closedby="any"\n'
        '                          data-kind="user"\n'
        '                          aria-labelledby="api-key-confirmation-title"'
        in info_template
    )
