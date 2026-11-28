"""Post-run settlement, email/notification delivery, failure pause, and pruning."""

from __future__ import annotations

from datetime import UTC, datetime
import re
from typing import TYPE_CHECKING, cast

from lagniappe.core import exceptions
from lagniappe.core.definitions import Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.entities.automation import (
    MAX_CONSECUTIVE_FAILURES,
    RUN_HISTORY_RETENTION_LIMIT,
)
from lagniappe.core.tools.ai.report_history import delete_report_record
from lagniappe.core.tools.automations import scheduler as automation_scheduler
from lagniappe.core.tools.database import automations as database_automations
from lagniappe.core.tools.email.automations import send_automation_email
from lagniappe.core.tools.notifications import service as notification_service

if TYPE_CHECKING:
    from lagniappe.core.entities.ai_report import AIReport
    from lagniappe.core.entities.automation import Automation
    from lagniappe.core.entities.user import User


NOTHING_TO_REPORT_SENTINEL = "[NOTHING_TO_REPORT]"
_SENTINEL_RE = re.compile(r"\[\s*NOTHING_TO_REPORT\s*\]", re.IGNORECASE)


def _strip_sentinel(text: str | None) -> tuple[str, bool]:
    raw = str(text or "")
    matched = bool(_SENTINEL_RE.search(raw))
    cleaned = _SENTINEL_RE.sub("", raw).strip()
    return cleaned, matched


def _resolve_owner_and_automation(
    report: AIReport,
) -> tuple[Automation | None, User | None]:
    if getattr(report, "origin", None) != "automation":
        return None, None
    parent_key = report.properties.parent.key
    user_key = report.properties.user.key
    if not parent_key or not user_key:
        return None, None
    loaded = Entities.fetch(parent_key, user_key, request=Fetch.direct())
    automation = next(
        (cast("Automation", e) for e in loaded if getattr(e, "entity_kind", None) == "automation"),
        None,
    )
    user = next(
        (cast("User", e) for e in loaded if getattr(e, "entity_kind", None) == "user"),
        None,
    )
    return automation, user


def prune_automation_history(
    automation: Automation, *, keep: int = RUN_HISTORY_RETENTION_LIMIT
) -> int:
    """Keep the most recent ``keep`` completed/skipped/failed runs; never prune Needs review."""
    rows = database_automations.all_automation_reports(automation.key)
    if len(rows) <= keep:
        return 0
    reports = [
        cast("AIReport", e)
        for e in Entities.fetch(*rows, request=Fetch.direct())
        if getattr(e, "entity_kind", None) == "report"
    ]
    prunable = [
        rep
        for rep in reports
        if rep.status in {"complete", "failed", "cancelled"}
        and not rep.pending
    ]
    if len(prunable) <= keep:
        return 0
    deleted = 0
    for stale in prunable[keep:]:
        try:
            outcome = delete_report_record(stale)
            if outcome == "deleted":
                deleted += 1
        except Exception as error:
            exceptions.capture(
                error,
                context={
                    "operation": "automation-history-prune",
                    "automation_key": automation.urlsafe_key,
                    "report_key": stale.urlsafe_key,
                },
            )
    return deleted


def _detect_and_clean_empty(report: AIReport, *, skip_if_empty: bool) -> bool:
    if not skip_if_empty:
        return False
    proposal = report.proposal if isinstance(report.proposal, dict) else None
    if not proposal:
        return False
    if proposal.get("actions"):
        return False
    answer_clean, answer_hit = _strip_sentinel(cast(str | None, proposal.get("answer_markdown")))
    summary_clean, summary_hit = _strip_sentinel(cast(str | None, proposal.get("summary")))
    if not (answer_hit or summary_hit):
        return False
    updated_proposal = dict(proposal)
    updated_proposal["answer_markdown"] = answer_clean or "Nothing to report."
    updated_proposal["summary"] = summary_clean or "Nothing to report."
    report.proposal = updated_proposal
    report.summary = updated_proposal["summary"]
    manifest = dict(report.automation_manifest or {})
    manifest["skipped_empty"] = True
    report.automation_manifest = manifest
    Entities.save_root(
        report,
        property_mask=("proposal", "summary", "automation_manifest"),
    )
    return True


def on_report_settled(report: AIReport) -> None:
    """Finalize automation state, delivery, and retention after report generation or execution."""
    automation, user = _resolve_owner_and_automation(report)
    if not automation or not user:
        return

    manifest = dict(report.automation_manifest or {})
    delivery = automation.delivery
    skipped_empty = bool(manifest.get("skipped_empty")) or _detect_and_clean_empty(
        report, skip_if_empty=bool(delivery.get("skip_if_empty"))
    )

    if skipped_empty:
        status = "skipped"
        summary = "Nothing to report — delivery skipped."
    elif report.status == "ready" and (report.proposal or {}).get("actions"):
        status = "needs_review"
        summary = (
            str(report.db.get("auto_execute_pause_reason") or "").strip()
            or str(report.summary or "").strip()
            or "Proposed plan is ready for review."
        )
    elif report.status == "complete":
        status = "executed"
        summary = str(report.summary or "").strip() or "Completed."
    elif report.status == "failed":
        on_report_failed(report, str(report.error or "Automation run failed."))
        return
    else:
        return

    # Creator-only email delivery (idempotent via manifest flag).
    if (
        delivery.get("email_self")
        and not skipped_empty
        and not manifest.get("emailed")
        and status in {"executed", "needs_review"}
        and send_automation_email(automation, report, user)
    ):
        manifest["emailed"] = True
        report.automation_manifest = manifest
        Entities.save_root(report, property_mask=("automation_manifest",))

    # In-app notification when configured, or always when paused for browser review.
    should_notify = (
        not skipped_empty
        and not manifest.get("notified")
        and (bool(delivery.get("notify")) or status == "needs_review")
    )
    if should_notify:
        body = (
            f'Automation "{automation.name}" is ready for review.'
            if status == "needs_review"
            else f'Automation "{automation.name}" finished: {summary[:140]}'
        )
        try:
            notification_service.create_ordinary_notification(
                user,
                identifier=f"automation-run-{report.urlsafe_key}",
                body=body,
                target=report,
            )
            manifest["notified"] = True
            report.automation_manifest = manifest
            Entities.save_root(report, property_mask=("automation_manifest",))
        except Exception as error:
            exceptions.capture(
                error,
                context={
                    "operation": "automation-notify",
                    "automation_key": automation.urlsafe_key,
                    "report_key": report.urlsafe_key,
                },
            )

    automation.last_status = status
    automation.last_summary = summary[:240]
    automation.last_report_key = report.urlsafe_key
    automation.last_run_at = datetime.now(UTC)
    if automation.active_report_key == report.urlsafe_key:
        automation.active_report_key = None
    automation.consecutive_failures = 0
    Entities.save_root(
        automation,
        property_mask=(
            "last_status",
            "last_summary",
            "last_report_key",
            "last_run_at",
            "active_report_key",
            "consecutive_failures",
            "modified",
        ),
    )
    prune_automation_history(automation)


def on_report_failed(report: AIReport, error_message: str) -> None:
    """Record failure, auto-pause scheduled automations after 3 consecutive failures, and notify."""
    automation, user = _resolve_owner_and_automation(report)
    if not automation or not user:
        return

    manifest = dict(report.automation_manifest or {})
    if manifest.get("failure_recorded"):
        return
    manifest["failure_recorded"] = True
    report.automation_manifest = manifest
    Entities.save_root(report, property_mask=("automation_manifest",))

    failures = automation.consecutive_failures + 1
    auto_paused = False
    if automation.is_scheduled and automation.enabled and failures >= MAX_CONSECUTIVE_FAILURES:
        automation.enabled = False
        automation.schedule_generation = automation.schedule_generation + 1
        automation_scheduler.cancel_scheduled_task(automation.scheduled_task_name)
        automation.scheduled_task_name = None
        automation.next_run_at = None
        auto_paused = True

    clean_error = str(error_message or "Automation run failed.").strip()
    summary = (
        f"Auto-paused after {failures} consecutive failures: {clean_error}"
        if auto_paused
        else clean_error
    )

    automation.last_status = "failed"
    automation.last_summary = summary[:240]
    automation.last_report_key = report.urlsafe_key
    automation.last_run_at = datetime.now(UTC)
    if automation.active_report_key == report.urlsafe_key:
        automation.active_report_key = None
    automation.consecutive_failures = failures
    Entities.save_root(
        automation,
        property_mask=(
            "enabled",
            "schedule_generation",
            "scheduled_task_name",
            "next_run_at",
            "last_status",
            "last_summary",
            "last_report_key",
            "last_run_at",
            "active_report_key",
            "consecutive_failures",
            "modified",
        ),
    )

    try:
        body = (
            f'Automation "{automation.name}" was paused after {failures} consecutive failures.'
            if auto_paused
            else f'Automation "{automation.name}" failed: {clean_error[:140]}'
        )
        notification_service.create_ordinary_notification(
            user,
            identifier=f"automation-fail-{report.urlsafe_key}",
            body=body,
            target=report,
        )
    except Exception as error:
        exceptions.capture(
            error,
            context={
                "operation": "automation-fail-notify",
                "automation_key": automation.urlsafe_key,
            },
        )
    prune_automation_history(automation)
