"""HTTP contract tests for Automations routes and /process/automation-run OIDC wakeup."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from lagniappe.web import app
from lagniappe.web.routes.process import main as process_routes


pytestmark = pytest.mark.http


@pytest.mark.parametrize(
    "case,expected_status",
    [
        ("unauthenticated", 401),
        ("wrong-issuer", 401),
        ("wrong-caller", 401),
        ("invalid-payload", 400),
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

    with app.test_client() as client:
        response = client.post(
            "/process/automation-run",
            json=payload,
            headers=headers,
        )

    assert response.status_code == expected_status
    if case == "valid":
        body = response.get_json()
        assert body["success"] is True
        assert body["status"] == "started"
        wakeup_mock.assert_called_once_with("auto-key-1", 2, is_hop=False)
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
