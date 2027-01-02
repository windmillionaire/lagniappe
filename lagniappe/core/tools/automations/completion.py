"""Post-run settlement, email/notification delivery, failure pause, and pruning."""

from __future__ import annotations

from datetime import UTC, datetime
import json
import re
from typing import TYPE_CHECKING, cast

from lagniappe.core import exceptions
from lagniappe.core.definitions import Fetch, MutationOperation
from lagniappe.core.entities import Entities
from lagniappe.core.entities.automation import (
    MAX_CONSECUTIVE_FAILURES,
    RUN_HISTORY_RETENTION_LIMIT,
)
from lagniappe.core.properties.automation import MAX_COMPLETED_SUMMARY_LENGTH
from lagniappe.core.mutations import execute_mutation, plan_root
from lagniappe.core.mutations.base import MutationPlanBuilder
from lagniappe.core.tools.ai.report_history import delete_report_record
from lagniappe.core.tools.automations import scheduler as automation_scheduler
from lagniappe.core.tools.database import agent_api as agent_api_store
from lagniappe.core.tools.database import automations as database_automations
from lagniappe.core.tools.email.automations import send_automation_email
from lagniappe.core.tools.notifications import service as notification_service

if TYPE_CHECKING:
    from collections.abc import Mapping
    from google.cloud.datastore import Key
    from lagniappe.core.entities.ai_report import AIReport
    from lagniappe.core.entities.automation import Automation
    from lagniappe.core.entities.user import User


NOTHING_TO_REPORT_SENTINEL = "[NOTHING_TO_REPORT]"
_SENTINEL_RE = re.compile(r"\[\s*NOTHING_TO_REPORT\s*\]", re.IGNORECASE)
_SENTINEL_HTML_BLOCK_RE = re.compile(
    r"<p>\s*\[\s*NOTHING_TO_REPORT\s*\]\s*(?:<br\s*/?>\s*)?</p>",
    re.IGNORECASE,
)
_SENTINEL_HTML_INLINE_RE = re.compile(
    r"\[\s*NOTHING_TO_REPORT\s*\]\s*(?:<br\s*/?>)?",
    re.IGNORECASE,
)


def _strip_sentinel(text: str | None) -> tuple[str, bool]:
    raw = str(text or "")
    matched = bool(_SENTINEL_RE.search(raw))
    cleaned = _SENTINEL_RE.sub("", raw).strip()
    return cleaned, matched


def _strip_sentinel_html(html: str | None) -> tuple[str, bool]:
    raw = str(html or "")
    matched = bool(_SENTINEL_RE.search(raw))
    if not matched:
        return raw, False
    cleaned = _SENTINEL_HTML_BLOCK_RE.sub("", raw)
    cleaned = _SENTINEL_HTML_INLINE_RE.sub("", cleaned).strip()
    return cleaned, True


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
            if outcome == agent_api_store.PLAN_OPERATION_COMMITTED:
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
    proposal = report.proposal if isinstance(report.proposal, dict) else None
    if not proposal:
        return False
    structured_empty = proposal.get("nothing_to_report") is True
    answer_md_raw = proposal.get("answer_markdown")
    answer_html_raw = proposal.get("answer_html")
    summary_raw = proposal.get("summary")
    answer_md_clean, answer_md_hit = _strip_sentinel(answer_md_raw)
    answer_html_clean, answer_html_hit = _strip_sentinel_html(answer_html_raw)
    summary_clean, summary_hit = _strip_sentinel(summary_raw)
    sentinel_hit = answer_md_hit or answer_html_hit or summary_hit
    if not (structured_empty or sentinel_hit):
        return False

    has_actions = bool(proposal.get("actions"))
    mark_skipped = bool(skip_if_empty and not has_actions)

    mask: list[str] = []
    if sentinel_hit:
        updated_proposal = dict(proposal)
        if "answer_markdown" in updated_proposal:
            updated_proposal["answer_markdown"] = (
                answer_md_clean or "Nothing new to report."
            )
        if "answer_html" in updated_proposal:
            updated_proposal["answer_html"] = (
                answer_html_clean or "<p>Nothing new to report.</p>"
            )
        updated_proposal["summary"] = summary_clean or "Nothing new to report."
        report.proposal = updated_proposal
        report.summary = updated_proposal["summary"]
        processes = getattr(report, "processes", None)
        if isinstance(processes, dict) and processes.get("process"):
            report.db["process"] = json.dumps(processes["process"])
        mask.append("process")
    if mark_skipped:
        manifest = dict(report.automation_manifest or {})
        manifest["skipped_empty"] = True
        report.automation_manifest = manifest
        mask.append("automation_manifest")
    if mask:
        Entities.save_root(report, property_mask=tuple(mask))
    return mark_skipped


def _completed_memory_summary(report: AIReport, fallback_summary: str) -> str:
    proposal = report.proposal if isinstance(report.proposal, dict) else {}
    parts: list[str] = []
    headline = str(proposal.get("summary") or report.summary or fallback_summary or "").strip()
    if headline:
        parts.append(headline)
    answer_md = str(proposal.get("answer_markdown") or "").strip()
    if answer_md and answer_md != headline:
        parts.append(answer_md)
    combined = "\n\n".join(parts).strip() or fallback_summary
    if len(combined) > MAX_COMPLETED_SUMMARY_LENGTH:
        combined = combined[: MAX_COMPLETED_SUMMARY_LENGTH - 1].rstrip() + "…"
    return combined


def _finish_run(
    automation: Automation,
    report: AIReport,
    status: str,
    summary: str,
    *fields: str,
    report_mask: tuple[str, ...] = (),
    report_expected: Mapping[str, object] | None = None,
) -> bool:
    """Release only this run, even if another worker starts during delivery."""
    owner = automation.active_report_key
    if (owner or automation.last_report_key) not in (None, report.urlsafe_key):
        return False
    expected = {"active_report_key": owner, "last_run_at": automation.last_run_at}
    automation.last_status = status
    automation.last_summary = summary[:240]
    automation.last_report_key = report.urlsafe_key
    automation.last_run_at = datetime.now(UTC)
    automation.active_report_key = None
    automation_mask = (
        "last_status", "last_summary", "last_report_key", "last_run_at",
        "active_report_key", "modified", *fields,
    )
    assert automation.key is not None
    guards: list[tuple[Key, Mapping[str, object] | None]] = [
        (automation.key, expected)
    ]
    report_key = getattr(report, "key", None)
    if report_mask and report_key is not None:
        builder = MutationPlanBuilder(MutationOperation.SAVE, (automation, report))
        builder.add_write(
            automation,
            property_mask=automation_mask,
            property_updates=("modified",),
            reason="automation-finish-run",
        )
        builder.add_write(
            report,
            property_mask=report_mask,
            property_updates=(),
            reason="automation-failure-manifest",
        )
        plan = builder.build()
        if report_expected is not None:
            guards.append((report_key, report_expected))
    else:
        plan = plan_root(
            automation,
            property_mask=automation_mask,
            property_updates=("modified",),
        )
    try:
        execute_mutation(plan, guards=guards)
    except exceptions.MutationConflict:
        return False
    return True


def on_report_cancelled(report: AIReport) -> None:
    """Release the cancelled run without counting a failure or sending a notification."""
    automation, user = _resolve_owner_and_automation(report)
    if not automation or not user or automation.active_report_key != report.urlsafe_key:
        return
    if _finish_run(automation, report, "idle", "Automation run cancelled."):
        Entities.touch(user)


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
            "Automation is ready for review."
            if status == "needs_review"
            else "Automation finished."
        )
        try:
            notification_service.create_ordinary_notification(
                user,
                identifier=f"automation-run-{report.urlsafe_key}",
                body=body,
                target=report,
                suppress_email=bool(manifest.get("emailed")),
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

    automation.consecutive_failures = 0
    extra_fields = ["consecutive_failures"]
    if status in {"executed", "needs_review"}:
        automation.last_completed_run_at = datetime.now(UTC)
        automation.last_completed_summary = _completed_memory_summary(report, summary)
        extra_fields.extend(("last_completed_run_at", "last_completed_summary"))
    if _finish_run(automation, report, status, summary, *extra_fields):
        Entities.touch(user)
    prune_automation_history(automation)


def _notify_and_prune_failure(
    automation: Automation,
    user: User,
    report: AIReport,
    *,
    failures: int,
    auto_paused: bool,
) -> bool:
    notified = True
    try:
        body = (
            f"Automation paused after {failures} consecutive failures."
            if auto_paused
            else "Automation failed."
        )
        notification_service.create_ordinary_notification(
            user,
            identifier=f"automation-fail-{report.urlsafe_key}",
            body=body,
            target=report,
        )
    except Exception as error:
        notified = False
        exceptions.capture(
            error,
            context={
                "operation": "automation-fail-notify",
                "automation_key": automation.urlsafe_key,
            },
        )
    prune_automation_history(automation)
    return notified


def _complete_failure_side_effects(
    automation: Automation,
    user: User,
    report: AIReport,
    manifest: dict[str, object],
    *,
    failures: int,
    auto_paused: bool,
    previous_task: str | None,
) -> None:
    if auto_paused and previous_task:
        automation_scheduler.cancel_scheduled_task(previous_task)
    Entities.touch(user)
    if _notify_and_prune_failure(
        automation, user, report, failures=failures, auto_paused=auto_paused
    ):
        manifest["failure_settled"] = True
        manifest.pop("failure_previous_task", None)
        report.automation_manifest = manifest
        Entities.save_root(report, property_mask=("automation_manifest",))


def on_report_failed(report: AIReport, error_message: str) -> None:
    """Record failure, auto-pause scheduled automations after max consecutive failures, and notify."""
    automation, user = _resolve_owner_and_automation(report)
    if not automation or not user:
        return

    prior_manifest_raw = report.db.get("automation_manifest")
    prior_manifest = dict(report.automation_manifest or {})
    manifest = dict(prior_manifest)
    if manifest.get("failure_recorded"):
        if manifest.get("failure_settled"):
            return
        raw_previous_task = manifest.get("failure_previous_task")
        raw_failure_count = manifest.get("failure_count")
        failure_count = (
            raw_failure_count
            if isinstance(raw_failure_count, int)
            else automation.consecutive_failures
        )
        _complete_failure_side_effects(
            automation,
            user,
            report,
            manifest,
            failures=failure_count,
            auto_paused=bool(manifest.get("failure_auto_paused")),
            previous_task=raw_previous_task if isinstance(raw_previous_task, str) else None,
        )
        return

    is_scheduled_run = manifest.get("trigger_source") == "scheduled"
    failures = automation.consecutive_failures
    auto_paused = False
    previous_task = automation.scheduled_task_name
    fields: list[str] = []
    if is_scheduled_run:
        failures = automation.consecutive_failures + 1
        automation.consecutive_failures = failures
        fields.append("consecutive_failures")
        if automation.is_scheduled and automation.enabled and failures >= MAX_CONSECUTIVE_FAILURES:
            automation.enabled = False
            automation.schedule_generation = automation.schedule_generation + 1
            fields.extend(("enabled", "schedule_generation", "scheduled_task_name", "next_run_at"))
            automation.scheduled_task_name = None
            automation.next_run_at = None
            auto_paused = True

    clean_error = str(error_message or "Automation run failed.").strip()
    summary = (
        f"Auto-paused after {failures} consecutive failures: {clean_error}"
        if auto_paused
        else clean_error
    )

    manifest["failure_recorded"] = True
    manifest["failure_auto_paused"] = auto_paused
    manifest["failure_count"] = failures
    if auto_paused and previous_task:
        manifest["failure_previous_task"] = previous_task
    report.automation_manifest = manifest

    if not _finish_run(
        automation,
        report,
        "failed",
        summary,
        *fields,
        report_mask=("automation_manifest",),
        report_expected={"automation_manifest": prior_manifest_raw},
    ):
        report.automation_manifest = prior_manifest
        return
    _complete_failure_side_effects(
        automation,
        user,
        report,
        manifest,
        failures=failures,
        auto_paused=auto_paused,
        previous_task=previous_task,
    )
