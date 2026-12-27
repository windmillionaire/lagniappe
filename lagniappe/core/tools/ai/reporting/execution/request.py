"""Shared browser, auto-execute, and external-API/MCP request to execute a saved proposal."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, TypedDict, cast

if TYPE_CHECKING:
    from lagniappe.core.entities import types as models
    from lagniappe.core.entities.ai_report import AIReport
    from lagniappe.core.entities.user import User


import hashlib


from lagniappe.core import exceptions
from lagniappe.core.definitions import Action, DeferredJobSpec, DeferredJobType, Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.properties.ai_report_proposal import proposal_fingerprint
from lagniappe.core.tools.ai.auto_execute import (
    can_auto_execute_onsite_plan,
    can_execute_external_plan,
    experiments_execution_allowed,
    plan_requires_review,
)
from lagniappe.core.tools.database import utility as database_utility
from lagniappe.core.tools.deferred_jobs.service import DeferredJobs
from . import ledger


class _MigrationCheckpoint(TypedDict, total=False):
    migration_id: str
    migration_form: str


def request_execution(
    report: AIReport,
    actor: User,
    *,
    operation_id: str | None = None,
    expected_fingerprint: str | None = None,
    remote_mcp: bool = False,
    external_execution: bool = False,
    auto_execute: bool = False,
    credential: Mapping[str, object] | None = None,
) -> tuple[models.DeferredJob | None, models.Notification | None]:
    """Validate current state, then use the ordinary idempotent deferred runner."""
    if not report.available or not report.allowed(Action.EDIT, user=actor):
        raise exceptions.ValidationError(
            "You do not have permission to execute this report."
        )
    if report.db.get("superseded_by"):
        raise exceptions.ValidationError(
            "This execution was superseded by an approved correction."
        )
    is_external = bool(external_execution or remote_mcp)
    is_experiments = False
    parameters: dict[str, object] = {}
    if is_external:
        if not can_execute_external_plan(
            actor, remote_mcp=remote_mcp, credential=credential
        ):
            raise exceptions.ValidationError(
                "Automatic plan execution is unavailable for this actor."
            )
        if report.origin != "api" or report.properties.user.key != actor.key:
            raise exceptions.ValidationError(
                "Only the creator can execute this external plan."
            )
        if (
            not operation_id
            or not expected_fingerprint
            or expected_fingerprint
            != (report.agent_manifest or {}).get("proposal_fingerprint")
        ):
            raise exceptions.ValidationError(
                "The submitted proposal changed. Read and submit the current plan before execution."
            )
        is_experiments = experiments_execution_allowed(actor, remote_mcp=remote_mcp)
        if is_experiments:
            parameters = {"experiments_execution": True}
        else:
            parameters = {
                "external_execution": True,
                "remote_mcp": bool(remote_mcp),
            }
            if (
                not remote_mcp
                and isinstance(credential, Mapping)
                and credential.get("legacy") is False
                and isinstance(cred_id := credential.get("id"), str)
                and cred_id
            ):
                parameters["credential_id"] = cred_id
    elif auto_execute:
        if not can_auto_execute_onsite_plan(actor):
            raise exceptions.ValidationError(
                "Automatic plan execution is unavailable for this actor."
            )
        parameters = {"auto_execute": True}

    spec = DeferredJobSpec(
        job_type=DeferredJobType.REPORT_EXECUTION,
        actor=actor,
        idempotency_key=operation_id or None,
        inputs={"report": report},
        parameters=parameters,
        notification_body=(
            None
            if auto_execute and getattr(report, "origin", None) == "automation"
            else "Saving report changes..."
        ),
        notification_target=report,
        client={
            "key": report.urlsafe_key,
            "source_widget": "CreateToolReport",
            "destination": "tools:ToolReportList",
        },
    )
    if operation_id:
        key = database_utility.create_named_key(
            "job", hashlib.sha256(operation_id.encode()).hexdigest(), actor
        )
        existing = Entities.fetch_one(key, request=Fetch.direct())
        if existing is not None:
            # The service verifies the full request fingerprint, including actor,
            # plan, proposal and execution origin, before returning the receipt.
            return DeferredJobs.start(spec)

    if is_external and expected_fingerprint != proposal_fingerprint(report.proposal):
        raise exceptions.ValidationError(
            "The submitted proposal changed. Read and submit the current plan before execution."
        )
    if is_external or auto_execute:
        pause_reason = plan_requires_review(
            report, enforce_safety_pause=not is_experiments
        )
        if not pause_reason and not is_experiments:
            from lagniappe.core.tools.ai.reporting.artifact_updates import (
                live_public_artifact_update_reason,
            )
            from lagniappe.core.tools.ai.reporting.page_images import (
                live_page_image_replacement_reason,
            )

            pause_reason = (
                live_page_image_replacement_reason(report.proposal)
                or live_public_artifact_update_reason(report.proposal)
            )
        if pause_reason:
            raise exceptions.ValidationError(pause_reason)

    result = report.result if isinstance(report.result, dict) else {}
    if (
        not is_external
        and not auto_execute
        and report.status == "complete"
        and result.get("status") == "complete"
    ):
        return None, None
    retryable = (
        report.status == "failed"
        and result.get("ledger_version") == ledger.REPORT_LEDGER_VERSION
        and result.get("status") == "failed"
    )
    if report.status != "ready" and not retryable:
        raise exceptions.ValidationError(
            "Only ready or recoverable failed reports can be run."
        )
    if report.upload_manifest:
        raise exceptions.ValidationError("Finish pending uploads before execution.")

    from lagniappe.core.tools.ai.reporting.schema_updates import prepare_schema_updates
    from lagniappe.core.tools.forms import (
        changes as form_changes,
        schema_updates as form_schema_updates,
    )

    try:
        if not retryable:
            saved = report.proposal
            if not isinstance(saved, dict) or not isinstance(saved.get("actions"), list):
                raise exceptions.ValidationError("This report has no executable proposal.")
            # Published proposals have already passed the action validator.
            prepare_schema_updates(saved, actor, verify=True)
        else:
            for record in cast(list[_MigrationCheckpoint], result.get("actions", [])):
                if record.get("migration_id"):
                    form = Entities.fetch_one(
                        record.get("migration_form"), request=Fetch.direct()
                    )
                    if isinstance(form, Entities.FORM) and form.db.get(form_changes.PENDING):
                        form_changes.recover_change(form, actor, "retry")
    except exceptions.ValidationError as error:
        if not retryable and str(error).startswith(form_schema_updates.STALE_MESSAGE):
            recovery = (
                "Ask the assistant that created it to refresh this same plan, then review the updated conversions."
                if report.origin == "api"
                else "Use Revise Plan to refresh it, then review the updated conversions."
            )
            raise exceptions.ValidationError(
                "This plan needs another review because the form or saved answers changed. Execution hasn't started. "
                + recovery
            ) from error
        raise
    from lagniappe.core.tools.ai.reporting.corrections import approve_correction

    approve_correction(report, actor)
    return DeferredJobs.start(spec)
