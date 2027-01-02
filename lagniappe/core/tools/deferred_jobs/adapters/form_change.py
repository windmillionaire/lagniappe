"""One resumable form change with deterministic or prepared AI conversion batches."""

from collections.abc import Mapping, Sequence
from copy import deepcopy
import json
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from lagniappe.core.properties.base_schema import FieldDefinition
    from lagniappe.core.entities.form import Form
    from lagniappe.core.tools.ai.form_conversion import ConversionRequest
    from lagniappe.core.entities.entity import Entity
    from lagniappe.core.entities.user import User
    from lagniappe.core.entities.deferred_job import DeferredJob
    from lagniappe.core.entities.deferred_job_lock import DeferredJobLock
    from lagniappe.core.definitions import DeferredJobSpec
    from lagniappe.core.tools.deferred_jobs.adapters.base import StartWrites
    from lagniappe.core.tools.deferred_jobs.context import DeferredJobContext
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.task import Task
    from lagniappe.core.tools.forms.contracts import PendingFormChange
    from lagniappe.core.tools.forms.schema_updates import PreparedCandidate

from ..context import required_input

from lagniappe.core.definitions import (
    DeferredJobInspection,
    DeferredJobType,
    Fetch,
    MutationOperation,
)
from lagniappe.core.entities import Entities
from lagniappe.core.exceptions import ValidationError
from lagniappe.core.tools.forms import changes, contracts, definitions, population
from lagniappe.core.tools.database.utility import ExactEntityState

from .base import DeferredJobAdapter
from ..locks import deferred_job_lock_key


def _pending_filter_cleanup(form: Form | None, change_id: str) -> dict[str, object] | None:
    if form is None:
        return None
    marker = contracts.json_value(form.db, contracts.PENDING_FILTER_CLEANUP)
    return marker if marker.get("id") == change_id else None


def _is_post_publish_cleanup_pending(form: Form | None, change_id: str) -> bool:
    if form is None:
        return False
    receipt = contracts.json_value(form.db, "form_draft_receipt")
    return (
        receipt.get("id") == change_id
        and not form.db.get(contracts.PENDING)
        and _pending_filter_cleanup(form, change_id) is not None
    )


class FormChangeAdapter(DeferredJobAdapter):
    job_type = DeferredJobType.FORM_CHANGE
    required_ai_access = None
    synchronous_testing = True
    queued_message = "Updating form submissions..."
    success_message = "Form submissions updated."
    failure_prefix = "The form update needs attention."

    def start_lock(self, spec: DeferredJobSpec, job: DeferredJob) -> DeferredJobLock | None:
        return self._build_target_lock(
            spec.inputs["form"],
            "form-change",
            job,
            lock_key_fn=lambda target: deferred_job_lock_key(target, "form-change"),
        )

    def start_writes(self, spec: DeferredJobSpec, job: DeferredJob) -> StartWrites:
        form = spec.inputs["form"]
        pending = deepcopy(form._starting_form_change)
        source = ExactEntityState(deepcopy(dict(form.db)))
        pending["job"] = job.urlsafe_key
        contracts.check_size({**form.db, contracts.PENDING: pending})
        form.db[contracts.PENDING] = json.dumps(pending)
        form.db.pop("form_change_rejection", None)
        return ((form, (contracts.PENDING, "form_change_rejection")),), (
            (contracts.persisted_key(form), source),
        )

    def authorize(self, context: DeferredJobContext) -> None:
        form = cast(
            "Form | None",
            Entities.fetch_one(required_input(context, "form").key, request=Fetch.direct()),
        )
        change_id = context.parameters["change_id"]
        if (
            self.inspect(context) == DeferredJobInspection.APPLIED
            or _is_post_publish_cleanup_pending(form, change_id)
        ):
            from lagniappe.core.definitions import Action

            if form is None or not form.allowed(Action.EDIT, user=context.actor):
                raise ValidationError(
                    "You no longer have permission to update this Form."
                )
            return
        _form, change = changes.owned_change(context)
        if change.get("report"):
            self.report_candidates(context, change)

    def started(self, context: DeferredJobContext) -> None:
        from lagniappe.core.tools import cache

        cache.update(required_input(context, "form"))

    def can_view_status(self, job: DeferredJob, actor: User) -> bool:
        from lagniappe.core.definitions import Action

        form = Entities.fetch_one(
            ((job.inputs or {}).get("form") or {}).get("id"), request=Fetch.direct()
        )
        return bool(form and form.allowed(Action.EDIT, user=actor))

    def notification_target(self, context: DeferredJobContext) -> Entity | None:
        return context.input("form")

    def checkpoint_ready(self, context: DeferredJobContext) -> bool:
        return bool(context.checkpoint.get("validated"))

    def prepare(self, context: DeferredJobContext) -> Mapping[str, object] | None:
        existing = cast(
            "Form | None",
            Entities.fetch_one(required_input(context, "form").key, request=Fetch.root()),
        )
        if _is_post_publish_cleanup_pending(existing, context.parameters["change_id"]):
            return {**context.checkpoint, "validated": True}
        form, change = changes.owned_change(context)
        if not context.checkpoint and (resume_checkpoint := change.get("resume_checkpoint")):
            context.checkpoint_stage("resuming", resume_checkpoint)
        self.verify_scope(context, form, change)
        cursor = context.checkpoint.get("check_cursor")
        count = context.checkpoint.get("checked", 0)
        while True:
            form, change = changes.owned_change(context)
            batch = population.target_batch(form, cursor)
            raw_targets = [raw for raw in batch if raw.get("type") in {"page", "task"}]
            if raw_targets:
                context.ensure_active()
            targets = (
                [
                    entity
                    for entity in Entities.fetch(*raw_targets, request=Fetch.root())
                    if isinstance(entity, (Entities.PAGE, Entities.TASK))
                ]
                if raw_targets
                else []
            )
            candidates_by_entity: dict[str, dict[str, PreparedCandidate]] | None = None
            if change.get("report") and targets:
                candidates_by_entity = {}
                for item in self.report_candidates(context, change):
                    candidates_by_entity.setdefault(item["entity"], {})[item["schema_id"]] = item
            default_placeholders: dict[str, Mapping[str, object]] = {
                item["id"]: {"unresolved_reason": "preflight"}
                for item in change["operations"]
                if item["rule"] == "ai"
            }
            for target in targets:
                context.ensure_active()
                if target.db.get(contracts.RECEIPT) != change["id"]:
                    if target.generation != change["source_generation"]:
                        raise ValidationError(
                            "A submission has an unexpected form generation and needs repair."
                        )
                    placeholders = (
                        candidates_by_entity.get(target.urlsafe_key or "", {})
                        if candidates_by_entity is not None
                        else default_placeholders
                    )
                    changes.prepare_target(target, change, ai_values=placeholders)
            count += len(batch)
            cursor = batch.next_cursor
            context.checkpoint_stage(
                "checking",
                {
                    **context.checkpoint,
                    "check_cursor": cursor,
                    "checked": count,
                    "validated": not cursor,
                },
                phase="validating",
                completed=count,
            )
            if not cursor:
                return context.checkpoint

    def verify_scope(
        self, context: DeferredJobContext, form: Form, change: PendingFormChange
    ) -> None:
        if change.get("require_visibility") and not change["applied"]:
            from lagniappe.core.tools.forms.schema_updates import (
                inspect_scope,
                validate_candidates,
                STALE_MESSAGE,
            )

            scope = inspect_scope(
                form,
                change["operations"],
                context.actor,
                ensure_active=context.ensure_active,
            )
            if (
                (expected_scope := change.get("scope_fingerprint"))
                and scope["scope_fingerprint"] != expected_scope
            ):
                raise ValidationError(STALE_MESSAGE)
            if change.get("report"):
                validate_candidates(
                    self.report_candidates(context, change), scope, change["operations"]
                )

    def inspect(self, context: DeferredJobContext) -> DeferredJobInspection:
        form = cast(
            "Form | None",
            Entities.fetch_one(required_input(context, "form").key, request=Fetch.root()),
        )
        receipt = contracts.json_value(form.db, "form_draft_receipt") if form else {}
        change_id = context.parameters["change_id"]
        return (
            DeferredJobInspection.APPLIED
            if form is not None
            and receipt.get("id") == change_id
            and not form.db.get(contracts.PENDING)
            and _pending_filter_cleanup(form, change_id) is None
            else DeferredJobInspection.NOT_APPLIED
        )

    def apply(self, context: DeferredJobContext) -> Mapping[str, object] | None:
        from lagniappe.core.mutations import execute_mutation
        from lagniappe.core.mutations.base import RootMutation

        existing = cast(
            "Form | None",
            Entities.fetch_one(required_input(context, "form").key, request=Fetch.root()),
        )
        if _is_post_publish_cleanup_pending(existing, context.parameters["change_id"]):
            assert existing is not None
            self.complete_filter_cleanup(context, form=existing)
            return {
                "form": existing.urlsafe_key,
                "processed": context.checkpoint.get("processed", 0),
            }

        form, change = changes.owned_change(context)
        self.verify_scope(context, form, change)
        if not change["applied"]:
            expected = form.db[contracts.PENDING]
            change.update(applied=True, phase="applying")
            form.db[contracts.PENDING] = json.dumps(change)
            form._form_change_write = True
            execute_mutation(
                RootMutation.plan(form, property_mask=(contracts.PENDING,)),
                guards=[
                    (contracts.persisted_key(form), {contracts.PENDING: expected}),
                    (
                        contracts.persisted_key(context.job),
                        {"lease_token": context.job.lease_token, "status": "running"},
                    ),
                ],
            )
        cursor = context.checkpoint.get("apply_cursor")
        count = context.checkpoint.get("processed", 0)
        if not context.checkpoint.get("applied_all"):
            while True:
                form, _change = changes.owned_change(context)
                batch = population.target_batch(form, cursor)
                for raw in batch:
                    target = population.load_target(raw)
                    if target is None:
                        continue
                    prepared = self.prepare_ai_target(context, change, target)
                    changes.apply_target(context, raw, ai_values=prepared)
                    if context.checkpoint.get("ai_batch"):
                        checkpoint = dict(context.checkpoint)
                        checkpoint.pop("ai_batch", None)
                        context.checkpoint_stage(
                            "applying", checkpoint, phase="applying"
                        )
                count += len(batch)
                cursor = batch.next_cursor
                context.checkpoint_stage(
                    "applying",
                    {
                        "validated": True,
                        "apply_cursor": cursor,
                        "processed": count,
                        "applied_all": not cursor,
                    },
                    phase="applying",
                    completed=count,
                )
                if not cursor:
                    break
        self.publish(context)
        return {"form": form.urlsafe_key, "processed": count}

    def prepare_ai_target(
        self, context: DeferredJobContext, change: PendingFormChange, target: Page | Task
    ) -> Mapping[str, Mapping[str, object]]:
        from lagniappe.core.tools.forms import schema_updates as updates
        from lagniappe.core.tools.ai.form_conversion import generate_conversions
        from lagniappe.core.tools.ai.observability import ai_execution_context

        if target.db.get(contracts.RECEIPT) == change["id"]:
            return {}
        if change.get("report"):
            self.report_candidates(context, change)
        values = contracts.json_value(target.db, "submission")
        needed = [
            item
            for item in change["operations"]
            if item["rule"] == "ai" and contracts.needs_ai_value(values.get(item["id"]))
        ]
        if not needed:
            return {}
        updates.require_visible(target, context.actor)
        hashes = {
            item["id"]: updates.value_fingerprint(target, item, values)
            for item in needed
        }
        saved = context.checkpoint.get("ai_batch") or {}
        if saved.get("entity") == target.urlsafe_key and saved.get("sources") == hashes:
            return saved["values"]
        if change.get("report"):
            prepared: Mapping[str, Mapping[str, object]] = {
                item["schema_id"]: item
                for item in self.report_candidates(context, change)
                if item["entity"] == target.urlsafe_key
            }
            for field_id, source_hash in hashes.items():
                if prepared.get(field_id, {}).get("source_fingerprint") != source_hash:
                    raise ValidationError(updates.STALE_MESSAGE)
        else:
            requests: list[ConversionRequest] = []
            for item in needed:
                target_field = item["target"]
                if target_field is None:
                    raise ValidationError("A conversion needs a destination field.")
                requests.append(
                    {
                        "id": item["id"],
                        "source": item["source"],
                        "target": target_field,
                        "value": values[item["id"]],
                        "instructions": change.get("instructions", {}).get(item["id"], ""),
                    }
                )
            with ai_execution_context(
                job_type=context.job.job_type,
                attempt=context.job.attempt,
                contract_version=context.job.job_version,
                telemetry_id=getattr(context.job, "telemetry_id", None),
                execution_control=context.execution_control,
            ):
                try:
                    prepared = generate_conversions(requests, context.actor)
                except ValidationError as error:
                    error.context = {
                        **(getattr(error, "context", None) or {}),
                        "form_conversion_target": target.urlsafe_key,
                    }
                    raise
        # One target's fields are one synchronous provider batch. Only that
        # batch is retained, so checkpoints do not grow with the Form population.
        changes.prepare_target(target, change, ai_values=prepared)
        context.checkpoint_stage(
            "converted",
            {
                **context.checkpoint,
                "ai_batch": {
                    "entity": target.urlsafe_key,
                    "sources": hashes,
                    "values": prepared,
                },
            },
            phase="applying",
        )
        return prepared

    def report_candidates(
        self, context: DeferredJobContext, change: PendingFormChange
    ) -> list[PreparedCandidate]:
        from lagniappe.core.properties.ai_report_proposal import proposal_fingerprint

        report = Entities.fetch_one(change.get("report"), request=Fetch.direct())
        proposal = report.proposal if report else None
        if not isinstance(proposal, dict) or proposal_fingerprint(proposal) != change.get(
            "report_fingerprint"
        ):
            raise ValidationError(
                "The approved schema update report changed or is unavailable."
            )
        if "action_id" not in change:
            raise ValidationError("The approved schema update action is unavailable.")
        action_id = change["action_id"]
        action = next(
            (
                item
                for item in proposal["actions"]
                if item.get("id") == action_id
            ),
            None,
        )
        if not action:
            raise ValidationError("The approved schema update action is unavailable.")
        return cast("list[PreparedCandidate]", action["data"].get("conversions", []))

    def publish(self, context: DeferredJobContext) -> None:
        from lagniappe.core.mutations import execute_mutation, plan_mutation
        from lagniappe.core.tools.forms import drafts as form_drafts

        form, change = changes.owned_change(context)
        source_schema = deepcopy(form.schema or [])
        target = definitions.target_definition(form, change)
        target._form_change_write = True
        target._form_change_publication = change["id"]
        target._form_save_guard = (contracts.persisted_key(form), ExactEntityState(dict(form.db)))
        plan = plan_mutation(MutationOperation.SAVE, target, registry=Entities)
        target.db["form_draft_receipt"] = json.dumps(
            {
                "id": change["id"],
                "digest": change["digest"],
                "version": target.version,
                "baseline": form_drafts.draft_baseline(target),
                "image_urls": change["image_urls"],
            }
        )
        target.db[contracts.PENDING_FILTER_CLEANUP] = json.dumps(
            {
                "id": change["id"],
                "source_generation": change["source_generation"],
            }
        )
        context.ensure_active()
        outcome = execute_mutation(
            plan,
            guards=[
                (
                    contracts.persisted_key(context.job),
                    {"lease_token": context.job.lease_token, "status": "running"},
                ),
            ],
        )
        if not outcome.post_commit_complete:
            raise RuntimeError(
                "The Form was updated; its display refresh needs retrying."
            )
        self.complete_filter_cleanup(
            context,
            form=target,
            source_schema=source_schema,
        )

    def complete_filter_cleanup(
        self,
        context: DeferredJobContext,
        *,
        form: Form | None = None,
        source_schema: Sequence[FieldDefinition] | None = None,
    ) -> None:
        from lagniappe.core.mutations import execute_mutation
        from lagniappe.core.mutations.base import RootMutation
        from lagniappe.core.tools.forms import filter_impact

        current = (
            form
            if form is not None
            else cast(
                "Form | None",
                Entities.fetch_one(required_input(context, "form").key, request=Fetch.root()),
            )
        )
        if current is None:
            return
        marker = _pending_filter_cleanup(current, context.parameters["change_id"])
        if marker is None:
            return
        resolved_source_schema = source_schema
        if resolved_source_schema is None:
            source_generation = marker.get("source_generation")
            if not isinstance(source_generation, int) or isinstance(source_generation, bool):
                raise RuntimeError(
                    "The pending Saved Filter cleanup marker is missing source generation metadata."
                )
            archived = definitions.resolve_form_generation(current.key, source_generation)
            if archived is None:
                raise RuntimeError(
                    "The archived Form schema needed for Saved Filter cleanup is unavailable."
                )
            resolved_source_schema = archived.schema or []

        filter_impact.apply_saved_filter_cleanup(
            current,
            source_schema=resolved_source_schema,
            target_schema=current.schema or [],
        )
        expected = current.db.pop(contracts.PENDING_FILTER_CLEANUP, None)
        current._form_change_write = True
        context.ensure_active()
        execute_mutation(
            RootMutation.plan(
                current, property_mask=(contracts.PENDING_FILTER_CLEANUP,)
            ),
            guards=[
                (
                    contracts.persisted_key(current),
                    {contracts.PENDING_FILTER_CLEANUP: expected},
                ),
                (
                    contracts.persisted_key(context.job),
                    {"lease_token": context.job.lease_token, "status": "running"},
                ),
            ],
        )

    def before_cancel(self, job: DeferredJob) -> None:
        form = Entities.fetch_one(
            ((job.inputs or {}).get("form") or {}).get("id"), request=Fetch.root()
        )
        if form is None:
            return
        pending = contracts.pending_change(form.db)
        if pending and pending.get("job") == job.urlsafe_key and pending.get("applied"):
            raise ValidationError(
                "Some submissions may already be updated. Retry this change to finish it."
            )

    def failure(self, context: DeferredJobContext, error: BaseException | str) -> None:
        from lagniappe.core.tools.forms.schema_updates import (
            RESTRICTED_MESSAGE,
            STALE_MESSAGE,
        )
        from lagniappe.core.mutations import execute_mutation
        from lagniappe.core.mutations.base import RootMutation
        from lagniappe.core.tools.database.assets import cleanup_rejected_attempt

        if str(error) not in {RESTRICTED_MESSAGE, STALE_MESSAGE}:
            return
        form = Entities.fetch_one(required_input(context, "form").key, request=Fetch.root())
        if form is None:
            return
        pending = contracts.pending_change(form.db)
        if not pending or pending.get("job") != context.job.urlsafe_key or pending.get("applied"):
            return
        expected = form.db.pop(contracts.PENDING)
        form.db["form_change_rejection"] = json.dumps(
            {"id": pending["id"], "error": str(error)}
        )
        form._form_change_write = True
        execute_mutation(
            RootMutation.plan(
                form, property_mask=(contracts.PENDING, "form_change_rejection")
            ),
            guards=[
                (contracts.persisted_key(form), {contracts.PENDING: expected}),
                (
                    contracts.persisted_key(context.job),
                    {"lease_token": context.job.lease_token, "status": "running"},
                ),
            ],
        )
        form._form_attempt_assets = pending.get("attempt_assets", [])
        cleanup_rejected_attempt(form)

    def cleanup(self, context: DeferredJobContext, *, terminal: bool) -> None:
        # A failed/expired job does not release ownership of partially converted values.
        if not terminal:
            return
        form_key = self._input_target_key(context, "form")
        if not form_key:
            return
        form = Entities.fetch_one(form_key, request=Fetch.root())
        if form is not None and form.db.get(contracts.PENDING):
            return
        if form is not None:
            from lagniappe.core.tools import cache

            cache.update(form)
        self._release_target_lock(
            context,
            "form",
            lock_key_fn=lambda key: deferred_job_lock_key(key, "form-change"),
        )
