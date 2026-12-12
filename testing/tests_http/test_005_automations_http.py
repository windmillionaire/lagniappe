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
