"""Offline HTTP template tests for the tabbed AI report view."""

from __future__ import annotations

from types import SimpleNamespace

from typing import Any, cast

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
    automation_manifest: dict[str, Any] | None = None,
    input_files: list[Any] | None = None,
    deferred_job: dict[str, Any] | None = None,
    editable: bool = True,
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
        modified = None
        name = "Test Plan"
        note = "Test note"
        summary = "Test summary"
        instructions = "Do the work"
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
            self.automation_manifest = automation_manifest
            self.input_files = list(input_files or [])
            self.deferred_job = deferred_job
            self.properties = report_properties
            self._editable = editable

        def allowed(self, action: Action, user: Any = None) -> bool:
            if action == Action.EDIT and not self._editable:
                return False
            return Action.DELETE.implies(action)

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


def test_plan_header_uses_entity_title_menu_without_close_button():
    ready_report = _fake_report(
        status="ready",
        proposal={
            "summary": "Create a new page.",
            "actions": [{"type": "create_page", "display_label": "Create Page"}],
        },
    )
    html = _render(ready_report)

    assert 'lp-menu="title"' in html
    assert 'aria-label="Plan actions"' in html
    assert 'data-report-action="rename"' in html
    assert 'lp-delete' in html
    assert 'data-return-url="/"' in html
    assert 'data-can-rename="true"' in html
    assert 'data-rename-route="/tools/reports/report-key-1/rename"' in html
    assert 'aria-label="Close"' not in html

    automation_report = _fake_report(
        status="complete",
        origin="automation",
        automation_manifest={"automation_key": "auto-key-1"},
        proposal={"summary": "Done.", "actions": []},
    )
    automation_html = _render(automation_report)
    assert 'data-return-url="/automations/auto-key-1"' in automation_html

    pending_report = _fake_report(status="pending", pending=True)
    pending_html = _render(pending_report)
    assert 'data-can-rename="false"' in pending_html
    assert 'data-report-action="rename"' not in pending_html
    assert 'lp-menu="title"' in pending_html
    assert 'lp-delete' in pending_html


def test_rename_report_route_updates_name_and_validates_input(monkeypatch):
    from lagniappe.web.routes.tools import main as tools_main

    report = _fake_report(status="ready")
    saved: list[tuple[Any, Any]] = []
    user = _FakeReportUser()
    rename_view = cast(Any, tools_main.rename_report).__wrapped__

    monkeypatch.setattr(tools_main, "authenticated_user", lambda: user)
    monkeypatch.setattr(tools_main, "_get_report", lambda key: report)
    monkeypatch.setattr(
        tools_main.Entities,
        "save",
        lambda entity, actor=None: saved.append((entity, actor)),
    )

    with app.test_request_context(
        f"/tools/reports/{report.urlsafe_key}/rename",
        method="POST",
        json={"name": "  Lighting   Plan  "},
    ):
        response = app.make_response(rename_view(report.urlsafe_key))
        assert response.status_code == 200
        assert response.get_json() == {
            "name": "Lighting Plan",
            "fingerprint": "fp-1",
        }
        assert report.name == "Lighting Plan"
        assert len(saved) == 1

    with app.test_request_context(
        f"/tools/reports/{report.urlsafe_key}/rename",
        method="POST",
        json={"name": "   "},
    ):
        response = app.make_response(rename_view(report.urlsafe_key))
        assert response.status_code == 422

    with app.test_request_context(
        f"/tools/reports/{report.urlsafe_key}/rename",
        method="POST",
        json={"name": "x" * 121},
    ):
        response = app.make_response(rename_view(report.urlsafe_key))
        assert response.status_code == 422

    report.pending = True
    with app.test_request_context(
        f"/tools/reports/{report.urlsafe_key}/rename",
        method="POST",
        json={"name": "Blocked while pending"},
    ):
        response = app.make_response(rename_view(report.urlsafe_key))
        assert response.status_code == 409

    readonly_report = _fake_report(status="ready", editable=False)
    monkeypatch.setattr(tools_main, "_get_report", lambda key: readonly_report)
    with app.test_request_context(
        f"/tools/reports/{readonly_report.urlsafe_key}/rename",
        method="POST",
        json={"name": "Denied"},
    ):
        with pytest.raises(Exception) as exc_info:
            rename_view(readonly_report.urlsafe_key)
        assert getattr(exc_info.value, "code", None) == 403


def test_result_tab_renders_accurate_labels_for_page_image_update_and_delete_actions():
    page_entity = {
        "id": "page-1",
        "kind": "page",
        "name": "The Daughters of Edward Darley Boit",
        "url": "/pages/page-1",
    }
    report = _fake_report(
        status="complete",
        result={
            "status": "complete",
            "actions": [
                {
                    "type": "create_page",
                    "status": "complete",
                    "created": True,
                    "entity": page_entity,
                },
                {
                    "type": "set_page_image",
                    "status": "complete",
                    "replaced": False,
                    "entity": page_entity,
                },
                {
                    "type": "set_page_image",
                    "status": "complete",
                    "replaced": True,
                    "entity": page_entity,
                },
                {
                    "type": "remove_page_image",
                    "status": "complete",
                    "removed": True,
                    "entity": page_entity,
                },
                {
                    "type": "remove_page_image",
                    "status": "complete",
                    "removed": False,
                    "entity": page_entity,
                },
                {
                    "type": "update_artifact",
                    "status": "complete",
                    "updated_in_place": True,
                    "entity": {
                        "id": "file-art",
                        "kind": "file",
                        "name": "Gallery Map",
                        "url": "/files/file-art",
                    },
                },
                {
                    "type": "update_category",
                    "status": "complete",
                    "entity": {
                        "id": "cat-1",
                        "kind": "category",
                        "name": "Art",
                        "url": "/categories/cat-1",
                    },
                },
                {
                    "type": "update_file",
                    "status": "complete",
                    "entity": {
                        "id": "file-2",
                        "kind": "file",
                        "name": "Catalog Note",
                        "url": "/files/file-2",
                    },
                },
                {
                    "type": "update_model_task",
                    "status": "complete",
                    "entity": {
                        "id": "model-1",
                        "kind": "model",
                        "name": "Frame Inspection",
                        "url": "/projects/p1",
                    },
                },
                {
                    "type": "delete_page",
                    "status": "complete",
                    "deleted": True,
                    "entity": {
                        "id": "page-old",
                        "kind": "page",
                        "name": "Draft Duplicate",
                        "url": "/pages/page-old",
                    },
                },
                {
                    "type": "delete_model_task",
                    "status": "complete",
                    "deleted": True,
                    "entity": {
                        "id": "model-old",
                        "kind": "model",
                        "name": "Obsolete Step",
                        "url": "/projects/p1",
                    },
                },
            ],
        },
    )
    html = _render(report)

    assert html.count("Created Page:") == 1
    assert "Set Page Image:" in html
    assert "Updated Page Image:" in html
    assert "Removed Page Image:" in html
    assert "Page Image Already Absent:" in html
    assert "Artifact Updated:" in html
    assert "Category Updated:" in html
    assert "File Updated:" in html
    assert "Model Task Updated:" in html
    assert "Deleted Page: Draft Duplicate" in html
    assert "Deleted Model Task: Obsolete Step" in html
    # Deleted entities should not link to a removed URL.
    assert 'href="/pages/page-old"' not in html
    assert "Created File:" not in html
    assert "Created Category:" not in html
