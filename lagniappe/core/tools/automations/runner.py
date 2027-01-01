"""Automation execution orchestration, scheduled wakeups, and history management."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import deepcopy
from datetime import UTC, datetime
import hashlib
import re
from typing import TYPE_CHECKING, cast

from lagniappe import CONFIG
from lagniappe.core import exceptions
from lagniappe.core.definitions import AI, Action, DeferredJobSpec, DeferredJobType, Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.entities.automation import MAX_CONSECUTIVE_FAILURES
from lagniappe.core.mutations import execute_mutation, plan_root
from lagniappe.core.tools.ai.auto_execute import can_auto_execute_onsite_plan
from lagniappe.core.tools.ai import report_history
from lagniappe.core.tools.ai.report_history import delete_report_record
from lagniappe.core.tools.ai.reporting import uploads as report_uploads
from lagniappe.core.tools.automations import completion as automation_completion
from lagniappe.core.tools.automations import scheduler as automation_scheduler
from lagniappe.core.tools.automations import targets as automation_targets
from lagniappe.core.tools.database import agent_api as agent_api_store
from lagniappe.core.tools.database import automations as database_automations
from lagniappe.core.tools.dates import user_timezone
from lagniappe.core.tools.deferred_jobs.service import DeferredJobs

if TYPE_CHECKING:
    from google.cloud.datastore import Entity as DatastoreRow, Key
    from lagniappe.core.entities.ai_report import AIReport, ReportCreation
    from lagniappe.core.entities.automation import Automation
    from lagniappe.core.entities.file import File
    from lagniappe.core.entities.user import User


VOICE_UPLOAD_INPUT_NAME = "voice-note"
IMAGE_UPLOAD_INPUT_NAME = "automation-image"
_IMAGE_FILENAME_RE = re.compile(
    r"\.(?:png|jpe?g|gif|webp|bmp|svg|heic|heif|avif|ico|tiff?)$", re.IGNORECASE
)


def _is_image_manifest_record(record: Mapping[str, object]) -> bool:
    content_type = str(record.get("content_type") or "").strip().casefold()
    if content_type.startswith("image/"):
        return True
    if content_type and content_type != "application/octet-stream":
        return False
    filename = str(record.get("filename") or "").strip()
    return bool(_IMAGE_FILENAME_RE.search(filename))


def prepare_automation_upload_manifest(
    raw_manifest: object,
) -> list[dict[str, object]] | None:
    """Validate and normalize voice and image uploads attached to an automation run."""
    if raw_manifest is None:
        return None
    if not isinstance(raw_manifest, list):
        raise exceptions.ValidationError("Upload manifest must be a list.")
    if not raw_manifest:
        return None

    voice_records: list[dict[str, object]] = []
    image_records: list[dict[str, object]] = []
    for record in raw_manifest:
        if not isinstance(record, dict):
            raise exceptions.ValidationError(
                "One or more uploaded files could not be prepared."
            )
        raw_input_name = record.get("input_name")
        input_name = (
            raw_input_name.strip()
            if isinstance(raw_input_name, str) and raw_input_name.strip()
            else VOICE_UPLOAD_INPUT_NAME
        )
        if input_name == VOICE_UPLOAD_INPUT_NAME:
            voice_records.append(record)
        elif input_name == IMAGE_UPLOAD_INPUT_NAME:
            if not _is_image_manifest_record(record):
                raise exceptions.ValidationError(
                    "Only image files are supported for the Image input."
                )
            image_records.append(record)
        else:
            raise exceptions.ValidationError(
                "One or more uploaded files could not be prepared."
            )

    if len(voice_records) > 1:
        raise exceptions.ValidationError(
            "Only one voice recording can be attached per run."
        )
    if len(image_records) > 1:
        raise exceptions.ValidationError(
            "Only one image can be attached per run."
        )

    prepared: list[dict[str, object]] = []
    if voice_records:
        prepared.extend(
            report_uploads.prepare_report_upload_manifest(
                voice_records,
                input_name=VOICE_UPLOAD_INPUT_NAME,
                max_files=1,
            )
        )
    if image_records:
        prepared.extend(
            report_uploads.prepare_report_upload_manifest(
                image_records,
                input_name=IMAGE_UPLOAD_INPUT_NAME,
                max_files=1,
            )
        )
    return prepared or None


def _build_runtime_instructions(
    automation: Automation,
    user: User,
    *,
    trigger_source: str,
    place: Mapping[str, object] | None = None,
    quick_text: str | None = None,
    has_voice: bool = False,
    has_image: bool = False,
    bound_target: Mapping[str, object] | None = None,
) -> str:
    tz = user_timezone(user)
    local_now = datetime.now(UTC).astimezone(tz)
    parts: list[str] = [
        f"Automation: {automation.name}",
        f"Current local time: {local_now.strftime('%A, %Y-%m-%d %H:%M %Z')} ({tz})",
        f"Trigger: {trigger_source}",
    ]

    if automation.execution_mode == "answer_only":
        parts.append(
            "Execution constraint: Answer only. Do NOT propose workspace mutation actions (return actions=[] and put the complete response in answer_markdown)."
        )

    if automation.delivery.get("skip_if_empty"):
        parts.append(
            f"Skip-if-empty rule: If there is genuinely nothing relevant to report (for example, zero matching or overdue items), set nothing_to_report=true and actions=[] in your JSON response (you may also begin answer_markdown with {automation_completion.NOTHING_TO_REPORT_SENTINEL}) so notifications and email are skipped."
        )

    if bound_target and bound_target.get("status") == "ok":
        target_kind = str(bound_target.get("kind") or "")
        target_name = str(bound_target.get("raw_name") or bound_target.get("name") or "")
        target_hash = str(bound_target.get("hash") or "")
        if target_kind == "filter":
            parts.append(
                f"Bound saved filter: \"{target_name}\" ({target_hash}). "
                f"Start by running this saved filter with run_saved_filter(id=\"{target_hash}\")."
            )
        elif target_kind == "page":
            parts.append(
                f"Bound Page: \"{target_name}\" ({target_hash}). "
                f"Start by inspecting this page with get_page_details(id=\"{target_hash}\") or get_entities(ids=[\"{target_hash}\"])."
            )
        elif target_kind == "category":
            parts.append(
                f"Bound Category: \"{target_name}\" ({target_hash}). "
                f"Start by inspecting this category with get_category_details(id=\"{target_hash}\") or get_category_pages(id=\"{target_hash}\")."
            )
        elif target_kind == "project":
            parts.append(
                f"Bound Project: \"{target_name}\" ({target_hash}). "
                f"Start by inspecting this project with get_entities(ids=[\"{target_hash}\"]) or query_workspace_filter."
            )

    last_completed_at = getattr(automation, "last_completed_run_at", None)
    last_completed_summary = getattr(automation, "last_completed_summary", None)
    if last_completed_at is not None or last_completed_summary:
        prior_lines = [
            "Prior completed run context (reference only — avoid repeating already-handled items unless still relevant):"
        ]
        if isinstance(last_completed_at, datetime):
            prior_local = last_completed_at.astimezone(tz)
            prior_lines.append(
                f"- Last completed run: {prior_local.strftime('%A, %Y-%m-%d %H:%M %Z')} ({last_completed_at.isoformat()})"
            )
        if last_completed_summary:
            prior_lines.append(f"- Prior run summary:\n{last_completed_summary}")
        parts.append("\n".join(prior_lines))

    if place:
        place_lines = ["Captured location context:"]
        if name := str(place.get("name") or "").strip():
            place_lines.append(f"- Place name: {name}")
        if address := str(place.get("address") or "").strip():
            place_lines.append(f"- Address: {address}")
        if primary_type := str(place.get("primary_type") or "").strip():
            place_lines.append(f"- Type: {primary_type}")
        if website := str(place.get("website") or "").strip():
            place_lines.append(f"- Website: {website}")
        if place.get("latitude") is not None and place.get("longitude") is not None:
            place_lines.append(
                f"- Coordinates: {place.get('latitude')}, {place.get('longitude')}"
            )
        accuracy_m = place.get("accuracy_m")
        if isinstance(accuracy_m, (int, float)) and not isinstance(accuracy_m, bool) and accuracy_m > 0:
            precision = str(place.get("precision") or (
                "precise" if accuracy_m <= 100 else "approximate"
            ))
            if precision == "approximate":
                place_lines.append(
                    f"- Location accuracy: Approximate (±{round(accuracy_m)}m — browser reported a coarse location, so coordinates may not match the exact venue)"
                )
            else:
                place_lines.append(f"- Location accuracy: Precise (±{round(accuracy_m)}m)")
        parts.append("\n".join(place_lines))

    if has_voice:
        if automation.keep_voice_file:
            parts.append(
                "Voice input: A voice recording is attached. Use its spoken content and attach/organize the recording as requested."
            )
        else:
            parts.append(
                "Voice input: A voice recording is attached as temporary evidence ONLY. Classify it as file_usage='evidence' (do NOT propose attaching or organizing the audio file onto a Page unless explicitly instructed)."
            )

    if has_image:
        parts.append(
            "Image input: An image is attached for this run. Follow the saved automation instructions: "
            "classify the image as file_usage='evidence' when only analyzing, identifying, or answering from it, "
            "or use file_usage='organize', 'page_image', or 'document_image' when the saved instructions ask to "
            "attach, save, set as a Page Image, or embed it in a Page document."
        )

    cleaned_text = str(quick_text or "").strip()
    if cleaned_text:
        parts.append(f"Additional note from user for this run:\n{cleaned_text}")

    parts.append(f"Saved automation instructions:\n{automation.prompt}")
    return "\n\n".join(parts)


def _active_report_still_running(automation: Automation) -> AIReport | None:
    active_key = automation.active_report_key
    if not active_key:
        return None
    report = Entities.fetch_one(active_key, request=Fetch.direct())
    if not isinstance(report, Entities.REPORT):
        return None
    if report.pending or report.status in {"pending", "running", "revising"}:
        return report
    return None


def _resolve_auto_execute(
    automation: Automation,
    user: User,
    *,
    trigger_source: str,
) -> tuple[bool, str | None]:
    """Return (should_auto_execute, optional_downgrade_reason)."""
    if automation.execution_mode != "auto_execute":
        return False, None
    if can_auto_execute_onsite_plan(user):
        return True, None
    return (
        False,
        "Paused for browser review because automatic execution is disabled.",
    )


def _can_resume_unstarted_report(
    report: AIReport, automation: Automation, user: User
) -> bool:
    return (
        report.origin == "automation"
        and report.status == "pending"
        and report.pending
        and not report.deferred_job
        and report.properties.parent.key == automation.key
        and report.properties.user.key == user.key
        and automation.active_report_key in (None, report.urlsafe_key)
    )


def _is_active_report(report: AIReport) -> bool:
    return bool(report.pending or report.status in {"pending", "running", "revising"})


def start_automation_run(
    automation: Automation,
    user: User,
    *,
    trigger_source: str = "manual",
    place: Mapping[str, object] | None = None,
    quick_text: str | None = None,
    upload_manifest: list[dict[str, object]] | None = None,
    input_files: list[File] | None = None,
    target_run_at: datetime | None = None,
    report_key: Key | str | None = None,
) -> tuple[AIReport, bool]:
    """Start one REPORT_AI run for an Automation. Returns (report, started_new)."""
    if not getattr(CONFIG, "AI_ENABLED", False):
        raise exceptions.ValidationError("AI is currently disabled.")
    if not getattr(user, "is_active", True) or getattr(user, "is_public", False):
        raise PermissionError("This user cannot run automations.")
    if not automation.allowed(Action.EDIT, user=user):
        raise PermissionError("You do not have access to this automation.")
    if not user.access(AI.ASK):
        raise PermissionError("AI access is required to run automations.")
    if automation.execution_mode != "answer_only" and not user.access(AI.CREATE):
        raise PermissionError(
            "AI Create access is required for workspace-changing automations."
        )

    attached_files = list(input_files or [])
    has_voice = any(
        (record.get("input_name") or VOICE_UPLOAD_INPUT_NAME) == VOICE_UPLOAD_INPUT_NAME
        for record in (upload_manifest or [])
    )
    has_image = any(
        record.get("input_name") == IMAGE_UPLOAD_INPUT_NAME
        for record in (upload_manifest or [])
    ) or any(
        str(getattr(file, "mimetype", "") or "").casefold().startswith("image/")
        for file in attached_files
    )
    if (
        trigger_source in {"manual", "email"}
        and "image" in automation.input_types
        and not has_image
    ):
        raise exceptions.ValidationError(
            "An image is required to run this automation."
        )

    if report_key is not None:
        idempotent_report = Entities.fetch_one(report_key, request=Fetch.direct())
        if isinstance(idempotent_report, Entities.REPORT):
            if (
                idempotent_report.properties.parent.key != automation.key
                or idempotent_report.properties.user.key != user.key
            ):
                raise exceptions.ValidationError(
                    "Report key belongs to a different automation or user."
                )
            if _can_resume_unstarted_report(idempotent_report, automation, user):
                idempotent_report, _ = _claim_run(
                    automation,
                    user,
                    idempotent_report,
                    auto_execute=False,
                    target_run_at=target_run_at,
                    resume_existing=True,
                )
            elif idempotent_report.deferred_job and _is_active_report(idempotent_report):
                DeferredJobs.ensure_recovery()
            return idempotent_report, False

    existing = _active_report_still_running(automation)
    if existing is not None:
        # A pre-transaction start may have stopped after saving just the
        # report and pointer. Resume its saved inputs, never a new submission.
        if _can_resume_unstarted_report(existing, automation, user):
            existing, _ = _claim_run(
                automation,
                user,
                existing,
                auto_execute=False,
                target_run_at=target_run_at,
                resume_existing=True,
            )
        elif existing.deferred_job:
            DeferredJobs.ensure_recovery()
        return existing, False

    bound_target = automation_targets.resolve_automation_target(automation, user)
    if bound_target is not None and bound_target.get("status") != "ok":
        raise exceptions.ValidationError(
            "The bound target for this automation is no longer available or accessible. "
            "Edit the automation to select a different target or clear it."
        )

    auto_execute, downgrade_reason = _resolve_auto_execute(
        automation, user, trigger_source=trigger_source
    )
    instructions = _build_runtime_instructions(
        automation,
        user,
        trigger_source=trigger_source,
        place=place,
        quick_text=quick_text,
        has_voice=has_voice,
        has_image=has_image,
        bound_target=bound_target,
    )

    manifest: dict[str, object] = {
        "automation_key": automation.urlsafe_key,
        "automation_name": automation.name,
        "trigger_source": trigger_source,
        "execution_mode": automation.execution_mode,
        "skip_if_empty": bool(automation.delivery.get("skip_if_empty")),
        "email_self": bool(automation.delivery.get("email_self")),
    }
    if place and place.get("name"):
        manifest["place_name"] = str(place.get("name"))
    if quick_text:
        manifest["quick_text"] = str(quick_text).strip()[:200]
    if downgrade_reason:
        manifest["auto_execute_downgrade_reason"] = downgrade_reason

    report_data: ReportCreation = {
        "parent": automation,
        "user": user,
        "name": automation.name,
        "instructions": instructions,
        "input_files": attached_files,
        "upload_manifest": upload_manifest or None,
        "origin": "automation",
        "automation_manifest": manifest,
        "status": "pending",
        "pending": True,
    }
    if report_key is not None:
        from lagniappe.core.tools.database import get as database_get

        resolved_key = (
            database_get.datastore_key(report_key)
            if isinstance(report_key, str)
            else report_key
        )
        report = Entities.REPORT.create(report_data, key=resolved_key)
    else:
        report = Entities.REPORT.create(report_data)
    if attached_files:
        Entities.save(*attached_files)
    if has_voice or has_image:
        report.db["originals_first"] = True
    if downgrade_reason:
        report.db["auto_execute_pause_reason"] = downgrade_reason
    return _claim_run(
        automation, user, report, auto_execute=auto_execute, target_run_at=target_run_at
    )


def _claim_run(
    automation: Automation,
    user: User,
    report: AIReport,
    *,
    auto_execute: bool,
    target_run_at: datetime | None,
    resume_existing: bool = False,
) -> tuple[AIReport, bool]:
    # Do not expose a speculative active pointer to a caller retrying a failed start.
    claim = Entities.AUTOMATION(deepcopy(cast("DatastoreRow", automation.db)))
    params: dict[str, object] = {
        "auto_execute": auto_execute,
        "automation_key": automation.urlsafe_key,
        "trigger_source": (report.automation_manifest or {}).get("trigger_source"),
    }
    if target_run_at is not None:
        params["target_run_at"] = target_run_at.isoformat()
    if resume_existing:
        params["resume_existing"] = True
    spec = DeferredJobSpec(
        job_type=DeferredJobType.REPORT_AI,
        actor=user,
        inputs={"report": report, "automation": claim},
        parameters=params,
        notification_body=None,
        notification_target=report,
        client={
            "source_widget": "AutomationList",
            "destination": "automations:AutomationList",
        },
        idempotency_key="automation/" + hashlib.sha256(report.urlsafe_key.encode()).hexdigest(),
    )
    started = True
    try:
        DeferredJobs.start(spec)
    except exceptions.MutationConflict:
        # The winner may already have finished between the guard and this read.
        current = Entities.fetch_one(automation.key, request=Fetch.direct())
        if not isinstance(current, Entities.AUTOMATION) or current.properties.user.key != user.key:
            raise
        winner = current.active_report_key or current.last_report_key
        if not winner or (not current.active_report_key and current.last_run_at == automation.last_run_at):
            raise
        saved = Entities.fetch_one(winner, request=Fetch.direct())
        if not isinstance(saved, Entities.REPORT):
            raise
        if saved.deferred_job:
            DeferredJobs.ensure_recovery()
        report, claim, started = saved, current, False
    automation.active_report_key = claim.active_report_key
    automation.last_status = claim.last_status
    automation.last_run_at = claim.last_run_at
    automation.last_scheduled_run_at = claim.last_scheduled_run_at
    automation.last_report_key = claim.last_report_key
    automation.last_summary = claim.last_summary
    return report, started


def _save_wakeup_state(
    automation: Automation,
    expected_generation: int,
    property_mask: tuple[str, ...],
) -> bool:
    assert automation.key is not None
    plan = plan_root(
        automation,
        property_mask=property_mask,
        property_updates=("modified",),
    )
    try:
        execute_mutation(
            plan,
            guards=[
                (
                    automation.key,
                    {"schedule_generation": expected_generation, "enabled": True},
                )
            ],
        )
    except exceptions.MutationConflict:
        return False
    return True


def handle_scheduled_wakeup(
    automation_key: str,
    generation: int,
    *,
    is_hop: bool = False,
    target_run_at: datetime | None = None,
    now: datetime | None = None,
) -> dict[str, object]:
    """Process one self-chaining Cloud Task wakeup for a scheduled Automation."""
    automation = Entities.fetch_one(automation_key, request=Fetch.direct())
    if not isinstance(automation, Entities.AUTOMATION):
        return {"status": "ignored", "reason": "missing"}

    if not automation.enabled or not automation.is_scheduled:
        return {"status": "ignored", "reason": "disabled"}

    expected_generation = int(generation)
    if automation.schedule_generation != expected_generation:
        return {"status": "ignored", "reason": "stale-generation"}

    last_target = automation.last_scheduled_run_at
    if target_run_at and last_target and target_run_at <= last_target:
        if automation.active_report_key:
            DeferredJobs.ensure_recovery()
        return {"status": "ignored", "reason": "already-started"}

    owner_key = automation.properties.user.key
    user = (
        cast("User | None", Entities.fetch_one(owner_key, request=Fetch.direct()))
        if owner_key
        else None
    )
    if not user or not getattr(user, "is_active", True) or getattr(user, "is_public", False):
        automation.enabled = False
        automation.schedule_generation = expected_generation + 1
        automation.next_run_at = None
        automation.scheduled_task_name = None
        if not _save_wakeup_state(
            automation,
            expected_generation,
            ("enabled", "schedule_generation", "next_run_at", "scheduled_task_name", "modified"),
        ):
            return {"status": "ignored", "reason": "stale-generation"}
        return {"status": "paused", "reason": "inactive-owner"}

    now_utc = (now or datetime.now(UTC)).astimezone(UTC)

    # Always chain the next wakeup before executing so transient run failures cannot
    # break the recurring chain.
    hop_only = is_hop and automation.next_run_at and automation.next_run_at > now_utc
    next_run, task_name = automation_scheduler.schedule_next_task(
        automation, user, now=now_utc
    )
    if not task_name or next_run is None:
        raise RuntimeError("The next automation wakeup was not queued.")
    automation.next_run_at = next_run
    automation.scheduled_task_name = task_name
    if not _save_wakeup_state(
        automation,
        expected_generation,
        ("next_run_at", "scheduled_task_name", "modified"),
    ):
        automation_scheduler.cancel_scheduled_task(task_name)
        return {"status": "ignored", "reason": "stale-generation"}

    if hop_only:
        return {"status": "hopped", "next_run_at": next_run.isoformat()}

    try:
        report, started = start_automation_run(
            automation, user, trigger_source="scheduled", target_run_at=target_run_at
        )
        return {
            "status": "started" if started else "overlap-skipped",
            "report_key": report.urlsafe_key,
        }
    except exceptions.MutationConflict:
        # A concurrent schedule edit should be rechecked on redelivery,
        # never counted as a provider or permission failure.
        raise
    except (PermissionError, exceptions.ValidationError) as error:
        # Permission or entitlement loss pauses or records failure gracefully.
        failures = automation.consecutive_failures + 1
        previous_task = automation.scheduled_task_name
        auto_paused = failures >= MAX_CONSECUTIVE_FAILURES
        automation.last_status = "failed"
        automation.last_summary = str(error)[:240]
        automation.consecutive_failures = failures
        if auto_paused:
            automation.enabled = False
            automation.schedule_generation = expected_generation + 1
            automation.scheduled_task_name = None
            automation.next_run_at = None
        if not _save_wakeup_state(
            automation,
            expected_generation,
            (
                "enabled",
                "schedule_generation",
                "scheduled_task_name",
                "next_run_at",
                "last_status",
                "last_summary",
                "consecutive_failures",
                "modified",
            ),
        ):
            return {"status": "ignored", "reason": "stale-generation"}
        if auto_paused:
            automation_scheduler.cancel_scheduled_task(previous_task)
        return {"status": "blocked", "reason": str(error)}


def refresh_automation_summary(
    automation: Automation, *, exclude_keys: Iterable[str] = ()
) -> None:
    """Recompute an Automation's last_status/summary/report pointers from remaining runs."""
    excluded = set(exclude_keys)
    remaining_rows = database_automations.automation_reports(
        automation.key, limit=5 + len(excluded)
    ).results
    remaining = [
        cast("AIReport", e)
        for e in Entities.fetch(*remaining_rows, request=Fetch.direct())
        if getattr(e, "entity_kind", None) == "report"
        and e.urlsafe_key not in excluded
    ]
    if remaining:
        latest = remaining[0]
        latest_meta = latest.automation_manifest or {}
        if latest_meta.get("skipped_empty"):
            automation.last_status = "skipped"
        elif latest.status == "ready" and (latest.proposal or {}).get("actions"):
            automation.last_status = "needs_review"
        elif latest.status == "failed":
            automation.last_status = "failed"
        elif latest.status == "complete":
            automation.last_status = "executed"
        else:
            automation.last_status = "idle"
        automation.last_summary = (
            latest.summary or latest.error or latest.name or ""
        )[:240] or None
        automation.last_report_key = latest.urlsafe_key
    else:
        automation.last_status = "idle"
        automation.last_summary = None
        automation.last_report_key = None
    Entities.save_root(
        automation,
        property_mask=("last_status", "last_summary", "last_report_key", "modified"),
    )


def clear_automation_history(automation: Automation) -> int:
    """Delete all non-running runs (completed, skipped, failed, and needs review)."""
    rows = database_automations.all_automation_reports(automation.key)
    reports = [
        cast("AIReport", e)
        for e in Entities.fetch(*rows, request=Fetch.direct())
        if getattr(e, "entity_kind", None) == "report"
        and not (
            getattr(e, "pending", False)
            or getattr(e, "status", None) in {"pending", "running", "revising"}
        )
    ]
    if delete_report_record is not report_history._DEFAULT_DELETE_REPORT_RECORD:
        deleted = 0
        for report in reports:
            if delete_report_record(report) == agent_api_store.PLAN_OPERATION_COMMITTED:
                deleted += 1
    else:
        outcome = report_history.delete_reports_batch(
            reports, refresh_automations=False
        )
        deleted = len(outcome["deleted"])
    if automation.last_status != "running":
        automation.last_status = "idle"
        automation.last_summary = None
        automation.last_report_key = None
        Entities.save_root(
            automation,
            property_mask=("last_status", "last_summary", "last_report_key", "modified"),
        )
    return deleted


def delete_automation_run(automation: Automation, report_key: str) -> bool:
    """Delete one non-running automation run and refresh summary pointers if needed."""
    report = Entities.fetch_one(report_key, request=Fetch.direct())
    if not isinstance(report, Entities.REPORT):
        return False
    if (
        getattr(report, "origin", None) != "automation"
        or report.properties.parent.key != automation.key
    ):
        return False
    if report.pending or report.status in {"pending", "running", "revising"}:
        raise exceptions.ValidationError("Cannot delete a run that is still in progress.")
    if delete_report_record(report) != agent_api_store.PLAN_OPERATION_COMMITTED:
        return False

    if automation.last_report_key == report.urlsafe_key and automation.last_status != "running":
        refresh_automation_summary(automation, exclude_keys=(report.urlsafe_key,))
    return True


def delete_automation(automation: Automation, user: User) -> None:
    """Cancel scheduled Cloud Tasks, delete child reports, and delete the Automation."""
    automation_scheduler.cancel_scheduled_task(automation.scheduled_task_name)
    rows = database_automations.all_automation_reports(automation.key)
    reports = [
        cast("AIReport", e)
        for e in Entities.fetch(*rows, request=Fetch.direct())
        if getattr(e, "entity_kind", None) == "report"
    ]
    if delete_report_record is not report_history._DEFAULT_DELETE_REPORT_RECORD:
        for report in reports:
            try:
                if report.available and report.deferred_job:
                    DeferredJobs.cancel(report.deferred_job)
                delete_report_record(report)
            except Exception as error:
                exceptions.capture(
                    error,
                    context={
                        "operation": "automation-delete-report",
                        "automation_key": automation.urlsafe_key,
                        "report_key": report.urlsafe_key,
                    },
                )
    elif reports:
        report_history.delete_reports_batch(
            reports,
            refresh_automations=False,
            cancel_active_jobs_first=True,
        )
    Entities.delete(automation)
