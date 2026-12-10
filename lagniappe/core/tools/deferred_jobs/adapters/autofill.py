"""Deferred-job adapters for the autofill domain."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
import json
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from google.cloud.datastore import Key
    from lagniappe.core.definitions import DeferredJobSpec
    from lagniappe.core.entities.deferred_job import DeferredJob
    from lagniappe.core.entities.deferred_job_lock import DeferredJobLock
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.task import Task
    from lagniappe.core.entities.user import User
    from lagniappe.core.tools.deferred_jobs.adapters.base import StartWrites
    from lagniappe.core.tools.deferred_jobs.context import DeferredJobContext

from lagniappe.core import exceptions
from lagniappe.core.definitions import (
    AI,
    Action,
    DeferredJobInspection,
    DeferredJobPhase,
    DeferredJobType,
    Fetch,
    FetchReason,
    FileConsumer,
)
from lagniappe.core.entities import Entities
from lagniappe.core.mutations import (
    execute_mutation,
    plan_root,
    prepare_durable_writes,
)
from lagniappe.core.tools.ai import autofill as ai_autofill
from lagniappe.core.tools.ai.constants import gemini_mimetype
from lagniappe.core.tools.database import assets as storage_assets
from lagniappe.core.tools.database import deferred_jobs as database_deferred_jobs
from lagniappe.core.tools.database import utility as database_utility
from lagniappe.core.tools.database.core import DATA
from lagniappe.core.tools.forms import review as form_review

from ..context import required_input
from ..errors import DeferredJobDriftError
from ..locks import (
    AUTOFILL_FORM_LOCK_SCOPE,
    deferred_job_lock_key,
)
from .base import DeferredJobAdapter


def _required_snapshot(parameters: Mapping[str, Any] | None) -> Mapping[str, Any]:
    snapshot = (parameters or {}).get("snapshot")
    if not isinstance(snapshot, Mapping):
        raise exceptions.ValidationError("Autofill snapshot is missing.")
    return snapshot


class AutofillAdapter(DeferredJobAdapter):
    job_type = DeferredJobType.AUTOFILL
    required_ai_access = AI.CREATE
    queued_message = "Autofilling form..."
    retry_message = "AI is temporarily busy; retrying autofill shortly..."
    mutation_inputs = ()
    max_lifetime_seconds = 4 * 60
    cancellable_provider = True

    def committed_result(self, job: DeferredJob) -> dict[str, object] | None:
        if job.db.get(form_review.RECEIPT):
            return form_review.json_value(job.db, form_review.RECEIPT)
        return None

    def start_writes(self, spec: DeferredJobSpec, job: DeferredJob) -> StartWrites:
        _required_snapshot(spec.parameters)
        target = spec.inputs["target"]
        target.deferred_job = {
            "key": job.urlsafe_key,
            "idempotency_key": job.idempotency_key,
            "revision": int(job.status_revision or 0),
        }
        plan = plan_root(target, property_mask=("deferred_job",))
        writes = prepare_durable_writes(plan)
        guards = list(getattr(target, "_form_additional_guards", ()))
        return [(effect.entity, effect.property_mask) for effect in writes], guards

    def checkpoint_ready(self, context: DeferredJobContext) -> bool:
        return (
            super().checkpoint_ready(context)
            and isinstance(context.parameters.get("snapshot"), Mapping)
            and isinstance(context.checkpoint.get("proposal"), dict)
        )

    def start_lock(self, spec: DeferredJobSpec, job: DeferredJob) -> DeferredJobLock | None:
        if spec.parameters.get("lock_target", True) is False:
            return None
        return self._build_target_lock(
            spec.inputs.get("target"),
            AUTOFILL_FORM_LOCK_SCOPE,
            job,
            lock_key_fn=deferred_job_lock_key,
            error_message="Deferred autofill target is invalid.",
        )

    def can_view_status(self, job: DeferredJob, actor: User) -> bool:
        return self._can_edit_target_input(
            job, actor, "target", (Entities.PAGE, Entities.TASK)
        )

    def load(self, context: DeferredJobContext) -> DeferredJobContext:
        super().load(context)
        target = context.input("target")
        if isinstance(target, Entities.TASK):
            context.inputs["target"] = Entities.fetch_one(
                target,
                request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
            )
        return context

    def authorize(self, context: DeferredJobContext) -> None:
        super().authorize(context)
        _required_snapshot(context.parameters)
        target = context.input("target")
        if not isinstance(context.actor, Entities.USER):
            raise exceptions.ValidationError("Deferred autofill user is invalid.")
        if not isinstance(target, (Entities.PAGE, Entities.TASK)):
            raise exceptions.ValidationError("Deferred autofill target is invalid.")
        if not target.allowed(Action.EDIT, user=context.actor):
            raise exceptions.ValidationError(
                "You do not have permission to autofill this form."
            )

    def validate_apply(self, context: DeferredJobContext) -> None:
        _required_snapshot(context.parameters)
        # Answer drift is reviewed; apply rejects obsolete schemas.
        # Ownership and lease are checked inside the application transaction.
        context.ensure_active()

    def prepare(self, context: DeferredJobContext) -> dict[str, object]:
        context.set_phase(DeferredJobPhase.PREPARING_INPUTS)
        snapshot = _required_snapshot(context.parameters)
        prompt_data = deepcopy(snapshot["prompt"])
        prompt_data["user"] = context.actor
        file_key = context.parameters.get("file_key")
        if file_key:
            file = Entities.fetch_one(
                file_key,
                request=Fetch.nested(
                    because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION,
                ),
            )
            if not isinstance(file, Entities.FILE) or not file.allowed(
                Action.VIEW, user=context.actor
            ):
                raise exceptions.ValidationError(
                    "The supplied autofill file is no longer available."
                )
            prompt_data["original_files"] = [file]
        elif context.parameters.get("upload_record"):
            upload = storage_assets.verify_direct_upload(
                context.parameters["upload_record"],
                max_age=None,
                consumer=FileConsumer.AI_INLINE,
            )
            mime_type = gemini_mimetype(upload.content_type)
            if not mime_type:
                raise exceptions.ValidationError(
                    "This file type cannot be read directly by autofill."
                )
            prompt_data["original_file_parts"] = [
                {
                    "uri": f"gs://{DATA.bucket(upload.visibility).name}/{upload.path}",
                    "mime_type": mime_type,
                }
            ]
        prompt = ai_autofill.form_autofill_prompt(**prompt_data)
        context.set_phase(DeferredJobPhase.GENERATING)
        submission = ai_autofill.generate_autofilled_submission(
            prompt,
            entity=required_input(context, "target"),
            user=context.actor,
            schema=prompt_data["schema"],
        )
        context.set_phase(DeferredJobPhase.VALIDATING)
        proposal = form_review.prepare_proposal(
            prompt_data["schema"],
            submission,
            required_input(context, "target"),
            context.actor,
        )
        return {"submission": submission, "proposal": proposal}

    def inspect(self, context: DeferredJobContext) -> DeferredJobInspection:
        _required_snapshot(context.parameters)
        return (
            DeferredJobInspection.APPLIED
            if context.job.db.get(form_review.RECEIPT)
            else DeferredJobInspection.NOT_APPLIED
        )

    def apply(self, context: DeferredJobContext) -> dict[str, object]:
        context.ensure_active()
        snapshot = _required_snapshot(context.parameters)
        private = context.parameters.get("mode") == "revise"
        for attempt in range(3):
            context.ensure_active()
            target = Entities.fetch_one(
                required_input(context, "target").key,
                request=Fetch.nested(
                    because=FetchReason.TASK_SAVE_REQUIREMENTS,
                ),
            )
            target = cast("Page | Task | None", target)
            if not target or not target.allowed(Action.EDIT, user=context.actor):
                raise exceptions.ValidationError(
                    "This form is no longer available for autofill."
                )
            if isinstance(target, Entities.TASK) and target.completed:
                raise exceptions.ValidationError(
                    "This task was completed while autofill was running."
                )
            if not form_review.snapshot_matches_form(snapshot, target):
                raise DeferredJobDriftError(
                    "The form changed while autofill was running. Run autofill again for the updated form."
                )
            source = database_utility.ExactEntityState(deepcopy(dict(target.db)))
            proposed = context.checkpoint["proposal"]["values"]
            changed_fields = sorted(
                field_id
                for field_id, value in proposed.items()
                if cast(Mapping[str, object], snapshot["values"]).get(field_id) != value
            )
            form_review.remember_review(target, context.job, private=private)
            result = {
                "target_key": target.urlsafe_key,
                "target_kind": target.entity_kind,
                "applied_fields": [],
                "conflicting_fields": changed_fields,
                "review_only": True,
                "snapshot_revision": snapshot["revision"],
            }
            context.job.db[form_review.RECEIPT] = json.dumps(result)
            context.job.result = result
            plan = plan_root(target, property_mask=(form_review.REVIEWS,))
            plan.effects.extend(
                plan_root(
                    context.job,
                    property_mask=(form_review.RECEIPT, "result"),
                ).effects
            )
            assert target.key is not None and context.job.key is not None
            guards: list[tuple[Key, Mapping[str, object] | None]] = [
                (target.key, source),
                (
                    context.job.key,
                    {
                        "status": "running",
                        "lease_token": context.job.lease_token,
                        form_review.RECEIPT: None,
                    },
                ),
            ]
            if target.form and target.form.key is not None:
                guards.append(
                    (
                        target.form.key,
                        database_utility.ExactEntityState(
                            deepcopy(dict(target.form.db))
                        ),
                    )
                )
            if context.parameters.get("lock_target", True):
                lock_key = deferred_job_lock_key(target)
                assert lock_key is not None
                guards.append((lock_key, {"operation": context.job.urlsafe_key}))
            try:
                execute_mutation(plan, guards=guards)
                context.inputs["target"] = target
                return result
            except exceptions.MutationConflict:
                context.ensure_active()
                persisted = Entities.fetch_one(context.job.key, request=Fetch.direct())
                if persisted and persisted.db.get(form_review.RECEIPT):
                    return form_review.json_value(persisted.db, form_review.RECEIPT)
                if attempt == 2:
                    raise
        raise AssertionError("Autofill apply retries ended without a result.")

    def cleanup(self, context: DeferredJobContext, *, terminal: bool) -> None:
        if terminal and context.parameters.get("lock_target", True):
            self._release_target_lock(
                context,
                "target",
                lock_key_fn=deferred_job_lock_key,
                release_fn=database_deferred_jobs.release_deferred_job_lock,
            )

    def terminal_message(
        self,
        context: DeferredJobContext,
        *,
        succeeded: bool,
        error: BaseException | str | None = None,
    ) -> str:
        if getattr(context.job, "status", None) in {"cancelled", "superseded"}:
            return "Autofill cancelled. Saved answers were unchanged; Retry can reuse the uploaded file."
        target = context.input("target")
        label = "Task" if isinstance(target, Entities.TASK) else "Page"
        if succeeded:
            return f"{label} autofill is ready."
        return f"Autofill failed. {str(error or '').strip()}".strip()
