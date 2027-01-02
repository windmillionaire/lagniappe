"""Deferred-job adapters for the reports domain."""

from typing import TYPE_CHECKING
from datetime import UTC, datetime

if TYPE_CHECKING:
    from lagniappe.core.definitions import DeferredJobSpec
    from lagniappe.core.entities.deferred_job import DeferredJob
    from lagniappe.core.tools.deferred_jobs.context import DeferredJobContext
    from collections.abc import Mapping

from ..context import required_input
from copy import deepcopy
import hashlib

from lagniappe.core import exceptions
from lagniappe.core.definitions import (
    AI,
    Action,
    DeferredJobInspection,
    DeferredJobPhase,
    DeferredJobStatus,
    DeferredJobType,
    Fetch,
    FetchReason,
    MutationIntent,
    MutationOperation,
)
from lagniappe.core.entities import Entities
from lagniappe.core.mutations import prepare_durable_writes
from lagniappe.core.mutations.base import MutationPlanBuilder
from lagniappe.core.properties.ai_report_proposal import proposal_fingerprint
from lagniappe.core.tools.ai import external_operations
from lagniappe.core.tools.ai import planner as report_planner
from lagniappe.core.tools.ai.provider_policy import ReportOriginalsRejected
from lagniappe.core.tools.ai.reporting import uploads as report_uploads
from lagniappe.core.tools.ai.reporting.completion import files as report_files
from lagniappe.core.tools.ai.reporting.execution import ledger as report_ledger
from lagniappe.core.tools.ai.reporting.execution import runner as report_runner
from lagniappe.core.tools.ai.reporting.execution.failures import FailureReason
from lagniappe.core.tools.database import agent_api as agent_api_store
from lagniappe.core.tools.database.utility import ExactEntityState

from .base import DeferredJobAdapter, StartWrites
from ..errors import (
    DeferredJobDriftError,
)


def _job_reference(job: DeferredJob) -> dict[str, object]:
    return {
        "key": job.urlsafe_key,
        "idempotency_key": job.idempotency_key,
        "revision": int(getattr(job, "status_revision", 0) or 0),
    }


class AIReportAdapter(DeferredJobAdapter):
    """AI report generation and revision behavior."""

    job_type = DeferredJobType.REPORT_AI
    required_ai_access = AI.ASK
    max_lifetime_seconds = 10 * 60
    resume_preparation = False
    queued_message = "Creating report..."
    retry_message = "The model is busy right now. We'll try again later."

    def notification_policy_for(self, spec: DeferredJobSpec) -> str:
        report = spec.inputs.get("report")
        if getattr(report, "origin", None) == "automation":
            return "none"
        return self.notification_policy

    def start_writes(self, spec: DeferredJobSpec, job: DeferredJob) -> StartWrites:
        """Commit a new automation run and its recoverable job as one claim."""
        automation = spec.inputs.get("automation")
        if automation is None:
            return super().start_writes(spec, job)
        report = spec.inputs["report"]
        # Guard the timestamp too. A faster worker can already have settled
        # and released the pointer by the time this transaction runs.
        expected = {
            field: automation.db.get(field)
            for field in (
                "active_report_key", "last_run_at", "last_scheduled_run_at",
                "user", "schedule_generation", "enabled",
            )
        }
        prior = (
            ExactEntityState(deepcopy(dict(report.db)))
            if automation.active_report_key == report.urlsafe_key
            or bool(spec.parameters.get("resume_existing"))
            else None
        )
        report.deferred_job = _job_reference(job)
        automation.active_report_key = report.urlsafe_key
        automation.last_status = "running"
        automation.last_run_at = datetime.now(UTC)
        fields = ["active_report_key", "last_status", "last_run_at"]
        if target := spec.parameters.get("target_run_at"):
            automation.last_scheduled_run_at = datetime.fromisoformat(target)
            fields.append("last_scheduled_run_at")

        builder = MutationPlanBuilder(MutationOperation.SAVE, (report, automation))
        if prior is None:
            builder.standard_root(report, reason="automation-report")
        else:
            builder.add_write(
                report, property_mask=("process", "modified"), property_updates=("modified",),
                serialize_processes=True, reason="resume-automation-report",
            )
        builder.patch(automation, *fields, reason="automation-run-claim")
        builder.touch(spec.actor, reason="report-list-owner")
        writes = prepare_durable_writes(builder.build())
        return [(w.entity, w.property_mask) for w in writes], (
            (automation.key, expected), (report.key, prior),
        )

    def started(self, context: DeferredJobContext) -> None:
        if "automation" in context.inputs:
            # Already linked in start_writes, including on worker recovery.
            return
        report = required_input(context, "report")
        current = Entities.fetch_one(report.urlsafe_key, request=Fetch.direct())
        if isinstance(current, Entities.REPORT):
            report = current
            context.inputs["report"] = report
        previous = report.deferred_job or {}
        if previous.get("key") and previous.get("key") != context.job.urlsafe_key:
            from ..service import DeferredJobs

            DeferredJobs.supersede(previous)
        report.deferred_job = _job_reference(context.job)
        Entities.save(report)

    def authorize(self, context: DeferredJobContext) -> None:
        super().authorize(context)
        report = context.input("report")
        if not isinstance(context.actor, Entities.USER):
            raise exceptions.ValidationError("Deferred report user is invalid.")
        if not isinstance(report, Entities.REPORT):
            raise exceptions.ValidationError("Deferred report is invalid.")
        if not report.available:
            raise exceptions.ValidationError("this plan is no longer available")
        if (report.db.get("correction") or getattr(report, "origin", "web") == "api") and not context.actor.access(AI.CREATE):
            raise exceptions.ValidationError(
                "Revising external plans requires Create AI access."
                if getattr(report, "origin", "web") == "api" and not report.db.get("correction")
                else "Creating corrective plans requires Create AI access."
            )
        if not report.allowed(Action.EDIT, user=context.actor):
            raise exceptions.ValidationError(
                "You do not have permission to update this report."
            )

    def validate_apply(self, context: DeferredJobContext) -> None:
        """Only the operation recorded on the report may publish its proposal."""
        report = required_input(context, "report")
        active_job = report.deferred_job or {}
        if active_job.get("key") != context.job.urlsafe_key:
            raise exceptions.ValidationError(
                "This report operation was replaced by a newer request."
            )

    def inspect(self, context: DeferredJobContext) -> DeferredJobInspection:
        report = Entities.fetch_one(
            required_input(context, "report").urlsafe_key,
            request=Fetch.direct(),
        )
        if report is None:
            raise exceptions.ValidationError("Deferred report is missing.")
        context.inputs["report"] = report
        self.validate_apply(context)
        proposal = context.checkpoint.get("proposal")
        status = context.checkpoint.get("status")
        if report.proposal == proposal and report.status == status:
            return DeferredJobInspection.APPLIED
        if report.status in {"pending", "revising"}:
            return DeferredJobInspection.NOT_APPLIED
        return DeferredJobInspection.DRIFTED

    def apply(self, context: DeferredJobContext) -> Mapping[str, object] | None:
        context.ensure_active(check_deadline=False)
        self.validate_apply(context)
        report = required_input(context, "report")
        proposal = deepcopy(context.checkpoint["proposal"])
        if proposal.get("actions") and not context.actor.access(AI.CREATE):
            raise exceptions.ValidationError(
                "Creating proposals requires Create AI access."
            )
        from lagniappe.core.tools.ai.reporting.schema_updates import (
            prepare_schema_updates,
        )

        prepare_schema_updates(proposal, context.actor)
        snapshot = external_operations.report_snapshot(report)
        report.properties.process.set_proposal(proposal)
        report.file_usage = deepcopy(context.checkpoint.get("file_usage") or [])
        if getattr(report, "origin", "web") == "api":
            manifest = dict(report.agent_manifest or {})
            manifest["proposal_fingerprint"] = proposal_fingerprint(report.proposal)
            manifest.pop("public_references", None)
            report.agent_manifest = manifest
        job_key, lease_token = context.job.key, context.job.lease_token
        if job_key is None or not isinstance(lease_token, str):
            raise DeferredJobDriftError("Report generation was cancelled or replaced.")
        outcome = external_operations.save_plan_if_idle(
            report, snapshot,
            active_job=(job_key, lease_token),
        )
        if outcome != agent_api_store.PLAN_OPERATION_COMMITTED:
            raise DeferredJobDriftError("Report generation was cancelled or replaced.")
        return {
            "report_key": report.urlsafe_key,
            "status": report.status,
            "action_count": len(proposal.get("actions") or []),
        }

    def cleanup(self, context: DeferredJobContext, *, terminal: bool) -> None:
        if not terminal:
            return
        report = _reload_report(context)
        if report is None:
            return
        if (report.deferred_job or {}).get("key") != context.job.urlsafe_key:
            # Retry a cancellation interrupted after the report was saved.
            if not report.deferred_job and report.status == "cancelled":
                _release_cancelled_automation(context, report)
            return
        snapshot = external_operations.report_snapshot(report)
        if context.job.status == "cancelled" and report.status in {"pending", "revising", "failed"}:
            if context.parameters.get("mode") == "revise" and report.proposal:
                report.properties.process.revision_failed("Generation cancelled.")
            else:
                report.status = "cancelled"
                report.pending = False
                report.error = "Generation cancelled. Retry to start again."
        report.deferred_job = None
        report_uploads.cleanup_report_upload_manifest(report)
        if report.upload_manifest:
            report.upload_manifest = None
        outcome = external_operations.save_plan_if_idle(report, snapshot)
        if outcome != agent_api_store.PLAN_OPERATION_COMMITTED:
            raise DeferredJobDriftError("Report changed during generation cleanup.")
        _release_cancelled_automation(context, report)
        origin = getattr(report, "origin", "web")
        chained_execution = False
        if (
            context.job.status == DeferredJobStatus.SUCCEEDED.value
            and context.parameters.get("auto_execute")
            and report.status == "ready"
            and (report.proposal or {}).get("actions")
            and origin in {"web", "automation"}
        ):
            context.parameters.pop("auto_execute", None)
            chained_execution = self._chain_auto_execution(context, report)
        if (
            origin == "automation"
            and context.job.status == DeferredJobStatus.SUCCEEDED.value
            and not chained_execution
        ):
            from lagniappe.core.tools.automations import (
                completion as automation_completion,
            )

            automation_completion.on_report_settled(report)
        elif (
            origin == "email"
            and context.job.status == DeferredJobStatus.SUCCEEDED.value
            and report.status in {"ready", "complete"}
        ):
            from lagniappe.core.tools.email import ai as ai_email

            try:
                ai_email.send_report_feedback(report, kind="success")
            except Exception as feedback_error:
                exceptions.capture(
                    feedback_error,
                    context={"operation": "ai_email_completion_feedback"},
                )

    def _chain_auto_execution(self, context, report) -> bool:
        from lagniappe.core.tools.ai.auto_execute import (
            can_auto_execute_onsite_plan,
            plan_requires_review,
        )
        from lagniappe.core.tools.ai.reporting.execution.request import (
            request_execution,
        )

        actor = Entities.fetch_one(context.actor.key, request=Fetch.direct())
        if actor is None or not can_auto_execute_onsite_plan(actor):
            return False
        pause_reason = plan_requires_review(report)
        if pause_reason:
            report.db["auto_execute_pause_reason"] = pause_reason
            Entities.save_root(report, property_mask=("auto_execute_pause_reason",))
            return False
        identity = hashlib.sha256(
            str(context.job.idempotency_key or context.job.urlsafe_key).encode("utf-8")
        ).hexdigest()[:48]
        try:
            request_execution(
                report,
                actor,
                operation_id=f"auto-execute-{identity}",
                expected_fingerprint=proposal_fingerprint(report.proposal),
                auto_execute=True,
            )
            return True
        except exceptions.ValidationError as error:
            report.db["auto_execute_pause_reason"] = str(error)
            Entities.save_root(report, property_mask=("auto_execute_pause_reason",))
            return False

    def failure(self, context: DeferredJobContext, error: BaseException | str) -> None:
        report = _reload_owned_report(context)
        if report is None:
            return
        snapshot = external_operations.report_snapshot(report)
        if context.parameters.get("mode") == "revise" and report.proposal:
            report.properties.process.revision_failed(str(error))
        else:
            result = (
                {"error_context": error_context}
                if (error_context := getattr(error, "context", None))
                else None
            )
            report.properties.process.fail(str(error), result=result)
        external_operations.save_plan_if_idle(report, snapshot)
        if getattr(report, "origin", "web") == "automation":
            from lagniappe.core.tools.automations import (
                completion as automation_completion,
            )

            automation_completion.on_report_failed(report, str(error))
        elif (
            getattr(report, "origin", "web") == "api"
            and isinstance(manifest := getattr(report, "agent_manifest", None), dict)
            and manifest.get("notify") == "on_failure"
        ):
            from lagniappe.core.tools.notifications import service as notification_service

            cred_name = manifest.get("credential_name")
            prefix = (
                f"Connector '{cred_name}'"
                if isinstance(cred_name, str) and cred_name.strip()
                else "External plan"
            )
            detail = " ".join(str(error or "").split())[:140]
            body = f"{prefix} execution failed: {detail}" if detail else f"{prefix} execution failed."
            try:
                notification_service.create_ordinary_notification(
                    context.actor,
                    identifier=f"connector-fail-{report.urlsafe_key}",
                    body=body,
                    target=report,
                )
            except Exception as notify_error:
                exceptions.capture(
                    notify_error,
                    context={
                        "operation": "connector-fail-notify",
                        "report_key": report.urlsafe_key,
                    },
                )

    def terminal_message(self, context: DeferredJobContext, *, succeeded: bool, error: BaseException | str | None = None) -> str:
        if context.job.status in {"cancelled", "superseded"}:
            return "AI report generation cancelled."
        revision = context.parameters.get("mode") == "revise"
        if succeeded:
            return f"AI report {'revision ' if revision else ''}is ready."
        return f"AI report failed. {str(error or '').strip()}".strip()

    def checkpoint_ready(self, context: DeferredJobContext) -> bool:
        checkpoint = context.checkpoint or {}
        return checkpoint.get("stage") == "ready_to_apply" and isinstance(
            checkpoint.get("proposal"), dict
        )

    def prepare(self, context: DeferredJobContext) -> Mapping[str, object] | None:
        report, actor = required_input(context, "report"), context.actor
        stage = (context.checkpoint or {}).get("stage")
        if stage == "ready_to_apply":
            return None
        service_tier = (
            "priority"
            if int(getattr(context.job, "attempt", 0) or 0) > 1
            or context.parameters.get("service_tier") == "priority"
            else None
        )
        if stage not in {"uploads_finalized", "originals_ready", "summaries_pending", "summaries_ready"}:
            context.set_phase(DeferredJobPhase.PREPARING_INPUTS)
            report_uploads.finalize_report_upload_manifest(
                report, actor, ensure_active=context.ensure_active
            )
            stage = "uploads_finalized"
            context.checkpoint_stage(stage, phase=DeferredJobPhase.PREPARING_INPUTS.value)
        if not report.input_files and not str(report.instructions or "").strip():
            raise exceptions.ValidationError(
                "Provide instructions or at least one file."
            )
        attached = [file for file in report.input_files if file.has_references]
        if attached:
            Entities.fetch(*attached, request=Fetch.nested(because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION))
        if any(not file.allowed(Action.VIEW, actor) for file in report.input_files):
            raise exceptions.ValidationError("You no longer have access to a report upload.")

        originals = stage == "originals_ready"
        if report.input_files and stage == "uploads_finalized":
            context.ensure_active()
            originals = (
                bool(report.db.get("originals_first"))
                and not report.db.get("summaries_first")
                and report_files.use_original_report_files(report)
            )
            stage = "originals_ready" if originals else "summaries_pending"
            context.checkpoint_stage(stage, phase=DeferredJobPhase.PREPARING_INPUTS.value)

        feedback = context.parameters.get("feedback") if context.parameters.get("mode") == "revise" else None
        while True:
            if report.input_files and not originals and stage != "summaries_ready":
                context.set_phase(DeferredJobPhase.SUMMARIZING)
                report_files.summarize_report_input_files(
                    report, save=Entities.save, search=actor.access(AI.CREATE),
                    service_tier=service_tier, ensure_active=context.ensure_active,
                )
                context.checkpoint_stage("summaries_ready", phase=DeferredJobPhase.SUMMARIZING.value)
            context.set_phase(DeferredJobPhase.GENERATING)
            prompt = report_planner.report_prompt(
                report, actor, feedback=feedback, original_files=originals,
            )
            if service_tier:
                prompt.set_service_tier(service_tier)
            job_key = getattr(context.job, "key", None)
            lease_token = getattr(context.job, "lease_token", None)
            if (
                prompt.staged_url_images is not None
                and job_key is not None
                and isinstance(lease_token, str)
                and lease_token
            ):
                prompt.staged_url_images.active_job = (job_key, lease_token)
            try:
                prepared = report_planner.generate_report(prompt)
                break
            except ReportOriginalsRejected:
                if not originals:
                    raise
                # Isolate a rejected original and carry its warning into planning.
                originals = False
                stage = "summaries_pending"
                context.checkpoint_stage(stage, phase=DeferredJobPhase.SUMMARIZING.value)

        prepared["status"] = "ready" if prepared["proposal"].get("actions") else "complete"
        context.checkpoint_stage(
            "ready_to_apply",
            prepared,
            check_deadline=False,
            phase=DeferredJobPhase.PREPARED.value,
        )
        return None


ReportAdapter = AIReportAdapter


class ReportExecutionAdapter(DeferredJobAdapter):
    """Durably execute a reviewed report through its per-action ledger."""

    job_type = DeferredJobType.REPORT_EXECUTION
    dependency_retry_delays = (5, 10, 20, 30)
    synchronous_testing = True
    queued_message = "Saving report changes..."
    retry_message = "Saving is taking longer than expected; retrying safely..."
    active_message = "Still saving report changes..."
    notification_policy = "none"

    def checkpoint_ready(self, context: DeferredJobContext) -> bool:
        """The report's action ledger is the execution checkpoint."""
        return True

    def authorization(self, spec: DeferredJobSpec) -> dict[str, object]:
        authorization = super().authorization(spec)
        report = spec.inputs.get("report")
        assert report is not None
        # The MCP request gate checks this submitted identity before new work.
        # Replays must also match the receipt after legacy execution normalized
        # its saved proposal; the shared service still compares the entire job.
        authorization["proposal_fingerprint"] = (
            (report.agent_manifest or {}).get("proposal_fingerprint")
            if spec.parameters.get("experiments_execution")
            else _report_proposal_fingerprint(report)
        )
        return authorization

    def started(self, context: DeferredJobContext) -> None:
        report = required_input(context, "report")
        if getattr(report, "db", {}).get("superseded_by"):
            raise exceptions.ValidationError("This execution was superseded by an approved correction.")
        external_snapshot = _external_snapshot(report)
        initial_state = deepcopy(dict(report.db))
        previous = report.deferred_job or {}
        previous_status = (
            previous.get("previous_status")
            if previous.get("key") == context.job.urlsafe_key
            else report.status
        )
        if previous.get("key") and previous.get("key") != context.job.urlsafe_key:
            from ..service import DeferredJobs

            DeferredJobs.supersede(previous)
        report.deferred_job = {
            "key": context.job.urlsafe_key,
            "idempotency_key": context.job.idempotency_key,
            "previous_status": previous_status,
            "revision": int(getattr(context.job, "status_revision", 0) or 0),
        }
        report.properties.process.begin_execution()
        if external_snapshot is None:
            report._form_additional_guards = [(report.key, ExactEntityState(initial_state))]
        _save_report(context, report, external_snapshot, require_commit=True)

    def authorize(self, context: DeferredJobContext) -> None:
        report = context.input("report")
        self._authorize_execution_policy(context)
        if getattr(report, "db", {}).get("superseded_by"):
            raise exceptions.ValidationError("This execution was superseded by an approved correction.")
        super().authorize(context)
        if not isinstance(context.actor, Entities.USER):
            raise exceptions.ValidationError("Deferred report user is invalid.")
        if not isinstance(report, Entities.REPORT):
            raise exceptions.ValidationError("Deferred report is invalid.")
        if not report.available:
            raise exceptions.ValidationError("this plan is no longer available")
        if not report.allowed(Action.EDIT, user=context.actor):
            raise exceptions.ValidationError(
                "You do not have permission to execute this report."
            )

    def validate_apply(self, context: DeferredJobContext) -> None:
        report = required_input(context, "report")
        if getattr(report, "db", {}).get("superseded_by"):
            raise exceptions.ValidationError("This execution was superseded by an approved correction.")
        active_job = report.deferred_job or {}
        if active_job.get("key") != context.job.urlsafe_key:
            raise exceptions.ValidationError(
                "This report execution was replaced by a newer request."
            )
        expected = (context.job.authorization or {}).get("proposal_fingerprint")
        if expected != _report_proposal_fingerprint(report):
            raise DeferredJobDriftError(
                "The report proposal changed while execution was queued."
            )

    def inspect(self, context: DeferredJobContext) -> DeferredJobInspection:
        report = Entities.fetch_one(
            required_input(context, "report").urlsafe_key,
            request=Fetch.direct(),
        )
        if report is None:
            raise exceptions.ValidationError("Deferred report is missing.")
        context.inputs["report"] = report
        self.validate_apply(context)
        result = report.result if isinstance(report.result, dict) else {}
        if report.db.get("execution_documents"):
            return DeferredJobInspection.NOT_APPLIED
        if report.status == "complete" and result.get("status") == "complete":
            return DeferredJobInspection.APPLIED
        if report.status == "running":
            return DeferredJobInspection.NOT_APPLIED
        return DeferredJobInspection.DRIFTED

    def apply(self, context: DeferredJobContext) -> Mapping[str, object] | None:
        context.ensure_active()
        self.validate_apply(context)
        report = required_input(context, "report")
        if getattr(report, "db", {}).get("superseded_by"):
            raise exceptions.ValidationError("This execution was superseded by an approved correction.")
        result = report_runner.run_report(
            report,
            context.actor,
            ensure_active=lambda: self._ensure_execution_active(context),
        )
        if result.get("status") != "complete":
            # The runner persisted the failure before returning its one-based action index.
            failed_at = result.get("failed_at", 0)
            actions = result.get("actions", [])
            if 1 <= failed_at <= len(actions):
                failure = actions[failed_at - 1].get("failure")
                if failure and failure.get("code") == FailureReason.STALE_FORM_ANSWERS.name:
                    raise exceptions.StaleFormAnswers()
            raise exceptions.ValidationError(
                report.error or "This report could not be completed."
            )
        return {
            "report_key": report.urlsafe_key,
            "status": report.status,
            "action_count": len(result.get("actions") or []),
        }

    def _authorize_execution_policy(
        self, context: DeferredJobContext, *, reload_actor: bool = False
    ) -> None:
        if context.parameters.get("experiments_execution"):
            from lagniappe.core.tools.experiments import can_execute

            actor = (
                Entities.fetch_one(context.actor.key, request=Fetch.direct())
                if reload_actor
                else context.actor
            )
            if not can_execute(actor, remote_mcp=True):
                raise exceptions.ValidationError(
                    "Experiments execution is no longer allowed for this actor."
                )
        elif context.parameters.get("external_execution"):
            from lagniappe.core.tools.ai.auto_execute import can_execute_external_plan

            actor = (
                Entities.fetch_one(context.actor.key, request=Fetch.direct())
                if reload_actor
                else context.actor
            )
            raw_cred_id = context.parameters.get("credential_id")
            if not can_execute_external_plan(
                actor,
                remote_mcp=bool(context.parameters.get("remote_mcp")),
                credential_id=raw_cred_id if isinstance(raw_cred_id, str) else None,
            ):
                raise exceptions.ValidationError(
                    "Automatic plan execution is no longer allowed for this actor."
                )
        elif context.parameters.get("auto_execute"):
            from lagniappe.core.tools.ai.auto_execute import (
                can_auto_execute_onsite_plan,
            )

            actor = (
                Entities.fetch_one(context.actor.key, request=Fetch.direct())
                if reload_actor
                else context.actor
            )
            if not can_auto_execute_onsite_plan(actor):
                raise exceptions.ValidationError(
                    "Automatic plan execution is no longer allowed for this actor."
                )

    def _ensure_execution_active(self, context):
        context.ensure_active()
        self._authorize_execution_policy(context, reload_actor=True)

    def failure(self, context: DeferredJobContext, error: BaseException | str) -> None:
        report = _reload_owned_report(context, ignore_superseded=True)
        if report is None:
            return

        active_job = report.deferred_job or {}
        external_snapshot = _external_snapshot(report)
        result = report.result if isinstance(report.result, dict) else None
        if result and result.get("ledger_version") == report_ledger.REPORT_LEDGER_VERSION:
            result["status"] = "failed"
            if not result.get("failed_at"):
                records = result.get("actions") or []
                if not isinstance(records, list):
                    raise exceptions.ValidationError("Invalid execution action ledger.")
                for index, action in enumerate(records, 1):
                    if action.get("status") not in {"complete", "skipped"}:
                        result["failed_at"] = index
                        break
            report.properties.process.fail(str(error), result=result)
        else:
            previous_status = active_job.get("previous_status")
            report.properties.process.restore_after_execution_failure(
                str(error),
                previous_status=previous_status if isinstance(previous_status, str) else None,
            )
        _save_report(context, report, external_snapshot)
        if getattr(report, "origin", "web") == "automation":
            from lagniappe.core.tools.automations import (
                completion as automation_completion,
            )

            automation_completion.on_report_failed(report, str(error))
        elif (
            getattr(report, "origin", "web") == "api"
            and isinstance(manifest := getattr(report, "agent_manifest", None), dict)
            and manifest.get("notify") == "on_failure"
        ):
            from lagniappe.core.tools.notifications import service as notification_service

            cred_name = manifest.get("credential_name")
            prefix = (
                f"Connector '{cred_name}'"
                if isinstance(cred_name, str) and cred_name.strip()
                else "External plan"
            )
            detail = " ".join(str(error or "").split())[:140]
            body = f"{prefix} execution failed: {detail}" if detail else f"{prefix} execution failed."
            try:
                notification_service.create_ordinary_notification(
                    context.actor,
                    identifier=f"connector-fail-{report.urlsafe_key}",
                    body=body,
                    target=report,
                )
            except Exception as notify_error:
                exceptions.capture(
                    notify_error,
                    context={
                        "operation": "connector-fail-notify",
                        "report_key": report.urlsafe_key,
                    },
                )

    def cleanup(self, context: DeferredJobContext, *, terminal: bool) -> None:
        if not terminal:
            return
        report = _reload_report(context)
        if report is None or (getattr(report, "db", None) or {}).get("superseded_by"):
            return
        if (report.deferred_job or {}).get("key") == context.job.urlsafe_key:
            external_snapshot = _external_snapshot(report)
            if (
                getattr(report, "origin", "web") == "automation"
                and context.job.status == DeferredJobStatus.CANCELLED.value
                and report.status == "running"
            ):
                report.status = "cancelled"
                report.pending = False
                report.error = "Execution cancelled."
            report.deferred_job = None
            _save_report(context, report, external_snapshot)
        if not report.deferred_job:
            _release_cancelled_automation(context, report)
        if (
            getattr(report, "origin", "web") == "automation"
            and context.job.status == DeferredJobStatus.SUCCEEDED.value
        ):
            from lagniappe.core.tools.automations import (
                completion as automation_completion,
            )

            automation_completion.on_report_settled(report)
        elif (
            getattr(report, "origin", "web") == "api"
            and getattr(context.job, "status", None) == DeferredJobStatus.SUCCEEDED.value
            and isinstance(manifest := getattr(report, "agent_manifest", None), dict)
            and manifest.get("notify") == "on_failure"
            and isinstance(cred_id := manifest.get("credential_id"), str)
            and cred_id.strip()
        ):
            from lagniappe.core.tools.ai.report_history import (
                prune_quiet_connector_reports,
            )

            try:
                prune_quiet_connector_reports(context.actor, cred_id)
            except Exception as prune_error:
                exceptions.capture(
                    prune_error,
                    context={
                        "operation": "connector-report-prune",
                        "report_key": report.urlsafe_key,
                        "credential_id": cred_id,
                    },
                )

    def terminal_message(self, context: DeferredJobContext, *, succeeded: bool, error: BaseException | str | None = None) -> str:
        if succeeded:
            return "Report changes are saved."
        return f"Report execution failed. {str(error or '').strip()}".strip()


def _release_cancelled_automation(context: DeferredJobContext, report) -> None:
    if (
        getattr(report, "origin", "web") == "automation"
        and context.job.status == DeferredJobStatus.CANCELLED.value
    ):
        from lagniappe.core.tools.automations import completion

        completion.on_report_cancelled(report)


def _reload_report(context: DeferredJobContext):
    report = context.input("report")
    if not isinstance(report, Entities.REPORT):
        return None
    report = Entities.fetch_one(report.urlsafe_key, request=Fetch.direct())
    if not isinstance(report, Entities.REPORT):
        return None
    context.inputs["report"] = report
    return report


def _reload_owned_report(
    context: DeferredJobContext, *, ignore_superseded: bool = False
):
    report = _reload_report(context)
    if report is None:
        return None
    if ignore_superseded and (getattr(report, "db", None) or {}).get("superseded_by"):
        return None
    if (report.deferred_job or {}).get("key") != context.job.urlsafe_key:
        return None
    return report


def _external_snapshot(report):
    if getattr(report, "origin", None) != "api":
        return None
    return external_operations.report_snapshot(report)


def _save_report(
    context: DeferredJobContext,
    report,
    external_snapshot,
    *,
    require_commit: bool = False,
) -> None:
    if external_snapshot is not None:
        if hasattr(report, "add_mutation_intents"):
            report.add_mutation_intents(
                MutationIntent.touch(
                    context.actor,
                    reason="external-report-execution-owner-invalidation",
                )
            )
        outcome = external_operations.save_plan_if_idle(report, external_snapshot)
        if require_commit and outcome != agent_api_store.PLAN_OPERATION_COMMITTED:
            raise exceptions.ValidationError(
                "This plan changed while execution was starting. Refresh it "
                "before trying again."
            )
    else:
        Entities.save(report, context.actor)


def _report_proposal_fingerprint(report):
    return proposal_fingerprint(getattr(report, "proposal", None))
