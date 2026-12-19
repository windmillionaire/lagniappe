"""HTTP contract tests for Automations routes and /process/automation-run OIDC wakeup."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

from bs4 import BeautifulSoup
from flask import render_template, render_template_string, session
from flask_wtf.csrf import generate_csrf
import pytest

from lagniappe.core.definitions import AI
from lagniappe.core.entities import Entities
from lagniappe.web import app, auth as web_auth
from lagniappe.web.routes.automations import main as automation_routes
from lagniappe.web.routes.process import main as process_routes


pytestmark = pytest.mark.http


@pytest.mark.parametrize(
    "case,expected_status",
    [
        ("unauthenticated", 401),
        ("wrong-issuer", 401),
        ("wrong-caller", 401),
        ("invalid-payload", 400),
        ("invalid-target", 400),
        ("legacy", 200),
        ("queue-outage", 503),
        ("valid", 200),
    ],
)
def test_process_automation_run_oidc_and_payload_contract(
    monkeypatch, case, expected_status
):
    monkeypatch.setattr(
        process_routes,
        "CONFIG",
        SimpleNamespace(INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL="tasks@example.test"),
    )
    verifier = Mock(
        return_value={
            "iss": (
                "https://evil.example"
                if case == "wrong-issuer"
                else "https://accounts.google.com"
            ),
            "email": (
                "other@example.test"
                if case == "wrong-caller"
                else "tasks@example.test"
            ),
        }
    )
    monkeypatch.setattr(process_routes.id_token, "verify_oauth2_token", verifier)

    wakeup_mock = Mock(return_value={"status": "started", "report_key": "rep-1"})
    if case == "queue-outage":
        wakeup_mock.side_effect = TimeoutError("enqueue failed")
        monkeypatch.setattr(process_routes.exceptions, "capture", Mock())
    monkeypatch.setattr(
        "lagniappe.core.tools.automations.runner.handle_scheduled_wakeup",
        wakeup_mock,
    )

    headers = {} if case == "unauthenticated" else {"Authorization": "Bearer test-oidc"}
    payload = (
        {"automation_key": "", "generation": "bad"}
        if case == "invalid-payload"
        else {"automation_key": "auto-key-1", "generation": 2, "is_hop": False}
    )
    if case == "valid":
        payload["target_run_at"] = "2026-01-02T08:00:00+00:00"
    elif case == "invalid-target":
        payload["target_run_at"] = "2026-01-02T08:00:00"

    with app.test_client() as client:
        response = client.post(
            "/process/automation-run",
            json=payload,
            headers=headers,
        )

    assert response.status_code == expected_status
    if case in {"valid", "legacy"}:
        body = response.get_json()
        assert body["success"] is True
        assert body["status"] == "started"
        wakeup_mock.assert_called_once_with(
            "auto-key-1", 2, is_hop=False,
            target_run_at=datetime(2026, 1, 2, 8, tzinfo=UTC) if case == "valid" else None,
        )
    elif case == "queue-outage":
        assert response.get_json() == {"success": False, "retry": True}
    else:
        wakeup_mock.assert_not_called()


def test_automations_routes_require_authenticated_user():
    with app.test_client() as client:
        for method, path in (
            ("GET", "/automations/some-key"),
            ("POST", "/automations/draft"),
            ("POST", "/automations"),
            ("POST", "/automations/nearby-places"),
            ("POST", "/automations/some-key/run"),
            ("DELETE", "/automations/some-key"),
        ):
            resp = client.open(path, method=method)
            assert resp.status_code in {302, 400, 401, 403}


def test_tools_report_ownership_allows_automation_creator_and_blocks_others():
    from lagniappe.web.routes.tools import main as tools_routes

    owner = SimpleNamespace(key="user-1")
    other = SimpleNamespace(key="user-2")
    automation_report = SimpleNamespace(
        origin="automation",
        properties=SimpleNamespace(
            parent=SimpleNamespace(key="automation-1"),
            user=SimpleNamespace(key="user-1"),
        ),
    )
    user_report = SimpleNamespace(
        origin="web",
        properties=SimpleNamespace(
            parent=SimpleNamespace(key="user-1"),
            user=SimpleNamespace(key="user-1"),
        ),
    )

    assert tools_routes._is_report_owner(automation_report, owner) is True
    assert tools_routes._is_report_owner(automation_report, other) is False
    assert tools_routes._is_report_owner(user_report, owner) is True
    assert tools_routes._is_report_owner(user_report, other) is False


def test_format_datetime_converts_utc_to_user_timezone(monkeypatch):
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    from lagniappe.web.start import formatters

    monkeypatch.setattr(
        formatters, "user_timezone", lambda: ZoneInfo("America/Los_Angeles")
    )
    utc_dt = datetime(2026, 11, 29, 19, 11, tzinfo=UTC)
    assert (
        formatters.format_datetime(utc_dt, today=datetime(2026, 11, 29).date())
        == "11:11 AM, Nov 29"
    )


def test_format_number_omits_decimals_for_whole_floats():
    from lagniappe.web.start import formatters

    assert formatters.format_number(None) == ""
    assert formatters.format_number("") == ""
    assert formatters.format_number(1990) == "1990"
    assert formatters.format_number(1990.0) == "1990"
    assert formatters.format_number(0.0) == "0"
    assert formatters.format_number(-0.0) == "0"
    assert formatters.format_number(-42.0) == "-42"
    assert formatters.format_number(4.5) == "4.50"
    assert formatters.format_number(3.14159) == "3.14"


def test_automation_templates_render_short_labels_and_image_input(monkeypatch):
    from google.cloud.datastore import Entity as DatastoreEntity, Key

    owner = SimpleNamespace(
        is_authenticated=True,
        is_active=True,
        is_public=False,
        is_demo_guest=False,
        is_admin=True,
        key=Key("users", 1, project="test-automations-http"),
        hash="userhash1",
        authorization_fingerprint="fp-1",
        access=lambda tier: tier in {AI.ASK, AI.CREATE},
        allowed=lambda _action, user=None: True,
        properties=SimpleNamespace(restrictions=SimpleNamespace(task=None)),
    )
    row = DatastoreEntity(Key("automations", 99, project="test-automations-http"))
    row["type"] = "automation"
    row["hash"] = "autohash99"
    automation = Entities.AUTOMATION(row)
    automation.kind = "automation"
    automation.name = "Identify Artwork"
    automation.prompt = "Identify the artist from the photo."
    automation.trigger = "manual"
    automation.inputs = {
        "types": ["location", "voice", "text", "image"],
        "text_placeholder": "Museum note",
        "keep_voice_file": True,
    }
    automation.execution_mode = "answer_only"
    automation.delivery = {"notify": True, "email_self": False, "skip_if_empty": False}
    automation.enabled = True
    automation.last_status = "idle"
    automation.properties.user._value = owner
    automation.allowed = lambda _action, user=None: True  # type: ignore[method-assign]

    monkeypatch.setattr("flask_login.utils._get_user", lambda: owner)
    with app.test_request_context("/"):
        form_html = render_template_string(
            '{% from "home/automations.html" import automation_config_fields, automation_item with context %}'
            '{{ automation_config_fields(prefix="auto", inputs_val=a.input_types) }}'
            '{{ automation_item(a) }}',
            a=automation,
        )
        detail_html = render_template(
            "automations/detail.html",
            automation=automation,
            runs=[],
            next_cursor=None,
            can_ask_ai=True,
            can_create_ai=True,
            can_auto_manual=True,
            can_auto_scheduled=True,
            email_available=False,
        )

    form_soup = BeautifulSoup(form_html, "html.parser")
    input_group = form_soup.select_one('[data-role="auto-input-fields"]')
    assert input_group is not None
    checkbox_labels = [
        label.select_one(":scope > span:last-child").get_text(strip=True)
        for label in input_group.select("label")
    ]
    assert checkbox_labels == ["Location", "Voice", "Text", "Image"]
    image_box = input_group.select_one('input[data-role="auto-input-image"]')
    assert image_box is not None
    assert image_box["value"] == "image"
    assert image_box.has_attr("checked")

    card = form_soup.select_one('[data-role="automation-item"]')
    assert card is not None
    card_text = card.get_text(" ", strip=True)
    for expected in ("Location", "Voice", "Text", "Image"):
        assert expected in card_text
    assert "Quick text" not in card_text
    assert "Voice memo" not in card_text

    detail_soup = BeautifulSoup(detail_html, "html.parser")
    view_root = detail_soup.select_one("[lp-view]")
    assert view_root is not None
    assert view_root["data-keep-voice-file"] == "true"
    assert "Location, Voice, Text, Image" in detail_html
    assert "Voice memo" not in detail_html
    assert "Quick text" not in detail_html


def test_automation_run_route_validates_image_and_voice_manifests(monkeypatch):
    from lagniappe.core.tools.automations import runner as automation_runner

    owner = SimpleNamespace(
        is_authenticated=True,
        is_active=True,
        is_public=False,
        is_demo_guest=False,
        key="user-1",
        access=lambda _tier: True,
    )
    automation = SimpleNamespace(
        urlsafe_key="auto-key-1",
        input_types=["image"],
        to_payload=lambda: {"key": "auto-key-1", "last_status": "running"},
    )
    captured: list[dict[str, object]] = []

    def fake_start(auto, user, **kwargs):
        captured.append(kwargs)
        has_image = any(
            rec.get("input_name") == automation_runner.IMAGE_UPLOAD_INPUT_NAME
            for rec in (kwargs.get("upload_manifest") or [])
        )
        if not has_image:
            from lagniappe.core import exceptions

            raise exceptions.ValidationError(
                "An image is required to run this automation."
            )
        return SimpleNamespace(urlsafe_key="rep-img-1"), True

    monkeypatch.setattr("flask_login.utils._get_user", lambda: owner)
    monkeypatch.setattr(web_auth, "current_user", owner)
    monkeypatch.setattr(
        web_auth, "_load_request_context", lambda **_kwargs: (owner, None)
    )
    monkeypatch.setattr(web_auth, "CONFIG", SimpleNamespace(AI_ENABLED=True))
    monkeypatch.setattr(automation_routes, "current_user", owner)
    monkeypatch.setattr(automation_routes, "CONFIG", SimpleNamespace(AI_ENABLED=True))
    monkeypatch.setattr(automation_routes, "authenticated_user", lambda: owner)
    monkeypatch.setattr(automation_routes, "_load_owned_automation", lambda _k: automation)
    monkeypatch.setattr(automation_routes.automation_runner, "start_automation_run", fake_start)

    with app.test_request_context("/"):
        csrf_token = generate_csrf()
        raw_csrf = session["csrf_token"]

    with app.test_client() as client:
        with client.session_transaction() as sess:
            sess["csrf_token"] = raw_csrf
        headers = {"X-CSRFToken": csrf_token}

        missing = client.post(
            "/automations/auto-key-1/run",
            json={"quick_text": "no image attached"},
            headers=headers,
        )
        assert missing.status_code == 400
        assert "image is required" in missing.get_json()["error"].lower()

        bad_type = client.post(
            "/automations/auto-key-1/run",
            json={
                "upload_manifest": [
                    {
                        "token": "tok-pdf",
                        "input_name": automation_runner.IMAGE_UPLOAD_INPUT_NAME,
                        "filename": "doc.pdf",
                        "content_type": "application/pdf",
                        "size": 256,
                    }
                ]
            },
            headers=headers,
        )
        assert bad_type.status_code == 400
        assert "Only image files" in bad_type.get_json()["error"]

        ok = client.post(
            "/automations/auto-key-1/run",
            json={
                "quick_text": "At SFMOMA",
                "upload_manifest": [
                    {
                        "token": "tok-voice",
                        "input_name": automation_runner.VOICE_UPLOAD_INPUT_NAME,
                        "filename": "voice.webm",
                        "content_type": "audio/webm",
                        "size": 1024,
                    },
                    {
                        "token": "tok-img",
                        "input_name": automation_runner.IMAGE_UPLOAD_INPUT_NAME,
                        "filename": "painting.jpg",
                        "content_type": "image/jpeg",
                        "size": 4096,
                    },
                ],
            },
            headers=headers,
        )
        assert ok.status_code == 200
        assert ok.get_json()["report_key"] == "rep-img-1"
        assert [r["input_name"] for r in captured[-1]["upload_manifest"]] == [
            automation_runner.VOICE_UPLOAD_INPUT_NAME,
            automation_runner.IMAGE_UPLOAD_INPUT_NAME,
        ]


@pytest.mark.http
def test_automation_endpoints_expose_deferred_operation_key_and_revision(
    monkeypatch, authenticated_http_client
):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from bs4 import BeautifulSoup
    from flask import session as flask_session
    from flask_wtf.csrf import generate_csrf
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe import CONFIG
    from lagniappe.core.definitions import Action
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.automations import runner as automation_runner
    from lagniappe.core.tools.database import automations as database_automations
    from lagniappe.core.tools.deferred_jobs.service import DeferredJobs
    from lagniappe.web import app as flask_app
    from lagniappe.web import auth as web_auth

    def _make_key(kind: str, entity_id: str, *, parent: Key | None = None) -> Key:
        if parent is not None:
            return Key(*parent.flat_path, kind, entity_id, project="test-auto-http")
        return Key(kind, entity_id, project="test-auto-http")

    def _ds_row(
        kind: str,
        entity_id: str,
        data: dict[str, object],
        *,
        parent: Key | None = None,
    ) -> DatastoreEntity:
        row = DatastoreEntity(key=_make_key(kind, entity_id, parent=parent))
        row.update(data)
        return row

    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    page_row = _ds_row(
        "instances",
        "page-admin-auto-op",
        {
            "type": "page",
            "name": "Admin",
            "hash": "page-hash-admin-auto-op",
            "active": True,
            "created": now,
            "modified": now,
        },
    )
    admin = Entities.USER(
        _ds_row(
            "users",
            "admin-auto-op",
            {
                "type": "user",
                "email": "admin-auto-op@example.invalid",
                "name": "Admin",
                "hash": "hash-admin-auto-op",
                "admin": True,
                "public": False,
                "demo_guest": False,
                "page": page_row.key,
                "created": now,
                "modified": now,
            },
        )
    )
    admin_page = Entities.PAGE(page_row)
    admin.attach({admin_page.key: admin_page}, resolved_keys={admin_page.key})

    report = Entities.REPORT(
        _ds_row(
            "instances",
            "report-auto-1",
            {
                "type": "report",
                "name": "Run report",
                "user": admin.key,
                "parent": admin.key,
                "status": "pending",
                "note": "Gathering tasks…",
                "created": now,
                "modified": now,
            },
        )
    )
    report.deferred_job = {"key": "op-key-42", "revision": 3}
    automation = Entities.AUTOMATION(
        _ds_row(
            "automations",
            "auto-op-1",
            {
                "type": "automation",
                "name": "Morning Digest",
                "hash": "auto-hash-1",
                "prompt": "Summarize tasks",
                "user": admin.key,
                "parent": admin.key,
                "trigger": "manual",
                "execution_mode": "answer_only",
                "enabled": True,
                "last_status": "running",
                "active_report_key": report.urlsafe_key,
                "created": now,
                "modified": now,
            },
            parent=admin.key,
        )
    )
    automation.properties.user._value = admin
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(admin, "access", lambda *_a, **_kw: True)
    monkeypatch.setattr(
        automation,
        "allowed",
        lambda action, user=None: action in {Action.VIEW, Action.EDIT, Action.DELETE},
    )

    by_key = {
        automation.urlsafe_key: automation,
        report.urlsafe_key: report,
    }
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        staticmethod(lambda key, **_kw: by_key.get(key)),
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        staticmethod(lambda *items, **_kw: list(items)),
    )
    monkeypatch.setattr(
        DeferredJobs,
        "statuses",
        staticmethod(
            lambda keys, _user: [
                {
                    "key": keys[0],
                    "revision": 5,
                    "phase_label": "Analyzing workspace",
                    "elapsed_seconds": 14,
                    "recovering": False,
                    "error": None,
                }
            ]
        ),
    )
    monkeypatch.setattr(
        automation_runner,
        "start_automation_run",
        lambda *_a, **_kw: (report, True),
    )
    monkeypatch.setattr(
        database_automations,
        "automation_reports",
        lambda *_a, **_kw: SimpleNamespace(results=[], next_cursor=None),
    )
    monkeypatch.setattr(
        web_auth, "_load_request_context", lambda *_a, **_kw: (admin, None)
    )
    with flask_app.test_request_context():
        csrf_token = generate_csrf()
        raw = flask_session["csrf_token"]
    client = authenticated_http_client(admin, session_values={"csrf_token": raw})
    headers = {"X-CSRFToken": csrf_token}

    # 1. POST /automations/<key>/run returns operation_key and operation_revision.
    res_run = client.post(
        f"/automations/{automation.urlsafe_key}/run",
        json={},
        headers=headers,
    )
    assert res_run.status_code == 200
    run_data = res_run.get_json()
    assert run_data["operation_key"] == "op-key-42"
    assert run_data["operation_revision"] == 3

    # 2. GET /automations/<key>/status includes operation.key and operation.revision.
    res_status = client.get(f"/automations/{automation.urlsafe_key}/status")
    assert res_status.status_code == 200
    status_data = res_status.get_json()
    assert status_data["operation"]["key"] == "op-key-42"
    assert status_data["operation"]["revision"] == 5

    # 3. GET /automations/<key> stamps data-operation-key and data-operation-revision on [lp-view].
    res_view = client.get(f"/automations/{automation.urlsafe_key}")
    assert res_view.status_code == 200
    soup = BeautifulSoup(res_view.get_data(as_text=True), "html.parser")
    view_el = soup.select_one("[lp-view]")
    assert view_el is not None
    assert view_el["data-operation-key"] == "op-key-42"
    assert view_el["data-operation-revision"] == "5"


@pytest.mark.http
def test_automations_targets_endpoint_passes_search_query(
    monkeypatch, authenticated_http_client
):
    from datetime import UTC, datetime
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.definitions import AI
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.automations import targets as automation_targets
    from lagniappe.web import auth as web_auth

    now = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
    page_row = DatastoreEntity(Key("instances", "page-t-1", project="test-auto-http"))
    page_row.update(
        {
            "type": "page",
            "name": "Casey",
            "hash": "pagehasht001",
            "active": True,
            "created": now,
            "modified": now,
        }
    )
    user_row = DatastoreEntity(Key("users", 1001, project="test-auto-http"))
    user_row.update(
        {
            "type": "user",
            "name": "Casey",
            "email": "casey@example.test",
            "hash": "userhasht001",
            "admin": True,
            "owner": True,
            "public": False,
            "demo_guest": False,
            "active": True,
            "ai_access": AI.CREATE.value,
            "page": page_row.key,
            "created": now,
            "modified": now,
        }
    )
    user = Entities.USER(user_row)
    page = Entities.PAGE(page_row)
    user.attach({page.key: page}, resolved_keys={page.key})
    user.access = AI.CREATE.implies  # type: ignore[method-assign]
    monkeypatch.setattr(
        web_auth, "_load_request_context", lambda *_a, **_kw: (user, None)
    )
    client = authenticated_http_client(user)

    queries = []

    def fake_search(_user, *, query="", limit=15):
        queries.append((query, limit))
        return [
            {
                "key": "flt-1",
                "kind": "filter",
                "name": "name has old",
                "group": "Saved Filters",
            }
        ]

    monkeypatch.setattr(automation_targets, "search_bindable_targets", fake_search)
    resp = client.get("/automations/targets?q=old")
    assert resp.status_code == 200
    assert resp.get_json() == {
        "ok": True,
        "targets": [
            {
                "key": "flt-1",
                "kind": "filter",
                "name": "name has old",
                "group": "Saved Filters",
            }
        ],
    }
    assert queries == [("old", 15)]


@pytest.mark.parametrize(
    "case,expected_status",
    [
        ("unauthenticated", 401),
        ("wrong-issuer", 401),
        ("wrong-caller", 401),
        ("unknown-key", 400),
        ("traversal-path", 400),
        ("leading-slash", 400),
        ("bad-visibility", 400),
        ("too-many-items", 400),
        ("transient-failure", 503),
        ("valid", 200),
    ],
)
def test_process_delete_blobs_oidc_validation_and_retry_contract(
    monkeypatch, case, expected_status
):
    from lagniappe.core.tools.database import blob_cleanup

    monkeypatch.setattr(
        process_routes,
        "CONFIG",
        SimpleNamespace(INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL="tasks@example.test"),
    )
    verifier = Mock(
        return_value={
            "iss": (
                "https://evil.example"
                if case == "wrong-issuer"
                else "https://accounts.google.com"
            ),
            "email": (
                "other@example.test"
                if case == "wrong-caller"
                else "tasks@example.test"
            ),
        }
    )
    monkeypatch.setattr(process_routes.id_token, "verify_oauth2_token", verifier)

    delete_mock = Mock(
        return_value=["transient gcs error"] if case == "transient-failure" else []
    )
    monkeypatch.setattr(blob_cleanup, "delete_blobs", delete_mock)
    monkeypatch.setattr(process_routes.exceptions, "capture", Mock())

    payloads = {
        "unknown-key": {"private_paths": ["a.txt"], "extra": True},
        "traversal-path": {"private_paths": ["files/../secret.txt"]},
        "leading-slash": {"public_paths": ["/leading.png"]},
        "bad-visibility": {
            "generation_deletes": [
                {"path": "temp/a.txt", "visibility": "internal", "generation": 1}
            ]
        },
        "too-many-items": {
            "private_paths": [
                f"files/f-{i}.bin"
                for i in range(blob_cleanup.BLOB_DELETE_MAX_TASK_ITEMS + 1)
            ]
        },
    }
    payload = payloads.get(
        case,
        {
            "private_paths": ["files/a.bin"],
            "public_paths": ["public/b.jpg"],
            "generation_deletes": [
                {"path": "temp/c.png", "visibility": "private", "generation": 17}
            ],
        },
    )
    headers = {} if case == "unauthenticated" else {"Authorization": "Bearer test-oidc"}

    with app.test_client() as client:
        response = client.post("/process/delete-blobs", json=payload, headers=headers)

    assert response.status_code == expected_status
    if case == "valid":
        assert response.get_json() == {"success": True}
        delete_mock.assert_called_once_with(
            ["files/a.bin"],
            ["public/b.jpg"],
            generation_deletes=[
                {"path": "temp/c.png", "visibility": "private", "generation": 17}
            ],
            allow_async=False,
        )
    elif case == "transient-failure":
        assert response.get_json() == {"success": False, "retry": True}
        delete_mock.assert_called_once()
    else:
        delete_mock.assert_not_called()


def test_automation_item_renders_delete_control_only_when_allowed(monkeypatch):
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.definitions import Action

    owner = SimpleNamespace(
        is_authenticated=True,
        is_active=True,
        is_public=False,
        is_demo_guest=False,
        key="user-1",
        hash="owner-hash",
        timezone="UTC",
        access=lambda _tier: True,
    )
    raw = DatastoreEntity(Key("automation", 99, project="test-project"))
    raw.update({"type": "automation", "name": "Morning Digest"})
    automation = Entities.AUTOMATION(raw)
    automation.name = "Morning Digest"
    automation.prompt = "Summarize tasks"
    automation.trigger = "manual"
    automation.inputs = {"types": []}
    automation.execution_mode = "answer_only"
    automation.delivery = {"notify": False, "email_self": False, "skip_if_empty": False}
    automation.enabled = True
    automation.last_status = "idle"
    automation.properties.user._value = owner

    monkeypatch.setattr("flask_login.utils._get_user", lambda: owner)

    automation.allowed = lambda action, user=None: True  # type: ignore[method-assign]
    with app.test_request_context("/"):
        allowed_html = render_template_string(
            '{% from "home/automations.html" import automation_item with context %}'
            "{{ automation_item(a) }}",
            a=automation,
        )
    soup = BeautifulSoup(allowed_html, "html.parser")
    card = soup.select_one('[data-role="automation-item"]')
    assert card is not None
    assert card.has_attr("lp-entity")
    assert card["data-kind"] == "automation"
    assert card["data-key"] == automation.urlsafe_key
    assert card.has_attr("data-fingerprint")
    delete_btn = card.select_one("button[lp-delete]")
    assert delete_btn is not None
    assert delete_btn["aria-label"] == "Delete Morning Digest"

    automation.allowed = lambda action, user=None: action is not Action.DELETE  # type: ignore[method-assign]
    with app.test_request_context("/"):
        denied_html = render_template_string(
            '{% from "home/automations.html" import automation_item with context %}'
            "{{ automation_item(a) }}",
            a=automation,
        )
    denied_soup = BeautifulSoup(denied_html, "html.parser")
    assert denied_soup.select_one("button[lp-delete]") is None
