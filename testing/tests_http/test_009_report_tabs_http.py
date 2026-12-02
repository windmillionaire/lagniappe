"""Offline HTTP template tests for the tabbed AI report view."""

from __future__ import annotations

from types import SimpleNamespace

from typing import Any

import pytest
from flask import render_template
from flask_login import login_user

from lagniappe.core.definitions import AI, Action
from lagniappe.core.tools.files.html import sanitize_html
from lagniappe.web import app


pytestmark = pytest.mark.http


class _FakeReportUser:
    def __init__(self, tier: AI = AI.CREATE) -> None:
        self.email = "owner@example.test"
        self.name = "Owner"
        self.hash = "owner-hash"
        self.urlsafe_key = "owner-key"
        self.page = SimpleNamespace(urlsafe_key="owner-page-key")
        self.is_authenticated = True
        self.is_active = True
        self.is_anonymous = False
        self.is_public = False
        self.is_admin = True
        self.is_owner = True
        self.invalidate_cache = False
        self.db: dict[str, object] = {}
        self._tier = tier

    def get_id(self) -> str:
        return self.email

    def access(self, required: AI) -> bool:
        return self._tier.implies(required)


def _fake_report(
    *,
    status: str = "ready",
    pending: bool = False,
    output_kind: str = "plan",
    origin: str = "web",
    proposal: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
    error: str | None = None,
    answer_html: str | None = None,
    db: dict[str, Any] | None = None,
    inbound_manifest: dict[str, Any] | None = None,
    input_files: list[Any] | None = None,
    deferred_job: dict[str, Any] | None = None,
) -> Any:
    actions: list[dict[str, Any]] = list((proposal or {}).get("actions") or [])
    result_actions: list[dict[str, Any]] = list((result or {}).get("actions") or [])
    display_actions = [
        {
            "action_index": index,
            "group_action_indexes": [index],
            "skip_dependencies": True,
            "skip": bool(action.get("skip")),
            "type": action.get("type"),
            "display_label": action.get("display_label") or f"Action {index}",
            "data": action.get("data") or {},
            "details": [],
            "support": [],
            "reason": action.get("reason"),
        }
        for index, action in enumerate(actions, start=1)
    ]
    by_type: dict[str, int] = {}
    for action in actions:
        kind = str(action.get("type") or "action")
        by_type[kind] = by_type.get(kind, 0) + 1

    report_properties = SimpleNamespace(
        proposal=SimpleNamespace(
            answer_html=sanitize_html(answer_html) if answer_html else None,
            action_summary={"total": len(actions), "by_type": by_type, "maximum": None},
            display_actions=display_actions,
        ),
        result=SimpleNamespace(grouped_actions=result_actions),
    )

    class _FakeReport:
        available = True
        urlsafe_key = "report-key-1"
        fingerprint = "fp-1"
        hash = "report-hash-1"
        name = "Test Plan"
        note = "Test note"
        summary = "Test summary"
        instructions = "Do the work"
        automation_manifest = None
        _operation_status = None

        def __init__(self) -> None:
            self.status = status
            self.pending = pending
            self.output_kind = output_kind
            self.origin = origin
            self.proposal = proposal
            self.result = result
            self.error = error
            self.db = dict(db or {})
            self.inbound_manifest = inbound_manifest
            self.input_files = list(input_files or [])
            self.deferred_job = deferred_job
            self.properties = report_properties

        def allowed(self, action: Action) -> bool:
            return action == Action.DELETE

    return _FakeReport()


def _render(report, *, tier: AI = AI.CREATE) -> str:
    user = _FakeReportUser(tier=tier)
    with app.test_request_context(f"/tools/reports/{report.urlsafe_key}"):
        login_user(user)
        return render_template(
            "tools/report.html",
            report=report,
            schema_impacts={},
            migration_pending=False,
        )


def test_ready_plan_renders_single_plan_tab_and_banners_above_tabs():
    report = _fake_report(
        status="ready",
        proposal={
            "summary": "Create a new page.",
            "actions": [{"type": "create_page", "display_label": "Create Page"}],
        },
        db={
            "auto_execute_pause_reason": "Requires manual confirmation.",
            "correction": {"source": "orig-key"},
        },
    )
    html = _render(report)

    assert 'data-default-tab="plan"' in html
    assert 'id="plan"' in html
    assert 'id="answer"' not in html
    assert 'id="result"' not in html
    assert 'data-role="flipper"' not in html
    assert html.index('data-role="report-banners"') < html.index('id="tabs"')
    assert html.index('data-role="auto-execute-paused"') < html.index('id="tabs"')
    assert html.index('data-role="report-correction-source"') < html.index('id="tabs"')
    assert html.index('id="plan"') < html.index('data-role="run-report-form"')
    assert html.index('id="plan"') < html.index('data-role="revise-report-form"')


def test_executed_plan_defaults_to_result_tab_and_keeps_superseded_above_tabs():
    report = _fake_report(
        status="complete",
        proposal={
            "summary": "Create a new page.",
            "actions": [{"type": "create_page", "display_label": "Create Page"}],
        },
        result={
            "status": "complete",
            "ledger_version": 1,
            "actions": [
                {"status": "complete", "type": "create_page", "display_label": "Page"}
            ],
        },
        db={"correction_children": ["child-1"]},
    )
    html = _render(report)

    assert 'data-default-tab="result"' in html
    assert 'id="plan"' in html
    assert 'id="result"' in html
    assert 'lp-show="plan:active"' in html
    assert 'lp-show="result:active"' in html
    assert 'data-role="flipper"' in html
    assert html.index('data-role="report-correction-child"') < html.index('id="tabs"')
    assert html.index('id="result"') < html.index('data-role="report-result"')
    assert html.index('id="result"') < html.index('data-role="revise-report-form"')
    assert "Create corrective plan" in html
    assert 'data-role="run-report-form"' not in html


def test_failed_executed_plan_shows_status_above_tabs_and_retry_in_result_tab():
    report = _fake_report(
        status="failed",
        error="Injected action failure.",
        proposal={
            "summary": "Create a new page.",
            "actions": [{"type": "create_page", "display_label": "Create Page"}],
        },
        result={
            "status": "failed",
            "ledger_version": 1,
            "actions": [
                {
                    "status": "failed",
                    "type": "create_page",
                    "display_label": "Page",
                    "error": "Injected action failure.",
                }
            ],
        },
    )
    html = _render(report)

    assert 'data-default-tab="result"' in html
    assert html.index('data-role="report-status"') < html.index('id="tabs"')
    assert html.index('id="result"') < html.index('data-role="retry-report-form"')


def test_ask_report_defaults_to_answer_tab_with_and_without_actions():
    answer_only = _fake_report(
        status="complete",
        output_kind="answer",
        proposal={"summary": "Total is $42.", "actions": []},
        answer_html="<p>Total is $42.</p>",
    )
    answer_html = _render(answer_only)
    assert 'data-default-tab="answer"' in answer_html
    assert 'id="answer"' in answer_html
    assert 'id="plan"' not in answer_html
    assert 'id="result"' not in answer_html
    assert 'data-role="flipper"' not in answer_html
    assert answer_html.index('id="answer"') < answer_html.index(
        'data-role="revise-report-form"'
    )

    answer_with_actions = _fake_report(
        status="ready",
        output_kind="answer",
        proposal={
            "summary": "Suggested cleanup.",
            "actions": [{"type": "create_task", "display_label": "Follow up"}],
        },
        answer_html="<p>Here is the answer.</p>",
    )
    both_html = _render(answer_with_actions)
    assert 'data-default-tab="answer"' in both_html
    assert 'id="answer"' in both_html
    assert 'id="plan"' in both_html
    assert 'lp-show="answer:active"' in both_html
    assert 'lp-show="plan:active"' in both_html
    assert both_html.index('id="plan"') < both_html.index('data-role="run-report-form"')


def test_failed_email_report_without_proposal_renders_status_and_email_disclosure():
    report = _fake_report(
        status="failed",
        origin="email",
        error="Processing failed.",
        inbound_manifest={
            "subject": "Fwd: Invoice",
            "body": "Invoice details",
            "requested_tool": "ai",
            "resolved_tool": "organize",
        },
        proposal=None,
        result=None,
    )
    html = _render(report)

    assert 'id="tabs"' not in html
    assert 'data-role="report-status"' in html
    assert 'data-role="email-submission"' in html
