"""Offline HTTP contract tests for home, analytics, tools, reports, and manual routes.

Downshifted from ``002_home`` E2E modules so pure HTTP validation, permission
matrices, analytics/clear endpoints, report detail SSR, manual prose/discovery
contracts, and bulk-delete ownership checks run without Chromium or live cloud I/O.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone, UTC
from io import BytesIO
import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

from bs4 import BeautifulSoup, Tag
from flask import render_template_string
from flask_login import login_user
from google.cloud import datastore
import pytest

from lagniappe import CONFIG
from lagniappe.core.definitions import AI, General, Levels
from lagniappe.core.definitions.manual import MANUAL_SECTIONS
from lagniappe.core.entities import Entities
from lagniappe.core.entities.ai_report import AIReport, REPORT_FORMAT_VERSION
from lagniappe.core.entities.user import User as UserEntity
from lagniappe.core.tools import cache
from lagniappe.core.tools.ai import external_operations, report_history
from lagniappe.core.tools.ai.reporting import uploads as report_uploads
from lagniappe.core.tools.ai.reporting.execution import ledger as report_ledger
from lagniappe.core.tools.database import agent_api as agent_api_store
from lagniappe.core.tools.database import analytics as analytics_database
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import utility as database_utility
from lagniappe.core.tools.deferred_jobs.service import DeferredJobs
from lagniappe.core.tools.email.notifications import presence as notification_presence
from lagniappe.core.tools.email.notifications.links import absolute_url
from lagniappe.core.tools.site import public_pages
from lagniappe.web import app
from lagniappe.web import auth as web_auth
from lagniappe.web import responses as web_responses
from lagniappe.web.routes.analytics import main as analytics_routes
from lagniappe.web.routes.tools import main as tools_routes
from lagniappe.web.routes.users import login as login_routes


pytestmark = pytest.mark.http


@pytest.fixture(autouse=True)
def _stub_site_activity_presence(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent after-request presence pings from attempting live Redis writes."""
    monkeypatch.setattr(
        notification_presence,
        "record_site_activity",
        lambda *_args, **_kwargs: None,
    )


def _patch_entity_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        UserEntity,
        "urlsafe_key",
        property(lambda self: getattr(self, "_test_urlsafe_key", "user-key")),
    )
    monkeypatch.setattr(
        UserEntity,
        "key",
        property(lambda self: getattr(self, "_test_key", self.urlsafe_key)),
    )
    monkeypatch.setattr(
        AIReport,
        "urlsafe_key",
        property(lambda self: getattr(self, "_test_urlsafe_key", "report-key")),
    )
    monkeypatch.setattr(
        AIReport,
        "key",
        property(lambda self: getattr(self, "_test_key", self.urlsafe_key)),
    )


def _make_user(
    *,
    email: str = "owner@example.test",
    name: str = "Owner",
    user_hash: str = "owner-hash",
    urlsafe_key: str = "owner-key",
    page_key: str = "owner-page-key",
    is_admin: bool = True,
    is_owner: bool = True,
    is_public: bool = False,
    ai_access: AI = AI.CREATE,
    permissions: dict[str, str] | None = None,
) -> UserEntity:
    user = UserEntity(testing=True)
    user._db = {
        "email": email,
        "name": name,
        "hash": user_hash,
        "admin": is_admin,
        "owner": is_owner,
        "public": is_public,
        "ai_access": ai_access.name,
        "permissions": json.dumps(permissions or {}),
    }
    user._test_urlsafe_key = urlsafe_key  # type: ignore[attr-defined]
    user._test_key = datastore.Key("User", urlsafe_key, project="test-project")  # type: ignore[attr-defined]
    user._test_page = SimpleNamespace(  # type: ignore[attr-defined]
        urlsafe_key=page_key,
        key=datastore.Key("Page", page_key, project="test-project"),
    )
    user.properties.page._value = user._test_page  # type: ignore[attr-defined]
    user.properties.groups._value = []  # type: ignore[attr-defined]
    return user


def _make_report(
    owner: UserEntity,
    *,
    urlsafe_key: str = "report-key-1",
    name: str = "Test Report",
    status: str = "ready",
    pending: bool = False,
    origin: str = "web",
    summary: str | None = "Saved report summary.",
    instructions: str | None = None,
    proposal: Any = None,
    result: Any = None,
    error: str | None = None,
    inbound_manifest: dict[str, Any] | None = None,
    deferred_job: Any = None,
    format_version: int | None = REPORT_FORMAT_VERSION,
    input_files: list[Any] | None = None,
    extra_db: dict[str, Any] | None = None,
) -> AIReport:
    report = AIReport(testing=True)
    report._db = {
        "name": name,
        "hash": f"hash-{urlsafe_key}",
        "kind": "report",
        "origin": origin,
        "parent": owner.key,
        "user": owner.key,
    }
    report._test_urlsafe_key = urlsafe_key  # type: ignore[attr-defined]
    report._test_key = datastore.Key("Report", urlsafe_key, project="test-project")  # type: ignore[attr-defined]
    report.properties.parent._value = owner  # type: ignore[attr-defined]
    report.properties.user._value = owner  # type: ignore[attr-defined]
    report.properties.input_files._value = list(input_files or [])  # type: ignore[attr-defined]
    if format_version is not None:
        report.format_version = format_version
    report.instructions = instructions
    report.inbound_manifest = inbound_manifest
    report.status = status
    report.pending = pending
    report.summary = summary
    report.error = error
    report.proposal = proposal
    report.result = result
    report.deferred_job = deferred_job
    if extra_db:
        report._db.update(extra_db)
    report._operation_status = None
    return report


def _csrf_token(client) -> str:
    response = client.get("/l/token")
    assert response.status_code == 200
    return response.get_data(as_text=True)


def _normalize_text(soup: Tag) -> str:
    return " ".join(soup.get_text(" ").split())


# ---------------------------------------------------------------------------
# 002c_home_categories downshift
# ---------------------------------------------------------------------------


def test_retired_initial_prompt_request_cannot_create_category(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    """POST /categories/create rejects retired Initial Prompt requests with 422."""
    _patch_entity_keys(monkeypatch)
    owner = _make_user()
    client = authenticated_http_client(owner)
    token = _csrf_token(client)

    response = client.post(
        "/categories/create",
        data={
            "role": "explain",
            "generate": "on",
            "user_description": "A cached Initial Prompt preview request",
        },
        headers={"X-CSRFToken": token, "X-Lagniappe-Request": "true"},
    )

    assert response.status_code == 422
    assert response.get_data(as_text=True) == "Initial Prompt is no longer available."


# ---------------------------------------------------------------------------
# 002e_home_starred downshift
# ---------------------------------------------------------------------------


def test_toggle_star_rejects_inaccessible_and_missing_targets(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    """PATCH /l/toggle-star/<key> returns 403 for inaccessible and 404 for missing targets."""
    _patch_entity_keys(monkeypatch)
    restricted = _make_user(
        email="restricted-star@example.test",
        urlsafe_key="restricted-star-key",
        page_key="restricted-star-page",
        is_admin=False,
        is_owner=False,
    )
    starred_keys: set[str] = set()
    save_calls: list[str] = []
    monkeypatch.setattr(restricted, "save", lambda: save_calls.append("saved"))
    monkeypatch.setattr(
        restricted.properties,
        "starred",
        SimpleNamespace(
            keys=starred_keys,
            add=lambda entity: starred_keys.add(entity.key) or True,
            delete_starred_keys=lambda keys: starred_keys.difference_update(keys),
        ),
    )

    inaccessible_category = SimpleNamespace(
        key="cat-inaccessible-key",
        urlsafe_key="cat-inaccessible-key",
        allowed=lambda _action, user=None: False,
    )
    monkeypatch.setattr(
        database_get,
        "datastore_key",
        lambda raw: raw if raw == "cat-inaccessible-key" else None,
    )
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda key, **_kw: inaccessible_category if key == "cat-inaccessible-key" else None,
    )

    client = authenticated_http_client(restricted)
    token = _csrf_token(client)
    headers = {"X-CSRFToken": token, "X-Lagniappe-Request": "true"}

    forbidden = client.patch("/l/toggle-star/cat-inaccessible-key", headers=headers)
    assert forbidden.status_code == 403
    assert starred_keys == set()
    assert save_calls == []

    missing = client.patch("/l/toggle-star/not-a-real-star-target", headers=headers)
    assert missing.status_code == 404
    assert starred_keys == set()
    assert save_calls == []

    # Removing an already-stored inaccessible target still succeeds without re-checking VIEW.
    starred_keys.add("cat-inaccessible-key")
    unstar = client.patch("/l/toggle-star/cat-inaccessible-key", headers=headers)
    assert unstar.status_code == 200
    assert unstar.get_json() == {"starred": False, "count": 0}
    assert starred_keys == set()
    assert len(save_calls) == 1


# ---------------------------------------------------------------------------
# 002f_home_directory (analytics & manual SSR) downshifts
# ---------------------------------------------------------------------------


def test_analytics_excludes_internal_requests(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    """POST /analytics/track ignores internal API/MCP/l/analytics paths and saves user paths."""
    _patch_entity_keys(monkeypatch)
    owner = _make_user()
    monkeypatch.setattr(CONFIG, "ANALYTICS", True)
    saved_events: list[dict[str, object]] = []
    monkeypatch.setattr(
        analytics_database,
        "create_event",
        lambda data: saved_events.append(dict(data)),
    )
    monkeypatch.setattr(analytics_routes, "load_session_user_root", lambda: owner)

    client = authenticated_http_client(owner)
    token = _csrf_token(client)
    ignored = [
        "/api",
        "/api/v1/tools/get_entity",
        "/mcp",
        "/mcp/tools",
        "/l",
        "/l/poll",
        "/l/update",
        "/analytics/",
    ]
    included = ["/", "/pages/example", "/tools/api-plan/example", "/links"]

    statuses = [
        client.post(
            "/analytics/track",
            json={"action": "update", "path": path, "page_title": "internal-check"},
            headers={"X-CSRFToken": token, "X-Lagniappe-Request": "true"},
        ).status_code
        for path in ignored + included
    ]

    assert statuses == [200] * (len(ignored) + len(included))
    assert sorted(str(event["path"]) for event in saved_events) == sorted(included)


def test_analytics_ai_operation_diagnostics_and_clear_all(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    """AI diagnostic JSON excludes private payloads, 404s on missing jobs, and clear-all spares activity."""
    _patch_entity_keys(monkeypatch)
    owner = _make_user()
    non_admin = _make_user(
        email="viewer@example.test",
        urlsafe_key="viewer-key",
        page_key="viewer-page",
        is_admin=False,
        is_owner=False,
    )
    monkeypatch.setattr(CONFIG, "AI_OBSERVABILITY", True)
    monkeypatch.setattr(CONFIG, "ANALYTICS", True)

    now = datetime.now(UTC)
    telemetry_id = "analytics-telemetry-1"
    measured_job_id = "job-measured-1"
    execution_job_id = "job-execution-1"
    operations = [
        {
            "key": measured_job_id,
            "type": "report-organize",
            "status": "succeeded",
            "telemetry_id": telemetry_id,
            "input_refs": {"report": {"kind": "report", "id": "report-ref-1"}},
            "created": now,
            "updated": now,
        },
        {
            "key": execution_job_id,
            "type": "report-execution",
            "status": "succeeded",
            "telemetry_id": "exec-telemetry-1",
            "input_refs": {"report": {"kind": "report", "id": "report-ref-1"}},
            "created": now,
            "updated": now,
        },
    ]
    ai_records = [
        {
            "correlation_id": f"correlation-{telemetry_id}",
            "telemetry_id": telemetry_id,
            "created": now,
            "updated": now,
            "workflow": "organize",
            "stage": "planning",
            "prompt_contract_id": "organize-report",
            "prompt_contract_version": 1,
            "state": "complete",
            "active_provider_stage": "structured_final",
            "resolved_model": "managed-test-model",
            "success": True,
            "provider_requests": 4,
            "provider_responses": 4,
            "tool_rounds": 2,
            "calls_per_round": [1, 3],
            "tool_calls": 4,
            "tool_names": [
                "get_entity",
                "get_guidelines",
                "get_guidelines",
                "get_guidelines",
            ],
            "prompt_tokens": 31558,
            "cached_tokens": 7847,
            "output_tokens": 1118,
            "thought_tokens": 1900,
            "total_tokens": 34576,
            "duration_ms": 29991,
            "empty_response_retries": 0,
            "exact_call_cache_hits": 0,
            "outcome": "local_repair",
            "private_payload": "must not be exported",
        }
    ]

    monkeypatch.setattr(
        database_utility,
        "site_fingerprints",
        lambda paths, **_kw: {path: "site-fp-1" for path in paths},
    )
    monkeypatch.setattr(DeferredJobs, "recent", lambda limit=250: list(operations))
    monkeypatch.setattr(
        analytics_database,
        "ai_observability_records",
        lambda **_kwargs: list(ai_records),
    )

    deleted_activity = Mock(side_effect=AssertionError("AI clear must not delete activity events"))
    monkeypatch.setattr(analytics_database, "delete_events", deleted_activity)
    ai_clear_calls: list[object] = []
    job_clear_calls: list[object] = []
    monkeypatch.setattr(
        analytics_database,
        "delete_ai_observability",
        lambda before=None, batch_size=500: ai_clear_calls.append(before) or 1,
    )
    monkeypatch.setattr(
        DeferredJobs,
        "delete_terminal",
        lambda before=None: job_clear_calls.append(before) or 2,
    )

    # Non-admin receives 403 on diagnostics and AI clear.
    viewer_client = authenticated_http_client(non_admin)
    viewer_token = _csrf_token(viewer_client)
    assert viewer_client.get(
        "/analytics/?period=7d&tab=ai", headers={"X-Lagniappe-Request": "true"},
    ).status_code == 403
    viewer_diag = viewer_client.get(
        f"/analytics/ai/operations/{measured_job_id}.json",
        headers={"X-Lagniappe-Request": "true"},
    )
    assert viewer_diag.status_code == 403, viewer_diag.get_data(as_text=True)
    assert (
        viewer_client.delete(
            "/analytics/ai/clear/all",
            headers={"X-CSRFToken": viewer_token, "X-Lagniappe-Request": "true"},
        ).status_code
        == 403
    )

    owner_client = authenticated_http_client(owner)
    owner_token = _csrf_token(owner_client)

    execution_resp = owner_client.get(
        f"/analytics/ai/operations/{execution_job_id}.json"
    )
    assert execution_resp.status_code == 200
    assert "no-store" in execution_resp.headers.get("Cache-Control", "")
    execution_data = execution_resp.get_json()
    assert execution_data["operation"]["status"] == "succeeded"
    assert execution_data["ai_generations"] == []

    measured_resp = owner_client.get(
        f"/analytics/ai/operations/{measured_job_id}.json"
    )
    assert measured_resp.status_code == 200
    measured_data = measured_resp.get_json()
    assert measured_data["job_id"] == measured_job_id
    assert measured_data["operation"]["input_refs"]["report"]["id"] == "report-ref-1"
    assert len(measured_data["ai_generations"]) == 1
    assert measured_data["ai_generations"][0]["calls_per_round"] == [1, 3]
    assert "must not be exported" not in str(measured_data)

    # The job succeeded, but its last telemetry write was lost. Remove the
    # orphaned attempt from the live table and mark it interrupted in JSON.
    operations[0].update(type="report-ai", attempt=1)
    ai_records[0].update(
        state="running", deferred_job_type="report-ai", deferred_job_attempt=1,
    )
    ai_view = owner_client.get("/analytics/?tab=ai")
    assert ai_view.status_code == 200
    ai_soup = BeautifulSoup(ai_view.data, "html.parser")
    assert ai_soup.select_one('[data-role="ai-run"][data-operation-status="succeeded"]')
    inflight = ai_soup.select_one('[data-role="ai-inflight"]')
    assert inflight is not None and "No AI generations are currently in flight" in _normalize_text(inflight)
    exported = owner_client.get(f"/analytics/ai/operations/{measured_job_id}.json").get_json()
    assert exported["operation"]["status"] == "succeeded"
    assert exported["ai_generations"][0]["state"] == "interrupted"

    missing_resp = owner_client.get("/analytics/ai/operations/missing-job.json")
    assert missing_resp.status_code == 404

    cleared = owner_client.delete(
        "/analytics/ai/clear/all",
        headers={"X-CSRFToken": owner_token, "X-Lagniappe-Request": "true"},
    )
    assert cleared.status_code == 200
    cleared_data = cleared.get_json()
    assert cleared_data["dataset"] == "ai"
    assert cleared_data["deleted"] == 1
    assert cleared_data["jobs_deleted"] == 2
    assert ai_clear_calls == [None]
    assert job_clear_calls == [None]
    deleted_activity.assert_not_called()


def test_analytics_ai_recent_runs_labels_and_hides_succeeded_email_ingest(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    """Recent Runs uses clear labels for document generation and email plans and hides succeeded email-ingest rows."""
    _patch_entity_keys(monkeypatch)
    owner = _make_user()
    monkeypatch.setattr(CONFIG, "AI_OBSERVABILITY", True)
    monkeypatch.setattr(CONFIG, "ANALYTICS", False)

    now = datetime.now(UTC)
    operations = [
        {
            "key": "job-doc-text",
            "type": "document-ai",
            "status": "succeeded",
            "source_widget": "document-ai:text",
            "telemetry_id": "tel-doc-text",
            "input_refs": {},
            "created_at": now.isoformat(),
        },
        {
            "key": "job-doc-image",
            "type": "document-ai",
            "status": "succeeded",
            "source_widget": "document-ai:image",
            "telemetry_id": "tel-doc-image",
            "input_refs": {},
            "created_at": now.isoformat(),
        },
        {
            "key": "job-email-plan",
            "type": "report-ai",
            "status": "succeeded",
            "operation_id": "ai-email/report/abc123",
            "telemetry_id": "tel-email-plan",
            "input_refs": {"report": {"kind": "report", "id": "report-email-1"}},
            "created_at": now.isoformat(),
        },
        {
            "key": "job-web-report",
            "type": "report-ai",
            "status": "succeeded",
            "operation_id": "web-op-1",
            "telemetry_id": "tel-web-report",
            "input_refs": {"report": {"kind": "report", "id": "report-web-1"}},
            "created_at": now.isoformat(),
        },
        {
            "key": "job-email-ingest-ok",
            "type": "email-ingest",
            "status": "succeeded",
            "operation_id": "ai-email/ingest/abc123",
            "telemetry_id": "tel-ingest-ok",
            "input_refs": {},
            "created_at": now.isoformat(),
        },
        {
            "key": "job-email-ingest-failed",
            "type": "email-ingest",
            "status": "failed",
            "operation_id": "ai-email/ingest/def456",
            "telemetry_id": "tel-ingest-failed",
            "input_refs": {},
            "created_at": now.isoformat(),
        },
    ]
    monkeypatch.setattr(
        database_utility,
        "site_fingerprints",
        lambda paths, **_kw: {path: "site-fp-1" for path in paths},
    )
    monkeypatch.setattr(DeferredJobs, "recent", lambda limit=250: list(operations))
    monkeypatch.setattr(
        analytics_database,
        "ai_observability_records",
        lambda **_kwargs: [],
    )

    owner_client = authenticated_http_client(owner)
    resp = owner_client.get("/analytics/?tab=ai")
    assert resp.status_code == 200
    soup = BeautifulSoup(resp.data, "html.parser")
    runs = {
        node["data-job-id"]: _normalize_text(node.select_one("summary span.font-semibold"))
        for node in soup.select('[data-role="ai-run"]')
    }
    assert runs == {
        "job-doc-text": "Document Text Generation",
        "job-doc-image": "Document Image Generation",
        "job-email-plan": "Email Plan",
        "job-web-report": "Report",
        "job-email-ingest-failed": "Email Ingest",
    }


def test_analytics_track_enriches_geo_ua_daily_hash_and_clamps_engagement(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    """POST /analytics/track enriches coarse geo/UA/daily hash without storing PII and clamps metrics."""
    monkeypatch.setattr(CONFIG, "ANALYTICS", True)
    saved_events: list[dict[str, object]] = []
    monkeypatch.setattr(
        analytics_database,
        "create_event",
        lambda data: saved_events.append(dict(data)),
    )
    monkeypatch.setattr(analytics_routes, "load_session_user_root", lambda: None)

    token = _csrf_token(http_client)
    ua = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36"
    )
    headers = {
        "X-CSRFToken": token,
        "X-Lagniappe-Request": "true",
        "X-AppEngine-Country": "US",
        "X-AppEngine-Region": "ca",
        "X-Forwarded-For": "203.0.113.42, 10.0.0.1",
        "User-Agent": ua,
    }
    resp = http_client.post(
        "/analytics/track",
        json={
            "action": "public_view",
            "path": "/public/why-not-react",
            "query": "?utm_source=hn",
            "page_title": "Why Not React?",
            "referrer": "https://news.ycombinator.com/item?id=12345",
            "color_scheme": "dark",
            "viewport": "desktop",
            "read_seconds": 145,
            "scroll_depth": 140,
            "ttfb_ms": 85,
            "lcp_ms": 420,
            "toc_clicks": 2,
            "outbound_clicks": 1,
        },
        headers=headers,
    )
    assert resp.status_code == 200
    assert len(saved_events) == 1
    event = saved_events[0]
    assert event["country"] == "US"
    assert event["region"] == "ca"
    assert event["device_type"] == "Desktop"
    assert event["browser"] == "Chrome"
    assert event["os_family"] == "macOS"
    assert event["color_scheme"] == "dark"
    assert event["viewport"] == "desktop"
    assert event["read_seconds"] == 145
    assert event["scroll_depth"] == 100
    assert event["ttfb_ms"] == 85
    assert event["lcp_ms"] == 420
    assert event["toc_clicks"] == 2
    assert event["outbound_clicks"] == 1
    assert isinstance(event["visitor_hash"], str) and len(event["visitor_hash"]) == 16
    assert "203.0.113.42" not in str(event)
    assert "AppleWebKit" not in str(event)

    # Same IP + UA on the same day produces the same daily hash; a different IP does not.
    http_client.post(
        "/analytics/track",
        json={"action": "public_view", "path": "/public/why-not-react"},
        headers=headers,
    )
    http_client.post(
        "/analytics/track",
        json={"action": "public_view", "path": "/public/why-not-react"},
        headers={**headers, "X-Forwarded-For": "198.51.100.7"},
    )
    assert saved_events[1]["visitor_hash"] == saved_events[0]["visitor_hash"]
    assert saved_events[2]["visitor_hash"] != saved_events[0]["visitor_hash"]


def test_analytics_create_event_indexes_only_created(
    monkeypatch: pytest.MonkeyPatch,
):
    """Datastore analytics writes exclude all non-created fields from indexes."""
    created_calls: list[tuple[object, tuple[str, ...]]] = []

    class _FakeEntity(dict):
        pass

    class _FakeDatastore:
        def key(self, kind):
            return datastore.Key(kind, project="test-project")

        def allocate_ids(self, incomplete_key, count):
            return [datastore.Key(incomplete_key.kind, 42, project="test-project")] * count

        def entity(self, *, key, exclude_from_indexes=()):
            created_calls.append((key, tuple(exclude_from_indexes)))
            return _FakeEntity()

        def put(self, entity):
            return entity

    monkeypatch.setattr(
        analytics_database,
        "DATA",
        SimpleNamespace(datastore=_FakeDatastore()),
    )
    analytics_database.create_event(
        {
            "created": datetime.now(UTC),
            "action": "public_view",
            "path": "/public/why-not-react",
            "referrer": "https://news.ycombinator.com/",
            "read_seconds": 120,
        }
    )

    assert len(created_calls) == 1
    excluded = set(created_calls[0][1])
    assert "created" not in excluded
    assert {"urlsafe_key", "action", "path", "referrer", "read_seconds"}.issubset(excluded)


@pytest.mark.parametrize("period,days", [("today", 1), ("7d", 7), ("30d", 30)])
def test_analytics_timeline_uses_query_calendar_days_and_only_views(period, days):
    now = datetime(2026, 12, 11, 12, tzinfo=UTC)
    start = now.replace(hour=0) - timedelta(days=days - 1)
    assert analytics_routes._period_start(period, now) == start
    assert analytics_routes._period_start(period, now.replace(hour=0)) == start
    events = [
        {"action": "public_view", "created": start},
        {"action": "login", "created": start + timedelta(minutes=1)},
        {"action": "view", "created": now},
    ]
    dashboard = analytics_routes._dashboard(events, period=period, now=now)
    assert dashboard["timeline"][0]["public_count"] == 1
    assert sum(row["count"] for row in dashboard["timeline"]) == 2
    timeline, _ = analytics_routes._build_timeline(events, "all", now)
    assert sum(row["count"] for row in timeline) == 2


def test_analytics_non_view_actions_only_contribute_to_activity():
    now = datetime(2026, 12, 11, 12, tzinfo=UTC)
    events = [
        {
            "action": action,
            "created": now,
            "route_prefix": "pages",
            "path": "/pages/edited",
            "visitor_hash": "editor",
            "referrer": "https://external.example/",
            "read_seconds": 92,
            "scroll_depth": 80,
            "ttfb_ms": 200,
            "lcp_ms": 500,
            "toc_clicks": 2,
            "outbound_clicks": 1,
        }
        for action in ("create", "update", "delete")
    ]
    dashboard = analytics_routes._dashboard(events, period="today", now=now)
    assert dashboard["total"] == 3
    assert [(g["prefix"], g["count"]) for g in dashboard["groups"]] == [("pages", 3)]
    assert dashboard["page_views"] == dashboard["public_views"] == 0
    assert dashboard["timeline_max"] == 0
    assert dashboard["avg_daily_visitors"] == 0
    assert dashboard["top_pages"] == []
    assert dashboard["top_referrers"] == []
    assert dashboard["engagement"]["samples"] == 0
    assert dashboard["engagement"]["toc_clicks"] == 0
    assert dashboard["engagement"]["outbound_clicks"] == 0
    assert dashboard["performance"]["samples"] == 0


def test_analytics_legacy_views_match_summary_timeline_and_rankings():
    now = datetime(2026, 12, 11, 12, tzinfo=UTC)
    page = {"created": now, "path": "/pages/example"}
    events = [page, {**page, "action": ""}, {**page, "action": "public_view"}]
    dashboard = analytics_routes._dashboard(events, period="today", now=now)
    assert dashboard["page_views"] == 2
    assert dashboard["public_views"] == 1
    assert dashboard["timeline"][12]["count"] == 3
    assert dashboard["timeline"][12]["public_count"] == 1
    assert dashboard["top_pages"][0]["count"] == 3


@pytest.mark.parametrize("period,days", [("today", 1), ("7d", 7), ("30d", 30)])
def test_analytics_daily_hashes_count_once_per_day_and_page(period, days):
    now = datetime(2026, 12, 11, 12, tzinfo=UTC)
    events = [
        {
            "action": "public_view",
            "created": now - timedelta(days=offset),
            "visitor_hash": f"daily-{offset}",
            "path": path,
        }
        for offset in range(days)
        for path in ("/daily", "/daily", "/other")
    ]
    dashboard = analytics_routes._dashboard(events, period=period, now=now)
    assert dashboard["avg_daily_visitors"] == 1
    assert [page["avg_daily_visitors"] for page in dashboard["top_pages"]] == [1, 1]


def test_analytics_visitor_averages_include_quiet_days_and_use_utc():
    now = datetime(2026, 12, 11, 12, tzinfo=UTC)
    first = datetime(2026, 12, 8, 1, tzinfo=UTC)
    view = {"action": "view", "user_hash": "legacy", "path": "/one"}
    events = [
        {**view, "created": first},
        {**view, "created": first.astimezone(timezone(timedelta(hours=-8)))},
        {**view, "created": first + timedelta(days=1)},
        {**view, "created": first, "path": "/two"},
        {"action": "login", "user_hash": "login-only", "created": now},
        {"action": "view", "created": now, "path": "/one"},
        {"action": "view", "visitor_hash": "undated", "path": "/one"},
    ]
    week = analytics_routes._dashboard(events, period="7d", now=now)
    assert week["avg_daily_visitors"] == 2 / 7
    assert [page["avg_daily_visitors"] for page in week["top_pages"]] == [2 / 7, 1 / 7]
    assert week["known_users"] == 2
    history = analytics_routes._dashboard(events, period="all", now=now)
    assert history["avg_daily_visitors"] == 2 / 4
    assert analytics_routes._dashboard([], period="all", now=now)["avg_daily_visitors"] == 0


def test_analytics_visitor_averages_at_query_limit_require_a_complete_period():
    now = datetime(2026, 12, 11, 12, tzinfo=UTC)
    limit = analytics_routes.QUERY_LIMIT
    events = [{"action": "view", "visitor_hash": "same", "created": now}] * limit
    complete = analytics_routes._dashboard(events, period="today", now=now, exact_total=limit)
    assert complete["avg_daily_visitors"] == 1
    assert not complete["limited"]
    for total in (None, limit + 1):
        sample = analytics_routes._dashboard(events, period="today", now=now, exact_total=total)
        assert sample["limited"]
        assert sample["avg_daily_visitors"] is None
        assert sample["top_pages"][0]["avg_daily_visitors"] is None


# @template analytics/index.html::site_activity
# @template analytics/index.html::top_pages
def test_analytics_dashboard_tabs_engagement_referrers_timeline_and_exact_count(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    """GET /analytics/ renders tabs, engagement/RUM metrics, referrers, audience, and exact totals."""
    _patch_entity_keys(monkeypatch)
    owner = _make_user()
    monkeypatch.setattr(CONFIG, "ANALYTICS", True)
    monkeypatch.setattr(CONFIG, "AI_OBSERVABILITY", True)
    monkeypatch.setattr(
        database_utility,
        "site_fingerprints",
        lambda paths, **_kw: {path: "site-fp-1" for path in paths},
    )
    jobs = Mock(return_value=[])
    summaries = Mock(return_value=[])
    monkeypatch.setattr(DeferredJobs, "recent", jobs)
    monkeypatch.setattr(analytics_database, "ai_observability_records", summaries)

    now = datetime.now(UTC)
    sample_events = [
        {
            "created": now,
            "action": "public_view",
            "route_prefix": "public",
            "path": "/public/why-not-react",
            "page_title": "Why Not React?",
            "referrer": "https://news.ycombinator.com/item?id=99",
            "visitor_hash": "vis-1",
            "country": "US",
            "device_type": "Desktop",
            "browser": "Chrome",
            "color_scheme": "dark",
            "read_seconds": 180,
            "scroll_depth": 95,
            "ttfb_ms": 60,
            "lcp_ms": 380,
            "toc_clicks": 2,
            "outbound_clicks": 1,
        },
        {
            "created": now,
            "action": "public_view",
            "route_prefix": "public",
            "path": "/public/why-not-react",
            "page_title": "Why Not React?",
            "referrer": "",
            "query": "?utm_source=lobsters",
            "visitor_hash": "vis-2",
            "country": "GB",
            "device_type": "Mobile",
            "browser": "Safari",
            "color_scheme": "light",
            "read_seconds": 60,
            "scroll_depth": 40,
            "ttfb_ms": 140,
            "lcp_ms": 700,
        },
    ]
    events = Mock(return_value=sample_events)
    monkeypatch.setattr(analytics_database, "events", events)

    owner_client = authenticated_http_client(owner)

    # The initial request renders only Site Activity. No hidden AI work or text.
    resp = owner_client.get("/analytics/")
    assert resp.status_code == 200
    events.assert_called_once()
    jobs.assert_not_called()
    summaries.assert_not_called()
    soup = BeautifulSoup(resp.get_data(as_text=True), "html.parser")
    assert soup.select_one('meta[name="offline-owner"]')["content"] == owner.hash
    tablist = soup.select_one('[role="tablist"][data-role="analytics-tabs"]')
    assert tablist is not None
    activity_tab = soup.select_one('[data-role="analytics-tab"][data-tab="activity"]')
    ai_tab = soup.select_one('[data-role="analytics-tab"][data-tab="ai"]')
    assert activity_tab is not None and activity_tab.get("aria-selected") == "true"
    assert ai_tab is not None and ai_tab.get("aria-selected") == "false"

    activity_panel = soup.select_one('[data-role="analytics-panel"][data-tab-panel="activity"]')
    ai_panel = soup.select_one('[data-role="analytics-panel"][data-tab-panel="ai"]')
    assert activity_panel is not None and not activity_panel.has_attr("hidden")
    assert activity_panel["data-loaded"] == "true"
    assert ai_panel is not None and ai_panel.get("hidden") == ""
    assert not ai_panel.get_text(strip=True) and ai_panel.find() is None
    assert ai_panel["data-route"] == "/analytics/?period=7d&tab=ai"
    assert ai_tab["aria-controls"] == ai_panel["id"]

    body_text = _normalize_text(activity_panel)
    assert "Average Daily Unique Visitors 0.29" in body_text
    assert "0.29 avg daily unique visitors" in body_text
    assert "Views Over Time" in body_text
    assert "Reading Engagement" in body_text
    assert "2m" in body_text
    assert "68%" in body_text
    assert "Real-User Speed" in body_text
    assert "news.ycombinator.com" in body_text
    assert "lobsters" in body_text
    assert "United States" in body_text
    assert "United Kingdom" in body_text
    assert "Desktop" in body_text
    assert "Chrome" in body_text
    assert "Dark" in body_text

    # ?tab=ai selects AI Observability tab and preserves tab in period links.
    events.reset_mock()
    ai_resp = owner_client.get("/analytics/?tab=ai&period=30d")
    assert ai_resp.status_code == 200
    events.assert_not_called()
    jobs.assert_called_once_with(limit=100)
    summaries.assert_called_once()
    ai_soup = BeautifulSoup(ai_resp.get_data(as_text=True), "html.parser")
    assert (
        ai_soup.select_one('[data-role="analytics-tab"][data-tab="ai"]').get("aria-selected")  # type: ignore[union-attr]
        == "true"
    )
    inactive = ai_soup.select_one('[data-tab-panel="activity"]')
    assert inactive is not None and inactive.get("hidden") == ""
    assert inactive.find() is None and not inactive.get_text(strip=True)
    assert inactive["data-route"] == "/analytics/?period=30d&tab=activity"
    assert ai_soup.select_one('[data-tab-panel="ai"][data-loaded="true"] [data-role="ai-observability"]')
    period_links = [
        str(link.get("href") or "")
        for link in ai_soup.select('[data-role="analytics-period-link"]')
    ]
    assert period_links and all("tab=ai" in href for href in period_links)

    # Single-feature installations ignore requests for a disabled tab.
    monkeypatch.setattr(CONFIG, "AI_OBSERVABILITY", False)
    single_resp = owner_client.get("/analytics/?tab=ai")
    assert single_resp.status_code == 200
    single_soup = BeautifulSoup(single_resp.get_data(as_text=True), "html.parser")
    assert single_soup.select_one('[data-role="analytics-tabs"]') is None
    assert single_soup.select_one('[data-role="analytics-summary"]') is not None
    assert single_soup.select_one('[data-tab-panel="ai"]') is None
    jobs.assert_called_once()
    summaries.assert_called_once()

    # When raw fetch hits QUERY_LIMIT, count_events supplies the true total.
    monkeypatch.setattr(
        analytics_database,
        "events",
        lambda **_kw: [sample_events[0]] * analytics_routes.QUERY_LIMIT,
    )
    monkeypatch.setattr(analytics_database, "count_events", lambda **_kw: 4321)
    capped_resp = owner_client.get("/analytics/")
    assert capped_resp.status_code == 200
    capped_text = _normalize_text(BeautifulSoup(capped_resp.get_data(as_text=True), "html.parser"))
    assert "4,321" in capped_text
    assert "Showing breakdowns from the latest 1,000 of 4,321 events for this period." in capped_text
    assert "Daily visitor averages require the full period." in capped_text
    assert "Average Daily Unique Visitors —" in capped_text
    assert "avg daily unique visitors" not in capped_text

    monkeypatch.setattr(CONFIG, "AI_OBSERVABILITY", True)
    monkeypatch.setattr(CONFIG, "ANALYTICS", False)
    ai_only = owner_client.get("/analytics/?tab=activity")
    assert ai_only.status_code == 200
    assert b'data-role="ai-observability"' in ai_only.data
    assert b'data-role="analytics-tabs"' not in ai_only.data
    assert b'data-tab-panel="activity"' not in ai_only.data
    monkeypatch.setattr(CONFIG, "AI_OBSERVABILITY", False)
    assert owner_client.get("/analytics/?tab=ai").status_code == 404


def test_manual_security_section_renders_expected_guidance(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    """/manual/security renders all expected security and Redis Cloud guidance."""
    monkeypatch.setattr(CONFIG, "PUBLIC_MANUAL", True)
    monkeypatch.setattr(
        public_pages,
        "runtime_settings",
        lambda *_a, **_k: {"PUBLIC_PAGE_INDEXING": False},
    )

    response = http_client.get("/manual/security")
    assert response.status_code == 200
    soup = BeautifulSoup(response.get_data(as_text=True), "html.parser")
    content = soup.select_one("[data-role='manual-content']")
    assert content is not None
    content_classes = set(content.get("class") or [])
    assert {"p-4", "sm:p-6", "rounded-lg", "border", "bg-surface"} <= content_classes
    text = _normalize_text(content)
    for expected in (
        "Protection at a glance",
        "Server-enforced access",
        "Redis Cloud boundary",
        "free Essentials plans do not",
        "HTTPS for the server-to-server link",
        "the password controls who can connect",
        "./setup.sh security",
        ".\\setup.cmd security",
        "Unzip the certificate download from Redis Cloud",
        "config/files/redis_ca.pem",
    ):
        assert expected in text


def test_ai_manual_keeps_account_addresses_authenticated(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
    authenticated_http_client,
):
    """Anonymous /manual/ai and /manual/section/ai hide inbox addresses; signed-in renders when enabled."""
    _patch_entity_keys(monkeypatch)
    monkeypatch.setattr(CONFIG, "PUBLIC_MANUAL", True)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(
        CONFIG,
        "AI_EMAIL_PUBLIC",
        {"enabled": True, "addresses": {"ai": "inbox-ai@example.test"}},
    )
    monkeypatch.setattr(
        public_pages,
        "runtime_settings",
        lambda *_a, **_k: {"PUBLIC_PAGE_INDEXING": False},
    )

    anon_page = http_client.get("/manual/ai")
    assert anon_page.status_code == 200
    anon_soup = BeautifulSoup(anon_page.get_data(as_text=True), "html.parser")
    content = anon_soup.select_one("[data-role='manual-content']")
    assert content is not None
    assert "AI Email" in _normalize_text(content)
    desc = content.select_one("[data-role='ai-email-description']")
    assert desc is not None
    assert "single AI address" in _normalize_text(desc)
    assert "@" not in _normalize_text(desc)
    assert content.select("[data-role='ai-email-account-details']") == []
    assert content.select("[data-role='external-ai-account-details']") == []
    assert content.select_one("a[data-section='mcp']") is not None

    anon_mcp_page = http_client.get("/manual/mcp")
    assert anon_mcp_page.status_code == 200
    mcp_soup = BeautifulSoup(anon_mcp_page.get_data(as_text=True), "html.parser")
    mcp_content = mcp_soup.select_one("[data-role='manual-content']")
    assert mcp_content is not None
    assert mcp_content.select("[data-role='external-ai-account-details']") == []
    assert mcp_content.select_one("[data-role='external-ai-generic-details']") is not None

    anon_section = http_client.get("/manual/section/ai")
    assert anon_section.status_code == 200
    section_html = anon_section.get_data(as_text=True)
    assert 'data-role="ai-email-description"' in section_html
    assert 'data-role="ai-email-account-details"' not in section_html
    assert 'data-role="external-ai-account-details"' not in section_html
    # Container query classes use @. Check the rendered prose and any hidden address markup.
    section = BeautifulSoup(section_html, "html.parser")
    assert "@" not in section.get_text()
    assert not section.select('a[href^="mailto:"]')
    assert "inbox-ai@example.test" not in section_html

    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    owner = _make_user()
    owner_client = authenticated_http_client(owner)
    enabled_page = owner_client.get("/manual/ai")
    assert enabled_page.status_code == 200
    enabled_soup = BeautifulSoup(enabled_page.get_data(as_text=True), "html.parser")
    account_details = enabled_soup.select_one("[data-role='ai-email-account-details']")
    assert account_details is not None
    assert "inbox-ai@example.test" in _normalize_text(account_details)
    enabled_desc = enabled_soup.select_one("[data-role='ai-email-description']")
    assert enabled_desc is not None
    assert "single AI address" in _normalize_text(enabled_desc)

    public_user = _make_user(email="public@example.test", is_admin=False, is_owner=False)
    public_user.is_public = True
    public_client = authenticated_http_client(public_user)
    public_ai = public_client.get("/manual/ai")
    assert public_ai.status_code == 200
    assert "inbox-ai@example.test" not in public_ai.get_data(as_text=True)

    monkeypatch.setattr(CONFIG, "AI_ENABLED", False)
    ai_off_page = owner_client.get("/manual/ai")
    assert ai_off_page.status_code == 200
    assert "inbox-ai@example.test" not in ai_off_page.get_data(as_text=True)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)

    monkeypatch.setattr(CONFIG, "AI_EMAIL_PUBLIC", {"enabled": False, "addresses": {}})
    disabled_page = owner_client.get("/manual/ai")
    assert disabled_page.status_code == 200
    disabled_soup = BeautifulSoup(disabled_page.get_data(as_text=True), "html.parser")
    assert disabled_soup.select("[data-role='ai-email-account-details']") == []


def test_manual_demo_guest_sees_examples_without_live_connection_details(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    _patch_entity_keys(monkeypatch)
    monkeypatch.setattr(
        public_pages, "runtime_settings", lambda *_a, **_k: {"PUBLIC_PAGE_INDEXING": False}
    )
    monkeypatch.setattr(CONFIG, "PUBLIC_MANUAL", True)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "MCP_NAME", "private-connector")
    monkeypatch.setattr(CONFIG, "MCP_RESOURCE", "https://private.example.test/mcp")
    monkeypatch.setattr(
        CONFIG, "AI_EMAIL_PUBLIC",
        {"enabled": True, "addresses": {"ai": "inbox-ai@example.test"}},
    )
    monkeypatch.setattr(CONFIG, "DEMO_GUEST_EMAIL", "guest@example.test")
    guest = _make_user(email="guest@example.test", is_admin=False, is_owner=False)
    assert guest.is_demo_guest
    client = authenticated_http_client(guest)
    for prefix in ("/manual", "/manual/section"):
        ai = client.get(f"{prefix}/ai")
        assert ai.status_code == 200
        assert 'data-role="ai-email-description"' in ai.text
        assert "inbox-ai@example.test" not in ai.text
        mcp = client.get(f"{prefix}/mcp")
        assert mcp.status_code == 200
        assert 'data-role="external-ai-generic-details"' in mcp.text
        assert "https://MCP-ENDPOINT/mcp" in mcp.text
        assert "https://private.example.test/mcp" not in mcp.text
        assert "private-connector" not in mcp.text


# ---------------------------------------------------------------------------
# 002h_home_permissions downshifts
# ---------------------------------------------------------------------------


def test_anonymous_home_redirects_to_public_directory_without_entity_reads(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    """The root redirect does not enter the entity-backed auth loader."""
    monkeypatch.setattr(
        web_auth,
        "_load_request_context",
        lambda: (_ for _ in ()).throw(AssertionError("unexpected entity read")),
    )

    response = http_client.get("/", follow_redirects=False)

    assert response.status_code == 302
    assert response.headers["Location"] == "/public/"


def test_public_directory_renders_cached_page_groups(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    """/public/ renders cached groups collapsed and redirects to login when empty."""
    snapshot = {
        "schema": 1,
        "site_indexing": True,
        "groups": [
            {
                "id": "category:published",
                "name": "Published Essays",
                "pages": [
                    {
                        "path": "/pages/public/example",
                        "title": "AI-aided development",
                        "description": "A public description.",
                    }
                ],
            }
        ],
    }
    monkeypatch.setattr(CONFIG, "PUBLIC_MANUAL", False)
    monkeypatch.setattr(cache, "cached_public_directory", lambda _builder: snapshot)

    response = http_client.get("/public/")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert response.headers["X-Robots-Tag"] == "index, follow"
    assert "<details class=" in html
    assert "<details open" not in html
    assert "Published Essays" in html
    assert "AI-aided development" in html
    assert "A public description." in html
    assert 'href="/pages/public/example"' in html

    empty = {"schema": 1, "site_indexing": True, "groups": []}
    monkeypatch.setattr(cache, "cached_public_directory", lambda _builder: empty)
    empty_response = http_client.get("/public/", follow_redirects=False)

    assert empty_response.status_code == 302
    assert empty_response.headers["Location"] == "/users/login"
    assert "No public pages yet" not in empty_response.get_data(as_text=True)

    monkeypatch.setattr(Entities.PUBLIC_GROUP, "enabled", lambda: False)
    monkeypatch.setattr(login_routes, "_owner_requires_first_login", lambda: False)
    home_response = http_client.get("/", follow_redirects=True)
    assert home_response.status_code == 200
    assert home_response.request.path == "/users/login"


@pytest.mark.parametrize(
    ("permissions", "expected_links", "absent_links"),
    [
        (
            {General.MODELS.value: Levels.VIEW.value},
            ("Active Tasks",),
            ("Forms", "Users", "Admin"),
        ),
        (
            {General.FORMS.value: Levels.VIEW.value},
            ("Active Tasks", "Forms"),
            ("Users", "Admin"),
        ),
        (
            {General.USERS.value: Levels.VIEW.value},
            ("Active Tasks", "Users"),
            ("Forms", "Admin"),
        ),
    ],
    ids=["models-view-only", "forms-view-only", "users-view-only"],
)
def test_home_directory_links_follow_general_permissions(
    monkeypatch: pytest.MonkeyPatch,
    permissions: dict[str, str],
    expected_links: tuple[str, ...],
    absent_links: tuple[str, ...],
):
    """Home directory links expose only resources granted by general ACLs."""
    _patch_entity_keys(monkeypatch)
    user = _make_user(
        email="acl-directory@example.test",
        urlsafe_key="acl-dir-user",
        page_key="acl-dir-page",
        is_admin=False,
        is_owner=False,
        permissions=permissions,
    )
    with app.test_request_context("/"):
        login_user(user)
        html = render_template_string(
            "{% import 'nav.html' as nav %}{{ nav.nav_menu() }}"
        )

    soup = BeautifulSoup(html, "html.parser")
    link_texts = {
        spans[-1].get_text(strip=True)
        for anchor in soup.select("a")
        if (spans := anchor.find_all("span", recursive=False))
    }
    for label in expected_links:
        assert label in link_texts
    for label in absent_links:
        assert label not in link_texts


def test_create_category_hides_form_picker_without_forms_view(
    monkeypatch: pytest.MonkeyPatch,
):
    """Create category form omits Default Form unless the user has General.FORMS VIEW."""
    _patch_entity_keys(monkeypatch)
    without_forms = _make_user(
        email="models-no-forms@example.test",
        urlsafe_key="models-no-forms-key",
        page_key="models-no-forms-page",
        is_admin=False,
        is_owner=False,
        permissions={General.MODELS.value: Levels.CREATE.value},
    )
    with_forms = _make_user(
        email="models-with-forms@example.test",
        urlsafe_key="models-with-forms-key",
        page_key="models-with-forms-page",
        is_admin=False,
        is_owner=False,
        permissions={
            General.MODELS.value: Levels.CREATE.value,
            General.FORMS.value: Levels.VIEW.value,
        },
    )

    with app.test_request_context("/"):
        login_user(without_forms)
        html_without = render_template_string(
            "{% from 'home/categories.html' import create %}{{ create() }}"
        )
    assert 'data-role="form-select"' not in html_without

    with app.test_request_context("/"):
        login_user(with_forms)
        html_with = render_template_string(
            "{% from 'home/categories.html' import create %}{{ create() }}"
        )
    assert 'data-role="form-select"' in html_with


# ---------------------------------------------------------------------------
# 002i_home_activity downshift
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("owner", ["other-account", ""])
def test_offline_replay_rejects_changed_session_before_note_write(
    monkeypatch, authenticated_http_client, owner
):
    _patch_entity_keys(monkeypatch)
    user = _make_user()
    client = authenticated_http_client(user)
    save_note = Mock(side_effect=AssertionError("Cannot write another user's note"))
    monkeypatch.setattr(Entities.NOTE, "save_idempotent", save_note)
    response = client.post(
        "/l/activity/notes",
        data={"body": "Private", "visibility": "private", "offline": "True"},
        headers={
            "X-CSRFToken": _csrf_token(client),
            "X-Lagniappe-Request": "true",
            "X-Lagniappe-Offline-Owner": owner,
        },
    )
    assert response.status_code == 403
    save_note.assert_not_called()


def test_home_note_shared_visibility_post_rejects_non_site_editor(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    """POST /l/activity/notes rejects visibility='everyone' with 403 for non-site editors."""
    _patch_entity_keys(monkeypatch)
    user = _make_user(
        email="non-editor-note@example.test",
        urlsafe_key="non-editor-note-key",
        page_key="non-editor-note-page",
        is_admin=False,
        is_owner=False,
    )
    save_note = Mock(side_effect=AssertionError("Forbidden note must not be persisted"))
    monkeypatch.setattr(Entities.NOTE, "save_idempotent", save_note)

    client = authenticated_http_client(user)
    token = _csrf_token(client)

    response = client.post(
        "/l/activity/notes",
        data={"body": "Forbidden Home note", "visibility": "everyone"},
        headers={"X-CSRFToken": token, "X-Lagniappe-Request": "true"},
    )

    assert response.status_code == 403
    assert "Forbidden Home note" not in response.get_data(as_text=True)
    save_note.assert_not_called()


# ---------------------------------------------------------------------------
# 002j_home_tools downshifts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tier", "expected_status"),
    [
        (AI.NONE, 403),
        (AI.ASK, 422),
        (AI.CREATE, 422),
    ],
    ids=["none-403", "ask-422", "create-422"],
)
def test_ai_access_tiers_gate_create_report_route(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
    tier: AI,
    expected_status: int,
):
    """POST /tools/ai rejects AI.NONE with 403 and validates empty input for ASK/CREATE."""
    _patch_entity_keys(monkeypatch)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    user = _make_user(
        email=f"tier-{tier.name.lower()}@example.test",
        urlsafe_key=f"tier-{tier.name.lower()}-key",
        page_key=f"tier-{tier.name.lower()}-page",
        is_admin=False,
        is_owner=False,
        ai_access=tier,
    )
    client = authenticated_http_client(user)
    token = _csrf_token(client)

    response = client.post(
        "/tools/ai",
        data={},
        headers={"X-CSRFToken": token, "X-Lagniappe-Request": "true"},
    )

    assert response.status_code == expected_status
    if tier is not AI.NONE:
        assert (
            response.get_data(as_text=True)
            == "Add files or instructions before creating a report."
        )


# @template home/tools.html::generation_controls
@pytest.mark.parametrize("tier", [AI.NONE, AI.ASK, AI.CREATE], ids=["none", "ask", "create"])
def test_corrective_plan_controls_and_routes_require_create_access(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
    tier: AI,
):
    """Corrective plan controls, revise, and retry-generation require AI.CREATE access."""
    _patch_entity_keys(monkeypatch)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    user = _make_user(
        email=f"correction-{tier.name.lower()}@example.test",
        urlsafe_key=f"correction-{tier.name.lower()}-key",
        page_key=f"correction-{tier.name.lower()}-page",
        is_admin=False,
        is_owner=False,
        ai_access=tier,
    )
    source = _make_report(
        user,
        urlsafe_key="source-report-key",
        name="Executed External Plan",
        origin="api",
        status="complete",
        proposal={"summary": "Completed external work", "actions": []},
        result={"status": "complete", "actions": []},
    )
    correction = _make_report(
        user,
        urlsafe_key="correction-report-key",
        name="Cancelled Correction",
        origin="web",
        status="cancelled",
        proposal=None,
        extra_db={"correction": {"source": source.urlsafe_key}},
    )
    answer = _make_report(
        user,
        urlsafe_key="answer-report-key",
        name="Ask Answer",
        status="complete",
        proposal={
            "summary": "The task exists.",
            "answer_html": "<p>Yes.</p>",
            "actions": [],
        },
    )
    reports_by_key = {
        source.urlsafe_key: source,
        correction.urlsafe_key: correction,
        answer.urlsafe_key: answer,
    }
    monkeypatch.setattr(
        tools_routes,
        "_get_report",
        lambda key, **_kw: reports_by_key.get(key),
    )
    monkeypatch.setattr(
        web_responses,
        "render_operation_statuses",
        lambda *_a, **_k: None,
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.reporting.schema_updates.report_impact",
        lambda *_a, **_k: {},
    )

    client = authenticated_http_client(user)
    token = _csrf_token(client)
    headers = {"X-CSRFToken": token, "X-Lagniappe-Request": "true"}

    source_html = client.get(f"/tools/reports/{source.urlsafe_key}").get_data(as_text=True)
    if tier is AI.CREATE:
        assert "Create corrective plan" in source_html
    else:
        assert "Create corrective plan" not in source_html
        revise = client.post(
            f"/tools/reports/{source.urlsafe_key}/revise",
            data={"feedback": "Change this plan"},
            headers=headers,
        )
        assert revise.status_code == 403

    correction_html = client.get(f"/tools/reports/{correction.urlsafe_key}").get_data(
        as_text=True
    )
    retry_path = f"/tools/reports/{correction.urlsafe_key}/retry-generation"
    if tier is AI.CREATE:
        assert 'data-role="retry-generation-form"' in correction_html
    else:
        assert 'data-role="retry-generation-form"' not in correction_html
        retry = client.post(retry_path, headers=headers)
        assert retry.status_code == 403
        assert correction.status == "cancelled"
        assert not correction.pending and not correction.deferred_job

    with app.test_request_context("/"):
        login_user(user)
        list_html = render_template_string(
            "{% from 'home/tools.html' import report_item %}{{ report_item(report) }}",
            report=correction,
        )
    assert (f'action="{retry_path}"' in list_html) is (tier is AI.CREATE)

    if tier is AI.ASK:
        answer_html = client.get(f"/tools/reports/{answer.urlsafe_key}").get_data(
            as_text=True
        )
        assert "Revise Response" in answer_html


def test_organize_rejects_zero_byte_folder_placeholder(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    """POST /tools/ai rejects zero-byte folder-placeholder uploads with 422."""
    _patch_entity_keys(monkeypatch)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    owner = _make_user()
    client = authenticated_http_client(owner)
    token = _csrf_token(client)

    response = client.post(
        "/tools/ai",
        data={"tool-files": (BytesIO(b""), "documents")},
        content_type="multipart/form-data",
        headers={"X-CSRFToken": token, "X-Lagniappe-Request": "true"},
    )

    assert response.status_code == 422
    assert "Only individual files are supported" in response.get_data(as_text=True)


# @template tools/report.html::proposal_details
def test_report_detail_shows_proposed_submission_values(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    """Report detail renders labelled submission values on a full-width detail row."""
    _patch_entity_keys(monkeypatch)
    owner = _make_user()
    report = _make_report(
        owner,
        urlsafe_key="submission-preview-key",
        name="Submission Preview Report",
        proposal={
            "summary": "Create a labelled contact submission.",
            "confidence": 1,
            "actions": [
                {
                    "id": "form",
                    "type": "create_form",
                    "data": {
                        "name": "Contact Form",
                        "form_type": "page",
                        "schema": [
                            {
                                "id": "select-status",
                                "type": "select",
                                "title": "Contact Status",
                                "options": [{"value": "active", "label": "Active"}],
                            }
                        ],
                    },
                },
                {
                    "id": "page",
                    "type": "create_page",
                    "data": {
                        "name": "Contact Page",
                        "form_action": "form",
                        "submission": {"select-status": "active"},
                    },
                },
            ],
        },
    )
    monkeypatch.setattr(tools_routes, "_get_report", lambda _key, **_kw: report)
    monkeypatch.setattr(web_responses, "render_operation_statuses", lambda *_a, **_k: None)

    client = authenticated_http_client(owner)
    response = client.get(f"/tools/reports/{report.urlsafe_key}")
    assert response.status_code == 200
    soup = BeautifulSoup(response.get_data(as_text=True), "html.parser")
    actions = soup.select("[data-role='proposal-action']")
    assert len(actions) == 1
    action_text = _normalize_text(actions[0])
    assert "Submission: created" in action_text
    assert "Contact Status: Active" in action_text
    submission_detail = next(
        detail
        for detail in actions[0].select("[data-role='proposal-detail']")
        if "Submission: created" in _normalize_text(detail)
    )
    assert "basis-full" in set(submission_detail.get("class") or [])


def test_email_failed_and_ask_report_details_render_expected_sections(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    """Email disclosure, failed retry layout, and sanitized Ask answer render accurately."""
    _patch_entity_keys(monkeypatch)
    owner = _make_user(email="report-owner@example.test")
    subject = "Fwd: invoice confirmation"
    body = "Confirmation number: INV-2048"
    email_report = _make_report(
        owner,
        urlsafe_key="email-report-key",
        name=f"Email: {subject}",
        origin="email",
        status="failed",
        error="Test report status.",
        inbound_manifest={
            "subject": subject,
            "body": body,
            "tool": "organize",
            "requested_tool": "ai",
            "resolved_tool": "organize",
            "alias": "ai@inbound.example.com",
        },
    )
    failed_report = _make_report(
        owner,
        urlsafe_key="failed-report-key",
        name="Recoverable Failed Report",
        status="failed",
        error="Injected action failure.",
        proposal={
            "summary": "Partially completed proposal.",
            "confidence": 1,
            "actions": [
                {"id": "first", "type": "create_project", "data": {"name": "Partial"}},
                {"id": "second", "type": "create_project", "data": {"name": "Retry"}},
            ],
        },
        result={
            "ledger_version": report_ledger.REPORT_LEDGER_VERSION,
            "proposal_fingerprint": "display-only-ledger",
            "status": "failed",
            "failed_at": 2,
            "actions": [
                {
                    "id": "first",
                    "type": "create_project",
                    "status": "complete",
                    "idempotency_key": "first-key",
                    "attempts": 1,
                    "created": True,
                    "entity": {"id": "proj-1", "kind": "project", "name": "Partial"},
                    "note": "Created the first project.",
                },
                {
                    "id": "second",
                    "type": "create_project",
                    "status": "failed",
                    "idempotency_key": "second-key",
                    "attempts": 1,
                    "error": "Injected action failure.",
                },
            ],
        },
    )
    ask_report = _make_report(
        owner,
        urlsafe_key="ask-report-key",
        name="Ask: Dance-Punk check",
        status="complete",
        summary="The Dance-Punk task exists.",
        proposal={
            "summary": "The Dance-Punk task exists.",
            "confidence": 0.9,
            "answer_html": (
                '<p>Yes. The <a href="/tasks/dance-punk">Dance-Punk</a> '
                "task exists in the workspace.</p><script>alert('bad')</script>"
            ),
            "actions": [],
        },
    )
    reports = {
        email_report.urlsafe_key: email_report,
        failed_report.urlsafe_key: failed_report,
        ask_report.urlsafe_key: ask_report,
    }
    monkeypatch.setattr(tools_routes, "_get_report", lambda key, **_kw: reports.get(key))
    monkeypatch.setattr(web_responses, "render_operation_statuses", lambda *_a, **_k: None)

    client = authenticated_http_client(owner)

    # 1. Email report collapses message inside closed <details> behind subject and sender.
    email_soup = BeautifulSoup(
        client.get(f"/tools/reports/{email_report.urlsafe_key}").get_data(as_text=True),
        "html.parser",
    )
    submission = email_soup.select_one("[data-role='email-submission']")
    assert submission is not None
    assert not submission.has_attr("open")
    summary = submission.select_one("[data-role='email-submission-summary']")
    assert summary is not None
    assert subject in _normalize_text(summary)
    assert f"From {owner.email}" in _normalize_text(summary)
    assert body in _normalize_text(submission)
    route_badge = submission.select_one("[data-role='email-route']")
    assert route_badge is not None
    assert route_badge.get_text(strip=True) == "AI / Organize"

    # 2. Failed report puts error ahead of Retry Proposal without Undo Completed Actions.
    failed_html = client.get(f"/tools/reports/{failed_report.urlsafe_key}").get_data(
        as_text=True
    )
    failed_soup = BeautifulSoup(failed_html, "html.parser")
    retry_form = failed_soup.select_one("[data-role='retry-report-form']")
    assert retry_form is not None
    error_box = retry_form.select_one("[data-role='error']")
    assert error_box is not None
    assert error_box.get_text(strip=True) == "Injected action failure."
    assert failed_html.index("Injected action failure.") < failed_html.index("Retry Proposal")
    assert "Undo Completed Actions" not in failed_html

    # 3. Ask report renders sanitized answer without Status/Proposal/Suggested Actions or Execute.
    ask_html = client.get(f"/tools/reports/{ask_report.urlsafe_key}").get_data(as_text=True)
    ask_soup = BeautifulSoup(ask_html, "html.parser")
    title_el = ask_soup.select_one("[data-nav='view'] [data-role='title']")
    assert title_el is not None and title_el.get_text(strip=True) == ask_report.name
    headings = {h.get_text(strip=True) for h in ask_soup.find_all(["h1", "h2", "h3", "h4"])}
    assert "Answer" in headings
    assert "Status" not in headings
    assert "Proposal" not in headings
    assert "Suggested Actions" not in headings
    assert "Revise Response" in ask_html
    answer_box = ask_soup.select_one("[data-role='report-answer']")
    assert answer_box is not None
    link = answer_box.find("a", string="Dance-Punk")
    assert link is not None and link.get("href") == "/tasks/dance-punk"
    assert answer_box.find("script") is None
    assert 'data-role="run-report-form"' not in ask_html


# @template tools/report.html::proposal_action_item
def test_report_detail_renders_review_only_create_ready_and_idless_schema_impact(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    """Review-only, create-ready, and id-less schema-impact reports render accurately."""
    _patch_entity_keys(monkeypatch)
    owner = _make_user()
    review_report = _make_report(
        owner,
        urlsafe_key="review-only-key",
        name="Review Only Report",
        proposal={
            "summary": "The intended destination needs confirmation.",
            "confidence": 0.4,
            "issues": ["The workspace reference was unclear."],
            "actions": [
                {
                    "id": "review_organization_plan",
                    "type": "needs_review",
                    "display_label": "Organization plan",
                    "reason": "This plan could not be made safe automatically.",
                    "data": {
                        "note": "Choose the intended destination.",
                        "questions": ["Where should these files be organized?"],
                    },
                }
            ],
        },
    )
    create_report = _make_report(
        owner,
        urlsafe_key="create-ready-key",
        name="Create Ready Report",
        proposal={
            "summary": "Create a category and starter page.",
            "confidence": 1,
            "actions": [
                {
                    "id": "category",
                    "type": "create_category",
                    "display_label": "Create Category",
                    "data": {"name": "Starter Category"},
                },
                {
                    "id": "page",
                    "type": "create_page",
                    "display_label": "Create Page",
                    "data": {
                        "name": "Starter Page",
                        "category_action": "category",
                    },
                },
            ],
        },
    )
    schema_form = SimpleNamespace(
        urlsafe_key="schema-form-key",
        name="Invoice Schema Form",
        url="/forms/schema-form-key",
        allowed=lambda _action, user=None: True,
    )
    schema_report = _make_report(
        owner,
        urlsafe_key="schema-no-id-key",
        name="Schema Impact Without ID",
        proposal={
            "summary": "Add a paid choice.",
            "confidence": 1,
            "actions": [
                {"id": "2", "type": "needs_review", "data": {"note": "Unrelated review"}},
                {
                    "type": "update_form_schema",
                    "display_label": "Add paid invoice option",
                    "data": {"form": schema_form.urlsafe_key, "operations": []},
                    "_schema_change": {
                        "form": schema_form.urlsafe_key,
                        "migration": False,
                        "review": [{"label": "Add choice", "detail": "Paid"}],
                        "impact": [],
                    },
                },
            ],
        },
    )
    reports = {
        review_report.urlsafe_key: review_report,
        create_report.urlsafe_key: create_report,
        schema_report.urlsafe_key: schema_report,
    }
    monkeypatch.setattr(tools_routes, "_get_report", lambda key, **_kw: reports.get(key))
    monkeypatch.setattr(web_responses, "render_operation_statuses", lambda *_a, **_k: None)
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda key, **_kw: schema_form if key == schema_form.urlsafe_key else None,
    )

    client = authenticated_http_client(owner)

    # 1. Review-only proposal omits skip and Execute Proposal, keeps Revise Plan.
    review_html = client.get(f"/tools/reports/{review_report.urlsafe_key}").get_data(
        as_text=True
    )
    review_soup = BeautifulSoup(review_html, "html.parser")
    review_actions = review_soup.select("[data-role='proposal-action']")
    assert len(review_actions) == 1
    assert "Needs Review: Organization plan" in _normalize_text(review_actions[0])
    assert "could not be made safe automatically" in _normalize_text(review_actions[0])
    assert review_actions[0].select("[data-role='skip-action']") == []
    assert 'data-role="run-report-form"' not in review_html
    assert "Revise Plan" in review_html

    # 2. Create-ready report groups dependent actions, shows skip, run form, and JSON.
    create_html = client.get(f"/tools/reports/{create_report.urlsafe_key}").get_data(
        as_text=True
    )
    create_soup = BeautifulSoup(create_html, "html.parser")
    assert "Proposal" in create_html
    assert "Revise Plan" in create_html
    run_form = create_soup.select_one("form[data-role='run-report-form']")
    assert run_form is not None
    assert run_form.select_one("button[type='submit'][data-kind='success']") is not None
    create_actions = create_soup.select("[data-role='proposal-action']")
    assert len(create_actions) == 1
    assert len(create_actions[0].select("[data-role='skip-action']")) == 1
    assert "&quot;type&quot;: &quot;create_page&quot;" in create_html or '"type": "create_page"' in create_html

    # 3. Schema action without explicit id still resolves at index 2 with form link & review note.
    schema_soup = BeautifulSoup(
        client.get(f"/tools/reports/{schema_report.urlsafe_key}").get_data(as_text=True),
        "html.parser",
    )
    impacts = schema_soup.select("[data-role='schema-impact-action']")
    assert len(impacts) == 1
    assert impacts[0].get("data-schema-action-index") == "2"
    form_link = impacts[0].find("a", string=schema_form.name)
    assert form_link is not None and form_link.get("href") == schema_form.url
    assert "Add choice: Paid" in " ".join(impacts[0].get_text().split())


@pytest.mark.parametrize("tool", ["ask", "organize", "create"])
def test_report_revision_requires_saved_response_and_allows_corrections(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
    tool: str,
):
    """Completed reports without results reject /revise with 422; executed reports offer corrective plans."""
    _patch_entity_keys(monkeypatch)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    owner = _make_user()
    report = _make_report(
        owner,
        urlsafe_key=f"revise-{tool}-key",
        name=f"Revision state {tool}",
        status="ready",
        proposal={
            "summary": f"Ready {tool} response.",
            "actions": [
                {
                    "id": "review",
                    "type": "needs_review",
                    "display_label": "Review response",
                    "data": {},
                }
            ],
        },
    )
    monkeypatch.setattr(tools_routes, "_get_report", lambda _key, **_kw: report)
    monkeypatch.setattr(web_responses, "render_operation_statuses", lambda *_a, **_k: None)

    client = authenticated_http_client(owner)
    token = _csrf_token(client)

    ready_html = client.get(f"/tools/reports/{report.urlsafe_key}").get_data(as_text=True)
    assert "Revise Plan" in ready_html

    report.status = "complete"
    complete_no_result_html = client.get(
        f"/tools/reports/{report.urlsafe_key}"
    ).get_data(as_text=True)
    assert "Revise Plan" not in complete_no_result_html

    rejected = client.post(
        f"/tools/reports/{report.urlsafe_key}/revise",
        data={"feedback": "Change the response."},
        headers={"X-CSRFToken": token, "X-Lagniappe-Request": "true"},
    )
    assert rejected.status_code == 422
    assert "Only reports with saved responses can be revised" in rejected.get_data(
        as_text=True
    )

    report.result = {
        "status": "complete",
        "actions": [{"id": "review", "type": "needs_review", "status": "complete"}],
    }
    executed_html = client.get(f"/tools/reports/{report.urlsafe_key}").get_data(
        as_text=True
    )
    assert "Revise Plan" not in executed_html
    assert "Create corrective plan" in executed_html
    assert "Creates a new linked plan for additional changes." in executed_html


# @template home/tools.html::report_item
@pytest.mark.parametrize("malformed", [False, True], ids=["legacy", "malformed"])
def test_incompatible_reports_render_and_delete_without_touching_workspace(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
    malformed: bool,
):
    """Legacy and malformed reports render unavailable notice and delete without touching attached files."""
    _patch_entity_keys(monkeypatch)
    owner = _make_user()
    attached_file = SimpleNamespace(
        urlsafe_key="attached-workspace-file",
        has_references=True,
        db={},
    )
    report_only_file = SimpleNamespace(
        urlsafe_key="unreferenced-report-file",
        has_references=False,
        db={},
    )
    report = _make_report(
        owner,
        urlsafe_key=f"incompat-{'malformed' if malformed else 'legacy'}",
        name="Incompatible Plan",
        format_version=REPORT_FORMAT_VERSION if malformed else None,
        proposal=["unrecognized"] if malformed else {"summary": "Old", "actions": []},
        result="bad" if malformed else None,
        deferred_job=["bad"] if malformed else None,
        input_files=[attached_file, report_only_file],
    )
    assert report.available is False

    # Home list item macro renders unavailable notice without data-operation.
    with app.test_request_context("/"):
        login_user(owner)
        item_html = render_template_string(
            "{% from 'home/tools.html' import report_item %}{{ report_item(report) }}",
            report=report,
        )
    item_soup = BeautifulSoup(item_html, "html.parser")
    li = item_soup.select_one(f"li[data-key='{report.urlsafe_key}']")
    assert li is not None
    assert "this plan is no longer available" in _normalize_text(li)
    assert not li.get("data-operation")

    # Detail page renders unavailable notice and omits Execute Proposal.
    monkeypatch.setattr(tools_routes, "_get_report", lambda _key, **_kw: report)
    client = authenticated_http_client(owner)
    token = _csrf_token(client)
    detail_html = client.get(f"/tools/reports/{report.urlsafe_key}").get_data(
        as_text=True
    )
    assert "this plan is no longer available" in detail_html
    assert 'data-role="run-report-form"' not in detail_html

    # DELETE removes the report and unreferenced report-only files, sparing attached workspace files.
    deleted_targets: list[object] = []
    touched: list[object] = []
    monkeypatch.setattr(
        external_operations,
        "report_snapshot",
        lambda _r: {"snapshot": "ok"},
    )

    def fake_delete_if_idle(_report, _snapshot, *targets):
        deleted_targets.extend(targets)
        return agent_api_store.PLAN_OPERATION_COMMITTED

    monkeypatch.setattr(external_operations, "delete_plan_if_idle", fake_delete_if_idle)
    monkeypatch.setattr(report_uploads, "cleanup_report_upload_manifest", lambda _r: None)
    monkeypatch.setattr(Entities, "touch", lambda actor: touched.append(actor))

    deleted = client.delete(
        f"/tools/reports/{report.urlsafe_key}",
        headers={"X-CSRFToken": token, "X-Lagniappe-Request": "true"},
    )
    assert deleted.status_code == 200
    assert report in deleted_targets
    assert report_only_file in deleted_targets
    assert attached_file not in deleted_targets
    assert touched == [owner]


# ---------------------------------------------------------------------------
# 002l_home_manual & 002m_home_manual_discovery downshifts
# ---------------------------------------------------------------------------


def test_manual_chapters_introduce_the_product_without_reference_embeds(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    """All manual chapters render their intro heading without reference embeds or /help/ links."""
    monkeypatch.setattr(CONFIG, "PUBLIC_MANUAL", True)
    monkeypatch.setattr(
        public_pages,
        "runtime_settings",
        lambda *_a, **_k: {"PUBLIC_PAGE_INDEXING": False},
    )
    chapters = (
        ("overview", "Core concepts"),
        ("quickstart", "Saving work: forms and documents"),
        ("documents", "Note, document, or file?"),
        ("forms", "What forms are for"),
        ("tasks", "Tasks live on pages"),
        ("permissions", "Permission layers"),
        ("search", "Filters and AI"),
        ("collaboration", "Shared forms"),
        ("personalization", "Your preferences"),
        ("data", "Which tool fits the job?"),
        ("ai", "What AI can do"),
    )
    for section, introduction in chapters:
        response = http_client.get(f"/manual/{section}")
        assert response.status_code == 200
        soup = BeautifulSoup(response.get_data(as_text=True), "html.parser")
        content = soup.select_one("[data-role='manual-content']")
        assert content is not None
        headings = set()
        for heading in content.find_all(["h1", "h2", "h3", "h4"]):
            for hidden in heading.select("[aria-hidden='true']"):
                hidden.decompose()
            headings.add(" ".join(heading.get_text(" ").split()))
        assert introduction in headings, f"Missing heading {introduction!r} in {section}"
        assert content.select("[data-role='manual-topic'], [data-role='help-body']") == []
        assert content.select("a[href^='/help/']") == []


def test_manual_examples_are_the_same_on_public_and_sign_in_only_sites(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
    authenticated_http_client,
):
    _patch_entity_keys(monkeypatch)
    monkeypatch.setattr(
        public_pages, "runtime_settings", lambda *_a, **_k: {"PUBLIC_PAGE_INDEXING": False}
    )
    sections = (
        "overview", "quickstart", "documents", "forms", "tasks", "permissions",
        "search", "collaboration", "security", "personalization", "ai",
    )
    monkeypatch.setattr(CONFIG, "PUBLIC_MANUAL", True)
    examples = {}
    for section in sections:
        response = http_client.get(f"/manual/{section}")
        assert response.status_code == 200
        example = BeautifulSoup(response.text, "html.parser").select_one("[data-manual-example]")
        assert example is not None
        assert example.select("input[type=radio], input[type=checkbox]")
        assert not example.select("form, [lp-control], [lp-submit]")
        examples[section] = example

    monkeypatch.setattr(CONFIG, "PUBLIC_MANUAL", False)
    client = authenticated_http_client(_make_user())
    for section in sections:
        for path in (f"/manual/{section}", f"/manual/section/{section}"):
            response = client.get(path)
            assert response.status_code == 200
            rendered = BeautifulSoup(response.text, "html.parser")
            assert rendered.select_one("[data-manual-example]") == examples[section]


def test_manual_delegated_installation_separates_owner_and_installer_checklists(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    """/manual/installation keeps Owner and Installer checklists separated inside closed disclosures."""
    monkeypatch.setattr(CONFIG, "PUBLIC_MANUAL", True)
    monkeypatch.setattr(
        public_pages,
        "runtime_settings",
        lambda *_a, **_k: {"PUBLIC_PAGE_INDEXING": False},
    )

    response = http_client.get("/manual/installation")
    assert response.status_code == 200
    soup = BeautifulSoup(response.get_data(as_text=True), "html.parser")
    delegated = soup.select_one("[data-role='delegated-installation']")
    assert delegated is not None
    headings = {
        h.get_text(strip=True) for h in delegated.find_all(["h1", "h2", "h3", "h4"])
    }
    assert "Delegated installation" in headings

    owner = delegated.select_one("[data-role='delegated-owner-checklist']")
    installer = delegated.select_one("[data-role='delegated-installer-checklist']")
    assert owner is not None and installer is not None
    assert not owner.has_attr("open")
    assert not installer.has_attr("open")

    owner_summary_tag = owner.find("summary")
    assert owner_summary_tag is not None
    owner_summary = _normalize_text(owner_summary_tag)
    assert "Business / permanent Owner" in owner_summary
    assert (
        "Create and fund the project, create the installer account, grant "
        "temporary access, and close the handoff." in owner_summary
    )
    installer_summary_tag = installer.find("summary")
    assert installer_summary_tag is not None
    installer_summary = _normalize_text(installer_summary_tag)
    assert "Installer" in installer_summary
    assert (
        "Activate the temporary account, run setup, verify the deployment, "
        "and return access." in installer_summary
    )
    assert len(owner.find_all("ol")) == 3
    assert len(installer.find_all("ol")) == 1

    owner_text = _normalize_text(owner)
    for snippet in (
        "Apps → Additional Google services → Google Cloud Platform → Service status",
        "ON for everyone",
        "Inherited: On",
        "Override",
        "doesn’t need permission to create projects",
        "Project info",
        "record the exact Project ID for the installer",
        "confirm billing is enabled before the installer runs setup",
        "search for IAM at the top of the console",
        "View by principals",
        "with no inherited source or condition",
        "the Owner line itself must have no entry in Inheritance",
        "Never give the installer the Owner’s Google password",
        "setup enables the Places API automatically",
    ):
        assert snippet in owner_text
    owner_terms = owner.select("a[href='https://console.developers.google.com/terms/cloud']")
    assert len(owner_terms) == 1
    assert owner_terms[0].get_text(strip=True) == "Google Cloud service-terms page"
    owner_maps = owner.select("a[href='https://console.developers.google.com/terms/maps']")
    assert len(owner_maps) == 1
    assert owner_maps[0].get_text(strip=True) == "Google Maps Platform terms page"
    assert (
        owner.select(
            "a[href='https://console.cloud.google.com/apis/library/places.googleapis.com']"
        )
        == []
    )

    installer_text = _normalize_text(installer)
    for snippet in (
        "separate browser profile",
        "Agree and continue",
        "Don’t click Start free",
        "create a project, or manually enable APIs",
        "Confirm the active gcloud CLI email",
        "Are you installing Lagniappe for a different permanent Owner?",
        "lists only active projects where the authenticated installer has a "
        "direct, unconditional Project Owner role",
        "never offers project creation in delegated mode",
        "enables Google Sign-In, and grants the installer temporary Lagniappe "
        "Administrator access",
        "without extra yes/no prompts",
        "./setup.sh handoff",
        "only after the permanent Owner has explicitly authorized you to do so",
    ):
        assert snippet in installer_text
    assert (
        installer.select("a[href='https://console.developers.google.com/terms/cloud']")
        == []
    )
    assert (
        installer.select("a[href='https://console.developers.google.com/terms/maps']")
        == []
    )

    console_links = delegated.select("a[href='https://console.cloud.google.com/']")
    assert len(console_links) == 2
    assert console_links[0].get_text(strip=True) == "Google Cloud console"
    assert len(delegated.select("summary [data-icon='down']")) == 2


def test_public_manual_discovery_follows_indexing_setting(
    monkeypatch: pytest.MonkeyPatch,
    http_client,
):
    """/robots.txt, /sitemap.xml, and /manual/security X-Robots-Tag follow PUBLIC_PAGE_INDEXING."""
    monkeypatch.setattr(CONFIG, "PUBLIC_MANUAL", True)
    indexing_state = {"enabled": True}
    sitemap_cache: dict[bool, str] = {}

    monkeypatch.setattr(
        public_pages,
        "runtime_settings",
        lambda *_a, **_k: {"PUBLIC_PAGE_INDEXING": indexing_state["enabled"]},
    )
    monkeypatch.setattr(
        cache,
        "cached_public_directory",
        lambda _builder: {
            "schema": 1,
            "site_indexing": indexing_state["enabled"],
            "groups": [],
        },
    )

    def fake_cached_sitemap(builder, *, public_manual=False):
        if public_manual not in sitemap_cache:
            sitemap_cache[public_manual] = builder()
        return sitemap_cache[public_manual]

    monkeypatch.setattr(cache, "cached_sitemap", fake_cached_sitemap)

    robots = http_client.get("/robots.txt")
    assert robots.status_code == 200
    robots_text = robots.get_data(as_text=True)
    assert "Allow: /manual/" in robots_text
    assert "Disallow: /manual/section/" in robots_text
    assert f"Sitemap: {absolute_url('/sitemap.xml')}" in robots_text

    sitemap = http_client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    cached_sitemap = http_client.get("/sitemap.xml")
    assert cached_sitemap.status_code == 200
    sitemap_text = sitemap.get_data(as_text=True)
    assert cached_sitemap.get_data(as_text=True) == sitemap_text
    for section in MANUAL_SECTIONS:
        path = "/manual/" if section["key"] == "overview" else f"/manual/{section['key']}"
        assert f"<loc>{absolute_url(path)}</loc>" in sitemap_text
    assert "/manual/overview" not in sitemap_text
    assert "/manual/section/" not in sitemap_text

    enabled_manual = http_client.get("/manual/security")
    assert enabled_manual.status_code == 200
    assert enabled_manual.headers["X-Robots-Tag"] == "index, follow"

    indexing_state["enabled"] = False
    sitemap_cache.clear()
    robots_off = http_client.get("/robots.txt")
    assert robots_off.status_code == 200
    robots_off_text = robots_off.get_data(as_text=True)
    assert "Allow: /manual/" in robots_off_text
    assert "Disallow: /manual/section/" in robots_off_text
    assert "Sitemap:" not in robots_off_text
    assert http_client.get("/sitemap.xml").status_code == 404

    disabled_manual = http_client.get("/manual/security")
    assert disabled_manual.status_code == 200
    assert disabled_manual.headers["X-Robots-Tag"] == "noindex, follow"


# ---------------------------------------------------------------------------
# 002n_home_report_filters downshift
# ---------------------------------------------------------------------------


def test_bulk_report_delete_rechecks_ownership_and_validates_input(
    monkeypatch: pytest.MonkeyPatch,
    authenticated_http_client,
):
    """DELETE /tools/reports/executed validates payload types and deletes only own executed proposals."""
    _patch_entity_keys(monkeypatch)
    user = _make_user(
        email="bulk-owner@example.test",
        urlsafe_key="bulk-owner-key",
        page_key="bulk-owner-page",
        is_admin=False,
        is_owner=False,
        ai_access=AI.NONE,
    )
    foreign_user = _make_user(
        email="bulk-foreign@example.test",
        urlsafe_key="bulk-foreign-key",
        page_key="bulk-foreign-page",
        is_admin=False,
        is_owner=False,
        ai_access=AI.NONE,
    )
    own = _make_report(
        user,
        urlsafe_key="own-executed",
        status="complete",
        proposal={"summary": "Done", "actions": [{"type": "needs_review", "data": {}}]},
    )
    foreign = _make_report(
        foreign_user,
        urlsafe_key="foreign-executed",
        status="complete",
        proposal={"summary": "Foreign", "actions": [{"type": "needs_review", "data": {}}]},
    )
    ask = _make_report(
        user,
        urlsafe_key="own-answer",
        status="complete",
        proposal={"summary": "Answer", "actions": []},
    )
    active = _make_report(
        user,
        urlsafe_key="own-active",
        status="ready",
        proposal={"summary": "Active", "actions": [{"type": "needs_review", "data": {}}]},
    )
    store = {
        own.urlsafe_key: own,
        foreign.urlsafe_key: foreign,
        ask.urlsafe_key: ask,
        active.urlsafe_key: active,
    }
    deleted_keys: list[str] = []
    touched: list[object] = []

    def fake_delete_report(report):
        deleted_keys.append(report.urlsafe_key)
        store.pop(report.urlsafe_key, None)
        return agent_api_store.PLAN_OPERATION_COMMITTED

    monkeypatch.setattr(Entities, "fetch_one", lambda key, **_kw: store.get(key))
    monkeypatch.setattr(Entities, "touch", lambda actor: touched.append(actor))
    monkeypatch.setattr(report_history, "delete_report_record", fake_delete_report)

    client = authenticated_http_client(user)
    token = _csrf_token(client)
    headers = {"X-CSRFToken": token, "X-Lagniappe-Request": "true"}

    for invalid in ({}, {"keys": "all"}, {"keys": [1]}, {"keys": [""]}):
        bad = client.delete("/tools/reports/executed", json=invalid, headers=headers)
        assert bad.status_code == 422, invalid

    response = client.delete(
        "/tools/reports/executed",
        json={
            "keys": [
                foreign.urlsafe_key,
                ask.urlsafe_key,
                active.urlsafe_key,
                own.urlsafe_key,
            ]
        },
        headers=headers,
    )
    assert response.status_code == 200
    assert response.get_json() == {
        "deleted": [own.urlsafe_key],
        "skipped": [foreign.urlsafe_key, ask.urlsafe_key, active.urlsafe_key],
        "failed": [],
    }
    assert deleted_keys == [own.urlsafe_key]
    assert set(store) == {foreign.urlsafe_key, ask.urlsafe_key, active.urlsafe_key}
    assert touched == [user]


def test_delete_reports_bulk_validates_payload_enforces_guest_guard_and_forwards_snapshot(
    monkeypatch,
    authenticated_http_client,
):
    """DELETE /tools/reports/bulk validates category/snapshot/visible_keys and blocks public & demo guests."""
    _patch_entity_keys(monkeypatch)
    user = _make_user(
        email="bulk-tab-owner@example.test",
        urlsafe_key="bulk-tab-owner-key",
        page_key="bulk-tab-owner-page",
        is_admin=False,
        is_owner=False,
        ai_access=AI.NONE,
    )
    calls: list[dict[str, object]] = []

    def fake_delete_for_tab(actor, category, *, before=None, visible_keys=()):
        calls.append(
            {
                "actor": actor,
                "category": category,
                "before": before,
                "visible_keys": list(visible_keys),
            }
        )
        return {
            "deleted": ["rep-1"],
            "skipped": [],
            "failed": [],
            "skipped_in_progress": 1,
        }

    monkeypatch.setattr(report_history, "delete_reports_for_tab", fake_delete_for_tab)

    client = authenticated_http_client(user)
    token = _csrf_token(client)
    headers = {"X-CSRFToken": token, "X-Lagniappe-Request": "true"}

    for invalid in (
        {},
        {"category": "invalid"},
        {"category": "active", "before": "not-a-timestamp"},
        {"category": "active", "before": 123},
        {"category": "active", "visible_keys": "k1"},
        {"category": "active", "visible_keys": [""]},
    ):
        bad = client.delete("/tools/reports/bulk", json=invalid, headers=headers)
        assert bad.status_code == 422, invalid

    response = client.delete(
        "/tools/reports/bulk",
        json={
            "category": "active",
            "before": "2026-12-18T12:34:56Z",
            "visible_keys": ["rep-1", "rep-2"],
        },
        headers=headers,
    )
    assert response.status_code == 200
    assert response.get_json() == {
        "deleted": ["rep-1"],
        "skipped": [],
        "failed": [],
        "skipped_in_progress": 1,
    }
    assert len(calls) == 1
    assert calls[0]["actor"] is user
    assert calls[0]["category"] == "active"
    assert calls[0]["before"] == datetime(2026, 12, 18, 12, 34, 56, tzinfo=UTC)
    assert calls[0]["visible_keys"] == ["rep-1", "rep-2"]

    demo_user = _make_user(
        email="demo-guest@example.test",
        urlsafe_key="demo-guest-key",
        page_key="demo-guest-page",
        is_admin=False,
        is_owner=False,
        ai_access=AI.NONE,
    )
    monkeypatch.setattr(
        "lagniappe.core.entities.user.CONFIG.DEMO_GUEST_EMAIL",
        "demo-guest@example.test",
    )
    demo_client = authenticated_http_client(demo_user)
    demo_token = _csrf_token(demo_client)
    demo_headers = {"X-CSRFToken": demo_token, "X-Lagniappe-Request": "true"}
    assert (
        demo_client.delete(
            "/tools/reports/bulk", json={"category": "executed"}, headers=demo_headers
        ).status_code
        == 403
    )
    assert (
        demo_client.delete(
            "/tools/reports/executed", json={"keys": ["k1"]}, headers=demo_headers
        ).status_code
        == 403
    )


def test_web_share_target_redirects_preserve_share_across_login(
    http_client,
    authenticated_http_client,
    monkeypatch: pytest.MonkeyPatch,
):
    from urllib.parse import parse_qs, urlsplit

    _patch_entity_keys(monkeypatch)

    anon_share = http_client.get("/?share=abc-123_XYZ", follow_redirects=False)
    assert anon_share.status_code == 302
    parsed_share = urlsplit(anon_share.headers["Location"])
    assert parsed_share.path == "/users/login"
    assert parse_qs(parsed_share.query)["next"] == ["/?share=abc-123_XYZ"]
    with app.test_request_context("/users/login"):
        assert (
            login_routes._safe_redirect_target(parse_qs(parsed_share.query)["next"][0])
            == "/?share=abc-123_XYZ"
        )

    bad_share = http_client.get("/?share=bad/value", follow_redirects=False)
    assert bad_share.status_code == 302
    assert urlsplit(bad_share.headers["Location"]).path == "/public/"

    anon_fallback = http_client.get("/tools/share-target", follow_redirects=False)
    assert anon_fallback.status_code == 302
    parsed_fallback = urlsplit(anon_fallback.headers["Location"])
    assert parsed_fallback.path == "/users/login"
    assert parse_qs(parsed_fallback.query)["next"] == ["/"]
    assert "no-store" in (anon_fallback.headers.get("Cache-Control") or "")

    user = _make_user(is_admin=False, is_owner=False, ai_access=AI.ASK)
    auth_client = authenticated_http_client(user)
    auth_fallback = auth_client.get("/tools/share-target", follow_redirects=False)
    assert auth_fallback.status_code == 302
    assert urlsplit(auth_fallback.headers["Location"]).path == "/"
    assert "no-store" in (auth_fallback.headers.get("Cache-Control") or "")


def test_external_only_site_settings_and_home_work_without_builtin_ai(
    authenticated_http_client,
    monkeypatch: pytest.MonkeyPatch,
):
    from lagniappe.web.routes.home import site as site_routes

    _patch_entity_keys(monkeypatch)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", False)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)

    saved_ai: list[dict[str, object]] = []
    bumped: list[str] = []
    monkeypatch.setattr(
        site_routes,
        "load_ai_settings_payload",
        lambda *args, **kwargs: pytest.fail(
            "Vertex AI model discovery must not run when AI_ENABLED is False"
        ),
    )
    monkeypatch.setattr(
        site_routes,
        "runtime_ai_settings",
        lambda config=CONFIG: {
            "AI_MODEL": "gemini-4-neon",
            "AI_UTILITY_MODEL": "gemini-helium",
            "AI_IMAGE_MODEL": "gemini-nano-banana-3",
            "AI_LOCATION": "global",
            "AI_AUTO_EXECUTE": False,
        },
    )
    monkeypatch.setattr(
        site_routes.site_database,
        "save_ai",
        lambda payload: saved_ai.append(dict(payload)),
    )
    monkeypatch.setattr(
        site_routes.site_database,
        "bump_fingerprint",
        lambda name: bumped.append(name),
    )

    owner = _make_user(is_admin=True, is_owner=True, ai_access=AI.NONE)
    client = authenticated_http_client(owner)
    token = _csrf_token(client)
    headers = {"X-CSRFToken": token, "X-Lagniappe-Request": "true"}

    # External-only mode allows saving AI_AUTO_EXECUTE without calling Vertex discovery.
    resp = client.post(
        "/l/set-ai-settings",
        json={"AI_AUTO_EXECUTE": True},
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.get_json() == {
        "ai_settings": {"AI_AUTO_EXECUTE": True},
        "ai_model_options": {},
    }
    assert saved_ai and saved_ai[-1]["AI_AUTO_EXECUTE"] is True
    assert bumped == ["home"]

    # Disabling both built-in AI and External API rejects /l/set-ai-settings.
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", False)
    blocked = client.post(
        "/l/set-ai-settings",
        json={"AI_AUTO_EXECUTE": False},
        headers=headers,
    )
    assert blocked.status_code == 403

